"""Contracts for ingestion truth, provenance, study behavior, search, and themes."""
import json

import httpx

from studyforge import core, providers, rag, websearch

from .helpers import text_pdf
from .test_chatbot_rebuild import create_chat, send


def test_ingestion_reports_readable_pages_chunks_and_ocr_warning(client,same_origin_headers):
    response=client.post('/api/v2/documents',headers=same_origin_headers,
                         files={'file':('partial.pdf',text_pdf(['Readable cryptography material about modular residues.','']))})
    assert response.status_code==201,response.text
    item=response.json()
    assert item['status']=='ready' and item['pages']==2
    assert item['readable_pages']==1 and item['unreadable_pages']==1
    assert 'OCR' in item['status_message']
    status=client.get(f"/api/v2/documents/{item['id']}/status").json()
    assert status['chunks']==1 and status['readable_pages']==1
    failed=client.post('/api/v2/documents',headers=same_origin_headers,
                       files={'file':('scan.pdf',text_pdf(['','']))})
    assert failed.status_code==422 and 'OCR' in failed.json()['error']['message']
    assert len(client.get('/api/v2/documents').json())==1


def test_turn_attachments_and_preceding_answer_provenance_persist(
    client,same_origin_headers,offline_ai,
):
    document=client.post('/api/v2/documents',headers=same_origin_headers,
                         files={'file':('plants.txt',b'Xylem carries water upward from roots to leaves in vascular plants.')}).json()
    chat=create_chat(client,same_origin_headers,document_ids=[document['id']])
    grounded=send(client,same_origin_headers,chat,'According to my document, what does xylem do?',1)
    assert grounded['provenance']['kind']=='documents'
    traced=send(client,same_origin_headers,chat,'Where did you get your answer?',2)
    assert traced['grounding']=='provenance' and 'plants.txt' in traced['message'] and 'page 1' in traced['message']
    saved=client.get(f"/api/v2/chat/sessions/{chat['id']}").json()
    assert saved['messages'][0]['attachments'][0]['filename']=='plants.txt'
    assert saved['messages'][1]['provenance']['sources'][0]['document_id']==document['id']
    with core.connect() as db:
        raw=db.execute("SELECT provenance FROM chat_messages WHERE session_id=? AND role='assistant' ORDER BY id LIMIT 1",(chat['id'],)).fetchone()[0]
    assert json.loads(raw)['kind']=='documents'


def test_broad_document_request_selects_multiple_sections(client,same_origin_headers,offline_ai,monkeypatch):
    pages=[f'Section {index}: unique_topic_{index} explanation with enough readable text.' for index in range(1,13)]
    document=client.post('/api/v2/documents',headers=same_origin_headers,
                         files={'file':('sections.pdf',text_pdf(pages))}).json()
    monkeypatch.setattr(providers,'embeddings_configured',lambda:False)
    chat=create_chat(client,same_origin_headers,document_ids=[document['id']])
    send(client,same_origin_headers,chat,'Explain the attached PDF and walk me through its main sections.',1)
    evidence=json.loads(offline_ai[-1]['messages'][-1]['content'])['evidence']
    assert len(evidence)>=4
    assert max(item['page'] for item in evidence)-min(item['page'] for item in evidence)>=8


def test_study_mode_is_conversational_and_title_upgrades_after_hello(
    client,same_origin_headers,offline_ai,
):
    chat=create_chat(client,same_origin_headers)
    assert send(client,same_origin_headers,chat,'hello',1)['title']=='General Chat'
    changed=client.patch(f"/api/v2/chat/sessions/{chat['id']}",headers=same_origin_headers,
                         json={'behavior':'study'})
    assert changed.json()['behavior']=='study'
    result=send(client,same_origin_headers,chat,'What is Python?',2)
    assert result['title']=='Python Basics'
    assert 'Study & Learn' in offline_ai[-1]['system']
    assert 'force a lesson state' in offline_ai[-1]['system']


