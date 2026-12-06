"""Inbox tracking: only the chosen folders, read-only, a forwarding mailbox, the filter guidance and the scheduled check."""
import asyncio
import time

import pytest
from fakes import FakeImap, raw_mail
from fastapi.testclient import TestClient
from helpers import PROFILE, set_up_person

from brokerbane.app import create_app
from brokerbane.core import inbound
from brokerbane.errors import Problem
from brokerbane.inbox import filter_guidance
from brokerbane.services import Services

H = {'X-Brokerbane': '1'}
PASSWORD = 'correct horse battery staple'
SECRET = 'app-password-for-test'
FORWARD = 'forward-box-secret-1'


def at(domain, name='avery'):
    return name + '@' + domain


@pytest.fixture
def s(settings):
    services = Services(settings, network=False)
    services.vault.unlock(PASSWORD)
    yield services
    services.db.close()


@pytest.fixture
def pid(s):
    return s.people.first().id


def run(coro):
    return asyncio.run(coro)


def sent_letter(s, pid, match='Example Broker 4'):
    ref = s.gateway.call_tool(pid, 'fdb_write_letters', {'match': match, 'limit': 1})['letters'][0]['ref']
    s.gateway.call_tool(pid, 'fdb_mark_sent', {'refs': ref})
    return ref


def subject_of(s, pid, ref):
    return s.gateway.state(pid)['requests'][ref]['subject']


def state_of(s, pid, ref):
    return s.gateway.state(pid)['requests'][ref]['state']


def ready(s, pid, address='avery@gmail.com'):
    set_up_person(s.gateway, pid, dict(PROFILE, email=address))
    s.vault.set_smtp_password(pid, SECRET)
    ref = sent_letter(s, pid)
    return ref, 'Re: ' + subject_of(s, pid, ref)


def reply_from_the_broker(ident='<one@broker4.example.com>'):
    return lambda subject: raw_mail('Privacy Team <privacy@broker4.example.com>', subject, 'Your personal information has been deleted from our systems.', ident)


def use(monkeypatch, server):
    monkeypatch.setattr(inbound.inbox, '__defaults__', (None, server.connect()))  # the tool's own connect, swapped for the stand-in


# --- only the chosen folders, read-only --------------------------------------------------------------------------------

def test_only_the_default_folder_is_read_and_a_reply_sitting_in_inbox_is_not(s, pid, monkeypatch):
    ref, subject = ready(s, pid)
    server = FakeImap({'INBOX': {b'1': reply_from_the_broker()(subject)}, 'brokerbane': {}})
    use(monkeypatch, server)
    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})
    assert found['new_replies'] == 0 and state_of(s, pid, ref) == 'sent'
    assert server.selected == [('brokerbane', True)], 'INBOX was never opened, and the folder was opened read-only (EXAMINE)'
    assert not any(call[0] == 'fetch' for call in server.calls)


def test_inbox_is_read_only_when_the_person_chooses_it_and_messages_stay_unread(s, pid, monkeypatch):
    ref, subject = ready(s, pid)
    server = FakeImap({'INBOX': {b'1': reply_from_the_broker()(subject)}})
    use(monkeypatch, server)
    s.inbox.save(pid, {'folders': ['INBOX']})
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['new_replies'] == 1 and state_of(s, pid, ref) == 'done'
    assert server.selected == [('INBOX', True)]
    assert {call[1] for call in server.calls if call[0] == 'fetch'} == {'(INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)])', '(BODY.PEEK[])'}, 'peeked at, never marked read'


def test_several_folders_are_each_read_and_a_read_message_is_not_read_twice(s, pid, monkeypatch):
    ref, subject = ready(s, pid)
    other = sent_letter(s, pid, 'Example Broker 5')
    server = FakeImap({'brokerbane': {b'1': reply_from_the_broker()(subject)},
                       'Folders/brokerbane': {b'1': raw_mail('Privacy <privacy@broker5.example.com>', 'Re: ' + subject_of(s, pid, other), 'Your personal information has been deleted from our systems.', '<five@broker5.example.com>')}})
    use(monkeypatch, server)
    s.inbox.save(pid, {'folders': ['brokerbane', 'Folders/brokerbane']})
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['new_replies'] == 2
    assert server.selected == [('brokerbane', True), ('Folders/brokerbane', True)]
    assert state_of(s, pid, ref) == 'done' and state_of(s, pid, other) == 'done'
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['new_replies'] == 0


