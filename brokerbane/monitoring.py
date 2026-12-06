"""Status buckets and the re-request cycle.

Every broker sits in exactly one bucket. The core's own state wording stays beside it, so "they say deleted"
is never shortened to "deleted".
"""
from __future__ import annotations

from typing import Any

from .core import regions, tracker

DAY = 86400
OFF_DAYS = 10 ** 6  # the cycle switched off: never asked again

NOT_STARTED, IN_PROGRESS, NEEDS_YOU, MONITORING, COMPLETED = 'not_started', 'in_progress', 'needs_you', 'monitoring', 'completed'
BUCKETS = [NOT_STARTED, IN_PROGRESS, NEEDS_YOU, MONITORING, COMPLETED]
BUCKET_LABEL = {NOT_STARTED: 'Not started', IN_PROGRESS: 'In progress', NEEDS_YOU: 'Needs you', MONITORING: 'Monitoring', COMPLETED: 'Completed'}

_STATE_BUCKET = {
    'draft': NOT_STARTED,
    'sent': IN_PROGRESS, 'acknowledged': IN_PROGRESS, 'answered': IN_PROGRESS,
    'form': NEEDS_YOU, 'id_wall': NEEDS_YOU, 'refused': NEEDS_YOU, 'bounced': NEEDS_YOU,
    'done': MONITORING,
    'no_record': COMPLETED,  # they hold nothing on the person: closed, and not asked again
    'not_applicable': COMPLETED,  # the broker holds only people elsewhere: closed for good, never asked again
}


def again_days(monitoring: bool, interval: int) -> int:
    return int(interval) if monitoring else OFF_DAYS


def bucket(state: str | None, monitoring: bool) -> str:
    if state is None:
        return NOT_STARTED
    found = _STATE_BUCKET.get(state, IN_PROGRESS)
    if found == MONITORING and not monitoring:
        return COMPLETED
    return found


def state_words(state: str | None) -> str:
    return tracker.STATE_WORDS.get(state, 'not asked yet') if state else 'not asked yet'


def next_request_at(state: str | None, answered_at: int | None, sent_at: int | None, monitoring: bool, interval: int) -> int | None:
    """When a broker that said deleted will be asked again (one that holds nothing is not). The core re-asks once the letter is older
    than the interval, so the date counts from the letter; the answer date is used only when the letter's is unknown."""
    if not monitoring or state != 'done':
        return None
    start = sent_at or answered_at
    return int(start + interval * DAY) if start else None


def latest_requests(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The request that tells a broker's status. A broker asked again after a deletion has two: the open one wins over
    the closed one, and among requests alike the one sent last."""
    latest: dict[str, dict[str, Any]] = {}

    def rank(request: dict[str, Any]) -> tuple[int, int, str]:
        return (request.get('state') not in ('done', 'no_record'), request.get('sent_at') or 0, request['ref'])

    for request in (state.get('requests') or {}).values():
        key = request.get('broker')
        if key is not None and (key not in latest or rank(request) > rank(latest[key])):
            latest[key] = request
    return latest


def counts(state: dict[str, Any], monitoring: bool, include_unasked: bool = True) -> dict[str, int]:
    """How many brokers are in each bucket. Skipped brokers, platforms nobody named and brokers that cannot hold the person
    (outside where they live) are not counted as Not started."""
    result = dict.fromkeys(BUCKETS, 0)
    latest = latest_requests(state)
    skipped = set(state.get('skip') or [])
    for key, broker in (state.get('brokers') or {}).items():
        request = latest.get(key)
        if request is None:
            if not include_unasked or key in skipped or key.startswith('app-') or broker.get('same_as') or not regions.relevant(state, key, broker):
                continue
            result[NOT_STARTED] += 1
        else:
            result[bucket(request.get('state'), monitoring)] += 1
    return result
