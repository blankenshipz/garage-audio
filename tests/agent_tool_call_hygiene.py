"""Tool calls of the on-platform agent stay paired with their results, whatever a model or a tool returns.

Standard library only. Provider and ToolLoop run in memory: the scripted answers come from an opener that
is a plain function, so no socket is opened and no real model or tool runs.
"""
import copy
import io
import json
import types
import unittest
from unittest import mock

from garage_audio import agent_runtime as runtime

SYSTEM = 'Fixture prompt.'


class TinyRegistry:
    """Three tools, so the literal request bodies below stay short."""
    names = ('room_list', 'room_create', 'playback_status')

    def select(self, _audience):
        return [types.SimpleNamespace(name=name) for name in self.names]

    def anthropic_tools(self, _audience):
        return [{'name': name, 'input_schema': {'type': 'object'}} for name in self.names]

    def openai_tools(self, _audience):
        return [{'type': 'function', 'function': {'name': name, 'parameters': {'type': 'object'}}} for name in self.names]


def make_provider(name, opener=None):
    settings = runtime.Settings(name, 'fixture-model', 'http://provider.invalid/', True)
    return runtime.Provider(settings, SYSTEM, TinyRegistry(), opener or unreachable)


def unreachable(*_args, **_options):
    raise OSError('This test sends no request')


# ---- request bodies of a valid conversation ------------------------------------------------
def valid_items():
    """Text, parallel calls, a failed call, reasoning that still applies and reasoning that does not."""
    native = [{'type': 'thinking', 'thinking': 'Look first.', 'signature': 'c2ln'},
              {'type': 'text', 'text': 'Checking.'},
              {'type': 'tool_use', 'id': 'toolu_1', 'name': 'room_list', 'input': {}}]
    return [
        {'role': 'user', 'content': 'Which rooms are there? Größe?'},
        {'role': 'assistant', 'content': 'Checking.', 'tool_calls': [{'id': 'toolu_1', 'name': 'room_list', 'arguments': {}}],
         'native': {'provider': 'anthropic', 'prefix': make_provider('anthropic').prefix, 'content': native}},
        {'role': 'tool', 'tool_call_id': 'toolu_1', 'name': 'room_list', 'ok': True, 'content': '{"ok": true, "result": []}'},
        {'role': 'assistant', 'content': '', 'tool_calls': [
            {'id': 'call_2', 'name': 'room_create', 'arguments': {'name': 'Garage', 'size': [4, 2.5]}},
            {'id': 'call_3', 'name': 'playback_status', 'arguments': {}}],
         'native': {'provider': 'anthropic', 'prefix': 'an-older-prompt', 'content': [{'type': 'text', 'text': 'Unused'}]}},
        {'role': 'tool', 'tool_call_id': 'call_2', 'name': 'room_create', 'ok': True, 'content': '{"ok": true, "result": "é"}'},
        {'role': 'tool', 'tool_call_id': 'call_3', 'name': 'playback_status', 'ok': False, 'content': '{"ok": false}'},
        {'role': 'assistant', 'content': 'Created.'},
        {'role': 'user', 'content': 'Thanks'},
    ]


def request_body(name, final):
    """The bytes that _lines would send."""
    provider = make_provider(name)
    build = provider._anthropic_body if name == 'anthropic' else provider._openai_body
    return json.dumps(build(valid_items(), final), allow_nan=False)


