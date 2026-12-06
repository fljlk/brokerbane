"""Sending limits: caps, the ceiling, warm-up, spacing, backing off, hand-sent letters, and the paced batch."""
import asyncio
import random
import smtplib
import time

import pytest
from fastapi.testclient import TestClient
from helpers import PROFILE, set_up_person, stand_in_smtp

from brokerbane import mailboxes
from brokerbane.app import create_app
from brokerbane.errors import Problem
from brokerbane.pacing import DAY, GAP, WEEK
from brokerbane.services import Services

H = {'X-Brokerbane': '1'}
PASSWORD = 'correct horse battery staple'
SECRET = 'app-password-for-test'


def at(domain, name='avery'):
    return name + '@' + domain


@pytest.fixture
def s(settings):
    services = Services(settings, network=False)
    services.vault.unlock(PASSWORD)
    services.pacing.rng = random.Random(7)
    yield services
    services.db.close()


@pytest.fixture
def pid(s):
    return s.people.first().id


def ready(s, pid, address='avery@gmail.com', letters=0, warmed=True):
    set_up_person(s.gateway, pid, dict(PROFILE, email=address))
    s.vault.set_smtp_password(pid, SECRET)
    s.set_autonomy('autonomous')
    if letters:
        s.gateway.call_tool(pid, 'fdb_write_letters', {'limit': letters})
    if warmed:
        s.pacing._update(pid, address, first_used_at=int(time.time()) - 100 * DAY)
    return address


def run(coro):
    return asyncio.run(coro)


def sends(s, pid):
    return s.db.all('SELECT how, at, ref FROM send_log WHERE person_id = ? ORDER BY id', (pid,))


# --- caps, the ceiling and warm-up ---------------------------------------------------------------------------------

def test_caps_start_at_the_catalogue_and_are_halved_while_the_mailbox_warms_up(s, pid):
    box = ready(s, pid, warmed=False)
    first = s.pacing.figures(pid, box)
    assert first['default'] == {'day': 40, 'week': 200} and first['effective'] == {'day': 20, 'week': 100} and first['warmup'] is True
    now = int(time.time())
    s.pacing._update(pid, box, first_used_at=now - DAY)  # first used yesterday: still the second day
    assert s.pacing.figures(pid, box)['effective']['day'] == 20
    s.pacing._update(pid, box, first_used_at=now - 15 * DAY)
    again = s.pacing.figures(pid, box)
    assert again['effective'] == {'day': 40, 'week': 200} and again['warmup'] is False


def test_halving_rounds_up():
    from brokerbane.pacing import halve
    assert [halve(n) for n in (1, 2, 5, 25)] == [1, 1, 3, 13]


def test_raising_past_the_ceiling_is_refused_and_a_raise_needs_confirming(s, pid):
    box = ready(s, pid)
    assert s.pacing.figures(pid, box)['ceiling'] == {'day': 50, 'week': 250}, '10 percent of the 500 Gmail publishes'
    with pytest.raises(Problem, match='ceiling is 50 a day'):
        s.pacing.save_limits(pid, box, {'day': 51}, confirm=True)
    with pytest.raises(Problem) as caught:
        s.pacing.save_limits(pid, box, {'day': 45})
    assert caught.value.status == 409 and 'Google' not in caught.value.message and 'Gmail' in caught.value.message
    assert s.pacing.save_limits(pid, box, {'day': 45}, confirm=True)['effective']['day'] == 45
    assert s.pacing.save_limits(pid, box, {'day': 5})['effective']['day'] == 5, 'lowering is always fine'
    assert s.pacing.save_limits(pid, box, {'reset': True})['effective']['day'] == 40


def test_without_a_published_limit_the_ceiling_is_twice_the_default(s, pid):
    box = ready(s, pid, address=at('outlook.com'))
    assert s.pacing.figures(pid, box)['default'] == {'day': 10, 'week': 50}
    assert s.pacing.figures(pid, box)['ceiling']['day'] == 20
    with pytest.raises(Problem, match='twice the default'):
        s.pacing.save_limits(pid, box, {'day': 21})


