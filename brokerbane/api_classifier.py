"""The reply classifier routes: its settings, the test and the disclosure. Registered by app.py.
The API key is write-only: it goes into the vault and is never returned."""
from __future__ import annotations

from typing import Any

import anyio
from fastapi import APIRouter, Body, Request

from . import classifier
from .llm import ProviderError
from .llm.models import list_models

router = APIRouter(prefix='/api')
Payload = Body(default={})


def services(request: Request) -> Any:
    return request.app.state.services


@router.get('/settings/classifier')
def get_classifier(request: Request) -> dict[str, Any]:
    return classifier.view(services(request))


@router.put('/settings/classifier')
def put_classifier(request: Request, payload: dict = Payload) -> dict[str, Any]:
    return classifier.save(services(request), payload)


@router.post('/settings/classifier/test')
async def test_classifier(request: Request, payload: dict = Payload) -> dict[str, Any]:
    """Reads the shipped samples, never a person's reply. Nothing is saved."""
    s = services(request)
    return await anyio.to_thread.run_sync(lambda: classifier.run_test(s, payload))


@router.get('/classifier/disclosure')
def get_disclosure(request: Request, base_url: str = '', kind: str = 'systemone') -> dict[str, Any]:
    """What the address would receive, worded from the address alone. Looks nothing up."""
    s = services(request)
    return {'disclosure': classifier.disclosure(classifier.effective_base_url({'kind': kind, 'base_url': base_url}, s))}


@router.post('/classifier/models')
async def post_models(request: Request, payload: dict = Payload) -> dict[str, Any]:
    """The models a chat-model classifier lists. The key typed, else the classifier's own stored key: never the
    agent's, which belongs to another host. No key is ever returned."""
    s = services(request)
    kind = payload.get('kind')
    if kind not in ('openai', 'anthropic'):
        return {'ok': False, 'message': 'Only chat models list their models here.', 'models': []}
    key = str(payload.get('api_key') or '').strip() or s.vault.classifier_api_key()
    try:
        models = await list_models(kind, payload.get('base_url'), key, transport=getattr(s, 'classifier_transport', None))
    except ProviderError as exc:
        return {'ok': False, 'kind': exc.kind, 'message': s.vault.redact(exc.message), 'models': []}
    return {'ok': True, 'models': models}
