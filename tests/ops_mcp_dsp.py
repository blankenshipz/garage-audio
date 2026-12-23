"""Ops MCP CamillaDSP tools over a fake CamillaDSP and a fake websocket (no network)."""
import copy
import importlib.util
import json
import random
import unittest
from pathlib import Path
from unittest import mock

from garage_audio.ops_mcp import __main__ as server
from garage_audio.ops_mcp import clients, dsp, tools
from garage_audio.ops_mcp.context import Context
from garage_audio.ops_mcp.errors import OpsError

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

WRITE = {'allow_write': True}


class ReadTools(unittest.TestCase):
    def test_levels_and_partial_failure(self):
        h = fakes.Harness(self)
        levels = tools.call(h.ctx, 'dsp_get_levels', {})
        self.assertEqual(levels['state'], 'Running')
        self.assertEqual(levels['clipped_samples'], 0)
        self.assertEqual(levels['volume_db'], -20.0)
        self.assertEqual(levels['volume_ceiling_db'], -10.0)

        def broken():
            raise OpsError('camilladsp_unsupported', 'CamillaDSP does not support GetClippedSamples')
        h.camilla.get_clipped_samples = broken
        levels = tools.call(h.ctx, 'dsp_get_levels', {})
        self.assertEqual(levels['clipped_samples']['error']['code'], 'camilladsp_unsupported')
        self.assertEqual(levels['state'], 'Running')

    def test_filters_summary_and_config(self):
        h = fakes.Harness(self)
        summary = tools.call(h.ctx, 'dsp_get_filters', {})
        self.assertEqual(summary['playback_channels'], 4)
        self.assertEqual(summary['channel_map'], {'left': 0, 'right': 1, 'sub': 2})
        self.assertEqual(summary['filters']['peq_left_1']['parameters']['gain'], -3.0)
        self.assertEqual(summary['limit_violations'], [])
        active = tools.call(h.ctx, 'dsp_get_config', {})
        self.assertEqual(active['config'], fakes.base_config())

    def test_unreachable_is_structured(self):
        h = fakes.Harness(self, camilla=fakes.FakeCamilla(reachable=False))
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'dsp_get_config', {})
        self.assertEqual(caught.exception.code, 'camilladsp_unreachable')