# Captured at 55ae02e, before any change to the request builders. Do not regenerate them to make a test pass.
BODIES = {
    ('anthropic', False): (
        '{"model": "fixture-model", "max_tokens": 16000, "stream": true, "system": [{"type": "text", "text": '
        '"Fixture prompt.", "cache_control": {"type": "ephemeral"}}], "tools": [{"name": "room_list", "input_'
        'schema": {"type": "object"}}, {"name": "room_create", "input_schema": {"type": "object"}}, {"name": '
        '"playback_status", "input_schema": {"type": "object"}}], "tool_choice": {"type": "auto"}, "messages"'
        ': [{"role": "user", "content": [{"type": "text", "text": "Which rooms are there? Gr\\u00f6\\u00dfe?"}]'
        '}, {"role": "assistant", "content": [{"type": "thinking", "thinking": "Look first.", "signature": "c'
        '2ln"}, {"type": "text", "text": "Checking."}, {"type": "tool_use", "id": "toolu_1", "name": "room_li'
        'st", "input": {}}]}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", '
        '"content": "{\\"ok\\": true, \\"result\\": []}", "is_error": false}]}, {"role": "assistant", "content": '
        '[{"type": "tool_use", "id": "call_2", "name": "room_create", "input": {"name": "Garage", "size": [4,'
        ' 2.5]}}, {"type": "tool_use", "id": "call_3", "name": "playback_status", "input": {}}]}, {"role": "u'
        'ser", "content": [{"type": "tool_result", "tool_use_id": "call_2", "content": "{\\"ok\\": true, \\"resu'
        'lt\\": \\"\\u00e9\\"}", "is_error": false}, {"type": "tool_result", "tool_use_id": "call_3", "content": '
        '"{\\"ok\\": false}", "is_error": true}]}, {"role": "assistant", "content": [{"type": "text", "text": "'
        'Created."}]}, {"role": "user", "content": [{"type": "text", "text": "Thanks", "cache_control": {"typ'
        'e": "ephemeral"}}]}]}'),
    ('openai', False): (
        '{"model": "fixture-model", "messages": [{"role": "system", "content": "Fixture prompt."}, {"role": "'
        'user", "content": "Which rooms are there? Gr\\u00f6\\u00dfe?"}, {"role": "assistant", "content": "Chec'
        'king.", "tool_calls": [{"id": "toolu_1", "type": "function", "function": {"name": "room_list", "argu'
        'ments": "{}"}}]}, {"role": "tool", "tool_call_id": "toolu_1", "content": "{\\"ok\\": true, \\"result\\":'
        ' []}"}, {"role": "assistant", "content": null, "tool_calls": [{"id": "call_2", "type": "function", "'
        'function": {"name": "room_create", "arguments": "{\\"name\\": \\"Garage\\", \\"size\\": [4, 2.5]}"}}, {"id'
        '": "call_3", "type": "function", "function": {"name": "playback_status", "arguments": "{}"}}]}, {"ro'
        'le": "tool", "tool_call_id": "call_2", "content": "{\\"ok\\": true, \\"result\\": \\"\\u00e9\\"}"}, {"role"'
        ': "tool", "tool_call_id": "call_3", "content": "{\\"ok\\": false}"}, {"role": "assistant", "content": '
        '"Created."}, {"role": "user", "content": "Thanks"}], "stream": true, "tools": [{"type": "function", '
        '"function": {"name": "room_list", "parameters": {"type": "object"}}}, {"type": "function", "function'
        '": {"name": "room_create", "parameters": {"type": "object"}}}, {"type": "function", "function": {"na'
        'me": "playback_status", "parameters": {"type": "object"}}}], "tool_choice": "auto", "max_completion_'
        'tokens": 16000, "stream_options": {"include_usage": true}}'),
    ('openai_compatible', True): (
        '{"model": "fixture-model", "messages": [{"role": "system", "content": "Fixture prompt."}, {"role": "'
        'user", "content": "Which rooms are there? Gr\\u00f6\\u00dfe?"}, {"role": "assistant", "content": "Chec'
        'king.", "tool_calls": [{"id": "toolu_1", "type": "function", "function": {"name": "room_list", "argu'
        'ments": "{}"}}]}, {"role": "tool", "tool_call_id": "toolu_1", "content": "{\\"ok\\": true, \\"result\\":'
        ' []}"}, {"role": "assistant", "content": null, "tool_calls": [{"id": "call_2", "type": "function", "'
        'function": {"name": "room_create", "arguments": "{\\"name\\": \\"Garage\\", \\"size\\": [4, 2.5]}"}}, {"id'
        '": "call_3", "type": "function", "function": {"name": "playback_status", "arguments": "{}"}}]}, {"ro'
        'le": "tool", "tool_call_id": "call_2", "content": "{\\"ok\\": true, \\"result\\": \\"\\u00e9\\"}"}, {"role"'
        ': "tool", "tool_call_id": "call_3", "content": "{\\"ok\\": false}"}, {"role": "assistant", "content": '
        '"Created."}, {"role": "user", "content": "Thanks"}], "stream": true, "tools": [{"type": "function", '
        '"function": {"name": "room_list", "parameters": {"type": "object"}}}, {"type": "function", "function'
        '": {"name": "room_create", "parameters": {"type": "object"}}}, {"type": "function", "function": {"na'
        'me": "playback_status", "parameters": {"type": "object"}}}], "tool_choice": "none"}'),
}


class ValidRequests(unittest.TestCase):
    def test_request_bodies_are_byte_identical(self):
        self.maxDiff = None
        for (name, final), body in BODIES.items():
            with self.subTest(provider=name, final=final):
                self.assertEqual(request_body(name, final), body)


