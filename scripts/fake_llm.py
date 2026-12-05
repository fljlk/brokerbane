#!/usr/bin/env python3
"""A scripted, OpenAI-compatible model for trying brokerbane's agent without a real one.

    python scripts/fake_llm.py [--port 11500]

Then in Settings: kind "OpenAI-compatible", address http://127.0.0.1:11500/v1, any model name. It understands a few
plain requests and calls the matching tool, then summarises the tool's result:

    "how is it going" / "status"    -> fdb_status
    "write"                         -> fdb_write_letters (limit 5)
    "send"                          -> fdb_send (limit 5): waits for your approval in "ask" mode
    "people search"                 -> bb_list_brokers (category people_search)
    "weekly"                        -> bb_create_task (weekly routine): waits for approval in "ask" mode
    "I am NAME, EMAIL, CITY, PLACE"  -> fdb_setup with exactly those words (PLACE: california, eu, uk, ...)
    anything else                   -> fdb_status

It is not a language model and sends nothing anywhere. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RULES = [
    (('send',), 'fdb_send', {'limit': 5}),
    (('people search',), 'bb_list_brokers', {'category': 'people_search', 'limit': 10}),
    (('weekly',), 'bb_create_task', {'kind': 'routine', 'schedule': 'weekly', 'day': 0, 'time': '09:00', 'name': 'Weekly routine'}),
    (('write',), 'fdb_write_letters', {'limit': 5}),
    (('status', 'how is it going', 'where'), 'fdb_status', {}),
]


def reply(messages: list[dict]) -> dict:
    last = messages[-1] if messages else {}
    if last.get('role') == 'tool':
        text = last.get('content') or ''
        try:
            data = json.loads(text)
            keys = ', '.join(f'{k}: {json.dumps(v)[:60]}' for k, v in list(data.items())[:5]) if isinstance(data, dict) else text[:300]
            summary = 'Done. ' + keys
        except ValueError:
            summary = text[:400]
        return {'role': 'assistant', 'content': summary}
    said = str(last.get('content') or '').lower()
    profile = re.search(r'i am ([^,]+),\s*([^,\s]+@[^,\s]+),\s*([^,]+),\s*([a-z_]+)', said)
    if profile:  # the person's own words, never invented
        original = str(last.get('content'))[profile.start():profile.end()]
        name_, email, city, place = (part.strip() for part in original[5:].split(','))
        return {'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'call_setup', 'type': 'function', 'function': {
            'name': 'fdb_setup', 'arguments': json.dumps({'name': name_, 'email': email, 'city': city, 'place': place.lower()})}}]}
    name, args = next(((n, a) for words, n, a in RULES if any(w in said for w in words)), ('fdb_status', {}))
    return {'role': 'assistant', 'content': None,
            'tool_calls': [{'id': 'call_' + str(int(time.time() * 1000)), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        self._send(200, {'data': [{'id': 'fake', 'object': 'model'}]} if self.path.endswith('/models') else {'ok': True})

    def do_POST(self) -> None:  # noqa: N802
        if not self.path.endswith('/chat/completions'):
            self._send(404, {'error': {'message': 'not found'}})
            return
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        message = reply(body.get('messages') or [])
        self._send(200, {'id': 'fake-' + str(int(time.time())), 'object': 'chat.completion', 'model': body.get('model', 'fake'),
                         'choices': [{'index': 0, 'message': message, 'finish_reason': 'tool_calls' if message.get('tool_calls') else 'stop'}],
                         'usage': {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}})

    def log_message(self, *args) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--port', type=int, default=11500)
    args = parser.parse_args()
    print(f'fake model on http://127.0.0.1:{args.port}/v1')
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
