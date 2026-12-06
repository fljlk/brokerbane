import time

import pytest
from fakes import ScriptedProvider, say
from fastapi.testclient import TestClient
from helpers import PROFILE, REGISTRY

from brokerbane.app import create_app
from brokerbane.core import roster, storage
from brokerbane.services import Services

H = {'X-Brokerbane': '1'}
PASSWORD = 'correct horse battery staple'


@pytest.fixture
def services(settings):
    provider = ScriptedProvider([say('Hello, I can help.')])
    s = Services(settings, network=False, provider_factory=lambda config: provider)
    yield s


@pytest.fixture
def client(services):
    with TestClient(create_app(services.settings, services=services, start_background=False)) as c:
        yield c


@pytest.fixture
def signed_in(client):
    assert client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
    return client


def pid(services):
    return services.people.first().id


def load_registry(services):
    person = pid(services)
    services.gateway.call_tool(person, 'fdb_setup', dict(PROFILE))

    def load():
        with storage.one_at_a_time():
            state = storage.load()
            roster.import_registry(state, REGISTRY)
            storage.save(state)
    services.gateway.run(person, load)
    return person


# 9.1 password and sessions
def test_first_visit_only_allows_choosing_a_password(client):
    assert client.get('/api/auth/state').json() == {'setup_needed': True, 'signed_in': False, 'password_from_env': False}
    assert client.get('/api/instance').status_code == 401
    assert client.post('/api/auth/setup', json={'password': 'short'}, headers=H).status_code == 400
    assert client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
    assert client.get('/api/instance').status_code == 200
    assert client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 409


def test_cookie_is_http_only_and_strict(client):
    response = client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H)
    cookie = response.headers['set-cookie'].lower()
    assert 'httponly' in cookie and 'samesite=strict' in cookie and 'max-age=2592000' in cookie


def test_sign_out_and_back_in(signed_in):
    assert signed_in.post('/api/auth/logout', headers=H).status_code == 200
    assert signed_in.get('/api/instance').status_code == 401
    assert signed_in.post('/api/auth/login', json={'password': 'wrong one entirely'}, headers=H).status_code == 401
    assert signed_in.post('/api/auth/login', json={'password': PASSWORD}, headers=H).status_code == 200
    assert signed_in.get('/api/instance').status_code == 200


def test_password_change_ends_other_sessions(services, signed_in):
    other = TestClient(signed_in.app)
    assert other.post('/api/auth/login', json={'password': PASSWORD}, headers=H).status_code == 200
    assert signed_in.post('/api/auth/password', json={'current': PASSWORD, 'new': 'another long passphrase'}, headers=H).status_code == 200
    assert signed_in.get('/api/instance').status_code == 200
    assert other.get('/api/instance').status_code == 401


def test_password_from_environment(settings, monkeypatch):
    settings.password = 'from the environment 123'
    s = Services(settings, network=False)
    with TestClient(create_app(settings, services=s, start_background=False)) as c:
        assert c.get('/api/auth/state').json()['setup_needed'] is False
        assert c.post('/api/auth/login', json={'password': 'from the environment 123'}, headers=H).status_code == 200
        assert c.post('/api/auth/password', json={'current': 'from the environment 123', 'new': 'something else long'}, headers=H).status_code == 409


# 9.2 guard
def test_api_refuses_without_session(client):
    for path in ('/api/instance', '/api/settings', '/api/approvals', '/api/p/x/requests'):
        assert client.get(path).status_code == 401


def test_forged_post_without_header_is_refused(signed_in, services):
    before = services.db.scalar('SELECT COUNT(*) FROM task_runs')
    response = signed_in.post(f'/api/p/{pid(services)}/run', json={'kind': 'chase'})
    assert response.status_code == 403
    assert services.db.scalar('SELECT COUNT(*) FROM task_runs') == before


def test_sixth_attempt_is_throttled_even_with_the_right_password(client):
    client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H)
    client.post('/api/auth/logout', headers=H)
    for _ in range(5):
        assert client.post('/api/auth/login', json={'password': 'nope nope nope'}, headers=H).status_code == 401
    response = client.post('/api/auth/login', json={'password': PASSWORD}, headers=H)
    assert response.status_code == 429 and 'ten minutes' in response.json()['error']


