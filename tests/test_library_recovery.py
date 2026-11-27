"""Recovery and owner-isolation checks run exclusively in disposable databases."""
import copy
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studyforge import auth, chat, core, library_recovery as recovery, providers, rag
from studyforge.server import app
from tests.helpers import register_browser, text_pdf
from tools import recover_library as cli
from studyforge import recovery_verification as verifier


@pytest.fixture
def bundle(client,offline_ai,monkeypatch):
    monkeypatch.setenv('STUDYFORGE_EMBEDDINGS','local')
    owner=auth.load_session(client.cookies.get(auth.COOKIE))['user_id']
    legacy='legacy-verified-owner'
    core.get_user(legacy)
    docs=[core.add_document(legacy,core.chat_course(legacy),f'legacy-{i}.pdf',text_pdf([
        f'PRIVATE_LEGACY_{i}: Xylem transports water through plant stems into leaves.'])) for i in (1,2)]
    conversation=chat.create(legacy,[item['id'] for item in docs],consent=True,search_mode='off')
    chat.respond(legacy,conversation['id'],'According to my PDF, how does xylem transport water?','legacy_turn_1')
    yield {'client':client,'owner':owner,'legacy':legacy,'documents':docs,'chat':conversation,
           'database':core.DATA/'studyforge.db','uploads':core.UPLOADS}


def plan_for(bundle,**changes):
    args={'source_owner_ids':[bundle['legacy']],'target_account_id':bundle['owner'],
          'document_ids':[item['id'] for item in bundle['documents']]}
    args.update(changes)
    return recovery.build_plan(bundle['database'],bundle['uploads'],**args)


def apply(bundle,plan,**changes):
    args={'approved_digest':plan['plan_digest'],'confirmed_source_owners':plan['spec']['source_owner_ids'],
          'confirmed_target_account':plan['spec']['target_account_id'],
          'owner_attestation':'owner-confirmed-exact-mapping'}
    args.update(changes)
    return recovery.apply_plan(bundle['database'],bundle['uploads'],plan,**args)


def original_owner(bundle):
    with core.connect() as db:
        return [row['user_id'] for row in db.execute('SELECT user_id FROM documents ORDER BY id')]


def file_manifest(directory):
    return {path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in directory.iterdir() if path.is_file()}


def test_inventory_and_dry_run_do_not_write_or_expose_content(bundle):
    before=bundle['database'].read_bytes()
    files=file_manifest(bundle['uploads'])
    report=recovery.inventory(bundle['database'],bundle['uploads'])
    plan=plan_for(bundle)
    assert plan['eligible'] and plan['approval_required'] and not plan['ownership_verified']
    assert len(plan['documents'])==2 and len(plan['chats'])==1
    assert report['totals']['legacy_documents']==2 and report['totals']['account_documents']==0
    assert plan['content_manifest']['embeddings']['count']>0
    assert bundle['database'].read_bytes()==before and file_manifest(bundle['uploads'])==files
    text=json.dumps([report,plan])
    assert all(secret not in text for secret in ('PRIVATE_LEGACY_','legacy-1.pdf','owner@example.com','offline-fixture-key'))
    with core.connect() as db:assert 'library_recovery_events' not in recovery.tables(db)


@pytest.mark.parametrize('approval',[
    {'approved_digest':''},{'confirmed_source_owners':['someone-else']},
    {'confirmed_target_account':'someone-else'},{'owner_attestation':''},
])
def test_exact_approval_is_required_before_any_writes(bundle,approval):
    before=bundle['database'].read_bytes()
    with pytest.raises(recovery.RecoveryError):apply(bundle,plan_for(bundle),**approval)
    assert bundle['database'].read_bytes()==before
    assert original_owner(bundle)==[bundle['legacy']]*2


def test_tampered_plan_cannot_reuse_approval_digest(bundle):
    plan=plan_for(bundle);altered=copy.deepcopy(plan)
    altered['spec']['document_ids']=[bundle['documents'][0]['id']]
    with pytest.raises(recovery.RecoveryError,match='digest'):apply(bundle,altered,approved_digest=plan['plan_digest'])
    assert original_owner(bundle)==[bundle['legacy']]*2


