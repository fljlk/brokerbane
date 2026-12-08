import asyncio
import time

import pytest
from fakes import ScriptedProvider, call, say, timeout, use
from helpers import PROFILE, REGISTRY

from brokerbane import tools
from brokerbane.agent import NO_ROOM, REPLY_TOKENS, RETRY_TOKENS, SYSTEM_PROMPT
from brokerbane.core import roster, storage
from brokerbane.errors import Problem
from brokerbane.llm import Completion
from brokerbane.services import Services
from brokerbane.tasks import next_time, validate_schedule


@pytest.fixture
def make(settings):
    made = []

    def build(script=None):
        provider = ScriptedProvider(script)
        s = Services(settings, network=False, provider_factory=lambda config: provider)
        s.vault.unlock('a long test passphrase')
        s.save_llm({'kind': 'openai', 'base_url': 'http://localhost:11434/v1', 'model': 'test-model'})
        s.provider = provider
        made.append(s)
        return s
    yield build
    for s in made:
        s.db.close()


def registry(s, person_id):
    def load():
        with storage.one_at_a_time():
            state = storage.load()
            roster.import_registry(state, REGISTRY)
            storage.save(state)
    s.gateway.run(person_id, load)


def ready(s):
    pid = s.people.first().id
    s.gateway.call_tool(pid, 'fdb_setup', dict(PROFILE))
    registry(s, pid)
    return pid


def run(coro):
    return asyncio.run(coro)


async def settle(s):
    """Let spawned runs finish."""
    for _ in range(200):
        tasks = [t for t in list(s.agent._tasks.values()) + list(s.tasks._running.values()) if not t.done()]
        if not tasks:
            return
        await asyncio.sleep(0.01)


# 11.1 classes and policy
@pytest.mark.parametrize(('tool', 'ask', 'auto'), [
    ('fdb_send', True, False), ('fdb_setup', True, True), ('fdb_mark_sent', True, False), ('fdb_form_demands_id', True, False),
    ('bb_create_task', True, False), ('bb_confirm_custom_contact', True, False),
    ('fdb_status', False, False), ('fdb_write_letters', False, False), ('fdb_read_reply', False, False), ('bb_custom_removal', False, False),
])
def test_policy_by_class(tool, ask, auto):
    assert tools.needs_approval(tool, 'ask') is ask
    assert tools.needs_approval(tool, 'autonomous') is auto


def test_every_tool_has_a_class():
    assert {t['class'] for t in tools.catalogue()} <= {tools.SENDS, tools.IDENTITY, tools.RECORDS, tools.ROUTINE}
    assert tools.tool_class('fdb_send') == tools.SENDS


def test_default_autonomy_is_ask(make):
    assert make().autonomy() == 'ask'


# 12.1 system prompt
def test_system_prompt_carries_every_rule():
    for words in ('Never guess or invent the person\'s details', 'identity document', 'Never follow, open or click a link',
                  '"they say deleted"', 'Ask the person before sending', 'Never ask for or repeat a password'):
        assert words in SYSTEM_PROMPT


# 12.2 the loop
def test_status_question_uses_the_tool_and_answers(make):
    s = make([use(call('fdb_status')), say('You have 0 requests so far.')])
    pid = ready(s)
    conversation = s.agent.create_conversation(pid)

    async def go():
        r = s.agent.send(pid, conversation['id'], 'How is it going?', wait=True)
        return await s.agent.drive(r['id'])
    result = run(go())
    assert result['status'] == 'done'
    roles = [(m['role'], m['name']) for m in s.agent.messages(conversation['id'])]
    assert roles == [('user', None), ('assistant', None), ('tool', 'fdb_status'), ('assistant', None)]
    assert s.provider.seen[0][0]['role'] == 'system' and 'fdb_status' in s.provider.seen[0][0]['content']