def test_security_headers(signed_in):
    response = signed_in.get('/api/instance')
    assert "default-src 'self'" in response.headers['content-security-policy']
    assert response.headers['cache-control'] == 'no-store'


# 15.1 health
def test_health_needs_no_session(client):
    response = client.get('/healthz')
    assert response.status_code == 200 and response.json()['engine'] == 'ok' and response.json()['database'] == 'ok'


def test_health_503_when_database_not_writable(client, services, monkeypatch):
    monkeypatch.setattr(services.db, 'writable', lambda: False)
    response = client.get('/healthz')
    assert response.status_code == 503 and response.json()['database'] == 'error'


# 10.4 connection settings
def test_llm_settings_never_return_the_key_and_disclose(signed_in, services):
    response = signed_in.put('/api/settings/llm', json={'preset': 'openai', 'model': 'gpt-example', 'api_key': 'sk-not-a-real-key-123456'}, headers=H)
    body = response.json()
    assert body['kind'] == 'openai' and body['base_url'] == 'https://api.openai.com/v1' and body['key_set'] is True
    assert 'sk-not-a-real-key' not in response.text and 'sk-not-a-real-key' not in signed_in.get('/api/settings').text
    assert body['local'] is False and 'api.openai.com receives your name' in body['disclosure']
    local = signed_in.put('/api/settings/llm', json={'preset': 'ollama', 'kind': 'openai', 'base_url': 'http://localhost:11434/v1', 'model': 'qwen3:14b'}, headers=H).json()
    assert local['local'] is True and 'runs on your network' in local['disclosure']


def test_connection_test_uses_the_provider(signed_in):
    response = signed_in.post('/api/settings/llm/test', json={'kind': 'openai', 'base_url': 'http://localhost:11434/v1', 'model': 'm'}, headers=H)
    assert response.json()['ok'] is True
    assert signed_in.post('/api/settings/llm/test', json={}, headers=H).json()['ok'] is False


def test_connection_test_wrong_key(signed_in, services):
    import httpx

    from brokerbane.llm import make_provider
    transport = httpx.MockTransport(lambda request: httpx.Response(401, json={'error': {'message': 'Incorrect API key'}}))
    services.provider_factory = lambda config: make_provider(config, transport=transport)
    body = signed_in.post('/api/settings/llm/test', json={'kind': 'openai', 'base_url': 'https://api.openai.com/v1', 'model': 'm', 'api_key': 'bad'}, headers=H).json()
    assert body['ok'] is False and body['kind'] == 'auth'
    assert services.db.get_setting('llm') is None  # testing saves nothing


def test_env_provided_connection_is_locked(settings):
    settings.llm_kind, settings.llm_base_url, settings.llm_model = 'openai', 'http://ollama:11434/v1', 'llama'
    s = Services(settings, network=False)
    assert s.llm_settings()['locked'] == ['kind', 'base_url', 'model'] and s.llm_config().model == 'llama'


def test_mail_password_is_write_only(signed_in, services):
    person = pid(services)
    response = signed_in.put(f'/api/p/{person}/mail', json={'password': 'app-password-for-test', 'smtp_host': 'smtp.example.com'}, headers=H)
    assert response.json()['password_source'] == 'stored' and 'app-password-for-test' not in response.text
    assert signed_in.put(f'/api/p/{person}/mail', json={'remove_password': True}, headers=H).json()['password_source'] is None


# screens
def test_overview_requests_outbox_and_reply(signed_in, services):
    person = load_registry(services)
    overview = signed_in.get(f'/api/p/{person}/overview').json()
    assert overview['buckets']['not_started'] == 30 and overview['routine_offer'] is True
    written = signed_in.post(f'/api/p/{person}/write-letters', json={'limit': 2}, headers=H).json()
    ref = written['letters'][0]['ref']
    outbox = signed_in.get(f'/api/p/{person}/outbox').json()
    assert len(outbox['letters']) == 2 and outbox['can_send'] is False
    signed_in.post(f'/api/p/{person}/outbox/mark-sent', json={'refs': ref}, headers=H)
    assert [r['ref'] for r in signed_in.get(f'/api/p/{person}/requests?bucket=in_progress').json()['rows']] == [ref]
    reply = signed_in.post(f'/api/p/{person}/requests/{ref}/reply', json={'text': 'We have deleted your data.'}, headers=H).json()
    assert reply['kind'] == 'done'
    detail = signed_in.get(f'/api/p/{person}/requests/{ref}').json()
    assert detail['state_words'] == 'they say deleted' and detail['bucket'] == 'monitoring'


