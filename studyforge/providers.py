"""Server-only OpenAI-compatible and native Gemini adapters, with safe diagnostics."""
from __future__ import annotations

import json
import logging
import math
import os
import hashlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

_checks = {}
_check_lock = threading.Lock()
GEMINI_BASE = 'https://generativelanguage.googleapis.com/v1beta'
logger=logging.getLogger(__name__)
_request_slots=threading.BoundedSemaphore(4)


def is_nvidia(url=None):
    return urlsplit(url or os.getenv('STUDYFORGE_AI_BASE_URL','')).hostname=='integrate.api.nvidia.com'


def request_timeout_seconds(url=None):
    # NVIDIA's hosted models can take almost two minutes to return headers.
    # The tutor extends its lease beyond this budget; keep other adapters unchanged.
    return 240 if is_nvidia(url) else 60


def provider_name():
    return os.getenv('STUDYFORGE_AI_PROVIDER','openai').strip().lower() or 'openai'


def gemini_key():
    return os.getenv('GEMINI_API_KEY','').strip() or os.getenv('GOOGLE_API_KEY','').strip()


def chat_model():
    if provider_name()=='gemini':
        return os.getenv('STUDYFORGE_GEMINI_CHAT_MODEL','gemini-3.1-flash-lite').strip()
    return os.getenv('STUDYFORGE_CHAT_MODEL', os.getenv('STUDYFORGE_OPENAI_MODEL','gpt-4o-mini')).strip()


def embedding_provider():
    if os.getenv('STUDYFORGE_EMBEDDINGS','api')=='local':return 'local'
    name=os.getenv('STUDYFORGE_EMBEDDING_PROVIDER','auto').strip().lower()
    return ('local' if provider_name()=='offline' else provider_name()) if name in ('','auto') else name


def _openai_configured():
    if api_key():return True
    try:return urlsplit(os.getenv('STUDYFORGE_AI_BASE_URL','')).hostname in ('localhost','127.0.0.1','::1')
    except ValueError:return False


class ServiceError(Exception):
    def __init__(self, code: str, message: str, status: int = 503):
        self.code, self.message, self.status = code, message, status
        super().__init__(message)


def api_key():
    return os.getenv('STUDYFORGE_AI_API_KEY', '').strip() or os.getenv('OPENAI_API_KEY', '').strip()


def configured():
    if provider_name()=='gemini':return bool(gemini_key())
    if provider_name()=='openai':return _openai_configured()
    return False


def embeddings_configured():
    if embedding_provider()=='gemini':return bool(gemini_key())
    if embedding_provider()=='openai':return _openai_configured()
    return False


def _gemini_model(model):
    # Model names are server configuration, never request-controlled URLs.
    model=model.removeprefix('models/')
    if not re.fullmatch(r'[a-zA-Z0-9._-]{1,120}',model):
        raise ServiceError('provider_config','Invalid Gemini model name in server configuration.')
    return model


def gemini_dimensions():
    try:
        value=int(os.getenv('STUDYFORGE_GEMINI_EMBEDDING_DIMENSIONS','768'))
        if not 128<=value<=3072:raise ValueError()
        return value
    except ValueError:raise ServiceError('provider_config','Gemini embedding dimensions must be between 128 and 3072.') from None


def embedding_namespace():
    if embedding_provider()=='gemini':
        return f'gemini:{_gemini_model(embedding_model())}:{gemini_dimensions()}:retrieval-prefix-v1'
    if embedding_provider()=='openai' and is_nvidia():
        dimensions=embedding_dimensions()
        base=hashlib.sha256(base_url().encode()).hexdigest()[:12]
        return f'nvidia:{base}:{embedding_model()}:{dimensions or "native"}:passage-query-v1'
    # Preserve existing OpenAI vector IDs; they remain reusable after this upgrade.
    return 'api:'+hashlib.sha256(base_url().encode()).hexdigest()[:12]+':'+embedding_model()