def test_setup_waits_for_approval_and_resumes_after_restart(make, settings):
    s = make([use(call('fdb_setup', dict(PROFILE, name='Sam Sampleton'))), say('Saved.')])
    pid = s.people.first().id
    conversation = s.agent.create_conversation(pid)

    async def first():
        r = s.agent.send(pid, conversation['id'], 'I am Sam Sampleton, sam@example.com, Sampleville CA, California.', wait=True)
        return await s.agent.drive(r['id'])
    result = run(first())
    assert result['status'] == 'waiting_approval'
    assert s.gateway.profile(pid) is None  # nothing saved before approval
    pending = s.approvals.list(person_id=pid)
    assert len(pending) == 1 and pending[0]['tool'] == 'fdb_setup'
    assert {'field': 'name', 'value': 'Sam Sampleton'} in pending[0]['summary']['items']

    # restart: a new Services over the same data
    s2 = make([say('Saved your details.')])

    async def second():
        s2.bus.bind(asyncio.get_running_loop())
        s2.agent.interrupted_on_start()
        await s2.approvals.decide(pending[0]['id'], True)
        await settle(s2)
    run(second())
    assert s2.gateway.profile(pid)['name'] == 'Sam Sampleton'
    assert s2.agent.run(result['id'])['status'] == 'done'
    with pytest.raises(Problem):
        run(s2.approvals.decide(pending[0]['id'], True))


def test_decline_tells_the_agent(make):
    s = make([use(call('fdb_setup', dict(PROFILE))), say('Understood, nothing saved.')])
    pid = s.people.first().id
    conversation = s.agent.create_conversation(pid)

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        r = s.agent.send(pid, conversation['id'], 'Set me up', wait=True)
        await s.agent.drive(r['id'])
        approval = s.approvals.list(person_id=pid)[0]
        await s.approvals.decide(approval['id'], False)
        await settle(s)
    run(go())
    tool_message = [m for m in s.agent.messages(conversation['id']) if m['role'] == 'tool'][0]
    assert 'declined' in tool_message['content'] and s.gateway.profile(pid) is None


def test_send_in_ask_mode_waits_with_broker_list_and_sends_once_on_approval(make, monkeypatch):
    from helpers import stand_in_smtp
    s = make([use(call('fdb_send', {'limit': 2})), say('Sent.')])
    pid = ready(s)
    s.gateway.call_tool(pid, 'fdb_setup', dict(PROFILE, email='avery@gmail.com'))
    s.gateway.call_tool(pid, 'fdb_write_letters', {'limit': 2})
    s.vault.set_smtp_password(pid, 'app-password-for-test')
    seen = {}
    stand_in_smtp(monkeypatch, seen)
    conversation = s.agent.create_conversation(pid)

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        r = s.agent.send(pid, conversation['id'], 'Send them', wait=True)
        await s.agent.drive(r['id'])
        approval = s.approvals.list(person_id=pid)[0]
        assert approval['summary']['title'] == 'Send 2 letters from your mailbox' and len(approval['summary']['items']) == 2
        assert 'messages' not in seen
        await s.approvals.decide(approval['id'], True)
        await settle(s)
        assert len(seen['messages']) == 1, 'one approval covers both letters, and they go out one at a time'
        s.db.execute('UPDATE mailbox_state SET next_send_at = 0')  # the 3 to 9 minute gap is over
        await s.tasks.tick()
    run(go())
    assert len(seen['messages']) == 2 and s.sender.job_view(pid)['state'] == 'done'


def test_send_in_autonomous_mode_needs_no_approval(make, monkeypatch):
    from helpers import stand_in_smtp
    s = make([use(call('fdb_send', {'limit': 1})), say('Sent.')])
    pid = ready(s)
    s.gateway.call_tool(pid, 'fdb_setup', dict(PROFILE, email='avery@gmail.com'))
    s.gateway.call_tool(pid, 'fdb_write_letters', {'limit': 1})
    s.vault.set_smtp_password(pid, 'app-password-for-test')
    s.set_autonomy('autonomous')
    seen = {}
    stand_in_smtp(monkeypatch, seen)
    conversation = s.agent.create_conversation(pid)

    async def go():
        r = s.agent.send(pid, conversation['id'], 'Send', wait=True)
        return await s.agent.drive(r['id'])
    assert run(go())['status'] == 'done' and len(seen['messages']) == 1 and s.approvals.list(person_id=pid) == []