def test_recovery_appears_in_authenticated_library_and_other_account_is_denied(bundle,monkeypatch):
    client=bundle['client'];headers={'X-StudyForge-Request':'1','X-CSRF-Token':client.get('/api/auth/session').json()['csrf_token']}
    with TestClient(app) as other:
        other_headers=register_browser(other,'other@example.com')
        other_id=auth.load_session(other.cookies.get(auth.COOKIE))['user_id']
        other_doc=other.post('/api/v2/documents',headers=other_headers,
            files={'file':('other.pdf',text_pdf(['PRIVATE_OTHER: Phloem moves sugars through plant tissue.']))}).json()
        other_chat=other.post('/api/v2/chat/sessions',headers=other_headers,
            json={'consent':True,'document_ids':[other_doc['id']],'search_mode':'off'}).json()
        other.post(f"/api/v2/chat/sessions/{other_chat['id']}/messages",headers=other_headers,
                   json={'text':'hello','client_request_id':'other_turn_1'})
        assert client.get('/api/v2/documents').json()==[]
        assert client.get(f"/api/v2/documents/{other_doc['id']}/file").status_code==400
        initial_files=file_manifest(bundle['uploads'])
        plan=plan_for(bundle)
        result=apply(bundle,plan)
        assert result['status']=='applied' and result['files_copied']==result['embeddings_copied']==0
        assert file_manifest(bundle['uploads'])==initial_files
        ids={item['id'] for item in bundle['documents']}
        assert {item['id'] for item in client.get('/api/v2/documents').json()}==ids
        assert {item['id'] for item in other.get('/api/v2/documents').json()}=={other_doc['id']}
        recovered=client.get(f"/api/v2/chat/sessions/{bundle['chat']['id']}")
        assert recovered.status_code==200 and len(recovered.json()['messages'])==2
        assert client.get(f"/api/v2/chat/sessions/{other_chat['id']}").status_code==400
        for did in ids:
            assert client.get(f'/api/v2/documents/{did}').status_code==200
            assert client.get(f'/api/v2/documents/{did}/file').status_code==200
            for suffix in ('','/file','/status'):
                assert other.get(f'/api/v2/documents/{did}{suffix}').status_code==400
            assert other.post(f'/api/v2/documents/{did}/reindex',headers=other_headers).status_code==400
            assert other.delete(f'/api/v2/documents/{did}',headers=other_headers).status_code==400
        sid=bundle['chat']['id']
        assert other.get(f'/api/v2/chat/sessions/{sid}').status_code==400
        assert other.patch(f'/api/v2/chat/sessions/{sid}',headers=other_headers,json={'title':'Stolen'}).status_code==400
        assert other.delete(f'/api/v2/chat/sessions/{sid}',headers=other_headers).status_code==400
        assert other.post(f'/api/v2/chat/sessions/{sid}/messages',headers=other_headers,
                          json={'text':'read private history','client_request_id':'forbidden_turn'}).status_code==400
        assert other.patch(f'/api/v2/chat/sessions/{other_chat["id"]}/documents',headers=other_headers,
                           json={'document_ids':list(ids)}).status_code==400
        assert other.post('/api/v2/chat/sessions',headers=other_headers,json={'document_ids':list(ids)}).status_code==400
        assert client.patch(f'/api/v2/chat/sessions/{sid}/documents',headers=headers,
                            json={'document_ids':[other_doc['id']]}).status_code==400
        assert other.get('/api/v2/workspace/export').json()['conversations'][0]['id']==other_chat['id']
        seen=[]
        monkeypatch.setattr(providers,'embeddings_configured',lambda:True)
        monkeypatch.setattr(providers,'embedding_namespace',lambda:'recovery-synthetic:8')
        monkeypatch.setattr(providers,'embeddings',lambda texts:seen.extend(texts) or [[1.]+[0.]*7 for _ in texts])
        monkeypatch.setattr(providers,'query_embedding',lambda query:[1.]+[0.]*7)
        sources,_=rag.retrieve(bundle['owner'],core.chat_course(bundle['owner']),'xylem water',list(ids),True)
        assert sources and {item['document_id'] for item in sources}<=ids
        assert seen and all('PRIVATE_OTHER' not in text for text in seen)
        with pytest.raises(ValueError):rag.retrieve(other_id,core.chat_course(other_id),'xylem',list(ids),True)
        assert {row['document_id'] for row in rag.rows_for(other_id,core.chat_course(other_id),None)}=={other_doc['id']}
        # Approved source identity loses direct service-layer access as well.
        with pytest.raises(ValueError):core.document_file(bundle['legacy'],next(iter(ids)))
        with pytest.raises(ValueError):chat.view(bundle['legacy'],sid)
        # Normal target-side editing and source questions still work after transfer.
        assert client.patch(f'/api/v2/chat/sessions/{sid}',headers=headers,json={'title':'Recovered notes'}).status_code==200
        assert client.post(f'/api/v2/chat/sessions/{sid}/messages',headers=headers,
                           json={'text':'hello','client_request_id':'recovered_turn_2'}).status_code==200
        assert client.post('/api/auth/logout',headers=headers).status_code==200
        assert client.get(f'/api/v2/documents/{next(iter(ids))}/file').status_code==401
        assert client.get(f'/api/v2/chat/sessions/{sid}').status_code==401
        with core.connect() as db:
            assert db.execute('SELECT COUNT(*) FROM library_recovery_events').fetchone()[0]==1
            mapping=json.loads(db.execute('SELECT original_mapping FROM library_recovery_events').fetchone()[0])
            assert {item['id'] for item in mapping['documents']}==ids
            assert all(item['owner_id']==bundle['legacy'] for item in mapping['documents'])
            assert db.execute('SELECT user_id FROM courses WHERE id=?',(mapping['documents'][0]['workspace_id'],)).fetchone()[0]==bundle['legacy']


