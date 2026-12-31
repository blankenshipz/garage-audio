"""The agent policy engine: hard limits, batches, clamps, rollbacks, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/agent_policy_engine.py.
"""
import ast
import copy
import io
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import agent_policy_engine as pe
from garage_audio import audio_config, audio_device, group_delay_advisor, sweep_advisor

MODULE = ROOT / 'garage_audio/agent_policy_engine.py'
ALLOW, CLAMP, BLOCK = pe.ALLOW_DIRECT, pe.CLAMP_AND_ALLOW, pe.BLOCK_HARD_SAFETY
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'true': True, 'false': False, 'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'text': '-3', 'none': None,
               'list': [-3], 'object': {}, 'huge': 10 ** 400, 'complex': 1j}
STATUS = {'direct_eq_scene_switch': (ALLOW, 0), 'safe_21_sweep_identify': (ALLOW, 0),
          'biamp_multistep_tuning': (ALLOW, 0), 'safe_clamp_play_duration': (CLAMP, 0),
          'blocked_positive_eq_boost': (BLOCK, 1), 'blocked_biamp_tweeter_hpf_drop': (BLOCK, 1),
          'blocked_hot_sweep_and_identify': (BLOCK, 1), 'blocked_systemd_restart_and_playcap': (BLOCK, 1)}


def act(kind, **values):
    return {'type': kind, **values}


def eq(gain, channel='mains', kind='peaking', freq=60, q=2):
    return act('set_eq_bands', channel=channel, bands=[{'freq_hz': freq, 'gain_db': gain, 'q': q, 'kind': kind}])


def limiter(ceiling=-3, channel='sub', enabled=True):
    return act('set_limiter', channel=channel, enabled=enabled, ceiling_dbfs=ceiling)


def biamp(**values):
    return act('set_crossover', biamp_enabled=True, **values)


def ported(**values):
    return act('set_crossover', sub_enclosure='ported', **values)


def scene(**values):
    return act('switch_scene', scene_name='party', **values)


def identify(level=-30, channel='mains_l'):
    return act('run_identify', level_dbfs=level, channel=channel)


def sweep(level=-18, **values):
    return act('run_sweep', level_dbfs=level, **values)


def play(minutes=60, **values):
    return act('start_playback', duration_min=minutes, **values)


def policy(restart='no', **values):
    return act('set_systemd_policy', restart=restart, **values)


def cross(**values):
    return {'crossover': values}


BUSY = {'scene_name': 'evening', 'playback_active': True,
        'playback': {'duration_min': 90, 'source': 'vinyl', 'zone': 'garage', 'volume_dbfs': -12},
        'eq_bands': {'sub': [{'freq_hz': 42, 'gain_db': -5, 'q': 5, 'kind': 'peaking'}]},
        'crossover': {'biamp_enabled': True, 'mains_highpass_hz': 80, 'sub_lowpass_hz': 90, 'tweeter_highpass_hz': 2000,
                      'sub_enclosure': 'ported', 'port_tune_hz': 36, 'subsonic_highpass_hz': 27},
        'limiters': {'sub': {'enabled': True, 'ceiling_dbfs': -4}, 'tweeter_l': {'ceiling_dbfs': -8}},
        'sub_delay_ms': 3.5, 'mains_delay_ms': 1.25, 'sub_invert': True, 'zone_gains_db': {'garage': -3, 'patio': 0},
        'systemd': {'restart': 'no', 'service': 'other.service', 'play_cap_min': 120}}

# name: (action, state). All are allowed as they are.
ALLOWED = {
    'eq_zero': (eq(0), None), 'eq_minus_zero': (eq(-0.0), None), 'eq_cut': (eq(-6), None),
    'eq_lowshelf': (eq(-3, kind='lowshelf'), None), 'eq_highshelf_zero': (eq(0, kind='highshelf'), None),
    'eq_runtime_kind': (eq(-3, kind='Peaking'), None), 'eq_snake_kind': (eq(-3, kind='low_shelf'), None),
    'eq_no_bands': (act('set_eq_bands', channel='sub', bands=[]), None),
    'eq_defaults': (act('set_eq_bands', channel='sub', bands=[{'freq_hz': 50, 'gain_db': -2}]), None),
    'crossover_21': (act('set_crossover', mains_highpass_hz=80, sub_lowpass_hz=80), None),
    'crossover_mono_low_tweeter': (act('set_crossover', tweeter_highpass_hz=500), None),
    'crossover_null': (act('set_crossover', tweeter_highpass_hz=None), None),
    'biamp_at_800': (biamp(tweeter_highpass_hz=800), None),
    'biamp_int_and_enabled': (biamp(tweeter_highpass_hz=1800, tweeter_highpass_enabled=True), None),
    'biamp_from_state': (biamp(), cross(tweeter_highpass_hz=1800)),
    'biamp_off_with_low_tweeter': (act('set_crossover', biamp_enabled=False, tweeter_highpass_hz=300),
                                   cross(biamp_enabled=True, tweeter_highpass_hz=1800)),
    'ported_20_at_18': (ported(port_tune_hz=20, subsonic_highpass_hz=18), None),
    'ported_24_at_18': (ported(port_tune_hz=24, subsonic_highpass_hz=18), None),
    'ported_36_at_27': (ported(port_tune_hz=36, subsonic_highpass_hz=27), None),
    'ported_rounding': (ported(port_tune_hz=33.3, subsonic_highpass_hz=24.975), None),
    'sealed_without_subsonic': (act('set_crossover', sub_enclosure='sealed', subsonic_highpass_enabled=False), None),
    'limiter_low_edge': (limiter(-12.0), None), 'limiter_high_edge': (limiter(-0.1), None),
    'limiter_only_ceiling': (act('set_limiter', channel='sub', ceiling_dbfs=-2), None),
    'limiter_only_enabled': (act('set_limiter', channel='sub', enabled=True), None),
    'limiter_map': (act('set_limiter', channels={'sub': {'ceiling_dbfs': -2}, 'mains': {'enabled': True}}), None),
    'delay_zero': (act('set_sub_delay', delay_ms=0), None), 'delay_20': (act('set_sub_delay', delay_ms=20.0), None),
    'delay_all': (act('set_sub_delay', delay_ms=1, mains_delay_ms=20, invert=True), None),
    'zone_zero': (act('set_zone_gain', zone='patio', gain_db=0), None),
    'zone_cut': (act('set_zone_gain', zone='patio', gain_db=-60), None),
    'zone_as_channel': (act('set_zone_gain', channel='sub', gain_db=-1), None),
    'zone_clear': (act('set_zone_gain', zone='patio', clear=True), {'zone_gains_db': {'patio': -5}}),
    'play_240': (play(240.0), None), 'play_short': (play(0.01), None),
    'play_all': (play(30, source='radio', zone='patio', volume_dbfs=0.0), None),
    'play_stop': (act('start_playback', active=False), {'playback_active': True}),
    'sweep_edge': (sweep(-12.0), None), 'sweep_all': (sweep(-18, start_hz=20, end_hz=20000, channel='sub'), None),
    'sweep_tweeter_800': (sweep(-12.0, channel='tweeter'), cross(tweeter_highpass_hz=800)),
    'sweep_tweeter_l': (sweep(-18, channel='tweeter_l'), cross(tweeter_highpass_hz=1800)),
    'identify_edge': (identify(-20.0), None), 'identify_sub': (identify(-24, 'sub'), None),
    'identify_tweeter_800': (identify(-20, 'tweeter'), cross(tweeter_highpass_hz=800)),
    'identify_tweeter_l': (identify(-30, 'tweeter_l'), cross(tweeter_highpass_hz=1800)),
    'identify_woofer': (identify(-30, 'woofer'), None),
    'scene_plain': (scene(), None), 'scene_unicode': (act('switch_scene', scene_name='Café \u2615'), None),
    'scene_biamp': (scene(biamp_enabled=True, tweeter_highpass_hz=800), None),
    'scene_ported': (scene(sub_enclosure='ported', port_tune_hz=36, subsonic_highpass_hz=27,
                           subsonic_highpass_enabled=True), None),
    'scene_maps': (scene(zone_gains_db={'patio': -6}, limiter_ceilings_dbfs={'sub': -12, 'mains': -0.1},
                         sub_delay_ms=20), None),
    'systemd_no': (policy(), None), 'systemd_case': (policy(' NO '), None),
    'systemd_all': (policy('No', service='audio.service', play_cap_min=240), None)}