def test_a_missing_folder_is_reported_and_never_created(s, pid, monkeypatch):
    ref, subject = ready(s, pid)
    server = FakeImap({'INBOX': {b'1': reply_from_the_broker()(subject)}})
    use(monkeypatch, server)
    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})
    assert found['new_replies'] == 0 and found['missing_folders'] == ['brokerbane'] and state_of(s, pid, ref) == 'sent'
    assert 'Create the folder' in found['replies'][0]['meaning'] and 'choose INBOX' in found['replies'][0]['meaning']
    assert [call[0] for call in server.calls] == ['connect', 'login', 'select'], 'it asked for the folder and did nothing else: no search, no fetch, no create'
    s.inbox.record(pid, found)
    assert s.inbox.view(pid)['last']['missing'] == ['brokerbane']


def test_a_folder_name_with_a_space_is_quoted_on_the_wire():
    assert inbound.quote_folder('brokerbane') == 'brokerbane' and inbound.quote_folder('Folders/brokerbane') == 'Folders/brokerbane'
    assert inbound.quote_folder('Broker replies') == '"Broker replies"' and inbound.quote_folder('a"b') == '"a\\"b"'


def test_the_command_line_still_reads_inbox_with_no_context():
    from brokerbane.core import context
    assert context.folders() == ('INBOX',) and context.read_as() is None and context.reply_plus() is False


def test_folder_names_are_checked_when_saved(s, pid):
    ready(s, pid)
    for bad in ('bad\r\nname', 'x' * 120, '"quoted"', 'a;b'):
        with pytest.raises(Problem, match='not a folder name'):
            s.inbox.save(pid, {'folders': [bad]})
    assert s.inbox.save(pid, {'folders': ['inbox', 'brokerbane', 'brokerbane']})['settings']['folders'] == ['INBOX', 'brokerbane']
    assert s.inbox.save(pid, {'folders': []})['settings']['folders'] == ['brokerbane']


# --- a forwarding mailbox ----------------------------------------------------------------------------------------------

def forwarding(s, pid):
    s.inbox.save(pid, {'folders': ['INBOX'], 'forward': {'enabled': True, 'address': 'forwarded@example.net', 'imap_host': 'imap.example.net'}, 'forward_password': FORWARD})


def test_a_reply_a_filter_forwards_counts_and_one_forwarded_by_hand_is_listed_not_applied(s, pid, monkeypatch):
    ref, subject = ready(s, pid)
    other = sent_letter(s, pid, 'Example Broker 5')
    forwarding(s, pid)
    server = FakeImap({'INBOX': {
        b'1': reply_from_the_broker()('Fwd: ' + subject),  # a filter forwarded it: the broker is still the sender
        b'2': raw_mail('Avery Exampleton <avery@gmail.com>', 'Fwd: Re: ' + subject_of(s, pid, other), 'Your personal information has been deleted from our systems.', '<hand@example.com>'),
        b'3': raw_mail('Avery Exampleton <avery@gmail.com>', 'a note to myself', 'nothing to do with a request', '<note@example.com>')}}, password=FORWARD)
    use(monkeypatch, server)
    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})
    kinds = {item['ref']: item['kind'] for item in found['replies']}
    assert kinds == {ref: 'done', other: 'forwarded'}, 'the filter-forwarded reply is applied; the hand-forwarded one only listed'
    assert state_of(s, pid, ref) == 'done' and state_of(s, pid, other) == 'sent'
    assert ('login', 'forwarded@example.net', FORWARD) in server.calls and ('connect', 'imap.example.net') in server.calls, 'signed in to the forwarding mailbox as itself'
    s.inbox.record(pid, found)
    listed = s.inbox.view(pid)['listed']
    assert [(item['ref'], item['kind']) for item in listed] == [(other, 'forwarded')] and 'forwarded this by hand' in listed[0]['meaning']
    assert s.inbox.dismiss(pid, listed[0]['id']) == []


def test_the_forwarding_mailboxs_own_credential_is_all_that_is_held_in_hands_off_mode(s, pid, monkeypatch):
    ref, subject = ready(s, pid)
    forwarding(s, pid)
    s.gateway.set_handsoff(pid, True)
    assert s.vault.names() == ['mail_forward:' + pid], 'the sender\'s password is gone and the forwarding mailbox\'s survives'
    server = FakeImap({'INBOX': {b'1': reply_from_the_broker()('Fwd: ' + subject)}}, password=FORWARD)
    use(monkeypatch, server)
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['new_replies'] == 1 and state_of(s, pid, ref) == 'done'
    assert s.gateway.can_send(pid) is False, 'reading through the forwarding mailbox does not make sending possible'


