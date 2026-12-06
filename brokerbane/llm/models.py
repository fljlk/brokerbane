"""Asking an endpoint which models it offers, and looking for local model servers.

Both use plain GET requests to `/models` and never send a conversation. The HTTP transport is injectable so
tests answer in-process (httpx.MockTransport) and never touch the network.
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .anthropic_api import API_VERSION, DEFAULT_BASE_URL
from .base import ProviderError, _snippet, classify_error, error_details

LIST_TIMEOUT = 8.0
PROBE_TIMEOUT = 0.5  # one short request per local server, so opening the list never hangs
MAX_MODELS = 500

# The servers looked for, with their usual ports.
LOCAL_SERVERS: tuple[tuple[str, str, int], ...] = (
    ('ollama', 'Ollama', 11434),
    ('lmstudio', 'LM Studio', 1234),
    ('vllm', 'vLLM', 8000),
    ('llamacpp', 'llama.cpp server', 8081),
    ('jan', 'Jan', 1337),
)
CONTAINER_HOST = 'host.docker.internal'


def in_container() -> bool:
    """True inside a container: Docker's marker file, or BROKERBANE_IN_CONTAINER=1 (for other runtimes)."""
    return os.environ.get('BROKERBANE_IN_CONTAINER') == '1' or Path('/.dockerenv').exists()


def models_request(kind: str, base_url: str | None, api_key: str | None) -> tuple[str, dict[str, str]]:
    """(URL, headers) of the model list for a connection: `{base}/models` for an OpenAI-compatible endpoint,
    `{base}/v1/models` for the Anthropic API (with its version header)."""
    base = (base_url or '').strip().rstrip('/')
    headers = {'Accept': 'application/json'}
    if kind == 'anthropic':
        base = base or DEFAULT_BASE_URL
        if base.endswith('/v1'):
            base = base[:-3]
        headers['anthropic-version'] = API_VERSION
        if api_key:
            headers['x-api-key'] = api_key
        return base + '/v1/models?limit=1000', headers
    if not base:
        raise ProviderError('unreachable', 'No address is set for this connection.')
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'
    return base + '/models', headers


def parse_models(data: Any) -> list[str] | None:
    """Model ids from a list answer, or None when the answer is not shaped like one. Accepts the OpenAI and
    Anthropic `{"data": [{"id": ...}]}`, the `{"models": [...]}` form, and a bare list. Gemini's `models/`
    prefix is dropped."""
    items = data.get('data', data.get('models')) if isinstance(data, dict) else data
    if not isinstance(items, list):
        return None
    names: list[str] = []
    for item in items:
        name = item if isinstance(item, str) else (item.get('id') or item.get('name') or item.get('model')) if isinstance(item, dict) else None
        if isinstance(name, str) and name.strip():
            names.append(name.strip().removeprefix('models/'))
    return sorted(set(names), key=str.lower)[:MAX_MODELS]


def _redact(text: str, api_key: str | None) -> str:
    return text.replace(api_key, '***') if api_key and len(api_key) >= 6 and text else text


async def list_models(kind: str, base_url: str | None, api_key: str | None = None, *,
                      transport: httpx.AsyncBaseTransport | None = None, timeout: float = LIST_TIMEOUT) -> list[str]:
    """The model ids an endpoint lists. Raises ProviderError (kind and a plain message; the key never appears)."""
    url, headers = models_request(kind, base_url, api_key)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
            response = await client.get(url, headers=headers)
    except httpx.TimeoutException as exc:
        raise ProviderError('timeout', f'No answer from {url} within {timeout:g} seconds.') from exc
    except (httpx.TransportError, httpx.InvalidURL) as exc:
        raise ProviderError('unreachable', _redact(f'Could not reach {url}: {str(exc) or type(exc).__name__}', api_key)) from exc
    if response.status_code >= 400:
        try:
            body = response.json()
        except ValueError:
            body = None
        etype, message = error_details(body)
        message = message or _snippet(response.text) or response.reason_phrase or 'no details'
        kind_ = classify_error(response.status_code, message, etype)
        if response.status_code == 404:
            kind_, message = 'not_listed', 'This endpoint does not list its models; type the model name.'
        raise ProviderError(kind_, _redact(f'HTTP {response.status_code}: {_snippet(message)}', api_key))
    try:
        names = parse_models(response.json())
    except ValueError:
        names = None
    if names is None:
        raise ProviderError('bad_response', 'The endpoint answered, but not with a list of models.')
    return names


@dataclass
class LocalServer:
    id: str
    name: str
    host: str
    port: int
    base_url: str
    label: str
    models: list[str]

    def as_dict(self) -> dict:
        return {'id': self.id, 'name': self.name, 'host': self.host, 'port': self.port, 'base_url': self.base_url,
                'label': self.label, 'models': self.models, 'kind': 'openai'}


async def _probe(client: httpx.AsyncClient, key: str, name: str, host: str, port: int, container: bool,
                 timeout: float) -> LocalServer | None:
    base = f'http://{host}:{port}/v1'
    try:  # httpx's timeout applies per phase; wait_for makes half a second the whole budget
        response = await asyncio.wait_for(client.get(base + '/models', headers={'Accept': 'application/json'}), timeout)
        if response.status_code != 200:
            return None
        models = parse_models(response.json())
    except (httpx.HTTPError, ValueError, OSError, TimeoutError):
        return None
    if models is None:
        return None
    where = 'in this container' if container and host == 'localhost' else 'on this computer'
    return LocalServer(key, name, host, port, base, f'{name} {where}', models)


async def discover_local(*, container: bool | None = None, transport: httpx.AsyncBaseTransport | None = None,
                         timeout: float = PROBE_TIMEOUT) -> list[dict]:
    """The known local model servers that answer: one `GET /v1/models` each, on localhost and, inside a
    container, on the host, all at once with a half-second timeout. Servers that do not answer are left out."""
    container = in_container() if container is None else container
    hosts = ['localhost', CONTAINER_HOST] if container else ['localhost']
    async with httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False) as client:
        found = await asyncio.gather(*(
            _probe(client, key, name, host, port, container, timeout)
            for host in hosts for key, name, port in LOCAL_SERVERS))
    return [server.as_dict() for server in found if server is not None]
