"""Acceptance tests for the broker-registry spec, run through the engine gateway. No network: the registry fetch is patched."""
import json

import pytest
from helpers import PROFILE, REGISTRY, make_gateway, set_up_person

from brokerbane.core import registry, roster, storage, tracker
from brokerbane.errors import Problem


@pytest.fixture
def gateway(db, people, vault):
    people.ensure_one('Avery')
    return make_gateway(db, people, vault)


@pytest.fixture
def avery(people):
    return people.first().id


@pytest.fixture
def offline(monkeypatch):
    """Every registry fetch fails, as with no internet. Records which addresses were tried."""
    tried = []

    def no_network(url, known=None):
        tried.append(url)
        raise OSError('no network in tests')
    monkeypatch.setattr(registry, 'fetch', no_network)
    return tried


def edit(gateway, person_id, change):
    def run():
        with storage.one_at_a_time():
            state = storage.load()
            change(state)
            storage.save(state)
    gateway.run(person_id, run)


def bundled_brokers():
    return json.loads(registry.BUNDLED_LIST.read_text(encoding='utf-8'))['brokers']


def california_csv(rows):
    """A California registry file in its real shape, with the given (number, name, email) rows."""
    head = REGISTRY[:REGISTRY.index('\n1,') + 1]  # the made-up registry's heading lines, without its rows
    return head + ''.join(f'{n},{name},,https://ca{n}.example.com,{mail},US,https://ca{n}.example.com/privacy\n' for n, name, mail in rows)


# Requirement: Brokers come from official registries

def test_refreshing_reads_the_live_california_registry_and_merges_the_bundled_rest(gateway, avery, monkeypatch):
    gateway.call_tool(avery, 'fdb_setup', dict(PROFILE))
    rows = [(5000 + n, f'Live Registry Broker {n}', f'privacy@live{n}.example.com') for n in range(120)]
    tried = []

    def live(url, known=None):
        tried.append(url)
        return california_csv(rows), {'etag': '', 'last_modified': ''}
    monkeypatch.setattr(registry, 'fetch', live)
    result = gateway.call_tool(avery, 'fdb_import_brokers', {})
    assert tried == [registry.REGISTRY_URL]
    assert result['from'] == 'the live registry and the list shipped with this tool'
    keys = set(gateway.state(avery)['brokers'])
    assert {f'ca-{5000 + n}' for n in range(120)} <= keys
    assert any(key.startswith('tx-') for key in keys) and any(key.startswith('or-') for key in keys), 'the bundled Texas and Oregon copies are merged in'
    assert not any(key.startswith('ca-') and int(key[3:]) < 5000 for key in keys), 'the live California file replaces the bundled one'


def test_no_internet_uses_the_bundled_list_and_says_so(gateway, avery, offline):
    gateway.call_tool(avery, 'fdb_setup', dict(PROFILE))
    result = gateway.call_tool(avery, 'fdb_import_brokers', {})
    assert offline == [registry.REGISTRY_URL], 'only the registry that allows programs is fetched'
    assert result['from'] == 'the list shipped with this tool'
    assert result['new'] > 500
    keys = set(gateway.state(avery)['brokers'])
    bundled = bundled_brokers()
    shipped_ca = {key for key, broker in bundled.items() if key.startswith('ca-') and not broker.get('same_as')}
    assert keys <= set(bundled)
    assert len(shipped_ca & keys) > 400


def test_routine_without_internet_tells_the_person_the_list_was_not_refreshed(gateway, avery, offline):
    gateway.call_tool(avery, 'fdb_setup', dict(PROFILE))
    done = gateway.call_tool(avery, 'fdb_routine', {'limit': 1})
    assert offline and done['new_brokers'] > 0
    assert any(note.startswith('The broker list was not refreshed from the live registries') and 'shipped with the tool was used' in note
               for note in done['notes'])


# Requirement: One company, one entry

