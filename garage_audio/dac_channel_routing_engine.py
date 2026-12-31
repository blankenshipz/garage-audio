"""Safe channel routing for multi-channel USB DACs: audit, CamillaDSP configuration and identify plan (stdlib only).

``analyze`` audits a routing plan, ``dsp_config`` adds a CamillaDSP 4.1 configuration, and ``identify_plan`` says how to
check that every DAC channel feeds the speaker that the plan names. Each takes a plan or the name of a preset, and returns
plain JSON types. Channels are numbered from 0, as in CamillaDSP and ALSA; a jack is usually the channel plus 1.

A plan is a JSON object. Unknown keys are refused, as a mistyped one could switch a check off:

  total_outputs         1 to 32: how many output channels the DAC has
  capture_channels      1 to 32, default 2
  sample_rate_hz        default 48000
  limiter_dbfs          -12.0 to -0.1, default -1.0: the limiter of every output without its own
  identify_level_dbfs   -60.0 to -20.0, default -24.0: the peak level of the identify signals
  label                 optional
  outputs               a list with one object for each output:
    dac_channel         0 to total_outputs - 1
    role                main_l, main_r, sub_1, sub_2, tweeter_l, tweeter_r, woofer_l, woofer_r, zone2_l, zone2_r, or
                        unused_muted, which takes only a dac_channel and a label
    sources             [{"capture": 0, "gain_db": 0.0, "invert": false}, ...], where gain_db and invert are optional, or
                        {"mono_sum": [0, 1]}, which gives each input the same gain: -6.0206 dB for two, or gain_db
    filters             optional: [{"type": "highpass", "freq_hz": 80, "order": 4, "family": "linkwitz_riley"}, ...]
                        type: highpass, lowpass (order 2, 4, 6 or 8, family linkwitz_riley or butterworth), or
                        peaking, lowshelf, highshelf (gain_db at or below 0, and q)
    trim_db, delay_ms   optional, default 0
    invert              optional, default false: the polarity of the output
    limiter_dbfs, label optional
    ported              mandatory for a sub: whether its enclosure has a port or a passive radiator
    sub_fb_hz           the tuning of a ported sub, mandatory for one

Refused as unsafe with exit status 2, never clamped. Every violated rule is listed, not only the first:

* channel_collision, channel_range, duplicate_role: two outputs on one DAC channel, one that does not exist, a role twice.
* tweeter_highpass: a tweeter without a high-pass at 800 Hz or above. tweeter_sum: a tweeter with more than one source.
* subsonic_highpass: a ported sub without a high-pass at the higher of 18 Hz and 0.7 of its tuning, or above.
* mono_sum: linear gains of the sources of an output that add up to more than 1.0. Polarity does not count: an inverted
  input adds to the others as soon as its signal has the opposite sign. Legs written as -6.02 dB make 1.00007, which is
  rounding and allowed (SUM_ALLOWANCE_DB).
* unused_muted: an output with the role unused_muted that has a signal.
* cut_only, shelf_q, delay_range, limiter_range, identify_level: values outside SAFETY_LIMITS.
* dsp_linter: anything that the DSP linter of this repository says to the finished configuration, also a warning.

CamillaDSP: one mixer routes everything. Its mapping has a row for every DAC channel, and that of an unused one is
``mute: true`` without sources. After the mixer each used output has its own filters, then trim and polarity, then its
delay, and a Limiter as the last step. So nothing reaches a tweeter past its high-pass.

Not covered: whether the speakers are wired as the plan says, which is what the identify plan is for, and whether a
crossover suits the drivers. A high-pass at 800 Hz is a floor and not a recommendation.

Read-only: nothing here opens an audio device or a network connection, plays or applies a setting. Only ``--plan-file``
reads a file. Exit status of the command: 0 safe, 2 invalid or unsafe input, or output that cannot be written.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'dac_channel_routing'

TWEETERS = ('tweeter_l', 'tweeter_r')
SUBS = ('sub_1', 'sub_2')
WOOFERS = ('woofer_l', 'woofer_r')
UNUSED = 'unused_muted'
ROLES = ('main_l', 'main_r', *SUBS, *TWEETERS, *WOOFERS, 'zone2_l', 'zone2_r', UNUSED)
PASSES, SHELVES = ('highpass', 'lowpass'), ('lowshelf', 'highshelf')
FILTER_TYPES = (*PASSES, 'peaking', *SHELVES)
FAMILIES = {'linkwitz_riley': 'LinkwitzRiley', 'butterworth': 'Butterworth'}
EQ_NAMES = {'peaking': 'Peaking', 'lowshelf': 'Lowshelf', 'highshelf': 'Highshelf'}
ORDERS = (2, 4, 6, 8)
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)

TWEETER_HPF_FLOOR_HZ = 800.0
SUBSONIC_FLOOR_HZ, SUBSONIC_FLOOR_SHARE = 18.0, 0.7     # the share is of the tuning; the higher one counts
SUM_ALLOWANCE_DB = 0.001                                # for legs that are written as -6.02 dB
TOLERANCE = 1e-9                                        # so that float noise does not decide right on the floor
YAML_TOLERANCE = 1e-6                                   # the YAML has six decimals

# The smallest and the largest value, both allowed, the unit, and the rule that a value outside violates.
SAFETY_LIMITS = {
    'gain_db': (-60.0, 0.0, 'dB', 'cut_only'), 'trim_db': (-60.0, 0.0, 'dB', 'cut_only'),
    'shelf_q': (0.1, 0.7071, '', 'shelf_q'), 'delay_ms': (0.0, 20.0, 'ms', 'delay_range'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS', 'limiter_range'),
    'identify_level_dbfs': (-60.0, -20.0, 'dBFS', 'identify_level')}
LIMITS = {
    'freq_hz': (10.0, 20000.0, 'Hz', 'invalid_value'), 'q': (0.1, 10.0, '', 'invalid_value'),
    'sub_fb_hz': (10.0, 80.0, 'Hz', 'invalid_value')}
NUMBERS = {**SAFETY_LIMITS, **LIMITS}
CHANNELS = (1, 32)
MAX_FILTERS = 10                                        # of an output, so that the linter can take all of them
DEFAULTS = {'capture_channels': 2, 'sample_rate_hz': 48000, 'limiter_dbfs': -1.0, 'identify_level_dbfs': -24.0}

PLAN_KEYS = ('total_outputs', 'outputs', 'label', *DEFAULTS)
OUTPUT_KEYS = ('dac_channel', 'role', 'label', 'sources', 'filters', 'trim_db', 'delay_ms', 'invert', 'limiter_dbfs',
               'ported', 'sub_fb_hz')
UNUSED_KEYS = ('dac_channel', 'role', 'label')
# These say that a plan cannot be read, all others that it is unsafe.
INPUT_RULES = frozenset({'invalid_value', 'unknown_key', 'missing_key'})

MAX_INPUT_BYTES = 65536
MAX_LABEL = 40
MIXER = 'dac_routing'
SAFETY_NOTE = 'Read-only: nothing was changed and no sound was played.'

# Role: what must be heard, and the band in Hz in which it is identified.
IDENTIFY = {
    'main_l': ('left main speaker', (300.0, 3000.0)), 'main_r': ('right main speaker', (300.0, 3000.0)),
    'sub_1': ('first subwoofer', (30.0, 80.0)), 'sub_2': ('second subwoofer', (30.0, 80.0)),
    'woofer_l': ('left woofer', (150.0, 1000.0)), 'woofer_r': ('right woofer', (150.0, 1000.0)),
    'zone2_l': ('left speaker of zone 2', (300.0, 3000.0)), 'zone2_r': ('right speaker of zone 2', (300.0, 3000.0)),
    'tweeter_l': ('left tweeter', (2000.0, 10000.0)), 'tweeter_r': ('right tweeter', (2000.0, 10000.0))}
IDENTIFY_SECONDS = 5


# ---- presets -------------------------------------------------------------------------------------
def _pass(kind, freq_hz, family='linkwitz_riley'):
    return {'type': kind, 'freq_hz': float(freq_hz), 'order': 4, 'family': family}


def _output(dac_channel, role, sources, *filters, **more):
    if type(sources) is int:
        sources = [{'capture': sources, 'gain_db': 0.0}]
    return {'dac_channel': dac_channel, 'role': role, 'sources': sources, 'filters': list(filters), **more}


def _pair(first, name, *filters, **more):
    return [_output(first + side, f"{name}_{'lr'[side]}", side, *filters, **more) for side in (0, 1)]


def _sub(dac_channel, number=1, fb=None, subsonic_hz=None, **more):
    subsonic = [_pass('highpass', subsonic_hz, 'butterworth')] if subsonic_hz else []
    return _output(dac_channel, f'sub_{number}', {'mono_sum': [0, 1]}, *subsonic, _pass('lowpass', 80),
                   ported=fb is not None, **({} if fb is None else {'sub_fb_hz': fb}), **more)


def _plan(total_outputs, *outputs, **more):
    return {'total_outputs': total_outputs, 'capture_channels': 2, **more, 'outputs': list(outputs)}


_HIGH = _pass('highpass', 80)
_MAINS = _pair(0, 'main', _HIGH, delay_ms=2.5)
_BIAMP = [*_pair(0, 'woofer', _pass('highpass', 80), _pass('lowpass', 2000), delay_ms=0.1),
          *_pair(2, 'tweeter', _pass('highpass', 2000), trim_db=-4.0, limiter_dbfs=-3.0)]
PRESETS = {
    'stereo_2ch_basic': (
        'Two full-range speakers on a 2-channel USB DAC.', _plan(2, *_pair(0, 'main'))),
    'garage_2_1_on_8ch_dac': (
        'Two speakers and a ported subwoofer on an 8-channel USB DAC; five outputs are muted.',
        _plan(8, *_MAINS, _sub(2, fb=30.0, subsonic_hz=25.0, limiter_dbfs=-2.0))),
    'dual_sub_2_2_on_8ch_dac': (
        'Two speakers and two subwoofers with their own delay on an 8-channel USB DAC.',
        _plan(8, *_MAINS, _sub(2, fb=27.0, subsonic_hz=22.0, label='Front sub'),
              _sub(3, 2, delay_ms=3.2, trim_db=-1.5, invert=True, label='Rear sub'))),
    'active_biamp_4ch_plus_sub': (
        'Active two-way speakers and a sealed subwoofer on a 6-channel USB DAC.', _plan(6, *_BIAMP, _sub(4))),
    'garage_plus_patio_zone_6ch': (
        'Garage speakers, a patio pair and a sealed subwoofer on a 6-channel USB DAC.',
        _plan(6, *_MAINS, *_pair(2, 'zone2', _pass('highpass', 100), trim_db=-6.0), _sub(4),
              {'dac_channel': 5, 'role': UNUSED, 'label': 'Spare amp'})),
    'unsafe_channel_collision': (
        'The subwoofer on the DAC channel of the right speaker. It is refused.', _plan(8, *_MAINS, _sub(1))),
    'unsafe_unprotected_tweeter': (
        'Tweeters without a high-pass. It is refused.',
        _plan(6, *_BIAMP[:2], *_pair(2, 'tweeter', trim_db=-4.0), _sub(4))),
    'unsafe_mono_sum_clipping': (
        'Left and right at 0 dB each into one subwoofer, +6 dB. It is refused.',
        _plan(8, *_MAINS, {**_sub(2), 'sources': [{'capture': side, 'gain_db': 0.0} for side in (0, 1)]})),
    'unsafe_identify_too_hot': (
        'Identify signals at -10 dBFS. It is refused.', _plan(8, *_MAINS, _sub(2), identify_level_dbfs=-10.0))}


def preset_plan(name):
    """A copy of the plan of a preset that can be changed."""
    if type(name) is not str or name not in PRESETS:
        _refuse('preset', f"must be one of {', '.join(PRESETS)}")
    return copy.deepcopy(PRESETS[name][1])


class DacRoutingError(ValueError):
    """A refusal. ``violations`` has every violated rule, ``code`` is unsafe_plan or invalid_input."""

    def __init__(self, violations):
        self.violations = list(violations)
        unsafe = any(item['rule'] not in INPUT_RULES for item in self.violations)
        self.code = 'unsafe_plan' if unsafe else 'invalid_input'
        count = len(self.violations)
        self.message = f"refused, {count} violated rule{'s' if count != 1 else ''}"
        super().__init__('; '.join([self.message, *map(_violation_text, self.violations)]))


def _violation_text(item):
    return f"[{item['rule']}] {item['path']}: {item['message']}"


def _refuse(path, message, rule='invalid_value'):
    raise DacRoutingError([{'rule': rule, 'path': path, 'message': message}])


def error_payload(error):
    """{'code', 'message', 'violations'} of a DacRoutingError."""
    return {'code': error.code, 'message': error.message, 'violations': error.violations}


# ---- arithmetic ----------------------------------------------------------------------------------
def linear_sum(gains_db):
    """The sum of the linear gains: the peak at an output if every input is at full scale with the worst sign."""
    return math.fsum(10 ** (gain / 20) for gain in gains_db)


def mono_sum_gain_db(count):
    """The gain of each of ``count`` inputs so that the sum is just not above 1.0, -6.0206 dB for two."""
    return -math.ceil(20 * math.log10(count) * 1e4) / 1e4 + 0.0


def subsonic_floor_hz(sub_fb_hz):
    """The lowest subsonic high-pass of a ported sub, the higher of 18 Hz and 0.7 of its tuning."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_FLOOR_SHARE * sub_fb_hz)


