"""Opt-in synthetic provider for browser QA through the existing run.py launcher.

Not imported by the application. Refuses any data directory outside output/.
"""
import asyncio
import os
from pathlib import Path


def install():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ['STUDYFORGE_DATA_DIR']).resolve()
    if not target.is_relative_to(root / 'output'):
        raise RuntimeError('Browser QA requires an isolated directory under output/.')
    os.environ.update(STUDYFORGE_AI_PROVIDER='openai', STUDYFORGE_AI_API_KEY='offline-browser-fixture',
        STUDYFORGE_AI_BASE_URL='https://integrate.api.nvidia.com/v1',
        STUDYFORGE_CHAT_MODEL='nvidia/nemotron-3.5-lightning-30b-a3b',
        STUDYFORGE_WEB_SEARCH_PROVIDER='none', BRAVE_SEARCH_API_KEY='', SEARXNG_BASE_URL='')
    from studyforge import core, provider_stream, providers
    assert core.DATA.resolve() == target
    providers.embeddings_configured = lambda: False

    async def reply(system, messages):
        prompt = messages[-1]['content']
        if 'supplied excerpts as evidence' in system:
            answer = 'Xylem carries water from the roots upward [S1].\n\nThe physical page citation opens the original PDF.'
        elif 'long' in prompt.lower():
            answer = '\n\n'.join(f'### Study step {index}\nRead a small section, then explain it in your own words. Spaced recall builds understanding. Compare your explanation with the notes and correct any gaps.\n\nFor example, $x^2$ has derivative $2x$.' for index in range(1, 37))
            answer += '\n\n```python\ndef square(x):\n    return x * x\n```\n\nRésumé: consistent practice helps. 👩🏽‍🎓'
        else:
            answer = 'Hello! What would you like to explore today?\n\nI can explain an idea, work through an example, or use an attached document.'
        if 'timeout' in prompt.lower():
            yield 'This is an unfinished draft.'
            await asyncio.sleep(.2)
            raise providers.ServiceError('provider_timeout', 'The AI timed out. No answer was saved. Please retry.', 504)
        for offset in range(0, len(answer), 55):
            yield answer[offset:offset+55]
            await asyncio.sleep(.035)
    provider_stream.chat_text = reply
