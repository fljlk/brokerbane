"""The broker list: official registries, reviewed reports and platforms, merged into one entry per company."""

import csv
import io
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from . import VERSION, addresses, clock, errors, laws, regions, storage


REGISTRY_URL = 'https://cppa.ca.gov/data_broker_registry/registry.csv'


def rows_of(text):
    """Split a registry CSV into its rows and a way to find a column by its heading."""
    rows = list(csv.reader(io.StringIO(text.lstrip('\ufeff'))))
    if not rows:
        raise errors.Oops('The registry file is empty.')
    header = [' '.join(h.lower().split()) for h in rows[0]]

    def column(test, required=True):
        for index, title in enumerate(header):
            if test(title):
                return index
        if required:
            raise errors.Oops('The registry changed its columns. Nothing was imported.')
        return None

    return rows[1:], column


def cell(row, index):
    return row[index].strip() if index is not None and index < len(row) else ''


def reader(prefix, source, good, columns, rights_of, optional=()):
    """One reader for every registry. Nothing is invented: a row without a proper number and a name is skipped.
    `columns` finds the number, name, email, website and rights headings, in that order. A heading whose position
    is in `optional` may be missing from the file (brokerbane); every other one must be there."""
    def read(text):
        rows, column = rows_of(text)
        at, brokers = [column(test, index not in optional) for index, test in enumerate(columns)], {}
        for row in rows:
            number, name, mail, site, rights = (cell(row, index) for index in at)
            if good(number) and name.split():
                brokers[prefix + number.lower()] = {'name': ' '.join(name.split())[:200], 'email': addresses.clean_email(mail), 'website': site[:300], 'rights_url': rights_of(rights, site[:300]), 'source': source}
        return brokers
    return read


def page_or_site(rights, site):
    return rights[:300] if addresses.web_address(rights[:300]) else site


read_registry = reader('ca-', 'california registry', str.isdigit, [lambda h: h.startswith('broker id'), lambda h: h.startswith('data broker name'), lambda h: 'primary contact email' in h,
                       lambda h: h.startswith('data broker primary website') and 'exercise' not in h, lambda h: 'how consumers can exercise' in h], lambda rights, site: rights.split()[0][:300] if rights else '')
read_oregon = reader('or-', 'oregon registry', re.compile(r'[A-Za-z]+-\d+').fullmatch, ['license no.'.__eq__, 'facility name'.__eq__, 'opt out email'.__eq__, 'opt out website'.__eq__, 'opt out other methods'.__eq__], page_or_site)
read_texas = reader('tx-', 'texas registry', str.isdigit, ['registration number'.__eq__, 'full legal name'.__eq__, 'data broker email address'.__eq__, 'website'.__eq__, 'consumer rights link'.__eq__], page_or_site)


def _heading(*words, but=()):
    return lambda h: any(word in h for word in words) and not any(word in h for word in but)


# Vermont's Secretary of State publishes its data broker registrations as a bulk CSV download. brokerbane has not
# seen a real file, so the headings below are the plausible ones and matched loosely; the number, the name and the email
# must be found or the file is refused, the website and the opt-out page may be missing.
read_vermont = reader('vt-', 'vermont registry', re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*').fullmatch,
                      [lambda h: (_heading('registration', but=('date', 'year', 'status', 'expir', 'renew'))(h) or h in ('id', 'broker id', 'number', 'registration no.')),
                       lambda h: _heading('legal business name', 'legal name', 'business name', 'data broker name', 'name of data broker', 'company name', 'entity name', but=('dba', 'doing business', 'trade', 'former', 'contact'))(h) or h == 'name',
                       _heading('email', 'e-mail'),
                       _heading('website', 'web address', 'url', but=('opt', 'consumer', 'right', 'privacy', 'exercise')),
                       lambda h: any(word in h for word in ('opt', 'consumer', 'right', 'privacy')) and any(word in h for word in ('url', 'link', 'website', 'page', 'web')) and 'email' not in h],
                      page_or_site, optional=(3, 4))