def consent_profile():
    """Consent is bound to the selected processors, not transferable to another vendor."""
    settings=sorted({('openai:'+os.getenv('STUDYFORGE_AI_BASE_URL','https://api.openai.com/v1').rstrip('/')) if name=='openai' else name
                     for name in (provider_name(),embedding_provider()) if name not in ('local','offline')})
    return hashlib.sha256(json.dumps(settings).encode()).hexdigest()


def _check_key(component):
    name=provider_name() if component=='chat' else embedding_provider()
    model=chat_model() if component=='chat' else embedding_model()
    secret=gemini_key() if name=='gemini' else api_key()
    settings=[name,model,hashlib.sha256(secret.encode()).hexdigest()]
    if name=='openai':settings.append(os.getenv('STUDYFORGE_AI_BASE_URL','https://api.openai.com/v1'))
    if component=='embeddings':settings.extend([embedding_provider(),os.getenv('STUDYFORGE_GEMINI_EMBEDDING_DIMENSIONS','768'),
                                                os.getenv('STUDYFORGE_EMBEDDING_DIMENSIONS','')])
    return hashlib.sha256(json.dumps(settings).encode()).hexdigest()


def _record_check(component, state, code=None, message=None):
    with _check_lock:
        _checks[_check_key(component)]={'state':state,'checked_at':datetime.now(timezone.utc).isoformat(),
                                       'time':time.monotonic(),'code':code,'message':message}


def status():
    result={}
    for component in ('chat','embeddings'):
        name=provider_name() if component=='chat' else embedding_provider()
        enabled=configured() if component=='chat' else embeddings_configured()
        with _check_lock:checked=dict(_checks.get(_check_key(component),{}))
        if checked and time.monotonic()-checked.pop('time')>300:checked={}
        result[component]={'provider':name,'model':chat_model() if component=='chat' else embedding_model(),
                           'configured':enabled,'state':('unverified' if enabled else 'not_configured'),**checked}
        if name=='openai':
            result[component]['service']='NVIDIA' if is_nvidia() else 'OpenAI-compatible'
            result[component]['request_timeout_seconds']=request_timeout_seconds()
        if not enabled:
            result[component]['setup_hint']=('Set GEMINI_API_KEY in the private server .env file.' if name=='gemini' else
                ('Set STUDYFORGE_AI_API_KEY or configure a local OpenAI-compatible base URL.' if name=='openai' else 'Local lexical mode; no external semantic model is selected.'))
    embedding=result['embeddings']
    if embedding['provider']=='local' or not embedding['configured']:
        retrieval={'mode':'lexical_fallback','state':'available','semantic_online':False,
                   'label':'Local lexical fallback active; no semantic embedding model is selected.'}
    elif embedding['state']=='available':
        retrieval={'mode':'semantic','state':'available','semantic_online':True,
                   'label':'Semantic embeddings verified online; lexical scoring remains part of hybrid ranking.'}
    elif embedding['state']=='error':
        retrieval={'mode':'lexical_fallback','state':'available','semantic_online':False,
                   'label':'Semantic embeddings are unavailable; local lexical fallback is active.',
                   'reason_code':embedding.get('code')}
    else:
        retrieval={'mode':'semantic_pending_verification','state':'unverified','semantic_online':False,
                   'label':'Semantic embeddings are configured but not live-verified; lexical fallback is ready.'}
    result['retrieval']=retrieval
    return result


def check_connection():
    """Explicit diagnostic request; uses synthetic text, never student documents."""
    for component in ('chat','embeddings'):
        enabled=configured() if component=='chat' else embeddings_configured()
        if not enabled:continue
        try:
            if component=='chat':chat_json('Return only JSON: {"ok":true}',[{'role':'user','content':'StudyForge connectivity check'}])
            else:embeddings(['StudyForge synthetic connectivity check'])
        except ServiceError as exc:_record_check(component,'error',exc.code,exc.message)
    return status()


def base_url():
    url = os.getenv('STUDYFORGE_AI_BASE_URL', 'https://api.openai.com/v1').rstrip('/')
    parsed = urlsplit(url)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.hostname:
        raise ServiceError('provider_config', 'Invalid server AI provider configuration.')
    if parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1')):
        raise ServiceError('provider_config', 'AI providers require HTTPS, except for a local model server.')
    return url


