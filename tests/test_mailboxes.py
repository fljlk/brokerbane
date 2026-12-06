"""The mailbox catalogue, finding unknown providers, XOAUTH2 and pinned certificates in the core, and the mailbox routes."""
import base64
import hashlib
import imaplib
import re
import smtplib
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from helpers import PROFILE, set_up_person
from test_oauth import Clock, FakeMicrosoft, granted

from brokerbane import graph, mailboxes, oauth
from brokerbane.app import create_app
from brokerbane.core import context, errors, inbound, outbound
from brokerbane.errors import Problem
from brokerbane.services import Services

H = {'X-Brokerbane': '1'}
PASSWORD = 'correct horse battery staple'


def at(domain, name='avery'):
    return name + '@' + domain

CERT_ONE, CERT_TWO = b'bridge certificate one', b'bridge certificate two'
BRIDGE_PASSWORD = 'bridge-password-1'
PIN_ONE, PIN_TWO = hashlib.sha256(CERT_ONE).hexdigest(), hashlib.sha256(CERT_TWO).hexdigest()


# the catalogue
@pytest.mark.parametrize('address,provider', [
    (at('gmail.com', 'a'), 'gmail'), (at('googlemail.com', 'a'), 'gmail'), (at('outlook.com', 'a'), 'outlook'), (at('hotmail.fr', 'a'), 'outlook'), (at('live.co.uk', 'a'), 'outlook'),
    (at('msn.com', 'a'), 'outlook'), (at('YAHOO.CO.UK', 'a'), 'yahoo'), (at('ymail.com', 'a'), 'yahoo'), (at('rocketmail.com', 'a'), 'yahoo'), (at('aol.com', 'a'), 'aol'),
    (at('me.com', 'a'), 'icloud'), (at('mac.com', 'a'), 'icloud'), (at('gmx.fr', 'a'), 'gmx'), (at('gmx.com', 'a'), 'gmx_com'), (at('web.de', 'a'), 'webde'), (at('pm.me', 'a'), 'proton'),
    (at('protonmail.com', 'a'), 'proton'), (at('tutanota.de', 'a'), 'tuta'), (at('keemail.me', 'a'), 'tuta'), (at('tutamail.com', 'a'), 'tuta'),
])
def test_domains_find_their_provider(address, provider):
    assert mailboxes.for_email(address)['id'] == provider


def test_unknown_domains_and_blank_input_find_nothing():
    assert mailboxes.for_email(at('example.org', 'a')) is None and mailboxes.for_email('') is None and mailboxes.servers(at('example.org', 'a')) == {}


def test_every_entry_is_complete_and_names_no_one():
    seen = set()
    for provider in mailboxes.providers():
        assert provider['auth'] in provider['methods'] and set(provider['methods']) <= set(mailboxes.METHODS)
        assert set(provider['caps']) == {'day', 'week'} and 'plus_addressing' in provider and 'published_daily_limit' in provider
        assert not seen & set(provider['domains']), 'a domain belongs to one provider'
        seen |= set(provider['domains'])
        for info in provider['methods'].values():
            assert info['steps'] and info['links'] and all(link['url'].startswith('https://') for link in info['links'])
        for pattern in mailboxes.throttle_signals(provider['id']):
            re.compile(pattern)
    assert not re.search(r'[\w.]+@[\w.]+\.\w+', mailboxes.CATALOGUE.read_text(encoding='utf-8')), 'no email address in the catalogue'


def test_servers_come_from_the_catalogue_by_method():
    assert mailboxes.servers(at('icloud.com', 'a')) == {'provider': 'icloud', 'method': 'app_password', 'smtp_host': 'smtp.mail.me.com', 'smtp_port': 587, 'smtp_security': 'starttls',
                                                  'imap_host': 'imap.mail.me.com', 'imap_port': 993, 'imap_security': 'ssl'}
    assert mailboxes.servers(at('hotmail.com', 'a'))['imap_host'] == 'imap-mail.outlook.com'
    bridge = mailboxes.servers(at('proton.me', 'a'))
    assert (bridge['method'], bridge['smtp_port'], bridge['imap_port'], bridge['imap_security']) == ('bridge', 1025, 1143, 'starttls')
    token = mailboxes.servers(at('example.org', 'a'), 'proton', 'token')
    assert (token['smtp_host'], token['smtp_port'], token['imap_host']) == ('smtp.protonmail.ch', 587, None), 'a custom domain with a Proton token'
    for by_hand in (mailboxes.servers(at('tuta.com', 'a')), mailboxes.servers(at('proton.me', 'a'), None, 'manual')):
        assert by_hand['smtp_host'] is None and by_hand['imap_host'] is None and by_hand['method'] == 'manual'
    assert mailboxes.servers(at('gmail.com', 'a'), None, 'bridge')['method'] == 'app_password', 'a method the provider does not offer falls back'


