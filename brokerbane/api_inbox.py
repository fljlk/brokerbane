"""Inbox tracking routes: what is chosen, the filter to create, what the last check found, and reading now."""
from __future__ import annotations

from typing import Any

import anyio
from fastapi import APIRouter, Body, Request

router = APIRouter(prefix='/api')
Payload = Body(default={})


def _services(request: Request) -> Any:
    return request.app.state.services


def _person(request: Request, person_id: str) -> Any:
    return _services(request).people.require(person_id)


@router.get('/p/{person_id}/inbox')
def get_inbox(request: Request, person_id: str) -> dict[str, Any]:
    _person(request, person_id)
    return _services(request).inbox.view(person_id)


@router.put('/p/{person_id}/inbox')
def put_inbox(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    """Save inbox tracking: `on`, `folders`, `plus`, `every_hours`, and `forward` (a forwarding mailbox) with its `forward_password`."""
    _person(request, person_id)
    return _services(request).inbox.save(person_id, payload)


@router.post('/p/{person_id}/inbox/check')
async def check_now(request: Request, person_id: str) -> dict[str, Any]:
    """Read the chosen folders now, as a task run the Tasks screen shows."""
    _person(request, person_id)
    return {'run_id': _services(request).tasks.start(person_id, kind='check_inbox')}


@router.post('/p/{person_id}/inbox/listed/{item_id}/dismiss')
async def dismiss(request: Request, person_id: str, item_id: str) -> dict[str, Any]:
    _person(request, person_id)
    s = _services(request)
    return {'listed': await anyio.to_thread.run_sync(lambda: s.inbox.dismiss(person_id, item_id))}