def test_a_forwarding_mailbox_has_to_be_another_mailbox(s, pid):
    ready(s, pid)
    with pytest.raises(Problem, match='different one'):
        s.inbox.save(pid, {'forward': {'enabled': True, 'address': 'avery@gmail.com'}})
    with pytest.raises(Problem, match='address'):
        s.inbox.save(pid, {'forward': {'enabled': True, 'address': ''}})
    with pytest.raises(Problem, match='email address'):
        s.inbox.save(pid, {'forward': {'enabled': True, 'address': 'not an address'}})


def test_a_removed_person_takes_the_forwarding_secret_and_the_inbox_settings_with_them(s, pid):
    ready(s, pid)
    sam = s.add_person('Sam')
    forwarding(s, pid)
    s.inbox.save(sam.id, {'folders': ['INBOX']})
    s.vault.set('mail_forward:' + sam.id, 'sams-forward-secret-1')
    s.people.remove(sam.id, 'Sam')
    assert s.vault.has('mail_forward:' + pid) and not s.vault.has('mail_forward:' + sam.id)
    assert s.db.get_setting('inbox:' + sam.id) is None


# --- filter guidance ---------------------------------------------------------------------------------------------------

DOMAINS = ['broker1.example.com', 'broker2.example.com']


def test_gmail_gets_a_search_line_with_the_reference_the_sub_address_and_the_domains():
    found = filter_guidance('gmail', 'app_password', 'avery@gmail.com', 'brokerbane', True, DOMAINS)
    assert found['lines'][0]['text'] == 'subject:"[req-" OR deliveredto:' + at('gmail.com', 'avery+brokerbane')
    assert found['domain_lines'][0]['text'] == 'from:(broker1.example.com OR broker2.example.com)'
    assert any('Apply the label' in step and 'brokerbane' in step for step in found['steps']) and found['subaddress'] == at('gmail.com', 'avery+brokerbane')
    plain = filter_guidance('gmail', 'app_password', 'avery@gmail.com', 'brokerbane', False, [])
    assert plain['lines'][0]['text'] == 'subject:"[req-"' and plain['domain_lines'] == [] and plain['subaddress'] is None


def test_a_long_domain_list_is_split_into_lines_a_filter_will_take():
    domains = [f'broker{n}.example.com' for n in range(60)]
    found = filter_guidance('gmail', 'app_password', 'avery@gmail.com', 'brokerbane', False, domains)
    assert len(found['domain_lines']) == 3 and found['domain_lines'][2]['text'].count(' OR ') == 9


@pytest.mark.parametrize(('provider', 'words'), [('outlook', 'Rules'), ('icloud', 'Rules'), ('yahoo', 'Filters'), ('proton', 'Sieve'), ('gmx', 'filters or rules'), (None, 'filters or rules')])
def test_every_provider_gets_steps_written_for_its_own_screens(provider, words):
    found = filter_guidance(provider, 'app_password', 'avery@example.com', 'brokerbane', False, DOMAINS)
    assert found['applicable'] and any(words in step for step in found['steps']) and '[req-' in str(found['lines'])


def test_proton_gets_a_sieve_script_and_a_note_about_bridge_folder_names():
    found = filter_guidance('proton', 'bridge', at('proton.me'), 'brokerbane', True, DOMAINS)
    script = found['lines'][0]['text']
    assert 'fileinto "brokerbane"' in script and 'header :contains "subject" "[req-"' in script and '"broker1.example.com", "broker2.example.com"' in script
    assert any('Folders/brokerbane' in note for note in found['notes'])


def test_tuta_cannot_be_read_so_the_guidance_points_to_forwarding():
    found = filter_guidance('tuta', 'manual', at('tuta.com'), 'brokerbane', False, DOMAINS)
    assert found['applicable'] is False and 'forward' in found['notes'][0]


def test_forwarding_guidance_asks_for_an_automatic_forward_that_keeps_the_sender():
    found = filter_guidance('gmail', 'app_password', 'avery@gmail.com', 'brokerbane', False, DOMAINS, 'forwarded@example.net')
    assert any('Forward it to' in step and 'forwarded@example.net' in step for step in found['steps'])
    assert any('keeps the broker as the sender' in note for note in found['notes']) and any('INBOX' in note for note in found['notes'])


def test_the_domains_are_the_ones_already_written_to(s, pid):
    ready(s, pid)
    s.gateway.call_tool(pid, 'fdb_write_letters', {'match': 'Example Broker 5', 'limit': 1})  # written, not sent: not a domain yet
    assert s.inbox.broker_domains(pid) == ['broker4.example.com']
    assert s.inbox.guidance(pid)['domains'] == ['broker4.example.com']