def test_caps_ceilings_and_throttle_signals():
    table = {'outlook': (10, 50), 'gmail': (40, 200), 'icloud': (40, 200), 'yahoo': (20, 100), 'aol': (20, 100), 'gmx': (20, 100), 'proton': (25, 125), 'tuta': (15, 75)}
    for provider, (day, week) in table.items():
        assert mailboxes.caps(provider) == {'day': day, 'week': week}
    assert mailboxes.caps('proton', 'manual') == {'day': 15, 'week': 75} and mailboxes.caps(None) == {'day': 20, 'week': 100}
    assert mailboxes.daily_ceiling('gmail') == 50 and mailboxes.daily_ceiling('icloud') == 100, '10 percent of the published limit'
    assert mailboxes.daily_ceiling('outlook') == 20 and mailboxes.daily_ceiling(None) == 40, 'twice the default where none is published'
    assert mailboxes.throttled('outlook', '550 5.2.0 STOREDRV.Submission.Exception:OutboundSpamException')
    assert mailboxes.throttled('gmail', '421 4.7.0 Try again later') and mailboxes.throttled(None, '550 5.4.5 Daily user sending quota exceeded')
    assert mailboxes.throttled('yahoo', '554 [TSS04] Messages deferred') and not mailboxes.throttled('gmail', '550 5.1.1 User unknown')
    assert mailboxes.throttled('gmail', '554 5.7.1 Message blocked as suspicious')


def test_describe_follows_what_the_person_chose():
    shown = mailboxes.describe(at('gmail.com', 'a'), {})
    assert shown['detected'] == 'gmail' and shown['method'] == 'app_password' and shown['servers']['smtp_host'] == 'smtp.gmail.com' and shown['caps']['day'] == 40
    custom = mailboxes.describe(at('example.org', 'a'), {'provider': 'proton', 'method': 'token'})
    assert custom['detected'] is None and custom['provider']['id'] == 'proton' and custom['servers']['smtp_host'] == 'smtp.protonmail.ch'
    typed = mailboxes.describe(at('example.org', 'a'), {'smtp_host': 'mail.example.org', 'smtp_port': 465, 'imap_host': 'imap.example.org'})
    assert typed['provider'] is None and typed['servers']['smtp_security'] == 'ssl' and typed['servers']['imap_port'] is None
    assert mailboxes.describe(at('tuta.com', 'a'), {})['by_hand'] is True


# unknown providers
GOOD_XML = b"""<?xml version="1.0"?>
<clientConfig version="1.1"><emailProvider id="example.org"><domain>example.org</domain>
 <incomingServer type="imap"><hostname>imap.example.org</hostname><port>993</port><socketType>SSL</socketType>
  <username>%EMAILLOCALPART%</username><authentication>password-cleartext</authentication></incomingServer>
 <outgoingServer type="smtp"><hostname>smtp.example.org</hostname><port>465</port><socketType>SSL</socketType>
  <username>%EMAILLOCALPART%</username><authentication>password-cleartext</authentication></outgoingServer>
</emailProvider></clientConfig>"""


def fake_fetch(files, asked):
    def fetch(url):
        asked.append(url)
        return files.get(url)
    return fetch


def test_autoconfig_asks_thunderbird_first_and_sends_only_the_domain():
    asked = []
    found = mailboxes.autoconfig('Example.org', fake_fetch({'https://autoconfig.thunderbird.net/v1.1/example.org': GOOD_XML}, asked))
    assert asked == ['https://autoconfig.thunderbird.net/v1.1/example.org']
    assert found['found'] and found['settings'] == {'oauth_only': False, 'username': 'localpart', 'smtp_host': 'smtp.example.org', 'smtp_port': 465, 'smtp_ssl': True,
                                                   'imap_host': 'imap.example.org', 'imap_port': 993, 'imap_security': 'ssl'}