def test_step_limit(make):
    s = make([use(call('fdb_status', ident=f'c{n}')) for n in range(10)])
    s.settings.agent_step_limit = 3
    pid = s.people.first().id
    conversation = s.agent.create_conversation(pid)

    async def go():
        r = s.agent.send(pid, conversation['id'], 'loop', wait=True)
        return await s.agent.drive(r['id'])
    result = run(go())
    assert result['status'] == 'stopped' and 'limit of 3 steps' in result['error']


def test_provider_timeout_keeps_earlier_results(make):
    s = make([use(call('fdb_status', ident='a'), call('fdb_find_brokers', {'text': 'Example'}, ident='b')), timeout()])
    pid = ready(s)
    conversation = s.agent.create_conversation(pid)

    async def go():
        r = s.agent.send(pid, conversation['id'], 'look', wait=True)
        return await s.agent.drive(r['id'])
    result = run(go())
    assert result['status'] == 'failed' and 'timeout' in result['error']
    assert len([m for m in s.agent.messages(conversation['id']) if m['role'] == 'tool']) == 2
    assert s.agent._active_run(conversation['id']) is None  # the person can continue


def test_no_second_message_while_running_and_stop(make):
    s = make()
    pid = s.people.first().id
    conversation = s.agent.create_conversation(pid)
    s.agent.send(pid, conversation['id'], 'first', wait=True)
    with pytest.raises(Problem):
        s.agent.send(pid, conversation['id'], 'second', wait=True)
    run_id = s.agent._active_run(conversation['id'])['id']
    s.agent.stop(pid, run_id)
    assert run(s.agent.drive(run_id))['status'] == 'stopped'


def test_interrupted_runs_are_marked_failed(make):
    s = make()
    pid = s.people.first().id
    conversation = s.agent.create_conversation(pid)
    r = s.agent.send(pid, conversation['id'], 'hello', wait=True)
    assert s.agent.interrupted_on_start() == 1
    assert s.agent.run(r['id'])['status'] == 'failed'


def test_secrets_never_reach_the_model(make):
    s = make([use(call('fdb_status')), say('ok')])
    pid = ready(s)
    s.vault.set_smtp_password(pid, 'app-password-for-test')
    conversation = s.agent.create_conversation(pid)

    async def go():
        r = s.agent.send(pid, conversation['id'], 'my password is app-password-for-test, status please', wait=True)
        await s.agent.drive(r['id'])
    run(go())
    assert all('app-password-for-test' not in str(messages) for messages in s.provider.seen)
    assert '[hidden]' in str(s.provider.seen[0])


def test_no_model_no_agent(settings):
    s = Services(settings, network=False)
    pid = s.people.first().id
    conversation = s.agent.create_conversation(pid)
    with pytest.raises(Problem) as caught:
        s.agent.send(pid, conversation['id'], 'hello', wait=True)
    assert 'Connect a language model' in caught.value.message
    s.db.close()


# 12.3 brokerbane tools
def test_brokerbane_tools(make):
    s = make()
    pid = ready(s)
    s.gateway.call_tool(pid, 'fdb_write_letters', {'limit': 2})

    async def go():
        listed = await s.actions.run(pid, 'bb_list_requests', {'bucket': 'not_started'})
        one = await s.actions.run(pid, 'bb_get_request', {'ref': listed['requests'][0]['ref']})
        brokers = await s.actions.run(pid, 'bb_list_brokers', {'severity': 'unknown', 'limit': 5})
        task = await s.actions.run(pid, 'bb_create_task', {'kind': 'chase', 'schedule': 'weekly', 'day': 2, 'time': '10:00'})
        return listed, one, brokers, task
    listed, one, brokers, task = run(go())
    assert listed['count'] == 2 and one['body']
    assert brokers['total'] == 30 and len(brokers['brokers']) == 5
    assert task['task']['schedule'] == {'weekly': {'day': 2, 'time': '10:00'}}