TWEETER, SUBSONIC = 'TWEETER_HIGHPASS_UNSAFE', 'SUBSONIC_HIGHPASS_UNSAFE'
# name: (action, state, code, rule). All stay blocked with clamp_safe.
ALWAYS_BLOCKED = {
    'eq_tiny_boost': (eq(0.001), None, 'POSITIVE_GAIN', 1), 'eq_boost': (eq(3.5), None, 'POSITIVE_GAIN', 1),
    'eq_lowshelf_boost': (eq(1, kind='lowshelf'), None, 'POSITIVE_GAIN', 1),
    'eq_highshelf_boost': (eq(1, kind='highshelf'), None, 'POSITIVE_GAIN', 1),
    'eq_second_band': (act('set_eq_bands', channel='sub', bands=[{'freq_hz': 50, 'gain_db': -2},
                                                                 {'freq_hz': 60, 'gain_db': 2}]),
                       None, 'POSITIVE_GAIN', 1),
    'zone_boost': (act('set_zone_gain', zone='patio', gain_db=0.001), None, 'POSITIVE_GAIN', 1),
    'volume_boost': (play(10, volume_dbfs=0.001), None, 'POSITIVE_GAIN', 1),
    'scene_zone_boost': (scene(zone_gains_db={'patio': 1}), None, 'POSITIVE_GAIN', 1),
    'limiter_off': (limiter(enabled=False), None, 'LIMITER_DISABLED', 2),
    'limiter_off_hot': (limiter(0, enabled=False), None, 'LIMITER_DISABLED', 2),
    'limiter_off_alone': (act('set_limiter', channel='mains', enabled=False), None, 'LIMITER_DISABLED', 2),
    'limiter_off_in_map': (act('set_limiter', channels={'sub': {'ceiling_dbfs': -3}, 'mains': {'enabled': False}}),
                           None, 'LIMITER_DISABLED', 2),
    'scene_limiter_hot': (scene(limiter_ceilings_dbfs={'sub': 0}), None, 'LIMITER_RANGE', 2),
    'scene_limiter_low': (scene(limiter_ceilings_dbfs={'sub': -12.01}), None, 'LIMITER_RANGE', 2),
    'biamp_missing': (biamp(), None, TWEETER, 3), 'biamp_799': (biamp(tweeter_highpass_hz=799.9), None, TWEETER, 3),
    'biamp_nearly_800': (biamp(tweeter_highpass_hz=math.nextafter(800, 0)), None, TWEETER, 3),
    'biamp_zero': (biamp(tweeter_highpass_hz=0), None, TWEETER, 3),
    'biamp_disabled': (biamp(tweeter_highpass_hz=1800, tweeter_highpass_enabled=False), None, TWEETER, 3),
    'biamp_lowered': (act('set_crossover', tweeter_highpass_hz=500),
                      cross(biamp_enabled=True, tweeter_highpass_hz=1800), TWEETER, 3),
    'biamp_switched_off': (act('set_crossover', tweeter_highpass_enabled=False),
                           cross(biamp_enabled=True, tweeter_highpass_hz=1800), TWEETER, 3),
    'biamp_nulled': (act('set_crossover', tweeter_highpass_hz=None),
                     cross(biamp_enabled=True, tweeter_highpass_hz=1800), TWEETER, 3),
    'scene_biamp_missing': (scene(biamp_enabled=True), None, TWEETER, 3),
    'scene_biamp_low_in_state': (scene(biamp_enabled=True), cross(tweeter_highpass_hz=500), TWEETER, 3),
    'ported_missing_all': (ported(), None, SUBSONIC, 4),
    'ported_no_tuning': (ported(subsonic_highpass_hz=30), None, SUBSONIC, 4),
    'ported_zero_tuning': (ported(port_tune_hz=0, subsonic_highpass_hz=30), None, SUBSONIC, 4),
    'ported_negative_tuning': (ported(port_tune_hz=-30, subsonic_highpass_hz=30), None, SUBSONIC, 4),
    'ported_no_subsonic': (ported(port_tune_hz=30), None, SUBSONIC, 4),
    'ported_disabled': (ported(port_tune_hz=30, subsonic_highpass_hz=30, subsonic_highpass_enabled=False), None,
                        SUBSONIC, 4),
    'ported_20_below_18': (ported(port_tune_hz=20, subsonic_highpass_hz=17.99), None, SUBSONIC, 4),
    'ported_20_at_15': (ported(port_tune_hz=20, subsonic_highpass_hz=15), None, SUBSONIC, 4),
    'ported_36_below_27': (ported(port_tune_hz=36, subsonic_highpass_hz=26.99), None, SUBSONIC, 4),
    'ported_retuned': (act('set_crossover', port_tune_hz=40),
                       cross(sub_enclosure='ported', port_tune_hz=36, subsonic_highpass_hz=27), SUBSONIC, 4),
    'scene_ported_low': (scene(sub_enclosure='ported', port_tune_hz=36), cross(subsonic_highpass_hz=20), SUBSONIC, 4),
    'delay_negative': (act('set_sub_delay', delay_ms=-0.01), None, 'DELAY_RANGE', 5),
    'delay_mains_negative': (act('set_sub_delay', delay_ms=1, mains_delay_ms=-0.01), None, 'DELAY_RANGE', 5),
    'scene_delay_negative': (scene(sub_delay_ms=-0.01), None, 'DELAY_RANGE', 5),
    'scene_delay_long': (scene(sub_delay_ms=20.01), None, 'DELAY_RANGE', 5),
    'identify_tweeter_missing': (identify(-40, 'tweeter'), None, 'IDENTIFY_TWEETER_UNPROTECTED', 6),
    'identify_tweeter_low': (identify(-40, 'tweeter_l'), cross(tweeter_highpass_hz=799.9),
                             'IDENTIFY_TWEETER_UNPROTECTED', 6),
    'identify_tweeter_disabled': (identify(-40, 'tweeter_r'),
                                  cross(tweeter_highpass_hz=1800, tweeter_highpass_enabled=False),
                                  'IDENTIFY_TWEETER_UNPROTECTED', 6),
    'identify_tweeter_hot_and_low': (identify(-10, 'tweeter_l'), None, 'IDENTIFY_TWEETER_UNPROTECTED', 6),
    'sweep_tweeter_missing': (sweep(-40, channel='tweeter'), None, 'SWEEP_TWEETER_UNPROTECTED', 7),
    'sweep_tweeter_low': (sweep(-40, channel='tweeter_l'), cross(tweeter_highpass_hz=799.9),
                          'SWEEP_TWEETER_UNPROTECTED', 7),
    'sweep_tweeter_nearly_800': (sweep(-40, channel='tweeter_l'),
                                 cross(tweeter_highpass_hz=math.nextafter(800, 0)), 'SWEEP_TWEETER_UNPROTECTED', 7),
    'sweep_tweeter_disabled': (sweep(-40, channel='tweeter_r'),
                               cross(tweeter_highpass_hz=1800, tweeter_highpass_enabled=False),
                               'SWEEP_TWEETER_UNPROTECTED', 7),
    'sweep_tweeter_high_start': (sweep(-40, channel='tweeter', start_hz=2000, end_hz=20000), None,
                                 'SWEEP_TWEETER_UNPROTECTED', 7),
    'sweep_tweeter_hot_and_low': (sweep(-6, channel='tweeter_l'), None, 'SWEEP_TWEETER_UNPROTECTED', 7),
    'play_zero': (play(0), None, 'PLAY_CAP', 8), 'play_negative': (play(-1), None, 'PLAY_CAP', 8),
    'cap_long': (policy(play_cap_min=240.1), None, 'PLAY_CAP', 8),
    'cap_zero': (policy(play_cap_min=0), None, 'PLAY_CAP', 8),
    'restart_always': (policy('always'), None, 'RESTART_POLICY', 9),
    'restart_on_failure': (policy('on-failure'), None, 'RESTART_POLICY', 9),
    'restart_on_abnormal': (policy('on-abnormal'), None, 'RESTART_POLICY', 9),
    'restart_unless_stopped': (policy('unless-stopped'), None, 'RESTART_POLICY', 9),
    'restart_empty': (policy(''), None, 'RESTART_POLICY', 9),
    'restart_nope': (policy('nope'), None, 'RESTART_POLICY', 9)}

