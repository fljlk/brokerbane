"""A scripted language model: it replays the completions a test gives it and records what it was sent."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from brokerbane.llm import Completion, ProviderError, TestResult, ToolCall


def call(name: str, args: dict[str, Any] | None = None, ident: str | None = None) -> ToolCall:
    return ToolCall(id=ident or 'call_' + name, name=name, arguments=dict(args or {}), raw_arguments=json.dumps(args or {}))


def say(text: str) -> Completion:
    return Completion(text=text, tool_calls=[], stop_reason='end_turn')


def use(*calls: ToolCall, text: str | None = None) -> Completion:
    return Completion(text=text, tool_calls=list(calls), stop_reason='tool_use')


class ScriptedProvider:
    def __init__(self, script: list[Any] | None = None):
        self.script = list(script or [])
        self.seen: list[list[dict[str, Any]]] = []
        self.budgets: list[int] = []

    async def complete(self, messages, tools, *, max_tokens: int = 2048) -> Completion:
        self.seen.append(messages)
        self.budgets.append(max_tokens)
        if not self.script:
            return say('Done.')
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        if step == 'hang':
            await asyncio.sleep(3600)
        return step

    async def test(self) -> TestResult:
        return TestResult(ok=True, kind='ok', message='Connected.')


def timeout() -> ProviderError:
    return ProviderError('timeout', 'The model did not answer in time.')


# --- a stand-in mailbox server for inbox tracking ---------------------------------------------------------------

def raw_mail(sender: str, subject: str, body: str, ident: str):
    import email.message

    message = email.message.EmailMessage()
    message['From'], message['Subject'], message['Message-ID'] = sender, subject, ident
    message.set_content(body)
    return bytes(message)


class FakeImap:
    """An IMAP server with named folders of raw messages. It records every call, has no way to store, copy, expunge or
    create (calling one fails the test), and answers NO to selecting a folder it does not have, as a real server does."""

    def __init__(self, folders: dict[str, dict[bytes, bytes]], password: str = 'app-password-for-test'):
        self.folders, self.password, self.calls = folders, password, []

    @property
    def selected(self) -> list[tuple[str, bool]]:
        return [(call[1], call[2]) for call in self.calls if call[0] == 'select']

    def connect(self):
        import imaplib
        import re
        import time

        server = self

        class Mailbox:
            def __init__(self, host, ssl_context=None):
                server.calls.append(('connect', host))
                self.folder = None

            def __enter__(self):
                return self

            def __exit__(self, *problem):
                return False

            def login(self, user, password):
                server.calls.append(('login', user, password))
                if password != server.password:
                    raise imaplib.IMAP4.error('AUTHENTICATIONFAILED')

            def select(self, folder, readonly=False):
                name = folder.strip('"')
                server.calls.append(('select', name, readonly))
                if name not in server.folders:
                    return 'NO', [b'[NONEXISTENT] Unknown Mailbox']
                self.folder = name
                return 'OK', [str(len(server.folders[name])).encode()]

            def search(self, charset, *criteria):
                server.calls.append(('search',) + criteria)
                return 'OK', [b' '.join(sorted(server.folders[self.folder]))]

            def fetch(self, number, what):
                server.calls.append(('fetch', what))
                box = server.folders[self.folder]
                if what.startswith('(INTERNALDATE'):
                    items = []
                    for one in number.split(b','):
                        head = re.split(rb'\r?\n\r?\n', box[one], maxsplit=1)[0] + b'\r\n\r\n'
                        stamp = imaplib.Time2Internaldate(time.time()).encode()
                        items += [(one + b' (INTERNALDATE ' + stamp + b' BODY[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)] {' + str(len(head)).encode() + b'}', head), b')']
                    return 'OK', items
                return 'OK', [(b'x', box[number]), b')']

        return Mailbox
