#!/usr/bin/env python3
"""Verify the channel map of a multichannel USB DAC and the CamillaDSP routing behind it before anything is wired.

Read-only and standard library only: nothing uses the network, plays sound, writes a file or applies a setting.

  python3 examples/dac-routing/verify_dac_routing.py
  python3 examples/dac-routing/verify_dac_routing.py --list-presets
  python3 examples/dac-routing/verify_dac_routing.py --all
  python3 examples/dac-routing/verify_dac_routing.py --preset active-biamp-2-1-on-8-out --tweeter-hpf-hz 2500 --json
  python3 examples/dac-routing/verify_dac_routing.py --preset garage-2-1-on-4-out --emit-yaml
  python3 examples/dac-routing/verify_dac_routing.py --plan-file my-routing.json

Channels are numbered from 0, as in CamillaDSP and ALSA. The jacks of an interface are usually numbered from 1, so
every output is shown as "2 (jack 3)". Check the numbering of your interface: some put S/PDIF or headphones in between.

A routing plan is a JSON object. "plan" in the --json output of a preset is a complete one to start from:
  capture_channels    1 to 64
  dac_outputs         1 to 64
  play_cap_minutes    the longest time that the system plays without a break
  session_minutes     optional: how long you want to listen
  unused_outputs      optional: DAC channels that are left open on purpose, so that they are no warning
  outputs             a list with one object for each output:
    dac_channel       from 0
    role              main_left, main_right, woofer_left, woofer_right, tweeter_left, tweeter_right, subwoofer or zone
    sources           [{"capture": 0, "gain_db": -6.02}, ...]
    label, jack_label optional: short names, for example "Bench left" and "OUT 3"
    filters           optional: [{"type": "highpass", "freq_hz": 2000, "order": 4, "family": "linkwitz_riley"}, ...]
                      type: highpass, lowpass (order 1 to 8, family linkwitz_riley or butterworth), or
                      peaking, lowshelf, highshelf (gain_db and q)
    trim_db           optional, default 0
    delay_ms          optional, default 0
    limiter_dbfs      its limiter; one without it, or with null, is a FAIL
    ported            optional: true for a subwoofer with a port
    port_tuning_hz    optional: the tuning of that port
An unknown key or role is refused, as a mistyped one could switch a check off.

FAIL:
  DAC_RANGE, DAC_COLLISION         a DAC channel that does not exist, or that two outputs use
  CAPTURE_RANGE, NO_SOURCE         a capture channel that does not exist, or an output without a source
  TWEETER_HPF                      a tweeter without a high-pass at 800 Hz or above
  SUB_SUM                          a subwoofer with two or more sources and one of them above -6 dB: the same bass in
                                   L and R adds up to 6 dB more than one of them
  SUB_LOWPASS, SUBSONIC_HPF        a subwoofer without a low-pass; a ported one without a subsonic high-pass, or with
                                   one below 0.65 times the port tuning
  LIMITER                          no limiter, or one outside -12 to -0.1 dBFS
  GAIN_BOOST, DELAY_NEGATIVE       any gain above 0 dB, any delay below 0 ms
  DELAY_CAP                        a delay above 20 ms, the most that a stored configuration accepts
  PLAY_CAP                         a play cap above 240 minutes
  DSP_LINTER                       the cross-check below fails where the checks above do not
WARN:
  UNUSED_OUTPUTS                   DAC outputs without a route that the plan does not declare as unused
  UNUSED_DECLARATION               a channel declared as unused that is in use or does not exist
  LIMITER_HOT                      a limiter above -1 dBFS leaves little room for peaks between the samples
  SESSION                          a session longer than the play cap
  PORT_TUNING                      a ported subwoofer without its tuning, so the corner cannot be judged
  DUPLICATE_SOURCE                 one capture channel twice in the same output
  PASSBAND                         a high-pass at or above the low-pass of the same output
  WOOFER_LOWPASS                   a woofer without a low-pass next to tweeters

Cross-check: the plan is also turned into a CamillaDSP configuration in memory, and garage_audio.dsp_linter judges it.
It calculates the level of every chain, so it finds what single gains do not show, such as an L+R sum of a zone at
0 dB. Its verdict counts: a FAIL there is a FAIL here. Two details:
  * two legs at exactly -6 dB add up to +0.02 dB, which this script allows. Only then the linter gets that as its limit;
  * the linter takes one port tuning, so it gets the lowest one. SUBSONIC_HPF judges each subwoofer by its own.

--emit-yaml prints only that configuration, without devices. In CamillaDSP a limiter is a filter and not a processor, so
the limiters are under "filters", last in each chain, and "processors" is empty. The gain of a source is called "gain"
there, in dB. A plan that fails is printed with a comment that says so, but one with a gain above 0 dB is not printed at
all: the snippet is always cut-only.

Options for single values change the plan of --preset or --plan-file, or of the default preset. They need an output to
which they apply. --tweeter-hpf-hz and --subsonic-hpf-hz also add a high-pass that is missing.

The presets are ILLUSTRATIVE examples and not measurements. Replace their values with those of your drivers.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr and nothing on
stdout, also with --json. --list-presets exits with 0.
"""
import argparse
import copy
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))    # so that it also runs from another directory
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402
from garage_audio.crossover_advisor import MAX_STORED_DELAY_MS, TWEETER_HPF_FLOOR_HZ  # noqa: E402
from garage_audio.target_curves import TargetCurveError, read_json_file  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 108
STATUSES = ('PASS', 'WARN', 'FAIL')
SUB_LEG_MAX_DB = -6.0
LIMITER_RANGE_DBFS = (-12.0, -0.1)
LIMITER_HOT_DBFS = -1.0
MAX_DELAY_MS = MAX_STORED_DELAY_MS      # 20 ms, audio_config.ALIGNMENT_LIMITS['delay_ms']
PLAY_CAP_MAX_MIN = 240.0
SAMPLE_RATE_HZ = 48000
SUM_ALLOWANCE_DB = 20 * math.log10(2) + SUB_LEG_MAX_DB          # what two legs at exactly -6 dB leave: 0.02 dB

