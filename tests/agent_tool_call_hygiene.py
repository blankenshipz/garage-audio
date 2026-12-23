"""Tool calls of the on-platform agent stay paired with their results, whatever a model or a tool returns.

Standard library only. Provider and ToolLoop run in memory: the scripted answers come from an opener that
is a plain function, so no socket is opened and no real model or tool runs.
"""
import io
import json
import types
import unittest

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


def tool_use(identifier, name='room_list'):
    return {'type': 'tool_use', 'id': identifier, 'name': name, 'input': {}}


def run_provider(name, *answers, execute=None, on_event=None):
    """Run the loop on scripted answers: (loop, items, failure or None)."""
    answers = list(answers)

    def opener(_request, timeout):
        if not answers:
            raise OSError('No scripted answer left')  # anything else would leave the loop waiting for its deadline
        answer = answers.pop(0)
        return answer if isinstance(answer, io.BytesIO) else Response(json.dumps(answer).encode())
    return run_loop(make_provider(name, opener), execute, on_event)


def run_loop(provider, execute=None, on_event=None):
    items = [{'role': 'user', 'content': 'Hello'}]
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
        stream = StreamedResponse(b''.join(b'data: ' + json.dumps(e).encode() + b'\n\n' for e in events) + b'data: [DONE]\n\n')
        _loop, items, failure = run_provider('openai_compatible', stream, openai_message(text='Done.'))
        self.assertIsNone(failure)
        self.assert_paired(items)
        self.assertEqual(self.errors(items), ['unknown_tool'])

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
        # An error that is not an object breaks the loop itself, after the tool ran.
        _loop, items, failure = run_loop(scripted(self.calls()), self.execute(lambda: {'ok': False, 'error': 'text'}))
        self.assertEqual((failure.code, failure.message, failure.requirements),
                         ('service_unavailable', 'The agent run could not complete',
                          ['Read the current state, then try again']))
        self.assertTrue(failure.__suppress_context__)
        self.assert_paired(items)
        self.assertEqual(self.errors(items), ['service_unavailable'] * 3)
        contents = [item['content'] for item in items if item['role'] == 'tool']
        self.assertIn('may have acted', contents[0])  # it ran, so nothing may claim that it did not
        self.assertTrue(all('did not run' in content for content in contents[1:]))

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


if __name__ == '__main__':
    unittest.main()
