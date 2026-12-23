"""Ops MCP diagnostics and discovery: diagnostics_analyze, diagnostics_remediate and system_capabilities.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant,
the service manager and the dashboard. Nothing here opens a sound device or a network socket.
Run it with PYTHONPATH=. python3 -B tests/ops_mcp_diagnostics_discovery.py.
"""
import copy
import importlib.util
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from garage_audio import control_schema
from garage_audio.capability_registry import BOUNDS, CONTROL, PLAY_CAP_SECONDS, READ, REGISTRY
from garage_audio.ops_mcp import discovery, measure, tools
from garage_audio.ops_mcp.errors import OpsError

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

NAMES = ['diagnostics_analyze', 'diagnostics_remediate']
SILENT = {'playback_peak': [-120.0, -120.0]}
DIAGNOSIS = {'healthy': False, 'severity': 'blocked', 'root_cause': 'muted_or_zero_volume', 'summary': 'x',
             'root_causes': [], 'evidence': [], 'facts': {}, 'unavailable_readings': {},
             'recommended_actions': [{'tool': 'audio_mute_set', 'arguments': {'muted': False}, 'reason': 'x',
                                      'auto_safe': True},
                                     {'tool': 'hardware_inspect', 'arguments': {}, 'reason': 'x', 'auto_safe': False}]}
REMEDIATION = {'before': {}, 'after': {}, 'dry_run': False, 'actions_taken': [], 'actions_skipped': [],
               'resolved': False, 'remaining_actions': [], 'audible_playback_claimed': False}


class Dashboard(fakes.FakeWorker):
    """A device worker behind a dashboard that answers the two diagnostics tools with ``reply``."""

    def __init__(self, reply=None):
        super().__init__()
        self.reply, self.envelopes = reply, []

    def envelope(self, operation, args=None, timeout=None):
        self.envelopes.append((operation, args))
        assert timeout >= 60, timeout
        if isinstance(self.reply, Exception):
            raise self.reply
        return copy.deepcopy(self.reply)


def ok(result):
    return {'ok': True, 'result': result, 'error': None}


def no_reply():
    return OpsError('worker_unavailable', 'the device worker could not be reached', cause='no_reply')


class Case(unittest.TestCase):
    def call(self, h, tool, **args):
        result = tools.call(h.ctx, tool, args)
        json.dumps(result, allow_nan=False)
        return result

    def refused(self, h, tool, code, **args):
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        return caught.exception

    def local(self, overrides=None, state='playing', processing='Running', **player):
        """Local mode with one configured player, a ready stack and a signal."""
        h = fakes.Harness(self, {'music_assistant': {'players': ['player-a']}, **(overrides or {})})
        h.ma.players[0].update({'state': state, 'volume_muted': False, **player})
        h.camilla.get_state = lambda: processing
        h.recovery_state('ready')
        h.before = (copy.deepcopy(h.camilla.config), h.camilla.volume, h.camilla.mute)
        return h

    def commands(self, h):
        return [(name, args) for name, args in h.ma.calls if name.startswith('players/cmd/')
                or name == 'player_queues/play_media']

    def dsp_untouched(self, h):
        self.assertEqual((h.camilla.config, h.camilla.volume, h.camilla.mute), h.before)
        self.assertEqual([e for e in h.camilla.events if e != 'get_config'], [])


