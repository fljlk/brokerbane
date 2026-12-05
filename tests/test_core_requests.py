"""Acceptance tests for the deletion-requests spec, run through the engine gateway. No network, no real mail server."""
import calendar
import smtplib
import time

import pytest
from helpers import PROFILE, make_gateway, set_up_person

from brokerbane.core import clock, laws, mcp_server, storage, tracker
from brokerbane.errors import Problem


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


def write_one(gateway, person_id, match):
    return gateway.call_tool(person_id, 'fdb_write_letters', {'match': match, 'limit': 1})['letters'][0]['ref']


# Requirement: Minimum profile

def test_a_name_without_letters_is_refused(gateway, avery):
    with pytest.raises(Problem) as caught:
        gateway.call_tool(avery, 'fdb_setup', dict(PROFILE, name='  42 '))
    assert 'full legal name' in caught.value.message
    assert gateway.profile(avery) is None


def test_single_name_is_accepted(gateway, avery):
    gateway.call_tool(avery, 'fdb_setup', dict(PROFILE, name='Alex'))
    assert gateway.profile(avery)['name'] == 'Alex'


def test_profile_never_asks_for_street_birthday_or_phone(gateway, avery):
    fields = next(tool[2] for tool in mcp_server.TOOLS if tool[0] == 'fdb_setup')
    assert set(fields) == {'name', 'email', 'email2', 'city', 'region', 'country', 'place'}
    gateway.call_tool(avery, 'fdb_setup', dict(PROFILE, street='12 Elm Street', birthday='1980-02-03', phone='+1 555 0100', passport='X1234567'))
    assert set(gateway.profile(avery)) == {'name', 'email', 'city', 'region', 'country', 'place'}


def test_place_must_be_a_supported_one(gateway, avery):
    with pytest.raises(Problem) as caught:
        gateway.call_tool(avery, 'fdb_setup', dict(PROFILE, place='atlantis'))
    assert 'california' in caught.value.message


# Requirement: Letters give the minimum

def test_letter_contains_only_name_email_and_city(gateway, avery):
    set_up_person(gateway, avery, dict(PROFILE, email2='avery.other@example.com', street='12 Elm Street', birthday='1980-02-03', phone='+1 555 0100'))
    ref = write_one(gateway, avery, 'Example Broker 4')
    detail = gateway.request(avery, ref)
    body = detail['body']
    for wanted in ('Avery Exampleton', 'avery@example.com', 'avery.other@example.com', 'Sampleville', 'CA'):
        assert wanted in body
    for never in ('12 Elm', 'Elm Street', '1980', '555', 'X1234567', 'birth', 'passport'):
        assert never not in body
    assert 'Please do not use these details for any purpose other than processing this request.' in body
    draft = gateway.state(avery)['requests'][ref]['draft']
    with open(draft, encoding='utf-8') as file:
        assert 'Elm Street' not in file.read()


# Requirement: Letters quote the law of the place the person lives

def test_person_in_the_eu_invokes_gdpr_articles_17_and_21(gateway, avery):
    set_up_person(gateway, avery, dict(PROFILE, city='Lyon', region='Rhone', country='France', place='eu'))
    ref = write_one(gateway, avery, 'Example Broker 4')
    detail = gateway.request(avery, ref)
    assert detail['law'] == 'gdpr'
    assert 'Article 17' in detail['body'] and 'Article 21' in detail['body']
    assert 'GDPR Article 17 erasure and Article 21 objection' in detail['subject']


def test_californian_invokes_the_ccpa(gateway, avery):
    set_up_person(gateway, avery)
    ref = write_one(gateway, avery, 'Example Broker 4')
    assert gateway.request(avery, ref)['law'] == 'ccpa'
    assert gateway.request(avery, ref)['body'].count(laws.LAW_TEXT['ccpa']) == 1


def test_no_supported_law_falls_back_to_the_brokers_own_policy(gateway, avery):
    set_up_person(gateway, avery, dict(PROFILE, country='Nowhere', place='other'))
    ref = write_one(gateway, avery, 'Example Broker 4')
    detail = gateway.request(avery, ref)
    assert detail['law'] == 'policy' and 'Under your privacy policy' in detail['body']


# Requirement: Never twice for the same request

def test_two_batches_in_a_row_share_no_broker(gateway, avery):
    set_up_person(gateway, avery)
    first = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 10})['letters']
    second = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 10})['letters']
    assert len(first) == len(second) == 10
    assert not {letter['broker'] for letter in first} & {letter['broker'] for letter in second}
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ','.join(letter['ref'] for letter in first)})
    rest = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 100})['letters']
    assert len(rest) == 10
    assert not {letter['broker'] for letter in rest} & {letter['broker'] for letter in first + second}
    assert gateway.call_tool(avery, 'fdb_write_letters', {'limit': 100})['written'] == 0