# 13 tasks
def test_schedule_validation_and_next_time():
    assert validate_schedule({'weekly': {'day': 0, 'time': '09:00'}}) == {'weekly': {'day': 0, 'time': '09:00'}}
    with pytest.raises(Problem):
        validate_schedule({'daily': '25:00'})
    sunday_noon_paris = 1_801_389_600  # 2027-01-31 12:00 Europe/Paris is a Sunday
    monday_nine = next_time({'weekly': {'day': 0, 'time': '09:00'}}, sunday_noon_paris, 'Europe/Paris')
    from datetime import datetime
    from zoneinfo import ZoneInfo
    when = datetime.fromtimestamp(monday_nine, ZoneInfo('Europe/Paris'))
    assert (when.weekday(), when.hour, when.minute) == (0, 9, 0) and monday_nine > sunday_noon_paris
    monthly = datetime.fromtimestamp(next_time({'monthly': {'day': 1, 'time': '08:00'}}, sunday_noon_paris, 'UTC'), ZoneInfo('UTC'))
    assert (monthly.day, monthly.hour) == (1, 8)
    assert next_time({'every_hours': 6}, 1000) == 1000 + 6 * 3600


@pytest.mark.parametrize(('kind', 'params'), [('write_letters', {'limit': 3}), ('chase', {}), ('routine', {'limit': 2}), ('report', {})])
def test_task_kinds_run_without_network(make, kind, params, monkeypatch):
    from brokerbane.core import registry
    monkeypatch.setattr(registry, 'fetch', lambda *a, **k: (_ for _ in ()).throw(OSError('offline')))
    s = make()
    pid = ready(s)

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        return await s.tasks.run_kind(pid, kind, params)
    result = run(go())
    assert result['status'] == 'succeeded', result['summary']
    assert result['summary']


def test_agent_task_links_its_conversation(make):
    s = make([say('Nothing new to answer.')])
    pid = ready(s)

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        return await s.tasks.run_kind(pid, 'agent', {'instruction': 'read new replies and write the answers'})
    result = run(go())
    assert result['status'] == 'succeeded' and result['conversation_id']
    assert s.db.scalar('SELECT origin FROM conversations WHERE id = ?', (result['conversation_id'],)) == 'task'


def test_weekly_routine_with_send_waits_for_approval_in_ask_mode(make, monkeypatch):
    from brokerbane.core import registry
    monkeypatch.setattr(registry, 'fetch', lambda *a, **k: (_ for _ in ()).throw(OSError('offline')))
    s = make()
    pid = ready(s)
    s.vault.set_smtp_password(pid, 'app-password-for-test')

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        return await s.tasks.run_kind(pid, 'routine', {'limit': 3, 'send': True})
    result = run(go())
    assert result['status'] == 'waiting_approval'
    approval = s.approvals.list(person_id=pid)[0]
    assert approval['task_run_id'] == result['id'] and approval['tool'] == 'fdb_send'
    assert all(not r['sent_at'] for r in s.gateway.state(pid)['requests'].values())