def test_the_ceiling_is_enforced_by_the_route_with_a_clear_message(s, pid):
    ready(s, pid)
    with TestClient(create_app(s.settings, services=s, start_background=False)) as client:
        assert client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
        refused = client.put(f'/api/p/{pid}/pace/limits', json={'day': 60, 'confirm': True}, headers=H)
        assert refused.status_code == 400 and 'ceiling is 50' in refused.json()['error']
        assert client.put(f'/api/p/{pid}/pace/limits', json={'day': 30}, headers=H).json()['own'] == {'day': 30}
        assert client.get(f'/api/p/{pid}/pace').json()['cap_day'] == 30


# --- may a letter go now? ------------------------------------------------------------------------------------------

def test_a_cap_reached_holds_the_rest_until_the_oldest_letter_leaves_the_window(s, pid):
    box = ready(s, pid, address=at('outlook.com'))
    now = int(time.time())
    for n in range(10):
        s.pacing.log_send(pid, box, 'auto', f'req-{n}', at=now - 3600 + n)
    verdict = s.pacing.check(pid, box, now)
    assert verdict['ok'] is False and verdict['reason'] == 'day' and verdict['until'] == now - 3600 + DAY
    assert s.pacing.check(pid, box, now - 3600 + DAY)['reason'] != 'day', 'the window rolls: it is free again 24 hours after the oldest'


def test_the_week_has_its_own_cap(s, pid):
    box = ready(s, pid, address=at('outlook.com'))
    now = int(time.time())
    for n in range(50):  # 10 a day for five days
        s.pacing.log_send(pid, box, 'auto', f'req-{n}', at=now - (n // 10 + 1) * DAY - 5)
    assert s.pacing.check(pid, box, now)['reason'] == 'week'


def test_gaps_between_automatic_sends_are_three_to_nine_minutes(s, pid):
    box = ready(s, pid)
    now = int(time.time())
    for n in range(30):
        s.pacing.log_send(pid, box, 'auto', f'req-{n}', at=now)
        gap = s.pacing.state(pid, box)['next_send_at'] - now
        assert GAP[0] <= gap <= GAP[1] and 180 <= gap <= 540
    assert s.pacing.check(pid, box, now + 60)['reason'] == 'gap'


def test_a_letter_sent_by_hand_sets_no_gap_but_counts(s, pid):
    box = ready(s, pid)
    s.pacing.log_send(pid, box, 'manual', 'req-1')
    assert s.pacing.state(pid, box)['next_send_at'] is None and s.pacing.counts(pid, box)['day'] == 1


def test_the_expected_finish_follows_the_caps_in_force(s, pid):
    box = ready(s, pid, address=at('outlook.com'))
    now = int(time.time())
    finish = s.pacing.finish_at(pid, box, 480, at=now)
    assert 9 <= (finish - now) / WEEK <= 10.5, '480 letters at 10 a day and 50 a week take about 10 weeks'
    assert s.pacing.finish_at(pid, box, 0, at=now) is None
    s.pacing._update(pid, box, first_used_at=now)  # warming up: half the caps for two weeks, so it takes longer
    assert s.pacing.finish_at(pid, box, 480, at=now) > finish


# --- the paced batch -----------------------------------------------------------------------------------------------

def test_an_approved_batch_goes_out_one_letter_a_tick_and_shows_its_progress(s, pid, monkeypatch):
    ready(s, pid, letters=5)
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        started = await s.tasks.run_kind(pid, 'send', {'limit': 5})
        assert started['status'] == 'running' and started['summary'] == 'Sent 1 of 5 letters, one at a time.' and started['finished_at'] is None
        assert len(seen['messages']) == 1 and len(s.gateway.outbox(pid)) == 4
        now = time.time()
        assert await s.tasks.tick(now + 30) == [] and len(seen['messages']) == 1, 'no second letter inside the gap'
        assert s.sender.job_view(pid)['message'].startswith('Letters are spaced')
        for n in range(1, 5):
            await s.tasks.tick(now + 700 * n)  # a gap is at most 9 minutes
            progress = s.tasks.run_row(started['id'])
            assert len(seen['messages']) == n + 1
            assert progress['summary'] == (f'Sent {n + 1} of 5 letters, one at a time.' if n < 4 else 'Sent 5 of 5 letters.')
        return s.tasks.run_row(started['id'])
    finished = run(go())
    assert finished['status'] == 'succeeded' and finished['finished_at'] and s.gateway.outbox(pid) == []
    assert s.sender.job_view(pid)['state'] == 'done' and [r['how'] for r in sends(s, pid)] == ['auto'] * 5
    assert seen['login'] == ('avery@gmail.com', SECRET)


def test_one_approval_covers_only_the_batch_that_was_approved(s, pid, monkeypatch):
    ready(s, pid, letters=2)
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)

    async def go():
        await s.sender.start(pid, 2)
        s.gateway.call_tool(pid, 'fdb_write_letters', {'limit': 2})  # written after the approval
        for n in range(1, 6):
            await s.tasks.tick(time.time() + 700 * n)
    run(go())
    assert len(seen['messages']) == 2 and len(s.gateway.outbox(pid)) == 2, 'the later letters wait for their own approval'


def test_a_batch_hits_the_cap_and_waits_for_the_window(s, pid, monkeypatch):
    box = ready(s, pid, letters=3)
    s.pacing.save_limits(pid, box, {'day': 2, 'week': 10})
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)

    async def go():
        await s.sender.start(pid, 3)
        now = time.time()
        for n in range(1, 5):
            await s.tasks.tick(now + 700 * n)
        return now
    now = run(go())
    assert len(seen['messages']) == 2, 'two a day, so the third waits'
    view = s.sender.status(pid)
    assert len(s.gateway.outbox(pid)) == 1 and view['job']['state'] == 'running' and view['blocked']['reason'] == 'day'
    assert view['blocked']['until'] > now and 'cap of 2' in view['job']['message']
    assert view['left_day'] == 0 and view['over_cap'] is True


