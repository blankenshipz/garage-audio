"""The on-platform agent: providers, tool loop, saved conversations, agent_ask and SSE.

Standard library only. The providers are loopback HTTP servers with scripted answers; no request
leaves this machine and no real model runs. When jsonschema is not installed, a small stand-in
backed by the repository's own validator lets the real Application and web server load.
"""
import http.client
import http.server
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import validate

try:
    import jsonschema  # noqa: F401
except ImportError:
    class ValidationError(Exception):
        pass

    class Draft202012Validator:
        def __init__(self, schema):
            self.schema = schema

        def validate(self, value):
            try:
                validate(self.schema, value)
            except OpsError as error:
                raise ValidationError(str(error)) from None

        def is_valid(self, value):
            try:
                self.validate(value)
            except ValidationError:
                return False
            return True

    module, exceptions = types.ModuleType('jsonschema'), types.ModuleType('jsonschema.exceptions')
    module.Draft202012Validator = Draft202012Validator
    module.exceptions, exceptions.ValidationError = exceptions, ValidationError
    sys.modules.update({'jsonschema': module, 'jsonschema.exceptions': exceptions})

from garage_audio import agent_guard, agent_runtime as runtime, audio_public
from garage_audio.agent_harness import FULL_ITEMS
from garage_audio.application import Application
from garage_audio.audio_config import DEFAULT
from garage_audio.capability_registry import REGISTRY
from garage_audio.webserver import Server

KEY = 'synthetic-key-0123456789'
MA_TOKEN = 'synthetic-ma-token-0123456789'
WEB_TOKEN = 'synthetic-web-token-0123456789'
VARIABLES = ('GARAGE_AGENT_PROVIDER', 'GARAGE_AGENT_MODEL', 'GARAGE_AGENT_BASE_URL', 'GARAGE_AGENT_API_KEY',
             'GARAGE_AGENT_TOKEN_FILE', 'ANTHROPIC_API_KEY', 'OPENAI_API_KEY',
             'GARAGE_AGENT_RUNS_PER_HOUR', 'GARAGE_AGENT_RUNS_PER_DAY', 'GARAGE_AGENT_TOKENS_PER_DAY')


