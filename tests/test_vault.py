"""The vault: encrypted at rest, locked at start, unlocked by signing in, and what waits while it is locked."""
import asyncio
import inspect
import json
import sqlite3

import pytest
from fakes import ScriptedProvider, call, say, use
from fastapi.testclient import TestClient
from helpers import PROFILE, REGISTRY, stand_in_smtp

from brokerbane import auth as auth_module
from brokerbane import vault as vault_module
from brokerbane.app import create_app
from brokerbane.cli import main
from brokerbane.core import roster, storage
from brokerbane.errors import Problem, VaultLocked
from brokerbane.services import Services
from brokerbane.vault import HIDDEN, SecretStore

H = {'X-Brokerbane': '1'}
PASSWORD = 'correct horse battery staple'
SECRET = 'app-password-for-test'
KEY = 'sk-test-0123456789'


def new_store(settings, **kwargs):
    return SecretStore(settings.data_dir / 'secrets.json', **kwargs)


@pytest.fixture
def services(settings):
    return Services(settings, network=False, provider_factory=lambda config: ScriptedProvider([say('ok')]))


@pytest.fixture
def client(services):
    with TestClient(create_app(services.settings, services=services, start_background=False)) as c:
        yield c


@pytest.fixture
def signed_in(client):
    assert client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
    return client


def restart(settings):
    """A new process over the same data directory."""
    return Services(settings, network=False, provider_factory=lambda config: ScriptedProvider([say('ok')]))


def disk(settings) -> bytes:
    """Everything the data directory holds, as bytes (the database with its journal, the secrets file)."""
    return b''.join(path.read_bytes() for path in sorted(settings.data_dir.rglob('*')) if path.is_file() and path.suffix != '.lock')


# 3.1 the file
def test_file_format_is_version_2_with_scrypt_and_aes_gcm_entries(settings, monkeypatch):
    monkeypatch.setattr(vault_module, 'KDF_N', 2 ** 17)
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set_llm_api_key(KEY)
    store.set('mail_bridge:p1', {'user': 'someone', 'secret': 'bridge-pass-1234'})
    data = json.loads(store.path.read_text(encoding='utf-8'))
    assert data['version'] == 2
    assert data['kdf']['name'] == 'scrypt' and (data['kdf']['n'], data['kdf']['r'], data['kdf']['p']) == (2 ** 17, 8, 1)
    assert len(vault_module._unb64(data['kdf']['salt'])) == 16
    assert set(data['wrapped_key']) == {'nonce', 'ct'} and len(vault_module._unb64(data['wrapped_key']['ct'])) == 32 + 16
    assert set(data['entries']) == {'llm_api_key', 'mail_bridge:p1'}
    assert all(set(entry) == {'nonce', 'ct'} for entry in data['entries'].values())
    assert store.get('mail_bridge:p1') == {'user': 'someone', 'secret': 'bridge-pass-1234'}


def test_the_sign_in_hash_is_not_the_key(settings):
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set_password_hash(auth_module.hash_password(PASSWORD))
    data = json.loads(store.path.read_text(encoding='utf-8'))
    assert data['password_hash'].split('$')[4] != vault_module._unb64(data['kdf']['salt']).hex()
    again = new_store(settings)
    again.unlock(PASSWORD)  # the hash beside the vault does not get in the way of opening it
    assert again.is_unlocked()


def test_no_plaintext_in_the_file_or_the_database(signed_in, services):
    pid = services.people.first().id
    assert signed_in.put(f'/api/p/{pid}/mail', json={'password': SECRET}, headers=H).status_code == 200
    assert signed_in.put('/api/settings/llm', json={'api_key': KEY}, headers=H).status_code == 200
    services.gateway.call_tool(pid, 'fdb_setup', dict(PROFILE))
    raw = disk(services.settings)
    assert SECRET.encode() not in raw and KEY.encode() not in raw
    with sqlite3.connect(services.settings.data_dir / 'brokerbane.db') as conn:
        dump = '\n'.join(conn.iterdump())
    assert SECRET not in dump and KEY not in dump
    assert services.vault.smtp_password(pid) == SECRET and services.vault.llm_api_key() == KEY


