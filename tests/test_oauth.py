"""Microsoft's device code flow against a fake token endpoint: starting, polling, renewing and "sign in again"."""
import time
from urllib.parse import parse_qsl

import httpx
import pytest

from brokerbane import oauth
from brokerbane.errors import Problem

PERSON = 'person-one'


class FakeMicrosoft:
    """Answers the two endpoints from scripts; every request is kept."""

    def __init__(self):
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.device = {'device_code': 'device-secret-1', 'user_code': 'ABCD1234', 'verification_uri': 'https://microsoft.com/devicelogin',
                       'expires_in': 900, 'interval': 5}
        self.tokens: list[tuple[int, dict]] = []
        self.down = False
        self.account: str | None = 'person@outlook.example'  # what Graph's /me answers
        self.graph: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError('offline')
        if request.url.host == 'graph.microsoft.com':
            self.graph.append((request.url.path, request.headers.get('authorization', '')))
            if self.account is None:
                return httpx.Response(500, json={'error': {'code': 'InternalServerError', 'message': 'down'}})
            return httpx.Response(200, json={'mail': self.account, 'userPrincipalName': self.account})
        form = dict(parse_qsl(request.content.decode()))
        path = request.url.path.rsplit('/', 1)[1]
        self.requests.append((path, form))
        if path == 'devicecode':
            return httpx.Response(200, json=self.device)
        status, body = self.tokens.pop(0)
        return httpx.Response(status, json=body)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def fake():
    return FakeMicrosoft()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def auth(db, vault, fake, clock):
    return oauth.MicrosoftAuth(db, vault, 'client-id-for-test', http=fake.client(), clock=clock, sleep=lambda seconds: None, background=False)


def granted(access='access-1', refresh='refresh-1', expires=3600):
    return 200, {'access_token': access, 'refresh_token': refresh, 'expires_in': expires, 'token_type': 'Bearer'}


def test_without_a_client_id_it_explains_and_nothing_else_breaks(db, vault):
    unset = oauth.MicrosoftAuth(db, vault, None, background=False)
    assert unset.status(PERSON)['configured'] is False
    with pytest.raises(Problem) as caught:
        unset.start(PERSON)
    assert 'BROKERBANE_MS_CLIENT_ID' in caught.value.message and caught.value.status == 409
    assert unset.access_token_or_none(PERSON) is None


def test_starting_shows_the_code_and_asks_for_send_scope_only_unless_reading_is_on(auth, fake):
    status = auth.start(PERSON)
    assert status['state'] == 'pending' and status['user_code'] == 'ABCD1234' and status['verification_uri'] == 'https://microsoft.com/devicelogin'
    path, form = fake.requests[0]
    assert path == 'devicecode' and form['client_id'] == 'client-id-for-test'
    assert form['scope'] == 'https://graph.microsoft.com/Mail.Send https://graph.microsoft.com/User.Read offline_access'
    auth.start(PERSON, inbox=True)
    assert fake.requests[1][1]['scope'] == ('https://graph.microsoft.com/Mail.Send https://graph.microsoft.com/User.Read '
                                            'https://graph.microsoft.com/Mail.Read offline_access')
    assert 'device-secret-1' not in str(auth.status(PERSON)), 'the device code never reaches the browser'


def test_polling_waits_slows_down_and_connects(auth, fake, vault, db):
    auth.start(PERSON)
    fake.tokens += [(400, {'error': 'authorization_pending'}), (400, {'error': 'slow_down'}), granted()]
    assert auth.poll(PERSON) == 'pending'
    assert auth.poll(PERSON) == 'pending' and auth.status(PERSON)['interval'] == 10, 'slow_down adds five seconds'
    assert auth.poll(PERSON) == 'connected'
    path, form = fake.requests[-1]
    assert form['grant_type'] == 'urn:ietf:params:oauth:grant-type:device_code' and form['device_code'] == 'device-secret-1'
    assert vault.get('mail_oauth_refresh:' + PERSON) == 'refresh-1'
    assert db.get_setting('mailauth:' + PERSON)['status'] == 'connected'
    assert auth.connected(PERSON) and auth.status(PERSON)['state'] == 'connected'
    assert 'refresh-1' not in str(auth.status(PERSON)) and 'access-1' not in str(auth.status(PERSON))
    assert auth.access_token(PERSON) == 'access-1'
    assert [p for p, _ in fake.requests].count('token') == 3, 'the first access token is used without asking again'


def test_the_background_thread_polls_until_the_person_approves(db, vault, fake, clock):
    background = oauth.MicrosoftAuth(db, vault, 'client-id-for-test', http=fake.client(), clock=clock, sleep=lambda seconds: time.sleep(0.01), background=True)
    fake.tokens += [(400, {'error': 'authorization_pending'}), granted()]
    background.start(PERSON)
    for _ in range(300):
        if background.connected(PERSON):
            break
        time.sleep(0.01)
    assert background.connected(PERSON)