# ---- scripted answers ----------------------------------------------------------------------
class Response(io.BytesIO):
    headers = {'Content-Type': 'application/json'}


class StreamedResponse(io.BytesIO):
    headers = {'Content-Type': 'text/event-stream'}


def openai_message(calls=(), text=None):
    return {'choices': [{'message': {'content': text, 'tool_calls': list(calls)},
                         'finish_reason': 'tool_calls' if calls else 'stop'}]}


def openai_call(identifier, name, arguments='{}'):
    return {'id': identifier, 'type': 'function', 'function': {'name': name, 'arguments': arguments}}


def anthropic_message(*blocks, stop='tool_use'):
    return {'content': list(blocks), 'stop_reason': stop}


def tool_use(identifier, name='room_list', arguments=None):
    return {'type': 'tool_use', 'id': identifier, 'name': name, 'input': {} if arguments is None else arguments}


def event_stream(*events, end=b''):
    return StreamedResponse(b''.join(b'data: ' + json.dumps(e).encode() + b'\n\n' for e in events) + end)


def run_provider(name, *answers, execute=None, on_event=None, bodies=None, items=None):
    """Run the loop on scripted answers: (loop, items, failure or None). ``bodies`` collects the requests."""
    answers = list(answers)

    def opener(request, timeout):
        if bodies is not None:
            bodies.append(json.loads(request.data))
        if not answers:
            raise OSError('No scripted answer left')  # anything else would leave the loop waiting for its deadline
        answer = answers.pop(0)
        return answer if isinstance(answer, io.BytesIO) else Response(json.dumps(answer).encode())
    return run_loop(make_provider(name, opener), execute, on_event, items)


def run_loop(provider, execute=None, on_event=None, items=None):
    items = [{'role': 'user', 'content': 'Hello'}] if items is None else items
    loop = runtime.ToolLoop(provider, execute or (lambda _name, _arguments: {'ok': True, 'result': 1}),
                            runtime.Run('session', on_event), registry=TinyRegistry())
    try:
        loop(items)
    except runtime.AgentFailure as failure:
        return loop, items, failure
    return loop, items, None


def scripted(*replies):
    replies = list(replies)

    def provider(_items, _final, _run):
        reply = replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply
    return provider


class Case(unittest.TestCase):
    def assert_paired(self, items):
        """Each assistant item is followed by exactly one result per call, in order, and no other result."""
        position = 0
        while position < len(items):
            item = items[position]
            position += 1
            self.assertNotEqual(item['role'], 'tool', 'A result without a call')
            identifiers = [call['id'] for call in item.get('tool_calls', [])]
            self.assertEqual(len(identifiers), len(set(identifiers)))
            results = items[position:position + len(identifiers)]
            self.assertEqual([result['role'] for result in results], ['tool'] * len(identifiers))
            self.assertEqual([result['tool_call_id'] for result in results], identifiers)
            for call, result in zip(item.get('tool_calls', []), results):
                self.assertIsInstance(call['id'], str)
                self.assertIsInstance(call['name'], str)
                self.assertEqual(result['name'], call['name'])
                self.assertEqual(json.loads(result['content'])['ok'], result['ok'])
            position += len(identifiers)

    def errors(self, items):
        return [(json.loads(item['content']).get('error') or {}).get('code') for item in items if item['role'] == 'tool']