def test_company_in_two_registries_gets_one_entry_and_one_letter(gateway, avery, monkeypatch):
    bundled = bundled_brokers()
    twin = next(key for key, broker in sorted(bundled.items()) if key.startswith('tx-') and str(broker.get('same_as', '')).startswith('ca-'))
    name = bundled[twin]['name']
    rows = [(5000 + n, f'Live Registry Broker {n}', f'privacy@live{n}.example.com') for n in range(119)] + [(7777, name, 'privacy@twin.example.com')]
    monkeypatch.setattr(registry, 'fetch', lambda url, known=None: (california_csv(rows), {}))
    gateway.call_tool(avery, 'fdb_setup', dict(PROFILE))
    gateway.call_tool(avery, 'fdb_import_brokers', {})
    brokers = gateway.state(avery)['brokers']
    assert 'ca-7777' in brokers and twin not in brokers, 'the Texas copy of a California company is not a second entry'
    letters = gateway.call_tool(avery, 'fdb_write_letters', {'match': name, 'limit': 50})['letters']
    same_company = [letter for letter in letters if registry.name_key(letter['broker']) == registry.name_key(name)]
    assert len(same_company) == 1
    again = gateway.call_tool(avery, 'fdb_write_letters', {'match': name, 'limit': 50})['letters']
    assert not [letter for letter in again if registry.name_key(letter['broker']) == registry.name_key(name)]


def test_a_request_to_either_copy_counts_as_asking_the_company(gateway, avery):
    set_up_person(gateway, avery)

    def texas_copy(state):
        state['brokers']['tx-77'] = {'name': 'Example Five Texas', 'email': 'optout@five-texas.example.com', 'website': '', 'rights_url': '', 'source': 'texas registry'}
    edit(gateway, avery, texas_copy)
    ref = gateway.call_tool(avery, 'fdb_write_letters', {'match': 'five texas'})['letters'][0]['ref']
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    # The list now finds the Texas entry is Example Broker 5 (ca-5): the copy that was written to keeps its record.
    edit(gateway, avery, lambda state: roster.forget(state, {'tx-77': 'ca-5'}))
    assert gateway.state(avery)['brokers']['tx-77']['same_as'] == 'ca-5'
    letters = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 100})['letters']
    assert len(letters) == 29
    assert 'Example Broker 5' not in {letter['broker'] for letter in letters}


def test_a_later_list_merging_two_entries_discards_the_unsent_letter_to_the_copy(gateway, avery):
    set_up_person(gateway, avery)

    def texas_copy(state):
        state['brokers']['tx-77'] = {'name': 'Example Five Texas', 'email': 'optout@five-texas.example.com', 'website': '', 'rights_url': '', 'source': 'texas registry'}
    edit(gateway, avery, texas_copy)
    gateway.call_tool(avery, 'fdb_write_letters', {'match': 'five texas'})
    edit(gateway, avery, lambda state: roster.forget(state, {'tx-77': 'ca-5'}))
    state = gateway.state(avery)
    assert 'tx-77' not in state['brokers'] and state['requests'] == {}


# Requirement: The person chooses who is written to

def test_search_shows_who_is_on_the_list(gateway, avery):
    set_up_person(gateway, avery)
    found = gateway.call_tool(avery, 'fdb_find_brokers', {'text': 'Example Broker 7'})
    assert found['matching'] == 1 and found['brokers'][0]['status'] == 'not asked yet'