# ---- scripted servers ----------------------------------------------------------------------
class Loopback(http.server.ThreadingHTTPServer):
    """Answers each POST with the next step: (status, content type, chunks) or a callable(handler)."""
    daemon_threads = True

    def __init__(self, steps=()):
        self.steps, self.requests = list(steps), []
        super().__init__(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server_address[1]}'
        threading.Thread(target=self.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append({'path': self.path, 'headers': dict(self.headers.items()), 'body': body})
        step = self.server.steps.pop(0) if self.server.steps else (500, 'application/json', [b'{}'])
        if callable(step):
            return step(self)
        self.answer(*step)

    def answer(self, status, kind, chunks, **headers):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        for name, value in headers.items():
            self.send_header(name.replace('_', '-'), value)
        self.end_headers()
        for chunk in chunks:
            self.wfile.write(chunk)
            self.wfile.flush()


def frames(*events, named=False):
    return [((f"event: {e['type']}\n" if named else '') + 'data: ' + json.dumps(e) + '\n\n').encode() for e in events]


def claude(text='', tools=(), stop=None, thinking=None):
    """One streamed Messages API answer."""
    events, index = [{'type': 'message_start', 'message': {'usage': {'input_tokens': 10, 'cache_read_input_tokens': 5}}},
                     {'type': 'ping'}], 0

    def block(start, *deltas):
        nonlocal index
        events.append({'type': 'content_block_start', 'index': index, 'content_block': start})
        events.extend({'type': 'content_block_delta', 'index': index, 'delta': d} for d in deltas)
        events.append({'type': 'content_block_stop', 'index': index})
        index += 1
    if thinking:
        block({'type': 'thinking', 'thinking': '', 'signature': ''}, {'type': 'signature_delta', 'signature': thinking})
    if text:
        middle = len(text) // 2
        block({'type': 'text', 'text': ''}, *({'type': 'text_delta', 'text': t} for t in (text[:middle], text[middle:])))
    for identifier, name, arguments in tools:
        raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
        block({'type': 'tool_use', 'id': identifier, 'name': name, 'input': {}},
              *({'type': 'input_json_delta', 'partial_json': p} for p in (raw[:3], raw[3:])))
    events += [{'type': 'message_delta', 'delta': {'stop_reason': stop or ('tool_use' if tools else 'end_turn')},
                'usage': {'output_tokens': 7}}, {'type': 'message_stop'}]
    return 200, 'text/event-stream; charset=utf-8', frames(*events, named=True)


def gpt(text='', tools=(), stop=None, done=True):
    """One streamed Chat Completions answer."""
    deltas = [{'content': c} for c in (text[:2], text[2:]) if c]
    for index, (identifier, name, arguments) in enumerate(tools):
        raw = json.dumps(arguments)
        deltas += [{'tool_calls': [{'index': index, 'id': identifier, 'type': 'function',
                                    'function': {'name': name, 'arguments': raw[:3]}}]},
                   {'tool_calls': [{'index': index, 'function': {'arguments': raw[3:]}}]}]
    events = [{'choices': [{'delta': d, 'finish_reason': None}]} for d in deltas]
    events.append({'choices': [{'delta': {}, 'finish_reason': stop or ('tool_calls' if tools else 'stop')}]})
    events.append({'choices': [], 'usage': {'prompt_tokens': 11, 'completion_tokens': 3}})
    return 200, 'text/event-stream', frames(*events) + ([b'data: [DONE]\n\n'] if done else [])


class Worker:
    """The device worker's public operations, in memory."""

    def __init__(self):
        self.calls, self.revision = [], 1
        self.configuration, self.previous, self.proposal = {**DEFAULT, 'correction': {
            'left': [{'freq': 80, 'q': 2, 'gain': -4}], 'right': [], 'sub': []}}, None, None

    def __call__(self, operation, arguments=None):
        self.calls.append(operation)
        if operation == 'audio.config.get':
            return {'configuration': self.configuration, 'previous': self.previous, 'revision': self.revision}
        if operation == 'audio.config.propose':
            self.proposal = arguments['configuration']
            return {'proposal_id': 'a' * 64, 'diff': {'correction': 'changed'}}
        if operation == 'audio.config.validate':
            return {'valid': True}
        if operation == 'audio.config.apply_direct':
            self.configuration, self.previous = self.proposal, self.configuration
            self.revision += 1
            return {'revision': self.revision}
        if operation in ('audio.status', 'audio.stop', 'audio.pause'):
            return {'state': 'stopped', 'deadline_remaining': None}
        raise audio_public.AudioFailure('audio_operation_rejected', 'Synthetic worker refuses this')


class Case(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='garage-agent-')
        self.addCleanup(self.temp.cleanup)
        self.worker = Worker()
        for patcher in (patch.dict(os.environ, {'GARAGE_DEPLOYMENT_MODE': 'docker'}),
                        patch.object(audio_public, 'request', self.worker)):
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in (*VARIABLES, 'GARAGE_MA_URL', 'GARAGE_MA_TOKEN', 'GARAGE_MA_TOKEN_FILE', 'GARAGE_MA_PLAYER_ID',
                     'MA_URL', 'MA_TOKEN_FILE'):
            os.environ.pop(name, None)
        self.app = Application(Path(self.temp.name) / 'state')
        self.store = self.app.agent_harness
        self.addCleanup(lambda: self.store.close())

    def provider(self, *steps, kind='anthropic', **environment):
        server = Loopback(steps)
        self.addCleanup(server.close)
        os.environ.update({'GARAGE_AGENT_PROVIDER': kind, 'GARAGE_AGENT_BASE_URL': server.url, **environment})
        if kind != 'openai_compatible':
            os.environ.setdefault('GARAGE_AGENT_API_KEY', KEY)
        else:
            os.environ.setdefault('GARAGE_AGENT_MODEL', 'llama3.1:8b')
        return server

    def ok(self, operation, args=None):
        envelope = self.app.execute(operation, args or {})
        self.assertTrue(envelope['ok'], envelope)
        return envelope['result']

    def failed(self, operation, args, code):
        envelope = self.app.execute(operation, args)
        self.assertFalse(envelope['ok'], envelope)
        self.assertEqual(envelope['error']['code'], code)
        return envelope['error']

    def say(self, message, record=None, events=None):
        record = record or self.ok('agent.session.create')
        return self.app.execute('agent.run', {'id': record['id'], 'expected_version': record['version'],
                                              'message': message}, None if events is None else events.append)

    def reply(self, *args, **kwargs):
        envelope = self.say(*args, **kwargs)
        self.assertTrue(envelope['ok'], envelope)
        return envelope['result']


# ---- provider selection --------------------------------------------------------------------
class Selection(unittest.TestCase):
    def resolve(self, saved=None, **environment):
        return runtime.resolve(environment, saved)

    def refused(self, code, saved=None, **environment):
        with self.assertRaises(runtime.AgentFailure) as caught:
            self.resolve(saved, **environment)
        self.assertEqual(caught.exception.code, code)
        self.assertNotIn(KEY, caught.exception.message + str(caught.exception.requirements))
        return caught.exception

    def test_provider_is_detected(self):
        for environment, provider, model, url in (
                ({'ANTHROPIC_API_KEY': KEY}, 'anthropic', 'claude-opus-5-6', 'https://api.anthropic.com/v1/messages'),
                ({'OPENAI_API_KEY': KEY}, 'openai', 'gpt-4.1-mini', 'https://api.openai.com/v1/chat/completions'),
                ({'GARAGE_AGENT_API_KEY': 'sk-ant-' + KEY}, 'anthropic', 'claude-opus-5-6',
                 'https://api.anthropic.com/v1/messages'),
                ({'GARAGE_AGENT_API_KEY': KEY}, 'openai', 'gpt-4.1-mini', 'https://api.openai.com/v1/chat/completions'),
                ({'GARAGE_AGENT_BASE_URL': 'http://ollama:11434', 'GARAGE_AGENT_MODEL': 'qwen3:8b'},
                 'openai_compatible', 'qwen3:8b', 'http://ollama:11434/v1/chat/completions'),
                ({'GARAGE_AGENT_BASE_URL': 'http://192.168.1.10:8000/v1/', 'GARAGE_AGENT_MODEL': 'org/m'},
                 'openai_compatible', 'org/m', 'http://192.168.1.10:8000/v1/chat/completions')):
            with self.subTest(environment):
                settings = self.resolve(**environment)
                self.assertEqual((settings.provider, settings.model, settings.url), (provider, model, url))
                self.assertNotIn(KEY, repr(settings))

    def test_explicit_choice_and_saved_choice(self):
        both = {'ANTHROPIC_API_KEY': KEY + 'a', 'OPENAI_API_KEY': KEY + 'o'}
        self.assertEqual(self.resolve(GARAGE_AGENT_PROVIDER='openai', **both).key, KEY + 'o')
        self.assertEqual(self.resolve(**both).key, KEY + 'a')
        saved = {'provider': 'openai', 'model': 'saved-model', 'max_turns': 3, 'timeout_seconds': 9}
        settings = self.resolve(saved, **both)
        self.assertEqual((settings.provider, settings.model, settings.max_turns, settings.timeout_seconds),
                         ('openai', 'saved-model', 3, 9))
        # A saved choice without its key does not switch the agent off, and its model stays with it.
        self.assertEqual(self.resolve(saved, ANTHROPIC_API_KEY=KEY).model, 'claude-opus-5-6')
        self.assertEqual(self.resolve(saved, GARAGE_AGENT_MODEL='env-model', **both).model, 'env-model')

    def test_a_vendor_key_never_goes_to_a_custom_server_by_detection(self):
        settings = self.resolve(ANTHROPIC_API_KEY=KEY, OPENAI_API_KEY=KEY, GARAGE_AGENT_MODEL='m',
                                GARAGE_AGENT_BASE_URL='http://localhost:1234/v1')
        self.assertEqual((settings.provider, settings.key), ('openai_compatible', None))

    def test_not_configured(self):
        self.refused('agent_not_configured')
        self.refused('agent_not_configured', **dict.fromkeys(VARIABLES, ''))
        self.refused('agent_not_configured', GARAGE_AGENT_PROVIDER='anthropic', OPENAI_API_KEY=KEY)
        self.refused('agent_not_configured', GARAGE_AGENT_PROVIDER='openai_compatible')
        self.refused('agent_not_configured', GARAGE_AGENT_BASE_URL='http://localhost:1/v1')  # no model
        self.refused('agent_not_configured', GARAGE_AGENT_BASE_URL='https://ai.example.com/v1', GARAGE_AGENT_MODEL='m')

    def test_unsafe_configuration_is_refused(self):
        for url in ('ftp://localhost', 'http://user:pw@localhost', 'http://localhost/v1?x=1', 'http://localhost:x', 'localhost'):
            self.refused('agent_base_url_invalid', GARAGE_AGENT_BASE_URL=url, GARAGE_AGENT_MODEL='m')
        self.refused('agent_base_url_invalid', GARAGE_AGENT_BASE_URL='http://ai.example.com/v1', GARAGE_AGENT_MODEL='m',
                     GARAGE_AGENT_API_KEY=KEY)
        self.refused('agent_provider_invalid', GARAGE_AGENT_PROVIDER='other', OPENAI_API_KEY=KEY)
        self.refused('agent_model_invalid', OPENAI_API_KEY=KEY, GARAGE_AGENT_MODEL='bad model')
        self.refused('agent_credential_invalid', OPENAI_API_KEY='two words here')

    def test_token_file_must_be_private(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'token'
            self.refused('agent_not_configured', GARAGE_AGENT_TOKEN_FILE=str(path))  # absent counts as unset
            path.write_text(KEY + '\n')
            path.chmod(0o600)
            settings = self.resolve(GARAGE_AGENT_TOKEN_FILE=str(path))
            self.assertEqual((settings.key, settings.credential_source), (KEY, 'GARAGE_AGENT_TOKEN_FILE'))
            path.chmod(0o644)
            self.refused('agent_credential_invalid', GARAGE_AGENT_TOKEN_FILE=str(path))
            path.chmod(0o600)
            link = Path(directory) / 'link'
            link.symlink_to(path)
            self.refused('agent_credential_invalid', GARAGE_AGENT_TOKEN_FILE=str(link))


class Prompt(unittest.TestCase):
    def test_prompt_and_tools_match_the_registry(self):
        prompt, names = runtime.system_prompt(), set(REGISTRY.names()) - {'agent_ask'}
        for name in names:
            self.assertIn(f'- {name}(', prompt)
        self.assertNotIn('agent_ask', prompt)
        for kind, tool_names in (('anthropic', lambda t: t['name']), ('openai', lambda t: t['function']['name'])):
            provider = runtime.Provider(runtime.resolve({'GARAGE_AGENT_PROVIDER': kind, 'GARAGE_AGENT_API_KEY': KEY}))
            self.assertEqual({tool_names(t) for t in provider.tools}, names)
            self.assertEqual(provider.system, prompt)

    def test_prompt_states_authority_and_limits_without_contradiction(self):
        prompt = runtime.system_prompt()
        for text in ('Make changes directly when asked', 'no approval step', 'limiter is always on', 'cut-only',
                     '-12 dBFS', 'after 4 hours'):
            self.assertIn(text, prompt)
        for text in ('cannot start', 'human approval', 'not approval', 'FILE-only', 'No correction'):
            self.assertNotIn(text, prompt)
        self.assertEqual(prompt, runtime.system_prompt())


# ---- wire formats --------------------------------------------------------------------------
class Wire(Case):
    def test_anthropic_tool_loop(self):
        server = self.provider(claude('Looking.', [('toolu_1', 'room_list', {}), ('toolu_2', 'dsp_status', {})],
                                      thinking='sig-1'), claude('You have no rooms.', thinking='sig-2'))
        events = []
        record = self.reply('Which rooms?', events=events)
        first, second = server.requests
        self.assertEqual(first['path'], '/v1/messages')
        headers = {k.lower(): v for k, v in first['headers'].items()}
        self.assertEqual((headers['x-api-key'], headers['anthropic-version']), (KEY, runtime.ANTHROPIC_VERSION))
        self.assertNotIn('authorization', headers)
        body = first['body']
        self.assertTrue(body['stream'])
        self.assertEqual(body['tool_choice'], {'type': 'auto'})
        self.assertEqual(body['system'][0]['text'], runtime.system_prompt())
        self.assertEqual(body['messages'], [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'Which rooms?', 'cache_control': {'type': 'ephemeral'}}]}])
        self.assertFalse({'temperature', 'top_p', 'thinking'} & set(body))
        assistant, results = second['body']['messages'][1:]
        self.assertEqual([b['type'] for b in assistant['content']], ['thinking', 'text', 'tool_use', 'tool_use'])
        self.assertEqual(assistant['content'][0], {'type': 'thinking', 'thinking': '', 'signature': 'sig-1'})
        self.assertEqual([(b['type'], b['tool_use_id'], b['is_error']) for b in results['content']],
                         [('tool_result', 'toolu_1', False), ('tool_result', 'toolu_2', False)])
        self.assertEqual(json.loads(results['content'][0]['content']),
                         {'untrusted_text': agent_guard.UNTRUSTED_NOTE, 'ok': True, 'result': [], 'error': None})
        self.assertEqual(record['state'], 'completed')
        self.assertEqual([i['role'] for i in record['items']], ['user', 'assistant', 'tool', 'tool', 'assistant'])
        self.assertEqual(record['items'][-1]['content'], 'You have no rooms.')
        self.assertNotIn('sig-1', json.dumps(record))  # reasoning blocks stay on the server
        self.assertEqual(record['runs'][0]['usage'], {'input_tokens': 30, 'output_tokens': 14})
        self.assertEqual([e['type'] for e in events], [
            'run_start', 'delta', 'delta', 'tool_call', 'tool_result', 'tool_call', 'tool_result', 'delta', 'delta', 'done'])

    def test_openai_and_compatible_tool_loop(self):
        for kind in ('openai', 'openai_compatible'):
            with self.subTest(kind):
                server = self.provider(gpt('', [('call_1', 'room_list', {})]), gpt('No rooms.'), kind=kind)
                if kind == 'openai_compatible':
                    os.environ.pop('GARAGE_AGENT_API_KEY')
                record = self.reply('Which rooms?')
                first, second = server.requests
                self.assertEqual(first['path'], '/v1/chat/completions')
                headers = {k.lower(): v for k, v in first['headers'].items()}
                self.assertEqual(headers.get('authorization'), 'Bearer ' + KEY if kind == 'openai' else None)
                self.assertEqual('max_completion_tokens' in first['body'], kind == 'openai')
                self.assertEqual([m['role'] for m in first['body']['messages']], ['system', 'user'])
                assistant, result = second['body']['messages'][2:]
                self.assertEqual(assistant['tool_calls'], [{'id': 'call_1', 'type': 'function', 'function': {
                    'name': 'room_list', 'arguments': '{}'}}])
                self.assertEqual((result['role'], result['tool_call_id']), ('tool', 'call_1'))
                self.assertEqual(record['items'][-1]['content'], 'No rooms.')

    def test_local_servers_that_bend_the_protocol(self):
        whole = {'choices': [{'message': {'content': None, 'tool_calls': [
            {'id': 'bad id!', 'function': {'name': 'room_list', 'arguments': {}}}]}, 'finish_reason': 'stop'}]}
        no_index = frames({'choices': [{'delta': {'tool_calls': [
            {'id': 'a', 'function': {'name': 'room_list', 'arguments': '{}'}},
            {'id': 'b', 'function': {'name': 'dsp_status', 'arguments': '{}'}}]}, 'finish_reason': 'stop'}]})
        server = self.provider((200, 'application/json', [json.dumps(whole).encode()]),
                               (200, 'text/event-stream', no_index), gpt('Done.', done=False), kind='openai_compatible')
        record = self.reply('Go')
        self.assertEqual([t['name'] for t in record['runs'][0]['tool_calls']], ['room_list', 'room_list', 'dsp_status'])
        self.assertRegex(server.requests[1]['body']['messages'][-1]['tool_call_id'], r'\A[a-zA-Z0-9_-]+\Z')

    def test_anthropic_answer_without_streaming(self):
        self.provider((200, 'application/json', [json.dumps({'content': [{'type': 'text', 'text': 'Hi.'}],
                                                            'stop_reason': 'end_turn', 'usage': {}}).encode()]))
        self.assertEqual(self.reply('Hello')['items'][-1]['content'], 'Hi.')

    def test_provider_errors_are_explained_without_the_key(self):
        def answer(status, message):
            return status, 'application/json', [json.dumps({'error': {'message': message}}).encode()]
        for step, code in ((answer(401, 'bad key ' + KEY), 'agent_auth_failed'), (answer(404, 'x'), 'agent_model_not_found'),
                           (answer(400, f'no credit {KEY}'), 'agent_request_rejected'),
                           ((302, 'text/plain', []), 'agent_provider_error'),
                           ((200, 'text/event-stream', [b'data: {broken\n\n']), 'agent_provider_error'),
                           ((200, 'text/event-stream', frames({'type': 'message_start', 'message': {}})), 'agent_provider_error'),
                           (claude('', stop='refusal'), 'agent_refused'), (claude(''), 'agent_empty_reply')):
            with self.subTest(code):
                self.provider(step)
                session, events = self.ok('agent.session.create'), []
                envelope = self.say('Hello', session, events)
                self.assertEqual(envelope['error']['code'], code)
                self.assertEqual([e['type'] for e in events], ['run_start', 'error'])
                stored = self.ok('agent.session.get', {'id': session['id']})
                self.assertEqual((stored['state'], stored['last_error']['code']), ('failed', code))
                self.assertEqual([i['content'] for i in stored['items']], ['Hello'])
                self.assertNotIn(KEY, json.dumps([envelope, events, stored]))

    def test_unreachable_server(self):
        self.provider().close()
        self.assertEqual(self.say('Hello')['error']['code'], 'agent_unreachable')

    def test_busy_provider_is_retried(self):
        server = self.provider(lambda h: h.answer(529, 'application/json', [b'{}'], Retry_After='0'), claude('Hi.'))
        self.assertEqual(self.reply('Hello')['items'][-1]['content'], 'Hi.')
        self.assertEqual(len(server.requests), 2)

    def test_output_limits(self):
        with patch.object(runtime, 'MAX_TEXT_BYTES', 10):
            self.provider(claude('far too long an answer'))
            self.assertEqual(self.say('Hello')['error']['code'], 'agent_output_limit')
        with patch.object(runtime, 'MAX_RESPONSE_BYTES', 50):
            self.provider(claude('Hi.'))
            self.assertEqual(self.say('Hello')['error']['code'], 'agent_output_limit')
        # A tool call that was cut off is never executed.
        self.provider(claude('Setting it', [('t1', 'room_create', {'name': 'x'})], stop='max_tokens'))
        record = self.reply('Hello')
        self.assertTrue(record['items'][-1]['partial'])
        self.assertEqual(self.ok('rooms.list'), [])