def _request_json(url, payload, headers):
    if not _request_slots.acquire(blocking=False):
        raise ServiceError('ai_busy','AI processing is busy. Please try again shortly.',429)
    try:return _bounded_request_json(url,payload,headers)
    finally:_request_slots.release()


def _bounded_request_json(url,payload,headers):
    """Bounded transport shared by adapters. Upstream response bodies never escape."""
    started=time.monotonic();phase='response headers'
    try:
        budget=request_timeout_seconds(url)
        deadline=time.monotonic()+budget
        with httpx.Client(timeout=httpx.Timeout(budget, connect=8), follow_redirects=False) as client:
            with client.stream('POST',url,json=payload,headers=headers) as response:
                phase='response content'
                if response.status_code == 202:
                    raise ServiceError('provider_pending','The AI provider is still processing this request. Please retry later; your conversation is unchanged.',503)
                if response.status_code == 429:
                    raise ServiceError('provider_rate_limit','The AI provider is rate limited or its quota is exhausted. Please retry later.',429)
                if response.status_code in (401,403):
                    raise ServiceError('provider_auth','The AI credentials or model permissions were rejected. Check server configuration.')
                if response.status_code in (404,410):
                    raise ServiceError('model_unavailable','The configured AI model was not found or was retired. Check its name and availability.',502)
                if response.status_code in (400,422):
                    raise ServiceError('provider_request','The AI provider rejected the model settings or input. Check the configured models.',502)
                if response.status_code >= 300:
                    raise ServiceError('provider_unavailable','The AI provider could not complete this request. Your conversation is unchanged.')
                raw=bytearray()
                # Bound streamed NVIDIA content after its possibly slow headers;
                # keep the existing non-streaming adapters' idle timeout unchanged.
                if payload.get('stream'):
                    remaining=deadline-time.monotonic()
                    if remaining<=0:raise httpx.ReadTimeout('Provider deadline elapsed')
                    response.request.extensions.setdefault('timeout',{})['read']=min(60,remaining)
                for block in response.iter_bytes():
                    if time.monotonic()>deadline:raise httpx.ReadTimeout('Provider deadline elapsed')
                    raw.extend(block)
                    if len(raw)>8*1024*1024:raise ServiceError('provider_response','The AI provider returned an oversized response.',502)
        return _streamed_chat(raw) if payload.get('stream') else json.loads(raw)
    except httpx.TimeoutException:
        if is_nvidia(url):
            elapsed=round(time.monotonic()-started)
            raise ServiceError('provider_timeout',f'NVIDIA timed out waiting for {phase} after {elapsed} seconds. Retry; your conversation is unchanged.',504) from None
        raise ServiceError('provider_timeout','The AI provider timed out. Retry; your conversation is unchanged.',504) from None
    except httpx.ConnectError:
        raise ServiceError('provider_unreachable','The AI provider could not be reached from this server. Check network access and retry.',502) from None
    except (httpx.HTTPError,ValueError):
        raise ServiceError('provider_response','The AI provider returned an unreadable response. Please retry.',502) from None


def _streamed_chat(raw):
    """Collect bounded SSE content only; NVIDIA reasoning is never returned or stored."""
    try:
        parts=[];size=0;finish=None;done=False
        for line in raw.decode('utf-8').splitlines():
            if not line.startswith('data:'):continue
            value=line[5:].strip()
            if value=='[DONE]':done=True;break
            event=json.loads(value)
            if 'error' in event:raise ValueError()
            choices=event.get('choices') or []
            if not choices:continue
            if len(choices)!=1 or choices[0].get('index',0)!=0:raise ValueError()
            choice=choices[0]
            content=choice.get('delta',{}).get('content')
            if content is not None:
                if not isinstance(content,str):raise ValueError()
                size+=len(content)
                if size>24000:raise ValueError()
                parts.append(content)
            finish=choice.get('finish_reason') or finish
        if not done or finish!='stop' or not parts:raise ValueError()
        return {'choices':[{'finish_reason':finish,'message':{'content':''.join(parts)}}]}
    except (ValueError,UnicodeError,TypeError,KeyError,AttributeError):
        logger.warning('AI stream validation failed: completed=%s finish=%s characters=%s',done,
                       finish if finish in ('stop','length','content_filter','tool_calls',None) else 'invalid',size)
        raise ServiceError('provider_schema','The AI stream was incomplete or invalid. Retry; no progress was recorded.',502) from None


