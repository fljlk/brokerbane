"""Acceptance tests for the follow-up-escalation spec, run through the engine gateway. No network, nothing sent."""
import pytest
from helpers import PROFILE, make_gateway, set_up_person

from brokerbane.core import clock, laws, storage, tracker


@pytest.fixture
def gateway(db, people, vault):
    people.ensure_one('Avery')
    return make_gateway(db, people, vault)


@pytest.fixture
def avery(people):
    return people.first().id


def edit(gateway, person_id, change):
    def run():
        with storage.one_at_a_time():
            state = storage.load()
            change(state)
            storage.save(state)
    gateway.run(person_id, run)


def sent_letter(gateway, person_id, match='Example Broker 4'):
    ref = gateway.call_tool(person_id, 'fdb_write_letters', {'match': match, 'limit': 1})['letters'][0]['ref']
    gateway.call_tool(person_id, 'fdb_mark_sent', {'refs': ref})
    return ref


def past_deadline(gateway, person_id, ref, days=1):
    def overdue(state):
        state['requests'][ref]['due_at'] = clock.now() - days * clock.DAY
    edit(gateway, person_id, overdue)


def jump(monkeypatch, days):
    later = clock.now() + days * clock.DAY
    monkeypatch.setattr(clock, 'now', lambda: later)


def refused_twice(gateway, person_id, ref):
    gateway.call_tool(person_id, 'fdb_read_reply', {'ref': ref, 'text': 'Your request is denied.'})
    gateway.call_tool(person_id, 'fdb_mark_sent', {'refs': ref})  # the answer went out
    return gateway.call_tool(person_id, 'fdb_read_reply', {'ref': ref, 'text': 'Your request is denied.'})


# Requirement: Reminders after the deadline

def test_silent_broker_gets_one_reminder_and_not_a_second(gateway, avery):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    assert gateway.call_tool(avery, 'fdb_chase', {})['reminders'] == [], 'nothing before the deadline'
    past_deadline(gateway, avery, ref)
    assert [row['ref'] for row in gateway.requests(avery, overdue=True)] == [ref]
    first = gateway.call_tool(avery, 'fdb_chase', {})
    assert [(item['ref'], item['to']) for item in first['reminders']] == [(ref, 'privacy@broker4.example.com')]
    waiting = [item for item in gateway.outbox(avery) if item['ref'] == ref]
    assert [item['label'] for item in waiting] == ['reminder']
    assert 'I have no answer' in waiting[0]['body']
    assert gateway.call_tool(avery, 'fdb_chase', {})['reminders'] == []
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})  # the reminder went out
    assert gateway.call_tool(avery, 'fdb_chase', {})['reminders'] == []
    assert gateway.outbox(avery) == []


def test_form_only_broker_reminder_goes_on_the_forms_list(gateway, avery):
    set_up_person(gateway, avery)

    def add(state):
        state['brokers']['ca-900'] = {'name': 'Formonly Data', 'email': '', 'website': 'https://formonly.example.com',
                                      'rights_url': 'https://formonly.example.com/optout', 'source': 'california registry'}
    edit(gateway, avery, add)
    ref = gateway.call_tool(avery, 'fdb_forms', {'match': 'formonly'})['forms'][0]['ref']
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    past_deadline(gateway, avery, ref)
    reminders = gateway.call_tool(avery, 'fdb_chase', {})['reminders']
    assert [(item['ref'], item['form']) for item in reminders] == [(ref, 'https://formonly.example.com/optout')]
    assert gateway.state(avery)['requests'][ref]['state'] == 'form'
    assert any(sheet['ref'] == ref for sheet in gateway.call_tool(avery, 'fdb_forms', {})['forms'])
    assert gateway.call_tool(avery, 'fdb_chase', {})['reminders'] == []


def test_no_complaint_until_fourteen_days_after_the_reminder(gateway, avery, monkeypatch):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    past_deadline(gateway, avery, ref)
    gateway.call_tool(avery, 'fdb_chase', {})
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    jump(monkeypatch, 13)
    assert gateway.call_tool(avery, 'fdb_chase', {})['complaints'] == []
    jump(monkeypatch, 2)
    complaints = gateway.call_tool(avery, 'fdb_chase', {})['complaints']
    assert [(c['ref'], c['why'], c['regulator']) for c in complaints] == [(ref, 'never answered, even after a reminder', laws.REGULATOR['ccpa'][0])]


# Requirement: Complaint routes

def test_ignored_final_notice_lists_the_regulator_the_route_and_what_to_attach(gateway, avery, monkeypatch):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    second = refused_twice(gateway, avery, ref)
    assert second['answer']['kind'] == 'final_notice'
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})  # the final notice went out
    jump(monkeypatch, 6)
    assert gateway.call_tool(avery, 'fdb_chase', {})['complaints'] == [], 'not before the seven days are up'
    jump(monkeypatch, 8)
    complaints = gateway.call_tool(avery, 'fdb_chase', {})['complaints']
    regulator, how = laws.REGULATOR['ccpa']
    assert len(complaints) == 1
    complaint = complaints[0]
    assert (complaint['ref'], complaint['why']) == (ref, 'refused twice and ignored the final notice')
    assert complaint['regulator'] == regulator and complaint['how'] == how
    assert 'final notice' in complaint['include'] and 'original request' in complaint['include']
    assert gateway.requests(avery)[0]['state_words'] == 'refused twice'


def test_no_regulator_shows_no_complaint_route(gateway, avery, monkeypatch):
    set_up_person(gateway, avery, dict(PROFILE, country='Nowhere', place='other'))
    assert laws.REGULATOR['policy'][0] == ''
    ref = sent_letter(gateway, avery)
    second = refused_twice(gateway, avery, ref)
    assert second['answer'] is None, 'no final notice threatens a regulator that does not exist'
    assert laws.REGULATOR['policy'][1] in second['meaning']
    assert gateway.state(avery)['requests'][ref]['state'] == 'refused'
    assert [item for item in gateway.outbox(avery) if item['ref'] == ref] == []
    silent = sent_letter(gateway, avery, 'Example Broker 5')
    past_deadline(gateway, avery, silent)
    gateway.call_tool(avery, 'fdb_chase', {})
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': silent})
    jump(monkeypatch, 30)
    assert gateway.call_tool(avery, 'fdb_chase', {})['complaints'] == []


# Requirement: Honest outcome wording

def test_a_broker_confirming_deletion_is_labelled_they_say_deleted(gateway, avery):
    set_up_person(gateway, avery)
    done, waiting = sent_letter(gateway, avery, 'Example Broker 4'), sent_letter(gateway, avery, 'Example Broker 5')
    gateway.call_tool(avery, 'fdb_read_reply', {'ref': done, 'text': 'Your personal information has been deleted from our systems.'})
    words = {row['ref']: row['state_words'] for row in gateway.requests(avery)}
    assert words == {done: 'they say deleted', waiting: 'sent, waiting'}
    assert gateway.request(avery, done)['state_words'] == 'they say deleted'
    status = gateway.status(avery)
    assert status['by_state'] == {'they say deleted': 1, 'sent, waiting': 1}
    assert 'A sent letter is not a deletion' in status['note']


def test_no_state_is_worded_as_deleted_without_the_brokers_word():
    assert tracker.STATE_WORDS['done'] == 'they say deleted'
    for state, words in tracker.STATE_WORDS.items():
        if state != 'done':
            assert 'deleted' not in words and 'removed' not in words, state
