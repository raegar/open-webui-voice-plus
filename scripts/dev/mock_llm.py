"""A stand-in OpenAI-compatible provider for the throwaway test instance.

It answers every chat completion by echoing the last user message, so a reply in
the UI shows exactly what the model was sent. Each request body is appended to
/tmp/mock_llm_requests.jsonl for inspection. Standard library only.

    python mock_llm.py [port]        # default 8911

A request can steer the reply with a marker anywhere in its last user message:
    [[mock:reply=TEXT]]   answer TEXT instead of the echo
    [[mock:json=TEXT]]    same, for prompts that expect JSON back
"""

import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG_PATH = '/tmp/mock_llm_requests.jsonl'
MODELS = ['mock-echo', 'mock-echo-2']


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ' '.join(part.get('text', '') for part in content if isinstance(part, dict))
    return ''


def _reply_for(body: dict) -> str:
    last_user = ''
    for message in reversed(body.get('messages') or []):
        if message.get('role') == 'user':
            last_user = _text_of(message.get('content'))
            break
    marker = re.search(r'\[\[mock:(?:reply|json)=(.*?)\]\]', last_user, re.S)
    if marker:
        return marker.group(1)
    return f'ECHO: {last_user}'


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):  # keep the container log quiet
        pass

    def _send_json(self, payload: dict, status: int = 200):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip('/').endswith('/models'):
            self._send_json({'object': 'list', 'data': [{'id': m, 'object': 'model', 'owned_by': 'mock'} for m in MODELS]})
        else:
            self._send_json({'error': 'not found'}, 404)

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b'{}'
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        with open(LOG_PATH, 'a', encoding='utf-8') as log:
            log.write(json.dumps({'path': self.path, 'body': body}) + '\n')

        if not self.path.rstrip('/').endswith('/chat/completions'):
            self._send_json({'error': 'not found'}, 404)
            return

        reply = _reply_for(body)
        model = body.get('model') or MODELS[0]
        created = int(time.time())

        if not body.get('stream'):
            self._send_json(
                {
                    'id': 'mock-1',
                    'object': 'chat.completion',
                    'created': created,
                    'model': model,
                    'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': reply}, 'finish_reason': 'stop'}],
                    'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
                }
            )
            return

        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Connection', 'close')
        self.end_headers()

        def emit(delta: dict, finish=None):
            chunk = {
                'id': 'mock-1',
                'object': 'chat.completion.chunk',
                'created': created,
                'model': model,
                'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}],
            }
            self.wfile.write(f'data: {json.dumps(chunk)}\n\n'.encode())
            self.wfile.flush()

        emit({'role': 'assistant'})
        # A few chunks, so streaming code paths are exercised.
        step = max(1, len(reply) // 4)
        for start in range(0, len(reply), step):
            emit({'content': reply[start : start + step]})
        emit({}, 'stop')
        self.wfile.write(b'data: [DONE]\n\n')
        self.wfile.flush()
        self.close_connection = True


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8911
    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()