def test_expired_session_cannot_access_recovered_library(bundle):
    apply(bundle,plan_for(bundle))
    token=bundle['client'].cookies.get(auth.COOKIE)
    with core.connect() as db:
        db.execute('UPDATE auth_sessions SET expires_at=0 WHERE token_hash=?',(auth.token_hash(token),))
    assert bundle['client'].get('/api/v2/documents').status_code==401
    assert bundle['client'].get(f"/api/v2/documents/{bundle['documents'][0]['id']}/file").status_code==401


def test_registered_account_cannot_be_relabelled_as_guest(bundle):
    with pytest.raises(recovery.RecoveryError,match='registered account'):
        plan_for(bundle,source_owner_ids=[bundle['owner']])
    with pytest.raises(recovery.RecoveryError,match='[Ee]xplicit'):
        plan_for(bundle,document_ids=[])


def test_partial_scope_is_blocked_by_current_and_historical_attachments(bundle):
    first,second=[item['id'] for item in bundle['documents']]
    chat.update_documents(bundle['legacy'],bundle['chat']['id'],[first])
    plan=plan_for(bundle,document_ids=[first])
    assert not plan['eligible']
    assert any(str(second) in reason and 'must also cover' in reason for reason in plan['blocked_reasons'])
    with pytest.raises(recovery.RecoveryError,match='blocked'):apply(bundle,plan)
    assert original_owner(bundle)==[bundle['legacy']]*2


def test_foreign_chat_reference_blocks_ownership_changes(bundle):
    foreign=chat.create(bundle['owner'],[])
    did=bundle['documents'][0]['id']
    with core.connect() as db:
        db.execute('INSERT INTO chat_documents VALUES(?,?,?)',(foreign['id'],did,core.stamp()))
        db.execute('UPDATE chat_sessions SET document_ids=? WHERE id=?',(json.dumps([did]),foreign['id']))
    plan=plan_for(bundle)
    assert not plan['eligible'] and any('another owner' in reason for reason in plan['blocked_reasons'])
    with pytest.raises(recovery.RecoveryError):apply(bundle,plan)


