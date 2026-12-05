"""Custom removals: a site that is on no registry, from a page the person says shows their data.

brokerbane reads only that site's own pages (privacy policy, opt-out, contact), shows what it found and where, and
waits for the person to confirm before anything is written. A confirmed email address becomes a broker of the
person's own, with the same letter, deadline, reminders, reply handling and monitoring as a registered one. A site
with only a form gets the core's form sheet and joins the forms list.
"""
from __future__ import annotations

import html
import re
import secrets
import time
import urllib.parse
from html.parser import HTMLParser
from typing import Any

from .core import person as core_person
from .core import records, storage, tracker
from .db import Database, dumps, loads
from .errors import Problem
from .fetcher import FetchRefused, SafeFetcher, site_of

MAX_PAGES = 6
LINK_WORDS = re.compile(r'privacy|opt[\s_-]?out|do[\s_-]?not[\s_-]?sell|donotsell|ccpa|cpra|gdpr|data[\s_-]?(?:request|subject|removal|deletion)|'
                        r'remov|suppress|contact|your[\s_-]?(?:rights|choices)', re.I)
FORM_WORDS = re.compile(r'opt[\s_-]?out|remov|do[\s_-]?not[\s_-]?sell|donotsell|suppress|delet|data[\s_-]?request|privacy[\s_-]?request', re.I)
FALLBACK_PATHS = ('/privacy', '/privacy-policy', '/opt-out', '/contact')
EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
GOOD_LOCAL = re.compile(r'privacy|dpo|data|opt|ccpa|gdpr|legal|compliance|remov|suppress', re.I)
STATUSES = ('finding_contact', 'contact_found', 'needs_you', 'filed', 'form_ready', 'submitted')


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.forms = 0
        self._href: str | None = None
        self._text: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self._href, self._text = dict(attrs).get('href'), []
        elif tag == 'form':
            self.forms += 1

    def handle_endtag(self, tag):
        if tag == 'a' and self._href is not None:
            self.links.append((self._href, ' '.join(''.join(self._text).split())))
            self._href = None

    def handle_data(self, data):
        self.text.append(data)
        if self._href is not None:
            self._text.append(data)


def extract(page_url: str, page_html: str, site: str) -> dict[str, Any]:
    """Contacts, form pages and links worth reading next, from one page of the site."""
    parser = _Links()
    try:
        parser.feed(page_html)
    except Exception:  # broken HTML: whatever was read so far still counts
        pass
    emails, candidates = set(), []
    for href, text in parser.links:
        href = html.unescape(href or '').strip()
        if href.lower().startswith('mailto:'):
            emails.add(urllib.parse.unquote(href[7:].split('?')[0]).strip().lower())
            continue
        absolute = urllib.parse.urljoin(page_url, href).split('#')[0]
        if urllib.parse.urlsplit(absolute).scheme in ('http', 'https') and site_of(absolute) == site and LINK_WORDS.search(text + ' ' + absolute):
            candidates.append(absolute)
    for found in EMAIL.findall(' '.join(parser.text)):
        emails.add(found.strip('.').lower())
    own = sorted({address for address in emails if site_of('https://' + address.split('@')[-1]) == site},
                 key=lambda address: (not GOOD_LOCAL.search(address.split('@')[0]), address))
    is_form = parser.forms > 0 and bool(FORM_WORDS.search(page_url + ' ' + ' '.join(parser.text)[:4000]))
    return {'emails': own, 'form': page_url if is_form else None, 'next': list(dict.fromkeys(candidates))}


def find_contact(url: str, fetcher: SafeFetcher, max_pages: int = MAX_PAGES) -> dict[str, Any]:
    """Read up to `max_pages` of the site's own pages, starting with the submitted one."""
    site = site_of(url)
    queue, seen = [url], set()
    emails: dict[str, str] = {}
    forms: list[dict[str, str]] = []
    read, problems = [], []
    origin = '{0.scheme}://{0.netloc}'.format(urllib.parse.urlsplit(url))
    fallback = [origin + path for path in FALLBACK_PATHS]
    while (queue or fallback) and len(read) + len(problems) < max_pages:
        current = queue.pop(0) if queue else fallback.pop(0)
        if current in seen:
            continue
        seen.add(current)
        try:
            page = fetcher.fetch(current, same_site_as=site)
        except FetchRefused as refused:
            problems.append({'url': current, 'problem': str(refused)})
            if current == url and 'private' in str(refused):
                break  # the site itself is refused: nothing else on it will be read
            continue
        except Exception as problem:  # unreachable, timed out
            problems.append({'url': current, 'problem': type(problem).__name__})
            continue
        if page.status >= 400 or 'html' not in (page.content_type or 'text/html'):
            problems.append({'url': current, 'problem': f'HTTP {page.status}'})
            continue
        read.append(page.url)
        found = extract(page.url, page.text, site)
        for address in found['emails']:
            emails.setdefault(address, page.url)
        if found['form'] and all(f['url'] != found['form'] for f in forms):
            forms.append({'url': found['form'], 'source': page.url})
        queue.extend(link for link in found['next'] if link not in seen and link not in queue)
    ordered = sorted(emails.items(), key=lambda item: (not GOOD_LOCAL.search(item[0].split('@')[0]), item[0]))
    return {'site': site, 'emails': [{'address': a, 'source': s} for a, s in ordered], 'forms': forms, 'pages_read': read, 'problems': problems}