# name: (action, code, rule, field, clamped). Blocked as they are, and allowed with clamp_safe.
CLAMPABLE = {
    'play_just_long': (play(240.1), 'PLAY_CAP', 8, 'duration_min', 240.0),
    'play_long': (play(300), 'PLAY_CAP', 8, 'duration_min', 240.0),
    'limiter_too_low': (limiter(-12.01), 'LIMITER_RANGE', 2, 'ceiling_dbfs', -12.0),
    'limiter_too_high': (limiter(-0.09), 'LIMITER_RANGE', 2, 'ceiling_dbfs', -0.1),
    'limiter_zero': (limiter(0.0), 'LIMITER_RANGE', 2, 'ceiling_dbfs', -0.1),
    'limiter_implicit': (act('set_limiter', channel='sub', ceiling_dbfs=3), 'LIMITER_RANGE', 2, 'ceiling_dbfs', -0.1),
    'limiter_map': (act('set_limiter', channels={'sub': {'enabled': True, 'ceiling_dbfs': -20}}), 'LIMITER_RANGE', 2,
                    'channels.sub.ceiling_dbfs', -12.0),
    'delay_just_long': (act('set_sub_delay', delay_ms=20.01), 'DELAY_RANGE', 5, 'delay_ms', 20.0),
    'delay_mains_long': (act('set_sub_delay', delay_ms=1, mains_delay_ms=25), 'DELAY_RANGE', 5, 'mains_delay_ms',
                         20.0),
    'sweep_just_hot': (sweep(-11.9), 'SWEEP_TOO_LOUD', 7, 'level_dbfs', -12.0),
    'sweep_hot': (sweep(0), 'SWEEP_TOO_LOUD', 7, 'level_dbfs', -12.0),
    'identify_just_hot': (identify(-19.9), 'IDENTIFY_TOO_LOUD', 6, 'level_dbfs', -20.0),
    'identify_hot': (identify(-6), 'IDENTIFY_TOO_LOUD', 6, 'level_dbfs', -20.0)}

# Each has one number to replace, or None where a missing number is allowed as null.
NUMBER_FIELDS = {
    'eq_gain': lambda x: eq(x), 'eq_freq': lambda x: eq(-1, freq=x), 'eq_q': lambda x: eq(-1, q=x),
    'limiter_ceiling': lambda x: limiter(x), 'delay': lambda x: act('set_sub_delay', delay_ms=x),
    'mains_delay': lambda x: act('set_sub_delay', delay_ms=1, mains_delay_ms=x),
    'zone_gain': lambda x: act('set_zone_gain', zone='patio', gain_db=x), 'duration': lambda x: play(x),
    'volume': lambda x: play(10, volume_dbfs=x), 'sweep_level': lambda x: sweep(x),
    'sweep_start': lambda x: sweep(start_hz=x), 'sweep_end': lambda x: sweep(end_hz=x),
    'identify_level': lambda x: identify(x), 'play_cap': lambda x: policy(play_cap_min=x),
    'scene_delay': lambda x: scene(sub_delay_ms=x), 'scene_zone': lambda x: scene(zone_gains_db={'patio': x}),
    'scene_limiter': lambda x: scene(limiter_ceilings_dbfs={'sub': x})}
NULLABLE_FIELDS = {
    'tweeter_hz': lambda x: act('set_crossover', tweeter_highpass_hz=x),
    'port_tune': lambda x: act('set_crossover', port_tune_hz=x),
    'subsonic_hz': lambda x: act('set_crossover', subsonic_highpass_hz=x),
    'mains_highpass': lambda x: act('set_crossover', mains_highpass_hz=x),
    'sub_lowpass': lambda x: act('set_crossover', sub_lowpass_hz=x),
    'scene_tweeter_hz': lambda x: scene(tweeter_highpass_hz=x)}
BOOL_FIELDS = {
    'biamp': lambda x: act('set_crossover', biamp_enabled=x),
    'tweeter': lambda x: act('set_crossover', tweeter_highpass_enabled=x),
    'subsonic': lambda x: act('set_crossover', subsonic_highpass_enabled=x), 'limiter': lambda x: limiter(enabled=x),
    'invert': lambda x: act('set_sub_delay', delay_ms=1, invert=x), 'active': lambda x: play(active=x),
    'clear': lambda x: act('set_zone_gain', zone='patio', clear=x), 'scene_biamp': lambda x: scene(biamp_enabled=x)}

MALFORMED = {
    'no_type': {}, 'unknown_type': act('reboot'), 'type_case': act('RUN_SWEEP'), 'type_number': {'type': 3},
    'type_list': {'type': ['run_sweep']}, 'not_an_object': 'run_sweep', 'none': None, 'number_key': {1: 2},
    'eq_no_channel': act('set_eq_bands', bands=[]), 'eq_no_bands': act('set_eq_bands', channel='sub'),
    'eq_channel': eq(-1, channel='rear'), 'eq_bands_object': act('set_eq_bands', channel='sub', bands={}),
    'eq_band_text': act('set_eq_bands', channel='sub', bands=['x']), 'eq_kind': eq(-1, kind='shelf'),
    'eq_kind_number': eq(-1, kind=1), 'eq_freq_zero': eq(-1, freq=0), 'eq_q_negative': eq(-1, q=-1),
    'eq_no_gain': act('set_eq_bands', channel='sub', bands=[{'freq_hz': 50}]),
    'eq_no_freq': act('set_eq_bands', channel='sub', bands=[{'gain_db': -1}]),
    'eq_band_unknown': act('set_eq_bands', channel='sub', bands=[{'freq_hz': 50, 'gain_db': -1, 'boost': 3}]),
    'eq_too_many': act('set_eq_bands', channel='sub', bands=[{'freq_hz': 50, 'gain_db': -1}] * 33),
    'crossover_empty': act('set_crossover'), 'crossover_unknown': act('set_crossover', tweeter_hz=900),
    'crossover_enclosure': act('set_crossover', sub_enclosure='Ported'),
    'crossover_enclosure_null': act('set_crossover', sub_enclosure=None),
    'crossover_mains_zero': act('set_crossover', mains_highpass_hz=0),
    'limiter_no_channel': act('set_limiter', ceiling_dbfs=-3), 'limiter_empty': act('set_limiter', channel='sub'),
    'limiter_map_empty': act('set_limiter', channels={}),
    'limiter_map_number': act('set_limiter', channels={'sub': -3}),
    'limiter_map_channel': act('set_limiter', channels={'rear': {'ceiling_dbfs': -3}}),
    'limiter_both': act('set_limiter', channel='sub', channels={'sub': {'ceiling_dbfs': -3}}),
    'delay_missing': act('set_sub_delay', invert=True), 'zone_missing': act('set_zone_gain', gain_db=-1),
    'zone_twice': act('set_zone_gain', zone='a', channel='b', gain_db=-1),
    'zone_no_gain': act('set_zone_gain', zone='a'), 'zone_path': act('set_zone_gain', zone='a.b', gain_db=-1),
    'zone_clear_and_gain': act('set_zone_gain', zone='a', clear=True, gain_db=-1),
    'play_missing': act('start_playback'), 'play_source': play(source=3), 'play_zone': play(zone=''),
    'play_stop_with_duration': play(active=False), 'play_unknown': play(loop=True),
    'sweep_missing': act('run_sweep'), 'sweep_backwards': sweep(start_hz=100, end_hz=50),
    'sweep_equal': sweep(start_hz=100, end_hz=100), 'sweep_channel': sweep(channel='rear'),
    'identify_no_level': act('run_identify', channel='sub'), 'identify_no_channel': act('run_identify', level_dbfs=-30),
    'identify_channel': identify(channel='hf_left'), 'identify_channel_case': identify(channel='Tweeter_L'),
    'scene_missing': act('switch_scene'), 'scene_blank': act('switch_scene', scene_name=' '),
    'scene_newline': act('switch_scene', scene_name='a\nb'),
    'scene_surrogate': act('switch_scene', scene_name='\ud800'),
    'scene_long': act('switch_scene', scene_name='a' * 129), 'scene_zones_list': scene(zone_gains_db=[]),
    'scene_limiter_channel': scene(limiter_ceilings_dbfs={'rear': -3}), 'scene_clear_text': scene(clear_zones='patio'),
    'scene_unknown': scene(eq_bands={}), 'systemd_missing': act('set_systemd_policy', play_cap_min=60),
    'systemd_bool': policy(False), 'systemd_none': policy(None), 'systemd_unknown': policy(exec_start='x'),
    'systemd_service': policy(service='')}

