"""Mailbox routes: the provider catalogue, finding an unknown provider's servers, Microsoft sign-in, the Proton Bridge
certificate and the connection test. The older `GET/PUT /api/p/{id}/mail` stay in api.py and call `apply_mail_payload`."""
from __future__ import annotations

from typing import Any

import anyio
from fastapi import APIRouter, Body, Request

from . import mailboxes, mailtest
from .core import storage
from .errors import Problem

router = APIRouter(prefix='/api')
Payload = Body(default={})
PROVIDER_IDS = {p['id'] for p in mailboxes.providers()}
SECRETS = (('bridge_password', 'bridge'), ('token', 'token'))


def _services(request: Request) -> Any:
    return request.app.state.services


def _person(request: Request, person_id: str) -> Any:
    return _services(request).people.require(person_id)


def _email(s: Any, person_id: str) -> str:
    profile = s.gateway.profile(person_id)
    return (profile or {}).get('email') or ''


def apply_mail_payload(s: Any, person_id: str, payload: dict[str, Any], saved: dict[str, Any]) -> None:
    """The newer mailbox fields of `PUT /api/p/{id}/mail`: provider, method, reading port and security, and the Bridge
    password and SMTP token (kept in the vault, never returned). Changes `saved` (the settings row) in place."""
    for key in ('imap_port', 'imap_security', 'provider', 'method'):
        if key in payload:
            saved[key] = payload[key] or None
    if saved.get('provider') and saved['provider'] not in PROVIDER_IDS:
        raise Problem('Unknown provider.')
    if saved.get('method') and saved['method'] not in mailboxes.METHODS:
        raise Problem('Unknown sign-in method.')
    if saved.get('imap_security') not in (None, 'ssl', 'starttls'):
        raise Problem('Reading security is "ssl" or "starttls".')
    creds = s.gateway.mail_creds
    pin = s.db.get_setting('mailpin:' + person_id) or {}
    if pin and payload.get('smtp_host') and payload['smtp_host'] != pin.get('host'):
        creds.set_pin(person_id, None)  # a different Bridge address is a different Bridge: trust it afresh
    for field, method in SECRETS:
        if payload.get(field):
            if s.gateway.handsoff(person_id):
                raise Problem('Hands-off mode is on: no mailbox credential is stored. Turn it off first to add one.', status=409)
            creds.set_secret(person_id, method, str(payload[field]).strip())
    if payload.get('remove_credential') in ('bridge', 'token'):
        creds.set_secret(person_id, payload['remove_credential'], None)
        if payload['remove_credential'] == 'bridge':
            creds.set_pin(person_id, None)


def detail(s: Any, person_id: str) -> dict[str, Any]:
    email = _email(s, person_id)
    saved = s.gateway.mail_settings(person_id)
    found = mailboxes.describe(email, saved)
    pin = s.db.get_setting('mailpin:' + person_id) or {}
    return {**found, 'email': email, 'sources': s.gateway.mail_creds.sources(person_id), 'can_send': s.gateway.can_send(person_id),
            'handsoff': s.gateway.handsoff(person_id), 'microsoft': s.gateway.mail_auth.status(person_id),
            'bridge': {'fingerprint': pin.get('fingerprint'), 'host': pin.get('host')}, 'saved': saved}


@router.get('/mail/providers')
def providers() -> dict[str, Any]:
    return {'providers': mailboxes.catalogue()}


@router.get('/p/{person_id}/mail/provider')
def provider_detail(request: Request, person_id: str) -> dict[str, Any]:
    _person(request, person_id)
    return detail(_services(request), person_id)