def _sum_is_safe(gains_db):
    return linear_sum(gains_db) <= 10 ** (SUM_ALLOWANCE_DB / 20)


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                               # an int that is too large for a float
        return False


def _shown(value):
    return f'{value:.10g}'


class _Checker:
    """Collects every violation. A method that finds one returns None, and what depends on the value is not checked."""

    def __init__(self):
        self.violations = []

    def add(self, rule, path, message):
        self.violations.append({'rule': rule, 'path': path, 'message': message})

    def number(self, value, path, name):
        low, high, unit, rule = NUMBERS[name]
        if _is_finite(value) and low <= value <= high:
            return round(float(value), 6) + 0.0         # what the YAML has, and no -0.0
        shown = f', not {_shown(value)}' if _is_finite(value) else ''
        self.add(rule if shown else 'invalid_value', path,
                 f'must be a finite number from {_shown(low)} to {_shown(high)} {unit}'.rstrip() + shown)
        return None

    def whole(self, value, path, low, high, rule='invalid_value'):
        if type(value) is int and low <= value <= high:
            return value
        is_whole = type(value) is int
        self.add(rule if is_whole else 'invalid_value', path, f'must be a whole number from {low} to {high}'
                 + (f', not {value}' if is_whole and abs(value) < 10 ** 9 else ''))
        return None

    def choice(self, value, path, allowed):
        if any(type(value) is type(item) and value == item for item in allowed):
            return value
        self.add('invalid_value', path, f"must be one of {', '.join(map(str, allowed))}")
        return None

    def flag(self, value, path):
        if type(value) is not bool:
            self.add('invalid_value', path, 'must be true or false')
            return None
        return value

    def label(self, value, path):
        if type(value) is str and 0 < len(value) <= MAX_LABEL and value.isascii() and value.isprintable() \
                and value.strip():
            return value
        self.add('invalid_value', path, f'must be 1 to {MAX_LABEL} printable ASCII characters')
        return None

    def items(self, value, path, low, high):
        if type(value) in (list, tuple) and low <= len(value) <= high:
            return value
        self.add('invalid_value', path, f'must be a list of {low} to {high} entries')
        return ()

    def fields(self, value, path, required, optional=()):
        """Whether this is an object with the required keys. Unknown ones are reported too."""
        if type(value) is not dict:
            self.add('invalid_value', path, 'must be an object')
            return False
        for key in value:
            if key not in required and key not in optional:
                self.add('unknown_key', path, f'{ascii(key)[:60]} is not a known key here')
        missing = [key for key in required if key not in value]
        for key in missing:
            self.add('missing_key', path, f'{key} is required')
        return not missing