@pytest.mark.parametrize('change',['file','messages','vectors','disabled','owner'])
def test_stale_or_reassigned_plans_fail_closed(bundle,change):
    plan=plan_for(bundle)
    did=bundle['documents'][0]['id']
    if change=='file':core.document_file(bundle['legacy'],did)[0].write_bytes(b'changed synthetic bytes')
    else:
        with core.connect() as db:
            if change=='messages':db.execute("UPDATE chat_messages SET content=content||' updated' WHERE session_id=?",(bundle['chat']['id'],))
            elif change=='vectors':db.execute("UPDATE embeddings SET vector='[0.1]' WHERE chunk_id IN (SELECT id FROM chunks WHERE document_id=?)",(did,))
            elif change=='disabled':db.execute('UPDATE accounts SET disabled=1 WHERE user_id=?',(bundle['owner'],))
            else:db.execute('UPDATE documents SET user_id=?,course_id=? WHERE id=?',(bundle['owner'],core.chat_course(bundle['owner']),did))
    owners=original_owner(bundle)
    with pytest.raises(recovery.RecoveryError):apply(bundle,plan)
    assert original_owner(bundle)==owners


def test_transaction_failure_rolls_back_earlier_updates_and_audit(bundle):
    plan=plan_for(bundle);did=bundle['documents'][1]['id']
    with core.connect() as db:
        db.execute(f'''CREATE TRIGGER synthetic_failure BEFORE UPDATE OF user_id ON documents
            WHEN OLD.id={did} BEGIN SELECT RAISE(ABORT,'synthetic failure'); END''')
    with pytest.raises(recovery.RecoveryError,match='transaction failed'):apply(bundle,plan)
    assert original_owner(bundle)==[bundle['legacy']]*2
    assert chat.view(bundle['legacy'],bundle['chat']['id'])['document_ids']==[d['id'] for d in bundle['documents']]
    with core.connect() as db:assert 'library_recovery_events' not in recovery.tables(db)


def test_no_automatic_claim_of_unreferenced_or_other_guest_files(bundle):
    orphan=bundle['uploads']/'unowned.pdf';orphan.write_bytes(text_pdf(['Unreferenced bytes must never be adopted automatically.']))
    another='different-legacy-owner';core.get_user(another)
    private=core.add_document(another,core.chat_course(another),'not-selected.pdf',text_pdf(['Different legacy identity must remain untouched.']))
    report=recovery.inventory(bundle['database'],bundle['uploads'])
    assert report['totals']['unreferenced_files']==1
    apply(bundle,plan_for(bundle))
    assert {row['id'] for row in core.all_docs(bundle['owner'])}=={d['id'] for d in bundle['documents']}
    assert core.document_file(another,private['id'])[0].is_file() and orphan.is_file()


def test_missing_or_unsafe_files_block_without_creating_database(bundle,tmp_path):
    missing=tmp_path/'missing.db'
    with pytest.raises(recovery.RecoveryError):recovery.inventory(missing,bundle['uploads'])
    assert not missing.exists()
    did=bundle['documents'][0]['id']
    with core.connect() as db:db.execute("UPDATE documents SET stored_name='../outside.pdf' WHERE id=?",(did,))
    plan=plan_for(bundle)
    assert not plan['eligible'] and not plan['documents'][0]['file']['safe_path']
    with pytest.raises(recovery.RecoveryError):apply(bundle,plan)


def test_recovery_replay_is_refused_without_duplicating_bytes_or_vectors(bundle):
    plan=plan_for(bundle);files=file_manifest(bundle['uploads'])
    apply(bundle,plan)
    with pytest.raises(recovery.RecoveryError):apply(bundle,plan)
    assert file_manifest(bundle['uploads'])==files
    with core.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM library_recovery_events').fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM embeddings').fetchone()[0]==plan['content_manifest']['embeddings']['count']