@router.post('/p/{person_id}/mail/find')
async def find_servers(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    """Look up an unknown domain's servers. Only the domain leaves this computer, and only because this was asked for."""
    _person(request, person_id)
    s = _services(request)
    email = str(payload.get('email') or '') or _email(s, person_id)
    domain = mailboxes.domain_of(email)
    if not domain:
        raise Problem('Save your email address first: the lookup needs its domain.')
    fetch = getattr(request.app.state, 'mail_fetch', None) or mailboxes.http_fetch
    found = await anyio.to_thread.run_sync(lambda: mailboxes.autoconfig(domain, fetch))
    settings = found.get('settings')
    if settings and settings.get('username') == 'localpart':
        settings['smtp_user'] = email.split('@')[0]
    return found


@router.post('/p/{person_id}/mail/oauth/start')
async def oauth_start(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    s = _services(request)
    result = await anyio.to_thread.run_sync(lambda: s.gateway.mail_auth.start(person_id, inbox=bool(payload.get('inbox'))))
    saved = dict(s.db.get_setting('mail:' + person_id, {}) or {})
    saved['method'] = 'oauth_microsoft'
    saved['provider'] = saved.get('provider') or 'outlook'
    s.db.set_setting('mail:' + person_id, saved)
    return result


@router.get('/p/{person_id}/mail/oauth/status')
def oauth_status(request: Request, person_id: str) -> dict[str, Any]:
    _person(request, person_id)
    return _services(request).gateway.mail_auth.status(person_id)


@router.post('/p/{person_id}/mail/oauth/disconnect')
def oauth_disconnect(request: Request, person_id: str) -> dict[str, Any]:
    _person(request, person_id)
    s = _services(request)
    s.gateway.mail_auth.disconnect(person_id)
    return s.gateway.mail_auth.status(person_id)


def _servers(s: Any, person_id: str) -> dict[str, Any]:
    return detail(s, person_id)['servers']


@router.post('/p/{person_id}/mail/bridge/confirm')
async def bridge_confirm(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    """Trust the certificate the Bridge shows now. The fingerprint the person was shown must be the one on offer, so a
    page left open cannot confirm a certificate nobody looked at."""
    _person(request, person_id)
    s = _services(request)
    servers = _servers(s, person_id)
    want = str(payload.get('fingerprint') or '').strip().lower().replace(':', '')
    factory = getattr(request.app.state, 'mail_smtp_factory', None)
    try:
        seen = await anyio.to_thread.run_sync(lambda: mailtest.fetch_fingerprint(servers['smtp_host'], int(servers['smtp_port']), factory))
    except OSError as problem:
        raise Problem(f'Could not reach the Bridge at {servers["smtp_host"]}:{servers["smtp_port"]} ({problem}).') from None
    if not want or seen != want:
        raise Problem('The Bridge shows a different certificate from the one you confirmed. Run the test again and check the fingerprint.', status=409)
    s.gateway.mail_creds.set_pin(person_id, seen, servers['smtp_host'])
    return {'fingerprint': seen}


@router.post('/p/{person_id}/mail/test')
async def test_mailbox(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    """Sign in to the sending server (and the reading server when asked) and stop. Plain words either way."""
    _person(request, person_id)
    s = _services(request)
    info = detail(s, person_id)
    if not info['email']:
        raise Problem('Save your details first: the test signs in as your email address.')
    method, servers = info['method'], info['servers']
    if method == 'bridge' and not s.gateway.mail_creds.pin(person_id) and servers['smtp_host']:
        factory = getattr(request.app.state, 'mail_smtp_factory', None)
        try:  # trust on first use: the first certificate seen is recorded, and every later one must match it
            first = await anyio.to_thread.run_sync(lambda: mailtest.fetch_fingerprint(servers['smtp_host'], int(servers['smtp_port']), factory))
        except OSError as problem:
            return {'ok': False, 'kind': 'unreachable', 'links': [], 'steps': [],
                    'message': f'Could not connect to the Bridge at {servers["smtp_host"]}:{servers["smtp_port"]} ({str(problem)[:120]}). Check that Bridge is running and the address is right.'}
        s.gateway.mail_creds.set_pin(person_id, first, servers['smtp_host'])
    places = {'sending': f'{servers["smtp_host"]}:{servers["smtp_port"]}', 'reading': f'{servers["imap_host"]}:{servers["imap_port"]}'}
    provider_id = (info['provider'] or {}).get('id')
    email = info['email']
    inbox = bool(payload.get('inbox'))

    def work() -> dict[str, Any]:
        profile = storage.load().get('profile') or {'email': email}
        return mailtest.check(profile, provider_id=provider_id, method=method, inbox=inbox, places=places,
                              imap_connect=getattr(request.app.state, 'mail_imap_connect', None))

    result = await s.gateway.arun(person_id, work, record=False)
    if method == 'bridge':
        result['fingerprint'] = result.get('fingerprint') or s.gateway.mail_creds.pin(person_id)
    return result