def test_autoconfig_then_tries_the_domains_own_address_and_then_gives_up():
    asked = []
    own = 'https://autoconfig.example.org/mail/config-v1.1.xml'
    assert mailboxes.autoconfig('example.org', fake_fetch({own: GOOD_XML}, asked))['found'] and asked[-1] == own and len(asked) == 2
    asked.clear()
    nothing = mailboxes.autoconfig('example.org', fake_fetch({}, asked))
    assert nothing['found'] is False and 'Type them' in nothing['reason'] and len(asked) == 2


def test_autoconfig_refuses_bad_domains_without_fetching():
    asked = []
    for bad in ('', 'localhost', 'a b.example.org', 'example.org/../x', '-bad.example.org', 'x' * 300 + '.org'):
        assert mailboxes.autoconfig(bad, fake_fetch({}, asked))['found'] is False
    assert asked == []


@pytest.mark.parametrize('document', [
    b'<?xml version="1.0"?><!DOCTYPE clientConfig [<!ENTITY x "boom">]><clientConfig><emailProvider>&x;</emailProvider></clientConfig>',
    b'<!doctype html><clientConfig version="1.1"></clientConfig>',
    b'<clientConfig version="1.1"><emailProvider id="e"><incomingServer type="imap"><hostname>imap.example.org</hostname><port>143</port><socketType>plain</socketType>'
    b'</incomingServer></emailProvider></clientConfig>',
    b'<clientConfig version="1.1"><emailProvider id="e"><incomingServer type="imap"><hostname>bad host!</hostname><port>993</port><socketType>SSL</socketType>'
    b'</incomingServer></emailProvider></clientConfig>',
    b'not xml at all', b'\xff\xfe<\x00c\x00>\x00', b'<other/>', b'<clientConfig>' + b'x' * 70000 + b'</clientConfig>',
])
def test_autoconfig_parser_refuses_what_it_should(document):
    assert mailboxes.parse_autoconfig(document, 'example.org') is None


def test_autoconfig_marks_oauth_only_providers():
    xml = GOOD_XML.replace(b'password-cleartext', b'OAuth2')
    assert mailboxes.parse_autoconfig(xml, 'example.org')['oauth_only'] is True


def test_http_fetch_never_reaches_local_or_plain_addresses():
    assert mailboxes.http_fetch('http://autoconfig.thunderbird.net/v1.1/example.org') is None
    assert mailboxes.http_fetch('https://localhost/mail/config-v1.1.xml') is None


# the core: XOAUTH2 and pinned certificates
class Sock:
    def __init__(self, cert):
        self.cert = cert

    def getpeercert(self, binary_form=False):
        return self.cert if binary_form else {}


def stand_in(monkeypatch, seen, *, cert=CERT_ONE, fail=None):
    class Server:
        def __init__(self, host, port, local_hostname=None, timeout=None, context=None):
            seen['host'] = (host, port)
            self.sock = Sock(cert)

        def __enter__(self):
            return self

        def __exit__(self, *problem):
            return False

        def starttls(self, context=None):
            seen['tls'] = context

        def login(self, user, password):
            if fail:
                raise fail
            seen['login'] = (user, password)

        def auth(self, mechanism, authobject, initial_response_ok=True):
            seen['auth'] = (mechanism, authobject(), authobject(b'{"status":"401"}'))
            if fail:
                raise fail

        def send_message(self, message):
            seen.setdefault('messages', []).append(message)

    monkeypatch.setattr(smtplib, 'SMTP', Server)
    monkeypatch.setattr(smtplib, 'SMTP_SSL', Server)
    return Server


def run_in(mail, fn):
    with context.use(context.Context(home=Path('.'), mail=mail)):
        return fn()


def test_xoauth2_signs_in_with_the_token_and_never_a_password(monkeypatch):
    seen = {}
    stand_in(monkeypatch, seen)
    profile = {'email': at('hotmail.com')}
    run_in(context.Mail(method='oauth_microsoft', password='ignored', oauth_token=lambda: 'access-token-1'), lambda: outbound.smtp_check(profile))
    assert seen['host'] == ('smtp-mail.outlook.com', 587) and 'login' not in seen
    mechanism, first, second = seen['auth']
    assert mechanism == 'XOAUTH2' and first == f'user={at("hotmail.com")}\x01auth=Bearer access-token-1\x01\x01' and second == '', 'a refusal is answered with an empty line'


