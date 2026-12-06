"""Acceptance tests for the reply-handling spec, run through the engine gateway. No network: no link is opened, the mailbox is a stand-in."""
import imaplib
import re
from email.message import EmailMessage

import pytest
from helpers import PROFILE, make_gateway, set_up_person

from brokerbane.core import clock, inbound, laws, replies, storage
from brokerbane.errors import Problem


@pytest.fixture
def gateway(db, people, vault):
    people.ensure_one('Avery')
    return make_gateway(db, people, vault)


@pytest.fixture
def avery(people):
    return people.first().id


@pytest.fixture(autouse=True)
def no_web(monkeypatch):
    """Links in a reply are never followed: any attempt to open a page fails the test."""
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


def reply(gateway, person_id, ref, text):
    return gateway.call_tool(person_id, 'fdb_read_reply', {'ref': ref, 'text': text})


def request_of(gateway, person_id, ref):
    return gateway.state(person_id)['requests'][ref]


# One reply per meaning, written to Example Broker 4 (privacy@broker4.example.com), and the state it leaves the request in.
SAMPLES = {
    'done': ('Your personal information has been deleted from our systems.', 'done'),
    'no_record': ('We searched our systems and found no records matching your information.', 'no_record'),
    'click_link': ('Please click the link below to verify your email address.', 'sent'),
    'wants_id': ("To go further, please send a copy of your passport or driver's license.", 'answered'),
    'use_form': ('We only accept requests through our online form at https://broker4.example.com/privacy.', 'form'),
    'wants_details': ('Please provide your date of birth and home address so that we can locate you.', 'answered'),
    'refused': ('We are unable to process your request because you are not a resident of a state covered by the law.', 'answered'),
    'received': ('We have received your request and will respond within 45 days.', 'acknowledged'),
    'bounced': ('Delivery has failed to these recipients: privacy@broker4.example.com. User unknown.', 'form'),
    'moved': ('This mailbox is no longer monitored. Please send your request to privacy-team@broker4.example.com instead.', 'draft'),
    'out_of_region': ('We only maintain information about U.S. residents, so we hold no data about you.', 'not_applicable'),
    'unclear': ('See attached.', 'sent'),
}


# Requirement: Replies are classified

def test_every_meaning_has_a_sample():
    assert set(SAMPLES) == set(replies.MEANING)


@pytest.mark.parametrize('kind', sorted(SAMPLES))
def test_reply_is_classified(gateway, avery, kind):
    # "US residents only" means something only to a person living outside the US
    set_up_person(gateway, avery, dict(PROFILE, city='Lyon', region='', country='France', place='eu') if kind == 'out_of_region' else None)
    ref = sent_letter(gateway, avery)
    text, state = SAMPLES[kind]
    result = reply(gateway, avery, ref, 'Re: your request [' + ref + ']\n\n' + text)
    assert result['kind'] == kind
    assert result['meaning'].startswith(replies.MEANING[kind])
    assert request_of(gateway, avery, ref)['state'] == state


def test_our_own_letter_quoted_in_a_reply_is_ignored(gateway, avery):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    body = request_of(gateway, avery, ref)['body']
    quoted = '\n'.join('> ' + line for line in body.splitlines())
    result = reply(gateway, avery, ref, 'We have received your request and will respond within 45 days.\n\n' + quoted)
    assert result['kind'] == 'received', 'our letter names "declined" and "no matching record"; those words are not theirs'


def test_automatic_acknowledgement_keeps_the_deadline_running(gateway, avery):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    due = request_of(gateway, avery, ref)['due_at']
    result = reply(gateway, avery, ref, 'We have received your request and will respond within 45 days.')
    assert result['kind'] == 'received' and result['answer'] is None
    request = request_of(gateway, avery, ref)
    assert request['state'] == 'acknowledged' and request['due_at'] == due


def test_a_reply_to_a_letter_not_sent_is_refused(gateway, avery):
    set_up_person(gateway, avery)
    ref = gateway.call_tool(avery, 'fdb_write_letters', {'match': 'Example Broker 4', 'limit': 1})['letters'][0]['ref']
    with pytest.raises(Problem) as caught:
        reply(gateway, avery, ref, SAMPLES['done'][0])
    assert 'not been sent' in caught.value.message


# Requirement: Answers are written for excuses

@pytest.mark.parametrize('kind', ['wants_id', 'wants_details', 'refused'])
def test_an_answer_is_queued_for_an_excuse(gateway, avery, kind):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    result = reply(gateway, avery, ref, SAMPLES[kind][0])
    assert result['answer']['kind'] == kind and result['answer']['to'] == 'privacy@broker4.example.com'
    waiting = [item for item in gateway.outbox(avery) if item['ref'] == ref]
    assert [item['label'] for item in waiting] == ['answer-' + kind]
    assert request_of(gateway, avery, ref)['state'] == 'answered'
    assert gateway.status(avery)['by_state'] == {'answer written, not sent': 1}


