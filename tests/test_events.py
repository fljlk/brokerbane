import asyncio
import json
import threading

from brokerbane.events import EventBus


def test_events_reach_subscribers_from_any_thread():
    async def go():
        bus = EventBus()
        bus.bind(asyncio.get_running_loop())
        queue = bus.subscribe()
        bus.publish('run', run_id='r1', status='running')
        thread = threading.Thread(target=lambda: bus.publish('approval', approval_id='a1'))
        thread.start()
        thread.join()
        first = await asyncio.wait_for(queue.get(), 1)
        second = await asyncio.wait_for(queue.get(), 1)
        bus.unsubscribe(queue)
        return first, second
    first, second = asyncio.run(go())
    assert first['type'] == 'run' and second['type'] == 'approval'


def test_encoding_is_server_sent_events():
    text = EventBus.encode({'type': 'task_run', 'run_id': 'x'})
    assert text.startswith('event: task_run\ndata: ') and text.endswith('\n\n')
    assert json.loads(text.split('data: ', 1)[1])['run_id'] == 'x'


def test_publish_without_a_loop_is_harmless():
    EventBus().publish('state', person_id='p')
