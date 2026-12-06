"""One broker list for the whole instance: the shared file, the merge into each person, imports and the Vermont reader."""
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient
from helpers import REGISTRY, make_gateway, set_up_person

from brokerbane.app import create_app
from brokerbane.core import errors, registry
from brokerbane.errors import Problem
from brokerbane.monitoring import NOT_STARTED, counts
from brokerbane.services import Services

H = {'X-Brokerbane': '1'}
HEADER = REGISTRY[:REGISTRY.index('\n1,Example Broker 1,') + 1]


def california(rows):
    """A made-up California registry file of the given broker numbers."""
    return HEADER + ''.join(f'{n},Example Broker {n},,https://broker{n}.example.com,Privacy@Broker{n}.example.com,US,https://broker{n}.example.com/privacy\n' for n in rows)


VERMONT = (
    'Registration Number,Legal Business Name,Doing Business As,Email Address,Website,Opt-Out / Consumer Rights Link,Registration Date\n'
    + ''.join(f'{1000 + n},Sample Vermont Data {n} LLC,Svd {n},Optout@Vermont{n}.example.com,https://vermont{n}.example.com,https://vermont{n}.example.com/optout,2026-01-01\n' for n in range(1, 26))
)


def writable(brokers, skipped=()):
    return sum(1 for key, broker in brokers.items() if key not in skipped and not key.startswith('app-') and not broker.get('same_as'))


def isolate(broker_list, tmp_path, monkeypatch):
    """The instance list over a small made-up registry: nothing reaches the network or the shipped lists."""
    def shipped(rows):
        file = tmp_path / 'shipped.json'
        file.write_text(json.dumps({'brokers': registry.read_registry(california(rows)), 'sources': {}}), encoding='utf-8')
        return file
    monkeypatch.setattr(registry, 'BUNDLED_LIST', shipped(range(1, 31)))
    monkeypatch.setattr(registry, 'MORE_LIST', tmp_path / 'more.json')
    monkeypatch.setattr(registry, 'APPS_LIST', tmp_path / 'platforms.json')

    def offline(url, known=None):
        raise urllib.error.URLError('offline')
    broker_list.fetcher = offline
    broker_list.ship = lambda rows: monkeypatch.setattr(registry, 'BUNDLED_LIST', shipped(rows))
    return broker_list


@pytest.fixture
def lists(tmp_path, monkeypatch, people):
    return isolate(people.broker_list, tmp_path, monkeypatch)


@pytest.fixture
def gateway(db, people, vault, lists):
    people.ensure_one('Avery')
    return make_gateway(db, people, vault)


@pytest.fixture
def avery(people):
    return people.first().id


def unlist(lists):
    """Back to an instance that was upgraded from v1: people have their own copies and there is no instance list yet."""
    lists.file.unlink(missing_ok=True)
    lists._cache = None
    lists.db.execute('DELETE FROM broker_sources')
    for stamp in lists.folder.parent.glob('people/*/engine/list.version'):
        stamp.unlink()


def not_started(gateway, person_id):
    return counts(gateway.state(person_id), True)[NOT_STARTED]