def test_nothing_is_sent_while_the_vault_is_locked_and_the_batch_carries_on_after(s, pid, monkeypatch):
    ready(s, pid, letters=2)
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)

    async def go():
        await s.sender.start(pid, 2)
        s.vault.lock()
        for n in range(1, 4):
            await s.tasks.tick(time.time() + 700 * n)
        assert len(seen['messages']) == 1 and 'unlock' in s.sender.job_view(pid)['message']
        s.vault.unlock(PASSWORD)
        await s.tasks.tick(time.time() + 5000)
    run(go())
    assert len(seen['messages']) == 2


def test_sending_without_a_credential_says_where_to_add_one_and_leaves_no_batch_behind(s, pid):
    set_up_person(s.gateway, pid, dict(PROFILE, email='avery@gmail.com'))
    s.gateway.call_tool(pid, 'fdb_write_letters', {'limit': 2})
    with pytest.raises(Problem, match='Settings'):
        run(s.sender.start(pid, 2))
    assert s.sender.job_view(pid) is None and len(s.gateway.outbox(pid)) == 2


def test_stopping_a_batch_leaves_the_rest_in_the_outbox(s, pid, monkeypatch):
    ready(s, pid, letters=3)
    stand_in_smtp(monkeypatch, {})

    async def go():
        await s.sender.start(pid, 3)
        return await s.sender.cancel(pid)
    job = run(go())
    assert job['state'] == 'stopped' and job['sent'] == 1 and len(s.gateway.outbox(pid)) == 2


# --- backing off ---------------------------------------------------------------------------------------------------

def slow_down(code=421, text=b'4.7.0 Try again later, closing connection.'):
    def refuse(message):
        raise smtplib.SMTPDataError(code, text)
    return refuse