def test_skipping_discards_unsent_letters_and_undo_puts_them_back(gateway, avery):
    set_up_person(gateway, avery)
    for name, host in (('Acme Advertising', 'acme'), ('Bolt Advertising Co', 'bolt')):
        gateway.call_tool(avery, 'fdb_add_broker', {'name': name, 'email': f'privacy@{host}.example.com'})
    letters = gateway.call_tool(avery, 'fdb_write_letters', {'match': 'advertising'})['letters']
    assert len(letters) == 2
    sent = gateway.call_tool(avery, 'fdb_write_letters', {'match': 'Example Broker 6'})['letters'][0]['ref']
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': sent})

    skipped = gateway.call_tool(avery, 'fdb_skip_brokers', {'text': 'advertising'})
    assert skipped == {'brokers': ['Acme Advertising', 'Bolt Advertising Co'], 'skipped_now': True}
    state = gateway.state(avery)
    assert not any(letter['ref'] in state['requests'] for letter in letters), 'unsent letters to them are discarded'
    assert not any(item['broker'] in ('Acme Advertising', 'Bolt Advertising Co') for item in gateway.outbox(avery))
    assert {b['status'] for b in gateway.call_tool(avery, 'fdb_find_brokers', {'text': 'advertising'})['brokers']} == {'skipped by you'}
    assert gateway.call_tool(avery, 'fdb_write_letters', {'match': 'advertising'})['written'] == 0
    everyone = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 100})['letters']
    assert not any('Advertising' in letter['broker'] for letter in everyone)

    gateway.call_tool(avery, 'fdb_skip_brokers', {'text': 'Example Broker 6'})
    assert gateway.state(avery)['requests'][sent]['state'] == 'sent', 'a letter that already went keeps its record'

    gateway.call_tool(avery, 'fdb_skip_brokers', {'text': 'advertising', 'undo': 'yes'})
    assert gateway.call_tool(avery, 'fdb_write_letters', {'match': 'advertising'})['written'] == 2


# Requirement: Platforms only when named

def test_platforms_get_no_letter_unless_named(gateway, avery, offline):
    gateway.call_tool(avery, 'fdb_setup', dict(PROFILE))
    gateway.call_tool(avery, 'fdb_import_brokers', {})
    brokers = gateway.state(avery)['brokers']
    platforms = {key: b for key, b in brokers.items() if key.startswith('app-')}
    assert platforms, 'the bundled platforms are on the list'
    letters = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 5000})['letters']
    assert letters
    assert not {letter['broker'] for letter in letters} & {b['name'] for b in platforms.values()}

    shown = gateway.call_tool(avery, 'fdb_apps', {})['platforms']
    assert len(shown) == len(platforms)
    assert {'their_privacy_page', 'download_your_data_first', 'close_your_account_yourself'} <= set(shown[0])
    assert all(item['their_privacy_page'].startswith('http') for item in shown)

    named = next(b['name'] for b in sorted(platforms.values(), key=lambda b: b['name']) if b.get('email'))
    letter = gateway.call_tool(avery, 'fdb_write_letters', {'match': named})['letters']
    assert [item['broker'] for item in letter] == [named]
    body = gateway.request(avery, letter[0]['ref'])['body']
    assert 'I am not asking you to close it' in body, 'a platform letter leaves the account alone'


# Requirement: Adding a broker by hand

def test_adding_a_broker_without_an_email_is_refused(gateway, avery):
    set_up_person(gateway, avery)
    with pytest.raises(Problem) as caught:
        gateway.call_tool(avery, 'fdb_add_broker', {'name': 'Hand Added Data', 'email': ''})
    assert 'privacy email address' in caught.value.message
    assert 'Hand Added Data' not in {b['name'] for b in gateway.state(avery)['brokers'].values()}


def test_adding_a_broker_with_an_email_puts_it_on_the_list(gateway, avery):
    set_up_person(gateway, avery)
    key = gateway.call_tool(avery, 'fdb_add_broker', {'name': 'Hand Added Data', 'email': 'Privacy@HandAdded.example.com', 'website': 'https://handadded.example.com'})['added']
    broker = gateway.state(avery)['brokers'][key]
    assert broker['email'] == 'privacy@handadded.example.com' and broker['source'] == 'added by you'
    assert gateway.call_tool(avery, 'fdb_write_letters', {'match': 'hand added'})['letters'][0]['to'] == 'privacy@handadded.example.com'
    assert tracker.STATE_WORDS['draft'] in [row['state_words'] for row in gateway.requests(avery)]