TWEETERS = ('tweeter_left', 'tweeter_right')
WOOFERS = ('woofer_left', 'woofer_right')
ROLES = ('main_left', 'main_right', *WOOFERS, *TWEETERS, 'subwoofer', 'zone')
PASSES, EQS = ('highpass', 'lowpass'), ('peaking', 'lowshelf', 'highshelf')
FAMILIES = {'linkwitz_riley': 'LinkwitzRiley', 'butterworth': 'Butterworth'}

# Limits of what is a usable number at all. What is safe is decided by the checks.
CHANNELS = (1, dsp_linter.MAX_CHANNELS)
INDEX, GAIN_DB, DELAY_MS = (-10_000, 10_000), (-150.0, 150.0), (-10_000.0, 10_000.0)
FREQ_HZ, Q, ORDER, MINUTES = (1.0, 20_000.0), (0.1, 20.0), (1, 8), (1.0, 100_000.0)
MAX_NAME = 40

ILLUSTRATIVE_NOTE = 'The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own drivers.'
SAFETY_NOTE = ('Nothing was played or applied. Before a tweeter is connected, check every jack at a low level with a '
               'speaker that can take it.')


class RoutingPlanError(ValueError):
    """A plan that is no usable input, as opposed to one that is unsafe."""


# ---- presets -------------------------------------------------------------------------------------
def _pass(kind, freq_hz, family='linkwitz_riley'):
    return {'type': kind, 'freq_hz': float(freq_hz), 'order': 4, 'family': family}


def _output(dac_channel, role, captures, *filters, gain_db=0.0, limiter_dbfs=-1.0, **more):
    return {'dac_channel': dac_channel, 'role': role,
            'sources': [{'capture': capture, 'gain_db': gain_db} for capture in captures],
            'filters': list(filters), 'limiter_dbfs': limiter_dbfs, **more}


def _mains(*filters, **more):
    return [_output(0, 'main_left', [0], *filters, **more), _output(1, 'main_right', [1], *filters, **more)]


def _biamp(tweeter_filters, crossover_hz=2000):
    woofer = _pass('highpass', 80), _pass('lowpass', crossover_hz)
    return [_output(0, 'woofer_left', [0], *woofer, delay_ms=0.1),
            _output(1, 'woofer_right', [1], *woofer, delay_ms=0.1),
            _output(2, 'tweeter_left', [0], *tweeter_filters, trim_db=-4.0),
            _output(3, 'tweeter_right', [1], *tweeter_filters, trim_db=-4.0)]


def _sub(dac_channel, *, gain_db=-6.02, subsonic_hz=None, **more):
    subsonic = [_pass('highpass', subsonic_hz, 'butterworth')] if subsonic_hz else []
    return _output(dac_channel, 'subwoofer', [0, 1], *subsonic, _pass('lowpass', 80), gain_db=gain_db, **more)


def _plan(dac_outputs, outputs, unused=(), play_cap_minutes=180.0, **more):
    return {'capture_channels': 2, 'dac_outputs': dac_outputs, 'play_cap_minutes': play_cap_minutes, **more,
            'unused_outputs': list(unused), 'outputs': outputs}


_HIGH = _pass('highpass', 80)
_TWEETER = [_pass('highpass', 2000)]
_PORTED = {'subsonic_hz': 28.0, 'ported': True, 'port_tuning_hz': 30.0}
_ZONES = [_output(2 * zone + side, 'zone', [side], label=f"{name} {'LR'[side]}", trim_db=trim, delay_ms=delay)
          for zone, (name, trim, delay) in enumerate((('Bench', 0.0, 0.0), ('Lift', -2.0, 6.0), ('Lathe', -3.0, 9.0),
                                                      ('Door', -6.0, 12.0)))
          for side in (0, 1)]

DEFAULT_PRESET = 'garage-2-1-on-4-out'
# Name: (expected status, description, plan). ILLUSTRATIVE values, not measurements.
PRESETS = {
    'stereo-2-0-on-2-out': (
        'PASS', 'Two full-range speakers on a class-compliant 2-out USB DAC.', _plan(2, _mains())),
    'garage-2-1-on-4-out': (
        'PASS', 'Two speakers and a sealed subwoofer on a 4-out USB interface; the fourth output stays open.',
        _plan(4, [*_mains(_HIGH, delay_ms=2.5), _sub(2)], [3])),
    'garage-2-1-on-8-out': (
        'PASS', 'Two speakers and a ported subwoofer on an 8-out USB interface; five outputs stay open.',
        _plan(8, [*_mains(_HIGH, delay_ms=1.5), _sub(2, **_PORTED)], range(3, 8))),
    'active-biamp-2-1-on-6-out': (
        'PASS', 'Active two-way speakers and a sealed subwoofer on a 6-out USB interface.',
        _plan(6, [*_biamp(_TWEETER), _sub(4)], [5])),
    'active-biamp-2-1-on-8-out': (
        'PASS', 'Active two-way speakers and a ported subwoofer on an 8-out USB interface.',
        _plan(8, [*_biamp(_TWEETER), _sub(4, **_PORTED)], [5, 6, 7])),
    'dual-sub-2-2-on-4-out': (
        'PASS', 'Two speakers and two sealed subwoofers with their own delays; every output is used.',
        _plan(4, [*_mains(_HIGH, delay_ms=4.0), _sub(2, label='sub front'),
                  _sub(3, label='sub rear', delay_ms=3.2, trim_db=-1.5)])),
    'four-zone-workshop-on-8-out': (
        'PASS', 'Four stereo zones with their own trims and delays on an 8-out USB interface.', _plan(8, _ZONES)),
    'long-session-limiter-near-cap': (
        'WARN', 'A 300-minute session over a play cap of 240 minutes, with limiters at only -0.5 dBFS.',
        _plan(4, [*_mains(_HIGH, limiter_dbfs=-0.5), _sub(2, limiter_dbfs=-0.5)], [3], 240.0, session_minutes=300.0)),
    'undeclared-spare-outputs': (
        'WARN', 'A 2.1 system on an 8-out USB interface that does not say that five outputs stay open.',
        _plan(8, [*_mains(_HIGH), _sub(2)])),
    'hot-sub-mono-sum-0db': (
        'FAIL', 'A subwoofer that gets L and R at 0 dB each, so that bass is up to 6 dB too loud.',
        _plan(4, [*_mains(_HIGH), _sub(2, gain_db=0.0)], [3])),
    'bare-biamp-tweeter-no-hpf': (
        'FAIL', 'Tweeters directly on the amplifier without any high-pass.',
        _plan(6, [*_biamp([]), _sub(4)], [5])),
    'biamp-tweeter-hpf-600hz': (
        'FAIL', 'Tweeters with a high-pass at 600 Hz, below the floor of 800 Hz.',
        _plan(6, [*_biamp([_pass('highpass', 600)], 600), _sub(4)], [5])),
    'ported-sub-missing-subsonic': (
        'FAIL', 'A ported subwoofer without a subsonic high-pass.',
        _plan(4, [*_mains(_HIGH), _sub(2, ported=True, port_tuning_hz=30.0)], [3])),
    'dac-channel-out-of-range': (
        'FAIL', 'A subwoofer on channel 4 of a 4-out interface: the number of the jack, not the channel.',
        _plan(4, [*_mains(_HIGH), _sub(4)], [2, 3])),
    'duplicate-output-collision': (
        'FAIL', 'A subwoofer on the DAC channel of the right speaker.',
        _plan(4, [*_mains(_HIGH), _sub(1)], [2, 3])),
}


