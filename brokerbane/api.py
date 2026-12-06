"""The HTTP API the dashboard uses. Every route but sign-in, first-run setup and the health check needs a session,
and every state-changing call needs the X-Brokerbane header (see app.py)."""
from __future__ import annotations

import asyncio
from typing import Any

import anyio
from fastapi import APIRouter, Body, Request, Response
from fastapi.responses import StreamingResponse

from . import insights, monitoring, tools
from .api_mail import apply_mail_payload
from .api_vault import vault_state
from .auth import COOKIE, SESSION_DAYS
from .core import laws, records, regions
from .errors import Problem
from .llm import PRESETS, TestResult
from .reports import previous_period

router = APIRouter(prefix='/api')
Payload = Body(default={})


def services(request: Request) -> Any:
    return request.app.state.services


def auth(request: Request) -> Any:
    return request.app.state.auth


def _person(request: Request, person_id: str):
    return services(request).people.require(person_id)


def _set_cookie(request: Request, response: Response, token: str) -> None:
    secure = services(request).settings.secure_cookies
    if secure is None:
        secure = request.url.scheme == 'https' or request.headers.get('x-forwarded-proto') == 'https'
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite='strict', secure=secure, path='/')


def _client(request: Request) -> str:
    return request.client.host if request.client else 'unknown'


# sign-in
@router.get('/auth/state')
def auth_state(request: Request) -> dict[str, Any]:
    a = auth(request)
    return {'setup_needed': a.setup_needed(), 'signed_in': a.valid(request.cookies.get(COOKIE)), 'password_from_env': a.from_env}


@router.post('/auth/setup')
def auth_setup(request: Request, response: Response, payload: dict = Payload) -> dict[str, Any]:
    _set_cookie(request, response, auth(request).setup(payload.get('password', '')))
    return {'ok': True}


@router.post('/auth/login')
def auth_login(request: Request, response: Response, payload: dict = Payload) -> dict[str, Any]:
    _set_cookie(request, response, auth(request).login(payload.get('password', ''), _client(request)))
    return {'ok': True}


@router.post('/auth/logout')
def auth_logout(request: Request, response: Response) -> dict[str, Any]:
    auth(request).logout(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path='/')
    return {'ok': True}


@router.post('/auth/password')
def auth_password(request: Request, payload: dict = Payload) -> dict[str, Any]:
    auth(request).change_password(payload.get('current', ''), payload.get('new', ''), request.cookies.get(COOKIE))
    return {'ok': True}


# instance
@router.get('/instance')
def instance(request: Request) -> dict[str, Any]:
    s = services(request)
    pending = s.approvals.pending_counts()
    return {'people': [{**p.public(), 'pending_approvals': pending.get(p.id, 0)} for p in s.people.list()],
            'autonomy': s.autonomy(), 'timezone': s.timezone(), 'llm_configured': s.llm_configured(),
            'places': [{'key': k, 'label': v[0], 'law': laws.LAW_NAME.get(v[1], v[1])} for k, v in laws.PLACES.items()],
            'buckets': [{'key': k, 'label': monitoring.BUCKET_LABEL[k]} for k in monitoring.BUCKETS]}


@router.get('/tools')
def tool_catalogue() -> list[dict[str, Any]]:
    return [{'name': t['name'], 'class': t['class'], 'class_label': tools.CLASS_LABEL[t['class']], 'description': t['description'],
             'parameters': t['parameters']} for t in tools.catalogue()]


@router.post('/people')
def add_person(request: Request, payload: dict = Payload) -> dict[str, Any]:
    return services(request).add_person(payload.get('display_name', '')).public()