# ---- conversations -------------------------------------------------------------------------
class Conversations(Case):
    def test_second_turn_receives_the_first(self):
        for kind, answer in (('anthropic', claude), ('openai', gpt)):
            with self.subTest(kind):
                server = self.provider(answer('', [('t1', 'room_list', {})]), answer('Hello Sam.'), answer('Sam.'), kind=kind)
                record = self.reply('My name is Sam')
                self.store.close()
                self.app = Application(self.app.root)  # as after a restart
                self.store = self.app.agent_harness
                record = self.reply('What is my name?', self.ok('agent.session.get', {'id': record['id']}))
                sent = json.dumps(server.requests[-1]['body']['messages'])
                for text in ('My name is Sam', 'room_list', 'Hello Sam.', 'What is my name?'):
                    self.assertIn(text, sent)
                # Append-only: turn 2 repeats what turn 1 sent, apart from the moving cache marker.
                strip = lambda body: json.loads(json.dumps(body).replace(', "cache_control": {"type": "ephemeral"}', ''))
                before = strip(server.requests[1]['body']['messages'])
                self.assertEqual(strip(server.requests[2]['body']['messages'])[:len(before)], before)
                self.assertEqual([i['content'] for i in record['items'] if i['role'] != 'tool'],
                                 ['My name is Sam', '', 'Hello Sam.', 'What is my name?', 'Sam.'])

    def test_conversation_continues_with_another_provider(self):
        self.provider(claude('', [('toolu_1', 'room_list', {})], thinking='sig'), claude('One.', thinking='sig'))
        record = self.reply('First')
        server = self.provider(gpt('', [('call_9', 'room_list', {})]), gpt('Two.'), kind='openai')
        record = self.reply('Second', record)
        self.assertNotIn('sig', json.dumps(server.requests[0]['body']['messages'][1:]))
        self.assertEqual([m['role'] for m in server.requests[0]['body']['messages']],
                         ['system', 'user', 'assistant', 'tool', 'assistant', 'user'])
        server = self.provider(claude('Three.'))
        self.reply('Third', record)
        messages = server.requests[0]['body']['messages']
        self.assertEqual([m['role'] for m in messages], ['user', 'assistant'] * 4 + ['user'])
        self.assertIn('call_9', json.dumps(messages))

    def test_reasoning_blocks_are_left_out_after_an_update(self):
        self.provider(claude('One.', thinking='sig'))
        record = self.reply('First')
        server = self.provider(claude('Two.'))
        with patch.object(runtime, 'system_prompt', lambda *_: 'An updated prompt'):
            self.reply('Second', record)
        self.assertEqual(server.requests[0]['body']['messages'][1]['content'], [{'type': 'text', 'text': 'One.'}])

    def test_refused_reasoning_blocks_are_sent_again_without(self):
        self.provider(claude('One.', thinking='sig'))
        record = self.reply('First')
        server = self.provider((400, 'application/json', [json.dumps({'error': {
            'message': 'Invalid `signature` in `thinking` block'}}).encode()]), claude('Two.'), claude('Three.'))
        record = self.reply('Second', record)
        self.assertIn('sig', json.dumps(server.requests[0]['body']['messages']))
        self.assertNotIn('"sig"', json.dumps(server.requests[1]['body']['messages']))
        self.reply('Third', record)
        self.assertNotIn('"sig"', json.dumps(server.requests[2]['body']['messages']))

    def test_list_is_light_and_versions_are_checked(self):
        self.provider(claude('One.'))
        record = self.reply('First')
        listed = self.ok('agent.session.list')
        self.assertEqual((listed[0]['id'], listed[0]['item_count']), (record['id'], 2))
        self.assertNotIn('items', listed[0])
        self.failed('agent.run', {'id': record['id'], 'expected_version': 1, 'message': 'x'}, 'version_conflict')
        self.failed('agent.run', {'id': record['id'], 'expected_version': record['version'], 'message': '  '}, 'invalid_arguments')
        self.assertEqual(self.ok('agent.session.get', {'id': record['id']}), record)

    def test_full_conversation_is_refused_before_anything_runs(self):
        server, record = self.provider(claude('One.')), self.ok('agent.session.create')
        stored = self.store.read(record['id'])
        stored['items'] = [{'role': 'user', 'content': 'x'}] * (FULL_ITEMS + 1)
        self.store.save(stored)
        self.failed('agent.run', {'id': record['id'], 'expected_version': 1, 'message': 'x'}, 'storage_limit')
        self.assertEqual(server.requests, [])

    def test_oversized_run_still_keeps_its_trace(self):
        self.provider(claude('', [('t1', 'dsp_status', {})], thinking='s' * 4000), claude('Done.', thinking='s' * 4000))
        with patch('garage_audio.agent_harness.MAX_BYTES', 6000):
            record = self.reply('Go')
        self.assertEqual((record['state'], record['items'][-1]['content']), ('completed', 'Done.'))

    def test_interrupted_run_is_reported_after_a_restart(self):
        record = self.ok('agent.session.create')
        self.store.save({**self.store.read(record['id']), 'state': 'running'})
        self.assertEqual(self.ok('agent.session.get', {'id': record['id']})['state'], 'interrupted')


