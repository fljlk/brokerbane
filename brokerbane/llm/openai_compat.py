"""Adapter for any endpoint implementing the OpenAI Chat Completions API with tool calling.

Covers OpenAI itself, OpenRouter, Groq, Mistral, Together, Ollama, LM Studio, vLLM and similar servers.
"""
from __future__ import annotations

import json
from typing import Any

from .base import Completion, Provider, ToolCall, ToolSpec, classify_error, error_details

_MESSAGE_KEYS = ('role', 'content', 'tool_calls', 'tool_call_id', 'name')


def tool_payload(tools: list[ToolSpec]) -> list[dict]:
    return [
        {
            'type': 'function',
            'function': {
                'name': tool.name,
                'description': tool.description,
                'parameters': tool.parameters or {'type': 'object', 'properties': {}},
            },
        }
        for tool in tools
    ]


def parse_arguments(raw: Any) -> tuple[dict, str | None, str | None]:
    """(arguments, raw string, parse error). Malformed JSON never raises: small local models produce it."""
    if raw is None:
        return {}, None, None
    if isinstance(raw, dict):  # some servers send an object instead of a JSON string
        return raw, json.dumps(raw), None
    if not isinstance(raw, str):
        return {}, str(raw), f'arguments must be a JSON object, got {type(raw).__name__}'
    if not raw.strip():
        return {}, raw, None
    try:
        value = json.loads(raw)
    except ValueError as exc:
        return {}, raw, f'arguments are not valid JSON: {exc}'
    if not isinstance(value, dict):
        return {}, raw, f'arguments must be a JSON object, got {type(value).__name__}'
    return value, raw, None


def _text(content: Any) -> str | None:
    if content is None or isinstance(content, str):
        return content or None
    if isinstance(content, list):  # content parts
        parts = [p.get('text', '') for p in content if isinstance(p, dict) and p.get('type') in ('text', 'output_text')]
        return ''.join(parts) or None
    return str(content)


def parse_tool_calls(message: dict) -> list[ToolCall]:
    calls: list[ToolCall] = []
    for index, raw in enumerate(message.get('tool_calls') or []):
        if not isinstance(raw, dict):
            continue
        function = raw.get('function') or {}
        name = function.get('name') or raw.get('name') or ''
        arguments, raw_args, error = parse_arguments(function.get('arguments', raw.get('arguments')))
        calls.append(ToolCall(id=str(raw.get('id') or f'call_{index}'), name=name, arguments=arguments,
                              raw_arguments=raw_args, parse_error=error))
    legacy = message.get('function_call')
    if not calls and isinstance(legacy, dict) and legacy.get('name'):
        arguments, raw_args, error = parse_arguments(legacy.get('arguments'))
        calls.append(ToolCall(id='call_0', name=legacy['name'], arguments=arguments,
                              raw_arguments=raw_args, parse_error=error))
    return calls


class OpenAICompatProvider(Provider):
    @property
    def url(self) -> str:
        return (self.config.base_url or '').strip().rstrip('/') + '/chat/completions'

    def headers(self) -> dict:
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if self.config.api_key:
            headers['Authorization'] = f'Bearer {self.config.api_key}'
        return headers

    def request_body(self, messages: list[dict], tools: list[ToolSpec], max_tokens: int) -> dict:
        body: dict = {
            'model': self.config.model,
            'messages': [{k: m[k] for k in _MESSAGE_KEYS if k in m} for m in messages],
            'max_tokens': max_tokens,
        }
        if tools:
            body['tools'] = tool_payload(tools)
            body['tool_choice'] = 'auto'
        return body

    async def complete(self, messages: list[dict], tools: list[ToolSpec], *, max_tokens: int = 2048) -> Completion:
        if not (self.config.base_url or '').strip():
            raise self._error('unreachable', 'No base URL is set for this connection.')
        response = await self._post(self.url, self.headers(), self.request_body(messages, tools, max_tokens))
        if response.status_code >= 400:
            raise self._http_error(response)
        data = self._json(response)
        choices = data.get('choices')
        if not choices:
            if 'error' in data:  # some servers answer 200 with an error body
                etype, message = error_details(data)
                message = message or 'unknown error'
                raise self._error(classify_error(None, message, etype), message)
            raise self._error('bad_response', 'The response has no choices.')
        choice = choices[0] if isinstance(choices[0], dict) else {}
        message = choice.get('message') or {}
        return Completion(
            text=_text(message.get('content')),
            tool_calls=parse_tool_calls(message),
            stop_reason=choice.get('finish_reason'),
            usage=data.get('usage') or {},
        )
