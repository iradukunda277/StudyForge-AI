"""Hermetic fixtures: automated tests never use real credentials or paid APIs."""
import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_startup_root=Path(__file__).resolve().parents[1]/'output'
_startup_root.mkdir(exist_ok=True)
os.environ['STUDYFORGE_DATA_DIR']=tempfile.mkdtemp(prefix='security-test-startup-',dir=_startup_root)

from studyforge import core, providers
from studyforge.server import app
from tests.helpers import register_browser


@pytest.fixture(autouse=True)
def isolate_provider_configuration(monkeypatch):
    for key in list(os.environ):
        if key.startswith(('STUDYFORGE_AI_', 'STUDYFORGE_GEMINI_', 'STUDYFORGE_EMBEDDING',
                           'STUDYFORGE_WEB_SEARCH_')) or key in (
            'OPENAI_API_KEY', 'GOOGLE_API_KEY', 'GEMINI_API_KEY', 'STUDYFORGE_CHAT_MODEL',
            'STUDYFORGE_OPENAI_MODEL', 'ADZUNA_APP_ID', 'ADZUNA_APP_KEY',
            'BRAVE_SEARCH_API_KEY', 'SEARXNG_BASE_URL', 'STUDYFORGE_ALLOW_LOCAL_SEARCH',
        ):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('STUDYFORGE_AI_PROVIDER', 'openai')
    monkeypatch.setenv('STUDYFORGE_JOB_PROVIDER', 'himalayas')
    with providers._check_lock:
        providers._checks.clear()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(core, 'DATA', tmp_path)
    monkeypatch.setattr(core, 'UPLOADS', tmp_path / 'uploads')
    core.init()
    with TestClient(app) as browser:
        register_browser(browser)
        response = browser.get('/api/bootstrap')
        assert response.status_code == 200
        yield browser


@pytest.fixture
def offline_ai(monkeypatch):
    """Install a deterministic Markdown-speaking chat model for contract tests."""
    monkeypatch.setenv('STUDYFORGE_AI_API_KEY', 'offline-fixture-key')
    seen = []

    def reply(system, messages):
        seen.append({'system': system, 'messages': messages})
        prompt = messages[-1]['content']
        if 'supplied excerpts as evidence' in system:
            return 'The document says xylem carries water upward [S1].'
        lower = prompt.casefold()
        if 'hello' in lower:
            message = 'Hello! How can I help you today?'
        elif 'what is python' in lower:
            message = 'Python is a readable, general-purpose programming language.'
        elif 'give me an example' in lower:
            message = 'For example:\n```python\nprint("Hello, world!")\n```'
        elif 'factorial' in lower:
            message = '```python\ndef factorial(n):\n    return 1 if n < 2 else n * factorial(n - 1)\n```'
        elif 'integration' in lower and 'simply' not in lower:
            message = 'Integration by substitution reverses the chain rule: let $u=g(x)$.'
        elif 'simply' in lower or 'another way' in lower:
            message = 'Think of substitution as renaming a complicated inner expression so the integral is familiar.'
        elif 'thanks' in lower:
            message = "You're welcome!"
        else:
            message = 'Here is a direct, conversational response.'
        return message

    monkeypatch.setattr(providers, 'chat_text', reply)
    return seen


@pytest.fixture
def same_origin_headers(client):
    return {'X-StudyForge-Request': '1','X-CSRF-Token':client.get('/api/auth/session').json()['csrf_token']}