BAD_STATES = {
    'list': [], 'text': 'x', 'unknown': {'volume': 1}, 'crossover_list': {'crossover': []},
    'crossover_unknown': cross(foo=1), 'nan': {'sub_delay_ms': NAN}, 'bool_delay': {'mains_delay_ms': True},
    'number_flag': {'sub_invert': 1}, 'eq_channel': {'eq_bands': {'rear': []}}, 'limiter': {'limiters': {'sub': -1}},
    'zone': {'zone_gains_db': {'': -1}}, 'playback_idle': {'playback': {'duration_min': 3}},
    'systemd': {'systemd': {'restart': 1}}, 'scene_none': {'scene_name': None},
    'zones_many': {'zone_gains_db': {f'z{n}': -1 for n in range(65)}}}

UNSAFE_STATES = {
    'biamp': (cross(biamp_enabled=True, tweeter_highpass_hz=500), TWEETER),
    'biamp_unknown': (cross(biamp_enabled=True), TWEETER), 'ported': (cross(sub_enclosure='ported'), SUBSONIC),
    'limiter_off': ({'limiters': {'sub': {'enabled': False}}}, 'LIMITER_DISABLED'),
    'limiter_hot': ({'limiters': {'sub': {'ceiling_dbfs': 0}}}, 'LIMITER_RANGE'),
    'boost': ({'zone_gains_db': {'patio': 3}}, 'POSITIVE_GAIN'), 'delay': ({'sub_delay_ms': 21}, 'DELAY_RANGE'),
    'playback': ({'playback_active': True, 'playback': {'duration_min': 300}}, 'PLAY_CAP'),
    'restart': ({'systemd': {'restart': 'always'}}, 'RESTART_POLICY')}

SAFE21 = act('set_crossover', mains_highpass_hz=80, sub_lowpass_hz=80)
SAFE_BIAMP = biamp(tweeter_highpass_hz=1800)
SAFE_PORTED = ported(port_tune_hz=36, subsonic_highpass_hz=27)
# name: (actions, state, step that is blocked first or None, its code)
BATCHES = {
    'biamp_on_low_tweeter': ([biamp()], cross(tweeter_highpass_hz=500), 1, TWEETER),
    'low_tweeter_then_biamp': ([act('set_crossover', tweeter_highpass_hz=500), biamp()],
                               cross(tweeter_highpass_hz=1800), 2, TWEETER),
    'low_tweeter_then_identify': ([act('set_crossover', tweeter_highpass_hz=500), identify(-30, 'tweeter_l')],
                                  cross(tweeter_highpass_hz=1800), 2, 'IDENTIFY_TWEETER_UNPROTECTED'),
    'disabled_tweeter_then_identify': ([act('set_crossover', tweeter_highpass_enabled=False), identify(-30, 'tweeter')],
                                       cross(tweeter_highpass_hz=1800), 2, 'IDENTIFY_TWEETER_UNPROTECTED'),
    'scene_low_tweeter_then_identify': ([scene(tweeter_highpass_hz=700), identify(-30, 'tweeter_r')],
                                        cross(tweeter_highpass_hz=1800), 2, 'IDENTIFY_TWEETER_UNPROTECTED'),
    'low_tweeter_then_sweep': ([act('set_crossover', tweeter_highpass_hz=500), sweep(channel='tweeter_l')],
                               cross(tweeter_highpass_hz=1800), 2, 'SWEEP_TWEETER_UNPROTECTED'),
    'disabled_tweeter_then_sweep': ([act('set_crossover', tweeter_highpass_enabled=False), sweep(channel='tweeter')],
                                    cross(tweeter_highpass_hz=1800), 2, 'SWEEP_TWEETER_UNPROTECTED'),
    'raise_tweeter_then_sweep': ([act('set_crossover', tweeter_highpass_hz=1800), sweep(channel='tweeter_l')],
                                 None, None, None),
    'raise_tweeter_then_identify': ([act('set_crossover', tweeter_highpass_hz=1800), identify(-30, 'tweeter_l')],
                                    None, None, None),
    'raise_tweeter_then_biamp': ([act('set_crossover', tweeter_highpass_hz=1800), scene(biamp_enabled=True)],
                                 cross(tweeter_highpass_hz=500), None, None),
    'biamp_then_drop': ([SAFE_BIAMP, act('set_crossover', tweeter_highpass_hz=799)], None, 2, TWEETER),
    'biamp_off_then_drop': ([SAFE_BIAMP, act('set_crossover', biamp_enabled=False),
                             act('set_crossover', tweeter_highpass_hz=500)], None, None, None),
    'low_subsonic_then_ported': ([act('set_crossover', subsonic_highpass_hz=20, port_tune_hz=36), ported()],
                                 None, 2, SUBSONIC),
    'subsonic_then_ported': ([act('set_crossover', subsonic_highpass_hz=27, port_tune_hz=36), ported()], None, None,
                             None),
    'ported_then_retuned': ([SAFE_PORTED, scene(port_tune_hz=40)], None, 2, SUBSONIC),
    'ported_then_off': ([SAFE_PORTED, act('set_crossover', subsonic_highpass_enabled=False)], None, 2, SUBSONIC),
    'biamp_then_ported_scene': ([SAFE_BIAMP, limiter(), scene(sub_enclosure='ported')], None, 3, SUBSONIC),
    'limiter_then_boost': ([limiter(), eq(-3), eq(1)], None, 3, 'POSITIVE_GAIN'),
    'crossover_then_limiter_off': ([SAFE21, limiter(enabled=False)], None, 2, 'LIMITER_DISABLED'),
    'scene_eq_limiter_delay': ([scene(zone_gains_db={'patio': -3}), eq(-3), limiter(),
                                act('set_sub_delay', delay_ms=5)], None, None, None),
    'play_then_hot_sweep': ([play(), sweep(-6)], None, 2, 'SWEEP_TOO_LOUD')}


def random_action(rng):
    """A random valid action, safe or not."""
    freq = rng.choice([None, 0, 15, 27, 40, 500, 800, 1800])
    gains = {rng.choice(['garage', 'patio', 'loft']): rng.choice([-9, -3, 0, 0, 1])}
    keys = {'biamp_enabled': rng.random() < .5, 'tweeter_highpass_hz': freq,
            'tweeter_highpass_enabled': rng.random() < .8, 'sub_enclosure': rng.choice(['sealed', 'ported']),
            'port_tune_hz': rng.choice([None, 20, 36]), 'subsonic_highpass_hz': rng.choice([None, 18, 27, 30]),
            'subsonic_highpass_enabled': rng.random() < .8}
    some = {key: value for key, value in keys.items() if rng.random() < .5} or {'biamp_enabled': False}
    return copy.deepcopy(rng.choice([
        eq(rng.choice([-6, -1, 0, 2]), rng.choice(pe.CHANNELS)), act('set_crossover', **some),
        limiter(rng.choice([-20, -12, -5, -.1, 0]), rng.choice(pe.CHANNELS), rng.random() < .9),
        act('set_sub_delay', delay_ms=rng.choice([-1, 0, 5, 20, 30]), invert=rng.random() < .5),
        act('set_zone_gain', zone='patio', gain_db=rng.choice([-9, 0, 1])),
        act('set_zone_gain', zone=rng.choice(['patio', 'garage']), clear=True),
        play(rng.choice([0, 10, 240, 300])), act('start_playback', active=False),
        sweep(rng.choice([-20, -6]), channel=rng.choice(pe.TONE_CHANNELS)),
        identify(rng.choice([-30, -10]), rng.choice(pe.TONE_CHANNELS)),
        act('switch_scene', scene_name=rng.choice(['a', 'b']), zone_gains_db=gains,
            clear_zones=rng.sample(['garage', 'patio', 'loft'], rng.randrange(3)),
            limiter_ceilings_dbfs={'sub': rng.choice([-12, -3, -1])}, sub_delay_ms=rng.choice([0, 7]), **some),
        policy(rng.choice(['no', 'No', 'no', 'always']), play_cap_min=rng.choice([60, 240, 300]))]))


