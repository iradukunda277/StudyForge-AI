"""Read-only verification of an already committed Library recovery.

Never starts the app or calls the migration. Every original column participates
in type-sensitive JSON hashes; only the expected REAL lease value is corrected.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sqlite3

from . import library_recovery as recovery


class VerificationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def manifest(rows):
    return {'count': len(rows), 'sha256': recovery.digest(rows)}


def expected_chat_row(original, item, target):
    expected = dict(original)
    expected.update(user_id=target, course_id=item['proposed_workspace_id'],
                    version=item['version'] + 1, lease=None, lease_until=0.0)
    return expected


def _table_rows(db, table):
    name = '"' + table.replace('"', '""') + '"'
    return [dict(row) for row in db.execute('SELECT * FROM ' + name + ' ORDER BY rowid')]


def _readonly_authorizer(action, arg1, arg2, database, source):
    # An allowlist makes a future accidental write fail even before query_only
    # and the mode=ro connection enforce the same boundary.
    if action in {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                  sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_RECURSIVE}:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        if arg1.lower() == 'table_info':
            return sqlite3.SQLITE_OK
        if arg1.lower() in {'query_only', 'journal_mode', 'data_version', 'user_version',
                            'integrity_check', 'foreign_key_check'} and arg2 is None:
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def verify_recovery(database, uploads, plan, execution, *, review=None):
    """Compare a single read snapshot with the exact approved transformation.

    The old rows are reconstructed only by reversing approved owner/course/version
    changes and removing planned course inserts. Their COMPLETE hashes must match
    the recorded pre-migration hashes before deriving expected post-migration rows.
    Actual values are never cast or normalized to make comparisons pass.
    """
    body = {key: value for key, value in plan.items() if key != 'plan_digest'}
    require(recovery.digest(body) == plan['plan_digest'] == execution['approval_digest'],
            'The plan or recorded approval digest differs.')
    require(Path(database).resolve() == Path(plan['database']).resolve()
            and Path(uploads).resolve() == Path(plan['uploads']).resolve(),
            'Database or upload paths differ from the approved plan.')
    stat = Path(database).stat()
    require([stat.st_dev, stat.st_ino] == plan['database_identity'],
            'Database identity differs from the approved database.')
    require(execution['apply_result']['plan_digest'] == plan['plan_digest']
            and execution['apply_result']['target_account_id'] == plan['spec']['target_account_id'],
            'The committed execution does not match the approved plan.')
    if review is not None:
        require(review['plan_digest'] == plan['plan_digest'], 'The file review belongs to another plan.')
    with recovery.existing_database(database) as db:
        db.set_authorizer(_readonly_authorizer)
        db.execute('BEGIN')
        db.execute('SELECT COUNT(*) FROM sqlite_master').fetchone()  # Pin the read snapshot.
        version = db.execute('PRAGMA data_version').fetchone()[0]
        require(db.execute('PRAGMA query_only').fetchone()[0] == 1, 'Read-only enforcement is missing.')
        result = _verify_snapshot(db, plan, execution, uploads, review)
        journal_mode = db.execute('PRAGMA journal_mode').fetchone()[0]
        # End a read transaction only: this cannot undo committed migration data.
        db.rollback()
        require(db.execute('PRAGMA data_version').fetchone()[0] == version,
                'A concurrent writer changed the database during verification; retry read-only verification.')
    return {**result, 'read_only': True, 'journal_mode': journal_mode,
            'consistent_snapshot': True, 'concurrent_commit_detected': False,
            'authenticated_ui_verified': False}


def _verify_snapshot(db, plan, execution, uploads, review):
    require(db.execute('PRAGMA user_version').fetchone()[0] == plan['schema_version'],
            'Database schema version differs.')
    require([row[0] for row in db.execute('PRAGMA integrity_check')] == ['ok'],
            'Database integrity check failed.')
    require(not list(db.execute('PRAGMA foreign_key_check')), 'Foreign-key verification failed.')
    before_hashes = execution['before_table_manifests']
    recorded_after = execution['expected_after_table_manifests']
    require(set(before_hashes) == set(recorded_after), 'Execution table manifests disagree.')
    require(recovery.tables(db) == set(before_hashes) | {'library_recovery_events'},
            'Unexpected missing or added database tables.')
    require(not list(db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")),
            'Unexpected database triggers.')
    columns = {row['name']: row for row in db.execute('PRAGMA table_info(chat_sessions)')}
    require(columns['lease_until']['type'].upper() == 'REAL', 'lease_until must retain its REAL schema type.')
    target = plan['spec']['target_account_id']
    documents = {item['id']: item for item in plan['documents']}
    chats = {item['id']: item for item in plan['chats']}
    course_ids = {item['target_course_id'] for item in plan['course_changes']}
    require({row[0] for row in db.execute('SELECT id FROM documents WHERE user_id=?', (target,))} == set(documents),
            'The destination Library differs from the approved scope.')
    require({row[0] for row in db.execute('SELECT id FROM chat_sessions WHERE user_id=?', (target,))} == set(chats),
            'Destination conversations differ from the approved scope.')
    current = {table: _table_rows(db, table) for table in sorted(before_hashes)}
    original = {table: [dict(row) for row in rows] for table, rows in current.items()}
    for row in original['documents']:
        if row['id'] in documents:
            item = documents[row['id']]
            row.update(user_id=item['owner_id'], course_id=item['workspace_id'])
    for row in original['chat_sessions']:
        if row['id'] in chats:
            item = chats[row['id']]
            row.update(user_id=item['owner_id'], course_id=item['workspace_id'], version=item['version'])
            require(recovery.digest(row) == item['row_fingerprint'],
                    'An original conversation field differs from its approved fingerprint.')
    original['courses'] = [row for row in original['courses'] if row['id'] not in course_ids]
    for table, rows in original.items():
        require(manifest(rows) == before_hashes[table], 'Original row evidence differs in table ' + table + '.')
    expected = {table: [dict(row) for row in rows] for table, rows in original.items()}
    for row in expected['documents']:
        if row['id'] in documents:
            row.update(user_id=target, course_id=documents[row['id']]['proposed_workspace_id'])
    expected['chat_sessions'] = [expected_chat_row(row, chats[row['id']], target)
        if row['id'] in chats else row for row in expected['chat_sessions']]
    expected['courses'].extend({'id': item['target_course_id'], 'user_id': target,
        'name': item['name'], 'tag': item['tag'], 'icon': item['icon'],
        'created_at': item['original_created_at']} for item in plan['course_changes'])
    legacy_rows = [dict(row) for row in expected['chat_sessions']]
    for row in legacy_rows:
        if row['id'] in chats:
            row['lease_until'] = 0  # Reproduce, never silently rewrite, the saved failed expectation.
    legacy_hashes = {table: manifest(legacy_rows if table == 'chat_sessions' else rows)
                     for table, rows in expected.items()}
    require(legacy_hashes == recorded_after, 'The recorded expected transformation is not reproduced exactly.')
    comparisons = {}
    for table, rows in expected.items():
        actual = manifest(current[table])
        wanted = manifest(rows)
        require(actual == wanted, 'Strict post-migration row comparison failed in table ' + table + '.')
        comparisons[table] = {'expected': wanted, 'actual': actual, 'matches': True}
    for sid in chats:
        row = db.execute('SELECT lease_until,typeof(lease_until) AS storage_type FROM chat_sessions WHERE id=?', (sid,)).fetchone()
        require(type(row['lease_until']) is float and row['lease_until'] == 0.0 and row['storage_type'] == 'real',
                'A recovered conversation does not have the exact cleared REAL lease value.')
    messages = links = 0
    for item in plan['chats']:
        message_hash = recovery._row_manifest(db.execute('SELECT * FROM chat_messages WHERE session_id=? ORDER BY id', (item['id'],)))
        link_hash = recovery._row_manifest(db.execute('SELECT * FROM chat_documents WHERE session_id=? ORDER BY document_id', (item['id'],)))
        require(message_hash == item['messages'] and link_hash == item['links'], 'Message history or attachment relationships differ.')
        messages += message_hash['count']
        links += link_hash['count']
    ids = plan['spec']['document_ids']
    marks = ','.join('?' for _ in ids)
    content = {
        'pages': recovery._row_manifest(db.execute('SELECT * FROM doc_pages WHERE document_id IN (' + marks + ') ORDER BY id', ids)),
        'chunks': recovery._row_manifest(db.execute('SELECT * FROM chunks WHERE document_id IN (' + marks + ') ORDER BY id', ids)),
        'embeddings': recovery._row_manifest(db.execute('SELECT e.* FROM embeddings e JOIN chunks c ON c.id=e.chunk_id WHERE c.document_id IN (' + marks + ') ORDER BY e.chunk_id,e.model', ids))}
    require(content == plan['content_manifest'], 'Original document content, vectors or associations differ.')
    owners = {row['id']: row['user_id'] for row in current['documents']}
    courses = {row['id']: row for row in current['courses']}
    for row in current['documents'] + current['chat_sessions']:
        require(courses[row['course_id']]['user_id'] == row['user_id'], 'A course ownership boundary differs.')
    for row in current['chat_sessions']:
        refs, errors = recovery._chat_references(db, row)
        require(not errors and all(owners.get(did) == row['user_id'] for did in refs),
                'A chat contains unverifiable or cross-owner document references.')
    for item in plan['documents']:
        row = next(row for row in current['documents'] if row['id'] == item['id'])
        require(recovery._file_state(row, uploads) == item['file'], 'An approved PDF fingerprint differs.')
    all_uploads = None
    if review is not None:
        upload_root = Path(uploads).resolve()
        wanted_files = {Path(name).name: state for name, state in review['real_file_fingerprints'].items()
                        if Path(name).suffix.lower() == '.pdf'}
        require({p.name for p in upload_root.iterdir() if p.is_file()} == set(wanted_files),
                'Original upload directory membership differs.')
        for name, state in wanted_files.items():
            found = recovery._file_state({'stored_name': name, 'file_hash': state['sha256']}, uploads)
            require(found['present'] and found['checksum_matches'] is True and found['bytes'] == state['bytes'],
                    'An original PDF byte fingerprint differs.')
        all_uploads = len(wanted_files)
    audit = _verify_audit(db, plan, execution, courses)
    return {'status': 'verified', 'matches_approved_transformation': True,
        'plan_digest': plan['plan_digest'], 'event_id': audit['id'],
        'strict_comparison': 'Every column and its JSON value type; no actual values normalized or excluded.',
        'corrected_expected_field': {'table': 'chat_sessions', 'field': 'lease_until', 'value': 0.0,
                                     'python_type': 'float', 'sqlite_type': 'real'},
        'legacy_failed_expectation_reproduced': True, 'table_comparisons': comparisons,
        'counts': {'documents': len(documents), 'conversations': len(chats), 'messages': messages,
                   'attachment_links': links, 'pages': content['pages']['count'],
                   'chunks': content['chunks']['count'],
                   'embeddings': content['embeddings']['count'], 'original_pdf_files': all_uploads},
        'all_original_content_tables_preserved': True, 'unselected_records_preserved': True,
        'cross_owner_references': 0, 'integrity_check': 'ok', 'foreign_key_violations': 0}


def _verify_audit(db, plan, execution, courses):
    rows = _table_rows(db, 'library_recovery_events')
    require(len(rows) == 1, 'Expected exactly one recovery audit event.')
    row = rows[0]
    expected_columns = {'id', 'plan_digest', 'source_owners', 'target_account', 'document_ids',
                        'chat_ids', 'owner_attestation', 'applied_at', 'original_mapping'}
    require(set(row) == expected_columns, 'Recovery audit columns differ.')
    require(row['id'] == execution['apply_result']['event_id'] and row['plan_digest'] == plan['plan_digest']
            and row['target_account'] == plan['spec']['target_account_id']
            and row['owner_attestation'] == 'owner-confirmed-exact-mapping', 'Recovery audit identity differs.')
    for field, wanted in [('source_owners', plan['spec']['source_owner_ids']),
                          ('document_ids', plan['spec']['document_ids']),
                          ('chat_ids', [item['id'] for item in plan['chats']])]:
        require(row[field] == recovery.canonical(wanted), 'Recovery audit scope serialization differs.')
    mapping = {kind: [{'id': item['id'], 'owner_id': item['owner_id'], 'workspace_id': item['workspace_id']}
                     for item in plan[kind]] for kind in ('documents', 'chats')}
    mapping['created_courses'] = [{'id': c['target_course_id'], 'row_fingerprint': recovery.digest(courses[c['target_course_id']])}
                                  for c in plan['course_changes']]
    target = plan['spec']['target_account_id']
    mapping['post_documents'] = [{'id': item['id'], 'owner_id': target, 'workspace_id': item['proposed_workspace_id']}
                                  for item in plan['documents']]
    mapping['post_chats'] = [{'id': item['id'], 'owner_id': target, 'workspace_id': item['proposed_workspace_id'],
                            'version': item['version'] + 1} for item in plan['chats']]
    require(row['original_mapping'] == recovery.canonical(mapping), 'Recovery audit mapping differs.')
    require(type(row['applied_at']) is str, 'Audit timestamp has the wrong type.')
    try:
        applied = datetime.fromisoformat(row['applied_at'])
        started = datetime.fromisoformat(execution['started_at'])
        require(applied.tzinfo is not None and started <= applied, 'Audit timestamp is outside the execution interval.')
    except (ValueError, TypeError):
        raise VerificationError('Recovery audit timestamp is invalid.') from None
    return row