class Registration(unittest.TestCase):
    def test_registry_has_the_control_schema_specs(self):
        for spec in control_schema.DIAGNOSTIC_TOOLS:
            self.assertEqual(REGISTRY.get(spec.name), spec)  # every field, so the two copies cannot drift
        self.assertEqual([(REGISTRY.get(n).category, REGISTRY.get(n).access_level) for n in NAMES],
                         [('system', READ), ('system', CONTROL)])

    def test_extend_adds_no_second_copy(self):
        extended = control_schema.extend(REGISTRY).names()
        for name in NAMES:  # control_schema may add other tools (listening scenes), never a second copy of these
            self.assertEqual(extended.count(name), 1, name)
        self.assertEqual([n for n in extended if n in REGISTRY.names()], REGISTRY.names())

    def test_both_mcp_servers_offer_them(self):
        for audience in ('mcp', 'agent'):
            self.assertLessEqual(set(NAMES), {spec.name for spec in REGISTRY.select(audience)})
        listed = {item['name']: item for item in tools.registry()}
        for name in (*NAMES, 'system_capabilities'):
            self.assertEqual(listed[name]['canonical'], name)
        self.assertEqual([listed[n]['access'] for n in (*NAMES, 'system_capabilities')], ['read', 'write', 'read'])


class LocalAnalyze(Case):
    def test_playing_with_a_signal_is_healthy(self):
        h = self.local()
        result = self.call(h, 'diagnostics_analyze')
        self.assertEqual((result['root_cause'], result['mode'], result['source']),
                         ('healthy_playing', 'local', 'ops_server'))
        self.assertEqual(set(result['unavailable_readings']), {'alsa', 'pipewire'})

    def test_layers(self):
        def unreachable(h): h.camilla.get_state = mock.Mock(side_effect=OpsError('camilladsp_unreachable', 'x'))
        def silent(h): h.camilla.get_signal_levels = lambda: SILENT
        def muted(h): h.camilla.mute = True
        def no_ma(h): h.ma.reachable = False
        def odd(h): h.camilla.get_state = lambda: 'Dancing'
        def dhcp(h): h.recovery_state('waiting_for_dhcp')
        for state, processing, change, expected in (
                ('playing', 'Running', unreachable, 'worker_unreachable'),
                ('playing', 'Running', odd, 'worker_unreachable'),
                ('playing', 'Running', silent, 'silent_signal'),
                ('playing', 'Paused', None, 'stream_not_reaching_worker'),
                ('playing', 'Stalled', None, 'stream_not_reaching_worker'),
                ('playing', 'Running', muted, 'muted_or_zero_volume'),
                ('playing', 'Running', no_ma, 'music_assistant_unavailable'),
                ('playing', 'Starting', None, 'signal_unverified'),
                ('idle', 'Inactive', None, 'output_fault'),
                ('idle', 'Paused', None, 'idle_waiting_for_play'),
                ('idle', 'Running', silent, 'idle_waiting_for_play'),
                ('idle', 'Paused', dhcp, 'network_unavailable')):
            with self.subTest(state=state, processing=processing, change=change and change.__name__):
                h = self.local(state=state, processing=processing)
                if change:
                    change(h)
                self.assertEqual(self.call(h, 'diagnostics_analyze')['root_cause'], expected)

    def test_it_never_guesses_a_player(self):
        h = fakes.Harness(self)  # two players, none configured
        h.recovery_state('ready')
        h.ma.players[0]['volume_muted'] = True
        result = self.call(h, 'diagnostics_analyze')
        self.assertEqual(result['unavailable_readings']['player']['code'], 'ma_not_configured')
        self.assertNotIn('muted_or_zero_volume', [c['code'] for c in result['root_causes']])

    def test_a_broken_probe_is_a_reading_and_leaks_nothing(self):
        h = self.local()
        h.system.unit_logs = mock.Mock(side_effect=RuntimeError('secret-text /home/x'))
        with self.assertLogs('garage_audio.ops_mcp', 'ERROR'):
            result = self.call(h, 'diagnostics_analyze')
        self.assertEqual(result['unavailable_readings']['logs']['code'], 'probe_failed')
        self.assertNotIn('secret-text', json.dumps(result))
        self.assertNotIn('logs', self.call(h, 'diagnostics_analyze', include_logs=False)['unavailable_readings'])

    def test_it_changes_nothing(self):
        h = self.local({**fakes.READ_ONLY}, volume_muted=True)
        result = self.call(h, 'diagnostics_analyze')
        self.assertEqual(result['recommended_actions'][0]['ops_tool'], 'ma_set_mute')
        self.assertEqual((self.commands(h), h.system.actions), ([], []))
        self.dsp_untouched(h)
        self.assertFalse(h.state_dir.exists())
        self.refused(h, 'diagnostics_analyze', 'invalid_argument', extra=1)


