"""Broker insights: category, severity with its reason, and compliance and response time from this instance.

Every value has a source. A category comes from the reviewed file (brokerbane/data/broker_meta.json) with an
evidence link, a disclosure from California's registry, compliance and response times from this instance's own
journal. Without a source the answer is "unknown" or "not rated yet", never a guess.

The severity rule (published in the README and on the Brokers screen):
  high     people search (it publishes profiles anyone can look up), or the registry says it collects
           sensitive data (minors, precise geolocation, biometrics, reproductive health and the like)
  medium   marketing, risk and identity, financial, recruitment or health, or the registry says it sold
           or shared data with a foreign actor, governments, law enforcement or an AI model developer
  low      a platform (social media, shops, big tech) with nothing above
  unknown  none of the above is known
"""
from __future__ import annotations

import json
import statistics
import time
from functools import lru_cache
from typing import Any

from .core import laws
from .db import Database
from .paths import DATA_FILES
from .registry_flags import LABEL, SENSITIVE, SHARING

DAY = 86400
REMINDER_DAYS = 14
CATEGORY_LABEL = {'people_search': 'People search', 'marketing': 'Marketing', 'risk_identity': 'Risk and identity',
                  'financial': 'Financial', 'recruitment': 'Recruitment', 'health': 'Health', 'platform': 'Platform', 'unknown': 'Unknown'}
MEDIUM_CATEGORIES = {'marketing', 'risk_identity', 'financial', 'recruitment', 'health'}
SEVERITIES = ['high', 'medium', 'low', 'unknown']
COMPLIANCE = ['compliant', 'inconsistent', 'resistant', 'not_rated']
COMPLIANCE_LABEL = {'compliant': 'Compliant', 'inconsistent': 'Inconsistent', 'resistant': 'Resistant', 'not_rated': 'Not rated yet'}


@lru_cache(maxsize=1)
def meta() -> dict[str, Any]:
    return json.loads((DATA_FILES / 'broker_meta.json').read_text(encoding='utf-8'))


def category(key: str) -> tuple[str, str | None]:
    if key.startswith('app-'):
        return 'platform', None
    entry = meta()['brokers'].get(key)
    if entry and entry.get('category') in meta()['categories'] and entry.get('evidence'):
        return entry['category'], entry['evidence']
    return 'unknown', None


def severity(cat: str, flags: dict[str, bool] | None) -> tuple[str, str]:
    flags = flags or {}
    if cat == 'people_search':
        return 'high', 'People search site: it publishes profiles anyone can look up.'
    sensitive = [LABEL[name] for name in SENSITIVE if flags.get(name)]
    if sensitive:
        return 'high', "California's registry says it collects " + ', '.join(sensitive) + '.'
    if cat in MEDIUM_CATEGORIES:
        return 'medium', CATEGORY_LABEL[cat] + ' broker: it trades in profiles built about people.'
    sharing = [LABEL[name] for name in SHARING if flags.get(name)]
    if sharing:
        return 'medium', "California's registry says it " + '; '.join(sharing) + ' in the past year.'
    if cat == 'platform':
        return 'low', 'A platform you may have an account with; it is written to only if you name it.'
    return 'unknown', 'Nothing reviewed is known about what it holds.'


def _requests(db: Database) -> list[dict[str, Any]]:
    """Every request this instance made, with its current snapshot and when it got a final answer."""
    rows = db.all('SELECT person_id, ref, snapshot FROM request_snapshots')
    finals = {(r['person_id'], r['ref']): r['at'] for r in db.all(
        "SELECT person_id, ref, MIN(at) AS at FROM request_events WHERE kind IN ('state', 'created') AND to_state IN ('done', 'no_record') "
        'GROUP BY person_id, ref')}
    out = []
    for row in rows:
        snap = json.loads(row['snapshot'])
        snap.update(person_id=row['person_id'], ref=row['ref'], final_at=finals.get((row['person_id'], row['ref'])))
        out.append(snap)
    return out


def rate_request(request: dict[str, Any], now: int | None = None) -> str:
    """One request's compliance, per the broker-insights spec."""
    now = int(now if now is not None else time.time())
    sent = request.get('sent_at') or 0
    if not sent:
        return 'not_rated'
    deadline = sent + laws.DEADLINE_DAYS.get(request.get('law') or '', 45) * DAY
    reminded, final, state = request.get('reminded') or 0, request.get('final_at'), request.get('state')
    if state in ('refused', 'id_wall'):
        return 'resistant'
    if final:
        return 'inconsistent' if final > deadline or (reminded and reminded < final) else 'compliant'
    if reminded and reminded + REMINDER_DAYS * DAY < now:
        return 'resistant'
    return 'not_rated'


