"""Bounded, incremental OpenAI-compatible streaming. No tools or reasoning output."""
from __future__ import annotations

import asyncio
import codecs
import json
import time

import httpx

from . import providers

MAX_TEXT = 64000


def schema_error():
    return providers.ServiceError('provider_schema',
        'The AI stream was incomplete or invalid. No answer was saved. Please retry.', 502)


class SSEDecoder:
    """Strict UTF-8, CR/LF/CRLF, multiple data lines and arbitrary byte boundaries."""
    def __init__(self):
        self.decoder = codecs.getincrementaldecoder('utf-8-sig')('strict')
        self.buffer = ''
        self.lines = []
        self.size = 0

    def feed(self, raw, final=False):
        self.buffer += self.decoder.decode(raw, final=final)
        events = []
        while True:
            positions = [i for i in (self.buffer.find('\r'), self.buffer.find('\n')) if i >= 0]
            if not positions:
                break
            end = min(positions)
            if self.buffer[end:] == '\r' and not final:
                break
            width = 2 if self.buffer[end:end+2] == '\r\n' else 1
            line, self.buffer = self.buffer[:end], self.buffer[end+width:]
            if not line:
                if self.lines:
                    events.append('\n'.join(self.lines))
                self.lines = []
                self.size = 0
            elif line.startswith('data:'):
                value = line[5:]
                self.lines.append(value[1:] if value.startswith(' ') else value)
                self.size += len(value)
            if self.size > 131072:
                raise schema_error()
        if len(self.buffer) > 131072:
            raise schema_error()
        if final and (self.buffer or self.lines):
            raise schema_error()
        return events


def check_status(code):
    if code == 200:
        return
    if code == 429:
        raise providers.ServiceError('provider_rate_limit', 'The AI provider is busy. Please retry shortly.', 429)
    if code in (401, 403):
        raise providers.ServiceError('provider_auth', 'The server AI credentials were rejected. Contact the administrator.', 503)
    raise providers.ServiceError('provider_unavailable', 'The AI provider could not start a stream. Please retry.', 503)


async def chat_text(system, messages):
    """Yield real content deltas; normal exhaustion certifies the provider finish."""
    if not providers._request_slots.acquire(blocking=False):
        raise providers.ServiceError('provider_busy', 'AI capacity is busy. Please retry shortly.', 503)
    try:
        budget = providers.request_timeout_seconds()
        deadline = time.monotonic() + budget
        payload = {'model': providers.chat_model(), 'messages': [
            {'role': 'system', 'content': system}, *messages], 'stream': True,
            'max_completion_tokens': 4096}
        if providers.is_nvidia():
            payload.pop('max_completion_tokens')
            payload.update(max_tokens=4096, temperature=0.2,
                           chat_template_kwargs={'enable_thinking': False})
        headers = {'Authorization': 'Bearer ' + providers.api_key(), 'Accept': 'text/event-stream'}
        async with httpx.AsyncClient(timeout=httpx.Timeout(budget, connect=8), follow_redirects=False) as client:
            async with asyncio.timeout(budget):
                # This timeout bounds headers. Per-read deadlines below bound the entire stream.
                response = await client.send(client.build_request('POST', providers.base_url() +
                    '/chat/completions', json=payload, headers=headers), stream=True)
            try:
                check_status(response.status_code)
                if 'text/event-stream' not in response.headers.get('content-type', '').lower():
                    raise schema_error()
                decoder = SSEDecoder()
                iterator = response.aiter_bytes().__aiter__()
                size = chars = 0
                finish = None
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    try:
                        raw = await asyncio.wait_for(anext(iterator), min(60, remaining))
                    except StopAsyncIteration:
                        decoder.feed(b'', final=True)
                        raise schema_error()
                    size += len(raw)
                    if size > 8 * 1024 * 1024:
                        raise schema_error()
                    for event in decoder.feed(raw):
                        if event == '[DONE]':
                            if finish != 'stop' or not chars:
                                raise schema_error()
                            providers._record_check('chat', 'available', None, 'Streaming chat is available.')
                            return
                        obj = json.loads(event)
                        if not isinstance(obj, dict) or obj.get('error'):
                            raise schema_error()
                        choices = obj.get('choices', [])
                        if not choices:  # Optional usage-only event.
                            continue
                        if not isinstance(choices, list) or len(choices) != 1:
                            raise schema_error()
                        choice = choices[0]
                        if not isinstance(choice, dict) or choice.get('index') != 0:
                            raise schema_error()
                        delta = choice.get('delta', {})
                        if not isinstance(delta, dict) or delta.get('tool_calls') or delta.get('function_call'):
                            raise schema_error()
                        content = delta.get('content')
                        if content is not None:
                            if not isinstance(content, str) or (content and finish):
                                raise schema_error()
                            chars += len(content)
                            if chars > MAX_TEXT:
                                raise schema_error()
                            if content:
                                yield content
                        reason = choice.get('finish_reason')
                        if reason is not None:
                            if reason == 'length':
                                raise providers.ServiceError('provider_incomplete',
                                    'The AI reached its response limit. No answer was saved. Ask for a shorter answer or split the question.', 502)
                            if reason != 'stop' or finish is not None:
                                raise schema_error()
                            finish = reason
            finally:
                await response.aclose()
    except (TimeoutError, httpx.TimeoutException):
        raise providers.ServiceError('provider_timeout', 'The AI timed out. No answer was saved. Please retry.', 504) from None
    except httpx.HTTPError:
        raise providers.ServiceError('provider_unreachable', 'The AI connection was interrupted. No answer was saved. Please retry.', 503) from None
    except (UnicodeError, ValueError, TypeError, KeyError):
        raise schema_error() from None
    finally:
        providers._request_slots.release()