def test_invalid_grounded_citations_get_one_bounded_repair(
    client,same_origin_headers,offline_ai,monkeypatch,
):
    document=client.post('/api/v2/documents',headers=same_origin_headers,
                         files={'file':('math.txt',b'Modular arithmetic studies integer remainders after division.')}).json()
    chat=create_chat(client,same_origin_headers,document_ids=[document['id']])
    calls=[]
    def reply(system,messages):
        calls.append(system)
        return 'Remainders are grouped into congruence classes.' if len(calls)==1 else 'Remainders are grouped into congruence classes [S1].'
    monkeypatch.setattr(providers,'chat_text',reply)
    result=send(client,same_origin_headers,chat,'According to my document, explain modular arithmetic.',1)
    assert result['sources'][0]['label']=='S1' and len(calls)==2
    assert 'previous draft was rejected' in calls[1]


def test_unrelated_question_does_not_leak_attached_document(
    client,same_origin_headers,offline_ai,monkeypatch,
):
    document=client.post('/api/v2/documents',headers=same_origin_headers,
                         files={'file':('private.txt',b'Private cryptography notes about modular arithmetic and residues.')}).json()
    chat=create_chat(client,same_origin_headers,document_ids=[document['id']])
    monkeypatch.setattr(rag,'retrieve',lambda *args,**kwargs:([{'quote':'cryptography modular residues','score':.99}], 'semantic mock'))
    result=send(client,same_origin_headers,chat,'Write a haiku about rain.',1)
    assert result['grounding']=='general' and result['sources']==[]


def test_current_question_fails_explicitly_when_search_is_unconfigured(
    client,same_origin_headers,offline_ai,
):
    chat=create_chat(client,same_origin_headers)
    response=client.post(f"/api/v2/chat/sessions/{chat['id']}/messages",headers=same_origin_headers,
                         json={'text':'What is the latest Python release today?',
                               'client_request_id':'search_missing_1','response_mode':'auto'})
    assert response.status_code==503
    assert response.json()['error']['code']=='web_search_unavailable'
    assert client.get(f"/api/v2/chat/sessions/{chat['id']}").json()['messages']==[]


def test_brave_results_are_cited_dated_and_persisted(
    client,same_origin_headers,offline_ai,monkeypatch,
):
    monkeypatch.setenv('STUDYFORGE_WEB_SEARCH_PROVIDER','brave')
    monkeypatch.setenv('BRAVE_SEARCH_API_KEY','fixture-key')
    original=httpx.Client
    payload={'web':{'results':[{'title':'Python releases','url':'https://www.python.org/downloads/',
                                'description':'Python 3.15 is the newest listed release.',
                                'page_age':'2026-11-18'}]}}
    monkeypatch.setattr(httpx,'Client',lambda **values:original(
        transport=httpx.MockTransport(lambda request:httpx.Response(200,json=payload)),**values))
    chat=create_chat(client,same_origin_headers,search_mode='on')
    result=send(client,same_origin_headers,chat,'What is the latest Python release?',1)
    assert result['sources'][0]['type']=='web'
    assert result['sources'][0]['url'].startswith('https://www.python.org/')
    assert result['sources'][0]['published_at']=='2026-11-18'
    assert result['provenance']['kind']=='web' and result['provenance']['web_provider']=='brave'


def test_searxng_private_endpoint_is_rejected(monkeypatch):
    monkeypatch.setenv('STUDYFORGE_WEB_SEARCH_PROVIDER','searxng')
    monkeypatch.setenv('SEARXNG_BASE_URL','https://search.internal.example')
    monkeypatch.setattr('socket.getaddrinfo',lambda *args,**kwargs:[(2,1,6,'',('127.0.0.1',443))])
    try:websearch.search('current release')
    except providers.ServiceError as error:assert error.code=='web_search_ssrf'
    else:raise AssertionError('Private SearXNG endpoint should have been rejected')


def test_dual_theme_tokens_and_persistence_script_are_served(client):
    css=client.get('/assets/workspace.css').text
    assert all(value in css for value in ('#F5F7FC','#FFFFFF','#E9EDFA','#4F46E5','#0D9488',
                                           '#101827','#1D2940','#162136','#A78BFA','#2DD4BF'))
    script=client.get('/assets/theme-init.js').text
    assert "localStorage.getItem('studyforge-theme')" in script
    assert "prefers-color-scheme: dark" in script
