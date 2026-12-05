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

from .core import context as core_context
from .core import errors as core_errors
from .core import laws, mcp_server, pages, person, records, roster, storage, tracker
from .db import Database
from .errors import Problem
from .journal import Journal
from .monitoring import BUCKET_LABEL, again_days, bucket, latest_requests, next_request_at, state_words
from .people import People
from .vault import SecretStore

T = TypeVar('T')
OPEN_STATES = ('sent', 'acknowledged', 'answered')
MAIL_KEYS = ('smtp_host', 'smtp_port', 'smtp_user', 'smtp_ssl', 'imap_host')


class EngineGateway:
    def __init__(self, db: Database, people: People, vault: SecretStore, journal: Journal | None = None,
                 env_mail: dict[str, Any] | None = None):
        self.db = db
        self.people = people
        self.vault = vault
        self.journal = journal or Journal(db)
        self.env_mail = {key: value for key, value in (env_mail or {}).items() if value not in (None, '')}
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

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

    def context_for(self, person_id: str) -> core_context.Context:
        found = self.people.require(person_id)
        mail = self.mail_settings(person_id)
        port = mail.get('smtp_port')
        return core_context.Context(
            home=self.people.engine_home(person_id),
            mail=core_context.Mail(password=self.vault.smtp_password(person_id), smtp_host=mail.get('smtp_host') or None,
                                   smtp_port=int(port) if port else None, smtp_user=mail.get('smtp_user') or None,
                                   smtp_ssl=bool(mail.get('smtp_ssl')), imap_host=mail.get('imap_host') or None),
            again_days=again_days(found.monitoring, found.reinterval_days),
        )

    def run(self, person_id: str, fn: Callable[[], T], *, record: bool = True) -> T:
        """Run `fn` for one person and journal what it changed. Core errors become plain `Problem`s, secrets redacted."""
        ctx = self.context_for(person_id)
        with self._lock(person_id), core_context.use(ctx):
            try:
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
        return self.run(person_id, lambda: mcp_server.call_tool(name, dict(args or {})))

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