# ---- tools ---------------------------------------------------------------------------------
class Tools(Case):
    def test_agent_applies_a_dsp_change_without_approval(self):
        self.provider(claude('', [('t1', 'audio_preset_apply', {'preset': 'flat'})]), claude('Correction is off.'))
        events = []
        record = self.reply('Turn the correction off', events=events)
        self.assertIn('audio.config.apply_direct', self.worker.calls)
        self.assertNotIn('correction', self.worker.configuration)
        trace = record['runs'][0]['tool_calls']
        self.assertGreaterEqual(trace[0].pop('duration_ms'), 0)
        self.assertEqual(trace, [{'id': 't1', 'name': 'audio_preset_apply', 'ok': True, 'error': None, 'mutating': True}])
        self.assertIn({'type': 'tool_call', 'id': 't1', 'name': 'audio_preset_apply', 'summary': 'preset="flat"'}, events)

    def test_agent_sets_the_volume_in_music_assistant(self):
        volume = {'level': 60}

        def rpc(handler):
            request = handler.server.requests[-1]['body']
            if request['command'] == 'players/cmd/volume_set':
                volume['level'] = request['args']['volume_level']
            result = [{'player_id': 'garage', 'available': True, 'volume_level': volume['level'], 'volume_muted': False}]
            handler.answer(200, 'application/json', [json.dumps(result if request['command'] == 'players/all' else None).encode()])
        music = Loopback([rpc] * 20)
        self.addCleanup(music.close)
        os.environ.update(GARAGE_MA_URL=music.url, GARAGE_MA_TOKEN=MA_TOKEN, GARAGE_MA_PLAYER_ID='garage')
        self.provider(claude('', [('t1', 'audio_volume_set', {'level': 30})]), claude('Volume is 30.'))
        record = self.reply('Volume 30')
        self.assertEqual(volume['level'], 30)
        self.assertEqual(json.loads(record['items'][2]['content'])['result']['readback']['level'], 30)

    def test_bad_calls_are_answered_not_executed(self):
        server = self.provider(claude('', [
            ('t1', 'audio_volume_set', {'level': 200}), ('t2', 'agent_ask', {'message': 'loop'}),
            ('t3', 'room_create', '{"name": '), ('t4', 'agent.config.set', {})]), claude('That is not possible.'))
        record = self.reply('Volume 200')
        self.assertEqual([t['error']['code'] for t in record['runs'][0]['tool_calls']],
                         ['out_of_range', 'unknown_tool', 'invalid_arguments', 'unknown_tool'])
        self.assertTrue(all(b['is_error'] for b in server.requests[1]['body']['messages'][-1]['content']
                            if b['type'] == 'tool_result'))
        self.assertEqual(self.ok('rooms.list'), [])

    def test_tool_calls_are_bounded(self):
        steps = [claude('', [(f't{n}', 'room_list', {})]) for n in range(runtime.MAX_TURNS - 1)]
        server = self.provider(*steps, claude('Stopping here.'))
        self.reply('Loop')
        self.assertEqual(len(server.requests), runtime.MAX_TURNS)
        self.assertEqual(server.requests[-1]['body']['tool_choice'], {'type': 'none'})
        many = [(f'm{n}', 'room_list', {}) for n in range(20)]
        server = self.provider(claude('', many), claude('Enough.'))
        record = self.reply('Many')
        codes = [t['error'] and t['error']['code'] for t in record['runs'][0]['tool_calls']]
        self.assertEqual(codes, [None] * runtime.MAX_TOOL_CALLS + ['tool_limit'] * 4)
        self.assertEqual(server.requests[-1]['body']['tool_choice'], {'type': 'none'})

    def test_long_results_are_cut(self):
        with patch.object(runtime, 'MAX_RESULT_CHARS', 200):
            self.provider(claude('', [('t1', 'dsp_status', {})]), claude('Done.'))
            result = json.loads(self.reply('Status')['items'][2]['content'])
        self.assertEqual((result['ok'], result['truncated'], len(result['text'])), (True, True, 200))

    def test_injected_provider(self):
        replies = [runtime.Reply(calls=[runtime.Call('a', 'room_create', {'name': 'Garage'})]), runtime.Reply('Created.')]
        seen = []

        def scripted(items, final, run):
            seen.append([i['role'] for i in items])
            return replies.pop(0)
        os.environ['ANTHROPIC_API_KEY'] = KEY
        self.store.provider_factory = lambda settings: scripted
        self.assertEqual(self.reply('Create a room')['items'][-1]['content'], 'Created.')
        self.assertEqual(seen, [['user'], ['user', 'assistant', 'tool']])
        self.assertEqual(self.ok('rooms.list')[0]['name'], 'Garage')


