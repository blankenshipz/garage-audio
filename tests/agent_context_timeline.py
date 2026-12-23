"""agent.context, the optional timeline fields of the tool events, and what saved tool calls disclose.

Standard library only: the scripted providers and the in-memory worker of tests/agent_runtime.py, no
network beyond loopback.
"""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_runtime as base  # tests/agent_runtime.py; also provides jsonschema when it is missing
import agent_sessions_audit as audit
from garage_audio import agent_runtime as runtime
from garage_audio.agent_harness import OPERATION_SCHEMAS
from garage_audio.application import SCHEMAS, VIEWER_OPERATIONS
from garage_audio.capability_registry import CATEGORIES, REGISTRY

SECRETS = audit.SECRETS
CALL_FIELDS = {'type', 'id', 'name', 'summary'}
RESULT_FIELDS = {'type', 'id', 'name', 'ok', 'error', 'duration_ms', 'mutating'}
CALL_ADDED = {'tool_call_id', 'tool_name', 'status', 'duration_ms', 'arguments'}
RESULT_ADDED = {'tool_call_id', 'tool_name', 'status', 'arguments', 'result_summary'}


class Case(audit.Case):
    def timeline(self, *calls, timeline=True, execute=None):
        """The (tool_call, tool_result) events of one run, and the conversation it returned."""
        record, events = self.ok('agent.session.create'), []
        self.script(runtime.Reply(calls=[runtime.Call(f'c{n}', *call) for n, call in enumerate(calls)]),
                    runtime.Reply('Done.'))
        args = {'id': record['id'], 'expected_version': 1, 'message': 'Go'}
        if timeline is not None:
            args['timeline'] = timeline
        if execute is None:
            result = self.app.execute('agent.run', args, events.append)
        else:
            with patch.object(runtime.ToolLoop, '__init__', self.wrapped(execute)):
                result = self.app.execute('agent.run', args, events.append)
        self.assertTrue(result['ok'], result)
        self.events = events
        return ([e for e in events if e['type'] == 'tool_call'], [e for e in events if e['type'] == 'tool_result'],
                result['result'])

    @staticmethod
    def wrapped(execute):
        """A tool loop that calls ``execute(name, arguments)`` instead of the application."""
        original = runtime.ToolLoop.__init__

        def init(loop, *args, **kwargs):
            original(loop, *args, **kwargs)
            loop.execute = execute
        return init

    def files(self):
        root = Path(self.temp.name)
        return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in root.rglob('*')}


