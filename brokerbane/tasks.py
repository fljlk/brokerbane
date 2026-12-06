"""Tasks: the core's jobs and agent instructions, run once or on a schedule, each run recorded.

Schedules are evaluated in the instance time zone. A run missed while the service was down happens once on start,
never once per missed occurrence. A task never overlaps itself. A task never bypasses approval: a send that needs
the person's approval waits for it, and the run says "waiting for approval". A run that needs a secret while the
vault is locked says "waiting for unlock" and carries on when the vault is unlocked; work that needs none runs as usual.
"""
from __future__ import annotations

import asyncio
import re
import secrets
import time
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import anyio

from . import tools
from .db import dumps, loads
from .errors import Problem, VaultLocked

KINDS = {
    'routine': 'Routine: refresh the list, write the next letters and reminders',
    'refresh_brokers': 'Refresh the broker list',
    'write_letters': 'Write the next letters',
    'send': 'Send waiting letters from the mailbox',
    'check_inbox': 'Read replies from the mailbox',
    'chase': 'Chase late brokers',
    'report': 'Monthly report',
    'agent': 'Agent instruction',
}
TIME = re.compile(r'^([01]?\d|2[0-3]):([0-5]\d)$')
FINAL = ('succeeded', 'failed', 'stopped', 'skipped')


def _now() -> int:
    return int(time.time())


def validate_schedule(schedule: dict[str, Any] | None) -> dict[str, Any] | None:
    if not schedule:
        return None
    if 'every_hours' in schedule:
        hours = int(schedule['every_hours'])
        if not 1 <= hours <= 168:
            raise Problem('Every N hours takes 1 to 168 hours.')
        return {'every_hours': hours}
    if 'daily' in schedule:
        if not TIME.match(str(schedule['daily'])):
            raise Problem('Give the time as HH:MM.')
        return {'daily': str(schedule['daily'])}
    for key, low, high in (('weekly', 0, 6), ('monthly', 1, 28)):
        if key in schedule:
            spec = schedule[key] or {}
            day, at = int(spec.get('day', low)), str(spec.get('time', '09:00'))
            if not low <= day <= high or not TIME.match(at):
                raise Problem(f'A {key} schedule takes a day from {low} to {high} and a time as HH:MM.')
            return {key: {'day': day, 'time': at}}
    raise Problem('Unknown schedule.')


def next_time(schedule: dict[str, Any] | None, after: float, tz: str = 'UTC') -> int | None:
    """The first time strictly after `after` that the schedule names, in the instance time zone."""
    if not schedule:
        return None
    if 'every_hours' in schedule:
        return int(after + schedule['every_hours'] * 3600)
    zone = ZoneInfo(tz)
    moment = datetime.fromtimestamp(after, zone)

    def at(day: datetime, hhmm: str) -> datetime:
        hour, minute = (int(part) for part in hhmm.split(':'))
        return day.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if 'daily' in schedule:
        candidate = at(moment, schedule['daily'])
        if candidate.timestamp() <= after:
            candidate = at(moment + timedelta(days=1), schedule['daily'])
        return int(candidate.timestamp())
    if 'weekly' in schedule:
        spec = schedule['weekly']
        days_ahead = (spec['day'] - moment.weekday()) % 7
        candidate = at(moment + timedelta(days=days_ahead), spec['time'])
        if candidate.timestamp() <= after:
            candidate = at(moment + timedelta(days=days_ahead + 7), spec['time'])
        return int(candidate.timestamp())
    spec = schedule['monthly']
    candidate = at(moment.replace(day=spec['day']), spec['time'])
    if candidate.timestamp() <= after:
        year, month = (moment.year + (moment.month == 12), moment.month % 12 + 1)
        candidate = at(moment.replace(year=year, month=month, day=spec['day']), spec['time'])
    return int(candidate.timestamp())


def describe(schedule: dict[str, Any] | None) -> str:
    if not schedule:
        return 'Run by hand'
    if 'every_hours' in schedule:
        return f"Every {schedule['every_hours']} hours"
    if 'daily' in schedule:
        return 'Daily at ' + schedule['daily']
    if 'weekly' in schedule:
        day = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'][schedule['weekly']['day']]
        return f"Weekly on {day} at {schedule['weekly']['time']}"
    return f"Monthly on day {schedule['monthly']['day']} at {schedule['monthly']['time']}"


