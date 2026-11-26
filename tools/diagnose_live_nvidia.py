"""Privacy-safe live transport diagnostic; never prints prompts, outputs, or credentials."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studyforge import chat, providers


payload = {
    'model': providers.chat_model(),
    'messages': [
        {'role': 'system', 'content': 'Return a JSON object only.'},
        {'role': 'user', 'content': 'Synthetic connectivity check.'},
    ],
    'max_tokens': 200,
    'response_format': {'type': 'json_object'},
    'chat_template_kwargs': {'enable_thinking': False},
    'temperature': 0.0,
}
result = providers._request_json(
    providers.base_url() + '/chat/completions', payload,
    {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + providers.api_key()},
)
choice = result['choices'][0]
content = choice['message']['content']
print(json.dumps({
    'finish_reason': choice.get('finish_reason'),
    'content_type': type(content).__name__,
    'content_length': len(content),
    'json_object': isinstance(json.loads(content), dict),
}))

for label, prompt in (
    ('greeting_markdown', 'Synthetic greeting connectivity check.'),
    ('decorator_markdown', 'Explain Python decorators'),
):
    try:
        response = providers.chat_text(chat.GENERAL_SYSTEM, [{'role': 'user', 'content': prompt}])
        print(json.dumps({'mode': label, 'state': 'passed', 'content_length': len(response)}))
    except providers.ServiceError as error:
        print(json.dumps({'mode': label, 'state': 'failed', 'code': error.code, 'http_status': error.status}))