def preset_plan(name):
    """A copy of the plan of a preset that can be changed."""
    return copy.deepcopy(PRESETS[name][2])


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits, whole=False):
    low, high = limits
    allowed = (int,) if whole else (int, float)
    if type(value) not in allowed or not low <= value <= high:              # a NaN fails every comparison
        kind = 'whole' if whole else 'finite'
        raise RoutingPlanError(f'{field}: must be a {kind} number from {low:g} to {high:g}')
    return value if whole else float(value) + 0.0                           # no -0.0


def _name(value, field):
    if not isinstance(value, str) or not re.fullmatch(rf'[ -~]{{1,{MAX_NAME}}}', value) or not value.strip():
        raise RoutingPlanError(f'{field}: must be 1 to {MAX_NAME} printable ASCII characters')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise RoutingPlanError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, required, optional=()):
    if not isinstance(value, dict):
        raise RoutingPlanError(f'{field}: must be an object')
    for key in required:
        if key not in value:
            raise RoutingPlanError(f'{field}: {key} is missing')
    for key in value:
        if key not in required and key not in optional:
            raise RoutingPlanError(f'{field}: unknown key {str(key)[:MAX_NAME]!r}')
    return value


def _list(value, field, limits=(0, 64)):
    if not isinstance(value, (list, tuple)) or not limits[0] <= len(value) <= limits[1]:
        raise RoutingPlanError(f'{field}: must be a list of {limits[0]} to {limits[1]} entries')
    return value


def _checked_filter(item, field):
    if not isinstance(item, dict) or 'type' not in item:
        raise RoutingPlanError(f'{field}: must be an object with a type')
    kind = _choice(item['type'], f'{field}.type', PASSES + EQS)
    if kind in EQS:
        _object(item, field, ('type', 'freq_hz', 'gain_db'), ('q',))
        return {'type': kind, 'freq_hz': _number(item['freq_hz'], f'{field}.freq_hz', FREQ_HZ),
                'gain_db': _number(item['gain_db'], f'{field}.gain_db', GAIN_DB),
                'q': _number(item.get('q', 0.707), f'{field}.q', Q)}
    _object(item, field, ('type', 'freq_hz'), ('order', 'family'))
    result = {'type': kind, 'freq_hz': _number(item['freq_hz'], f'{field}.freq_hz', FREQ_HZ),
              'order': _number(item.get('order', 4), f'{field}.order', ORDER, whole=True),
              'family': _choice(item.get('family', 'linkwitz_riley'), f'{field}.family', tuple(FAMILIES))}
    if result['family'] == 'linkwitz_riley' and result['order'] % 2:
        raise RoutingPlanError(f'{field}.order: must be even for linkwitz_riley')
    return result


def _checked_output(item, field):
    _object(item, field, ('dac_channel', 'role', 'sources'),
            ('label', 'jack_label', 'filters', 'trim_db', 'delay_ms', 'limiter_dbfs', 'ported', 'port_tuning_hz'))
    role = _choice(item['role'], f'{field}.role', ROLES)
    sources = []
    for index, source in enumerate(_list(item['sources'], f'{field}.sources')):
        name = f'{field}.sources[{index}]'
        _object(source, name, ('capture', 'gain_db'))
        sources.append({'capture': _number(source['capture'], f'{name}.capture', INDEX, whole=True),
                        'gain_db': _number(source['gain_db'], f'{name}.gain_db', GAIN_DB)})
    ported, tuning, limiter = item.get('ported', False), item.get('port_tuning_hz'), item.get('limiter_dbfs')
    if type(ported) is not bool:
        raise RoutingPlanError(f'{field}.ported: must be true or false')
    if (ported or tuning is not None) and role != 'subwoofer':
        raise RoutingPlanError(f'{field}: ported and port_tuning_hz are only for a subwoofer')
    if tuning is not None and not ported:
        raise RoutingPlanError(f'{field}: port_tuning_hz needs "ported": true')
    jack_label = item.get('jack_label')
    return {
        'dac_channel': _number(item['dac_channel'], f'{field}.dac_channel', INDEX, whole=True), 'role': role,
        'label': _name(item.get('label', role), f'{field}.label'),
        'jack_label': None if jack_label is None else _name(jack_label, f'{field}.jack_label'), 'sources': sources,
        'filters': [_checked_filter(value, f'{field}.filters[{index}]')
                    for index, value in enumerate(_list(item.get('filters', []), f'{field}.filters', (0, 32)))],
        'trim_db': _number(item.get('trim_db', 0.0), f'{field}.trim_db', GAIN_DB),
        'delay_ms': _number(item.get('delay_ms', 0.0), f'{field}.delay_ms', DELAY_MS),
        'limiter_dbfs': None if limiter is None else _number(limiter, f'{field}.limiter_dbfs', GAIN_DB),
        'ported': ported,
        'port_tuning_hz': (None if tuning is None
                           else _number(tuning, f'{field}.port_tuning_hz', dsp_linter.PORT_TUNING_HZ))}