class Pipeline(unittest.TestCase):
    def test_ensure_in_pipeline_modern_and_legacy(self):
        config = fakes.base_config()
        dsp.ensure_in_pipeline(config, 'peq_left_1', 0)          # already present: untouched
        self.assertEqual(config['pipeline'], fakes.base_config()['pipeline'])
        dsp.ensure_in_pipeline(config, 'ops_sub_delay', 2)
        self.assertEqual(config['pipeline'][-1], {'type': 'Filter', 'names': ['ops_sub_delay'], 'channels': [2]})
        dsp.ensure_in_pipeline(config, 'ops_sub_gain', 2)        # joins the ops-owned step
        self.assertEqual(config['pipeline'][-1]['names'], ['ops_sub_delay', 'ops_sub_gain'])
        legacy = {'pipeline': [{'type': 'Filter', 'channel': 0, 'names': ['x']}]}
        dsp.ensure_in_pipeline(legacy, 'ops_left_gain', 0)
        self.assertEqual(legacy['pipeline'][-1], {'type': 'Filter', 'names': ['ops_left_gain'], 'channel': 0})

    def test_inert_steps_are_repaired(self):
        def step(names, **extra):
            return {'type': 'Filter', 'names': list(names), **extra}

        fresh = step(['ops_left_gain'], channels=[0])
        for label, steps, expected in (
                ('wrong channel', [step(['ops_left_gain'], channels=[1])], [fresh]),
                ('several channels', [step(['ops_left_gain'], channels=[0, 1])], [fresh]),
                ('bypassed', [step(['ops_left_gain'], channels=[0], bypassed=True)], [fresh]),
                ('no channels', [step(['ops_left_gain'])], [fresh]),
                ('null channels', [step(['ops_left_gain'], channels=None)], [fresh]),
                ('legacy channel key', [step(['ops_left_gain'], channel=1)], [step(['ops_left_gain'], channel=0)]),
                ('others in the step stay', [step(['x', 'ops_left_gain', 'ops_y'], channels=[1])],
                 [step(['x', 'ops_y'], channels=[1]), fresh]),
                ('never joins a bypassed step', [step(['ops_y'], channels=[0], bypassed=True)],
                 [step(['ops_y'], channels=[0], bypassed=True), fresh]),
                ('joins the active ops step', [step(['ops_left_gain'], channels=[1]), step(['ops_y'], channels=[0])],
                 [step(['ops_y', 'ops_left_gain'], channels=[0])]),
                ('right and wrong step', [step(['ops_left_gain'], channels=[1]), step(['x', 'ops_left_gain'], channels=[0])],
                 [step(['x', 'ops_left_gain'], channels=[0])]),
                ('already right', [step(['ops_left_gain', 'x'], channels=[0], bypassed=False)],
                 [step(['ops_left_gain', 'x'], channels=[0], bypassed=False)]),
                ('already right, legacy', [step(['ops_left_gain'], channel=0)], [step(['ops_left_gain'], channel=0)])):
            with self.subTest(label):
                config = {'pipeline': [{'type': 'Mixer', 'name': 'to4'}, *copy.deepcopy(steps)]}
                dsp.ensure_in_pipeline(config, 'ops_left_gain', 0)
                self.assertEqual(config['pipeline'], [{'type': 'Mixer', 'name': 'to4'}, *expected])

        # A filter the server does not own stays in the active step it is in, but a bypassed one is no home.
        for steps in ([step(['eq'], channels=[1])], [step(['eq'])], [step(['eq'], channels=[0], bypassed=True),
                                                                     step(['eq'], channel=1)]):
            with self.subTest(steps=steps):
                config = {'pipeline': copy.deepcopy(steps)}
                dsp.ensure_in_pipeline(config, 'eq', 0)
                self.assertEqual(config['pipeline'], steps)
        config = {'pipeline': [step(['eq'], channels=[0], bypassed=True)]}
        dsp.ensure_in_pipeline(config, 'eq', 0)
        self.assertEqual(config['pipeline'], [step(['eq'], channels=[0])])

    def test_gain_and_delay_tools_repair_an_inert_step(self):
        for extra in ({'channels': [1]}, {'channels': [0], 'bypassed': True}):
            for tool, args, name in (('dsp_set_channel_gain', {'gain_db': -3}, 'ops_left_gain'),
                                     ('dsp_set_channel_delay', {'delay_ms': 2}, 'ops_left_delay')):
                with self.subTest(tool, extra=extra):
                    h = fakes.Harness(self, WRITE)
                    h.camilla.config['pipeline'].append({'type': 'Filter', 'names': [name], **extra})
                    self.assertTrue(tools.call(h.ctx, tool, {'channel': 'left', **args})['ok'])
                    self.assertEqual([s for s in h.camilla.config['pipeline'] if name in (s.get('names') or [])],
                                     [{'type': 'Filter', 'names': [name], 'channels': [0]}])

    def test_remove_filters_drops_empty_steps(self):
        config = fakes.base_config()
        dsp.remove_filters(config, ['sub_lowpass'])
        self.assertNotIn('sub_lowpass', config['filters'])
        self.assertEqual(len(config['pipeline']), 2)