def test_asked_again_only_after_a_deletion_and_the_interval(gateway, people, avery, monkeypatch):
    people.update_preferences(avery, monitoring=True, reinterval_days=90)
    set_up_person(gateway, avery)
    ref = write_one(gateway, avery, 'Example Broker 4')
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    gateway.call_tool(avery, 'fdb_write_letters', {'limit': 100})  # every other broker asked
    gateway.call_tool(avery, 'fdb_read_reply', {'ref': ref, 'text': 'Your personal information has been deleted from our systems.'})
    assert gateway.call_tool(avery, 'fdb_write_letters', {'limit': 100})['written'] == 0, 'not again before the interval'
    later = clock.now() + 91 * clock.DAY
    monkeypatch.setattr(clock, 'now', lambda: later)
    again = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 100})['letters']
    assert [letter['broker'] for letter in again] == ['Example Broker 4']
    assert gateway.call_tool(avery, 'fdb_write_letters', {'limit': 100})['written'] == 0


# Requirement: Legal deadline

def stamp(year, month, day):
    return calendar.timegm((year, month, day, 12, 0, 0))


def test_ccpa_letter_marked_sent_on_1_march_is_due_15_april(gateway, avery, monkeypatch):
    set_up_person(gateway, avery)
    ref = write_one(gateway, avery, 'Example Broker 4')
    monkeypatch.setattr(clock, 'now', lambda: stamp(2027, 3, 1))
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    request = gateway.state(avery)['requests'][ref]
    assert request['state'] == 'sent'
    assert clock.day(request['sent_at']) == '2027-03-01'
    assert clock.day(request['due_at']) == '2027-04-15'
    assert laws.DEADLINE_DAYS['ccpa'] == 45


def test_gdpr_letter_is_due_after_30_days(gateway, avery, monkeypatch):
    set_up_person(gateway, avery, dict(PROFILE, place='eu', country='France'))
    ref = write_one(gateway, avery, 'Example Broker 4')
    monkeypatch.setattr(clock, 'now', lambda: stamp(2027, 3, 1))
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    assert clock.day(gateway.state(avery)['requests'][ref]['due_at']) == '2027-03-31'


# Requirement: Two ways to send

def mail_server(monkeypatch, refuse):
    seen = {'messages': []}

    class Server:
        def __init__(self, host, port, local_hostname=None, timeout=None, context=None):
            seen['host'] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *problem):
            return False

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            seen['login'] = (user, password)

        def send_message(self, message):
            if message['To'] in refuse:  # what a server says at RCPT TO for an address that does not exist
                raise smtplib.SMTPRecipientsRefused({message['To']: (550, b'5.1.1 user unknown')})
            seen['messages'].append(message)

    monkeypatch.setattr(smtplib, 'SMTP', Server)
    monkeypatch.setattr(smtplib, 'SMTP_SSL', Server)
    monkeypatch.setattr(time, 'sleep', lambda seconds: None)
    return seen


def test_bounce_while_sending_goes_to_the_form_or_a_dead_address_and_the_rest_still_go(gateway, vault, avery, monkeypatch):
    set_up_person(gateway, avery, dict(PROFILE, email='avery@gmail.com'))
    gateway.call_tool(avery, 'fdb_add_broker', {'name': 'Zeta Nowhere', 'email': 'privacy@zeta-nowhere.example.com'})  # no website, so no form
    with_form, fine, no_form = (write_one(gateway, avery, match) for match in ('Example Broker 4', 'Example Broker 5', 'Zeta Nowhere'))
    vault.set_smtp_password(avery, 'app-password-for-test')
    seen = mail_server(monkeypatch, refuse={'privacy@broker4.example.com', 'privacy@zeta-nowhere.example.com'})
    result = gateway.call_tool(avery, 'fdb_send', {})
    assert [message['To'] for message in seen['messages']] == ['privacy@broker5.example.com']
    requests = gateway.state(avery)['requests']
    assert requests[fine]['state'] == 'sent' and requests[fine]['due_at']
    assert requests[with_form]['state'] == 'form' and requests[with_form]['via'] == 'form' and not requests[with_form]['sent_at']
    assert requests[no_form]['state'] == 'bounced'
    assert fine in result['sent'] and any(no_form in line and 'bounced' in line for line in result['sent'])
    assert gateway.outbox(avery) == []
    words = {row['ref']: row['state_words'] for row in gateway.requests(avery)}
    assert words[no_form] == tracker.STATE_WORDS['bounced'] == 'their address is dead'
    assert words[with_form] == tracker.STATE_WORDS['form']
    assert gateway.status(avery)['forms_waiting'] == 1


def test_letter_sent_from_the_persons_own_mail_app_is_marked_sent(gateway, avery):
    set_up_person(gateway, avery)
    ref = write_one(gateway, avery, 'Example Broker 4')
    item = next(item for item in gateway.outbox(avery) if item['ref'] == ref)
    assert item['mailto'].startswith('mailto:privacy%40broker4.example.com') and item['to'] == 'privacy@broker4.example.com'
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    assert gateway.state(avery)['requests'][ref]['state'] == 'sent'
    assert gateway.outbox(avery) == []