def test_a_throttle_signal_stops_pauses_halves_and_raises_a_needs_you_item(s, pid, monkeypatch):
    box = ready(s, pid, letters=3)
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen, on_send=slow_down())
    now = int(time.time())

    async def go():
        return await s.sender.start(pid, 3, at=now)
    result = run(go())
    assert result['sent'] == [] and 'messages' not in seen and result['job']['state'] == 'stopped'
    assert len(s.gateway.outbox(pid)) == 3, 'the refused letter stays in the outbox, unrecorded as sent'
    assert sends(s, pid) == []
    state = s.pacing.state(pid, box)
    assert state['paused_until'] == now + 48 * 3600 and state['reduced_until'] == now + 7 * DAY and '421' in state['pause_reason']
    assert s.pacing.check(pid, box, now + 3600)['reason'] == 'paused'
    assert s.pacing.check(pid, box, now + 49 * 3600)['ok'] is True
    assert s.pacing.figures(pid, box, now + 3 * DAY)['effective']['day'] == 20 and s.pacing.figures(pid, box, now + 3 * DAY)['reduced']
    assert s.pacing.figures(pid, box, now + 8 * DAY)['effective']['day'] == 40
    item = next(a for a in s.pacing.alerts(pid, box) if a['kind'] == 'throttled')
    assert item['link']['url'] == 'https://support.google.com/mail/answer/81126' and 'Gmail' in item['title'] and item['until'] == now + 48 * 3600
    assert any(a['kind'] == 'throttled' for a in s.sender.status(pid)['alerts'])


@pytest.mark.parametrize(('provider', 'answer'), [
    ('outlook', '550 5.7.520 Access denied, OutboundSpamException'), ('gmail', '421 4.7.0 try later'), ('yahoo', '554 5.7.9 message not accepted for policy reasons: spam'),
    ('gmail', '452 5.4.5 Daily sending quota exceeded'),
])
def test_the_catalogues_throttle_signals_are_recognised(provider, answer):
    assert mailboxes.throttled(provider, answer)
    assert not mailboxes.throttled(provider, '550 5.1.1 The email account that you tried to reach does not exist')


def test_a_refusal_of_the_recipient_that_means_slow_down_is_not_a_bounce(s, pid, monkeypatch):
    ready(s, pid, letters=1)
    stand_in_smtp(monkeypatch, {}, on_send=lambda m: (_ for _ in ()).throw(smtplib.SMTPRecipientsRefused({'privacy@broker1.example.com': (452, b'4.7.1 too many recipients, slow down')})))
    result = run(s.sender.start(pid, 1))
    assert result['job']['state'] == 'stopped' and s.pacing.state(pid, 'avery@gmail.com')['paused_until']
    assert all(r['state'] == 'draft' for r in s.gateway.state(pid)['requests'].values()), 'nothing was recorded as bounced'


def test_a_dead_address_is_still_a_bounce_and_the_batch_goes_on(s, pid, monkeypatch):
    ready(s, pid, letters=2)
    stand_in_smtp(monkeypatch, {}, on_send=lambda m: (_ for _ in ()).throw(smtplib.SMTPRecipientsRefused({'x@example.com': (550, b'5.1.1 no such user')})))
    result = run(s.sender.start(pid, 2))
    assert result['job']['state'] == 'running' and result['job']['sent'] == 1 and s.pacing.state(pid, 'avery@gmail.com')['paused_until'] is None


def test_a_sign_in_refused_right_after_letters_went_out_counts_as_a_throttle(s, pid, monkeypatch):
    box = ready(s, pid, letters=2)
    sent_before = [0]

    def refuse_after_one(message):
        if sent_before[0]:
            raise smtplib.SMTPAuthenticationError(535, b'5.7.8 Username and Password not accepted')
        sent_before[0] = 1
    stand_in_smtp(monkeypatch, {}, on_send=refuse_after_one)
    run(s.sender.start(pid, 2))
    assert s.pacing.state(pid, box)['paused_until'] is None

    async def second():
        s.db.execute('UPDATE mailbox_state SET next_send_at = 0')

        def login_fails():
            raise smtplib.SMTPAuthenticationError(535, b'5.7.8 Username and Password not accepted')
        stand_in_smtp(monkeypatch, {}, on_login=login_fails)
        await s.tasks.tick(time.time() + 700)
    run(second())
    assert s.pacing.state(pid, box)['paused_until'], 'it worked a moment ago and now the sign-in is refused: the provider is pushing back'


