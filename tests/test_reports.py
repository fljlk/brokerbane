from datetime import UTC, datetime

import pytest
from helpers import PROFILE, make_gateway, set_up_person, stand_in_smtp

from brokerbane.reports import Reports, period_bounds, previous_period

DECEMBER_2 = datetime(2026, 12, 2, 9, tzinfo=UTC).timestamp()


@pytest.fixture
def setup(db, people, vault):
    people.ensure_one('Avery')
    gateway = make_gateway(db, people, vault)
    avery = people.first().id
    set_up_person(gateway, avery, dict(PROFILE, email='avery@gmail.com'))
    return gateway, Reports(db, gateway), avery


def test_periods():
    assert previous_period(DECEMBER_2) == '2026-11'
    assert previous_period(datetime(2027, 1, 3, tzinfo=UTC).timestamp()) == '2026-12'
    start, end = period_bounds('2026-11')
    assert datetime.fromtimestamp(start, UTC).day == 1 and end - start == 30 * 86400


NOVEMBER_15 = datetime(2026, 11, 15, tzinfo=UTC).timestamp()


def in_november(db, ts=NOVEMBER_15):
    db.execute('UPDATE request_events SET at = ?', (int(ts),))


def test_month_with_activity(setup, db):
    gateway, reports, avery = setup
    refs = [letter['ref'] for letter in gateway.call_tool(avery, 'fdb_write_letters', {'limit': 20})['letters']]
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ','.join(refs)})
    for ref in refs[:6]:
        gateway.call_tool(avery, 'fdb_read_reply', {'ref': ref, 'text': 'Your data has been deleted from our systems.'})
    in_november(db)
    report = reports.build(avery, now=DECEMBER_2)
    data = report['data']
    assert report['period'] == '2026-11' and data['sent'] == 20
    assert {'state': 'done', 'words': 'they say deleted', 'count': 6} in data['replies']
    assert data['to_monitoring'] == 6 and not data['quiet']
    assert '20 letters sent' in data['summary'] and '6 they say deleted' in data['summary']


def test_stored_report_is_kept_as_produced(setup, db):
    gateway, reports, avery = setup
    first = reports.build(avery, '2026-09', now=DECEMBER_2)
    gateway.call_tool(avery, 'fdb_write_letters', {'limit': 3})
    db.execute('UPDATE request_events SET at = ?', (int(datetime(2026, 9, 10, tzinfo=UTC).timestamp()),))
    again = reports.build(avery, '2026-09', now=DECEMBER_2)
    assert again['data'] == first['data'] and again['created_at'] == first['created_at']
    assert [r['period'] for r in reports.list(avery)] == ['2026-09']


def test_quiet_month_says_nothing_changed_and_is_not_emailed(setup, vault, people, monkeypatch):
    gateway, reports, avery = setup
    people.update_preferences(avery, report_email=True)
    vault.set_smtp_password(avery, 'app-password-for-test')
    seen = {}
    stand_in_smtp(monkeypatch, seen)
    report = reports.build(avery, '2026-08', now=DECEMBER_2)
    assert report['data']['quiet'] and report['data']['summary'].startswith('Nothing changed this month.')
    assert reports.email(avery, '2026-08') is False and 'messages' not in seen


def test_email_goes_only_to_the_person(setup, vault, people, monkeypatch, db):
    gateway, reports, avery = setup
    people.update_preferences(avery, report_email=True)
    vault.set_smtp_password(avery, 'app-password-for-test')
    ref = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 1})['letters'][0]['ref']
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    in_november(db)
    reports.build(avery, now=DECEMBER_2)
    seen = {}
    stand_in_smtp(monkeypatch, seen)
    assert reports.email(avery, '2026-11') is True
    assert [m['To'] for m in seen['messages']] == ['avery@gmail.com']
    assert seen['login'] == ('avery@gmail.com', 'app-password-for-test')
    assert reports.email(avery, '2026-11') is False  # once


def test_email_off_by_default(setup, vault, db):
    gateway, reports, avery = setup
    vault.set_smtp_password(avery, 'app-password-for-test')
    reports.build(avery, '2026-11', now=DECEMBER_2)
    assert reports.email(avery, '2026-11') is False