# ---- what a model may send -----------------------------------------------------------------
class ModelAnswers(Case):
    def test_openai_name_that_is_not_text_is_an_unknown_tool(self):
        for name in (['room_list'], {'name': 'room_list'}, 7, None):
            with self.subTest(name=name):
                executed, events = [], []
                loop, items, failure = run_provider(
                    'openai', openai_message([openai_call('a', name), openai_call('b', 'room_list')]),
                    openai_message(text='Done.'), on_event=events.append,
                    execute=lambda *call: executed.append(call) or {'ok': True, 'result': 1})
                self.assertIsNone(failure)
                self.assert_paired(items)
                self.assertEqual(self.errors(items), ['unknown_tool', None])
                self.assertEqual(executed, [('room_list', {})])
                self.assertEqual([entry['name'] for entry in loop.trace], ['', 'room_list'])
                self.assertEqual([e['name'] for e in events if e['type'] == 'tool_call'], ['', 'room_list'])

    def test_loop_refuses_a_name_that_is_not_text_from_any_provider(self):
        for name in (['room_list'], {'name': 'room_list'}):
            with self.subTest(name=name):
                events = []
                loop, items, failure = run_loop(scripted(
                    runtime.Reply(calls=[runtime.Call('a', name, {})]), runtime.Reply('Done.')), on_event=events.append)
                self.assertIsNone(failure)
                self.assert_paired(items)
                self.assertEqual(self.errors(items), ['unknown_tool'])
                self.assertEqual(loop.trace[0]['name'], '')
                self.assertEqual({e['name'] for e in events if 'name' in e}, {''})

    def test_openai_ids_become_unique_text(self):
        for identifiers in (['same', 'same', 'same'], [['x'], {'x': 1}, 7], [None, '', 'fine'], ['a b', 'a b', 'fine']):
            with self.subTest(identifiers=identifiers):
                _loop, items, failure = run_provider(
                    'openai', openai_message([{'index': n, **openai_call(i, 'room_list')} for n, i in enumerate(identifiers)]),
                    openai_message(text='Done.'))
                self.assertIsNone(failure)
                self.assert_paired(items)
                calls = items[1]['tool_calls']
                self.assertEqual(len(calls), 3)
                for call in calls:
                    self.assertRegex(call['id'], r'\A[a-zA-Z0-9_-]{1,64}\Z')
        _loop, items, _failure = run_provider('openai', openai_message(
            [openai_call('same', 'room_list'), openai_call('same', 'room_list')]), openai_message(text='Done.'))
        self.assertEqual(items[1]['tool_calls'][0]['id'], 'same')
        self.assertRegex(items[1]['tool_calls'][1]['id'], r'\Acall_[0-9a-f]{32}\Z')

    def test_openai_streamed_name_that_is_not_text(self):
        events = [{'choices': [{'delta': {'tool_calls': [{'index': 0, **openai_call('a', ['room_list'])}]}}]},
                  {'choices': [{'delta': {}, 'finish_reason': 'tool_calls'}]}]
        _loop, items, failure = run_provider(
            'openai_compatible', event_stream(*events, end=b'data: [DONE]\n\n'), openai_message(text='Done.'))
        self.assertIsNone(failure)
        self.assert_paired(items)
        self.assertEqual(self.errors(items), ['unknown_tool'])

    def test_ids_reused_by_a_later_reply_are_stored_unique(self):
        # As servers that count from zero in each reply do, within one run and in the next one.
        bodies, events = [], []
        answer = openai_message([openai_call('call_0', 'room_list'), openai_call('call_1', 'room_list')])
        loop, items, failure = run_provider('openai_compatible', answer, answer, openai_message(text='Done.'),
                                            bodies=bodies, on_event=events.append)
        self.assertIsNone(failure)
        items.append(user('Again'))
        _loop, items, failure = run_provider('openai_compatible', answer, openai_message(text='Done.'),
                                             bodies=bodies, items=items)
        self.assertIsNone(failure)
        self.assert_paired(items)
        stored = [call['id'] for item in items for call in item.get('tool_calls', [])]
        self.assertEqual(stored[:2], ['call_0', 'call_1'])
        self.assertEqual(len(set(stored)), 6)
        for identifier in stored[2:]:
            self.assertRegex(identifier, r'\Acall_[0-9a-f]{32}\Z')
        self.assertEqual([entry['id'] for entry in loop.trace], stored[:4])
        self.assertEqual([e['id'] for e in events if e['type'] == 'tool_call'], stored[:4])
        self.assertNotIn('repaired_', json.dumps(bodies))
        sent = bodies[-1]['messages']
        self.assertEqual([c['id'] for m in sent for c in m.get('tool_calls', [])], stored)
        self.assertEqual([m['tool_call_id'] for m in sent if m['role'] == 'tool'], stored)
        for body in bodies:  # each request repeats the earlier ones, so provider caches keep working
            self.assertEqual(sent[:len(body['messages'])], body['messages'])

    def test_reused_anthropic_id_leaves_the_native_content_alone(self):
        bodies, answer = [], anthropic_message(THINKING, tool_use('a'))
        _loop, items, failure = run_provider(
            'anthropic', answer, answer, anthropic_message({'type': 'text', 'text': 'Done.'}, stop='end_turn'), bodies=bodies)
        self.assertIsNone(failure)
        self.assert_paired(items)
        identifier = items[3]['tool_calls'][0]['id']
        self.assertNotEqual(identifier, 'a')
        self.assertEqual(items[3]['native']['content'], [THINKING, tool_use('a')])
        self.assertEqual([m['content'] for m in bodies[-1]['messages'] if m['role'] == 'assistant'],
                         [[THINKING, tool_use('a')], [tool_use(identifier)]])

    def test_anthropic_input_that_is_not_an_object_is_refused(self):
        def streamed(value, delta):
            block = tool_use('a') if delta else tool_use('a', arguments=value)
            return event_stream(
                {'type': 'message_start', 'message': {}},
                {'type': 'content_block_start', 'index': 0, 'content_block': block},
                *([{'type': 'content_block_delta', 'index': 0, 'delta': {
                    'type': 'input_json_delta', 'partial_json': json.dumps(value)}}] if delta else []),
                {'type': 'content_block_start', 'index': 1, 'content_block': tool_use('b')},
                {'type': 'message_delta', 'delta': {'stop_reason': 'tool_use'}}, {'type': 'message_stop'})
        forms = {'whole': lambda value: anthropic_message(tool_use('a', arguments=value), tool_use('b')),
                 'streamed': lambda value: streamed(value, False), 'streamed as text': lambda value: streamed(value, True)}
        for label, form in forms.items():
            for value in (['x'], 'text', 7, True):
                with self.subTest(form=label, value=value):
                    executed, bodies = [], []
                    _loop, items, failure = run_provider(
                        'anthropic', form(value), anthropic_message({'type': 'text', 'text': 'Done.'}, stop='end_turn'),
                        execute=lambda *call: executed.append(call) or {'ok': True, 'result': 1}, bodies=bodies)
                    self.assertIsNone(failure)
                    self.assert_paired(items)
                    self.assertEqual(self.errors(items), ['invalid_arguments', None])
                    self.assertEqual(executed, [('room_list', {})])
                    self.assertEqual(items[1]['native']['content'], [tool_use('a'), tool_use('b')])
                    self.assertEqual(bodies[1]['messages'][1]['content'], [tool_use('a'), tool_use('b')])

    def test_anthropic_bad_block_is_an_unreadable_answer(self):
        bad = {'id': [tool_use(7)], 'missing id': [tool_use(None)], 'name': [tool_use('a', ['room_list'])],
               'duplicate': [tool_use('a'), tool_use('a')]}
        for label, blocks in bad.items():
            with self.subTest(label):
                _loop, items, failure = run_provider('anthropic', anthropic_message(*blocks))
                self.assertEqual((failure.code, failure.message),
                                 ('agent_provider_error', 'The AI provider sent an unreadable answer'))
                self.assertEqual([item['role'] for item in items], ['user'])

    def test_anthropic_valid_calls_still_run(self):
        _loop, items, failure = run_provider(
            'anthropic', anthropic_message(tool_use('a'), tool_use('b')),
            anthropic_message({'type': 'text', 'text': 'Done.'}, stop='end_turn'))
        self.assertIsNone(failure)
        self.assert_paired(items)
        self.assertEqual(self.errors(items), [None, None])