# a new person starts with the list
def test_a_new_person_starts_with_every_broker_not_started(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    gateway.call_tool(avery, 'fdb_add_broker', {'name': 'Hand Added Co', 'email': 'privacy@hand.example.com'})
    unlist(lists)
    sam = people.create('Sam').id  # no refresh has run: the list comes from Avery's copy
    listing = lists.read()
    assert listing and 'ca-1' in listing['brokers'] and not any(key.startswith('me-') for key in listing['brokers'])
    state = gateway.state(sam)
    assert not_started(gateway, sam) == writable(state['brokers']) == 30
    assert not any(b.get('source') == 'added by you' for b in state['brokers'].values())


def test_not_started_counts_only_brokers_that_can_be_written_to(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    gateway.call_tool(avery, 'fdb_add_broker', {'name': 'Hand Added Co', 'email': 'privacy@hand.example.com'})

    def platform():
        from brokerbane.core import storage
        with storage.one_at_a_time():
            state = storage.load()
            state['brokers']['app-example'] = {'name': 'Example Platform', 'email': '', 'website': 'https://platform.example.com', 'rights_url': '', 'source': 'platform, read on its own pages'}
            state['brokers']['ca-99'] = {'name': 'Example Broker 99', 'email': 'a@broker99.example.com', 'website': '', 'rights_url': '', 'source': 'california registry', 'same_as': 'ca-1'}
            storage.save(state)
    gateway.run(avery, platform)
    unlist(lists)
    sam = people.create('Sam').id
    state = gateway.state(sam)
    assert 'app-example' in state['brokers'] and 'ca-99' not in state['brokers']  # a duplicate copy is not carried over
    assert not_started(gateway, sam) == writable(state['brokers']) == 30


def test_upgrade_builds_the_list_from_every_persons_copy(gateway, people, avery, lists):
    sam = people.create('Sam').id
    set_up_person(gateway, avery)
    unlist(lists)
    assert not lists.file.exists() and not (people.engine_home(sam) / 'state.json').exists()  # only Avery had loaded the list
    listing = lists.current()
    assert lists.file.exists() and len(listing['brokers']) == 30
    assert not_started(gateway, sam) == 30  # Sam sees every broker the next time anything runs for Sam
    assert {row['key']: row['count'] for row in lists.sources()}['ca'] == 30


def test_nothing_is_written_when_nobody_has_a_list(gateway, people, avery, lists):
    people.create('Sam')
    assert lists.current() is None and not lists.file.exists()


# refreshing for everyone
def test_a_refresh_by_one_person_reaches_the_other_and_keeps_what_is_theirs(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    sam = people.create('Sam').id
    gateway.skip_key(sam, 'ca-3')
    gateway.call_tool(avery, 'fdb_add_broker', {'name': 'Hand Added Co', 'email': 'privacy@hand.example.com'})
    lists.ship(range(1, 33))
    result = gateway.call_tool(avery, 'fdb_import_brokers')
    assert result['new'] == 2
    state = gateway.state(sam)
    assert len(state['brokers']) == 32 and state['skip'] == ['ca-3']
    assert not_started(gateway, sam) == 31
    assert 'Hand Added Co' not in {b['name'] for b in state['brokers'].values()}
    assert 'Hand Added Co' in {b['name'] for b in gateway.state(avery)['brokers'].values()}


def test_the_core_rules_hold_for_a_person_who_did_not_refresh(gateway, people, avery, lists, tmp_path, monkeypatch):
    set_up_person(gateway, avery)
    sam = people.create('Sam').id
    set_up_person(gateway, sam)
    gateway.call_tool(sam, 'fdb_write_letters', {'limit': 1})
    wrote = next(r for r in gateway.state(sam)['requests'].values())
    assert wrote.get('via') != 'form' and wrote['state'] == 'draft'
    key, closed = wrote['broker'], 'ca-30' if wrote['broker'] != 'ca-30' else 'ca-29'
    # the registry now lists the company with no email, and one company is gone from the list
    rows = registry.read_registry(california(range(1, 31)))
    rows[key]['email'] = ''
    shipped = tmp_path / 'changed.json'
    shipped.write_text(json.dumps({'brokers': rows, 'sources': {}}), encoding='utf-8')
    monkeypatch.setattr(registry, 'BUNDLED_LIST', shipped)
    (tmp_path / 'more.json').write_text(json.dumps({'left_out': {closed: 'closed'}}), encoding='utf-8')
    gateway.call_tool(avery, 'fdb_import_brokers')
    state = gateway.state(sam)  # Sam never refreshed
    assert closed not in state['brokers'] and key in state['brokers']
    assert next(iter(state['requests'].values()))['via'] == 'form', 'the waiting letter became a form sheet'
    assert len(state['requests']) == 1


def test_a_refresh_records_each_sources_count_and_date(gateway, people, avery, lists):
    set_up_person(gateway, avery)

    def live(url, known=None):
        return california(range(1, 121)), {'etag': '', 'last_modified': ''}
    lists.fetcher = live
    gateway.call_tool(avery, 'fdb_import_brokers')
    rows = {row['key']: row for row in lists.sources()}
    assert rows['ca']['count'] == 120 and rows['ca']['updated_at'] and rows['ca']['page'].startswith('https://')
    assert rows['vt']['count'] == 0 and rows['vt']['by_hand'] and rows['vt']['updated_at'] is None
    assert [row['key'] for row in lists.sources()][:4] == ['ca', 'or', 'tx', 'vt']
    saved = {r['key']: r for r in people.db.all('SELECT * FROM broker_sources')}
    assert saved['ca']['count'] == 120 and saved['ca']['kind'] == 'registry'


def test_a_registry_that_cannot_be_reached_leaves_the_list_as_it_was(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    lists.current()
    before = lists.read()['version']
    result = gateway.call_tool(avery, 'fdb_import_brokers')
    assert result['from'] == 'the list shipped with this tool' and len(lists.read()['brokers']) == 30
    assert lists.read()['version'] != before


# Vermont
def test_the_vermont_reader_reads_a_sample_file():
    found = registry.read_vermont(VERMONT)
    assert len(found) == 25
    assert found['vt-1001'] == {'name': 'Sample Vermont Data 1 LLC', 'email': 'optout@vermont1.example.com', 'website': 'https://vermont1.example.com',
                                'rights_url': 'https://vermont1.example.com/optout', 'source': 'vermont registry'}


def test_the_vermont_reader_needs_only_number_name_and_email_and_skips_unusable_rows():
    text = 'ID,Name,E-mail\n7,Quiet Example Data,Privacy@quiet.example.com\n,No Number Example,x@nonumber.example.com\n8,,x@noname.example.com\n'
    assert registry.read_vermont(text) == {'vt-7': {'name': 'Quiet Example Data', 'email': 'privacy@quiet.example.com', 'website': '', 'rights_url': '', 'source': 'vermont registry'}}


@pytest.mark.parametrize('text', [
    'Firm,Contact,Phone\n1,Example Data,555\n',
    'Registration Number,Legal Business Name,Website\n1001,Sample Data,https://x.example.com\n',  # no email column
    'Legal Business Name,Email Address\nSample Data,a@x.example.com\n',  # no registration number
    'Registration Number,Email Address\n1001,a@x.example.com\n',  # no name
    '',
])
def test_the_vermont_reader_refuses_a_file_whose_headings_changed(text):
    with pytest.raises(errors.Oops):
        registry.read_vermont(text)


def test_vermont_is_a_source_imported_by_hand():
    source = next(s for s in registry.SOURCES if s['key'] == 'vt')
    assert source['url'] == '' and source['read'] is registry.read_vermont
    assert 'Vermont' in registry.REGISTRY_CREDIT


def test_importing_the_vermont_file_adds_its_brokers_once(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    lists.current()
    first = lists.import_registry_file('vt', VERMONT, 'vermont.csv')
    assert first == {'source': 'Vermont Secretary of State data broker registry', 'imported': 25, 'in_file': 25, 'already_listed': 0}
    again = lists.import_registry_file('vt', VERMONT + '2000,EXAMPLE BROKER 1 INC.,,a@x.example.com,,,\n', 'vermont.csv')
    assert again['imported'] == 25 and again['already_listed'] == 1  # Example Broker 1 is already on the list from California
    row = {r['key']: r for r in lists.sources()}['vt']
    assert row['count'] == 26 and row['file_name'] == 'vermont.csv' and row['updated_at']
    sam = people.create('Sam').id
    assert any(b['source'] == 'vermont registry' for b in gateway.state(sam)['brokers'].values())
    gateway.call_tool(avery, 'fdb_import_brokers')  # a refresh keeps what was imported by hand
    assert {r['key']: r for r in lists.sources()}['vt']['count'] == 26
    assert 'vt-1001' in lists.read()['brokers'] and 'vt-2000' not in lists.read()['brokers']


def test_a_registry_file_with_other_headings_or_the_wrong_size_is_refused(lists):
    with pytest.raises(Problem) as caught:
        lists.import_registry_file('vt', 'Firm,Contact\nExample Data,555\n')
    assert 'changed its columns' in caught.value.message
    with pytest.raises(Problem) as caught:
        lists.import_registry_file('vt', VERMONT.split('\n', 6)[0] + '\n' + '\n'.join(VERMONT.split('\n')[1:4]) + '\n')
    assert 'does not look like the whole registry' in caught.value.message
    with pytest.raises(Problem):
        lists.import_registry_file('ca', california(range(1, 5)))  # fetched by itself
    with pytest.raises(Problem):
        lists.import_registry_file('zz', VERMONT)
    assert lists.read() is None


# imported lists
def community(rows=40, bad=3):
    lines = ['name,email,website,rights_url']
    for n in range(1, rows - bad + 1):
        lines.append(f'Community Broker {n} Inc,privacy@community{n}.example.com,https://community{n}.example.com,')
    lines += ['No Contact Example,,https://nocontact.example.com,', ',someone@example.com,,', 'Website Only Example,,https://webonly.example.com,'][:bad]
    return '\n'.join(lines) + '\n'


def test_import_marks_counts_and_skips_bad_rows(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    lists.current()
    result = lists.import_list('Community list', community(), 'community.csv')
    assert result == {'source': 'Community list', 'imported': 37, 'skipped': 3, 'already_listed': 0, 'rows': 40}
    imported = [b for b in lists.read()['brokers'].values() if b['source'].startswith('imported by you')]
    assert len(imported) == 37 and {b['source'] for b in imported} == {'imported by you: Community list'}
    sam = people.create('Sam').id
    assert not_started(gateway, sam) == 30 + 37
    row = {r['key']: r for r in lists.sources()}['imp-communitylist']
    assert (row['name'], row['kind'], row['count'], row['file_name']) == ('Community list', 'imported', 37, 'community.csv')
    assert [r['kind'] for r in lists.sources()][-1] == 'imported'
    assert {r['key']: r for r in lists.sources()}['ca']['count'] == 30  # counted apart from the official registries


def test_import_keeps_one_entry_per_company(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    lists.current()
    text = 'name,email,website,rights_url\n"EXAMPLE BROKER 3, LLC",a@other.example.com,,\nSame Twice Example,a@twice.example.com,,\nSame Twice Example Inc,b@twice.example.com,,\nRights Only Example,,,https://rights.example.com/optout\n'
    result = lists.import_list('Friends', text)
    assert result['imported'] == 2 and result['already_listed'] == 2 and result['skipped'] == 0
    names = [b['name'] for b in lists.read()['brokers'].values() if b['source'].startswith('imported by you')]
    assert sorted(names) == ['Rights Only Example', 'Same Twice Example']
    assert lists.read()['brokers']['ca-3']['email'] == 'privacy@broker3.example.com'


def test_importing_again_under_the_same_name_replaces_that_list(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    sam = people.create('Sam').id
    lists.import_list('Community list', community(10, 0))
    assert not_started(gateway, sam) == 30 + 10
    lists.import_list('Community list', community(4, 0))
    assert not_started(gateway, sam) == 30 + 4
    assert len([k for k in lists.read()['brokers'] if k.startswith('imp-')]) == 4


def test_a_json_list_and_a_refresh_that_keeps_it(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    body = json.dumps({'brokers': [{'name': 'Json Example Co', 'email': 'Privacy@Json.example.com', 'website': 'json.example.com'}, {'name': 'No Way In'}, 'not a row']})
    result = lists.import_list('From JSON', body, 'friends.json')
    assert (result['imported'], result['skipped']) == (1, 2)
    entry = next(b for b in lists.read()['brokers'].values() if b['name'] == 'Json Example Co')
    assert entry['email'] == 'privacy@json.example.com' and entry['website'] == 'https://json.example.com'
    gateway.call_tool(avery, 'fdb_import_brokers')
    assert any(b['name'] == 'Json Example Co' for b in gateway.state(avery)['brokers'].values())
    assert {r['key']: r for r in lists.sources()}['imp-fromjson']['count'] == 1


def test_an_imported_company_the_registry_later_lists_leaves_the_list(gateway, people, avery, lists):
    set_up_person(gateway, avery)
    sam = people.create('Sam').id
    lists.import_list('Friends', 'name,email\nExample Broker 31 Inc,hello@friends31.example.com\nOnly Friends Example,hello@onlyfriends.example.com\n')
    assert {b['name'] for b in gateway.state(sam)['brokers'].values()} >= {'Example Broker 31 Inc', 'Only Friends Example'}
    lists.ship(range(1, 32))  # the registry now lists Example Broker 31 itself
    gateway.call_tool(avery, 'fdb_import_brokers')
    state = gateway.state(sam)
    assert [b['name'] for b in state['brokers'].values() if b['name'].startswith('Example Broker 31')] == ['Example Broker 31']
    assert 'Only Friends Example' in {b['name'] for b in state['brokers'].values()}


@pytest.mark.parametrize('text, source, message', [
    ('', 'Friends', 'empty'),
    ('name,phone\nExample,555\n', 'Friends', 'needs a name column'),
    ('{"brokers": 3}', 'Friends', 'array of brokers'),
    ('{not json', 'Friends', 'not valid JSON'),
    ('name,email\nExample Data,a@x.example.com\n', '  !!  ', 'Give the list a name'),
    ('name,email\n,a@x.example.com\nOnly Name Example,\n', 'Friends', 'Nothing was imported'),
])
def test_bad_imports_are_refused_in_plain_words(lists, text, source, message):
    with pytest.raises(Problem) as caught:
        lists.import_list(source, text)
    assert message in caught.value.message
    assert lists.read() is None


def test_semicolon_and_other_heading_names_are_understood(lists):
    result = lists.import_list('Odd file', 'Company;Privacy Email;Web;Opt-out page\nSemicolon Example;a@semi.example.com;;https://semi.example.com/optout\n')
    assert result['imported'] == 1
    entry = next(iter(lists.read()['brokers'].values()))
    assert entry['rights_url'] == 'https://semi.example.com/optout'


# the API
@pytest.fixture
def api(settings, tmp_path, monkeypatch):
    s = Services(settings, network=False)
    isolate(s.people.broker_list, tmp_path, monkeypatch)
    with TestClient(create_app(settings, services=s, start_background=False)) as client:
        assert client.post('/api/auth/setup', json={'password': 'correct horse battery staple'}, headers=H).status_code == 200
        yield client, s.people.first().id, s


def test_sources_and_imports_over_the_api(api):
    client, person, s = api
    first = client.get(f'/api/p/{person}/brokers/sources').json()
    assert first['total'] == 0 and [row['key'] for row in first['sources']] == ['ca', 'or', 'tx', 'vt']
    done = client.post(f'/api/p/{person}/brokers/import', json={'source': 'Community list', 'text': community(), 'file_name': 'community.csv'}, headers=H)
    assert done.status_code == 200 and done.json()['imported'] == 37 and done.json()['skipped'] == 3
    vermont = client.post(f'/api/p/{person}/brokers/sources/vt/import', json={'text': VERMONT, 'file_name': 'vermont.csv'}, headers=H)
    assert vermont.status_code == 200 and vermont.json()['imported'] == 25
    after = client.get(f'/api/p/{person}/brokers/sources').json()
    assert after['total'] == 62
    by_key = {row['key']: row for row in after['sources']}
    assert by_key['vt']['file_name'] == 'vermont.csv' and by_key['imp-communitylist']['count'] == 37
    overview = client.get(f'/api/p/{person}/brokers?limit=500').json()
    assert overview['total'] == 62 and {row['source'] for row in overview['rows']} >= {'vermont registry', 'imported by you: Community list'}


def test_import_errors_are_plain_and_need_the_header(api):
    client, person, s = api
    assert client.post(f'/api/p/{person}/brokers/import', json={'source': 'Friends', 'text': ''}, headers=H).status_code == 400
    bad = client.post(f'/api/p/{person}/brokers/import', json={'source': 'Friends', 'text': 'name,phone\nA,1\n'}, headers=H)
    assert bad.status_code == 400 and 'needs a name column' in bad.json()['error']
    assert client.post(f'/api/p/{person}/brokers/sources/zz/import', json={'text': VERMONT}, headers=H).status_code == 404
    assert client.post(f'/api/p/{person}/brokers/import', json={'source': 'Friends', 'text': community()}).status_code == 403
    assert client.get('/api/p/nobody/brokers/sources').status_code == 404
