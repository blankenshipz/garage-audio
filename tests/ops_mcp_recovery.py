"""Ops MCP recovery: sanctioned service-manager path only, backoff/transition refusal, rate limit. Synthetic."""
import importlib.util
import json
import math
import os
import random
import unittest
from pathlib import Path
from unittest import mock

from garage_audio.ops_mcp import recovery, tools
from garage_audio.ops_mcp.errors import OpsError

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)


class Recovery(unittest.TestCase):
    def harness(self, state=None, active='active', **extra):
        h = fakes.Harness(self, {'allow_write': True}, system=fakes.FakeSystem(active=active))
        if state:
            h.recovery_state(state, **extra)
        return h

    def test_auto_picks_start_or_restart(self):
        self.assertEqual(recovery.plan(self.harness('ready').ctx)['action'], 'restart')
        self.assertEqual(recovery.plan(self.harness('stopped', active='inactive').ctx)['action'], 'start')

    def test_plan_is_read_only_and_available_without_write(self):
        h = fakes.Harness(self)
        h.recovery_state('ready')
        plan = tools.call(h.ctx, 'plan_recovery', {})
        self.assertTrue(plan['allowed'])
        self.assertEqual(plan['command'], ['systemctl', 'restart', '--no-block', 'garage-audio-network.service'])
        self.assertEqual(h.system.actions, [])
        self.assertFalse((h.state_dir / recovery.ACTIONS_FILE).exists())

    def test_backoff_refused_unless_forced(self):
        h = self.harness('backoff', active='active', retries=1, delay=30)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'recover_audio_stack', {'action': 'restart'})
        self.assertEqual(caught.exception.code, 'recovery_refused')
        self.assertIn('backoff', caught.exception.message)
        self.assertEqual(h.system.actions, [])
        result = tools.call(h.ctx, 'recover_audio_stack', {'action': 'restart', 'force': True})
        self.assertTrue(result['ok'])
        self.assertEqual(h.system.actions, ['restart'])
        self.assertTrue(any('backoff' in n for n in result['plan']['notes']))

    def test_waiting_for_dhcp_refused_unless_forced(self):
        h = self.harness('waiting_for_dhcp', active='active', outage_attempts=3, delay=120)
        plan = tools.call(h.ctx, 'plan_recovery', {})
        self.assertFalse(plan['allowed'])
        self.assertEqual(plan['action'], 'restart')
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'recover_audio_stack', {})
        self.assertEqual(caught.exception.code, 'recovery_refused')
        for needle in ('waiting_for_dhcp', 'router/DHCP server', 'DHCP outage attempts 3', 'current wait 120 s',
                       'bounded retries'):
            self.assertIn(needle, caught.exception.message)
        self.assertEqual(h.system.actions, [])
        self.assertFalse((h.state_dir / recovery.ACTIONS_FILE).exists())
        result = tools.call(h.ctx, 'recover_audio_stack', {'force': True})
        self.assertTrue(result['ok'])
        self.assertEqual(h.system.actions, ['restart'])
        self.assertTrue(any('leave the DHCP-outage mode' in n for n in result['plan']['notes']))

    def test_waiting_for_dhcp_without_details(self):
        plan = recovery.plan(self.harness('waiting_for_dhcp').ctx)
        self.assertFalse(plan['allowed'])
        self.assertIn('once a lease is obtained. Restarting', plan['refusal_reasons'][0])

    def test_waiting_for_device_allowed_with_a_note(self):
        plan = recovery.plan(self.harness('waiting_for_device', active='active').ctx)
        self.assertTrue(plan['allowed'])
        self.assertIn('resumes by itself', ' '.join(plan['notes']))

    def test_starting_and_busy_unit_refused(self):
        for state, active in (('starting', 'active'), ('ready', 'activating'), ('ready', 'deactivating')):
            h = self.harness(state, active=active)
            with self.subTest(state=state, active=active), self.assertRaises(OpsError):
                tools.call(h.ctx, 'recover_audio_stack', {})
            self.assertEqual(h.system.actions, [])

    def test_terminal_and_exhausted_refused_unless_forced(self):
        for state in ('terminal', 'exhausted'):
            with self.subTest(state=state):
                h = self.harness(state, active='inactive')
                plan = tools.call(h.ctx, 'plan_recovery', {'action': 'start'})
                self.assertFalse(plan['allowed'])
                with self.assertRaises(OpsError) as caught:
                    tools.call(h.ctx, 'recover_audio_stack', {'action': 'start'})
                self.assertEqual(caught.exception.code, 'recovery_refused')
                self.assertIn(f"State '{state}'", caught.exception.message)
                self.assertIn('fix the cause first', caught.exception.message.lower())
                self.assertEqual(h.system.actions, [])
                self.assertFalse((h.state_dir / recovery.ACTIONS_FILE).exists())
                result = tools.call(h.ctx, 'recover_audio_stack', {'action': 'start', 'force': True})
                self.assertTrue(result['ok'])
                self.assertEqual(h.system.actions, ['start'])
                self.assertTrue(any(f"State '{state}'" in n for n in result['plan']['notes']))

    def test_terminal_force_still_rate_limited(self):
        h = self.harness('terminal', active='inactive')
        tools.call(h.ctx, 'recover_audio_stack', {'action': 'start', 'force': True})
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'recover_audio_stack', {'action': 'start', 'force': True})
        self.assertIn('min_action_interval_seconds', caught.exception.message)
        self.assertEqual(h.system.actions, ['start'])

    def test_rate_limit_is_not_bypassed_by_force(self):
        h = self.harness('stopped', active='inactive')
        tools.call(h.ctx, 'recover_audio_stack', {'action': 'start'})
        for force in (False, True):
            with self.subTest(force=force), self.assertRaises(OpsError) as caught:
                tools.call(h.ctx, 'recover_audio_stack', {'action': 'start', 'force': force})
            self.assertIn('min_action_interval_seconds', caught.exception.message)
        h.clock.advance(121)
        tools.call(h.ctx, 'recover_audio_stack', {'action': 'start'})
        self.assertEqual(h.system.actions, ['start', 'start'])

    def test_service_manager_refusal_reported(self):
        h = fakes.Harness(self, {'allow_write': True}, system=fakes.FakeSystem(active='inactive', action_exit=4))
        h.recovery_state('stopped')
        result = tools.call(h.ctx, 'recover_audio_stack', {'action': 'start'})
        self.assertFalse(result['ok'])
        self.assertIn('permission', result['message'])

    def test_no_container_or_stop_path_exists(self):
        self.assertEqual(tools.BY_NAME['recover_audio_stack'].schema['properties']['action']['enum'],
                         ['auto', 'start', 'restart'])
        h = self.harness('ready')
        with self.assertRaises(OpsError):
            tools.call(h.ctx, 'recover_audio_stack', {'action': 'stop'})
        self.assertEqual(h.system.actions, [])