def post_json(route, payload):
    if not _openai_configured():
        raise ServiceError('ai_not_configured', 'Configure an AI provider on the server to enable conversational teaching.')
    headers = {'Content-Type': 'application/json'}
    if payload.get('stream'):headers['Accept']='text/event-stream'
    if api_key():
        headers['Authorization'] = 'Bearer ' + api_key()
    return _request_json(base_url()+route,payload,headers)


def _gemini_post(model, method, payload):
    if not gemini_key():raise ServiceError('ai_not_configured','Set GEMINI_API_KEY in the server .env file to enable Gemini.')
    return _request_json(f'{GEMINI_BASE}/models/{_gemini_model(model)}:{method}',payload,
                         {'Content-Type':'application/json','x-goog-api-key':gemini_key()})


def chat_json(system, messages, schema=None):
    try:
        if provider_name()=='gemini':
            result=_gemini_post(chat_model(),'generateContent',{
                'systemInstruction':{'parts':[{'text':system}]},
                'contents':[{'role':'model' if m['role']=='assistant' else 'user','parts':[{'text':m['content']}]} for m in messages],
                'generationConfig':{'responseMimeType':'application/json','maxOutputTokens':8192}})
            try:
                candidate=result['candidates'][0]
                if candidate.get('finishReason')!='STOP':raise ValueError()
                content=''.join(p['text'] for p in candidate['content']['parts'] if 'text' in p and not p.get('thought'))
                if not content or len(content)>24000:raise ValueError()
                obj=json.loads(content)
                if not isinstance(obj,dict):raise ValueError()
            except (KeyError,TypeError,IndexError,ValueError):
                raise ServiceError('provider_schema','Gemini returned blocked, incomplete or invalid JSON. Retry; no progress was recorded.',502) from None
        elif provider_name()=='openai':obj=_openai_chat_json(system,messages,schema)
        else:raise ServiceError('ai_not_configured','No supported generative AI provider is configured.')
        _record_check('chat','available')
        return obj
    except ServiceError as exc:
        _record_check('chat','error',exc.code,exc.message)
        raise


def chat_text(system, messages):
    """Return bounded assistant Markdown without forcing code through JSON escaping."""
    try:
        if provider_name() == 'gemini':
            result = _gemini_post(chat_model(), 'generateContent', {
                'systemInstruction': {'parts': [{'text': system}]},
                'contents': [
                    {'role': 'model' if message['role'] == 'assistant' else 'user',
                     'parts': [{'text': message['content']}]}
                    for message in messages
                ],
                'generationConfig': {'maxOutputTokens': 4096},
            })
            try:
                candidate = result['candidates'][0]
                if candidate.get('finishReason') != 'STOP':
                    raise ValueError()
                content = ''.join(
                    part['text'] for part in candidate['content']['parts']
                    if 'text' in part and not part.get('thought')
                )
            except (KeyError, TypeError, IndexError, ValueError):
                raise ServiceError('provider_schema', 'The AI response was incomplete. Please retry.', 502) from None
        elif provider_name() == 'openai':
            payload = {
                'model': chat_model(),
                'messages': [{'role': 'system', 'content': system}, *messages],
                'max_completion_tokens': 4096,
            }
            if is_nvidia():
                payload.pop('max_completion_tokens')
                payload['max_tokens'] = 4096
                if chat_model() == 'nvidia/nemotron-3.5-lightning-30b-a3b':
                    payload.update(
                        stream=False, temperature=0.2,
                        chat_template_kwargs={'enable_thinking': False},
                    )
                else:
                    payload['stream'] = True
            result = post_json('/chat/completions', payload)
            try:
                choice = result['choices'][0]
                if choice.get('finish_reason') != 'stop':
                    raise ValueError()
                if choice['message'].get('tool_calls') or choice['message'].get('function_call'):
                    raise ValueError()
                content = choice['message']['content']
            except (KeyError, TypeError, IndexError, ValueError):
                raise ServiceError('provider_schema', 'The AI response was incomplete. Please retry.', 502) from None
        else:
            raise ServiceError('ai_not_configured', 'No supported generative AI provider is configured.')
        if not isinstance(content, str) or not content.strip() or len(content) > 16000:
            raise ServiceError('provider_schema', 'The AI response was empty or too large. Please retry.', 502)
        _record_check('chat', 'available')
        return content.strip()
    except ServiceError as exc:
        _record_check('chat', 'error', exc.code, exc.message)
        raise


