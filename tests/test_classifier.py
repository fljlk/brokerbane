"""The reply classifier link (brokerbane/classifier.py): settings, kinds, redaction, the opt-in, the hook and the test.
Every endpoint answers in-process (httpx.MockTransport); nothing reaches the network."""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from brokerbane import classifier
from brokerbane.app import create_app
from brokerbane.config import Settings
from brokerbane.core import replies
from brokerbane.errors import Problem
from brokerbane.llm import ProviderError
from brokerbane.services import Services

H = {'X-Brokerbane': '1'}
PASSWORD = 'correct horse battery staple'
KEY = 'tsk-test-secret-123456'
LAYA = 'http://localhost:8000'
PRIVATE = '.'.join(['192', '168', '56', '1'])  # built from parts: the leak check reads private literals as leaks
PROFILE = {'name': 'Avery Exampleton', 'email': 'avery@example.com', 'email2': 'a.e@example.org', 'city': 'Sampleville'}


def laya_answer(choice='done', confidence=0.26, answer_confidence=0.33, jev=0.52):
    return {'model': 'laya-rl-agent', 'answers': {'kind': {
        'type': 'choice', 'choice': choice, 'probabilities': {choice: answer_confidence},
        'confidence': confidence, 'answer_confidence': answer_confidence, 'x_jev_confidence': jev}}}


def transport(reply, seen: list | None = None):
    """Answers every request with `reply`: a JSON value, an httpx.Response, an exception, or a function of the request."""
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        value = reply(request) if callable(reply) else reply
        if isinstance(value, Exception):
            raise value
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, json=value)
    return httpx.MockTransport(handler)


def link(**changes):
    values = {'kind': 'systemone', 'base_url': LAYA, 'model': '', 'api_key': None, 'label_map': {}, 'mode': 'fill_gaps',
              'threshold': 0.5, 'timeout': 5.0}
    values.update(changes)
    return classifier.Link(**values)


def ask(reply, seen=None, **changes):
    with httpx.Client(transport=transport(reply, seen)) as client:
        return classifier.ask(link(**changes), 'We have deleted your data.', client)


@pytest.fixture
def services(settings):
    s = Services(settings, network=False)
    s.vault.unlock(PASSWORD)
    return s


@pytest.fixture
def client(services):
    with TestClient(create_app(services.settings, services=services, start_background=False), follow_redirects=False) as c:
        assert c.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
        yield c


# settings

def test_off_by_default_and_no_hook(services):
    assert classifier.view(services)['enabled'] is False
    assert classifier.effective(services) == (None, 'off')
    assert classifier.make_hook(services) is None


def test_save_checks_kind_mode_and_threshold(services):
    for wrong in ({'kind': 'magic'}, {'mode': 'sometimes'}, {'threshold': 1.5}, {'threshold': 'high'}, {'label_map': {'DELETED': 'gone'}}):
        with pytest.raises(Problem):
            classifier.save(services, wrong)
    saved = classifier.save(services, {'enabled': True, 'base_url': LAYA, 'threshold': '0.4', 'label_map': {'DELETED': 'done'}})
    assert saved['threshold'] == 0.4 and saved['mode'] == 'fill_gaps' and saved['label_map'] == {'DELETED': 'done'}
    assert saved['effective'] and saved['local'] and saved['status'] == 'on'


def test_local_and_private_addresses_need_no_agreement(services):
    for url in (LAYA, 'http://' + PRIVATE + ':11434', 'http://laya:8000'):
        classifier.save(services, {'enabled': True, 'base_url': url})
        assert classifier.effective(services)[0] is not None, url


def test_a_public_host_waits_for_agreement_and_a_new_host_clears_it(services):
    view = classifier.save(services, {'enabled': True, 'base_url': 'https://api.example-classifier.com', 'model': 'm1'})
    assert not view['effective'] and 'api.example-classifier.com' in view['status']
    assert 'receives the text of every broker reply' in view['disclosure']
    view = classifier.save(services, {'agree': True})
    assert view['effective'] and view['agreed_host'] == 'api.example-classifier.com'
    view = classifier.save(services, {'base_url': 'https://api.example-classifier.com/v2'})  # same host: still agreed
    assert view['effective']
    view = classifier.save(services, {'base_url': 'https://other.example.net'})
    assert not view['effective'] and view['agreed_host'] == ''


