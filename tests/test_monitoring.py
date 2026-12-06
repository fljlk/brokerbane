import time

import pytest
from helpers import make_gateway, set_up_person

from brokerbane import monitoring
from brokerbane.core import storage

DAY = 86400


@pytest.fixture
def gateway(db, people, vault):
    people.ensure_one('Avery')
    return make_gateway(db, people, vault)


@pytest.fixture
def avery(people):
    return people.first().id


def deleted_days_ago(gateway, person_id, days):
    """One broker asked, the letter sent `days` ago, and the broker said it deleted the data."""
    letter = gateway.call_tool(person_id, 'fdb_write_letters', {'limit': 1, 'match': 'Example Broker 1'})['letters'][0]
    gateway.call_tool(person_id, 'fdb_mark_sent', {'refs': letter['ref']})

    def backdate():
        with storage.one_at_a_time():
            state = storage.load()
            state['requests'][letter['ref']]['sent_at'] = int(time.time()) - days * DAY
            storage.save(state)
    gateway.run(person_id, backdate)
    gateway.call_tool(person_id, 'fdb_read_reply', {'ref': letter['ref'], 'text': 'Your data has been deleted from our systems.'})
    return letter


def test_broker_deleted_91_days_ago_is_in_the_next_batch(gateway, avery):
    set_up_person(gateway, avery)
    first = deleted_days_ago(gateway, avery, 91)
    again = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 5, 'match': 'Example Broker 1'})['letters']
    assert first['broker'] in [letter['broker'] for letter in again]


def test_not_yet_due_is_not_asked_again(gateway, avery):
    set_up_person(gateway, avery)
    first = deleted_days_ago(gateway, avery, 30)
    again = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 5, 'match': 'Example Broker 1'})['letters']
    assert first['broker'] not in [letter['broker'] for letter in again]


def test_cycle_off_never_asks_again(gateway, people, avery):
    set_up_person(gateway, avery)
    first = deleted_days_ago(gateway, avery, 400)
    people.update_preferences(avery, monitoring=False)
    again = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 5, 'match': 'Example Broker 1'})['letters']
    assert first['broker'] not in [letter['broker'] for letter in again]


def test_shorter_interval_asks_sooner(gateway, people, avery):
    set_up_person(gateway, avery)
    people.update_preferences(avery, reinterval_days=30)
    first = deleted_days_ago(gateway, avery, 31)
    again = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 5, 'match': 'Example Broker 1'})['letters']
    assert first['broker'] in [letter['broker'] for letter in again]


@pytest.mark.parametrize(('state', 'cycle_on', 'expected'), [
    (None, True, 'not_started'), ('draft', True, 'not_started'),
    ('sent', True, 'in_progress'), ('acknowledged', True, 'in_progress'), ('answered', True, 'in_progress'),
    ('form', True, 'needs_you'), ('id_wall', True, 'needs_you'), ('refused', True, 'needs_you'), ('bounced', True, 'needs_you'),
    ('done', True, 'monitoring'), ('no_record', True, 'completed'),
    ('done', False, 'completed'), ('no_record', False, 'completed'), ('sent', False, 'in_progress'),
    ('not_applicable', True, 'completed'), ('not_applicable', False, 'completed'),
])
def test_bucket_for_every_core_state(state, cycle_on, expected):
    assert monitoring.bucket(state, cycle_on) == expected


def test_every_core_state_has_a_bucket():
    from brokerbane.core import tracker

    for state in tracker.STATE_WORDS:
        assert monitoring.bucket(state, True) in monitoring.BUCKETS


def test_monitoring_shows_next_request_date_and_core_words(gateway, avery):
    set_up_person(gateway, avery)
    letter = deleted_days_ago(gateway, avery, 10)
    row = gateway.request(avery, letter['ref'])
    assert row['bucket'] == 'monitoring' and row['state_words'] == 'they say deleted'
    assert row['next_request_at'] == pytest.approx(row['sent_at'] + 90 * DAY, abs=5)
    assert gateway.status(avery)['next_request_at'] == row['next_request_at']


def test_completed_when_cycle_off(gateway, people, avery):
    set_up_person(gateway, avery)
    letter = deleted_days_ago(gateway, avery, 10)
    people.update_preferences(avery, monitoring=False)
    row = gateway.request(avery, letter['ref'])
    assert row['bucket'] == 'completed' and row['next_request_at'] is None


def test_counts_skip_platforms_and_skipped(gateway, avery):
    set_up_person(gateway, avery)
    gateway.call_tool(avery, 'fdb_skip_brokers', {'text': 'Example Broker 2'})  # skips 2, 20..29
    counts = monitoring.counts(gateway.state(avery), True)
    assert counts['not_started'] == 30 - 11
    assert sum(counts.values()) == counts['not_started']


def test_a_broker_that_holds_nothing_is_completed_and_never_asked_again():
    assert monitoring.next_request_at('no_record', 1_000, 1_000, True, 90) is None
    assert monitoring.next_request_at('done', 1_000, 1_000, True, 90) == 1_000 + 90 * monitoring.DAY