# Every place the list comes from. Each is an official public registry: a company is on this list because a
# government record says it is a data broker, never because a program guessed. Earlier sources win when the same
# company is registered in more than one place. To add a registry, add a reader above and one line here.
#
# "url" is set only where the registry's website allows programs to fetch the file. Oregon's website asks
# programs not to fetch from it, and Texas offers its list only as a download from a web page, so a person
# downloads those two from the official page and runs:  update-list --from or=file.csv --from tx=file.csv
# Vermont's bulk download is handled the same way (vt=file.csv).
SOURCES = [
    {'key': 'ca', 'name': 'California Privacy Protection Agency data broker registry', 'page': 'https://cppa.ca.gov/data_broker_registry/', 'url': REGISTRY_URL, 'read': read_registry, 'least': 100},
    {'key': 'or', 'name': 'Oregon Division of Financial Regulation data broker registry', 'page': 'https://dfr.oregon.gov/business/licensing/data-broker-registry', 'url': '', 'read': read_oregon, 'least': 50},
    {'key': 'tx', 'name': 'Texas Secretary of State data broker registry', 'page': 'https://texas-sos.appianportalsgov.com/data-broker-registry', 'url': '', 'read': read_texas, 'least': 50},
    {'key': 'vt', 'name': 'Vermont Secretary of State data broker registry', 'page': 'https://bizfilings.vermont.gov/online/DatabrokerInquire/', 'url': '', 'read': read_vermont, 'least': 20},
]
REGISTRY_CREDIT = ('Official registries: ' + '; '.join(source['name'] for source in SOURCES) + '.\n'
                   'Additional sources: reviewed international broker reports and platforms checked against their own pages.')
BUNDLED_LIST = storage.DATA / 'brokers.json'
MORE_LIST, APPS_LIST = storage.DATA / 'more_brokers.json', storage.DATA / 'platforms.json'


def name_key(name):
    """A company name boiled down, so "Acme Data, Inc." and "ACME DATA LLC" are seen as the same company."""
    text = re.sub(r'\bd/?b/?a\b.*$', '', str(name).lower())
    text = re.sub(r'[^a-z0-9 ]', ' ', text)
    text = re.sub(r'\b(?:inc|incorporated|llc|corp|corporation|co|company|ltd|limited|lp|llp|plc|gmbh|bv|the)\b', ' ', text)
    return ' '.join(text.split())


def fetch(url, known=None):
    """Download a registry politely: say who is asking, and tell the server what we already have so an
    unchanged file costs it nothing. Returns (None, known) when the file has not changed."""
    headers = {'Accept': 'text/csv,*/*', 'User-Agent': 'brokerbane/' + VERSION + ' (public registry list updater)'}
    for field, header in (('etag', 'If-None-Match'), ('last_modified', 'If-Modified-Since')):
        if known and known.get(field):
            headers[header] = known[field]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:  # nosec B310
            text = response.read(16 * 1024 * 1024).decode('utf-8', 'replace')
            return text, {'etag': response.headers.get('ETag') or '', 'last_modified': response.headers.get('Last-Modified') or ''}
    except urllib.error.HTTPError as problem:
        if problem.code == 304:
            return None, known
        raise


