"""Email and web addresses, read the way registries and brokers actually write them."""

import re


def clean_email(value):
    found = re.search(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', str(value or ''))
    return found.group(0).lower() if found else ''


def email_domain(address):
    found = clean_email(address)
    return found.rsplit('@', 1)[1] if '@' in found else ''


def plus_address(address, tag='brokerbane'):
    """The address with a sub-address tag before the @ (alex@example.com -> alex+brokerbane@example.com), or '' for a non-address."""
    found = clean_email(address)
    if not found:
        return ''
    local, domain = found.rsplit('@', 1)
    return local.split('+', 1)[0] + '+' + tag + '@' + domain


def web_address(value):
    """A plain web address, or nothing. Brokers often register theirs as "www.example.com" with no https:// in front."""
    url = str(value or '').strip().rstrip(';,.')
    if url and not re.match(r'https?://', url, re.IGNORECASE) and re.match(r'[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}(?:[/?#][^\s"<>]*)?$', url):
        url = 'https://' + url
    return url if re.match(r'https?://[^\s"<>]+$', url, re.IGNORECASE) else ''


def form_url(broker):
    """Where the broker takes privacy requests: its registered privacy page, or failing that its website."""
    return web_address(broker.get('rights_url')) or web_address(broker.get('website'))
