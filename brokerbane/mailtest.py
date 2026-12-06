"""The connection test for a mailbox, and the Proton Bridge certificate's fingerprint.

The test signs in to the sending server (and to the reading server when inbox tracking is on) and stops: nothing is sent
and nothing is read. Every outcome is put in plain words, with the provider's own help link when a sign-in is refused.
Secrets are never in these messages: they are written from the exception's code and a short, cut-down server reply, and the
gateway redacts the result once more.
"""
from __future__ import annotations

import imaplib
import smtplib
import ssl
from collections.abc import Callable
from typing import Any

from . import graph, mailboxes
from .core import context as core_context
from .core import errors as core_errors
from .core import inbound, outbound

DISABLED_SMTP = ('5.7.139', 'smtpclientauthentication')  # Microsoft: authenticated SMTP is switched off for the mailbox


def fetch_fingerprint(host: str, port: int, factory: Callable[..., Any] | None = None) -> str:
    """The SHA-256 fingerprint of the certificate a Bridge presents. The connection is upgraded to TLS without checking
    the certificate (Bridge makes its own), and nothing is sent over it: not even a name or a password."""
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
    with (factory or smtplib.SMTP)(host, port, local_hostname='localhost', timeout=15) as server:
        server.starttls(context=tls)
        return outbound.fingerprint(server.sock.getpeercert(binary_form=True))


def _links(provider: dict[str, Any] | None, method: str) -> list[dict[str, str]]:
    return list((provider or {}).get('methods', {}).get(method, {}).get('links') or [])


def _refused(what: str, provider: dict[str, Any] | None, method: str, text: str) -> dict[str, Any]:
    name = (provider or {}).get('name') or 'The mail server'
    links = _links(provider, method)
    if method == 'oauth_microsoft':
        message = f'Microsoft refused the sign-in for {what}. Connect the mailbox again in Settings.'
    elif method == 'bridge':
        message = f'Proton Mail Bridge refused the Bridge password for {what}. Copy it again from Bridge: it is the one Bridge made for mail programs, not your Proton password.'
    elif method == 'token':
        message = f'Proton refused the SMTP token for {what}. Check that the token was made for this exact email address.'
    elif provider:
        message = f'{name} refused the password for {what}. It wants an app password, not your normal one: create one with the link below and paste it again.'
    else:
        message = f'The server refused the password for {what}. Check it, and whether your provider wants an app password instead of your normal one.'
    return {'ok': False, 'kind': 'refused', 'message': message, 'links': links, 'detail': text}


def _words(problem: BaseException) -> str:
    if isinstance(problem, smtplib.SMTPResponseException):
        error = problem.smtp_error.decode('utf-8', 'replace') if isinstance(problem.smtp_error, bytes) else str(problem.smtp_error)
        return f'{problem.smtp_code} {error}'
    return str(problem)


def explain(problem: BaseException, what: str, provider: dict[str, Any] | None, method: str, where: str = '') -> dict[str, Any]:
    """One failure in plain words. `what` is "sending" or "reading", `where` the server's address."""
    text = ' '.join(_words(problem).split())[:200]
    lowered = text.lower()
    if isinstance(problem, outbound.PinChanged):
        return {'ok': False, 'kind': 'pin_changed', 'message': str(problem), 'links': [], 'fingerprint': problem.fingerprint}
    if isinstance(problem, core_errors.Oops):
        return {'ok': False, 'kind': 'setup', 'message': str(problem), 'links': _links(provider, method)}
    if isinstance(problem, smtplib.SMTPAuthenticationError) or isinstance(problem, smtplib.SMTPResponseException) and problem.smtp_code in (530, 534, 535):
        if any(mark in lowered for mark in DISABLED_SMTP):
            return {'ok': False, 'kind': 'smtp_disabled', 'links': _links(provider, method), 'detail': text,
                    'message': 'Microsoft says authenticated SMTP is switched off for this mailbox (5.7.139), so no other program can send from it, '
                               'however it signs in. Nothing is wrong with the connection. Send the letters by hand from the Outbox, or, if Outlook.com\'s '
                               'settings offer to turn on authenticated SMTP for this account, switch it on and test again.'}
        return _refused(what, provider, method, text)
    if isinstance(problem, imaplib.IMAP4.error):
        if any(mark in lowered for mark in ('authenticationfailed', 'login failed', 'invalid credentials', 'authentication failed', 'application-specific')):
            return _refused(what, provider, method, text)
        return {'ok': False, 'kind': 'imap_off', 'links': _links(provider, method), 'detail': text,
                'message': 'The reading server said no. Reading mail (IMAP) may be switched off in your email settings; turn it on and test again.'}
    if isinstance(problem, ssl.SSLCertVerificationError):
        return {'ok': False, 'kind': 'certificate', 'links': [], 'detail': text,
                'message': f'The certificate of {where or "the mail server"} could not be verified, so nothing was sent to it. Check the server name and port.'}
    if isinstance(problem, (smtplib.SMTPException, OSError)):
        return {'ok': False, 'kind': 'unreachable', 'links': [], 'detail': text,
                'message': f'Could not connect to {where or "the mail server"} ({text or type(problem).__name__}). Check the server name and port, and that nothing blocks the connection.'}
    raise problem


