"""The request journal: what changed in each request, and when.

The core keeps each request's current state and a prose log, but no reliable history. After every operation the
gateway compares each request with the snapshot taken last time and writes one event per change. Compliance,
response times, the monitoring dates and the monthly reports are all computed from these events.
"""
from __future__ import annotations

import time
from typing import Any

from .db import Database, dumps, loads

TRACKED = ('state', 'broker', 'law', 'sent_at', 'due_at', 'reminded', 'answers', 'via', 'notice_due')


def snapshot(request: dict[str, Any]) -> dict[str, Any]:
    return {key: request.get(key) for key in TRACKED}


class Journal:
    def __init__(self, db: Database):
        self.db = db

    def record(self, person_id: str, state: dict[str, Any], *, late: bool = False, now: int | None = None) -> list[dict[str, Any]]:
        """Compare `state` with the stored snapshots and journal every difference. Returns the new events."""
        at = int(now if now is not None else time.time())
        stored = {row['ref']: loads(row['snapshot']) for row in
                  self.db.all('SELECT ref, snapshot FROM request_snapshots WHERE person_id = ?', (person_id,))}
        requests = state.get('requests') or {}
        events: list[dict[str, Any]] = []

        def event(ref: str, broker: str, kind: str, before: str | None, after: str | None, when: int, detail: Any = None) -> None:
            events.append({'person_id': person_id, 'ref': ref, 'broker_key': broker, 'kind': kind, 'from_state': before,
                           'to_state': after, 'at': when, 'detail': detail, 'seen_late': int(late)})

        for ref, request in requests.items():
            now_snap, old = snapshot(request), stored.get(ref)
            broker = request.get('broker') or ''
            if old is None:
                event(ref, broker, 'created', None, now_snap['state'], at)
                if now_snap['sent_at']:
                    event(ref, broker, 'sent', None, now_snap['state'], int(now_snap['sent_at']))
                continue
            if old.get('state') != now_snap['state']:
                event(ref, broker, 'state', old.get('state'), now_snap['state'], at)
            if now_snap['sent_at'] and not old.get('sent_at'):
                event(ref, broker, 'sent', old.get('state'), now_snap['state'], int(now_snap['sent_at']))
            if now_snap['reminded'] and now_snap['reminded'] != old.get('reminded'):
                event(ref, broker, 'reminded', old.get('state'), now_snap['state'], int(now_snap['reminded']))
            old_answers, new_answers = list(old.get('answers') or []), list(now_snap['answers'] or [])
            if len(new_answers) > len(old_answers):
                event(ref, broker, 'answered', old.get('state'), now_snap['state'], at, new_answers[len(old_answers):])
        for ref, old in stored.items():
            if ref not in requests:
                event(ref, old.get('broker') or '', 'removed', old.get('state'), None, at)

        with self.db.transaction() as conn:
            for item in events:
                conn.execute('INSERT INTO request_events (person_id, ref, broker_key, from_state, to_state, at, kind, detail, seen_late) '
                             'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                             (item['person_id'], item['ref'], item['broker_key'], item['from_state'], item['to_state'], item['at'],
                              item['kind'], dumps(item['detail']), item['seen_late']))
            for ref, request in requests.items():
                snap = snapshot(request)
                if stored.get(ref) != snap:
                    conn.execute('INSERT OR REPLACE INTO request_snapshots (person_id, ref, snapshot) VALUES (?, ?, ?)',
                                 (person_id, ref, dumps(snap)))
            for ref in stored:
                if ref not in requests:
                    conn.execute('DELETE FROM request_snapshots WHERE person_id = ? AND ref = ?', (person_id, ref))
        return events

    def events(self, person_id: str | None = None, ref: str | None = None, since: int | None = None,
               until: int | None = None, broker_key: str | None = None) -> list[dict[str, Any]]:
        clauses, params = [], []
        for column, value in (('person_id', person_id), ('ref', ref), ('broker_key', broker_key)):
            if value is not None:
                clauses.append(f'{column} = ?')
                params.append(value)
        if since is not None:
            clauses.append('at >= ?')
            params.append(since)
        if until is not None:
            clauses.append('at < ?')
            params.append(until)
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        rows = self.db.all(f'SELECT * FROM request_events {where} ORDER BY at, id', params)
        for row in rows:
            row['detail'] = loads(row['detail'])
        return rows

    def last_state_change(self, person_id: str, ref: str, to_states: tuple[str, ...]) -> int | None:
        marks = ','.join('?' * len(to_states))
        return self.db.scalar(f"SELECT MAX(at) FROM request_events WHERE person_id = ? AND ref = ? AND kind IN ('state', 'created') "
                              f'AND to_state IN ({marks})', (person_id, ref, *to_states))