def test_outlook_is_refused_only_while_there_is_no_token(monkeypatch):
    seen = {}
    stand_in(monkeypatch, seen)
    profile = {'email': at('outlook.com')}
    for mail in (context.Mail(password='pw'), context.Mail(oauth_token=lambda: None), context.Mail(oauth_token='')):
        with pytest.raises(errors.Oops, match="Microsoft's own sign-in"):
            run_in(mail, lambda: outbound.check_sign_in(profile))
    run_in(context.Mail(oauth_token='token'), lambda: outbound.check_sign_in(profile))
    assert 'host' not in seen


def test_imap_xoauth2_and_the_reading_port(monkeypatch):
    seen = {}

    class Box:
        def __init__(self, host, ssl_context=None):
            seen['connect'] = (host,)

        def __enter__(self):
            return self

        def __exit__(self, *problem):
            return False

        def authenticate(self, mechanism, authobject):
            seen['auth'] = (mechanism, authobject(b''), authobject(b'challenge'))

        def select(self, folder, readonly=False):
            seen['select'] = (folder, readonly)

    run_in(context.Mail(oauth_token=lambda: 'access-token-2'), lambda: inbound.imap_check({'email': at('live.com')}, None, Box))
    assert seen['connect'] == ('imap-mail.outlook.com',) and seen['select'] == ('INBOX', True)
    assert seen['auth'] == ('XOAUTH2', f'user={at("live.com")}\x01auth=Bearer access-token-2\x01\x01'.encode(), b'')


def test_a_pinned_certificate_is_checked_before_the_password_is_given(monkeypatch):
    seen = {}
    stand_in(monkeypatch, seen)
    profile = {'email': at('proton.me')}
    bridge = dict(method='bridge', password=BRIDGE_PASSWORD, pinned=True)
    run_in(context.Mail(tls_pin=PIN_ONE, smtp_host='127.0.0.1', **bridge), lambda: outbound.smtp_check(profile))
    assert seen['host'] == ('127.0.0.1', 1025) and seen['login'] == (at('proton.me'), 'bridge-password-1')
    assert seen['tls'].check_hostname is False, 'the certificate is Bridge\'s own, so the fingerprint is the check'
    seen.clear()
    with pytest.raises(outbound.PinChanged) as caught:
        run_in(context.Mail(tls_pin=PIN_TWO, **bridge), lambda: outbound.smtp_check(profile))
    assert caught.value.fingerprint == PIN_ONE and 'login' not in seen, 'sending stops and no password was given'
    with pytest.raises(errors.Oops, match='not trusted yet'):
        run_in(context.Mail(tls_pin=None, **bridge), lambda: outbound.smtp_check(profile))
    assert 'login' not in seen


def test_hand_sent_mailboxes_refuse_to_connect(monkeypatch):
    seen = {}
    stand_in(monkeypatch, seen)
    with pytest.raises(errors.Oops, match='by hand'):
        run_in(context.Mail(method='manual'), lambda: outbound.smtp_check({'email': at('tuta.com')}))
    assert 'host' not in seen


# the routes
@pytest.fixture
def services(settings):
    return Services(settings, network=False)


@pytest.fixture
def client(services):
    with TestClient(create_app(services.settings, services=services, start_background=False)) as c:
        assert c.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
        yield c


@pytest.fixture
def avery(services):
    return services.people.first().id


def profile_with(services, avery, address):
    set_up_person(services.gateway, avery, dict(PROFILE, email=address))
    return f'/api/p/{avery}/mail'


def test_the_catalogue_and_the_detected_provider_are_served(client, services, avery):
    listing = client.get('/api/mail/providers').json()['providers']
    assert {p['id'] for p in listing} >= {'gmail', 'outlook', 'proton', 'tuta'} and 'throttle_signals' not in listing[0]
    base = profile_with(services, avery, at('gmail.com'))
    shown = client.get(base + '/provider').json()
    assert shown['detected'] == 'gmail' and shown['method'] == 'app_password' and shown['servers']['smtp_host'] == 'smtp.gmail.com'
    assert shown['provider']['methods']['app_password']['links'][0]['url'].startswith('https://myaccount.google.com')
    assert shown['can_send'] is False and shown['microsoft']['state'] == 'none'


