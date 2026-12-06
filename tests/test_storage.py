import os
import stat
import sys

import pytest

from brokerbane.db import MIGRATIONS, Database
from brokerbane.errors import Problem
from brokerbane.vault import HIDDEN, SecretStore


def test_fresh_database_migrates_and_second_start_is_a_no_op(settings):
    first = Database(settings.data_dir / 'x.db')
    assert first.version == len(MIGRATIONS)
    first.close()
    second = Database(settings.data_dir / 'x.db')
    assert second.migrate() == 0
    assert second.version == len(MIGRATIONS)
    tables = {row['name'] for row in second.all("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {'people', 'request_events', 'custom_removals', 'reports', 'conversations', 'messages', 'runs', 'approvals',
            'tasks', 'task_runs', 'sessions', 'login_attempts', 'settings'} <= tables
    second.close()


def test_settings_round_trip(db):
    db.set_setting('autonomy', 'ask')
    assert db.get_setting('autonomy') == 'ask'
    db.set_setting('autonomy', None)
    assert db.get_setting('autonomy', 'default') == 'default'


def test_secret_set_and_remove(vault):
    vault.set_smtp_password('p1', 'app-pass-1234')
    assert vault.smtp_password('p1') == 'app-pass-1234'
    assert vault.smtp_source('p1') == 'stored'
    vault.set_smtp_password('p1', None)
    assert vault.smtp_password('p1') is None
    assert vault.smtp_source('p1') is None


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX file modes')
def test_secret_file_is_private(vault):
    vault.set_llm_api_key('sk-test-123456')
    assert stat.S_IMODE(os.stat(vault.path).st_mode) == 0o600


def test_environment_takes_precedence_and_only_for_first_person(settings):
    store = SecretStore(settings.data_dir / 'secrets.json', env_smtp_password='from-env-999', env_llm_key='env-key-555')
    store.unlock('a long test passphrase')
    store.set_first_person('p1')
    store.set_smtp_password('p1', 'stored-111')
    store.set_smtp_password('p2', 'stored-222')
    store.set_llm_api_key('stored-key-333')
    assert store.smtp_password('p1') == 'from-env-999' and store.smtp_source('p1') == 'environment'
    assert store.smtp_password('p2') == 'stored-222'
    assert store.llm_api_key() == 'env-key-555' and store.llm_key_source() == 'environment'


def test_redaction_inside_error_strings(vault):
    vault.set_smtp_password('p1', 'hunter2-secret')
    vault.set_llm_api_key('sk-abcdef')
    message = 'Login failed for hunter2-secret; key sk-abcdef rejected'
    assert vault.redact(message) == f'Login failed for {HIDDEN}; key {HIDDEN} rejected'
    assert vault.redact({'log': ['x hunter2-secret']}) == {'log': [f'x {HIDDEN}']}


def test_first_person_created_once(people):
    one = people.ensure_one()
    assert people.ensure_one().id == one.id
    assert people.engine_home(one.id).is_dir()


def test_add_rename_and_limit(people):
    people.ensure_one()
    sam = people.create('Sam')
    assert people.rename(sam.id, 'Samira').display_name == 'Samira'
    for index in range(8):
        people.create(f'Person {index}')
    with pytest.raises(Problem):
        people.create('Eleventh')


def test_remove_needs_exact_name_and_deletes_everything(people, db, vault):
    people.ensure_one()
    sam = people.create('Sam')
    vault.set_smtp_password(sam.id, 'sam-pass-1234')
    db.execute("INSERT INTO tasks (id, person_id, name, kind, params, created_at) VALUES ('t1', ?, 'x', 'routine', '{}', 0)", (sam.id,))
    home = people.engine_home(sam.id)
    with pytest.raises(Problem):
        people.remove(sam.id, 'Someone else')
    assert people.get(sam.id) is not None and home.exists()
    people.remove(sam.id, 'Sam')
    assert people.get(sam.id) is None
    assert not home.exists()
    assert db.scalar('SELECT COUNT(*) FROM tasks WHERE person_id = ?', (sam.id,)) == 0
    assert vault.smtp_password(sam.id) is None


def test_interval_bounds(people):
    person = people.ensure_one()
    assert people.update_preferences(person.id, reinterval_days=60).reinterval_days == 60
    with pytest.raises(Problem):
        people.update_preferences(person.id, reinterval_days=10)