def test_demand_for_more_details_is_declined(gateway, avery):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    result = reply(gateway, avery, ref, 'Please provide your date of birth and home address so that we can locate you.')
    body = result['answer']['body']
    assert 'The details in my original request are the ones I am providing.' in body
    assert 'Elm' not in body and 'birth' not in body.lower()


def test_a_second_refusal_produces_a_final_notice_with_seven_days(gateway, avery, monkeypatch):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    reply(gateway, avery, ref, SAMPLES['refused'][0])
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})  # the answer went out
    now = clock.now()
    monkeypatch.setattr(clock, 'now', lambda: now)
    result = reply(gateway, avery, ref, 'Your request is denied.')
    assert result['kind'] == 'refused' and result['answer']['kind'] == 'final_notice'
    assert laws.REGULATOR['ccpa'][0] in result['answer']['body']
    assert clock.day(now + 7 * clock.DAY) in result['answer']['body']
    request = request_of(gateway, avery, ref)
    assert request['state'] == 'refused' and request['notice_due'] == now + 7 * clock.DAY
    assert [item['label'] for item in gateway.outbox(avery) if item['ref'] == ref] == ['final-notice']
    # Once the notice went out, a third refusal writes no second notice.
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    third = reply(gateway, avery, ref, 'Your request is denied.')
    assert third['answer'] is None and 'final notice' in third['meaning']


def test_a_second_refusal_before_the_answer_went_out_rewrites_the_answer(gateway, avery):
    """Core behaviour: an answer counts once it is sent; an unsent one is replaced, not escalated."""
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    reply(gateway, avery, ref, SAMPLES['refused'][0])
    second = reply(gateway, avery, ref, 'Your request is denied.')
    assert second['answer']['kind'] == 'refused'
    assert [item['label'] for item in gateway.outbox(avery) if item['ref'] == ref] == ['answer-refused']


# Requirement: Links are never followed

def test_verification_link_is_not_opened_and_the_person_is_told_how_to_check(gateway, avery):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    result = reply(gateway, avery, ref, 'Please click the link below to verify your email address: https://tracker.example.net/v?id=avery')
    assert result['kind'] == 'click_link' and result['answer'] is None
    assert 'never clicks links' in result['meaning'] and "broker's own website" in result['meaning']
    assert gateway.outbox(avery) == []


# Requirement: Moved addresses only on the broker's domain

def test_moved_address_on_the_brokers_domain_redirects_the_request(gateway, avery):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    result = reply(gateway, avery, ref, SAMPLES['moved'][0])
    assert 'privacy-team@broker4.example.com' in result['meaning']
    waiting = [item for item in gateway.outbox(avery) if item['ref'] == ref]
    assert [(item['label'], item['to']) for item in waiting] == [('request', 'privacy-team@broker4.example.com')]


def test_moved_address_on_another_domain_is_not_believed(gateway, avery):
    set_up_person(gateway, avery)
    ref = sent_letter(gateway, avery)
    result = reply(gateway, avery, ref, 'This address is no longer monitored. Please write to help@other.example instead.')
    assert result['kind'] == 'moved'
    assert 'check any other one on their website' in result['meaning']
    assert 'help@other.example' not in result['meaning']
    state = gateway.state(avery)
    assert state['requests'][ref]['state'] == 'sent'
    assert state['brokers'][state['requests'][ref]['broker']]['email'] == 'privacy@broker4.example.com'
    assert gateway.outbox(avery) == []


# Requirement: Teaching unclear replies

def test_a_taught_phrase_classifies_a_later_reply(gateway, avery):
    set_up_person(gateway, avery)
    first, later = sent_letter(gateway, avery, 'Example Broker 4'), sent_letter(gateway, avery, 'Example Broker 5')
    unclear = reply(gateway, avery, first, 'Your file has been purged.')
    assert unclear['kind'] == 'unclear' and 'teach' in unclear['meaning']
    taught = gateway.call_tool(avery, 'fdb_teach', {'kind': 'done', 'phrase': 'your file has been purged'})
    assert 'done: your file has been purged' in taught['share']
    result = reply(gateway, avery, later, 'Hello. We confirm your file has been purged as requested.')
    assert result['kind'] == 'done'
    assert request_of(gateway, avery, later)['state'] == 'done'


