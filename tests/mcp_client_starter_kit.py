"""Synthetic tests of examples/mcp-client-starter-kit: offline, no server, no network."""
import ast
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / 'examples/mcp-client-starter-kit/verify_mcp_contracts.py'
GUIDE = ROOT / 'docs/MCP_CLIENT_INTEGRATION_GUIDE.md'
README = KIT.with_name('README.md')
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('verify_mcp_contracts', KIT)
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)  # also puts the repository root on sys.path
from garage_audio import enclosure_advisor, limiter_advisor  # noqa: E402

SERVERS = kit.discover()
SPEAKER = {'drivers': ['woofer', 'tweeter'], 'enclosure': 'sealed', 'tweeter_highpass_hz': 2500}
PORTED = {'drivers': ['subwoofer'], 'enclosure': 'ported', 'ported_tuning_hz': 40, 'subsonic_hpf_hz': 30}


def problems(tool, arguments=None, server='garage-audio', speaker=SPEAKER):
    workflow = {'steps': [{'server': server, 'tool': tool, 'arguments': arguments or {}}]}
    if speaker is not None:
        workflow['speaker'] = speaker
    return kit.check_workflow(workflow, SERVERS)


def peak(**changes):
    entry = {'type': 'Peaking', 'freq': 100, 'q': 2.0, 'gain': -3.0}
    entry.update(changes)
    return {'channel': 'left', 'filters': [entry]}


