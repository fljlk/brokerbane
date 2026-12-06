"""One broker list for the whole instance.

The list lives once, in `<data>/brokers/list.json`, and a refresh by anyone updates it for everyone. When the gateway
runs something for a person it first merges that list into the person's own copy (add what is missing, update what is
there), so a person added later starts with every broker Not started. What stays per person: skips, requests and the
brokers they added by hand (source "added by you"). Each source's count and date are kept in the `broker_sources` table.

Next to the list, `brokers/manual/` holds the registry files the operator downloaded by hand (Oregon, Texas, Vermont) and
`brokers/imports/` the lists the operator imported under a name of their own, so a refresh rebuilds the list without
losing either.
"""
from __future__ import annotations

import calendar
import csv
import io
import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .core import addresses, clock, registry, roster, storage
from .core import context as core_context
from .core import errors as core_errors
from .db import Database
from .errors import Problem

IMPORT_PREFIX = 'imported by you: '
HAND_ADDED = 'added by you'
MAX_TEXT = 8 * 1024 * 1024
MAX_ROWS = 20000
COLUMNS = {
    'name': {'name', 'broker', 'broker name', 'company', 'company name', 'legal name'},
    'email': {'email', 'e mail', 'privacy email', 'contact email', 'email address'},
    'website': {'website', 'site', 'url', 'web', 'web address'},
    'rights_url': {'rights url', 'rights page', 'rights', 'opt out', 'opt out url', 'opt out page', 'privacy page', 'privacy url'},
}
KIND_ORDER = {'registry': 0, 'reviewed': 1, 'platforms': 2, 'imported': 3}


def source_id(key: str) -> str:
    """Which source a broker key belongs to: ca, or, tx, vt, more, apps, or imp-<name> for an imported list."""
    head, _, rest = key.partition('-')
    if head == 'imp':
        return 'imp-' + rest.split('-')[0]
    return {'app': 'apps'}.get(head, head)


def _slug(name: str) -> str:
    return re.sub(r'[^a-z0-9]+', '', name.lower())[:30]


def _epoch(day: str) -> int | None:
    try:
        return calendar.timegm(time.strptime(day, '%Y-%m-%d'))
    except (TypeError, ValueError):
        return None


def _heading(title: str) -> str:
    return re.sub(r'[\s_-]+', ' ', str(title).strip().lower())


def parse_list(text: str) -> list[dict[str, Any]]:
    """The rows of an imported CSV or JSON file as dicts with name, email, website and rights_url (some may be missing).
    A row that is not even an object counts as an empty row, so it is skipped and counted like any other bad one."""
    text = str(text or '').lstrip('﻿')
    if len(text) > MAX_TEXT:
        raise Problem('That file is larger than 8 MB. Split it and import the parts one by one.', status=413)
    body = text.lstrip()
    if not body:
        raise Problem('The file is empty.')
    if body[0] in '[{':
        try:
            data = json.loads(body)
        except ValueError:
            raise Problem('That file is not valid JSON.') from None
        if isinstance(data, dict):
            data = data.get('brokers')
        if not isinstance(data, list):
            raise Problem('A JSON list is an array of brokers, or an object with a "brokers" array.')
        rows = [_normal(item) if isinstance(item, dict) else {} for item in data]
    else:
        first = body.splitlines()[0]
        delimiter = max(',;\t', key=first.count)
        table = list(csv.reader(io.StringIO(body), delimiter=delimiter))
        header = [_heading(title) for title in table[0]]
        at = {field: next((i for i, title in enumerate(header) if title in names), None) for field, names in COLUMNS.items()}
        if at['name'] is None or (at['email'] is None and at['rights_url'] is None):
            raise Problem('The file needs a name column and an email or rights_url column. Found: ' + ', '.join(t for t in table[0] if t.strip())[:200] + '.')
        rows = [{field: (row[i].strip() if i is not None and i < len(row) else '') for field, i in at.items()} for row in table[1:] if any(c.strip() for c in row)]
    if len(rows) > MAX_ROWS:
        raise Problem(f'That file has more than {MAX_ROWS} rows. Split it and import the parts one by one.', status=413)
    return rows


