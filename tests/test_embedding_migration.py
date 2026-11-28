import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from studyforge import core, embedding_migration, providers, rag


OWNER = 'approved-owner'
NAMESPACE = 'nvidia:7ca1fa200f1e:nvidia/nemotron-3.5-embed-1b:2048:passage-query-v1'


def migration_bundle(tmp_path, monkeypatch, *, chunks=3):
    monkeypatch.setattr(core, 'DATA', tmp_path / 'data')
    monkeypatch.setattr(core, 'UPLOADS', tmp_path / 'data' / 'studyforge_uploads')
    core.init()
    core.UPLOADS.mkdir(parents=True, exist_ok=True)
    with core.connect() as db:
        db.execute('INSERT INTO users VALUES(?,?)', (OWNER, core.stamp()))
        db.execute('INSERT INTO accounts(user_id,email,password_hash,created_at) VALUES(?,?,?,?)',
                   (OWNER, 'approved@example.com', 'synthetic-not-a-real-password-hash', core.stamp()))
        course = db.execute('INSERT INTO courses(user_id,name,tag,icon,created_at) VALUES(?,?,?,?,?)',
                            (OWNER, 'Approved', 'COURSE', '', core.stamp())).lastrowid
        documents = []
        source_chunks = []
        for document_id in (1, 2, 3, 5, 8, 9, 15):
            raw = f'%PDF synthetic document {document_id} %%EOF'.encode()
            stored = f'{document_id:040x}.pdf'
            (core.UPLOADS / stored).write_bytes(raw)
            file_hash = hashlib.sha256(raw).hexdigest()
            db.execute('''INSERT INTO documents(id,user_id,course_id,filename,filetype,stored_name,char_count,pages,
                created_at,file_hash,status,status_message,readable_pages,unreadable_pages,indexed_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (document_id, OWNER, course, f'doc-{document_id}.pdf', '.pdf', stored, 100, 1,
                 core.stamp(), file_hash, 'ready', '', 1, 0, core.stamp()))
            count = chunks if document_id == 1 else 0
            documents.append({'id': document_id, 'chunks': count})
            for ordinal in range(count):
                text = f'Approved synthetic passage {ordinal} about vector isolation.'
                value_hash = hashlib.sha256(text.encode()).hexdigest()
                chunk_id = db.execute('''INSERT INTO chunks(document_id,page,ordinal,text,checksum,start_offset,end_offset,content_hash)
                    VALUES(?,?,?,?,?,?,?,?)''', (document_id, 1, ordinal, text, value_hash, 0, len(text), value_hash)).lastrowid
                local = rag.local_vector(text)
                db.execute('INSERT INTO embeddings VALUES(?,?,?,?)',
                           (chunk_id, rag.LOCAL_MODEL, len(local), json.dumps(local)))
                source_chunks.append({'id': chunk_id, 'document_id': document_id, 'page': 1,
                    'ordinal': ordinal, 'stored_content_hash': value_hash, 'text_sha256': value_hash})
    plan = {
        'documents': documents, 'expected_new_vector_inserts': chunks,
        'source_owner_account_id': OWNER, 'source_chunks': source_chunks,
        'target_profile': {'model': embedding_migration.TARGET_MODEL, 'dimensions': 2048,
            'index_input_type': 'passage', 'search_input_type': 'query', 'encoding_format': 'float',
            'truncate': 'END', 'namespace': NAMESPACE},
    }
    return core.DATA / 'studyforge.db', core.UPLOADS, plan


def unit_vector(index=0):
    value = [0.0] * 2048
    value[index] = 1.0
    return value


def apply_for_test(database, uploads, plan, **values):
    return embedding_migration.apply_approved_plan(
        database, uploads, plan, approved_digest=embedding_migration.digest(plan),
        confirmed_owner=OWNER, confirmed_model=embedding_migration.TARGET_MODEL,
        confirmed_dimensions=2048, production_content_authorized=True,
        embedder=lambda texts, purpose='document': [unit_vector(index % 2) for index, _ in enumerate(texts)],
        expected_historical_rows=len(plan['source_chunks']), **values,
    )


def test_embedding_migration_is_atomic_and_idempotent(tmp_path, monkeypatch):
    database, uploads, plan = migration_bundle(tmp_path, monkeypatch)
    # Production approval is exactly 287; adapt only the synthetic fixture count.
    monkeypatch.setattr(embedding_migration, '_stage_vectors',
        lambda rows, embedder: [(row['id'], unit_vector(index % 2)) for index, row in enumerate(rows)])
    monkeypatch.setattr(embedding_migration, '_validate_plan',
        lambda value, approved, owner: value['target_profile'] if embedding_migration.digest(value) == approved and owner == OWNER else None)
    first = apply_for_test(database, uploads, plan)
    assert first['status'] == 'committed' and first['inserted'] == 3
    with core.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM embeddings WHERE model=?', (NAMESPACE,)).fetchone()[0] == 3
        assert db.execute('SELECT COUNT(*) FROM embeddings WHERE model=?', (rag.LOCAL_MODEL,)).fetchone()[0] == 3
    second = apply_for_test(database, uploads, plan)
    assert second['status'] == 'already_applied' and second['inserted'] == 0


def test_embedding_migration_aborts_on_source_hash_change(tmp_path, monkeypatch):
    database, uploads, plan = migration_bundle(tmp_path, monkeypatch)
    monkeypatch.setattr(embedding_migration, '_validate_plan',
        lambda value, approved, owner: value['target_profile'])
    with core.connect() as db:
        db.execute("UPDATE chunks SET text='changed' WHERE id=?", (plan['source_chunks'][0]['id'],))
    with pytest.raises(embedding_migration.EmbeddingMigrationError, match='source identity'):
        apply_for_test(database, uploads, plan)
    with core.connect() as db:
        assert not db.execute('SELECT 1 FROM embeddings WHERE model=?', (NAMESPACE,)).fetchone()


def test_embedding_migration_aborts_on_wrong_owner_or_partial_namespace(tmp_path, monkeypatch):
    database, uploads, plan = migration_bundle(tmp_path, monkeypatch)
    monkeypatch.setattr(embedding_migration, '_validate_plan',
        lambda value, approved, owner: value['target_profile'])
    with core.connect() as db:
        db.execute('UPDATE documents SET user_id=? WHERE id=1', ('other-account',))
    with pytest.raises(embedding_migration.EmbeddingMigrationError, match='ownership'):
        apply_for_test(database, uploads, plan)
    with core.connect() as db:
        db.execute('UPDATE documents SET user_id=? WHERE id=1', (OWNER,))
        db.execute('INSERT INTO embeddings VALUES(?,?,?,?)',
                   (plan['source_chunks'][0]['id'], NAMESPACE, 2048, json.dumps(unit_vector())))
    with pytest.raises(embedding_migration.EmbeddingMigrationError, match='partially populated'):
        apply_for_test(database, uploads, plan)


def test_migration_tool_import_is_inert(monkeypatch):
    monkeypatch.setattr(embedding_migration, 'apply_approved_plan',
                        lambda *args, **kwargs: pytest.fail('migration ran during import'))
    path = Path(__file__).resolve().parents[1] / 'tools' / 'migrate_semantic_embeddings.py'
    spec = importlib.util.spec_from_file_location('safe_embedding_tool_import', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)


def test_new_nvidia_model_is_versioned_and_dimension_pinned(monkeypatch):
    monkeypatch.setenv('STUDYFORGE_AI_BASE_URL', 'https://integrate.api.nvidia.com/v1')
    monkeypatch.setenv('STUDYFORGE_EMBEDDING_PROVIDER', 'openai')
    monkeypatch.delenv('STUDYFORGE_EMBEDDING_MODEL', raising=False)
    monkeypatch.delenv('STUDYFORGE_EMBEDDING_DIMENSIONS', raising=False)
    assert providers.embedding_model() == embedding_migration.TARGET_MODEL
    assert providers.embedding_dimensions() == 2048
    assert providers.embedding_namespace() == NAMESPACE
    monkeypatch.setenv('STUDYFORGE_EMBEDDING_DIMENSIONS', '2049')
    with pytest.raises(providers.ServiceError, match='between 128 and 2048'):
        providers.embedding_dimensions()
