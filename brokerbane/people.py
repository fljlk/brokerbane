"""The household: one or more people per instance, each with their own engine folder and records."""
from __future__ import annotations

import secrets
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .broker_list import BrokerList
from .config import Settings
from .db import Database
from .errors import Problem

MAX_PEOPLE = 10
PER_PERSON_TABLES = ('request_snapshots', 'request_events', 'custom_removals', 'reports', 'runs', 'approvals', 'tasks', 'task_runs', 'send_log', 'mailbox_state')
PER_PERSON_SETTINGS = ('pacing:', 'inbox:', 'inboxlast:', 'inboxlisted:', 'sendjob:')


@dataclass
class Person:
    id: str
    display_name: str
    position: int
    created_at: int
    monitoring: bool
    reinterval_days: int
    report_email: bool

    def public(self) -> dict[str, Any]:
        return asdict(self)


def _person(row: dict[str, Any]) -> Person:
    return Person(id=row['id'], display_name=row['display_name'], position=row['position'], created_at=row['created_at'],
                  monitoring=bool(row['monitoring']), reinterval_days=row['reinterval_days'], report_email=bool(row['report_email']))


class People:
    def __init__(self, db: Database, settings: Settings, vault: Any = None):
        self.db = db
        self.settings = settings
        self.vault = vault
        self.broker_list = BrokerList(settings.data_dir, db, lambda: [self.engine_home(person.id) for person in self.list()])

    def engine_home(self, person_id: str) -> Path:
        path = self.settings.data_dir / 'people' / person_id / 'engine'
        path.mkdir(parents=True, exist_ok=True)
        return path

    def list(self) -> list[Person]:
        return [_person(row) for row in self.db.all('SELECT * FROM people ORDER BY position, created_at')]

    def get(self, person_id: str) -> Person | None:
        row = self.db.one('SELECT * FROM people WHERE id = ?', (person_id,))
        return _person(row) if row else None

    def require(self, person_id: str) -> Person:
        person = self.get(person_id)
        if person is None:
            raise Problem('No such person in this household.', status=404)
        return person

    def first(self) -> Person | None:
        people = self.list()
        return people[0] if people else None

    def ensure_one(self, display_name: str = 'Me') -> Person:
        return self.first() or self.create(display_name)

    def create(self, display_name: str) -> Person:
        name = ' '.join(str(display_name or '').split())[:60]
        if not name:
            raise Problem('Give the person a name to show in the switcher.')
        if len(self.list()) >= MAX_PEOPLE:
            raise Problem(f'An instance looks after at most {MAX_PEOPLE} people.')
        person_id = 'p' + secrets.token_hex(3)
        position = (self.db.scalar('SELECT MAX(position) FROM people') or 0) + 1
        self.db.execute('INSERT INTO people (id, display_name, position, created_at) VALUES (?, ?, ?, ?)',
                        (person_id, name, position, int(time.time())))
        self.broker_list.seed(self.engine_home(person_id))
        return self.require(person_id)

    def rename(self, person_id: str, display_name: str) -> Person:
        self.require(person_id)
        name = ' '.join(str(display_name or '').split())[:60]
        if not name:
            raise Problem('The name cannot be empty.')
        self.db.execute('UPDATE people SET display_name = ? WHERE id = ?', (name, person_id))
        return self.require(person_id)

    def update_preferences(self, person_id: str, *, monitoring: bool | None = None, reinterval_days: int | None = None,
                           report_email: bool | None = None) -> Person:
        person = self.require(person_id)
        days = person.reinterval_days if reinterval_days is None else int(reinterval_days)
        if not 30 <= days <= 365:
            raise Problem('The re-request interval must be between 30 and 365 days.')
        self.db.execute('UPDATE people SET monitoring = ?, reinterval_days = ?, report_email = ? WHERE id = ?',
                        (int(person.monitoring if monitoring is None else monitoring), days,
                         int(person.report_email if report_email is None else report_email), person_id))
        return self.require(person_id)

    def remove(self, person_id: str, confirm_name: str) -> None:
        person = self.require(person_id)
        if ' '.join(str(confirm_name or '').split()) != person.display_name:
            raise Problem('Type the person\'s name exactly to confirm. Nothing was deleted.')
        if len(self.list()) == 1:
            raise Problem('An instance needs at least one person. Add someone else first.')
        with self.db.transaction() as conn:
            conversations = [row[0] for row in conn.execute('SELECT id FROM conversations WHERE person_id = ?', (person_id,))]
            for conversation in conversations:
                conn.execute('DELETE FROM messages WHERE conversation_id = ?', (conversation,))
            conn.execute('DELETE FROM conversations WHERE person_id = ?', (person_id,))
            for table in PER_PERSON_TABLES:
                conn.execute(f'DELETE FROM {table} WHERE person_id = ?', (person_id,))
            for prefix in PER_PERSON_SETTINGS:
                conn.execute('DELETE FROM settings WHERE key = ?', (prefix + person_id,))
            conn.execute('DELETE FROM people WHERE id = ?', (person_id,))
        if self.vault is not None:
            self.vault.forget_person(person_id)  # the mailbox password and any other credential of theirs
        shutil.rmtree(self.settings.data_dir / 'people' / person_id, ignore_errors=True)