def _normal(item: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in item.items():
        for field, names in COLUMNS.items():
            if _heading(key) in names and field not in out:
                out[field] = value
    return out


class BrokerList:
    def __init__(self, data_dir: Path, db: Database | None = None, homes: Callable[[], list[Path]] | None = None,
                 fetcher: Callable[..., Any] | None = None):
        self.folder = Path(data_dir) / 'brokers'
        self.file = self.folder / 'list.json'
        self.db = db
        self.homes = homes or (lambda: [])
        self.fetcher = fetcher  # None: the registry module's own download; tests give a stand-in
        self._write_lock = threading.RLock()
        self._read_lock = threading.Lock()
        self._cache: tuple[tuple[int, int], dict[str, Any]] | None = None

    # reading the list
    def read(self) -> dict[str, Any] | None:
        """The instance list as last written, or None. Callers must not change what they get back."""
        try:
            stat = self.file.stat()
        except OSError:
            return None
        mark = (stat.st_mtime_ns, stat.st_size)
        with self._read_lock:
            if self._cache and self._cache[0] == mark:
                return self._cache[1]
            try:
                listing = json.loads(self.file.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return None
            if not isinstance(listing, dict) or not isinstance(listing.get('brokers'), dict) or not listing.get('version'):
                return None
            self._cache = (mark, listing)
            return listing

    def current(self) -> dict[str, Any] | None:
        """The instance list. An instance upgraded from per-person lists has none yet: it is built from the union of every
        person's copy (an empty union builds nothing)."""
        listing = self.read()
        if listing is not None:
            return listing
        with self._write_lock:
            listing = self.read()
            if listing is None:
                union = self._union()
                if union:
                    listing = self._write(union, {}, self._counted(union))
            return listing

    def _union(self) -> dict[str, dict[str, Any]]:
        union: dict[str, dict[str, Any]] = {}
        for home in self.homes():
            try:
                state = json.loads((home / 'state.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            brokers = state.get('brokers') if isinstance(state, dict) else None
            for key, broker in (brokers or {}).items() if isinstance(brokers, dict) else []:
                if isinstance(broker, dict) and broker.get('name') and broker.get('source') != HAND_ADDED and not broker.get('same_as'):
                    union.setdefault(key, broker)
        return union

    def total(self) -> int:
        listing = self.read()
        return len(listing['brokers']) if listing else 0

    # merging into a person's copy
    def merge_into(self, state: dict[str, Any], listing: dict[str, Any] | None = None) -> dict[str, int] | None:
        """Take the instance list into one person's state, with the core's own rules: entries are added or updated, a form-only
        company turns waiting letters into form sheets, and a company dropped from the list leaves too. Skips, requests and
        brokers added by hand are not touched."""
        listing = listing or self.current()
        if listing is None:
            return None
        taken = roster.take(state, listing['brokers'])
        gone = {key: same for key, same in (listing.get('gone') or {}).items() if key not in listing['brokers']}
        return {**taken, 'dropped': roster.forget(state, gone)}

    def sync(self) -> None:
        """Bring the person this operation runs for up to date with the instance list. Call inside their core context."""
        listing = self.current()
        if listing is None:
            return
        stamp = storage.home() / 'list.version'
        try:
            if stamp.read_text(encoding='utf-8').strip() == listing['version']:
                return
        except OSError:
            pass
        with storage.one_at_a_time():
            state = storage.load()
            self.merge_into(state, listing)
            storage.save(state)
        stamp.write_text(listing['version'], encoding='utf-8')

    def seed(self, home: Path) -> None:
        """A new person starts with the instance list, so every broker is Not started from the first day."""
        try:
            with core_context.use(core_context.Context(home=home)):
                self.sync()
        except core_errors.Oops:
            pass  # nothing of theirs exists yet; the first operation tries again

    @contextmanager
    def serving(self) -> Iterator[None]:
        """While an operation runs, the core's broker-list refresh refreshes the instance list instead of a private copy."""
        token = roster.shared.set(self.refresh)
        try:
            yield
        finally:
            roster.shared.reset(token)

    # refreshing
    def refresh(self) -> tuple[dict[str, Any], dict[str, str], str]:
        """Fetch every registry once and rebuild the instance list. Returns what roster.load_brokers needs: the brokers, the
        companies that left the list, and where the list came from."""
        with self._write_lock:
            previous = self.current()
            shipped = json.loads(registry.BUNDLED_LIST.read_text(encoding='utf-8')) if registry.BUNDLED_LIST.exists() else {}
            brokers, sources = dict(shipped.get('brokers') or {}), dict(shipped.get('sources') or {})
            manual = self._records('manual')
            for key, record in manual.items():  # a file the operator imported replaces what the shipped copy holds for that registry
                for old in [k for k in brokers if k.startswith(key + '-')]:
                    del brokers[old]
                brokers.update(record.get('brokers') or {})
                sources[key] = {**(sources.get(key) or {}), 'captured': clock.day(record.get('imported_at') or clock.now())}
            live = [source for source in registry.SOURCES if source['url']]
            for key, broker in ((previous or {}).get('brokers') or {}).items():  # kept for a registry that cannot be reached now
                if any(key.startswith(source['key'] + '-') for source in live):
                    brokers.setdefault(key, broker)
            data, problems = registry.gather({'brokers': brokers, 'sources': sources}, fetcher=self.fetcher, conditional=False)
            found = registry.usable(data['brokers'])
            if not found:
                raise core_errors.Oops('Could not reach any registry and there is no bundled list. Check your connection and try again.')
            where = 'the live registry and the list shipped with this tool' if len(problems) < len(live) else 'the list shipped with this tool'
            gone = {key: broker.get('same_as', '') for key, broker in data['brokers'].items() if broker.get('same_as')}
            gone.update({key: '' for key in registry.corrections().get('left_out', {}) if key not in gone})
            imports = self._records('imports')
            self._add_imports(found, gone, imports)
            for key in ((previous or {}).get('brokers') or {}):  # an imported list that was replaced or became a duplicate
                if key.startswith('imp-') and key not in found:
                    gone.setdefault(key, '')
            gone = {key: same for key, same in {**((previous or {}).get('gone') or {}), **gone}.items() if key not in found}
            self._write(found, gone, self._rows(data, problems, manual, imports, found))
            return found, gone, where

    @staticmethod
    def _add_imports(found: dict[str, Any], gone: dict[str, str], imports: dict[str, dict[str, Any]]) -> None:
        """Imported lists join the list as one entry per company: a company already on it is not added again."""
        names = {registry.name_key(broker['name']): key for key, broker in found.items() if registry.name_key(broker['name'])}
        for record in imports.values():
            for key, broker in sorted((record.get('brokers') or {}).items()):
                name = registry.name_key(broker['name'])
                if name in names:
                    gone[key] = names[name]
                else:
                    found[key] = broker
                    names[name] = key

    def _rows(self, data: dict[str, Any], problems: list[str], manual: dict[str, Any], imports: dict[str, Any],
              found: dict[str, Any]) -> dict[str, dict[str, Any]]:
        now, rows = clock.now(), {}
        before = {row['key']: row for row in self.db.all('SELECT * FROM broker_sources')} if self.db else {}
        for source in registry.SOURCES:
            key, info = source['key'], data['sources'].get(source['key']) or {}
            record, failed = manual.get(key), any(p.startswith(source['name'] + ':') for p in problems)
            if record:
                stamp, file_name = record.get('imported_at'), record.get('file_name') or None
            elif source['url'] and not failed:
                stamp, file_name = now, None
            else:
                stamp, file_name = (before.get(key) or {}).get('updated_at') or _epoch(info.get('captured', '')), None
            if info.get('brokers') or record:
                rows[key] = self._row(key, source['name'], 'registry', info.get('brokers', 0), stamp, source['page'], file_name)
        for key, name, kind in (('more-', 'Reviewed additions', 'reviewed'), ('app-', 'Platforms', 'platforms')):
            count = sum(1 for k in data['brokers'] if k.startswith(key))
            if count:
                rows[source_id(key)] = self._row(source_id(key), name, kind, count, now, None, None)
        for slug, record in imports.items():
            rows['imp-' + slug] = self._row('imp-' + slug, record['name'], 'imported', sum(1 for k in found if k.startswith(f'imp-{slug}-')),
                                            record.get('imported_at'), None, record.get('file_name') or None)
        return rows

    @staticmethod
    def _row(key: str, name: str, kind: str, count: int, stamp: int | None, page: str | None, file_name: str | None) -> dict[str, Any]:
        return {'key': key, 'name': name, 'kind': kind, 'count': int(count), 'updated_at': stamp, 'page': page, 'file_name': file_name}

    def _counted(self, brokers: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Rows for a list built without a refresh (from the people's copies): what each source contributes, with no date."""
        names = {source['key']: (source['name'], 'registry', source['page']) for source in registry.SOURCES}
        names.update(more=('Reviewed additions', 'reviewed', None), apps=('Platforms', 'platforms', None))
        counts: dict[str, int] = {}
        for key in brokers:
            counts[source_id(key)] = counts.get(source_id(key), 0) + 1
        rows = {}
        for key, count in counts.items():
            if key in names:
                rows[key] = self._row(key, names[key][0], names[key][1], count, None, names[key][2], None)
            elif key.startswith('imp-'):
                label = str(next(b.get('source', '') for k, b in brokers.items() if source_id(k) == key)).removeprefix(IMPORT_PREFIX)
                rows[key] = self._row(key, label or key, 'imported', count, None, None, None)
        return rows

    # writing the list and its sources
    def _write(self, brokers: dict[str, Any], gone: dict[str, str], rows: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
        listing = {'version': str(time.time_ns()), 'updated_at': clock.now(), 'brokers': brokers, 'gone': gone}
        self.folder.mkdir(parents=True, exist_ok=True)
        self._save(self.file, listing)
        if rows is not None and self.db is not None:
            with self.db.transaction() as conn:
                conn.execute('DELETE FROM broker_sources')
                for row in rows.values():
                    self._insert(conn, row)
        return listing

    @staticmethod
    def _insert(conn: Any, row: dict[str, Any]) -> None:
        conn.execute('INSERT OR REPLACE INTO broker_sources (key, name, kind, count, updated_at, page, file_name) VALUES (?, ?, ?, ?, ?, ?, ?)',
                     (row['key'], row['name'], row['kind'], row['count'], row['updated_at'], row['page'], row['file_name']))

    @staticmethod
    def _save(file: Path, value: dict[str, Any]) -> None:
        temp = file.with_suffix('.tmp')
        temp.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True), encoding='utf-8')
        for attempt in range(5):  # a reader on Windows can hold the file for a moment
            try:
                os.replace(temp, file)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05)

    def _records(self, folder: str) -> dict[str, dict[str, Any]]:
        out = {}
        for file in sorted((self.folder / folder).glob('*.json')):
            try:
                record = json.loads(file.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if isinstance(record, dict) and isinstance(record.get('brokers'), dict):
                out[file.stem] = record
        return out

    # what the operator brings in
    def _patch(self, drop_prefix: str, entries: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
        """Replace one source's entries in the list without a refresh; nobody waits on the network for an import."""
        listing = self.current() or {'brokers': {}, 'gone': {}}
        brokers = {key: broker for key, broker in listing['brokers'].items() if not key.startswith(drop_prefix)}
        removed = {key: '' for key in listing['brokers'] if key.startswith(drop_prefix) and key not in entries}
        brokers.update(entries)
        gone = {key: same for key, same in {**(listing.get('gone') or {}), **removed}.items() if key not in brokers}
        written = self._write(brokers, gone, None)
        if self.db is not None:
            with self.db.transaction() as conn:
                self._insert(conn, row)
        return written

    def _names(self, listing: dict[str, Any] | None, leaving: str) -> dict[str, str]:
        return {registry.name_key(broker['name']): key for key, broker in ((listing or {}).get('brokers') or {}).items()
                if not key.startswith(leaving) and registry.name_key(broker['name'])}

    def import_list(self, name: str, text: str, file_name: str = '') -> dict[str, Any]:
        """Import a CSV or JSON list of brokers under a name the operator chose."""
        source = ' '.join(str(name or '').split())[:60]
        slug = _slug(source)
        if not slug:
            raise Problem('Give the list a name, with letters or digits, so you can tell where its brokers came from.')
        rows = parse_list(text)
        prefix = f'imp-{slug}-'
        with self._write_lock:
            names = self._names(self.current(), prefix)
            entries: dict[str, Any] = {}
            skipped = already = 0
            for row in rows:
                broker_name = ' '.join(str(row.get('name') or '').split())[:200]
                email = addresses.clean_email(row.get('email'))
                rights = addresses.web_address(str(row.get('rights_url') or '')[:300])
                company = registry.name_key(broker_name)
                if not company or not (email or rights):
                    skipped += 1
                elif company in names:
                    already += 1
                else:
                    names[company] = prefix + company.replace(' ', '-')[:80]
                    entries[names[company]] = {'name': broker_name, 'email': email, 'website': addresses.web_address(str(row.get('website') or '')[:300]),
                                               'rights_url': rights, 'source': IMPORT_PREFIX + source}
            if not entries and not already:
                raise Problem(f'Nothing was imported: all {len(rows)} rows lack a name, or lack both an email address and a rights page.')
            record = {'name': source, 'file_name': ' '.join(str(file_name or '').split())[:120], 'imported_at': clock.now(), 'brokers': entries}
            (self.folder / 'imports').mkdir(parents=True, exist_ok=True)
            self._save(self.folder / 'imports' / (slug + '.json'), record)
            self._patch(prefix, entries, self._row('imp-' + slug, source, 'imported', len(entries), record['imported_at'], None, record['file_name'] or None))
        return {'source': source, 'imported': len(entries), 'skipped': skipped, 'already_listed': already, 'rows': len(rows)}

    def import_registry_file(self, key: str, text: str, file_name: str = '') -> dict[str, Any]:
        """Import the file downloaded by hand from a registry that cannot be fetched by program (Oregon, Texas, Vermont)."""
        source = next((s for s in registry.SOURCES if s['key'] == key), None)
        if source is None:
            raise Problem('No such source.', status=404)
        if source['url']:
            raise Problem(source['name'] + ' is refreshed by itself; use Refresh the list.')
        if len(str(text)) > MAX_TEXT:
            raise Problem('That file is larger than 8 MB.', status=413)
        try:
            found = source['read'](str(text or ''))
        except core_errors.Oops as problem:
            raise Problem(str(problem) + ' Is this the file downloaded from the registry\'s own page?') from None
        if len(found) < source['least']:
            raise Problem(f"That file lists only {len(found)} brokers, so it does not look like the whole registry. Nothing was imported.")
        record = {'file_name': ' '.join(str(file_name or '').split())[:120], 'imported_at': clock.now(), 'brokers': found}
        with self._write_lock:
            names = self._names(self.current(), key + '-')
            entries = {}
            for broker_key, broker in sorted(found.items()):
                company = registry.name_key(broker['name'])
                if company and company not in names:
                    names[company] = broker_key
                    entries[broker_key] = broker
            (self.folder / 'manual').mkdir(parents=True, exist_ok=True)
            self._save(self.folder / 'manual' / (key + '.json'), record)
            self._patch(key + '-', entries, self._row(key, source['name'], 'registry', len(found), record['imported_at'], source['page'], record['file_name'] or None))
        return {'source': source['name'], 'imported': len(entries), 'in_file': len(found), 'already_listed': len(found) - len(entries)}

    # the Sources panel
    def sources(self) -> list[dict[str, Any]]:
        """Every source with its count, when it was last refreshed or imported, and where it comes from."""
        rows = {row['key']: dict(row) for row in self.db.all('SELECT * FROM broker_sources')} if self.db is not None else {}
        listing = self.current()
        if not rows and listing:
            rows = self._counted(listing['brokers'])
        for source in registry.SOURCES:
            rows.setdefault(source['key'], self._row(source['key'], source['name'], 'registry', 0, None, source['page'], None))
            rows[source['key']].update(page=source['page'], by_hand=not source['url'])
        out = [{**row, 'by_hand': row.get('by_hand', False)} for row in rows.values()]
        order = {source['key']: n for n, source in enumerate(registry.SOURCES)}
        out.sort(key=lambda row: (KIND_ORDER.get(row['kind'], 9), order.get(row['key'], 99), row['name'].lower()))
        return out
