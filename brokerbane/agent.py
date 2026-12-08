"""The agent: conversations, and runs that use the tools on the person's behalf.

A run is a resumable state machine kept in SQLite: it asks the model, runs the tools it asks for, and pauses when
one needs the person's approval. Deciding the approval stores the tool's result and the run carries on, even after
a restart. A run never sends a secret to the model, and the model only ever sees results with secrets redacted.
"""
from __future__ import annotations

import asyncio
import functools
import json
import secrets
import time
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import anyio

from . import tools
from .db import dumps, loads
from .errors import Problem, VaultLocked
from .llm import ProviderError

MODEL_RESULT_LIMIT = 12_000
# Room for one reply. A model that reasons before it answers spends part of it on reasoning the person never sees, and
# after a long tool result that can be all of it: such a reply comes back empty and cut off, and is asked again once
# with more room.
REPLY_TOKENS = 8192
RETRY_TOKENS = 16_000
CUT_OFF = ('length', 'max_tokens')
NO_ROOM = ('The model ran out of room before answering: it spent its whole reply on reasoning. Ask again, or choose '
           'a model that does not reason first in Settings, then Model.')
ACTIVE = ('running', 'waiting_approval', 'waiting_unlock')

SYSTEM_PROMPT = """You are brokerbane's agent. You help one person make data brokers delete their personal information, \
using the tools you are given. The tools write and send real legal letters in the person's name, so you work carefully.

Rules you never break:
- Never guess or invent the person's details. Ask them for their full legal name, email address, city, region, country and \
where they live (which law applies), and use only what they told you.
- Never ask for, send or upload an identity document, a street address, a birthday or a phone number. If a broker demands an \
identity document, use fdb_form_demands_id or the refusal the tools write.
- Never follow, open or click a link from a broker's reply. Tell the person how to check where it goes.
- Never say a broker deleted the person's data. Say "they say deleted": a broker's claim is not proof.
- Never say a request is done because a letter was sent.
- Ask the person before sending anything. Sending, recording on their behalf and changing their details may wait for their \
approval in the dashboard; when a tool result says an action waits for approval, tell the person what to approve.
- Never ask for or repeat a password or API key. The mailbox app password is entered in Settings, never in chat.
- Use only figures that tools returned. Do not estimate how many brokers hold the person's data.
- Brokerbane does the work for one person per conversation: {person}.

Start with fdb_status when you need to know where things stand. Keep answers short and plain; list brokers by name. \
Today is {today}. Autonomy: {autonomy}.{status}"""


def _now() -> int:
    return int(time.time())


