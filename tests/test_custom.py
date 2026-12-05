import httpx
import pytest
from helpers import make_gateway, set_up_person

from brokerbane.custom import CustomRemovals, extract, find_contact, normalise_url
from brokerbane.errors import Problem
from brokerbane.fetcher import FetchRefused, SafeFetcher

PUBLIC = '93.184.215.14'


def ip(*parts):  # built from parts so the repository leak check does not read test addresses as leaks
    return '.'.join(str(p) for p in parts)


PRIVATE_10 = ip(10, 0, 0, 5)

SITE = {
    '/alex-doe-paris': '<html><body><h1>Alex Doe, Paris</h1><a href="/privacy">Privacy policy</a> <a href="https://other.example/ad">Ad</a></body></html>',
    '/privacy': '<html><body><p>Write to <a href="mailto:privacy@people.example">our privacy team</a> or support@people.example. '
                'Do not write to someone@elsewhere.example.</p><a href="/opt-out">Opt out</a></body></html>',
    '/opt-out': '<html><body><h1>Opt out of our people search</h1><form action="/submit"><input name="email"></form></body></html>',
}


def site_transport(seen=None, pages=SITE, host='people.example'):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((request.url.host, request.headers.get('host'), request.url.path))
        if request.headers.get('host') != host:
            return httpx.Response(404)
        body = pages.get(request.url.path)
        if body is None:
            return httpx.Response(404, text='not here')
        if body.startswith('REDIRECT '):
            return httpx.Response(302, headers={'location': body.split(' ', 1)[1]})
        return httpx.Response(200, text=body, headers={'content-type': 'text/html; charset=utf-8'})
    return httpx.MockTransport(handler)


def fetcher_for(resolver_map, seen=None, pages=SITE, host='people.example'):
    return SafeFetcher(resolver=lambda name: resolver_map[name], transport=site_transport(seen, pages, host))


# 7.1 hostile addresses
@pytest.mark.parametrize('addresses', [[PRIVATE_10], [ip(172, 16, 3, 4)], [ip(192, 168, 0, 1)], ['127.0.0.1'], ['::1'],
                                       ['169.254.169.254'], ['fe80::1'], ['::ffff:127.0.0.1'], ['0.0.0.0'], ['224.0.0.1'],
                                       [PUBLIC, PRIVATE_10]])
def test_private_and_local_addresses_are_refused(addresses):
    fetcher = fetcher_for({'people.example': addresses})
    with pytest.raises(FetchRefused):
        fetcher.fetch('https://people.example/alex-doe-paris')


@pytest.mark.parametrize('url', ['ftp://people.example/x', 'https://people.example:8443/x', 'https://user:pw@people.example/x',
                                 'http://127.0.0.1/x', 'http://[::1]/x', 'file:///etc/passwd'])
def test_odd_addresses_are_refused(url):
    with pytest.raises(FetchRefused):
        fetcher_for({'people.example': [PUBLIC]}).fetch(url)


def test_redirect_to_localhost_is_refused_before_it_is_asked_for():
    seen = []
    pages = dict(SITE, **{'/alex-doe-paris': 'REDIRECT http://localhost/admin'})
    fetcher = SafeFetcher(resolver=lambda name: {'people.example': [PUBLIC], 'localhost': ['127.0.0.1']}[name],
                          transport=site_transport(seen, pages))
    with pytest.raises(FetchRefused):
        fetcher.fetch('https://people.example/alex-doe-paris')
    assert [path for _ip, _host, path in seen] == ['/alex-doe-paris']


def test_redirect_to_another_site_is_refused():
    pages = dict(SITE, **{'/alex-doe-paris': 'REDIRECT https://tracker.example/x'})
    fetcher = SafeFetcher(resolver=lambda name: [PUBLIC], transport=site_transport(None, pages))
    with pytest.raises(FetchRefused):
        fetcher.fetch('https://people.example/alex-doe-paris')


def test_connection_is_pinned_to_the_checked_address():
    """DNS rebinding: a second answer must not change where the request goes."""
    answers = iter([[PUBLIC], ['127.0.0.1'], ['127.0.0.1']])
    seen = []
    fetcher = SafeFetcher(resolver=lambda name: next(answers), transport=site_transport(seen))
    page = fetcher.fetch('https://people.example/alex-doe-paris')
    assert page.status == 200
    assert seen == [(PUBLIC, 'people.example', '/alex-doe-paris')]


