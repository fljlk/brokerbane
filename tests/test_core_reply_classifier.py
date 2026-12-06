"""The reply classifier as the core sees it (reply-handling and reply-classifier specs): the hook in the context, the
order taught phrase, rules, model, and what each reply records. Run through the engine gateway; no network."""
from __future__ import annotations

import httpx
import pytest
from helpers import make_gateway, set_up_person

from brokerbane import classifier
from brokerbane.core import context, replies, storage
from brokerbane.services import Services

NEW_WORDING = 'Your profile has been scrubbed from all our listings and will no longer appear in search results.'
ASKS_ID = 'Before we can process your request we require a copy of a government-issued photo ID.'
ACK = 'We confirm receipt of your message; a member of our compliance team will review it shortly.'


class FakeHook:
    """Answers with a fixed verdict and keeps every text it was given."""

    def __init__(self, kind=None, mode='fill_gaps', problem=None, confidence=0.9):
        self.kind, self.mode, self.problem, self.confidence, self.texts = kind, mode, problem, confidence, []

    def __call__(self, text, profile):
        self.texts.append(text)
        return {'kind': self.kind, 'confidence': self.confidence, 'problem': self.problem}


def use(hook):
    return context.use(context.Context(home=storage.Path('.'), classifier=hook))


@pytest.fixture
def gateway(db, people, vault):
    people.ensure_one('Avery')
    g = make_gateway(db, people, vault)
    set_up_person(g, people.first().id)
    return g


@pytest.fixture
def avery(people):
    return people.first().id


def sent_letter(gateway, person_id, match='Example Broker 4'):
    ref = gateway.call_tool(person_id, 'fdb_write_letters', {'match': match, 'limit': 1})['letters'][0]['ref']
    gateway.call_tool(person_id, 'fdb_mark_sent', {'refs': ref})
    return ref


def reply(gateway, person_id, ref, text):
    return gateway.call_tool(person_id, 'fdb_read_reply', {'ref': ref, 'text': text})


def history(gateway, person_id, ref):
    return [line for line in gateway.state(person_id)['requests'][ref]['log'] if 'Reply:' in str(line)]


# 1.1 the hook in the context

def test_no_classifier_outside_a_context():
    assert context.classifier() is None
    assert replies.read_kind(NEW_WORDING) == ('unclear', 'rules', 'unclear', None)


# 1.2 the order

def test_fill_gaps_never_asks_the_model_when_the_rules_can_read_it():
    hook = FakeHook('refused')
    with use(hook):
        assert replies.read_kind(ASKS_ID) == ('wants_id', 'rules', 'wants_id', None)
    assert hook.texts == []


def test_fill_gaps_asks_the_model_for_what_the_rules_cannot_read():
    hook = FakeHook('done')
    with use(hook):
        assert replies.read_kind(NEW_WORDING) == ('done', 'model', 'unclear', None)
    assert hook.texts == [NEW_WORDING]


def test_model_first_reads_every_reply():
    with use(FakeHook('no_record', mode='model_first')):
        assert replies.read_kind(ACK) == ('no_record', 'model', 'received', None)


def test_a_taught_phrase_beats_the_model():
    hook = FakeHook('refused', mode='model_first')
    with use(hook):
        assert replies.read_kind('Your file has been purged.', [['done', 'your file has been purged']]) == ('done', 'taught', None, None)
    assert hook.texts == []


@pytest.mark.parametrize('answer', [
    {'kind': None, 'problem': 'classifier unreachable'},
    {'kind': 'unclear', 'problem': None},
    {'kind': 'not_a_kind', 'problem': None},
])
def test_no_usable_answer_leaves_the_rules_answer(answer):
    hook = FakeHook(answer['kind'], mode='model_first', problem=answer['problem'])
    with use(hook):
        assert replies.read_kind(ACK) == ('received', 'rules', 'received', answer['problem'])


# 1.3 and 1.4 through read_reply

def test_model_fills_a_gap_and_the_history_says_so(gateway, avery):
    gateway.classifier = lambda: FakeHook('done')
    ref = sent_letter(gateway, avery)
    result = reply(gateway, avery, ref, NEW_WORDING)
    assert (result['kind'], result['read_by'], result['rules_kind']) == ('done', 'model', 'unclear')
    assert gateway.state(avery)['requests'][ref]['state'] == 'done'
    assert any('Reply: done (model).' in str(line) for line in history(gateway, avery, ref))


def test_model_first_disagreement_is_recorded(gateway, avery):
    gateway.classifier = lambda: FakeHook('done', mode='model_first')
    ref = sent_letter(gateway, avery)
    result = reply(gateway, avery, ref, ACK)
    assert result['kind'] == 'done' and result['rules_kind'] == 'received'
    assert any('Reply: done (model; rules said received).' in str(line) for line in history(gateway, avery, ref))