def read_more():
    """Companies on no registry. A reported broker needs a name, a way to reach it, and evidence. A platform (its key
    starts with "app-") is a company you may hold an account with; what is listed was read on its own pages, linked as evidence. One that holds people of one place says so in "only"; nobody living elsewhere writes to it."""
    brokers = {}
    for file, group, prefix, source in ((MORE_LIST, 'brokers', 'more-', 'reported, with evidence'), (APPS_LIST, 'platforms', 'app-', 'platform, read on its own pages')):
        for entry in json.loads(file.read_text(encoding='utf-8')).get(group, []) if file.exists() else []:
            name, email = ' '.join(str(entry.get('name', '')).split()), addresses.clean_email(entry.get('email'))
            if name_key(name) and (email or addresses.web_address(entry.get('rights_url')) or addresses.web_address(entry.get('website'))) and addresses.web_address(entry.get('evidence')):
                brokers[prefix + name_key(name).replace(' ', '-')] = {'name': name[:200], 'email': email, 'website': str(entry.get('website') or '')[:300], 'rights_url': str(entry.get('rights_url') or '')[:300], 'source': source,
                                                                    **{k: addresses.web_address(entry.get(k)) for k in ('delete_url', 'export_url') if addresses.web_address(entry.get(k))}, **({'only': sorted(set(entry['only']) & set(laws.PLACES))} if entry.get('only') else {})}
    return brokers


def gather(old=None, fetcher=None, conditional=True, files=None):
    """Build the list from every source. A source that fails, or comes back nearly empty, keeps what it had
    last time, so one broken registry never empties the list. `files` gives a downloaded file for a source
    that is refreshed by hand. Returns the list and what went wrong."""
    old, fetcher, files = old or {}, fetcher or fetch, files or {}
    old_brokers, old_sources = old.get('brokers') or {}, old.get('sources') or {}
    brokers, sources, problems = {}, {}, []
    for source in SOURCES:
        key = source['key']
        kept = {k: dict(v) for k, v in old_brokers.items() if k.startswith(key + '-')}
        known = old_sources.get(key) or {}
        seen, captured = known, known.get('captured', '')
        try:
            if key in files:
                found, captured = source['read'](Path(files[key]).read_text(encoding='utf-8-sig', errors='replace')), clock.day(clock.now())
            elif source['url']:
                text, seen = fetcher(source['url'], known if conditional and kept else None)
                found = kept if text is None else source['read'](text)
            else:
                found = kept  # refreshed by hand; nothing is fetched
            if found is not kept and len(found) < source['least']:
                raise errors.Oops('it returned only ' + str(len(found)) + ' brokers')
        except Exception as problem:
            problems.append(source['name'] + ': ' + (str(problem) or type(problem).__name__)[:160])
            found, seen, captured = kept, known, known.get('captured', '')
        brokers.update(found)
        sources[key] = {'name': source['name'], 'page': source['page'], 'url': source['url'], 'brokers': len(found),
                        'etag': (seen or {}).get('etag', ''), 'last_modified': (seen or {}).get('last_modified', ''), 'captured': captured}
    brokers.update(read_more())
    # The same company registered in two places is written to once. The first source to list it keeps it.
    order, first, aliases = [source['key'] for source in SOURCES] + ['more'], {}, corrections().get('same', {})
    for key in sorted(brokers, key=lambda k: (order.index(k.split('-')[0]) if k.split('-')[0] in order else len(order), k)):
        broker = brokers[key]
        broker.pop('same_as', None)
        name = name_key(broker['name']) or key
        same = first.setdefault(name, key)
        # A registry's typo can hide the same company from the name match; "same" in more_brokers.json says so by hand.
        alias = str((aliases.get(key) or {}).get('as', ''))
        if alias in brokers and alias != key and not brokers[alias].get('same_as'):
            same = alias
            first[name] = alias if first[name] == key else first[name]  # later entries with this name point at the company, not at this copy
        if same != key:
            broker['same_as'] = same
    return {'brokers': brokers, 'sources': sources}, problems


def corrections():
    """What people found when a registry was wrong, kept in more_brokers.json: "dead", "found" and "same"."""
    return json.loads(MORE_LIST.read_text(encoding='utf-8')) if MORE_LIST.exists() else {}


