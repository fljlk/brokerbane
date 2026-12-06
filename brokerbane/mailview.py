"""A broker's reply, made safe to show in the dashboard.

The mail's own HTML (or its text, with web addresses made into links) goes into a page the dashboard shows in a
sandboxed frame: no script runs, nothing is fetched from the internet (so no tracking pixel learns the mail was read),
and links open in a new tab, so a form or a confirmation link a broker sends can be followed in one click.
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import html
import re
from typing import Any

POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:"
URL = re.compile(r'https?://[^\s<>"\')\]]+', re.IGNORECASE)
HEAD = ('<!DOCTYPE html><html><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{POLICY}">'
        '<base target="_blank"><meta name="referrer" content="no-referrer">'
        '<style>body{font:14px/1.5 system-ui,sans-serif;margin:16px;color:#111;background:#fff;overflow-wrap:anywhere}'
        'pre{white-space:pre-wrap;font:inherit}img{max-width:100%;height:auto}</style></head><body>')


def summary(raw: bytes) -> dict[str, Any]:
    """Who sent it, when and about what: enough to list a request's replies."""
    message = email.message_from_bytes(raw, policy=email.policy.default)
    date = message['Date']
    try:
        stamp = int(email.utils.parsedate_to_datetime(str(date)).timestamp()) if date else None
    except (TypeError, ValueError):
        stamp = None
    return {'from': str(message['From'] or ''), 'subject': str(message['Subject'] or ''), 'date': stamp}


def _text_page(text: str) -> str:
    """The text, escaped, with each web address a link: found before escaping, so a link stops where the address does."""
    pieces, at = [], 0
    for found in URL.finditer(text):
        url = html.escape(found.group(0))
        pieces += [html.escape(text[at:found.start()]), f'<a href="{url}" rel="noopener noreferrer">{url}</a>']
        at = found.end()
    return '<pre>' + ''.join(pieces) + html.escape(text[at:]) + '</pre>'


def _strip(markup: str) -> str:
    """The body of the mail's HTML without what can never work in the frame anyway: scripts, frames, forms' targets."""
    markup = re.sub(r'(?is)<(script|iframe|object|embed|frameset)\b.*?(</\1\s*>|$)', '', markup)
    markup = re.sub(r'(?is)<meta\b[^>]*>|<base\b[^>]*>', '', markup)
    found = re.search(r'(?is)<body\b[^>]*>(.*)</body\s*>', markup)
    return found.group(1) if found else re.sub(r'(?is)</?(html|head)\b[^>]*>', '', markup)


def links(markup: str, text: str) -> list[str]:
    """The web links a person could follow: those of the mail's links (`<a href>`) and the addresses in its text."""
    seen: list[str] = []
    for url in re.findall(r'(?is)<a\b[^>]*?\bhref\s*=\s*["\'](https?://[^"\']+)', markup) + URL.findall(text):
        url = html.unescape(url).strip()
        if url not in seen:
            seen.append(url)
    return seen[:50]


def render(raw: bytes) -> dict[str, Any]:
    message = email.message_from_bytes(raw, policy=email.policy.default)
    rich = message.get_body(('html',))
    plain = message.get_body(('plain',))
    markup = str(rich.get_content()) if rich else ''
    text = str(plain.get_content()) if plain else (re.sub(r'<[^>]+>', ' ', html.unescape(markup)) if markup else '')
    shown = _strip(markup) if markup else ''
    page = HEAD + (shown or _text_page(text)) + '</body></html>'
    return {**summary(raw), 'to': str(message['To'] or ''), 'page': page, 'links': links(shown, text), 'text': text[:20000]}
