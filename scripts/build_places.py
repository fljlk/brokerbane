"""Build brokerbane/data/places.sqlite, the gazetteer behind the place field, from GeoNames dumps.

Sources (https://download.geonames.org/export/dump/, licence CC BY 4.0, https://creativecommons.org/licenses/by/4.0/):
  cities1000.zip         places with a population over 1,000, or administrative seats
  admin1CodesASCII.txt   the first level of regions (states, provinces, ...)
  countryInfo.txt        countries

Run it with isolated mode, since the inputs are downloaded and untrusted:

    python -I scripts/build_places.py --download-to <new empty folder>
    python -I scripts/build_places.py --cities cities1000.zip --admin1 admin1CodesASCII.txt --countries countryInfo.txt

Only the standard library is used. The output holds, in about 15 MB or less:
  place      one row per pickable entry: a city, a region or a country (name, country, region code, population)
  place_fts  an FTS5 index over name, ASCII name and Latin-script alternate names (contentless: it stores no copy of the text)
  country    country names by ISO code; region: region names by country and code (both are lookups for display)
  meta       source, licence, build date and the hash of each input
"""
from __future__ import annotations

import argparse
import hashlib
import sqlite3
import sys
import unicodedata
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path

BASE = 'https://download.geonames.org/export/dump/'
FILES = {'cities': 'cities1000.zip', 'admin1': 'admin1CodesASCII.txt', 'countries': 'countryInfo.txt'}
# a word that is never a place name, written between alternate names so a search can match one whole name (same value in places.py)
ALT_SEP = 'qaltq'
MAX_BYTES = 200 * 1024 * 1024  # a download or an unpacked member bigger than this is refused
LICENCE = 'CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)'
SOURCE = 'GeoNames (https://www.geonames.org/), ' + BASE