def _check_sources(check, value, path, inputs):
    """The sources as a list. A mono sum is written out."""
    if type(value) is dict:
        if not check.fields(value, path, ('mono_sum',), ('gain_db',)):
            return None
        captures = check.items(value['mono_sum'], f'{path}.mono_sum', 2, CHANNELS[1])
        gain = value.get('gain_db', mono_sum_gain_db(max(len(captures), 1)))
        value, names = [{'capture': item, 'gain_db': gain} for item in captures], f'{path}.mono_sum'
    else:
        value, names = check.items(value, path, 1, CHANNELS[1]), path
    sources, used = [], set()
    for index, item in enumerate(value):
        name = f'{names}[{index}]'
        if not check.fields(item, name, ('capture',), ('gain_db', 'invert')):
            continue
        capture = item['capture']
        if inputs is not None:
            capture = check.whole(capture, f'{name}.capture', 0, inputs - 1, 'capture_range')
        if capture is not None and type(capture) is int:
            if capture in used:
                check.add('invalid_value', f'{name}.capture', f'capture channel {capture} is there twice')
            used.add(capture)
        sources.append({'capture': capture, 'gain_db': check.number(item.get('gain_db', 0.0), f'{name}.gain_db', 'gain_db'),
                        'invert': check.flag(item.get('invert', False), f'{name}.invert')})
    # A gain above 0 dB counts in the sum too, so that 0 dB + 3 dB violates both rules.
    gains = [item.get('gain_db', 0.0) for item in value if type(item) is dict]
    if len(gains) > 1 and all(_is_finite(gain) and abs(gain) <= 1000 for gain in gains) and not _sum_is_safe(gains):
        total = linear_sum(gains)
        check.add('mono_sum', path, f'the linear gains add up to {total:.4g}, {20 * math.log10(total):+.2f} dB in the '
                  f'worst case, and at most 1.0 is allowed; use {mono_sum_gain_db(len(gains)):g} dB for each of '
                  f'{len(gains)} inputs')
    return sources


def _check_filter(check, item, path):
    if type(item) is not dict or 'type' not in item:
        check.add('invalid_value', path, 'must be an object with a type')
        return None
    kind = check.choice(item['type'], f'{path}.type', FILTER_TYPES)
    if kind is None:
        return None
    if kind in PASSES:
        if not check.fields(item, path, ('type', 'freq_hz'), ('order', 'family')):
            return None
        return {'type': kind, 'freq_hz': check.number(item['freq_hz'], f'{path}.freq_hz', 'freq_hz'),
                'order': check.choice(item.get('order', 4), f'{path}.order', ORDERS),
                'family': check.choice(item.get('family', 'linkwitz_riley'), f'{path}.family', tuple(FAMILIES))}
    if not check.fields(item, path, ('type', 'freq_hz', 'gain_db'), ('q',)):
        return None
    shelf = kind in SHELVES
    return {'type': kind, 'freq_hz': check.number(item['freq_hz'], f'{path}.freq_hz', 'freq_hz'),
            'gain_db': check.number(item['gain_db'], f'{path}.gain_db', 'gain_db'),
            'q': check.number(item.get('q', 0.7071 if shelf else 1.0), f'{path}.q', 'shelf_q' if shelf else 'q')}


def _corner(filters, kind):
    """The corner that counts: the highest high-pass or the lowest low-pass, or None."""
    found = [item['freq_hz'] for item in filters if item['type'] == kind]
    return None if not found else max(found) if kind == 'highpass' else min(found)


def _check_protection(check, output, path):
    """The rules on the filters of an output that are not about a single value."""
    role, filters = output['role'], output['filters']
    high, low = _corner(filters, 'highpass'), _corner(filters, 'lowpass')
    has = 'no high-pass' if high is None else f'a high-pass at only {_shown(high)} Hz'
    if role in TWEETERS and (high is None or high < TWEETER_HPF_FLOOR_HZ):
        check.add('tweeter_highpass', path, f'{role} has {has}, and at least {TWEETER_HPF_FLOOR_HZ:g} Hz is mandatory')
    if role in SUBS and output.get('ported') and output.get('sub_fb_hz') is not None:
        floor = subsonic_floor_hz(output['sub_fb_hz'])
        if high is None or high < floor - TOLERANCE:
            check.add('subsonic_highpass', path, f"{role} is ported and has {has}, and at least {_shown(floor)} Hz is "
                      f'mandatory, the higher of {SUBSONIC_FLOOR_HZ:g} Hz and {SUBSONIC_FLOOR_SHARE:g} of the tuning of '
                      f"{_shown(output['sub_fb_hz'])} Hz")
    if high is not None and low is not None and high >= low:
        check.add('invalid_value', path, f'the high-pass at {_shown(high)} Hz is not below the low-pass at '
                  f'{_shown(low)} Hz, so nothing is left to hear')


