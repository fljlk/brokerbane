"""Connection presets (data only) and the local-endpoint check behind the data disclosure.

A preset fills in the kind and base URL; every value stays editable. `model_placeholder` is an example shown
in an empty field and is never used as a default, because model catalogues change faster than releases.
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

PRESETS: list[dict] = [
    {
        'id': 'ollama', 'name': 'Ollama', 'kind': 'openai', 'base_url': 'http://localhost:11434/v1',
        'key_required': False, 'model_placeholder': 'qwen3:14b',
        'docs_url': 'https://github.com/ollama/ollama/blob/main/docs/openai.md',
    },
    {
        'id': 'lmstudio', 'name': 'LM Studio', 'kind': 'openai', 'base_url': 'http://localhost:1234/v1',
        'key_required': False, 'model_placeholder': 'qwen/qwen3-14b',
        'docs_url': 'https://lmstudio.ai/docs/app/api/endpoints/openai',
    },
    {
        'id': 'openai', 'name': 'OpenAI', 'kind': 'openai', 'base_url': 'https://api.openai.com/v1',
        'key_required': True, 'model_placeholder': 'gpt-4.1-mini',
        'docs_url': 'https://platform.openai.com/docs/api-reference/chat',
    },
    {
        'id': 'anthropic', 'name': 'Anthropic', 'kind': 'anthropic', 'base_url': 'https://api.anthropic.com',
        'key_required': True, 'model_placeholder': 'claude-opus-5-5',
        'docs_url': 'https://platform.claude.com/docs/en/api/messages',
    },
    {
        'id': 'openrouter', 'name': 'OpenRouter', 'kind': 'openai', 'base_url': 'https://openrouter.ai/api/v1',
        'key_required': True, 'model_placeholder': 'meta-llama/llama-3.3-70b-instruct',
        'docs_url': 'https://openrouter.ai/docs',
    },
    {
        'id': 'groq', 'name': 'Groq', 'kind': 'openai', 'base_url': 'https://api.groq.com/openai/v1',
        'key_required': True, 'model_placeholder': 'llama-3.3-70b-versatile',
        'docs_url': 'https://console.groq.com/docs/openai',
    },
    {
        'id': 'mistral', 'name': 'Mistral', 'kind': 'openai', 'base_url': 'https://api.mistral.ai/v1',
        'key_required': True, 'model_placeholder': 'mistral-large-latest',
        'docs_url': 'https://docs.mistral.ai/api/',
    },
    {
        'id': 'together', 'name': 'Together', 'kind': 'openai', 'base_url': 'https://api.together.xyz/v1',
        'key_required': True, 'model_placeholder': 'meta-llama/Llama-3.3-70B-Instruct-Turbo',
        'docs_url': 'https://docs.together.ai/docs/openai-api-compatibility',
    },
    {
        'id': 'custom', 'name': 'Custom (OpenAI-compatible)', 'kind': 'openai', 'base_url': '',
        'key_required': False, 'model_placeholder': 'model-name',
        'docs_url': '',
    },
]

_LOCAL_SUFFIXES = ('.localhost', '.local', '.lan', '.internal', '.home.arpa')


def get_preset(preset_id: str) -> dict | None:
    return next((dict(p) for p in PRESETS if p['id'] == preset_id), None)


def _host(base_url: str) -> str:
    url = base_url.strip()
    if '://' not in url:
        url = '//' + url
    try:
        host = urlsplit(url).hostname or ''
    except ValueError:
        return ''
    return host.rstrip('.').lower()


def is_local(base_url: str) -> bool:
    """True when the endpoint keeps data on the person's network: loopback, private and link-local addresses,
    local-only names (*.local, *.lan, *.internal, *.home.arpa) and single-label hosts such as a docker
    service called `ollama`. Never looks anything up."""
    host = _host(base_url or '')
    if not host:
        return False
    if host == 'localhost' or host.endswith(_LOCAL_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(host.split('%', 1)[0])  # drop an IPv6 zone id
    except ValueError:
        return '.' not in host
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified
