"""Managing saved conversations, their audit export, and what each turn changed.

Standard library only: scripted providers and the in-memory worker of tests/agent_runtime.py, no network
beyond loopback. Everything goes through Application.execute or the real web server.
"""
import http.client
import json
import os
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_runtime as base  # tests/agent_runtime.py; also provides jsonschema when it is missing
from garage_audio import agent_runtime as runtime
from garage_audio.agent_harness import OPERATION_SCHEMAS
from garage_audio.agent_runtime import Call, Reply, Run
from garage_audio.application import SCHEMAS, VIEWER_OPERATIONS
from garage_audio.capability_registry import READ, REGISTRY
from garage_audio.webserver import Server

SESSION = 'agent.session.'
MISSING = 'f' * 32
SECRETS = {'provider': 'sk-ant-synthetic0123456789abcdef', 'password': 'hunter2-synthetic', 'api_key': 'plain-synthetic-key',
           'token': 'synthetic-token-value', 'bearer': 'syntheticbearer0123456789',
           'jwt': 'eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0.c2lnbmF0dXJl', 'url': 'url-pass-synthetic'}


class Case(base.Case):
    def script(self, *replies):
        """A provider that gives these replies in order. An exception is raised instead."""
        replies, self.seen = list(replies), []

        def provider(items, final, run):
            self.seen.append(len(items))
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        os.environ['ANTHROPIC_API_KEY'] = base.KEY
        self.store.provider_factory = lambda settings: provider

    def turn(self, *calls, record=None, events=None, message='Go'):
        """One run that makes these (tool, arguments) calls, then answers."""
        self.script(Reply(calls=[Call(f'c{n}', name, arguments) for n, (name, arguments) in enumerate(calls)]),
                    Reply('Done.'))
        return self.reply(message, record, events)

    def changes(self, *calls, record=None):
        return self.turn(*calls, record=record)['items'][-1].get('changes_made', [])

    def file(self, identifier):
        return Path(self.temp.name) / 'state' / 'agent-sessions' / (identifier + '.json')

    def legacy(self, **fields):
        """A file exactly as an older version wrote it: no title, no durations, no changes."""
        identifier = fields.pop('id', 'a' * 32)
        record = {'id': identifier, 'version': 3, 'name': 'Conversation', 'room_id': None, 'created_at': 100.0,
                  'updated_at': 250.0, 'state': 'completed', 'last_error': None,
                  'items': [{'role': 'user', 'content': 'Make it  louder\nplease', 'created_at': 110.0},
                            {'role': 'assistant', 'content': '', 'tool_calls': [
                                {'id': 't1', 'name': 'audio_volume_set', 'arguments': {'level': 40}},
                                {'id': 't2', 'name': 'room_list', 'arguments': {}}]},
                            {'role': 'tool', 'tool_call_id': 't1', 'name': 'audio_volume_set', 'ok': True,
                             'content': '{"ok": true, "result": {}}'},
                            {'role': 'tool', 'tool_call_id': 't2', 'name': 'room_list', 'ok': True,
                             'content': '{"ok": true, "result": []}'},
                            {'role': 'assistant', 'content': 'Done.'}],
                  'runs': [{'id': 'b' * 32, 'state': 'completed', 'created_at': 110.0, 'finished_at': 200.0,
                            'provider': 'openai', 'model': 'm', 'usage': None, 'error': None, 'tool_calls': [
                                {'id': 't1', 'name': 'audio_volume_set', 'ok': True, 'error': None},
                                {'id': 't2', 'name': 'room_list', 'ok': True, 'error': None}]}], **fields}
        path = self.file(identifier)
        path.write_text(json.dumps({k: v for k, v in record.items() if v is not ...}))
        path.chmod(0o600)
        return identifier