def test_brokers_api_filters(signed_in, services):
    person = load_registry(services)
    body = signed_in.get(f'/api/p/{person}/brokers?bucket=not_started&severity=unknown&limit=5').json()
    assert body['total'] == 30 and len(body['rows']) == 5 and 'high' in body['severity_rule']
    key = next(r['key'] for r in signed_in.get(f'/api/p/{person}/brokers?q=Example Broker 1&limit=500').json()['rows'] if r['name'] == 'Example Broker 1')
    signed_in.post(f'/api/p/{person}/brokers/skip', json={'key': key}, headers=H)
    skipped = signed_in.get(f'/api/p/{person}/brokers?bucket=skipped').json()
    assert [r['name'] for r in skipped['rows']] == ['Example Broker 1']  # exactly one, not Example Broker 10 to 19
    signed_in.post(f'/api/p/{person}/brokers/skip', json={'key': key, 'undo': True}, headers=H)
    assert signed_in.get(f'/api/p/{person}/brokers?bucket=skipped').json()['total'] == 0


def test_brokers_by_region_and_the_choice_to_include(signed_in, services):
    # A person in France, and a made-up registry that is Californian: none of it can hold them until they say so.
    person = pid(services)
    services.gateway.call_tool(person, 'fdb_setup', dict(PROFILE, city='Lyon', region='', country='France', place='eu'))

    def load():
        with storage.one_at_a_time():
            state = storage.load()
            roster.import_registry(state, REGISTRY)
            storage.save(state)
    services.gateway.run(person, load)
    assert signed_in.get(f'/api/p/{person}/brokers?region=relevant').json()['total'] == 0
    outside = signed_in.get(f'/api/p/{person}/brokers?region=outside&limit=500').json()
    assert outside['total'] == 30 and outside['regions'] == {'place': 'eu', 'place_label': 'European Union, Norway, Iceland or Liechtenstein', 'every_region': False, 'outside': 30}
    row = next(r for r in outside['rows'] if r['name'] == 'Example Broker 1')
    assert (row['regions_label'], row['regions_from'], row['relevant'], row['included']) == ('US', 'registry', False, False)
    overview = signed_in.get(f'/api/p/{person}/overview').json()
    assert overview['outside_region'] == 30 and overview['buckets']['not_started'] == 0
    included = signed_in.post(f'/api/p/{person}/brokers/regions', json={'key': row['key'], 'include': True}, headers=H).json()
    assert included['outside_region'] == 29 and included['broker'] == 'Example Broker 1'
    relevant = signed_in.get(f'/api/p/{person}/brokers?region=relevant').json()
    assert [r['name'] for r in relevant['rows']] == ['Example Broker 1'] and relevant['rows'][0]['included']
    assert signed_in.get(f'/api/p/{person}/overview').json()['buckets']['not_started'] == 1
    signed_in.post(f'/api/p/{person}/brokers/regions', json={'every': True}, headers=H)
    assert signed_in.get(f'/api/p/{person}/brokers?region=relevant').json()['total'] == 30
    assert signed_in.get(f'/api/p/{person}/brokers').json()['total'] == 30, 'no region filter lists every broker'
    assert signed_in.post(f'/api/p/{person}/brokers/regions', json={'key': 'ca-nope', 'include': True}, headers=H).status_code == 404
    assert signed_in.post(f'/api/p/{person}/brokers/regions', json={}, headers=H).status_code == 400


