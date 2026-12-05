"""What California's registry says each broker collects and sells.

The California registry (the same official file the core reads for the broker list) carries yes/no disclosures:
whether the broker collects minors' data, precise geolocation, biometrics and so on, and whether it sold data to
a foreign actor, governments, law enforcement or a developer of AI models. These are cached per broker and used
by the severity rule. A column that is missing, or no network, leaves the flag unknown.
"""
from __future__ import annotations

import csv
import io
import json
import time
import urllib.request
from collections.abc import Callable

from . import __version__
from .core import registry
from .db import Database

# flag name -> words that identify its column heading (headings use curly apostrophes and non-breaking hyphens)
SENSITIVE = {
    'minors': 'collects personal information of minors',
    'account_logins': 'account logins or numbers with security codes',
    'government_ids': 'government-issued identification numbers',
    'citizenship': 'citizenship data',
    'union_membership': 'union membership status',
    'sexual_orientation': 'sexual orientation status',
    'gender_identity': 'gender identity and gender expression',
    'biometrics': 'biometric data',
    'precise_geolocation': 'precise geolocation',
    'reproductive_health': 'reproductive health care data',
}
SHARING = {
    'sold_foreign': 'to a foreign actor',
    'sold_federal': 'to the federal government',
    'sold_states': 'to other state governments',
    'sold_law_enforcement': 'to law enforcement',
    'sold_ai': 'developer of a genai system',
}
COLUMNS = {**SENSITIVE, **SHARING}
LABEL = {
    'minors': "minors' personal information", 'account_logins': 'account logins with security codes',
    'government_ids': 'government identification numbers', 'citizenship': 'citizenship and immigration status',
    'union_membership': 'union membership', 'sexual_orientation': 'sexual orientation', 'gender_identity': 'gender identity',
    'biometrics': 'biometric data', 'precise_geolocation': 'precise geolocation', 'reproductive_health': 'reproductive health care data',
    'sold_foreign': 'sold or shared data with a foreign actor', 'sold_federal': 'sold or shared data with the federal government',
    'sold_states': 'sold or shared data with other state governments', 'sold_law_enforcement': 'sold or shared data with law enforcement',
    'sold_ai': 'sold or shared data with an AI model developer',
}


def _norm(text: str) -> str:
    return (text.replace('’', "'").replace('‑', '-').replace('‐', '-').replace(' ', ' ')).lower()


def parse(text: str) -> dict[str, dict[str, bool]]:
    """{'ca-<id>': {flag: True/False}} from the registry CSV; a flag whose cell is neither yes nor no is left out."""
    rows = list(csv.reader(io.StringIO(text.lstrip('﻿'))))
    if not rows:
        return {}
    heads = [_norm(cell) for cell in rows[0]]
    id_column = next((i for i, head in enumerate(heads) if head.startswith('broker id')), None)
    if id_column is None:
        return {}
    where = {flag: next((i for i, head in enumerate(heads) if words in head), None) for flag, words in COLUMNS.items()}
    found: dict[str, dict[str, bool]] = {}
    for row in rows[1:]:
        number = row[id_column].strip() if len(row) > id_column else ''
        if not number.isdigit():
            continue
        flags = {}
        for flag, column in where.items():
            cell = row[column].strip().lower() if column is not None and len(row) > column else ''
            if cell in ('yes', 'no'):
                flags[flag] = cell == 'yes'
        found['ca-' + number.lower()] = flags
    return found


def _download() -> str:
    request = urllib.request.Request(registry.REGISTRY_URL, headers={
        'Accept': 'text/csv,*/*', 'User-Agent': 'brokerbane/' + __version__ + ' (public registry disclosures)'})
    with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310: the official registry address
        return response.read().decode('utf-8-sig', errors='replace')


def refresh(db: Database, fetch: Callable[[], str] | None = None) -> int:
    """Download and cache the disclosures. Returns how many brokers were updated; 0 and the old cache on failure."""
    try:
        parsed = parse((fetch or _download)())
    except Exception:  # no network, a changed file: keep what we have
        return 0
    now = int(time.time())
    with db.transaction() as conn:
        for key, flags in parsed.items():
            conn.execute('INSERT OR REPLACE INTO registry_flags (broker_key, flags, fetched_at) VALUES (?, ?, ?)',
                         (key, json.dumps(flags, separators=(',', ':')), now))
    return len(parsed)


def flags_for(db: Database) -> dict[str, dict[str, bool]]:
    return {row['broker_key']: json.loads(row['flags']) for row in db.all('SELECT broker_key, flags FROM registry_flags')}