def _check_output(check, item, path, plan):
    if type(item) is dict and item.get('role') == UNUSED:
        for key in item:
            if key in OUTPUT_KEYS and key not in UNUSED_KEYS:
                check.add('unused_muted', path, f'{key} is not allowed for {UNUSED}, which never gets a signal')
        optional = OUTPUT_KEYS
    else:
        optional = OUTPUT_KEYS[2:]
    # Go on without a missing key, so that all other violations are found as well.
    check.fields(item, path, ('dac_channel', 'role'), optional)
    if type(item) is not dict:
        return None
    output = {'dac_channel': None, 'role': None}
    if 'dac_channel' in item:
        last = (plan['total_outputs'] or CHANNELS[1]) - 1
        output['dac_channel'] = check.whole(item['dac_channel'], f'{path}.dac_channel', 0, last, 'channel_range')
    if 'role' in item:
        output['role'] = check.choice(item['role'], f'{path}.role', ROLES)
    role = output['role']
    output['label'] = check.label(item['label'], f'{path}.label') if 'label' in item else role
    if role == UNUSED:
        return output
    if 'sources' in item:
        output['sources'] = _check_sources(check, item['sources'], f'{path}.sources', plan['capture_channels'])
        if role in TWEETERS and output['sources'] is not None and len(output['sources']) > 1:
            check.add('tweeter_sum', f'{path}.sources', f'{role} must have exactly one source and never a summed signal')
    else:
        check.add('missing_key', path, 'sources is required')
    filters = check.items(item.get('filters', []), f'{path}.filters', 0, MAX_FILTERS)
    output['filters'] = [_check_filter(check, value, f'{path}.filters[{index}]') for index, value in enumerate(filters)]
    for name in ('trim_db', 'delay_ms'):
        output[name] = check.number(item.get(name, 0.0), f'{path}.{name}', name)
    output['invert'] = check.flag(item.get('invert', False), f'{path}.invert')
    output['limiter_dbfs'] = (check.number(item['limiter_dbfs'], f'{path}.limiter_dbfs', 'limiter_dbfs')
                              if 'limiter_dbfs' in item else plan['limiter_dbfs'])
    _check_enclosure(check, item, path, output)
    if all(entry is not None and entry['freq_hz'] is not None for entry in output['filters']):
        _check_protection(check, output, path)
    return output


def _check_enclosure(check, item, path, output):
    if output['role'] not in SUBS:
        for key in ('ported', 'sub_fb_hz'):
            if key in item and output['role'] is not None:
                check.add('invalid_value', f'{path}.{key}', 'is only for a sub')
        return
    if 'ported' not in item:
        check.add('missing_key', path, 'ported is required for a sub: a ported one needs a subsonic high-pass')
        return
    output['ported'] = check.flag(item['ported'], f'{path}.ported')
    if output['ported'] and 'sub_fb_hz' not in item:
        check.add('missing_key', path, 'sub_fb_hz is required for a ported sub')
    elif output['ported']:
        output['sub_fb_hz'] = check.number(item['sub_fb_hz'], f'{path}.sub_fb_hz', 'sub_fb_hz')
    elif 'sub_fb_hz' in item and output['ported'] is False:
        check.add('invalid_value', f'{path}.sub_fb_hz', 'is only for a ported sub')


def checked_plan(plan):
    """A complete copy of a plan with every default filled in, or DacRoutingError with every violated rule."""
    check = _Checker()
    if type(plan) is not dict:
        _refuse('plan', 'must be a JSON object')
    check.fields(plan, 'plan', ('total_outputs', 'outputs'), PLAN_KEYS)
    values = {**DEFAULTS, **plan}
    found = {
        'total_outputs': None,
        'capture_channels': check.whole(values['capture_channels'], 'capture_channels', *CHANNELS),
        'sample_rate_hz': check.choice(values['sample_rate_hz'], 'sample_rate_hz', SAMPLE_RATES_HZ),
        'limiter_dbfs': check.number(values['limiter_dbfs'], 'limiter_dbfs', 'limiter_dbfs'),
        'identify_level_dbfs': check.number(values['identify_level_dbfs'], 'identify_level_dbfs', 'identify_level_dbfs')}
    if 'total_outputs' in plan:
        found['total_outputs'] = check.whole(plan['total_outputs'], 'total_outputs', *CHANNELS)
    if 'label' in plan:
        found['label'] = check.label(plan['label'], 'label')
    outputs = check.items(plan['outputs'], 'outputs', 1, CHANNELS[1]) if 'outputs' in plan else ()
    found['outputs'], channels, roles = [], {}, {}
    for index, item in enumerate(outputs):
        path = f'outputs[{index}]'
        output = _check_output(check, item, path, found)
        if output is None:
            continue
        found['outputs'].append(output)
        channel, role = output['dac_channel'], output['role']
        if channel is not None:
            if channel in channels:
                check.add('channel_collision', f'{path}.dac_channel',
                          f'DAC channel {channel} is already used by {channels[channel]}')
            channels.setdefault(channel, role or 'another output')
        if role not in (None, UNUSED):
            if role in roles:
                check.add('duplicate_role', f'{path}.role', f'{role} is already on DAC channel {roles[role]}')
            roles.setdefault(role, channel)
    if found['outputs'] and all(output['role'] == UNUSED for output in found['outputs']):
        check.add('invalid_value', 'outputs', 'at least one output must be in use')
    if check.violations:
        raise DacRoutingError(check.violations)
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _used(plan):
    return sorted((output for output in plan['outputs'] if output['role'] != UNUSED), key=lambda item: item['dac_channel'])


def unused_channels(plan):
    """The DAC channels of a checked plan that must be silent, whether it names them or not."""
    used = {output['dac_channel'] for output in _used(plan)}
    return [channel for channel in range(plan['total_outputs']) if channel not in used]


def _filter(kind, **parameters):
    return {'type': kind, 'parameters': parameters}


def _output_filters(output):
    """[(name, filter)] of an output in the order of the pipeline. The limiter is the last one."""
    prefix, found = f"out{output['dac_channel']}", []
    for number, item in enumerate(output['filters'], 1):
        kind = item['type']
        if kind in PASSES:
            spec = _filter('BiquadCombo', type=FAMILIES[item['family']] + kind.capitalize(), freq=item['freq_hz'],
                           order=item['order'])
        else:
            spec = _filter('Biquad', type=EQ_NAMES[kind], freq=item['freq_hz'], gain=item['gain_db'], q=item['q'])
        found.append((f'{prefix}_f{number}_{kind}', spec))
    if output['trim_db'] or output['invert']:
        found.append((f'{prefix}_trim', _filter('Gain', gain=output['trim_db'], inverted=output['invert'])))
    if output['delay_ms']:
        found.append((f'{prefix}_delay', _filter('Delay', delay=output['delay_ms'], unit='ms')))
    return [*found, (f'{prefix}_limiter', _filter('Limiter', clip_limit=output['limiter_dbfs'], soft_clip=False))]