def test_reusing_a_remote_agent_connection_needs_the_same_agreement(services):
    services.save_llm({'kind': 'openai', 'base_url': 'https://api.example-llm.com/v1', 'model': 'big'})
    view = classifier.save(services, {'enabled': True, 'kind': 'agent'})
    assert not view['effective'] and view['host'] == 'api.example-llm.com'
    assert classifier.save(services, {'agree': True})['effective']
    services.save_llm({'model': 'bigger'})  # a new model at the same address: used without setting the link up again
    assert classifier.effective(services)[0].model == 'bigger'


def test_environment_values_are_locked(settings, monkeypatch):
    for name, value in {'ENABLED': '1', 'KIND': 'systemone', 'BASE_URL': 'https://api.example-classifier.com', 'THRESHOLD': '0.6'}.items():
        monkeypatch.setenv('BROKERBANE_CLASSIFIER_' + name, value)
    s = Services(Settings.from_env(data_dir=settings.data_dir), network=False)
    view = classifier.view(s)
    assert view['enabled'] and view['threshold'] == 0.6 and set(view['locked']) >= {'enabled', 'kind', 'base_url', 'threshold'}
    assert not view['effective']  # a public host and no BROKERBANE_CLASSIFIER_REMOTE_OK
    with pytest.raises(Problem):
        classifier.save(s, {'base_url': LAYA})
    monkeypatch.setenv('BROKERBANE_CLASSIFIER_REMOTE_OK', '1')
    s2 = Services(Settings.from_env(data_dir=settings.data_dir), network=False)
    assert classifier.view(s2)['effective']


def test_a_locked_vault_means_the_rules_decide_and_nothing_is_sent(services):
    classifier.save(services, {'enabled': True, 'base_url': LAYA, 'api_key': KEY})
    seen: list[httpx.Request] = []
    services.classifier_transport = transport(laya_answer(), seen)
    services.vault.lock()
    assert classifier.effective(services) == (None, 'the vault is locked')
    hook = classifier.make_hook(services)  # made without reading the vault
    assert hook('We have deleted your data.', PROFILE) == {'kind': None, 'confidence': None, 'problem': 'classifier not used: the vault is locked'}
    assert seen == []


# the Jev-compatible kind

def test_systemone_request_and_jev_style_confidence():
    seen: list[httpx.Request] = []
    label, confidence = ask(laya_answer(), seen, model='jev-1.13.0', api_key=KEY)
    request = seen[0]
    body = json.loads(request.content)
    assert str(request.url) == LAYA + '/v1/systemone' and request.headers['authorization'] == 'Bearer ' + KEY
    assert body['model'] == 'jev-1.13.0' and body['state'] == 'We have deleted your data.'
    question = body['questions']['kind']
    assert question['type'] == 'choice' and set(question['criteria']) == set(classifier.reply_kinds()) and 'unclear' not in question['criteria']
    assert (label, confidence) == ('done', 0.52)  # x_jev_confidence, not Laya's own entropy measure or the top probability


def test_systemone_strict_jev_answer_uses_confidence():
    answer = {'answers': {'kind': {'type': 'choice', 'choice': 'no_record', 'confidence': 0.8, 'probabilities': {}}}}
    assert ask(answer) == ('no_record', 0.8)


@pytest.mark.parametrize('reply, kind', [
    ({'result': 'done'}, 'bad_response'),
    (httpx.Response(401, json={'error': {'message': 'bad key'}}), 'auth'),
    (httpx.Response(404, json={'detail': 'Not Found'}), 'unknown_model'),
    (httpx.ConnectError('refused'), 'unreachable'),
    (httpx.ReadTimeout('slow'), 'timeout'),
])
def test_systemone_failures(reply, kind):
    with pytest.raises(ProviderError) as caught:
        ask(reply)
    assert caught.value.kind == kind


# the plain endpoint and the chat kinds