def test_swapped_entries_fail_to_decrypt(settings):
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set('first_secret', 'one-one-one')
    store.set('second_secret', 'two-two-two')
    data = json.loads(store.path.read_text(encoding='utf-8'))
    data['entries']['first_secret'], data['entries']['second_secret'] = data['entries']['second_secret'], data['entries']['first_secret']
    store.path.write_text(json.dumps(data), encoding='utf-8')
    assert store.get('first_secret') is None and store.get('second_secret') is None


def test_a_tampered_entry_is_treated_as_missing(settings):
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set('llm_api_key', KEY)
    data = json.loads(store.path.read_text(encoding='utf-8'))
    ct = vault_module._unb64(data['entries']['llm_api_key']['ct'])
    data['entries']['llm_api_key']['ct'] = vault_module._b64(bytes([ct[0] ^ 1]) + ct[1:])
    store.path.write_text(json.dumps(data), encoding='utf-8')
    assert store.get('llm_api_key') is None


# 3.2 locking
def test_a_new_instance_starts_locked_and_refuses_reads(settings):
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set_smtp_password('p1', SECRET)
    store.set_llm_api_key(KEY)
    again = new_store(settings)
    assert not again.is_unlocked()
    with pytest.raises(VaultLocked):
        again.smtp_password('p1')
    with pytest.raises(VaultLocked):
        again.llm_api_key()
    with pytest.raises(VaultLocked):
        again.get('llm_api_key')
    with pytest.raises(VaultLocked):
        again.set('anything', 'new-value')
    assert again.get('never_stored') is None
    assert again.smtp_source('p1') == 'stored' and again.smtp_source('p2') is None
    assert again.llm_key_source() == 'stored' and again.has('llm_api_key') and not again.has('nothing')


def test_a_new_services_starts_locked(signed_in, services):
    pid = services.people.first().id
    signed_in.put(f'/api/p/{pid}/mail', json={'password': SECRET}, headers=H)
    second = restart(services.settings)
    assert not second.vault.is_unlocked()
    with pytest.raises(VaultLocked):
        second.vault.smtp_password(pid)
    second.db.close()


def test_wrong_password_does_not_open_and_right_one_does(settings):
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set_llm_api_key(KEY)
    again = new_store(settings)
    with pytest.raises(Problem) as caught:
        again.unlock('another long passphrase')
    assert caught.value.status == 401 and not again.is_unlocked()
    again.unlock(PASSWORD)
    assert again.llm_api_key() == KEY


def test_lock_drops_and_wipes_the_key(settings):
    store = new_store(settings)
    store.unlock(PASSWORD)
    held = store._key
    assert isinstance(held, bytearray) and any(held)
    store.lock()
    assert store._key is None and not any(held) and not store.is_unlocked()


def test_idle_timeout_locks(settings):
    now = [1000.0]
    store = new_store(settings, clock=lambda: now[0])
    store.idle_seconds = 3600
    store.unlock(PASSWORD)
    now[0] += 3000
    store.touch()
    now[0] += 3000
    assert store.is_unlocked()  # used 3000 s ago
    now[0] += 700
    assert not store.is_unlocked()
    store.unlock(PASSWORD)
    store.idle_seconds = None
    now[0] += 10 ** 6
    assert store.is_unlocked()  # "until restart" never times out


def test_signing_in_unlocks_and_the_last_sign_out_locks(signed_in, services):
    assert services.vault.is_unlocked()
    other = TestClient(signed_in.app)
    assert other.post('/api/auth/login', json={'password': PASSWORD}, headers=H).status_code == 200
    assert signed_in.post('/api/auth/logout', headers=H).status_code == 200
    assert services.vault.is_unlocked()  # a session is left
    assert other.post('/api/auth/logout', headers=H).status_code == 200
    assert not services.vault.is_unlocked()
    assert other.post('/api/auth/login', json={'password': PASSWORD}, headers=H).status_code == 200
    assert services.vault.is_unlocked()