class Listing(Case):
    def test_counts_and_activity(self):
        record = self.turn(('room_list', {}), ('room_create', {'name': 'Garage'}), ('audio_volume_set', {'level': 999}),
                           message='Create a room')
        entry, = self.ok(SESSION + 'list')
        self.assertEqual({k: entry[k] for k in ('id', 'title', 'message_count', 'mutating_tool_call_count')},
                         {'id': record['id'], 'title': 'Create a room', 'message_count': 2, 'mutating_tool_call_count': 2})
        self.assertEqual((entry['created_at'], entry['updated_at']), (record['created_at'], record['updated_at']))
        self.assertEqual(entry['last_activity'], record['runs'][-1]['finished_at'])
        self.assertFalse({'items', 'runs'} & set(entry))

    def test_sorted_by_activity_and_a_rename_is_not_activity(self):
        old = self.legacy()
        new = self.ok(SESSION + 'create')
        self.ok(SESSION + 'rename', {'id': old, 'expected_version': 3, 'title': 'Renamed'})
        listed = self.ok(SESSION + 'list')
        self.assertEqual([r['id'] for r in listed], [new['id'], old])
        self.assertEqual(listed[1]['last_activity'], 200.0)
        self.assertGreater(listed[1]['updated_at'], 250.0)
        self.assertEqual((listed[0]['message_count'], listed[0]['last_activity']), (0, new['created_at']))

    def test_legacy_record(self):
        identifier = self.legacy()
        before = self.file(identifier).read_bytes()
        entry, = self.ok(SESSION + 'list')
        self.assertEqual((entry['title'], entry['message_count'], entry['mutating_tool_call_count'], entry['last_activity']),
                         ('Make it louder please', 2, 1, 200.0))
        self.assertEqual(self.file(identifier).read_bytes(), before)  # reading does not migrate the file
        calls = self.ok(SESSION + 'export', {'id': identifier})['tool_calls']
        self.assertEqual([(c['tool'], c['mutating'], c['duration_ms']) for c in calls],
                         [('audio_volume_set', True, None), ('room_list', False, None)])
        self.script(Reply('Again.'))
        record = self.reply('More', self.ok(SESSION + 'get', {'id': identifier}))
        self.assertEqual((record['title'], record['items'][-1]['content']), ('Make it louder please', 'Again.'))

    def test_sparse_and_null_legacy_fields(self):
        for number, fields in enumerate((
                dict.fromkeys(('version', 'name', 'room_id', 'updated_at', 'state', 'last_error', 'items', 'runs'), ...),
                {'items': None, 'runs': None, 'name': None, 'updated_at': None}, {'name': 7, 'created_at': None})):
            with self.subTest(fields):
                identifier = self.legacy(id=str(number) * 32, **fields)
                entry = next(r for r in self.ok(SESSION + 'list') if r['id'] == identifier)
                self.assertIsInstance(entry['title'], str)
                self.assertIsInstance(entry['last_activity'], (int, float))
                self.ok(SESSION + 'export', {'id': identifier})

    def test_a_name_given_by_a_person_is_the_title(self):
        self.legacy(name='Bass tuning')
        self.assertEqual(self.ok(SESSION + 'list')[0]['title'], 'Bass tuning')

    def test_derived_title_is_short_and_carries_no_credential(self):
        self.script(Reply('Ok.'))
        title = self.reply(f"api_key={SECRETS['api_key']} " + 'word ' * 50)['title']
        self.assertLessEqual(len(title), 60)
        self.assertNotIn(SECRETS['api_key'], title)