def test_a_declined_or_expired_code_ends_the_attempt(auth, fake, clock):
    auth.start(PERSON)
    fake.tokens += [(400, {'error': 'authorization_declined'})]
    assert auth.poll(PERSON) == 'denied' and 'declined' in auth.status(PERSON)['message']
    auth.start(PERSON)
    fake.tokens += [(400, {'error': 'expired_token'})]
    assert auth.poll(PERSON) == 'expired'
    auth.start(PERSON)
    clock.now += 901
    assert auth.poll(PERSON) == 'expired' and auth.status(PERSON)['user_code'] is None


def test_the_access_token_is_renewed_five_minutes_early_and_a_new_refresh_token_is_kept(auth, fake, clock, vault):
    auth.start(PERSON)
    fake.tokens += [granted(expires=3600)]
    auth.poll(PERSON)
    clock.now += 3600 - 301
    assert auth.access_token(PERSON) == 'access-1', 'still more than five minutes left'
    clock.now += 2
    fake.tokens += [granted('access-2', 'refresh-2')]
    assert auth.access_token(PERSON) == 'access-2'
    path, form = fake.requests[-1]
    assert form['grant_type'] == 'refresh_token' and form['refresh_token'] == 'refresh-1' and 'graph.microsoft.com/Mail.Send' in form['scope']
    assert vault.get('mail_oauth_refresh:' + PERSON) == 'refresh-2'


def test_invalid_grant_means_sign_in_again_and_stops_asking_microsoft(auth, fake, clock, db):
    auth.start(PERSON)
    fake.tokens += [granted(expires=600)]
    auth.poll(PERSON)
    clock.now += 600
    fake.tokens += [(400, {'error': 'invalid_grant', 'error_description': 'AADSTS70000 expired'})]
    with pytest.raises(Problem) as caught:
        auth.access_token(PERSON)
    assert 'again' in caught.value.message
    assert db.get_setting('mailauth:' + PERSON)['status'] == 'sign_in_again'
    assert auth.needs_sign_in(PERSON) and not auth.connected(PERSON) and auth.status(PERSON)['state'] == 'sign_in_again'
    before = len(fake.requests)
    assert auth.access_token_or_none(PERSON) is None
    assert len(fake.requests) == before, 'no request is made until the person signs in again'
    auth.start(PERSON)
    fake.tokens += [granted('access-3', 'refresh-3')]
    auth.poll(PERSON)
    assert auth.connected(PERSON) and auth.access_token(PERSON) == 'access-3'


def test_a_hiccup_at_microsoft_does_not_disconnect_the_mailbox(auth, fake, clock, db):
    auth.start(PERSON)
    fake.tokens += [granted(expires=600)]
    auth.poll(PERSON)
    clock.now += 600
    fake.tokens += [(503, {'error': 'temporarily_unavailable'})]
    with pytest.raises(Problem) as caught:
        auth.access_token(PERSON)
    assert caught.value.status == 502
    assert db.get_setting('mailauth:' + PERSON)['status'] == 'connected'
    fake.down = True
    with pytest.raises(Problem):
        auth.access_token(PERSON)
    assert auth.connected(PERSON)


def test_disconnecting_forgets_the_refresh_token(auth, fake, vault, db):
    auth.start(PERSON)
    fake.tokens += [granted()]
    auth.poll(PERSON)
    auth.disconnect(PERSON)
    assert vault.get('mail_oauth_refresh:' + PERSON) is None and db.get_setting('mailauth:' + PERSON) is None
    assert auth.status(PERSON)['state'] == 'none' and auth.access_token_or_none(PERSON) is None


def test_the_account_that_approved_is_kept_and_shown(auth, fake, db):
    auth.start(PERSON)
    fake.tokens += [granted()]
    auth.poll(PERSON)
    assert fake.graph == [('/v1.0/me', 'Bearer access-1')]
    assert db.get_setting('mailauth:' + PERSON)['account'] == 'person@outlook.example'
    assert auth.status(PERSON)['account'] == 'person@outlook.example'


def test_graph_not_answering_does_not_undo_the_sign_in(auth, fake):
    fake.account = None
    auth.start(PERSON)
    fake.tokens += [granted()]
    assert auth.poll(PERSON) == 'connected'
    assert auth.status(PERSON)['state'] == 'connected' and auth.status(PERSON)['account'] is None


def test_a_connection_from_before_graph_asks_to_sign_in_again_once(auth, fake, db, vault):
    vault.set('mail_oauth_refresh:' + PERSON, 'refresh-old')
    db.set_setting('mailauth:' + PERSON, {'status': 'connected', 'scope': 'https://outlook.office.com/SMTP.Send offline_access', 'inbox': False, 'at': 1})
    assert not auth.connected(PERSON) and auth.needs_sign_in(PERSON)
    assert auth.status(PERSON)['state'] == 'sign_in_again' and 'Microsoft Graph' in auth.status(PERSON)['message']
    with pytest.raises(Problem) as caught:
        auth.access_token(PERSON)
    assert 'Microsoft Graph' in caught.value.message and fake.requests == [], 'the old refresh token is not even tried'
    assert db.get_setting('mailauth:' + PERSON)['status'] == 'sign_in_again'
    auth.start(PERSON)  # connecting again clears it
    fake.tokens += [granted()]
    auth.poll(PERSON)
    assert auth.connected(PERSON) and auth.status(PERSON)['state'] == 'connected'