def supports_tutor_schema():
    return provider_name()=='openai' and is_nvidia() and chat_model()=='nvidia/nemotron-3.5-lightning-30b-a3b'


def tutor_json(system,messages,schema):
    """Constrain supported NVIDIA tutor responses without changing other adapters."""
    if supports_tutor_schema():
        return chat_json(system,messages,schema=schema)
    return chat_json(system,messages)


def _openai_chat_json(system,messages,schema=None):
    payload = {
        'model': chat_model(),
        'messages': [{'role': 'system', 'content': system}, *messages],
        'response_format': {'type': 'json_object'},
        'max_completion_tokens': 4096,
    }
    if is_nvidia():
        # NVIDIA uses max_tokens. Nemotron's constrained JSON endpoint is more
        # reliable non-streaming: some successful SSE connections terminate at
        # the proxy before the final [DONE] frame, while the bounded JSON response
        # completes atomically. Other NVIDIA models retain the SSE adapter.
        payload.pop('max_completion_tokens');payload.pop('response_format')
        payload.update(max_tokens=4096)
        if chat_model() in ('openai/gpt-oss-20b','openai/gpt-oss-120b'):
            payload['stream']=True
            payload['reasoning_effort']='low'
        elif chat_model()=='nvidia/nemotron-3.5-lightning-30b-a3b':
            # NVIDIA's model guide requires thinking off for reliable constrained JSON.
            payload['stream']=False
            payload['chat_template_kwargs']={'enable_thinking':False}
            payload['response_format']={'type':'json_object'}
            payload['temperature']=0.0
            if schema:
                payload['response_format']={'type':'json_schema','json_schema':{'name':'studyforge_tutor_turn','schema':schema}}
        else:
            payload['stream']=True
    result = post_json('/chat/completions',payload)
    try:
        choice = result['choices'][0]
        if choice.get('finish_reason') != 'stop':
            raise ValueError('incomplete')
        content = choice['message']['content']
        if not isinstance(content, str) or len(content) > 24000:
            raise ValueError('invalid content')
        obj=json.loads(content)
        if not isinstance(obj,dict):raise ValueError('invalid JSON object')
        return obj
    except (KeyError, TypeError, IndexError, ValueError):
        raise ServiceError('provider_schema', 'The AI response was incomplete or invalid. Please retry.', 502) from None


def embedding_model():
    if embedding_provider()=='gemini':return os.getenv('STUDYFORGE_GEMINI_EMBEDDING_MODEL','gemini-embedding-2').strip()
    if embedding_provider()=='local':return 'local-lexical-hash-v1:512'
    default='nvidia/nemotron-3.5-embed-1b' if is_nvidia() else 'text-embedding-3-small'
    return os.getenv('STUDYFORGE_EMBEDDING_MODEL', default).strip()


