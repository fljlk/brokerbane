"""Microsoft Graph for Outlook.com, Hotmail and Live mailboxes: sending and reading without SMTP or IMAP.

Microsoft refuses IMAP to signed-in apps for some personal mailboxes ("User is authenticated but not connected") and
switches authenticated SMTP off on others; Graph works for both. The core keeps talking to a mailbox and a sending
server: `GraphMailbox` answers the few imaplib calls the reply matching makes, and `GraphSender` the one smtplib call
sending makes, so the matching, bounce handling and pacing stay exactly as they are.

Reading only looks: every request is a GET, and fetching a message's source does not mark it read.
"""
from __future__ import annotations

import base64
import email.header
import email.utils
import imaplib
import smtplib
import time
from datetime import UTC, datetime
from typing import Any

import httpx

GRAPH = 'https://graph.microsoft.com/v1.0'
TIMEOUT = 30.0
TRANSPORT: httpx.BaseTransport | None = None  # tests put a fake Graph here
PAGE = 200
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
# Graph's answers for a recipient that does not exist: a bounce, not a reason to stop
DEAD_ADDRESS = ('ErrorInvalidRecipients', 'ErrorRecipientNotFound', 'ErrorInvalidRecipient', 'InvalidRecipients')


class GraphError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f'{status} {code}: {message}')
        self.status, self.code, self.message = status, code, message


def client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, transport=TRANSPORT)


