"""Place search for the profile form. Everything here is answered by this server; see places.py."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from .api import Payload, services
from .errors import Problem

router = APIRouter(prefix='/api')


@router.get('/places')
def search_places(request: Request, q: str = '') -> dict[str, Any]:
    return {'places': services(request).places.search(q, limit=8)}


@router.get('/places/countries')
def list_countries(request: Request) -> dict[str, Any]:
    return {'countries': services(request).places.countries()}


@router.get('/places/settings')
def place_settings(request: Request) -> dict[str, Any]:
    return services(request).places.settings()


@router.put('/places/settings')
def put_place_settings(request: Request, payload: dict = Payload) -> dict[str, Any]:
    if not isinstance(payload.get('online'), bool):
        raise Problem('"online" is true or false.')
    found = services(request).places
    found.set_online(payload['online'])
    return found.settings()
