"""SQLite storage for everything brokerbane keeps beside the engine's own state files.

One connection shared by every thread, guarded by a re-entrant lock: brokerbane is one process serving one
household, so simplicity beats throughput. The schema is versioned with PRAGMA user_version.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

MIGRATIONS: list[str] = [
    # 1: the whole first schema
    """
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

    CREATE TABLE people (
        id TEXT PRIMARY KEY, display_name TEXT NOT NULL, position INTEGER NOT NULL,
        created_at INTEGER NOT NULL, monitoring INTEGER NOT NULL DEFAULT 1,
        reinterval_days INTEGER NOT NULL DEFAULT 90, report_email INTEGER NOT NULL DEFAULT 0
    );

    CREATE TABLE request_snapshots (
        person_id TEXT NOT NULL, ref TEXT NOT NULL, snapshot TEXT NOT NULL, PRIMARY KEY (person_id, ref)
    );
    CREATE TABLE request_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, person_id TEXT NOT NULL, ref TEXT NOT NULL, broker_key TEXT NOT NULL,
        from_state TEXT, to_state TEXT, at INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT,
        seen_late INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX request_events_person ON request_events (person_id, at);
    CREATE INDEX request_events_broker ON request_events (broker_key, ref);

    CREATE TABLE custom_removals (
        id TEXT PRIMARY KEY, person_id TEXT NOT NULL, url TEXT NOT NULL, site TEXT NOT NULL, note TEXT,
        status TEXT NOT NULL, found TEXT, contact_email TEXT, contact_form TEXT, contact_source TEXT,
        broker_key TEXT, ref TEXT, form_text TEXT, error TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
    );

    CREATE TABLE reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT, person_id TEXT NOT NULL, period TEXT NOT NULL,
        created_at INTEGER NOT NULL, data TEXT NOT NULL, emailed_at INTEGER, UNIQUE (person_id, period)
    );

    CREATE TABLE registry_flags (broker_key TEXT PRIMARY KEY, flags TEXT NOT NULL, fetched_at INTEGER NOT NULL);

    CREATE TABLE conversations (
        id TEXT PRIMARY KEY, person_id TEXT NOT NULL, title TEXT NOT NULL, origin TEXT NOT NULL,
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
    );
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL, run_id TEXT, role TEXT NOT NULL,
        content TEXT, tool_calls TEXT, tool_call_id TEXT, name TEXT, meta TEXT, created_at INTEGER NOT NULL
    );
    CREATE INDEX messages_conversation ON messages (conversation_id, id);
    CREATE TABLE runs (
        id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, person_id TEXT NOT NULL, status TEXT NOT NULL,
        step INTEGER NOT NULL DEFAULT 0, error TEXT, stop_requested INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
    );

    CREATE TABLE approvals (
        id TEXT PRIMARY KEY, person_id TEXT NOT NULL, run_id TEXT, task_run_id TEXT, tool TEXT NOT NULL,
        args TEXT NOT NULL, tool_call_id TEXT, summary TEXT NOT NULL, status TEXT NOT NULL, result TEXT,
        created_at INTEGER NOT NULL, decided_at INTEGER
    );

    CREATE TABLE tasks (
        id TEXT PRIMARY KEY, person_id TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, params TEXT NOT NULL,
        schedule TEXT, enabled INTEGER NOT NULL DEFAULT 1, next_run_at INTEGER, last_run_id TEXT,
        last_skip_at INTEGER, created_at INTEGER NOT NULL
    );
    CREATE TABLE task_runs (
        id TEXT PRIMARY KEY, task_id TEXT, person_id TEXT NOT NULL, kind TEXT NOT NULL, trigger TEXT NOT NULL,
        status TEXT NOT NULL, started_at INTEGER NOT NULL, finished_at INTEGER, result TEXT, summary TEXT,
        log TEXT NOT NULL DEFAULT '', conversation_id TEXT
    );
    CREATE INDEX task_runs_task ON task_runs (task_id, started_at);

    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, last_seen INTEGER NOT NULL
    );
    CREATE TABLE login_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, address TEXT NOT NULL, at INTEGER NOT NULL);
    """,
    # 2: v2 (sending limits, mailbox state, broker sources)
    """
    CREATE TABLE send_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, person_id TEXT NOT NULL, mailbox TEXT NOT NULL, at INTEGER NOT NULL,
        how TEXT NOT NULL CHECK (how IN ('auto', 'manual')), ref TEXT
    );
    CREATE INDEX send_log_mailbox ON send_log (person_id, mailbox, at);

    CREATE TABLE mailbox_state (
        person_id TEXT NOT NULL, mailbox TEXT NOT NULL, first_used_at INTEGER, paused_until INTEGER,
        reduced_until INTEGER, pause_reason TEXT, next_send_at INTEGER,
        PRIMARY KEY (person_id, mailbox)
    );

    CREATE TABLE broker_sources (
        key TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER, page TEXT, file_name TEXT
    );
    """,
]


def dumps(value: Any) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def loads(value: str | None, default: Any = None) -> Any:
    return default if value in (None, '') else json.loads(value)


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute('PRAGMA journal_mode=WAL')
        self._conn.execute('PRAGMA foreign_keys=ON')
        self._conn.execute('PRAGMA busy_timeout=30000')
        self.migrate()

    @property
    def version(self) -> int:
        return self._conn.execute('PRAGMA user_version').fetchone()[0]

    def migrate(self) -> int:
        with self._lock:
            applied = 0
            for number, script in enumerate(MIGRATIONS, start=1):
                if number <= self.version:
                    continue
                self._conn.executescript('BEGIN;' + script + f'PRAGMA user_version={number};COMMIT;')
                applied += 1
            return applied

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                yield self._conn
            except BaseException:
                self._conn.execute('ROLLBACK')
                raise
            self._conn.execute('COMMIT')

    def execute(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def all(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    def scalar(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> Any:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
            return row[0] if row else None

    def writable(self) -> bool:
        try:
            with self.transaction() as conn:
                conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('_health', '1')")
            return True
        except sqlite3.Error:
            return False

    # settings saved from the dashboard
    def get_setting(self, key: str, default: Any = None) -> Any:
        value = self.scalar('SELECT value FROM settings WHERE key = ?', (key,))
        return default if value is None else json.loads(value)

    def set_setting(self, key: str, value: Any) -> None:
        if value is None:
            self.execute('DELETE FROM settings WHERE key = ?', (key,))
        else:
            self.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (key, dumps(value)))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
