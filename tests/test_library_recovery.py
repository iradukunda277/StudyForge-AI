"""Recovery and owner-isolation checks run exclusively in disposable databases."""
import copy
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studyforge import auth, chat, core, library_recovery as recovery, providers, rag
from studyforge.server import app
from tests.helpers import register_browser, text_pdf
from tools import recover_library as cli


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