def test_vault_routes_state_lock_unlock_and_idle(signed_in, services):
    state = signed_in.get('/api/vault').json()
    assert state['state'] == 'unlocked' and state['idle'] == 'restart' and state['password_from_env'] is False
    assert [o['key'] for o in state['idle_options']] == ['restart', '1h', '8h', '24h']
    assert signed_in.put('/api/vault', json={'idle': '8h'}, headers=H).json()['idle'] == '8h'
    assert services.vault.idle_seconds == 8 * 3600 and services.db.get_setting('vault_idle') == '8h'
    assert signed_in.put('/api/vault', json={'idle': 'soon'}, headers=H).status_code == 400
    assert signed_in.post('/api/vault/lock', headers=H).json()['state'] == 'locked'
    assert signed_in.get('/api/instance').status_code == 200  # the dashboard still loads while locked
    assert signed_in.get('/api/settings').json()['vault']['state'] == 'locked'
    assert signed_in.post('/api/vault/unlock', json={'password': 'not the right one'}, headers=H).status_code == 401
    assert signed_in.post('/api/vault/unlock', json={'password': PASSWORD}, headers=H).json()['state'] == 'unlocked'


def test_unlock_attempts_are_throttled_like_sign_in(signed_in):
    signed_in.post('/api/vault/lock', headers=H)
    codes = [signed_in.post('/api/vault/unlock', json={'password': f'wrong password {n}'}, headers=H).status_code for n in range(6)]
    assert codes == [401] * 5 + [429]
    assert signed_in.post('/api/vault/unlock', json={'password': PASSWORD}, headers=H).status_code == 429


def test_saving_a_secret_while_locked_says_so(signed_in, services):
    pid = services.people.first().id
    signed_in.post('/api/vault/lock', headers=H)
    response = signed_in.put(f'/api/p/{pid}/mail', json={'password': SECRET}, headers=H)
    assert response.status_code == 423 and 'locked' in response.json()['error']


# 3.3 password changes
def test_changing_the_password_keeps_every_secret(signed_in, services):
    pid = services.people.first().id
    signed_in.put(f'/api/p/{pid}/mail', json={'password': SECRET}, headers=H)
    signed_in.put('/api/settings/llm', json={'api_key': KEY}, headers=H)
    before = json.loads(services.vault.path.read_text(encoding='utf-8'))
    new_password = 'another long passphrase'
    assert signed_in.post('/api/auth/password', json={'current': PASSWORD, 'new': new_password}, headers=H).status_code == 200
    after = json.loads(services.vault.path.read_text(encoding='utf-8'))
    assert after['entries'] == before['entries']  # no secret was re-encrypted
    assert after['wrapped_key'] != before['wrapped_key'] and after['kdf']['salt'] != before['kdf']['salt']
    second = restart(services.settings)
    with pytest.raises(Problem):
        second.vault.unlock(PASSWORD)
    second.vault.unlock(new_password)
    assert second.vault.smtp_password(pid) == SECRET and second.vault.llm_api_key() == KEY
    second.db.close()


def test_a_wrong_current_password_changes_nothing(signed_in, services):
    before = services.vault.path.read_text(encoding='utf-8')
    assert signed_in.post('/api/auth/password', json={'current': 'not the password', 'new': 'another long passphrase'}, headers=H).status_code == 401
    assert services.vault.path.read_text(encoding='utf-8') == before


def test_reset_discards_the_secrets_and_the_password(settings, tmp_path, monkeypatch, capsys):
    s = Services(settings, network=False)
    s.vault.unlock(PASSWORD)
    s.vault.set_password_hash(auth_module.hash_password(PASSWORD))
    s.vault.set_smtp_password(s.people.first().id, SECRET)
    s.auth = auth_module.Auth(s)
    token = s.auth.create_session()
    s.db.close()
    monkeypatch.setattr('builtins.input', lambda prompt='': 'nope')
    assert main(['--data', str(settings.data_dir), 'vault', 'reset']) == 1
    assert (settings.data_dir / 'secrets.json').exists()
    monkeypatch.setattr('builtins.input', lambda prompt='': 'reset')
    assert main(['--data', str(settings.data_dir), 'vault', 'reset']) == 0
    assert not (settings.data_dir / 'secrets.json').exists()
    again = Services(settings, network=False)
    assert auth_module.Auth(again).setup_needed() and not auth_module.Auth(again).valid(token)
    again.db.close()


