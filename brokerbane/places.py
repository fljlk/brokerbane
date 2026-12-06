"""Where you live: a bundled gazetteer (GeoNames, CC BY 4.0) searched on this server, and the law each place maps to.

The browser asks this server and never an outside service. An online lookup for places the gazetteer lacks exists, but is off
until the operator turns it on (see PlaceSearch.online_enabled).
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .errors import Problem
from .paths import DATA_FILES

PLACES_DB = DATA_FILES / 'places.sqlite'
DEFAULT_GEOCODER = 'https://photon.komoot.io/api'
SETTING = 'places_online'
MIN_ONLINE_CHARS = 3
ONLINE_BELOW = 3          # ask the geocoder only when the bundled search found fewer places than this
ONLINE_GAP = 1.0          # seconds between requests to the geocoder, for the whole instance
MAX_QUERY = 80
ALT_SEP = 'qaltq'          # written between alternate names in the index (scripts/build_places.py)

# The law table: where you live decides which law the letters quote. The keys are laws.PLACES.
EU_EEA = frozenset('AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE IS LI NO'.split())
COUNTRY_LAW = {
    'GB': 'uk', 'BR': 'brazil', 'AU': 'australia', 'CH': 'switzerland', 'MX': 'mexico', 'ZA': 'south_africa', 'JP': 'japan',
    'CL': 'chile', 'AR': 'argentina', 'CO': 'colombia', 'EC': 'ecuador', 'PE': 'peru', 'UY': 'uruguay', 'IL': 'israel', 'IN': 'india',
}


def law_for(country: str, region: str = '') -> str:
    """The key in laws.PLACES for a country (ISO 3166 alpha-2) and a region code (US state letters, Canadian province letters)."""
    country, region = (country or '').upper(), (region or '').upper()
    if country in EU_EEA:
        return 'eu'
    if country == 'US':
        return 'california' if region == 'CA' else 'us_other'
    if country == 'CA':
        return 'quebec' if region == 'QC' else 'canada_other'
    return COUNTRY_LAW.get(country, 'other')


def fold(text: str) -> str:
    """Lower case, no accents: how names are compared."""
    decomposed = unicodedata.normalize('NFKD', (text or '').casefold())
    return ''.join(c for c in decomposed if not unicodedata.combining(c))


def _tokens(text: str) -> list[str]:
    return re.findall(r'\w+', text)


def _suggestion(kind: str, city: str, region: str, country: str, country_code: str, region_code: str, *, online: bool = False) -> dict[str, Any]:
    parts = [p for p in (city, region, country) if p]
    return {'kind': kind, 'city': city, 'region': region, 'country': country, 'country_code': country_code, 'region_code': region_code,
            'law': law_for(country_code, region_code), 'label': ', '.join(parts), 'online': online}


class Gazetteer:
    """The bundled places.sqlite, opened read-only. Absent or unreadable, it finds nothing rather than failing."""

    def __init__(self, path: Path | str = PLACES_DB):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    def _db(self) -> sqlite3.Connection | None:
        if self._conn is None:
            if not self.path.exists():
                return None
            try:
                conn = sqlite3.connect(f'{self.path.resolve().as_uri()}?mode=ro', uri=True, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                conn.execute('SELECT 1 FROM place LIMIT 1')
            except sqlite3.Error:
                return None
            self._conn = conn
        return self._conn

    @property
    def available(self) -> bool:
        with self._lock:
            return self._db() is not None

    def meta(self) -> dict[str, str]:
        with self._lock:
            conn = self._db()
            return {r['key']: r['value'] for r in conn.execute('SELECT key, value FROM meta')} if conn else {}

    def countries(self) -> list[dict[str, str]]:
        with self._lock:
            conn = self._db()
            rows = conn.execute('SELECT name, iso AS country FROM country').fetchall() if conn else []
        return sorted(({'code': r['country'], 'name': r['name'], 'law': law_for(r['country'])} for r in rows), key=lambda c: fold(c['name']))

    def country_name(self, code: str) -> str:
        with self._lock:
            conn = self._db()
            row = conn.execute('SELECT name FROM country WHERE iso = ?', (code.upper(),)).fetchone() if conn else None
        return row['name'] if row else ''

    def region_code(self, country: str, name: str) -> str:
        """The region code for a region's name, for a place the online lookup found."""
        wanted = fold(name)
        with self._lock:
            conn = self._db()
            rows = conn.execute('SELECT code, name FROM region WHERE country = ?', (country.upper(),)).fetchall() if conn else []
        for row in rows:
            if fold(row['name']) == wanted:
                return row['code']
        return ''

    def search(self, q: str, limit: int = 8) -> list[dict[str, Any]]:
        head, _, rest = q.partition(',')
        tokens = _tokens(head)
        if not tokens or sum(len(t) for t in tokens) < 2:
            return []
        phrase = '"' + ' '.join(tokens) + '" *'
        strong = '{name ascii} : ^' + phrase  # the name itself starts with what was typed
        other_name = '{alt} : "' + ' '.join([ALT_SEP, *tokens, ALT_SEP]) + '"'  # one whole name in another language ("münchen" for Munich)
        wanted = [fold(t) for t in _tokens(rest)]
        sql = ('SELECT p.id, p.kind, p.name, p.country, p.region, p.population, c.name AS country_name, r.name AS region_name '
               'FROM place_fts f JOIN place p ON p.id = f.rowid JOIN country c ON c.iso = p.country '
               'LEFT JOIN region r ON r.country = p.country AND r.code = p.region '
               'WHERE place_fts MATCH ? ORDER BY p.population DESC LIMIT ?')
        with self._lock:
            conn = self._db()
            if conn is None:
                return []
            try:
                first = conn.execute(sql, (strong, 200)).fetchall()
                second = conn.execute(sql, (phrase, 200)).fetchall()
                exact_alt = {r['id'] for r in conn.execute(sql, (other_name, 200)).fetchall()}
            except sqlite3.Error:
                return []
        found, seen = [], set()
        first_ids = {r['id'] for r in first}
        typed = ' '.join(fold(t) for t in tokens)
        # the name typed in full, in any language, first (a country or region before a city of the same name, then by population),
        # then names that start with it, then the rest; those two groups by population, which SQL already did
        kind_rank = {'country': 0, 'region': 1, 'city': 2}
        rows = [*first, *(r for r in second if r['id'] not in first_ids)]

        def rank(r: sqlite3.Row) -> tuple[int, int, int]:
            if fold(r['name']) == typed or r['id'] in exact_alt:
                return 0, kind_rank[r['kind']], -r['population']
            return (1, 0, 0) if r['id'] in first_ids else (2, 0, 0)
        rows.sort(key=rank)
        for row in rows:
            kind = row['kind']
            region_name = row['region_name'] or ''
            if kind == 'city':
                city, region = row['name'], region_name
            elif kind == 'region':
                city, region = '', row['name']
            else:
                city, region = '', ''
            country_name = row['country_name']
            if wanted:
                words = [fold(w) for w in _tokens(f'{region} {country_name} {row["country"]}')]
                if not all(any(w.startswith(t) for w in words) for t in wanted):
                    continue
            key = (kind, fold(city), fold(region), row['country'])
            if key in seen:
                continue
            seen.add(key)
            found.append(_suggestion(kind, city, region, country_name, row['country'], row['region'] if kind != 'country' else ''))
            if len(found) >= limit:
                break
        return found


