"""Adapter for the Anthropic Messages API (POST /v1/messages) with tool use.

The internal OpenAI-shaped conversation is converted on every request:
- `system` messages become the top-level `system` field;
- assistant `tool_calls` become `tool_use` content blocks (input = the parsed arguments);
- `tool` messages become `tool_result` blocks inside a user turn;
- consecutive same-role turns are merged (several tool results become one user message, results first);
- the conversation starts with a user turn.

Thinking blocks are not kept in the internal format, so they are never replayed; sending a history without
any thinking blocks is accepted (the model just does not see its earlier reasoning).
"""
from __future__ import annotations

import json
from typing import Any

from .base import Completion, Provider, ToolCall, ToolSpec, classify_error, error_details

DEFAULT_BASE_URL = 'https://api.anthropic.com'
API_VERSION = '2026-10-21'  # sent as `anthropic-version`; requests carry no temperature/top_p/top_k
_START = 'Continue.'  # stands in when a conversation would otherwise not start with a user turn


def _arguments(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            value = json.loads(raw)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}
    return {}


def _text_of(content: Any) -> str:
    if content is None:
        return ''
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ''.join(p.get('text', '') for p in content if isinstance(p, dict) and p.get('type') == 'text')
    return str(content)


def tool_payload(tools: list[ToolSpec]) -> list[dict]:
    return [
        {
            'name': tool.name,
            'description': tool.description,
            'input_schema': tool.parameters or {'type': 'object', 'properties': {}},
        }
        for tool in tools
    ]


def convert_messages(messages: list[dict]) -> tuple[str | None, list[dict]]:
    """(system prompt, Anthropic messages) from the internal OpenAI-shaped conversation."""
    system: list[str] = []
    turns: list[dict] = []

    def add(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if turns and turns[-1]['role'] == role:
            turns[-1]['content'].extend(blocks)
        else:
            turns.append({'role': role, 'content': list(blocks)})

    for message in messages:
        role = message.get('role')
        if role == 'system':
            text = _text_of(message.get('content'))
            if text.strip():
                system.append(text)
        elif role == 'user':
            text = _text_of(message.get('content'))
            add('user', [{'type': 'text', 'text': text}] if text.strip() else [])
        elif role == 'assistant':
            blocks: list[dict] = []
            text = _text_of(message.get('content'))
            if text.strip():
                blocks.append({'type': 'text', 'text': text})
            for index, call in enumerate(message.get('tool_calls') or []):
                function = call.get('function') or {}
                blocks.append({
                    'type': 'tool_use',
                    'id': call.get('id') or f'call_{index}',
                    'name': function.get('name') or call.get('name') or '',
                    'input': _arguments(function.get('arguments', call.get('arguments'))),
                })
            add('assistant', blocks)
        elif role == 'tool':
            block: dict = {
                'type': 'tool_result',
                'tool_use_id': message.get('tool_call_id') or '',
                'content': _text_of(message.get('content')),
            }
            if message.get('is_error'):
                block['is_error'] = True
            add('user', [block])

    # In a user turn that answers tool calls, the tool_result blocks come first.
    for turn in turns:
        if turn['role'] == 'user':
            turn['content'].sort(key=lambda b: 0 if b.get('type') == 'tool_result' else 1)
    if not turns or turns[0]['role'] != 'user':
        turns.insert(0, {'role': 'user', 'content': [{'type': 'text', 'text': _START}]})
    return ('\n\n'.join(system) or None), turns


def parse_response(data: dict) -> Completion:
    texts: list[str] = []
    calls: list[ToolCall] = []
    for block in data.get('content') or []:
        if not isinstance(block, dict):
            continue
        if block.get('type') == 'text':
            texts.append(block.get('text') or '')
        elif block.get('type') == 'tool_use':
            value = block.get('input')
            arguments = value if isinstance(value, dict) else {}
            calls.append(ToolCall(
                id=str(block.get('id') or f'call_{len(calls)}'),
                name=block.get('name') or '',
                arguments=arguments,
                raw_arguments=json.dumps(value) if value is not None else None,
                parse_error=None if isinstance(value, dict) else 'tool input is not a JSON object',
            ))
    return Completion(text=''.join(texts) or None, tool_calls=calls, stop_reason=data.get('stop_reason'),
                      usage=data.get('usage') or {})


class AnthropicProvider(Provider):
    @property
    def url(self) -> str:
        base = (self.config.base_url or '').strip().rstrip('/') or DEFAULT_BASE_URL
        if base.endswith('/v1'):  # accept a base URL given with the version path
            base = base[:-3]
        return base + '/v1/messages'

    def headers(self) -> dict:
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json', 'anthropic-version': API_VERSION}
        if self.config.api_key:
            headers['x-api-key'] = self.config.api_key
        return headers

    def request_body(self, messages: list[dict], tools: list[ToolSpec], max_tokens: int) -> dict:
        system, turns = convert_messages(messages)
        body: dict = {'model': self.config.model, 'max_tokens': max_tokens, 'messages': turns}
        if system:
            body['system'] = system
        if tools:
            body['tools'] = tool_payload(tools)
            body['tool_choice'] = {'type': 'auto'}
        return body

    async def complete(self, messages: list[dict], tools: list[ToolSpec], *, max_tokens: int = 2048) -> Completion:
        response = await self._post(self.url, self.headers(), self.request_body(messages, tools, max_tokens))
        if response.status_code >= 400:
            raise self._http_error(response)
        data = self._json(response)
        if data.get('type') == 'error':
            etype, message = error_details(data)
            message = message or 'unknown error'
            raise self._error(classify_error(None, message, etype), message)
        if not isinstance(data.get('content'), list):
            raise self._error('bad_response', 'The response has no content blocks.')
        return parse_response(data)
