import json
import time

import pytest
from helpers import make_gateway, set_up_person

from brokerbane import insights, registry_flags
from brokerbane.core import storage
from brokerbane.paths import DATA_FILES

DAY = 86400


@pytest.fixture
def gateway(db, people, vault):
    people.ensure_one('Avery')
    return make_gateway(db, people, vault)


@pytest.fixture
def avery(people):
    return people.first().id


# 6.1 the reviewed file
def test_reviewed_categories_have_evidence_and_known_keys():
    data = json.loads((DATA_FILES / 'broker_meta.json').read_text(encoding='utf-8'))
    shipped = set()
    from brokerbane.core.storage import DATA
    for name, group in (('brokers.json', 'brokers'), ('more_brokers.json', 'brokers')):
        entries = json.loads((DATA / name).read_text(encoding='utf-8'))[group]
        shipped |= set(entries) if isinstance(entries, dict) else {str(i) for i in range(len(entries))}
    problems = []
    for key, entry in data['brokers'].items():
        if entry.get('category') not in data['categories']:
            problems.append(key + ': unknown category')
        if not str(entry.get('evidence', '')).startswith('https://'):
            problems.append(key + ': no evidence link')
        if key not in shipped and not key.startswith('more-'):
            problems.append(key + ': not in the shipped broker lists')
    assert problems == []


def test_category_unknown_without_evidence():
    assert insights.category('ca-999999') == ('unknown', None)
    assert insights.category('app-adobe')[0] == 'platform'
    assert insights.category('ca-1361') == ('people_search', 'https://www.spokeo.com')


# 6.2 registry disclosures
FIXTURE_CSV = (
    '﻿Broker ID,Data broker name:,Data broker collects personal information of minors:,'
    'Data broker collects consumers’ government‑issued identification numbers used to verify an individual’s identity,'
    "Data broker collects consumers' precise geolocation,"
    'Data broker shared or sold consumers’ data to a developer of a GenAI system or model in the past year\n'
    '101,Geo Broker,No,No,Yes,No\n'
    '102,Quiet Broker,No,No,No,No\n'
    '103,AI Seller,No,No,No,Yes\n'
    '104,Blank Broker,,,,\n'
    'x,Not A Row,Yes,Yes,Yes,Yes\n'
)


def test_disclosures_parsed_from_the_registry_columns():
    parsed = registry_flags.parse(FIXTURE_CSV)
    assert parsed['ca-101']['precise_geolocation'] is True and parsed['ca-101']['minors'] is False
    assert parsed['ca-101']['government_ids'] is False
    assert parsed['ca-103']['sold_ai'] is True
    assert parsed['ca-104'] == {}  # blank cells stay unknown
    assert 'ca-x' not in parsed and 'biometrics' not in parsed['ca-101']  # a missing column stays unknown


def test_refresh_caches_and_survives_no_network(db):
    assert registry_flags.refresh(db, fetch=lambda: FIXTURE_CSV) == 4
    assert registry_flags.flags_for(db)['ca-101']['precise_geolocation'] is True

    def offline():
        raise OSError('no network')
    assert registry_flags.refresh(db, fetch=offline) == 0
    assert registry_flags.flags_for(db)['ca-101']['precise_geolocation'] is True  # the cache is kept


# 6.3 severity, compliance, response time
@pytest.mark.parametrize(('cat', 'flags', 'level', 'words'), [
    ('people_search', {}, 'high', 'publishes profiles'),
    ('unknown', {'precise_geolocation': True}, 'high', 'precise geolocation'),
    ('unknown', {'minors': True, 'biometrics': True}, 'high', "minors' personal information, biometric data"),
    ('marketing', {}, 'medium', 'Marketing'),
    ('unknown', {'sold_ai': True}, 'medium', 'AI model developer'),
    ('platform', {}, 'low', 'platform'),
    ('unknown', {}, 'unknown', 'Nothing reviewed'),
    ('unknown', {'precise_geolocation': False}, 'unknown', 'Nothing reviewed'),
])
def test_severity_rule_with_reasons(cat, flags, level, words):
    got, reason = insights.severity(cat, flags)
    assert got == level and words in reason


