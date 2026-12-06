"""The model-connection routes beyond saving and testing: the disclosure wording, the model list, local server
discovery and signing in with OpenRouter. Registered by app.py next to the main router."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse, RedirectResponse

from .errors import Problem
from .llm import ProviderError
from .llm.models import discover_local, list_models
from .llm.openrouter import CALLBACK_PATH, VERIFIER_TTL, OpenRouterSignIn, SignInError
from .llm.presets import disclosure, get_preset, host_of

router = APIRouter(prefix='/api')
Payload = Body(default={})

STATE_COOKIE = 'bb_openrouter'
STATE_COOKIE_PATH = '/api/llm/openrouter'
OPEN_CALLBACK = CALLBACK_PATH  # reached from OpenRouter's site, so the session cookie may not come along
# where the person lands after the sign-in: the Settings screen (an unknown person id selects the first person)
SETTINGS_PAGE = '/#/p/-/settings?openrouter='


def services(request: Request) -> Any:
    return request.app.state.services


def _transport(request: Request) -> Any:
    return getattr(services(request), 'llm_transport', None)


def _signin(request: Request) -> OpenRouterSignIn:
    state = request.app.state
    if not hasattr(state, 'openrouter_signin'):
        state.openrouter_signin = OpenRouterSignIn()
    return state.openrouter_signin


def _secure(request: Request) -> bool:
    configured = services(request).settings.secure_cookies
    if configured is None:
        return request.url.scheme == 'https' or request.headers.get('x-forwarded-proto') == 'https'
    return configured


def _kind(value: Any) -> str:
    if value not in ('openai', 'anthropic'):
        raise Problem('The kind is "openai" (any OpenAI-compatible endpoint) or "anthropic".')
    return value


@router.get('/llm/disclosure')
def get_disclosure(base_url: str = '', kind: str = 'openai') -> dict[str, Any]:
    """What the address would receive, worded from the address alone. Looks nothing up."""
    if kind == 'anthropic' and not base_url.strip():
        base_url = 'https://api.anthropic.com'
    return {'disclosure': disclosure(base_url)}


@router.post('/llm/models')
async def post_models(request: Request, payload: dict = Payload) -> dict[str, Any]:
    """The models an endpoint lists. The stored key is used when none is given; no key is ever returned."""
    s = services(request)
    kind = _kind(payload.get('kind') or 'openai')
    key = str(payload.get('api_key') or '').strip() or s.vault.llm_api_key()
    try:
        models = await list_models(kind, payload.get('base_url'), key, transport=_transport(request))
    except ProviderError as exc:
        return {'ok': False, 'kind': exc.kind, 'message': s.vault.redact(exc.message), 'models': []}
    return {'ok': True, 'models': models}


@router.post('/llm/discover')
async def post_discover(request: Request) -> dict[str, Any]:
    """Known local model servers that answer right now. Called only when the person opens the model list."""
    return {'servers': await discover_local(transport=_transport(request))}


@router.post('/llm/openrouter/start')
async def openrouter_start(request: Request) -> Any:
    s = services(request)
    current = s.llm_settings()
    if current['locked'] or current['key_source'] == 'environment':
        raise Problem('The connection is set by the environment, so it cannot be changed here.', 409)
    origin = request.headers.get('origin') or str(request.base_url)
    origin = origin.rstrip('/')
    state, url = _signin(request).start(origin)
    host = host_of(origin)
    warning = None
    if origin.startswith('http://') and host not in ('localhost', '127.0.0.1', '::1', '[::1]'):
        warning = 'This address is plain HTTP, and OpenRouter may refuse it. If it does, paste an API key instead.'
    response = JSONResponse({'url': url, 'warning': warning})
    # Lax, so the browser sends it on the redirect back from OpenRouter; it ties the callback to this browser
    response.set_cookie(STATE_COOKIE, state, max_age=VERIFIER_TTL, httponly=True, samesite='lax',
                        secure=_secure(request), path=STATE_COOKIE_PATH)
    return response


@router.get('/llm/openrouter/callback')
async def openrouter_callback(request: Request, code: str = '') -> RedirectResponse:
    """OpenRouter sends the person back here with a one-time code. The code is traded for a key, which goes into
    the vault; the connection becomes the OpenRouter preset. Whatever happens, the person lands on Settings."""
    s = services(request)
    outcome = 'connected'
    try:
        key = await _signin(request).finish(request.cookies.get(STATE_COOKIE), code or None, transport=_transport(request))
    except SignInError as exc:
        outcome = exc.kind
    else:
        previous = (s.db.get_setting('llm', {}) or {}).get('preset')
        preset = get_preset('openrouter')
        s.vault.set_llm_api_key(key)
        values: dict[str, Any] = {'preset': 'openrouter', 'kind': preset['kind'], 'base_url': preset['base_url']}
        if previous != 'openrouter':
            values['model'] = ''  # a model name from another provider would not exist here
        s.save_llm(values)
    response = RedirectResponse(SETTINGS_PAGE + outcome, status_code=303)
    response.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
    return response