def test_custom_removal_api(signed_in, services):
    person = load_registry(services)

    class Fetcher:
        def fetch(self, url, same_site_as=None):
            from brokerbane.fetcher import Page
            return Page(url=url, status=200, content_type='text/html',
                        text='<a href="mailto:privacy@people.example">privacy</a>')
    services.custom.fetcher = Fetcher()
    removal = signed_in.post(f'/api/p/{person}/custom', json={'url': 'https://people.example/me'}, headers=H).json()
    found = signed_in.post(f'/api/p/{person}/custom/{removal["id"]}/search', headers=H).json()
    assert found['contact_email'] == 'privacy@people.example'
    filed = signed_in.post(f'/api/p/{person}/custom/{removal["id"]}/confirm', json={}, headers=H).json()
    assert filed['status'] == 'filed'
    assert any(item['to'] == 'privacy@people.example' for item in signed_in.get(f'/api/p/{person}/outbox').json()['letters'])


def test_tasks_api(signed_in, services):
    person = load_registry(services)
    kinds = signed_in.get(f'/api/p/{person}/tasks').json()
    assert [t['kind'] for t in kinds['tasks']] == ['report']
    task = signed_in.post(f'/api/p/{person}/tasks', json={'kind': 'chase', 'schedule': {'daily': '07:30'}}, headers=H).json()
    assert task['schedule_text'] == 'Daily at 07:30' and task['next_run_at'] > time.time()
    assert signed_in.patch(f'/api/p/{person}/tasks/{task["id"]}', json={'enabled': False}, headers=H).json()['next_run_at'] is None
    run_id = signed_in.post(f'/api/p/{person}/tasks/{task["id"]}/run', headers=H).json()['run_id']
    for _ in range(100):
        run = signed_in.get(f'/api/p/{person}/runs/{run_id}').json()
        if run['status'] != 'running':
            break
        time.sleep(0.05)
    assert run['status'] == 'succeeded' and run['trigger'] == 'manual'
    offer = signed_in.post(f'/api/p/{person}/routine-offer', json={'accept': True}, headers=H).json()
    assert offer['task']['schedule'] == {'weekly': {'day': 0, 'time': '09:00'}}
    assert signed_in.delete(f'/api/p/{person}/tasks/{task["id"]}', headers=H).status_code == 200


def test_conversation_api_and_second_message_refused(signed_in, services):
    person = pid(services)
    signed_in.put('/api/settings/llm', json={'kind': 'openai', 'base_url': 'http://localhost:11434/v1', 'model': 'm'}, headers=H)
    conversation = signed_in.post(f'/api/p/{person}/conversations', headers=H).json()
    first = signed_in.post(f'/api/p/{person}/conversations/{conversation["id"]}/messages', json={'text': 'hello'}, headers=H)
    assert first.status_code == 200
    for _ in range(100):
        detail = signed_in.get(f'/api/p/{person}/conversations/{conversation["id"]}').json()
        if detail['runs'][-1]['status'] == 'done':
            break
        time.sleep(0.05)
    assert [m['role'] for m in detail['messages']] == ['user', 'assistant'] and detail['title'] == 'hello'
    services.db.execute("UPDATE runs SET status = 'running'")
    second = signed_in.post(f'/api/p/{person}/conversations/{conversation["id"]}/messages', json={'text': 'again'}, headers=H)
    assert second.status_code == 409


def test_people_api(signed_in, services):
    sam = signed_in.post('/api/people', json={'display_name': 'Sam'}, headers=H).json()
    assert len(signed_in.get('/api/instance').json()['people']) == 2
    assert signed_in.post(f'/api/people/{sam["id"]}/remove', json={'confirm_name': 'sam'}, headers=H).status_code == 400
    assert signed_in.post(f'/api/people/{sam["id"]}/remove', json={'confirm_name': 'Sam'}, headers=H).status_code == 200


def test_approvals_api_decides_once(signed_in, services):
    person = load_registry(services)
    approval = services.approvals.create(person, 'fdb_mark_sent', {'refs': 'req-none'})
    assert len(signed_in.get(f'/api/approvals?person={person}').json()) == 1
    assert signed_in.post(f'/api/approvals/{approval["id"]}', json={'approve': False}, headers=H).json()['status'] == 'declined'
    assert signed_in.post(f'/api/approvals/{approval["id"]}', json={'approve': True}, headers=H).status_code == 409
