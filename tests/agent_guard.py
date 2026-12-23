"""Budgets and repeat limits of the on-platform agent. Injected clock, scripted provider, no network."""
import json
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import agent_guard
from garage_audio.agent_harness import AgentFailure, Store
from garage_audio.agent_runtime import Call, Reply, Run, ToolLoop
from garage_audio.capability_registry import REGISTRY

START = 1_700_000_000
HOSTED = {'ANTHROPIC_API_KEY': 'synthetic-key-0123456789'}
LOCAL = {'GARAGE_AGENT_BASE_URL': 'http://127.0.0.1:1/v1', 'GARAGE_AGENT_MODEL': 'local-model'}


class Application:
    def __init__(self):
        self.lock, self.calls = threading.RLock(), []

    @contextmanager
    def locked(self):
        with self.lock:
            yield

    def execute(self, name, arguments):
        self.calls.append((name, arguments))
        return {'ok': True, 'result': {}, 'error': None}


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='garage-agent-')
        self.addCleanup(self.temp.cleanup)
        self.store, self.app, self.now = Store(self.temp.name), Application(), START
        self.addCleanup(self.store.close)
        self.store.environ, self.store.clock = dict(HOSTED), lambda: self.now
        self.tokens, self.replies = 0, None
        self.store.provider_factory = lambda settings: self.provider
        self.usage = Path(self.temp.name) / 'agent-config' / 'usage.json'

    def provider(self, items, final, run):
        if self.replies is not None:
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        return Reply('Done.', usage={'input_tokens': self.tokens, 'output_tokens': 0})

    def session(self):
        return self.store.execute('agent.session.create', {}, self.app)

    def run_once(self, record=None):
        record = record or self.session()
        return self.store.run(self.app, {'id': record['id'], 'expected_version': record['version'], 'message': 'Hi'})

    def refused(self, record=None):
        with self.assertRaises(AgentFailure) as caught:
            self.run_once(record)
        self.assertEqual(caught.exception.code, 'agent_budget_exhausted')
        return caught.exception

    def left(self, name):
        return self.store.status()['budget'][name]['remaining']

    def test_hourly_run_limit(self):
        record = self.session()
        for _ in range(30):
            record = self.run_once(record)
        self.assertEqual((self.left('runs_per_hour'), self.left('runs_per_day')), (0, 170))
        self.now = START + 3599
        failure = self.refused(record)
        self.assertIn('30 runs per hour', failure.message)
        self.assertIn('2023-11-14 23:13:20 UTC', failure.message)
        self.assertIn('GARAGE_AGENT_RUNS_PER_HOUR', failure.requirements[0])
        self.assertEqual(self.store.status()['budget']['runs_per_hour']['resets_at'], START + 3600)
        self.now = START + 3600
        self.run_once(record)
        self.assertEqual((self.left('runs_per_hour'), self.left('runs_per_day')), (29, 169))

    def test_window_rolls(self):
        self.store.environ['GARAGE_AGENT_RUNS_PER_HOUR'] = '2'
        for self.now in (START, START + 3000):
            self.run_once()
        self.now = START + 3600
        self.run_once()
        self.refused()  # the run at 3000 s still counts
        self.now = START + 6600
        self.run_once()

    def test_daily_run_limit(self):
        self.store.environ['GARAGE_AGENT_RUNS_PER_DAY'] = '2'
        self.run_once()
        self.now += 7200
        self.run_once()
        self.now += 7200
        self.assertIn('2 runs per day', self.refused().message)
        self.now = START + 86400
        self.run_once()

    def test_token_limit_from_recorded_usage(self):
        self.tokens = 1_999_999
        self.run_once()
        self.assertEqual(self.left('tokens_per_day'), 1)
        self.tokens = 5000
        self.run_once()
        self.assertEqual(self.left('tokens_per_day'), 0)
        self.assertIn('2000000 tokens per day', self.refused().message)
        self.now = START + 86400
        self.run_once()

    def test_local_provider_skips_the_token_limit_only(self):
        self.tokens = 3_000_000
        self.run_once()
        self.refused()
        self.store.environ = {**LOCAL, 'GARAGE_AGENT_RUNS_PER_HOUR': '3'}
        self.run_once()
        budget = self.store.status()['budget']
        self.assertEqual(budget['tokens_per_day'], {'limit': None, 'remaining': None, 'resets_at': None})
        self.assertEqual(budget['runs_per_hour']['remaining'], 1)
        self.run_once()
        self.assertIn('3 runs per hour', self.refused().message)
        self.assertEqual(sum(run['tokens'] for run in json.loads(self.usage.read_text())['runs']), 3_000_000)

    def test_failed_runs_count(self):
        self.replies = [AgentFailure('agent_unreachable', 'Synthetic failure')]
        with self.assertRaises(AgentFailure) as caught:
            self.run_once()
        self.assertEqual(caught.exception.code, 'agent_unreachable')
        self.assertEqual(self.left('runs_per_hour'), 29)
        self.replies = [Reply(calls=[Call('a', 'room_list', {})], usage={'input_tokens': 400, 'output_tokens': 100}),
                        AgentFailure('agent_unreachable', 'Synthetic failure')]
        with self.assertRaises(AgentFailure):
            self.run_once()
        self.assertEqual((self.left('runs_per_hour'), self.left('tokens_per_day')), (28, 1_999_500))

    def test_corrupt_usage_fails_closed_for_one_hour(self):
        self.run_once()
        self.assertEqual(self.usage.stat().st_mode & 0o777, 0o600)
        for content in (b'{', b'\xff', b'[]', b'{"runs": [1], "blocked_until": 0}', b'{"runs": [], "blocked_until": -1}',
                        b'[' * 100_000, b' ' * (agent_guard.MAX_USAGE_BYTES + 1)):
            with self.subTest(content=content[:40]):
                self.usage.write_bytes(content)
                self.assertEqual(self.left('runs_per_hour'), 0)
                self.assertEqual(self.usage.read_bytes(), content)  # status writes nothing
                self.assertIn('unreadable', self.refused().message)
                self.now += 3599
                self.refused()  # a refusal does not extend the block
                self.now += 1
                self.run_once()

    def test_unsafe_usage_file_is_not_replaced(self):
        self.run_once()
        self.usage.chmod(0o644)
        original, record = self.usage.read_bytes(), self.session()
        with self.assertRaises(AgentFailure) as caught:
            self.run_once(record)
        self.assertEqual(caught.exception.code, 'storage_invalid')
        self.assertEqual((self.usage.read_bytes(), self.store.read(record['id'])), (original, record))
        self.assertEqual(self.left('runs_per_hour'), 0)

    def test_clock_that_was_ahead(self):
        self.store.environ['GARAGE_AGENT_RUNS_PER_HOUR'] = '1'
        self.now = START + 10 * 86400
        self.run_once()
        self.now = START
        self.refused()
        self.now = START + 3600
        self.run_once()

    def test_bad_environment_values_give_the_defaults(self):
        defaults = {'runs_per_hour': 30, 'runs_per_day': 200, 'tokens_per_day': 2_000_000}
        self.assertEqual(agent_guard.limits({}), defaults)
        names = [limit[0] for limit in agent_guard.LIMITS.values()]
        for value in ('', ' ', '0', '-1', '1.5', '1e3', 'unlimited', 'inf', 'none', '1_000', '999999999', '9' * 5000, '٣'):
            with self.subTest(value=value[:20]):
                self.assertEqual(agent_guard.limits(dict.fromkeys(names, value)), defaults)
        self.assertEqual(agent_guard.limits(dict(zip(names, (' 5 ', '50', '5000')))),
                         {'runs_per_hour': 5, 'runs_per_day': 50, 'tokens_per_day': 5000})

    def test_refused_run_changes_nothing(self):
        self.store.environ['GARAGE_AGENT_RUNS_PER_HOUR'] = '1'
        record = self.run_once()
        path, events = Path(self.temp.name) / 'agent-sessions' / (record['id'] + '.json'), []
        original = path.read_bytes()
        with self.assertRaises(AgentFailure):
            self.store.run(self.app, {'id': record['id'], 'expected_version': record['version'], 'message': 'Hi'},
                           events.append)
        self.assertEqual((path.read_bytes(), events, self.store.runs), (original, [], {}))

    def test_budget_in_status_without_a_provider(self):
        self.store.environ = {}
        status = self.store.status()
        self.assertEqual(status['state'], 'agent_not_configured')
        self.assertEqual(status['budget']['runs_per_hour'], {'limit': 30, 'remaining': 30, 'resets_at': None})

    def test_seventh_volume_change_of_a_run_does_not_execute(self):
        def script():
            return [Reply(calls=[Call(f'c{n}', 'audio_volume_set', {'level': 20 + n}) for n in range(7)]
                          + [Call('other', 'room_list', {})]), Reply('Done.')]
        self.replies = script()
        record = self.run_once()
        self.assertEqual(self.app.calls, [('audio_volume_set', {'level': 20 + n}) for n in range(6)] + [('room_list', {})])
        trace = record['runs'][0]['tool_calls']
        self.assertEqual([t['error'] and t['error']['code'] for t in trace], [None] * 6 + ['tool_repeat_limit', None])
        self.assertEqual(json.loads(record['items'][8]['content'])['error']['code'], 'tool_repeat_limit')
        self.app.calls.clear()
        self.replies = script()
        self.run_once(record)
        self.assertEqual(len(self.app.calls), 7)  # the next run starts from zero


class RepeatTests(unittest.TestCase):
    def test_each_limited_tool_is_counted_alone(self):
        self.assertLessEqual(agent_guard.REPEAT_LIMITED, {spec.name for spec in REGISTRY.select('agent')})
        attempts = []

        def execute(name, arguments):
            attempts.append(name)
            raise RuntimeError('Synthetic failure')  # failed attempts count
        for name in sorted(agent_guard.REPEAT_LIMITED):
            attempts.clear()
            loop = ToolLoop(None, execute, Run('a' * 32))
            codes = [loop._tool(Call(str(n), name, {}))['error']['code'] for n in range(7)]
            self.assertEqual(codes, ['service_unavailable'] * 6 + ['tool_repeat_limit'])
            loop._tool(Call('x', 'room_list', {}))
            self.assertEqual(attempts, [name] * 6 + ['room_list'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
