"""Microsoft sign-in for Outlook.com, Hotmail and Live: the OAuth2 device code flow, then Microsoft Graph for sending and
reading (brokerbane/graph.py).

The person is shown a short code and Microsoft's address, signs in on any device, and the server polls Microsoft's
token endpoint in the background. Nothing has to match this instance's address, so a LAN-only install works.

What is kept where:
- the refresh token: the vault, as `mail_oauth_refresh:<person_id>`;
- the access token: memory only, renewed five minutes before it expires;
- `mailauth:<person_id>` in the settings table: {'status': 'connected' | 'sign_in_again', 'scope', 'inbox', 'account', 'at'},
  `account` being the address of the Microsoft account that approved.
  "sign_in_again" is set when Microsoft refuses to renew for good (`invalid_grant`); the sending limits pause the
  mailbox on it and the dashboard asks the person to reconnect. A connection saved with the earlier SMTP and IMAP
  scopes cannot be turned into a Graph one without the person's approval, so it reads as "sign in again" too.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import graph
from .errors import Problem, VaultLocked

# The maintainer's registered public client (personal accounts, device code on, no secret). Empty until one exists:
# until then each operator registers their own and sets BROKERBANE_MS_CLIENT_ID.
SHIPPED_CLIENT_ID = ''
AUTHORITY = 'https://login.microsoftonline.com/consumers/oauth2/v2.0'
SCOPE_SEND = 'https://graph.microsoft.com/Mail.Send'
SCOPE_READ = 'https://graph.microsoft.com/Mail.Read'
SCOPE_USER = 'https://graph.microsoft.com/User.Read'
DEVICE_GRANT = 'urn:ietf:params:oauth:grant-type:device_code'
RENEW_EARLY = 300  # seconds before expiry at which the access token is renewed
NO_CLIENT_ID = ('No Microsoft client ID is set. Register a free app in Microsoft Entra (a public client for personal Microsoft '
                'accounts, with public client flows allowed) and set BROKERBANE_MS_CLIENT_ID to its Application (client) ID.')
SIGN_IN_AGAIN = 'Microsoft no longer accepts the saved sign-in. Connect the mailbox again in Settings.'
SWITCHED = ('brokerbane now sends and reads Outlook.com mail through Microsoft Graph, which Microsoft asks you to approve once more. '
            'Connect the mailbox again in Settings.')


def scopes(inbox: bool = False) -> str:
    return ' '.join([SCOPE_SEND, SCOPE_USER, *([SCOPE_READ] if inbox else []), 'offline_access'])


def outdated(state: dict[str, Any]) -> bool:
    """A connection saved before the switch to Graph (its scope names Outlook's SMTP and IMAP)."""
    scope = str(state.get('scope') or '')
    return state.get('status') == 'connected' and bool(scope) and 'graph.microsoft.com' not in scope


@dataclass
class Flow:
    device_code: str
    user_code: str
    verification_uri: str
    interval: float
    expires_at: float
    scope: str
    inbox: bool
    status: str = 'pending'  # pending, connected, denied, expired, error
    message: str = ''
    failures: int = 0
    cancelled: threading.Event = field(default_factory=threading.Event)


class MicrosoftAuth:
    def __init__(self, db: Any, vault: Any, client_id: str | None = None, *, http: httpx.Client | None = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep, background: bool = True):
        self.db, self.vault = db, vault
        self.client_id = client_id or SHIPPED_CLIENT_ID
        self._http, self._clock, self._sleep, self.background = http, clock, sleep, background
        self._lock = threading.RLock()
        self._flows: dict[str, Flow] = {}
        self._access: dict[str, tuple[str, float]] = {}

    @property
    def configured(self) -> bool:
        return bool(self.client_id)

    # talking to Microsoft
    def _post(self, path: str, data: dict[str, str]) -> tuple[int, dict[str, Any]]:
        try:
            if self._http is not None:
                response = self._http.post(f'{AUTHORITY}/{path}', data=data)
            else:
                with httpx.Client(timeout=15.0) as client:
                    response = client.post(f'{AUTHORITY}/{path}', data=data)
        except httpx.HTTPError:
            raise Problem('Microsoft could not be reached. Check this computer\'s connection and try again.', status=502) from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        return response.status_code, body if isinstance(body, dict) else {}

    @staticmethod
    def _why(body: dict[str, Any]) -> str:
        return str(body.get('error_description') or body.get('error') or 'no reason given').split('\r\n')[0][:200]

    # the sign-in flow
    def start(self, person_id: str, inbox: bool = False) -> dict[str, Any]:
        if not self.configured:
            raise Problem(NO_CLIENT_ID, status=409)
        scope = scopes(inbox)
        code, body = self._post('devicecode', {'client_id': self.client_id, 'scope': scope})
        if code != 200 or not body.get('device_code'):
            raise Problem('Microsoft refused to start the sign-in: ' + self._why(body), status=502)
        flow = Flow(device_code=str(body['device_code']), user_code=str(body['user_code']), verification_uri=str(body.get('verification_uri') or 'https://microsoft.com/devicelogin'),
                    interval=max(1.0, float(body.get('interval') or 5)), expires_at=self._clock() + float(body.get('expires_in') or 900), scope=scope, inbox=inbox)
        with self._lock:
            self.cancel(person_id)
            self._flows[person_id] = flow
        if self.background:
            threading.Thread(target=self._run, args=(person_id, flow), name='microsoft-sign-in', daemon=True).start()
        return self.status(person_id)

    def _run(self, person_id: str, flow: Flow) -> None:
        while flow.status == 'pending' and not flow.cancelled.is_set():
            self._sleep(flow.interval)
            if flow.cancelled.is_set():
                return
            self.poll(person_id, flow)

    def poll(self, person_id: str, flow: Flow | None = None) -> str:
        """One question to Microsoft's token endpoint: has the person approved yet? Returns the flow's status."""
        flow = flow or self._flows.get(person_id)
        if flow is None or flow.status != 'pending':
            return flow.status if flow else 'none'
        if self._clock() >= flow.expires_at:
            flow.status, flow.message = 'expired', 'The code expired before it was used. Start again.'
            return flow.status
        try:
            code, body = self._post('token', {'client_id': self.client_id, 'grant_type': DEVICE_GRANT, 'device_code': flow.device_code})
        except Problem:
            flow.failures += 1  # a network blip is waited out; many in a row end the attempt
            if flow.failures >= 5:
                flow.status, flow.message = 'error', 'Microsoft could not be reached. Start again once the connection is back.'
            return flow.status
        flow.failures = 0
        error = body.get('error')
        if code == 200 and body.get('access_token'):
            try:
                self._accept(person_id, flow.scope, flow.inbox, body)
                flow.status, flow.message = 'connected', 'Connected.'
            except Problem as problem:
                flow.status, flow.message = 'error', problem.message
        elif error == 'authorization_pending':
            pass
        elif error == 'slow_down':
            flow.interval += 5
        elif error in ('authorization_declined', 'access_denied'):
            flow.status, flow.message = 'denied', 'The sign-in was declined on the Microsoft page.'
        elif error in ('expired_token', 'code_expired'):
            flow.status, flow.message = 'expired', 'The code expired before it was used. Start again.'
        else:
            flow.status, flow.message = 'error', 'Microsoft stopped the sign-in: ' + self._why(body)
        return flow.status

    def _accept(self, person_id: str, scope: str, inbox: bool, body: dict[str, Any]) -> None:
        refresh = body.get('refresh_token')
        if not refresh:
            raise Problem('Microsoft gave no long-lived sign-in (offline access). Start again and approve every permission it lists.')
        self.vault.set('mail_oauth_refresh:' + person_id, str(refresh))  # raises VaultLocked if locked: nothing half-done
        with self._lock:
            self._access[person_id] = (str(body['access_token']), self._clock() + float(body.get('expires_in') or 3600))
        try:  # which account approved: shown in Settings, and compared with the mailbox's address
            account = graph.me(str(body['access_token']), self._http)
        except (graph.GraphError, OSError):
            account = None
        self.db.set_setting('mailauth:' + person_id, {'status': 'connected', 'scope': scope, 'inbox': inbox, 'account': account, 'at': int(self._clock())})

    def cancel(self, person_id: str) -> None:
        with self._lock:
            flow = self._flows.pop(person_id, None)
        if flow:
            flow.cancelled.set()

    def disconnect(self, person_id: str) -> None:
        self.cancel(person_id)
        with self._lock:
            self._access.pop(person_id, None)
        self.vault.set('mail_oauth_refresh:' + person_id, None)
        self.db.set_setting('mailauth:' + person_id, None)

    # tokens for signing in
    def access_token(self, person_id: str) -> str:
        """A valid access token, renewed from the refresh token when it is within five minutes of expiry."""
        with self._lock:
            cached = self._access.get(person_id)
            if cached and cached[1] - RENEW_EARLY > self._clock():
                return cached[0]
            state = self.db.get_setting('mailauth:' + person_id) or {}
            if outdated(state):
                self._access.pop(person_id, None)
                self.db.set_setting('mailauth:' + person_id, {**state, 'status': 'sign_in_again', 'reason': 'graph', 'at': int(self._clock())})
                raise Problem(SWITCHED, status=409)
            if state.get('status') == 'sign_in_again':
                raise Problem(SWITCHED if state.get('reason') == 'graph' else SIGN_IN_AGAIN, status=409)
            refresh = self.vault.get('mail_oauth_refresh:' + person_id)
            if not refresh:
                raise Problem('This mailbox is not connected to Microsoft yet. Connect it in Settings.', status=409)
            code, body = self._post('token', {'client_id': self.client_id, 'grant_type': 'refresh_token', 'refresh_token': str(refresh),
                                              'scope': state.get('scope') or scopes(False)})
            if code == 200 and body.get('access_token'):
                self._access[person_id] = (str(body['access_token']), self._clock() + float(body.get('expires_in') or 3600))
                if body.get('refresh_token') and body['refresh_token'] != refresh:
                    self.vault.set('mail_oauth_refresh:' + person_id, str(body['refresh_token']))
                return self._access[person_id][0]
            if body.get('error') in ('invalid_grant', 'interaction_required'):
                self._access.pop(person_id, None)
                self.db.set_setting('mailauth:' + person_id, {**state, 'status': 'sign_in_again', 'at': int(self._clock())})
                raise Problem(SIGN_IN_AGAIN, status=409)
            raise Problem('Microsoft did not renew the sign-in just now (' + self._why(body) + '). It will be tried again.', status=502)

    def access_token_or_none(self, person_id: str) -> str | None:
        """For the core: None means "no usable token", and it refuses with its own words. A locked vault is not that:
        it must wait for the unlock, so it propagates."""
        try:
            return self.access_token(person_id)
        except VaultLocked:
            raise
        except Problem:
            return None

    # what Settings shows
    def connected(self, person_id: str) -> bool:
        state = self.db.get_setting('mailauth:' + person_id) or {}
        has = getattr(self.vault, 'has', None)
        stored = has('mail_oauth_refresh:' + person_id) if has else bool(self.vault.get('mail_oauth_refresh:' + person_id))
        return state.get('status') == 'connected' and not outdated(state) and bool(stored)

    def needs_sign_in(self, person_id: str) -> bool:
        state = self.db.get_setting('mailauth:' + person_id) or {}
        return state.get('status') == 'sign_in_again' or outdated(state)

    def status(self, person_id: str) -> dict[str, Any]:
        flow = self._flows.get(person_id)
        saved = self.db.get_setting('mailauth:' + person_id) or {}
        out: dict[str, Any] = {'configured': self.configured, 'state': 'none', 'message': '', 'inbox': bool(saved.get('inbox')),
                               'account': saved.get('account'), 'user_code': None, 'verification_uri': None, 'expires_in': None, 'interval': None}
        if flow is not None and flow.status != 'connected':
            out.update(state=flow.status, message=flow.message, user_code=flow.user_code, verification_uri=flow.verification_uri,
                       expires_in=max(0, int(flow.expires_at - self._clock())), interval=flow.interval, inbox=flow.inbox)
            if flow.status != 'pending':
                out['user_code'] = None
        elif saved.get('status') == 'sign_in_again' or outdated(saved):
            out.update(state='sign_in_again', message=SWITCHED if outdated(saved) or saved.get('reason') == 'graph' else SIGN_IN_AGAIN)
        elif self.connected(person_id):
            out.update(state='connected', message='Connected.')
        return out