def test_finding_an_unknown_providers_servers_sends_only_the_domain(client, services, avery):
    base = profile_with(services, avery, at('example.org'))
    asked = []
    client.app.state.mail_fetch = fake_fetch({'https://autoconfig.thunderbird.net/v1.1/example.org': GOOD_XML}, asked)
    found = client.post(base + '/find', json={}, headers=H).json()
    assert asked == ['https://autoconfig.thunderbird.net/v1.1/example.org']
    assert found['settings']['smtp_host'] == 'smtp.example.org' and found['settings']['smtp_user'] == 'avery'
    saved = client.put(base, json={k: found['settings'][k] for k in ('smtp_host', 'smtp_port', 'smtp_ssl', 'imap_host', 'imap_port', 'imap_security', 'smtp_user')}, headers=H).json()
    assert saved['smtp_port'] == 465 and saved['imap_port'] == 993


def test_saving_methods_secrets_and_provider_choice(client, services, avery):
    base = profile_with(services, avery, at('example.org'))
    assert client.put(base, json={'provider': 'nowhere'}, headers=H).status_code == 400
    assert client.put(base, json={'method': 'telepathy'}, headers=H).status_code == 400
    saved = client.put(base, json={'provider': 'proton', 'method': 'token', 'token': 'smtp-token-for-test'}, headers=H)
    assert saved.json()['method'] == 'token' and 'smtp-token-for-test' not in saved.text
    assert services.vault.get('mail_token:' + avery) == 'smtp-token-for-test'
    assert client.get(base + '/provider').json()['sources']['token'] == 'stored' and services.gateway.can_send(avery)
    client.put(base, json={'remove_credential': 'token'}, headers=H)
    assert services.vault.get('mail_token:' + avery) is None and not services.gateway.can_send(avery)


def test_wrong_app_password_is_explained_with_the_help_link_and_never_shown(client, services, avery, monkeypatch):
    base = profile_with(services, avery, at('gmail.com'))
    services.vault.set_smtp_password(avery, 'wrong-app-password-1')
    stand_in(monkeypatch, {}, fail=smtplib.SMTPAuthenticationError(535, b'5.7.8 Username and Password not accepted. wrong-app-password-1'))
    result = client.post(base + '/test', json={}, headers=H).json()
    assert result['ok'] is False and result['kind'] == 'refused' and 'app password' in result['message']
    assert result['links'][0]['url'] == 'https://myaccount.google.com/apppasswords'
    assert 'wrong-app-password-1' not in str(result)


def test_a_good_sign_in_sends_nothing(client, services, avery, monkeypatch):
    base = profile_with(services, avery, at('icloud.com'))
    services.vault.set_smtp_password(avery, 'good-app-password-1')
    seen = {}
    stand_in(monkeypatch, seen)
    result = client.post(base + '/test', json={}, headers=H).json()
    assert result['ok'] is True and 'Nothing was sent' in result['message'] and seen['host'] == ('smtp.mail.me.com', 587)
    assert 'messages' not in seen and seen['login'] == (at('icloud.com'), 'good-app-password-1')


def test_the_reading_server_is_tested_only_when_inbox_tracking_is_on(client, services, avery, monkeypatch):
    base = profile_with(services, avery, at('gmail.com'))
    services.vault.set_smtp_password(avery, 'good-app-password-1')
    stand_in(monkeypatch, {})
    calls = []

    class Box:
        def __init__(self, host, ssl_context=None):
            calls.append(host)

        def __enter__(self):
            return self

        def __exit__(self, *problem):
            return False

        def login(self, user, password):
            raise imaplib.IMAP4.error('[AUTHENTICATIONFAILED] Invalid credentials (Failure)')

    client.app.state.mail_imap_connect = Box
    assert client.post(base + '/test', json={}, headers=H).json()['ok'] is True and calls == []
    result = client.post(base + '/test', json={'inbox': True}, headers=H).json()
    assert calls == ['imap.gmail.com'] and result['ok'] is False and result['kind'] == 'refused' and 'reading' in result['message']
    assert [(s['what'], s['ok']) for s in result['steps']] == [('sending', True), ('reading', False)]


