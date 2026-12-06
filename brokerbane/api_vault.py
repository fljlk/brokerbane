"""The vault's routes: its state, Lock now, unlocking again with the sign-in password, and the idle time."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request

from .errors import Problem
from .vault import IDLE_CHOICES, IDLE_LABELS

router = APIRouter(prefix='/api')
Payload = Body(default={})


def vault_state(request: Request) -> dict[str, Any]:
    s = request.app.state.services
    status = s.vault.status()
    waiting = (s.db.scalar("SELECT COUNT(*) FROM task_runs WHERE status = 'waiting_unlock'") or 0) \
        + (s.db.scalar("SELECT COUNT(*) FROM runs WHERE status = 'waiting_unlock'") or 0)
    return {
        **status,
        'state': 'unlocked' if status['unlocked'] else 'locked',
        'idle': s.db.get_setting('vault_idle') or 'restart',
        'idle_options': [{'key': key, 'label': IDLE_LABELS[key]} for key in IDLE_CHOICES],
        'password_from_env': request.app.state.auth.from_env,   # the key can then be derived by anyone who can read the environment
        'env_password_warning': request.app.state.auth.from_env,
        'environment_secrets': [{**item, 'note': 'kept outside the vault'} for item in s.vault.environment_secrets()],
        'waiting': waiting,
    }


@router.get('/vault')
def get_vault(request: Request) -> dict[str, Any]:
    return vault_state(request)


@router.post('/vault/lock')
def lock_vault(request: Request) -> dict[str, Any]:
    request.app.state.services.vault.lock()
    return vault_state(request)


@router.post('/vault/unlock')
def unlock_vault(request: Request, payload: dict = Payload) -> dict[str, Any]:
    address = request.client.host if request.client else 'unknown'
    request.app.state.auth.unlock(str(payload.get('password') or ''), address)
    return vault_state(request)


@router.put('/vault')
def put_vault(request: Request, payload: dict = Payload) -> dict[str, Any]:
    s = request.app.state.services
    if 'idle' in payload:
        choice = str(payload['idle'])
        if choice not in IDLE_CHOICES:
            raise Problem('The idle time is "restart", "1h", "8h" or "24h".')
        s.db.set_setting('vault_idle', choice)
        s.vault.idle_seconds = IDLE_CHOICES[choice]
        s.vault.touch()
    return vault_state(request)