def test_an_unreachable_classifier_is_recorded(gateway, avery):
    gateway.classifier = lambda: FakeHook(None, problem='classifier unreachable')
    ref = sent_letter(gateway, avery)
    result = reply(gateway, avery, ref, NEW_WORDING)
    assert result['kind'] == 'unclear' and result['classifier_problem'] == 'classifier unreachable'
    assert any('Reply: unclear (rules; classifier unreachable).' in str(line) for line in history(gateway, avery, ref))


def test_without_a_classifier_the_history_is_unchanged(gateway, avery):
    ref = sent_letter(gateway, avery)
    result = reply(gateway, avery, ref, ASKS_ID)
    assert result['read_by'] == 'rules' and result['classifier_problem'] is None
    assert any(str(line).endswith('Reply: wants_id.') for line in history(gateway, avery, ref))


def test_our_quoted_letter_is_taken_out_before_the_model_reads(gateway, avery):
    hook = FakeHook('done')
    gateway.classifier = lambda: hook
    ref = sent_letter(gateway, avery)
    body = gateway.state(avery)['requests'][ref]['body']
    quoted = '\n'.join('> ' + line for line in body.splitlines())
    reply(gateway, avery, ref, NEW_WORDING + '\n\nOn Monday you wrote:\n' + quoted)
    sentences = [s for s in body.replace('\n', ' ').split('. ') if len(s.split()) >= 6]
    assert hook.texts and sentences
    assert not any(' '.join(s.lower().split()) in hook.texts[0] for s in sentences)


# 2.8 the engine builds the real hook; a dead endpoint costs one request per operation

def test_a_refused_connection_costs_one_attempt_and_the_rules_read_every_reply(settings):
    s = Services(settings, network=False)
    s.vault.unlock('a long test passphrase')
    person = s.people.first().id
    set_up_person(s.gateway, person)
    classifier.save(s, {'enabled': True, 'base_url': 'http://localhost:8000'})
    attempts: list[httpx.Request] = []

    def refuse(request):
        attempts.append(request)
        raise httpx.ConnectError('refused')
    s.classifier_transport = httpx.MockTransport(refuse)
    refs = [sent_letter(s.gateway, person, match) for match in ('Example Broker 1', 'Example Broker 2', 'Example Broker 4')]

    def read_three():
        with storage.one_at_a_time():
            state = storage.load()
            out = [replies.read_reply(state, ref, NEW_WORDING) for ref in refs]
            storage.save(state)
            return out
    results = s.gateway.run(person, read_three)
    assert len(attempts) == 1
    assert [r['kind'] for r in results] == ['unclear'] * 3
    assert all(r['classifier_problem'] == 'classifier unreachable' for r in results)


def test_the_engine_gives_no_hook_when_the_link_is_off(settings):
    s = Services(settings, network=False)
    assert s.gateway.context_for(s.people.first().id).classifier is None


# 4.1 a whole inbox check, with the classifier up and then down

@pytest.mark.parametrize('up', [True, False])
def test_an_inbox_check_with_the_classifier_up_or_down(settings, monkeypatch, up):
    from fakes import FakeImap, raw_mail
    from helpers import PROFILE

    from brokerbane.core import inbound

    s = Services(settings, network=False)
    s.vault.unlock('a long test passphrase')
    pid = s.people.first().id
    set_up_person(s.gateway, pid, dict(PROFILE, email='avery@gmail.com'))
    s.vault.set_smtp_password(pid, 'app-password-for-test')
    ref = sent_letter(s.gateway, pid)
    subject = 'Re: ' + s.gateway.state(pid)['requests'][ref]['subject']
    server = FakeImap({'INBOX': {b'1': raw_mail('Privacy Team <privacy@broker4.example.com>', subject, NEW_WORDING, '<one@broker4.example.com>')}})
    monkeypatch.setattr(inbound.inbox, '__defaults__', (None, server.connect()))
    s.inbox.save(pid, {'folders': ['INBOX']})
    classifier.save(s, {'enabled': True, 'base_url': 'http://localhost:8000'})
    answer = {'answers': {'kind': {'type': 'choice', 'choice': 'done', 'confidence': 0.3, 'x_jev_confidence': 0.9}}}

    def endpoint(request):
        if not up:
            raise httpx.ConnectError('refused')
        return httpx.Response(200, json=answer)
    s.classifier_transport = httpx.MockTransport(endpoint)

    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})
    s.inbox.record(pid, found)
    last = s.db.get_setting('inboxlast:' + pid)
    request = s.gateway.state(pid)['requests'][ref]
    assert found['new_replies'] == 1
    if up:
        assert request['state'] == 'done' and any('Reply: done (model).' in str(line) for line in request['log'])
        assert last['by_model'] == 1 and last['classifier_problems'] == []
    else:
        assert request['state'] == 'sent' and any('Reply: unclear (rules; classifier unreachable).' in str(line) for line in request['log'])
        assert last['by_model'] == 0 and last['classifier_problems'] == ['classifier unreachable']
    s.db.close()
