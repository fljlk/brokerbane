"""A page fetcher that cannot be turned against the network it runs on.

Custom removals read pages of a site the person names. That address could point anywhere, including the person's
own router or another service on the server, so every request is checked before it is made: http or https on the
standard port only, every address the name resolves to must be public, the connection goes to the address that was
checked (so a second DNS answer cannot swap it), redirects are followed by hand and each hop is checked again and
must stay on the same site, and responses are capped in size and time. GET only, no cookies, nothing about the person.
"""
from __future__ import annotations

import ipaddress
import socket
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from . import __version__
from .core.formcheck import registered_domain

USER_AGENT = 'brokerbane/' + __version__ + ' (finds a site\'s privacy contact for a removal request)'
PORTS = {'http': 80, 'https': 443}


class FetchRefused(Exception):
    """The address is not one brokerbane will ask for."""


@dataclass
class Page:
    url: str
    status: int
    text: str
    content_type: str


Resolver = Callable[[str], list[str]]


def system_resolver(host: str) -> list[str]:
    return sorted({info[4][0] for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)})


def public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split('%')[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast and not ip.is_reserved and not ip.is_loopback and not ip.is_link_local


def site_of(url: str) -> str:
    return registered_domain((urllib.parse.urlsplit(url).hostname or '').lower())


class SafeFetcher:
    def __init__(self, *, max_bytes: int = 1_000_000, timeout: float = 10.0, max_redirects: int = 5,
                 resolver: Resolver | None = None, transport: httpx.BaseTransport | None = None,
                 allowed_test_hosts: dict[str, str] | None = None):
        """`allowed_test_hosts` maps a test host name to the address to use for it, even a private one. Only tests
        pass it; no setting or environment variable reaches it."""
        self.max_bytes = max_bytes
        self.timeout = timeout
        self.max_redirects = max_redirects
        self.resolver = resolver or system_resolver
        self.transport = transport
        self.test_hosts = dict(allowed_test_hosts or {})

    def check(self, url: str) -> tuple[urllib.parse.SplitResult, str]:
        """The parsed address and the checked IP to connect to, or FetchRefused."""
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in PORTS:
            raise FetchRefused('Only http and https pages are read.')
        host = (parts.hostname or '').lower().rstrip('.')
        if not host:
            raise FetchRefused('That address has no site name.')
        if parts.username or parts.password:
            raise FetchRefused('Addresses with a user name or password are not read.')
        if parts.port not in (None, PORTS[parts.scheme]):
            raise FetchRefused('Only the standard web ports are read.')
        if host in self.test_hosts:
            return parts, self.test_hosts[host]
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if literal is not None:
            raise FetchRefused('Give the site\'s name, not a numeric address.')
        try:
            addresses = self.resolver(host)
        except OSError as problem:
            raise FetchRefused('The site name could not be found: ' + host) from problem
        if not addresses:
            raise FetchRefused('The site name could not be found: ' + host)
        if not all(public(address) for address in addresses):
            raise FetchRefused('That site points to a private or local network address, so it is not read.')
        return parts, addresses[0]

    def _get(self, client: httpx.Client, parts: urllib.parse.SplitResult, ip: str) -> httpx.Response:
        host = (parts.hostname or '').lower()
        netloc = ('[' + ip + ']' if ':' in ip else ip)
        target = urllib.parse.urlunsplit((parts.scheme, netloc, parts.path or '/', parts.query, ''))
        request = client.build_request('GET', target, headers={'Host': host, 'User-Agent': USER_AGENT,
                                                               'Accept': 'text/html,application/xhtml+xml,*/*;q=0.5'},
                                       extensions={'sni_hostname': host})
        return client.send(request, stream=True)

    def fetch(self, url: str, *, same_site_as: str | None = None) -> Page:
        site = same_site_as or site_of(url)
        current = url
        with httpx.Client(transport=self.transport, timeout=self.timeout, follow_redirects=False, trust_env=False) as client:
            for _hop in range(self.max_redirects + 1):
                parts, ip = self.check(current)
                if site_of(current) != site:
                    raise FetchRefused('The page sent me to another site (' + (parts.hostname or '') + '), so I stopped.')
                response = self._get(client, parts, ip)
                try:
                    if response.status_code in (301, 302, 303, 307, 308) and response.headers.get('location'):
                        current = urllib.parse.urljoin(current, response.headers['location'])
                        continue
                    body = b''
                    for chunk in response.iter_bytes():
                        body += chunk
                        if len(body) > self.max_bytes:
                            body = body[:self.max_bytes]
                            break
                    content_type = response.headers.get('content-type', '')
                    return Page(url=current, status=response.status_code, text=body.decode(response.encoding or 'utf-8', 'replace'),
                                content_type=content_type)
                finally:
                    response.close()
        raise FetchRefused('Too many redirects.')
