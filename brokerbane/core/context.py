"""Who an operation runs for: their folder, their mailbox settings and their re-request interval.

brokerbane's service enters a context for every operation, so one process can act for several people and no
mailbox password ever goes into the process environment. Outside a context (the core's own command line and
MCP server), every value falls back to the environment variables upstream documents, so those behave as before.
"""
from __future__ import annotations

import contextlib
import os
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


@dataclass(frozen=True)
class Context:
    home: Path
    mail: Mail = field(default_factory=Mail)
    again_days: int | None = None  # None: the core's default
    service: bool = True           # messages point to brokerbane's Settings rather than to environment variables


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
    return context.mail.password if context is not None else _env('FDB_SMTP_PASS')


def smtp_host() -> str | None:
    context = current()
    return context.mail.smtp_host if context is not None else _env('FDB_SMTP_HOST')


def set_smtp_host(host: str) -> None:
    """The command line asks for an unknown sending server once per run; outside a context it is kept the upstream way."""
    if current() is None:
        os.environ['FDB_SMTP_HOST'] = host


def smtp_port() -> int:
    context = current()
    value = context.mail.smtp_port if context is not None else _env('FDB_SMTP_PORT')
    return int(value or 587)


def smtp_ssl() -> bool:
    context = current()
    return bool(context.mail.smtp_ssl) if context is not None else _env('FDB_SMTP_SSL') == '1'


def smtp_user() -> str | None:
    context = current()
    return context.mail.smtp_user if context is not None else _env('FDB_SMTP_USER')


def imap_host() -> str | None:
    context = current()
    return context.mail.imap_host if context is not None else _env('FDB_IMAP_HOST')


def again_days(default: int) -> int:
    context = current()
    return context.again_days if context is not None and context.again_days is not None else default


def password_needed(doing: str) -> str:
    """How to give the tool a mailbox app password, worded for where it runs."""
    context = current()
    if context is not None and context.service:
        return doing + ' needs the mailbox app password, which only the person can create. Add it in Settings (mailbox).'
    return doing + ' needs FDB_SMTP_PASS set to an app password, which only the person can create.'


def send_page_hint(path: str) -> str:
    """Where the person sends letters by hand: the Outbox in the service, the send page file on the command line."""
    context = current()
    if context is not None and context.service:
        return 'the Outbox, where each letter has a send-by-hand button'
    return 'the send page: ' + path