class Edits(unittest.TestCase):
    def test_update_existing_peq(self):
        h = fakes.Harness(self, WRITE)
        result = tools.call(h.ctx, 'dsp_update_peq', {'filter': 'peq_left_1', 'gain': -5, 'reason': 'tame 120 Hz'})
        self.assertTrue(result['readback_verified'])
        self.assertEqual(h.camilla.config['filters']['peq_left_1']['parameters'],
                         {'type': 'Peaking', 'freq': 120.0, 'q': 2.0, 'gain': -5.0})
        # read, validate, (backup on disk), apply, read back
        self.assertEqual(h.camilla.events, ['get_config', 'validate', 'set_config', 'get_config'])
        backups = tools.call(h.ctx, 'dsp_list_backups', {})['backups']
        self.assertEqual(backups[0]['id'], result['backup_id'])
        self.assertEqual(backups[0]['reason'], 'tame 120 Hz')

    def test_create_peq_needs_channel_and_all_params(self):
        h = fakes.Harness(self, WRITE)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'dsp_update_peq', {'filter': 'new_peq', 'gain': -2})
        self.assertEqual(caught.exception.code, 'not_found')
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'dsp_update_peq', {'filter': 'new_peq', 'channel': 'right', 'gain': -2})
        self.assertEqual(caught.exception.code, 'invalid_argument')
        result = tools.call(h.ctx, 'dsp_update_peq', {'filter': 'new_peq', 'channel': 'right', 'freq': 60,
                                                      'q': 4, 'gain': -6})
        self.assertEqual(result['changed_filters'], ['new_peq'])
        step = h.camilla.config['pipeline'][-1]
        self.assertEqual(step, {'type': 'Filter', 'names': ['new_peq'], 'channels': [1]})

    def test_wrong_type_and_unmapped_channel(self):
        h = fakes.Harness(self, {'allow_write': True, 'camilladsp': {'channels': {'left': 0, 'right': 1}}})
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'dsp_update_peq', {'filter': 'sub_lowpass', 'gain': -1})
        self.assertEqual(caught.exception.code, 'wrong_filter_type')
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'dsp_set_channel_delay', {'channel': 'sub', 'delay_ms': 1})
        self.assertEqual(caught.exception.code, 'channel_not_mapped')
        self.assertNotIn('set_config', h.camilla.events)
        self.assertEqual(tools.call(h.ctx, 'dsp_list_backups', {})['backups'], [])

    def test_index_outside_live_route_mixer_is_refused(self):
        # A worker-compiled graph routes outputs 3/4/5 (indexes 2/3/4) through a mixer named route.
        config = fakes.base_config()
        config['devices']['playback']['channels'] = 12
        config['mixers'] = {'route': {'channels': {'in': 2, 'out': 12}, 'mapping': [
            {'dest': 2, 'sources': [{'channel': 0, 'gain': 0}]}, {'dest': 3, 'sources': [{'channel': 1, 'gain': 0}]},
            {'dest': 4, 'sources': [{'channel': 0, 'gain': -6}, {'channel': 1, 'gain': -6}]}]}}
        config['pipeline'] = [{'type': 'Mixer', 'name': 'route'}]
        config['filters'] = {}
        stale = fakes.Harness(self, WRITE, camilla=fakes.FakeCamilla(config))  # harness map is 0/1/2
        for tool, args in (('dsp_set_channel_delay', {'channel': 'left', 'delay_ms': 1}),
                           ('dsp_set_channel_gain', {'channel': 'right', 'gain_db': -1}),
                           ('dsp_update_peq', {'filter': 'new_peq', 'channel': 'left', 'freq': 60, 'q': 4, 'gain': -3})):
            with self.subTest(tool), self.assertRaises(OpsError) as caught:
                tools.call(stale.ctx, tool, args)
            self.assertEqual(caught.exception.code, 'channel_not_routed')
            self.assertEqual(caught.exception.details['routed'], [2, 3, 4])
        self.assertNotIn('set_config', stale.camilla.events)
        self.assertEqual(stale.camilla.config, config)
        # Index 2 is routed (it is the left main there), so the stale map's "sub" passes this
        # check: the check catches inert filters, it cannot tell which speaker an index is.
        self.assertEqual(dsp.channel_index(stale.ctx, 'sub', config), 2)
        good = fakes.Harness(self, {**WRITE, 'camilladsp': {'channels': {'left': 2, 'right': 3, 'sub': 4}}},
                             camilla=fakes.FakeCamilla(config))
        result = tools.call(good.ctx, 'dsp_set_channel_delay', {'channel': 'sub', 'delay_ms': 1})
        self.assertEqual(good.camilla.config['pipeline'][-1], {'type': 'Filter', 'names': result['changed_filters'], 'channels': [4]})
        # Without a mixer named route (legacy native graphs) the configured map is used as before.
        self.assertEqual(dsp.channel_index(stale.ctx, 'left', fakes.base_config()), 0)
        self.assertEqual(dsp.channel_index(stale.ctx, 'left'), 0)

        h = fakes.Harness(self, WRITE)
        tools.call(h.ctx, 'dsp_set_channel_delay', {'channel': 'sub', 'delay_ms': 3.5})
        tools.call(h.ctx, 'dsp_set_channel_gain', {'channel': 'sub', 'gain_db': -2.5})
        filters = h.camilla.config['filters']
        self.assertEqual(filters['ops_sub_delay'], {'type': 'Delay', 'parameters': {'delay': 3.5, 'unit': 'ms',
                                                                                    'subsample': False}})
        self.assertEqual(filters['ops_sub_gain']['parameters']['gain'], -2.5)
        self.assertEqual(h.camilla.config['pipeline'][-1], {'type': 'Filter', 'names': ['ops_sub_delay', 'ops_sub_gain'],
                                                            'channels': [2]})
        # Updating again edits in place; the pipeline is not duplicated.
        tools.call(h.ctx, 'dsp_set_channel_delay', {'channel': 'sub', 'delay_ms': 4})
        self.assertEqual(sum('ops_sub_delay' in (s.get('names') or []) for s in h.camilla.config['pipeline']), 1)
        self.assertEqual(len(tools.call(h.ctx, 'dsp_list_backups', {})['backups']), 3)

    def test_volume_and_mute_are_backed_up(self):
        h = fakes.Harness(self, WRITE)
        result = tools.call(h.ctx, 'dsp_set_main_volume', {'volume_db': -25})
        self.assertEqual(result['readback_db'], -25.0)
        self.assertEqual(h.camilla.volume, -25.0)
        record = h.ctx.backups.get(result['backup_id'])
        self.assertEqual(record['volume_db'], -20.0)   # pre-change volume is what the backup keeps
        with self.assertRaises(OpsError):
            tools.call(h.ctx, 'dsp_set_main_volume', {'volume_db': -5})   # above the -10 dB default ceiling
        self.assertEqual(h.camilla.volume, -25.0)
        muted = tools.call(h.ctx, 'dsp_set_mute', {'muted': True})
        self.assertTrue(muted['readback'])
        self.assertFalse(h.ctx.backups.get(muted['backup_id'])['mute'])

    def test_restore_with_volume(self):
        h = fakes.Harness(self, WRITE)
        first = tools.call(h.ctx, 'dsp_set_channel_gain', {'channel': 'left', 'gain_db': -3})
        tools.call(h.ctx, 'dsp_set_main_volume', {'volume_db': -30})
        restored = tools.call(h.ctx, 'dsp_restore_backup', {'backup_id': first['backup_id'], 'restore_volume': True})
        self.assertNotIn('ops_left_gain', h.camilla.config['filters'])
        self.assertEqual(h.camilla.volume, -20.0)
        self.assertEqual(restored['restored_from'], first['backup_id'])
        self.assertEqual(h.ctx.backups.get(restored['backup_id'])['volume_db'], -30.0)


