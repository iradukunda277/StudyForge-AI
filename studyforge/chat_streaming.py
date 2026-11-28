"""SSE transport for the existing chat/RAG transaction, with cancellable upstream I/O."""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import threading
import time
from contextlib import aclosing

from . import auth, chat, core, provider_stream, providers

_workers = threading.BoundedSemaphore(4)


def event(kind, value):
    return ('event: ' + kind + '\ndata: ' + json.dumps(value, ensure_ascii=False) + '\n\n').encode('utf-8')


class Turn:
    def __init__(self, work, token):
        self.work = work
        self.token = token
        self.cancelled = threading.Event()
        self.future = None
        self.loop = None
        self.queue = None

    def guard(self, db=None):
        if self.cancelled.is_set():
            raise providers.ServiceError('generation_cancelled', 'Generation stopped. No answer was saved.', 409)
        if db is None:
            with core.connect() as connection:
                return self.guard(connection)
        now = time.time()
        row = db.execute('''SELECT s.user_id,s.expires_at,s.last_seen,a.disabled
            FROM auth_sessions s JOIN accounts a ON a.user_id=s.user_id
            WHERE token_hash=?''', (auth.token_hash(self.token),)).fetchone()
        if (not row or row['user_id'] != self.work[0] or row['disabled'] or
                row['expires_at'] <= now or row['last_seen'] <= now-auth.IDLE_SECONDS):
            raise providers.ServiceError('authentication_required', 'Your session ended. Sign in again.', 401)
        current = chat._owned(db, self.work[0], self.work[1]['id'])
        if (current['lease'] != self.work[5] or current['version'] != self.work[1]['version'] or
                not current['consent'] or json.loads(current['tutor_json'] or '{}').get(
                    'consent_profile') != providers.consent_profile()):
            raise providers.ServiceError('conversation_changed', 'Conversation or consent changed. No answer was saved.', 409)

    async def emit(self, kind, value):
        if self.cancelled.is_set():
            raise asyncio.CancelledError
        await self.queue.put((kind, value))

    async def generate(self, system, messages, attempt):
        await asyncio.to_thread(self.guard)
        if attempt:
            await self.emit('reset', {'message': 'Checking source citations; revising the draft…'})
        chunks = []
        async with aclosing(provider_stream.chat_text(system, messages)) as stream:
            async for delta in stream:
                await asyncio.to_thread(self.guard)
                chunks.append(delta)
                await self.emit('delta', {'text': delta})
        answer = ''.join(chunks).strip()
        if not answer:
            raise provider_stream.schema_error()
        return answer

    def run(self):
        attempt = 0
        def generate(system, messages):
            nonlocal attempt
            self.guard()
            if providers.provider_name() != 'openai':
                # Preserve native Gemini; explicitly report a complete-response path.
                return providers.chat_text(system, messages)
            self.future = asyncio.run_coroutine_threadsafe(self.generate(system, messages, attempt), self.loop)
            attempt += 1
            try:
                return self.future.result()
            except concurrent.futures.CancelledError:
                raise providers.ServiceError('generation_cancelled', 'Generation stopped. No answer was saved.', 409) from None
        try:
            return chat._respond(*self.work, generate=generate, guard=self.guard)
        finally:
            try:
                chat.release_turn(self.work[1]['id'], self.work[5])
            finally:
                _workers.release()

    async def events(self):
        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue(maxsize=32)
        task = asyncio.create_task(asyncio.to_thread(self.run))
        getter = None
        try:
            yield event('status', {'message': 'Generating…' if providers.provider_name() == 'openai'
                                  else 'Waiting for the configured provider (complete response)…'})
            while True:
                getter = asyncio.create_task(self.queue.get())
                ready, _ = await asyncio.wait((getter, task), timeout=10, return_when=asyncio.FIRST_COMPLETED)
                if getter in ready:
                    kind, value = getter.result()
                    yield event(kind, value)
                else:
                    getter.cancel()
                    await asyncio.gather(getter, return_exceptions=True)
                    # Queue.get may have finished between wait() and cancel().
                    # Deliver that item rather than dropping the last delta.
                    if not getter.cancelled():
                        kind, value = getter.result()
                        yield event(kind, value)
                    elif not ready:
                        # Check expiration/logout even while waiting for provider headers/RAG.
                        await asyncio.to_thread(self.guard)
                        yield b': keep-alive\n\n'
                if task.done() and self.queue.empty():
                    result = task.result()
                    yield event('complete', result)
                    return
        except providers.ServiceError as exc:
            yield event('error', {'code': exc.code, 'message': exc.message})
        except ValueError:
            yield event('error', {'code': 'conversation_changed', 'message': 'Conversation is no longer available. No answer was saved.'})
        except Exception:
            yield event('error', {'code': 'stream_failed', 'message': 'The answer could not be confirmed. Retry to check for a saved answer.'})
        finally:
            self.cancelled.set()
            if getter and not getter.done():
                getter.cancel()
            if self.future:
                self.future.cancel()
            # RAG may finish in its bounded worker; guard prevents any subsequent save.
            # Consume exceptions without cancelling the thread's eventual lease cleanup.
            task.add_done_callback(lambda item: item.exception() if not item.cancelled() else None)


def prepare(user, sid, text, key, mode, search, token):
    if not _workers.acquire(blocking=False):
        raise providers.ServiceError('provider_busy', 'AI capacity is busy. Please retry shortly.', 503)
    try:
        previous, work = chat.start_turn(user, sid, text, key, mode, search)
        if work is None:
            _workers.release()
            async def replay():
                yield event('complete', previous)
            return replay()
        return Turn(work, token).events()
    except BaseException:
        _workers.release()
        raise
