"""Connection presets (data only), the local-endpoint check and the data disclosure worded from the address.

A preset fills in the kind and base URL; every value stays editable. `model_placeholder` is an example shown
in an empty field and is never used as a default, because model catalogues change faster than releases.
`note` is a sentence shown under the provider choice; `signin` names a provider with its own sign-in button.
"""
from __future__ import annotations

import ipaddress
import socket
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
        'id': 'vllm', 'name': 'vLLM', 'kind': 'openai', 'base_url': 'http://localhost:8000/v1',
        'key_required': False, 'model_placeholder': 'Qwen/Qwen3-14B',
        'docs_url': 'https://docs.vllm.ai/en/latest/serving/openai_compatible_server.html',
    },
    {
        # 8081, not llama.cpp's own default of 8080, which is brokerbane's port
        'id': 'llamacpp', 'name': 'llama.cpp server', 'kind': 'openai', 'base_url': 'http://localhost:8081/v1',
        'key_required': False, 'model_placeholder': 'model name',
        'docs_url': 'https://github.com/ggml-org/llama.cpp/tree/master/tools/server',
    },
    {
        'id': 'jan', 'name': 'Jan', 'kind': 'openai', 'base_url': 'http://localhost:1337/v1',
        'key_required': False, 'model_placeholder': 'model name',
        'docs_url': 'https://jan.ai/docs/desktop/api-server',
    },
    {
        'id': 'openai', 'name': 'OpenAI', 'kind': 'openai', 'base_url': 'https://api.openai.com/v1',
        'key_required': True, 'model_placeholder': 'gpt-4.1-mini',
        'docs_url': 'https://platform.openai.com/docs/api-reference/chat',
        'note': 'A ChatGPT subscription cannot be used here, only an API key from the OpenAI platform.',
    },
    {
        'id': 'anthropic', 'name': 'Anthropic', 'kind': 'anthropic', 'base_url': 'https://api.anthropic.com',
        'key_required': True, 'model_placeholder': 'claude-opus-5-5',
        'docs_url': 'https://platform.claude.com/docs/en/api/messages',
        'note': 'A Claude subscription cannot be used here, only an API key: its terms forbid signing in to other '
                'apps with a subscription.',
    },
    {
        'id': 'gemini', 'name': 'Google Gemini', 'kind': 'openai',
        'base_url': 'https://generativelanguage.googleapis.com/v1beta/openai/',
        'key_required': True, 'model_placeholder': 'gemini-2.5-flash',
        'docs_url': 'https://ai.google.dev/gemini-api/docs/openai',
    },
    {
        'id': 'openrouter', 'name': 'OpenRouter', 'kind': 'openai', 'base_url': 'https://openrouter.ai/api/v1',
        'key_required': True, 'model_placeholder': 'meta-llama/llama-3.3-70b-instruct',
        'docs_url': 'https://openrouter.ai/docs', 'signin': 'openrouter',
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
for _preset in PRESETS:  # every preset carries the same keys
    _preset.setdefault('note', '')
    _preset.setdefault('signin', '')

_LOCAL_SUFFIXES = ('.localhost', '.local', '.lan', '.internal', '.home.arpa')
_CGNAT = ipaddress.ip_network('100.64.0.0/10')  # shared address space: tailnets and some home routers

LOCAL_DISCLOSURE = 'This model runs on your network: your details stay there.'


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


def host_of(base_url: str | None) -> str:
    """The host name of an address: no port, no credentials, no path, lower-cased. '' when there is none."""
    return _host(base_url or '')


def _address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The IP address a host spells, including the shorthand forms a socket accepts (`127.1`, `2130706433`,
    `0x7f.1`). None for a name."""
    try:
        return ipaddress.ip_address(host.split('%', 1)[0])  # drop an IPv6 zone id
    except ValueError:
        pass
    if host[:1].isdigit():
        try:
            return ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            return None
    return None


def is_local(base_url: str) -> bool:
    """True when the endpoint keeps data on the person's network: loopback, private, link-local and shared
    (100.64.0.0/10) addresses, local-only names (*.local, *.lan, *.internal such as host.docker.internal,
    *.home.arpa) and single-label hosts such as a docker service called `ollama`. Never looks anything up."""
    host = _host(base_url or '')
    if not host:
        return False
    if host == 'localhost' or host.endswith(_LOCAL_SUFFIXES):
        return True
    ip = _address(host)
    if ip is None:
        return '.' not in host and not host[:1].isdigit()  # a bare number that is no address is not a docker name
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified
            or (isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT))


def disclosure(base_url: str | None) -> dict | None:
    """What the connection sends and where, worded from the address alone, never from the preset's name.
    None when there is no address to word it from."""
    host = host_of(base_url)
    if not host:
        return None
    if is_local(base_url or ''):
        return {'local': True, 'host': host, 'text': LOCAL_DISCLOSURE}
    return {'local': False, 'host': host,
            'text': f'{host} receives your name, email addresses, city and the text of broker replies the agent reads.'}
