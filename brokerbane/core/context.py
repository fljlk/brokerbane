"""Who an operation runs for: their folder, their mailbox settings and their re-request interval.

brokerbane's service enters a context for every operation, so one process can act for several people and no
mailbox password ever goes into the process environment. Outside a context (the core's own command line and
MCP server), every value falls back to the environment variables upstream documents, so those behave as before.
"""
from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Mail:
    password: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_user: str | None = None
    smtp_ssl: bool | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    imap_security: str | None = None  # 'ssl' (the default) or 'starttls'
    provider: str | None = None       # a catalogue provider the person chose, when the domain does not say
    method: str | None = None         # the sign-in method the person chose (see brokerbane/mailboxes.py)
    oauth_token: str | Callable[[], str | None] | None = None  # a Microsoft access token, or a function that fetches one
    pinned: bool = False              # the server's own certificate is trusted by fingerprint (Proton Bridge)
    tls_pin: str | None = None        # SHA-256 of that certificate, lower-case hex
    folders: tuple[str, ...] | None = None  # the mail folders replies are read from (None: INBOX, as the command line does)
    reply_plus: bool = False          # letters carry a Reply-To of the sender's address with +brokerbane added (where the provider allows it)
    read_as: str | None = None        # read replies from this other mailbox (a forwarding mailbox) instead of the sender's own
    graph: bool = False               # send and read through Microsoft Graph with oauth_token instead of SMTP and IMAP (Outlook.com)


@dataclass(frozen=True)
class Context:
    home: Path
    mail: Mail = field(default_factory=Mail)
    again_days: int | None = None  # None: the core's default
    service: bool = True           # messages point to brokerbane's Settings rather than to environment variables
    # The reply classifier the service linked (brokerbane/classifier.py), or None: called with (reply text, profile), it
    # returns {'kind', 'confidence', 'problem'}; its `mode` says whether it reads only what the rules call unclear.
    classifier: Callable[[str, dict], dict] | None = None


_current: ContextVar[Context | None] = ContextVar('brokerbane_core_context', default=None)


def current() -> Context | None:
    return _current.get()


@contextlib.contextmanager
def use(context: Context):
    token = _current.set(context)
    try:
        yield context
    finally:
        _current.reset(token)


def _env(name: str) -> str | None:
    return os.environ.get(name) or None


def home() -> tuple[Path, bool]:
    """The folder, and whether it was named for us (a context or FDB_HOME) rather than the default."""
    context = current()
    if context is not None:
        return Path(context.home), True
    named = _env('FDB_HOME')
    return (Path(named), True) if named else (Path.home() / '.fuck_data_brokers', False)


def password() -> str | None:
    context = current()
    if context is None:
        return _env('FDB_SMTP_PASS')
    value = context.mail.password
    return value() if callable(value) else value  # the service passes a getter, so the vault is opened only when needed


def smtp_host() -> str | None:
    context = current()
    return context.mail.smtp_host if context is not None else _env('FDB_SMTP_HOST')


def set_smtp_host(host: str) -> None:
    """The command line asks for an unknown sending server once per run; outside a context it is kept the upstream way."""
    if current() is None:
        os.environ['FDB_SMTP_HOST'] = host


def smtp_port(default: int = 587) -> int:
    context = current()
    value = context.mail.smtp_port if context is not None else _env('FDB_SMTP_PORT')
    return int(value or default)


def smtp_ssl() -> bool:
    context = current()
    return bool(context.mail.smtp_ssl) if context is not None else _env('FDB_SMTP_SSL') == '1'


def smtp_user() -> str | None:
    context = current()
    return context.mail.smtp_user if context is not None else _env('FDB_SMTP_USER')


def imap_host() -> str | None:
    context = current()
    return context.mail.imap_host if context is not None else _env('FDB_IMAP_HOST')


def imap_port() -> int | None:
    context = current()
    return context.mail.imap_port if context is not None else None


def imap_security() -> str | None:
    context = current()
    return context.mail.imap_security if context is not None else None


def provider() -> str | None:
    context = current()
    return context.mail.provider if context is not None else None


def method() -> str | None:
    context = current()
    return context.mail.method if context is not None else None


def oauth_token() -> str | None:
    """The Microsoft access token, when this person signs in that way. Fetching it may renew it, so ask only when signing in."""
    context = current()
    token = context.mail.oauth_token if context is not None else None
    return token() if callable(token) else token


def pinned() -> bool:
    context = current()
    return bool(context is not None and context.mail.pinned)


def tls_pin() -> str | None:
    context = current()
    return context.mail.tls_pin if context is not None else None


def folders() -> tuple[str, ...]:
    """The folders replies are read from: the ones chosen for inbox tracking in the service, INBOX on the command line."""
    context = current()
    chosen = context.mail.folders if context is not None else None
    return tuple(chosen) if chosen else ('INBOX',)


def reply_plus() -> bool:
    context = current()
    return bool(context is not None and context.mail.reply_plus)


def graph() -> bool:
    """Whether this mailbox sends and reads through Microsoft Graph (brokerbane/graph.py) instead of SMTP and IMAP."""
    context = current()
    return bool(context.mail.graph) if context is not None else False


def read_as() -> str | None:
    context = current()
    return context.mail.read_as if context is not None else None


def classifier() -> Callable[[str, dict], dict] | None:
    """The reply classifier, when the service linked one; never outside a context (the core's own command line)."""
    context = current()
    return context.classifier if context is not None else None


def again_days(default: int) -> int:
    context = current()
    return context.again_days if context is not None and context.again_days is not None else default


def credential() -> bool:
    """Whether there is anything to sign in with: a password (app password, Bridge password or token) or a Microsoft access token."""
    return bool(password() or oauth_token())


CREDENTIALS = {'oauth_microsoft': 'the Microsoft sign-in, which only the person can approve', 'bridge': 'the Proton Bridge password, which only the person can copy from Bridge',
               'token': 'the Proton SMTP token, which only the person can create'}


def effective_method() -> str | None:
    """The sign-in method chosen in Settings, or the one the person's provider uses when nothing was chosen yet."""
    if method():
        return method()
    from .. import mailboxes
    from . import storage
    return mailboxes.servers((storage.load().get('profile') or {}).get('email'), provider()).get('method')


def password_needed(doing: str) -> str:
    """How to give the tool a mailbox app password, worded for where it runs."""
    context = current()
    if context is not None and context.service:
        if effective_method() == 'manual':
            return doing + ' is not possible for this mailbox: its provider lets no other program sign in, so its letters are sent by hand.'
        return doing + ' needs ' + CREDENTIALS.get(effective_method(), 'the mailbox app password, which only the person can create') + '. Add it in Settings (mailbox).'
    return doing + ' needs FDB_SMTP_PASS set to an app password, which only the person can create.'


def send_page_hint(path: str) -> str:
    """Where the person sends letters by hand: the Outbox in the service, the send page file on the command line."""
    context = current()
    if context is not None and context.service:
        return 'the Outbox, where each letter has a send-by-hand button'
    return 'the send page: ' + path