# ---- what a tool may do --------------------------------------------------------------------
class ToolResults(Case):
    def calls(self, first='room_list'):
        return runtime.Reply('Working.', [runtime.Call('a', first, {}), runtime.Call('b', 'room_create', {}),
                                          runtime.Call('c', 'room_list', {})])

    def execute(self, action):
        """The first call does ``action``; the others succeed."""
        seen = []

        def execute(name, _arguments):
            seen.append(name)
            return action() if len(seen) == 1 else {'ok': True, 'result': 1}
        return execute

    def test_result_that_is_not_an_envelope_is_withheld(self):
        for tool in ('room_list', 'playback_status'):  # the second one is also labelled as untrusted
            for result in (None, [], {}, 'ok', {'result': 1}):
                with self.subTest(tool=tool, result=result):
                    loop, items, failure = run_loop(scripted(self.calls(tool), runtime.Reply('Done.')),
                                                    self.execute(lambda: result))
                    self.assertIsNone(failure)
                    self.assert_paired(items)
                    self.assertEqual(self.errors(items), ['service_unavailable', None, None])
                    self.assertIn('could not be read and was withheld', items[2]['content'])
                    self.assertEqual([entry['ok'] for entry in loop.trace], [False, True, True])

    def test_tool_that_raises_leaves_the_later_calls_running(self):
        def fail():
            raise RuntimeError('private detail')
        _loop, items, failure = run_loop(scripted(self.calls(), runtime.Reply('Done.')), self.execute(fail))
        self.assertIsNone(failure)
        self.assert_paired(items)
        self.assertEqual(self.errors(items), ['service_unavailable', None, None])
        self.assertNotIn('private detail', json.dumps(items))

    def test_error_inside_the_loop_answers_every_call(self):
        def emit(_run, kind, **_data):  # breaks the loop itself, after the tool ran
            if kind == 'tool_result':
                raise RuntimeError('private detail')
        executed = []
        with mock.patch.object(runtime.Run, 'emit', emit):
            _loop, items, failure = run_loop(scripted(self.calls()), self.execute(lambda: executed.append(1) or {'ok': True}))
        self.assertEqual(executed, [1])
        self.assertEqual((failure.code, failure.message, failure.requirements),
                         ('service_unavailable', 'The agent run could not complete',
                          ['Read the current state, then try again']))
        self.assertTrue(failure.__suppress_context__)
        self.assert_paired(items)
        self.assertEqual(self.errors(items), ['service_unavailable'] * 3)
        contents = [item['content'] for item in items if item['role'] == 'tool']
        self.assertIn('may have acted', contents[0])  # it ran, so nothing may claim that it did not
        self.assertTrue(all('did not run' in content for content in contents[1:]))

    def test_error_that_is_not_an_object_keeps_the_run_and_its_trace(self):
        for error in ('text', ['text'], 7):
            with self.subTest(error=error):
                loop, items, failure = run_loop(scripted(self.calls(), runtime.Reply('Done.')),
                                                self.execute(lambda: {'ok': False, 'error': error}))
                self.assertIsNone(failure)
                self.assert_paired(items)
                envelope = json.loads(items[2]['content'])
                self.assertEqual((envelope['ok'], envelope['error']), (False, error))
                self.assertGreaterEqual(loop.trace[0].pop('duration_ms'), 0)
                self.assertEqual(loop.trace[0], {'id': 'a', 'name': 'room_list', 'ok': False, 'error': None,
                                                 'mutating': False})
                self.assertEqual([entry['ok'] for entry in loop.trace], [False, True, True])

    def test_interpreter_exit_answers_every_call(self):
        def stop():
            raise KeyboardInterrupt
        items = [{'role': 'user', 'content': 'Hello'}]
        loop = runtime.ToolLoop(scripted(self.calls()), self.execute(stop), runtime.Run('session'), registry=TinyRegistry())
        with self.assertRaises(KeyboardInterrupt):
            loop(items)
        self.assert_paired(items)
        self.assertEqual(self.errors(items), ['service_unavailable'] * 3)

    def test_unexpected_provider_error_keeps_the_partial_text(self):
        def provider(_items, _final, run):
            run.text('Half an ans')
            raise RuntimeError('private detail')
        _loop, items, failure = run_loop(provider)
        self.assertEqual((failure.code, failure.message), ('service_unavailable', 'The agent run could not complete'))
        self.assertEqual(items[1:], [{'role': 'assistant', 'content': 'Half an ans', 'partial': True}])

    def test_cancel_and_agent_failure_pass_through(self):
        with self.assertRaises(runtime.Cancelled):
            run_loop(scripted(runtime.Cancelled()))
        original = runtime.AgentFailure('agent_timeout', 'Too long')
        self.assertIs(run_loop(scripted(original))[2], original)


