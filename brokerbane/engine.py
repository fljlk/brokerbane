"""The gateway between the service and the removal core.

Every operation runs for one person: under that person's lock, inside a core context naming their folder, their
mailbox settings and their re-request interval. After it, the journal records what changed. Nothing here puts a
secret in the process environment.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any, TypeVar

import anyio

from . import inbox, mailboxes, mailview, oauth
from .core import context as core_context
from .core import errors as core_errors
from .core import inbound, laws, mcp_server, pages, person, records, regions, roster, storage, tracker
from .db import Database
from .errors import Problem
from .journal import Journal
from .monitoring import BUCKET_LABEL, again_days, bucket, latest_requests, next_request_at, state_words
from .pacing import Pacing
from .people import People
from .vault import SecretStore

T = TypeVar('T')
OPEN_STATES = ('sent', 'acknowledged', 'answered')
MAIL_KEYS = ('smtp_host', 'smtp_port', 'smtp_user', 'smtp_ssl', 'imap_host', 'imap_port', 'imap_security', 'provider', 'method')


class EngineGateway:
    def __init__(self, db: Database, people: People, vault: SecretStore, journal: Journal | None = None,
                 env_mail: dict[str, Any] | None = None, mail_auth: oauth.MicrosoftAuth | None = None):
        self.db = db
        self.people = people
        self.vault = vault
        self.journal = journal or Journal(db)
        self.env_mail = {key: value for key, value in (env_mail or {}).items() if value not in (None, '')}
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self.mail_auth = mail_auth or oauth.MicrosoftAuth(db, vault)  # Microsoft sign-in for Outlook.com
        self.mail_creds = mailboxes.Credentials(db, vault, self.mail_auth)  # the credential each sign-in method signs in with
        self.pacing = Pacing(db, self)  # the sending limits of each person's mailbox
        self.classifier: Callable[[], Any] | None = None  # makes the reply classifier hook for one operation (services.py)

    # running operations
    def _lock(self, person_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(person_id, threading.Lock())

    def mail_settings(self, person_id: str) -> dict[str, Any]:
        saved = dict(self.db.get_setting('mail:' + person_id, {}) or {})
        first = self.people.first()
        if first is not None and first.id == person_id:
            saved.update(self.env_mail)  # environment overrides belong to the first person, like FDB_SMTP_PASS
        return {key: saved.get(key) for key in MAIL_KEYS}

    def _mailbox_password(self, person_id: str) -> Any:
        """Read from the vault only at the moment the core needs it, so work that sends nothing runs while the vault is
        locked. Hands-off mode means no credential is ever handed over."""
        if self.handsoff(person_id):
            return None
        return lambda: self.vault.smtp_password(person_id)

    # hands-off mode: no mailbox credential is stored, sending is by hand
    def handsoff(self, person_id: str) -> bool:
        return bool(self.db.get_setting('handsoff:' + person_id))

    def set_handsoff(self, person_id: str, on: bool) -> None:
        self.people.require(person_id)
        self.db.set_setting('handsoff:' + person_id, bool(on))
        if on:
            self.vault.forget_person(person_id, keep=(inbox.FORWARD_KEY,))  # a forwarding mailbox for replies is not the sender's credential

    def mailbox_address(self, person_id: str) -> str:
        """The address letters are sent from, which names the mailbox for the sending limits. Empty before the profile is saved."""
        return str((self.profile(person_id) or {}).get('email') or '').strip().lower()

    def can_send(self, person_id: str) -> bool:
        """Whether letters can go out from here for this person: a credential exists and hands-off mode is off."""
        method = self.mail_settings(person_id).get('method')
        if self.handsoff(person_id):
            return False
        return self.mail_creds.can_send(person_id, method)

    def context_for(self, person_id: str, *, reading: bool = False) -> core_context.Context:
        """The core context for one person. `reading` is for reading replies: with a forwarding mailbox set, it signs in to
        that mailbox (its own address, servers and credential) instead of the one letters are sent from."""
        found = self.people.require(person_id)
        mail = self.mail_settings(person_id)
        port = mail.get('smtp_port')
        tracking = inbox.settings(self.db, person_id)
        extra: dict[str, Any] = {}
        forward = inbox.forwarding(self.db, person_id) if reading else None
        if forward:
            extra = {'password': lambda: self.vault.get(inbox.FORWARD_KEY + person_id), 'oauth_token': None, 'provider': forward['provider'], 'method': 'app_password',
                     'imap_host': forward['imap_host'], 'imap_port': forward['imap_port'], 'imap_security': forward['imap_security'], 'smtp_host': None,
                     'smtp_port': None, 'smtp_user': None, 'smtp_ssl': False, 'pinned': False, 'tls_pin': None, 'read_as': forward['address'], 'graph': False}
        return core_context.Context(
            home=self.people.engine_home(person_id),
            mail=core_context.Mail(**{
                'password': self._mailbox_password(person_id), **({} if self.handsoff(person_id) else self.mail_creds.for_core(person_id, mail.get('method'))),
                'provider': mail.get('provider') or None, 'method': mail.get('method') or None, 'imap_port': int(mail['imap_port']) if mail.get('imap_port') else None,
                'imap_security': mail.get('imap_security') or None, 'smtp_host': mail.get('smtp_host') or None,
                'smtp_port': int(port) if port else None, 'smtp_user': mail.get('smtp_user') or None,
                'smtp_ssl': bool(mail.get('smtp_ssl')), 'imap_host': mail.get('imap_host') or None,
                'folders': tuple(tracking['folders']), 'reply_plus': tracking['plus'], **extra}),
            again_days=again_days(found.monitoring, found.reinterval_days),
            classifier=self.classifier() if self.classifier else None,
        )

    def run(self, person_id: str, fn: Callable[[], T], *, record: bool = True, reading: bool = False) -> T:
        """Run `fn` for one person and journal what it changed. Core errors become plain `Problem`s, secrets redacted."""
        ctx = self.context_for(person_id, reading=reading)
        with self._lock(person_id), core_context.use(ctx), self.people.broker_list.serving():
            try:
                self.people.broker_list.sync()  # the instance's broker list, merged into this person's copy
                result = fn()
            except core_errors.Oops as problem:
                raise Problem(self.vault.redact(str(problem))) from None
            finally:
                if record:
                    try:
                        self.journal.record(person_id, storage.load())
                    except core_errors.Oops:
                        pass  # a damaged state file is reported by the operation itself
        return self.vault.redact(result)

    async def arun(self, person_id: str, fn: Callable[[], T], *, record: bool = True) -> T:
        return await anyio.to_thread.run_sync(lambda: self.run(person_id, fn, record=record))

    def call_tool(self, person_id: str, name: str, args: dict[str, Any] | None = None) -> Any:
        if name not in {tool[0] for tool in mcp_server.TOOLS}:
            raise Problem('Unknown tool: ' + str(name))
        reading = name == 'fdb_check_inbox' or (name == 'fdb_routine' and str((args or {}).get('read_inbox', '')).strip().lower() in ('yes', 'true', '1'))
        return self.run(person_id, lambda: mcp_server.call_tool(name, dict(args or {})), reading=reading)

    def send_one(self, person_id: str, key: str) -> list[str]:
        """Send exactly one waiting letter (named as the outbox names it) on its own connection: the paced job's step."""
        def work() -> list[str]:
            with storage.one_at_a_time():
                state = storage.load()
                if not core_context.credential():
                    raise core_errors.Oops(core_context.password_needed('Sending from here'))
                done = tracker.send_all(state, only={key}, count=1)
                storage.save(state)
                return done
        return self.run(person_id, work)

    async def acall_tool(self, person_id: str, name: str, args: dict[str, Any] | None = None) -> Any:
        return await anyio.to_thread.run_sync(lambda: self.call_tool(person_id, name, args))

    def reconcile_all(self) -> None:
        """On start: journal anything changed outside the service (the core's CLI) since the last snapshot."""
        for found in self.people.list():
            with self._lock(found.id), core_context.use(self.context_for(found.id)):
                try:
                    self.journal.record(found.id, storage.load(), late=True)
                except core_errors.Oops:
                    continue

    # read-only views
    def state(self, person_id: str) -> dict[str, Any]:
        return self.run(person_id, storage.load, record=False)

    def mail(self, person_id: str, ref: str, ident: str) -> dict[str, Any]:
        """A reply kept for this request, made safe to show (mailview)."""
        request = self.state(person_id)['requests'].get(ref)
        if request is None or ident not in request.get('mails', []):
            raise Problem('No such reply for this request.', status=404)
        raw = self.run(person_id, lambda: inbound.kept_mail(ident), record=False)
        if raw is None:
            raise Problem('That reply is no longer kept.', status=404)
        return {'id': ident, **mailview.render(raw)}

    def profile(self, person_id: str) -> dict[str, Any] | None:
        return self.state(person_id).get('profile')

    def places(self) -> list[dict[str, str]]:
        return [{'key': key, 'label': value[0], 'law': value[1]} for key, value in laws.PLACES.items()]

    def status(self, person_id: str) -> dict[str, Any]:
        state = self.state(person_id)
        found = self.people.require(person_id)
        summary = tracker.status(state)
        latest = latest_requests(state)
        dates = [next_request_at(r.get('state'), self._answered_at(person_id, r), r.get('sent_at'), found.monitoring, found.reinterval_days)
                 for r in latest.values()]
        summary.update({
            'profile_set': bool(state.get('profile')),
            'letters_waiting': len(records.unsent(state)),
            'forms_waiting': sum(1 for r in state['requests'].values() if records.form_waiting(r)),
            'sent_total': sum(1 for r in state['requests'].values() if r.get('sent_at')),
            'next_request_at': min([d for d in dates if d], default=None),
        })
        return summary

    def _answered_at(self, person_id: str, request: dict[str, Any]) -> int | None:
        if request.get('state') not in ('done', 'no_record'):
            return None
        return self.journal.last_state_change(person_id, request['ref'], ('done', 'no_record'))

    def _row(self, person_id: str, state: dict[str, Any], request: dict[str, Any], monitoring: bool, interval: int) -> dict[str, Any]:
        broker = state['brokers'].get(request['broker'], {})
        answered = self._answered_at(person_id, request)
        now = int(time.time())
        last = self.db.scalar('SELECT MAX(at) FROM request_events WHERE person_id = ? AND ref = ?', (person_id, request['ref']))
        return {
            'ref': request['ref'], 'broker_key': request['broker'], 'broker': broker.get('name', request['broker']),
            'to': broker.get('email', ''), 'state': request['state'], 'state_words': state_words(request['state']),
            'bucket': bucket(request['state'], monitoring), 'bucket_label': BUCKET_LABEL[bucket(request['state'], monitoring)],
            'sent_at': request.get('sent_at') or None, 'due_at': request.get('due_at') or None,
            'overdue': request['state'] in OPEN_STATES and bool(request.get('due_at')) and request['due_at'] < now,
            'via': request.get('via', 'email'), 'law': request.get('law'), 'law_name': laws.LAW_NAME.get(request.get('law'), request.get('law') or ''), 'last_update': last,
            'next_request_at': next_request_at(request['state'], answered, request.get('sent_at'), monitoring, interval),
        }

    def requests(self, person_id: str, *, bucket_filter: str | None = None, overdue: bool = False, q: str = '',
                 latest_only: bool = False) -> list[dict[str, Any]]:
        state = self.state(person_id)
        found = self.people.require(person_id)
        source = latest_requests(state).values() if latest_only else state['requests'].values()
        rows = [self._row(person_id, state, r, found.monitoring, found.reinterval_days) for r in source]
        want = str(q or '').strip().lower()
        rows = [row for row in rows if (not bucket_filter or row['bucket'] == bucket_filter) and (not overdue or row['overdue'])
                and (not want or want in row['broker'].lower() or want in row['ref'])]
        rows.sort(key=lambda row: (row['last_update'] or 0, row['ref']), reverse=True)
        return rows

    def request(self, person_id: str, ref: str) -> dict[str, Any]:
        state = self.state(person_id)
        request = state['requests'].get(ref)
        if request is None:
            raise Problem('No request with reference ' + str(ref) + '.', status=404)
        found = self.people.require(person_id)
        row = self._row(person_id, state, request, found.monitoring, found.reinterval_days)
        waiting = [item for item in records.unsent(state) if item['ref'] == ref]
        row.update({
            'subject': request.get('subject'), 'body': request.get('body'), 'answers': request.get('answers', []),
            'log': request.get('log', []), 'waiting': [self._outbox_item(item) for item in waiting],
            'form_url': (state['brokers'].get(request['broker']) or {}).get('rights_url') if records.form_waiting(request) else None,
            'trail': self.journal.events(person_id=person_id, ref=ref),
            'mails': self.run(person_id, lambda: [{'id': ident, **mailview.summary(raw)} for ident in request.get('mails', [])
                                                  if (raw := inbound.kept_mail(ident)) is not None], record=False),
        })
        return row

    @staticmethod
    def _outbox_item(item: dict[str, Any]) -> dict[str, Any]:
        link, paste = pages.mail_link(item['to'], item['subject'], item['body'])
        return {'ref': item['ref'], 'label': item['label'], 'kind': records.mail_label(item['label']), 'broker': item['broker'],
                'to': item['to'], 'subject': item['subject'], 'body': item['body'], 'mailto': link, 'paste_needed': paste,
                'gmail': pages.gmail_link(item['to'], item['subject'], item['body'])}

    def outbox(self, person_id: str) -> list[dict[str, Any]]:
        return [self._outbox_item(item) for item in records.unsent(self.state(person_id))]

    def find_brokers(self, person_id: str, text: str = '', limit: int = 50) -> dict[str, Any]:
        return self.run(person_id, lambda: roster.find_brokers(storage.load(), text, limit), record=False)

    def more_steps(self, person_id: str) -> list[str]:
        state = self.state(person_id)
        return person.more(state) if state.get('profile') else []

    def region_choice(self, person_id: str, key: str | None = None, include: bool | None = None, every: bool | None = None) -> dict[str, Any]:
        """Include one broker outside the person's region or set it back, or switch every region on or off. Unsent first
        letters to brokers that no longer apply are set aside, as a skip does."""
        def work() -> dict[str, Any]:
            with storage.one_at_a_time():
                state = storage.load()
                if key is not None and key not in state['brokers']:
                    raise Problem('No such broker.', status=404)
                result = regions.choose(state, key, include, every)
                storage.save(state)
                return {**result, 'outside_region': regions.outside(state), **({'broker': state['brokers'][key]['name']} if key else {})}
        return self.run(person_id, work)

    def skip_key(self, person_id: str, key: str, undo: bool = False) -> dict[str, Any]:
        """Skip (or put back) exactly one broker, as the core's skip does for a name: an unsent first letter to it is discarded."""
        def work() -> dict[str, Any]:
            with storage.one_at_a_time():
                state = storage.load()
                if key not in state['brokers']:
                    raise Problem('No such broker.', status=404)
                skipped = set(state.get('skip', []))
                skipped = skipped - {key} if undo else skipped | {key}
                state['skip'] = sorted(skipped)
                if not undo:
                    for ref in [ref for ref, r in state['requests'].items() if r['broker'] == key and r['state'] == 'draft' and not r['sent_at']]:
                        del state['requests'][ref]
                storage.save(state)
                return {'broker': state['brokers'][key]['name'], 'skipped_now': not undo}
        return self.run(person_id, work)
