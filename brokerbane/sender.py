"""Automatic sending, one letter at a time.

An approved send of N letters becomes a paced job: the batch the person approved is written down (so one approval covers
exactly that batch, never letters written later), and the task runner sends one letter per tick, each on its own
connection, whenever the mailbox's limits allow (see pacing.py): at most the day's and week's caps, 3 to 9 minutes apart.
The job is kept in the setting `sendjob:<person>`, so it survives a restart, and shows its progress on the task run that
started it.

A refusal that means "slow down" (SMTP 421 or 4.7.x, 5.4.5, a 5.7.x about spam, limits or blocking, an authentication
failure right after letters went out) stops the job at once, leaves the letter in the Outbox, pauses the mailbox for 48
hours and raises a Needs-you item with the provider's unblock page. Microsoft asking for a fresh sign-in pauses the
job until the person signs in; it carries on by itself after.

Letters the person sends by hand are counted here too (`mark_sent`), so both ways share the same caps.
"""
from __future__ import annotations

import asyncio
import secrets
import smtplib
from typing import Any

import anyio

from . import mailboxes
from .core import outbound as core_outbound
from .core import tracker
from .errors import Problem, VaultLocked

JOB_KEY = 'sendjob:'
RETRY_SECONDS = 300
FAILURES = 3  # in a row, other than a throttle, before the job stops


def letter_key(item: dict[str, Any]) -> str:
    return tracker.mail_key(item)