class Context(Case):
    def test_payload(self):
        os.environ['ANTHROPIC_API_KEY'] = base.KEY
        context = self.ok('agent.context')
        self.assertIs(context['direct_apply_enabled'], True)
        self.assertEqual(context['agent'], {'state': 'ready', 'inference_enabled': True, 'active_runs': 0})
        self.assertNotIn(base.KEY, json.dumps(context))
        self.assertNotIn(self.temp.name, json.dumps(context))

    def test_all_six_guardrails(self):
        rails = {rail['id']: rail for rail in self.ok('agent.context')['safety_guardrails']}
        self.assertEqual({name: (rail['value'], rail['unit']) for name, rail in rails.items()}, {
            'eq_cut_only': (0, 'dB'), 'limiter_always_on': (True, None), 'measurement_ceiling': (-12, 'dBFS'),
            'identify_ceiling': (-20, 'dBFS'), 'tweeter_highpass_floor': (runtime.BOUNDS['tweeter_highpass_hz'][0], 'Hz'),
            'play_cap': (240, 'minutes')})
        prompt = runtime.system_prompt()
        for rail in rails.values():
            self.assertEqual(set(rail), {'id', 'label', 'value', 'unit', 'description'})
            self.assertTrue(rail['label'])
            self.assertIn('- ' + rail['description'], prompt)  # the model and the dashboard read the same limits
        self.assertEqual(prompt, runtime.system_prompt())

    def test_quick_actions(self):
        actions = self.ok('agent.context')['quick_actions']
        self.assertGreaterEqual(len(actions), 3)
        self.assertEqual(len({action['id'] for action in actions}), len(actions))
        for action in actions:
            self.assertEqual(set(action), {'id', 'label', 'prompt', 'category'})
            self.assertTrue(all(isinstance(value, str) and value.strip() for value in action.values()))
            self.assertIn(action['category'], CATEGORIES)
            self.assertLessEqual(len(action['prompt']), 8000)

    def test_tool_count_and_categories(self):
        context, specs = self.ok('agent.context'), REGISTRY.select('agent')
        self.assertIs(context['runtime_available'], True)
        self.assertEqual(context['tool_count'], len(specs))
        self.assertEqual({c['id']: c['tool_count'] for c in context['tool_categories']},
                         {name: sum(s.category == name for s in specs) for name in {s.category for s in specs}})
        self.assertTrue(all(c['label'] == CATEGORIES[c['id']] for c in context['tool_categories']))

    def test_it_only_reads(self):
        server = self.provider()
        self.ok('agent.session.list')  # any operation creates the lock file of the application
        before = self.files()
        self.assertEqual(self.ok('agent.context'), self.ok('agent.context'))
        self.assertEqual((self.files(), self.worker.calls, server.requests), (before, [], []))

    def test_registered_without_arguments_for_operators(self):
        self.assertIn('agent.context', SCHEMAS)
        self.assertIs(OPERATION_SCHEMAS['agent.context']['additionalProperties'], False)
        self.assertNotIn('agent.context', VIEWER_OPERATIONS)
        self.failed('agent.context', {'verbose': True}, 'invalid_arguments')

    def test_no_provider(self):
        context = self.ok('agent.context')
        self.assertEqual(context['agent'], {'state': 'agent_not_configured', 'inference_enabled': False, 'active_runs': 0})
        self.assertEqual((len(context['safety_guardrails']), context['runtime_available']), (6, True))

    def test_registry_unavailable(self):
        class Broken:
            def select(self, *_args):
                raise RuntimeError('/private/path')
        with patch.object(runtime, 'REGISTRY', Broken()):
            context = self.ok('agent.context')
        self.assertEqual((context['runtime_available'], context['tool_count'], context['tool_categories']), (False, None, []))
        self.assertEqual(len(context['safety_guardrails']), 6)
        self.assertTrue(context['quick_actions'])
        self.assertNotIn('/private/path', json.dumps(context))

    def test_unreadable_configuration(self):
        with patch.object(self.store, 'settings', side_effect=OSError('/private/path')):
            context = self.ok('agent.context')
        self.assertEqual((context['agent']['state'], context['agent']['inference_enabled']), ('storage_invalid', False))
        self.assertNotIn('/private/path', json.dumps(context))


class ContextOverHttp(audit.Http):
    """Only the new request; the inherited tests run in agent_sessions_audit.py."""
    test_every_operation_over_http = test_csrf_and_operator_session_are_required = None
    test_registered_with_strict_schemas = None

    def context(self, status=200, **headers):
        response = self.post('/api/operations', {'operation': 'agent.context', 'args': {}}, **headers)
        self.assertEqual(response.status, status)
        return json.loads(response.read())

    def test_over_http(self):
        self.assertIs(self.context()['result']['direct_apply_enabled'], True)
        self.context(401, Cookie='')
        for session in self.server.sessions.values():
            session['role'] = 'viewer'
        self.assertEqual(self.context(403)['error']['code'], 'operator_session_required')


