"""The mailbox catalogue: which provider an address belongs to, how it signs in, which servers it uses, how many
letters a day it may carry, and how to find the servers of a provider the catalogue does not know.

The data is `data/mail_providers.json`. Everything here is plain functions over it, so the removal core, the
sending limits and the inbox reader can all ask the same questions:

    for_email(address)            the provider of an address, or None
    servers(address, provider, method)   hosts, ports and security for the sending and reading servers
    caps(provider, method)        default letters a day and a week
    daily_ceiling(provider, method)  the most a person may raise the daily cap to
    throttled(provider, text)     whether a server's answer is one of the provider's "slow down" signals
    describe(address, saved)      everything Settings shows about one person's mailbox
    autoconfig(domain, fetch)     servers of an unknown provider, only when the person asks

`Credentials` turns a person's chosen method into what the core needs to sign in (a password, a Bridge password, a token or a
Microsoft access token) and keeps the pinned Bridge certificate.
"""
from __future__ import annotations

import functools
import ipaddress
import json
import re
import socket
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

CATALOGUE = Path(__file__).resolve().parent / 'data' / 'mail_providers.json'
METHODS = ('app_password', 'oauth_microsoft', 'bridge', 'token', 'manual')
SECRET_KEYS = {'bridge': 'mail_bridge:', 'token': 'mail_token:', 'oauth_microsoft': 'mail_oauth_refresh:'}
MAX_XML = 64 * 1024
HOST = re.compile(r'^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$')


@functools.cache
def _data() -> dict[str, Any]:
    return json.loads(CATALOGUE.read_text(encoding='utf-8'))


@functools.cache
def _by_domain() -> dict[str, dict[str, Any]]:
    return {domain: provider for provider in _data()['providers'] for domain in provider['domains']}


def providers() -> list[dict[str, Any]]:
    return list(_data()['providers'])


def get(provider_id: str | None) -> dict[str, Any] | None:
    return next((p for p in _data()['providers'] if p['id'] == provider_id), None)


def domain_of(address: str | None) -> str:
    text = str(address or '').strip().lower()
    return text.rsplit('@', 1)[1] if '@' in text else text


def for_domain(domain: str | None) -> dict[str, Any] | None:
    return _by_domain().get(str(domain or '').strip().lower().rstrip('.'))


def for_email(address: str | None) -> dict[str, Any] | None:
    return for_domain(domain_of(address))


def all_domains() -> frozenset[str]:
    return frozenset(_by_domain())


def microsoft_smtp_hosts() -> frozenset[str]:
    """Sending servers that take only Microsoft's own sign-in."""
    return frozenset(p['smtp']['host'] for p in _data()['providers'] if p.get('auth') == 'oauth_microsoft' and p.get('smtp'))


def method_for(provider: dict[str, Any] | None, method: str | None = None) -> str:
    """The method to use: the one asked for if the provider offers it, else the provider's own, else a password."""
    if provider is None:
        return method if method in ('app_password', 'manual') else 'app_password'
    return method if method in provider['methods'] else provider['auth']


def _endpoint(entry: dict[str, Any] | None) -> tuple[str | None, int | None, str | None]:
    return (entry['host'], entry['port'], entry['security']) if entry else (None, None, None)


def servers(address: str | None, provider_id: str | None = None, method: str | None = None) -> dict[str, Any]:
    """Hosts, ports and transport security for an address; empty when the provider is unknown. A provider named by the
    person wins over the one the domain suggests (a Proton token on a custom domain)."""
    provider = get(provider_id) or for_email(address)
    if provider is None:
        return {}
    chosen = method_for(provider, method)
    info = provider['methods'][chosen]
    if chosen == 'manual':
        smtp = imap = None
    else:
        smtp, imap = info['smtp'] if 'smtp' in info else provider['smtp'], info['imap'] if 'imap' in info else provider['imap']
    smtp_host, smtp_port, smtp_security = _endpoint(smtp)
    imap_host, imap_port, imap_security = _endpoint(imap)
    return {'provider': provider['id'], 'method': chosen, 'smtp_host': smtp_host, 'smtp_port': smtp_port, 'smtp_security': smtp_security,
            'imap_host': imap_host, 'imap_port': imap_port, 'imap_security': imap_security}


def caps(provider_id: str | None, method: str | None = None) -> dict[str, int]:
    """Default letters a day and a week for a mailbox; the catalogue's "other" figures for an unknown provider."""
    provider = get(provider_id)
    if provider is None:
        return dict(_data()['other']['caps'])
    return dict(provider['methods'][method_for(provider, method)].get('caps') or provider['caps'])


def daily_ceiling(provider_id: str | None, method: str | None = None) -> int:
    """The most a person may raise the daily cap to: 10 percent of the published daily limit, or twice the default."""
    provider = get(provider_id)
    published = provider and provider.get('published_daily_limit')
    default = caps(provider_id, method)['day']
    return max(default, int(published * 0.1)) if published else default * 2


def throttle_signals(provider_id: str | None) -> list[str]:
    provider = get(provider_id)
    return [*_data()['throttle_signals'], *((provider or {}).get('throttle_signals') or [])]