# ---- cancel, status, agent_ask -------------------------------------------------------------
class Control(Case):
    def silent(self):
        """A provider that sends one word and then nothing."""
        self.reached, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def step(handler):
            handler.answer(200, 'text/event-stream', claude('Hello there')[2][:4])
            self.reached.set()
            release.wait(20)
        return step

    def test_cancel_while_the_provider_is_silent(self):
        self.provider(self.silent(), claude('Second.'))
        session, events, result = self.ok('agent.session.create'), [], {}
        thread = threading.Thread(target=lambda: result.update(self.say('Hi', session, events)))
        thread.start()
        self.assertTrue(self.reached.wait(5))
        # The application lock is free while the provider is thinking.
        free = threading.Thread(target=self.ok, args=('rooms.list',))
        free.start()
        free.join(2)
        self.assertFalse(free.is_alive())
        for _ in range(100):
            if any(e['type'] == 'delta' for e in events):
                break
            time.sleep(.02)
        running = self.ok('agent.session.get', {'id': session['id']})
        self.assertEqual(running['state'], 'running')
        self.failed('agent.run', {'id': session['id'], 'expected_version': running['version'], 'message': 'x'}, 'agent_busy')
        started = time.monotonic()
        self.assertEqual(self.ok('agent.cancel', {'id': session['id'], 'expected_version': 1})['state'], 'cancelling')
        thread.join(5)
        self.assertLess(time.monotonic() - started, 2)
        record = result['result']
        self.assertEqual((record['state'], events[-1]['type']), ('cancelled', 'done'))
        self.assertTrue(record['items'][-1]['partial'])
        self.assertEqual(self.reply('Again', record)['items'][-1]['content'], 'Second.')

    def test_cancel_between_tools_keeps_the_conversation_valid(self):
        self.provider(claude('', [('t1', 'room_list', {}), ('t2', 'room_create', {'name': 'x'})]))
        session = self.ok('agent.session.create')

        def cancel(event):
            if event['type'] == 'tool_result' and event['id'] == 't1':
                self.ok('agent.cancel', {'id': session['id'], 'expected_version': 2})
        record = self.app.execute('agent.run', {'id': session['id'], 'expected_version': 1, 'message': 'Go'}, cancel)['result']
        self.assertEqual(record['state'], 'cancelled')
        self.assertEqual([i['tool_call_id'] for i in record['items'] if i['role'] == 'tool'], ['t1', 't2'])
        self.assertEqual(self.ok('rooms.list'), [])

    def test_run_deadline(self):
        self.provider(self.silent())
        with patch.object(runtime.Run.__init__, '__defaults__', (None, .3)):
            self.assertEqual(self.say('Hi')['error']['code'], 'agent_timeout')

    def test_status_and_unconfigured_agent(self):
        status = self.ok('agent.status')
        self.assertEqual((status['state'], status['inference_enabled'], status['reason']),
                         ('agent_not_configured', False, runtime.NOT_CONFIGURED))
        session = self.ok('agent.session.create')
        error = self.failed('agent.run', {'id': session['id'], 'expected_version': 1, 'message': 'Hi'}, 'agent_not_configured')
        self.assertEqual(self.ok('agent.status')['budget'], status['budget'])  # nothing ran, nothing counted
        self.assertTrue(error['requirements'])
        self.assertEqual(self.ok('agent.session.get', {'id': session['id']}), session)
        self.failed('agent_ask', {'message': 'Hi'}, 'agent_not_configured')
        self.assertEqual(len(self.ok('agent.session.list')), 1)
        self.assertFalse(self.ok('setup.status')['inference_enabled'])
        os.environ['ANTHROPIC_API_KEY'] = KEY
        for operation in ('status', 'setup.status'):
            agent = self.ok(operation)['agent']
            self.assertEqual((agent['state'], agent['provider'], agent['model']), ('ready', 'anthropic', 'claude-opus-5-6'))
            self.assertNotIn(KEY, json.dumps(agent))
        self.assertTrue(self.ok('setup.status')['credentials']['agent']['available'])

    def test_saved_configuration(self):
        os.environ.update(ANTHROPIC_API_KEY=KEY, OPENAI_API_KEY=KEY)
        saved = {'provider': 'openai', 'model': 'some-model', 'credential_ref': 'application-agent',
                 'max_turns': 4, 'timeout_seconds': 60}
        config = self.ok('agent.config.set', saved)
        self.assertEqual({k: config[k] for k in saved}, saved)
        self.assertEqual((config['active_provider'], config['set_by_environment']), ('openai', []))
        os.environ['GARAGE_AGENT_MODEL'] = 'pinned'
        config = self.ok('agent.config.get')
        self.assertEqual((config['active_model'], config['set_by_environment']), ('pinned', ['model']))
        for bad in ({'provider': 'other'}, {'api_key': KEY}, {'max_turns': 99}):
            self.failed('agent.config.set', {**saved, **bad}, 'invalid_arguments')

    def test_agent_ask_runs_the_agent_and_continues(self):
        server = self.provider(claude('', [('t1', 'room_create', {'name': 'Garage'})]), claude('Created.'), claude('Garage.'))
        first = self.ok('agent_ask', {'message': 'Create a room called Garage'})
        self.assertEqual((first['reply'], first['state'], first['tool_calls']),
                         ('Created.', 'completed', [{'name': 'room_create', 'ok': True, 'error': None}]))
        second = self.ok('agent_ask', {'message': 'Which one?', 'session_id': first['session_id']})
        self.assertEqual((second['reply'], second['session_id']), ('Garage.', first['session_id']))
        self.assertIn('Create a room called Garage', json.dumps(server.requests[-1]['body']['messages']))
        self.provider((401, 'application/json', [b'{}']))
        error = self.failed('agent_ask', {'message': 'x', 'session_id': first['session_id']}, 'agent_auth_failed')
        self.assertEqual(error['details']['session_id'], first['session_id'])
        # A new conversation whose message was saved stays too, and the error names it.
        self.provider((401, 'application/json', [b'{}']))
        error = self.failed('agent_ask', {'message': 'Keep me'}, 'agent_auth_failed')
        self.assertEqual(self.ok('agent.session.get', {'id': error['details']['session_id']})['items'][0]['content'], 'Keep me')