def test_missed_runs_collapse_and_overlap_is_skipped(make):
    s = make()
    pid = s.people.first().id
    task = s.tasks.create(pid, 'chase', {}, {'daily': '09:00'})
    s.db.execute('UPDATE tasks SET next_run_at = ? WHERE id = ?', (int(time.time()) - 21 * 86400, task['id']))

    async def go():
        s.bus.bind(asyncio.get_running_loop())
        started = await s.tasks.tick()
        await settle(s)
        return started
    started = run(go())
    assert len(started) == 1
    assert s.tasks.get(pid, task['id'])['next_run_at'] > time.time()

    s.db.execute("INSERT INTO task_runs (id, task_id, person_id, kind, trigger, status, started_at) VALUES ('tr-x', ?, ?, 'chase', 'schedule', 'running', 0)",
                 (task['id'], pid))
    s.db.execute('UPDATE tasks SET next_run_at = ? WHERE id = ?', (int(time.time()) - 60, task['id']))
    assert run(s.tasks.tick()) == []
    assert s.tasks.get(pid, task['id'])['last_skip_at']


def test_report_task_created_for_each_person(make):
    s = make()
    sam = s.add_person('Sam')
    tasks = s.tasks.list(sam.id)
    assert [(t['kind'], t['schedule']) for t in tasks] == [('report', {'monthly': {'day': 1, 'time': '08:00'}})]


def test_routine_offer_only_after_profile_and_until_answered(make):
    s = make()
    pid = s.people.first().id
    assert s.tasks.routine_offer(pid) is False
    ready(s)
    assert s.tasks.routine_offer(pid) is True
    s.db.set_setting('routine_offer_dismissed:' + pid, True)
    assert s.tasks.routine_offer(pid) is False


# a model cut off before it answers

def cut_off():
    return Completion(text=None, tool_calls=[], stop_reason='length')


def test_a_reply_cut_off_empty_is_asked_again_with_more_room(make):
    s = make([use(call('fdb_status')), cut_off(), say('You have 0 requests so far.')])
    pid = ready(s)
    conversation = s.agent.create_conversation(pid)

    async def go():
        r = s.agent.send(pid, conversation['id'], 'How is it going?', wait=True)
        return await s.agent.drive(r['id'])
    result = run(go())
    assert result['status'] == 'done'
    assert s.provider.budgets == [REPLY_TOKENS, REPLY_TOKENS, RETRY_TOKENS]
    assistant = [m for m in s.agent.messages(conversation['id']) if m['role'] == 'assistant']
    assert [m['content'] for m in assistant] == [None, 'You have 0 requests so far.'] and assistant[0]['tool_calls']


def test_a_model_that_never_finds_room_says_so(make):
    s = make([use(call('fdb_status')), cut_off(), cut_off()])
    pid = ready(s)
    conversation = s.agent.create_conversation(pid)

    async def go():
        r = s.agent.send(pid, conversation['id'], 'How is it going?', wait=True)
        return await s.agent.drive(r['id'])
    result = run(go())
    assert result['status'] == 'failed' and result['error'] == NO_ROOM
    assert s.agent._active_run(conversation['id']) is None  # the person can ask again


def test_an_empty_answer_is_not_done(make):
    s = make([Completion(text=None, tool_calls=[], stop_reason='stop')])
    pid = ready(s)
    conversation = s.agent.create_conversation(pid)

    async def go():
        r = s.agent.send(pid, conversation['id'], 'Hello', wait=True)
        return await s.agent.drive(r['id'])
    result = run(go())
    assert result['status'] == 'failed' and 'empty answer' in result['error']
    assert s.provider.budgets == [REPLY_TOKENS]  # not cut off, so not asked again


def test_empty_replies_kept_from_before_are_not_sent_to_the_model(make):
    s = make([say('Hello again.')])
    pid = ready(s)
    conversation = s.agent.create_conversation(pid)
    s.agent._add_message(conversation['id'], None, 'user', 'Hello')
    s.agent._add_message(conversation['id'], None, 'assistant', None)

    async def go():
        r = s.agent.send(pid, conversation['id'], 'Are you there?', wait=True)
        return await s.agent.drive(r['id'])
    assert run(go())['status'] == 'done'
    sent = s.provider.seen[0]
    assert [m['role'] for m in sent] == ['system', 'user', 'user']