@pytest.mark.parametrize('phrase', ['purged', 'see https://broker.example/purged now', 'file 12345 purged', 'write to me@x.example',
                                    'one two three four five six seven eight nine ten eleven twelve thirteen'])
def test_a_phrase_with_a_link_number_or_wrong_length_is_refused(gateway, avery, phrase):
    set_up_person(gateway, avery)
    with pytest.raises(Problem):
        gateway.call_tool(avery, 'fdb_teach', {'kind': 'done', 'phrase': phrase})
    assert not gateway.state(avery).get('learned')


# Requirement: Inbox reading only looks

def imap_heads(box, numbers):
    """What a mail server answers to a fetch of INTERNALDATE and a few header lines (as tests/core/test_inbox.py builds it)."""
    items = [b'9 (FLAGS (\\Seen))']
    for number in numbers.split(b','):
        head = re.split(rb'\r?\n\r?\n', box[number], maxsplit=1)[0] + b'\r\n\r\n'
        stamp = imaplib.Time2Internaldate(clock.now()).encode()
        items += [(number + b' (INTERNALDATE ' + stamp + b' BODY[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)] {' + str(len(head)).encode() + b'}', head), b')']
    return 'OK', items


def mailbox(box, calls):
    class Mailbox:  # no store, copy, expunge or uid: calling anything that changes the mailbox fails
        def __init__(self, host, ssl_context=None):
            calls.append(('connect', host, ssl_context is not None))

        def __enter__(self):
            return self

        def __exit__(self, *problem):
            return False

        def login(self, user, password):
            calls.append(('login', user, password))

        def select(self, folder, readonly=False):
            calls.append(('select', folder, readonly))

        def search(self, charset, *criteria):
            calls.append(('search',) + criteria)
            return 'OK', [b' '.join(sorted(box))]

        def fetch(self, number, what):
            calls.append(('fetch', what))
            if what.startswith('(INTERNALDATE'):
                return imap_heads(box, number)
            return 'OK', [(b'x', box[number]), b')']
    return Mailbox


def raw_mail(sender, subject, body, ident):
    message = EmailMessage()
    message['From'], message['Subject'], message['Message-ID'] = sender, subject, ident
    message.set_content(body)
    return bytes(message)


def test_inbox_is_read_only_and_mail_from_another_domain_changes_nothing(gateway, vault, avery, monkeypatch):
    set_up_person(gateway, avery, dict(PROFILE, email='avery@gmail.com'))
    ours, theirs = sent_letter(gateway, avery, 'Example Broker 4'), sent_letter(gateway, avery, 'Example Broker 5')
    subjects = {ref: request_of(gateway, avery, ref)['subject'] for ref in (ours, theirs)}
    box = {b'1': raw_mail('Privacy Team <privacy@broker4.example.com>', 'Re: ' + subjects[ours], 'Your personal information has been deleted from our systems.', '<one@broker4.example.com>'),
           b'2': raw_mail('helper@elsewhere.example', 'Re: ' + subjects[theirs], 'Your personal information has been deleted from our systems.', '<two@elsewhere.example>')}
    calls = []
    monkeypatch.setattr(inbound.inbox, '__defaults__', (None, mailbox(box, calls)))  # the tool's own connect, swapped for the stand-in
    vault.set_smtp_password(avery, 'app-password-for-test')
    gateway.db.set_setting('inbox:' + avery, {'folders': ['INBOX']})  # the service reads only the chosen folders; the default is brokerbane

    found = gateway.call_tool(avery, 'fdb_check_inbox', {})
    kinds = {item['ref']: item['kind'] for item in found['replies']}
    assert kinds == {ours: 'done', theirs: 'stranger'}
    assert 'elsewhere.example' in next(item['meaning'] for item in found['replies'] if item['ref'] == theirs)
    assert request_of(gateway, avery, ours)['state'] == 'done'
    assert request_of(gateway, avery, theirs)['state'] == 'sent', 'a reply from outside the broker\'s domain changes nothing'
    assert ('select', 'INBOX', True) in calls
    assert ('connect', 'imap.gmail.com', True) in calls
    assert {call[1] for call in calls if call[0] == 'fetch'} == {'(INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)])', '(BODY.PEEK[])'}, 'messages stay unread'
    assert gateway.call_tool(avery, 'fdb_check_inbox', {})['new_replies'] == 0, 'nothing is read twice'


def test_inbox_needs_the_app_password(gateway, avery):
    set_up_person(gateway, avery, dict(PROFILE, email='avery@gmail.com'))
    sent_letter(gateway, avery)
    with pytest.raises(Problem) as caught:
        gateway.call_tool(avery, 'fdb_check_inbox', {})
    assert 'paste each reply' in caught.value.message