# 3.4 migration
V1_SECRETS = {'password_hash': auth_module.hash_password(PASSWORD), 'llm_api_key': KEY, 'smtp_password': {'p-one': SECRET, 'p-two': 'second-mailbox-pass'}}


def test_a_v1_file_is_encrypted_at_the_first_unlock(settings):
    path = settings.data_dir / 'secrets.json'
    path.write_text(json.dumps(V1_SECRETS), encoding='utf-8')
    store = new_store(settings)
    assert store.needs_migration() and store.llm_key_source() == 'stored' and store.smtp_source('p-one') == 'stored'
    with pytest.raises(VaultLocked):
        store.llm_api_key()
    store.unlock(PASSWORD)
    assert store.initialised() and not store.needs_migration()
    assert store.llm_api_key() == KEY and store.smtp_password('p-one') == SECRET and store.smtp_password('p-two') == 'second-mailbox-pass'
    assert store.password_hash() == V1_SECRETS['password_hash']
    raw = disk(settings)
    assert KEY.encode() not in raw and SECRET.encode() not in raw and b'second-mailbox-pass' not in raw
    assert sorted(p.name for p in settings.data_dir.iterdir() if p.name.startswith('secrets')) == ['secrets.json']


def test_first_sign_in_after_the_upgrade_migrates_and_still_signs_in(settings):
    (settings.data_dir / 'secrets.json').write_text(json.dumps(V1_SECRETS), encoding='utf-8')
    s = Services(settings, network=False)
    pid = s.people.first().id
    s.vault.unlock(PASSWORD)  # what signing in does
    s.vault.set_smtp_password(pid, SECRET)
    s.vault.lock()
    with TestClient(create_app(settings, services=s, start_background=False)) as c:
        assert c.get('/api/auth/state').json()['setup_needed'] is False
        assert c.post('/api/auth/login', json={'password': PASSWORD}, headers=H).status_code == 200
        assert c.get('/api/vault').json()['state'] == 'unlocked'
    assert s.vault.llm_api_key() == KEY and s.vault.smtp_password(pid) == SECRET


def test_migration_from_a_v1_file_through_the_sign_in_route(settings):
    (settings.data_dir / 'secrets.json').write_text(json.dumps(V1_SECRETS), encoding='utf-8')
    s = Services(settings, network=False)
    with TestClient(create_app(settings, services=s, start_background=False)) as c:
        assert c.post('/api/auth/login', json={'password': PASSWORD}, headers=H).status_code == 200
    assert s.vault.initialised() and s.vault.llm_api_key() == KEY and KEY.encode() not in disk(settings)
    s.db.close()


def test_a_v1_file_with_the_password_from_the_environment(settings):
    (settings.data_dir / 'secrets.json').write_text(json.dumps({'llm_api_key': KEY}), encoding='utf-8')
    settings.password = PASSWORD
    s = Services(settings, network=False)
    with TestClient(create_app(settings, services=s, start_background=False)) as c:
        assert c.post('/api/auth/login', json={'password': PASSWORD}, headers=H).status_code == 200
        state = c.get('/api/vault').json()
        assert state['state'] == 'unlocked' and state['env_password_warning'] is True
        assert c.get('/api/settings').json()['vault']['env_password_warning'] is True
    assert s.vault.llm_api_key() == KEY and KEY.encode() not in disk(settings)
    s.db.close()