def test_a_wrong_password_from_the_start_is_not_a_throttle(s, pid, monkeypatch):
    box = ready(s, pid, letters=1)

    def login_fails():
        raise smtplib.SMTPAuthenticationError(535, b'5.7.8 Username and Password not accepted')
    stand_in_smtp(monkeypatch, {}, on_login=login_fails)
    result = run(s.sender.start(pid, 1))
    assert result['job']['state'] == 'stopped' and 'password' in result['job']['message'] and s.pacing.state(pid, box)['paused_until'] is None


# --- Microsoft asking for a fresh sign-in ---------------------------------------------------------------------------

def test_signing_in_again_pauses_automatic_sending_and_raises_a_needs_you_item(s, pid, monkeypatch):
    box = ready(s, pid, address=at('outlook.com'), letters=2)
    s.db.set_setting('mail:' + pid, {'method': 'oauth_microsoft', 'provider': 'outlook'})
    s.db.set_setting('mailauth:' + pid, {'status': 'sign_in_again'})
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    verdict = s.pacing.check(pid, box)
    assert verdict['ok'] is False and verdict['reason'] == 'sign_in'
    alert = s.pacing.alerts(pid, box)[0]
    assert alert['kind'] == 'sign_in_again' and alert['link']['url'] == f'#/p/{pid}/settings/mailbox'
    assert s.sender.status(pid)['sign_in_again'] is True
    run(s.sender.start(pid, 2))
    assert 'messages' not in seen and s.sender.job_view(pid)['state'] == 'running', 'the batch waits; it is not lost'
    s.db.set_setting('mailauth:' + pid, {'status': 'connected'})
    assert s.pacing.alerts(pid, box) == [] and s.pacing.check(pid, box)['ok'] is True


# --- letters by hand -----------------------------------------------------------------------------------------------

def test_letters_marked_sent_by_hand_count_and_past_the_cap_ask_for_confirmation(s, pid):
    box = ready(s, pid, letters=4)
    s.pacing.save_limits(pid, box, {'day': 2, 'week': 10})
    refs = [item['ref'] for item in s.gateway.outbox(pid)]

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        await s.sender.mark_sent(pid, refs[0])
        await s.sender.mark_sent(pid, refs[1])
        with pytest.raises(Problem) as caught:
            await s.sender.mark_sent(pid, refs[2])
        return caught.value
    problem = run(go())
    assert problem.status == 409 and 'Gmail may block your mailbox if you send more today' in problem.message
    assert [r['how'] for r in sends(s, pid)] == ['manual', 'manual'] and len(s.gateway.outbox(pid)) == 2, 'nothing was recorded without the confirmation'
    run(s.sender.mark_sent(pid, refs[2], confirm=True))
    assert [r['how'] for r in sends(s, pid)] == ['manual'] * 3 and s.pacing.counts(pid, box)['day'] == 3
    assert s.pacing.state(pid, box)['first_used_at'] and s.pacing.state(pid, box)['next_send_at'] is None


def test_marking_a_form_or_something_not_in_the_outbox_counts_nothing(s, pid):
    ready(s, pid, letters=1)
    run(s.sender.mark_sent(pid, 'req-00000000'))
    assert sends(s, pid) == []


def test_the_route_takes_the_explicit_confirm_over_cap_flag(s, pid):
    box = ready(s, pid, letters=2)
    s.pacing.save_limits(pid, box, {'day': 1, 'week': 10})
    refs = [item['ref'] for item in s.gateway.outbox(pid)]
    with TestClient(create_app(s.settings, services=s, start_background=False)) as client:
        assert client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
        base = f'/api/p/{pid}/outbox/mark-sent'
        assert client.post(base, json={'refs': refs[0]}, headers=H).status_code == 200, 'the first is within the cap'
        refused = client.post(base, json={'refs': refs[1]}, headers=H)
        assert refused.status_code == 409 and 'Gmail' in refused.json()['error']
        assert client.post(base, json={'refs': refs[1], 'confirm_over_cap': True}, headers=H).status_code == 200
        pace = client.get(f'/api/p/{pid}/outbox', headers=H).json()['pace']
        assert pace['sent_day'] == 2 and pace['cap_day'] == 1 and pace['over_cap'] is True
        assert client.get(f'/api/p/{pid}/overview').json()['pace']['sent_day'] == 2


