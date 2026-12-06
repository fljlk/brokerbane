"""The instance's broker list: its sources, and lists the operator imports."""
from __future__ import annotations

from typing import Any

import anyio
from fastapi import APIRouter, Request

from .api import Payload, _person, services
from .errors import Problem

router = APIRouter(prefix='/api')


@router.get('/p/{person_id}/brokers/sources')
def broker_sources(request: Request, person_id: str) -> dict[str, Any]:
    """Each source of the list with its count, when it was refreshed or imported, and its official page or file name."""
    _person(request, person_id)
    shared = services(request).people.broker_list
    return {'sources': shared.sources(), 'total': shared.total()}


@router.post('/p/{person_id}/brokers/import')
async def import_list(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    """Import a CSV or JSON list (name, email, website, rights_url) under a source name the operator chooses."""
    _person(request, person_id)
    s = services(request)
    text = payload.get('text')
    if not isinstance(text, str) or not text.strip():
        raise Problem('Choose a file to import.')
    result = await anyio.to_thread.run_sync(
        lambda: s.people.broker_list.import_list(str(payload.get('source') or ''), text, str(payload.get('file_name') or '')))
    s.bus.publish('state', person_id=person_id, tool='import_brokers')
    return result


@router.post('/p/{person_id}/brokers/sources/{key}/import')
async def import_registry_file(request: Request, person_id: str, key: str, payload: dict = Payload) -> dict[str, Any]:
    """Import the file downloaded by hand from a registry that programs cannot fetch (Oregon, Texas, Vermont)."""
    _person(request, person_id)
    s = services(request)
    text = payload.get('text')
    if not isinstance(text, str) or not text.strip():
        raise Problem('Choose a file to import.')
    result = await anyio.to_thread.run_sync(
        lambda: s.people.broker_list.import_registry_file(key, text, str(payload.get('file_name') or '')))
    s.bus.publish('state', person_id=person_id, tool='import_brokers')
    return result
