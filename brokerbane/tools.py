"""The agent's tools: every core tool plus brokerbane's own, each with its consequence class.

Classes (spec action-approval):
  sends     something leaves the machine in the person's name            fdb_send
  identity  who the letters say the person is                            fdb_setup
  records   records something on the person's behalf                     fdb_mark_sent, fdb_form_demands_id,
                                                                          bb_create_task, bb_confirm_custom_contact
  routine   everything else
"""
from __future__ import annotations

from typing import Any

from .core import mcp_server
from .llm import ToolSpec

SENDS, IDENTITY, RECORDS, ROUTINE = 'sends', 'identity', 'records', 'routine'
CLASS_LABEL = {SENDS: 'Sends email in your name', IDENTITY: 'Changes who the letters say you are',
               RECORDS: 'Records something on your behalf', ROUTINE: 'Routine'}
CORE_CLASSES = {'fdb_send': SENDS, 'fdb_setup': IDENTITY, 'fdb_mark_sent': RECORDS, 'fdb_form_demands_id': RECORDS}
TASK_KINDS = ['routine', 'refresh_brokers', 'write_letters', 'send', 'check_inbox', 'chase', 'report', 'agent']

BROKERBANE_TOOLS: list[dict[str, Any]] = [
    {'name': 'bb_list_requests', 'class': ROUTINE,
     'description': 'List the person\'s removal requests with broker, status bucket (not_started, in_progress, needs_you, monitoring, completed), '
                    'the core\'s own state words, deadline and next re-request date. Read-only.',
     'parameters': {'type': 'object', 'properties': {
         'bucket': {'type': 'string', 'enum': ['not_started', 'in_progress', 'needs_you', 'monitoring', 'completed']},
         'overdue': {'type': 'boolean', 'description': 'Only requests past their legal deadline'},
         'text': {'type': 'string', 'description': 'Part of a broker name'}}, 'required': []}},
    {'name': 'bb_get_request', 'class': ROUTINE,
     'description': 'One request in full: its letter, answers, log and the trail of what happened when. Read-only.',
     'parameters': {'type': 'object', 'properties': {'ref': {'type': 'string', 'description': 'Request reference, like req-1a2b3c4d'}},
                    'required': ['ref']}},
    {'name': 'bb_list_brokers', 'class': ROUTINE,
     'description': 'The broker overview: category, severity with its reason, compliance and response time from this instance, and status. '
                    'Use it to suggest which brokers matter most. Read-only.',
     'parameters': {'type': 'object', 'properties': {
         'category': {'type': 'string', 'enum': ['people_search', 'marketing', 'risk_identity', 'financial', 'recruitment', 'health', 'platform', 'unknown']},
         'severity': {'type': 'string', 'enum': ['high', 'medium', 'low', 'unknown']},
         'bucket': {'type': 'string', 'enum': ['not_started', 'in_progress', 'needs_you', 'monitoring', 'completed', 'skipped']},
         'compliance': {'type': 'string', 'enum': ['compliant', 'inconsistent', 'resistant', 'not_rated']},
         'text': {'type': 'string', 'description': 'Part of a broker name'},
         'limit': {'type': 'integer', 'description': 'At most this many (default 25)'}}, 'required': []}},
    {'name': 'bb_create_task', 'class': RECORDS,
     'description': 'Save a task that runs once now or on a schedule, for this person. Kinds: ' + ', '.join(TASK_KINDS) + '. '
                    '"agent" runs a written instruction without the person watching; sending still follows the approval rules.',
     'parameters': {'type': 'object', 'properties': {
         'kind': {'type': 'string', 'enum': TASK_KINDS},
         'name': {'type': 'string', 'description': 'A short name for the task'},
         'schedule': {'type': 'string', 'enum': ['once', 'every_hours', 'daily', 'weekly', 'monthly']},
         'every_hours': {'type': 'integer'}, 'time': {'type': 'string', 'description': 'HH:MM in the instance time zone'},
         'day': {'type': 'integer', 'description': 'weekly: 0 = Monday ... 6 = Sunday; monthly: 1 to 28'},
         'limit': {'type': 'integer'}, 'match': {'type': 'string'}, 'send': {'type': 'boolean'}, 'read_inbox': {'type': 'boolean'},
         'instruction': {'type': 'string', 'description': 'For kind "agent": what to do'}}, 'required': ['kind']}},
    {'name': 'bb_custom_removal', 'class': ROUTINE,
     'description': 'The person gives the address of a page on a site that is on no registry and shows their data. This records it and looks for '
                    'the site\'s privacy email or opt-out form on that site\'s own pages, then reports what it found and where. Nothing is written '
                    'or sent until the contact is confirmed with bb_confirm_custom_contact.',
     'parameters': {'type': 'object', 'properties': {'url': {'type': 'string'}, 'note': {'type': 'string'}}, 'required': ['url']}},
    {'name': 'bb_confirm_custom_contact', 'class': RECORDS,
     'description': 'Confirm how to reach a custom-removal site: an email address (a letter is written and put in the outbox) or a form page on '
                    'the same site (the person gets the form sheet). Leave both out to use what was found.',
     'parameters': {'type': 'object', 'properties': {'id': {'type': 'string'}, 'email': {'type': 'string'}, 'form_url': {'type': 'string'}},
                    'required': ['id']}},
]


def core_specs() -> list[dict[str, Any]]:
    out = []
    for name, description, fields, required in mcp_server.TOOLS:
        out.append({'name': name, 'class': CORE_CLASSES.get(name, ROUTINE), 'description': description,
                    'parameters': {'type': 'object', 'properties': {key: {'type': 'string', 'description': text} for key, text in fields.items()},
                                   'required': list(required)}})
    return out


def catalogue() -> list[dict[str, Any]]:
    return core_specs() + BROKERBANE_TOOLS


def tool_class(name: str) -> str:
    for tool in catalogue():
        if tool['name'] == name:
            return tool['class']
    return ROUTINE


def needs_approval(name: str, autonomy: str) -> bool:
    cls = tool_class(name)
    if cls == IDENTITY:
        return True
    if autonomy == 'autonomous':
        return False
    return cls in (SENDS, RECORDS)


def specs_for_model() -> list[ToolSpec]:
    return [ToolSpec(name=t['name'], description=t['description'], parameters=t['parameters']) for t in catalogue()]
