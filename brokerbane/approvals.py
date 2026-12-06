"""Approvals: an action that waits for the person, decided exactly once, then the run or task that asked resumes."""
from __future__ import annotations

import secrets
import time
from typing import Any

from .db import dumps, loads
from .errors import Problem, VaultLocked

DECLINED = 'The person declined this action. Do not try it again unless they ask.'


class Approvals:
    def __init__(self, services: Any):
        self.s = services

    @staticmethod
    def _row(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        row = dict(row)
        row['args'], row['summary'], row['result'] = loads(row['args'], {}), loads(row['summary'], {}), loads(row['result'])
        return row

    def create(self, person_id: str, tool: str, args: dict[str, Any], *, run_id: str | None = None,
               task_run_id: str | None = None, tool_call_id: str | None = None) -> dict[str, Any]:
        approval_id = 'ap-' + secrets.token_hex(5)
        summary = self.s.actions.summarise(person_id, tool, args)
        self.s.db.execute('INSERT INTO approvals (id, person_id, run_id, task_run_id, tool, args, tool_call_id, summary, status, created_at) '
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                          (approval_id, person_id, run_id, task_run_id, tool, dumps(args), tool_call_id, dumps(summary), int(time.time())))
        approval = self.get(approval_id)
        self.s.bus.publish('approval', person_id=person_id, approval_id=approval_id, status='pending')
        return approval

    def get(self, approval_id: str) -> dict[str, Any] | None:
        return self._row(self.s.db.one('SELECT * FROM approvals WHERE id = ?', (approval_id,)))

    def list(self, person_id: str | None = None, status: str | None = 'pending') -> list[dict[str, Any]]:
        clauses, params = [], []
        if person_id:
            clauses.append('person_id = ?')
            params.append(person_id)
        if status:
            clauses.append('status = ?')
            params.append(status)
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        return [self._row(r) for r in self.s.db.all(f'SELECT * FROM approvals {where} ORDER BY created_at DESC LIMIT 200', params)]

    def pending_counts(self) -> dict[str, int]:
        return {r['person_id']: r['n'] for r in self.s.db.all("SELECT person_id, COUNT(*) AS n FROM approvals WHERE status = 'pending' GROUP BY person_id")}

    async def decide(self, approval_id: str, approve: bool) -> dict[str, Any]:
        """Approve (run the action once, with the arguments shown) or decline. A decided approval cannot be decided again."""
        status = 'approved' if approve else 'declined'
        claimed = self.s.db.execute("UPDATE approvals SET status = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
                                    (status, int(time.time()), approval_id)).rowcount
        if claimed != 1:
            if self.get(approval_id) is None:
                raise Problem('No such approval.', status=404)
            raise Problem('This approval was already decided.', status=409)
        approval = self.get(approval_id)
        outcome: dict[str, Any]
        if approve:
            try:
                result = await self.s.actions.run(approval['person_id'], approval['tool'], approval['args'], trigger='approval')
                outcome = {'ok': True, 'result': result}
            except VaultLocked:  # nothing ran: the approval stays open until the vault is unlocked
                self.s.db.execute("UPDATE approvals SET status = 'pending', decided_at = NULL WHERE id = ?", (approval_id,))
                raise
            except Problem as problem:
                outcome = {'ok': False, 'error': problem.message}
            except Exception as problem:  # the action failed; the run still hears about it
                outcome = {'ok': False, 'error': self.s.vault.redact(str(problem)) or type(problem).__name__}
            if not outcome['ok']:
                self.s.db.execute("UPDATE approvals SET status = 'failed' WHERE id = ?", (approval_id,))
        else:
            outcome = {'ok': False, 'declined': True, 'error': DECLINED}
        self.s.db.execute('UPDATE approvals SET result = ? WHERE id = ?', (dumps(outcome), approval_id))
        approval = self.get(approval_id)
        self.s.bus.publish('approval', person_id=approval['person_id'], approval_id=approval_id, status=approval['status'])
        if approval['run_id']:
            await self.s.agent.after_approval(approval, outcome)
        if approval['task_run_id']:
            await self.s.tasks.after_approval(approval, outcome)
        return approval