def broker_stats(db: Database, now: int | None = None) -> dict[str, dict[str, Any]]:
    """Per broker key: compliance (worst rated request) and median days to a final answer, across the instance."""
    by_broker: dict[str, list[dict[str, Any]]] = {}
    for request in _requests(db):
        if request.get('broker'):
            by_broker.setdefault(request['broker'], []).append(request)
    order = {'resistant': 3, 'inconsistent': 2, 'compliant': 1, 'not_rated': 0}
    stats = {}
    for key, requests in by_broker.items():
        ratings = [rate_request(r, now) for r in requests]
        days = [(r['final_at'] - r['sent_at']) / DAY for r in requests if r.get('final_at') and r.get('sent_at')]
        stats[key] = {'compliance': max(ratings, key=order.__getitem__) if ratings else 'not_rated',
                      'response_days': round(statistics.median(days)) if days else None, 'requests': len(requests)}
    return stats


def broker_overview(gateway: Any, db: Database, person_id: str, *, bucket_filter: str = '', category_filter: str = '',
                    severity_filter: str = '', compliance_filter: str = '', q: str = '', limit: int = 100, offset: int = 0,
                    region_filter: str = '') -> dict[str, Any]:
    """Every broker for one person, with its insights and status, filtered as the Brokers screen asks. `region_filter` is
    "relevant" (brokers that can hold the person), "outside" (the others) or empty for every broker."""
    from .core import laws, regions
    from .monitoring import BUCKET_LABEL, bucket, latest_requests, state_words
    from .registry_flags import flags_for

    state = gateway.state(person_id)
    person = gateway.people.require(person_id)
    latest, skipped = latest_requests(state), set(state.get('skip') or [])
    flags, stats = flags_for(db), broker_stats(db)
    want = str(q or '').strip().lower()
    rows = []
    for key, broker in sorted(state['brokers'].items(), key=lambda item: item[1]['name'].lower()):
        if broker.get('same_as'):
            continue  # one company, one entry
        request = latest.get(key)
        cat, evidence = category(key)
        level, reason = severity(cat, flags.get(key))
        stat = stats.get(key, {})
        where = bucket(request['state'] if request else None, person.monitoring)
        places, places_from = regions.of(key, broker)
        out = regions.marked_out(state, key)
        row = {
            'key': key, 'name': broker['name'], 'email': broker.get('email', ''), 'website': broker.get('website', ''),
            'source': broker.get('source', ''), 'category': cat, 'category_label': CATEGORY_LABEL[cat], 'evidence': evidence,
            'severity': level, 'severity_reason': reason, 'disclosures': flags.get(key, {}),
            'compliance': stat.get('compliance', 'not_rated'), 'compliance_label': COMPLIANCE_LABEL[stat.get('compliance', 'not_rated')],
            'response_days': stat.get('response_days'), 'skipped': key in skipped,
            'bucket': where, 'bucket_label': BUCKET_LABEL[where], 'ref': request['ref'] if request else None,
            'state_words': state_words(request['state'] if request else None),
            'regions': places, 'regions_label': regions.label(places), 'regions_from': places_from, 'regions_why': regions.FROM[places_from],
            'relevant': regions.relevant(state, key, broker), 'included': regions.included(state, key),
            'out_of_region': {'ref': out.get('ref'), 'at': out.get('at')} if out else None,
        }
        if want and want not in row['name'].lower():
            continue
        if bucket_filter == 'skipped':
            if not row['skipped']:
                continue
        elif bucket_filter and (row['bucket'] != bucket_filter or row['skipped']):
            continue
        if (region_filter == 'relevant' and not row['relevant']) or (region_filter == 'outside' and row['relevant']):
            continue
        if (category_filter and cat != category_filter) or (severity_filter and level != severity_filter) or (
                compliance_filter and row['compliance'] != compliance_filter):
            continue
        rows.append(row)
    place = (state.get('profile') or {}).get('place')
    return {'total': len(rows), 'rows': rows[offset:offset + max(1, min(int(limit), 500))],
            'regions': {'place': place, 'place_label': laws.PLACES[place][0] if place in laws.PLACES else '', 'every_region': bool(regions.choices(state).get('all')),
                        'outside': regions.outside(state)}}