def checked_plan(plan):
    """A complete copy of a plan with every default filled in, or RoutingPlanError."""
    _object(plan, 'plan', ('capture_channels', 'dac_outputs', 'play_cap_minutes', 'outputs'),
            ('session_minutes', 'unused_outputs'))
    session = plan.get('session_minutes')
    return {
        'capture_channels': _number(plan['capture_channels'], 'capture_channels', CHANNELS, whole=True),
        'dac_outputs': _number(plan['dac_outputs'], 'dac_outputs', CHANNELS, whole=True),
        'play_cap_minutes': _number(plan['play_cap_minutes'], 'play_cap_minutes', MINUTES),
        'session_minutes': None if session is None else _number(session, 'session_minutes', MINUTES),
        'unused_outputs': sorted({_number(value, f'unused_outputs[{index}]', INDEX, whole=True) for index, value
                                  in enumerate(_list(plan.get('unused_outputs', []), 'unused_outputs'))}),
        'outputs': [_checked_output(item, f'outputs[{index}]')
                    for index, item in enumerate(_list(plan['outputs'], 'outputs', (1, 64)))]}


# ---- overrides -----------------------------------------------------------------------------------
def _set_corner(output, freq_hz, kind, family):
    """Give an output exactly one pass filter of this kind: the first one with a new corner, or a new one."""
    first = next((item for item in output['filters'] if item['type'] == kind), _pass(kind, freq_hz, family))
    rest = [item for item in output['filters'] if item['type'] != kind]
    output['filters'] = [{**first, 'freq_hz': freq_hz}, *rest]


def _set_sub_sum(output, gain_db):
    for source in output['sources']:
        source['gain_db'] = gain_db


# Option: (what it needs, which outputs it changes, how it changes one)
OUTPUT_OVERRIDES = {
    'limiter_dbfs': ('an output', lambda item: True, lambda item, value: item.update(limiter_dbfs=value)),
    'tweeter_hpf_hz': ('a tweeter', lambda item: item['role'] in TWEETERS,
                       lambda item, value: _set_corner(item, value, 'highpass', 'linkwitz_riley')),
    'sub_sum_gain_db': ('a subwoofer with two or more sources',
                        lambda item: item['role'] == 'subwoofer' and len(item['sources']) > 1, _set_sub_sum),
    'sub_lowpass_hz': ('a subwoofer', lambda item: item['role'] == 'subwoofer',
                       lambda item, value: _set_corner(item, value, 'lowpass', 'linkwitz_riley')),
    'subsonic_hpf_hz': ('a ported subwoofer', lambda item: item['ported'],
                        lambda item, value: _set_corner(item, value, 'highpass', 'butterworth')),
    'sub_delay_ms': ('a subwoofer', lambda item: item['role'] == 'subwoofer',
                     lambda item, value: item.update(delay_ms=value))}


def apply_overrides(plan, overrides):
    """A checked copy of the plan with other values. The names are those of the options."""
    plan = checked_plan(plan)
    for name, value in overrides.items():
        if name not in OUTPUT_OVERRIDES:
            plan[name] = value
            if name == 'dac_outputs' and type(value) is int:    # a smaller interface has no such outputs to leave open
                plan['unused_outputs'] = [index for index in plan['unused_outputs'] if index < value]
            continue
        needs, applies, change = OUTPUT_OVERRIDES[name]
        chosen = [item for item in plan['outputs'] if applies(item)]
        if not chosen:
            raise RoutingPlanError(f'{option(name)}: the plan does not have {needs}')
        for item in chosen:
            change(item, value)
    return checked_plan(plan)


# ---- checks --------------------------------------------------------------------------------------
def _plain(value):
    return f'{value:.10g}'


def _corners(output, kind):
    return [item['freq_hz'] for item in output['filters'] if item['type'] == kind]


class _Findings(list):
    def add(self, severity, code, output_index, output, message, advice):
        channel = None if output is None else output['dac_channel']
        self.append({'severity': severity, 'code': code, 'output_index': output_index, 'dac_channel': channel,
                     'jack': None if channel is None else channel + 1, 'label': output and output['label'],
                     'message': message, 'advice': advice})


def _gains(output):
    """(what it is, dB) of every gain on the way to an output."""
    yield from ((f"source {item['capture']}", item['gain_db']) for item in output['sources'])
    yield 'trim', output['trim_db']
    yield from ((f"{item['type']} at {_plain(item['freq_hz'])} Hz", item['gain_db'])
                for item in output['filters'] if 'gain_db' in item)


def _check_routing(plan, found):
    count, inputs, users = plan['dac_outputs'], plan['capture_channels'], {}
    for index, output in enumerate(plan['outputs']):
        channel, captures = output['dac_channel'], [source['capture'] for source in output['sources']]
        users.setdefault(channel, []).append(output['label'])
        if not 0 <= channel < count:
            found.add('fail', 'DAC_RANGE', index, output,
                      f'DAC channel {channel} does not exist; {count} outputs are channels 0 to {count - 1}.',
                      'Count from 0: the channel is the number of the jack less 1.')
        elif len(users[channel]) > 1:
            found.add('fail', 'DAC_COLLISION', index, output,
                      f'DAC channel {channel} (jack {channel + 1}) is already used by {users[channel][0]}.',
                      'Give every output a DAC channel of its own.')
        if not captures:
            found.add('fail', 'NO_SOURCE', index, output, 'It has no source.',
                      'Route a capture channel to it, or remove it and list the channel in unused_outputs.')
        for capture in sorted({item for item in captures if not 0 <= item < inputs}):
            found.add('fail', 'CAPTURE_RANGE', index, output,
                      f'Capture channel {capture} does not exist; {inputs} channels are 0 to {inputs - 1}.',
                      'Use 0 for left and 1 for right of a stereo capture device.')
        for capture in sorted({item for item in captures if captures.count(item) > 1}):
            found.add('warn', 'DUPLICATE_SOURCE', index, output, f'Capture channel {capture} is in it more than once.',
                      'Use each capture channel once; a mono sum needs L and R.')
    declared = set(plan['unused_outputs'])
    if unused := [channel for channel in range(count) if channel not in users and channel not in declared]:
        listed = ', '.join(f'{channel} (jack {channel + 1})' for channel in unused)
        found.add('warn', 'UNUSED_OUTPUTS', None, None, f'DAC outputs without a route: {listed}.',
                  'If they stay open on purpose, list them in unused_outputs and leave their jacks unconnected.')
    if wrong := sorted(channel for channel in declared if channel in users or not 0 <= channel < count):
        found.add('warn', 'UNUSED_DECLARATION', None, None,
                  f"Declared as unused, but in use or not there: {', '.join(map(str, wrong))}.",
                  'Correct unused_outputs, or the route.')


