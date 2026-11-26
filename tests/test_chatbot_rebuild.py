"""Regression contracts for the normal-chat-first StudyForge architecture."""
import json

from studyforge import core, rag

from .helpers import text_pdf


def create_chat(client, headers, **values):
    payload = {'document_ids': [], 'consent': True, 'title': 'New conversation'} | values
    response = client.post('/api/v2/chat/sessions', headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def send(client, headers, session, text, number=1, mode='auto'):
    response = client.post(
        f"/api/v2/chat/sessions/{session['id']}/messages", headers=headers,
        json={'text': text, 'client_request_id': f'request_{number:04d}', 'response_mode': mode},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_root_is_minimal_chat_surface(client):
    response = client.get('/')
    assert response.status_code == 200
    assert 'New chat' in response.text and 'Library' in response.text and 'Student Jobs' in response.text
    assert 'Create course' not in response.text
    assert 'Next concept' not in response.text
    assert 'Give me an exercise' not in response.text
    assert 'French Document Assistant' not in response.text


def test_new_chat_needs_no_course_or_title_prompt(client, same_origin_headers):
    response = client.post('/api/v2/chat/sessions', headers=same_origin_headers, json={})
    assert response.status_code == 201
    chat = response.json()
    assert chat['title'] == 'New conversation'
    assert chat['messages'] == [] and chat['document_ids'] == [] and chat['consent'] is False
    with core.connect() as db:
        course = db.execute('SELECT name,tag FROM courses WHERE id=?', (chat['course_id'],)).fetchone()
    assert tuple(course) == ('General Workspace', 'SYSTEM')


def test_explicit_consent_is_required_before_first_ai_message(client, same_origin_headers, monkeypatch):
    chat = create_chat(client, same_origin_headers, consent=False)
    monkeypatch.setattr('studyforge.providers.tutor_json', lambda *args: (_ for _ in ()).throw(AssertionError('provider called')))
    response = client.post(
        f"/api/v2/chat/sessions/{chat['id']}/messages", headers=same_origin_headers,
        json={'text': 'hello', 'client_request_id': 'consent_0001', 'response_mode': 'auto'},
    )
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'consent_required'
    assert client.get(f"/api/v2/chat/sessions/{chat['id']}").json()['messages'] == []


def test_greeting_is_general_even_with_document_attached(client, same_origin_headers, offline_ai, monkeypatch):
    uploaded = client.post(
        '/api/v2/documents', headers=same_origin_headers,
        files={'file': ('cryptography.txt', b'Modular arithmetic studies integer remainders in cryptography.')},
    )
    assert uploaded.status_code == 201
    chat = create_chat(client, same_origin_headers, document_ids=[uploaded.json()['id']])
    monkeypatch.setattr(rag, 'retrieve', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('greeting invoked retrieval')))
    result = send(client, same_origin_headers, chat, 'hello')
    assert result['grounding'] == 'general' and result['sources'] == []
    assert 'Hello!' in result['message'] and result['title'] == 'General Chat'
    assert 'activity' not in result and 'state' not in result and 'AWAIT_ANSWER' not in json.dumps(result)


def test_general_programming_and_followup_keep_conversation_context(client, same_origin_headers, offline_ai):
    chat = create_chat(client, same_origin_headers)
    first = send(client, same_origin_headers, chat, 'What is Python?', 1)
    second = send(client, same_origin_headers, chat, 'Give me an example', 2)
    assert 'general-purpose programming language' in first['message']
    assert '```python' in second['message']
    second_call = offline_ai[-1]['messages']
    assert [item['role'] for item in second_call[-3:]] == ['user', 'assistant', 'user']
    assert second_call[-3]['content'] == 'What is Python?'
    saved = client.get(f"/api/v2/chat/sessions/{chat['id']}").json()
    assert [message['role'] for message in saved['messages']] == ['user', 'assistant', 'user', 'assistant']
    assert saved['title'] == 'Python Basics'


def test_math_followup_and_thanks_never_enter_forced_exercise_state(client, same_origin_headers, offline_ai):
    chat = create_chat(client, same_origin_headers)
    send(client, same_origin_headers, chat, 'Explain integration by substitution', 1)
    simplified = send(client, same_origin_headers, chat, 'Explain it more simply', 2)
    thanks = send(client, same_origin_headers, chat, 'Thanks', 3)
    assert 'renaming' in simplified['message']
    assert "welcome" in thanks['message']
    with core.connect() as db:
        row = db.execute('SELECT state,tutor_json FROM chat_sessions WHERE id=?', (chat['id'],)).fetchone()
    assert row['state'] == 'READY'
    assert 'pending' not in json.loads(row['tutor_json'])


def test_automatic_title_and_manual_rename_persist(client, same_origin_headers, offline_ai):
    from studyforge.chat import suggest_title
    assert suggest_title('According to this PDF, why is the 2x dx factor essential for substitution?') == 'Integration by Substitution'
    chat = create_chat(client, same_origin_headers)
    result = send(client, same_origin_headers, chat, 'Explain Python decorators', 1)
    assert result['title'] == 'Python Decorators'
    renamed = client.patch(
        f"/api/v2/chat/sessions/{chat['id']}", headers=same_origin_headers,
        json={'title': 'My Decorator Notes'},
    )
    assert renamed.json()['title'] == 'My Decorator Notes'
    send(client, same_origin_headers, chat, 'hello', 2)
    assert client.get(f"/api/v2/chat/sessions/{chat['id']}").json()['title'] == 'My Decorator Notes'


def test_strict_sources_reports_insufficient_evidence_without_fake_citation(client, same_origin_headers, offline_ai):
    chat = create_chat(client, same_origin_headers)
    result = send(client, same_origin_headers, chat, 'Answer strictly from my PDF: who is Ada?', 1, 'sources')
    assert result['grounding'] == 'sources'
    assert result['sources'] == []
    assert 'cannot support' in result['message']
    assert '[S' not in result['message']
    assert offline_ai == []


def test_document_library_reuses_bytes_and_detaches_without_deleting_chat(client, same_origin_headers):
    raw = text_pdf(['Chloroplasts capture light energy.', 'Xylem carries water from roots to leaves.'])
    first = client.post('/api/v2/documents', headers=same_origin_headers, files={'file': ('biology.pdf', raw)})
    second = client.post('/api/v2/documents', headers=same_origin_headers, files={'file': ('copy.pdf', raw)})
    assert first.status_code == 201 and second.status_code == 201
    assert second.json()['reused'] is True and second.json()['id'] == first.json()['id']
    chat = create_chat(client, same_origin_headers, document_ids=[first.json()['id']])
    detached = client.patch(
        f"/api/v2/chat/sessions/{chat['id']}/documents", headers=same_origin_headers,
        json={'document_ids': []},
    )
    assert detached.json()['document_ids'] == []
    assert len(client.get('/api/v2/documents').json()) == 1


def test_document_delete_purges_vectors_and_keeps_conversation(client, same_origin_headers):
    upload = client.post(
        '/api/v2/documents', headers=same_origin_headers,
        files={'file': ('notes.txt', b'This is a sufficiently long document about modular arithmetic and residues.')},
    ).json()
    chat = create_chat(client, same_origin_headers, document_ids=[upload['id']])
    response = client.delete(f"/api/v2/documents/{upload['id']}", headers=same_origin_headers)
    assert response.status_code == 200
    saved = client.get(f"/api/v2/chat/sessions/{chat['id']}")
    assert saved.status_code == 200 and saved.json()['document_ids'] == []
    with core.connect() as db:
        assert not db.execute('SELECT 1 FROM chunks WHERE document_id=?', (upload['id'],)).fetchone()
        assert not db.execute('SELECT 1 FROM embeddings e LEFT JOIN chunks c ON c.id=e.chunk_id WHERE c.id IS NULL').fetchone()


def test_old_course_lesson_quiz_admin_and_action_routes_are_retired(client, same_origin_headers):
    paths = ['/api/courses', '/api/v2/study/sessions', '/api/v2/quiz', '/api/v2/admin/users', '/api/v2/actions']
    for path in paths:
        assert client.get(path).status_code == 404
    assert client.post('/api/courses', headers=same_origin_headers, json={'name': 'Nope'}).status_code == 404
    with core.connect() as db:
        tables = {row['name'] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables.isdisjoint({'lessons', 'lesson_attempts', 'quiz_sessions', 'quiz_answers', 'events'})


def test_workspace_export_contains_chat_documents_and_preferences(client, same_origin_headers, offline_ai):
    chat = create_chat(client, same_origin_headers)
    send(client, same_origin_headers, chat, 'hello', 1)
    exported = client.get('/api/v2/workspace/export')
    assert exported.status_code == 200
    body = exported.json()
    assert body['conversations'][0]['messages'][0]['content'] == 'hello'
    assert body['documents'] == [] and body['job_preferences']['provider'] == 'auto'