class LocalRemediate(Case):
    def muted(self, **overrides):
        h = self.local(overrides)
        h.ma.players[0]['volume_muted'] = True
        original = h.ma.call

        def live(command, args=None):
            if command == 'players/cmd/volume_mute':
                h.ma.players[0]['volume_muted'] = args['muted']
            return original(command, args)
        h.ma.call = live
        return h

    def test_unmute_and_nothing_else(self):
        h = self.muted()
        dry = self.call(h, 'diagnostics_remediate', dry_run=True)
        self.assertEqual((dry['actions_taken'], dry['actions_skipped'][0]['skipped'], self.commands(h)),
                         ([], 'dry_run', []))
        result = self.call(h, 'diagnostics_remediate')
        self.assertEqual(self.commands(h), [('players/cmd/volume_mute', {'player_id': 'player-a', 'muted': False})])
        self.assertEqual([(a['tool'], a['ops_tool'], a['ok']) for a in result['actions_taken']],
                         [('audio_mute_set', 'ma_set_mute', True)])
        self.assertTrue(result['resolved'])
        self.assertEqual((h.ma.players[0]['volume_level'], h.system.actions), (20, []))
        self.dsp_untouched(h)

    def test_switches_of_this_server_apply(self):
        h = self.muted(allow_playback=False)
        for dry_run in (True, False):
            result = self.call(h, 'diagnostics_remediate', dry_run=dry_run)
            self.assertEqual((result['actions_taken'], result['actions_skipped'][0]['skipped']), ([], 'write_disabled'))
            self.assertIn('allow_playback', result['actions_skipped'][0]['detail'])
        self.refused(self.muted(allow_write=False), 'diagnostics_remediate', 'write_disabled', dry_run=True)
        self.assertEqual(self.commands(h), [])

    def test_zero_volume_silence_and_idle_are_not_fixed(self):
        for changes in ({'volume_level': 0}, {'volume_level': 0, 'volume_muted': True}, {'state': 'idle'}):
            with self.subTest(changes=changes):
                h = self.local()
                h.ma.players[0].update(changes)
                self.assertEqual(self.call(h, 'diagnostics_remediate')['actions_taken'], [])
                self.assertEqual(self.commands(h), [])
                self.dsp_untouched(h)

    def test_expired_trial_is_skipped_with_a_reason(self):
        h = self.local(state='idle', processing='Paused')
        with mock.patch('garage_audio.ops_mcp.dsp.trial_view', return_value={'seconds_remaining': 0.0}):
            for dry_run in (True, False):
                result = self.call(h, 'diagnostics_remediate', dry_run=dry_run)
                skipped, = [a for a in result['actions_skipped'] if a['tool'] == 'dsp_revert']
                self.assertEqual((result['actions_taken'], skipped['skipped']), ([], 'not_available_in_local_mode'))
                self.assertIn('dsp_restore_backup', skipped['detail'])
        self.dsp_untouched(h)

    def test_measurement_that_blocks_playback_is_aborted(self):
        h = self.local()
        rt = measure.runtime(h.ctx)
        rt.active = {'kind': 'sweep'}
        self.addCleanup(rt.abort.clear)
        result = self.call(h, 'diagnostics_remediate')
        self.assertEqual([(a['ops_tool'], a['ok']) for a in result['actions_taken']], [('measure_abort', True)])
        self.assertTrue(rt.abort.is_set())
        self.assertEqual((self.commands(h), h.system.actions), ([], []))

    def test_a_failed_fix_is_reported(self):
        h = self.muted()
        with mock.patch.object(h.ma, 'call', side_effect=lambda c, a=None: copy.deepcopy(h.ma.players)
                               if c == 'players/all' else (_ for _ in ()).throw(OpsError('ma_command_failed', 'no'))):
            result = self.call(h, 'diagnostics_remediate')
        self.assertEqual(result['actions_taken'][0]['error']['code'], 'ma_command_failed')
        self.assertFalse(result['resolved'])


