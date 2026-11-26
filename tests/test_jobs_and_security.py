"""Offline Student Jobs and HTTP security regressions."""
import time

import httpx

from studyforge import jobs


def test_provider_connect_failure_is_reported_as_unreachable(monkeypatch):
    from studyforge import providers
    request=httpx.Request('POST','https://integrate.api.nvidia.com/v1/chat/completions')
    monkeypatch.setattr(httpx.Client,'stream',lambda *args,**kwargs: (_ for _ in ()).throw(
        httpx.ConnectError('blocked',request=request)))
    try:providers._request_json(str(request.url),{}, {})
    except providers.ServiceError as error:assert error.code=='provider_unreachable'
    else:raise AssertionError('Connection failure was not surfaced')


def himalayas_listing(**values):
    return {
        'guid': 'https://himalayas.app/companies/privacy-safe/jobs/student-intern',
        'applicationLink': 'https://himalayas.app/companies/privacy-safe/jobs/student-intern/apply?utm_source=api',
        'title': 'Remote Python Student Intern',
        'companyName': 'Privacy Safe Example',
        'employmentType': 'Intern',
        'excerpt': 'Python research and documentation, up to 20 hours per week.',
        'locationRestrictions': ['France'],
        'expiryDate': time.time() + 86400,
        'pubDate': time.time() - 3600,
    } | values


def test_himalayas_contract_source_links_and_filters(client, same_origin_headers, monkeypatch):
    listing = himalayas_listing()
    original = httpx.Client
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={'jobs': [listing]})

    monkeypatch.setattr(httpx, 'Client', lambda **values: original(transport=httpx.MockTransport(handler), **values))
    saved = client.post('/api/v2/jobs/preferences', headers=same_origin_headers, json={
        'query': 'Python', 'skills': ['Python'], 'location': 'FR', 'remote': 'remote',
        'employment_type': 'internship', 'weekly_hours': 20, 'city': '', 'provider': 'himalayas',
        'include_unknown_hours': True, 'skill_match': 'rank',
    })
    assert saved.status_code == 200
    response = client.get('/api/v2/jobs/search?provider=himalayas&query=Python&location=FR&remote=remote&type=internship&max_hours=20')
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body['jobs']) == 1
    job = body['jobs'][0]
    assert job['provider'] == 'Himalayas'
    assert job['source_url'] == listing['guid'] and job['link'] == listing['applicationLink']
    assert job['weekly_hours'] == 20 and any('Python' in reason for reason in job['match_reasons'])
    assert seen[0].url.host == 'himalayas.app' and seen[0].url.path == '/jobs/api/search'
    assert body['coverage'] == jobs.COVERAGE + ' Adzuna covers French locations; work mode and hours may be unspecified.'


def test_himalayas_does_not_fabricate_onsite_jobs(client):
    response = client.get('/api/v2/jobs/search?provider=himalayas&remote=onsite&type=internship')
    assert response.status_code == 200
    assert response.json()['jobs'] == []
    assert 'no onsite listings' in response.json()['notice']


def test_job_adapter_rejects_unsafe_source_urls(client, monkeypatch):
    original = httpx.Client
    unsafe = himalayas_listing(applicationLink='javascript:alert(1)')
    monkeypatch.setattr(
        httpx, 'Client',
        lambda **values: original(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={'jobs': [unsafe]})), **values),
    )
    assert client.get('/api/v2/jobs/search?provider=himalayas&remote=remote&type=internship').json()['jobs'] == []


def test_mutating_api_requires_same_origin_header(client):
    response = client.post('/api/v2/chat/sessions', json={})
    assert response.status_code == 403
    assert response.json()['error']['code'] == 'same_origin_required'


def test_cross_origin_post_is_rejected(client, same_origin_headers):
    response = client.post(
        '/api/v2/chat/sessions', headers={**same_origin_headers, 'Origin': 'https://attacker.invalid'}, json={}
    )
    assert response.status_code == 403 and response.json()['error']['code'] == 'origin_denied'


def test_security_headers_and_private_cache_policy(client):
    page = client.get('/')
    assert "frame-ancestors 'none'" in page.headers['content-security-policy']
    assert page.headers['x-content-type-options'] == 'nosniff'
    assert page.headers['referrer-policy'] == 'same-origin'
    api = client.get('/api/bootstrap')
    assert api.headers['cache-control'] == 'no-store'
    assert api.headers['x-request-id']


def test_private_document_file_allows_only_same_origin_preview(client, same_origin_headers):
    upload = client.post(
        '/api/v2/documents', headers=same_origin_headers,
        files={'file': ('preview.txt', b'Private preview content with enough readable text for indexing.')},
    ).json()
    response = client.get(f"/api/v2/documents/{upload['id']}/file")
    assert response.status_code == 200
    policy = response.headers['content-security-policy']
    assert "frame-ancestors 'self'" in policy and "frame-ancestors 'none'" not in policy


def test_upload_limits_and_filename_safety(client, same_origin_headers):
    invalid = client.post(
        '/api/v2/documents', headers=same_origin_headers,
        files={'file': ('../../malware.exe', b'not allowed content')},
    )
    assert invalid.status_code == 400
    assert invalid.json()['error']['code'] == 'invalid_request'
