"""The web application: API, dashboard files, sign-in guard, health check and the scheduler's lifetime."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import router
from .api_brokers import router as brokers_router
from .api_classifier import router as classifier_router
from .api_inbox import router as inbox_router
from .api_llm import OPEN_CALLBACK
from .api_llm import router as llm_router
from .api_mail import router as mail_router
from .api_pacing import router as pacing_router
from .api_places import router as places_router
from .api_vault import router as vault_router
from .auth import COOKIE, Auth
from .config import Settings
from .core import storage
from .errors import Problem
from .paths import WEB_DIR
from .services import Services

OPEN_API = ('/api/auth/state', '/api/auth/setup', '/api/auth/login', OPEN_CALLBACK)  # the callback is authorized by its state cookie
SECURITY_HEADERS = {
    'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
    'Content-Security-Policy': "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
                               "font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
}


def create_app(settings: Settings | None = None, *, services: Services | None = None, start_background: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    s = services or Services(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_background:
            await s.startup()
        else:
            import asyncio
            s.bus.bind(asyncio.get_running_loop())
        yield
        if start_background:
            await s.shutdown()

    app = FastAPI(title='brokerbane', version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.services = s
    app.state.auth = Auth(s)

    @app.exception_handler(Problem)
    async def problem_handler(request: Request, problem: Problem) -> JSONResponse:
        return JSONResponse({'error': problem.message}, status_code=problem.status)

    @app.middleware('http')
    async def guard(request: Request, call_next: Any):
        path = request.url.path
        if path.startswith('/api/'):
            if request.method not in ('GET', 'HEAD', 'OPTIONS') and request.headers.get('x-brokerbane') != '1':
                return JSONResponse({'error': 'Missing the X-Brokerbane header.'}, status_code=403)
            if path not in OPEN_API and not app.state.auth.valid(request.cookies.get(COOKIE)):
                return JSONResponse({'error': 'Sign in first.'}, status_code=401)
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        if path.startswith('/api/'):
            response.headers.setdefault('Cache-Control', 'no-store')
        elif path.startswith('/assets/'):
            response.headers['Cache-Control'] = 'no-cache'  # revalidate: an upgrade never serves yesterday's code
        return response

    @app.get('/healthz', include_in_schema=False)
    def healthz() -> JSONResponse:
        engine_ok = (storage.DATA / 'brokers.json').exists()
        database_ok = s.db.writable()
        body = {'engine': 'ok' if engine_ok else 'error', 'database': 'ok' if database_ok else 'error', 'version': __version__}
        return JSONResponse(body, status_code=200 if engine_ok and database_ok else 503)

    app.include_router(router)
    app.include_router(mail_router)
    app.include_router(vault_router)
    app.include_router(brokers_router)
    app.include_router(places_router)
    app.include_router(pacing_router)
    app.include_router(inbox_router)
    app.include_router(llm_router)
    app.include_router(classifier_router)

    if WEB_DIR.exists():
        app.mount('/assets', StaticFiles(directory=WEB_DIR / 'assets'), name='assets') if (WEB_DIR / 'assets').exists() else None

        @app.get('/', include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(WEB_DIR / 'index.html', headers={'Cache-Control': 'no-cache'})

    return app