class Timeline(Case):
    def test_added_fields(self):
        (call, bad), (result, refused), _ = self.timeline(('room_create', {'name': 'Garage'}),
                                                          ('audio_volume_set', {'level': 999}))
        self.assertEqual(set(call), CALL_FIELDS | CALL_ADDED)
        self.assertEqual(set(result), RESULT_FIELDS | RESULT_ADDED)
        self.assertEqual({k: call[k] for k in CALL_ADDED}, {
            'tool_call_id': call['id'], 'tool_name': 'room_create', 'status': 'running', 'duration_ms': 0,
            'arguments': {'name': 'Garage'}})
        self.assertEqual((result['tool_call_id'], result['tool_name'], result['status'], result['arguments']),
                         (call['id'], 'room_create', 'ok', {'name': 'Garage'}))
        self.assertGreaterEqual(result['duration_ms'], 0)
        self.assertIn('Garage', result['result_summary'])
        self.assertEqual((bad['status'], refused['status'], refused['ok']), ('running', 'error', False))
        self.assertEqual(refused['result_summary'], refused['error']['message'])

    def test_without_timeline_nothing_changes(self):
        for timeline in (None, False):
            with self.subTest(timeline):
                (call,), (result,), record = self.timeline(('room_list', {}), timeline=timeline)
                self.assertEqual(call, {'type': 'tool_call', 'id': call['id'], 'name': 'room_list', 'summary': ''})
                self.assertEqual(set(result), RESULT_FIELDS)
                self.assertEqual([e['type'] for e in self.events if e['type'] != 'delta'],
                                 ['run_start', 'tool_call', 'tool_result', 'done'])
        # The option belongs to the stream: the saved conversation is the same with it.
        saved = self.timeline(('room_list', {}))[2]
        self.assertEqual([set(i) for i in saved['items']], [set(i) for i in record['items']])
        self.assertEqual(set(saved['runs'][0]['tool_calls'][0]), set(record['runs'][0]['tool_calls'][0]))

    def test_timeline_is_a_boolean(self):
        record = self.ok('agent.session.create')
        for value in ('true', 1, None, {}):
            self.failed('agent.run', {'id': record['id'], 'expected_version': 1, 'message': 'x', 'timeline': value},
                        'invalid_arguments')

    def test_long_values_are_cut(self):
        text = 'x' * 9000
        (call,), (result,), _ = self.timeline(('room_create', {'name': text}),
                                              execute=lambda *_: {'ok': True, 'result': {'text': text}})
        for event in (call, result):
            self.assertIs(event['arguments']['truncated'], True)
            self.assertLessEqual(len(event['arguments']['text']), runtime.MAX_EVENT_ARGUMENT_CHARS)
        self.assertLessEqual(len(result['result_summary']), runtime.MAX_EVENT_RESULT_CHARS)


class Redaction(Case):
    ARGUMENTS = {'name': 'Garage', 'api_key': SECRETS['api_key'], 'password': SECRETS['password'],
                 'notes': [f"Authorization: Bearer {SECRETS['bearer']}", 'key ' + SECRETS['provider'],
                           'http://user:' + SECRETS['url'] + '@localhost/', SECRETS['jwt']],
                 'nested': {'token': SECRETS['token']}}

    def clean(self, value):
        text = json.dumps(value)
        for kind, secret in SECRETS.items():
            self.assertNotIn(secret, text, kind)

    def test_events_and_saved_views(self):
        for ok in (True, False):
            with self.subTest(ok=ok):
                leak = json.dumps(self.ARGUMENTS)
                envelope = {'ok': True, 'result': self.ARGUMENTS} if ok else {
                    'ok': False, 'error': {'code': 'refused', 'message': leak}}
                (call,), (result,), record = self.timeline(('room_create', self.ARGUMENTS), execute=lambda *_: envelope)
                self.clean(self.events)
                self.assertEqual(call['arguments']['name'], 'Garage')
                self.assertEqual(call['arguments']['password'], '[redacted]')
                self.assertEqual(result['arguments'], call['arguments'])
                self.assertIn('Garage', result['result_summary'])
                self.clean(record)
                saved = self.ok('agent.session.get', {'id': record['id']})
                self.clean(saved)
                self.assertEqual(saved['items'][1]['tool_calls'][0]['arguments'], call['arguments'])
        self.clean(self.ok('agent.session.list'))

    def test_events_without_timeline(self):
        self.timeline(('room_create', self.ARGUMENTS), timeline=None, execute=lambda *_: {'ok': True, 'result': None})
        self.clean(self.events)

    def test_the_tool_still_gets_the_original_arguments(self):
        seen = []
        self.timeline(('room_create', self.ARGUMENTS),
                      execute=lambda _name, arguments: seen.append(arguments) or {'ok': True, 'result': None})
        self.assertEqual(seen, [self.ARGUMENTS])

    def test_a_conversation_saved_by_an_older_version(self):
        identifier = self.legacy(items=[
            {'role': 'user', 'content': 'x', 'created_at': 1.0},
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'id': 't1', 'name': 'room_create', 'arguments': self.ARGUMENTS}, {'id': 't2', 'name': 'room_list'}, None]}])
        self.clean(self.ok('agent.session.get', {'id': identifier}))

    def test_values_that_are_not_json(self):
        for value in (float('nan'), object(), [1], None):
            self.assertEqual(runtime.redacted_arguments(value), {})


if __name__ == '__main__':
    unittest.main(verbosity=2)