class Managing(Case):
    def test_rename(self):
        record = self.ok(SESSION + 'create')
        renamed = self.ok(SESSION + 'rename', {'id': record['id'], 'expected_version': 1,
                                               'title': '  Bass\n\ttuning\u202e\u200b\x07  '})
        self.assertEqual((renamed['title'], renamed['name'], renamed['version']), ('Bass tuning', 'Bass tuning', 2))
        self.script(Reply('Ok.'))
        self.assertEqual(self.reply('First message', renamed)['title'], 'Bass tuning')

    def test_rename_refusals_change_nothing(self):
        record = self.ok(SESSION + 'create')
        before = self.file(record['id']).read_bytes()
        for title in ('', '   ', '\u200b\u202e', 'x' * 121, 7, None, ['x']):
            with self.subTest(title):
                self.failed(SESSION + 'rename', {'id': record['id'], 'expected_version': 1, 'title': title}, 'invalid_arguments')
        self.failed(SESSION + 'rename', {'id': record['id'], 'expected_version': 9, 'title': 'x'}, 'version_conflict')
        self.assertEqual(self.file(record['id']).read_bytes(), before)

    def test_clear_keeps_the_conversation(self):
        record = self.turn(('room_create', {'name': 'Garage'}), message='Create a room')
        cleared = self.ok(SESSION + 'clear', {'id': record['id'], 'expected_version': record['version']})
        self.assertEqual((cleared['items'], cleared['runs'], cleared['state'], cleared['last_error']), ([], [], 'idle', None))
        self.assertEqual({k: cleared[k] for k in ('id', 'title', 'created_at')}, {k: record[k] for k in ('id', 'title', 'created_at')})
        self.assertNotIn('room_create', self.file(record['id']).read_text())
        entry, = self.ok(SESSION + 'list')
        self.assertEqual((entry['message_count'], entry['mutating_tool_call_count'], entry['last_activity']),
                         (0, 0, cleared['cleared_at']))
        self.script(Reply('Fresh.'))
        again = self.reply('Something else', cleared)
        self.assertEqual((again['title'], len(again['items'])), ('Create a room', 2))

    def test_stale_versions(self):
        record = self.ok(SESSION + 'create')
        for operation in ('clear', 'delete'):
            self.failed(SESSION + operation, {'id': record['id'], 'expected_version': 2}, 'version_conflict')

    def test_delete(self):
        record, other = self.ok(SESSION + 'create'), self.ok(SESSION + 'create')
        args = {'id': record['id'], 'expected_version': 1}
        self.assertEqual(self.ok(SESSION + 'delete', args), {'deleted': True, 'id': record['id']})
        self.assertFalse(self.file(record['id']).exists())
        self.assertEqual([r['id'] for r in self.ok(SESSION + 'list')], [other['id']])
        self.failed(SESSION + 'delete', args, 'not_found')

    def test_unsafe_and_unknown_ids(self):
        outside = Path(self.temp.name) / 'state' / 'outside.json'
        outside.write_text('{}')
        for operation, extra in (('delete', {'expected_version': 1}), ('clear', {'expected_version': 1}), ('export', {}),
                                 ('rename', {'expected_version': 1, 'title': 'x'})):
            for identifier in ('../outside', '..', '/etc/passwd', '', 'A' * 32, 'a' * 31, 'a' * 32 + '\n',
                               'a' * 32 + '/../x', 'a' * 32 + '\0', None, 7, ['a' * 32]):
                with self.subTest(operation=operation, id=identifier):
                    self.failed(SESSION + operation, {'id': identifier, **extra}, 'invalid_arguments')
            self.failed(SESSION + operation, {'id': MISSING, **extra}, 'not_found')
        self.assertEqual(outside.read_text(), '{}')

    def test_active_conversation(self):
        record = self.ok(SESSION + 'create')
        run = Run(record['id'])
        self.store.runs[record['id']] = run
        before = self.file(record['id']).read_bytes()
        for operation in ('delete', 'clear'):
            self.failed(SESSION + operation, {'id': record['id'], 'expected_version': 1}, 'agent_busy')
        self.assertEqual(self.file(record['id']).read_bytes(), before)
        self.store._release(run)
        self.ok(SESSION + 'clear', {'id': record['id'], 'expected_version': 1})
        self.ok(SESSION + 'delete', {'id': record['id'], 'expected_version': 2})

    def test_rename_during_a_real_run_survives_it(self):
        record, seen = self.ok(SESSION + 'create'), []

        def on_event(event):
            if event['type'] == 'run_start':
                args = {'id': record['id'], 'expected_version': event['version']}
                for operation in ('delete', 'clear'):
                    seen.append(self.failed(SESSION + operation, args, 'agent_busy')['code'])
                self.ok(SESSION + 'rename', {**args, 'title': 'Named meanwhile'})
        self.script(Reply('Ok.'))
        result = self.app.execute('agent.run', {'id': record['id'], 'expected_version': 1, 'message': 'Hi'}, on_event)
        self.assertTrue(result['ok'], result)
        self.assertEqual((seen, result['result']['title'], result['result']['state']),
                         (['agent_busy'] * 2, 'Named meanwhile', 'completed'))


