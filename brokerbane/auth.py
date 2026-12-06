"""Signing in: one password per instance, sessions in an HTTP-only cookie, throttled guessing.

The password comes from BROKERBANE_PASSWORD when set (it cannot then be changed from the dashboard), otherwise the
first visitor chooses one. It is kept as a salted scrypt hash in the secrets file, never in the database. The same password opens the vault
(vault.py): it derives the key-encrypting key with its own salt, so the stored hash is no help in opening it.
Signing in unlocks the vault; the last session signing out locks it.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from .errors import Problem

SESSION_DAYS = 30
MIN_LENGTH = 12
WINDOW = 600
MAX_FAILURES = 5
COOKIE = 'bb_session'
N, R, P = 2 ** 15, 8, 1


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode('utf-8'), salt=salt, n=N, r=R, p=P, maxmem=128 * 1024 * 1024, dklen=32)
    return f'scrypt${N}${R}${P}${salt.hex()}${digest.hex()}'


def check_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split('$')
        candidate = hashlib.scrypt(password.encode('utf-8'), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                                   maxmem=128 * 1024 * 1024, dklen=len(bytes.fromhex(digest)))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate.hex(), digest)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


class Auth:
    def __init__(self, services: Any):
        self.s = services

    @property
    def from_env(self) -> bool:
        return bool(self.s.settings.password)

    def setup_needed(self) -> bool:
        return not self.from_env and not self.s.vault.password_hash()

    def setup(self, password: str) -> str:
        if not self.setup_needed():
            raise Problem('A password is already set.', status=409)
        self._check_strength(password)
        self.s.vault.unlock(password)  # creates the vault under this password
        self.s.vault.set_password_hash(hash_password(password))
        return self.create_session()

    @staticmethod
    def _check_strength(password: str) -> None:
        if len(str(password or '')) < MIN_LENGTH:
            raise Problem(f'Use at least {MIN_LENGTH} characters. A few unrelated words make a good one.')

    def verify(self, password: str) -> bool:
        if self.from_env:
            return hmac.compare_digest(str(password or '').encode('utf-8'), self.s.settings.password.encode('utf-8'))
        stored = self.s.vault.password_hash()
        return bool(stored) and check_password(str(password or ''), stored)

    def throttled(self, address: str, now: float | None = None) -> bool:
        now = now or time.time()
        self.s.db.execute('DELETE FROM login_attempts WHERE at < ?', (int(now - WINDOW),))
        return (self.s.db.scalar('SELECT COUNT(*) FROM login_attempts WHERE address = ? AND at >= ?', (address, int(now - WINDOW))) or 0) >= MAX_FAILURES

    def _check(self, password: str, address: str) -> None:
        """The throttled password check shared by signing in and unlocking."""
        if self.setup_needed():
            raise Problem('Choose a password first.', status=409)
        if self.throttled(address):
            raise Problem('Too many wrong passwords. Try again in ten minutes.', status=429)
        if not self.verify(password):
            self.s.db.execute('INSERT INTO login_attempts (address, at) VALUES (?, ?)', (address, int(time.time())))
            raise Problem('That password is not right.', status=401)

    def login(self, password: str, address: str) -> str:
        self._check(password, address)
        try:
            self.s.vault.unlock(password)  # also encrypts a v1 secrets file the first time
        except Problem:
            pass  # signed in, vault still locked: the password no longer matches it (BROKERBANE_PASSWORD was changed)
        return self.create_session()

    def unlock(self, password: str, address: str) -> None:
        """Unlock the vault again with the sign-in password (after Lock now or an idle lock)."""
        self._check(password, address)
        self.s.vault.unlock(password)

    def create_session(self) -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        self.s.db.execute('INSERT INTO sessions (token_hash, created_at, expires_at, last_seen) VALUES (?, ?, ?, ?)',
                          (_token_hash(token), now, now + SESSION_DAYS * 86400, now))
        return token

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        row = self.s.db.one('SELECT expires_at FROM sessions WHERE token_hash = ?', (_token_hash(token),))
        if row is None or row['expires_at'] < time.time():
            return False
        self.s.vault.touch()
        self.s.db.execute('UPDATE sessions SET last_seen = ? WHERE token_hash = ?', (int(time.time()), _token_hash(token)))
        return True

    def logout(self, token: str | None) -> None:
        if token:
            self.s.db.execute('DELETE FROM sessions WHERE token_hash = ?', (_token_hash(token),))
        if not self.s.db.scalar('SELECT 1 FROM sessions WHERE expires_at > ?', (int(time.time()),)):
            self.s.vault.lock()  # the last session signed out

    def change_password(self, current: str, new: str, keep_token: str | None) -> None:
        if self.from_env:
            raise Problem('The password is set by the environment (BROKERBANE_PASSWORD) and cannot be changed here.', status=409)
        if not self.verify(current):
            raise Problem('The current password is not right.', status=401)
        self._check_strength(new)
        new_hash = hash_password(new)
        if self.s.vault.initialised():
            self.s.vault.change_password(current, new, new_hash)  # the data key is re-wrapped, no secret is re-encrypted
        else:
            self.s.vault.set_password_hash(new_hash)
        keep = _token_hash(keep_token) if keep_token else ''
        self.s.db.execute('DELETE FROM sessions WHERE token_hash != ?', (keep,))
