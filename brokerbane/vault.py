"""Secrets: one file in the data directory, readable only by the service's user, never returned by the API.

Kept out of SQLite and out of the engine's state.json so a database dump, a bug report or a backup of the
engine data never carries them. `redact()` scrubs every known secret from text before it is stored or shown.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

HIDDEN = '[hidden]'


class SecretStore:
    def __init__(self, path: Path, env_smtp_password: str | None = None, env_llm_key: str | None = None):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._env_smtp = env_smtp_password
        self._env_llm = env_llm_key
        self._first_person: str | None = None

    @classmethod
    def from_env(cls, path: Path) -> SecretStore:
        return cls(path, os.environ.get('FDB_SMTP_PASS') or None, os.environ.get('BROKERBANE_LLM_API_KEY') or None)

    def set_first_person(self, person_id: str | None) -> None:
        """FDB_SMTP_PASS from the environment belongs to the first person only: each person sends from their own mailbox."""
        self._first_person = person_id

    # file access
    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding='utf-8') or '{}')

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix('.tmp')
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(temp, flags, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=1)
        os.replace(temp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:  # Windows has no POSIX modes; the file sits in the user's own profile
            pass

    def get(self, key: str) -> Any:
        with self._lock:
            return self._read().get(key)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            data = self._read()
            if value in (None, ''):
                data.pop(key, None)
            else:
                data[key] = value
            self._write(data)

    # the two secrets a person manages
    def llm_api_key(self) -> str | None:
        return self._env_llm or self.get('llm_api_key')

    def llm_key_source(self) -> str | None:
        return 'environment' if self._env_llm else 'stored' if self.get('llm_api_key') else None

    def set_llm_api_key(self, value: str | None) -> None:
        self.set('llm_api_key', value)

    def smtp_password(self, person_id: str) -> str | None:
        if self._env_smtp and person_id == self._first_person:
            return self._env_smtp
        return (self.get('smtp_password') or {}).get(person_id)

    def smtp_source(self, person_id: str) -> str | None:
        if self._env_smtp and person_id == self._first_person:
            return 'environment'
        return 'stored' if (self.get('smtp_password') or {}).get(person_id) else None

    def set_smtp_password(self, person_id: str, value: str | None) -> None:
        with self._lock:
            passwords = dict(self.get('smtp_password') or {})
            if value:
                passwords[person_id] = value
            else:
                passwords.pop(person_id, None)
            self.set('smtp_password', passwords or None)

    def known_values(self) -> list[str]:
        data = self._read()
        values = [self._env_smtp, self._env_llm, data.get('llm_api_key'), *(data.get('smtp_password') or {}).values()]
        return sorted({value for value in values if isinstance(value, str) and len(value) >= 4}, key=len, reverse=True)

    def redact(self, value: Any) -> Any:
        """Replace every stored or environment secret in text (or in strings nested in lists and dicts)."""
        secrets = self.known_values()
        if not secrets:
            return value
        return _scrub(value, secrets)


def _scrub(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, HIDDEN)
        return value
    if isinstance(value, list):
        return [_scrub(item, secrets) for item in value]
    if isinstance(value, dict):
        return {key: _scrub(item, secrets) for key, item in value.items()}
    return value