# 3.6 environment secrets
def test_environment_secrets_work_while_locked_and_are_reported(settings):
    store = new_store(settings, env_smtp_password='env-mail-pass-9', env_llm_key='env-llm-key-8')
    store.set_first_person('p1')
    assert not store.is_unlocked()
    assert store.smtp_password('p1') == 'env-mail-pass-9' and store.smtp_source('p1') == 'environment'
    assert store.llm_api_key() == 'env-llm-key-8' and store.llm_key_source() == 'environment'
    assert store.redact('x env-mail-pass-9 y env-llm-key-8') == f'x {HIDDEN} y {HIDDEN}'
    assert [item['variable'] for item in store.environment_secrets()] == ['FDB_SMTP_PASS', 'BROKERBANE_LLM_API_KEY']


def test_vault_state_lists_environment_secrets_as_kept_outside(settings, monkeypatch):
    monkeypatch.setenv('FDB_SMTP_PASS', 'env-mail-pass-9')
    monkeypatch.setenv('BROKERBANE_LLM_API_KEY', 'env-llm-key-8')
    s = Services(settings, network=False)
    with TestClient(create_app(settings, services=s, start_background=False)) as c:
        c.post('/api/auth/setup', json={'password': PASSWORD}, headers=H)
        state = c.get('/api/vault').json()
        assert [e['note'] for e in state['environment_secrets']] == ['kept outside the vault'] * 2
        assert state['env_password_warning'] is False
        assert 'env-mail-pass-9' not in c.get('/api/settings').text
    s.db.close()


# 3.9 redaction
def test_redaction_covers_every_string_held_including_nested_values(settings):
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set('mail_bridge:p1', {'outer': {'inner': 'deep-secret-value'}, 'tokens': ['list-secret-value']})
    store.set('mail_token:p1', 'plain-token-value')
    store.set_llm_api_key(KEY)
    text = 'a deep-secret-value b list-secret-value c plain-token-value d ' + KEY
    assert store.redact(text) == f'a {HIDDEN} b {HIDDEN} c {HIDDEN} d {HIDDEN}'
    assert store.redact({'log': [text]}) == {'log': [f'a {HIDDEN} b {HIDDEN} c {HIDDEN} d {HIDDEN}']}
    store.lock()
    assert store.redact('deep-secret-value') == 'deep-secret-value'  # nothing is decrypted while locked, so nothing is held to scrub


def test_generic_entries_set_get_and_delete(settings):
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set('mail_oauth_refresh:p1', 'refresh-token-1234')
    assert store.get('mail_oauth_refresh:p1') == 'refresh-token-1234'
    store.set('mail_oauth_refresh:p1', None)
    assert store.get('mail_oauth_refresh:p1') is None and not store.has('mail_oauth_refresh:p1')


def test_forgetting_needs_no_key(settings):
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set('mail_token:p1', 'token-one-1234')
    store.set('mail_token:p2', 'token-two-1234')
    again = new_store(settings)
    assert again.forget_person('p1') == ['mail_token:p1'] and again.names() == ['mail_token:p2']
    again.set('mail_token:p2', None)
    assert again.names() == []


# 3.7 hands-off
def test_hands_off_deletes_the_persons_credentials_and_refuses_automatic_sending(signed_in, services, monkeypatch):
    first = services.people.first().id
    second = services.add_person('Sam').id
    for pid in (first, second):
        services.gateway.call_tool(pid, 'fdb_setup', dict(PROFILE, email='avery@gmail.com'))
        services.vault.set_smtp_password(pid, SECRET + pid)
    services.vault.set('mail_oauth_refresh:' + first, 'refresh-token-1234')
    services.vault.set('mail_token:' + first, 'smtp-token-1234')
    services.vault.set('mail_token:' + second, 'second-token-1234')
    assert signed_in.get(f'/api/p/{first}/mail').json()['handsoff'] is False
    signed_in.post('/api/vault/lock', headers=H)  # turning it on needs no key
    response = signed_in.put(f'/api/p/{first}/mail', json={'handsoff': True}, headers=H)
    assert response.status_code == 200 and response.json()['handsoff'] is True and response.json()['password_source'] is None
    assert services.vault.names() == [f'mail_token:{second}', f'smtp_password:{second}']
    signed_in.post('/api/vault/unlock', json={'password': PASSWORD}, headers=H)
    assert signed_in.put(f'/api/p/{first}/mail', json={'password': 'new-app-password'}, headers=H).status_code == 409
    outbox = signed_in.get(f'/api/p/{first}/outbox').json()
    assert outbox['can_send'] is False and outbox['handsoff'] is True
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    services.gateway.call_tool(first, 'fdb_write_letters', {'limit': 1})
    sent = signed_in.post(f'/api/p/{first}/outbox/send', json={}, headers=H)
    assert sent.status_code == 400 and 'by hand' in sent.json()['error'] and 'messages' not in seen
    assert signed_in.get(f'/api/p/{second}/mail').json()['password_source'] == 'stored'
    assert signed_in.put(f'/api/p/{first}/mail', json={'handsoff': False}, headers=H).json()['handsoff'] is False