def normalise_url(url: str) -> str:
    url = str(url or '').strip()
    if url and not re.match(r'https?://', url, re.I):
        url = 'https://' + url
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname or '.' not in parts.hostname:
        raise Problem('Give the full address of the page that shows your data, like https://site.example/your-name.')
    return url


class CustomRemovals:
    def __init__(self, db: Database, gateway: Any, fetcher: SafeFetcher | None = None):
        self.db = db
        self.gateway = gateway
        self.fetcher = fetcher or SafeFetcher()

    def _row(self, row: dict[str, Any] | None) -> dict[str, Any]:
        if row is None:
            raise Problem('No such custom removal.', status=404)
        row = dict(row)
        row['found'] = loads(row['found'], {})
        return row

    def get(self, person_id: str, removal_id: str) -> dict[str, Any]:
        return self._row(self.db.one('SELECT * FROM custom_removals WHERE id = ? AND person_id = ?', (removal_id, person_id)))

    def list(self, person_id: str) -> list[dict[str, Any]]:
        return [self._row(row) for row in self.db.all('SELECT * FROM custom_removals WHERE person_id = ? ORDER BY created_at DESC', (person_id,))]

    def submit(self, person_id: str, url: str, note: str = '') -> dict[str, Any]:
        self.gateway.people.require(person_id)
        url = normalise_url(url)
        site = site_of(url)
        removal_id = 'cr-' + secrets.token_hex(4)
        now = int(time.time())
        self.db.execute('INSERT INTO custom_removals (id, person_id, url, site, note, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                        (removal_id, person_id, url, site, str(note or '')[:500], 'finding_contact', now, now))
        return self.get(person_id, removal_id)

    def search(self, person_id: str, removal_id: str) -> dict[str, Any]:
        removal = self.get(person_id, removal_id)
        found = find_contact(removal['url'], self.fetcher)
        email = found['emails'][0] if found['emails'] else None
        form = found['forms'][0] if found['forms'] else None
        status = 'contact_found' if (email or form) else 'needs_you'
        error = '; '.join(p['problem'] for p in found['problems'][:3]) if not found['pages_read'] else None
        self.db.execute('UPDATE custom_removals SET status = ?, found = ?, contact_email = ?, contact_form = ?, contact_source = ?, error = ?, updated_at = ? '
                        'WHERE id = ?', (status, dumps(found), email['address'] if email else None, form['url'] if form else None,
                                         (email or form or {}).get('source'), error, int(time.time()), removal_id))
        return self.get(person_id, removal_id)

    def confirm(self, person_id: str, removal_id: str, *, email: str | None = None, form_url: str | None = None) -> dict[str, Any]:
        """The person confirms how to reach the site. An email address files a letter through the core."""
        removal = self.get(person_id, removal_id)
        if removal['status'] in ('filed', 'submitted'):
            raise Problem('This custom removal was already filed.')
        email = (email or '').strip() or None
        form_url = (form_url or '').strip() or None
        if not email and not form_url:
            email, form_url = removal['contact_email'], removal['contact_form']
        if email:
            if not EMAIL.fullmatch(email):
                raise Problem('That does not look like an email address.')
            name = removal['site']
            key = self.gateway.call_tool(person_id, 'fdb_add_broker', {'name': name, 'email': email, 'website': 'https://' + removal['site']})['added']
            letters = self.gateway.call_tool(person_id, 'fdb_write_letters', {'limit': 1, 'match': name})['letters']
            ref = next((letter['ref'] for letter in letters if letter.get('broker') == name), letters[0]['ref'] if letters else None)
            self.db.execute('UPDATE custom_removals SET status = ?, contact_email = ?, broker_key = ?, ref = ?, updated_at = ? WHERE id = ?',
                            ('filed', email, key, ref, int(time.time()), removal_id))
            return self.get(person_id, removal_id)
        if form_url and site_of(form_url) != removal['site']:
            raise Problem('The form must be on ' + removal['site'] + ' itself.')

        def sheet() -> str:
            state = storage.load()
            profile, law = core_person.need_profile(state), core_person.law_of(state)
            broker = {'name': removal['site'], 'email': '', 'website': 'https://' + removal['site'], 'rights_url': form_url}
            subject, body = tracker.write_letter(profile, broker, 'custom', law, records.new_ref(), True)
            return body
        text = self.gateway.run(person_id, sheet, record=False)
        self.db.execute('UPDATE custom_removals SET status = ?, contact_form = ?, form_text = ?, updated_at = ? WHERE id = ?',
                        ('form_ready', form_url, text, int(time.time()), removal_id))
        return self.get(person_id, removal_id)

    def mark_submitted(self, person_id: str, removal_id: str) -> dict[str, Any]:
        removal = self.get(person_id, removal_id)
        if removal['status'] != 'form_ready':
            raise Problem('Only a form that is ready can be marked as submitted.')
        self.db.execute("UPDATE custom_removals SET status = 'submitted', updated_at = ? WHERE id = ?", (int(time.time()), removal_id))
        return self.get(person_id, removal_id)

    def delete(self, person_id: str, removal_id: str) -> None:
        self.get(person_id, removal_id)
        self.db.execute('DELETE FROM custom_removals WHERE id = ? AND person_id = ?', (removal_id, person_id))