class BadBackups(unittest.TestCase):
    def test_bad_records_do_not_hide_good_ones(self):
        h = fakes.Harness(self, WRITE)
        good = [tools.call(h.ctx, 'dsp_set_channel_gain', {'channel': 'left', 'gain_db': -3})['backup_id']]
        bad = [h.ctx.backups.save({'tool': 't', 'config': config})['id']
               for config in ([1], 'text', None, 7, {'filters': 5}, {'filters': ['x']})]
        nested = h.ctx.backups.save({'tool': 't', 'config': {}})['id']
        (h.ctx.backups.directory / f'{nested}.json').write_text('[' * 200_000 + ']' * 200_000)
        bad.append(nested)
        good.append(tools.call(h.ctx, 'dsp_set_channel_gain', {'channel': 'left', 'gain_db': -4})['backup_id'])
        rows = {row['id']: row for row in tools.call(h.ctx, 'dsp_list_backups', {})['backups']}
        self.assertEqual(set(rows), {*good, *bad})
        for ident in bad:
            with self.subTest(ident=ident):
                self.assertEqual(set(rows[ident]), {'id', 'error'})
                self.assertEqual(rows[ident]['error']['code'], 'unreadable')
        self.assertEqual([rows[ident]['filters'] for ident in good], [3, 4])
        self.assertEqual(rows[good[0]]['title'], 'synthetic')
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'dsp_restore_backup', {'backup_id': nested})
        self.assertEqual(caught.exception.code, 'unreadable')