def test_cli_requires_approval_before_real_write_path(bundle,tmp_path,capsys):
    path=tmp_path/'plan.json';path.write_text(json.dumps(plan_for(bundle)))
    before=bundle['database'].read_bytes()
    status=cli.main(['apply','--database',str(bundle['database']),'--uploads',str(bundle['uploads']),
        '--plan',str(path),'--approve-digest',json.loads(path.read_text())['plan_digest'],
        '--confirm-source-owner',bundle['legacy'],'--confirm-target-account',bundle['owner']])
    assert status==2 and 'Stop:' in capsys.readouterr().err
    assert bundle['database'].read_bytes()==before


def test_original_filenames_are_only_in_opted_in_inventory(bundle):
    masked=recovery.inventory(bundle['database'],bundle['uploads'])
    named=recovery.inventory(bundle['database'],bundle['uploads'],include_filenames=True)
    assert all('original_filename' not in item for item in masked['documents'])
    assert named['documents'][0]['original_filename']=='legacy-1.pdf'
    assert named['documents'][0]['associated_chat_ids']==[bundle['chat']['id']]
    assert 'PRIVATE_LEGACY_' not in json.dumps(named)


def test_whole_database_fingerprint_allows_exact_reviewed_state(bundle):
    plan=plan_for(bundle,course_mode='preserve')
    reviewed_hash=hashlib.sha256(bundle['database'].read_bytes()).hexdigest()
    assert apply(bundle,plan,expected_database_sha256=reviewed_hash)['status']=='applied'


def test_whole_database_fingerprint_rejects_unrelated_record_changes(bundle):
    plan=plan_for(bundle,course_mode='preserve')
    reviewed_hash=hashlib.sha256(bundle['database'].read_bytes()).hexdigest()
    with core.connect() as db:
        db.execute('CREATE TABLE unrelated_private_work(id INTEGER PRIMARY KEY,value TEXT)')
        db.execute("INSERT INTO unrelated_private_work VALUES(1,'New student work')")
    # A scoped plan cannot detect this unrelated change, but the stricter
    # whole-database gate must still refuse the otherwise applicable migration.
    assert plan_for(bundle,course_mode='preserve')['plan_digest']==plan['plan_digest']
    with pytest.raises(recovery.RecoveryError,match='whole-database fingerprint'):
        apply(bundle,plan,expected_database_sha256=reviewed_hash)
    assert original_owner(bundle)==[bundle['legacy']]*2
    with core.connect() as db:assert 'library_recovery_events' not in recovery.tables(db)


def test_whole_database_fingerprint_refuses_wal_state(bundle):
    with core.connect() as db:db.execute('PRAGMA journal_mode=WAL')
    plan=plan_for(bundle)
    reviewed_hash=hashlib.sha256(bundle['database'].read_bytes()).hexdigest()
    with pytest.raises(recovery.RecoveryError,match='WAL'):
        apply(bundle,plan,expected_database_sha256=reviewed_hash)
    assert original_owner(bundle)==[bundle['legacy']]*2


def prepare_course_groups(bundle):
    """Model cross-course attachments plus unreviewed historical course rows."""
    with core.connect() as db:
        network=db.execute('INSERT INTO courses(user_id,name,tag,icon,created_at) VALUES(?,?,?,?,?)',
            (bundle['legacy'],'Enterprise Networks','NETWORKING','',core.stamp())).lastrowid
        other=db.execute('INSERT INTO courses(user_id,name,tag,icon,created_at) VALUES(?,?,?,?,?)',
            (bundle['legacy'],'Original chat course','YOUR COURSE','',core.stamp())).lastrowid
        db.execute('UPDATE documents SET course_id=? WHERE id=?',(network,bundle['documents'][1]['id']))
        db.execute('UPDATE chat_sessions SET course_id=? WHERE id=?',(other,bundle['chat']['id']))
        db.execute('CREATE TABLE old_course_history(id INTEGER PRIMARY KEY,user_id TEXT,course_id INTEGER,private_text TEXT)')
        db.execute('INSERT INTO old_course_history(user_id,course_id,private_text) VALUES(?,?,?)',
            (bundle['legacy'],network,'Unreviewed historical material must not transfer.'))
        return {row['id']:dict(row) for row in db.execute('SELECT * FROM courses')}