def embedding_dimensions():
    value=os.getenv('STUDYFORGE_EMBEDDING_DIMENSIONS','').strip()
    if not value:
        # The approved NVIDIA replacement is always pinned explicitly, including
        # installations that rely on the server-side default model.
        return 2048 if embedding_model()=='nvidia/nemotron-3.5-embed-1b' else None
    try:
        dimensions=int(value)
        if embedding_model()=='nvidia/nemotron-3.5-embed-1b':
            if not 128<=dimensions<=2048:raise ValueError()
        elif not 8<=dimensions<=8192:raise ValueError()
        return dimensions
    except ValueError:
        if embedding_model()=='nvidia/nemotron-3.5-embed-1b':
            message='Nemotron 3.5 embedding dimensions must be an integer between 128 and 2048.'
        else:message='Embedding dimensions must be an integer between 8 and 8192.'
        raise ServiceError('provider_config',message) from None


def embeddings(texts, purpose='document'):
    try:
        if embedding_provider()=='gemini':
            model=_gemini_model(embedding_model())
            def embed_one(text):
                payload={'model':'models/'+model,'content':{'parts':[{'text':text}]},'outputDimensionality':gemini_dimensions()}
                if model=='gemini-embedding-001':payload['taskType']='RETRIEVAL_QUERY' if purpose=='query' else 'RETRIEVAL_DOCUMENT'
                elif model=='gemini-embedding-2':
                    payload['content']['parts'][0]['text']=('task: search result | query: ' if purpose=='query' else 'title: none | text: ')+text
                else:raise ServiceError('provider_config','Use a supported Gemini embedding model: gemini-embedding-2 or gemini-embedding-001.')
                response=_gemini_post(model,'embedContent',payload)
                try:return response['embedding']['values']
                except (KeyError,TypeError):raise ServiceError('embedding_schema','Gemini returned an invalid embedding.',502) from None
            # One input per request avoids Embedding 2 aggregating several chunks
            # into a single vector. Executor.map preserves chunk/input ordering.
            with ThreadPoolExecutor(max_workers=min(3,max(1,len(texts)))) as pool:
                vectors=list(pool.map(embed_one,texts))
            vectors=_normalize_vectors(vectors,len(texts))
            if any(len(v)!=gemini_dimensions() for v in vectors):raise ServiceError('embedding_dimension','Gemini returned unexpected embedding dimensions.',502)
        elif embedding_provider()=='openai':vectors=_openai_embeddings(texts,purpose)
        else:raise ServiceError('embeddings_not_configured','No semantic embedding provider is configured.')
        _record_check('embeddings','available')
        return vectors
    except ServiceError as exc:
        _record_check('embeddings','error',exc.code,exc.message)
        raise


def query_embedding(text):
    return embeddings([text],purpose='query')[0]


def _openai_embeddings(texts,purpose='document'):
    payload={'model':embedding_model(),'input':texts,'encoding_format':'float'}
    if is_nvidia():
        # NVIDIA retrieval models are asymmetric bi-encoders. The hosted API
        # requires passage mode while indexing and query mode while searching.
        payload.update(input_type='query' if purpose=='query' else 'passage',truncate='END')
        dimensions=embedding_dimensions()
        if dimensions is not None:payload['dimensions']=dimensions
    result = post_json('/embeddings', payload)
    try:
        data = sorted(result['data'], key=lambda row: row['index'])
        if [row['index'] for row in data] != list(range(len(texts))):
            raise ValueError('wrong count')
        return _normalize_vectors([row['embedding'] for row in data],len(texts))
    except (KeyError, ValueError, TypeError):
        raise ServiceError('embedding_schema', 'The embedding provider returned incompatible vectors.', 502) from None


def _normalize_vectors(raw,count):
    try:
        if len(raw)!=count or not raw:raise ValueError()
        vectors=[]
        for vector in raw:
            if not isinstance(vector, list) or not 8 <= len(vector) <= 8192:
                raise ValueError('dimension')
            if any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in vector):
                raise ValueError('vector')
            norm = math.sqrt(sum(v*v for v in vector))
            if not norm or not math.isfinite(norm):
                raise ValueError('zero vector')
            vectors.append([v / norm for v in vector])
        if len({len(v) for v in vectors}) != 1:
            raise ValueError('mixed dimensions')
        return vectors
    except (KeyError, ValueError, TypeError):
        raise ServiceError('embedding_schema', 'The embedding provider returned incompatible vectors.', 502) from None
