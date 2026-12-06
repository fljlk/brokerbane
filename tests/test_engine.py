import os
import threading
import time

import pytest
from helpers import PROFILE, make_gateway, set_up_person, stand_in_smtp

from brokerbane.core import storage, tracker
from brokerbane.errors import Problem


@pytest.fixture
def gateway(db, people, vault):
    people.ensure_one('Avery')
    return make_gateway(db, people, vault)


@pytest.fixture
def avery(people):
    return people.first().id


def test_core_refusal_is_a_plain_problem(gateway, avery):
    with pytest.raises(Problem) as caught:
        gateway.call_tool(avery, 'fdb_write_letters', {'limit': 1})
    assert 'Tell me who you are first' in caught.value.message


def test_tool_catalogue_has_the_core_tools():
    from brokerbane.core import mcp_server

    names = {tool[0] for tool in mcp_server.TOOLS}
    assert {'fdb_status', 'fdb_write_letters', 'fdb_send', 'fdb_read_reply', 'fdb_setup'} <= names


def test_two_concurrent_calls_both_persist(gateway, avery):
    set_up_person(gateway, avery)
    errors = []

    def add(n):
        try:
            gateway.call_tool(avery, 'fdb_add_broker', {'name': f'Hand Added {n}', 'email': f'privacy@hand{n}.example.com'})
        except Exception as problem:  # pragma: no cover - reported below
            errors.append(problem)

    threads = [threading.Thread(target=add, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    names = {b['name'] for b in gateway.state(avery)['brokers'].values()}
    assert {f'Hand Added {n}' for n in range(6)} <= names


def test_two_people_touch_only_their_own_folders(gateway, people, avery, settings):
    sam = people.create('Sam').id
    set_up_person(gateway, avery)
    assert gateway.profile(sam) is None
    assert gateway.profile(avery)['name'] == PROFILE['name']
    assert (people.engine_home(avery) / 'state.json').exists()
    assert (people.engine_home(sam) / 'state.json').read_text(encoding='utf-8') != (people.engine_home(avery) / 'state.json').read_text(encoding='utf-8')  # Sam has the broker list, none of Avery's own records
    assert gateway.state(sam)['requests'] == {} and gateway.profile(sam) is None
    assert 'FDB_HOME' not in os.environ
    assert not (settings.data_dir.parent / '.fuck_data_brokers').exists()


def test_concurrent_operations_for_two_people(gateway, people, avery):
    sam = people.create('Sam').id
    results = {}

    def setup(pid, name):
        gateway.call_tool(pid, 'fdb_setup', dict(PROFILE, name=name))
        results[pid] = gateway.profile(pid)['name']

    threads = [threading.Thread(target=setup, args=(avery, 'Avery Exampleton')), threading.Thread(target=setup, args=(sam, 'Sam Sampleton'))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == {avery: 'Avery Exampleton', sam: 'Sam Sampleton'}


def test_send_signs_in_with_the_persons_password_and_never_the_environment(gateway, vault, avery, monkeypatch, db):
    set_up_person(gateway, avery, dict(PROFILE, email='avery@gmail.com'))
    gateway.call_tool(avery, 'fdb_write_letters', {'limit': 2})
    vault.set_smtp_password(avery, 'app-password-for-test')
    seen = {}
    stand_in_smtp(monkeypatch, seen, on_login=lambda: seen.setdefault('env_during', os.environ.get('FDB_SMTP_PASS')))
    result = gateway.call_tool(avery, 'fdb_send', {'limit': 2})
    assert seen['login'] == ('avery@gmail.com', 'app-password-for-test')
    assert seen['env_during'] is None and 'FDB_SMTP_PASS' not in os.environ
    assert len(result['sent']) == 2 and len(seen['messages']) == 2
    assert 'app-password-for-test' not in str(db.all('SELECT * FROM request_events'))


def test_send_without_password_points_to_settings(gateway, avery):
    set_up_person(gateway, avery, dict(PROFILE, email='avery@gmail.com'))
    gateway.call_tool(avery, 'fdb_write_letters', {'limit': 1})
    with pytest.raises(Problem) as caught:
        gateway.call_tool(avery, 'fdb_send', {})
    assert 'Settings' in caught.value.message


def test_journal_records_sent_answered_and_done(gateway, avery):
    set_up_person(gateway, avery)
    letters = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 1})['letters']
    ref = letters[0]['ref']
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    gateway.call_tool(avery, 'fdb_read_reply', {'ref': ref, 'text': 'Your data has been deleted from our systems.'})
    kinds = [(e['kind'], e['to_state']) for e in gateway.journal.events(person_id=avery, ref=ref)]
    assert ('created', 'draft') in kinds and ('sent', 'sent') in kinds and ('state', 'done') in kinds


def test_journal_catches_changes_made_outside_the_service(gateway, avery):
    set_up_person(gateway, avery)
    ref = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 1})['letters'][0]['ref']

    def outside():  # as the core's own command line would, without the gateway's journal
        with storage.one_at_a_time():
            state = storage.load()
            tracker.mark_sent(state, [ref])
            storage.save(state)
    gateway.run(avery, outside, record=False)
    gateway.reconcile_all()
    late = [e for e in gateway.journal.events(person_id=avery, ref=ref) if e['seen_late']]
    assert {e['kind'] for e in late} >= {'sent', 'state'}


def test_views(gateway, avery):
    set_up_person(gateway, avery)
    refs = [letter['ref'] for letter in gateway.call_tool(avery, 'fdb_write_letters', {'limit': 3})['letters']]
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': refs[0]})
    outbox = gateway.outbox(avery)
    assert len(outbox) == 2 and outbox[0]['mailto'].startswith('mailto:')
    in_progress = gateway.requests(avery, bucket_filter='in_progress')
    assert [row['ref'] for row in in_progress] == [refs[0]]
    assert gateway.requests(avery, overdue=True) == []

    def overdue():
        with storage.one_at_a_time():
            state = storage.load()
            state['requests'][refs[0]]['due_at'] = int(time.time()) - 60
            storage.save(state)
    gateway.run(avery, overdue)
    assert [row['ref'] for row in gateway.requests(avery, overdue=True)] == [refs[0]]
    detail = gateway.request(avery, refs[0])
    assert detail['body'] and detail['trail'] and detail['state_words'] == 'sent, waiting'
    assert gateway.find_brokers(avery, 'Example Broker 1')['matching'] >= 1
    assert gateway.status(avery)['letters_waiting'] == 2