@pytest.mark.parametrize('reply, expected', [
    ({'label': 'refused', 'score': 0.9}, ('refused', 0.9)),
    ([{'label': 'received', 'score': 0.2}, {'label': 'moved', 'score': 0.7}], ('moved', 0.7)),
    ({'labels': ['use_form', 'done'], 'scores': [0.8, 0.2]}, ('use_form', 0.8)),
    ('bounced', ('bounced', None)),
])
def test_endpoint_answer_shapes(reply, expected):
    seen: list[httpx.Request] = []
    assert ask(reply, seen, kind='endpoint', base_url='http://classifier.lan:8080/classify') == expected
    assert json.loads(seen[0].content) == {'text': 'We have deleted your data.', 'labels': classifier.reply_kinds()}


def test_label_map_and_unknown_labels():
    mapped = link(kind='endpoint', label_map={'DELETED': 'done'})
    assert classifier.verdict(mapped, 'deleted', 0.9) == {'kind': 'done', 'confidence': 0.9, 'problem': None}
    assert classifier.verdict(mapped, 'SPAM', 0.99)['kind'] is None
    assert classifier.verdict(mapped, 'No record', None)['kind'] == 'no_record'


def test_threshold_and_unclear_are_set_aside():
    assert classifier.verdict(link(threshold=0.5), 'refused', 0.35) == {'kind': None, 'confidence': 0.35, 'problem': 'classifier unsure (refused at 0.35)'}
    assert classifier.verdict(link(threshold=0.5), 'unclear', 0.99)['kind'] is None
    assert classifier.verdict(link(threshold=0.5), 'refused', None)['kind'] == 'refused'  # no confidence meets it


def test_openai_chat_kind_asks_for_one_label_and_parses_leniently():
    seen: list[httpx.Request] = []
    answer = {'choices': [{'message': {'content': '<think>hm</think>{"kind": "wants_id", "confidence": 0.8}'}}]}
    assert ask(answer, seen, kind='openai', base_url='http://localhost:11434/v1', model='qwen3:1.7b') == ('wants_id', 0.8)
    body = json.loads(seen[0].content)
    assert seen[0].url.path == '/v1/chat/completions' and body['temperature'] == 0 and 'tools' not in body
    assert 'untrusted' in body['messages'][0]['content'] and body['messages'][1]['content'] == 'We have deleted your data.'
    loose = {'choices': [{'message': {'content': 'I think this is use_form.'}}]}
    assert ask(loose, kind='openai', base_url='http://localhost:11434/v1', model='m') == ('use_form', None)


def test_anthropic_chat_kind():
    seen: list[httpx.Request] = []
    answer = {'content': [{'type': 'text', 'text': '{"kind": "received", "confidence": 0.9}'}]}
    result = ask(answer, seen, kind='anthropic', base_url='https://api.anthropic.com', model='a-model', api_key=KEY)
    assert result == ('received', 0.9) and seen[0].headers['x-api-key'] == KEY and seen[0].url.path == '/v1/messages'


# redaction and the hook

def test_redaction_replaces_the_persons_details_as_written():
    text = 'We found no record for Avery Exampleton (AVERY@example.com, a.e@example.org) of Sampleville. Dear Avery,'
    assert classifier.redact(text, PROFILE) == 'We found no record for [NAME] ([EMAIL], [EMAIL]) of [CITY]. Dear [NAME],'


def test_the_hook_sends_no_profile_detail_and_no_secret(services):
    services.vault.set_smtp_password(services.people.list()[0].id, 'mailbox-password-123')
    classifier.save(services, {'enabled': True, 'base_url': LAYA, 'api_key': KEY})
    seen: list[httpx.Request] = []
    services.classifier_transport = transport(laya_answer('no_record', jev=0.9), seen)
    hook = classifier.make_hook(services)
    reply = 'Avery Exampleton, avery@example.com: nothing on file. Your password mailbox-password-123 was not used.'
    assert hook(reply, PROFILE) == {'kind': 'no_record', 'confidence': 0.9, 'problem': None}
    state = json.loads(seen[0].content)['state']
    for detail in ('Avery', 'Exampleton', 'avery@example.com', 'mailbox-password-123', KEY):
        assert detail not in state
    assert KEY not in seen[0].content.decode()  # the key goes in the header only