def batch(waiting: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """The letters one approval covers: every follow-up waiting, and the first `limit` first letters."""
    return [i for i in waiting if i['label'] != 'request'] + [i for i in waiting if i['label'] == 'request'][:limit]


class Sender:
    def __init__(self, services: Any):
        self.s = services
        self._locks: dict[str, asyncio.Lock] = {}

    # --- the job -----------------------------------------------------------------------------------------------------
    def job(self, person_id: str) -> dict[str, Any] | None:
        return self.s.db.get_setting(JOB_KEY + person_id)

    def _save(self, person_id: str, job: dict[str, Any] | None) -> None:
        self.s.db.set_setting(JOB_KEY + person_id, job)

    def job_view(self, person_id: str) -> dict[str, Any] | None:
        job = self.job(person_id)
        if not job:
            return None
        return {'id': job['id'], 'state': job['state'], 'total': job['total'], 'sent': len(job['sent']), 'left': len(job['keys']), 'dropped': job['dropped'],
                'message': job.get('message') or '', 'error': job.get('error') or '', 'started_at': job['started_at'], 'run_id': job.get('run_id'),
                'finished_at': job.get('finished_at')}

    def status(self, person_id: str) -> dict[str, Any]:
        """Everything the Outbox and the Overview show about sending: the pace, and the job when there is one."""
        return {**self.s.pacing.pace(person_id), 'job': self.job_view(person_id)}

    def _lock(self, person_id: str) -> asyncio.Lock:
        return self._locks.setdefault(person_id, asyncio.Lock())

    def attach_run(self, person_id: str, run_id: str) -> None:
        """Show the job's progress on the task run that started it, which then stays open until the last letter has gone."""
        job = self.job(person_id)
        if job and job['state'] == 'running':
            job['run_id'] = run_id
            self._save(person_id, job)
            self._sync_run(person_id, job)

    def active_run_ids(self) -> set[str]:
        return {job['run_id'] for job in self._jobs() if job.get('run_id') and job['state'] == 'running'}

    def _jobs(self) -> list[dict[str, Any]]:
        return [value for row in self.s.db.all("SELECT key FROM settings WHERE key LIKE 'sendjob:%'")
                if (value := self.s.db.get_setting(row['key']))]

    # --- starting ----------------------------------------------------------------------------------------------------
    async def start(self, person_id: str, limit: int, *, at: float | None = None) -> dict[str, Any]:
        """The person (or an approval) said send: write the batch down and send its first letter now if the limits allow."""
        waiting = await anyio.to_thread.run_sync(lambda: self.s.gateway.outbox(person_id))
        letters = batch(waiting, limit)
        if not letters:
            return {'sent': [], 'queued': 0, 'job': None, 'note': 'Nothing is waiting to be sent.'}
        async with self._lock(person_id):
            job = self.job(person_id)
            created = not job or job['state'] != 'running'
            keys = [letter_key(i) for i in letters]
            if created:
                job = {'id': 'sj-' + secrets.token_hex(4), 'person_id': person_id, 'state': 'running', 'keys': keys, 'total': len(keys), 'sent': [], 'dropped': 0, 'failures': 0,
                       'started_at': self.s.pacing.now() if at is None else int(at), 'message': '', 'error': '', 'run_id': None}
            else:
                new = [k for k in keys if k not in job['keys']]
                job['keys'] += new
                job['total'] += len(new)
            self._save(person_id, job)
        try:
            done = await self.step(person_id, at=at)
        except BaseException:
            if created and not (self.job(person_id) or {}).get('sent'):
                self._save(person_id, None)  # nothing went and nothing will wait: the person is told why, and approves again
            raise
        view = self.job_view(person_id)
        left = view['left'] if view and view['state'] == 'running' else 0
        note = ('Letters go out one at a time, 3 to 9 minutes apart and within this mailbox\'s daily and weekly caps, so that the provider does not take them for spam. '
                'Each stays in the Outbox until it has gone.') if left else ''
        return {'sent': done, 'queued': left, 'job': view, 'note': note, 'next': note or 'All of it went out.'}

    # --- one step ----------------------------------------------------------------------------------------------------
    async def step(self, person_id: str, *, at: float | None = None) -> list[str]:
        """Send the next letter of the person's job, if its mailbox may send one now. Returns the references sent (none or one)."""
        async with self._lock(person_id):
            job = self.job(person_id)
            if not job or job['state'] != 'running':
                return []
            moment = int(at) if at is not None else None
            mailbox = await anyio.to_thread.run_sync(lambda: self.s.gateway.mailbox_address(person_id))
            verdict = self.s.pacing.check(person_id, mailbox, moment)
            if not verdict['ok']:
                job['message'] = verdict['message']
                self._save(person_id, job)
                self._sync_run(person_id, job)
                return []
            waiting = {letter_key(i) for i in await anyio.to_thread.run_sync(lambda: self.s.gateway.outbox(person_id))}
            while job['keys'] and job['keys'][0] not in waiting:  # sent by hand since, or set aside: it is not ours to send now
                job['keys'].pop(0)
                job['dropped'] += 1
            if not job['keys']:
                return self._finish(person_id, job)
            key = job['keys'][0]
            try:
                done = await anyio.to_thread.run_sync(lambda: self.s.gateway.send_one(person_id, key))
            except VaultLocked:
                job['message'] = 'Waiting for unlock: sending needs the mailbox credential and the vault is locked.'
                self._save(person_id, job)
                self._sync_run(person_id, job)
                raise
            except (smtplib.SMTPException, OSError) as problem:
                return self._failed(person_id, mailbox, job, problem, moment)
            except Problem as problem:  # the core's own refusal (no credential, a pinned certificate that changed): not a throttle
                job.update(state='stopped', error=problem.message, message='Stopped: ' + problem.message, finished_at=self.s.pacing.now())
                self._save(person_id, job)
                self._sync_run(person_id, job)
                raise
            job['keys'].pop(0)
            job.update(failures=0, message='', error='')
            job['sent'] += [key]
            self.s.pacing.log_send(person_id, mailbox, 'auto', key, moment)
            if not job['keys']:
                return self._finish(person_id, job, done)
            self._save(person_id, job)
            self._sync_run(person_id, job)
            self.s.bus.publish('state', person_id=person_id, tool='send')
            return done

    def _finish(self, person_id: str, job: dict[str, Any], done: list[str] | None = None) -> list[str]:
        job.update(state='done', message='', finished_at=self.s.pacing.now())
        self._save(person_id, job)
        self._sync_run(person_id, job)
        self.s.bus.publish('state', person_id=person_id, tool='send')
        return done or []

    def _failed(self, person_id: str, mailbox: str, job: dict[str, Any], problem: Exception, moment: int | None) -> list[str]:
        provider, _ = self.s.pacing.provider(person_id, mailbox)
        text = self.s.vault.redact(self._answer(problem))
        recent = self.s.pacing.sent_since(person_id, mailbox, (self.s.pacing.now() if moment is None else moment) - 3600)
        slow_down = mailboxes.throttled(provider['id'] if provider else None, text) or (isinstance(problem, smtplib.SMTPAuthenticationError) and recent > 0)
        now = self.s.pacing.now() if moment is None else moment
        if slow_down:
            # Stop at once, leave the letter in the Outbox, pause 48 hours, halve the caps for 7 days and tell the person where to go.
            self.s.pacing.throttle(person_id, mailbox, text, at=now)
            job.update(state='stopped', error=text, message='The provider pushed back, so sending stopped. The letters are still in the Outbox; approve them again once the pause is over.', finished_at=now)
            self.s.bus.publish('state', person_id=person_id, tool='throttle')
        elif isinstance(problem, smtplib.SMTPAuthenticationError):
            job.update(state='stopped', error=core_outbound.explain(problem), message='Stopped: the mailbox refused the password. Check it in Settings.', finished_at=now)
        else:
            job['failures'] = job.get('failures', 0) + 1
            job['error'] = text
            if job['failures'] >= FAILURES:
                job.update(state='stopped', message=f'Stopped after {FAILURES} failures in a row: {text}', finished_at=now)
            else:
                job['message'] = f'The last attempt failed ({text}). Trying again in a few minutes.'
                self.s.pacing.delay_next(person_id, mailbox, RETRY_SECONDS, at=now)
        self._save(person_id, job)
        self._sync_run(person_id, job)
        return []

    @staticmethod
    def _answer(problem: Exception) -> str:
        """What the server said, starting with its code so the catalogue's patterns (which begin with the code) can read it."""
        if isinstance(problem, smtplib.SMTPRecipientsRefused) and problem.recipients:
            code, error = next(iter(problem.recipients.values()))
            return f'{code} {error.decode("utf-8", "replace") if isinstance(error, bytes) else error}'.strip()
        if isinstance(problem, smtplib.SMTPResponseException):
            error = problem.smtp_error.decode('utf-8', 'replace') if isinstance(problem.smtp_error, bytes) else str(problem.smtp_error)
            return f'{problem.smtp_code} {error}'.strip()
        return str(problem) or type(problem).__name__

    # --- the scheduler's tick ----------------------------------------------------------------------------------------
    async def tick(self, now: float | None = None) -> list[str]:
        """One letter for every person with a job that may send one. Called by the task runner on every tick."""
        sent: list[str] = []
        for job in self._jobs():
            person_id = job.get('person_id')
            if job['state'] != 'running' or not person_id:
                continue
            try:
                sent += await self.step(person_id, at=now)
            except VaultLocked:
                continue  # waits for the unlock; the next tick tries again
            except Exception:  # one person's failure never stops the others' letters
                continue
        return sent

    # --- by hand -----------------------------------------------------------------------------------------------------
    async def mark_sent(self, person_id: str, refs: str, confirm: bool = False) -> dict[str, Any]:
        """The person sent letters themselves and says so. They count against the caps like any other letter; past a cap the
        person must confirm (the dashboard asks first), never a refusal: they are the one sending."""
        before = {letter_key(i): i for i in await anyio.to_thread.run_sync(lambda: self.s.gateway.outbox(person_id))}
        wanted = list(before) if str(refs).strip() == 'all' else [r.strip() for r in str(refs).split(',') if r.strip() in before]
        mailbox = await anyio.to_thread.run_sync(lambda: self.s.gateway.mailbox_address(person_id))
        if wanted and not confirm:
            warning = self.s.pacing.over_cap(person_id, mailbox, len(wanted))
            if warning:
                raise Problem(warning, status=409)
        result = await self.s.actions.run(person_id, 'fdb_mark_sent', {'refs': refs}, trigger='person')
        after = {letter_key(i) for i in await anyio.to_thread.run_sync(lambda: self.s.gateway.outbox(person_id))}
        for key in (k for k in wanted if k not in after):
            self.s.pacing.log_send(person_id, mailbox, 'manual', key)
        self.s.bus.publish('state', person_id=person_id, tool='mark_sent')
        return result

    async def cancel(self, person_id: str) -> dict[str, Any] | None:
        """Stop the job: the letters not yet sent stay in the Outbox."""
        async with self._lock(person_id):
            job = self.job(person_id)
            if job and job['state'] == 'running':
                job.update(state='stopped', message='You stopped it. The letters not yet sent are still in the Outbox.', finished_at=self.s.pacing.now())
                self._save(person_id, job)
                self._sync_run(person_id, job)
        return self.job_view(person_id)

    # --- the task run that started the job ---------------------------------------------------------------------------
    def _sync_run(self, person_id: str, job: dict[str, Any]) -> None:
        run_id = job.get('run_id')
        if not run_id:
            return
        sent, total = len(job['sent']), job['total']
        if job['state'] == 'running':
            words = f'Sent {sent} of {total} letters, one at a time.' + (f' {job["message"]}' if job.get('message') else '')
            self.s.tasks.progress(run_id, words)
        elif job['state'] == 'done':
            self.s.tasks.finish_job(run_id, 'succeeded', f'Sent {sent} of {total} letters.', {'sent': job['sent'], 'dropped': job['dropped']})
        else:
            self.s.tasks.finish_job(run_id, 'stopped', f'Sent {sent} of {total} letters, then stopped. {job.get("message") or ""}'.strip(), {'sent': job['sent'], 'error': job.get('error')})