class Trial(unittest.TestCase):
    """With require_approval an unconfirmed change always ends in the configuration from before it."""
    WINDOW = 300.0

    def setUp(self):
        self.contexts = []
        self.addCleanup(self.cancel_timers)
        quiet = mock.patch.object(dsp, 'LOG')
        self.log = quiet.start()
        self.addCleanup(quiet.stop)

    def cancel_timers(self):
        for ctx in self.contexts:
            timer = getattr(ctx, '_dsp_revert_timer', None)
            if timer is not None:
                timer.cancel()

    def harness(self, **overrides):
        h = fakes.Harness(self, {**WRITE, **overrides}, approvals=('dsp',))
        self.contexts.append(h.ctx)
        self.original = copy.deepcopy(h.camilla.config)
        self.path = h.state_dir / dsp.PENDING_FILE
        return h

    def restart(self, h):
        """A new server process: same state directory, no timer."""
        self.cancel_timers()
        ctx = Context(h.config, h.ctx.clients, h.clock)
        ctx.approvals_owner_uid = h.ctx.approvals_owner_uid
        self.contexts.append(ctx)
        return ctx

    def gain(self, h, value=-3, channel='left'):
        return tools.call(h.ctx, 'dsp_set_channel_gain', {'channel': channel, 'gain_db': value})

    def armed(self, ctx):
        timer = getattr(ctx, '_dsp_revert_timer', None)
        return timer is not None and timer.is_alive() and not timer.finished.is_set()

    def assert_restored(self, h, outcome):
        self.assertTrue(outcome['reverted'], outcome)
        self.assertEqual(h.camilla.config, self.original)
        self.assertIsNone(dsp.pending(h.ctx))

    def test_volume_writes_never_prune_the_trial_baseline(self):
        h = self.harness(camilladsp={'backup_retention': 5})
        baseline = self.gain(h)['backup_id']
        for step in range(6):
            tools.call(h.ctx, 'dsp_set_main_volume', {'volume_db': -21 - step})
            tools.call(h.ctx, 'dsp_set_mute', {'muted': True})
        kept = h.ctx.backups.list()
        self.assertIn(baseline, kept)
        self.assertLessEqual(len(kept), 6)                       # only the protected entry is extra
        h.clock.advance(400)
        self.assert_restored(h, dsp.revert_expired(h.ctx))
        tools.call(h.ctx, 'dsp_set_mute', {'muted': True})
        self.assertEqual(len(h.ctx.backups.list()), 5)           # bounded again once the trial is over

    def test_failed_restore_keeps_baseline_and_other_backups(self):
        h = self.harness(camilladsp={'backup_retention': 5})
        for step in range(3):
            tools.call(h.ctx, 'dsp_set_main_volume', {'volume_db': -21 - step})
        baseline = self.gain(h)['backup_id']
        before = set(h.ctx.backups.list())
        h.clock.advance(400)
        h.camilla.fail_set = True
        for _ in range(20):
            with self.assertRaises(OpsError):
                dsp.revert_expired(h.ctx)
        self.assertEqual(h.ctx.backups.get(baseline)['config'], self.original)
        kept = h.ctx.backups.list()
        self.assertLessEqual(before, set(kept))
        expired = [i for i in kept if h.ctx.backups.get(i)['tool'] == 'dsp_trial_expired']
        self.assertEqual(len(expired), 1)
        h.camilla.fail_set = False
        outcome = dsp.revert_expired(h.ctx)
        self.assert_restored(h, outcome)
        self.assertEqual(outcome['backup_id'], expired[0])

    def test_restart_inside_the_window_arms_the_timer(self):
        h = self.harness()
        self.gain(h)
        h.clock.advance(100)
        ctx = self.restart(h)
        self.assertTrue(dsp.resume_trial(ctx)['pending'])
        self.assertTrue(self.armed(ctx))
        self.assertLessEqual(ctx._dsp_revert_timer.interval, 201)
        h.clock.advance(300)
        ctx = self.restart(h)
        h.camilla.reachable = False
        with self.assertRaises(OpsError):
            dsp.resume_trial(ctx)
        self.assertTrue(self.armed(ctx))                         # a retry, not "the next write"
        h.camilla.reachable = True
        ctx = self.restart(h)
        self.assert_restored(h, dsp.resume_trial(ctx))
        self.assertFalse(self.armed(ctx))
        self.assertEqual(dsp.resume_trial(ctx), {'reverted': False, 'pending': False})
        self.assertFalse(self.armed(ctx))

    def test_server_start_resumes_the_trial(self):
        h = self.harness()
        for problem in (None, OpsError('camilladsp_unreachable', 'down'), OSError(28, 'full')):
            with self.subTest(problem=problem), mock.patch.object(server, 'load_config', return_value=h.config), \
                    mock.patch('garage_audio.ops_mcp.transport.run_stdio') as run, \
                    mock.patch.object(server.logging, 'basicConfig'), \
                    mock.patch.object(server.logging, 'getLogger'), \
                    mock.patch.object(dsp, 'resume_trial', side_effect=problem, return_value={}) as resume:
                self.assertEqual(server.main([]), 0)
                resume.assert_called_once()
                run.assert_called_once()

    def test_trial_is_recorded_before_the_change_is_sent(self):
        h = self.harness()
        with mock.patch.object(dsp, 'atomic_write_json', side_effect=OSError(28, 'No space left on device')):
            with self.assertRaises(OpsError):
                self.gain(h)
        self.assertNotIn('set_config', h.camilla.events)
        self.assertEqual(h.camilla.config, self.original)
        self.assertIsNone(dsp.pending(h.ctx))
        seen = []
        real = h.camilla.set_config

        def spy(config):
            seen.append((dsp.pending(h.ctx), self.armed(h.ctx)))
            real(config)
        h.camilla.set_config = spy
        result = self.gain(h)
        self.assertEqual(seen[0][0]['backup_id'], result['backup_id'])
        self.assertTrue(seen[0][1])

    def test_rejected_apply_restores_the_previous_trial_state(self):
        h = self.harness()
        h.camilla.fail_set = True
        with self.assertRaises(OpsError) as caught:
            self.gain(h)
        self.assertEqual(caught.exception.code, 'camilladsp_rejected')
        self.assertIn('nothing applied', caught.exception.message)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.armed(h.ctx))

        h.camilla.fail_set = False
        baseline = self.gain(h)['backup_id']
        record = self.path.read_bytes()
        h.clock.advance(100)
        h.camilla.fail_set = True
        with self.assertRaises(OpsError):
            self.gain(h, -6)
        self.assertEqual(self.path.read_bytes(), record)
        self.assertTrue(self.armed(h.ctx))
        self.assertLessEqual(h.ctx._dsp_revert_timer.interval, 201)

        # No answer: CamillaDSP may have applied it, so the trial must go on.
        h.camilla.fail_set = False
        real = h.camilla.set_config

        def lost_reply(config):
            real(config)
            raise OpsError('camilladsp_unreachable', 'CamillaDSP websocket connection failed')
        h.camilla.set_config = lost_reply
        with self.assertRaises(OpsError) as caught:
            self.gain(h, -6)
        self.assertNotIn('nothing applied', caught.exception.message)
        self.assertIn('unknown', caught.exception.message)
        pending = dsp.pending(h.ctx)
        self.assertEqual((pending['backup_id'], pending['changes']), (baseline, 2))
        self.assertTrue(self.armed(h.ctx))
        h.camilla.set_config = real
        h.clock.advance(400)
        self.assert_restored(h, dsp.revert_expired(h.ctx))

    def test_timer_rearms_after_unexpected_errors(self):
        h = self.harness()
        self.gain(h)
        h.clock.advance(400)
        self.cancel_timers()
        with mock.patch.object(dsp, '_backup', side_effect=OSError(28, 'No space left on device')):
            dsp._timer_fired(h.ctx)
        self.assertIsNotNone(dsp.pending(h.ctx))
        self.assertTrue(self.armed(h.ctx))
        self.cancel_timers()
        dsp._timer_fired(h.ctx)
        self.assertEqual(h.camilla.config, self.original)
        self.assertFalse(self.armed(h.ctx))

    def test_transient_read_errors_do_not_end_the_trial(self):
        h = self.harness()
        self.gain(h)
        h.clock.advance(400)
        for target in ('garage_audio.ops_mcp.dsp.read_json', 'garage_audio.ops_mcp.backups.read_json'):
            self.cancel_timers()
            with self.subTest(target), mock.patch(target, side_effect=OSError(24, 'Too many open files')):
                dsp._timer_fired(h.ctx)
                self.assertTrue(self.armed(h.ctx))
            self.assertTrue(self.path.exists())
        self.assert_restored(h, dsp.revert_expired(h.ctx))

    def test_clock_step_and_odd_deadlines(self):
        h = self.harness()
        self.gain(h)
        h.clock.advance(-86400)
        self.assertLessEqual(dsp.trial_view(h.ctx)['seconds_remaining'], self.WINDOW)
        self.assertLessEqual(dsp.revert_expired(h.ctx)['seconds_remaining'], self.WINDOW)
        h.clock.advance(200)
        self.assertLessEqual(dsp.revert_expired(h.ctx)['seconds_remaining'], 101)   # it does not slide again
        h.clock.advance(101)
        self.assert_restored(h, dsp.revert_expired(h.ctx))
        for text in ('Infinity', '-Infinity', 'NaN', '1e400', '1' + '0' * 400, 'true', '"soon"', 'null', '[]'):
            with self.subTest(deadline=text[:20]):
                baseline = self.gain(h)['backup_id']
                self.path.write_text(f'{{"backup_id": "{baseline}", "changes": "x", "deadline": {text}}}')
                self.assertLessEqual(dsp.trial_view(h.ctx)['seconds_remaining'], self.WINDOW)
                outcome = dsp.revert_expired(h.ctx)
                self.assertTrue(outcome['pending'])
                self.assertLessEqual(outcome['seconds_remaining'], self.WINDOW)
                h.clock.advance(self.WINDOW + 1)
                self.assert_restored(h, dsp.revert_expired(h.ctx))

    def test_record_without_a_baseline_is_set_aside_and_logged(self):
        h = self.harness()
        self.gain(h)
        self.path.write_text('{"backup_id": "2026')
        self.assertIsNone(dsp.trial_view(h.ctx))
        self.assertEqual(dsp.revert_expired(h.ctx), {'reverted': False, 'pending': False})
        self.assertFalse(self.path.exists())
        self.assertEqual(self.path.with_name('pending-dsp.json.invalid').read_text(), '{"backup_id": "2026')
        self.log.error.assert_called_once()

    def test_damaged_baseline_ends_the_trial(self):
        """Nothing can be restored, but later writes must not be blocked for ever."""
        for label, data in (('nested', b'[' * 200_000), ('too large', b' ' * (4 * 1024 * 1024 + 1))):
            with self.subTest(label):
                h = self.harness()
                baseline = self.gain(h)['backup_id']
                (h.ctx.backups.directory / f'{baseline}.json').write_bytes(data)
                h.clock.advance(400)
                self.assertEqual(dsp.revert_expired(h.ctx), {'reverted': False, 'pending': False,
                                                             'error': 'the backup to restore is missing'})
                self.assertTrue(self.gain(h, -4)['ok'])

    def test_fuzz_pending_record(self):
        rng = random.Random(1212)
        h = self.harness(camilladsp={'backup_retention': 5})
        baseline = self.gain(h)['backup_id']
        changed = copy.deepcopy(h.camilla.config)
        self.cancel_timers()
        baseline_file = h.ctx.backups.directory / f'{baseline}.json'
        baseline_bytes = baseline_file.read_bytes()
        good = self.path.read_bytes()

        def value(depth=0):
            kind = rng.randrange(9 if depth < 3 else 7)
            if kind == 7:
                return [value(depth + 1) for _ in range(rng.randrange(4))]
            if kind == 8:
                return {rng.choice(('backup_id', 'deadline', 'changes', 'x')): value(depth + 1) for _ in range(3)}
            return (None, rng.random() < 0.5, rng.randint(-10 ** 30, 10 ** 30), rng.uniform(-1e12, 1e12),
                    rng.choice((float('inf'), float('-inf'), float('nan'))), rng.choice(('', 'x', '../../x', '\ud800')),
                    h.clock.now + rng.uniform(-1000, 1000))[kind]

        restored = 0
        for case in range(300):
            h.camilla.config = copy.deepcopy(changed)
            valid = False
            if case % 4 == 0:
                data = rng.randbytes(rng.randrange(200))
            elif case % 4 == 1:
                data = good[:rng.randrange(len(good) - 1)]
            elif case % 4 == 2:
                data = json.dumps(value()).encode()
            else:
                valid = True
                data = json.dumps({'backup_id': baseline, **{key: value() for key in (
                    'deadline', 'changes', 'tool', 'expired_backup_id') if rng.random() < 0.8}}).encode()
            self.path.write_bytes(data)
            with self.subTest(case=case, data=data[:200]):
                reverted = False
                for _ in range(3):
                    try:
                        dsp.trial_view(h.ctx)
                        tools.call(h.ctx, 'dsp_list_backups', {})
                        reverted = dsp.revert_expired(h.ctx)['reverted'] or reverted
                    except OpsError:
                        pass
                    h.clock.advance(self.WINDOW + 1)
                self.assertEqual(reverted, valid)
                self.assertEqual(h.camilla.config, self.original if valid else changed)
                self.assertFalse(self.path.exists())
            # Between trials nothing protects this baseline, so the test puts it back.
            baseline_file.write_bytes(baseline_bytes)
            restored += reverted
        self.assertEqual(restored, 75)

    def test_without_approval_there_is_no_trial(self):
        h = fakes.Harness(self, WRITE)
        self.contexts.append(h.ctx)
        result = self.gain(h)
        self.assertIsNone(result['trial'])
        self.assertFalse((h.state_dir / dsp.PENDING_FILE).exists())
        self.assertFalse(self.armed(h.ctx))


