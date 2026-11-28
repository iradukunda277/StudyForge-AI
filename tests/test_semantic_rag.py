"""Mocked semantic retrieval tests. No test here calls a live provider."""
import json

import httpx
from fastapi.testclient import TestClient

from studyforge import core, providers, rag
from studyforge.server import app

from .helpers import text_pdf
from .test_chatbot_rebuild import create_chat, send


def test_page_accurate_semantic_rag_persists_vectors(
    client, same_origin_headers, offline_ai, monkeypatch,
):
    raw = text_pdf([
        'Chloroplasts capture light energy during photosynthesis.',
        'Xylem transports water upward from roots to leaves. Phloem transports sugar.',
    ])
    document = client.post(
        '/api/v2/documents', headers=same_origin_headers, files={'file': ('biology.pdf', raw)}
    ).json()
    passage_calls = []

    def passage_embeddings(texts, purpose='document'):
        passage_calls.append(list(texts))
        return [[0.0, 1.0, 0.0] if 'xylem' in text.casefold() else [1.0, 0.0, 0.0] for text in texts]

    monkeypatch.setattr(providers, 'embeddings_configured', lambda: True)
    monkeypatch.setattr(providers, 'embedding_namespace', lambda: 'mock-semantic-v1:3')
    monkeypatch.setattr(providers, 'embeddings', passage_embeddings)
    monkeypatch.setattr(providers, 'query_embedding', lambda text: [0.0, 1.0, 0.0])

    chat = create_chat(client, same_origin_headers, document_ids=[document['id']])
    result = send(client, same_origin_headers, chat, 'According to my document, what does xylem do?', 1)
    assert result['grounding'] == 'sources'
    assert result['sources'][0]['filename'] == 'biology.pdf'
    assert result['sources'][0]['page'] == 2 and result['sources'][0]['label'] == 'S1'
    assert '[S1]' in result['message']
    evidence = json.loads(offline_ai[-1]['messages'][-1]['content'])['evidence']
    assert evidence[0]['page'] == 2 and 'Xylem transports water' in evidence[0]['quote']
    assert len(passage_calls) == 1
    with core.connect() as db:
        rows = db.execute(
            "SELECT e.model,ch.page FROM embeddings e JOIN chunks ch ON ch.id=e.chunk_id WHERE e.model='mock-semantic-v1:3' ORDER BY ch.page"
        ).fetchall()
    assert [row['page'] for row in rows] == [1, 2]

    with core.connect() as db:
        uid = db.execute('SELECT user_id FROM chat_sessions WHERE id=?', (chat['id'],)).fetchone()['user_id']
    sources, mode = rag.retrieve(uid, chat['course_id'], 'xylem water', [document['id']], consent=True)
    assert sources[0]['page'] == 2 and mode.startswith('semantic API embeddings')
    assert len(passage_calls) == 1, 'persistent passage vectors must be reused'


def test_chunks_never_cross_pdf_page_boundaries(client, same_origin_headers):
    document = client.post(
        '/api/v2/documents', headers=same_origin_headers,
        files={'file': ('pages.pdf', text_pdf(['ALPHA page one unique content.', 'BETA page two unique content.']))},
    ).json()
    with core.connect() as db:
        chunks = db.execute('SELECT page,text,start_offset,end_offset,content_hash FROM chunks WHERE document_id=? ORDER BY page', (document['id'],)).fetchall()
    assert len(chunks) == 2
    assert 'BETA' not in chunks[0]['text'] and 'ALPHA' not in chunks[1]['text']
    assert all(row['end_offset'] > row['start_offset'] and len(row['content_hash']) == 64 for row in chunks)


def test_reindex_invalidates_stale_semantic_vectors(client, same_origin_headers):
    document = client.post(
        '/api/v2/documents', headers=same_origin_headers,
        files={'file': ('reindex.txt', b'Persistent semantic vector test content with enough readable words.')},
    ).json()
    with core.connect() as db:
        chunk = db.execute('SELECT id FROM chunks WHERE document_id=?', (document['id'],)).fetchone()['id']
        db.execute('INSERT INTO embeddings VALUES(?,?,?,?)', (chunk, 'stale-model', 3, '[1,0,0]'))
    response = client.post(f"/api/v2/documents/{document['id']}/reindex", headers=same_origin_headers)
    assert response.status_code == 200 and response.json()['chunks'] == 1
    with core.connect() as db:
        assert not db.execute("SELECT 1 FROM embeddings WHERE model='stale-model'").fetchone()
        assert db.execute('SELECT 1 FROM embeddings WHERE model=?', (rag.LOCAL_MODEL,)).fetchone()