def test_preserve_mode_retains_groups_without_claiming_original_course_history(bundle):
    original=prepare_course_groups(bundle)
    files=file_manifest(bundle['uploads'])
    plan=plan_for(bundle,course_mode='preserve')
    assert plan['eligible'] and len(plan['course_changes'])==3
    mapping={row['source_course_id']:row['target_course_id'] for row in plan['course_changes']}
    assert len(set(mapping.values()))==3 and not set(mapping.values())&set(original)
    result=apply(bundle,plan)
    assert result['course_metadata_created']==3
    assert file_manifest(bundle['uploads'])==files
    with core.connect() as db:
        for cid,row in original.items():assert dict(db.execute('SELECT * FROM courses WHERE id=?',(cid,)).fetchone())==row
        for row in plan['course_changes']:
            new=db.execute('SELECT * FROM courses WHERE id=?',(row['target_course_id'],)).fetchone()
            assert new['user_id']==bundle['owner'] and new['name']==original[row['source_course_id']]['name']
        assert db.execute('SELECT user_id FROM old_course_history').fetchone()[0]==bundle['legacy']
        assert db.execute('SELECT course_id FROM old_course_history').fetchone()[0] in original
    visible=bundle['client'].get('/api/v2/documents').json()
    assert {row['course'] for row in visible}=={'General Workspace','Enterprise Networks'}
    restored_chat=bundle['client'].get(f"/api/v2/chat/sessions/{bundle['chat']['id']}")
    assert restored_chat.status_code==200 and len(restored_chat.json()['messages'])==2
    assert restored_chat.json()['course_id']==plan['chats'][0]['proposed_workspace_id']
    assert {s['document_id'] for s in rag.retrieve(bundle['owner'],restored_chat.json()['course_id'],
        'xylem water',[d['id'] for d in bundle['documents']],False)[0]}=={d['id'] for d in bundle['documents']}


def test_preserve_plan_is_stale_if_proposed_course_ids_are_taken(bundle):
    prepare_course_groups(bundle);plan=plan_for(bundle,course_mode='preserve')
    with core.connect() as db:
        db.execute('INSERT INTO courses(id,user_id,name,tag,icon,created_at) VALUES(?,?,?,?,?,?)',
            (plan['course_changes'][0]['target_course_id'],bundle['owner'],'New real work','SYSTEM','',core.stamp()))
    with pytest.raises(recovery.RecoveryError,match='stale'):apply(bundle,plan)
    assert original_owner(bundle)==[bundle['legacy']]*2


def test_preserve_course_creation_rolls_back_when_document_update_fails(bundle):
    original=prepare_course_groups(bundle);plan=plan_for(bundle,course_mode='preserve')
    did=bundle['documents'][1]['id']
    with core.connect() as db:
        db.execute(f'''CREATE TRIGGER preserve_failure BEFORE UPDATE OF user_id ON documents
            WHEN OLD.id={did} BEGIN SELECT RAISE(ABORT,'synthetic failure'); END''')
    with pytest.raises(recovery.RecoveryError):apply(bundle,plan)
    with core.connect() as db:assert {row['id'] for row in db.execute('SELECT id FROM courses')}==set(original)
    assert original_owner(bundle)==[bundle['legacy']]*2