# ---- web server ----------------------------------------------------------------------------
class Stream(Case):
    def setUp(self):
        super().setUp()
        self.server = Server(('127.0.0.1', 0), self.app, WEB_TOKEN, Path(__file__).resolve().parents[1] / 'web')
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()
        self.addCleanup(self.stop)
        self.headers = {}
        response = self.post('/api/login', {'token': WEB_TOKEN})
        self.headers = {'Cookie': response.getheader('Set-Cookie').split(';')[0],
                        'X-CSRF-Token': json.loads(response.read())['result']['csrf']}

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def post(self, path, body, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request('POST', path, json.dumps(body), {
            'Origin': f'http://127.0.0.1:{self.port}', 'Content-Type': 'application/json',
            **(self.headers if headers is None else headers)})
        return connection.getresponse()

    def arguments(self, message='Hi'):
        session = self.ok('agent.session.create')
        return {'id': session['id'], 'expected_version': 1, 'message': message}

    @staticmethod
    def events(raw):
        out = []
        for frame in raw.decode().split('\n\n')[:-1]:
            name, data = frame.split('\n')
            out.append((name.removeprefix('event: '), json.loads(data.removeprefix('data: '))))
        return out

    def test_stream_format(self):
        self.provider(claude('Let me look.', [('t1', 'room_list', {})]), claude('No\nrooms.'))
        response = self.post('/api/chat/stream', self.arguments())
        self.assertEqual((response.status, response.getheader('Content-Type')), (200, 'text/event-stream; charset=utf-8'))
        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
        events = self.events(response.read())
        self.assertEqual([name for name, _ in events],
                         ['run_start', 'delta', 'delta', 'tool_call', 'tool_result', 'delta', 'delta', 'done'])
        start = events[0][1]
        self.assertEqual((start['provider'], start['model'], start['version']), ('anthropic', 'claude-opus-5-6', 2))
        self.assertEqual(events[3][1], {'id': 't1', 'name': 'room_list', 'summary': ''})
        self.assertGreaterEqual(events[4][1].pop('duration_ms'), 0)
        self.assertEqual(events[4][1], {'id': 't1', 'name': 'room_list', 'ok': True, 'error': None, 'mutating': False})
        self.assertEqual(''.join(d['text'] for n, d in events if n == 'delta'), 'Let me look.No\nrooms.')
        self.assertEqual(events[-1][1]['session'], self.ok('agent.session.get', {'id': start['session_id']}))

    def test_stream_error_event_and_json_refusal(self):
        self.provider((401, 'application/json', [b'{}']))
        name, data = self.events(self.post('/api/chat/stream', self.arguments()).read())[-1]
        self.assertEqual((name, data['error']['code'], data['session']['state']), ('error', 'agent_auth_failed', 'failed'))
        response = self.post('/api/chat/stream', {**self.arguments(), 'expected_version': 9})
        self.assertEqual(response.getheader('Content-Type'), 'application/json')
        self.assertEqual(json.loads(response.read())['error']['code'], 'version_conflict')
        self.assertEqual(json.loads(self.post('/api/chat/stream', {'bad': 1}).read())['error']['code'], 'invalid_arguments')

    def test_stream_needs_an_operator_session(self):
        self.assertEqual(self.post('/api/chat/stream', {}, {}).status, 401)
        self.assertEqual(self.post('/api/chat/stream', {}, {**self.headers, 'X-CSRF-Token': 'x'}).status, 403)
        for session in self.server.sessions.values():
            session['role'] = 'viewer'
        self.assertEqual(self.post('/api/chat/stream', self.arguments()).status, 403)

    def test_delete_needs_an_operator_session(self):
        session = self.ok('agent.session.create')
        body = {'operation': 'agent.session.delete', 'args': {'id': session['id'], 'expected_version': 1}}

        def role(name):
            for browser in self.server.sessions.values():
                browser['role'] = name
        operator = next(iter(self.server.sessions.values()))['role']
        role('viewer')
        response = self.post('/api/operations', body)
        self.assertEqual((response.status, json.loads(response.read())['error']['code']), (403, 'operator_session_required'))
        self.assertEqual(self.ok('agent.session.get', {'id': session['id']}), session)
        role(operator)
        response = self.post('/api/operations', body)
        self.assertEqual((response.status, json.loads(response.read())['result']),
                         (200, {'deleted': True, 'id': session['id']}))
        self.assertEqual(self.ok('agent.session.list'), [])

    def test_plain_json_endpoint_still_works(self):
        self.provider(claude('Hi.'))
        body = json.loads(self.post('/api/operations', {'operation': 'agent.run', 'args': self.arguments()}).read())
        self.assertEqual(body['result']['items'][-1]['content'], 'Hi.')

    def test_run_survives_a_closed_browser_and_shutdown_ends_runs(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        def slow(handler):
            gate.wait(10)
            handler.answer(*claude('Finished anyway.'))
        self.provider(slow, lambda handler: threading.Event().wait(8))
        arguments = self.arguments()
        response = self.post('/api/chat/stream', arguments)
        response.close()
        gate.set()
        for _ in range(200):
            record = self.ok('agent.session.get', {'id': arguments['id']})
            if record['state'] == 'completed':
                break
            time.sleep(.02)
        self.assertEqual(record['items'][-1]['content'], 'Finished anyway.')
        self.post('/api/chat/stream', {**arguments, 'expected_version': record['version']})
        started = time.monotonic()
        self.server.shutdown()
        self.server.server_close()
        self.assertLess(time.monotonic() - started, 3)
        self.server.shutdown = self.server.server_close = lambda: None
        record = json.loads((self.app.root / 'agent-sessions' / (arguments['id'] + '.json')).read_text())
        self.assertEqual(record['state'], 'cancelled')


if __name__ == '__main__':
    unittest.main()
