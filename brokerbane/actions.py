"""Running a tool for a person, and describing it for an approval card.

Core tools run through the gateway. brokerbane's own tools (bb_*) read the dashboard views, save tasks and handle
custom removals. Everything here returns plain JSON-able data with secrets redacted.
"""
from __future__ import annotations

import re
from typing import Any

import anyio

from . import insights, tools
from .errors import Problem

PAGE_KEYS = ('send_page', 'forms_page', 'page_for_the_person', 'draft')


def service_view(value: Any, home: str) -> Any:
    """The core's results name files on the server (draft letters, the send and forms pages). In the service the
    person uses the Outbox instead, and the model has no business knowing server paths."""
    if isinstance(value, dict):
        return {key: service_view(item, home) for key, item in value.items() if key not in PAGE_KEYS}
    if isinstance(value, list):
        return [service_view(item, home) for item in value]
    if isinstance(value, str) and home in value:
        return re.sub(r'(?:give them )?the send page:?\s*' + re.escape(home) + r'\S*', 'the Outbox, where each letter has a send-by-hand button', value).replace(home, '[brokerbane data]')
    return value


class Actions:
    def __init__(self, services: Any):
        self.s = services

    async def run(self, person_id: str, name: str, args: dict[str, Any] | None = None, *, trigger: str = 'agent') -> Any:
        args = dict(args or {})
        if name == 'fdb_send' and self.s.gateway.handsoff(person_id):
            raise Problem('Hands-off mode is on for this person, so nothing is sent from their mailbox here. '
                          'Send each letter by hand from the Outbox: every letter has a button for it.')
        if name == 'fdb_send':  # an approved send is a paced job: one letter at a time, within the mailbox's caps (sender.py)
            result = await self.s.sender.start(person_id, int(args.get('limit') or 20))
            self.s.bus.publish('state', person_id=person_id, tool=name)
            return self.s.vault.redact(result)
        if name.startswith('fdb_'):
            result = service_view(await self.s.gateway.acall_tool(person_id, name, args), str(self.s.people.engine_home(person_id)))
            if name == 'fdb_import_brokers' or (name == 'fdb_routine'):
                self.s.refresh_registry_flags_soon()
            if name == 'fdb_check_inbox':
                self.s.inbox.record(person_id, result)  # what it found, and what it only lists for the person
            self.s.bus.publish('state', person_id=person_id, tool=name)
            return result
        handler = getattr(self, '_' + name, None)
        if handler is None:
            raise Problem('Unknown tool: ' + name)
        result = await handler(person_id, args)
        self.s.bus.publish('state', person_id=person_id, tool=name)
        return self.s.vault.redact(result)

    # brokerbane tools
    async def _bb_list_requests(self, person_id: str, args: dict[str, Any]) -> Any:
        rows = await anyio.to_thread.run_sync(lambda: self.s.gateway.requests(
            person_id, bucket_filter=args.get('bucket') or None, overdue=bool(args.get('overdue')), q=args.get('text') or ''))
        return {'count': len(rows), 'requests': rows[:50], 'note': 'A sent letter is not a deletion. "they say deleted" means the broker said so.'}

    async def _bb_get_request(self, person_id: str, args: dict[str, Any]) -> Any:
        return await anyio.to_thread.run_sync(lambda: self.s.gateway.request(person_id, str(args.get('ref', '')).strip()))

    async def _bb_list_brokers(self, person_id: str, args: dict[str, Any]) -> Any:
        found = await anyio.to_thread.run_sync(lambda: insights.broker_overview(
            self.s.gateway, self.s.db, person_id, bucket_filter=args.get('bucket') or '', category_filter=args.get('category') or '',
            severity_filter=args.get('severity') or '', compliance_filter=args.get('compliance') or '', q=args.get('text') or '',
            limit=int(args.get('limit') or 25)))
        keep = ('name', 'email', 'category_label', 'severity', 'severity_reason', 'compliance_label', 'response_days', 'bucket_label', 'state_words', 'skipped')
        return {'total': found['total'], 'brokers': [{k: row[k] for k in keep} for row in found['rows']]}

    async def _bb_create_task(self, person_id: str, args: dict[str, Any]) -> Any:
        task = self.s.tasks.create_from_tool(person_id, args)
        return {'task': task, 'next_run_at': task.get('next_run_at')}

    async def _bb_custom_removal(self, person_id: str, args: dict[str, Any]) -> Any:
        removal = await anyio.to_thread.run_sync(lambda: self.s.custom.submit(person_id, args.get('url', ''), args.get('note', '')))
        removal = await anyio.to_thread.run_sync(lambda: self.s.custom.search(person_id, removal['id']))
        found = removal.get('found') or {}
        return {'id': removal['id'], 'site': removal['site'], 'status': removal['status'], 'emails_found': found.get('emails', []),
                'forms_found': found.get('forms', []), 'pages_read': found.get('pages_read', []), 'problem': removal.get('error'),
                'next': 'Show the person what was found and where, then confirm with bb_confirm_custom_contact once they agree.'}

    async def _bb_confirm_custom_contact(self, person_id: str, args: dict[str, Any]) -> Any:
        removal = await anyio.to_thread.run_sync(lambda: self.s.custom.confirm(
            person_id, str(args.get('id', '')), email=args.get('email'), form_url=args.get('form_url')))
        return {'id': removal['id'], 'status': removal['status'], 'ref': removal.get('ref'), 'form_text': removal.get('form_text')}

    # approval cards
    def summarise(self, person_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
        cls = tools.tool_class(name)
        card: dict[str, Any] = {'tool': name, 'class': cls, 'class_label': tools.CLASS_LABEL[cls]}
        if name == 'fdb_send':
            waiting = self.s.gateway.outbox(person_id)
            limit = int(args.get('limit') or 20)
            first = [item for item in waiting if item['label'] != 'request'] + [item for item in waiting if item['label'] == 'request'][:limit]
            card.update(title=f'Send {len(first)} letters from your mailbox',
                        items=[{'broker': item['broker'], 'to': item['to'], 'kind': item['kind']} for item in first])
        elif name == 'fdb_setup':
            card.update(title='Save who the letters are from', items=[{'field': key, 'value': str(value)} for key, value in args.items() if value])
        elif name == 'fdb_mark_sent':
            card.update(title='Record these letters as sent by you', items=[{'ref': ref.strip()} for ref in str(args.get('refs', '')).split(',') if ref.strip()])
        elif name == 'fdb_form_demands_id':
            card.update(title='Record that this broker\'s form demands ID', items=[{'ref': args.get('ref', '')}])
        elif name == 'bb_create_task':
            card.update(title='Save a task: ' + str(args.get('name') or args.get('kind')),
                        items=[{'field': key, 'value': str(value)} for key, value in args.items() if value not in (None, '')])
        elif name == 'bb_confirm_custom_contact':
            card.update(title='File a custom removal', items=[{'field': key, 'value': str(value)} for key, value in args.items() if value])
        else:
            card.update(title=name, items=[{'field': key, 'value': str(value)} for key, value in args.items()])
        return self.s.vault.redact(card)