def _check_drivers(plan, found):
    biamp = any(output['role'] in TWEETERS for output in plan['outputs'])
    for index, output in enumerate(plan['outputs']):
        role, high, low = output['role'], _corners(output, 'highpass'), _corners(output, 'lowpass')
        if role in TWEETERS and max(high, default=0.0) < TWEETER_HPF_FLOOR_HZ:
            state = f'a high-pass at only {_plain(max(high))} Hz' if high else 'no high-pass'
            found.add('fail', 'TWEETER_HPF', index, output,
                      f'This tweeter has {state}; at least {TWEETER_HPF_FLOOR_HZ:g} Hz is needed.',
                      'Do not connect it. Add the high-pass that its data sheet asks for, and a series capacitor.')
        if role in WOOFERS and biamp and not low:
            found.add('warn', 'WOOFER_LOWPASS', index, output, 'This woofer of a bi-amped speaker has no low-pass.',
                      'Give it a low-pass at the crossover to the tweeter.')
        if role == 'subwoofer':
            _check_sub(index, output, high, low, found)
        if high and low and max(high) >= min(low):
            found.add('warn', 'PASSBAND', index, output,
                      f'The high-pass at {_plain(max(high))} Hz is not below the low-pass at {_plain(min(low))} Hz.',
                      'Leave a band between them; as it is, the output is nearly silent.')


def _check_sub(index, output, high, low, found):
    loudest = max((source['gain_db'] for source in output['sources']), default=0.0)
    if len(output['sources']) > 1 and loudest > SUB_LEG_MAX_DB:
        found.add('fail', 'SUB_SUM', index, output,
                  f'This mono sum has a source at {_plain(loudest)} dB; at most {SUB_LEG_MAX_DB:g} dB each is safe.',
                  'Set every source to -6.02 dB: the same bass in L and R adds up to 6 dB more than one of them.')
    if not low:
        found.add('fail', 'SUB_LOWPASS', index, output, 'This subwoofer has no low-pass.',
                  'Add a low-pass at the crossover to the speakers, often 80 Hz.')
    if not output['ported']:
        return
    tuning = output['port_tuning_hz']
    floor = None if tuning is None else dsp_linter.SUBSONIC_SHARE * tuning
    advice = 'Add a high-pass slightly below the port tuning: below it, the air in the port no longer holds the cone.'
    if not high:
        found.add('fail', 'SUBSONIC_HPF', index, output, 'This ported subwoofer has no subsonic high-pass.', advice)
    elif floor is not None and max(high) < floor:
        found.add('fail', 'SUBSONIC_HPF', index, output,
                  f'The subsonic high-pass at {_plain(max(high))} Hz is below {_plain(floor)} Hz, '
                  f'{dsp_linter.SUBSONIC_SHARE:g} times the port tuning of {_plain(tuning)} Hz.', advice)
    if tuning is None:
        found.add('warn', 'PORT_TUNING', index, output,
                  'The port tuning is not given, so the corner of the subsonic high-pass was not judged.',
                  'Give port_tuning_hz.')


def _check_bounds(plan, found):
    low, high = LIMITER_RANGE_DBFS
    for index, output in enumerate(plan['outputs']):
        limiter = output['limiter_dbfs']
        if limiter is None or not low <= limiter <= high:
            state = 'It has no limiter' if limiter is None else f'Its limiter is at {_plain(limiter)} dBFS'
            found.add('fail', 'LIMITER', index, output, f'{state}; it must be from {low:g} to {high:g} dBFS.',
                      'End every chain with a limiter, for example at -1 dBFS.')
        elif limiter > LIMITER_HOT_DBFS:
            found.add('warn', 'LIMITER_HOT', index, output,
                      f'Its limiter at {_plain(limiter)} dBFS leaves little room for peaks between the samples.',
                      f'Prefer {LIMITER_HOT_DBFS:g} dBFS or less.')
        for name, gain in _gains(output):
            if gain > 0:
                found.add('fail', 'GAIN_BOOST', index, output, f'The gain of {name} is {gain:+.10g} dB.',
                          'Only cut: use 0 dB or less, and lower the other outputs instead.')
        if output['delay_ms'] < 0:
            found.add('fail', 'DELAY_NEGATIVE', index, output, f"Its delay is {_plain(output['delay_ms'])} ms.",
                      'A delay cannot be negative. Delay the other outputs instead.')
        elif output['delay_ms'] > MAX_DELAY_MS:
            found.add('fail', 'DELAY_CAP', index, output,
                      f"Its delay of {_plain(output['delay_ms'])} ms exceeds the {MAX_DELAY_MS:g} ms maximum that can "
                      'be stored.', 'Check the units (ms, not samples or cm) and the measured distances.')
    cap, session = plan['play_cap_minutes'], plan['session_minutes']
    if cap > PLAY_CAP_MAX_MIN:
        found.add('fail', 'PLAY_CAP', None, None,
                  f'The play cap of {_plain(cap)} minutes is above {PLAY_CAP_MAX_MIN:g} minutes.',
                  f'Set it to {PLAY_CAP_MAX_MIN:g} minutes or less.')
    if session is not None and session > cap:
        found.add('warn', 'SESSION', None, None,
                  f'A session of {_plain(session)} minutes is longer than the play cap of {_plain(cap)} minutes.',
                  'Plan a break, and start playback again by hand.')