class PlaceSearch:
    """Searches the gazetteer and, only when the operator has switched it on, one outside geocoder as well."""

    def __init__(self, db: Any = None, gazetteer: Gazetteer | None = None, *, http_get: Callable[[str, dict[str, Any]], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic, geocoder_url: str | None = None):
        self.db = db
        self.gazetteer = gazetteer or Gazetteer()
        self._http_get = http_get or _http_get
        self._clock = clock
        self._geocoder_url = geocoder_url
        self._lock = threading.Lock()
        self._last: float | None = None

    # the operator's choice
    def online_enabled(self) -> bool:
        return bool(self.db.get_setting(SETTING, False)) if self.db is not None else False

    def set_online(self, enabled: bool) -> None:
        if enabled:
            self.geocoder_url()  # refuse a forbidden address now rather than silently later
        self.db.set_setting(SETTING, True if enabled else None)

    def geocoder_url(self) -> str:
        url = (self._geocoder_url or os.environ.get('BROKERBANE_GEOCODER_URL') or DEFAULT_GEOCODER).strip()
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.hostname:
            raise Problem('BROKERBANE_GEOCODER_URL must be an http or https address.')
        host = parts.hostname.lower()
        if host == 'nominatim.openstreetmap.org' or host.endswith('.openstreetmap.org'):
            raise Problem("Nominatim's public server forbids autocomplete. Set BROKERBANE_GEOCODER_URL to Photon or to your own Nominatim.")
        return url

    def settings(self) -> dict[str, Any]:
        try:
            host, problem = urlsplit(self.geocoder_url()).hostname, None
        except Problem as error:
            host, problem = None, error.message
        meta = self.gazetteer.meta()
        return {'online': self.online_enabled(), 'geocoder_host': host, 'geocoder_problem': problem, 'available': self.gazetteer.available,
                'built': meta.get('built'), 'credit': meta.get('credit')}

    # searching
    def search(self, q: str, limit: int = 8) -> list[dict[str, Any]]:
        q = (q or '').strip()[:MAX_QUERY]
        limit = max(1, min(limit, 8))
        found = self.gazetteer.search(q, limit)
        if len(found) < ONLINE_BELOW and len(q) >= MIN_ONLINE_CHARS and self.online_enabled():
            have = {(fold(p['city']), fold(p['region']), p['country_code']) for p in found}
            for extra in self._online(q):
                key = (fold(extra['city']), fold(extra['region']), extra['country_code'])
                if key not in have:
                    have.add(key)
                    found.append(extra)
        return found[:limit]

    def countries(self) -> list[dict[str, str]]:
        return self.gazetteer.countries()

    def _online(self, q: str) -> list[dict[str, Any]]:
        try:
            url = self.geocoder_url()
        except Problem:
            return []
        with self._lock:
            now = self._clock()
            if self._last is not None and now - self._last < ONLINE_GAP:
                return []
            self._last = now
        try:
            data = self._http_get(url, {'q': q, 'limit': 5, 'lang': 'en'})
            features = data.get('features', []) if isinstance(data, dict) else []
        except Exception:  # a geocoder that is down, slow or rude must never break typing
            return []
        out = []
        for feature in features:
            props = feature.get('properties') if isinstance(feature, dict) else None
            if isinstance(props, dict) and (place := self._from_photon(props)):
                out.append(place)
        return out

    def _from_photon(self, props: dict[str, Any]) -> dict[str, Any] | None:
        kind = {'city': 'city', 'district': 'city', 'locality': 'city', 'county': 'region', 'state': 'region', 'country': 'country'}.get(props.get('type'))
        code = str(props.get('countrycode') or '').upper()
        if not kind or len(code) != 2:
            return None
        country = _text(props, 'country') or self.gazetteer.country_name(code)
        region = '' if kind == 'country' else _text(props, 'state') or (_text(props, 'name') if kind == 'region' else '')
        city = (_text(props, 'city') or _text(props, 'name')) if kind == 'city' else ''
        if kind == 'city' and not city:
            return None
        return _suggestion(kind, city, region, country, code, self.gazetteer.region_code(code, region) if region else '', online=True)


def _text(props: dict[str, Any], key: str) -> str:
    return str(props.get(key) or '').strip()[:120]


def _http_get(url: str, params: dict[str, Any]) -> Any:
    import httpx

    response = httpx.get(url, params=params, timeout=3.0, follow_redirects=False, headers={'Accept': 'application/json'})
    response.raise_for_status()
    return response.json()