def build_camilladsp_config(plan):
    """The configuration of a checked plan as a dict."""
    inputs, count, used = plan['capture_channels'], plan['total_outputs'], _used(plan)
    rows = {channel: {'dest': channel, 'mute': True, 'sources': []} for channel in unused_channels(plan)}
    for output in used:
        rows[output['dac_channel']] = {'dest': output['dac_channel'], 'mute': False, 'sources': [
            {'channel': source['capture'], 'gain': source['gain_db'], 'inverted': source['invert']}
            for source in output['sources']]}
    chains = {output['dac_channel']: dict(_output_filters(output)) for output in used}
    return {
        'devices': {
            'samplerate': plan['sample_rate_hz'], 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': inputs, 'device': 'hw:Loopback,1', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:AudioInterface,0', 'format': 'S32_LE'}},
        'filters': {name: spec for chain in chains.values() for name, spec in chain.items()},
        'mixers': {MIXER: {'channels': {'in': inputs, 'out': count}, 'mapping': [rows[dest] for dest in range(count)]}},
        'pipeline': [{'type': 'Mixer', 'name': MIXER}] + [
            {'type': 'Filter', 'channels': [channel], 'names': list(chain)} for channel, chain in chains.items()]}


def _require(condition, message):
    if not condition:
        _refuse('camilladsp', message, 'unsafe_config')


def _within(value, name):
    low, high, *_ = NUMBERS[name]
    return _is_finite(value) and low <= value <= high


def assert_safe_config(config, plan):
    """Check the rules of this engine on a finished configuration for a checked plan, whatever it was built from."""
    try:
        _check_config(config, plan)
    except (AttributeError, IndexError, KeyError, TypeError):       # a part is missing or of another type
        _require(False, 'the configuration is not complete')


def _check_filter_spec(name, item):
    kind, parameters = item['type'], item['parameters']
    if kind == 'BiquadCombo':
        known = {family + side for family in FAMILIES.values() for side in ('Highpass', 'Lowpass')}
        _require(parameters['type'] in known and _within(parameters['freq'], 'freq_hz')
                 and parameters['order'] in ORDERS, f'{name}: is not a known high-pass or low-pass')
    elif kind == 'Biquad':
        _require(parameters['type'] in EQ_NAMES.values(), f'{name}: is not a cut')
        _require(_within(parameters['gain'], 'gain_db'), f'{name}: the gain must be 0 dB or below')
        _require(_within(parameters['q'], 'q' if parameters['type'] == 'Peaking' else 'shelf_q'),
                 f'{name}: the Q is not allowed')
    elif kind == 'Gain':
        _require(_within(parameters['gain'], 'trim_db') and 'scale' not in parameters,
                 f'{name}: the gain must be 0 dB or below')
    elif kind == 'Delay':
        _require(parameters['unit'] == 'ms' and _within(parameters['delay'], 'delay_ms'),
                 f'{name}: the delay must be from 0 to 20 ms')
    else:
        _require(kind == 'Limiter', f'{name}: {kind} is not allowed')
        _require(_within(parameters['clip_limit'], 'limiter_dbfs'), f'{name}: must be from -12 to -0.1 dBFS')


def _check_config(config, plan):
    devices, filters, steps = config['devices'], config['filters'], config['pipeline']
    count = plan['total_outputs']
    _require('processors' not in config, 'processors are not allowed')
    _require(_is_finite(devices['volume_limit']) and devices['volume_limit'] <= 0, 'volume_limit must be 0 dB or below')
    _require(devices['playback']['channels'] == count, 'the playback device must have every DAC channel')
    for name, item in filters.items():
        _check_filter_spec(name, item)
    _require([step['type'] for step in steps] == ['Mixer'] + ['Filter'] * (len(steps) - 1)
             and list(config['mixers']) == [steps[0]['name']], 'there must be one mixer, as the first step')
    _require(not any('bypassed' in step for step in steps), 'no step may be bypassed')
    mixer = config['mixers'][steps[0]['name']]
    _require(mixer['channels']['out'] == count and [row['dest'] for row in mixer['mapping']] == list(range(count)),
             'the mixer must have one row for every DAC channel')
    unused, used = unused_channels(plan), {output['dac_channel']: output for output in _used(plan)}
    for row in mixer['mapping']:
        channel, gains = row['dest'], [source['gain'] for source in row['sources']]
        if channel in unused:
            _require(row.get('mute') is True and not gains, f'output {channel}: is unused and must be muted')
            continue
        _require(row['mute'] is False and gains, f'output {channel}: must not be muted')
        _require(all(_within(gain, 'gain_db') for gain in gains) and _sum_is_safe(gains)
                 and not any('scale' in source for source in row['sources']),
                 f'output {channel}: the sum of its inputs can be above 0 dB')
        names = [name for step in steps[1:] if channel in step['channels'] for name in step['names']]
        _require(names and filters[names[-1]]['type'] == 'Limiter', f'output {channel}: a Limiter must be the last step')
        corners = [filters[name]['parameters']['freq'] for name in names
                   if filters[name]['parameters'].get('type', '').endswith('Highpass')]
        output, floor = used[channel], None
        if output['role'] in TWEETERS:
            _require(len(gains) == 1, f'output {channel}: a tweeter must have one source')
            floor = TWEETER_HPF_FLOOR_HZ
        elif output.get('ported'):
            floor = subsonic_floor_hz(output['sub_fb_hz']) - YAML_TOLERANCE
        _require(floor is None or corners and max(corners) >= floor,
                 f'output {channel}: needs a high-pass at or above {floor or 0:.6g} Hz')


def lint_config(config, plan):
    """What the DSP linter of this repository says to a configuration for a checked plan.

    It takes one port tuning, so it runs once for every different one.
    """
    ported = {}
    for output in _used(plan):
        if output.get('ported'):
            ported.setdefault(output['sub_fb_hz'], []).append(output['dac_channel'])
    tweeters = [output['dac_channel'] for output in _used(plan) if output['role'] in TWEETERS] or None
    reports = [lint_dsp_config(config, tweeter_channels=tweeters, ported_sub_channels=channels, port_tuning_hz=tuning,
                               max_gain_db=0.0) for tuning, channels in (ported or {None: None}).items()]
    found = {name: [item for number, report in enumerate(reports) for item in report[name]
                    if not any(item in earlier[name] for earlier in reports[:number])]
             for name in ('violations', 'warnings')}
    verdict = 'fail' if found['violations'] else 'warn' if found['warnings'] else 'pass'
    return {'verdict': verdict, **found,
            'peak_gain_db': {item['channel']: item['peak_gain_db'] for item in reports[0]['channels']}}


def _yaml_scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, float):                        # never with an exponent
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if isinstance(value, str) and not re.fullmatch(r'[A-Za-z_]\w*', value):
        return json.dumps(value)
    return str(value)


