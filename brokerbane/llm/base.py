"""The provider-neutral LLM interface: one message format, one completion shape, one error type.

Messages use the OpenAI Chat Completions shape, because most providers speak it and it maps cleanly to the
Anthropic Messages API:

    {'role': 'system' | 'user' | 'assistant' | 'tool',
     'content': str | None,
     'tool_calls': [{'id', 'type': 'function', 'function': {'name', 'arguments': '<json string>'}}],  # assistant
     'tool_call_id': str}                                                                              # tool
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

TEST_KINDS = ('ok', 'auth', 'unreachable', 'unknown_model', 'no_tools', 'timeout', 'error')
ERROR_KINDS = ('auth', 'unreachable', 'unknown_model', 'no_tools', 'timeout', 'rate_limit', 'bad_response', 'error')


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict  # a JSON schema object


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict
    raw_arguments: str | None = None
    parse_error: str | None = None  # set when the model sent arguments that are not a JSON object


@dataclass
class Completion:
    text: str | None
    tool_calls: list[ToolCall]
    stop_reason: str | None = None
    usage: dict = field(default_factory=dict)


@dataclass
class TestResult:
    __test__ = False  # not a pytest test class

    ok: bool
    kind: str  # one of TEST_KINDS
    message: str


class ProviderError(Exception):
    """A failed provider request, classified so the caller can say what went wrong in plain words."""

    def __init__(self, kind: str, message: str):
        super().__init__(f'{kind}: {message}')
        self.kind = kind
        self.message = message


@dataclass
class ConnectionConfig:
    kind: str  # 'openai' or 'anthropic'
    base_url: str | None
    model: str
    api_key: str | None = None
    timeout: float = 120.0


# The connection test: one short request that declares one trivial tool.
TEST_TOOL = ToolSpec(
    name='ping',
    description='Answer a connection check. Call it with the word "ok".',
    parameters={
        'type': 'object',
        'properties': {'message': {'type': 'string', 'description': 'Always "ok".'}},
        'required': ['message'],
    },
)
TEST_MESSAGES: list[dict] = [
    {'role': 'system', 'content': 'This is a connection check. Call the ping tool once with the message "ok".'},
    {'role': 'user', 'content': 'Call the ping tool with the message "ok".'},
]
TEST_MAX_TOKENS = 256  # room for models that think before answering

# Error wording that providers use when a model or server cannot take tool declarations.
_NO_TOOLS = re.compile(
    r'does not support (tools|tool|function)'
    r'|(tools?|tool[ _-]?(use|calls?|calling|choice)|function[ _-]?call(s|ing)?)\s+(is |are )?(not|un)\s?supported'
    r'|not support(ed)? (for )?(tools?|tool[ _-]?(use|calls?|calling)|function[ _-]?call(s|ing)?)'
    r'|enable-auto-tool-choice|tool[ _-]?choice requires|tool[ _-]?parser',
    re.IGNORECASE,
)
# Error wording for a model name the provider does not know.
_UNKNOWN_MODEL = re.compile(
    r'model_not_found|(unknown|invalid|no such|unsupported) model'
    r'|model\b[^.\n]{0,80}\b(not found|does not exist|not exist|is not a valid|not available|unknown|invalid)'
    r'|not a valid model',
    re.IGNORECASE,
)


def classify_error(status: int | None, message: str, error_type: str | None = None) -> str:
    """Map an HTTP status, provider error type and error text to one of ERROR_KINDS."""
    error_type = (error_type or '').lower()
    if status in (401, 403) or error_type in ('authentication_error', 'permission_error', 'invalid_api_key'):
        return 'auth'
    if status == 429 or error_type in ('rate_limit_error', 'rate_limit_exceeded'):
        return 'rate_limit'
    if _NO_TOOLS.search(message or ''):
        return 'no_tools'
    if status == 404 or error_type == 'not_found_error' or _UNKNOWN_MODEL.search(message or ''):
        return 'unknown_model'
    return 'error'


def error_details(body: Any) -> tuple[str | None, str | None]:
    """Pull (error type, message) out of the error bodies OpenAI, Anthropic, Ollama and friends send."""
    if not isinstance(body, dict):
        return None, None
    err = body.get('error', body)
    if isinstance(err, str):
        return None, err
    if isinstance(err, dict):
        etype = err.get('type') or err.get('code')
        message = err.get('message') or err.get('detail')
        if isinstance(message, (dict, list)):
            message = str(message)
        return (str(etype) if etype is not None else None), message
    if isinstance(body.get('detail'), str):
        return None, body['detail']
    return None, None


def _snippet(text: str, limit: int = 300) -> str:
    text = ' '.join((text or '').split())
    return text if len(text) <= limit else text[: limit - 1] + '…'


class Provider(ABC):
    """One configured connection. `complete` raises ProviderError; `test` never raises."""

    def __init__(self, config: ConnectionConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.config = config
        self._transport = transport

    @abstractmethod
    async def complete(self, messages: list[dict], tools: list[ToolSpec], *, max_tokens: int = 2048) -> Completion:
        ...

    async def test(self) -> TestResult:
        """Send one short request declaring one trivial tool and report the outcome in plain words."""
        try:
            completion = await self.complete([dict(m) for m in TEST_MESSAGES], [TEST_TOOL], max_tokens=TEST_MAX_TOKENS)
        except ProviderError as exc:
            return self._test_failure(exc)
        except Exception as exc:  # never raise from a connection test
            return TestResult(False, 'error', f'Unexpected error: {self._redact(str(exc)) or type(exc).__name__}')
        if any(call.name == TEST_TOOL.name for call in completion.tool_calls):
            return TestResult(True, 'ok', f'Connected to {self.config.model}; it called the test tool.')
        return TestResult(True, 'ok', f'Connected to {self.config.model}; it accepted the test tool but did not '
                                      'call it this time.')

    def _test_failure(self, exc: ProviderError) -> TestResult:
        kind, message = _plain_failure(exc, self.config)
        return TestResult(False, kind, self._redact(message))

    # helpers for the adapters

    def _redact(self, text: str) -> str:
        key = self.config.api_key
        if key and len(key) >= 6 and text:
            text = text.replace(key, '***')
        return text

    def _error(self, kind: str, message: str) -> ProviderError:
        return ProviderError(kind, self._redact(message))

    async def _post(self, url: str, headers: dict, body: dict) -> httpx.Response:
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=self.config.timeout) as client:
                return await client.post(url, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise self._error('timeout', f'No answer from {url} within {self.config.timeout:g} seconds.') from exc
        except (httpx.TransportError, httpx.InvalidURL) as exc:
            detail = str(exc) or type(exc).__name__
            raise self._error('unreachable', f'Could not reach {url}: {detail}') from exc

    def _http_error(self, response: httpx.Response) -> ProviderError:
        """Classify a non-2xx response."""
        try:
            body = response.json()
        except ValueError:
            body = None
        etype, message = error_details(body)
        message = message or _snippet(response.text) or response.reason_phrase or 'no details'
        kind = classify_error(response.status_code, message, etype)
        return self._error(kind, f'HTTP {response.status_code}: {_snippet(message)}')

    def _json(self, response: httpx.Response) -> dict:
        """Decode a 2xx response body, or raise bad_response."""
        try:
            data = response.json()
        except ValueError as exc:
            raise self._error('bad_response', f'The endpoint did not answer with JSON: {_snippet(response.text, 120)!r}') from exc
        if not isinstance(data, dict):
            raise self._error('bad_response', 'The endpoint answered with JSON that is not an object.')
        return data


def _plain_failure(exc: ProviderError, config: ConnectionConfig) -> tuple[str, str]:
    """(TestResult kind, plain message) for a failed connection test."""
    where = config.base_url or 'the provider'
    plain = {
        'auth': ('auth', 'The provider rejected the API key, or the key has no access to this model.'),
        'unreachable': ('unreachable', f'Could not reach {where}. Check the address and that the server is running.'),
        'unknown_model': ('unknown_model', f'The provider does not know the model "{config.model}". Check its exact name.'),
        'no_tools': ('no_tools', f'The model "{config.model}" cannot call tools, so it cannot drive the agent. '
                                 'Pick a model with tool calling.'),
        'timeout': ('timeout', f'No answer within {config.timeout:g} seconds.'),
        'rate_limit': ('error', 'The provider is limiting requests right now; try again shortly.'),
        'bad_response': ('error', 'The endpoint answered with something other than the expected API response.'),
    }
    kind, message = plain.get(exc.kind, ('error', 'The provider returned an error.'))
    return kind, f'{message} ({exc.message})'


def make_provider(config: ConnectionConfig, transport: httpx.AsyncBaseTransport | None = None) -> Provider:
    """Build the adapter for a connection. `transport` lets tests answer requests in-process."""
    kind = (config.kind or '').lower()
    if kind == 'openai':
        from .openai_compat import OpenAICompatProvider

        return OpenAICompatProvider(config, transport)
    if kind == 'anthropic':
        from .anthropic_api import AnthropicProvider

        return AnthropicProvider(config, transport)
    raise ValueError(f'Unknown connection kind {config.kind!r}; expected "openai" or "anthropic".')