class FakeSocket:
    def __init__(self, replies, sent):
        self.replies, self.sent, self.closed = replies, sent, False

    def send_text(self, text):
        self.sent.append(json.loads(text))

    def recv_text(self):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def close(self):
        self.closed = True


class CamillaClientWire(unittest.TestCase):
    def client(self, *replies):
        self.sent = []
        self.sockets = []
        queue = list(replies)

        def connect():
            sock = FakeSocket([queue.pop(0)], self.sent)
            self.sockets.append(sock)
            return sock
        h = fakes.Harness(self)
        return clients.CamillaClient(h.config, connect=connect)

    def test_commands_and_values(self):
        config = fakes.base_config()
        cam = self.client(json.dumps({'GetConfigJson': {'result': 'Ok', 'value': json.dumps(config)}}),
                          json.dumps({'SetVolume': {'result': 'Ok'}}),
                          json.dumps({'GetVolume': {'result': 'Ok', 'value': -12.5}}))
        self.assertEqual(cam.get_config(), config)
        cam.set_volume(-15)
        self.assertEqual(cam.get_volume(), -12.5)
        self.assertEqual(self.sent, ['GetConfigJson', {'SetVolume': -15.0}, 'GetVolume'])
        self.assertTrue(all(s.closed for s in self.sockets))

    def test_errors(self):
        cases = [
            (json.dumps({'SetConfigJson': {'result': {'Error': 'bad filter'}}}), 'camilladsp_rejected'),
            (json.dumps({'SetConfigJson': {'result': 'Error'}}), 'camilladsp_rejected'),
            (json.dumps({'Invalid': {'error': 'unknown command'}}), 'camilladsp_error'),
            (json.dumps({'SetConfigJson': {'error': 'unknown command'}}), 'camilladsp_unsupported'),
            ('not json', 'camilladsp_error'),
            (OSError('reset'), 'camilladsp_unreachable'),
        ]
        for reply, code in cases:
            cam = self.client(reply)
            with self.subTest(code=code), self.assertRaises(OpsError) as caught:
                cam.set_config({'a': 1})
            self.assertEqual(caught.exception.code, code)
            self.assertTrue(self.sockets[0].closed)

    def test_connect_failure(self):
        def refuse():
            raise ConnectionRefusedError()
        cam = clients.CamillaClient(fakes.Harness(self).config, connect=refuse)
        with self.assertRaises(OpsError) as caught:
            cam.get_state()
        self.assertEqual(caught.exception.code, 'camilladsp_unreachable')

    def test_rejection_reason_is_bounded(self):
        cam = self.client(json.dumps({'ValidateConfigJson': {'result': {'Error': 'x' * 5000}}}))
        with self.assertRaises(OpsError) as caught:
            cam.validate_config(copy.deepcopy(fakes.base_config()))
        self.assertLessEqual(len(caught.exception.details['reason']), 500)


if __name__ == '__main__':
    unittest.main()