# ---- replay of a stored conversation -------------------------------------------------------
def user(text='Hello'):
    return {'role': 'user', 'content': text}


def assistant(*calls, text='', native=None):
    item = {'role': 'assistant', 'content': text}
    if calls:
        item['tool_calls'] = [{'id': i, 'name': n, 'arguments': a} for i, n, a in calls]
    if native is not None:
        item['native'] = {'provider': 'anthropic', 'prefix': make_provider('anthropic').prefix, 'content': native}
    return item


def result(identifier, content='{"ok": true}'):
    return {'role': 'tool', 'tool_call_id': identifier, 'name': 'room_list', 'ok': True, 'content': content}


THINKING = {'type': 'thinking', 'thinking': 'Look first.', 'signature': 'c2ln'}


class Replay(Case):
    def replay(self, items):
        """The calls and results of both request bodies, after checking that each body is well formed."""
        before = copy.deepcopy(items)
        messages = make_provider('anthropic')._anthropic_body(items, False)['messages']
        native = self.anthropic_pairs(messages)
        plain = self.openai_pairs(make_provider('openai')._openai_body(items, False)['messages'])
        self.assertEqual(items, before)
        self.assertEqual(json.dumps(make_provider('anthropic')._anthropic_body(items, False)['messages']),
                         json.dumps(messages))  # the same input gives the same request
        self.assertEqual(native, plain)
        return native, messages

    def check_calls(self, calls, results, seen):
        self.assertEqual(sorted(i for i, _name, _arguments in calls), sorted(i for i, _content in results))
        for identifier, name, arguments in calls:
            self.assertRegex(identifier, r'\A[a-zA-Z0-9_-]{1,64}\Z')
            self.assertRegex(name, r'\A[a-zA-Z0-9_-]{1,64}\Z')
            self.assertIsInstance(arguments, dict)
            self.assertNotIn(identifier, seen)
            seen.add(identifier)

    def anthropic_pairs(self, messages):
        pairs, seen, open_calls = [], set(), []
        for message in messages:
            uses = [(b['id'], b['name'], b['input']) for b in message['content'] if b['type'] == 'tool_use']
            results = [(b['tool_use_id'], b['content']) for b in message['content'] if b['type'] == 'tool_result']
            self.check_calls(open_calls, results, seen)
            if open_calls:
                pairs.append((open_calls, results))
            open_calls = uses
        self.assertEqual(open_calls, [])
        return pairs

    def openai_pairs(self, messages):
        pairs, seen, position = [], set(), 0
        while position < len(messages):
            message = messages[position]
            position += 1
            self.assertNotEqual(message['role'], 'tool', 'A result without a call')
            calls = [(c['id'], c['function']['name'], json.loads(c['function']['arguments']))
                     for c in message.get('tool_calls', [])]
            results = []
            while calls and position < len(messages) and messages[position]['role'] == 'tool':
                results.append((messages[position]['tool_call_id'], messages[position]['content']))
                position += 1
            self.check_calls(calls, results, seen)
            if calls:
                pairs.append((calls, results))
        return pairs

    def test_valid_conversation_is_not_copied(self):
        items = valid_items()
        for item, replayed in zip(items, runtime._replayable(items), strict=True):
            if (item.get('native') or {}).get('prefix') != 'an-older-prompt':
                self.assertIs(replayed, item)

    def test_dangling_call_gets_a_failed_result(self):
        items = [user(), assistant(('a', 'room_list', {}), ('b', 'room_create', {'name': 'Garage'})), result('a'), user('Go on')]
        for damaged in (items, items[:3]):  # in the middle and at the end
            with self.subTest(length=len(damaged)):
                pairs, messages = self.replay(damaged)
                (_a, first), (b, second) = pairs[0][1]
                self.assertEqual((first, b), ('{"ok": true}', 'b'))
                envelope = json.loads(second)
                self.assertEqual((envelope['ok'], envelope['error']['code']), (False, 'interrupted'))
                self.assertIn('outcome is unknown; read the current state', envelope['error']['message'])
                self.assertEqual([b['is_error'] for b in messages[2]['content'] if b['type'] == 'tool_result'], [False, True])

    def test_result_after_another_message_does_not_count(self):
        pairs, _messages = self.replay([user(), assistant(('a', 'room_list', {})), user('Go on'), result('a', 'late')])
        self.assertEqual(len(pairs), 1)
        self.assertIn('interrupted', pairs[0][1][0][1])

    def test_orphan_and_second_result_are_dropped(self):
        pairs, messages = self.replay([user(), result('x', 'orphan'), assistant(('a', 'room_list', {})),
                                       result('a'), result('a', 'again'), result('y', 'orphan'), user('Go on')])
        self.assertEqual(pairs, [([('a', 'room_list', {})], [('a', '{"ok": true}')])])
        self.assertNotIn('orphan', json.dumps(messages))

    def test_unusable_names_are_replayed_as_invalid_tool(self):
        for name in ('functions.room_list', '', 'x' * 65, 'room_list\n', ['room_list'], None):
            with self.subTest(name=name):
                pairs, _messages = self.replay([user(), assistant(('a', name, {})), result('a'), user()])
                self.assertEqual(pairs, [([('a', 'invalid_tool', {})], [('a', '{"ok": true}')])])

    def test_unusable_ids_are_replaced_in_the_call_and_its_result(self):
        for identifier in ('a b', '', 'x' * 65, 7, None, ['a'], {'a': 1}):
            with self.subTest(identifier=identifier):
                pairs, _messages = self.replay([user(), assistant((identifier, 'room_list', {})), result(identifier), user()])
                self.assertEqual(pairs, [([('repaired_1_0', 'room_list', {})], [('repaired_1_0', '{"ok": true}')])])

    def test_duplicate_ids_keep_their_own_results(self):
        # Within one reply, and again in a later one, as servers that count from zero in each reply do.
        items = [user(), assistant(('a', 'room_list', {}), ('a', 'room_create', {})), result('a', 'one'), result('a', 'two'),
                 assistant(('a', 'playback_status', {})), result('a', 'three'), user()]
        pairs, _messages = self.replay(items)
        self.assertEqual(pairs, [
            ([('a', 'room_list', {}), ('repaired_1_1', 'room_create', {})], [('a', 'one'), ('repaired_1_1', 'two')]),
            ([('repaired_4_0', 'playback_status', {})], [('repaired_4_0', 'three')])])

    def test_replacement_id_avoids_the_earlier_ones(self):
        pairs, _messages = self.replay([user(), assistant(('repaired_1_1', 'room_list', {}), ('', 'room_list', {})),
                                        result('repaired_1_1', 'own'), result(''), user()])
        self.assertEqual(pairs[0][1], [('repaired_1_1', 'own'), ('repaired_1_1_', '{"ok": true}')])

    def test_later_id_does_not_change_the_earlier_replacement(self):
        items = [user(), assistant(('', 'room_list', {})), result('')]
        _pairs, before = self.replay([*items, user()])
        pairs, after = self.replay([*items, user(), assistant(('repaired_1_0', 'room_list', {})),
                                    result('repaired_1_0', 'own'), user()])
        self.assertEqual(after[:2], before[:2])
        self.assertEqual(after[2]['content'][0], before[2]['content'][0])
        self.assertEqual([results for _calls, results in pairs],
                         [[('repaired_1_0', '{"ok": true}')], [('repaired_4_0', 'own')]])

    def test_stored_calls_that_are_not_objects_are_repaired(self):
        for call in ('text', None, 7, ['a']):
            with self.subTest(call=call):
                pairs, _messages = self.replay([user(), {**assistant(), 'tool_calls': [call]}, user()])
                self.assertEqual(pairs[0][0], [('repaired_1_0', 'invalid_tool', {})])
                self.assertIn('interrupted', pairs[0][1][0][1])
        for calls in ('text', 7, {'id': 'a'}, None):
            with self.subTest(calls=calls):
                pairs, messages = self.replay([user(), {**assistant(text='Done.'), 'tool_calls': calls}, user()])
                self.assertEqual(pairs, [])
                self.assertEqual(messages[1]['content'], [{'type': 'text', 'text': 'Done.'}])

    def test_unreadable_native_content_is_not_replayed(self):
        prefix = make_provider('anthropic').prefix
        natives = ['text', 7, ['x'], *({'provider': 'anthropic', 'prefix': prefix, 'content': content}
                                       for content in ('text', 7, None, {'type': 'text'}, ['text'], [None, THINKING]))]
        for native in natives:
            with self.subTest(native=native):
                _pairs, messages = self.replay([user(), {**assistant(text='Done.'), 'native': native}, user()])
                self.assertEqual(messages[1]['content'], [{'type': 'text', 'text': 'Done.'}])

    def test_arguments_that_are_not_an_object_become_empty(self):
        for arguments in (['x'], 'text', 7, None):
            with self.subTest(arguments=arguments):
                native = [THINKING, {**tool_use('a'), 'input': arguments}]
                pairs, _messages = self.replay([user(), assistant(('a', 'room_list', arguments), native=native), result('a'), user()])
                self.assertEqual(pairs[0][0], [('a', 'room_list', {})])

    def test_native_content_is_used_only_when_nothing_was_repaired(self):
        call = ('a', 'room_list', {})
        good = [THINKING, tool_use('a')]
        cases = {
            'valid': ([assistant(call, native=good), result('a')], True),
            'dangling': ([assistant(call, native=good)], False),
            'other id': ([assistant(call, native=[THINKING, tool_use('b')]), result('a')], False),
            'missing block': ([assistant(call, native=[THINKING]), result('a')], False),
            'bad name': ([assistant(('a', 'functions.x', {}), native=[THINKING, tool_use('a', 'functions.x')]), result('a')], False),
            'block without a call': ([assistant(text='Done.', native=[THINKING, {'type': 'text', 'text': 'Done.'},
                                                                     tool_use('a')])], False),
        }
        for label, (items, kept) in cases.items():
            with self.subTest(label):
                _pairs, messages = self.replay([user(), *items, user('Go on')])
                self.assertEqual('thinking' in [b['type'] for b in messages[1]['content']], kept)

    def test_tool_use_in_a_finished_answer_is_not_replayed(self):
        _loop, items, failure = run_provider('anthropic', anthropic_message(
            {'type': 'text', 'text': 'Done.'}, tool_use('a'), stop='end_turn'))
        self.assertIsNone(failure)
        self.assertIn('native', items[-1])
        pairs, messages = self.replay([*items, user('Go on')])
        self.assertEqual(pairs, [])
        self.assertEqual(messages[1]['content'], [{'type': 'text', 'text': 'Done.'}])


if __name__ == '__main__':
    unittest.main()