# --- the scheduled check -----------------------------------------------------------------------------------------------

def test_turning_inbox_tracking_on_schedules_a_check_every_six_hours_and_off_stops_it(s, pid):
    ready(s, pid)
    s.inbox.save(pid, {'on': True})
    task = next(t for t in s.tasks.list(pid) if t['kind'] == 'check_inbox')
    assert task['schedule'] == {'every_hours': 6} and task['enabled'] and task['next_run_at'] > time.time()
    s.inbox.save(pid, {'every_hours': 3})
    assert next(t for t in s.tasks.list(pid) if t['kind'] == 'check_inbox')['schedule'] == {'every_hours': 3}
    assert len([t for t in s.tasks.list(pid) if t['kind'] == 'check_inbox']) == 1
    s.inbox.save(pid, {'on': False})
    assert next(t for t in s.tasks.list(pid) if t['kind'] == 'check_inbox')['enabled'] is False
    with pytest.raises(Problem, match='1 to 168'):
        s.inbox.save(pid, {'every_hours': 0})


def test_the_scheduled_check_reads_replies_and_waits_for_unlock_when_the_vault_is_locked(s, pid, monkeypatch):
    ref, subject = ready(s, pid)
    s.inbox.save(pid, {'on': True})
    server = FakeImap({'brokerbane': {b'1': reply_from_the_broker()(subject)}})
    use(monkeypatch, server)
    task = next(t for t in s.tasks.list(pid) if t['kind'] == 'check_inbox')
    s.vault.lock()

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        waiting = await s.tasks.run_task(pid, task['id'])
        assert waiting['status'] == 'waiting_unlock' and not server.calls and state_of(s, pid, ref) == 'sent'
        s.vault.unlock(PASSWORD)
        await asyncio.sleep(0)
        for _ in range(200):
            await asyncio.sleep(0.01)
            if s.tasks.run_row(waiting['id'])['status'] != 'running':
                break
        return s.tasks.run_row(waiting['id'])
    finished = run(go())
    assert finished['status'] == 'succeeded' and finished['summary'] == '1 new replies read.' and state_of(s, pid, ref) == 'done'


def test_the_summary_says_when_the_folder_is_missing(s, pid, monkeypatch):
    ready(s, pid)
    use(monkeypatch, FakeImap({'INBOX': {}}))
    result = run(s.tasks.run_kind(pid, 'check_inbox', {}))
    assert result['status'] == 'succeeded' and 'Not found in the mailbox: brokerbane' in result['summary']
    assert s.inbox.view(pid)['last']['missing'] == ['brokerbane']


# --- the routes --------------------------------------------------------------------------------------------------------

def test_the_inbox_routes(s, pid, monkeypatch):
    ref, subject = ready(s, pid)
    with TestClient(create_app(s.settings, services=s, start_background=False)) as client:
        assert client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
        base = f'/api/p/{pid}/inbox'
        first = client.get(base).json()
        assert first['settings']['folders'] == ['brokerbane'] and first['settings']['on'] is False and first['mailbox']['provider'] == 'gmail'
        assert first['guidance']['lines'][0]['text'] == 'subject:"[req-"' and first['task'] is None and first['forward_password_stored'] is False
        saved = client.put(base, json={'on': True, 'plus': True, 'folders': ['brokerbane', 'INBOX'], 'every_hours': 4}, headers=H).json()
        assert saved['settings']['plus'] is True and saved['task']['schedule_text'] == 'Every 4 hours' and at('gmail.com', 'avery+brokerbane') in saved['guidance']['lines'][0]['text']
        assert client.put(base, json={'folders': ['bad\nname']}, headers=H).status_code == 400
        assert client.put(base, json={'forward': {'enabled': True, 'address': 'forwarded@example.net', 'imap_host': 'imap.example.net'}, 'forward_password': FORWARD}, headers=H).json()['forward_password_stored'] is True
        assert FORWARD not in str(client.get(base).json()), 'the credential is never shown'
        use(monkeypatch, FakeImap({'INBOX': {b'1': reply_from_the_broker()('Fwd: ' + subject)}}, password=FORWARD))
        run_id = client.post(base + '/check', json={}, headers=H).json()['run_id']
        for _ in range(100):
            row = client.get(f'/api/p/{pid}/runs/{run_id}').json()
            if row['status'] != 'running':
                break
            time.sleep(0.05)
        assert row['status'] == 'succeeded' and row['summary'].startswith('1 new replies read.'), row['summary']