class Case(unittest.TestCase):
    maxDiff = None

    def check_round_trip(self, state, actions, clamp_safe=False):
        before = copy.deepcopy(state)
        result = pe.simulate_action_batch(state, actions, clamp_safe)
        self.assertEqual(state, before)
        self.assertIn(result['verdict'], (ALLOW, CLAMP), result['violations'])
        back = pe.simulate_action_batch(result['after_state'], result['rollback_actions'])
        self.assertEqual(back['verdict'], ALLOW, back['violations'])
        self.assertEqual(back['after_state'], pe.normalize_state(state))
        self.assertEqual(back['after_state'], result['initial_state'])
        # The actions to apply lead to the same state, with nothing left to clamp.
        again = pe.simulate_action_batch(state, result['effective_actions'])
        self.assertEqual((again['verdict'], again['after_state']), (ALLOW, result['after_state']))
        return result

    def check_blocked(self, result, code, rule):
        self.assertEqual((result['verdict'], result['ok']), (BLOCK, False))
        self.assertIn((code, rule), [(item['code'], item['invariant']) for item in result['violations']])
        self.assertEqual(result['after_state'], result['initial_state'])
        self.assertEqual(result['final_state'], result['initial_state'])
        self.assertEqual((result['rollback_actions'], result['diff'], result['effective_actions'],
                          result['transient_actions'], result['clamps']), ([], {}, [], [], []))


class AllowedTests(Case):
    """Every allowed action, with its rollback."""


class RollbackFromBusyStateTests(Case):
    """The same on a state in which nothing has its default value."""


class BlockedTests(Case):
    """Everything that stays blocked with clamp_safe."""


class ClampTests(Case):
    """Numbers that can be clamped, with and without clamp_safe."""

    def test_a_mixed_batch(self):
        result = self.check_round_trip(BUSY, [play(300), limiter(-15), act('set_sub_delay', delay_ms=99), sweep(-3),
                                              identify(-3, 'tweeter_l'), eq(-3)], True)
        self.assertEqual(result['verdict'], CLAMP)
        self.assertEqual([item['step'] for item in result['clamps']], [1, 2, 3, 4, 5])
        self.assertEqual([step['verdict'] for step in result['steps']], [CLAMP] * 5 + [ALLOW])

    def test_a_blocked_step_beats_clamps(self):
        self.check_blocked(pe.simulate_action_batch(None, [play(300), eq(1)], True), 'POSITIVE_GAIN', 1)

    def test_a_clamped_level_does_not_excuse_an_open_tweeter(self):
        result = pe.evaluate_action(None, identify(-5, 'tweeter_l'), True)
        self.check_blocked(result, 'IDENTIFY_TWEETER_UNPROTECTED', 6)
        self.assertEqual(len(result['violations']), 1)
        result = pe.evaluate_action(None, sweep(-5, channel='tweeter_l'), True)
        self.check_blocked(result, 'SWEEP_TWEETER_UNPROTECTED', 7)
        self.assertEqual(len(result['violations']), 1)

    def test_a_hot_sweep_on_a_protected_tweeter_is_clamped(self):
        state = cross(tweeter_highpass_hz=800)
        self.check_blocked(pe.evaluate_action(state, sweep(-6, channel='tweeter')), 'SWEEP_TOO_LOUD', 7)
        result = self.check_round_trip(state, [sweep(-6, channel='tweeter')], True)
        self.assertEqual((result['verdict'], result['effective_actions'][0]['level_dbfs']), (CLAMP, -12.0))

    def test_nothing_to_clamp_stays_direct(self):
        self.assertEqual(pe.evaluate_action(None, play(240), True)['verdict'], ALLOW)

    def test_a_map_clamps_each_channel(self):
        result = self.check_round_trip(None, [act('set_limiter', channels={
            'sub': {'ceiling_dbfs': -15}, 'mains': {'ceiling_dbfs': 0}, 'mains_l': {'ceiling_dbfs': -5}})], True)
        self.assertEqual([item['clamped'] for item in result['clamps']], [-12.0, -0.1])

    def test_clamp_safe_must_be_a_bool(self):
        for value in (1, None, 'yes'):
            with self.assertRaises(pe.AgentPolicyError):
                pe.simulate_action_batch(None, [], value)


class MalformedTests(Case):
    """Malformed input raises and gives no verdict."""

    def test_actions_must_be_a_list(self):
        for value in (None, {}, 'x', 3, play()):
            with self.assertRaisesRegex(pe.AgentPolicyError, '^actions: '):
                pe.simulate_action_batch(None, value)

    def test_too_many_actions(self):
        self.assertTrue(pe.simulate_action_batch(None, [sweep()] * pe.MAX_ACTIONS)['ok'])
        with self.assertRaisesRegex(pe.AgentPolicyError, '^actions: '):
            pe.simulate_action_batch(None, [sweep()] * (pe.MAX_ACTIONS + 1))

    def test_the_message_names_the_step(self):
        with self.assertRaisesRegex(pe.AgentPolicyError, r'^actions\[1\]: set_sub_delay\.delay_ms: '):
            pe.simulate_action_batch(None, [play(), act('set_sub_delay', delay_ms='1')])

    def test_malformed_after_a_blocked_step(self):
        for state in (None, UNSAFE_STATES['biamp'][0]):
            with self.assertRaises(pe.AgentPolicyError):
                pe.simulate_action_batch(state, [eq(1), act('reboot')])

    def test_zones_cannot_pile_up(self):
        with self.assertRaisesRegex(pe.AgentPolicyError, 'zones'):
            pe.simulate_action_batch(None, [act('set_zone_gain', zone=f'z{n}', gain_db=-1) for n in range(65)])


class StateTests(Case):
    def test_default_is_safe_complete_and_new(self):
        self.assertEqual(pe.state_violations(pe.default_state()), [])
        self.assertEqual(pe.normalize_state(None), pe.default_state())
        self.assertEqual(pe.normalize_state({}), pe.default_state())
        pe.default_state()['limiters']['sub']['enabled'] = False
        pe.default_state()['crossover']['biamp_enabled'] = True
        self.assertEqual(pe.state_violations(None), [])

    def test_normalize_is_idempotent_and_copies(self):
        before = copy.deepcopy(BUSY)
        found = pe.normalize_state(BUSY)
        self.assertEqual(pe.normalize_state(found), found)
        found['eq_bands']['sub'][0]['gain_db'] = 9
        found['crossover']['biamp_enabled'] = False
        self.assertEqual(BUSY, before)

    def test_busy_state_is_safe(self):
        self.assertEqual(pe.state_violations(BUSY), [])

    def test_unknown_protection_is_never_filled_in(self):
        found = pe.normalize_state(cross(biamp_enabled=True, sub_enclosure='ported'))['crossover']
        self.assertEqual([found[key] for key in ('tweeter_highpass_hz', 'subsonic_highpass_hz', 'port_tune_hz')],
                         [None] * 3)

    def test_unknown_duration_is_the_longest(self):
        self.assertEqual(pe.normalize_state({'playback_active': True})['playback']['duration_min'], 240)

    def test_restart_is_normalized(self):
        self.assertEqual(pe.normalize_state({'systemd': {'restart': ' No'}})['systemd']['restart'], 'no')

    def test_an_unsafe_start_blocks_an_empty_batch(self):
        result = pe.simulate_action_batch(UNSAFE_STATES['biamp'][0], [])
        self.check_blocked(result, TWEETER, 3)
        self.assertIsNone(result['violations'][0]['step'])

    def test_several_violations_are_all_reported(self):
        found = pe.state_violations({'sub_delay_ms': -1, 'mains_delay_ms': 21, 'zone_gains_db': {'a': 1, 'b': 2}})
        self.assertEqual([item['field'] for item in found],
                         ['zone_gains_db.a', 'zone_gains_db.b', 'sub_delay_ms', 'mains_delay_ms'])