class Export(Case):
    def test_transcript_and_audit_log(self):
        record = self.turn(('room_create', {'name': 'Garage'}), ('audio_volume_set', {'level': 999}), ('room_list', {}))
        document = self.ok(SESSION + 'export', {'id': record['id']})
        self.assertEqual((document['format'], document['format_version']), ('garage-audio-agent-session', 1))
        self.assertEqual({k: document['session'][k] for k in ('id', 'title', 'message_count', 'mutating_tool_call_count')},
                         {'id': record['id'], 'title': 'Go', 'message_count': 2, 'mutating_tool_call_count': 2})
        self.assertEqual([(m['role'], m['content']) for m in document['messages']], [('user', 'Go'), ('assistant', 'Done.')])
        self.assertEqual(document['messages'][-1]['changes_made'], record['items'][-1]['changes_made'])
        calls = document['tool_calls']
        self.assertEqual([(c['sequence'], c['tool'], c['mutating'], c['status']) for c in calls],
                         [(1, 'room_create', True, 'ok'), (2, 'audio_volume_set', True, 'error'), (3, 'room_list', False, 'ok')])
        self.assertEqual((calls[0]['arguments'], calls[0]['result']['ok']), ({'name': 'Garage'}, True))
        self.assertEqual((calls[0]['error'], calls[1]['error']['code']), (None, 'out_of_range'))
        self.assertTrue(all(type(c['duration_ms']) is int and c['run_id'] == record['runs'][0]['id'] for c in calls))
        self.assertEqual(document['runs'][0]['tool_call_ids'], [c['id'] for c in calls])
        self.assertEqual(self.ok(SESSION + 'get', {'id': record['id']}), record)  # an export changes nothing

    def test_credentials_are_redacted_everywhere(self):
        s = SECRETS
        identifier = self.legacy(
            name=f"password: {s['password']}", last_error={'code': 'x', 'message': f"token={s['token']}", 'requirements': []},
            items=[{'role': 'user', 'content': f"Use {s['provider']} and Bearer {s['bearer']}", 'created_at': 110.0},
                   {'role': 'assistant', 'content': f"I saw {s['jwt']}", 'native': {'thinking': 'private reasoning'},
                    'tool_calls': [{'id': 't1', 'name': 'room_create', 'arguments': {
                        'name': 'Garage', 'api_key': s['api_key'], 'nested': [{'access_token': s['token'], 'password': s['password']}]}}]},
                   {'role': 'tool', 'tool_call_id': 't1', 'name': 'room_create', 'ok': True, 'content': json.dumps(
                       {'ok': True, 'result': {'url': f"http://user:{s['url']}@garage.lan/x", 'client_secret': s['token'],
                                               'note': f"password={s['password']}", 'name': 'Garage'}})},
                   {'role': 'assistant', 'content': f"api_key: {s['api_key']}"}])
        document = self.ok(SESSION + 'export', {'id': identifier})
        text = json.dumps(document)
        for name, secret in s.items():
            with self.subTest(name):
                self.assertNotIn(secret, text)
        self.assertNotIn('private reasoning', text)
        call, = document['tool_calls']
        self.assertEqual(call['arguments'], {'name': 'Garage', 'api_key': '[redacted]',
                                             'nested': [{'access_token': '[redacted]', 'password': '[redacted]'}]})
        self.assertEqual((call['result']['result']['name'], call['result']['result']['client_secret']), ('Garage', '[redacted]'))

    def test_what_cannot_be_checked_is_not_exported(self):
        identifier = self.legacy()
        original = base.agent_guard.redact
        with base.patch.object(base.agent_guard, 'redact',
                               lambda text: base.agent_guard.WITHHELD if text.startswith('{"format"') else original(text)):
            self.failed(SESSION + 'export', {'id': identifier}, 'export_unavailable')


