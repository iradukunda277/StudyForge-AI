"""Offline operator recovery with read-only plans and explicit, scoped approval.

No web route imports this module. A plan establishes structural eligibility, not
the human owner's identity. Only an operator who has verified the owner's claim
may attest and apply its exact digest. No PDF bytes or vectors are copied.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class RecoveryError(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


@contextmanager
def existing_database(path, *, writable=False):
    path=Path(path).resolve()
    if not path.is_file():
        raise RecoveryError('The existing database was not found; no database was created.')
    db=sqlite3.connect(path.as_uri()+('?mode=rw' if writable else '?mode=ro'),uri=True,timeout=20)
    db.row_factory=sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys=ON')
        if not writable:db.execute('PRAGMA query_only=ON')
        yield db
    finally:db.close()


def tables(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _account_rows(db):
    if 'accounts' not in tables(db):return []
    return [dict(row) for row in db.execute('SELECT user_id,email,disabled,created_at FROM accounts ORDER BY user_id')]


def _mask_email(email):
    local,_,domain=email.partition('@')
    return local[:1]+'***@'+domain


def _documents(db):
    columns={row['name'] for row in db.execute('PRAGMA table_info(documents)')}
    checksum='file_hash' if 'file_hash' in columns else "'' AS file_hash"
    return [dict(row) for row in db.execute(f'''SELECT id,user_id,course_id,filename,filetype,
        stored_name,pages,char_count,created_at,{checksum} FROM documents ORDER BY id''')]


def _file_state(row, uploads):
    root=Path(uploads).resolve()
    path=root/row['stored_name']
    state={'present':False,'safe_path':False,'sha256':None,'bytes':None,'checksum_matches':None}
    try:
        resolved=path.resolve()
        if path.is_symlink() or resolved.parent!=root:
            state['error']='unsafe_path';return state
        state['safe_path']=True
        if not resolved.is_file():state['error']='missing';return state
        before=resolved.stat()
        h=hashlib.sha256()
        with resolved.open('rb') as stream:
            for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
        after=resolved.stat()
        if (before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns):
            state['error']='changed_during_read';return state
        state.update(present=True,sha256=h.hexdigest(),bytes=before.st_size)
        if row['file_hash']:state['checksum_matches']=h.hexdigest()==row['file_hash']
        return state
    except OSError:
        state['error']='unreadable';return state


def _safe_document(row, uploads):
    return {'id':row['id'],'owner_id':row['user_id'],'workspace_id':row['course_id'],
            'type':row['filetype'],'pages':row['pages'],'characters':row['char_count'],
            'created_at':row['created_at'],'filename_digest':digest(row['filename']),
            'stored_name_digest':digest(row['stored_name']),'recorded_file_hash':row['file_hash'],
            'file':_file_state(row,uploads)}


def _row_manifest(rows):
    h=hashlib.sha256();count=0
    for row in rows:
        h.update(canonical(tuple(row)).encode('utf-8'));h.update(b'\n');count+=1
    return {'count':count,'sha256':h.hexdigest()}


def inventory(database, uploads, *, include_filenames=False):
    """Return metadata only. Names require an explicit operator opt-in."""
    with existing_database(database) as db:
        db.execute('BEGIN')
        accounts={row['user_id']:row for row in _account_rows(db)}
        users={row[0] for row in db.execute('SELECT id FROM users')}
        docs=_documents(db);groups={}
        documents=[_safe_document(row,uploads) for row in docs]
        if include_filenames:
            course_names={row['id']:row['name'] for row in db.execute('SELECT id,name FROM courses')}
            for row,item in zip(docs,documents):
                item['original_filename']=row['filename']
                item['course_name']=course_names.get(row['course_id'])
                item['associated_chat_ids']=[r[0] for r in db.execute(
                    'SELECT session_id FROM chat_documents WHERE document_id=? ORDER BY session_id',(row['id'],))]
        for owner in sorted({row['user_id'] for row in docs}|set(accounts)):
            selected=[row for row in docs if row['user_id']==owner]
            public=[_safe_document(row,uploads) for row in selected]
            kind='account' if owner in accounts else ('legacy_guest' if owner in users else 'unlinked_owner')
            group={'owner_id':owner,'kind':kind,'document_ids':[row['id'] for row in selected],
                   'documents':len(selected),'pdfs':sum(row['filetype']=='.pdf' for row in selected),
                   'files_present':sum(row['file']['present'] for row in public),
                   'missing_or_unsafe_files':sum(not row['file']['present'] for row in public),
                   'checksum_mismatches':sum(row['file']['checksum_matches'] is False for row in public),
                   'conversations':db.execute('SELECT COUNT(*) FROM chat_sessions WHERE user_id=?',(owner,)).fetchone()[0],
                   'chunks':db.execute('''SELECT COUNT(*) FROM chunks c JOIN documents d ON d.id=c.document_id
                       WHERE d.user_id=?''',(owner,)).fetchone()[0],
                   'embeddings':db.execute('''SELECT COUNT(*) FROM embeddings e JOIN chunks c ON c.id=e.chunk_id
                       JOIN documents d ON d.id=c.document_id WHERE d.user_id=?''',(owner,)).fetchone()[0]}
            if owner in accounts:
                group.update(email_masked=_mask_email(accounts[owner]['email']),disabled=bool(accounts[owner]['disabled']))
            groups[owner]=group
        upload_root=Path(uploads).resolve()
        files=[p for p in upload_root.iterdir() if p.is_file()] if upload_root.is_dir() else []
        stored={row['stored_name'] for row in docs}
        return {'format_version':1,'database':str(Path(database).resolve()),'uploads':str(upload_root),
                'schema_version':db.execute('PRAGMA user_version').fetchone()[0],
                'totals':{'documents':len(docs),'pdfs':sum(row['filetype']=='.pdf' for row in docs),
                          'account_documents':sum(g['documents'] for g in groups.values() if g['kind']=='account'),
                          'legacy_documents':sum(g['documents'] for g in groups.values() if g['kind']=='legacy_guest'),
                          'unlinked_owner_documents':sum(g['documents'] for g in groups.values() if g['kind']=='unlinked_owner'),
                          'upload_files':len(files),'unreferenced_files':sum(p.name not in stored for p in files)},
                'owners':list(groups.values()),'documents':documents,'filenames_included':include_filenames,
                'ownership_verified':False,'real_ownership_changed':False}


def _ids(values):
    if not isinstance(values,(list,tuple)) or any(type(value) is not int or value<=0 for value in values):
        raise RecoveryError('Document IDs must be explicit positive integers.')
    if len(values)!=len(set(values)):raise RecoveryError('Duplicate document IDs are not allowed.')
    return sorted(values)


def _chat_references(db, row):
    linked={item[0] for item in db.execute('SELECT document_id FROM chat_documents WHERE session_id=?',(row['id'],))}
    refs=set(linked);errors=[]
    def add(value):
        if type(value) is not int or value<=0:raise ValueError()
        refs.add(value)
    def walk(value,depth=0):
        if depth>40:raise ValueError()
        if isinstance(value,dict):
            for key,item in value.items():
                if key=='document_id':add(item)
                elif key=='document_ids':
                    if not isinstance(item,list):raise ValueError()
                    for identifier in item:add(identifier)
                else:walk(item,depth+1)
        elif isinstance(value,list):
            for item in value:walk(item,depth+1)
    try:
        current=json.loads(row['document_ids'])
        if not isinstance(current,list):raise ValueError()
        for identifier in current:add(identifier)
        if set(current)!=linked:errors.append('attachment representations disagree')
        for message in db.execute('SELECT sources,provenance,response,attachments FROM chat_messages WHERE session_id=?',(row['id'],)):
            for field in ('sources','provenance','response'):
                if message[field]:
                    metadata=json.loads(message[field])
                    if not isinstance(metadata,list if field=='sources' else dict):raise ValueError()
                    walk(metadata)
            attached=json.loads(message['attachments'] or '[]')
            if not isinstance(attached,list):raise ValueError()
            for item in attached:
                if not isinstance(item,dict):raise ValueError()
                add(item['id'])
    except (ValueError,TypeError,KeyError,RecursionError):
        errors.append('unverifiable document-reference metadata')
    return refs,errors


def _build_plan(db,database,uploads,source_owner_ids,target_account_id,document_ids,extra_chat_ids,course_mode='rehome'):
    if course_mode not in ('rehome','preserve'):raise RecoveryError('Unsupported course preservation mode.')
    sources=sorted(set(source_owner_ids));ids=_ids(document_ids);extra=sorted(set(extra_chat_ids))
    if not sources or not ids or any(not isinstance(s,str) or not s or len(s)>128 for s in sources):
        raise RecoveryError('Explicit legacy owner IDs and document IDs are required.')
    if any(not isinstance(s,str) or not s or len(s)>128 for s in extra):raise RecoveryError('Invalid chat IDs.')
    accounts={row['user_id']:row for row in _account_rows(db)}
    users={row[0] for row in db.execute('SELECT id FROM users')}
    target=accounts.get(target_account_id)
    if not target or target['disabled']:raise RecoveryError('The explicit destination must be an enabled registered account.')
    if set(sources)&set(accounts):raise RecoveryError('A registered account cannot be treated as a legacy guest.')
    if not set(sources)<=users:raise RecoveryError('A legacy source owner does not exist.')
    docs={row['id']:row for row in _documents(db)}
    if not set(ids)<=docs.keys():raise RecoveryError('A selected document does not exist.')
    if any(docs[i]['user_id'] not in sources for i in ids):
        raise RecoveryError('Selected documents do not all belong to the explicitly confirmed legacy sources.')
    if {docs[i]['user_id'] for i in ids}!=set(sources):
        raise RecoveryError('Each source owner must have an explicitly selected document.')
    courses={row['id']:dict(row) for row in db.execute('SELECT * FROM courses')}
    destination=next((row for _,row in sorted(courses.items()) if row['user_id']==target_account_id and row['tag']=='SYSTEM'),None)
    if not destination:raise RecoveryError('The destination account has no internal workspace; sign in normally first.')
    safe_docs=[_safe_document(docs[i],uploads) for i in ids]
    blocked=[]
    for item in safe_docs:
        if not item['file']['present']:blocked.append(f'Document {item["id"]}: stored file is missing, changed, unreadable or unsafe.')
        if item['file']['checksum_matches'] is False:blocked.append(f'Document {item["id"]}: stored bytes fail the recorded checksum.')
        original=docs[item['id']]
        if courses.get(original['course_id'],{}).get('user_id')!=original['user_id']:
            blocked.append(f'Document {item["id"]}: workspace ownership is inconsistent.')
        if sum(row['stored_name']==original['stored_name'] for row in docs.values())!=1:
            blocked.append(f'Document {item["id"]}: a stored filename is shared by multiple records.')
    chats=[];seen_extra=set()
    for raw in db.execute('SELECT * FROM chat_sessions ORDER BY id'):
        row=dict(raw);refs,errors=_chat_references(db,row)
        wanted=bool(refs&set(ids)) or row['id'] in extra
        if row['id'] in extra:seen_extra.add(row['id'])
        if not wanted:
            if row['user_id'] in sources and errors:
                blocked.append(f'Chat {row["id"]}: source relationship metadata cannot be verified.')
            continue
        if row['user_id'] not in sources:
            blocked.append(f'Chat {row["id"]}: another owner references a selected document.');continue
        if refs-set(ids):blocked.append(f'Chat {row["id"]}: approval must also cover document IDs {sorted(refs-set(ids))}.')
        if errors:blocked.append(f'Chat {row["id"]}: '+', '.join(errors)+'.')
        if courses.get(row['course_id'],{}).get('user_id')!=row['user_id']:
            blocked.append(f'Chat {row["id"]}: workspace ownership is inconsistent.')
        if row['lease_until']>time.time():blocked.append(f'Chat {row["id"]}: a response is still in progress.')
        chats.append({'id':row['id'],'owner_id':row['user_id'],'workspace_id':row['course_id'],
                      'version':row['version'],'referenced_document_ids':sorted(refs),
                      'row_fingerprint':digest(row),
                      'messages':_row_manifest(db.execute('SELECT * FROM chat_messages WHERE session_id=? ORDER BY id',(row['id'],))),
                      'links':_row_manifest(db.execute('SELECT * FROM chat_documents WHERE session_id=? ORDER BY document_id',(row['id'],)))})
    if seen_extra!=set(extra):raise RecoveryError('An explicitly selected chat does not exist.')
    if sum(row['user_id']==target_account_id for row in docs.values())+len(ids)>30:
        blocked.append('Recovery would exceed the account limit of 30 documents.')
    if db.execute('SELECT COUNT(*) FROM chat_sessions WHERE user_id=?',(target_account_id,)).fetchone()[0]+len(chats)>100:
        blocked.append('Recovery would exceed the account limit of 100 conversations.')
    marks=','.join('?' for _ in ids)
    content={
        'pages':_row_manifest(db.execute(f'SELECT * FROM doc_pages WHERE document_id IN ({marks}) ORDER BY id',ids)),
        'chunks':_row_manifest(db.execute(f'SELECT * FROM chunks WHERE document_id IN ({marks}) ORDER BY id',ids)),
        'embeddings':_row_manifest(db.execute(f'''SELECT e.* FROM embeddings e JOIN chunks c ON c.id=e.chunk_id
            WHERE c.document_id IN ({marks}) ORDER BY e.chunk_id,e.model''',ids))}
    source_course_ids=sorted({item['workspace_id'] for item in safe_docs+chats})
    next_course_id=max(courses,default=0)+1
    course_changes=[]
    course_map={identifier:destination['id'] for identifier in source_course_ids}
    if course_mode=='preserve':
        for offset,identifier in enumerate(source_course_ids):
            if identifier not in courses:continue
            original=courses[identifier];new_id=next_course_id+offset
            course_map[identifier]=new_id
            course_changes.append({'source_course_id':identifier,'target_course_id':new_id,
                'source_owner_id':original['user_id'],'target_owner_id':target_account_id,
                'name':original['name'],'tag':original['tag'],'icon':original['icon'],
                'original_created_at':original['created_at'],'source_fingerprint':digest(original),
                'action':'create_target_owned_course_metadata'})
    for item in safe_docs+chats:
        item['proposed_owner_id']=target_account_id
        item['proposed_workspace_id']=course_map.get(item['workspace_id'])
    db_path=Path(database).resolve();stat=db_path.stat()
    body={'format_version':1,'operation':'offline_legacy_library_recovery',
          'database':str(db_path),'database_identity':[stat.st_dev,stat.st_ino],
          'schema_version':db.execute('PRAGMA user_version').fetchone()[0],
          'uploads':str(Path(uploads).resolve()),
          'spec':{'source_owner_ids':sources,'target_account_id':target_account_id,'document_ids':ids,'extra_chat_ids':extra,'course_mode':course_mode},
          'destination':{'account_id':target_account_id,'email_masked':_mask_email(target['email']),
                         'account_fingerprint':digest(target),'workspace_id':destination['id'],
                         'workspace_fingerprint':digest(destination)},
          'documents':safe_docs,'chats':chats,'content_manifest':content,'course_changes':course_changes,
          'source_workspaces':[{'id':identifier,'owner_id':courses[identifier]['user_id'],
              'fingerprint':digest(courses[identifier])} for identifier in sorted(
                  {item['workspace_id'] for item in safe_docs+chats}) if identifier in courses],
          'eligible':not blocked,'blocked_reasons':sorted(set(blocked)),
          'approval_required':True,'ownership_verified':False,
          'approval_policy':'An operator must verify the human owner and attest the exact sources, document IDs, related chats and destination before applying.'}
    return {**body,'plan_digest':digest(body)}


def build_plan(database,uploads,*,source_owner_ids,target_account_id,document_ids,extra_chat_ids=(),course_mode='rehome'):
    with existing_database(database) as db:
        db.execute('BEGIN')
        return _build_plan(db,database,uploads,source_owner_ids,target_account_id,document_ids,extra_chat_ids,course_mode)


def apply_plan(database,uploads,plan,*,approved_digest,confirmed_source_owners,confirmed_target_account,owner_attestation,
               expected_database_sha256=None):
    """Operator-only write boundary. Never invoke against real data without approval."""
    if not isinstance(plan,dict) or plan.get('format_version')!=1:raise RecoveryError('Unsupported recovery plan.')
    body={key:value for key,value in plan.items() if key!='plan_digest'}
    if digest(body)!=plan.get('plan_digest') or approved_digest!=plan.get('plan_digest'):
        raise RecoveryError('The reviewed plan digest must be explicitly approved and unmodified.')
    spec=plan['spec']
    if (sorted(set(confirmed_source_owners))!=spec['source_owner_ids']
            or confirmed_target_account!=spec['target_account_id']):
        raise RecoveryError('Confirmed source owners and destination do not match the reviewed mapping.')
    if owner_attestation!='owner-confirmed-exact-mapping':
        raise RecoveryError('An operator must first verify and record owner confirmation of the exact mapping.')
    if not plan['eligible']:raise RecoveryError('The dry run is blocked; no recovery may be applied.')
    with existing_database(database,writable=True) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            if expected_database_sha256 is not None:
                if (not isinstance(expected_database_sha256,str) or len(expected_database_sha256)!=64
                        or any(c not in '0123456789abcdef' for c in expected_database_sha256)):
                    raise RecoveryError('A valid reviewed whole-database SHA-256 is required.')
                # The reserved write lock prevents another SQLite writer changing
                # even unrelated records between this byte check and our updates.
                # Main-file hashes alone cannot establish the state of a WAL database.
                if db.execute('PRAGMA journal_mode').fetchone()[0]=='wal':
                    raise RecoveryError('Whole-database byte verification cannot use WAL mode.')
                database_hash=hashlib.sha256()
                with Path(database).open('rb') as stream:
                    for block in iter(lambda:stream.read(1024*1024),b''):database_hash.update(block)
                if database_hash.hexdigest()!=expected_database_sha256:
                    raise RecoveryError('The live database differs from the reviewed whole-database fingerprint; recovery was aborted.')
            current=_build_plan(db,database,uploads,**spec)
            if current['plan_digest']!=plan['plan_digest']:
                raise RecoveryError('The recovery plan is stale. Produce and approve a new dry run.')
            target=spec['target_account_id']
            for course in plan['course_changes']:
                db.execute('INSERT INTO courses(id,user_id,name,tag,icon,created_at) VALUES(?,?,?,?,?,?)',
                    (course['target_course_id'],target,course['name'],course['tag'],course['icon'],course['original_created_at']))
            for item in plan['documents']:
                changed=db.execute('''UPDATE documents SET user_id=?,course_id=?
                    WHERE id=? AND user_id=? AND course_id=?''',
                    (target,item['proposed_workspace_id'],item['id'],item['owner_id'],item['workspace_id'])).rowcount
                if changed!=1:raise RecoveryError('Document ownership changed; recovery was rolled back.')
            for item in plan['chats']:
                changed=db.execute('''UPDATE chat_sessions SET user_id=?,course_id=?,version=version+1,
                    lease=NULL,lease_until=0 WHERE id=? AND user_id=? AND course_id=? AND version=?''',
                    (target,item['proposed_workspace_id'],item['id'],item['owner_id'],item['workspace_id'],item['version'])).rowcount
                if changed!=1:raise RecoveryError('Conversation ownership changed; recovery was rolled back.')
            db.execute('''CREATE TABLE IF NOT EXISTS library_recovery_events(
                id TEXT PRIMARY KEY, plan_digest TEXT NOT NULL UNIQUE, source_owners TEXT NOT NULL,
                target_account TEXT NOT NULL, document_ids TEXT NOT NULL, chat_ids TEXT NOT NULL,
                owner_attestation TEXT NOT NULL, applied_at TEXT NOT NULL, original_mapping TEXT NOT NULL)''')
            event_id=uuid.uuid4().hex
            original_mapping={kind:[{'id':item['id'],'owner_id':item['owner_id'],'workspace_id':item['workspace_id']}
                for item in plan[kind]] for kind in ('documents','chats')}
            original_mapping['created_courses']=[{'id':course['target_course_id'],
                'row_fingerprint':digest(dict(db.execute('SELECT * FROM courses WHERE id=?',(course['target_course_id'],)).fetchone()))}
                for course in plan['course_changes']]
            original_mapping['post_documents']=[{'id':item['id'],'owner_id':target,'workspace_id':item['proposed_workspace_id']}
                for item in plan['documents']]
            original_mapping['post_chats']=[{'id':item['id'],'owner_id':target,
                'workspace_id':item['proposed_workspace_id'],'version':item['version']+1} for item in plan['chats']]
            db.execute('INSERT INTO library_recovery_events VALUES(?,?,?,?,?,?,?,?,?)',
                       (event_id,approved_digest,canonical(spec['source_owner_ids']),target,
                        canonical(spec['document_ids']),canonical([row['id'] for row in plan['chats']]),
                        owner_attestation,datetime.now(timezone.utc).isoformat(),canonical(original_mapping)))
            # Postconditions checked before commit: every transferred row has the
            # chosen owner/workspace, and all content/vector/message rows are intact.
            marks=','.join('?' for _ in spec['document_ids'])
            for item in plan['documents']:
                row=db.execute('SELECT user_id,course_id FROM documents WHERE id=?',(item['id'],)).fetchone()
                if not row or row['user_id']!=target or row['course_id']!=item['proposed_workspace_id']:
                    raise RecoveryError('Post-recovery document verification failed.')
            manifests={
                'pages':_row_manifest(db.execute(f'SELECT * FROM doc_pages WHERE document_id IN ({marks}) ORDER BY id',spec['document_ids'])),
                'chunks':_row_manifest(db.execute(f'SELECT * FROM chunks WHERE document_id IN ({marks}) ORDER BY id',spec['document_ids'])),
                'embeddings':_row_manifest(db.execute(f'''SELECT e.* FROM embeddings e JOIN chunks c ON c.id=e.chunk_id
                    WHERE c.document_id IN ({marks}) ORDER BY e.chunk_id,e.model''',spec['document_ids']))}
            if manifests!=plan['content_manifest']:raise RecoveryError('Document content or embeddings changed; recovery was rolled back.')
            for item in plan['chats']:
                row=db.execute('SELECT user_id,course_id FROM chat_sessions WHERE id=?',(item['id'],)).fetchone()
                if not row or row['user_id']!=target or row['course_id']!=item['proposed_workspace_id']:
                    raise RecoveryError('Post-recovery conversation verification failed.')
                if _row_manifest(db.execute('SELECT * FROM chat_messages WHERE session_id=? ORDER BY id',(item['id'],)))!=item['messages']:
                    raise RecoveryError('Conversation history changed; recovery was rolled back.')
                if _row_manifest(db.execute('SELECT * FROM chat_documents WHERE session_id=? ORDER BY document_id',(item['id'],)))!=item['links']:
                    raise RecoveryError('Attachment links changed; recovery was rolled back.')
            for item in plan['documents']:
                row=db.execute('SELECT * FROM documents WHERE id=?',(item['id'],)).fetchone()
                if _file_state(row,uploads)!=item['file']:raise RecoveryError('Stored file changed; recovery was rolled back.')
            for course in plan['source_workspaces']:
                row=db.execute('SELECT * FROM courses WHERE id=?',(course['id'],)).fetchone()
                if not row or digest(dict(row))!=course['fingerprint']:
                    raise RecoveryError('An original course changed; recovery was rolled back.')
            db.commit()
            return {'status':'applied','event_id':event_id,'documents':len(plan['documents']),
                    'conversations':len(plan['chats']),'files_copied':0,'embeddings_copied':0,
                    'course_metadata_created':len(plan['course_changes']),
                    'plan_digest':approved_digest,'target_account_id':target,
                    'owner_verification':'operator_attestation','authenticated_library_verified':False}
        except RecoveryError:
            db.rollback();raise
        except sqlite3.Error:
            db.rollback()
            raise RecoveryError('Recovery transaction failed; no ownership changes were committed.') from None
        except Exception:
            db.rollback();raise