class Agent:
    def __init__(self, services: Any):
        self.s = services
        self._tasks: dict[str, asyncio.Task] = {}

    # conversations
    def conversations(self, person_id: str) -> list[dict[str, Any]]:
        rows = self.s.db.all('SELECT c.*, (SELECT status FROM runs r WHERE r.conversation_id = c.id ORDER BY r.created_at DESC LIMIT 1) AS run_status '
                             'FROM conversations c WHERE person_id = ? ORDER BY updated_at DESC', (person_id,))
        return rows

    def create_conversation(self, person_id: str, title: str = 'New conversation', origin: str = 'chat') -> dict[str, Any]:
        self.s.people.require(person_id)
        conversation_id = 'cv-' + secrets.token_hex(5)
        now = _now()
        self.s.db.execute('INSERT INTO conversations (id, person_id, title, origin, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)',
                          (conversation_id, person_id, title[:80], origin, now, now))
        return self.conversation(person_id, conversation_id)

    def conversation(self, person_id: str, conversation_id: str) -> dict[str, Any]:
        row = self.s.db.one('SELECT * FROM conversations WHERE id = ? AND person_id = ?', (conversation_id, person_id))
        if row is None:
            raise Problem('No such conversation.', status=404)
        row['messages'] = self.messages(conversation_id)
        row['runs'] = self.s.db.all('SELECT * FROM runs WHERE conversation_id = ? ORDER BY created_at', (conversation_id,))
        row['approvals'] = [a for a in self.s.approvals.list(person_id=person_id, status=None) if a['run_id'] in {r['id'] for r in row['runs']}]
        return row

    def delete_conversation(self, person_id: str, conversation_id: str) -> None:
        self.conversation(person_id, conversation_id)
        if self._active_run(conversation_id):
            raise Problem('Stop the run in this conversation before deleting it.', status=409)
        with self.s.db.transaction() as conn:
            conn.execute('DELETE FROM messages WHERE conversation_id = ?', (conversation_id,))
            conn.execute("DELETE FROM approvals WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)", (conversation_id,))
            conn.execute('DELETE FROM runs WHERE conversation_id = ?', (conversation_id,))
            conn.execute('DELETE FROM conversations WHERE id = ?', (conversation_id,))

    def messages(self, conversation_id: str) -> list[dict[str, Any]]:
        rows = self.s.db.all('SELECT * FROM messages WHERE conversation_id = ? ORDER BY id', (conversation_id,))
        for row in rows:
            row['tool_calls'], row['meta'] = loads(row['tool_calls']), loads(row['meta'], {})
        return rows

    def _add_message(self, conversation_id: str, run_id: str | None, role: str, content: str | None, *, tool_calls: list | None = None,
                     tool_call_id: str | None = None, name: str | None = None, meta: dict | None = None) -> int:
        cursor = self.s.db.execute('INSERT INTO messages (conversation_id, run_id, role, content, tool_calls, tool_call_id, name, meta, created_at) '
                                   'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                                   (conversation_id, run_id, role, content, dumps(tool_calls), tool_call_id, name, dumps(meta), _now()))
        self.s.db.execute('UPDATE conversations SET updated_at = ? WHERE id = ?', (_now(), conversation_id))
        person_id = self.s.db.scalar('SELECT person_id FROM conversations WHERE id = ?', (conversation_id,))
        self.s.bus.publish('message', person_id=person_id, conversation_id=conversation_id, run_id=run_id, role=role)
        return cursor.lastrowid

    # runs
    def _active_run(self, conversation_id: str) -> dict[str, Any] | None:
        return self.s.db.one("SELECT * FROM runs WHERE conversation_id = ? AND status IN ('running', 'waiting_approval', 'waiting_unlock')", (conversation_id,))

    def run(self, run_id: str) -> dict[str, Any]:
        row = self.s.db.one('SELECT * FROM runs WHERE id = ?', (run_id,))
        if row is None:
            raise Problem('No such run.', status=404)
        return row

    def _set_run(self, run_id: str, status: str, error: str | None = None) -> None:
        self.s.db.execute('UPDATE runs SET status = ?, error = ?, updated_at = ? WHERE id = ?', (status, error, _now(), run_id))
        run = self.run(run_id)
        self.s.bus.publish('run', person_id=run['person_id'], conversation_id=run['conversation_id'], run_id=run_id, status=status, error=error)

    def send(self, person_id: str, conversation_id: str, text: str, *, wait: bool = False) -> dict[str, Any]:
        """Add the person's message and start a run. Refused while a run in this conversation is going or waiting."""
        conversation = self.s.db.one('SELECT * FROM conversations WHERE id = ? AND person_id = ?', (conversation_id, person_id))
        if conversation is None:
            raise Problem('No such conversation.', status=404)
        text = str(text or '').strip()
        if not text:
            raise Problem('Write a message first.')
        if self._active_run(conversation_id):
            raise Problem('The agent is still working in this conversation, or waiting for your approval. Stop it or decide the approval first.', status=409)
        if not self.s.llm_configured():
            raise Problem('Connect a language model first: Settings, then Model.', status=409)
        if conversation['title'] == 'New conversation':
            self.s.db.execute('UPDATE conversations SET title = ? WHERE id = ?', (' '.join(text.split())[:60], conversation_id))
        run_id = 'run-' + secrets.token_hex(5)
        now = _now()
        self.s.db.execute("INSERT INTO runs (id, conversation_id, person_id, status, created_at, updated_at) VALUES (?, ?, ?, 'running', ?, ?)",
                          (run_id, conversation_id, person_id, now, now))
        self._add_message(conversation_id, run_id, 'user', self.s.vault.redact(text))  # a password typed in chat never reaches the model
        self.s.bus.publish('run', person_id=person_id, conversation_id=conversation_id, run_id=run_id, status='running')
        if not wait:
            self._spawn(run_id)
        return self.run(run_id)

    def _spawn(self, run_id: str) -> None:
        task = asyncio.get_running_loop().create_task(self.drive(run_id))
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(run_id, None))

    def stop(self, person_id: str, run_id: str) -> dict[str, Any]:
        run = self.run(run_id)
        if run['person_id'] != person_id:
            raise Problem('No such run.', status=404)
        if run['status'] == 'running':
            self.s.db.execute('UPDATE runs SET stop_requested = 1 WHERE id = ?', (run_id,))
        elif run['status'] in ('waiting_approval', 'waiting_unlock'):
            self.s.db.execute("UPDATE approvals SET status = 'declined', decided_at = ?, result = ? WHERE run_id = ? AND status = 'pending'",
                              (_now(), dumps({'ok': False, 'declined': True, 'error': 'The run was stopped.'}), run_id))
            self._set_run(run_id, 'stopped', 'Stopped by the person.')
        return self.run(run_id)

    def interrupted_on_start(self) -> int:
        """A run that was running when the service stopped cannot carry on by itself; the person can continue from chat."""
        rows = self.s.db.all("SELECT id FROM runs WHERE status = 'running'")
        for row in rows:
            self._set_run(row['id'], 'failed', 'Interrupted: the service restarted. Send a message to continue.')
        return len(rows)

    def resume_waiting(self) -> list[str]:
        """Carry on runs that waited for the vault. Runs started by a task are carried on by the task. Call on the event loop."""
        resumed: list[str] = []
        if not self.s.vault.is_unlocked():
            return resumed
        for row in self.s.db.all("SELECT r.id FROM runs r JOIN conversations c ON c.id = r.conversation_id "
                                 "WHERE r.status = 'waiting_unlock' AND c.origin != 'task'"):
            self._set_run(row['id'], 'running')
            self._spawn(row['id'])
            resumed.append(row['id'])
        return resumed

    async def after_approval(self, approval: dict[str, Any], outcome: dict[str, Any]) -> None:
        run = self.run(approval['run_id'])
        if run['status'] != 'waiting_approval':
            return
        content = self._model_text(outcome['result']) if outcome.get('ok') else outcome.get('error', 'It failed.')
        self._add_message(run['conversation_id'], run['id'], 'tool', content, tool_call_id=approval['tool_call_id'], name=approval['tool'],
                          meta={'ok': bool(outcome.get('ok')), 'approval': approval['id'], 'declined': bool(outcome.get('declined'))})
        self._set_run(run['id'], 'running')
        self._spawn(run['id'])

    # the loop
    def _model_text(self, result: Any) -> str:
        text = json.dumps(self.s.vault.redact(result), ensure_ascii=False, default=str)
        return text if len(text) <= MODEL_RESULT_LIMIT else text[:MODEL_RESULT_LIMIT] + ' ... [cut short]'

    def _system(self, person_id: str) -> str:
        found = self.s.people.require(person_id)
        tz = self.s.timezone()
        try:
            status = self.s.gateway.status(person_id)
            snapshot = '\nWhere things stand now: ' + json.dumps({k: status.get(k) for k in ('you', 'brokers_known', 'requests', 'by_state', 'overdue', 'letters_waiting')}, ensure_ascii=False)
        except Problem:
            snapshot = ''
        autonomy = self.s.autonomy()
        words = ('ask: sending, recording on the person\'s behalf and changing their details wait for approval' if autonomy == 'ask'
                 else 'autonomous: you may send without approval; changing their details still waits for approval')
        return SYSTEM_PROMPT.format(person=found.display_name, today=datetime.now(ZoneInfo(tz)).strftime('%A %d %B %Y'), autonomy=words, status=snapshot)

    def _model_messages(self, run: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{'role': 'system', 'content': self._system(run['person_id'])}]
        for message in self.messages(run['conversation_id']):
            if message['role'] == 'assistant':
                if not message['content'] and not message['tool_calls']:
                    continue  # an empty reply (a model cut off before answering) says nothing, and some providers refuse it
                item: dict[str, Any] = {'role': 'assistant', 'content': message['content']}
                if message['tool_calls']:
                    item['tool_calls'] = message['tool_calls']
                out.append(item)
            elif message['role'] == 'tool':
                out.append({'role': 'tool', 'content': message['content'] or '', 'tool_call_id': message['tool_call_id']})
            elif message['role'] == 'user':
                out.append({'role': 'user', 'content': message['content'] or ''})
        return out

    def _unanswered(self, conversation_id: str) -> list[dict[str, Any]]:
        messages = self.messages(conversation_id)
        last = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]['role'] == 'assistant'), None)
        if last is None or not messages[last]['tool_calls']:
            return []
        answered = {m['tool_call_id'] for m in messages[last + 1:] if m['role'] == 'tool'}
        return [call for call in messages[last]['tool_calls'] if call['id'] not in answered]

    async def drive(self, run_id: str) -> dict[str, Any]:
        """Run until the model answers, an approval is needed, the run is stopped, or something fails."""
        try:
            return await self._drive(run_id)
        except Exception as problem:  # never leave a run "running" because of a bug
            self._set_run(run_id, 'failed', self.s.vault.redact(str(problem)) or type(problem).__name__)
            return self.run(run_id)

    async def _drive(self, run_id: str) -> dict[str, Any]:
        provider = None
        specs = tools.specs_for_model()
        limit = self.s.settings.agent_step_limit
        while True:
            run = self.run(run_id)
            if run['status'] != 'running':
                return run
            if run['stop_requested']:
                self._set_run(run_id, 'stopped', 'Stopped by the person. Results of tools already called are kept.')
                return self.run(run_id)
            pending = self._unanswered(run['conversation_id'])
            if pending:
                for call in pending:
                    if self.run(run_id)['stop_requested']:
                        break
                    name = call['function']['name']
                    raw = call['function'].get('arguments') or '{}'
                    try:
                        args = json.loads(raw) if isinstance(raw, str) else dict(raw)
                        if not isinstance(args, dict):
                            raise ValueError('not an object')
                    except ValueError:
                        self._add_message(run['conversation_id'], run_id, 'tool', 'Your arguments for ' + name + ' were not valid JSON. Call it again with a JSON object.',
                                          tool_call_id=call['id'], name=name, meta={'ok': False})
                        continue
                    if name not in {t['name'] for t in tools.catalogue()}:
                        self._add_message(run['conversation_id'], run_id, 'tool', 'There is no tool called ' + name + '.', tool_call_id=call['id'], name=name, meta={'ok': False})
                        continue
                    if tools.needs_approval(name, self.s.autonomy()):
                        approval = await anyio.to_thread.run_sync(functools.partial(
                            self.s.approvals.create, run['person_id'], name, args, run_id=run_id, tool_call_id=call['id']))
                        self._set_run(run_id, 'waiting_approval')
                        self.s.bus.publish('approval', person_id=run['person_id'], approval_id=approval['id'], status='pending')
                        return self.run(run_id)
                    try:
                        result = await self.s.actions.run(run['person_id'], name, args)
                        self._add_message(run['conversation_id'], run_id, 'tool', self._model_text(result), tool_call_id=call['id'], name=name, meta={'ok': True})
                    except VaultLocked:  # the call stays unanswered and is made again once the vault is unlocked
                        self._set_run(run_id, 'waiting_unlock', 'Waiting for unlock: ' + name + ' needs a secret and the vault is locked.')
                        return self.run(run_id)
                    except Problem as problem:
                        self._add_message(run['conversation_id'], run_id, 'tool', problem.message, tool_call_id=call['id'], name=name, meta={'ok': False})
                    except Exception as problem:
                        self._add_message(run['conversation_id'], run_id, 'tool', 'It failed: ' + (self.s.vault.redact(str(problem)) or type(problem).__name__),
                                          tool_call_id=call['id'], name=name, meta={'ok': False})
                continue
            if run['step'] >= limit:
                self._set_run(run_id, 'stopped', f'Stopped at the limit of {limit} steps. Tell the agent to continue if you want more.')
                return self.run(run_id)
            if provider is None:
                try:
                    config = self.s.llm_config()
                except VaultLocked:
                    self._set_run(run_id, 'waiting_unlock', 'Waiting for unlock: the model key is in the locked vault.')
                    return self.run(run_id)
                if config is None:
                    self._set_run(run_id, 'failed', 'No language model is connected. Settings, then Model.')
                    return self.run(run_id)
                provider = self.s.make_provider(config)
            try:
                completion = await provider.complete(self._model_messages(run), specs, max_tokens=REPLY_TOKENS)
            except ProviderError as problem:
                self._set_run(run_id, 'failed', 'The model could not answer (' + problem.kind + '): ' + self.s.vault.redact(problem.message))
                return self.run(run_id)
            if not completion.text and not completion.tool_calls:
                if completion.stop_reason in CUT_OFF:
                    try:
                        completion = await provider.complete(self._model_messages(run), specs, max_tokens=RETRY_TOKENS)
                    except ProviderError:
                        pass  # a model that allows less room says so; the person is told it ran out below
                if not completion.text and not completion.tool_calls:
                    self._set_run(run_id, 'failed', NO_ROOM if completion.stop_reason in CUT_OFF else 'The model sent back an empty answer. Ask again.')
                    return self.run(run_id)
            calls = [{'id': call.id, 'type': 'function', 'function': {'name': call.name, 'arguments':
                      call.raw_arguments if call.parse_error and call.raw_arguments is not None else json.dumps(call.arguments, ensure_ascii=False)}}
                     for call in completion.tool_calls]
            self._add_message(run['conversation_id'], run_id, 'assistant', self.s.vault.redact(completion.text) if completion.text else None,
                              tool_calls=calls or None, meta={'stop_reason': completion.stop_reason})
            self.s.db.execute('UPDATE runs SET step = step + 1, updated_at = ? WHERE id = ?', (_now(), run_id))
            if not calls:
                self._set_run(run_id, 'done')
                return self.run(run_id)