class Changes(Case):
    def revertible_worker(self):
        """Give the in-memory worker the one step back that the real one has."""
        def request(operation, arguments=None):
            if operation == 'audio.config.revert':
                self.worker.configuration, self.worker.previous = self.worker.previous, None
                self.worker.revision += 1
                return {'revision': self.worker.revision, 'configuration': self.worker.configuration}
            result = self.worker(operation, arguments)
            return {**result, 'proposal_id': 'a' * 64} if operation == 'audio.config.get' else result
        patcher = base.patch.object(base.audio_public, 'request', request)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_every_agent_tool_that_is_not_a_read_has_a_label(self):
        mutating = {spec.name for spec in REGISTRY.select('agent') if spec.access_level != READ}
        self.assertEqual(set(runtime.LABELS), mutating)
        self.assertFalse(runtime.is_mutating('audio_ab_compare', {'action': 'status'}))
        self.assertFalse(runtime.is_mutating('no_such_tool'))

    def test_dsp_change_can_be_reverted(self):
        events = []
        record = self.turn(('dsp_status', {}), ('audio_preset_apply', {'preset': 'flat'}), events=events)
        answer = record['items'][-1]
        change = dict(*answer['changes_made'])  # exactly one: the read is not in it
        self.assertGreaterEqual(change.pop('duration_ms'), 0)
        self.assertEqual(change, {'tool': 'audio_preset_apply', 'label': 'Switched preset', 'target': 'Reference / Flat',
                                  'status': 'ok',
                                  'error': None, 'changed': True, 'revert_available': True, 'revert_action': 'dsp_revert',
                                  'dsp_revision': self.worker.revision})
        summary = answer['change_summary']
        self.assertEqual((summary['dsp_revert_available'], summary['revert_action'], summary['mutating_calls'], summary['failed']),
                         (True, 'dsp_revert', 1, 0))
        done = events[-1]
        self.assertEqual((done['type'], done['changes_made'], done['change_summary']),
                         ('done', answer['changes_made'], summary))
        self.assertEqual(self.ok(SESSION + 'get', {'id': record['id']})['items'][-1], answer)  # stored too

    def test_other_changes_and_failures_cannot(self):
        record = self.turn(('room_create', {'name': 'Garage'}), ('audio_volume_set', {'level': 999}),
                           ('dsp_eq_set', {'channel': 'nowhere'}))
        made = record['items'][-1]['changes_made']
        self.assertEqual([(c['label'], c['target'], c['status'], c['revert_available'], c['revert_action']) for c in made],
                         [('Created a room', 'Garage', 'ok', False, None), ('Set the volume', '999%', 'error', False, None),
                          ('Applied EQ filters', 'Nowhere', 'error', False, None)])
        self.assertTrue(made[1]['error'] and made[2]['error'])
        self.assertIsNone(made[0]['error'])
        summary = record['items'][-1]['change_summary']
        self.assertEqual((summary['dsp_revert_available'], summary['failed'], summary['mutating_calls']), (False, 2, 3))

    def test_only_the_last_dsp_change_offers_the_one_step_back(self):
        change = {'channel': 'left', 'filters': [{'freq': 100, 'q': 1, 'gain': -2}]}
        made = self.changes(('audio_preset_apply', {'preset': 'flat'}), ('dsp_eq_set', change), ('room_create', {'name': 'x'}))
        self.assertEqual([(c['status'], c['revert_available']) for c in made], [('ok', False), ('ok', True), ('ok', False)])
        # A refused revert undid nothing, so the change before it still offers one.
        made = self.changes(('audio_preset_apply', {'preset': 'flat'}), ('dsp_revert', {}))
        self.assertEqual([(c['status'], c['revert_available']) for c in made], [('ok', True), ('error', False)])
        self.revertible_worker()
        made = self.changes(('dsp_eq_set', change), ('dsp_revert', {}))
        self.assertEqual([(c['label'], c['status'], c['revert_available']) for c in made],
                         [('Applied EQ filters', 'ok', False), ('Reverted DSP', 'ok', False)])

    def test_labels_and_targets(self):
        def described(name, arguments, result=None):
            entry = runtime.describe_change(name, arguments, {'ok': True, 'result': result or {}}, 5)
            return entry['label'], entry['target'], entry['duration_ms']
        for name, arguments, expected in (
                ('audio_mute_set', {'muted': True}, ('Changed mute', 'Muted', 5)),
                ('audio_sub_trim_set', {'trim_db': -3.0}, ('Adjusted subwoofer trim', 'Subwoofer, -3 dB', 5)),
                ('audio_speaker_align_set', {'speakers': {'left': {'delay_ms': 1}}}, ('Adjusted speaker delay', 'Left', 5)),
                ('audio_crossover_set', {'frequency_hz': 80}, ('Changed the crossover', '80 Hz', 5)),
                ('playback_sleep_timer_set', {'minutes': 0}, ('Set the sleep timer', 'Off', 5)),
                ('playback_stop', {}, ('Stopped playback', None, 5)),
                ('room_create', {'name': f"x token={SECRETS['token']}\u202e\n" + 'y' * 200}, None)):
            with self.subTest(name):
                actual = described(name, arguments)
                if expected:
                    self.assertEqual(actual, expected)
                else:
                    self.assertNotIn(SECRETS['token'], actual[1])
                    self.assertLessEqual(len(actual[1]), runtime.MAX_TARGET_CHARS)
                    self.assertNotRegex(actual[1], '[\n\u202e]')

    def test_a_turn_without_changes_has_no_summary(self):
        answer = self.turn(('room_list', {}))['items'][-1]
        self.assertFalse({'changes_made', 'change_summary'} & set(answer))

    def test_a_failed_run_still_reports_what_it_changed(self):
        self.script(Reply(calls=[Call('a', 'room_create', {'name': 'Garage'})]),
                    runtime.AgentFailure('agent_unavailable', 'Synthetic'))
        record, events = self.ok(SESSION + 'create'), []
        self.assertFalse(self.say('Go', record, events)['ok'])
        self.assertEqual((events[-1]['type'], events[-1]['changes_made'][0]['tool']), ('error', 'room_create'))
        stored = self.ok(SESSION + 'get', {'id': record['id']})['items']
        self.assertEqual([i['changes_made'][0]['target'] for i in stored if 'changes_made' in i], ['Garage'])

    def test_providers_never_see_the_summary(self):
        for kind, answer in (('anthropic', base.claude), ('openai', base.gpt)):
            with self.subTest(kind):
                server = self.provider(answer('', [('t1', 'room_create', {'name': kind})]), answer('Done.'), answer('Yes.'),
                                       kind=kind, GARAGE_AGENT_MODEL='m')
                record = self.reply('Go')
                self.assertIn('changes_made', record['items'][-1])
                self.reply('Sure?', record)
                self.assertEqual(len(server.requests), 3)
                sent = json.dumps(server.requests[-1]['body'])
                self.assertNotIn('changes_made', sent)
                self.assertNotIn('change_summary', sent)