# ---- CamillaDSP ----------------------------------------------------------------------------------
def camilladsp_config(plan):
    """The mixers, filters, processors and pipeline of a plan, in the format of CamillaDSP."""
    plan = checked_plan(plan)
    filters, steps, prefixes = {}, [{'type': 'Mixer', 'name': 'dac_routing'}], set()
    for index, output in enumerate(plan['outputs']):
        channel, chain, names = output['dac_channel'], [], []
        for item in output['filters']:
            if item['type'] in PASSES:
                parameters = {'type': FAMILIES[item['family']] + item['type'].capitalize(), 'freq': item['freq_hz'],
                              'order': item['order']}
                chain.append((item['type'], 'BiquadCombo', parameters))
            else:
                parameters = {'type': item['type'].capitalize(), 'freq': item['freq_hz'], 'q': item['q'],
                              'gain': item['gain_db']}
                chain.append((item['type'], 'Biquad', parameters))
        if output['trim_db']:
            chain.append(('trim', 'Gain', {'gain': output['trim_db'], 'scale': 'dB'}))
        if output['delay_ms']:
            chain.append(('delay', 'Delay', {'delay': output['delay_ms'], 'unit': 'ms'}))
        if output['limiter_dbfs'] is not None:
            chain.append(('limiter', 'Limiter', {'clip_limit': output['limiter_dbfs'], 'soft_clip': True}))
        prefix = f"out{channel}_{output['role']}"
        if prefix in prefixes:                              # a collision; the plan fails, but no filter gets lost
            prefix = f'{prefix}_entry{index}'
        prefixes.add(prefix)
        for name, kind, parameters in chain:
            name = base = f'{prefix}_{name}'
            number = 2
            while name in filters:
                name, number = f'{base}_{number}', number + 1
            filters[name] = {'type': kind, 'parameters': parameters}
            names.append(name)
        steps.append({'type': 'Filter', 'description': f"{output['label']}, jack {channel + 1}",
                      'channels': [channel], 'names': names})
    mapping = [{'dest': output['dac_channel'], 'sources': [{'channel': source['capture'], 'gain': source['gain_db']}
                                                           for source in output['sources']]}
               for output in plan['outputs']]
    return {'mixers': {'dac_routing': {'channels': {'in': plan['capture_channels'], 'out': plan['dac_outputs']},
                                       'mapping': mapping}},
            'filters': filters, 'processors': {}, 'pipeline': steps}


def _linter_limit(plan):
    """0 dB, or 0.02 dB if the loudest sum has just that: see the docstring."""
    total = max(math.fsum(10 ** (source['gain_db'] / 20) for source in output['sources'])
                for output in plan['outputs'])
    sum_db = 20 * math.log10(total) if total > 0 else 0.0
    return SUM_ALLOWANCE_DB if dsp_linter.GAIN_TOLERANCE_DB < sum_db <= SUM_ALLOWANCE_DB + 1e-9 else 0.0


def lint_plan(plan):
    """The report of garage_audio.dsp_linter for a plan."""
    plan = checked_plan(plan)
    config = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'capture': {'channels': plan['capture_channels']},
                          'playback': {'channels': plan['dac_outputs']}}, **camilladsp_config(plan)}
    there = [output for output in plan['outputs'] if 0 <= output['dac_channel'] < plan['dac_outputs']]
    tweeters = sorted({output['dac_channel'] for output in there if output['role'] in TWEETERS})
    subs = {output['dac_channel']: output['port_tuning_hz'] for output in there
            if output['port_tuning_hz'] is not None and output['dac_channel'] not in tweeters}
    return dsp_linter.lint_dsp_config(
        config, speaker_mode='biamp' if tweeters else None, tweeter_channels=tweeters or None,
        tweeter_hpf_floor_hz=TWEETER_HPF_FLOOR_HZ, ported_sub_channels=sorted(subs) or None,
        port_tuning_hz=min(subs.values(), default=None), max_gain_db=_linter_limit(plan))


# ---- YAML ----------------------------------------------------------------------------------------
def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):
        return format(Decimal(repr(value)), 'f')            # YAML readers disagree about 1e-05
    if isinstance(value, str) and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', value):
        return json.dumps(value)
    return str(value)


def _yaml_lines(value, indent=0):
    """Block style for a dict; a list of scalars stays on one line."""
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict) and item:
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        elif isinstance(item, list):
            yield f"{pad}{key}: [{', '.join(map(_scalar, item))}]"
        else:
            yield f'{pad}{key}: ' + ('{}' if isinstance(item, dict) else _scalar(item))


def camilladsp_yaml(report):
    """The snippet of a judged plan, or RoutingPlanError if it has a gain above 0 dB."""
    plan = report['plan']
    if any(gain > 0 for output in plan['outputs'] for _, gain in _gains(output)):
        raise RoutingPlanError('the plan has a gain above 0 dB, and only cut-only YAML is printed')
    lines = [f"# CamillaDSP routing, cut-only, not applied. Status: {report['status']}"]
    if not report['ok']:
        lines.append('# DO NOT LOAD: this plan failed. Run it without --emit-yaml for the reasons.')
    lines += [f"# Add your devices section: {plan['capture_channels']} capture and {plan['dac_outputs']} playback "
              'channels.', '# Channels count from 0, jacks from 1. The limiter is a filter and ends every chain.']
    return '\n'.join([*lines, *_yaml_lines(camilladsp_config(plan))])