# GeoNames numbers Canada's provinces; the rest of brokerbane (and people) use the postal letters.
CANADA = {'01': 'AB', '02': 'BC', '03': 'MB', '04': 'NB', '05': 'NL', '07': 'NS', '08': 'ON', '09': 'PE', '10': 'QC', '11': 'SK',
          '12': 'YT', '13': 'NT', '14': 'NU'}

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE country (iso TEXT PRIMARY KEY, name TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE region (country TEXT NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY (country, code)) WITHOUT ROWID;
CREATE TABLE place (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('city', 'region', 'country')),
  name TEXT NOT NULL,
  country TEXT NOT NULL,
  region TEXT NOT NULL DEFAULT '',
  population INTEGER NOT NULL DEFAULT 0
);
CREATE VIRTUAL TABLE place_fts USING fts5(name, ascii, alt, content='', tokenize='unicode61 remove_diacritics 2');
"""


def fold(text: str) -> str:
    """Lower case without accents, for comparing names."""
    decomposed = unicodedata.normalize('NFKD', text.casefold())
    return ''.join(c for c in decomposed if not unicodedata.combining(c))


def is_latin(text: str) -> bool:
    for c in text:
        if c.isalpha() and not unicodedata.name(c, '').startswith('LATIN'):
            return False
    return True


def alternates(name: str, ascii_name: str, raw: str, population: int) -> str:
    """The Latin-script alternate names worth indexing: few for small places, more where other languages are likely to type them."""
    limit = 50 if population >= 1_000_000 else 15 if population >= 200_000 else 5
    seen = {fold(name), fold(ascii_name)}
    kept: list[str] = []
    for candidate in raw.split(','):
        candidate = candidate.strip()
        if len(candidate) < 3 or any(c.isdigit() for c in candidate) or not is_latin(candidate):
            continue
        # codes ("MUC") and lower-case romanisations of other scripts ("mwnkh") crowd out the names people type
        if candidate.isupper() or not candidate[0].isupper():
            continue
        key = fold(candidate)
        if key in seen:
            continue
        seen.add(key)
        kept.append(candidate)
    # names with no accents first: they are the ones typed on a plain keyboard
    kept.sort(key=lambda n: (fold(n) != n.casefold(), len(n)))
    return f' {ALT_SEP} '.join(['', *kept[:limit], '']).strip() if kept else ''


def fetch(url: str, target: Path) -> None:
    request = urllib.request.Request(url, headers={'User-Agent': 'brokerbane-build-places'})
    with urllib.request.urlopen(request, timeout=60) as response, target.open('wb') as out:  # noqa: S310 (fixed https URL)
        size = 0
        while chunk := response.read(1 << 16):
            size += len(chunk)
            if size > MAX_BYTES:
                raise SystemExit(f'{url} is bigger than {MAX_BYTES} bytes; refusing it.')
            out.write(chunk)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def read_cities(path: Path):
    """Rows of cities1000.txt, read from the zip (only that member) or from a plain file."""
    if zipfile.is_zipfile(path):
        archive = zipfile.ZipFile(path)
        info = archive.getinfo('cities1000.txt')
        if info.file_size > MAX_BYTES:
            raise SystemExit('cities1000.txt is bigger than expected; refusing it.')
        stream = archive.open(info)
        lines = (line.decode('utf-8') for line in stream)
    else:
        lines = path.open(encoding='utf-8')
    for line in lines:
        parts = line.rstrip('\n').split('\t')
        if len(parts) >= 15:
            yield parts


def read_admin1(path: Path) -> dict[tuple[str, str], str]:
    out = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        parts = line.split('\t')
        if len(parts) >= 2 and '.' in parts[0]:
            country, code = parts[0].split('.', 1)
            out[(country, CANADA.get(code, code) if country == 'CA' else code)] = parts[1]
    return out


def read_countries(path: Path) -> list[tuple[str, str, int]]:
    out = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.startswith('#') or not line.strip():
            continue
        parts = line.split('\t')
        if len(parts) >= 8 and len(parts[0]) == 2:
            out.append((parts[0], parts[4], int(parts[7] or 0)))
    return out


def build(cities: Path, admin1: Path, countries: Path, out: Path, built: str | None = None) -> dict[str, int]:
    regions = read_admin1(admin1)
    country_rows = read_countries(countries)
    known = {iso for iso, _, _ in country_rows}
    built = built or datetime.now(UTC).strftime('%Y-%m-%d')
    entries: list[tuple[str, str, str, str, int, str, str]] = []  # kind, name, country, region, population, ascii, alt
    region_population: dict[tuple[str, str], int] = {}
    for row in read_cities(cities):
        name, ascii_name, raw_alt, country, code, population = row[1], row[2], row[3], row[8], row[10], int(row[14] or 0)
        if country not in known:
            continue
        if country == 'CA':
            code = CANADA.get(code, code)
        if (country, code) not in regions:
            code = ''
        region_population[(country, code)] = region_population.get((country, code), 0) + population
        entries.append(('city', name, country, code, population, ascii_name, alternates(name, ascii_name, raw_alt, population)))
    for iso, name, population in country_rows:
        entries.append(('country', name, iso, '', population, name, ''))
    for (country, code), name in regions.items():
        if country in known:
            entries.append(('region', name, country, code, region_population.get((country, code), 0), name, ''))
    # a stable order, so two builds of the same inputs give the same file
    entries.sort(key=lambda e: (-e[4], e[0], e[2], e[3], e[1]))

    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    conn = sqlite3.connect(out)
    try:
        conn.executescript(SCHEMA)
        conn.executemany('INSERT INTO country VALUES (?, ?)', sorted((iso, name) for iso, name, _ in country_rows))
        conn.executemany('INSERT INTO region VALUES (?, ?, ?)', [(c, code, name) for (c, code), name in sorted(regions.items()) if c in known])
        for number, (kind, name, country, region, population, ascii_name, alt) in enumerate(entries, start=1):
            conn.execute('INSERT INTO place (id, kind, name, country, region, population) VALUES (?, ?, ?, ?, ?, ?)',
                         (number, kind, name, country, region, population))
            conn.execute('INSERT INTO place_fts (rowid, name, ascii, alt) VALUES (?, ?, ?, ?)', (number, name, '' if ascii_name == name else ascii_name, alt))
        conn.execute("INSERT INTO place_fts (place_fts) VALUES ('optimize')")
        meta = {'source': SOURCE, 'licence': LICENCE, 'built': built, 'credit': 'Place names from GeoNames, licensed CC BY 4.0.',
                'files': ', '.join(FILES.values()),
                **{f'sha256:{name}': sha256(path) for name, path in (('cities1000', cities), ('admin1CodesASCII', admin1), ('countryInfo', countries))}}
        conn.executemany('INSERT INTO meta VALUES (?, ?)', meta.items())
        conn.commit()
        counts = {kind: conn.execute('SELECT COUNT(*) FROM place WHERE kind = ?', (kind,)).fetchone()[0] for kind in ('city', 'region', 'country')}
        conn.execute('VACUUM')
    finally:
        conn.close()
    return counts


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--cities', type=Path, help='cities1000.zip (or the unzipped cities1000.txt)')
    parser.add_argument('--admin1', type=Path, help='admin1CodesASCII.txt')
    parser.add_argument('--countries', type=Path, help='countryInfo.txt')
    parser.add_argument('--download-to', type=Path, help='an empty folder: download any input not given into it')
    parser.add_argument('--out', type=Path, default=root / 'brokerbane' / 'data' / 'places.sqlite')
    parser.add_argument('--date', help='build date to record (YYYY-MM-DD); default today, UTC')
    args = parser.parse_args(argv)
    paths = {'cities': args.cities, 'admin1': args.admin1, 'countries': args.countries}
    missing = [key for key, path in paths.items() if path is None]
    if missing:
        if not args.download_to:
            parser.error('give --cities, --admin1 and --countries, or --download-to a new empty folder')
        args.download_to.mkdir(parents=True, exist_ok=True)
        for key in missing:
            target = args.download_to / FILES[key]
            print('downloading', BASE + FILES[key], file=sys.stderr)
            fetch(BASE + FILES[key], target)
            paths[key] = target
    counts = build(paths['cities'], paths['admin1'], paths['countries'], args.out, args.date)
    print(f'{args.out}: {args.out.stat().st_size / 1e6:.1f} MB, {counts["city"]} cities, {counts["region"]} regions, {counts["country"]} countries')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