def designated(listed):
    """The one address a company is written to, out of every working address the registries list for it.
    `listed` holds (registry, address) pairs, the company's own entry first: 'ca' is California's "primary contact
    email address", 'or' is Oregon's "opt out email", 'tx' is Texas's "data broker email address". Dead addresses
    are already left out, and the list is empty when none is left.
    Oregon's is the only one a registry asks for as the place to send an opt-out, so it wins, unless the company
    wrote another department's mailbox there (accounts, billing, sales, tax). Otherwise the first one listed."""
    for registry, address in listed:
        if registry == 'or' and not re.search(r'account|billing|sales|tax', address.split('@')[0].lower()):
            return address
    return listed[0][1] if listed else ''


def usable(brokers):
    """One entry per company. An address in "dead" (more_brokers.json) cannot receive mail, or answers that it is not read
    for privacy requests: the company keeps the address another registry lists for it, or none, and then its form is the way in.
    A company left with no address takes the one in "found", read on its own pages; a registry address that works always wins.
    A "found" with a page and no address is a company that takes requests only there: its form is the way in.
    A registrant in "left_out" is not written to: it has closed, or its own pages show a business that does not trade people's data."""
    fixes = corrections()
    # An entry that lists no address keeps none: its registry names a page, and that page is the way in.
    dead, found = {a.lower() for a in fixes.get('dead', {})}, fixes.get('found', {})
    listed = lambda key: [(k.split('-')[0], b['email']) for k, b in [(key, brokers[key])] + [(k, b) for k, b in brokers.items() if b.get('same_as') == key] if b.get('email') and b['email'].lower() not in dead]
    out = {key: {k: designated(listed(key)) if k == 'email' and v else v for k, v in broker.items() if k != 'same_as'} for key, broker in brokers.items() if not broker.get('same_as') and key not in fixes.get('left_out', {})}
    for key, fix in found.items():
        email, page = addresses.clean_email(fix.get('email')), addresses.web_address(fix.get('rights_url'))
        if key in out and not out[key].get('email') and (email or page) and email not in dead:
            out[key].update(**({'email': email} if email else {}), **({'rights_url': page} if page else {}))
    # Where each company holds people: a reviewed correction in "regions" decides alone; otherwise every copy of the company counts.
    reviewed, rank = fixes.get('regions', {}), ['reviewed', 'evidence', 'domain', 'registry', 'listed', 'unknown']
    for key, broker in out.items():
        found = [regions.derive(k, b, reviewed) for k, b in [(key, brokers[key])] + [(k, b) for k, b in brokers.items() if b.get('same_as') == key]]
        if found[0][1] == 'reviewed':
            found = found[:1]
        broker.update(regions=regions.union(*[places for places, _ in found]), regions_from=min((why for _, why in found), key=rank.index))
    return out


def write_list(file, files=None):
    """Used by the scheduled GitHub Action: rebuild brokers.json from every source and say what changed."""
    target = Path(file)
    old = json.loads(target.read_text(encoding='utf-8')) if target.exists() else {}
    new, problems = gather(old, files=files)
    if not new['brokers']:
        raise errors.Oops('No source could be reached and there is no earlier list. Nothing was written.')
    before, after = usable(old.get('brokers') or {}), usable(new['brokers'])
    added, gone = (sorted(b[key]['name'] + ' (a platform, not a broker)' * key.startswith('app-') for key in b if key not in a) for a, b in ((before, after), (after, before)))
    with open(target, 'w', encoding='utf-8', newline='\n') as out:  # the same bytes on every system, so the file only changes when a registry does
        out.write(json.dumps({'credit': REGISTRY_CREDIT, **new}, indent=1, ensure_ascii=False, sort_keys=True) + '\n')
    line = 'Broker list: ' + str(len(after)) + ' brokers'
    if added or gone:
        line += ', ' + str(len(added)) + ' new, ' + str(len(gone)) + ' gone'
    return {'brokers': len(after), 'with_email': sum(1 for b in after.values() if b['email']), 'listed_twice': len(new['brokers']) - len(after),
            'new': added, 'gone': gone, 'problems': problems, 'line': line}