def test_course_preserving_metadata_rollback_procedure(bundle):
    original=prepare_course_groups(bundle);plan=plan_for(bundle,course_mode='preserve')
    files=file_manifest(bundle['uploads']);apply(bundle,plan)
    # Rehearse the documented controlled post-commit undo using only disposable
    # metadata. A real undo requires its own approval and a fresh drift review.
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        event=db.execute('SELECT * FROM library_recovery_events WHERE plan_digest=?',(plan['plan_digest'],)).fetchone()
        saved=json.loads(event['original_mapping'])
        for row in saved['post_documents']:
            actual=db.execute('SELECT user_id,course_id FROM documents WHERE id=?',(row['id'],)).fetchone()
            assert (actual['user_id'],actual['course_id'])==(row['owner_id'],row['workspace_id'])
        for row in saved['post_chats']:
            actual=db.execute('SELECT user_id,course_id,version FROM chat_sessions WHERE id=?',(row['id'],)).fetchone()
            assert tuple(actual)==(row['owner_id'],row['workspace_id'],row['version'])
        for row in saved['documents']:
            db.execute('UPDATE documents SET user_id=?,course_id=? WHERE id=?',(row['owner_id'],row['workspace_id'],row['id']))
        for row in saved['chats']:
            db.execute('UPDATE chat_sessions SET user_id=?,course_id=?,version=version+1,lease=NULL,lease_until=0 WHERE id=?',
                (row['owner_id'],row['workspace_id'],row['id']))
        for row in saved['created_courses']:
            actual=dict(db.execute('SELECT * FROM courses WHERE id=?',(row['id'],)).fetchone())
            assert recovery.digest(actual)==row['row_fingerprint']
            for table in recovery.tables(db):
                columns={r['name'] for r in db.execute(f'PRAGMA table_info("{table}")')}
                if 'course_id' in columns:
                    assert db.execute(f'SELECT COUNT(*) FROM "{table}" WHERE course_id=?',(row['id'],)).fetchone()[0]==0
            db.execute('DELETE FROM courses WHERE id=?',(row['id'],))
        # Keep the forward audit; never erase evidence of the recovery.
        assert db.execute('SELECT COUNT(*) FROM library_recovery_events').fetchone()[0]==1
    assert file_manifest(bundle['uploads'])==files
    assert original_owner(bundle)==[bundle['legacy']]*2
    assert bundle['client'].get('/api/v2/documents').json()==[]
    assert len(chat.view(bundle['legacy'],bundle['chat']['id'])['messages'])==2
    with core.connect() as db:assert {row['id'] for row in db.execute('SELECT id FROM courses')}==set(original)


@pytest.fixture
def committed_recovery(bundle):
    """Original execution evidence, including the incident's integer-zero defect."""
    plan=plan_for(bundle,course_mode='preserve')
    with core.connect() as db:
        original={table:[dict(row) for row in db.execute('SELECT * FROM "'+table+'" ORDER BY rowid')]
                  for table in recovery.tables(db)}
    # Build the old faulty expectation independently from the corrected verifier.
    expected=copy.deepcopy(original)
    docs={row['id']:row for row in plan['documents']};chats={row['id']:row for row in plan['chats']}
    for row in expected['documents']:
        if row['id'] in docs:row.update(user_id=bundle['owner'],course_id=docs[row['id']]['proposed_workspace_id'])
    for row in expected['chat_sessions']:
        if row['id'] in chats:
            row.update(user_id=bundle['owner'],course_id=chats[row['id']]['proposed_workspace_id'],
                       version=row['version']+1,lease=None,lease_until=0)
    expected['courses'].extend({'id':c['target_course_id'],'user_id':bundle['owner'],'name':c['name'],
        'tag':c['tag'],'icon':c['icon'],'created_at':c['original_created_at']} for c in plan['course_changes'])
    started=datetime.now(timezone.utc).isoformat()
    result=apply(bundle,plan)
    evidence={'approval_digest':plan['plan_digest'],'apply_result':result,'started_at':started,
        'before_table_manifests':{t:{'count':len(rows),'sha256':recovery.digest(rows)} for t,rows in original.items()},
        'expected_after_table_manifests':{t:{'count':len(rows),'sha256':recovery.digest(rows)} for t,rows in expected.items()}}
    return bundle,plan,evidence