def test_hands_off_is_refused_for_the_environment_password_too(settings, monkeypatch):
    monkeypatch.setenv('FDB_SMTP_PASS', 'env-mail-pass-9')
    s = Services(settings, network=False)
    pid = s.people.first().id
    s.gateway.set_handsoff(pid, True)
    assert s.gateway.can_send(pid) is False and s.gateway.context_for(pid).mail.password is None
    s.db.close()


# 3.5 waiting for unlock
def run(coro):
    return asyncio.run(coro)


async def settle(s):
    for _ in range(300):
        jobs = [t for t in list(s.agent._tasks.values()) + list(s.tasks._running.values()) if not t.done()]
        if not jobs:
            return
        await asyncio.sleep(0.01)


def prepared(settings, script=None, letters=1):
    s = Services(settings, network=False, provider_factory=lambda config: ScriptedProvider(script))
    s.vault.unlock(PASSWORD)
    pid = s.people.first().id
    s.gateway.call_tool(pid, 'fdb_setup', dict(PROFILE, email='avery@gmail.com'))

    def load():
        with storage.one_at_a_time():
            state = storage.load()
            roster.import_registry(state, REGISTRY)
            storage.save(state)
    s.gateway.run(pid, load)
    s.gateway.call_tool(pid, 'fdb_write_letters', {'limit': letters})
    s.vault.set_smtp_password(pid, SECRET)
    s.set_autonomy('autonomous')
    return s, pid


def test_a_send_task_waits_for_unlock_and_runs_when_unlocked(settings, monkeypatch):
    s, pid = prepared(settings)
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    task = s.tasks.create(pid, 'send', {'limit': 1})
    s.vault.lock()

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        waiting = await s.tasks.run_task(pid, task['id'])
        assert waiting['status'] == 'waiting_unlock' and waiting['finished_at'] is None and 'unlock' in waiting['summary']
        assert 'messages' not in seen and s.tasks.is_running(task['id'])
        with pytest.raises(Problem):
            await s.tasks.run_task(pid, task['id'])  # one waiting run at a time
        assert s.tasks.resume_waiting() == []  # still locked
        s.vault.unlock(PASSWORD)
        await asyncio.sleep(0)  # unlocking schedules the resume on the bound event loop
        await settle(s)
        return s.tasks.run_row(waiting['id'])
    finished = run(go())
    assert finished['status'] == 'succeeded' and len(seen['messages']) == 1 and finished['finished_at']
    s.db.close()


def test_a_scheduled_send_while_locked_writes_letters_and_waits(settings, monkeypatch):
    s, pid = prepared(settings, letters=0)
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    s.vault.lock()

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        routine = await s.tasks.run_kind(pid, 'routine', {'limit': 2, 'send': True})
        assert routine['status'] == 'waiting_unlock' and 'letters written' in routine['summary']
        assert s.gateway.outbox(pid)  # the letters exist
        assert routine['result']['resume']['kind'] == 'routine_tail'
        s.vault.unlock(PASSWORD)
        await asyncio.sleep(0)
        await settle(s)
        running = s.tasks.run_row(routine['id'])
        assert running['status'] == 'running' and len(seen['messages']) == 1, 'the first letter goes at once; the rest trickle out and the run shows progress'
        for _ in range(10):  # the gaps pass, one letter a tick
            s.db.execute('UPDATE mailbox_state SET next_send_at = 0')
            await s.tasks.tick()
        return s.tasks.run_row(routine['id'])
    finished = run(go())
    assert finished['status'] == 'succeeded' and len(seen['messages']) == 2 and finished['finished_at']
    s.db.close()