# ---- report --------------------------------------------------------------------------------------
def judge_plan(plan):
    """The whole result as plain JSON data. RoutingPlanError if the plan cannot be used at all."""
    plan = checked_plan(plan)
    found = _Findings()
    for check in (_check_routing, _check_drivers, _check_bounds):
        check(plan, found)
    linter = lint_plan(plan)
    linter_status = linter['verdict'].upper()
    own = max((item['severity'].upper() for item in found), key=STATUSES.index, default='PASS')
    if STATUSES.index(linter_status) > STATUSES.index(own):
        found.add(linter['verdict'], 'DSP_LINTER', None, None,
                  ' '.join(linter['violations'] or linter['warnings']), ' '.join(linter['recommendations']))
    status = max(own, linter_status, key=STATUSES.index)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'dac_routing_report', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'preset': None, 'description': None, 'status': status, 'ok': status != 'FAIL',
        'exit_status': int(status == 'FAIL'), 'overrides': {},
        **{name: plan[name] for name in ('capture_channels', 'dac_outputs', 'play_cap_minutes', 'session_minutes')},
        'outputs': [{**output, 'jack': output['dac_channel'] + 1} for output in plan['outputs']],
        'findings': sorted(found, key=lambda item: item['severity'] != 'fail'),
        'linter': {'module': 'garage_audio.dsp_linter', 'status': linter_status, 'report': linter},
        'plan': plan, 'safety_note': SAFETY_NOTE}


def judge_preset(name, overrides=None):
    overrides = dict(overrides or {})
    return {**judge_plan(apply_overrides(preset_plan(name), overrides)), 'preset': name,
            'description': PRESETS[name][1], 'overrides': overrides}


def judge_all():
    reports = [judge_preset(name) for name in PRESETS]
    statuses = [report['status'] for report in reports]
    status = max(statuses, key=STATUSES.index)
    return {'schema_version': SCHEMA_VERSION, 'kind': 'dac_routing_reports', 'read_only': True, 'applied': False,
            'live_sound_changed': False, 'illustrative': ILLUSTRATIVE_NOTE, 'status': status, 'ok': status != 'FAIL',
            'exit_status': int(status == 'FAIL'), 'preset_count': len(reports),
            'status_counts': {name: statuses.count(name) for name in STATUSES}, 'reports': reports}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='', rest=''):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def _filter_text(item):
    freq = _plain(item['freq_hz'])
    if item['type'] in EQS:
        short = {'peaking': 'PK', 'lowshelf': 'LS', 'highshelf': 'HS'}[item['type']]
        return f"{short} {freq} {item['gain_db']:+.10g}dB"
    return (f"{'HP' if item['type'] == 'highpass' else 'LP'} {freq} "
            f"{'LR' if item['family'] == 'linkwitz_riley' else 'BW'}{item['order']}")


COLUMNS = (('Output', 14), ('Capture', 7), ('Mixer dB', 11), ('Filter chain (Hz)', 26), ('Delay ms', 8),
           ('Limiter', 7), ('DAC Out #', 11))


def _matrix_lines(outputs):
    def row(cells, arrow):
        columns = [textwrap.wrap(cell, width) or ['-'] for cell, (_, width) in zip(cells, COLUMNS)]
        for line in range(max(map(len, columns))):
            texts = [f"{column[line] if line < len(column) else '':<{width}}"
                     for column, (_, width) in zip(columns, COLUMNS)]
            yield (texts[0] + '  ' + (arrow if line == 0 else '    ').join(texts[1:])).rstrip()

    yield from row([name for name, _ in COLUMNS], ' -> ')
    yield '-' * (sum(width for _, width in COLUMNS) + 2 + 4 * (len(COLUMNS) - 2))
    for output in outputs:
        chain = [_filter_text(item) for item in output['filters']]
        if output['trim_db']:
            chain.append(f"trim {output['trim_db']:+.10g}dB")
        yield from row([
            output['label'], ' + '.join(str(source['capture']) for source in output['sources']) or 'none',
            ('/' if len(output['sources']) < 3 else ' / ').join(_plain(source['gain_db'])
                                                               for source in output['sources']) or 'none',
            ', '.join(chain) or 'none', _plain(output['delay_ms']),
            'NONE' if output['limiter_dbfs'] is None else _plain(output['limiter_dbfs']),
            f"{output['dac_channel']} (jack {output['jack']}) {output['jack_label'] or ''}".rstrip()], ' -> ')


def _finding_lines(findings):
    if not findings:
        return ['  none']
    lines = []
    for item in findings:
        where = '' if item['output_index'] is None else (
            f"{item['label']} on DAC Out {item['dac_channel']} (jack {item['jack']}): ")
        lines += _wrap(f"[{item['severity'].upper()}] {item['code']}: {where}{item['message']}", '  ', '      ')
        if item['advice']:
            lines += _wrap(f"-> {item['advice']}", '      ', '         ')
    return lines


def render_text(report):
    lines = ['DAC channel map and routing check', '']
    if report['preset']:
        lines += [f"Preset: {report['preset']}", *_wrap(report['description'], '  ', '  '),
                  *_wrap(ILLUSTRATIVE_NOTE, '  ', '  ')]
    else:
        lines.append('Plan: from --plan-file')
    if report['overrides']:
        lines += _wrap('Overrides: ' + ', '.join(f'{option(name)} {_plain(value)}'
                                                 for name, value in report['overrides'].items()), '', '  ')
    session = report['session_minutes']
    unused = report['plan']['unused_outputs']
    lines += [f"Capture channels: {report['capture_channels']}", f"DAC outputs: {report['dac_outputs']}",
              f"Play cap: {_plain(report['play_cap_minutes'])} min"
              + ('' if session is None else f', session {_plain(session)} min')]
    if unused:
        lines += _wrap('Open on purpose: ' + ', '.join(f'{index} (jack {index + 1})' for index in unused), '', '  ')
    lines += ['', 'Routing matrix (channels count from 0, jacks from 1):', '', *_matrix_lines(report['outputs'])]
    for title, severity in (('Failures', 'fail'), ('Warnings', 'warn')):
        lines += ['', f'{title}:',
                  *_finding_lines([item for item in report['findings'] if item['severity'] == severity])]
    linter = report['linter']
    lines += ['', f"Linter cross-check: {linter['status']} ({linter['module']})"]
    for text in linter['report']['violations'] + linter['report']['warnings']:
        lines += _wrap(text, '  - ', '    ')
    return '\n'.join([*lines, '', *_wrap(SAFETY_NOTE), '', f"Status: {report['status']}"])