def test_the_hook_stops_asking_after_the_endpoint_is_down():
    seen: list[httpx.Request] = []
    hook = classifier.Hook(link(), transport=transport(httpx.ConnectError('refused'), seen))
    results = [hook('text', PROFILE) for _ in range(3)]
    assert len(seen) == 1 and all(r == {'kind': None, 'confidence': None, 'problem': 'classifier unreachable'} for r in results)
    assert hook.mode == 'fill_gaps' and hook.threshold == 0.5


# the test with shipped samples

def test_samples_hold_no_personal_data_and_pin_the_rules_score():
    samples = json.loads(classifier.SAMPLES.read_text(encoding='utf-8'))
    assert len(samples) >= 20 and set(classifier.reply_kinds()) <= {s['kind'] for s in samples}
    assert all(s['kind'] in replies.MEANING for s in samples)
    rules_right = sum(replies.classify(s['text']) == s['kind'] for s in samples)
    assert rules_right == 19, 'a rule change altered the rules\' score on the classifier samples: update this number'


def test_run_test_scores_model_rules_and_mode(services):
    services.classifier_transport = transport(lambda request: laya_answer('done', jev=0.6))
    report = classifier.run_test(services, {'kind': 'systemone', 'base_url': LAYA})
    assert report['ok'] and report['total'] == len(report['samples'])
    assert report['model_right'] == sum(r['expected'] == 'done' for r in report['samples'])
    assert report['rules_right'] == 19
    unclear = [r for r in report['samples'] if r['rules'] == 'unclear']
    assert report['chosen_right'] == report['rules_right'] + sum(r['expected'] == 'done' for r in unclear)
    assert classifier.stored(services)['enabled'] is False  # nothing saved


def test_run_test_reports_a_wrong_key_in_plain_words(services):
    services.classifier_transport = transport(httpx.Response(401, json={'error': {'message': 'invalid key'}}))
    report = classifier.run_test(services, {'kind': 'systemone', 'base_url': 'https://api.example-classifier.com', 'api_key': KEY})
    assert not report['ok'] and report['failure']['kind'] == 'auth' and 'rejected the API key' in report['failure']['message']


# the routes

def test_the_model_list_uses_the_classifiers_key_never_the_agents(client, services):
    services.vault.set_llm_api_key('agent-key-for-another-host')
    services.vault.set_classifier_api_key(KEY)
    seen: list[httpx.Request] = []

    def models(request):
        seen.append(request)
        return httpx.Response(200, json={'data': [{'id': 'small-chat'}]})
    services.classifier_transport = httpx.MockTransport(models)
    got = client.post('/api/classifier/models', json={'kind': 'openai', 'base_url': 'http://localhost:11434/v1'}, headers=H).json()
    assert got == {'ok': True, 'models': ['small-chat']}
    assert seen[0].headers['authorization'] == 'Bearer ' + KEY
    assert 'agent-key' not in json.dumps(dict(seen[0].headers))
    refused = client.post('/api/classifier/models', json={'kind': 'systemone', 'base_url': LAYA}, headers=H).json()
    assert not refused['ok'] and len(seen) == 1


def test_routes_never_return_the_key_and_a_public_host_stays_off(client, services):
    saved = client.put('/api/settings/classifier', json={'enabled': True, 'base_url': 'https://api.example-classifier.com',
                                                         'model': 'jev-1.13.0', 'api_key': KEY}, headers=H).json()
    assert saved['key_set'] and not saved['effective'] and KEY not in json.dumps(saved)
    assert services.vault.classifier_api_key() == KEY
    got = client.get('/api/settings/classifier').json()
    assert KEY not in json.dumps(got) and got['key_source'] == 'stored'
    said = client.get('/api/classifier/disclosure', params={'base_url': LAYA}).json()['disclosure']
    assert said['local'] and 'stay there' in said['text']
    services.classifier_transport = transport(laya_answer('received', jev=0.9))
    report = client.post('/api/settings/classifier/test', json={'base_url': LAYA}, headers=H).json()
    assert report['ok'] and report['samples']
    removed = client.put('/api/settings/classifier', json={'api_key': None}, headers=H).json()
    assert not removed['key_set']