@router.patch('/people/{person_id}')
def update_person(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    s = services(request)
    if 'display_name' in payload:
        s.people.rename(person_id, payload['display_name'])
    found = s.people.update_preferences(person_id, monitoring=payload.get('monitoring'), reinterval_days=payload.get('reinterval_days'),
                                        report_email=payload.get('report_email'))
    return found.public()


@router.post('/people/{person_id}/remove')
def remove_person(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    services(request).people.remove(person_id, payload.get('confirm_name', ''))
    return {'ok': True}


# overview
@router.get('/p/{person_id}/overview')
def overview(request: Request, person_id: str) -> dict[str, Any]:
    s = services(request)
    found = _person(request, person_id)
    status = s.gateway.status(person_id)
    state = s.gateway.state(person_id)
    tasks = s.tasks.list(person_id)
    upcoming = sorted((t for t in tasks if t['enabled'] and t['next_run_at']), key=lambda t: t['next_run_at'])
    household = None
    people = s.people.list()
    if len(people) > 1:
        lines = []
        for other in people:
            counts = monitoring.counts(s.gateway.state(other.id), other.monitoring)
            lines.append({'id': other.id, 'display_name': other.display_name, 'counts': counts})
        household = {'people': lines, 'total': {k: sum(line['counts'][k] for line in lines) for k in monitoring.BUCKETS}}
    return {
        'person': found.public(), 'profile': state.get('profile'), 'status': status,
        'buckets': monitoring.counts(state, found.monitoring), 'outside_region': regions.outside(state) if state.get('profile') else 0,
        'next_task': upcoming[0] if upcoming else None, 'latest_runs': s.tasks.runs(person_id, limit=6),
        'pending_approvals': len(s.approvals.list(person_id=person_id)), 'routine_offer': s.tasks.routine_offer(person_id),
        'more_steps': s.gateway.more_steps(person_id), 'household': household, 'pace': s.sender.status(person_id),
    }


@router.get('/p/{person_id}/profile')
def get_profile(request: Request, person_id: str) -> dict[str, Any]:
    _person(request, person_id)
    return {'profile': services(request).gateway.profile(person_id)}


@router.put('/p/{person_id}/profile')
async def put_profile(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    fields = {k: payload.get(k, '') for k in ('name', 'email', 'email2', 'city', 'region', 'country', 'place')}
    result = await services(request).actions.run(person_id, 'fdb_setup', fields, trigger='person')
    return {'profile': result}


# requests
@router.get('/p/{person_id}/requests')
def list_requests(request: Request, person_id: str, bucket: str = '', overdue: bool = False, q: str = '') -> dict[str, Any]:
    _person(request, person_id)
    rows = services(request).gateway.requests(person_id, bucket_filter=bucket or None, overdue=overdue, q=q)
    return {'total': len(rows), 'rows': rows}


@router.get('/p/{person_id}/requests/{ref}')
def get_request(request: Request, person_id: str, ref: str) -> dict[str, Any]:
    _person(request, person_id)
    return services(request).gateway.request(person_id, ref)


@router.get('/p/{person_id}/requests/{ref}/mails/{mail_id}')
def get_reply_mail(request: Request, person_id: str, ref: str, mail_id: str) -> dict[str, Any]:
    """A broker's reply as it arrived, made safe to show: a page for a sandboxed frame, and the links in it."""
    _person(request, person_id)
    return services(request).gateway.mail(person_id, ref, mail_id)


@router.post('/p/{person_id}/requests/{ref}/reply')
async def read_reply(request: Request, person_id: str, ref: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    return await services(request).actions.run(person_id, 'fdb_read_reply', {'ref': ref, 'text': payload.get('text', '')}, trigger='person')


@router.post('/p/{person_id}/requests/{ref}/id-wall')
async def id_wall(request: Request, person_id: str, ref: str) -> dict[str, Any]:
    _person(request, person_id)
    return await services(request).actions.run(person_id, 'fdb_form_demands_id', {'ref': ref}, trigger='person')


# outbox and forms
@router.get('/p/{person_id}/outbox')
def outbox(request: Request, person_id: str) -> dict[str, Any]:
    s = services(request)
    _person(request, person_id)
    state = s.gateway.state(person_id)
    forms = [{'ref': r['ref'], 'broker': state['brokers'].get(r['broker'], {}).get('name', r['broker']),
              'form_url': state['brokers'].get(r['broker'], {}).get('rights_url') or state['brokers'].get(r['broker'], {}).get('website'),
              'text': r.get('body', ''), 'state_words': monitoring.state_words(r['state'])}
             for r in state['requests'].values() if records.form_waiting(r)]
    custom_forms = [c for c in s.custom.list(person_id) if c['status'] == 'form_ready']
    return {'letters': s.gateway.outbox(person_id), 'forms': forms, 'custom_forms': custom_forms,
            'can_send': s.gateway.can_send(person_id), 'handsoff': s.gateway.handsoff(person_id), 'pace': s.sender.status(person_id)}


@router.post('/p/{person_id}/outbox/mark-sent')
async def mark_sent(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    """Letters the person sent themselves. They count against the mailbox's caps; past a cap the call needs `confirm_over_cap`."""
    _person(request, person_id)
    return await services(request).sender.mark_sent(person_id, payload.get('refs', ''), bool(payload.get('confirm_over_cap')))


@router.post('/p/{person_id}/outbox/send')
async def send_all(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    """The person pressed "Send all" and confirmed it: that press is their approval."""
    _person(request, person_id)
    return await services(request).actions.run(person_id, 'fdb_send', {'limit': int(payload.get('limit') or 20)}, trigger='person')


@router.post('/p/{person_id}/write-letters')
async def write_letters(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    args = {'limit': int(payload.get('limit') or 20), **({'match': payload['match']} if payload.get('match') else {})}
    return await services(request).actions.run(person_id, 'fdb_write_letters', args, trigger='person')


# brokers
@router.get('/p/{person_id}/brokers')
def brokers(request: Request, person_id: str, bucket: str = '', category: str = '', severity: str = '', compliance: str = '',
            q: str = '', limit: int = 100, offset: int = 0, region: str = '') -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    found = insights.broker_overview(s.gateway, s.db, person_id, bucket_filter=bucket, category_filter=category, severity_filter=severity,
                                     compliance_filter=compliance, q=q, limit=limit, offset=offset,
                                     region_filter=region if region in ('relevant', 'outside') else '')
    found['categories'] = [{'key': k, 'label': v} for k, v in insights.CATEGORY_LABEL.items()]
    found['severity_rule'] = insights.__doc__.split('The severity rule')[1].strip()
    return found


@router.post('/p/{person_id}/brokers/skip')
async def skip(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    if payload.get('key'):
        result = await anyio.to_thread.run_sync(lambda: s.gateway.skip_key(person_id, str(payload['key']), bool(payload.get('undo'))))
        s.bus.publish('state', person_id=person_id, tool='skip')
        return result
    return await s.actions.run(person_id, 'fdb_skip_brokers', {'text': payload.get('text', ''), 'undo': 'yes' if payload.get('undo') else ''}, trigger='person')


@router.post('/p/{person_id}/brokers/regions')
async def region_choice(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    """Include a broker outside the person's region ({key, include: true}), set it back ({key, include: false}), or switch
    every region on or off ({every: true|false})."""
    _person(request, person_id)
    s = services(request)
    key, include, every = payload.get('key'), payload.get('include'), payload.get('every')
    if key is None and not isinstance(every, bool):
        raise Problem('Say which broker to include or set back, or whether to write to every region.')
    if key is not None and (not isinstance(key, str) or not isinstance(include, bool)):
        raise Problem('Give the broker and whether to include it.')
    result = await anyio.to_thread.run_sync(lambda: s.gateway.region_choice(person_id, key, include if key is not None else None,
                                                                            every if isinstance(every, bool) else None))
    s.bus.publish('state', person_id=person_id, tool='regions')
    return result


@router.post('/p/{person_id}/brokers/refresh')
async def refresh_brokers(request: Request, person_id: str) -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    s.refresh_registry_flags_soon(force=True)
    return {'run_id': s.tasks.start(person_id, kind='refresh_brokers')}


# custom removals
@router.get('/p/{person_id}/custom')
def custom_list(request: Request, person_id: str) -> list[dict[str, Any]]:
    _person(request, person_id)
    return services(request).custom.list(person_id)


@router.post('/p/{person_id}/custom')
async def custom_submit(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    removal = s.custom.submit(person_id, payload.get('url', ''), payload.get('note', ''))

    async def search() -> None:
        try:
            await anyio.to_thread.run_sync(lambda: s.custom.search(person_id, removal['id']))
        finally:
            s.bus.publish('custom', person_id=person_id, removal_id=removal['id'])
    asyncio.get_running_loop().create_task(search())
    return removal


@router.post('/p/{person_id}/custom/{removal_id}/search')
async def custom_search(request: Request, person_id: str, removal_id: str) -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    return await anyio.to_thread.run_sync(lambda: s.custom.search(person_id, removal_id))


@router.post('/p/{person_id}/custom/{removal_id}/confirm')
async def custom_confirm(request: Request, person_id: str, removal_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    result = await anyio.to_thread.run_sync(lambda: s.custom.confirm(person_id, removal_id, email=payload.get('email'), form_url=payload.get('form_url')))
    s.bus.publish('state', person_id=person_id, tool='custom')
    return result


@router.post('/p/{person_id}/custom/{removal_id}/submitted')
def custom_submitted(request: Request, person_id: str, removal_id: str) -> dict[str, Any]:
    _person(request, person_id)
    return services(request).custom.mark_submitted(person_id, removal_id)


@router.delete('/p/{person_id}/custom/{removal_id}')
def custom_delete(request: Request, person_id: str, removal_id: str) -> dict[str, Any]:
    _person(request, person_id)
    services(request).custom.delete(person_id, removal_id)
    return {'ok': True}


# tasks
@router.get('/p/{person_id}/tasks')
def task_list(request: Request, person_id: str) -> dict[str, Any]:
    _person(request, person_id)
    from .tasks import KINDS
    return {'tasks': services(request).tasks.list(person_id), 'kinds': [{'key': k, 'label': v} for k, v in KINDS.items()]}


@router.post('/p/{person_id}/tasks')
def task_create(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    return services(request).tasks.create(person_id, payload.get('kind', ''), payload.get('params') or {}, payload.get('schedule'),
                                          payload.get('name'), bool(payload.get('enabled', True)))


@router.patch('/p/{person_id}/tasks/{task_id}')
def task_update(request: Request, person_id: str, task_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    return services(request).tasks.update(person_id, task_id, name=payload.get('name'), params=payload.get('params'),
                                          schedule=payload['schedule'] if 'schedule' in payload else False, enabled=payload.get('enabled'))


@router.delete('/p/{person_id}/tasks/{task_id}')
def task_delete(request: Request, person_id: str, task_id: str) -> dict[str, Any]:
    _person(request, person_id)
    services(request).tasks.delete(person_id, task_id)
    return {'ok': True}


@router.post('/p/{person_id}/tasks/{task_id}/run')
async def task_run(request: Request, person_id: str, task_id: str) -> dict[str, Any]:
    _person(request, person_id)
    return {'run_id': services(request).tasks.start(person_id, task_id=task_id)}


@router.post('/p/{person_id}/run')
async def run_kind(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    return {'run_id': services(request).tasks.start(person_id, kind=payload.get('kind'), params=payload.get('params') or {})}


@router.get('/p/{person_id}/runs')
def run_list(request: Request, person_id: str, task_id: str = '') -> list[dict[str, Any]]:
    _person(request, person_id)
    return services(request).tasks.runs(person_id, task_id or None)


@router.get('/p/{person_id}/runs/{run_id}')
def run_detail(request: Request, person_id: str, run_id: str) -> dict[str, Any]:
    _person(request, person_id)
    run = services(request).tasks.run_row(run_id)
    if not run or run['person_id'] != person_id:
        raise Problem('No such run.', status=404)
    return run


@router.post('/p/{person_id}/routine-offer')
def routine_offer(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    if payload.get('accept'):
        task = s.tasks.create(person_id, 'routine', {'limit': 20}, {'weekly': {'day': 0, 'time': '09:00'}}, 'Weekly routine')
        return {'task': task}
    s.db.set_setting('routine_offer_dismissed:' + person_id, True)
    return {'ok': True}


# agent
@router.get('/p/{person_id}/conversations')
def conversations(request: Request, person_id: str) -> list[dict[str, Any]]:
    _person(request, person_id)
    return services(request).agent.conversations(person_id)


@router.post('/p/{person_id}/conversations')
def new_conversation(request: Request, person_id: str) -> dict[str, Any]:
    _person(request, person_id)
    return services(request).agent.create_conversation(person_id)


@router.get('/p/{person_id}/conversations/{conversation_id}')
def conversation(request: Request, person_id: str, conversation_id: str) -> dict[str, Any]:
    _person(request, person_id)
    return services(request).agent.conversation(person_id, conversation_id)


@router.delete('/p/{person_id}/conversations/{conversation_id}')
def delete_conversation(request: Request, person_id: str, conversation_id: str) -> dict[str, Any]:
    _person(request, person_id)
    services(request).agent.delete_conversation(person_id, conversation_id)
    return {'ok': True}


@router.post('/p/{person_id}/conversations/{conversation_id}/messages')
async def send_message(request: Request, person_id: str, conversation_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    return services(request).agent.send(person_id, conversation_id, payload.get('text', ''))


@router.post('/p/{person_id}/agent-runs/{run_id}/stop')
def stop_run(request: Request, person_id: str, run_id: str) -> dict[str, Any]:
    _person(request, person_id)
    return services(request).agent.stop(person_id, run_id)


# approvals
@router.get('/approvals')
def approvals(request: Request, person: str = '', status: str = 'pending') -> list[dict[str, Any]]:
    return services(request).approvals.list(person_id=person or None, status=status or None)


@router.post('/approvals/{approval_id}')
async def decide(request: Request, approval_id: str, payload: dict = Payload) -> dict[str, Any]:
    if 'approve' not in payload:
        raise Problem('Say approve true or false.')
    return await services(request).approvals.decide(approval_id, bool(payload['approve']))


# reports
@router.get('/p/{person_id}/reports')
def reports(request: Request, person_id: str) -> list[dict[str, Any]]:
    _person(request, person_id)
    return services(request).reports.list(person_id)


@router.post('/p/{person_id}/reports/build')
def build_report(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    return s.reports.build(person_id, payload.get('period') or previous_period(tz=s.timezone()), tz=s.timezone())


@router.get('/p/{person_id}/reports/{period}')
def report(request: Request, person_id: str, period: str) -> dict[str, Any]:
    _person(request, person_id)
    found = services(request).reports.get(person_id, period)
    if not found:
        raise Problem('No report for ' + period + '.', status=404)
    return found


# settings
@router.get('/settings')
def get_settings(request: Request) -> dict[str, Any]:
    s = services(request)
    return {'autonomy': s.autonomy(), 'timezone': s.timezone(), 'timezone_locked': bool(s.settings.timezone),
            'password_from_env': auth(request).from_env, 'llm': s.llm_settings(), 'presets': PRESETS, 'vault': vault_state(request)}


@router.put('/settings')
def put_settings(request: Request, payload: dict = Payload) -> dict[str, Any]:
    s = services(request)
    if 'autonomy' in payload:
        s.set_autonomy(payload['autonomy'])
    if payload.get('timezone'):
        s.set_timezone(payload['timezone'])
    return get_settings(request)


@router.put('/settings/llm')
def put_llm(request: Request, payload: dict = Payload) -> dict[str, Any]:
    return services(request).save_llm(payload)


@router.post('/settings/llm/test')
async def test_llm(request: Request, payload: dict = Payload) -> dict[str, Any]:
    s = services(request)
    config = s.llm_config({k: payload.get(k) for k in ('kind', 'base_url', 'model', 'api_key')})
    if config is None:
        return TestResult(ok=False, kind='error', message='Choose the kind, the address and the model first.').__dict__
    result = await s.make_provider(config).test()
    return dict(result.__dict__, message=s.vault.redact(result.message))


@router.get('/p/{person_id}/mail')
def get_mail(request: Request, person_id: str) -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    return {**s.gateway.mail_settings(person_id), 'password_source': s.vault.smtp_source(person_id), 'handsoff': s.gateway.handsoff(person_id)}


@router.put('/p/{person_id}/mail')
def put_mail(request: Request, person_id: str, payload: dict = Payload) -> dict[str, Any]:
    _person(request, person_id)
    s = services(request)
    if 'handsoff' in payload:
        s.gateway.set_handsoff(person_id, bool(payload['handsoff']))  # on: the stored mailbox credentials are deleted
    if payload.get('remove_password'):
        s.vault.set_smtp_password(person_id, None)
    elif payload.get('password'):
        if s.gateway.handsoff(person_id):
            raise Problem('Hands-off mode is on: no mailbox password is stored. Turn it off first to add one.', status=409)
        s.vault.set_smtp_password(person_id, str(payload['password']).strip())
    saved = dict(s.db.get_setting('mail:' + person_id, {}) or {})
    for key in ('smtp_host', 'smtp_port', 'smtp_user', 'smtp_ssl', 'imap_host'):
        if key in payload:
            saved[key] = payload[key] or None
    apply_mail_payload(s, person_id, payload, saved)  # provider, method, Bridge password and token (api_mail.py)
    s.db.set_setting('mail:' + person_id, saved)
    return get_mail(request, person_id)


# live updates
@router.get('/events')
async def events(request: Request) -> StreamingResponse:
    bus = services(request).bus
    queue = bus.subscribe()

    async def stream():
        try:
            yield 'retry: 3000\n\n'
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    yield bus.encode(event)
                except TimeoutError:
                    yield ': heartbeat\n\n'
        finally:
            bus.unsubscribe(queue)
    return StreamingResponse(stream(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'})