def test_work_that_needs_no_secret_runs_while_locked(settings):
    s, pid = prepared(settings)
    s.vault.lock()

    async def go():
        written = await s.tasks.run_kind(pid, 'write_letters', {'limit': 1})
        report = await s.tasks.run_kind(pid, 'report', {})
        routine = await s.tasks.run_kind(pid, 'routine', {'limit': 1})
        return written, report, routine
    written, report, routine = run(go())
    assert written['status'] == 'succeeded' and report['status'] == 'succeeded' and routine['status'] == 'succeeded'
    assert s.gateway.status(pid)['profile_set']
    s.db.close()


def test_reading_the_mailbox_while_locked_waits_but_the_rest_of_the_routine_runs(settings, monkeypatch):
    s, pid = prepared(settings, letters=0)
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    monkeypatch.setattr('brokerbane.core.inbound.inbox', lambda state, password=None, connect=None: (seen.setdefault('inbox', []), [])[1])
    s.vault.lock()

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        check = await s.tasks.run_kind(pid, 'check_inbox', {})
        assert check['status'] == 'waiting_unlock'
        s.tasks._finish(check['id'], 'stopped', 'Left for the next unlock.')
        routine = await s.tasks.run_kind(pid, 'routine', {'limit': 1, 'read_inbox': True, 'send': True})
        assert routine['status'] == 'waiting_unlock' and 'letters written' in routine['summary'] and s.gateway.outbox(pid)
        assert 'inbox' not in seen and 'messages' not in seen
        s.vault.unlock(PASSWORD)
        await asyncio.sleep(0)
        await settle(s)
        return s.tasks.run_row(routine['id'])
    finished = run(go())
    assert finished['status'] == 'succeeded' and 'inbox' in seen and seen['messages']
    s.db.close()


def test_an_agent_step_that_needs_the_secret_waits_and_carries_on(settings, monkeypatch):
    s, pid = prepared(settings, [use(call('fdb_send', {'limit': 1})), say('Sent.')])
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    s.save_llm({'kind': 'openai', 'base_url': 'http://localhost:11434/v1', 'model': 'test-model'})
    conversation = s.agent.create_conversation(pid)
    s.vault.lock()

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        r = s.agent.send(pid, conversation['id'], 'Send them', wait=True)
        waiting = await s.agent.drive(r['id'])
        assert waiting['status'] == 'waiting_unlock' and 'unlock' in waiting['error'] and 'messages' not in seen
        with pytest.raises(Problem):
            s.agent.send(pid, conversation['id'], 'again', wait=True)  # the run is still open
        s.vault.unlock(PASSWORD)
        await asyncio.sleep(0)
        await settle(s)
        return s.agent.run(r['id'])
    finished = run(go())
    assert finished['status'] == 'done' and len(seen['messages']) == 1
    s.db.close()


def test_an_agent_that_calls_a_tool_needing_no_secret_runs_while_locked(settings):
    s, pid = prepared(settings, [use(call('fdb_status')), say('All good.')])
    s.save_llm({'kind': 'openai', 'base_url': 'http://localhost:11434/v1', 'model': 'test-model'})
    conversation = s.agent.create_conversation(pid)
    s.vault.lock()

    async def go():
        r = s.agent.send(pid, conversation['id'], 'status', wait=True)
        return await s.agent.drive(r['id'])
    assert run(go())['status'] == 'done'
    s.db.close()


