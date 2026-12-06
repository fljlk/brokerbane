"""Sending limits and the paced send: what the Outbox and Overview show, the person's own caps, and stopping a batch."""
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


@router.get('/p/{person_id}/pace')
def pace(request: Request, person_id: str) -> dict[str, Any]:
    """The count sent today and this week against the caps, any pause, the next send time, the expected finish and the batch going out."""
    _person(request, person_id)
    return _services(request).sender.status(person_id)


@router.put('/p/{person_id}/pace/limits')
def save_limits(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    """The person's own caps (`day`, `week`), or `reset`. A cap above the default needs `confirm`; one above the ceiling is refused."""
    _person(request, person_id)
    s = _services(request)
    s.pacing.save_limits(person_id, s.gateway.mailbox_address(person_id), payload, confirm=bool(payload.get('confirm')))
    return s.sender.status(person_id)


@router.post('/p/{person_id}/outbox/send/cancel')
async def cancel_send(request: Request, person_id: str) -> dict[str, Any]:
    """Stop the batch that is going out; the letters not yet sent stay in the Outbox."""
    _person(request, person_id)
    s = _services(request)
    await s.sender.cancel(person_id)
    return await anyio.to_thread.run_sync(lambda: s.sender.status(person_id))