def cli(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            code = kit.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue()


class Base(unittest.TestCase):
    def accepted(self, found):
        self.assertEqual(found, [])

    def rejected(self, found, text):
        self.assertTrue(any(text in p for p in found), f'no problem mentions {text!r}: {found}')


class Discovery(Base):
    def test_garage_tools_match_registry_and_legacy_names(self):
        self.assertEqual(set(SERVERS[kit.GARAGE]), set(kit.REGISTRY.names()) | set(kit.LEGACY_TOOLS))

    def test_ops_tools_match_tool_names(self):
        from garage_audio.ops_mcp.tools import TOOL_NAMES
        self.assertEqual(set(SERVERS[kit.OPS]), set(TOOL_NAMES))

    def test_remote_status_tools(self):
        self.assertEqual(kit.remote_tools(), {'garage_status', 'garage_capabilities', 'garage_diagnostics'})

    def test_read_only_surface_has_only_read_access(self):
        self.assertEqual({access for access, _ in SERVERS[kit.READ_ONLY].values()}, {'read'})

    def test_read_only_surface_has_no_eq_write(self):
        self.assertNotIn('dsp_eq_set', SERVERS[kit.READ_ONLY])

    def test_read_only_surface_has_diagnostics(self):
        self.assertIn('garage_diagnostics', SERVERS[kit.READ_ONLY])

    def test_diagnostics_is_remote_only(self):
        self.assertNotIn('garage_diagnostics', SERVERS[kit.GARAGE])

    def test_every_reviewed_tool_exists_with_a_schema(self):
        for server, tools in kit.REVIEWED.items():
            for tool in tools:
                with self.subTest(server=server, tool=tool):
                    self.assertIsNotNone(SERVERS[server][tool][1])

    def test_every_ops_range_names_a_real_parameter(self):
        for tool, ranges in kit.OPS_RANGES.items():
            self.assertLessEqual(set(ranges), set(SERVERS[kit.OPS][tool][1]['properties']))

    def test_every_preset_tool_that_should_exist_does(self):
        for name in ('preflight', 'cut-only-eq', 'unsafe-boost'):
            for step in kit.PRESETS[name]['steps']:
                self.assertIn(step['tool'], SERVERS[step['server']])


class Presets(Base):
    def test_preflight_passes(self):
        self.accepted(kit.check_workflow(kit.PRESETS['preflight']))

    def test_preflight_is_read_only(self):
        for step in kit.PRESETS['preflight']['steps']:
            self.assertEqual(SERVERS[step['server']][step['tool']][0], 'read')

    def test_cut_only_eq_passes(self):
        self.accepted(kit.check_workflow(kit.PRESETS['cut-only-eq']))

    def test_cut_only_eq_snapshots_before_writing_and_rolls_back(self):
        tools = [s['tool'] for s in kit.PRESETS['cut-only-eq']['steps']]
        self.assertLess(tools.index('dsp_snapshot_save'), tools.index('dsp_eq_set'))
        self.assertEqual(tools[-1], 'dsp_revert')

    def test_unsafe_boost_rejected(self):
        self.rejected(kit.check_workflow(kit.PRESETS['unsafe-boost']), 'positive gain')

    def test_unknown_tool_rejected(self):
        self.rejected(kit.check_workflow(kit.PRESETS['unknown-tool']), 'unknown tool')


class Eq(Base):
    def test_cut_accepted(self):
        self.accepted(problems('dsp_eq_set', peak()))

    def test_zero_gain_accepted(self):
        self.accepted(problems('dsp_eq_set', peak(gain=0)))

    def test_floor_gain_accepted(self):
        self.accepted(problems('dsp_eq_set', peak(gain=-12)))

    def test_below_floor_rejected(self):
        self.rejected(problems('dsp_eq_set', peak(gain=-12.1)), 'must be >= -12')

    def test_smallest_boost_rejected(self):
        self.rejected(problems('dsp_eq_set', peak(gain=0.001)), 'positive gain')

    def test_string_gain_rejected(self):
        self.rejected(problems('dsp_eq_set', peak(gain='-3')), 'finite number')

    def test_boolean_gain_rejected(self):
        self.rejected(problems('dsp_eq_set', peak(gain=False)), 'finite number')

    def test_nan_gain_rejected(self):
        self.rejected(problems('dsp_eq_set', peak(gain=float('nan'))), 'finite')

    def test_infinite_gain_rejected(self):
        self.rejected(problems('dsp_eq_set', peak(gain=float('-inf'))), 'finite')

    def test_unknown_filter_key_rejected(self):
        self.rejected(problems('dsp_eq_set', peak(makeup_gain=6)), 'makeup_gain')

    def test_unknown_top_level_key_rejected(self):
        self.rejected(problems('dsp_eq_set', {**peak(), 'mixer': {'gain': -1}}), 'unknown field')

    def test_filters_apply_boost_rejected(self):
        self.rejected(problems('dsp_filters_apply', {'left': [{'freq': 100, 'q': 1, 'gain': 2}]}), 'positive gain')

    def test_filters_apply_cut_accepted(self):
        self.accepted(problems('dsp_filters_apply', {'left': [{'freq': 100, 'q': 1, 'gain': -2}]}))

    def test_ops_peq_boost_rejected(self):
        self.rejected(problems('dsp_update_peq', {'channel': 'left', 'freq': 100, 'q': 1, 'gain': 3},
                               server=kit.OPS), 'positive gain')

    def test_ops_peq_cut_accepted(self):
        self.accepted(problems('dsp_update_peq', {'channel': 'left', 'freq': 100, 'q': 1, 'gain': -3},
                               server=kit.OPS))

    def test_ops_peq_deep_cut_rejected(self):
        self.rejected(problems('dsp_update_peq', {'channel': 'left', 'gain': -13}, server=kit.OPS), 'outside')

    def test_ops_peq_q_out_of_range_rejected(self):
        self.rejected(problems('dsp_update_peq', {'channel': 'left', 'q': 50}, server=kit.OPS), 'outside')

    def test_ops_peq_filter_list_boost_rejected(self):
        self.rejected(problems('dsp_update_peq', {'channel': 'left', 'filters': [
            {'type': 'Peaking', 'freq': 100, 'q': 1, 'gain': 4}]}, server=kit.OPS), 'positive gain')


class Levels(Base):
    def test_channel_gain_cut_accepted(self):
        self.accepted(problems('dsp_set_channel_gain', {'channel': 'left', 'gain_db': -24}, server=kit.OPS))

    def test_channel_gain_boost_rejected(self):
        self.rejected(problems('dsp_set_channel_gain', {'channel': 'left', 'gain_db': 1}, server=kit.OPS),
                      'positive gain')

    def test_channel_gain_below_range_rejected(self):
        self.rejected(problems('dsp_set_channel_gain', {'channel': 'left', 'gain_db': -25}, server=kit.OPS),
                      'outside')

    def test_main_volume_above_zero_rejected(self):
        self.rejected(problems('dsp_set_main_volume', {'volume_db': 1}, server=kit.OPS), 'must be <= 0')

    def test_trim_boost_rejected(self):
        self.rejected(problems('audio_speaker_align_set', {'speakers': {'left': {'trim_db': 1}}}), 'positive gain')

    def test_propose_boost_rejected(self):
        self.rejected(problems('room_propose_peq', {'measurement_id': 'x', 'max_boost_db': 3}, server=kit.OPS),
                      'positive gain')

    def test_measurement_at_cap_accepted(self):
        self.accepted(problems('measurement_start', {'channel': 'left', 'level_dbfs': -12}))

    def test_measurement_above_cap_rejected(self):
        self.rejected(problems('measurement_start', {'channel': 'left', 'level_dbfs': -11.9}), 'signal peak')

    def test_ops_sweep_above_cap_rejected(self):
        self.rejected(problems('measure_sweep', {'channel': 'left', 'level_dbfs': -6}, server=kit.OPS),
                      'signal peak')


class Delay(Base):
    def delay(self, value):
        return problems('audio_speaker_align_set', {'speakers': {'left': {'delay_ms': value}}})

    def test_zero_accepted(self):
        self.accepted(self.delay(0))

    def test_twenty_accepted(self):
        self.accepted(self.delay(20))

    def test_negative_rejected(self):
        self.rejected(self.delay(-0.01), 'outside')

    def test_above_twenty_rejected(self):
        self.rejected(self.delay(20.01), 'outside')

    def test_boolean_rejected(self):
        self.rejected(self.delay(True), 'finite number')

    def test_ops_delay_fifty_rejected_although_server_setting_could_allow_it(self):
        self.rejected(problems('dsp_set_channel_delay', {'channel': 'left', 'delay_ms': 50}, server=kit.OPS),
                      'outside')

    def test_ops_delay_accepted(self):
        self.accepted(problems('dsp_set_channel_delay', {'channel': 'left', 'delay_ms': 3}, server=kit.OPS))


class Limiter(Base):
    def limiter(self, value):
        return problems('health_check', speaker={**SPEAKER, 'limiter_dbfs': value})

    def test_low_bound_accepted(self):
        self.accepted(self.limiter(-12.0))

    def test_high_bound_accepted(self):
        self.accepted(self.limiter(-0.1))

    def test_below_rejected(self):
        self.rejected(self.limiter(-12.01), 'outside')

    def test_zero_rejected(self):
        self.rejected(self.limiter(0.0), 'outside')

    def test_positive_rejected(self):
        self.rejected(self.limiter(3), 'outside')

    def test_string_rejected(self):
        self.rejected(self.limiter('-3'), 'finite number')

    def test_argument_ceiling_out_of_range_rejected(self):
        self.rejected(problems('gain_staging_analyze', {'limiter_ceiling_db': -20}, server=kit.OPS), 'outside')


class PlayCap(Base):
    def test_sleep_timer_240_accepted(self):
        self.accepted(problems('sleep_timer_set', {'duration_minutes': 240}))

    def test_sleep_timer_241_rejected(self):
        self.rejected(problems('sleep_timer_set', {'duration_minutes': 241}), 'play cap')

    def test_sleep_timer_boolean_rejected(self):
        self.rejected(problems('sleep_timer_set', {'duration_minutes': True}), 'finite number')

    def test_sleep_timer_float_rejected(self):
        self.rejected(problems('sleep_timer_set', {'duration_minutes': 30.5}), 'integer')

    def test_playback_minutes_241_rejected(self):
        self.rejected(problems('playback_sleep_timer_set', {'minutes': 241}), 'play cap')

    def test_playback_minutes_zero_accepted(self):
        self.accepted(problems('playback_sleep_timer_set', {'minutes': 0}))

    def test_routing_rule_cap_rejected(self):
        self.rejected(problems('routing_rule_save', {'max_play_minutes': 500}, server=kit.OPS), 'play cap')

    def test_scene_duration_rejected(self):
        self.rejected(problems('scene_save', {'duration_minutes': 600}), 'play cap')


class TweeterHpf(Base):
    def test_missing_rejected(self):
        self.rejected(problems('dsp_status', speaker={'drivers': ['tweeter']}), 'tweeter needs')

    def test_799_rejected(self):
        self.rejected(problems('dsp_status', speaker={'drivers': ['tweeter'], 'tweeter_highpass_hz': 799.9}),
                      'tweeter')

    def test_800_accepted(self):
        self.accepted(problems('dsp_status', speaker={'drivers': ['tweeter'], 'tweeter_highpass_hz': 800}))

    def test_biamp_below_floor_rejected(self):
        self.rejected(problems('audio_biamp_crossover_set', {'tweeter_highpass_hz': 500}), '800')

    def test_biamp_accepted(self):
        self.accepted(problems('audio_biamp_crossover_set', {'tweeter_highpass_hz': 2000}))

    def test_ops_crossover_below_floor_rejected(self):
        self.rejected(problems('dsp_set_crossover', {'tweeter_highpass_hz': 700}, server=kit.OPS), '800')

    def test_ops_crossover_above_prose_range_rejected(self):
        self.rejected(problems('dsp_set_crossover', {'tweeter_highpass_hz': 9000}, server=kit.OPS), 'outside')

    def test_ops_crossover_sub_range_rejected(self):
        self.rejected(problems('dsp_set_crossover', {'frequency_hz': 20}, server=kit.OPS), 'outside')

    def test_limiter_design_tweeter_without_hpf_rejected(self):
        self.rejected(problems('limiter_design', {'driver_type': 'tweeter'}, server=kit.OPS), 'tweeter needs')

    def test_limiter_design_tweeter_preset_without_hpf_rejected(self):
        self.rejected(problems('limiter_design', {'driver_preset': 'compression_tweeter_1in'}, server=kit.OPS),
                      'tweeter needs')


class SubsonicHpf(Base):
    def ported(self, **changes):
        return problems('dsp_status', speaker={**PORTED, **changes})

    def test_at_ratio_floor_accepted(self):
        self.accepted(self.ported(subsonic_hpf_hz=30.0))

    def test_below_ratio_floor_rejected(self):
        self.rejected(self.ported(subsonic_hpf_hz=29.9), '>= 30 Hz')

    def test_absolute_floor_accepted(self):
        self.accepted(self.ported(ported_tuning_hz=20, subsonic_hpf_hz=18))

    def test_absolute_floor_rejected(self):
        self.rejected(self.ported(ported_tuning_hz=20, subsonic_hpf_hz=17.9), '>= 18 Hz')

    def test_missing_hpf_rejected(self):
        speaker = {k: v for k, v in PORTED.items() if k != 'subsonic_hpf_hz'}
        self.rejected(problems('dsp_status', speaker=speaker), 'subsonic_hpf_hz')

    def test_missing_tuning_rejected(self):
        speaker = {k: v for k, v in PORTED.items() if k != 'ported_tuning_hz'}
        self.rejected(problems('dsp_status', speaker=speaker), 'ported_tuning_hz')

    def test_boolean_tuning_rejected(self):
        self.rejected(self.ported(ported_tuning_hz=True), 'ported_tuning_hz')

    def test_limiter_design_without_subsonic_rejected(self):
        self.rejected(problems('limiter_design', {'driver_type': 'subwoofer', 'enclosure': 'ported',
                                                  'ported_tuning_hz': 40}, server=kit.OPS), 'subsonic_hpf_hz')

    def test_limiter_design_with_subsonic_accepted(self):
        self.accepted(problems('limiter_design', {'driver_type': 'subwoofer', 'enclosure': 'ported',
                                                  'ported_tuning_hz': 40, 'subsonic_hpf_hz': 30}, server=kit.OPS))

    def test_ported_preset_without_tuning_rejected(self):
        self.rejected(problems('limiter_design', {'driver_preset': 'ported_sub_15'}, server=kit.OPS),
                      'ported_tuning_hz')


class SpeakerBlock(Base):
    def test_write_without_speaker_rejected(self):
        self.rejected(problems('dsp_eq_set', peak(), speaker=None), 'speaker')

    def test_audible_measurement_without_speaker_rejected(self):
        self.rejected(problems('measurement_start', {'channel': 'left'}, speaker=None), 'speaker')

    def test_read_without_speaker_accepted(self):
        self.accepted(problems('dsp_status', speaker=None))

    def test_unknown_speaker_key_rejected(self):
        self.rejected(problems('dsp_status', speaker={**SPEAKER, 'makeup_gain': 3}), 'makeup_gain')

    def test_empty_drivers_rejected(self):
        self.rejected(problems('dsp_status', speaker={'drivers': []}), 'non-empty')

    def test_unknown_driver_rejected(self):
        self.rejected(problems('dsp_status', speaker={'drivers': ['horn9000']}), 'non-empty')

    def test_woofer_needs_enclosure(self):
        self.rejected(problems('dsp_status', speaker={'drivers': ['woofer']}), 'enclosure')

    def test_misspelled_enclosure_rejected_for_any_driver(self):
        self.rejected(problems('dsp_status', speaker={'drivers': ['midrange'], 'enclosure': 'Ported'}),
                      'enclosure')

    def test_non_object_rejected(self):
        self.rejected(problems('dsp_status', speaker=[]), 'must be an object')


class FailClosed(Base):
    def test_unknown_server(self):
        self.rejected(problems('dsp_status', server='other-mcp'), 'unknown server')

    def test_unhashable_server(self):
        self.rejected(problems('dsp_status', server=['garage-audio']), 'unknown server')

    def test_unhashable_tool(self):
        self.rejected(problems({'a': 1}), 'unknown tool')

    def test_tool_on_wrong_server(self):
        self.rejected(problems('dsp_update_peq'), 'unknown tool')

    def test_write_tool_on_read_only_server(self):
        self.rejected(problems('dsp_eq_set', peak(), server=kit.READ_ONLY), 'unknown tool')

    def test_unreviewed_write_tools_rejected(self):
        for tool, server in (('dsp_restore_backup', kit.OPS), ('audio_volume_set', kit.GARAGE),
                             ('agent_ask', kit.GARAGE)):
            with self.subTest(tool=tool):
                self.rejected(problems(tool, {}, server=server), 'no offline safety rule')

    def test_legacy_tool_without_schema_rejected(self):
        self.rejected(problems('garage_operation', {}), 'not verified')

    def test_legacy_status_tool_accepted(self):
        self.accepted(problems('garage_status'))

    def test_status_tool_with_argument_rejected(self):
        self.rejected(problems('garage_status', {'x': 1}), 'unknown field')

    def test_free_form_config_rejected_even_for_read_tool(self):
        self.rejected(problems('dsp_lint_check', {'config': {'processors': {'c': {'parameters': {
            'makeup_gain': 0}}}}}, server=kit.OPS), 'free-form')

    def test_processor_makeup_gain_positive_in_config_rejected(self):
        self.rejected(problems('dsp_lint_check', {'config': {'mixers': {'m': {'gain': 6}}}}, server=kit.OPS),
                      'free-form')

    def test_nested_makeup_gain_on_write_named(self):
        self.rejected(problems('dsp_revert', {'processors': {'makeup_gain': 9}}), 'positive gain')

    def test_arguments_not_object(self):
        self.rejected(kit.check_workflow({'steps': [{'server': kit.GARAGE, 'tool': 'dsp_status',
                                                     'arguments': []}]}), 'must be an object')

    def test_missing_required_argument(self):
        self.rejected(problems('dsp_eq_set', {'channel': 'left'}), 'is required')

    def test_unknown_step_key(self):
        self.rejected(kit.check_workflow({'steps': [{'server': kit.GARAGE, 'tool': 'dsp_status',
                                                     'gain': 1}]}), 'unknown field')

    def test_unknown_workflow_key(self):
        self.rejected(kit.check_workflow({'steps': kit.PRESETS['preflight']['steps'], 'volume_db': 3}),
                      'unknown field')

    def test_bad_workflow_shapes(self):
        for value in (None, [], 'x', 1, {}, {'steps': []}, {'steps': 'x'}, {'steps': [1]},
                      {'steps': [{}] * (kit.MAX_STEPS + 1)}):
            with self.subTest(value=str(value)[:40]):
                self.assertTrue(kit.check_workflow(value, SERVERS))

    def test_deep_nesting_rejected(self):
        value = 1
        for _ in range(5000):
            value = [value]
        self.rejected(kit.check_workflow({'steps': value}), 'nested')

    def test_very_large_integer_rejected(self):
        self.assertTrue(problems('dsp_eq_set', peak(freq=10 ** 400)))

    def test_non_json_type_rejected(self):
        self.rejected(kit.check_workflow({'steps': {1, 2}}), 'unsupported value type')


class ClientConfigs(Base):
    def sample(self, name='cursor'):
        return copy.deepcopy(kit.SAMPLE_CLIENT_CONFIGS[name])

    def entry(self, config, server='garage-audio'):
        return config['mcpServers'][server]

    def test_every_sample_passes(self):
        for name, config in kit.SAMPLE_CLIENT_CONFIGS.items():
            with self.subTest(name=name):
                self.accepted(kit.check_client_config(config))

    def test_samples_cover_the_named_clients(self):
        self.assertLessEqual({'claude-desktop', 'cursor', 'opencode', 'generic-stdio', 'generic-http'},
                             set(kit.SAMPLE_CLIENT_CONFIGS))

    def test_missing_auth_header(self):
        config = self.sample()
        del self.entry(config)['headers']
        self.rejected(kit.check_client_config(config), 'Authorization')

    def test_real_looking_token(self):
        config = self.sample()
        self.entry(config)['headers']['Authorization'] = 'Bearer ' + 'a1B2' * 12
        self.rejected(kit.check_client_config(config), 'secret')

    def test_extra_header(self):
        config = self.sample()
        self.entry(config)['headers']['Cookie'] = 'x'
        self.rejected(kit.check_client_config(config), 'exactly')

    def test_real_ip(self):
        config = self.sample()
        self.entry(config)['url'] = 'https://10.1.2.3:8770/mcp'
        self.rejected(kit.check_client_config(config), 'placeholder')

    def test_real_hostname(self):
        config = self.sample()
        self.entry(config)['url'] = 'https://audio.lan:8770/mcp'
        self.rejected(kit.check_client_config(config), 'placeholder')

    def test_lookalike_hostname(self):
        config = self.sample()
        self.entry(config)['url'] = 'https://evilexample.com/mcp'
        self.rejected(kit.check_client_config(config), 'placeholder')

    def test_plain_http_off_loopback(self):
        config = self.sample()
        self.entry(config)['url'] = 'http://192.0.2.10:8770/mcp'
        self.rejected(kit.check_client_config(config), 'loopback')

    def test_url_credentials(self):
        config = self.sample()
        self.entry(config)['url'] = 'https://u:p@garage-audio.example.local/mcp'
        self.rejected(kit.check_client_config(config), 'credentials')

    def test_url_query(self):
        config = self.sample()
        self.entry(config)['url'] = 'https://garage-audio.example.local/mcp?token=abc'
        self.rejected(kit.check_client_config(config), 'query')

    def test_wrong_path(self):
        config = self.sample()
        self.entry(config)['url'] = 'https://garage-audio.example.local/sse'
        self.rejected(kit.check_client_config(config), '/mcp')

    def test_bad_port(self):
        config = self.sample()
        self.entry(config)['url'] = 'https://garage-audio.example.local:abc/mcp'
        self.rejected(kit.check_client_config(config), 'parsed')

    def test_both_transports(self):
        config = self.sample()
        self.entry(config)['command'] = 'sh'
        self.rejected(kit.check_client_config(config), 'exactly one')

    def test_no_transport(self):
        self.rejected(kit.check_client_config({'mcpServers': {'garage-audio': {}}}), 'exactly one')

    def test_type_mismatch(self):
        config = self.sample()
        self.entry(config)['type'] = 'stdio'
        self.rejected(kit.check_client_config(config), 'type does not match')

    def test_unknown_server_name(self):
        self.rejected(kit.check_client_config({'mcpServers': {'mystery': {'command': 'x'}}}), 'unknown server')

    def test_unknown_entry_key(self):
        config = self.sample()
        self.entry(config)['autoApprove'] = ['*']
        self.rejected(kit.check_client_config(config), 'autoApprove')

    def test_real_ssh_host(self):
        config = self.sample('claude-desktop')
        self.entry(config)['env']['GARAGE_HOST'] = 'someone@somewhere'
        self.rejected(kit.check_client_config(config), 'GARAGE_HOST')

    def test_token_in_env(self):
        config = self.sample('claude-desktop')
        self.entry(config)['env']['GARAGE_MCP_TOKEN'] = 'abcdef'
        self.rejected(kit.check_client_config(config), 'secret')

    def test_token_argument(self):
        config = self.sample('generic-stdio')
        self.entry(config, kit.OPS)['args'] += ['--token', 'abc']
        self.rejected(kit.check_client_config(config), 'argument')

    def test_ops_stdio_without_config(self):
        config = self.sample('generic-stdio')
        self.entry(config, kit.OPS)['args'] = ['-m', 'garage_audio.ops_mcp']
        self.rejected(kit.check_client_config(config), '--config')

    def test_read_only_stdio_garage_refused(self):
        entry = self.sample('claude-desktop')['mcpServers']['garage-audio']
        self.rejected(kit.check_client_config({'mcpServers': {kit.READ_ONLY: entry}}), 'no read-only stdio')

    def test_read_only_needs_distinct_placeholder(self):
        config = self.sample('generic-http')
        self.entry(config, kit.READ_ONLY)['headers']['Authorization'] = 'Bearer YOUR_API_TOKEN'
        found = kit.check_client_config(config)
        self.rejected(found, 'shares a credential')
        self.rejected(found, 'READ_ONLY')

    def test_read_only_needs_distinct_endpoint(self):
        config = self.sample('generic-http')
        self.entry(config, kit.READ_ONLY)['url'] = self.entry(config, kit.OPS)['url']
        self.rejected(kit.check_client_config(config), 'same endpoint')

    def test_bridge_without_header_argument(self):
        config = self.sample('claude-desktop-http')
        self.entry(config)['args'] = self.entry(config)['args'][:3]
        self.rejected(kit.check_client_config(config), '--header')

    def test_opencode_local_command_list(self):
        config = {'mcp': {'servers': {kit.OPS: {'type': 'local', 'command': [
            'python3', '-m', 'garage_audio.ops_mcp', '--config', '/absolute/path/to/ops.json']}}}}
        self.accepted(kit.check_client_config(config))

    def test_garage_stdio_must_run_the_wrapper(self):
        config = self.sample('claude-desktop')
        self.entry(config)['command'] = 'curl'
        self.rejected(kit.check_client_config(config), 'dashboard-mcp')

    def test_ops_stdio_extra_argument(self):
        config = self.sample('generic-stdio')
        self.entry(config, kit.OPS)['args'] += ['s3cr3t']
        self.rejected(kit.check_client_config(config), '--config')

    def test_ops_stdio_over_ssh_with_placeholder_host(self):
        config = {'mcpServers': {kit.OPS: {'command': 'ssh', 'args': [
            '-T', '-o', 'BatchMode=yes', 'user@garage-audio.example.local',
            'exec python3 -m garage_audio.ops_mcp --config /absolute/path/to/ops.json']}}}
        self.accepted(kit.check_client_config(config))
        config['mcpServers'][kit.OPS]['args'][3] = 'someone@somewhere'
        self.rejected(kit.check_client_config(config), '--config')

    def test_bridge_extra_header(self):
        config = self.sample('claude-desktop-http')
        self.entry(config)['args'] += ['--header', 'X-Api-Key:abc123']
        self.rejected(kit.check_client_config(config), 'exactly')

    def test_home_directory_path(self):
        config = self.sample('claude-desktop')
        self.entry(config)['args'] = ['/home/' + 'someone/garage-audio/scripts/dashboard-mcp']
        self.rejected(kit.check_client_config(config), 'home directory')

    def test_oauth_settings_refused(self):
        config = self.sample()
        self.entry(config)['oauth'] = {'clientSecret': 'abc123'}
        self.rejected(kit.check_client_config(config), 'oauth')

    def test_free_text_schema_refused(self):
        config = self.sample('opencode')
        config['$schema'] = 'abc123'
        self.rejected(kit.check_client_config(config), 'expected only')

    def test_secret_inside_angle_brackets(self):
        config = self.sample()
        self.entry(config)['headers']['Authorization'] = 'Bearer <' + 'a1B2 ' * 6 + '>'
        self.rejected(kit.check_client_config(config), 'secret')

    def test_documented_angle_placeholders_accepted(self):
        for placeholder in ('<TOKEN>', '<YOUR_BEARER_TOKEN>', '<your-token>'):
            config = self.sample()
            self.entry(config)['headers']['Authorization'] = f'Bearer {placeholder}'
            self.accepted(kit.check_client_config(config))

    def test_bad_shapes(self):
        for value in ([], {}, {'mcpServers': []}, {'mcpServers': {}}, {'mcpServers': {'garage-audio': 1}},
                      {'mcpServers': {}, 'extra': 1}):
            with self.subTest(value=value):
                self.assertTrue(kit.check_client_config(value))


class ReviewFindings(Base):
    def config(self, name, server='garage-audio'):
        config = copy.deepcopy(kit.SAMPLE_CLIENT_CONFIGS[name])
        return config, config['mcpServers'][server]

    def ssh(self, program='python3', path='/absolute/path/to/ops.json'):
        return {'mcpServers': {kit.OPS: {'command': 'ssh', 'args': [
            'user@garage-audio.example.local', f'{program} -m garage_audio.ops_mcp --config {path}']}}}

    def test_container_names(self):
        for value in ('garage-audio-dashboard', 'garage-audio-next-dashboard', '<container>'):
            config, entry = self.config('claude-desktop')
            entry['env']['GARAGE_MCP_CONTAINER'] = value
            self.accepted(kit.check_client_config(config))
        for value in ('studio-box-7', 'Zx9' * 10, '<my-private-box>', ''):
            with self.subTest(value=value):
                config, entry = self.config('claude-desktop')
                entry['env']['GARAGE_MCP_CONTAINER'] = value
                self.rejected(kit.check_client_config(config), 'GARAGE_MCP_CONTAINER')

    def test_script_path_must_be_the_placeholder(self):
        for value in ('/srv/studio.lan/scripts/dashboard-mcp',
                      '/absolute/path/to/Zx9secret/scripts/dashboard-mcp'):
            config, entry = self.config('claude-desktop')
            entry['args'] = [value]
            self.rejected(kit.check_client_config(config), 'dashboard-mcp')

    def test_ops_paths_must_be_placeholders(self):
        config, entry = self.config('generic-stdio', kit.OPS)
        entry['args'][3] = '/srv/studio.lan/ops.json'
        self.rejected(kit.check_client_config(config), '--config')
        config, entry = self.config('generic-stdio', kit.OPS)
        entry['command'] = '/srv/studio.lan/bin/python3'
        self.rejected(kit.check_client_config(config), '--config')
        entry['command'] = '/absolute/path/to/garage-audio/.venv/bin/python'
        self.accepted(kit.check_client_config(config))

    def test_ssh_remote_command_is_checked_word_by_word(self):
        self.accepted(kit.check_client_config(self.ssh()))
        self.rejected(kit.check_client_config(self.ssh(program='Zx9secretvalue')), '--config')
        self.rejected(kit.check_client_config(self.ssh(path='/srv/studio.lan/ops.json')), '--config')

    def test_http_entry_takes_no_args(self):
        config, entry = self.config('cursor')
        entry['args'] = ['Zx9secretvalue']
        self.rejected(kit.check_client_config(config), 'no args')

    def test_free_words_in_angle_placeholder(self):
        config, entry = self.config('cursor')
        entry['headers']['Authorization'] = 'Bearer <correct-horse-battery>'
        self.rejected(kit.check_client_config(config), 'secret')

    def test_equivalent_endpoints_are_one_endpoint(self):
        for first, second in (('https://garage-audio.example.local/mcp', 'https://garage-audio.example.local:443/mcp'),
                              ('https://garage-audio.example.local/mcp', 'https://GARAGE-AUDIO.example.LOCAL/mcp'),
                              ('http://127.0.0.1/mcp', 'http://localhost:80/mcp')):
            with self.subTest(second=second):
                config, entry = self.config('generic-http', kit.OPS)
                entry['url'] = first
                config['mcpServers'][kit.READ_ONLY]['url'] = second
                self.rejected(kit.check_client_config(config), 'same endpoint')

    def test_different_ports_are_different_endpoints(self):
        config, entry = self.config('generic-http', kit.OPS)
        entry['url'] = 'https://garage-audio.example.local:8443/mcp'
        self.accepted(kit.check_client_config(config))

    def volume(self, value):
        return problems('dsp_set_main_volume', {'volume_db': value}, server=kit.OPS)

    def test_main_volume_boundary(self):
        self.accepted(self.volume(-10))
        self.accepted(self.volume(-100))
        self.rejected(self.volume(-9.9), 'outside')
        self.rejected(self.volume(0), 'outside')

    def test_biamp_needs_a_declared_tweeter(self):
        woofer = {'drivers': ['woofer'], 'enclosure': 'sealed'}
        self.rejected(problems('audio_biamp_crossover_set', {'woofer_lowpass_hz': 2000}, speaker=woofer),
                      'declared tweeter')
        for arguments in ({'woofer_lowpass_hz': 2000}, {'crossover_type': 'LR4'}, {'tweeter_highpass_hz': 2000}):
            with self.subTest(arguments=arguments):
                self.rejected(problems('dsp_set_crossover', arguments, server=kit.OPS, speaker=woofer),
                              'declared tweeter')
                self.accepted(problems('dsp_set_crossover', arguments, server=kit.OPS))

    def test_sub_crossover_needs_no_tweeter(self):
        self.accepted(problems('dsp_set_crossover', {'frequency_hz': 80}, server=kit.OPS, speaker=PORTED))

    def test_port_tuning_needs_ported_enclosure(self):
        for extra in ({'enclosure': 'sealed'}, {'drivers': ['midrange']}):
            speaker = {'drivers': ['subwoofer'], 'ported_tuning_hz': 30, **extra}
            if 'enclosure' not in speaker:
                speaker['drivers'] = ['midrange']
            with self.subTest(speaker=speaker):
                self.rejected(problems('dsp_status', speaker=speaker), 'only valid with enclosure')

    def test_target_bass_shelf_boost_rejected(self):
        def propose(value):
            return problems('room_propose_peq', {'measurement_id': '20260101T000000.000000Z-00000000',
                                                 'max_boost_db': 0, 'target': {'bass_shelf_db': value}},
                            server=kit.OPS)
        self.rejected(propose(0.5), 'positive gain')
        self.accepted(propose(-3))

    def test_low_tweeter_high_pass_under_other_names(self):
        for tool, name in (('crossover_plan_generate', 'requested_tweeter_hz'),
                           ('passive_crossover_tweeter_cap', 'dsp_crossover_hz'),
                           ('passive_crossover_network', 'crossover_hz')):
            with self.subTest(tool=tool):
                self.rejected(problems(tool, {name: 500}, server=kit.OPS), '800')
        self.rejected(problems('target_peq_synthesize', {'tweeter_floor_hz': 500}, server=kit.OPS), '800')


class AlternativeInputs(Base):
    """Other keys, aliases, presets and defaults must not let an input skip a check."""

    LIMITER_TOOLS = ('limiter_design', 'limiter_simulate')

    def ops(self, tool, **arguments):
        return problems(tool, arguments, server=kit.OPS)

    # ----- env and environment -----

    def both_environments(self, name, key, value):
        clean = copy.deepcopy(kit.SAMPLE_CLIENT_CONFIGS[name])
        entry = clean['mcpServers'][kit.GARAGE]
        for real, other in (('env', 'environment'), ('environment', 'env')):
            config = copy.deepcopy(clean)
            target = config['mcpServers'][kit.GARAGE]
            target[other] = dict(entry['env'])
            target[real] = {**entry['env'], key: value}
            with self.subTest(real=real):
                self.rejected(kit.check_client_config(config), 'both env and environment')

    def test_host_hidden_by_the_other_environment(self):
        self.both_environments('claude-desktop', 'GARAGE_HOST', 'someone@studio.example.invalid')

    def test_container_hidden_by_the_other_environment(self):
        self.both_environments('claude-desktop', 'GARAGE_MCP_CONTAINER', 'private-name')

    def test_token_hidden_by_the_other_environment(self):
        self.both_environments('claude-desktop-http', 'AUTH_HEADER', 'Zx9notaplaceholder')

    def test_both_environments_exit_two(self):
        config = copy.deepcopy(kit.SAMPLE_CLIENT_CONFIGS['claude-desktop'])
        entry = config['mcpServers'][kit.GARAGE]
        entry['environment'] = dict(entry['env'])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'c.json'
            path.write_text(json.dumps(config), encoding='utf-8')
            self.assertEqual(cli('--client-config', str(path))[0], 2)

    def test_environment_alone_is_checked_like_env(self):
        config = copy.deepcopy(kit.SAMPLE_CLIENT_CONFIGS['claude-desktop'])
        entry = config['mcpServers'][kit.GARAGE]
        entry['environment'] = entry.pop('env')
        self.accepted(kit.check_client_config(config))
        entry['environment']['GARAGE_MCP_CONTAINER'] = 'private-name'
        self.rejected(kit.check_client_config(config), 'GARAGE_MCP_CONTAINER')

    def test_environment_must_be_a_string_map(self):
        for value in ([], None, {'GARAGE_HOST': 1}):
            config = copy.deepcopy(kit.SAMPLE_CLIENT_CONFIGS['claude-desktop'])
            config['mcpServers'][kit.GARAGE]['env'] = value
            with self.subTest(value=value):
                self.rejected(kit.check_client_config(config), 'map names to strings')

    # ----- driver presets of the advisors -----

    def ported_limiter_presets(self):
        found = {name: preset['ported_tuning_hz'] for name, preset in limiter_advisor.DRIVER_PRESETS.items()
                 if preset['enclosure'] == 'ported'}
        self.assertLessEqual({'garage_pa_10', 'ported_sub_15', 'bookshelf_6in', 'studio_monitor_8in'}, set(found))
        return found

    def test_every_ported_limiter_preset_needs_a_subsonic_filter(self):
        for tool in self.LIMITER_TOOLS:
            for name, tuning in self.ported_limiter_presets().items():
                floor = kit.subsonic_floor(tuning)
                with self.subTest(tool=tool, preset=name):
                    self.rejected(self.ops(tool, driver_preset=name), 'ported_tuning_hz')
                    self.rejected(self.ops(tool, driver_preset=name, ported_tuning_hz=tuning), 'subsonic_hpf_hz')
                    self.rejected(self.ops(tool, driver_preset=name, ported_tuning_hz=tuning,
                                           subsonic_hpf_hz=floor - 0.1), 'subsonic_hpf_hz')
                    self.accepted(self.ops(tool, driver_preset=name, ported_tuning_hz=tuning,
                                           subsonic_hpf_hz=floor))

    def test_every_tweeter_limiter_preset_needs_a_high_pass(self):
        names = [n for n, p in limiter_advisor.DRIVER_PRESETS.items() if p['driver_type'] == 'tweeter']
        self.assertTrue(names)
        for tool in self.LIMITER_TOOLS:
            for name in names:
                with self.subTest(tool=tool, preset=name):
                    self.rejected(self.ops(tool, driver_preset=name), 'tweeter needs')
                    self.accepted(self.ops(tool, driver_preset=name, tweeter_hpf_hz=1600))

    def test_other_limiter_presets_accepted(self):
        for tool in self.LIMITER_TOOLS:
            for name, preset in limiter_advisor.DRIVER_PRESETS.items():
                if preset['enclosure'] != 'ported' and preset['driver_type'] != 'tweeter':
                    with self.subTest(tool=tool, preset=name):
                        self.accepted(self.ops(tool, driver_preset=name))

    def test_explicit_limiter_arguments_win_over_the_preset(self):
        for tool in self.LIMITER_TOOLS:
            with self.subTest(tool=tool):
                self.accepted(self.ops(tool, driver_preset='garage_pa_10', enclosure='sealed'))
                self.rejected(self.ops(tool, driver_preset='sealed_sub_12', enclosure='ported'), 'ported_tuning_hz')
                self.rejected(self.ops(tool, driver_preset='sealed_sub_12', driver_type='tweeter'), 'tweeter needs')

    def test_limiter_tuning_without_a_ported_enclosure(self):
        for tool in self.LIMITER_TOOLS:
            for extra in ({}, {'enclosure': 'sealed'}, {'driver_preset': 'sealed_sub_12'}):
                with self.subTest(tool=tool, extra=extra):
                    self.rejected(self.ops(tool, ported_tuning_hz=40, **extra), 'only valid with a ported')

    def test_unreadable_presets_are_rejected_not_a_crash(self):
        for value in ([], {}, 1, None, 'nope'):
            with self.subTest(value=value):
                self.rejected(self.ops('limiter_design', driver_preset=value), 'limiter_design')
                self.rejected(self.ops('enclosure_design', preset=value), 'enclosure_design')

    # ----- enclosure_design -----

    def test_enclosure_design_low_subsonic_filter(self):
        self.rejected(self.ops('enclosure_design', alignment='ported', fb_hz=40, subsonic_hpf_hz=5), '>= 30 Hz')
        self.rejected(self.ops('enclosure_design', alignment='ported', fb_hz=40, subsonic_hpf_hz=29.9), '>= 30 Hz')
        self.accepted(self.ops('enclosure_design', alignment='ported', fb_hz=40, subsonic_hpf_hz=30))

    def test_enclosure_design_needs_both_values_when_ported(self):
        self.rejected(self.ops('enclosure_design', alignment='ported', subsonic_hpf_hz=30), 'fb_hz')
        self.rejected(self.ops('enclosure_design', alignment='ported', fb_hz=40), 'subsonic_hpf_hz')
        self.rejected(self.ops('enclosure_design', fb_hz=40, subsonic_hpf_hz=5), '>= 30 Hz')

    def test_every_enclosure_preset(self):
        for name, preset in enclosure_advisor.DRIVER_PRESETS.items():
            with self.subTest(preset=name):
                if preset['alignment'] == 'ported':
                    self.rejected(self.ops('enclosure_design', preset=name), 'fb_hz')
                    self.rejected(self.ops('enclosure_design', preset=name, fb_hz=40, subsonic_hpf_hz=5), '>= 30 Hz')
                    self.accepted(self.ops('enclosure_design', preset=name, fb_hz=40, subsonic_hpf_hz=30))
                    self.accepted(self.ops('enclosure_design', preset=name, alignment='sealed'))
                else:
                    self.accepted(self.ops('enclosure_design', preset=name))

    # ----- values that a tool takes from another argument or a default -----

    def test_biamp_phase_plan_uses_crossover_as_tweeter_high_pass(self):
        def align(**changes):
            return self.ops('phase_crossover_align', **{'pair': 'biamp', 'crossover_topology': 'LR4', **changes})
        self.rejected(align(crossover_hz=500), 'crossover_hz >= 800')
        self.rejected(align(), 'crossover_hz >= 800')
        self.rejected(align(crossover_hz=2000, tweeter_hpf_hz=500), '800')
        self.accepted(align(crossover_hz=800))
        self.accepted(align(crossover_hz=700, tweeter_hpf_hz=800))
        self.accepted(self.ops('phase_crossover_align', pair='sub_main', crossover_topology='LR4', crossover_hz=80))

    def test_biamp_phase_plan_without_a_filter_needs_the_tweeter_high_pass(self):
        # "none" filters nothing, and the tool refuses a bi-amp pair without a topology.
        for topology in ({'crossover_topology': 'none'}, {}):
            given = {'pair': 'biamp', 'crossover_hz': 2000, **topology}
            with self.subTest(topology=topology):
                self.rejected(self.ops('phase_crossover_align', **given), 'tweeter_hpf_hz >= 800')
                self.rejected(self.ops('phase_crossover_align', **given, tweeter_hpf_hz=500), '800')
                self.accepted(self.ops('phase_crossover_align', **given, tweeter_hpf_hz=800))
        for value in (None, [], 'nope'):
            with self.subTest(topology=value):
                self.rejected(self.ops('phase_crossover_align', pair='biamp', crossover_hz=2000,
                                       crossover_topology=value), 'tweeter_hpf_hz >= 800')

    def test_biamp_phase_plan_accepts_every_real_filter(self):
        for topology in ('LR2', 'LR4', 'BW2', 'BW4'):
            with self.subTest(topology=topology):
                self.accepted(self.ops('phase_crossover_align', pair='biamp', crossover_hz=2000,
                                       crossover_topology=topology))

    def test_phase_plan_trims_only_cut(self):
        for key in ('level_a_db', 'level_b_db'):
            with self.subTest(key=key):
                self.rejected(self.ops('phase_crossover_align', pair='stereo', **{key: 0.5}), 'cut only')
                self.accepted(self.ops('phase_crossover_align', pair='stereo', **{key: -0.5}))

    def test_peq_proposal_states_its_boost_limit(self):
        measurement = {'measurement_id': '20260101T000000.000000Z-00000000'}
        self.rejected(self.ops('room_propose_peq', **measurement), 'max_boost_db')
        self.rejected(self.ops('room_propose_peq', **measurement, max_boost_db=1), 'positive gain')
        self.accepted(self.ops('room_propose_peq', **measurement, max_boost_db=0))

    # ----- speaker roles -----

    def test_tweeter_roles_need_a_declared_tweeter(self):
        woofer = {'drivers': ['woofer'], 'enclosure': 'sealed'}
        for role in ('high_left', 'high_right'):
            for server, tool, arguments in (
                    (kit.OPS, 'dsp_set_channel_gain', {'channel': role, 'gain_db': -3}),
                    (kit.OPS, 'dsp_set_channel_delay', {'channel': role, 'delay_ms': 1}),
                    (kit.OPS, 'dsp_update_peq', {**peak(), 'channel': role}),
                    (kit.GARAGE, 'audio_speaker_align_set', {'speakers': {role: {'trim_db': -3}}})):
                with self.subTest(role=role, tool=tool):
                    self.rejected(problems(tool, arguments, server, woofer), 'is a tweeter')

    def test_subwoofer_roles_need_a_declared_subwoofer(self):
        for role in ('sub', 'sub_1', 'sub_2'):
            arguments = {'speakers': {role: {'trim_db': -3}}}
            with self.subTest(role=role):
                self.rejected(problems('audio_speaker_align_set', arguments), 'is a subwoofer')
                self.accepted(problems('audio_speaker_align_set', arguments, speaker=PORTED))
        self.rejected(problems('measure_sweep', {'channel': 'sub'}, kit.OPS), 'is a subwoofer')
        self.rejected(problems('dsp_filters_apply', {'sub': peak()['filters']}), 'is a subwoofer')

    def test_declared_roles_accepted(self):
        arguments = {'speakers': {'high_left': {'trim_db': -3}, 'low_left': {'trim_db': -1}}}
        self.accepted(problems('audio_speaker_align_set', arguments))

    # ----- one server or credential under two spellings -----

    def ops_pair(self, first, second):
        return kit.check_client_config({'mcpServers': {kit.OPS: first, 'garage-audio-ops-read-only': second}})

    def local(self, program='python3', path='/absolute/path/to/ops.json'):
        return {'command': program, 'args': ['-m', 'garage_audio.ops_mcp', '--config', path]}

    def remote(self, prefix='', host='user@garage-audio.example.local', path='/absolute/path/to/ops.json', options=()):
        return {'command': 'ssh', 'args': [*options, host,
                                           f'{prefix}python3 -m garage_audio.ops_mcp --config {path}']}

    def test_same_ops_configuration_in_other_words(self):
        for first, second in (
                (self.local('python3'), self.local('python')),
                (self.local('python3'), self.local('/absolute/path/to/garage-audio/.venv/bin/python')),
                (self.local(), {'command': ['python', '-m', 'garage_audio.ops_mcp', '--config',
                                            '/absolute/path/to/ops.json']}),
                (self.remote(), self.remote(prefix='exec ')),
                (self.remote(), self.remote(options=['-T'])),
                (self.remote(), self.remote(host='garage-audio.example.local')),
                (self.local(), self.remote(host='localhost'))):
            with self.subTest(second=second):
                self.rejected(self.ops_pair(first, second), 'same endpoint or configuration')

    def test_separate_ops_configurations_accepted(self):
        read_only = '/absolute/path/to/ops-read-only.json'
        self.accepted(self.ops_pair(self.local(), self.local(path=read_only)))
        self.accepted(self.ops_pair(self.remote(), self.remote(path=read_only)))

    def test_http_and_https_on_one_port_are_one_listener(self):
        first = {'url': 'http://127.0.0.1:8766/mcp', 'headers': {'Authorization': 'Bearer YOUR_API_TOKEN'}}
        second = {'url': 'https://localhost:8766/mcp',
                  'headers': {'Authorization': 'Bearer YOUR_READ_ONLY_API_TOKEN'}}
        self.rejected(self.ops_pair(first, second), 'same endpoint')

    def test_one_variable_in_two_spellings_is_one_credential(self):
        def entry(port, token):
            return {'url': f'http://127.0.0.1:{port}/mcp', 'headers': {'Authorization': f'Bearer {token}'}}
        self.rejected(self.ops_pair(entry(1, '${READ_ONLY_TOKEN}'), entry(2, '{env:READ_ONLY_TOKEN}')),
                      'shares a credential')
        self.accepted(self.ops_pair(entry(1, '${WRITE_TOKEN}'), entry(2, '{env:READ_ONLY_TOKEN}')))


class CommandLine(Base):
    def write(self, text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'w.json'
        path.write_text(text, encoding='utf-8')
        return str(path)

    def test_default_checks_samples(self):
        self.assertEqual(cli()[0], 0)

    def test_preset_exit_codes(self):
        for name, code in (('preflight', 0), ('cut-only-eq', 0), ('unsafe-boost', 2), ('unknown-tool', 2)):
            with self.subTest(name=name):
                self.assertEqual(cli('--preset', name)[0], code)

    def test_unknown_preset(self):
        self.assertEqual(cli('--preset', 'nope')[0], 2)

    def test_unknown_flag(self):
        self.assertEqual(cli('--apply')[0], 2)

    def test_exclusive_flags(self):
        self.assertEqual(cli('--preset', 'preflight', '--list-presets')[0], 2)

    def test_list_presets(self):
        code, out = cli('--list-presets')
        self.assertEqual(code, 0)
        for name in kit.PRESETS:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        self.assertEqual(set(json.loads(cli('--list-presets', '--json')[1])), set(kit.PRESETS))

    def test_json_output_for_rejection(self):
        code, out = cli('--preset', 'unsafe-boost', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['ok']), (2, False))
        self.assertTrue(report['problems'])

    def test_custom_workflow_passes(self):
        self.assertEqual(cli('--workflow', self.write(json.dumps(kit.PRESETS['cut-only-eq'])))[0], 0)

    def test_custom_unsafe_workflow(self):
        self.assertEqual(cli('--workflow', self.write(json.dumps(kit.PRESETS['unsafe-boost'])))[0], 2)

    def test_hostile_files_exit_two(self):
        cases = {'broken': '{"steps": [', 'nan': '{"steps": NaN}', 'inf': '{"steps": -Infinity}',
                 'overflow': '{"steps": 1e999}', 'duplicate': '{"steps": [], "steps": []}',
                 'deep': '[' * 100000, 'big': ' ' * (kit.MAX_BYTES + 1), 'empty': ''}
        for name, text in cases.items():
            with self.subTest(name=name):
                self.assertEqual(cli('--workflow', self.write(text))[0], 2)

    def test_duplicate_gain_key_cannot_hide_a_boost(self):
        text = json.dumps(kit.PRESETS['cut-only-eq']).replace('"gain": -3.0', '"gain": 6, "gain": -3.0')
        self.assertIn('duplicate key', cli('--workflow', self.write(text))[1])

    def test_invalid_utf8(self):
        path = self.write('')
        Path(path).write_bytes(b'\xff\xfe{')
        self.assertEqual(cli('--workflow', path)[0], 2)

    def test_missing_file(self):
        self.assertEqual(cli('--workflow', str(ROOT / 'no-such-file.json'))[0], 2)

    def test_empty_path_does_not_fall_back_to_samples(self):
        self.assertEqual(cli('--workflow', '')[0], 2)

    def test_directory_path(self):
        self.assertEqual(cli('--workflow', str(ROOT))[0], 2)

    def test_client_config_file(self):
        good = self.write(json.dumps(kit.SAMPLE_CLIENT_CONFIGS['cursor']))
        self.assertEqual(cli('--client-config', good)[0], 0)
        self.assertEqual(cli('--client-config', self.write('{}'))[0], 2)

    def test_real_process_exit_codes(self):
        for name, code in (('preflight', 0), ('unsafe-boost', 2)):
            done = subprocess.run([sys.executable, '-B', str(KIT), '--preset', name], cwd=ROOT,
                                  capture_output=True, timeout=60)
            self.assertEqual(done.returncode, code)


class Documents(Base):
    def test_registered_in_the_synthetic_runner(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                     and any(getattr(t, 'id', None) == 'TESTS' for t in n.targets))
        self.assertIn('mcp_client_starter_kit.py', tests)

    def blocks(self, path):
        return re.findall(r'^```json\n(.*?)^```', path.read_text(encoding='utf-8'), re.M | re.S)

    def test_guide_client_templates_pass_the_verifier(self):
        configs = [c for c in map(json.loads, self.blocks(GUIDE)) if {'mcpServers', 'mcp'} & set(c)]
        self.assertGreaterEqual(len(configs), 5)
        for config in configs:
            self.accepted(kit.check_client_config(config))

    def test_guide_workflows_pass_the_verifier(self):
        workflows = [c for c in map(json.loads, self.blocks(GUIDE)) if 'steps' in c]
        self.assertGreaterEqual(len(workflows), 2)
        for workflow in workflows:
            self.accepted(kit.check_workflow(workflow, SERVERS))

    def test_guide_states_the_live_tool_counts(self):
        text = GUIDE.read_text(encoding='utf-8')
        for title, count in (('Garage Audio MCP', len(SERVERS[kit.GARAGE])),
                             ('Ops MCP', len(SERVERS[kit.OPS])),
                             ('Remote MCP', len(kit.remote_tools()))):
            with self.subTest(server=title):
                self.assertRegex(text, re.compile(rf'^\| {title} \|.*\| {count}\b[^|]*\|$', re.M))

    def test_documents_name_only_real_tools(self):
        every = set().union(*SERVERS.values())
        fields, stack = set(), [schema for tools in SERVERS.values() for _, schema in tools.values()]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                fields |= set(node.get('properties', {}))
                stack += list(node.values())
            elif isinstance(node, list):
                stack += node
        # Names that are neither a tool nor a tool parameter: configuration, results, the package.
        fields |= {'garage_audio', 'allow_write', 'allow_playback', 'allow_measure', 'require_approval',
                   'delay_max_ms', 'volume_ceiling_db', 'sub_highpass_hz', 'worker_proposal_id', 'makeup_gain',
                   'limiter_dbfs', 'open_baffle'}
        for path in (GUIDE, README):
            names = set(re.findall(r'`(?:protection\.)?([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`',
                                   path.read_text(encoding='utf-8')))
            unknown = names - every - fields
            self.assertEqual(unknown, set(), path.name)

    def test_documents_never_link_discussions(self):
        for path in (GUIDE, README):
            self.assertNotIn('discussions', path.read_text(encoding='utf-8').lower())

    def test_documents_say_the_verifier_is_not_enforcement(self):
        for path in (GUIDE, README):
            self.assertIn('not the server-side enforcement', path.read_text(encoding='utf-8'))

    def test_relative_links_resolve(self):
        for path in (GUIDE, README):
            for link in re.findall(r'\]\((?!https?:|#)([^)#]+)', path.read_text(encoding='utf-8')):
                self.assertTrue((path.parent / link).exists(), f'{path.name}: {link}')


if __name__ == '__main__':
    unittest.main()