def test_a_stored_model_key_makes_the_agent_wait_while_locked(settings):
    s, pid = prepared(settings, [say('Hello.')])
    s.save_llm({'kind': 'openai', 'base_url': 'https://api.example.com/v1', 'model': 'test-model', 'api_key': KEY})
    conversation = s.agent.create_conversation(pid)
    s.vault.lock()
    assert s.llm_settings()['configured'] is True and s.llm_settings()['key_source'] == 'stored'

    async def go():
        r = s.agent.send(pid, conversation['id'], 'hello', wait=True)
        return await s.agent.drive(r['id'])
    assert run(go())['status'] == 'waiting_unlock'
    s.db.close()


def test_approving_a_send_while_locked_keeps_the_approval_open(settings, monkeypatch):
    s, pid = prepared(settings)
    s.set_autonomy('ask')
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    approval = s.approvals.create(pid, 'fdb_send', {'limit': 1})
    s.vault.lock()

    async def go():
        with pytest.raises(VaultLocked):
            await s.approvals.decide(approval['id'], True)
        assert s.approvals.get(approval['id'])['status'] == 'pending'
        s.vault.unlock(PASSWORD)
        return await s.approvals.decide(approval['id'], True)
    assert run(go())['status'] == 'approved' and len(seen['messages']) == 1
    s.db.close()


# 3.8 export
def test_export_plain_writes_the_v1_layout_after_asking(settings, tmp_path, monkeypatch, capsys):
    store = new_store(settings)
    store.unlock(PASSWORD)
    store.set_password_hash(auth_module.hash_password(PASSWORD))
    store.set_llm_api_key(KEY)
    store.set_smtp_password('p-one', SECRET)
    out = tmp_path / 'plain.json'
    args = ['--data', str(settings.data_dir), 'vault', 'export', '--plain', '--out', str(out)]
    monkeypatch.setattr('getpass.getpass', lambda prompt='': 'not the right password')
    monkeypatch.setattr('builtins.input', lambda prompt='': 'export')
    assert main(args) == 1 and not out.exists()
    monkeypatch.setattr('getpass.getpass', lambda prompt='': PASSWORD)
    monkeypatch.setattr('builtins.input', lambda prompt='': 'yes please')
    assert main(args) == 1 and not out.exists()  # no confirmation, nothing written
    monkeypatch.setattr('builtins.input', lambda prompt='': 'export')
    assert main(args) == 0
    plain = json.loads(out.read_text(encoding='utf-8'))
    assert plain['llm_api_key'] == KEY and plain['smtp_password'] == {'p-one': SECRET}
    assert auth_module.check_password(PASSWORD, plain['password_hash'])
    assert 'version' not in plain
    assert main(['--data', str(settings.data_dir), 'vault', 'export']) == 2  # --plain is required
    v1 = new_store(settings)  # the file is what v1 read: a plain mapping of names to values
    v1.path.write_text(out.read_text(encoding='utf-8'), encoding='utf-8')
    assert v1.needs_migration()


def test_the_documented_key_derivation_settings_are_the_defaults():
    source = inspect.getsource(vault_module)
    assert 'KDF_N, KDF_R, KDF_P = 2 ** 17, 8, 1' in source and vault_module.VERSION == 2


def test_the_classifier_key_is_a_vault_secret_and_the_environment_one_wins(tmp_path):
    store = vault_module.SecretStore(tmp_path / 'secrets.json', env_classifier_key='env-classifier-key-1234')
    store.unlock('a long test passphrase')
    assert store.classifier_api_key() == 'env-classifier-key-1234' and store.classifier_key_source() == 'environment'
    assert {'name': 'Reply classifier API key', 'variable': 'BROKERBANE_CLASSIFIER_API_KEY'} in store.environment_secrets()
    assert 'env-classifier-key-1234' not in store.redact('key env-classifier-key-1234')
    plain = vault_module.SecretStore(tmp_path / 'other.json')
    plain.unlock('a long test passphrase')
    plain.set_classifier_api_key('stored-classifier-key-5678')
    assert plain.classifier_api_key() == 'stored-classifier-key-5678' and plain.classifier_key_source() == 'stored'
    assert 'stored-classifier-key-5678' not in plain.redact('the key stored-classifier-key-5678')
    plain.set_classifier_api_key(None)
    assert plain.classifier_key_source() is None
