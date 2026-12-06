"""Secrets: one encrypted file in the data directory, opened by the sign-in password, never returned by the API.

Kept out of SQLite and out of the engine's state.json so a database dump, a bug report or a backup of the engine
data never carries them. `redact()` scrubs every known secret from text before it is stored or shown.

File format (version 2)::

    {"version": 2,
     "kdf": {"name": "scrypt", "n": 131072, "r": 8, "p": 1, "salt": "<base64>"},
     "wrapped_key": {"nonce": "<base64>", "ct": "<base64>"},     # the random 32-byte data key under the scrypt key
     "password_hash": "scrypt$...",                              # the sign-in check; its own salt, never the key
     "entries": {"<name>": {"nonce": "<base64>", "ct": "<base64>"}}}

Each entry is AES-256-GCM under the data key with its own nonce and its name as associated data, so a value
copied into another slot fails to decrypt. The data key lives in one `bytearray`, only between unlock and lock,
and is overwritten when the vault locks (best effort: Python cannot promise to wipe every copy).
Entry names are readable without the key, which is how "is a password stored?" is answered while locked.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import secrets as randomness
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .errors import Problem, VaultLocked

HIDDEN = '[hidden]'
VERSION = 2
KDF_N, KDF_R, KDF_P = 2 ** 17, 8, 1
KEY_AAD = b'brokerbane vault: wrapped data key'
MAX_N = 2 ** 20
IDLE_CHOICES: dict[str, int | None] = {'restart': None, '1h': 3600, '8h': 8 * 3600, '24h': 24 * 3600}
IDLE_LABELS = {'restart': 'Until the service restarts', '1h': 'After 1 hour without use', '8h': 'After 8 hours without use', '24h': 'After 24 hours without use'}


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode('ascii')


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode('ascii'), validate=True)


def _derive(password: str, kdf: dict[str, Any]) -> bytes:
    n, r, p = int(kdf['n']), int(kdf['r']), int(kdf['p'])
    if not (2 <= n <= MAX_N) or n & (n - 1) or not (1 <= r <= 16) or not (1 <= p <= 16):
        raise Problem('The secrets file has unusable key settings.', status=500)
    return hashlib.scrypt(str(password).encode('utf-8'), salt=_unb64(kdf['salt']), n=n, r=r, p=p, maxmem=256 * 1024 * 1024 + 128 * n * r, dklen=32)


def _new_kdf() -> dict[str, Any]:
    return {'name': 'scrypt', 'n': KDF_N, 'r': KDF_R, 'p': KDF_P, 'salt': _b64(randomness.token_bytes(16))}


def _seal(key: bytes | bytearray, aad: bytes, value: bytes) -> dict[str, str]:
    nonce = randomness.token_bytes(12)
    return {'nonce': _b64(nonce), 'ct': _b64(AESGCM(key).encrypt(nonce, value, aad))}


def _open(key: bytes | bytearray, aad: bytes, sealed: dict[str, str]) -> bytes | None:
    try:
        return AESGCM(key).decrypt(_unb64(sealed['nonce']), _unb64(sealed['ct']), aad)
    except (InvalidTag, ValueError, KeyError, TypeError, binascii.Error):
        return None


def _unwrap(data: dict[str, Any], password: str) -> bytes:
    """The data key, from the password. A wrong password and a damaged file both fail the same way."""
    try:
        key = _open(_derive(password, data['kdf']), KEY_AAD, data['wrapped_key'])
    except KeyError:
        key = None
    if key is None or len(key) != 32:
        raise Problem('That password does not open the vault.', status=401)
    return key


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, list | tuple):
        return [text for item in value for text in _strings(item)]
    return []


def person_entry(name: str, person_id: str) -> bool:
    """Whether an entry belongs to one person: `smtp_password:<id>` and any mailbox credential `mail_*:<id>`."""
    return name == 'smtp_password:' + person_id or (name.startswith('mail_') and name.endswith(':' + person_id))


class SecretStore:
    def __init__(self, path: Path, env_smtp_password: str | None = None, env_llm_key: str | None = None, *,
                 clock: Callable[[], float] = time.monotonic, env_classifier_key: str | None = None):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._env_smtp = env_smtp_password
        self._env_llm = env_llm_key
        self._env_classifier = env_classifier_key
        self._first_person: str | None = None
        self._key: bytearray | None = None
        self._clock = clock
        self._last_use = clock()
        self.idle_seconds: int | None = None   # None: stay unlocked until the service restarts
        self.on_unlock: Callable[[], None] | None = None

    @classmethod
    def from_env(cls, path: Path) -> SecretStore:
        return cls(path, os.environ.get('FDB_SMTP_PASS') or None, os.environ.get('BROKERBANE_LLM_API_KEY') or None,
                   env_classifier_key=os.environ.get('BROKERBANE_CLASSIFIER_API_KEY') or None)

    def set_first_person(self, person_id: str | None) -> None:
        """FDB_SMTP_PASS from the environment belongs to the first person only: each person sends from their own mailbox."""
        self._first_person = person_id

    # the file
    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        text = self.path.read_text(encoding='utf-8').strip()
        if not text:
            return {}
        try:
            data = json.loads(text)
        except ValueError:
            raise Problem('The secrets file is damaged and cannot be read.', status=500) from None
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _is_v2(data: dict[str, Any]) -> bool:
        return data.get('version') == VERSION and isinstance(data.get('entries'), dict)

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix('.tmp')
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            replacing_plain = self.path.exists() and not self._is_v2(self._read())
        except Problem:
            replacing_plain = False
        if replacing_plain:
            self._scrub_file()
        os.replace(temp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:  # Windows has no POSIX modes; the file sits in the user's own profile
            pass

    def _scrub_file(self) -> None:
        """Overwrite the file about to be replaced, so a plain v1 file does not linger in freed disk blocks."""
        try:
            size = self.path.stat().st_size
            with open(self.path, 'r+b') as handle:
                handle.write(b'\0' * size)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError:
            pass

    # state
    def _expired(self) -> bool:
        return self.idle_seconds is not None and self._clock() - self._last_use > self.idle_seconds

    def check_idle(self) -> bool:
        """Lock when the idle time has run out. True when the vault is locked afterwards."""
        with self._lock:
            if self._key is not None and self._expired():
                self.lock()
            return self._key is None

    def is_unlocked(self) -> bool:
        self.check_idle()
        return self._key is not None

    def touch(self) -> None:
        """The person used the dashboard: the idle time starts again."""
        self._last_use = self._clock()

    def lock(self) -> None:
        with self._lock:
            if self._key is not None:
                for index in range(len(self._key)):
                    self._key[index] = 0
                self._key = None

    def initialised(self) -> bool:
        return self._is_v2(self._read())

    def needs_migration(self) -> bool:
        data = self._read()
        return bool(data) and not self._is_v2(data)

    def unlock(self, password: str) -> None:
        """Open the vault with the sign-in password. The first unlock creates it, or encrypts a plain file from v1."""
        password = str(password or '')
        if not password:
            raise Problem('That password does not open the vault.', status=401)
        with self._lock:
            data = self._read()
            was_locked = not self.is_unlocked()
            if self._is_v2(data):
                key = bytearray(_unwrap(data, password))
            elif not data or not any(value not in (None, '') for key_, value in data.items() if key_ != 'password_hash'):
                key = bytearray(self._create(password, password_hash=data.get('password_hash')))
            else:
                key = bytearray(self._migrate(data, password))
            self.lock()
            self._key = key
            self.touch()
        if was_locked and self.on_unlock:
            self.on_unlock()

    def _create(self, password: str, entries: dict[str, Any] | None = None, password_hash: str | None = None) -> bytes:
        kdf, key = _new_kdf(), randomness.token_bytes(32)
        data: dict[str, Any] = {'version': VERSION, 'kdf': kdf, 'wrapped_key': _seal(_derive(password, kdf), KEY_AAD, key),
                                'entries': {name: self._encrypt(key, name, value) for name, value in (entries or {}).items()}}
        if password_hash:
            data['password_hash'] = password_hash
        self._write(data)
        return key

    def _migrate(self, plain: dict[str, Any], password: str) -> bytes:
        """v1 kept `{name: value}` in plain JSON, with the mailbox passwords as one `{person_id: value}` map."""
        entries: dict[str, Any] = {}
        for name, value in plain.items():
            if name == 'password_hash' or value in (None, ''):
                continue
            if name == 'smtp_password' and isinstance(value, dict):
                entries.update({'smtp_password:' + person: secret for person, secret in value.items() if secret})
            else:
                entries[name] = value
        return self._create(password, entries, plain.get('password_hash'))

    @staticmethod
    def _encrypt(key: bytes | bytearray, name: str, value: Any) -> dict[str, str]:
        return _seal(key, name.encode('utf-8'), json.dumps(value).encode('utf-8'))

    def change_password(self, current: str, new: str, new_hash: str | None = None) -> None:
        """Wrap the same data key under the new password. No secret is re-encrypted."""
        with self._lock:
            data = self._read()
            if not self._is_v2(data):
                raise Problem('There is no vault to re-wrap yet. Sign in again first.', status=409)
            key = _unwrap(data, current)
            kdf = _new_kdf()
            data['kdf'], data['wrapped_key'] = kdf, _seal(_derive(new, kdf), KEY_AAD, key)
            if new_hash:
                data['password_hash'] = new_hash
            self._write(data)

    # the sign-in check, stored beside the vault but never used as a key
    def password_hash(self) -> str | None:
        return self._read().get('password_hash') or None

    def set_password_hash(self, value: str) -> None:
        with self._lock:
            data = self._read()
            data['password_hash'] = value
            self._write(data)

    # entries
    def _entries(self) -> dict[str, Any]:
        data = self._read()
        if self._is_v2(data):
            return data['entries']
        names: dict[str, Any] = {}  # a plain v1 file: its names are visible too, the mailbox passwords as one map
        for name, value in data.items():
            if name == 'password_hash' or value in (None, ''):
                continue
            if name == 'smtp_password' and isinstance(value, dict):
                names.update({'smtp_password:' + person: True for person, secret in value.items() if secret})
            else:
                names[name] = True
        return names

    def names(self) -> list[str]:
        return sorted(self._entries())

    def has(self, key: str) -> bool:
        """Whether a secret is stored under this name. Works while locked: names are not secret."""
        return key in self._entries()

    def get(self, key: str) -> Any:
        with self._lock:
            data = self._read()
            if not self._is_v2(data):  # a plain v1 file waits for the first sign-in to be encrypted
                if self.has(key):
                    raise VaultLocked()
                return None
            if key not in data['entries']:
                return None
            if not self.is_unlocked():
                raise VaultLocked()
            raw = _open(self._key, key.encode('utf-8'), data['entries'][key])
            return None if raw is None else json.loads(raw)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            data = self._read()
            if value in (None, ''):
                if not self._is_v2(data):
                    if self.has(key):
                        raise VaultLocked()
                    return
                if data['entries'].pop(key, None) is not None:  # forgetting needs no key
                    self._write(data)
                return
            if not self.is_unlocked() or not self._is_v2(data):
                raise VaultLocked()
            data['entries'][key] = self._encrypt(self._key, key, value)
            self._write(data)

    def forget_person(self, person_id: str, keep: tuple[str, ...] = ()) -> list[str]:
        """Delete every secret that belongs to one person (their mailbox credentials), except names starting with `keep`
        (the credential of a forwarding mailbox survives hands-off mode). Works while locked."""
        with self._lock:
            data = self._read()
            if not self._is_v2(data):
                return []
            gone = [name for name in data['entries'] if person_entry(name, person_id) and not name.startswith(keep)]
            for name in gone:
                del data['entries'][name]
            if gone:
                self._write(data)
            return gone

    def forget_everything(self) -> None:
        """Password reset: nothing can be read without the old password, so the secrets and the sign-in check go."""
        with self._lock:
            self.lock()
            if self.path.exists():
                self._scrub_file()
                self.path.unlink()

    # the two secrets a person manages
    def llm_api_key(self) -> str | None:
        return self._env_llm or self.get('llm_api_key')

    def llm_key_source(self) -> str | None:
        return 'environment' if self._env_llm else 'stored' if self.has('llm_api_key') else None

    def set_llm_api_key(self, value: str | None) -> None:
        self.set('llm_api_key', value)

    def classifier_api_key(self) -> str | None:
        return self._env_classifier or self.get('classifier_api_key')

    def classifier_key_source(self) -> str | None:
        return 'environment' if self._env_classifier else 'stored' if self.has('classifier_api_key') else None

    def set_classifier_api_key(self, value: str | None) -> None:
        self.set('classifier_api_key', value)

    def smtp_password(self, person_id: str) -> str | None:
        if self._env_smtp and person_id == self._first_person:
            return self._env_smtp
        return self.get('smtp_password:' + person_id)

    def smtp_source(self, person_id: str) -> str | None:
        if self._env_smtp and person_id == self._first_person:
            return 'environment'
        return 'stored' if self.has('smtp_password:' + person_id) else None

    def set_smtp_password(self, person_id: str, value: str | None) -> None:
        self.set('smtp_password:' + person_id, value)

    def needs_unlock(self, person_id: str) -> bool:
        """True when the vault is locked and holds a credential of this person's, so work for them would have to wait."""
        return not self.is_unlocked() and any(person_entry(name, person_id) for name in self._entries())

    # what Settings shows
    def environment_secrets(self) -> list[dict[str, str]]:
        found = []
        if self._env_smtp:
            found.append({'name': 'Mailbox password of the first person', 'variable': 'FDB_SMTP_PASS'})
        if self._env_llm:
            found.append({'name': 'Model API key', 'variable': 'BROKERBANE_LLM_API_KEY'})
        if self._env_classifier:
            found.append({'name': 'Reply classifier API key', 'variable': 'BROKERBANE_CLASSIFIER_API_KEY'})
        return found

    def status(self) -> dict[str, Any]:
        return {'unlocked': self.is_unlocked(), 'initialised': self.initialised(), 'needs_migration': self.needs_migration(),
                'entries': len(self._entries())}

    # export for rolling back to v1
    def export_plain(self, password: str) -> dict[str, Any]:
        """The v1 layout, in plain text, for going back to the previous release. Needs the password, not the unlocked vault."""
        data = self._read()
        if not self._is_v2(data):
            return {key: value for key, value in data.items() if value not in (None, '')}
        key = _unwrap(data, password)
        out: dict[str, Any] = {}
        passwords: dict[str, str] = {}
        for name, sealed in data['entries'].items():
            raw = _open(key, name.encode('utf-8'), sealed)
            if raw is None:
                continue
            value = json.loads(raw)
            if name.startswith('smtp_password:'):
                passwords[name.split(':', 1)[1]] = value
            else:
                out[name] = value
        if passwords:
            out['smtp_password'] = passwords
        if data.get('password_hash'):
            out['password_hash'] = data['password_hash']
        return out

    # redaction
    def known_values(self) -> list[str]:
        """Every string the store holds (nested values included) and the environment secrets, longest first."""
        values: list[str | None] = [self._env_smtp, self._env_llm, self._env_classifier]
        with self._lock:
            data = self._read()
            if self._key is not None and self._is_v2(data):
                for name, sealed in data['entries'].items():
                    raw = _open(self._key, name.encode('utf-8'), sealed)
                    if raw is not None:
                        values.extend(_strings(json.loads(raw)))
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