class Worker(Case):
    def harness(self, reply, **overrides):
        return fakes.Harness(self, overrides, worker=Dashboard(reply))

    def test_the_dashboard_answers(self):
        h = self.harness(ok(DIAGNOSIS))
        result = self.call(h, 'diagnostics_analyze', include_logs=False)
        self.assertEqual(h.worker.envelopes, [('diagnostics_analyze', {'include_logs': False})])
        self.assertEqual((result['root_cause'], result['mode'], result['source']),
                         ('muted_or_zero_volume', 'worker', 'dashboard'))
        self.assertEqual([a['ops_tool'] for a in result['recommended_actions']], ['ma_set_mute', None])
        h.worker.reply = ok(REMEDIATION)
        self.assertEqual(self.call(h, 'diagnostics_remediate', dry_run=True)['mode'], 'worker')
        self.assertEqual(h.worker.envelopes[-1], ('diagnostics_remediate', {'dry_run': True}))
        self.assertEqual((h.ma.calls, h.system.actions, h.camilla.events, h.worker.calls), ([], [], [], []))

    def test_the_real_bridge_answers(self):
        h = fakes.Harness(self, worker=fakes.FakeWorker())
        h.worker.use_dashboard(h.root)
        self.assertEqual(self.call(h, 'diagnostics_analyze')['root_cause'], 'idle_waiting_for_play')
        before = copy.deepcopy(h.worker.configuration)
        result = self.call(h, 'diagnostics_remediate')
        self.assertEqual((result['actions_taken'], h.worker.configuration, h.worker.runs), ([], before, 0))

    def test_analyze_without_the_dashboard_uses_own_readings(self):
        h = self.harness(no_reply())
        h.recovery_state('waiting_for_dhcp')
        result = self.call(h, 'diagnostics_analyze')
        self.assertEqual((result['root_cause'], result['source'], result['dashboard_error']['code']),
                         ('worker_unreachable', 'ops_server', 'worker_unavailable'))
        self.assertIn('network_unavailable', [c['code'] for c in result['root_causes']])
        self.assertEqual(result['unavailable_readings']['worker']['code'], 'worker_unavailable')
        self.assertEqual(h.camilla.events, [])

    def test_remediate_without_the_dashboard_does_nothing_here(self):
        h = self.harness(no_reply())
        error = self.refused(h, 'diagnostics_remediate', 'worker_unavailable')
        self.assertEqual(error.details['outcome'], 'unknown')
        self.assertEqual((len(h.worker.envelopes), h.ma.calls, h.system.actions), (1, [], []))

    def test_dashboard_refusals_and_junk_become_ops_errors(self):
        for reply, code in (
                ({'ok': False, 'result': None, 'error': {'code': 'service_unavailable', 'message': 'x'}},
                 'worker_unavailable'),
                ({'ok': False, 'result': None, 'error': {'code': 'unknown_operation', 'message': 'x'}},
                 'unknown_operation'),
                ({'ok': False, 'result': None, 'error': 'Traceback secret-text'}, 'worker_unavailable'),
                ({'ok': True, 'result': 'secret-text'}, 'worker_unavailable')):
            with self.subTest(code=code, reply=str(reply)[:60]):
                error = self.refused(self.harness(reply), 'diagnostics_remediate', code)
                self.assertNotIn('secret-text', json.dumps(error.payload()))
        self.refused(self.harness({'ok': False, 'error': {'code': 'unknown_operation', 'message': 'x'}}),
                     'diagnostics_analyze', 'unknown_operation')

    def test_the_dashboard_cannot_unmute_past_a_tightened_server(self):
        h = self.harness(ok(REMEDIATION), allow_playback=False)
        self.assertIn('allow_playback', self.refused(h, 'diagnostics_remediate', 'write_disabled').message)
        self.assertEqual(h.worker.envelopes, [])
        self.call(h, 'diagnostics_remediate', dry_run=True)
        self.assertEqual(h.worker.envelopes, [('diagnostics_remediate', {'dry_run': True})])


