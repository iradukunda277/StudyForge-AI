"""Sanitized live acceptance test for the active StudyForge chatbot.

This is intentionally separate from pytest: it uses configured NVIDIA and Himalayas
services and may incur provider usage. It prints and saves only outcome metadata, never
credentials, prompts, model text, document excerpts, cookies, or application links.
"""
from __future__ import annotations

import argparse
import io
import json
import secrets
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from studyforge import core, providers, rag


H = {'X-StudyForge-Request': '1'}


def synthetic_pdf():
    pages = [
        'Integration basics. The constant of integration C is required for indefinite integrals.',
        'U-substitution reverses the chain rule. For integral 2x cos(x squared) dx, choose u equals x squared, so du equals 2x dx. The result is sin(x squared) plus C.',
    ]
    writer = PdfWriter()
    font = DictionaryObject({
        NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type1'),
        NameObject('/BaseFont'): NameObject('/Helvetica'),
    })
    font_ref = writer._add_object(font)
    for value in pages:
        page = writer.add_blank_page(width=600, height=800)
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): font_ref})
        })
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 11 Tf 40 750 Td ({value}) Tj ET'.encode('latin-1'))
        page[NameObject('/Contents')] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def checked(response, status=200):
    if response.status_code != status:
        try:
            code = response.json().get('error', {}).get('code', 'http_error')
        except Exception:
            code = 'http_error'
        raise RuntimeError(f'{code}:{response.status_code}')
    return response.json()


def run_live():
    if not providers.configured() or not providers.embeddings_configured():
        return {
            'state': 'skipped', 'reason': 'missing_credentials',
            'chat_provider': providers.provider_name(),
            'embedding_provider': providers.embedding_provider(),
        }
    original_data, original_uploads = core.DATA, core.UPLOADS
    original_data.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='chatbot-live-', dir=original_data) as directory:
            core.DATA = Path(directory)
            core.UPLOADS = core.DATA / 'uploads'
            from fastapi.testclient import TestClient
            from studyforge.server import app
            core.init()
            with TestClient(app) as client:
                csrf=checked(client.get('/api/auth/session'))['csrf_token']
                registered=checked(client.post('/api/auth/register',
                    headers={**H,'X-CSRF-Token':csrf},
                    json={'email':'live-verifier@example.com','password':secrets.token_urlsafe(24)}),201)
                H['X-CSRF-Token']=registered['csrf_token']
                checked(client.get('/api/bootstrap'))
                chat = checked(client.post('/api/v2/chat/sessions', headers=H, json={
                    'consent': True, 'document_ids': [], 'title': 'New conversation',
                }), 201)

                def send(session_id, text, mode='auto'):
                    return checked(client.post(
                        f'/api/v2/chat/sessions/{session_id}/messages', headers=H,
                        json={'text': text, 'response_mode': mode, 'client_request_id': uuid.uuid4().hex},
                    ))

                greeting = send(chat['id'], 'hello')
                general = send(chat['id'], 'What is Python?')
                followup = send(chat['id'], 'Give me a short example')
                if any(turn['grounding'] != 'general' or turn['sources'] for turn in (greeting, general, followup)):
                    raise AssertionError('general_grounding')
                saved_general = checked(client.get(f"/api/v2/chat/sessions/{chat['id']}"))
                if len(saved_general['messages']) != 6 or saved_general['title'] == 'New conversation':
                    raise AssertionError('general_persistence')

                document = checked(client.post(
                    '/api/v2/documents', headers=H,
                    files={'file': ('privacy-safe-integration.pdf', synthetic_pdf(), 'application/pdf')},
                ), 201)
                grounded_chat = checked(client.post('/api/v2/chat/sessions', headers=H, json={
                    'consent': True, 'document_ids': [document['id']], 'title': 'New conversation',
                }), 201)
                grounded = send(
                    grounded_chat['id'],
                    'According to this PDF, why is the 2x dx factor essential for substitution?',
                    'sources',
                )
                if not grounded['sources'] or grounded['sources'][0]['page'] != 2:
                    raise AssertionError('page_citation')
                if not any(source['filename'] == 'privacy-safe-integration.pdf' for source in grounded['sources']):
                    raise AssertionError('filename_citation')
                attached_greeting = send(grounded_chat['id'], 'Hello, how are you?')
                if attached_greeting['grounding'] != 'general' or attached_greeting['sources']:
                    raise AssertionError('attachment_hijack')
                saved_grounded = checked(client.get(f"/api/v2/chat/sessions/{grounded_chat['id']}"))
                if saved_grounded['document_ids'] != [document['id']] or len(saved_grounded['messages']) != 4:
                    raise AssertionError('grounded_persistence')

                with core.connect() as db:
                    semantic = db.execute('''SELECT e.model,e.dimensions,COUNT(*) AS vectors
                        FROM embeddings e JOIN chunks c ON c.id=e.chunk_id
                        WHERE c.document_id=? AND e.model<>? GROUP BY e.model,e.dimensions''',
                        (document['id'], rag.LOCAL_MODEL)).fetchall()
                if len(semantic) != 1 or semantic[0]['vectors'] != 2:
                    raise AssertionError('semantic_persistence')

                jobs = checked(client.get(
                    '/api/v2/jobs/search?provider=himalayas&query=Python&location=&remote=remote&type=any&limit=20'
                ))
                if not jobs['jobs'] or any(item['provider'] != 'Himalayas' for item in jobs['jobs']):
                    raise AssertionError('himalayas_results')

                return {
                    'state': 'passed',
                    'chat': {
                        'provider': providers.provider_name(), 'model': providers.chat_model(),
                        'general_turns': 3, 'general_sources': 0,
                        'history_messages_after_reload': len(saved_general['messages']),
                        'automatic_title_persisted': saved_general['title'] != 'New conversation',
                        'forced_activity_state_present': False,
                    },
                    'rag': {
                        'embedding_model': providers.embedding_model(),
                        'embedding_namespace': semantic[0]['model'],
                        'embedding_dimensions': semantic[0]['dimensions'],
                        'semantic_vectors': semantic[0]['vectors'],
                        'citation_filename_matched': True, 'citation_page': 2,
                        'attached_greeting_sources': 0,
                        'history_messages_after_reload': len(saved_grounded['messages']),
                    },
                    'jobs': {
                        'provider': jobs['provider'], 'listings': len(jobs['jobs']),
                        'all_attributed': True, 'applications_sent': 0,
                    },
                }
    except Exception as error:
        code = str(error).split(':', 1)[0]
        return {'state': 'failed', 'code': code, 'error_type': type(error).__name__}
    finally:
        core.DATA, core.UPLOADS = original_data, original_uploads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='data/verification/chatbot-rebuild-live.json')
    args = parser.parse_args()
    report = {'checked_at': core.stamp(), 'scope': 'live_external_providers', 'result': run_live()}
    target = Path(args.output).resolve()
    allowed = (core.ROOT / 'data').resolve()
    if not target.is_relative_to(allowed):
        raise SystemExit('Live verification reports must stay under private data/.')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    return int(report['result']['state'] == 'failed')


if __name__ == '__main__':
    raise SystemExit(main())