def _yaml_lines(value, indent=0):
    lines, pad = [], ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            lines += [f'{pad}{key}:', *_yaml_lines(item, indent + 2)]
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            lines.append(f'{pad}{key}:')
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                lines += [f'{pad}  - {first.lstrip()}', *rest]
        else:
            lines.append(f'{pad}{key}: {_yaml_scalar(item)}')
    return lines


def _parse_scalar(text):
    if text.startswith('['):
        inner = text[1:-1].strip()
        return [_parse_scalar(part.strip()) for part in inner.split(',')] if inner else []
    if text.startswith('"'):
        return json.loads(text)
    if text in ('true', 'false'):
        return text == 'true'
    if re.fullmatch(r'-?\d+', text):
        return int(text)
    return float(text) if re.fullmatch(r'-?\d+\.\d+', text) else text


def parse_yaml(text):
    """Read back the YAML of ``render_camilladsp_yaml``. This is only the subset that it writes, no general reader."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]

    def block(at, indent):
        if lines[at][1].startswith('- '):
            items = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = indent + 2, lines[at][1][2:]
                item, at = block(at, indent + 2)
                items.append(item)
            return items, at
        found = {}
        while at < len(lines) and lines[at][0] == indent:
            key, colon, rest = lines[at][1].partition(':')
            _require(colon and key not in found, 'the YAML cannot be read back')
            at += 1
            if rest.strip():
                found[key] = _parse_scalar(rest.strip())
            else:
                _require(at < len(lines) and lines[at][0] > indent, 'the YAML cannot be read back')
                found[key], at = block(at, lines[at][0])
        return found, at

    _require(lines, 'the YAML is empty')
    config, end = block(0, 0)
    _require(end == len(lines) and isinstance(config, dict), 'the YAML cannot be read back')
    return config


def render_camilladsp_yaml(config, plan):
    """The YAML of a configuration. It is read back and checked again, so that the text itself is what was verified."""
    text = '\n'.join(_yaml_lines(config)) + '\n'
    again = parse_yaml(text)
    _require(again == config, 'the YAML does not say the same as the configuration')
    assert_safe_config(again, plan)
    return text


# ---- reports -------------------------------------------------------------------------------------
def _tidy(value, digits=4):
    return round(value, digits) + 0.0


def _headroom(output, chain_peak_db):
    gains = [source['gain_db'] for source in output['sources']]
    total = linear_sum(gains)
    worst = 20 * math.log10(total)
    return {'dac_channel': output['dac_channel'], 'role': output['role'], 'label': output['label'],
            'sources': [dict(source) for source in output['sources']], 'linear_sum': _tidy(total, 6),
            'worst_case_db': _tidy(worst), 'margin_db': _tidy(-worst), 'chain_peak_db': chain_peak_db}


def _alignment(output, rate):
    return {'dac_channel': output['dac_channel'], 'role': output['role'], 'label': output['label'],
            'polarity': 'inverted' if output['invert'] else 'normal',
            'inverted_captures': [source['capture'] for source in output['sources'] if source['invert']],
            'delay_ms': output['delay_ms'], 'delay_samples': math.floor(output['delay_ms'] * rate / 1000 + 0.5),
            'trim_db': output['trim_db'], 'limiter_dbfs': output['limiter_dbfs']}


def _warnings(plan):
    """What is accepted, but probably not meant."""
    roles, found = {output['role']: output for output in _used(plan)}, []
    for role, output in roles.items():
        if _corner(output['filters'], 'lowpass') is None:
            if role in SUBS:
                found.append(f'{role} has no low-pass, so it also plays the voice range.')
            elif role in WOOFERS and set(roles) & set(TWEETERS):
                found.append(f'{role} has no low-pass, so it overlaps with the tweeter.')
    return found


def _base(plan, preset, kind):
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'preset': preset, 'label': plan.get('label'), 'verdict': 'pass',
            'ok': True, 'refused': False, 'plan': plan, 'unused_channels': unused_channels(plan)}


def _resolve(plan, preset):
    if (plan is None) == (preset is None):
        _refuse('plan', 'give either a plan or the name of a preset')
    return checked_plan(preset_plan(preset) if plan is None else plan)


def _judge(plan, preset, kind=KIND):
    """(report, configuration, YAML) of a plan that is safe, or DacRoutingError."""
    plan = _resolve(plan, preset)
    config = build_camilladsp_config(plan)
    text = render_camilladsp_yaml(config, plan)
    linter = lint_config(config, plan)
    trouble = [{'rule': 'dsp_linter', 'path': 'camilladsp', 'message': message}
               for message in (*linter['violations'], *linter['warnings'])]
    if trouble or linter['verdict'] != 'pass':
        raise DacRoutingError(trouble)
    peaks = linter.pop('peak_gain_db')
    report = _base(plan, preset, kind)
    report['warnings'] = _warnings(plan)
    report['verdict'] = 'warn' if report['warnings'] else 'pass'
    report['headroom'] = [_headroom(output, peaks[output['dac_channel']]) for output in _used(plan)]
    report['alignment'] = [_alignment(output, plan['sample_rate_hz']) for output in _used(plan)]
    report['linter'] = linter
    report['safety_note'] = SAFETY_NOTE
    return report, config, text


def analyze(plan=None, *, preset=None):
    """The audit of a safe plan: mixer headroom, polarity and delay of every output. An unsafe one raises DacRoutingError."""
    return _judge(plan, preset)[0]


def dsp_config(plan=None, *, preset=None):
    """The report of ``analyze`` with ``camilladsp_yaml``, ``camilladsp_config`` and notes on its use."""
    report, config, text = _judge(plan, preset, KIND + '_config')
    return {**report, 'camilladsp_yaml': text, 'camilladsp_config': config, 'notes': [
        'The DSP linter passes this configuration without violations and warnings.',
        'Set the device names and check with camilladsp --check before use.',
        'Verify every channel with the identify plan before a tweeter is connected.']}


def _identify_band(output):
    """(low, high) in Hz of the identify signal, inside what the filters of the output let through."""
    low, high = IDENTIFY[output['role']][1]
    corner, top = _corner(output['filters'], 'highpass'), _corner(output['filters'], 'lowpass')
    start, end = max(low, corner or 0.0), min(high, top or math.inf)
    if start < end:
        return start, end
    # The usual band of the role is outside of what passes. Without a low-pass, stay near the high-pass.
    start = corner or 10.0
    return start, top or min(4 * start, 22000.0)


def _identify_step(output, level):
    speaker, _ = IDENTIFY[output['role']]
    low, high = _identify_band(output)
    return {
        'dac_channel': output['dac_channel'], 'jack': output['dac_channel'] + 1, 'role': output['role'],
        'label': output['label'], 'expected_speaker': speaker,
        'signal': {'type': 'pink_noise', 'highpass_hz': low, 'lowpass_hz': high, 'filter_order': 4, 'peak_dbfs': level,
                   'seconds': IDENTIFY_SECONDS},
        'expect': f'Only the {speaker} plays, from {_shown(low)} to {_shown(high)} Hz.',
        'stop_if': 'Any other speaker plays, or the sound is harsh or louder than speech.'}


def identify_plan(plan=None, *, preset=None):
    """The steps to check one DAC channel after the other: first the silent ones, and the tweeters last.

    A tweeter comes last because by then every channel that carries bass has been found.
    """
    report = _judge(plan, preset, KIND + '_identify')[0]
    plan, level = report['plan'], report['plan']['identify_level_dbfs']
    names = {output['dac_channel']: output['label'] for output in plan['outputs']}
    steps = [{'dac_channel': channel, 'jack': channel + 1, 'role': UNUSED, 'label': names.get(channel, UNUSED),
              'expected_speaker': None, 'signal': None,
              'expect': 'Silence. The mixer mutes this channel, and nothing is sent to it.',
              'stop_if': 'Anything is heard or a meter moves.'} for channel in report['unused_channels']]
    used = _used(plan)
    for output in sorted(used, key=lambda item: (item['role'] in TWEETERS, item['dac_channel'])):
        steps.append(_identify_step(output, level))
    prepare = ['Switch all amplifiers off, and turn their level controls down.',
               'Disconnect every tweeter that is on an amplifier channel of its own.',
               'Set the volume of the system to its lowest value, and raise it slowly in each step.',
               f'Prepare the signals as files with a peak of {level:g} dBFS, never above '
               f"{SAFETY_LIMITS['identify_level_dbfs'][1]:g} dBFS, and filter them to the band of the step."]
    during = ['Send the signal to one DAC channel only, with digital silence on all others.',
              'Switch on only the amplifier of that channel, and off again after the step.',
              'Connect a tweeter only after all channels before it were right.',
              'If a step is wrong, switch the amplifier off, correct the wiring or the plan, and start again at step 1.']
    keep = ('schema_version', 'kind', 'preset', 'label', 'verdict', 'ok', 'refused', 'warnings', 'unused_channels',
            'safety_note')
    return {**{name: report[name] for name in keep}, 'level_dbfs': level,
            'max_level_dbfs': SAFETY_LIMITS['identify_level_dbfs'][1], 'prepare': prepare, 'rules': during,
            'steps': [{'step': number, **step} for number, step in enumerate(steps, 1)]}


ACTIONS = {'analyze': analyze, 'dsp-config': dsp_config, 'identify-plan': identify_plan}


def _refusal(error, preset=None):
    """The report of a refused plan. A preset that is not known is left out."""
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset if preset in PRESETS else None,
            'verdict': 'fail', 'ok': False, 'refused': True, 'error': error_payload(error), 'safety_note': SAFETY_NOTE}


def list_presets():
    """Every preset with its description, verdict and plan."""
    found = []
    for name, (description, _) in PRESETS.items():
        try:
            verdict, rules = analyze(preset=name)['verdict'], []
        except DacRoutingError as error:
            verdict, rules = 'fail', sorted({item['rule'] for item in error.violations})
        found.append({'name': name, 'description': description, 'verdict': verdict, 'refused': verdict == 'fail',
                      'violated_rules': rules, 'plan': preset_plan(name)})
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_presets', 'presets': found}


def thresholds():
    """Every limit of a plan."""
    def table(limits):
        return {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit, _) in limits.items()}

    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND + '_thresholds',
        'tweeter_highpass': {'min_hz': TWEETER_HPF_FLOOR_HZ, 'roles': list(TWEETERS)},
        'subsonic_highpass': {'min_hz': SUBSONIC_FLOOR_HZ, 'tuning_share': SUBSONIC_FLOOR_SHARE, 'roles': list(SUBS)},
        'mono_sum': {'max_linear_sum': 1.0, 'rounding_allowance_db': SUM_ALLOWANCE_DB,
                     'two_inputs_db': mono_sum_gain_db(2)},
        'safety_limits': table(SAFETY_LIMITS), 'input_limits': table(LIMITS),
        'channels': {'min': CHANNELS[0], 'max': CHANNELS[1]},
        'choices': {'role': list(ROLES), 'filter_type': list(FILTER_TYPES), 'family': list(FAMILIES),
                    'order': list(ORDERS), 'sample_rate_hz': list(SAMPLE_RATES_HZ)},
        'defaults': dict(DEFAULTS)}


# ---- JSON input ----------------------------------------------------------------------------------
def _refuse_input(reason):
    _refuse('plan-file', reason)


def _unique(pairs):
    found = {}
    for name, value in pairs:
        if name in found:
            _refuse_input(f'has the key {ascii(name)[:60]} twice')
        found[name] = value
    return found


def parse_plan(data):
    """The plan in these bytes of JSON, with a limit on the size and without keys that are there twice."""
    if len(data) > MAX_INPUT_BYTES:
        _refuse_input(f'must not have more than {MAX_INPUT_BYTES} bytes')
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=_unique,
                          parse_constant=lambda name: _refuse_input(f'{name} is not a finite number'))
    except DacRoutingError:
        raise
    except (ValueError, RecursionError):                # also bad UTF-8 and an int with thousands of digits
        _refuse_input('is not valid JSON')


def _read_plan(path):
    try:
        if path == '-':
            if sys.stdin is None:
                _refuse_input('there is no standard input')
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        _refuse_input(f"cannot be read ({error.strerror or 'input error'})")
    except DacRoutingError:
        raise
    except ValueError:                                  # a NUL in the path
        _refuse_input('is not a valid file name')
    return parse_plan(data)


# ---- command line --------------------------------------------------------------------------------
def _write(text, stream):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        sink = os.open(os.devnull, os.O_WRONLY)         # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not isinstance(error, BrokenPipeError) and stream is not sys.stderr:     # such as a full disk
            _complain(f"output: cannot be written ({error.strerror or 'output error'})")
            sys.exit(2)


def _emit(text):
    if sys.stdout is not None:
        _write(text, sys.stdout)


def _complain(*lines):
    if sys.stderr is not None:                          # an argument can have escape sequences for the terminal
        texts = [' '.join(line.split()) for line in lines]
        text = '\n  '.join(''.join(char if char.isprintable() else '?' for char in line) for line in texts)
        _write('error: ' + text, sys.stderr)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(message)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    epilog = 'Exit status: 0 safe, 2 invalid or unsafe plan, or wrong arguments.'
    parser = _Parser(prog='python3 -m garage_audio.dac_channel_routing_engine', allow_abbrev=False, epilog=epilog,
                     description='Safe channel routing for multi-channel USB DACs. Read-only.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for command, aliases, text in (
            ('analyze', ['audit'], 'audit a plan: mixer headroom, polarity and delay of every output'),
            ('dsp-config', [], 'print a CamillaDSP 4.1 configuration'),
            ('identify-plan', [], 'print the steps to check every DAC channel safely')):
        sub = commands.add_parser(command, aliases=aliases, help=text, description=text.capitalize() + '.',
                                  allow_abbrev=False, epilog=epilog)
        which = sub.add_mutually_exclusive_group(required=True)
        which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        which.add_argument('--plan-file', metavar='FILE', help='a plan as a JSON object; - is stdin')
        sub.add_argument('--json', action='store_true', help='print JSON')
    for command, text in (('presets', 'list the presets and their verdicts'), ('thresholds', 'print all limits')):
        sub = commands.add_parser(command, help=text, description=text.capitalize() + '.', allow_abbrev=False,
                                  epilog=epilog)
        sub.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _head(report):
    name = ' / '.join(name for name in (report['preset'], report['label']) if name)
    return f"DAC routing: {report['verdict'].upper()}" + (f' ({name})' if name else '')


def _table(title, rows):
    """The title and the lines of a table. Every column is as wide as its longest cell."""
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    return [title, *('  ' + '  '.join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows)]


def _named(channel, output):
    """The first columns of a table: the channel, and the role with a label that says more."""
    label = output['label']
    return str(channel), output['role'] + (f' ({label})' if label != output['role'] else '')


def _summary_lines(report):
    plan, unused = report['plan'], report['unused_channels']
    names = {output['dac_channel']: output for output in plan['outputs']}
    routing = []
    for output in _used(plan):
        routing.append((*_named(output['dac_channel'], output), ' + '.join(
            f"{'-' if source['invert'] else ''}in{source['capture']} at {source['gain_db']:g} dB"
            for source in output['sources'])))
    for channel in unused:
        routing.append((*_named(channel, names.get(channel, {'role': UNUSED, 'label': UNUSED})), 'muted'))
    routing.sort(key=lambda row: int(row[0]))
    return [_head(report), f"  {plan['total_outputs']} DAC outputs, {plan['total_outputs'] - len(unused)} used, "
            f"{len(unused)} muted; {plan['capture_channels']} capture channels at {plan['sample_rate_hz']} Hz",
            *_table('Routing:', [('ch', 'role', 'sources'), *routing])]


def _analysis_text(report):
    headroom = [('ch', 'role', 'linear sum', 'worst case', 'margin', 'chain peak')]
    headroom += [(*_named(item['dac_channel'], item), f"{item['linear_sum']:.4f}", f"{item['worst_case_db']:.2f} dB",
                  f"{item['margin_db']:.2f} dB", f"{item['chain_peak_db']:.2f} dB") for item in report['headroom']]
    matrix = [('ch', 'role', 'polarity', 'delay', 'samples', 'trim', 'limiter')]
    matrix += [(*_named(item['dac_channel'], item),
                item['polarity'] + (f" (in{', in'.join(map(str, item['inverted_captures']))} inverted)"
                                    if item['inverted_captures'] else ''),
                f"{item['delay_ms']:g} ms", str(item['delay_samples']), f"{item['trim_db']:g} dB",
                f"{item['limiter_dbfs']:g} dBFS") for item in report['alignment']]
    return '\n'.join([
        *_summary_lines(report), *_table('Mixer headroom, all inputs at full scale with the worst polarity:', headroom),
        *_table('Polarity and delay:', matrix),
        f"DSP linter: {len(report['linter']['violations'])} violations, {len(report['linter']['warnings'])} warnings",
        *(f'Warning: {text}' for text in report['warnings']), report['safety_note']])


def _config_text(report):
    """YAML with everything else as comments, so that it can be written to a file as it is."""
    notes = [*_summary_lines(report), *(f'Warning: {text}' for text in report['warnings']), *report['notes']]
    return '\n'.join([*(f'# {line}' for line in notes), *report['camilladsp_yaml'].splitlines()])


def _identify_text(report):
    lines = [_head(report), f"Channel identify plan at {report['level_dbfs']:g} dBFS peak "
             f"(never above {report['max_level_dbfs']:g} dBFS)", 'Before:', *(f'  - {text}' for text in report['prepare']),
             'In every step:', *(f'  - {text}' for text in report['rules']), 'Steps:']
    for step in report['steps']:
        channel, name = _named(step['dac_channel'], step)
        signal = step['signal']
        lines.append(f"  {step['step']}. DAC channel {channel} (jack {step['jack']}), {name}")
        lines.append('     Send:   ' + ('nothing' if signal is None else
                     f"pink noise, high-pass {_shown(signal['highpass_hz'])} Hz, low-pass {_shown(signal['lowpass_hz'])} "
                     f"Hz, {signal['peak_dbfs']:g} dBFS peak, {signal['seconds']} s"))
        lines += [f"     Expect: {step['expect']}", f"     Stop:   {step['stop_if']}"]
    return '\n'.join([*lines, *(f'Warning: {text}' for text in report['warnings']), report['safety_note']])


_TEXTS = {'analyze': _analysis_text, 'dsp-config': _config_text, 'identify-plan': _identify_text}


def _thresholds_text(limits):
    lines = ['Refused if violated:',
             f'  Tweeter high-pass       at least {TWEETER_HPF_FLOOR_HZ:g} Hz, and only one source',
             f'  Ported sub high-pass    at least the higher of {SUBSONIC_FLOOR_HZ:g} Hz and {SUBSONIC_FLOOR_SHARE:g} of '
             'the tuning',
             f'  Sum of linear gains     at most 1.0, {mono_sum_gain_db(2):g} dB for each of two inputs',
             '  Unused DAC channels     always muted in the mixer',
             '  Limiter                 the last filter of every used output',
             'Accepted values (outside is an error):']
    lines += [f"  {name:<22}  {item['min']:g} to {item['max']:g} {item['unit']}".rstrip()
              for name, item in {**limits['safety_limits'], **limits['input_limits']}.items()]
    lines.append(f"  {'channels':<22}  {CHANNELS[0]} to {CHANNELS[1]}")
    return '\n'.join(lines + [f"  {name:<22}  {', '.join(map(str, allowed))}"
                              for name, allowed in limits['choices'].items()])


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _execute(options):
    """The text to print."""
    command, as_json = options['command'], options['json']
    if command == 'thresholds':
        return _dump(thresholds()) if as_json else _thresholds_text(thresholds())
    if command == 'presets':
        found = list_presets()
        return _dump(found) if as_json else '\n'.join(
            f"{item['verdict'].upper()}  {item['name']:<27} {item['description']}" for item in found['presets'])
    command = 'analyze' if command == 'audit' else command
    if options['plan_file'] is not None:
        report = ACTIONS[command](_read_plan(options['plan_file']))
    else:
        report = ACTIONS[command](preset=options['preset'])
    return _dump(report) if as_json else _TEXTS[command](report)


def main(argv=None):
    """Run a command and print its result. 0 is safe, 2 an invalid or unsafe plan.

    A refusal lists every violated rule on stderr, or with ``--json`` in an object on stdout and nothing on stderr.
    """
    options = vars(_parser().parse_args(argv))
    try:
        text = _execute(options)
    except DacRoutingError as error:
        if options['json']:
            _emit(_dump(_refusal(error, options.get('preset'))))
        else:
            _complain(error.message, *map(_violation_text, error.violations))
        return 2
    _emit(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
