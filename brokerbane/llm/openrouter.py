"""Signing in with OpenRouter: OAuth with PKCE (S256), so no API key is typed or copied.

`start` makes a random state, a code verifier and its S256 challenge, keeps the verifier here (in memory, for
ten minutes, single use) and returns the address of OpenRouter's sign-in page. `finish` trades the code
OpenRouter sends back for an API key, using the verifier. The transport is injectable for tests.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from collections.abc import Callable
from urllib.parse import urlencode

import httpx

AUTH_URL = 'https://openrouter.ai/auth'
KEYS_URL = 'https://openrouter.ai/api/v1/auth/keys'
CALLBACK_PATH = '/api/llm/openrouter/callback'
VERIFIER_TTL = 600  # seconds
EXCHANGE_TIMEOUT = 15.0
MAX_PENDING = 20


class SignInError(Exception):
    """A sign-in that did not finish. `kind`: expired (no matching verifier: start again), refused (OpenRouter
    said no), unreachable, failed."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


def challenge_for(verifier: str) -> str:
    """The S256 code challenge: base64url (no padding) of the SHA-256 of the verifier."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')


class OpenRouterSignIn:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._pending: dict[str, tuple[str, float]] = {}

    def _purge(self) -> None:
        now = self._clock()
        for state in [s for s, (_, born) in self._pending.items() if now - born > VERIFIER_TTL]:
            del self._pending[state]
        while len(self._pending) > MAX_PENDING:  # oldest first
            del self._pending[next(iter(self._pending))]

    def start(self, origin: str) -> tuple[str, str]:
        """(state, OpenRouter's sign-in address) for an instance reachable at `origin`."""
        self._purge()
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)  # 64 characters, within the 43 to 128 PKCE allows
        self._pending[state] = (verifier, self._clock())
        self._purge()
        query = urlencode({'callback_url': origin.rstrip('/') + CALLBACK_PATH, 'code_challenge': challenge_for(verifier),
                           'code_challenge_method': 'S256'})
        return state, f'{AUTH_URL}?{query}'

    def take(self, state: str | None) -> str | None:
        """The verifier kept for this state, if it is still fresh. Single use: asking removes it."""
        self._purge()
        entry = self._pending.pop(state or '', None)
        return entry[0] if entry else None

    async def finish(self, state: str | None, code: str | None, *,
                     transport: httpx.AsyncBaseTransport | None = None) -> str:
        """Trade the callback's code for a key. Nothing is requested when the state or the code is missing, or
        the verifier is older than ten minutes."""
        verifier = self.take(state)
        if not verifier or not code:
            raise SignInError('expired', 'The sign-in took too long or did not start here. Start again.')
        try:
            async with httpx.AsyncClient(transport=transport, timeout=EXCHANGE_TIMEOUT) as client:
                response = await client.post(KEYS_URL, headers={'Accept': 'application/json'},
                                             json={'code': code, 'code_verifier': verifier, 'code_challenge_method': 'S256'})
        except httpx.TimeoutException as exc:
            raise SignInError('unreachable', 'OpenRouter did not answer in time.') from exc
        except (httpx.TransportError, httpx.InvalidURL) as exc:
            raise SignInError('unreachable', 'OpenRouter could not be reached.') from exc
        if response.status_code >= 500:
            raise SignInError('unreachable', 'OpenRouter is not answering properly right now.')
        if response.status_code >= 400:
            raise SignInError('refused', 'OpenRouter did not accept the sign-in.')
        try:
            key = response.json().get('key')
        except (ValueError, AttributeError):
            key = None
        if not isinstance(key, str) or not key.strip():
            raise SignInError('failed', 'OpenRouter answered without a key.')
        return key.strip()