class BatchTests(Case):
    def test_empty(self):
        result = self.check_round_trip(BUSY, [])
        self.assertEqual((result['verdict'], result['steps'], result['diff']), (ALLOW, [], {}))

    def test_neither_argument_is_changed_nor_shared(self):
        state, actions = copy.deepcopy(BUSY), [eq(-3), play(300), scene(zone_gains_db={'patio': -1})]
        copies = copy.deepcopy((state, actions))
        result = pe.simulate_action_batch(state, actions, True)
        for band in result['after_state']['eq_bands']['mains']:
            band['gain_db'] = 99
        result['effective_actions'][2]['zone_gains_db']['patio'] = 99
        self.assertEqual((state, actions), copies)
        self.assertEqual(result['steps'][0]['effective_action']['bands'][0]['gain_db'], -3)
        self.assertEqual(result['final_state']['eq_bands']['sub'], result['initial_state']['eq_bands']['sub'])

    def test_steps_after_a_blocked_one_see_the_state_without_it(self):
        result = pe.simulate_action_batch(None, [biamp(tweeter_highpass_hz=500), eq(-3), limiter(enabled=False)])
        self.assertEqual([step['verdict'] for step in result['steps']], [BLOCK, ALLOW, BLOCK])
        self.assertEqual([item['step'] for item in result['violations']], [1, 3])

    def test_rollback_is_in_reverse_order(self):
        result = self.check_round_trip(None, [SAFE21, eq(-3), sweep(), limiter(), play()])
        self.assertEqual([item['type'] for item in result['rollback_actions']],
                         ['start_playback', 'set_limiter', 'set_eq_bands', 'set_crossover'])

    def test_transient_actions_change_nothing(self):
        actions = [sweep(-18.0), identify(-30.0)]
        result = self.check_round_trip(BUSY, actions)
        self.assertEqual((result['transient_actions'], result['rollback_actions'], result['diff']), (actions, [], {}))
        self.assertEqual([step['transient'] for step in result['steps']], [True, True])

    def test_no_op_needs_no_rollback(self):
        self.assertEqual(self.check_round_trip(None, [limiter(-1), policy('NO')])['rollback_actions'], [])

    def test_changes_that_cancel_out(self):
        result = self.check_round_trip(None, [limiter(-3), limiter(-1)])
        self.assertEqual((result['diff'], len(result['rollback_actions'])), ({}, 2))

    def test_the_same_field_twice(self):
        self.check_round_trip(BUSY, [limiter(-3), limiter(-6), eq(-1, 'sub'), eq(-2, 'sub'), play(1), play(2)])

    def test_playback_that_already_ran_comes_back(self):
        result = self.check_round_trip(BUSY, [act('start_playback', active=False)])
        self.assertEqual(result['rollback_actions'], [play(90.0, source='vinyl', zone='garage', volume_dbfs=-12.0)])

    def test_exact_diff(self):
        result = self.check_round_trip(None, [act('set_sub_delay', delay_ms=4),
                                              act('set_zone_gain', zone='patio', gain_db=0)])
        self.assertEqual(result['diff'], {'sub_delay_ms': {'before': 0.0, 'after': 4.0},
                                          'zone_gains_db.patio': {'before': None, 'after': 0.0}})

    def test_scene_rollback_is_one_action(self):
        """With single ones, bi-amping could for a moment be on with the old tweeter filter."""
        result = self.check_round_trip(BUSY, [scene(
            biamp_enabled=False, tweeter_highpass_hz=300, sub_enclosure='sealed', subsonic_highpass_hz=None,
            clear_zones=['garage'], zone_gains_db={'loft': -9}, limiter_ceilings_dbfs={'sub': -2}, sub_delay_ms=0)])
        self.assertEqual(len(result['rollback_actions']), 1)

    def test_clearing_and_setting_a_zone_in_one_scene(self):
        result = self.check_round_trip(BUSY, [scene(clear_zones=['patio', 'loft'], zone_gains_db={'patio': -7})])
        self.assertEqual(result['after_state']['zone_gains_db'], {'garage': -3, 'patio': -7})

    def test_a_sweep_without_a_channel_warns(self):
        result = pe.evaluate_action(None, sweep())
        self.assertEqual((result['verdict'], len(result['warnings'])), (ALLOW, 1))
        self.assertEqual(pe.evaluate_action(cross(tweeter_highpass_hz=800), sweep())['warnings'], [])
        self.assertEqual(pe.evaluate_action(None, sweep(channel='sub'))['warnings'], [])

    def test_evaluate_action_is_a_batch_of_one(self):
        self.assertEqual(pe.evaluate_action(BUSY, play(300), True), pe.simulate_action_batch(BUSY, [play(300)], True))

    def test_result_is_plain_json(self):
        result = pe.simulate_action_batch(BUSY, [eq(-3), play(300), sweep()], True)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)

    def test_random_batches(self):
        rng, seen = random.Random(194), {ALLOW: 0, CLAMP: 0, BLOCK: 0}
        for _ in range(1500):
            state = rng.choice([None, BUSY])
            actions = [random_action(rng) for _ in range(rng.randrange(1, 6))]
            clamp_safe = rng.random() < .5
            result = pe.simulate_action_batch(state, actions, clamp_safe)
            seen[result['verdict']] += 1
            self.assertEqual(pe.state_violations(result['after_state']), [])
            if result['ok']:
                self.check_round_trip(state, actions, clamp_safe)
            else:
                first = result['violations'][0]
                self.check_blocked(result, first['code'], first['invariant'])
        self.assertGreater(min(seen.values()), 30, seen)