def connect_microsoft(client, services, avery):
    fake, clock = FakeMicrosoft(), Clock()
    auth = oauth.MicrosoftAuth(services.db, services.vault, 'client-id-for-test', http=fake.client(), clock=clock, sleep=lambda s: None, background=False)
    services.gateway.mail_auth = services.gateway.mail_creds.microsoft = auth
    return fake, auth


def fake_graph(monkeypatch, answers=None):
    """Microsoft Graph as the sending side sees it: /me answers (or refuses), sendMail keeps the decoded letter."""
    seen = {'calls': [], 'sent': []}

    def handler(request):
        path = request.url.path.removeprefix('/v1.0')
        seen['calls'].append((request.method, path, request.headers['authorization']))
        if path in (answers or {}):
            status, code = answers[path]
            return httpx.Response(status, json={'error': {'code': code, 'message': 'refused by the fake'}})
        if request.method == 'POST' and path == '/me/sendMail':
            seen['sent'].append(base64.b64decode(request.content))
            return httpx.Response(202)
        if path == '/me':
            return httpx.Response(200, json={'mail': at('outlook.com')})
        return httpx.Response(200, json={'id': 'inbox-id'})

    monkeypatch.setattr(graph, 'TRANSPORT', httpx.MockTransport(handler))
    return seen


