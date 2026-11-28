"""Approval-gated, owner-scoped semantic embedding migration.

Importing this module is inert. Network calls and SQLite writes occur only through
``apply_approved_plan`` after the caller supplies the reviewed plan digest and
explicit production confirmations.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from pathlib import Path


TARGET_MODEL = 'nvidia/nemotron-3.5-embed-1b'
TARGET_DIMENSIONS = 2048
EXPECTED_HISTORICAL_ROWS = 521


class EmbeddingMigrationError(RuntimeError):
    pass


class _Connection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def _connect(database, *, writable=False):
    path = Path(database).resolve()
    if not path.is_file():
        raise EmbeddingMigrationError('The existing database was not found; refusing to create one.')
    mode = 'rw' if writable else 'ro'
    db = sqlite3.connect(path.as_uri() + f'?mode={mode}', uri=True, timeout=30, factory=_Connection)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    if not writable:
        db.execute('PRAGMA query_only=ON')
    return db


def _table_manifest(db, table):
    columns = [row['name'] for row in db.execute(f'PRAGMA table_info("{table}")')]
    rows = [[row[column] for column in columns] for row in db.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
    return {'count': len(rows), 'sha256': digest({'columns': columns, 'rows': rows})}


def _non_embedding_manifests(db):
    tables = [row['name'] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name<>'embeddings' ORDER BY name"
    )]
    return {table: _table_manifest(db, table) for table in tables}


def _embedding_rows(db, namespace=None, *, exclude=False):
    operator = '<>' if exclude else '='
    return [dict(row) for row in db.execute(
        f'SELECT chunk_id,model,dimensions,vector FROM embeddings WHERE model {operator} ? ORDER BY chunk_id,model',
        (namespace,),
    )]


def _embedding_manifest(rows):
    return {'count': len(rows), 'sha256': digest(rows)}


def _valid_vector(value, dimensions):
    try:
        vector = json.loads(value) if isinstance(value, str) else value
        if not isinstance(vector, list) or len(vector) != dimensions:
            return False
        if any(isinstance(item, bool) or not isinstance(item, (float, int)) or not math.isfinite(item)
               for item in vector):
            return False
        norm = math.sqrt(sum(item * item for item in vector))
        return math.isfinite(norm) and abs(norm - 1.0) <= 1e-5
    except (TypeError, ValueError, json.JSONDecodeError):
        return False


def _file_state(uploads, row):
    root = Path(uploads).resolve()
    path = (root / row['stored_name']).resolve()
    if path.parent != root or not path.is_file():
        raise EmbeddingMigrationError('An approved PDF file is missing or outside private storage.')
    value = hashlib.sha256(path.read_bytes()).hexdigest()
    if row['file_hash'] and value != row['file_hash']:
        raise EmbeddingMigrationError('An approved PDF byte fingerprint differs from its database record.')
    return {'document_id': row['id'], 'sha256': value, 'bytes': path.stat().st_size}


def _validate_plan(plan, approved_digest, confirmed_owner):
    if digest(plan) != approved_digest:
        raise EmbeddingMigrationError('The migration plan digest does not match the approved digest.')
    profile = plan.get('target_profile') or {}
    expected = {
        'model': TARGET_MODEL,
        'dimensions': TARGET_DIMENSIONS,
        'index_input_type': 'passage',
        'search_input_type': 'query',
        'encoding_format': 'float',
        'truncate': 'END',
    }
    if any(profile.get(key) != value for key, value in expected.items()):
        raise EmbeddingMigrationError('The approved target embedding profile is not the supported NVIDIA profile.')
    namespace = profile.get('namespace')
    if not isinstance(namespace, str) or TARGET_MODEL not in namespace or ':2048:passage-query-v1' not in namespace:
        raise EmbeddingMigrationError('The approved target namespace is invalid.')
    if plan.get('source_owner_account_id') != confirmed_owner:
        raise EmbeddingMigrationError('The confirmed owner does not match the reviewed plan.')
    chunks = plan.get('source_chunks')
    documents = plan.get('documents')
    if not isinstance(chunks, list) or len(chunks) != 287 or plan.get('expected_new_vector_inserts') != 287:
        raise EmbeddingMigrationError('The reviewed plan must contain exactly 287 source chunks.')
    if not isinstance(documents, list) or {item.get('id') for item in documents} != {1, 2, 3, 5, 8, 9, 15}:
        raise EmbeddingMigrationError('The reviewed document scope differs from the approved seven PDFs.')
    ids = [item.get('id') for item in chunks]
    if any(not isinstance(item, int) for item in ids) or len(set(ids)) != len(ids):
        raise EmbeddingMigrationError('The source chunk identities are invalid or duplicated.')
    return profile


def _source_snapshot(db, uploads, plan, owner):
    account = db.execute('SELECT disabled FROM accounts WHERE user_id=?', (owner,)).fetchone()
    if not account or account['disabled']:
        raise EmbeddingMigrationError('The approved destination is not an active authenticated account.')
    planned_documents = {item['id']: item['chunks'] for item in plan['documents']}
    marks = ','.join('?' for _ in planned_documents)
    documents = [dict(row) for row in db.execute(
        f'''SELECT id,user_id,stored_name,file_hash FROM documents
            WHERE id IN ({marks}) ORDER BY id''', tuple(planned_documents)
    )]
    if len(documents) != len(planned_documents) or any(row['user_id'] != owner for row in documents):
        raise EmbeddingMigrationError('Approved document ownership no longer matches the reviewed plan.')
    counts = {row['document_id']: row['count'] for row in db.execute(
        f'''SELECT document_id,COUNT(*) AS count FROM chunks WHERE document_id IN ({marks})
            GROUP BY document_id''', tuple(planned_documents)
    )}
    if any(counts.get(document_id, 0) != expected for document_id, expected in planned_documents.items()):
        raise EmbeddingMigrationError('An approved document chunk count changed; migration aborted.')

    planned_chunks = {item['id']: item for item in plan['source_chunks']}
    chunk_marks = ','.join('?' for _ in planned_chunks)
    rows = [dict(row) for row in db.execute(
        f'''SELECT ch.id,ch.document_id,ch.page,ch.ordinal,ch.content_hash,ch.text,d.user_id
            FROM chunks ch JOIN documents d ON d.id=ch.document_id
            WHERE ch.id IN ({chunk_marks}) ORDER BY ch.id''', tuple(planned_chunks)
    )]
    if len(rows) != len(planned_chunks):
        raise EmbeddingMigrationError('One or more approved source chunks no longer exist.')
    for row in rows:
        expected = planned_chunks[row['id']]
        text_hash = hashlib.sha256(row['text'].encode('utf-8')).hexdigest()
        if (row['user_id'] != owner or row['document_id'] != expected['document_id']
                or row['page'] != expected['page'] or row['ordinal'] != expected['ordinal']
                or row['content_hash'] != expected['stored_content_hash']
                or text_hash != expected['text_sha256'] or row['content_hash'] != text_hash):
            raise EmbeddingMigrationError('An approved source identity or content hash changed; migration aborted.')
    files = [_file_state(uploads, row) for row in documents]
    source_manifest = digest([{
        'id': row['id'], 'document_id': row['document_id'], 'page': row['page'],
        'ordinal': row['ordinal'], 'content_hash': row['content_hash'],
        'text_sha256': hashlib.sha256(row['text'].encode('utf-8')).hexdigest(),
    } for row in rows])
    return {'rows': rows, 'source_manifest': source_manifest, 'files': files}


def _target_state(db, namespace, planned_ids):
    rows = _embedding_rows(db, namespace)
    ids = {row['chunk_id'] for row in rows}
    if not rows:
        return 'absent', rows
    if ids == set(planned_ids) and len(rows) == len(planned_ids) and all(
            row['dimensions'] == TARGET_DIMENSIONS and _valid_vector(row['vector'], TARGET_DIMENSIONS)
            for row in rows):
        return 'complete', rows
    raise EmbeddingMigrationError('The target namespace is partially populated or contains unexpected rows.')


def inspect_plan(database, uploads, plan, *, approved_digest, confirmed_owner,
                 expected_historical_rows=EXPECTED_HISTORICAL_ROWS):
    profile = _validate_plan(plan, approved_digest, confirmed_owner)
    with _connect(database) as db:
        db.execute('BEGIN')
        source = _source_snapshot(db, uploads, plan, confirmed_owner)
        historical = _embedding_rows(db, profile['namespace'], exclude=True)
        if len(historical) != expected_historical_rows:
            raise EmbeddingMigrationError('The historical embedding row count changed; review a new plan before migration.')
        target_status, target = _target_state(db, profile['namespace'], [item['id'] for item in plan['source_chunks']])
        integrity = db.execute('PRAGMA integrity_check').fetchone()[0]
        foreign_keys = [list(row) for row in db.execute('PRAGMA foreign_key_check')]
    if integrity != 'ok' or foreign_keys:
        raise EmbeddingMigrationError('SQLite integrity or foreign-key validation failed.')
    return {
        'profile': profile,
        'source': source,
        'historical_manifest': _embedding_manifest(historical),
        'target_status': target_status,
        'target_manifest': _embedding_manifest(target),
        'integrity_check': integrity,
        'foreign_key_violations': foreign_keys,
    }


def _stage_vectors(rows, embedder):
    staged = []
    for start in range(0, len(rows), 24):
        batch = rows[start:start + 24]
        vectors = embedder([row['text'] for row in batch], purpose='document')
        if len(vectors) != len(batch):
            raise EmbeddingMigrationError('The embedding provider returned the wrong vector count.')
        for row, vector in zip(batch, vectors):
            if not _valid_vector(vector, TARGET_DIMENSIONS):
                raise EmbeddingMigrationError('The embedding provider returned an invalid target vector.')
            staged.append((row['id'], vector))
    if len(staged) != len(rows):
        raise EmbeddingMigrationError('The staged target vector count is incomplete.')
    return staged


def verify_migration(database, uploads, plan, execution, *, approved_digest, confirmed_owner,
                     expected_historical_rows=EXPECTED_HISTORICAL_ROWS):
    inspected = inspect_plan(database, uploads, plan, approved_digest=approved_digest,
                             confirmed_owner=confirmed_owner,
                             expected_historical_rows=expected_historical_rows)
    if inspected['target_status'] != 'complete':
        raise EmbeddingMigrationError('The approved target namespace is not complete.')
    if execution:
        expected_execution = {
            'status': 'committed', 'inserted': plan['expected_new_vector_inserts'],
            'plan_digest': approved_digest,
            'owner_id': confirmed_owner, 'model': TARGET_MODEL, 'dimensions': TARGET_DIMENSIONS,
            'namespace': inspected['profile']['namespace'],
        }
        if any(execution.get(key) != value for key, value in expected_execution.items()):
            raise EmbeddingMigrationError('The execution record does not match the approved migration identity.')
        if inspected['historical_manifest'] != execution.get('historical_manifest_before'):
            raise EmbeddingMigrationError('A historical embedding row changed after migration.')
        if inspected['source']['source_manifest'] != execution.get('source_manifest'):
            raise EmbeddingMigrationError('The approved source manifest changed after migration.')
        if inspected['target_manifest'] != execution.get('target_manifest_after'):
            raise EmbeddingMigrationError('The target-vector manifest differs from the committed execution record.')
        if inspected['source']['files'] != execution.get('pdf_files'):
            raise EmbeddingMigrationError('An approved PDF fingerprint differs from the committed execution record.')
    return {
        'status': 'verified', 'read_only': True, 'plan_digest': approved_digest,
        'namespace': inspected['profile']['namespace'],
        'target_vectors': inspected['target_manifest']['count'],
        'target_manifest': inspected['target_manifest'],
        'historical_vectors': inspected['historical_manifest']['count'],
        'historical_manifest': inspected['historical_manifest'],
        'source_manifest': inspected['source']['source_manifest'],
        'pdf_files': inspected['source']['files'],
        'integrity_check': inspected['integrity_check'],
        'foreign_key_violations': inspected['foreign_key_violations'],
    }


def apply_approved_plan(database, uploads, plan, *, approved_digest, confirmed_owner,
                        confirmed_model, confirmed_dimensions, production_content_authorized,
                        embedder, expected_historical_rows=EXPECTED_HISTORICAL_ROWS):
    if not production_content_authorized:
        raise EmbeddingMigrationError('Explicit authorization to embed the approved passages is required.')
    if confirmed_model != TARGET_MODEL or confirmed_dimensions != TARGET_DIMENSIONS:
        raise EmbeddingMigrationError('The operator model or dimension confirmation is incorrect.')
    preflight = inspect_plan(database, uploads, plan, approved_digest=approved_digest,
                             confirmed_owner=confirmed_owner,
                             expected_historical_rows=expected_historical_rows)
    if preflight['target_status'] == 'complete':
        result = verify_migration(database, uploads, plan, None, approved_digest=approved_digest,
                                  confirmed_owner=confirmed_owner,
                                  expected_historical_rows=expected_historical_rows)
        return result | {'status': 'already_applied', 'inserted': 0,
                         'historical_manifest_before': preflight['historical_manifest']}

    staged = _stage_vectors(preflight['source']['rows'], embedder)
    profile = preflight['profile']
    expected_inserts = plan['expected_new_vector_inserts']
    with _connect(database, writable=True) as db:
        try:
            db.execute('BEGIN IMMEDIATE')
            source = _source_snapshot(db, uploads, plan, confirmed_owner)
            if source['source_manifest'] != preflight['source']['source_manifest'] or source['files'] != preflight['source']['files']:
                raise EmbeddingMigrationError('The approved sources changed while vectors were staged.')
            historical = _embedding_rows(db, profile['namespace'], exclude=True)
            if _embedding_manifest(historical) != preflight['historical_manifest']:
                raise EmbeddingMigrationError('Historical embeddings changed while vectors were staged.')
            status, _ = _target_state(db, profile['namespace'], [item['id'] for item in plan['source_chunks']])
            if status != 'absent':
                raise EmbeddingMigrationError('The target namespace changed while vectors were staged.')
            other_tables_before = _non_embedding_manifests(db)
            for chunk_id, vector in staged:
                db.execute('INSERT INTO embeddings(chunk_id,model,dimensions,vector) VALUES(?,?,?,?)',
                           (chunk_id, profile['namespace'], TARGET_DIMENSIONS,
                            json.dumps(vector, separators=(',', ':'))))
            status, target = _target_state(db, profile['namespace'], [item['id'] for item in plan['source_chunks']])
            if status != 'complete' or len(target) != expected_inserts:
                raise EmbeddingMigrationError('Atomic target-vector verification failed.')
            if _embedding_manifest(_embedding_rows(db, profile['namespace'], exclude=True)) != preflight['historical_manifest']:
                raise EmbeddingMigrationError('A historical embedding changed during migration.')
            if _non_embedding_manifests(db) != other_tables_before:
                raise EmbeddingMigrationError('A non-embedding table changed during migration.')
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or list(db.execute('PRAGMA foreign_key_check')):
                raise EmbeddingMigrationError('SQLite validation failed before commit.')
            target_manifest = _embedding_manifest(target)
            db.commit()
        except Exception:
            db.rollback()
            raise

    execution = {
        'status': 'committed', 'inserted': expected_inserts, 'plan_digest': approved_digest,
        'owner_id': confirmed_owner, 'model': TARGET_MODEL, 'dimensions': TARGET_DIMENSIONS,
        'namespace': profile['namespace'], 'source_manifest': preflight['source']['source_manifest'],
        'historical_manifest_before': preflight['historical_manifest'],
        'target_manifest_after': target_manifest,
        'pdf_files': preflight['source']['files'],
    }
    verified = verify_migration(database, uploads, plan, execution, approved_digest=approved_digest,
                                confirmed_owner=confirmed_owner,
                                expected_historical_rows=expected_historical_rows)
    return execution | {'verification': verified}