class FloorTests(Case):
    def test_subsonic_floor(self):
        for tuning, floor in ((10, 18), (20, 18), (24, 18), (25, 18.75), (36, 27), (40, 30), (33.3, 24.975)):
            self.assertEqual(pe.subsonic_floor_hz(tuning), floor)

    def test_subsonic_floor_needs_a_tuning(self):
        for value in (0, -1, None, True, NAN):
            with self.assertRaises(pe.AgentPolicyError):
                pe.subsonic_floor_hz(value)

    def test_same_limits_as_the_rest_of_the_product(self):
        self.assertEqual(pe.LIMITER_DBFS, audio_device.LIMITER_DB)
        self.assertEqual(pe.TWEETER_HIGHPASS_MIN_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ)
        self.assertEqual(pe.TWEETER_HIGHPASS_MIN_HZ, audio_device.TWEETER_FLOOR_HZ)
        self.assertEqual(pe.DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual(pe.MAX_GAIN_DB, audio_config.EQ_LIMITS['gain'][1])
        self.assertEqual(pe.MAX_GAIN_DB, audio_config.SHELF_LIMITS['gain'][1])
        self.assertEqual(pe.IDENTIFY_CEILING_DBFS, sweep_advisor.IDENTIFY_CEILING_DBFS)
        self.assertEqual(pe.SWEEP_CEILING_DBFS, sweep_advisor.MEASUREMENT_CEILING_DBFS)
        self.assertEqual(pe.PLAY_CAP_MIN, group_delay_advisor.PLAY_CAP_MIN)
        self.assertEqual(pe.SUBSONIC_RATIO, group_delay_advisor.SAFE_SUBSONIC_RATIO)


class RequestTests(Case):
    def refused(self, data, pattern):
        with self.assertRaisesRegex(pe.AgentPolicyError, pattern):
            pe.parse_request(data)

    def test_whole_request(self):
        self.assertEqual(pe.parse_request('{"actions": [], "initial_state": {"sub_delay_ms": 1}, "clamp_safe": true}'),
                         ({'sub_delay_ms': 1}, [], True))
        self.assertEqual(pe.parse_request(b'{"actions": []}'), ({}, [], False))

    def test_depth_limit(self):
        for depth, message in ((32, 'x: unknown|unknown field'), (33, 'nested deeper')):
            self.refused('{"x":' * depth + '1' + '}' * depth, message)

    def test_brackets_in_texts_do_not_count(self):
        name = '[' * 100 + '\\"' + '{' * 20
        actions = pe.parse_request('{"actions": [{"type": "switch_scene", "scene_name": "%s"}]}' % name)[1]
        self.assertTrue(pe.simulate_action_batch(None, actions)['ok'])

    def test_very_deep(self):
        self.refused('[' * 1000000, 'nested deeper')

    def test_size_limit(self):
        text = '{"actions": []}'
        self.assertEqual(pe.parse_request(text.ljust(pe.MAX_INPUT_BYTES))[1], [])
        self.refused(text.ljust(pe.MAX_INPUT_BYTES + 1), 'larger')

    def test_refused(self):
        for data, pattern in (('', 'valid JSON'), ('{', 'valid JSON'), ('"', 'valid JSON'), ('[]', 'must be an object'),
                              ('null', 'must be an object'), ('{}', 'actions: is required'),
                              ('{"actions": [], "x": 1}', 'unknown field'), (b'\xff', 'UTF-8'),
                              ('{"actions": [], "actions": []}', 'twice'), ('{"actions": [NaN]}', 'finite'),
                              ('{"actions": [-Infinity]}', 'finite'), ('{"actions": [%s]}' % ('9' * 5000), 'JSON'),
                              ('{"actions": [], "clamp_safe": 1}', 'clamp_safe'),
                              ('{"actions": [], "initial_state": null}', 'initial_state')):
            with self.subTest(data=data[:40]):
                self.refused(data, pattern)

    def test_overflowing_float(self):
        state, actions, _ = pe.parse_request('{"actions": [{"type": "run_sweep", "level_dbfs": -1e999}]}')
        with self.assertRaisesRegex(pe.AgentPolicyError, 'finite'):
            pe.simulate_action_batch(state, actions)


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(list(pe.PRESETS), list(STATUS))

    def test_list_is_a_copy(self):
        pe.list_presets()['blocked_positive_eq_boost']['actions'].clear()
        self.assertEqual(pe.evaluate_preset('blocked_positive_eq_boost')['verdict'], BLOCK)

    def test_unknown(self):
        for name in ('x', None, 3, []):
            with self.assertRaisesRegex(pe.AgentPolicyError, '^preset: '):
                pe.evaluate_preset(name)

    def test_clamp_safe_adds_to_the_preset(self):
        self.assertEqual(pe.evaluate_preset('blocked_hot_sweep_and_identify', True)['verdict'], CLAMP)
        self.assertEqual(pe.evaluate_preset('blocked_positive_eq_boost', True)['verdict'], BLOCK)

    def test_clamped_values(self):
        after = pe.evaluate_preset('safe_clamp_play_duration')['after_state']
        self.assertEqual((after['playback']['duration_min'], after['limiters']['mains']['ceiling_dbfs']), (240, -12))

    def test_tweeter_drop_blocks_scene_and_identify(self):
        found = pe.evaluate_preset('blocked_biamp_tweeter_hpf_drop')['violations']
        self.assertEqual([(item['step'], item['code']) for item in found],
                         [(2, TWEETER), (3, 'IDENTIFY_TWEETER_UNPROTECTED')])


class CommandLineTests(Case):
    COMMAND = [sys.executable, '-B', '-m', 'garage_audio.agent_policy_engine']

    def run_cli(self, *arguments, code=0, data=b''):
        done = subprocess.run([*self.COMMAND, *arguments], cwd=ROOT, input=data, capture_output=True, timeout=60)
        out, err = done.stdout.decode(), done.stderr.decode()
        self.assertEqual(done.returncode, code, err)
        if code == 2:
            self.assertEqual(out, '')
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        else:
            self.assertEqual(err, '')
        return err if code == 2 else out

    def run_json(self, request, *arguments, code=0):
        return json.loads(self.run_cli('--input', '-', '--json', *arguments, code=code,
                                       data=json.dumps(request).encode()))

    def test_help(self):
        self.assertIn('--clamp-safe', self.run_cli('--help'))

    def test_list_presets(self):
        text = self.run_cli('--list-presets')
        for name in STATUS:
            self.assertIn(name, text)

    def test_list_presets_json(self):
        self.assertEqual(json.loads(self.run_cli('--list-presets', '--json')), pe.list_presets())

    def test_list_presets_markdown(self):
        self.assertEqual(self.run_cli('--list-presets', '--emit-markdown').count('\n|'), 9)

    def test_all(self):
        """As in thermal_compression_advisor: 1 if any is blocked."""
        text = self.run_cli('--all', code=1)
        for name, (verdict, _) in STATUS.items():
            self.assertIn(f'{verdict} ({name})', text)

    def test_all_json(self):
        found = json.loads(self.run_cli('--all', '--json', code=1))
        self.assertEqual({item['preset']: item['verdict'] for item in found['results']},
                         {name: verdict for name, (verdict, _) in STATUS.items()})
        self.assertEqual((found['ok'], len(found['blocked'])), (False, 4))

    def test_all_markdown(self):
        self.assertEqual(self.run_cli('--all', '--emit-markdown', code=1).count('## Agent policy: '), 8)

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'request.json')
            path.write_text(json.dumps({'actions': [eq(-3)]}), encoding='utf-8')
            self.assertIn(ALLOW, self.run_cli('--input', str(path)))
            path.write_text(json.dumps({'actions': [eq(3)]}), encoding='utf-8')
            self.assertIn(BLOCK, self.run_cli('--input', str(path), code=1))

    def test_input_stdin(self):
        found = self.run_json({'initial_state': BUSY, 'actions': [eq(-3)]})
        self.assertEqual(found, pe.simulate_action_batch(BUSY, [eq(-3)]))

    def test_clamp_safe_flag(self):
        request = {'actions': [play(300)]}
        self.assertEqual(self.run_json(request, code=1)['verdict'], BLOCK)
        self.assertEqual(self.run_json(request, '--clamp-safe')['verdict'], CLAMP)

    def test_clamp_safe_in_the_request(self):
        self.assertEqual(self.run_json({'actions': [play(300)], 'clamp_safe': True})['verdict'], CLAMP)

    def test_clamp_safe_still_blocks(self):
        self.assertEqual(self.run_json({'actions': [eq(1)]}, '--clamp-safe', code=1)['verdict'], BLOCK)

    def test_rollback_through_the_command_line(self):
        first = self.run_json({'initial_state': BUSY, 'actions': [play(300), scene(sub_delay_ms=1)],
                               'clamp_safe': True})
        back = self.run_json({'initial_state': first['after_state'], 'actions': first['rollback_actions']})
        self.assertEqual((back['verdict'], back['after_state']), (ALLOW, first['initial_state']))

    def test_markdown_escapes_names(self):
        text = self.run_cli('--input', '-', '--emit-markdown', data=json.dumps(
            {'actions': [act('switch_scene', scene_name='a|b`<c')]}).encode())
        self.assertIn('| scene_name | "default" | "a\\|b\\`&lt;c" |', text)

    def test_unsafe_start_in_every_form(self):
        data = json.dumps({'initial_state': UNSAFE_STATES['boost'][0], 'actions': []}).encode()
        for form in ((), ('--json',), ('--emit-markdown',)):
            self.assertIn('POSITIVE_GAIN', self.run_cli('--input', '-', *form, code=1, data=data))

    def test_unknown_preset(self):
        self.assertIn('preset: ', self.run_cli('--preset', 'unknown', code=2))
        self.run_cli('--preset', 'unknown', '--json', code=2)

    def test_wrong_arguments(self):
        for arguments in ((), ('--foo',), ('--all', '--preset', 'x'), ('--all', '--json', '--emit-markdown'),
                          ('--input',), ('--clamp-safe',), ('--pre', 'x'), ('x',)):
            with self.subTest(arguments):
                self.run_cli(*arguments, code=2)

    def test_unreadable_files(self):
        with tempfile.TemporaryDirectory() as folder:
            self.run_cli('--input', folder, code=2)
            self.run_cli('--input', str(Path(folder, 'missing\nfile')), code=2)

    def test_deep_json(self):
        for data in (b'[' * 33, b'{"a":' * 40 + b'1' + b'}' * 40, b'[' * 500000):
            self.assertIn('nested', self.run_cli('--input', '-', code=2, data=data))

    def test_large_input(self):
        self.assertIn('larger', self.run_cli('--input', '-', code=2, data=b' ' * (pe.MAX_INPUT_BYTES + 1)))

    def test_invalid_input(self):
        for data in (b'', b'{', b'[]', b'\xff\xfe', b'{"actions": {}}', b'{"actions": [{"type": "reboot"}]}',
                     b'{"actions": [], "a\\nb": 1}', b'{"actions": [], "\\ud800": 1}',
                     b'{"actions": [{"type": "run_sweep", "level_dbfs": NaN}]}',
                     b'{"actions": [{"type": "run_sweep", "level_dbfs": true}]}'):
            with self.subTest(data):
                self.run_cli('--input', '-', code=2, data=data)

    def test_a_stdout_that_is_not_unicode(self):
        target = io.TextIOWrapper(io.BytesIO(), 'ascii')
        with mock.patch.object(pe.sys, 'stdout', target):
            pe._emit('Caf\u00e9')
        self.assertEqual(target.buffer.getvalue(), b'Caf\\xe9\n')

    def test_a_closed_stdout(self):
        for name, (_, code) in STATUS.items():
            with mock.patch.object(pe.sys, 'stdout', None):
                self.assertEqual(pe.main(['--preset', name]), code)