def test_documents_and_vectors_are_owner_scoped(client, same_origin_headers):
    document = client.post(
        '/api/v2/documents', headers=same_origin_headers,
        files={'file': ('private.txt', b'Private document content that belongs only to the first browser user.')},
    ).json()
    with TestClient(app) as other:
        from tests.helpers import register_browser
        other_headers=register_browser(other,'other@example.com')
        response = other.post(
            '/api/v2/chat/sessions', headers=other_headers,
            json={'document_ids': [document['id']], 'consent': False, 'title': 'New conversation'},
        )
        assert response.status_code == 400
        assert other.get('/api/v2/documents').json() == []


def test_nvidia_embedding_payload_separates_passage_and_query(monkeypatch):
    monkeypatch.setenv('STUDYFORGE_AI_BASE_URL', 'https://integrate.api.nvidia.com/v1')
    monkeypatch.setenv('STUDYFORGE_AI_API_KEY', 'offline-fixture-key')
    monkeypatch.setenv('STUDYFORGE_EMBEDDING_PROVIDER', 'openai')
    monkeypatch.setenv('STUDYFORGE_EMBEDDING_MODEL', 'nvidia/nemotron-3.5-embed-1b')
    monkeypatch.setenv('STUDYFORGE_EMBEDDING_DIMENSIONS', '2048')
    seen = []
    original = httpx.Client

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(200, json={'data': [
            {'index': index, 'embedding': [1.0] + [0.0] * 7} for index in range(len(body['input']))
        ]})

    monkeypatch.setattr(httpx, 'Client', lambda **values: original(transport=httpx.MockTransport(handler), **values))
    providers.embeddings(['indexed course passage'])
    providers.query_embedding('paraphrased student question')
    assert [body['input_type'] for body in seen] == ['passage', 'query']
    assert all(body['truncate'] == 'END' and body['encoding_format'] == 'float'
               and body['dimensions'] == 2048 for body in seen)


def test_same_dimension_old_and_new_nvidia_vectors_are_never_mixed(
    client, same_origin_headers, monkeypatch,
):
    document = client.post('/api/v2/documents', headers=same_origin_headers,
        files={'file': ('namespace.pdf', text_pdf([
            'Older model namespace evidence about copper conductivity.',
            'Replacement model namespace evidence about xylem water transport.',
        ]))}).json()
    old_namespace = 'nvidia:endpoint:nvidia/nemotron-3-embed-1b:native:passage-query-v1'
    new_namespace = 'nvidia:endpoint:nvidia/nemotron-3.5-embed-1b:2048:passage-query-v1'
    old_vector = [1.0] + [0.0] * 2047
    with core.connect() as db:
        chunks = db.execute('SELECT id FROM chunks WHERE document_id=? ORDER BY page',
                            (document['id'],)).fetchall()
        for chunk in chunks:
            db.execute('INSERT INTO embeddings VALUES(?,?,?,?)',
                       (chunk['id'], old_namespace, 2048, json.dumps(old_vector)))

    new_vector = [0.0, 1.0] + [0.0] * 2046
    monkeypatch.setattr(providers, 'embeddings_configured', lambda: True)
    monkeypatch.setattr(providers, 'embedding_namespace', lambda: new_namespace)
    monkeypatch.setattr(providers, 'embeddings',
                        lambda texts, purpose='document': [new_vector for _ in texts])
    monkeypatch.setattr(providers, 'query_embedding', lambda text: new_vector)
    with core.connect() as db:
        record = db.execute('SELECT user_id,course_id FROM documents WHERE id=?',
                            (document['id'],)).fetchone()
    sources, mode = rag.retrieve(record['user_id'], record['course_id'], 'xylem water',
                                 [document['id']], consent=True)
    assert mode.startswith('semantic API embeddings')
    assert sources and all(item['embedding_model'] == new_namespace for item in sources)
    with core.connect() as db:
        counts = dict(db.execute('''SELECT model,COUNT(*) FROM embeddings e JOIN chunks ch
            ON ch.id=e.chunk_id WHERE ch.document_id=? AND model IN (?,?) GROUP BY model''',
            (document['id'], old_namespace, new_namespace)).fetchall())
    assert counts == {old_namespace: 2, new_namespace: 2}