class ActionWording(unittest.TestCase):
    """Plan and result say when an action changes nothing or was chosen without the unit state."""
    CREATES = 'The owner now creates a new generation'

    def harness(self, active, state='ready'):
        h = fakes.Harness(self, {'allow_write': True}, system=fakes.FakeSystem(active=active))
        h.recovery_state(state)
        return h

    def unreadable(self, how):
        h = self.harness('active')
        h.system.unit_state = mock.Mock(**how)
        return h

    def test_start_on_an_active_unit_says_so(self):
        h = self.harness('active')
        plan = tools.call(h.ctx, 'plan_recovery', {'action': 'start'})
        self.assertTrue(plan['allowed'])
        self.assertEqual(plan['action'], 'start')
        notes = ' '.join(plan['notes'])
        self.assertIn("'start' changes nothing", notes)
        self.assertIn("'restart' is the action that creates a new generation", notes)
        result = tools.call(h.ctx, 'recover_audio_stack', {'action': 'start'})
        self.assertTrue(result['ok'])
        self.assertEqual(h.system.actions, ['start'])
        self.assertIn("'start' changes nothing", result['message'])
        self.assertIn("'restart' is the action that creates a new generation", result['message'])
        self.assertNotIn(self.CREATES, result['message'])

    def test_effective_actions_still_announce_a_new_generation(self):
        for active, action in (('active', 'restart'), ('active', 'auto'), ('inactive', 'start'), ('failed', 'auto')):
            with self.subTest(active=active, action=action):
                h = self.harness(active, 'ready' if active == 'active' else 'stopped')
                result = tools.call(h.ctx, 'recover_audio_stack', {'action': action})
                self.assertIn(self.CREATES, result['message'])
                self.assertNotIn('changes nothing', ' '.join(result['plan']['notes']))

    def test_unreadable_unit_state_is_noted(self):
        error = OpsError('unit_state_unavailable', 'the service manager did not report the unit state')
        for how in ({'side_effect': error}, {'return_value': {'unit': 'garage-audio-network.service'}},
                    {'return_value': {'ActiveState': ''}}):
            for action in ('auto', 'start', 'restart'):
                with self.subTest(how=how, action=action):
                    h = self.unreadable(how)
                    plan = tools.call(h.ctx, 'plan_recovery', {'action': action})
                    self.assertTrue(plan['allowed'])
                    self.assertEqual(plan['action'], 'restart' if action == 'restart' else 'start')
                    notes = ' '.join(plan['notes'])
                    self.assertIn('the choice between start and restart is a guess', notes)
                    self.assertIn("If the unit is in fact running, 'start' changes nothing", notes)
                    message = tools.call(h.ctx, 'recover_audio_stack', {'action': action})['message']
                    self.assertEqual(h.system.actions, [plan['action']])
                    if action == 'restart':  # creates a generation whether the unit runs or not
                        self.assertIn(self.CREATES, message)
                    else:
                        self.assertNotIn(self.CREATES, message)
                        self.assertIn("If the unit is in fact running, 'start' changes nothing", message)


