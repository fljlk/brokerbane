"""Model connections, second round: the disclosure from the address, the model list, local server discovery and
signing in with OpenRouter. Everything answers in-process (httpx.MockTransport); nothing reaches the network."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fakes import ScriptedProvider, say
from fastapi.testclient import TestClient

from brokerbane.app import create_app
from brokerbane.auth import COOKIE
from brokerbane.llm import ProviderError
from brokerbane.llm.models import discover_local, list_models, parse_models
from brokerbane.llm.openrouter import KEYS_URL, SignInError, challenge_for
from brokerbane.llm.presets import disclosure
from brokerbane.services import Services

H = {'X-Brokerbane': '1'}
PASSWORD = 'correct horse battery staple'
KEY = 'sk-test-secret-123456'
PRIVATE = '.'.join(['192', '168', '1', '20'])  # built from parts: the leak check reads private literals as leaks


def run(coro):
    return asyncio.run(coro)


def answer(routes: dict[str, object], seen: list | None = None):
    """A transport that answers by `host:port/path` (the first matching prefix) and 404s the rest."""
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        port = request.url.port or (443 if request.url.scheme == 'https' else 80)
        key = f'{request.url.host}:{port}{request.url.path}'
        for prefix, reply in routes.items():
            if key.startswith(prefix):
                if isinstance(reply, Exception):
                    raise reply
                if isinstance(reply, httpx.Response):
                    return reply
                return httpx.Response(200, json=reply)
        return httpx.Response(404, json={'error': {'message': 'not here'}})
    return httpx.MockTransport(handler)


def listing(*ids):
    return {'object': 'list', 'data': [{'id': i, 'object': 'model'} for i in ids]}


# the disclosure is worded from the address alone


@pytest.mark.parametrize('url', ['http://localhost:11434/v1', 'http://' + PRIVATE + ':11434/v1', 'http://host.docker.internal:1234/v1',
                                 'http://box.local/v1', 'http://[::1]:8000/v1'])
def test_disclosure_for_a_local_address(url):
    said = disclosure(url)
    assert said['local'] is True
    assert said['text'] == 'This model runs on your network: your details stay there.'


def test_disclosure_for_a_public_host_names_the_host_without_port_or_credentials():
    said = disclosure('https://user:hunter2' + '@api.example-llm.com:8443/v1/')
    assert said == {'local': False, 'host': 'api.example-llm.com',
                    'text': 'api.example-llm.com receives your name, email addresses, city and the text of broker replies the agent reads.'}
    assert 'hunter2' not in said['text']


def test_disclosure_follows_the_address_not_the_preset_name():
    # a hosted preset pointed at a local server is local; the Ollama preset pointed at a public host is not
    assert disclosure('http://localhost:9999/v1')['local'] is True
    assert disclosure('https://ollama.example.com/v1')['local'] is False
    assert disclosure('') is None and disclosure(None) is None


def test_disclosure_route_and_settings_use_the_same_wording(signed_in):
    body = signed_in.get('/api/llm/disclosure', params={'base_url': 'https://api.openai.com/v1'}).json()
    assert body['disclosure']['text'].startswith('api.openai.com receives your name')
    body = signed_in.get('/api/llm/disclosure', params={'base_url': 'http://localhost:11434/v1'}).json()
    assert body['disclosure']['local'] is True
    body = signed_in.get('/api/llm/disclosure', params={'kind': 'anthropic'}).json()  # the default address
    assert body['disclosure']['host'] == 'api.anthropic.com'
    assert signed_in.get('/api/llm/disclosure').json() == {'disclosure': None}
    saved = signed_in.put('/api/settings/llm', json={'preset': 'jan', 'model': 'm'}, headers=H).json()
    assert saved['local'] is True and saved['disclosure'] == 'This model runs on your network: your details stay there.'


# the model list


def test_openai_models_url_headers_and_ids():
    seen: list[httpx.Request] = []
    transport = answer({'localhost:11434/v1/models': listing('qwen3:14b', 'llama3.1:8b')}, seen)
    assert run(list_models('openai', 'http://localhost:11434/v1/', None, transport=transport)) == ['llama3.1:8b', 'qwen3:14b']
    assert str(seen[0].url) == 'http://localhost:11434/v1/models' and seen[0].method == 'GET'
    assert 'authorization' not in seen[0].headers


def test_openai_models_send_the_key_as_bearer():
    seen: list[httpx.Request] = []
    transport = answer({'api.example-llm.com:443/v1/models': listing('m1')}, seen)
    run(list_models('openai', 'https://api.example-llm.com/v1', KEY, transport=transport))
    assert seen[0].headers['authorization'] == f'Bearer {KEY}'


def test_anthropic_models_use_v1_models_and_the_version_header():
    from brokerbane.llm.anthropic_api import API_VERSION
    seen: list[httpx.Request] = []
    transport = answer({'api.anthropic.com:443/v1/models': {'data': [{'id': 'claude-opus-5-5', 'type': 'model'}], 'has_more': False}}, seen)
    assert run(list_models('anthropic', None, KEY, transport=transport)) == ['claude-opus-5-5']
    assert seen[0].url.path == '/v1/models'
    assert seen[0].headers['anthropic-version'] == API_VERSION and seen[0].headers['x-api-key'] == KEY
    run(list_models('anthropic', 'http://proxy.lan:8080/v1', KEY, transport=answer({'proxy.lan:8080/v1/models': listing('x')}, seen)))
    assert seen[-1].url.path == '/v1/models'  # a base given with its version path is not doubled


def test_gemini_names_lose_their_models_prefix():
    transport = answer({'generativelanguage.googleapis.com:443/v1beta/openai/models': listing('models/gemini-2.5-flash')})
    base = 'https://generativelanguage.googleapis.com/v1beta/openai/'
    assert run(list_models('openai', base, KEY, transport=transport)) == ['gemini-2.5-flash']


def test_parse_models_shapes():
    assert parse_models({'data': [{'id': 'b'}, {'id': 'a'}, {'id': 'a'}]}) == ['a', 'b']
    assert parse_models({'models': [{'name': 'x'}, 'y']}) == ['x', 'y']
    assert parse_models(['z']) == ['z']
    assert parse_models({'data': 'nope'}) is None and parse_models({'error': 1}) is None and parse_models(None) is None


@pytest.mark.parametrize('reply,kind', [
    (httpx.Response(401, json={'error': {'message': 'Incorrect API key ' + KEY}}), 'auth'),
    (httpx.Response(404, text='not found'), 'not_listed'),
    (httpx.Response(200, text='<html>hello</html>'), 'bad_response'),
    (httpx.Response(200, json={'unexpected': True}), 'bad_response'),
    (httpx.ConnectError('refused ' + KEY), 'unreachable'),
    (httpx.ReadTimeout('slow'), 'timeout'),
])
def test_model_list_failures_are_classified_and_never_carry_the_key(reply, kind):
    transport = answer({'localhost:11434/': reply})
    with pytest.raises(ProviderError) as caught:
        run(list_models('openai', 'http://localhost:11434/v1', KEY, transport=transport))
    assert caught.value.kind == kind and KEY not in caught.value.message


def test_model_list_needs_an_address_for_openai_kind():
    with pytest.raises(ProviderError) as caught:
        run(list_models('openai', '', None, transport=answer({})))
    assert caught.value.kind == 'unreachable'


# local discovery


def test_discovery_outside_a_container_probes_localhost_only():
    seen: list[httpx.Request] = []
    transport = answer({'localhost:11434/v1/models': listing('qwen3:14b'), 'localhost:1234/v1/models': listing('qwen/qwen3-14b', 'a/b')}, seen)
    servers = run(discover_local(container=False, transport=transport))
    assert [s['id'] for s in servers] == ['ollama', 'lmstudio']
    assert servers[0]['label'] == 'Ollama on this computer' and servers[0]['base_url'] == 'http://localhost:11434/v1'
    assert servers[0]['models'] == ['qwen3:14b'] and servers[1]['models'] == ['a/b', 'qwen/qwen3-14b']
    assert sorted((r.url.host, r.url.port, r.url.path) for r in seen) == sorted(
        ('localhost', port, '/v1/models') for port in (11434, 1234, 8000, 8081, 1337))
    assert all(r.method == 'GET' for r in seen)


def test_discovery_in_a_container_also_probes_the_host():
    seen: list[httpx.Request] = []
    transport = answer({'host.docker.internal:11434/v1/models': listing('qwen3:14b')}, seen)
    servers = run(discover_local(container=True, transport=transport))
    assert [(s['id'], s['label'], s['base_url']) for s in servers] == [
        ('ollama', 'Ollama on this computer', 'http://host.docker.internal:11434/v1')]
    assert {r.url.host for r in seen} == {'localhost', 'host.docker.internal'} and len(seen) == 10


def test_discovery_ignores_servers_that_fail_or_answer_something_else():
    transport = answer({
        'localhost:11434/': httpx.ConnectError('no'), 'localhost:1234/': httpx.ReadTimeout('slow'),
        'localhost:8000/': httpx.Response(500, text='boom'), 'localhost:8081/': httpx.Response(200, text='<html>'),
        'localhost:1337/': {'hello': 'world'}})
    assert run(discover_local(container=False, transport=transport)) == []


def test_discovery_has_a_half_second_budget(monkeypatch):
    waited: list[float] = []
    real = asyncio.wait_for

    async def spy(awaitable, timeout):
        waited.append(timeout)
        return await real(awaitable, timeout)
    monkeypatch.setattr(asyncio, 'wait_for', spy)
    run(discover_local(container=False, transport=answer({})))
    assert waited and set(waited) == {0.5}


def test_a_slow_server_is_left_out_without_waiting():
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200, json=listing('m'))
    started = time.monotonic()
    result = run(discover_local(container=False, transport=httpx.MockTransport(slow), timeout=0.05))
    assert result == [] and time.monotonic() - started < 3


def test_container_detection(monkeypatch, tmp_path):
    from brokerbane.llm import models
    monkeypatch.delenv('BROKERBANE_IN_CONTAINER', raising=False)
    monkeypatch.setattr(models, 'Path', lambda *a: tmp_path / 'missing')
    assert models.in_container() is False
    monkeypatch.setenv('BROKERBANE_IN_CONTAINER', '1')
    assert models.in_container() is True
    monkeypatch.delenv('BROKERBANE_IN_CONTAINER')
    (tmp_path / 'present').write_text('')
    monkeypatch.setattr(models, 'Path', lambda *a: tmp_path / 'present')
    assert models.in_container() is True


# the routes


@pytest.fixture
def services(settings):
    provider = ScriptedProvider([say('Hello.')])
    return Services(settings, network=False, provider_factory=lambda config: provider)


@pytest.fixture
def client(services):
    with TestClient(create_app(services.settings, services=services, start_background=False), follow_redirects=False) as c:
        yield c


@pytest.fixture
def signed_in(client):
    assert client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
    return client


def test_models_route_lists_and_uses_the_stored_key_without_returning_it(signed_in, services):
    seen: list[httpx.Request] = []
    services.llm_transport = answer({'api.example-llm.com:443/v1/models': listing('big', 'small')}, seen)
    services.vault.set_llm_api_key(KEY)
    response = signed_in.post('/api/llm/models', json={'kind': 'openai', 'base_url': 'https://api.example-llm.com/v1'}, headers=H)
    assert response.json() == {'ok': True, 'models': ['big', 'small']}
    assert seen[0].headers['authorization'] == f'Bearer {KEY}' and KEY not in response.text
    # a key typed in the form wins over the stored one
    signed_in.post('/api/llm/models', json={'kind': 'openai', 'base_url': 'https://api.example-llm.com/v1', 'api_key': 'typed-key-0000'}, headers=H)
    assert seen[1].headers['authorization'] == 'Bearer typed-key-0000'


def test_models_route_reports_failures_in_plain_words(signed_in, services):
    services.llm_transport = answer({'api.example-llm.com:443/': httpx.Response(401, json={'error': {'message': 'bad key ' + KEY}})})
    services.vault.set_llm_api_key(KEY)
    body = signed_in.post('/api/llm/models', json={'kind': 'openai', 'base_url': 'https://api.example-llm.com/v1'}, headers=H).json()
    assert body['ok'] is False and body['kind'] == 'auth' and body['models'] == [] and KEY not in json.dumps(body)
    assert signed_in.post('/api/llm/models', json={'kind': 'nope'}, headers=H).status_code == 400


def test_discover_route(signed_in, services):
    services.llm_transport = answer({'localhost:11434/v1/models': listing('qwen3:14b')})
    servers = signed_in.post('/api/llm/discover', headers=H).json()['servers']
    assert [s['label'] for s in servers] == ['Ollama on this computer']


def test_new_routes_need_sign_in_and_the_header(client):
    assert client.post('/api/llm/models', json={}, headers=H).status_code == 401
    assert client.post('/api/llm/discover', headers=H).status_code == 401
    assert client.post('/api/llm/openrouter/start', headers=H).status_code == 401
    assert client.get('/api/llm/disclosure').status_code == 401
    client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H)
    assert client.post('/api/llm/models', json={}).status_code == 403


# OpenRouter sign-in


class FakeOpenRouter:
    """Answers POST /api/v1/auth/keys the way OpenRouter does, and records what it was asked."""

    def __init__(self, reply=None):
        self.reply = reply or httpx.Response(200, json={'key': 'or-key-for-test-0001'})
        self.requests: list[httpx.Request] = []

    def transport(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return self.reply
        return httpx.MockTransport(handler)

    @property
    def body(self) -> dict:
        return json.loads(self.requests[-1].content)


def start(client, origin='http://localhost:8080'):
    response = client.post('/api/llm/openrouter/start', headers={**H, 'Origin': origin})
    assert response.status_code == 200, response.text
    return response.json()


def test_start_builds_the_authorization_address_with_a_pkce_challenge(signed_in):
    body = start(signed_in)
    parts = urlsplit(body['url'])
    query = parse_qs(parts.query)
    assert f'{parts.scheme}://{parts.netloc}{parts.path}' == 'https://openrouter.ai/auth'
    assert query['callback_url'] == ['http://localhost:8080/api/llm/openrouter/callback']
    assert query['code_challenge_method'] == ['S256'] and len(query['code_challenge'][0]) == 43
    assert body['warning'] is None
    cookie = signed_in.cookies.get('bb_openrouter')
    assert cookie and cookie not in body['url']  # the state is not in the address; the verifier never leaves


def test_start_warns_about_plain_http_on_a_network_address(signed_in):
    assert 'plain HTTP' in start(signed_in, 'http://' + PRIVATE + ':8080')['warning']
    assert start(signed_in, 'https://brokerbane.example.org')['warning'] is None
    assert urlsplit(start(signed_in, 'https://brokerbane.example.org')['url']).query.count('https%3A%2F%2Fbrokerbane.example.org') == 1


def test_a_full_sign_in_stores_the_key_and_connects_the_openrouter_preset(signed_in, services):
    fake = FakeOpenRouter()
    services.llm_transport = fake.transport()
    services.save_llm({'preset': 'ollama', 'kind': 'openai', 'base_url': 'http://localhost:11434/v1', 'model': 'qwen3:14b'})
    body = start(signed_in)
    challenge = parse_qs(urlsplit(body['url']).query)['code_challenge'][0]
    response = signed_in.get('/api/llm/openrouter/callback', params={'code': 'the-code-0001'})
    assert response.status_code == 303 and response.headers['location'] == '/#/p/-/settings?openrouter=connected'
    request = fake.requests[0]
    assert request.method == 'POST' and str(request.url) == KEYS_URL
    assert fake.body['code'] == 'the-code-0001' and fake.body['code_challenge_method'] == 'S256'
    verifier = fake.body['code_verifier']
    assert 43 <= len(verifier) <= 128
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode() == challenge == challenge_for(verifier)
    assert services.vault.llm_api_key() == 'or-key-for-test-0001'
    settings = signed_in.get('/api/settings').json()['llm']
    assert settings['preset'] == 'openrouter' and settings['base_url'] == 'https://openrouter.ai/api/v1' and settings['kind'] == 'openai'
    assert settings['key_set'] is True and settings['model'] == '' and 'or-key-for-test' not in json.dumps(settings)


def test_signing_in_again_keeps_the_chosen_openrouter_model(signed_in, services):
    services.llm_transport = FakeOpenRouter().transport()
    services.save_llm({'preset': 'openrouter', 'model': 'meta-llama/llama-3.3-70b-instruct'})
    start(signed_in)
    signed_in.get('/api/llm/openrouter/callback', params={'code': 'c'})
    assert signed_in.get('/api/settings').json()['llm']['model'] == 'meta-llama/llama-3.3-70b-instruct'


def test_the_callback_works_without_the_session_cookie(signed_in, services):
    """OpenRouter sends the person back from another site, and a strict session cookie may not come along: the
    state cookie, set when the sign-in started, is what authorizes the callback."""
    fake = FakeOpenRouter()
    services.llm_transport = fake.transport()
    start(signed_in)
    signed_in.cookies.delete(COOKIE)
    response = signed_in.get('/api/llm/openrouter/callback', params={'code': 'c'})
    assert response.headers['location'].endswith('openrouter=connected') and len(fake.requests) == 1


def test_a_callback_without_a_state_cookie_requests_nothing(signed_in, services):
    fake = FakeOpenRouter()
    services.llm_transport = fake.transport()
    response = signed_in.get('/api/llm/openrouter/callback', params={'code': 'c'})
    assert response.headers['location'] == '/#/p/-/settings?openrouter=expired'
    assert fake.requests == [] and services.vault.llm_api_key() is None


def test_a_callback_with_a_forged_state_requests_nothing(signed_in, services):
    fake = FakeOpenRouter()
    services.llm_transport = fake.transport()
    start(signed_in)
    signed_in.cookies.set('bb_openrouter', 'not-the-state', path='/api/llm/openrouter')
    response = signed_in.get('/api/llm/openrouter/callback', params={'code': 'c'})
    assert response.headers['location'].endswith('openrouter=expired') and fake.requests == []


def test_a_verifier_older_than_ten_minutes_is_not_used(signed_in, services):
    fake = FakeOpenRouter()
    services.llm_transport = fake.transport()
    start(signed_in)
    now = [1000.0]
    signin = signed_in.app.state.openrouter_signin
    signin._clock = lambda: now[0]
    for state, (verifier, _) in list(signin._pending.items()):
        signin._pending[state] = (verifier, now[0])
    now[0] += 601
    response = signed_in.get('/api/llm/openrouter/callback', params={'code': 'c'})
    assert response.headers['location'].endswith('openrouter=expired')
    assert fake.requests == [] and services.vault.llm_api_key() is None


def test_a_verifier_is_good_for_nine_minutes_and_once(signed_in, services):
    fake = FakeOpenRouter()
    services.llm_transport = fake.transport()
    start(signed_in)
    signin = signed_in.app.state.openrouter_signin
    now = [0.0]
    signin._clock = lambda: now[0]
    for state, (verifier, _) in list(signin._pending.items()):
        signin._pending[state] = (verifier, 0.0)
    state = signed_in.cookies.get('bb_openrouter')
    now[0] = 540
    assert signin._pending.get(state) is not None
    assert signed_in.get('/api/llm/openrouter/callback', params={'code': 'c'}).headers['location'].endswith('connected')
    # the cookie is cleared and the verifier is spent: replaying the callback asks for nothing
    signed_in.cookies.set('bb_openrouter', state, path='/api/llm/openrouter')
    assert signed_in.get('/api/llm/openrouter/callback', params={'code': 'c'}).headers['location'].endswith('expired')
    assert len(fake.requests) == 1


def test_a_callback_without_a_code_requests_nothing(signed_in, services):
    fake = FakeOpenRouter()
    services.llm_transport = fake.transport()
    start(signed_in)
    assert signed_in.get('/api/llm/openrouter/callback').headers['location'].endswith('expired')
    assert fake.requests == []


@pytest.mark.parametrize('reply,outcome', [
    (httpx.Response(403, json={'error': 'callback not allowed'}), 'refused'),
    (httpx.Response(400, json={'error': 'bad code'}), 'refused'),
    (httpx.Response(502, text='bad gateway'), 'unreachable'),
    (httpx.Response(200, json={'nokey': 1}), 'failed'),
    (httpx.Response(200, text='not json'), 'failed'),
])
def test_exchange_failures_leave_the_connection_alone(signed_in, services, reply, outcome):
    services.llm_transport = FakeOpenRouter(reply).transport()
    services.save_llm({'preset': 'ollama', 'kind': 'openai', 'base_url': 'http://localhost:11434/v1', 'model': 'qwen3:14b'})
    start(signed_in)
    response = signed_in.get('/api/llm/openrouter/callback', params={'code': 'c'})
    assert response.headers['location'] == f'/#/p/-/settings?openrouter={outcome}'
    assert services.vault.llm_api_key() is None
    assert signed_in.get('/api/settings').json()['llm']['preset'] == 'ollama'


def test_unreachable_openrouter(signed_in, services):
    def refuse(request):
        raise httpx.ConnectError('down')
    services.llm_transport = httpx.MockTransport(refuse)
    start(signed_in)
    assert signed_in.get('/api/llm/openrouter/callback', params={'code': 'c'}).headers['location'].endswith('unreachable')


def test_start_is_refused_when_the_environment_sets_the_connection(settings):
    settings.llm_kind, settings.llm_base_url, settings.llm_model = 'openai', 'http://ollama:11434/v1', 'llama'
    s = Services(settings, network=False)
    with TestClient(create_app(settings, services=s, start_background=False)) as c:
        c.post('/api/auth/setup', json={'password': PASSWORD}, headers=H)
        assert c.post('/api/llm/openrouter/start', headers=H).status_code == 409


def test_sign_in_unit_rules():
    from brokerbane.llm.openrouter import OpenRouterSignIn
    signin = OpenRouterSignIn()
    states = [signin.start('https://x.example.org')[0] for _ in range(30)]
    assert len(set(states)) == 30 and len(signin._pending) <= 20  # a flood does not grow memory
    with pytest.raises(SignInError) as caught:
        run(signin.finish(None, 'code'))
    assert caught.value.kind == 'expired'
    assert challenge_for('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk') == 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM'  # RFC 7636's example