def render_all(result):
    lines = ['DAC channel map and routing check of all presets', *_wrap(ILLUSTRATIVE_NOTE), '',
             f"{'Status':<8}{'Exit':<6}{'Preset':<32}{'Routed':>8}{'Fails':>7}{'Warns':>7}  Linter"]
    for report in result['reports']:
        severities = [item['severity'] for item in report['findings']]
        routed = f"{len(report['outputs'])}/{report['dac_outputs']}"
        lines.append(f"{report['status']:<8}{report['exit_status']:<6}{report['preset']:<32}{routed:>8}"
                     f"{severities.count('fail'):>7}{severities.count('warn'):>7}  {report['linter']['status']}")
    counts = ', '.join(f'{count} {name}' for name, count in result['status_counts'].items())
    return '\n'.join([*lines, '', f"{result['preset_count']} presets: {counts}", '',
                      f"Status: {result['status']} (the worst one)"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'kind': 'dac_routing_presets', 'illustrative': ILLUSTRATIVE_NOTE,
            'default': DEFAULT_PRESET,
            'presets': [{'preset': name, 'expected_status': status, 'description': description}
                        for name, (status, description, _) in PRESETS.items()]})
    lines = _wrap(ILLUSTRATIVE_NOTE)
    for name, (status, description, _) in PRESETS.items():
        default = ' (default)' if name == DEFAULT_PRESET else ''
        lines += _wrap(f'{name} [{status}]{default}: {description}', '  ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)             # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


def number(limits, whole=False):
    """An argparse type: a decimal number inside the limits."""
    pattern = r'[+-]?[0-9]{1,9}' if whole else r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?'

    def parse(text):
        value = (int if whole else float)(text) if re.fullmatch(pattern, text) else math.nan
        if not limits[0] <= value <= limits[1]:
            raise argparse.ArgumentTypeError(f"must be a {'whole' if whole else 'finite'} number from {limits[0]:g} "
                                             f'to {limits[1]:g}, not {text[:20]!r}')
        return value if whole else value + 0.0              # no -0.0
    return parse


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {line}\n')

    def print_help(self, file=None):
        if file is None:
            emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


# Option: (limits, whole number, help)
OPTIONS = {
    'dac_outputs': (CHANNELS, True, 'outputs of the DAC'),
    'capture_channels': (CHANNELS, True, 'channels of the capture device'),
    'play_cap_minutes': (MINUTES, False, f'play cap; above {PLAY_CAP_MAX_MIN:g} min it fails'),
    'session_minutes': (MINUTES, False, 'length of the session'),
    'limiter_dbfs': (GAIN_DB, False, 'limiter of every output'),
    'tweeter_hpf_hz': (FREQ_HZ, False, 'high-pass of every tweeter'),
    'sub_sum_gain_db': (GAIN_DB, False, 'gain of each source of every subwoofer with two or more'),
    'sub_lowpass_hz': (FREQ_HZ, False, 'low-pass of every subwoofer'),
    'subsonic_hpf_hz': (FREQ_HZ, False, 'subsonic high-pass of every ported subwoofer'),
    'sub_delay_ms': (DELAY_MS, False, 'delay of every subwoofer')}
SHORT = {'play_cap_minutes': '--play-cap-min', 'session_minutes': '--session-min'}


def option(name):
    return SHORT.get(name, '--' + name.replace('_', '-'))


def build_parser():
    presets = '\n'.join('\n'.join(_wrap(f'{name} [{status}]: {description}', '  ', '      '))
                        for name, (status, description, _) in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME | --plan-file FILE] [value options] [--json | --emit-yaml]\n'
              '       %(prog)s --all | --list-presets [--json]',
        description='Verify the channel map of a multichannel DAC and the CamillaDSP routing behind it.\n'
                    'Read-only: uses no network, plays nothing, writes no file, applies nothing.',
        epilog=f'presets (illustrative values, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the plan to judge, see below (default: {DEFAULT_PRESET})')
    start.add_argument('--plan-file', metavar='FILE', help='judge your own plan, a JSON file; see the docstring')
    start.add_argument('--all', action='store_true', help='judge every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('text', 'json'), help='default: text')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print only the CamillaDSP YAML; not with --all, --list-presets, --json or --format')
    group = parser.add_argument_group('values; each replaces that one value of the plan')
    for name, (limits, whole, text) in OPTIONS.items():
        # Without a default, only the options that were given are in the result.
        group.add_argument(option(name), dest=name, default=argparse.SUPPRESS, type=number(limits, whole), metavar='N',
                           help=text)
    return parser


def _refuse_conflicts(parser, args, overrides):
    if args['json'] and args['format'] == 'text':
        parser.error('--json: cannot be combined with --format text')
    several = '--all' if args['all'] else '--list-presets' if args['list_presets'] else None
    if several and overrides:
        parser.error(f"{several}: cannot be combined with {', '.join(map(option, overrides))}")
    if args['emit_yaml']:
        other = several or ('--json' if args['json'] else '--format' if args['format'] else None)
        if other:
            parser.error(f'--emit-yaml: cannot be combined with {other}')


def _judge(args, overrides):
    if args['plan_file'] is None:
        return judge_preset(args['preset'] or DEFAULT_PRESET, overrides)
    plan = read_json_file(args['plan_file'], '--plan-file', dsp_linter.MAX_INPUT_BYTES)
    return {**judge_plan(apply_overrides(plan, overrides)), 'overrides': overrides}


def main(argv=None):
    parser = build_parser()
    args = vars(parser.parse_args(argv))
    overrides = {name: args[name] for name in OPTIONS if name in args}
    _refuse_conflicts(parser, args, overrides)
    as_json = args['json'] or args['format'] == 'json'
    if args['list_presets']:
        emit(list_presets(as_json))
        return 0
    if args['all']:
        result = judge_all()
        emit(as_json_text(result) if as_json else render_all(result))
        return result['exit_status']
    try:
        report = _judge(args, overrides)
    except (RoutingPlanError, TargetCurveError) as error:
        parser.error(str(error))                            # exits with 2
    if args['emit_yaml']:
        try:
            emit(camilladsp_yaml(report))
        except RoutingPlanError as error:                   # the plan is valid input, but a FAIL
            print(f'note: no YAML: {error}', file=sys.stderr)
    else:
        emit(as_json_text(report) if as_json else render_text(report))
    return report['exit_status']


if __name__ == '__main__':
    sys.exit(main())