class RateLimitRecord(unittest.TestCase):
    """The minimum gap between actions holds whatever recovery-actions.json contains."""
    INTERVAL = 120
    UNUSABLE = {'torn': b'{"action": "start", "ti', 'empty': b'', 'list': b'[]', 'no time': b'{}',
                'string': b'{"time": "1800000000"}', 'true': b'{"time": true}', 'null': b'{"time": null}',
                'nan': b'{"time": NaN}', 'infinity': b'{"time": Infinity}', '-infinity': b'{"time": -Infinity}',
                'huge': b'{"time": 1' + b'0' * 400 + b'}', 'huge negative': b'{"time": -1' + b'0' * 400 + b'}',
                'nested': b'[' * 200_000, 'not utf-8': b'\xff\xfe', 'too large': b' ' * (5 * 1024 * 1024),
                'future': b'{"time": 1900000000}'}

    def harness(self, interval=INTERVAL):
        h = fakes.Harness(self, {'allow_write': True, 'supervisor': {'min_action_interval_seconds': interval}},
                          system=fakes.FakeSystem(active='inactive'))
        h.recovery_state('stopped')
        h.record = h.state_dir / recovery.ACTIONS_FILE
        return h

    def start(self, h, force=False):
        return tools.call(h.ctx, 'recover_audio_stack', {'action': 'start', 'force': force})

    def assert_refused(self, h, force=False):
        before = list(h.system.actions)
        with self.assertRaises(OpsError) as caught:
            self.start(h, force)
        self.assertEqual(caught.exception.code, 'recovery_refused')
        self.assertIn('min_action_interval_seconds', caught.exception.message)
        self.assertEqual(h.system.actions, before)
        return caught.exception.message

    def assert_limited_for_one_interval(self, h, force):
        """The unusable record refuses, is replaced, and one action runs an interval later."""
        self.assertIn(recovery.ACTIONS_FILE, self.assert_refused(h, force))
        self.assertIsNone(json.loads(h.record.read_text())['action'])
        self.assertNotIn('A recovery action ran', self.assert_refused(h, force))
        h.clock.advance(self.INTERVAL - 2)
        self.assert_refused(h, force)
        h.clock.advance(3)
        self.start(h, force)
        self.assert_refused(h, force)
        self.assertEqual(h.system.actions, ['start', 'start'])

    def test_unusable_record_still_limits(self):
        for name, data in self.UNUSABLE.items():
            for force in (False, True):
                with self.subTest(record=name, force=force):
                    h = self.harness()
                    self.start(h)
                    h.record.write_bytes(data)
                    self.assert_limited_for_one_interval(h, force)

    @unittest.skipIf(os.geteuid() == 0, 'root reads a mode 0 file')
    def test_unreadable_record_still_limits(self):
        for force in (False, True):
            with self.subTest(force=force):
                h = self.harness()
                self.start(h)
                h.record.chmod(0)
                self.assert_limited_for_one_interval(h, force)

    def test_directory_as_record_never_acts(self):
        h = self.harness()
        h.state_dir.mkdir(mode=0o700, exist_ok=True)
        h.record.mkdir()
        for force in (False, True):
            self.assertIn('could not be replaced', self.assert_refused(h, force))
            h.clock.advance(self.INTERVAL + 1)
        self.assertEqual(h.system.actions, [])

    def test_future_time_waits_one_interval(self):
        h = self.harness()
        self.start(h)
        h.clock.advance(-86_400)
        self.assert_limited_for_one_interval(h, True)

    def test_small_step_back_is_tolerated(self):
        h = self.harness()
        self.start(h)
        h.clock.advance(-0.5)
        self.assertIn('A recovery action ran 0 s ago', self.assert_refused(h))

    def test_plan_never_writes(self):
        for name, data in self.UNUSABLE.items():
            with self.subTest(record=name):
                h = self.harness()
                self.start(h)
                h.record.write_bytes(data)
                files = sorted(h.state_dir.iterdir())
                for force in (False, True):
                    plan = tools.call(h.ctx, 'plan_recovery', {'force': force})
                    self.assertFalse(plan['allowed'])
                    self.assertIn(recovery.ACTIONS_FILE, plan['refusal_reasons'][0])
                self.assertEqual(h.record.read_bytes(), data)
                self.assertEqual(sorted(h.state_dir.iterdir()), files)

    def test_no_limit_when_switched_off(self):
        for name, data in self.UNUSABLE.items():
            with self.subTest(record=name):
                h = self.harness(interval=0)
                self.start(h)
                h.record.write_bytes(data)
                self.start(h)
                self.start(h)
                self.assertEqual(h.system.actions, ['start'] * 3)

    def test_record_is_written_before_the_action(self):
        for damaged in (False, True):
            with self.subTest(damaged=damaged):
                h = self.harness()
                if damaged:
                    h.state_dir.mkdir(mode=0o700, exist_ok=True)
                    h.record.write_bytes(b'{')
                with mock.patch.object(recovery, 'atomic_write_json', side_effect=OSError('disk full')), \
                        self.assertLogs(tools.LOG), self.assertRaises(OpsError) as caught:
                    self.start(h, force=True)
                self.assertEqual(caught.exception.code, 'recovery_refused' if damaged else 'internal')
                self.assertEqual(h.system.actions, [])

    def random_json(self, rng, now, depth=0):
        kind = rng.randrange(10 if depth < 3 else 7)
        if kind < 7:
            return (None, True, False, rng.choice(('', 'time', '1800000000')),
                    rng.choice((math.nan, math.inf, -math.inf)),
                    rng.choice((-1, 1)) * 10 ** rng.randrange(400), now + rng.uniform(-300, 300))[kind]
        if kind == 7:
            return [self.random_json(rng, now, depth + 1) for _ in range(rng.randrange(4))]
        value = {rng.choice(('action', 'unit', 'x')): self.random_json(rng, now, depth + 1)}
        if rng.random() < 0.8:
            value['time'] = self.random_json(rng, now, depth + 1)
        return value

    def reads_as_past_action(self, data, now):
        """A well-formed record of a past action: nothing in it shows that the action was in fact later."""
        try:
            seconds = json.loads(data)['time']
            return type(seconds) in (int, float) and -1e308 < seconds <= now
        except (ValueError, TypeError, KeyError):
            return False

    def test_fuzz_actions_stay_an_interval_apart(self):
        rng = random.Random(1204)
        limited = 0
        for case in range(300):
            h = self.harness()
            self.start(h)
            offset = rng.uniform(-1, 1) * 365 * 86_400
            h.clock.advance(offset)
            data = json.dumps(self.random_json(rng, h.clock.now)).encode()
            if case % 2:  # a real record, cut off at a random byte
                real = h.record.read_bytes()
                data = real[:rng.randrange(len(real))]
            h.record.write_bytes(data)
            if self.reads_as_past_action(data, h.clock.now):
                continue
            limited += 1
            with self.subTest(case=case, offset=offset, data=data[:80]):
                elapsed, times, refused_since = 0.0, [0.0], None  # the test's own count, blind to the clock step
                while len(times) < 3:
                    count = len(h.system.actions)
                    try:
                        self.start(h, rng.random() < 0.5)
                    except OpsError as error:
                        self.assertEqual(error.code, 'recovery_refused')
                        refused_since = elapsed if refused_since is None else refused_since
                        # 1 s: the tolerance for a time slightly in the future
                        self.assertLessEqual(elapsed - refused_since, self.INTERVAL + 1)
                    else:
                        self.assertEqual(len(h.system.actions), count + 1)
                        # 0.1 s: the fake clock also ticks 1 ms per call
                        self.assertGreaterEqual(elapsed - times[-1], self.INTERVAL - 0.1)
                        times.append(elapsed)
                        refused_since = None
                    step = rng.uniform(1, 50)
                    elapsed += step
                    h.clock.advance(step)
        self.assertGreater(limited, 250)  # the rest claim a past action


if __name__ == '__main__':
    unittest.main()