def graph_explain(problem: BaseException, what: str, provider: dict[str, Any] | None, method: str) -> dict[str, Any]:
    """Microsoft Graph's refusals, for an Outlook.com mailbox, in plain words."""
    links = _links(provider, method)
    if isinstance(problem, graph.GraphError):
        detail = str(problem)
        if problem.code == 'MailboxNotEnabledForRESTAPI':
            return {'ok': False, 'kind': 'graph_off', 'links': links, 'detail': detail,
                    'message': 'Microsoft does not let apps use this mailbox through Graph. Letters can still be sent by hand from the Outbox, and replies pasted on each request.'}
        if problem.status == 401:
            return {'ok': False, 'kind': 'refused', 'links': links, 'detail': detail,
                    'message': 'Microsoft refused the saved sign-in. Connect the mailbox again.'}
        if problem.status == 403 and what == 'reading':
            return {'ok': False, 'kind': 'no_reading', 'links': links, 'detail': detail,
                    'message': 'Reading was not approved for this mailbox. Tick "Also let brokerbane read replies in this mailbox" and connect again.'}
        return {'ok': False, 'kind': 'refused', 'links': links, 'detail': detail, 'message': f'Microsoft said no ({problem.code}: {problem.message[:160]}).'}
    if isinstance(problem, core_errors.Oops):
        return {'ok': False, 'kind': 'setup', 'message': str(problem), 'links': links}
    return {'ok': False, 'kind': 'unreachable', 'links': [], 'detail': str(problem),
            'message': "Microsoft Graph could not be reached. Check this computer's connection and try again."}


def graph_check(profile: dict[str, Any], provider: dict[str, Any] | None, method: str, inbox: bool) -> dict[str, Any]:
    """The connection test for a mailbox that goes through Microsoft Graph: who signed in (for sending), and the Inbox
    (for reading). Nothing is sent and no message is read."""
    steps: list[dict[str, Any]] = []
    try:
        outbound.check_sign_in(profile)
        token = core_context.oauth_token() or ''
        with graph.client() as http:
            account = graph.me(token, http)
            mine = account and account.lower() == str(profile.get('email') or '').lower()
            steps.append({'what': 'sending', 'ok': True, 'account': account, 'message': f'Signed in to Microsoft as {account or "an account with no address"}. Nothing was sent.'
                          + ('' if mine else f' Letters go out from that account, not {profile.get("email")}.')})
            if inbox:
                try:
                    graph.call(http, token, 'GET', '/me/mailFolders/inbox?$select=id')
                    steps.append({'what': 'reading', 'ok': True, 'message': 'Opened the Inbox through Microsoft Graph. Nothing was read or changed.'})
                except (graph.GraphError, OSError) as problem:
                    steps.append({'what': 'reading', **graph_explain(problem, 'reading', provider, method)})
    except (graph.GraphError, OSError, core_errors.Oops) as problem:
        steps.append({'what': 'sending', **graph_explain(problem, 'sending', provider, method)})
    failure = next((step for step in steps if not step['ok']), None)
    if failure:
        return {**{k: v for k, v in failure.items() if k != 'what'}, 'steps': steps}
    return {'ok': True, 'kind': 'ok', 'message': ' '.join(step['message'] for step in steps), 'links': [], 'steps': steps}


def check(profile: dict[str, Any], *, provider_id: str | None, method: str, inbox: bool = False, places: dict[str, str] | None = None,
          imap_connect: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Sign in, nothing more. Must run inside the person's core context (the gateway's `run`), which carries the
    credential and the servers."""
    provider = mailboxes.get(provider_id) or mailboxes.for_email(profile['email'])
    if method == 'manual':
        note = ((provider or {}).get('methods', {}).get('manual') or {}).get('note') or 'This mailbox is used by hand: there is nothing to sign in to.'
        return {'ok': False, 'kind': 'manual', 'message': note, 'links': [], 'steps': []}
    if core_context.graph():
        return graph_check(profile, provider, method, inbox)
    steps: list[dict[str, Any]] = []
    jobs: list[tuple[str, Callable[[], Any]]] = [('sending', lambda: outbound.smtp_check(profile))]
    if inbox:
        jobs.append(('reading', lambda: inbound.imap_check(profile, None, imap_connect)))
    for what, job in jobs:
        try:
            job()
            steps.append({'what': what, 'ok': True, 'message': f'Signed in to the {what} server. ' + ('Nothing was sent.' if what == 'sending' else 'Nothing was read or changed.')})
        except (core_errors.Oops, smtplib.SMTPException, imaplib.IMAP4.error, ssl.SSLError, OSError) as problem:
            steps.append({'what': what, **explain(problem, what, provider, method, (places or {}).get(what, ''))})
            break
    failure = next((step for step in steps if not step['ok']), None)
    if failure:
        return {**{k: v for k, v in failure.items() if k != 'what'}, 'steps': steps}
    return {'ok': True, 'kind': 'ok', 'message': ' '.join(step['message'] for step in steps), 'links': [], 'steps': steps}