class TaskRunner:
    def __init__(self, services: Any):
        self.s = services
        self._running: dict[str, asyncio.Task] = {}
        self._loop_task: asyncio.Task | None = None

    # saved tasks
    def _task(self, row: dict[str, Any] | None) -> dict[str, Any]:
        if row is None:
            raise Problem('No such task.', status=404)
        row = dict(row)
        row['params'], row['schedule'] = loads(row['params'], {}), loads(row['schedule'])
        row['enabled'] = bool(row['enabled'])
        row['schedule_text'] = describe(row['schedule'])
        row['kind_text'] = KINDS.get(row['kind'], row['kind'])
        row['last_run'] = self.run_row(row['last_run_id']) if row.get('last_run_id') else None
        return row

    def get(self, person_id: str, task_id: str) -> dict[str, Any]:
        return self._task(self.s.db.one('SELECT * FROM tasks WHERE id = ? AND person_id = ?', (task_id, person_id)))

    def list(self, person_id: str) -> list[dict[str, Any]]:
        return [self._task(row) for row in self.s.db.all('SELECT * FROM tasks WHERE person_id = ? ORDER BY created_at', (person_id,))]

    @staticmethod
    def clean_params(kind: str, params: dict[str, Any]) -> dict[str, Any]:
        if kind not in KINDS:
            raise Problem('Unknown task kind: ' + str(kind))
        params = dict(params or {})
        out: dict[str, Any] = {}
        if kind in ('routine', 'write_letters', 'send'):
            out['limit'] = max(1, min(int(params.get('limit') or 20), 200))
        if kind == 'write_letters' and params.get('match'):
            out['match'] = str(params['match'])[:80]
        if kind == 'routine':
            out['read_inbox'] = bool(params.get('read_inbox'))
            out['send'] = bool(params.get('send'))
        if kind == 'agent':
            instruction = ' '.join(str(params.get('instruction') or '').split())
            if not instruction:
                raise Problem('An agent task needs an instruction.')
            out['instruction'] = instruction[:2000]
        return out

    def create(self, person_id: str, kind: str, params: dict[str, Any] | None = None, schedule: dict[str, Any] | None = None,
               name: str | None = None, enabled: bool = True) -> dict[str, Any]:
        self.s.people.require(person_id)
        clean, when = self.clean_params(kind, params or {}), validate_schedule(schedule)
        task_id = 'tk-' + secrets.token_hex(4)
        self.s.db.execute('INSERT INTO tasks (id, person_id, name, kind, params, schedule, enabled, next_run_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                          (task_id, person_id, (name or KINDS[kind])[:80], kind, dumps(clean), dumps(when), int(enabled),
                           next_time(when, _now(), self.s.timezone()) if enabled else None, _now()))
        self.s.bus.publish('task', person_id=person_id, task_id=task_id)
        return self.get(person_id, task_id)

    def update(self, person_id: str, task_id: str, *, name: str | None = None, params: dict[str, Any] | None = None,
               schedule: dict[str, Any] | None | bool = False, enabled: bool | None = None) -> dict[str, Any]:
        task = self.get(person_id, task_id)
        new_params = self.clean_params(task['kind'], params) if params is not None else task['params']
        new_schedule = task['schedule'] if schedule is False else validate_schedule(schedule)  # False: unchanged
        new_enabled = task['enabled'] if enabled is None else bool(enabled)
        self.s.db.execute('UPDATE tasks SET name = ?, params = ?, schedule = ?, enabled = ?, next_run_at = ? WHERE id = ?',
                          ((name or task['name'])[:80], dumps(new_params), dumps(new_schedule), int(new_enabled),
                           next_time(new_schedule, _now(), self.s.timezone()) if new_enabled else None, task_id))
        self.s.bus.publish('task', person_id=person_id, task_id=task_id)
        return self.get(person_id, task_id)

    def delete(self, person_id: str, task_id: str) -> None:
        self.get(person_id, task_id)
        self.s.db.execute('DELETE FROM tasks WHERE id = ?', (task_id,))
        self.s.bus.publish('task', person_id=person_id, task_id=task_id)

    def create_from_tool(self, person_id: str, args: dict[str, Any]) -> dict[str, Any]:
        kind = str(args.get('kind') or '')
        which = str(args.get('schedule') or 'once')
        schedule: dict[str, Any] | None
        if which == 'every_hours':
            schedule = {'every_hours': int(args.get('every_hours') or 24)}
        elif which == 'daily':
            schedule = {'daily': args.get('time') or '09:00'}
        elif which in ('weekly', 'monthly'):
            schedule = {which: {'day': int(args.get('day') if args.get('day') is not None else (0 if which == 'weekly' else 1)), 'time': args.get('time') or '09:00'}}
        else:
            schedule = None
        task = self.create(person_id, kind, args, schedule, args.get('name'))
        if schedule is None:
            asyncio.get_running_loop().create_task(self.run_task(person_id, task['id'], 'agent'))
        return task

    def ensure_report_task(self, person_id: str) -> None:
        if not self.s.db.scalar("SELECT 1 FROM tasks WHERE person_id = ? AND kind = 'report'", (person_id,)):
            self.create(person_id, 'report', {}, {'monthly': {'day': 1, 'time': '08:00'}}, 'Monthly report')

    def sync_inbox_task(self, person_id: str, on: bool, hours: int) -> None:
        """Keep the scheduled reply check in step with inbox tracking: one task per person, every `hours`, off when tracking is."""
        row = next((t for t in self.list(person_id) if t['kind'] == 'check_inbox' and t['schedule']), None)
        if on:
            if row is None:
                self.create(person_id, 'check_inbox', {}, {'every_hours': hours}, 'Read replies from the mailbox')
            else:
                self.update(person_id, row['id'], schedule={'every_hours': hours}, enabled=True)
        elif row is not None and row['enabled']:
            self.update(person_id, row['id'], enabled=False)

    def routine_offer(self, person_id: str) -> bool:
        """Offer the weekly routine once the profile is set, until a routine exists or the offer was dismissed."""
        if self.s.db.get_setting('routine_offer_dismissed:' + person_id):
            return False
        if self.s.db.scalar("SELECT 1 FROM tasks WHERE person_id = ? AND kind = 'routine'", (person_id,)):
            return False
        return bool(self.s.gateway.profile(person_id))

    # runs
    def run_row(self, run_id: str) -> dict[str, Any] | None:
        row = self.s.db.one('SELECT * FROM task_runs WHERE id = ?', (run_id,))
        if row:
            row['result'] = loads(row['result'])
        return row

    def runs(self, person_id: str, task_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if task_id:
            rows = self.s.db.all('SELECT * FROM task_runs WHERE person_id = ? AND task_id = ? ORDER BY started_at DESC LIMIT ?', (person_id, task_id, limit))
        else:
            rows = self.s.db.all('SELECT * FROM task_runs WHERE person_id = ? ORDER BY started_at DESC LIMIT ?', (person_id, limit))
        for row in rows:
            row['result'] = loads(row['result'])
        return rows

    def _log(self, run_id: str, line: str) -> None:
        stamp = datetime.now(ZoneInfo(self.s.timezone())).strftime('%H:%M:%S')
        self.s.db.execute("UPDATE task_runs SET log = log || ? WHERE id = ?", (stamp + '  ' + self.s.vault.redact(line) + '\n', run_id))

    def _finish(self, run_id: str, status: str, summary: str, result: Any = None) -> None:
        self.s.db.execute('UPDATE task_runs SET status = ?, summary = ?, result = ?, finished_at = ? WHERE id = ?',
                          (status, self.s.vault.redact(summary), dumps(self.s.vault.redact(result)), None if status in ('waiting_approval', 'waiting_unlock', 'running') else _now(), run_id))
        run = self.run_row(run_id)
        self.s.bus.publish('task_run', person_id=run['person_id'], task_id=run['task_id'], run_id=run_id, status=status)

    def is_running(self, task_id: str) -> bool:
        return bool(self.s.db.scalar("SELECT 1 FROM task_runs WHERE task_id = ? AND status IN ('running', 'waiting_unlock')", (task_id,)))

    async def run_task(self, person_id: str, task_id: str, trigger: str = 'manual') -> dict[str, Any]:
        task = self.get(person_id, task_id)
        if self.is_running(task_id):
            raise Problem('This task is already running.', status=409)
        return await self._execute(person_id, task['kind'], task['params'], trigger, task_id)

    async def run_kind(self, person_id: str, kind: str, params: dict[str, Any] | None = None, trigger: str = 'manual') -> dict[str, Any]:
        return await self._execute(person_id, kind, self.clean_params(kind, params or {}), trigger, None)

    def start(self, person_id: str, task_id: str | None = None, kind: str | None = None, params: dict | None = None, trigger: str = 'manual') -> str:
        """Start a run in the background; returns the run id at once."""
        run_id = 'tr-' + secrets.token_hex(5)
        if task_id:
            task = self.get(person_id, task_id)
            if self.is_running(task_id):
                raise Problem('This task is already running.', status=409)
            kind, clean = task['kind'], task['params']
        else:
            clean = self.clean_params(str(kind), params or {})
        self._insert_run(run_id, person_id, task_id, str(kind), trigger)
        job = asyncio.get_running_loop().create_task(self._execute(person_id, str(kind), clean, trigger, task_id, run_id=run_id))
        self._running[run_id] = job
        job.add_done_callback(lambda _j: self._running.pop(run_id, None))
        return run_id

    def _insert_run(self, run_id: str, person_id: str, task_id: str | None, kind: str, trigger: str) -> None:
        self.s.db.execute("INSERT INTO task_runs (id, task_id, person_id, kind, trigger, status, started_at) VALUES (?, ?, ?, ?, ?, 'running', ?)",
                          (run_id, task_id, person_id, kind, trigger, _now()))
        if task_id:
            self.s.db.execute('UPDATE tasks SET last_run_id = ? WHERE id = ?', (run_id, task_id))
        self.s.bus.publish('task_run', person_id=person_id, task_id=task_id, run_id=run_id, status='running')

    async def _execute(self, person_id: str, kind: str, params: dict[str, Any], trigger: str, task_id: str | None,
                       run_id: str | None = None) -> dict[str, Any]:
        if run_id is None:
            run_id = 'tr-' + secrets.token_hex(5)
            self._insert_run(run_id, person_id, task_id, kind, trigger)
        try:
            status, summary, result = await self._do(person_id, kind, params, run_id)
        except VaultLocked:
            status, summary = 'waiting_unlock', 'Waiting for unlock: this needs a secret and the vault is locked. It runs once you unlock it.'
            result = {'resume': {'kind': kind, 'params': params}}
            self._log(run_id, 'Waiting for unlock: the vault is locked.')
        except Problem as problem:
            status, summary, result = 'failed', problem.message, None
            self._log(run_id, 'Failed: ' + problem.message)
        except Exception as problem:  # any failure ends the run with a reason; what the core recorded stays recorded
            text = self.s.vault.redact(str(problem)) or type(problem).__name__
            status, summary, result = 'failed', 'It failed: ' + text, None
            self._log(run_id, 'Failed: ' + text)
        self._finish(run_id, status, summary, result)
        return self.run_row(run_id)

    async def _send(self, person_id: str, limit: int, run_id: str) -> tuple[str, str, Any]:
        waiting = await anyio.to_thread.run_sync(lambda: self.s.gateway.outbox(person_id))
        if not waiting:
            return 'succeeded', 'Nothing is waiting to be sent.', {'sent': []}
        if self.s.gateway.handsoff(person_id):
            self._log(run_id, 'Hands-off mode: nothing is sent from here.')
            return 'succeeded', f'{len(waiting)} letters are written. Hands-off mode is on, so you send them by hand from the Outbox.', {'sent': [], 'handsoff': True}
        if tools.needs_approval('fdb_send', self.s.autonomy()):
            approval = await anyio.to_thread.run_sync(lambda: self.s.approvals.create(person_id, 'fdb_send', {'limit': limit}, task_run_id=run_id))
            self._log(run_id, f'{len(waiting)} letters wait for your approval before they are sent ({approval["id"]}).')
            return 'waiting_approval', f'{len(waiting)} letters are written and wait for your approval to send.', {'approval': approval['id']}
        result = await self.s.actions.run(person_id, 'fdb_send', {'limit': limit}, trigger='task')
        return self.sent_outcome(person_id, run_id, result)

    def sent_outcome(self, person_id: str, run_id: str, result: dict[str, Any]) -> tuple[str, str, Any]:
        """What a send did: a paced job still has letters to go, so its run stays open and shows progress until the last one has gone."""
        sent, job = result.get('sent', []), result.get('job')
        if job and job['state'] == 'running':
            self.s.sender.attach_run(person_id, run_id)
            self._log(run_id, f'{len(sent)} sent now; {job["left"]} more will go out one at a time, within the mailbox caps.')
            return 'running', f'Sent {job["sent"]} of {job["total"]} letters, one at a time.', result
        if job and job['state'] == 'stopped':
            self._log(run_id, 'Sending stopped: ' + (job['message'] or job['error']))
            return 'stopped', f'Sent {job["sent"]} of {job["total"]} letters, then stopped. {job["message"]}'.strip(), result
        self._log(run_id, f'Sent {len(sent)} letters.')
        return 'succeeded', f'Sent {len(sent)} letters.', result

    def progress(self, run_id: str, summary: str) -> None:
        """Update the summary of a run that is still sending (a paced job), once per change."""
        row = self.s.db.one("SELECT person_id, task_id, summary FROM task_runs WHERE id = ? AND status = 'running'", (run_id,))
        if not row or row['summary'] == self.s.vault.redact(summary):
            return
        self.s.db.execute('UPDATE task_runs SET summary = ? WHERE id = ?', (self.s.vault.redact(summary), run_id))
        self._log(run_id, summary)
        self.s.bus.publish('task_run', person_id=row['person_id'], task_id=row['task_id'], run_id=run_id, status='running')

    def finish_job(self, run_id: str, status: str, summary: str, result: Any = None) -> None:
        if self.s.db.scalar("SELECT 1 FROM task_runs WHERE id = ? AND status = 'running'", (run_id,)):
            self._log(run_id, summary)
            self._finish(run_id, status, summary, result)

    async def _routine_tail(self, person_id: str, params: dict[str, Any], run_id: str, summary: str, done: dict[str, Any],
                            inbox: bool) -> tuple[str, str, Any]:
        """The routine's mailbox steps, after its letters are written: reading replies (when the vault was locked for it) and
        sending. A locked vault stops here with the letters kept, and the run carries on from this point once unlocked."""
        limit = params.get('limit', 20)
        resume = {'kind': 'routine_tail', 'params': {'limit': limit, 'send': bool(params.get('send')), 'summary': summary, 'inbox': inbox}}
        result: dict[str, Any] = {'routine': done}
        try:
            if inbox:
                read = await self.s.actions.run(person_id, 'fdb_check_inbox', {}, trigger='task')
                summary += f" {read.get('new_replies', 0)} new replies read."
                self._log(run_id, f"{read.get('new_replies', 0)} new replies read.")
                resume['params'].update(summary=summary, inbox=False)
            if params.get('send'):
                status, sent_summary, sent = await self._send(person_id, limit, run_id)
                return status, summary + ' ' + sent_summary, {**result, 'send': sent}
        except VaultLocked:
            self._log(run_id, 'The letters are written. The rest waits for unlock.')
            return 'waiting_unlock', summary + ' Reading the mailbox or sending waits for you to unlock the vault.', {**result, 'resume': resume}
        return 'succeeded', summary, result

    def _agent_outcome(self, conversation_id: str, run: dict[str, Any]) -> tuple[str, str, Any]:
        result: dict[str, Any] = {'conversation_id': conversation_id}
        if run['status'] == 'waiting_approval':
            return 'waiting_approval', 'The agent waits for your approval in its conversation.', result
        if run['status'] == 'waiting_unlock':
            return 'waiting_unlock', 'The agent waits for you to unlock the vault.', {**result, 'resume': {'kind': 'agent_run', 'params': {'run_id': run['id']}}}
        if run['status'] == 'done':
            last = next((m['content'] for m in reversed(self.s.agent.messages(conversation_id)) if m['role'] == 'assistant' and m['content']), '')
            return 'succeeded', (last or 'The agent finished.')[:500], result
        return 'failed', run.get('error') or 'The agent stopped.', result

    async def _do(self, person_id: str, kind: str, params: dict[str, Any], run_id: str) -> tuple[str, str, Any]:
        act = self.s.actions.run
        if kind == 'routine':
            self._log(run_id, 'Refreshing the broker list, writing letters and reminders.')
            inbox_waits = bool(params.get('read_inbox')) and self.s.vault.needs_unlock(person_id)
            if inbox_waits:
                self._log(run_id, 'Reading the mailbox waits for unlock.')
            done = await act(person_id, 'fdb_routine', {'limit': params.get('limit', 20), 'read_inbox': 'yes' if params.get('read_inbox') and not inbox_waits else ''}, trigger='task')
            for note in done.get('notes', []):
                self._log(run_id, note)
            summary = (f"{done.get('letters_written', 0)} letters written, {done.get('reminders_written', 0)} reminders, "
                       f"{done.get('new_brokers', 0)} new brokers, {done.get('waiting_to_send', 0)} waiting to send.")
            self._log(run_id, summary)
            if params.get('send') or inbox_waits:
                return await self._routine_tail(person_id, params, run_id, summary, done, inbox_waits)
            return 'succeeded', summary, done
        if kind == 'routine_tail':  # what a routine could not do while the vault was locked
            return await self._routine_tail(person_id, params, run_id, params.get('summary', ''), {}, bool(params.get('inbox')))
        if kind == 'refresh_brokers':
            done = await act(person_id, 'fdb_import_brokers', {}, trigger='task')
            summary = f"{done.get('new', 0)} new brokers; list from {done.get('from', 'the registries')}."
            self._log(run_id, summary)
            return 'succeeded', summary, done
        if kind == 'write_letters':
            done = await act(person_id, 'fdb_write_letters', {k: v for k, v in params.items() if k in ('limit', 'match')}, trigger='task')
            self._log(run_id, f"{done.get('written', 0)} letters written.")
            return 'succeeded', f"{done.get('written', 0)} letters written. They are in the outbox.", {'written': done.get('written'), 'letters': done.get('letters')}
        if kind == 'send':
            return await self._send(person_id, params.get('limit', 20), run_id)
        if kind == 'check_inbox':
            done = await act(person_id, 'fdb_check_inbox', {}, trigger='task')
            summary = f"{done.get('new_replies', 0)} new replies read."
            if done.get('missing_folders'):
                summary += ' Not found in the mailbox: ' + ', '.join(done['missing_folders']) + '. Create the folder and the filter, or choose INBOX in Settings.'
            failed = sorted({p for r in done.get('replies') or [] if (p := r.get('classifier_problem')) and not p.startswith('classifier unsure')})
            if failed:  # the reply classifier could not help: the rules read those replies, as they would without it
                summary += ' Reply classifier: ' + '; '.join(failed) + '. The rules read those replies.'
            self._log(run_id, summary)
            return 'succeeded', summary, done
        if kind == 'chase':
            done = await act(person_id, 'fdb_chase', {}, trigger='task')
            summary = f"{len(done.get('reminders', []))} reminders written, {len(done.get('complaints', []))} complaints ready."
            self._log(run_id, summary)
            return 'succeeded', summary, done
        if kind == 'report':
            report = await anyio.to_thread.run_sync(lambda: self.s.reports.build(person_id, tz=self.s.timezone()))
            emailed = await anyio.to_thread.run_sync(lambda: self.s.reports.email(person_id, report['period']))
            self._log(run_id, 'Report for ' + report['period'] + (' built and emailed to you.' if emailed else ' built.'))
            return 'succeeded', report['data']['summary'], {'period': report['period'], 'emailed': emailed}
        if kind == 'agent':
            conversation = self.s.agent.create_conversation(person_id, 'Task: ' + params['instruction'][:60], origin='task')
            self.s.db.execute('UPDATE task_runs SET conversation_id = ? WHERE id = ?', (conversation['id'], run_id))
            run = self.s.agent.send(person_id, conversation['id'], params['instruction'], wait=True)
            self._log(run_id, 'Agent started in conversation ' + conversation['id'] + '.')
            return self._agent_outcome(conversation['id'], await self.s.agent.drive(run['id']))
        if kind == 'agent_run':  # an agent step that waited for the vault, carried on
            run = self.s.agent.run(params['run_id'])
            if run['status'] == 'waiting_unlock':
                self.s.agent._set_run(run['id'], 'running')
            return self._agent_outcome(run['conversation_id'], await self.s.agent.drive(run['id']))
        raise Problem('Unknown task kind: ' + kind)

    def resume_waiting(self) -> list[str]:
        """Run again whatever waited for the vault. Call on the event loop, after the vault was unlocked."""
        resumed: list[str] = []
        if not self.s.vault.is_unlocked():
            return resumed
        for row in self.s.db.all("SELECT * FROM task_runs WHERE status = 'waiting_unlock' ORDER BY started_at"):
            claimed = self.s.db.execute("UPDATE task_runs SET status = 'running' WHERE id = ? AND status = 'waiting_unlock'", (row['id'],)).rowcount
            if claimed != 1:
                continue
            run_id = row['id']
            saved = (loads(row['result'], {}) or {}).get('resume') or {}
            kind, params = saved.get('kind') or row['kind'], saved.get('params') or {}
            self._log(run_id, 'The vault is unlocked: running now.')
            self.s.bus.publish('task_run', person_id=row['person_id'], task_id=row['task_id'], run_id=run_id, status='running')
            job = asyncio.get_running_loop().create_task(self._execute(row['person_id'], kind, params, row['trigger'], row['task_id'], run_id=run_id))
            self._running[run_id] = job
            job.add_done_callback(lambda _j, rid=run_id: self._running.pop(rid, None))
            resumed.append(run_id)
        return resumed

    async def after_approval(self, approval: dict[str, Any], outcome: dict[str, Any]) -> None:
        run = self.run_row(approval['task_run_id'])
        if not run or run['status'] != 'waiting_approval':
            return
        if outcome.get('declined'):
            self._log(run['id'], 'You declined the send. Nothing was sent.')
            self._finish(run['id'], 'stopped', 'You declined the send. Nothing was sent.', outcome)
        elif outcome.get('ok'):
            status, summary, result = self.sent_outcome(run['person_id'], run['id'], outcome.get('result') or {})
            self._log(run['id'], 'Approved.')
            self._finish(run['id'], status, 'Approved. ' + summary, result)
        else:
            self._log(run['id'], 'Approved, but sending failed: ' + str(outcome.get('error')))
            self._finish(run['id'], 'failed', 'Sending failed: ' + str(outcome.get('error')), outcome)

    # the scheduler
    def due(self, now: float | None = None) -> list[dict[str, Any]]:
        return self.s.db.all('SELECT * FROM tasks WHERE enabled = 1 AND next_run_at IS NOT NULL AND next_run_at <= ?', (int(now if now is not None else time.time()),))

    async def tick(self, now: float | None = None) -> list[str]:
        """Start every task that is due. Missed occurrences collapse into one run; a task still running is skipped."""
        self.s.vault.check_idle()
        now = float(now if now is not None else time.time())
        started = []
        for row in self.due(now):
            schedule = loads(row['schedule'])
            following = next_time(schedule, now, self.s.timezone())
            if self.is_running(row['id']):
                self.s.db.execute('UPDATE tasks SET last_skip_at = ?, next_run_at = ? WHERE id = ?', (int(now), following, row['id']))
                continue
            self.s.db.execute('UPDATE tasks SET next_run_at = ? WHERE id = ?', (following, row['id']))
            started.append(self.start(row['person_id'], task_id=row['id'], trigger='schedule'))
        await self.s.sender.tick(now)  # one letter for every person whose approved batch is still going out
        return started

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # the scheduler must never die; the next tick tries again
                pass
            await asyncio.sleep(self.s.settings.scheduler_interval)

    def start_scheduler(self) -> None:
        going = sorted(self.s.sender.active_run_ids())  # a batch still going out carries on after a restart: its job is saved
        self.s.db.execute("UPDATE task_runs SET status = 'failed', summary = 'Interrupted: the service restarted.', finished_at = ? WHERE status = 'running'"
                          + (f" AND id NOT IN ({', '.join('?' * len(going))})" if going else ''), (_now(), *going))
        self._loop_task = asyncio.get_running_loop().create_task(self._loop())

    async def stop_scheduler(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
        for job in list(self._running.values()):
            job.cancel()