class Http(Case):
    def setUp(self):
        super().setUp()
        self.server = Server(('127.0.0.1', 0), self.app, base.WEB_TOKEN, Path(__file__).resolve().parents[1] / 'web')
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()
        self.addCleanup(lambda: (self.server.shutdown(), self.server.server_close()))
        self.headers = {}
        response = self.post('/api/login', {'token': base.WEB_TOKEN})
        self.headers = {'Cookie': response.getheader('Set-Cookie').split(';')[0],
                        'X-CSRF-Token': json.loads(response.read())['result']['csrf']}

    def post(self, path, body, **headers):
        port = self.server.server_address[1]
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        self.addCleanup(connection.close)
        connection.request('POST', path, json.dumps(body), {'Origin': f'http://127.0.0.1:{port}',
                                                           'Content-Type': 'application/json', **self.headers, **headers})
        return connection.getresponse()

    def call(self, operation, args, status=200, **headers):
        response = self.post('/api/operations', {'operation': SESSION + operation, 'args': args}, **headers)
        self.assertEqual(response.status, status)
        return json.loads(response.read())

    def test_every_operation_over_http(self):
        identifier = self.call('create', {})['result']['id']
        args = {'id': identifier, 'expected_version': 1}
        self.assertEqual(self.call('rename', {**args, 'title': 'Mine'})['result']['title'], 'Mine')
        self.assertEqual(self.call('list', {})['result'][0]['title'], 'Mine')
        self.assertEqual(self.call('export', {'id': identifier})['result']['session']['title'], 'Mine')
        self.assertEqual(self.call('clear', args)['error']['code'], 'version_conflict')
        self.assertEqual(self.call('clear', {**args, 'expected_version': 2})['result']['version'], 3)
        self.assertEqual(self.call('export', {'id': '../x'})['error']['code'], 'invalid_arguments')
        self.assertEqual(self.call('delete', {**args, 'expected_version': 3})['result'], {'deleted': True, 'id': identifier})
        self.assertEqual(self.call('export', {'id': identifier})['error']['code'], 'not_found')

    def test_csrf_and_operator_session_are_required(self):
        record = self.ok(SESSION + 'create')
        args = {'id': record['id'], 'expected_version': 1}
        operations = (('rename', {**args, 'title': 'x'}), ('clear', args), ('delete', args), ('export', {'id': record['id']}))
        for operation, arguments in operations:
            self.assertEqual(self.call(operation, arguments, 403, **{'X-CSRF-Token': 'x'})['error']['code'], 'csrf_rejected')
            self.call(operation, arguments, 401, Cookie='')
        for session in self.server.sessions.values():
            session['role'] = 'viewer'
        for operation, arguments in operations:
            self.assertEqual(self.call(operation, arguments, 403)['error']['code'], 'operator_session_required')
        self.assertEqual(self.ok(SESSION + 'get', {'id': record['id']}), record)

    def test_registered_with_strict_schemas(self):
        for operation in ('rename', 'clear', 'delete', 'export'):
            name = SESSION + operation
            self.assertIn(name, SCHEMAS)
            self.assertIs(OPERATION_SCHEMAS[name]['additionalProperties'], False)
            self.assertNotIn(name, VIEWER_OPERATIONS)
            self.failed(name, {}, 'invalid_arguments')
            self.failed(name, {'id': MISSING, 'expected_version': 1, 'title': 'x', 'extra': 1}, 'invalid_arguments')


if __name__ == '__main__':
    unittest.main(verbosity=2)