def test_verifier_real_zero_matches_sqlite_roundtrip_without_normalizing_other_types(committed_recovery):
    bundle,plan,evidence=committed_recovery
    with core.connect() as db:
        value=db.execute('SELECT lease_until,typeof(lease_until) FROM chat_sessions WHERE id=?',
                         (bundle['chat']['id'],)).fetchone()
    assert type(value[0]) is float and value[0]==0.0 and value[1]=='real'
    assert recovery.digest({'value':0})!=recovery.digest({'value':0.0})
    result=verifier.verify_recovery(bundle['database'],bundle['uploads'],plan,evidence)
    comparison=result['table_comparisons']['chat_sessions']
    assert comparison['expected']==comparison['actual']
    assert comparison['expected']!=evidence['expected_after_table_manifests']['chat_sessions']
    assert result['matches_approved_transformation'] and result['legacy_failed_expectation_reproduced']
    row=verifier.expected_chat_row({'version':2,'document_ids':'[1]'},plan['chats'][0],bundle['owner'])
    assert type(row['lease_until']) is float and type(row['version']) is int and type(row['course_id']) is int
    assert row['document_ids']=='[1]'
    changed=dict(row,version=float(row['version']))
    assert recovery.digest(row)!=recovery.digest(changed)


@pytest.mark.parametrize('mutation',[
    "UPDATE chat_sessions SET title='Changed synthetic history'",
    "UPDATE chat_sessions SET version=version+0.5",
    "UPDATE chat_sessions SET lease_until=0.25",
    "UPDATE documents SET status_message='Unapproved edit'",
    "UPDATE chat_messages SET content=content||' tampered'",
    "DELETE FROM embeddings",
    "ALTER TABLE chat_sessions ADD COLUMN unexpected_column TEXT",
])
def test_verifier_rejects_other_field_type_content_or_column_changes(committed_recovery,mutation):
    bundle,plan,evidence=committed_recovery
    with core.connect() as db:db.execute(mutation)
    with pytest.raises(verifier.VerificationError):
        verifier.verify_recovery(bundle['database'],bundle['uploads'],plan,evidence)


def test_verifier_cannot_write_or_reapply_and_preserves_database_bytes(committed_recovery,monkeypatch):
    bundle,plan,evidence=committed_recovery
    before=bundle['database'].read_bytes();files=file_manifest(bundle['uploads'])
    def forbidden(*args,**kwargs):raise AssertionError('The read-only verifier called the migration')
    monkeypatch.setattr(recovery,'apply_plan',forbidden)
    read_rows=verifier._table_rows
    def guarded_rows(db,table):
        with pytest.raises(sqlite3.DatabaseError):
            db.execute('UPDATE chat_sessions SET lease_until=0.0')
        return read_rows(db,table)
    monkeypatch.setattr(verifier,'_table_rows',guarded_rows)
    result=verifier.verify_recovery(bundle['database'],bundle['uploads'],plan,evidence)
    assert result['read_only']
    assert bundle['database'].read_bytes()==before and file_manifest(bundle['uploads'])==files


def test_verifier_detects_a_concurrent_wal_commit(committed_recovery,monkeypatch):
    bundle,plan,evidence=committed_recovery
    with closing(sqlite3.connect(bundle['database'])) as writer:
        assert writer.execute('PRAGMA journal_mode=WAL').fetchone()[0]=='wal'
        read_rows=verifier._table_rows;changed=False
        def concurrent_rows(db,table):
            nonlocal changed
            rows=read_rows(db,table)
            if not changed:
                writer.execute("UPDATE chat_sessions SET title='Concurrent synthetic edit'")
                writer.commit();changed=True
            return rows
        monkeypatch.setattr(verifier,'_table_rows',concurrent_rows)
        with pytest.raises(verifier.VerificationError,match='concurrent writer'):
            verifier.verify_recovery(bundle['database'],bundle['uploads'],plan,evidence)
        assert changed