def throttled(provider_id: str | None, text: str) -> bool:
    """Whether a server's answer ("421 4.7.0 try again later") is one that must stop automatic sending."""
    return any(re.search(pattern, str(text), re.IGNORECASE | re.DOTALL) for pattern in throttle_signals(provider_id))


def public(provider: dict[str, Any]) -> dict[str, Any]:
    """What the dashboard needs about one provider (no throttle patterns, no domain lists)."""
    return {
        'id': provider['id'], 'name': provider['name'], 'auth': provider['auth'], 'plus_addressing': provider['plus_addressing'],
        'unblock': provider.get('unblock'),
        'methods': {key: {'label': info['label'], 'secret_label': info.get('secret_label'), 'steps': info['steps'], 'links': info['links'],
                          'note': info.get('note'), 'pinned': bool(info.get('pinned')),
                          'caps': caps(provider['id'], key), 'ceiling': daily_ceiling(provider['id'], key)}
                    for key, info in provider['methods'].items()},
    }


def catalogue() -> list[dict[str, Any]]:
    return [public(p) for p in _data()['providers']]


def describe(address: str | None, saved: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything Settings shows about a person's mailbox: the provider detected from the address, the one in use, the
    sign-in method and the servers (what the person typed overrides the catalogue)."""
    saved = saved or {}
    detected = for_email(address)
    provider = get(saved.get('provider')) or detected
    method = method_for(provider, saved.get('method'))
    base = servers(address, provider['id'] if provider else None, method)
    shown = {key: saved.get(key) or base.get(key) for key in ('smtp_host', 'smtp_port', 'imap_host', 'imap_port', 'imap_security')}
    shown['smtp_security'] = 'ssl' if saved.get('smtp_ssl') or shown['smtp_port'] == 465 else base.get('smtp_security') or 'starttls'
    shown['imap_security'] = shown['imap_security'] or 'ssl'
    pid = provider['id'] if provider else None
    return {'detected': detected['id'] if detected else None, 'provider': public(provider) if provider else None, 'method': method,
            'servers': shown, 'caps': caps(pid, method), 'ceiling': daily_ceiling(pid, method), 'by_hand': method == 'manual',
            'domain': domain_of(address)}


def xoauth2(user: str, token: str) -> str:
    """The initial response for SASL XOAUTH2, as Microsoft's SMTP and IMAP expect it (before base64)."""
    return f'user={user}\x01auth=Bearer {token}\x01\x01'


# --- unknown providers: the Thunderbird database, then the domain's own autoconfig ------------------------------------

Fetch = Callable[[str], 'bytes | None']
_SOCKET = {'ssl': 'ssl', 'starttls': 'starttls'}


def valid_domain(domain: str) -> str:
    """The domain in ASCII (punycode for an international one), or '' when it is not a plain public host name."""
    try:
        text = str(domain or '').strip().lower().rstrip('.').encode('idna').decode('ascii')
    except UnicodeError:
        return ''
    return text if len(text) <= 253 and HOST.match(text) else ''


def _private_host(host: str) -> bool:
    try:
        found = {item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except OSError:
        return True
    for text in found:
        address = ipaddress.ip_address(text.split('%')[0])
        if address.is_private or address.is_loopback or address.is_link_local or address.is_multicast or address.is_reserved or address.is_unspecified:
            return True
    return not found


def http_fetch(url: str) -> bytes | None:
    """One small HTTPS GET: no redirects, nothing from a private address, at most 64 KB. None on any failure."""
    parts = urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname or _private_host(parts.hostname):
        return None
    try:
        with httpx.stream('GET', url, timeout=6.0, follow_redirects=False, headers={'User-Agent': 'brokerbane'}) as response:
            if response.status_code != 200:
                return None
            data = b''
            for chunk in response.iter_bytes():
                data += chunk
                if len(data) > MAX_XML:
                    return None
            return data
    except (httpx.HTTPError, OSError):
        return None


def parse_autoconfig(data: bytes, domain: str) -> dict[str, Any] | None:
    """Servers from a Thunderbird autoconfig file (clientConfig 1.1). The standard library's parser reads no outside
    file or address, but it does expand entities declared in a DOCTYPE, so any DOCTYPE or ENTITY is refused, as is a
    file over 64 KB, one that is not UTF-8, or one whose servers do not encrypt."""
    if len(data) > MAX_XML:
        return None
    try:
        text = data.decode('utf-8-sig')
    except UnicodeError:
        return None
    lowered = text.lower()
    if '<!doctype' in lowered or '<!entity' in lowered or '\x00' in text:
        return None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    provider = root.find('emailProvider') if root.tag == 'clientConfig' else None
    if provider is None:
        return None

    def pick(kind: str, tag: str) -> dict[str, Any] | None:
        for server in provider.findall(tag):
            if server.get('type') != kind:
                continue
            host = (server.findtext('hostname') or '').strip().lower().replace('%emaildomain%', domain)
            security = _SOCKET.get((server.findtext('socketType') or '').strip().lower())
            try:
                port = int((server.findtext('port') or '').strip())
            except ValueError:
                continue
            if not (HOST.match(host) and security and 0 < port < 65536):
                continue
            kinds = {(a.text or '').strip().lower() for a in server.findall('authentication')}
            return {'host': host, 'port': port, 'security': security, 'username': (server.findtext('username') or '').strip().lower(),
                    'oauth_only': bool(kinds) and all(k.startswith('oauth') for k in kinds)}
        return None

    smtp, imap = pick('smtp', 'outgoingServer'), pick('imap', 'incomingServer')
    if smtp is None and imap is None:
        return None
    found: dict[str, Any] = {'oauth_only': bool((smtp or imap)['oauth_only']), 'username': 'localpart' if '%emaillocalpart%' in (smtp or imap)['username'] else 'email'}
    if smtp:
        found.update(smtp_host=smtp['host'], smtp_port=smtp['port'], smtp_ssl=smtp['security'] == 'ssl')
    if imap:
        found.update(imap_host=imap['host'], imap_port=imap['port'], imap_security=imap['security'])
    return found


def autoconfig(domain: str, fetch: Fetch = http_fetch) -> dict[str, Any]:
    """Look the domain up, and only the domain: Thunderbird's database first, then the provider's own autoconfig address."""
    name = valid_domain(domain)
    if not name:
        return {'found': False, 'domain': str(domain or ''), 'reason': 'That does not look like a mail domain.'}
    for source, url in (('Thunderbird\'s provider database', f'https://autoconfig.thunderbird.net/v1.1/{name}'),
                        (f'{name} itself', f'https://autoconfig.{name}/mail/config-v1.1.xml')):
        data = fetch(url)
        found = parse_autoconfig(data, name) if data else None
        if found:
            return {'found': True, 'domain': name, 'source': source, 'settings': found}
    return {'found': False, 'domain': name, 'reason': 'Neither Thunderbird\'s database nor the domain publishes its servers. Type them from your provider\'s help pages.'}


# --- credentials -------------------------------------------------------------------------------------------------------

class Credentials:
    """What the core signs in with, by the method a person chose. Secrets live in the vault under one key per person:
    `mail_bridge:<id>`, `mail_token:<id>`, `mail_oauth_refresh:<id>`; an app password is the vault's `smtp_password`."""

    def __init__(self, db: Any, vault: Any, microsoft: Any):
        self.db, self.vault, self.microsoft = db, vault, microsoft

    # the pinned Proton Bridge certificate: {'fingerprint': 'ab12…'} (SHA-256 of the DER certificate, lower-case hex)
    def pin(self, person_id: str) -> str | None:
        return (self.db.get_setting('mailpin:' + person_id) or {}).get('fingerprint')

    def set_pin(self, person_id: str, fingerprint: str | None, host: str = '') -> None:
        self.db.set_setting('mailpin:' + person_id, {'fingerprint': fingerprint, 'host': host} if fingerprint else None)

    def _has(self, key: str) -> bool:
        """Whether a secret is stored, without opening it (works while the vault is locked)."""
        has = getattr(self.vault, 'has', None)
        return bool(has(key)) if has else bool(self.vault.get(key))

    def secret(self, person_id: str, method: str | None) -> str | None:
        if method == 'bridge' or method == 'token':
            return self.vault.get(SECRET_KEYS[method] + person_id) or None
        return self.vault.smtp_password(person_id)

    def set_secret(self, person_id: str, method: str, value: str | None) -> None:
        if method in ('bridge', 'token'):
            self.vault.set(SECRET_KEYS[method] + person_id, value or None)
        else:
            self.vault.set_smtp_password(person_id, value or None)

    def stored(self, person_id: str, method: str | None) -> bool:
        if method in ('bridge', 'token'):
            return self._has(SECRET_KEYS[method] + person_id)
        return self.vault.smtp_source(person_id) is not None

    def sources(self, person_id: str) -> dict[str, str | None]:
        return {'app_password': self.vault.smtp_source(person_id), 'bridge': 'stored' if self.stored(person_id, 'bridge') else None,
                'token': 'stored' if self.stored(person_id, 'token') else None}

    def for_core(self, person_id: str, method: str | None) -> dict[str, Any]:
        """Extra keyword arguments for the core's Mail, for the methods that are not a plain app password. Secrets are
        handed over as getters, so the vault is opened only when something signs in, and Microsoft's access token is
        fetched (and renewed) only then too: listing requests never wait on a network call."""
        if method == 'oauth_microsoft':
            return {'oauth_token': lambda: self.microsoft.access_token_or_none(person_id), 'graph': True}
        if method in ('bridge', 'token'):
            extra: dict[str, Any] = {'password': lambda: self.secret(person_id, method)}
            return {**extra, 'pinned': True, 'tls_pin': self.pin(person_id)} if method == 'bridge' else extra
        return {'password': None} if method == 'manual' else {}

    def can_send(self, person_id: str, method: str | None) -> bool:
        if method == 'oauth_microsoft':
            return self.microsoft.connected(person_id)
        if method == 'manual':
            return False
        if method == 'bridge':
            return self.stored(person_id, method) and bool(self.pin(person_id))
        return self.stored(person_id, method)