def call(http: httpx.Client, token: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
    """One request to Graph. A refusal raises GraphError with Graph's own code; no answer at all raises OSError."""
    url = path if path.startswith('https://') else GRAPH + path
    headers = {'Authorization': 'Bearer ' + token, **kwargs.pop('headers', {})}
    try:
        response = http.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as problem:
        raise OSError(f'Microsoft Graph could not be reached ({str(problem)[:120]})') from None
    if response.status_code >= 400:
        try:
            error = response.json().get('error') or {}
        except ValueError:
            error = {}
        raise GraphError(response.status_code, str(error.get('code') or 'Error'), str(error.get('message') or response.reason_phrase)[:300])
    return response


def me(token: str, http: httpx.Client | None = None) -> str | None:
    """The address of the account the token belongs to."""
    own = http is None
    http = http or client()
    try:
        body = call(http, token, 'GET', '/me?$select=mail,userPrincipalName').json()
    finally:
        if own:
            http.close()
    return str(body.get('mail') or body.get('userPrincipalName') or '') or None


def _internaldate(stamp: str) -> str:
    moment = datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone(UTC)
    return f'{moment.day:02d}-{MONTHS[moment.month - 1]}-{moment.year} {moment:%H:%M:%S} +0000'


def _headers(message: dict[str, Any]) -> bytes:
    """The three header lines the matching asks for, rebuilt from Graph's fields as a mail server would send them."""
    sender = (message.get('from') or {}).get('emailAddress') or {}
    lines = [
        'From: ' + email.utils.formataddr((str(sender.get('name') or ''), str(sender.get('address') or '')), charset='utf-8'),
        'Subject: ' + email.header.Header(str(message.get('subject') or ''), 'utf-8').encode(),
        'Message-ID: ' + str(message.get('internetMessageId') or '').replace('\r', '').replace('\n', ''),
    ]
    return ('\r\n'.join(lines) + '\r\n\r\n').encode('ascii', 'replace')


def _since(day: str) -> str:
    return datetime.fromtimestamp(time.mktime(time.strptime(day, '%d-%b-%Y')), UTC).strftime('%Y-%m-%dT00:00:00Z')


def _numbers(spec: bytes | str) -> list[int]:
    text = spec.decode('ascii') if isinstance(spec, bytes) else str(spec)
    return [int(part) for part in text.split(',') if part.strip()]


class GraphMailbox:
    """A mailbox read through Graph that answers like imaplib's, for the calls inbound.inbox and imap_check make."""

    def __init__(self, token: str, http: httpx.Client | None = None):
        self.token, self._own = token, http is None
        self.http = http or client()
        self.folder: str | None = None
        self.messages: list[dict[str, Any]] = []

    def __enter__(self) -> GraphMailbox:
        return self

    def __exit__(self, *_: Any) -> None:
        if self._own:
            self.http.close()

    def _get(self, path: str) -> httpx.Response:
        try:
            return call(self.http, self.token, 'GET', path)
        except GraphError as problem:
            raise imaplib.IMAP4.error(str(problem)) from None

    def _find(self, name: str) -> str | None:
        if name.upper() == 'INBOX':
            try:
                return str(call(self.http, self.token, 'GET', '/me/mailFolders/inbox?$select=id').json()['id'])
            except GraphError as problem:
                if problem.status == 404:
                    return None
                raise imaplib.IMAP4.error(str(problem)) from None
        wanted = name.casefold()
        for path in (f'/me/mailFolders?$top={PAGE}&$select=id,displayName', f'/me/mailFolders/inbox/childFolders?$top={PAGE}&$select=id,displayName'):
            for folder in self._get(path).json().get('value', []):
                if str(folder.get('displayName') or '').casefold() == wanted:
                    return str(folder['id'])
        return None

    def select(self, mailbox: str = 'INBOX', readonly: bool = True) -> tuple[str, list[bytes]]:
        name = str(mailbox)
        if len(name) > 1 and name[0] == name[-1] == '"':  # quoted as IMAP wants it on the wire
            name = name[1:-1].replace('\\"', '"').replace('\\\\', '\\')
        self.folder, self.messages = self._find(name), []
        return ('OK', [b'0']) if self.folder else ('NO', [b'[NONEXISTENT] No such folder'])

    def search(self, charset: Any, *criteria: str) -> tuple[str, list[bytes]]:
        if self.folder is None:
            raise imaplib.IMAP4.error('No folder selected')
        query = f'$select=id,receivedDateTime,subject,from,internetMessageId&$top={PAGE}&$orderby=receivedDateTime asc'
        if len(criteria) >= 2 and str(criteria[0]).upper() == 'SINCE':
            query += f'&$filter=receivedDateTime ge {_since(str(criteria[1]))}'
        url: str | None = f'/me/mailFolders/{self.folder}/messages?{query}'
        self.messages = []
        while url:
            body = self._get(url).json()
            self.messages.extend(body.get('value', []))
            url = body.get('@odata.nextLink')
        return 'OK', [' '.join(str(n) for n in range(1, len(self.messages) + 1)).encode('ascii')]

    def fetch(self, message_set: bytes | str, parts: str) -> tuple[str, list[Any]]:
        out: list[Any] = []
        for number in _numbers(message_set):
            if not 1 <= number <= len(self.messages):
                continue
            message = self.messages[number - 1]
            if 'HEADER.FIELDS' in parts.upper():
                head = _headers(message)
                stamp = _internaldate(str(message.get('receivedDateTime') or '1970-01-01T00:00:00Z'))
                out += [(f'{number} (INTERNALDATE "{stamp}" BODY[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)] {{{len(head)}}}'.encode('ascii'), head), b')']
            else:
                raw = self._get(f'/me/messages/{message["id"]}/$value').content
                out += [(f'{number} (BODY[] {{{len(raw)}}}'.encode('ascii'), raw), b')']
        return 'OK', out


class GraphSender:
    """Sends the letter as written (its MIME source) through Graph, refusing the way an SMTP server would."""

    def __init__(self, token: str, http: httpx.Client | None = None):
        self.token, self._own = token, http is None
        self.http = http or client()

    def __enter__(self) -> GraphSender:
        return self

    def __exit__(self, *_: Any) -> None:
        if self._own:
            self.http.close()

    def send_message(self, message: Any) -> dict[str, Any]:
        raw = bytes(message)
        try:
            call(self.http, self.token, 'POST', '/me/sendMail', content=base64.b64encode(raw), headers={'Content-Type': 'text/plain'})
        except GraphError as problem:
            text = str(problem)
            if problem.code in DEAD_ADDRESS:
                raise smtplib.SMTPRecipientsRefused({str(message['To']): (550, text.encode('utf-8'))}) from None
            if problem.status == 401:
                raise smtplib.SMTPAuthenticationError(535, text.encode('utf-8')) from None
            raise smtplib.SMTPDataError(451 if problem.status == 429 else 554, text.encode('utf-8')) from None
        return {}
