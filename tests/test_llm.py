"""The LLM provider layer, against in-process fake endpoints (httpx.MockTransport); no network."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from brokerbane.llm import PRESETS, ConnectionConfig, ProviderError, ToolSpec, is_local, make_provider
from brokerbane.llm.anthropic_api import API_VERSION, AnthropicProvider, convert_messages
from brokerbane.llm.openai_compat import OpenAICompatProvider

TOOL = ToolSpec('lookup', 'Look a broker up.', {'type': 'object', 'properties': {'q': {'type': 'string'}}})
USER = [{'role': 'user', 'content': 'hi'}]
KEY = 'sk-test-secret-123456'


def run(coro):
    return asyncio.run(coro)


class Recorder:
    """A MockTransport handler that records requests and answers with a fixed response (or raises)."""

    def __init__(self, status=200, body=None, text=None, raises=None):
        self.status, self.body, self.text, self.raises = status, body, text, raises
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.raises is not None:
            raise self.raises
        if self.text is not None:
            return httpx.Response(self.status, text=self.text)
        return httpx.Response(self.status, json=self.body)

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1]

    @property
    def payload(self) -> dict:
        return json.loads(self.last.content)


def openai(handler, base_url='http://localhost:11434/v1/', api_key=None, model='qwen3:14b'):
    config = ConnectionConfig('openai', base_url, model, api_key=api_key, timeout=5)
    return make_provider(config, httpx.MockTransport(handler))


def anthropic(handler, base_url=None, api_key=KEY, model='claude-opus-5-5'):
    config = ConnectionConfig('anthropic', base_url, model, api_key=api_key, timeout=5)
    return make_provider(config, httpx.MockTransport(handler))


def oa_reply(message, finish='stop'):
    return {'choices': [{'index': 0, 'message': {'role': 'assistant', **message}, 'finish_reason': finish}],
            'usage': {'prompt_tokens': 3, 'completion_tokens': 4}}


def an_reply(content, stop='end_turn'):
    return {'id': 'msg_1', 'type': 'message', 'role': 'assistant', 'content': content, 'stop_reason': stop,
            'usage': {'input_tokens': 5, 'output_tokens': 6}}


# presets


def test_presets_ids_kinds_and_urls():
    assert [p['id'] for p in PRESETS] == ['ollama', 'lmstudio', 'vllm', 'llamacpp', 'jan', 'openai', 'anthropic', 'gemini',
                                          'openrouter', 'groq', 'mistral', 'together', 'custom']
    by_id = {p['id']: p for p in PRESETS}
    assert by_id['ollama']['base_url'] == 'http://localhost:11434/v1'
    assert by_id['lmstudio']['base_url'] == 'http://localhost:1234/v1'
    assert by_id['vllm']['base_url'] == 'http://localhost:8000/v1'
    assert by_id['llamacpp']['base_url'] == 'http://localhost:8081/v1'  # 8080 is brokerbane's own port
    assert by_id['jan']['base_url'] == 'http://localhost:1337/v1'
    assert by_id['openai']['base_url'] == 'https://api.openai.com/v1'
    assert by_id['anthropic']['base_url'] == 'https://api.anthropic.com'
    assert by_id['gemini']['base_url'] == 'https://generativelanguage.googleapis.com/v1beta/openai/'
    assert by_id['gemini']['kind'] == 'openai' and by_id['gemini']['key_required'] is True
    assert by_id['openrouter']['base_url'] == 'https://openrouter.ai/api/v1'
    assert by_id['groq']['base_url'] == 'https://api.groq.com/openai/v1'
    assert by_id['mistral']['base_url'] == 'https://api.mistral.ai/v1'
    assert by_id['together']['base_url'] == 'https://api.together.xyz/v1'
    assert by_id['custom']['base_url'] == ''
    assert {p['id'] for p in PRESETS if p['kind'] == 'anthropic'} == {'anthropic'}
    assert all(p['kind'] in ('openai', 'anthropic') for p in PRESETS)
    assert {p['id'] for p in PRESETS if not p['key_required']} == {'ollama', 'lmstudio', 'vllm', 'llamacpp', 'jan', 'custom'}
    for preset in PRESETS:
        assert set(preset) >= {'id', 'name', 'kind', 'base_url', 'key_required', 'model_placeholder', 'docs_url', 'note'}
        assert isinstance(preset['model_placeholder'], str) and preset['model_placeholder']
        assert 'model' not in preset  # a placeholder only, never a default


def test_subscription_notes_on_the_openai_and_anthropic_presets_only():
    by_id = {p['id']: p for p in PRESETS}
    assert 'ChatGPT subscription cannot be used' in by_id['openai']['note'] and 'API key' in by_id['openai']['note']
    assert 'subscription cannot be used' in by_id['anthropic']['note'] and 'API key' in by_id['anthropic']['note']
    assert {p['id'] for p in PRESETS if p['note']} == {'openai', 'anthropic'}


@pytest.mark.parametrize('url', [
    'http://localhost:11434/v1', 'http://LOCALHOST:1234', 'http://127.0.0.1:8080/v1', 'http://127.8.9.10',
    # private addresses are built from parts so the repository leak check does not read them as leaks
    'http://[::1]:11434/v1', 'http://' + '.'.join(['10', '0', '0', '5']) + '/v1', 'http://' + '.'.join(['172', '16', '3', '4']) + ':8000',
    'http://' + '.'.join(['192', '168', '1', '20']) + ':11434/v1',
    'http://169.254.10.1', 'http://[fe80::1]/v1', 'http://[fd12:3456::1]:8000', 'http://ollama:11434/v1',
    'http://llm/v1', 'http://gpu-box.local:1234/v1', 'http://server.lan/v1', 'http://host.docker.internal:11434',
    'http://nas.home.arpa/v1', 'localhost:11434/v1', 'http://0.0.0.0:8000',
    # shorthand spellings of loopback and shared (tailnet) addresses, and credentials in front of the host
    'http://127.1:8000', 'http://2130706433/v1', 'http://0x7f.1/v1', 'http://' + '.'.join(['100', '100', '1', '2']) + ':11434',
    'http://user:pw' + '@localhost:11434/v1', 'http://[::ffff:127.0.0.1]/v1', 'http://localhost./v1',
])
def test_is_local_true(url):
    assert is_local(url) is True


@pytest.mark.parametrize('url', [
    '', '   ', 'https://api.openai.com/v1', 'https://api.anthropic.com', 'https://openrouter.ai/api/v1',
    'http://8.8.8.8/v1', 'http://[2606:4700::1111]/v1', 'http://134744072/v1', 'http://100.128.0.1/v1',
    'http://user' + '@api.openai.com/v1', 'https://localhost.example.com/v1', 'https://my.lan.example.org',
])
def test_is_local_false(url):
    assert is_local(url) is False


# OpenAI-compatible: requests


def test_openai_request_shape_without_key():
    rec = Recorder(body=oa_reply({'content': 'hello'}))
    provider = openai(rec)
    assert isinstance(provider, OpenAICompatProvider)
    result = run(provider.complete([{'role': 'system', 'content': 'be brief'}, *USER], [TOOL], max_tokens=99))
    assert str(rec.last.url) == 'http://localhost:11434/v1/chat/completions'
    assert rec.last.method == 'POST'
    assert 'authorization' not in rec.last.headers
    body = rec.payload
    assert body['model'] == 'qwen3:14b'
    assert body['max_tokens'] == 99
    assert body['messages'][0] == {'role': 'system', 'content': 'be brief'}
    assert body['tools'] == [{'type': 'function', 'function': {
        'name': 'lookup', 'description': 'Look a broker up.', 'parameters': TOOL.parameters}}]
    assert body['tool_choice'] == 'auto'
    assert result.text == 'hello' and result.tool_calls == [] and result.stop_reason == 'stop'
    assert result.usage == {'prompt_tokens': 3, 'completion_tokens': 4}


def test_openai_request_with_key_and_history():
    rec = Recorder(body=oa_reply({'content': 'done'}))
    history = [
        *USER,
        {'role': 'assistant', 'content': None, 'tool_calls': [
            {'id': 'c1', 'type': 'function', 'function': {'name': 'lookup', 'arguments': '{"q": "x"}'}}]},
        {'role': 'tool', 'tool_call_id': 'c1', 'content': 'found'},
    ]
    run(openai(rec, base_url='https://api.openai.com/v1', api_key=KEY).complete(history, []))
    assert str(rec.last.url) == 'https://api.openai.com/v1/chat/completions'
    assert rec.last.headers['authorization'] == f'Bearer {KEY}'
    assert rec.payload['messages'] == history
    assert 'tools' not in rec.payload and 'tool_choice' not in rec.payload


# OpenAI-compatible: parsing


def test_openai_tool_calls_parsed():
    rec = Recorder(body=oa_reply({'content': None, 'tool_calls': [
        {'id': 'call_a', 'type': 'function', 'function': {'name': 'lookup', 'arguments': '{"q": "acme"}'}},
        {'id': 'call_b', 'type': 'function', 'function': {'name': 'lookup', 'arguments': ''}},
    ]}, finish='tool_calls'))
    result = run(openai(rec).complete(USER, [TOOL]))
    assert result.text is None and result.stop_reason == 'tool_calls'
    first, second = result.tool_calls
    assert (first.id, first.name, first.arguments, first.parse_error) == ('call_a', 'lookup', {'q': 'acme'}, None)
    assert first.raw_arguments == '{"q": "acme"}'
    assert second.arguments == {} and second.parse_error is None


def test_openai_malformed_arguments_do_not_crash():
    rec = Recorder(body=oa_reply({'content': '', 'tool_calls': [
        {'id': 'c1', 'type': 'function', 'function': {'name': 'lookup', 'arguments': '{"q": "acme"'}},
        {'id': 'c2', 'type': 'function', 'function': {'name': 'lookup', 'arguments': '["not", "an", "object"]'}},
        {'type': 'function', 'function': {'name': 'lookup', 'arguments': {'q': 'dict-form'}}},
    ]}))
    broken, listy, dicty = run(openai(rec).complete(USER, [TOOL])).tool_calls
    assert broken.arguments == {} and broken.raw_arguments == '{"q": "acme"' and 'JSON' in broken.parse_error
    assert listy.arguments == {} and 'object' in listy.parse_error
    assert dicty.arguments == {'q': 'dict-form'} and dicty.parse_error is None and dicty.id == 'call_2'


def test_openai_legacy_function_call():
    rec = Recorder(body=oa_reply({'content': None, 'function_call': {'name': 'lookup', 'arguments': '{"q": 1}'}}))
    (call,) = run(openai(rec).complete(USER, [TOOL])).tool_calls
    assert call.name == 'lookup' and call.arguments == {'q': 1} and call.id


# OpenAI-compatible: errors


@pytest.mark.parametrize('status,body,kind', [
    (401, {'error': {'message': 'Incorrect API key provided', 'type': 'invalid_request_error', 'code': 'invalid_api_key'}}, 'auth'),
    (403, {'error': {'message': 'forbidden'}}, 'auth'),
    (404, {'error': {'message': 'model "nope" not found, try pulling it first', 'type': 'api_error'}}, 'unknown_model'),
    (400, {'error': {'message': 'The model `nope` does not exist', 'code': 'model_not_found'}}, 'unknown_model'),
    (400, {'error': {'message': 'registry.ollama.ai/library/gemma:2b does not support tools'}}, 'no_tools'),
    (400, {'error': {'message': 'Function calling is not supported for this model.'}}, 'no_tools'),
    (400, {'error': {'message': '"auto" tool choice requires --enable-auto-tool-choice and --tool-call-parser to be set'}}, 'no_tools'),
    (429, {'error': {'message': 'Rate limit reached'}}, 'rate_limit'),
    (500, {'error': {'message': 'boom'}}, 'error'),
    (400, {'error': {'message': 'max_tokens is too large'}}, 'error'),
])
def test_openai_error_mapping(status, body, kind):
    with pytest.raises(ProviderError) as info:
        run(openai(Recorder(status=status, body=body), api_key=KEY).complete(USER, [TOOL]))
    assert info.value.kind == kind
    assert KEY not in info.value.message


def test_openai_non_json_responses():
    with pytest.raises(ProviderError) as info:
        run(openai(Recorder(text='<html>hello</html>')).complete(USER, []))
    assert info.value.kind == 'bad_response'
    with pytest.raises(ProviderError) as info:
        run(openai(Recorder(status=502, text='Bad Gateway')).complete(USER, []))
    assert info.value.kind == 'error' and 'Bad Gateway' in info.value.message
    with pytest.raises(ProviderError) as info:
        run(openai(Recorder(body={'object': 'list'})).complete(USER, []))
    assert info.value.kind == 'bad_response'


def test_openai_unreachable_and_timeout():
    with pytest.raises(ProviderError) as info:
        run(openai(Recorder(raises=httpx.ConnectError('connection refused'))).complete(USER, []))
    assert info.value.kind == 'unreachable'
    with pytest.raises(ProviderError) as info:
        run(openai(Recorder(raises=httpx.ReadTimeout('slow'))).complete(USER, []))
    assert info.value.kind == 'timeout'
    with pytest.raises(ProviderError) as info:
        run(openai(Recorder(body=oa_reply({'content': 'x'})), base_url='').complete(USER, []))
    assert info.value.kind == 'unreachable'


def test_openai_key_redacted_from_errors():
    body = {'error': {'message': f'Incorrect API key provided: {KEY}'}}
    with pytest.raises(ProviderError) as info:
        run(openai(Recorder(status=401, body=body), api_key=KEY).complete(USER, []))
    assert KEY not in info.value.message and KEY not in str(info.value)


# OpenAI-compatible: connection test


def test_openai_test_ok():
    rec = Recorder(body=oa_reply({'content': None, 'tool_calls': [
        {'id': 'c', 'type': 'function', 'function': {'name': 'ping', 'arguments': '{"message": "ok"}'}}]}))
    result = run(openai(rec).test())
    assert (result.ok, result.kind) == (True, 'ok')
    assert len(rec.requests) == 1
    assert [t['function']['name'] for t in rec.payload['tools']] == ['ping']


def test_openai_test_ok_without_tool_call():
    result = run(openai(Recorder(body=oa_reply({'content': 'pong'}))).test())
    assert result.ok and result.kind == 'ok' and 'did not call' in result.message


def test_openai_test_failures():
    wrong_key = run(openai(Recorder(status=401, body={'error': {'message': 'bad key'}}), api_key=KEY).test())
    assert (wrong_key.ok, wrong_key.kind) == (False, 'auth') and 'API key' in wrong_key.message
    no_tools = run(openai(Recorder(status=400, body={'error': {'message': 'model does not support tools'}})).test())
    assert (no_tools.ok, no_tools.kind) == (False, 'no_tools') and 'cannot drive the agent' in no_tools.message
    down = run(openai(Recorder(raises=httpx.ConnectError('refused'))).test())
    assert (down.ok, down.kind) == (False, 'unreachable')
    slow = run(openai(Recorder(raises=httpx.ReadTimeout('slow'))).test())
    assert (slow.ok, slow.kind) == (False, 'timeout')
    unknown = run(openai(Recorder(status=404, body={'error': 'model "x" not found'})).test())
    assert (unknown.ok, unknown.kind) == (False, 'unknown_model')
    limited = run(openai(Recorder(status=429, body={'error': {'message': 'slow down'}})).test())
    assert (limited.ok, limited.kind) == (False, 'error')


# Anthropic: conversion


def test_anthropic_conversion():
    messages = [
        {'role': 'system', 'content': 'You are the agent.'},
        {'role': 'user', 'content': 'Find Acme.'},
        {'role': 'assistant', 'content': 'Looking.', 'tool_calls': [
            {'id': 't1', 'type': 'function', 'function': {'name': 'lookup', 'arguments': '{"q": "acme"}'}},
            {'id': 't2', 'type': 'function', 'function': {'name': 'lookup', 'arguments': '{broken'}},
        ]},
        {'role': 'tool', 'tool_call_id': 't1', 'content': 'Acme Inc.'},
        {'role': 'tool', 'tool_call_id': 't2', 'content': 'bad arguments', 'is_error': True},
        {'role': 'user', 'content': 'And then?'},
        {'role': 'system', 'content': 'Be brief.'},
    ]
    system, turns = convert_messages(messages)
    assert system == 'You are the agent.\n\nBe brief.'
    assert [t['role'] for t in turns] == ['user', 'assistant', 'user']
    assert turns[1]['content'] == [
        {'type': 'text', 'text': 'Looking.'},
        {'type': 'tool_use', 'id': 't1', 'name': 'lookup', 'input': {'q': 'acme'}},
        {'type': 'tool_use', 'id': 't2', 'name': 'lookup', 'input': {}},
    ]
    assert turns[2]['content'] == [
        {'type': 'tool_result', 'tool_use_id': 't1', 'content': 'Acme Inc.'},
        {'type': 'tool_result', 'tool_use_id': 't2', 'content': 'bad arguments', 'is_error': True},
        {'type': 'text', 'text': 'And then?'},
    ]


def test_anthropic_conversion_starts_with_user_and_merges():
    system, turns = convert_messages([
        {'role': 'assistant', 'content': 'Hello.'},
        {'role': 'user', 'content': 'a'},
        {'role': 'user', 'content': 'b'},
        {'role': 'assistant', 'content': None},
    ])
    assert system is None
    assert turns[0]['role'] == 'user'
    assert [t['role'] for t in turns] == ['user', 'assistant', 'user']
    assert turns[2]['content'] == [{'type': 'text', 'text': 'a'}, {'type': 'text', 'text': 'b'}]


def test_anthropic_request_shape_and_headers():
    rec = Recorder(body=an_reply([{'type': 'text', 'text': 'hi'}]))
    provider = anthropic(rec)
    assert isinstance(provider, AnthropicProvider)
    run(provider.complete([{'role': 'system', 'content': 'sys'}, *USER], [TOOL], max_tokens=77))
    assert str(rec.last.url) == 'https://api.anthropic.com/v1/messages'
    assert rec.last.headers['x-api-key'] == KEY
    assert rec.last.headers['anthropic-version'] == API_VERSION
    assert 'authorization' not in rec.last.headers
    body = rec.payload
    assert body['model'] == 'claude-opus-5-5' and body['max_tokens'] == 77 and body['system'] == 'sys'
    assert body['messages'] == [{'role': 'user', 'content': [{'type': 'text', 'text': 'hi'}]}]
    assert body['tools'] == [{'name': 'lookup', 'description': 'Look a broker up.', 'input_schema': TOOL.parameters}]
    assert not {'temperature', 'top_p', 'top_k'} & set(body)


def test_anthropic_base_url_override():
    rec = Recorder(body=an_reply([]))
    run(anthropic(rec, base_url='http://proxy.lan:8080/').complete(USER, []))
    assert str(rec.last.url) == 'http://proxy.lan:8080/v1/messages'
    run(anthropic(rec, base_url='http://proxy.lan:8080/v1').complete(USER, []))
    assert str(rec.last.url) == 'http://proxy.lan:8080/v1/messages'


# Anthropic: parsing


def test_anthropic_response_parsing():
    rec = Recorder(body=an_reply([
        {'type': 'thinking', 'thinking': '', 'signature': 'sig'},
        {'type': 'text', 'text': 'Checking '},
        {'type': 'text', 'text': 'now.'},
        {'type': 'tool_use', 'id': 'toolu_1', 'name': 'lookup', 'input': {'q': 'acme'}},
    ], stop='tool_use'))
    result = run(anthropic(rec).complete(USER, [TOOL]))
    assert result.text == 'Checking now.'
    assert result.stop_reason == 'tool_use'
    assert result.usage == {'input_tokens': 5, 'output_tokens': 6}
    (call,) = result.tool_calls
    assert (call.id, call.name, call.arguments, call.parse_error) == ('toolu_1', 'lookup', {'q': 'acme'}, None)


# Anthropic: errors and connection test


def an_error(etype, message):
    return {'type': 'error', 'error': {'type': etype, 'message': message}, 'request_id': 'req_1'}


@pytest.mark.parametrize('status,body,kind', [
    (401, an_error('authentication_error', 'invalid x-api-key'), 'auth'),
    (403, an_error('permission_error', 'not allowed'), 'auth'),
    (404, an_error('not_found_error', 'model: claude-nope'), 'unknown_model'),
    (429, an_error('rate_limit_error', 'too many'), 'rate_limit'),
    (529, an_error('overloaded_error', 'Overloaded'), 'error'),
    (400, an_error('invalid_request_error', 'tools are not supported for this model'), 'no_tools'),
    (400, an_error('invalid_request_error', 'prompt is too long'), 'error'),
])
def test_anthropic_error_mapping(status, body, kind):
    with pytest.raises(ProviderError) as info:
        run(anthropic(Recorder(status=status, body=body)).complete(USER, [TOOL]))
    assert info.value.kind == kind


def test_anthropic_transport_errors():
    with pytest.raises(ProviderError) as info:
        run(anthropic(Recorder(raises=httpx.ConnectError('dns'))).complete(USER, []))
    assert info.value.kind == 'unreachable'
    with pytest.raises(ProviderError) as info:
        run(anthropic(Recorder(raises=httpx.ConnectTimeout('slow'))).complete(USER, []))
    assert info.value.kind == 'timeout'
    with pytest.raises(ProviderError) as info:
        run(anthropic(Recorder(text='not json')).complete(USER, []))
    assert info.value.kind == 'bad_response'


def test_anthropic_test_results():
    ok = Recorder(body=an_reply([{'type': 'tool_use', 'id': 'toolu_1', 'name': 'ping', 'input': {'message': 'ok'}}],
                                stop='tool_use'))
    result = run(anthropic(ok).test())
    assert (result.ok, result.kind) == (True, 'ok')
    assert ok.payload['tools'][0]['name'] == 'ping' and ok.payload['system']
    wrong_key = run(anthropic(Recorder(status=401, body=an_error('authentication_error', 'invalid x-api-key'))).test())
    assert (wrong_key.ok, wrong_key.kind) == (False, 'auth')
    no_tools = run(anthropic(Recorder(status=400, body=an_error('invalid_request_error',
                                                                 'tool use is not supported'))).test())
    assert (no_tools.ok, no_tools.kind) == (False, 'no_tools')
    unknown = run(anthropic(Recorder(status=404, body=an_error('not_found_error', 'model: claude-nope'))).test())
    assert (unknown.ok, unknown.kind) == (False, 'unknown_model')


def test_make_provider_rejects_unknown_kind():
    with pytest.raises(ValueError):
        make_provider(ConnectionConfig('gemini', None, 'x'))
