"""Bounded, configurable web search with explicit trust and failure boundaries."""
from __future__ import annotations

import ipaddress
import os
import re
import socket
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from . import providers


MAX_RESPONSE_BYTES = 1_000_000
MAX_RESULTS = 6


def provider_name():
    value=os.getenv('STUDYFORGE_WEB_SEARCH_PROVIDER','').strip().casefold()
    if value in ('brave','searxng'):
        return value
    if os.getenv('BRAVE_SEARCH_API_KEY','').strip():
        return 'brave'
    if os.getenv('SEARXNG_BASE_URL','').strip():
        return 'searxng'
    return 'disabled'


def configured():
    provider=provider_name()
    return ((provider=='brave' and bool(os.getenv('BRAVE_SEARCH_API_KEY','').strip())) or
            (provider=='searxng' and bool(os.getenv('SEARXNG_BASE_URL','').strip())))


def status():
    provider=provider_name()
    return {
        'provider': provider,
        'configured': configured(),
        'mode': ('hosted API' if provider=='brave' else
                 'self-hosted metasearch' if provider=='searxng' else 'disabled'),
        'notice': ('Search results are untrusted external excerpts and are cited with dated URLs.'
                   if configured() else
                   'Set Brave or SearXNG server configuration to enable live web search.'),
    }


def current_information_intent(text):
    value=' '.join(text.casefold().split())
    return bool(re.search(
        r'\b(?:latest|current|currently|today|tonight|yesterday|this week|this month|'
        r'right now|recent|recently|news|weather|price|score|schedule|release|version|'
        r'president|prime minister|ceo|exchange rate|stock|202[4-9])\b|'
        r'\b(?:search|browse|look up|find online|on the web|web search)\b',value))


def _is_public_address(value):
    address=ipaddress.ip_address(value)
    return not (address.is_private or address.is_loopback or address.is_link_local or
                address.is_reserved or address.is_multicast or address.is_unspecified)


def _safe_result_url(value):
    try:
        parsed=urlsplit(str(value))
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:
            return ''
        try:
            if not _is_public_address(parsed.hostname):
                return ''
        except ValueError:
            pass
        return parsed.geturl()
    except ValueError:
        return ''


def _searxng_endpoint():
    raw=os.getenv('SEARXNG_BASE_URL','').strip().rstrip('/')
    try:
        parsed=urlsplit(raw)
    except ValueError:
        parsed=None
    if not parsed or parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:
        raise providers.ServiceError('web_search_config','SEARXNG_BASE_URL must be a valid HTTP(S) origin.',503)
    allow_local=os.getenv('STUDYFORGE_ALLOW_LOCAL_SEARCH','0')=='1'
    if parsed.scheme!='https' and not (allow_local and parsed.hostname in ('localhost','127.0.0.1','::1')):
        raise providers.ServiceError('web_search_config','SearXNG must use HTTPS unless explicit local search is enabled.',503)
    try:
        addresses={item[4][0] for item in socket.getaddrinfo(parsed.hostname,parsed.port or (443 if parsed.scheme=='https' else 80),type=socket.SOCK_STREAM)}
    except OSError:
        raise providers.ServiceError('web_search_dns','The configured SearXNG host could not be resolved.',502) from None
    if any(not _is_public_address(address) for address in addresses):
        local_ok=allow_local and parsed.hostname in ('localhost','127.0.0.1','::1')
        if not local_ok:
            raise providers.ServiceError('web_search_ssrf','The configured SearXNG host resolves to a non-public address.',503)
    return raw+'/search'


def _get_json(url,*,headers=None,params=None):
    timeout=httpx.Timeout(10.0,connect=5.0)
    try:
        with httpx.Client(timeout=timeout,follow_redirects=False) as client:
            with client.stream('GET',url,headers=headers,params=params) as response:
                if response.is_redirect:
                    raise providers.ServiceError('web_search_redirect','The search provider returned an unexpected redirect.',502)
                if response.status_code in (401,403):
                    raise providers.ServiceError('web_search_auth','The web search credential was rejected.',503)
                if response.status_code>=400:
                    raise providers.ServiceError('web_search_failed',f'Web search failed with HTTP {response.status_code}.',502)
                chunks=[];size=0
                for chunk in response.iter_bytes():
                    size+=len(chunk)
                    if size>MAX_RESPONSE_BYTES:
                        raise providers.ServiceError('web_search_too_large','The search response exceeded the 1 MB safety limit.',502)
                    chunks.append(chunk)
                try:
                    return response.json() if not chunks else __import__('json').loads(b''.join(chunks))
                except Exception:
                    raise providers.ServiceError('web_search_invalid','The search provider returned invalid JSON.',502) from None
    except providers.ServiceError:
        raise
    except httpx.TimeoutException:
        raise providers.ServiceError('web_search_timeout','Web search timed out after 10 seconds.',504) from None
    except httpx.HTTPError:
        raise providers.ServiceError('web_search_unreachable','The web search provider is unreachable.',502) from None


def search(query,limit=5):
    query=' '.join(str(query).split())[:300]
    if not query:
        raise ValueError('Enter a web search query')
    if not configured():
        raise providers.ServiceError('web_search_unavailable','Live web search is not configured on this server.',503)
    provider=provider_name();limit=max(1,min(int(limit),MAX_RESULTS))
    if provider=='brave':
        payload=_get_json(
            'https://api.search.brave.com/res/v1/web/search',
            headers={'Accept':'application/json','X-Subscription-Token':os.environ['BRAVE_SEARCH_API_KEY'].strip()},
            params={'q':query,'count':limit,'safesearch':'moderate','text_decorations':'false'},
        )
        raw=(payload.get('web') or {}).get('results') or []
        values=[{'title':item.get('title'),'url':item.get('url'),'snippet':item.get('description'),
                 'published_at':item.get('page_age') or item.get('age') or ''} for item in raw]
    else:
        payload=_get_json(_searxng_endpoint(),params={'q':query,'format':'json','safesearch':1,'language':'auto'})
        values=[{'title':item.get('title'),'url':item.get('url'),'snippet':item.get('content'),
                 'published_at':item.get('publishedDate') or item.get('published_date') or ''}
                for item in payload.get('results',[])]
    now=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    results=[]
    for item in values:
        url=_safe_result_url(item.get('url'))
        title=' '.join(str(item.get('title') or '').split())[:240]
        snippet=' '.join(str(item.get('snippet') or '').split())[:1200]
        if not url or not title or not snippet:
            continue
        results.append({
            'type':'web','title':title,'url':url,'snippet':snippet,
            'published_at':' '.join(str(item.get('published_at') or '').split())[:80],
            'retrieved_at':now,'provider':provider,'untrusted':True,
        })
        if len(results)>=limit:
            break
    if not results:
        raise providers.ServiceError('web_search_empty','Live web search returned no usable results.',502)
    return results