# --- letters are not altered, and a report is not a letter to a broker ------------------------------------------------

def test_two_letters_under_the_same_law_differ_only_in_what_the_core_puts_there(s, pid, monkeypatch):
    ready(s, pid, letters=2)
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    state = s.gateway.state(pid)
    first, second = sorted(state['requests'].values(), key=lambda r: r['ref'])
    assert first['law'] == second['law']

    def plain(request):
        broker = state['brokers'][request['broker']]
        text = request['subject'] + '\n' + request['body']
        for value, mark in ((broker['name'], '<broker>'), (request['ref'], '<ref>')):
            text = text.replace(value, mark)
        return text
    assert plain(first) == plain(second), 'only the broker\'s name and the reference differ'
    run(s.sender.start(pid, 2))
    sent = seen['messages'][0]
    request = next(r for r in (first, second) if r['ref'] in sent['Subject'])
    assert sent.get_content().strip() == request['body'].strip() and sent['Subject'] == request['subject'], 'what is sent is what was written'


def test_the_monthly_report_does_not_count_against_the_caps_and_waits_while_paused(db, people, vault, monkeypatch):
    from helpers import make_gateway

    from brokerbane.reports import Reports
    people.ensure_one('Avery')
    gateway = make_gateway(db, people, vault)
    avery = people.first().id
    set_up_person(gateway, avery, dict(PROFILE, email=at('proton.me')))
    db.set_setting('mail:' + avery, {'provider': 'proton', 'method': 'token'})
    vault.set('mail_token:' + avery, 'smtp-token-for-test')  # no app password anywhere: only a token
    people.update_preferences(avery, report_email=True)
    ref = gateway.call_tool(avery, 'fdb_write_letters', {'limit': 1})['letters'][0]['ref']
    gateway.call_tool(avery, 'fdb_mark_sent', {'refs': ref})
    db.execute('UPDATE request_events SET at = ?', (int(time.mktime((2026, 11, 15, 0, 0, 0, 0, 0, 0))),))
    reports = Reports(db, gateway)
    reports.build(avery, '2026-11', now=time.mktime((2026, 12, 2, 9, 0, 0, 0, 0, 0)))
    gateway.pacing.throttle(avery, at('proton.me'), '421 slow down')
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    assert reports.email(avery, '2026-11') is False and 'messages' not in seen, 'paused: the provider told us to slow down'
    gateway.pacing.lift_pause(avery, at('proton.me'))
    assert reports.email(avery, '2026-11') is True and [m['To'] for m in seen['messages']] == [at('proton.me')]
    assert db.all('SELECT * FROM send_log') == [], 'a report to oneself is not a letter to a broker'


# --- the sub-address -----------------------------------------------------------------------------------------------

def test_the_reply_to_sub_address_only_where_the_provider_allows_it_and_the_person_turned_it_on(s, pid, monkeypatch):
    ready(s, pid, address='alex@example.com', letters=3)
    s.db.set_setting('mail:' + pid, {'provider': 'gmail'})  # a custom domain hosted by Gmail
    seen: dict = {}
    stand_in_smtp(monkeypatch, seen)
    run(s.sender.start(pid, 1))
    assert seen['messages'][0]['Reply-To'] is None, 'off until the person turns it on'
    s.inbox.save(pid, {'plus': True})
    s.db.execute('UPDATE mailbox_state SET next_send_at = 0')
    run(s.sender.start(pid, 1))
    assert seen['messages'][1]['Reply-To'] == 'alex+brokerbane@example.com'
    s.db.set_setting('mail:' + pid, {'provider': 'yahoo'})  # even if it was left on, a provider that does not deliver it gets none
    s.db.execute('UPDATE mailbox_state SET next_send_at = 0')
    run(s.sender.start(pid, 1))
    assert len(seen['messages']) == 3 and seen['messages'][2]['Reply-To'] is None


def test_turning_the_sub_address_on_is_refused_for_a_provider_without_it(s, pid):
    ready(s, pid, address=at('yahoo.com'))
    with pytest.raises(Problem, match='does not deliver'):
        s.inbox.save(pid, {'plus': True})