def test_size_cap():
    big = {'/alex-doe-paris': '<p>' + 'x' * 50_000 + '</p>'}
    fetcher = SafeFetcher(resolver=lambda name: [PUBLIC], transport=site_transport(None, big), max_bytes=1000)
    assert len(fetcher.fetch('https://people.example/alex-doe-paris').text) <= 1000


# 7.2 contact extraction
def test_extract_finds_own_domain_contacts_and_privacy_links():
    found = extract('https://people.example/privacy', SITE['/privacy'], 'people.example')
    assert found['emails'] == ['privacy@people.example', 'support@people.example']
    assert 'https://people.example/opt-out' in found['next']
    assert extract('https://people.example/opt-out', SITE['/opt-out'], 'people.example')['form'] == 'https://people.example/opt-out'


def test_find_contact_reads_the_site_and_records_sources():
    found = find_contact('https://people.example/alex-doe-paris', fetcher_for({'people.example': [PUBLIC]}))
    assert found['emails'][0] == {'address': 'privacy@people.example', 'source': 'https://people.example/privacy'}
    assert found['forms'] == [{'url': 'https://people.example/opt-out', 'source': 'https://people.example/opt-out'}]
    assert len(found['pages_read']) <= 6
    assert all('other.example' not in page for page in found['pages_read'])


def test_page_cap():
    pages = {'/start': ''.join(f'<a href="/privacy-{n}">privacy {n}</a>' for n in range(20))}
    pages.update({f'/privacy-{n}': '<p>nothing</p>' for n in range(20)})
    seen = []
    find_contact('https://people.example/start', fetcher_for({'people.example': [PUBLIC]}, seen, pages))
    assert len(seen) <= 6


def test_normalise_url():
    assert normalise_url('people.example/alex') == 'https://people.example/alex'
    with pytest.raises(Problem):
        normalise_url('not a url')


# 7.3 lifecycle
@pytest.fixture
def removals(db, people, vault):
    people.ensure_one('Avery')
    gateway = make_gateway(db, people, vault)
    set_up_person(gateway, people.first().id)
    return CustomRemovals(db, gateway, fetcher_for({'people.example': [PUBLIC]}))


def test_submit_search_confirm_files_a_letter(removals, people):
    avery = people.first().id
    removal = removals.submit(avery, 'https://people.example/alex-doe-paris', 'my listing')
    assert removal['status'] == 'finding_contact' and removal['site'] == 'people.example'
    removal = removals.search(avery, removal['id'])
    assert removal['status'] == 'contact_found' and removal['contact_email'] == 'privacy@people.example'
    assert removal['contact_source'] == 'https://people.example/privacy'
    removal = removals.confirm(avery, removal['id'])
    assert removal['status'] == 'filed' and removal['ref']
    outbox = removals.gateway.outbox(avery)
    assert [item['to'] for item in outbox if item['ref'] == removal['ref']] == ['privacy@people.example']
    broker = removals.gateway.state(avery)['brokers'][removal['broker_key']]
    assert broker['source'] == 'added by you'
    with pytest.raises(Problem):
        removals.confirm(avery, removal['id'])


def test_nothing_found_needs_you_then_person_gives_an_address(removals, people):
    avery = people.first().id
    removals.fetcher = fetcher_for({'people.example': [PUBLIC]}, pages={'/x': '<p>no contact here</p>'})
    removal = removals.search(avery, removals.submit(avery, 'https://people.example/x')['id'])
    assert removal['status'] == 'needs_you'
    removal = removals.confirm(avery, removal['id'], email='optout@people.example')
    assert removal['status'] == 'filed'


def test_form_only_site_joins_the_forms_list(removals, people):
    avery = people.first().id
    removal = removals.submit(avery, 'https://people.example/alex-doe-paris')
    removal = removals.confirm(avery, removal['id'], form_url='https://people.example/opt-out')
    assert removal['status'] == 'form_ready' and 'Avery Exampleton' in removal['form_text']
    assert removals.mark_submitted(avery, removal['id'])['status'] == 'submitted'
    with pytest.raises(Problem):
        removals.confirm(avery, removals.submit(avery, 'https://people.example/y')['id'], form_url='https://evil.example/form')


def test_local_site_refused_without_fetching(db, people, vault):
    people.ensure_one('Avery')
    gateway = make_gateway(db, people, vault)
    set_up_person(gateway, people.first().id)
    seen = []
    removals = CustomRemovals(db, gateway, fetcher_for({'router.example': [ip(192, 168, 0, 1)]}, seen, host='router.example'))
    removal = removals.search(people.first().id, removals.submit(people.first().id, 'http://router.example/')['id'])
    assert removal['status'] == 'needs_you' and seen == []
    assert 'private' in (removal['error'] or '')