class Capabilities(Case):
    def listed(self, result):
        return {t['name']: t for group in result['domains'].values() for t in group['tools']}

    def test_full_inventory(self):
        result = self.call(fakes.Harness(self), 'system_capabilities')
        self.assertEqual((result['mode'], result['server_mode'], result['policy']),
                         ('local', 'legacy', 'agent applies changes directly within hard speaker-safety bounds'))
        listed = self.listed(result)
        self.assertEqual(set(listed), set(tools.TOOL_NAMES))
        self.assertEqual(result['tool_count'], tools.TOOL_COUNT)
        self.assertEqual(sum(len(names) for _, names in discovery.DOMAINS.values()), tools.TOOL_COUNT)
        for name, item in listed.items():
            with self.subTest(tool=name):
                self.assertEqual(item['access'], tools.BY_NAME[name].access)
                self.assertRegex(item['purpose'], r'^[A-Z].{12,330}[.?]$')
                self.assertEqual(item['available_in_current_mode'], name not in discovery.WORKER_ONLY)
                self.assertEqual({p['name'] for p in item['parameters']}, set(tools.BY_NAME[name].schema['properties']))
        self.assertIn('worker mode', listed['dsp_set_crossover']['reason'])
        self.assertIn({'name': 'player_id', 'type': 'string', 'required': True}, listed['ma_set_mute']['parameters'])
        self.assertEqual(listed['ma_set_mute']['canonical'], 'audio_mute_set')

    def test_worker_mode_and_switches(self):
        h = fakes.Harness(self, {'allow_playback': False}, worker=fakes.FakeWorker())
        result = self.call(h, 'system_capabilities')
        listed = self.listed(result)
        self.assertEqual((result['mode'], h.worker.calls, h.ma.calls), ('worker', [], []))
        self.assertEqual({n for n, t in listed.items() if not t['available_in_current_mode']}, discovery.LOCAL_ONLY)
        self.assertEqual({n for n, t in listed.items() if not t['enabled']},
                         {t.name for t in tools.TOOLS if t.access in (tools.PLAYBACK, tools.DELEGATE)})
        self.assertIn('allow_playback', listed['ma_play_media']['reason'])
        self.assertIn('dry_run', listed['diagnostics_remediate']['reason'])
        reviewed = fakes.Harness(self, worker=fakes.FakeWorker(), approvals=())
        self.assertIn('require_approval', self.listed(self.call(reviewed, 'system_capabilities'))[
            'dsp_snapshot_restore']['reason'])

    def test_mode_sets_match_the_handlers(self):
        self.assertEqual({t.name for t in tools.TOOLS if t.description.startswith(tools.WORKER_ONLY)}
                         | {'room_confirm_correction', 'room_revert_correction', 'agent_ask'}, discovery.WORKER_ONLY)
        self.assertEqual({t.name for t in tools.TOOLS if t.description.startswith('LEGACY')}, discovery.LOCAL_ONLY)
        stamp, digest = '20260101T000000.000000Z-00000000', 'a' * 64
        arguments = {'dsp_set_crossover': {'frequency_hz': 80}, 'dsp_snapshot_save': {'name': 'x'},
                     'dsp_snapshot_restore': {'id': 'a' * 32}, 'dsp_snapshot_delete': {'id': 'a' * 32},
                     'dsp_preset_apply': {'preset': 'flat'}, 'dsp_ab_compare': {'action': 'start'},
                     'dsp_identify_speaker': {'speaker': 'main_left'}, 'room_confirm_correction': {'proposal_id': digest},
                     'room_revert_correction': {'proposal_id': digest}, 'agent_ask': {'message': 'x'},
                     'dsp_set_main_volume': {'volume_db': -40}, 'dsp_set_mute': {'muted': True},
                     'dsp_restore_backup': {'backup_id': stamp}}
        for names, code, worker in ((discovery.WORKER_ONLY, 'worker_not_configured', None),
                                    (discovery.LOCAL_ONLY, 'not_available_worker_mode', fakes.FakeWorker())):
            for name in sorted(names):
                with self.subTest(tool=name):
                    self.refused(fakes.Harness(self, worker=worker), name, code, **arguments.get(name, {}))

    def test_domain_filter(self):
        h = fakes.Harness(self)
        full = self.call(h, 'system_capabilities')
        for domain in discovery.DOMAINS:
            result = self.call(h, 'system_capabilities', domain=domain)
            self.assertEqual(result['domains'], {domain: full['domains'][domain]})
            self.assertEqual((result['domain_filter'], result['tool_count']),
                             (domain, len(full['domains'][domain]['tools'])))
        self.refused(h, 'system_capabilities', 'invalid_argument', domain='plumbing')
        self.refused(h, 'system_capabilities', 'invalid_argument', extra=1)

    def test_safety_numbers_come_from_the_limits(self):
        for worker in (None, fakes.FakeWorker()):
            safety = self.call(fakes.Harness(self, worker=worker), 'system_capabilities')['safety_invariants']
            self.assertEqual((safety['eq'], safety['tweeter_highpass']['lowest_floor_hz']),
                             ({'cut_only': True, 'max_gain_db': 0}, BOUNDS['tweeter_highpass_hz'][0]))
            self.assertEqual((safety['measurement_ceiling_dbfs']['hard'], safety['identify_ceiling_dbfs']['hard']),
                             (-12, -20))
            self.assertLessEqual(safety['measurement_ceiling_dbfs']['effective'], BOUNDS['measurement_dbfs'][1])
            self.assertEqual((safety['play_cap']['seconds'], safety['play_cap']['hours']), (PLAY_CAP_SECONDS, 4))

    def test_it_is_read_only(self):
        h = fakes.Harness(self, fakes.READ_ONLY)
        self.call(h, 'system_capabilities')
        self.assertEqual((h.ma.calls, h.camilla.events, h.system.actions, h.state_dir.exists()), ([], [], [], False))


class Safety(Case):
    def test_no_fix_can_reach_volume_playback_eq_or_limits(self):
        from garage_audio import smart_diagnostics
        from garage_audio.ops_mcp import diagnostics
        self.assertEqual(set(diagnostics.LOCAL_FIXES), set(smart_diagnostics.SAFE_FIXES))
        self.assertEqual({n for n in diagnostics.LOCAL_FIXES.values() if n},
                         {'ma_set_mute', 'measure_abort', 'recover_audio_stack'})
        self.assertLessEqual(set(diagnostics.OPS_TOOLS.values()), set(tools.TOOL_NAMES))
        for name in NAMES:
            self.assertFalse(re.search('volume|level|gain|limit', json.dumps(sorted(tools.BY_NAME[name].schema['properties']))))

    def test_limits_are_the_same_before_and_after(self):
        h = self.local(volume_muted=False)
        before = (copy.deepcopy(BOUNDS), PLAY_CAP_SECONDS, h.config.public())
        self.call(h, 'diagnostics_analyze')
        self.call(h, 'diagnostics_remediate')
        self.call(h, 'system_capabilities')
        self.assertEqual((BOUNDS, PLAY_CAP_SECONDS, h.config.public()), before)


if __name__ == '__main__':
    unittest.main()