def no_smtp(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError('Outlook.com goes through Graph, never SMTP')
    monkeypatch.setattr(smtplib, 'SMTP', refuse)
    monkeypatch.setattr(smtplib, 'SMTP_SSL', refuse)


def test_microsoft_sign_in_through_the_routes_then_sending_through_graph(client, services, avery, monkeypatch):
    base = profile_with(services, avery, at('outlook.com'))
    fake, auth = connect_microsoft(client, services, avery)
    assert client.post(base + '/test', json={}, headers=H).json()['kind'] == 'setup', 'not connected: the core says why'
    started = client.post(base + '/oauth/start', json={'inbox': False}, headers=H).json()
    assert started['user_code'] == 'ABCD1234' and 'device-secret-1' not in str(started)
    assert client.get(base).json()['method'] == 'oauth_microsoft'
    fake.tokens.append(granted('access-token-9', 'refresh-token-9'))
    auth.poll(avery)
    assert client.get(base + '/oauth/status').json()['state'] == 'connected' and services.gateway.can_send(avery)
    seen = fake_graph(monkeypatch)
    no_smtp(monkeypatch)
    letter = services.gateway.call_tool(avery, 'fdb_write_letters', {'limit': 1})['letters'][0]
    sent = services.gateway.call_tool(avery, 'fdb_send', {'limit': 1})
    assert len(sent['sent']) == 1 and len(seen['sent']) == 1
    assert ('POST', '/me/sendMail', 'Bearer access-token-9') in seen['calls']
    assert letter['ref'] in seen['sent'][0].decode('utf-8', 'replace')
    assert client.post(base + '/oauth/disconnect', headers=H).json()['state'] == 'none' and not services.gateway.can_send(avery)


def test_graph_switched_off_for_the_mailbox_is_put_in_plain_words(client, services, avery, monkeypatch):
    base = profile_with(services, avery, at('outlook.com'))
    fake, auth = connect_microsoft(client, services, avery)
    client.post(base + '/oauth/start', json={}, headers=H)
    fake.tokens.append(granted())
    auth.poll(avery)
    fake_graph(monkeypatch, {'/me': (401, 'MailboxNotEnabledForRESTAPI')})
    no_smtp(monkeypatch)
    result = client.post(base + '/test', json={}, headers=H).json()
    assert result['ok'] is False and result['kind'] == 'graph_off'
    assert 'access-token' not in str(result)


def test_reading_not_approved_asks_to_connect_again_with_reading(client, services, avery, monkeypatch):
    base = profile_with(services, avery, at('outlook.com'))
    fake, auth = connect_microsoft(client, services, avery)
    client.post(base + '/oauth/start', json={}, headers=H)
    fake.tokens.append(granted())
    auth.poll(avery)
    fake_graph(monkeypatch, {'/me/mailFolders/inbox': (403, 'ErrorAccessDenied')})
    result = client.post(base + '/test', json={'inbox': True}, headers=H).json()
    assert result['ok'] is False and result['kind'] == 'no_reading' and 'reading' in result['message'].lower()
    assert [(s['what'], s['ok']) for s in result['steps']] == [('sending', True), ('reading', False)]


def test_sign_in_again_blocks_the_mailbox_with_a_plain_message(client, services, avery):
    base = profile_with(services, avery, at('outlook.com'))
    fake, auth = connect_microsoft(client, services, avery)
    client.post(base + '/oauth/start', json={}, headers=H)
    fake.tokens.append(granted(expires=300))
    auth.poll(avery)
    auth._access.clear()
    fake.tokens.append((400, {'error': 'invalid_grant'}))
    result = client.post(base + '/test', json={}, headers=H).json()
    assert result['kind'] == 'setup' and 'sign in again' in result['message'].lower()
    assert client.get(base + '/oauth/status').json()['state'] == 'sign_in_again' and not services.gateway.can_send(avery)


def test_without_a_client_id_the_route_explains(client, services, avery):
    base = profile_with(services, avery, at('outlook.com'))
    response = client.post(base + '/oauth/start', json={}, headers=H)
    assert response.status_code == 409 and 'BROKERBANE_MS_CLIENT_ID' in response.json()['error']
    assert client.get(base + '/provider').json()['microsoft']['configured'] is False


def test_bridge_is_pinned_on_first_use_and_stops_when_the_certificate_changes(client, services, avery, monkeypatch):
    base = profile_with(services, avery, at('proton.me'))
    client.put(base, json={'method': 'bridge', 'bridge_password': 'bridge-password-1'}, headers=H)
    seen = {}
    stand_in(monkeypatch, seen, cert=CERT_ONE)
    first = client.post(base + '/test', json={}, headers=H).json()
    assert first['ok'] is True and first['fingerprint'] == PIN_ONE
    assert seen['host'] == ('127.0.0.1', 1025) and seen['login'] == (at('proton.me'), 'bridge-password-1')
    assert client.get(base + '/provider').json()['bridge']['fingerprint'] == PIN_ONE and services.gateway.can_send(avery)
    seen.clear()
    stand_in(monkeypatch, seen, cert=CERT_TWO)
    changed = client.post(base + '/test', json={}, headers=H).json()
    assert changed['ok'] is False and changed['kind'] == 'pin_changed' and changed['fingerprint'] == PIN_TWO and 'login' not in seen
    wrong = client.post(base + '/bridge/confirm', json={'fingerprint': PIN_ONE}, headers=H)
    assert wrong.status_code == 409 and client.get(base + '/provider').json()['bridge']['fingerprint'] == PIN_ONE, 'only the certificate on offer can be confirmed'
    assert client.post(base + '/bridge/confirm', json={'fingerprint': PIN_TWO}, headers=H).json() == {'fingerprint': PIN_TWO}
    assert client.post(base + '/test', json={}, headers=H).json()['ok'] is True
    services.gateway.call_tool(avery, 'fdb_write_letters', {'limit': 1})
    seen.clear()
    stand_in(monkeypatch, seen, cert=CERT_ONE)
    with pytest.raises(Problem, match='different certificate'):
        services.gateway.call_tool(avery, 'fdb_send', {'limit': 1})
    assert 'login' not in seen, 'sending stops before any password is given'


def test_tuta_has_no_credentials_and_sends_by_hand(client, services, avery):
    base = profile_with(services, avery, at('tuta.com'))
    shown = client.get(base + '/provider').json()
    assert shown['by_hand'] is True and shown['method'] == 'manual' and shown['provider']['methods']['manual']['secret_label'] is None
    assert 'no IMAP' in shown['provider']['methods']['manual']['note'] and shown['can_send'] is False
    result = client.post(base + '/test', json={}, headers=H).json()
    assert result['ok'] is False and result['kind'] == 'manual' and 'by hand' in result['message']
    services.gateway.call_tool(avery, 'fdb_write_letters', {'limit': 1})
    with pytest.raises(Problem, match='by hand'):
        services.gateway.call_tool(avery, 'fdb_send', {'limit': 1})


def test_tests_route_needs_details_first(client, services, avery):
    response = client.post(f'/api/p/{avery}/mail/test', json={}, headers=H)
    assert response.status_code == 400 and 'details' in response.json()['error']