NOW = 1_800_000_000


@pytest.mark.parametrize(('request_', 'rating'), [
    ({'sent_at': 0}, 'not_rated'),
    ({'sent_at': NOW - 10 * DAY, 'law': 'ccpa', 'state': 'sent'}, 'not_rated'),
    ({'sent_at': NOW - 60 * DAY, 'law': 'ccpa', 'state': 'done', 'final_at': NOW - 40 * DAY}, 'compliant'),
    ({'sent_at': NOW - 90 * DAY, 'law': 'ccpa', 'state': 'done', 'final_at': NOW - 30 * DAY}, 'inconsistent'),
    ({'sent_at': NOW - 90 * DAY, 'law': 'gdpr', 'state': 'done', 'reminded': NOW - 50 * DAY, 'final_at': NOW - 49 * DAY}, 'inconsistent'),
    ({'sent_at': NOW - 90 * DAY, 'law': 'gdpr', 'state': 'refused'}, 'resistant'),
    ({'sent_at': NOW - 90 * DAY, 'law': 'gdpr', 'state': 'id_wall'}, 'resistant'),
    ({'sent_at': NOW - 90 * DAY, 'law': 'gdpr', 'state': 'sent', 'reminded': NOW - 20 * DAY}, 'resistant'),
    ({'sent_at': NOW - 50 * DAY, 'law': 'gdpr', 'state': 'sent', 'reminded': NOW - 5 * DAY}, 'not_rated'),
])
def test_request_compliance(request_, rating):
    assert insights.rate_request(request_, now=NOW) == rating


def answered(gateway, person_id, broker, days_to_answer, sent_days_ago=60):
    letter = gateway.call_tool(person_id, 'fdb_write_letters', {'limit': 1, 'match': broker})['letters'][0]
    gateway.call_tool(person_id, 'fdb_mark_sent', {'refs': letter['ref']})

    def backdate():
        with storage.one_at_a_time():
            state = storage.load()
            state['requests'][letter['ref']]['sent_at'] = int(time.time()) - sent_days_ago * DAY
            storage.save(state)
    gateway.run(person_id, backdate)
    gateway.call_tool(person_id, 'fdb_read_reply', {'ref': letter['ref'], 'text': 'Your data has been deleted.'})
    # the answer is journalled now; place it `days_to_answer` after the letter
    gateway.db.execute("UPDATE request_events SET at = ? WHERE ref = ? AND kind = 'state' AND to_state = 'done'",
                       (int(time.time()) - (sent_days_ago - days_to_answer) * DAY, letter['ref']))
    return letter


def test_median_response_time_from_this_instance(gateway, people, avery):
    sam = people.create('Sam').id
    set_up_person(gateway, avery)
    set_up_person(gateway, sam)
    answered(gateway, avery, 'Example Broker 7', 12)
    answered(gateway, sam, 'Example Broker 7', 20)
    stats = insights.broker_stats(gateway.db)
    key = next(k for k, b in gateway.state(avery)['brokers'].items() if b['name'] == 'Example Broker 7')
    assert stats[key]['response_days'] == 16 and stats[key]['compliance'] == 'compliant'


def test_overview_filters(gateway, avery, db):
    set_up_person(gateway, avery)
    answered(gateway, avery, 'Example Broker 3', 10)
    everything = insights.broker_overview(gateway, db, avery, limit=500)
    assert everything['total'] == 30
    monitoring = insights.broker_overview(gateway, db, avery, bucket_filter='monitoring')
    assert [row['name'] for row in monitoring['rows']] == ['Example Broker 3']
    assert monitoring['rows'][0]['state_words'] == 'they say deleted'
    unknown_not_started = insights.broker_overview(gateway, db, avery, category_filter='unknown', severity_filter='unknown', bucket_filter='not_started')
    assert unknown_not_started['total'] == 29
    assert insights.broker_overview(gateway, db, avery, category_filter='people_search', severity_filter='high', bucket_filter='not_started')['total'] == 0
    assert insights.broker_overview(gateway, db, avery, q='broker 1')['total'] == 11