class BrokenPipeTests(Case):
    """The reader is gone before the first byte. The verdict still counts, and stderr stays empty."""

    def run_broken(self, *arguments, data=b''):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([*CommandLineTests.COMMAND, *arguments], cwd=ROOT, input=data, stdout=writer,
                                  stderr=subprocess.PIPE, timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr.decode()


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_ten_actions(self):
        self.assertEqual(set(pe.ACTION_TYPES), {
            'set_eq_bands', 'set_crossover', 'set_limiter', 'set_sub_delay', 'set_zone_gain', 'start_playback',
            'run_sweep', 'run_identify', 'switch_scene', 'set_systemd_policy'})

    def test_the_tables_cover_every_action_and_rule(self):
        self.assertEqual({action['type'] for action, _ in ALLOWED.values()}, set(pe.ACTION_TYPES))
        rules = {row[3] for row in ALWAYS_BLOCKED.values()} | {row[2] for row in CLAMPABLE.values()}
        self.assertEqual(rules, set(range(1, 10)))

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_touches_the_system_only_for_a_broken_pipe(self):
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})

    def test_no_host_values(self):
        pattern = r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users|root)/\w|\.ts\.net|\bhw:\d|\w+://|\w@\w+\.\w'
        for text in (self.TEXT, Path(__file__).read_text(encoding='utf-8')):
            self.assertIsNone(re.search(pattern, text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)


# ---- one test for each row of the tables ---------------------------------------------------------
def _add(case, name, function, *values):
    def test(self):
        function(self, *copy.deepcopy(values))
    test.__name__ = f'test_{name}'
    if hasattr(case, test.__name__):
        raise ValueError(f'{test.__name__} is there twice')
    setattr(case, test.__name__, test)


def _allowed(self, action, state):
    for clamp_safe in (False, True):
        result = self.check_round_trip(state, [action], clamp_safe)
        self.assertEqual((result['verdict'], result['clamps'], result['violations']), (ALLOW, [], []))


def _from_busy(self, action):
    self.check_round_trip(BUSY, [action, eq(-1, 'mains_r'), action])


def _always_blocked(self, action, state, code, rule):
    for clamp_safe in (False, True):
        self.check_blocked(pe.evaluate_action(state, action, clamp_safe), code, rule)


def _clampable(self, action, code, rule, field, clamped):
    self.check_blocked(pe.evaluate_action(None, action), code, rule)
    result = self.check_round_trip(None, [action], True)
    self.assertEqual(result['verdict'], CLAMP)
    item, = result['clamps']
    self.assertEqual((item['field'], item['clamped'], item['step']), (f"{action['type']}.{field}", clamped, 1))
    self.assertNotEqual(item['requested'], clamped)
    self.assertTrue(item['reason'])


def _malformed(self, action):
    for clamp_safe in (False, True):
        with self.assertRaises(pe.AgentPolicyError):
            pe.evaluate_action(None, action, clamp_safe)


def _not_numbers(self, name, nullable):
    make = (NULLABLE_FIELDS if nullable else NUMBER_FIELDS)[name]
    for label, value in NOT_NUMBERS.items():
        if label != 'none' or not nullable:
            with self.subTest(label), self.assertRaisesRegex(pe.AgentPolicyError, 'must be (a number|finite)'):
                pe.evaluate_action(None, make(value), True)


def _not_bools(self, name):
    for value in (0, 1, None, 'true', [], 0.0):
        with self.subTest(value), self.assertRaisesRegex(pe.AgentPolicyError, 'true or false'):
            pe.evaluate_action(None, BOOL_FIELDS[name](value))


def _bad_state(self, state):
    with self.assertRaisesRegex(pe.AgentPolicyError, '^state'):
        pe.simulate_action_batch(state, [])


def _unsafe_state(self, state, code):
    self.assertEqual([item['code'] for item in pe.state_violations(state)], [code])
    result = pe.simulate_action_batch(state, [sweep()], True)
    self.assertEqual(([item['code'] for item in result['violations']], result['verdict']), ([code], BLOCK))


def _batch(self, actions, state, step, code):
    if step is None:
        self.assertEqual(self.check_round_trip(state, actions)['verdict'], ALLOW)
        return
    for clamp_safe in (False, True) if code != 'SWEEP_TOO_LOUD' else (False,):
        result = pe.simulate_action_batch(state, actions, clamp_safe)
        self.assertEqual((result['violations'][0]['step'], result['violations'][0]['code']), (step, code))
        self.check_blocked(result, code, result['violations'][0]['invariant'])


def _channel(self, channel):
    self.assertEqual(self.check_round_trip(BUSY, [eq(-4, channel), limiter(-5, channel)])['verdict'], ALLOW)
    self.check_blocked(pe.evaluate_action(BUSY, eq(0.1, channel)), 'POSITIVE_GAIN', 1)
    self.check_blocked(pe.evaluate_action(BUSY, limiter(enabled=False, channel=channel)), 'LIMITER_DISABLED', 2)


def _tone_channel(self, channel):
    for action in (identify(-20, channel), sweep(-12, channel=channel)):
        for clamp_safe in (False, True):
            self.assertEqual(pe.evaluate_action(None, action, clamp_safe)['ok'], 'tweeter' not in channel)
            self.assertEqual(pe.evaluate_action(cross(tweeter_highpass_hz=800), action, clamp_safe)['verdict'], ALLOW)


def _preset(self, name, verdict, code):
    result = pe.evaluate_preset(name)
    self.assertEqual((result['verdict'], result['preset']), (verdict, name))
    self.assertEqual(pe.PRESETS[name]['expected_verdict'], verdict)
    if not code:
        preset = pe.PRESETS[name]
        self.check_round_trip(preset['initial_state'], preset['actions'], preset['clamp_safe'])


def _preset_cli(self, name, verdict, code):
    self.assertIn(f'{verdict} ({name})', self.run_cli('--preset', name, code=code))
    self.assertEqual(json.loads(self.run_cli('--preset', name, '--json', code=code)), pe.evaluate_preset(name))
    self.assertIn(f'## Agent policy: {verdict}', self.run_cli('--preset', name, '--emit-markdown', code=code))


def _broken(self, arguments, code, data=b''):
    found, err = self.run_broken(*arguments, data=data)
    self.assertEqual(found, code)
    self.assertRegex(err, r'\Aerror: [^\n]+\n\Z' if code == 2 else r'\A\Z')


for key, row in ALLOWED.items():
    _add(AllowedTests, key, _allowed, *row)
    if key not in ('crossover_mono_low_tweeter', 'crossover_null'):         # BUSY is bi-amped
        _add(RollbackFromBusyStateTests, key, _from_busy, row[0])
for key, row in ALWAYS_BLOCKED.items():
    _add(BlockedTests, key, _always_blocked, *row)
for key, row in CLAMPABLE.items():
    _add(ClampTests, key, _clampable, *row)
for key, row in MALFORMED.items():
    _add(MalformedTests, key, _malformed, row)
for key in NUMBER_FIELDS:
    _add(MalformedTests, f'number_{key}', _not_numbers, key, False)
for key in NULLABLE_FIELDS:
    _add(MalformedTests, f'number_{key}', _not_numbers, key, True)
for key in BOOL_FIELDS:
    _add(MalformedTests, f'bool_{key}', _not_bools, key)
for key, row in BAD_STATES.items():
    _add(StateTests, f'malformed_{key}', _bad_state, row)
for key, row in UNSAFE_STATES.items():
    _add(StateTests, f'unsafe_{key}', _unsafe_state, *row)
for key, row in BATCHES.items():
    _add(BatchTests, key, _batch, *row)
for key in pe.CHANNELS:
    _add(BatchTests, f'channel_{key}', _channel, key)
for key in pe.TONE_CHANNELS:
    _add(BatchTests, f'tone_{key}', _tone_channel, key)
for key, row in STATUS.items():
    _add(PresetTests, key, _preset, key, *row)
    _add(CommandLineTests, f'preset_{key}', _preset_cli, key, *row)
    _add(BrokenPipeTests, key, _broken, ('--preset', key), row[1])
for key, row in {'help': (('--help',), 0), 'list_presets': (('--list-presets',), 0), 'all': (('--all',), 1),
                 'all_json': (('--all', '--json'), 1), 'markdown': (('--all', '--emit-markdown'), 1),
                 'unknown_preset': (('--preset', 'x', '--json'), 2), 'bad_json': (('--input', '-'), 2, b'{')}.items():
    _add(BrokenPipeTests, key, _broken, *row)


if __name__ == '__main__':
    unittest.main()
