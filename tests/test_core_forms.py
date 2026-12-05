"""Acceptance tests for the web-form-requests spec, run through the engine gateway. No network: no form page is ever fetched."""
import pytest
from helpers import make_gateway, set_up_person

from brokerbane.core import clock, laws, storage, templates, tracker


@pytest.fixture
def gateway(db, people, vault):
    people.ensure_one('Avery')
    return make_gateway(db, people, vault)


@pytest.fixture
def avery(people):
    return people.first().id


@pytest.fixture(autouse=True)
def no_web(monkeypatch):
    """Nothing here may open a page: brokerbane never submits a form or follows a link."""
    import urllib.request

    def refuse(*args, **kwargs):
        raise AssertionError('a web page was opened')
    monkeypatch.setattr(urllib.request, 'urlopen', refuse)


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


def form_only_broker(gateway, person_id):
    """A broker that publishes no privacy email, only its own form."""
    def add(state):
        state['brokers']['ca-900'] = {'name': 'Formonly Data', 'email': '', 'website': 'https://formonly.example.com',
                                      'rights_url': 'https://formonly.example.com/optout', 'source': 'california registry'}
    edit(gateway, person_id, add)
    forms = gateway.call_tool(person_id, 'fdb_forms', {'match': 'formonly'})['forms']
    assert len(forms) == 1
    return forms[0]


USE_OUR_FORM = 'Requests are only accepted through our online form at https://broker4.example.com/privacy.'


# Requirement: Form sheet

def test_use_our_form_reply_moves_the_request_to_the_forms_list(gateway, avery):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    result = gateway.call_tool(avery, 'fdb_read_reply', {'ref': ref, 'text': USE_OUR_FORM})
    assert result['kind'] == 'use_form'
    assert result['form'].startswith('https://broker4.example.com/')
    request = gateway.state(avery)['requests'][ref]
    assert request['state'] == 'form' and request['via'] == 'form'
    forms = gateway.call_tool(avery, 'fdb_forms', {})['forms']
    sheet = next(item for item in forms if item['ref'] == ref)
    assert sheet['form_page'].startswith('https://broker4.example.com/')
    assert sheet['enter']['name'] == 'Avery Exampleton' and sheet['enter']['email'] == 'avery@example.com'
    assert sheet['enter']['city'] == 'Sampleville' and sheet['enter']['region'] == 'CA'
    assert ref in sheet['enter']['request_text']
    assert gateway.request(avery, ref)['form_url'].startswith('https://broker4.example.com/')
    assert gateway.status(avery)['forms_waiting'] == 1
    assert gateway.requests(avery)[0]['state_words'] == tracker.STATE_WORDS['form']


def test_broker_without_email_gets_a_form_sheet_with_its_reference(gateway, avery):
    set_up_person(gateway, avery)
    sheet = form_only_broker(gateway, avery)
    assert sheet['form_page'] == 'https://formonly.example.com/optout'
    assert sheet['ref'] in sheet['enter']['request_text']
    assert laws.LAW_TEXT['ccpa'] in sheet['enter']['request_text']
    assert all(item['broker'] != 'Formonly Data' for item in gateway.outbox(avery)), 'no letter addressed to nobody'


# Requirement: The person submits

def test_marking_a_form_submitted_starts_the_deadline(gateway, avery, monkeypatch):
    set_up_person(gateway, avery)
    sheet = form_only_broker(gateway, avery)
    now = clock.now()
    monkeypatch.setattr(clock, 'now', lambda: now)
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': sheet['ref']})
    request = gateway.state(avery)['requests'][sheet['ref']]
    assert request['state'] == 'sent'
    assert request['sent_at'] == now and request['due_at'] == now + 45 * clock.DAY
    assert any('Form submitted' in line for line in request['log'])
    assert gateway.status(avery)['forms_waiting'] == 0


def test_marking_a_use_our_form_request_submitted_restarts_its_deadline(gateway, avery, monkeypatch):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    gateway.call_tool(avery, 'fdb_read_reply', {'ref': ref, 'text': USE_OUR_FORM})
    later = clock.now() + 3 * clock.DAY
    monkeypatch.setattr(clock, 'now', lambda: later)
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    request = gateway.state(avery)['requests'][ref]
    assert request['state'] == 'sent' and request['due_at'] == later + 45 * clock.DAY


# Requirement: A form demanding ID does not end the request

def test_form_demanding_id_with_a_privacy_email_writes_a_refusal_into_the_outbox(gateway, avery):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    gateway.call_tool(avery, 'fdb_read_reply', {'ref': ref, 'text': USE_OUR_FORM})
    result = gateway.call_tool(avery, 'fdb_form_demands_id', {'ref': ref})
    assert result['kind'] == 'wants_id'
    waiting = [item for item in gateway.outbox(avery) if item['ref'] == ref]
    assert len(waiting) == 1
    assert waiting[0]['to'] == 'privacy@broker4.example.com' and waiting[0]['label'] == 'answer-wants_id'
    assert 'I do not agree to send one' in waiting[0]['body']
    assert gateway.state(avery)['requests'][ref]['state'] == 'answered'


def test_form_sheet_demanding_id_becomes_a_letter_to_the_privacy_address(gateway, avery):
    set_up_person(gateway, avery)
    sheet = form_only_broker(gateway, avery)

    def address_found(state):  # the person found the broker's privacy address on its site
        state['brokers']['ca-900']['email'] = 'privacy@formonly.example.com'
    edit(gateway, avery, address_found)
    gateway.call_tool(avery, 'fdb_form_demands_id', {'ref': sheet['ref']})
    waiting = [item for item in gateway.outbox(avery) if item['ref'] == sheet['ref']]
    assert len(waiting) == 1 and waiting[0]['to'] == 'privacy@formonly.example.com'
    assert templates.ID_WALL in waiting[0]['body']
    assert 'opt me out of its sale or sharing' in waiting[0]['body']


def test_form_demanding_id_with_no_address_marks_an_id_wall_and_shows_the_complaint_route(gateway, avery):
    set_up_person(gateway, avery)
    sheet = form_only_broker(gateway, avery)
    result = gateway.call_tool(avery, 'fdb_form_demands_id', {'ref': sheet['ref']})
    regulator, how = laws.REGULATOR['ccpa']
    assert regulator in result['meaning'] and how in result['meaning']
    assert gateway.state(avery)['requests'][sheet['ref']]['state'] == 'id_wall'
    assert [row['state_words'] for row in gateway.requests(avery) if row['ref'] == sheet['ref']] == ['their only form demands ID']
    complaints = gateway.call_tool(avery, 'fdb_chase', {})['complaints']
    assert [(c['ref'], c['why'], c['regulator']) for c in complaints] == [(sheet['ref'], tracker.WALL_WHY, regulator)]
    assert 'screenshot' in complaints[0]['include']
    assert all(item['ref'] != sheet['ref'] for item in gateway.outbox(avery))
