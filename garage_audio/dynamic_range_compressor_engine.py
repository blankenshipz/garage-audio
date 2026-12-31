"""Late-night dynamic range control: a zero-makeup downward compressor and PLR guardrail engine (stdlib only).

``analyze`` judges a compressor setting for a program, ``curve`` tabulates its static transfer curve, ``compare`` judges
the same program at several ratios, and ``dsp_config`` builds a CamillaDSP 4.1 configuration. Each takes the fields in
FIELDS as keyword arguments, and an optional ``preset``. They return plain JSON types.

Transfer curve, for an input level x, threshold T, ratio R and knee width W, all in dB:

* Hard knee (W = 0): y = x up to T, and y = T + (x - T) / R above.
* Soft knee: y = x up to T - W/2, y = T + (x - T) / R from T + W/2, and between them
  y = x + (1/R - 1) * (x - T + W/2)^2 / (2 W). Value and slope are continuous at both ends of the knee.
* The makeup gain, which is never above 0 dB, is added to y. Gain reduction = y - x without the makeup gain, and is never
  above 0.
* The levels of a program are put on this curve as they are. Attack and release do not enter it: a short peak that is
  over before the attack is compressed less than the curve says.

Program:

* PLR = peak - average level (peak to loudness ratio), before and after the curve.
* Quiet passage in dBA = its level after the curve + spl_offset_dba, the dBA that a level of 0 dBFS has at the listener.
  Its margin is this less noise_floor_dba. The compressor never lifts it, as there is no makeup gain.

Verdicts, from values that are not rounded; meeting a limit exactly is within it:

* Quiet passage: margin below 10 dB WARN, below 0 dB FAIL.
* Continuous gain reduction, the one at the average level: above 12 dB WARN, above 24 dB FAIL.
* PLR after compression: below 6 dB WARN, below 3 dB FAIL, only if the compressor made it smaller.
* Pumping: a release of 100 ms or less with bass_content heavy WARN, if there is gain reduction at the peak level. A
  release this short follows single bass notes. One below 50 ms is refused.
* Output peak above the limiter ceiling: WARN, as the limiter then clips it.
* Every check is made with the soft knee and with the hard one that CamillaDSP has. The worse verdict counts, and its
  message says so if it is that of the hard knee.

Refused as invalid with exit status 2, never a mere FAIL: a makeup, EQ or shelf gain above 0 dB, a shelf Q above 0.7071,
a limiter outside -12.0 to -0.1 dBFS, a sweep above -12 dBFS, an identify tone above -20 dBFS, a bi-amped tweeter
high-pass below 800 Hz or missing, a subwoofer delay outside 0 to 20 ms, playback above 240 min, and every other value
outside LIMITS, a bool, a text, NaN or infinity for a number. The preset unsafe-positive-makeup-gain-fail shows this. With
several runs, such as ``--all``, a refused run has the verdict ``fail`` and ``refused``, and the exit status is 2.

CamillaDSP:

* Its Compressor has a HARD knee. The soft knee is only modelled here; the emitted compressor reduces the level up to
  W * (1 - 1/R) / 8 dB less, at the threshold. ``native_hard_knee`` has the results without the knee.
* Its detector follows the SUM of the two input channels. The same signal on both reads 6.02 dB higher than one channel,
  so the compressor starts up to 6.02 dB earlier than the threshold says. Signals of opposite polarity cancel and are not
  compressed. The limiter does not depend on this.
* EQ and shelf come before the compressor, so the levels of the program are the ones after them. Then come the
  crossovers and the delay, and the Limiter is the last step of every output. volume_limit is 0 dB, so that the volume
  control of CamillaDSP cannot boost either.
* The DSP linter of this repository does not evaluate processors, and fails every configuration with an active one. Both
  reports are returned: that of the configuration as it is, and that of its static equivalent, in which a Gain of
  makeup_gain_db stands for the compressor. This is its highest possible gain.
* There is no configuration for a verdict of FAIL.

Read-only: nothing here opens an audio device or a network connection, plays or applies a setting. Only ``--input`` reads
a file. Exit status of the command: 0 pass or warn, 1 fail, 2 invalid input, also if the reader of the output leaves
early. It is 2 as well if the output cannot be written, for example to a full disk.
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
KIND = 'dynamic_range_compressor'

TOLERANCE = 1e-9                                    # so that float noise does not decide right on a limit
WARN_QUIET_MARGIN_DB, FAIL_QUIET_MARGIN_DB = 10.0, 0.0
WARN_REDUCTION_DB, FAIL_REDUCTION_DB = 12.0, 24.0
WARN_PLR_DB, FAIL_PLR_DB = 6.0, 3.0
FAST_RELEASE_MS = 100.0
DETECTOR_SUM_DB = 20 * math.log10(2)
COMPARE_RATIOS = (1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 10.0)
CURVE_LOW_DBFS, CURVE_HIGH_DBFS = -60, 0
CURVE_STEPS_DB = (1, 2, 3, 5, 6, 10)

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'threshold_dbfs': (-40.0, -1.0, 'dBFS'), 'ratio': (1.0, 10.0, ''), 'soft_knee_db': (0.0, 12.0, 'dB'),
    'attack_ms': (1.0, 100.0, 'ms'), 'release_ms': (50.0, 2000.0, 'ms'), 'peak_dbfs': (-120.0, 0.0, 'dBFS'),
    'average_dbfs': (-120.0, 0.0, 'dBFS'), 'quiet_dbfs': (-120.0, 0.0, 'dBFS'),
    'spl_offset_dba': (40.0, 140.0, 'dBA'), 'noise_floor_dba': (0.0, 110.0, 'dBA'),
    'eq_freq_hz': (20.0, 20000.0, 'Hz'), 'eq_q': (0.1, 10.0, ''), 'shelf_freq_hz': (20.0, 500.0, 'Hz'),
    'sub_crossover_hz': (40.0, 200.0, 'Hz')}
SAFETY_LIMITS = {
    'makeup_gain_db': (-40.0, 0.0, 'dB'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'eq_gain_db': (-40.0, 0.0, 'dB'),
    'shelf_gain_db': (-40.0, 0.0, 'dB'), 'shelf_q': (0.1, 0.7071, ''), 'sweep_dbfs': (-120.0, -12.0, 'dBFS'),
    'identify_dbfs': (-120.0, -20.0, 'dBFS'), 'tweeter_hpf_hz': (800.0, 20000.0, 'Hz'),
    'sub_delay_ms': (0.0, 20.0, 'ms'), 'playback_minutes': (0.0, 240.0, 'min')}
NUMBERS = {**LIMITS, **SAFETY_LIMITS}
CHOICES = {'bass_content': ('light', 'normal', 'heavy'), 'speaker_mode': ('stereo', '2.1', 'biamp'),
           'sample_format': ('S16_LE', 'S24_3_LE', 'S32_LE')}
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
FIELDS = ('label', *NUMBERS, *CHOICES, 'sample_rate_hz')
# tweeter_hpf_hz has no default on purpose: with biamp it must be stated.
DEFAULTS = {
    'threshold_dbfs': -24.0, 'ratio': 2.5, 'soft_knee_db': 6.0, 'attack_ms': 10.0, 'release_ms': 250.0,
    'peak_dbfs': -3.0, 'average_dbfs': -20.0, 'quiet_dbfs': -45.0, 'spl_offset_dba': 95.0, 'noise_floor_dba': 35.0,
    'eq_freq_hz': 100.0, 'eq_q': 1.0, 'shelf_freq_hz': 80.0, 'sub_crossover_hz': 80.0, 'makeup_gain_db': 0.0,
    'limiter_dbfs': -1.0, 'eq_gain_db': 0.0, 'shelf_gain_db': 0.0, 'shelf_q': 0.7071, 'sweep_dbfs': -12.0,
    'identify_dbfs': -20.0, 'sub_delay_ms': 0.0, 'playback_minutes': 120.0, 'bass_content': 'normal',
    'speaker_mode': 'stereo', 'sample_format': 'S32_LE', 'sample_rate_hz': 48000}

MAX_INPUT_BYTES = 65536
MAX_DEPTH = 8
MAX_RUNS = 64
SAFETY_NOTE = 'Read-only: nothing was changed and no sound was played.'

PRESETS = {
    'late-night-garage-jazz': ('Jazz at low volume after the neighbors have gone to bed.', {
        'threshold_dbfs': -28.0, 'ratio': 2.5, 'soft_knee_db': 8.0, 'attack_ms': 15.0, 'release_ms': 350.0,
        'peak_dbfs': -4.0, 'average_dbfs': -22.0, 'quiet_dbfs': -46.0, 'spl_offset_dba': 90.0, 'noise_floor_dba': 30.0,
        'limiter_dbfs': -3.0, 'shelf_gain_db': -3.0, 'playback_minutes': 180.0}),
    'late-night-movie-dialogue': ('Movie with loud effects held down to the dialogue, with a subwoofer.', {
        'threshold_dbfs': -30.0, 'ratio': 4.0, 'soft_knee_db': 6.0, 'attack_ms': 5.0, 'release_ms': 400.0,
        'peak_dbfs': -2.0, 'average_dbfs': -27.0, 'quiet_dbfs': -42.0, 'spl_offset_dba': 90.0, 'noise_floor_dba': 32.0,
        'limiter_dbfs': -3.0, 'speaker_mode': '2.1', 'sub_delay_ms': 4.5, 'shelf_gain_db': -6.0,
        'playback_minutes': 150.0}),
    'woodshop-dust-collector-podcast': ('Podcast over the noise of a dust collector, speech only.', {
        'threshold_dbfs': -26.0, 'ratio': 2.4, 'soft_knee_db': 4.0, 'attack_ms': 5.0, 'release_ms': 200.0,
        'peak_dbfs': -5.0, 'average_dbfs': -20.0, 'quiet_dbfs': -28.0, 'spl_offset_dba': 112.0,
        'noise_floor_dba': 72.0, 'limiter_dbfs': -2.0, 'bass_content': 'light', 'playback_minutes': 60.0}),
    'gentle-workshop-rock-leveler': ('Rock at working level on bi-amped speakers, gently leveled.', {
        'threshold_dbfs': -18.0, 'ratio': 2.0, 'soft_knee_db': 6.0, 'attack_ms': 20.0, 'release_ms': 300.0,
        'peak_dbfs': -1.0, 'average_dbfs': -14.0, 'quiet_dbfs': -30.0, 'spl_offset_dba': 98.0, 'noise_floor_dba': 50.0,
        'speaker_mode': 'biamp', 'tweeter_hpf_hz': 2200.0}),
    'transparent-audiophile-bypass': ('Ratio 1: nothing is compressed, only the limiter guards the output.', {
        'threshold_dbfs': -1.0, 'ratio': 1.0, 'soft_knee_db': 0.0, 'attack_ms': 10.0, 'release_ms': 250.0,
        'peak_dbfs': -1.0, 'average_dbfs': -21.0, 'quiet_dbfs': -50.0, 'spl_offset_dba': 100.0,
        'noise_floor_dba': 30.0, 'limiter_dbfs': -0.5}),
    'sub-heavy-fast-release-pump-warn': ('Bass-heavy electronic music with a release that is too short.', {
        'threshold_dbfs': -20.0, 'ratio': 4.0, 'soft_knee_db': 0.0, 'attack_ms': 2.0, 'release_ms': 60.0,
        'peak_dbfs': -1.0, 'average_dbfs': -14.0, 'quiet_dbfs': -30.0, 'spl_offset_dba': 98.0, 'noise_floor_dba': 45.0,
        'bass_content': 'heavy', 'speaker_mode': '2.1', 'sub_delay_ms': 6.0}),
    'overcompressed-squashed-warn': ('Low threshold and high ratio: over 12 dB of reduction all the time.', {
        'threshold_dbfs': -38.0, 'ratio': 4.0, 'soft_knee_db': 6.0, 'attack_ms': 3.0, 'release_ms': 250.0,
        'peak_dbfs': -3.0, 'average_dbfs': -20.0, 'quiet_dbfs': -40.0, 'spl_offset_dba': 100.0,
        'noise_floor_dba': 35.0}),
    'unsafe-positive-makeup-gain-fail': ('Makeup gain of +6 dB. It is refused, with exit status 2.', {
        'threshold_dbfs': -24.0, 'ratio': 4.0, 'soft_knee_db': 6.0, 'attack_ms': 10.0, 'release_ms': 250.0,
        'makeup_gain_db': 6.0})}


class DynamicRangeCompressorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a DynamicRangeCompressorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                           # an int that is too large for a float
        return False


def _finite(value, name):
    if not _is_finite(value):
        raise DynamicRangeCompressorError(f'{name}: must be a finite number')
    return float(value) + 0.0                       # no -0.0


def _number(value, name):
    low, high, unit = NUMBERS[name]
    if not _is_finite(value) or not low <= value <= high:
        raise DynamicRangeCompressorError(
            f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise DynamicRangeCompressorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _sample_rate(value):
    if type(value) is not int or value not in SAMPLE_RATES:
        raise DynamicRangeCompressorError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES))}")
    return value


def _label(value):
    if type(value) is not str or not 0 < len(value) <= 60 or not (value.isascii() and value.isprintable()):
        raise DynamicRangeCompressorError('label: must be 1 to 60 printable ASCII characters')
    return value


def _known(values):
    for name in values:
        if name not in FIELDS:
            raise DynamicRangeCompressorError(f'{ascii(name)[:60]}: is not a known field')


def _merge(preset, values):
    """The stated values, on top of those of the preset. None counts as not stated."""
    _known(values)
    base = {} if preset is None else PRESETS[_choice(preset, 'preset', PRESETS)][1]
    return {**base, **{name: value for name, value in values.items() if value is not None}}


def _setup(stated):
    """The checked fields with the defaults, and the names of those that are assumed."""
    setup = {}
    for name in FIELDS:
        value = stated.get(name, DEFAULTS.get(name))
        if value is None:
            continue
        if name in NUMBERS:
            setup[name] = _number(value, name)
        elif name in CHOICES:
            setup[name] = _choice(value, name, CHOICES[name])
        else:
            setup[name] = _sample_rate(value) if name == 'sample_rate_hz' else _label(value)
    if not setup['quiet_dbfs'] <= setup['average_dbfs'] <= setup['peak_dbfs']:
        raise DynamicRangeCompressorError('average_dbfs: must not be below quiet_dbfs or above peak_dbfs')
    if setup['playback_minutes'] == 0:
        raise DynamicRangeCompressorError('playback_minutes: must be above 0 and at most 240 min')
    if setup['speaker_mode'] == 'biamp' and 'tweeter_hpf_hz' not in setup:
        raise DynamicRangeCompressorError('tweeter_hpf_hz: is needed with speaker_mode biamp, at least 800 Hz')
    return setup, [name for name in DEFAULTS if name not in stated]


# ---- transfer curve ------------------------------------------------------------------------------
def gain_reduction_db(input_dbfs, threshold_dbfs, ratio, soft_knee_db=0.0):
    """What the compressor adds to a level in dB, without makeup gain. Never above 0."""
    level = _finite(input_dbfs, 'input_dbfs')
    threshold, knee = _number(threshold_dbfs, 'threshold_dbfs'), _number(soft_knee_db, 'soft_knee_db')
    slope = 1 / _number(ratio, 'ratio') - 1
    over = level - threshold
    if over <= -knee / 2:
        return 0.0
    if over >= knee / 2:
        return slope * over + 0.0
    return slope * (over + knee / 2) ** 2 / (2 * knee) + 0.0


def output_dbfs(input_dbfs, threshold_dbfs, ratio, soft_knee_db=0.0, makeup_gain_db=0.0):
    """The level after the compressor and its makeup gain, which is at most 0 dB."""
    reduction = gain_reduction_db(input_dbfs, threshold_dbfs, ratio, soft_knee_db)
    return input_dbfs + reduction + _number(makeup_gain_db, 'makeup_gain_db')


def knee_difference_db(ratio, soft_knee_db):
    """How much more a soft knee reduces than a hard one at most, which is at the threshold."""
    return _number(soft_knee_db, 'soft_knee_db') * (1 - 1 / _number(ratio, 'ratio')) / 8


# ---- judging -------------------------------------------------------------------------------------
def _worst(verdicts):
    return max(verdicts, key=('pass', 'warn', 'fail').index, default='pass')


def _below(value, warn, fail):
    return 'fail' if value < fail - TOLERANCE else 'warn' if value < warn - TOLERANCE else 'pass'


def quiet_margin_verdict(margin_db):
    return _below(_finite(margin_db, 'margin_db'), WARN_QUIET_MARGIN_DB, FAIL_QUIET_MARGIN_DB)


def reduction_verdict(reduction_db):
    """For the gain reduction at the average level, a number that is 0 or negative."""
    return _below(_finite(reduction_db, 'reduction_db'), -WARN_REDUCTION_DB, -FAIL_REDUCTION_DB)


def plr_verdict(plr_in_db, plr_out_db):
    before, after = _finite(plr_in_db, 'plr_in_db'), _finite(plr_out_db, 'plr_out_db')
    return _below(after, WARN_PLR_DB, FAIL_PLR_DB) if after < before - TOLERANCE else 'pass'


def pumping_verdict(release_ms, bass_content, peak_reduction_db):
    release = _number(release_ms, 'release_ms')
    heavy = _choice(bass_content, 'bass_content', CHOICES['bass_content']) == 'heavy'
    active = _finite(peak_reduction_db, 'peak_reduction_db') < -TOLERANCE
    return 'warn' if heavy and active and release <= FAST_RELEASE_MS + TOLERANCE else 'pass'


def _measure(setup, knee):
    """The results that are not rounded, with this width of the knee."""
    curve = setup['threshold_dbfs'], setup['ratio'], knee
    result = {}
    for name in ('peak', 'average', 'quiet'):
        level = setup[name + '_dbfs']
        result[name + '_reduction_db'] = gain_reduction_db(level, *curve)
        result[name + '_out_dbfs'] = output_dbfs(level, *curve, setup['makeup_gain_db'])
    result['plr_in_db'] = setup['peak_dbfs'] - setup['average_dbfs']
    result['plr_out_db'] = result['peak_out_dbfs'] - result['average_out_dbfs']
    result['plr_reduction_db'] = result['plr_in_db'] - result['plr_out_db']
    result['quiet_dba'] = result['quiet_out_dbfs'] + setup['spl_offset_dba']
    result['quiet_margin_db'] = result['quiet_dba'] - setup['noise_floor_dba']
    result['limiter_overshoot_db'] = max(result['peak_out_dbfs'] - setup['limiter_dbfs'], 0.0)
    return result


def _shown(value):
    """One decimal, and never -0.0."""
    return f'{round(value, 1) + 0.0:.1f}'


def _findings(setup, result):
    over = result['limiter_overshoot_db']
    pumping = pumping_verdict(setup['release_ms'], setup['bass_content'], result['peak_reduction_db'])
    found = (
        ('quiet_passage', quiet_margin_verdict(result['quiet_margin_db']),
         f"The quiet passage is {_shown(result['quiet_margin_db'])} dB above the noise floor (at least "
         f'{WARN_QUIET_MARGIN_DB:g} dB is wanted).',
         'Lower the noise or raise the volume at the amplifier. Do not add makeup gain.'),
        ('continuous_reduction', reduction_verdict(result['average_reduction_db']),
         f"The gain reduction at the average level is {_shown(-result['average_reduction_db'])} dB (at most "
         f'{WARN_REDUCTION_DB:g} dB).', 'Raise the threshold or lower the ratio, so that only the loud parts are reduced.'),
        ('plr', plr_verdict(result['plr_in_db'], result['plr_out_db']),
         f"The peak to loudness ratio goes from {_shown(result['plr_in_db'])} to {_shown(result['plr_out_db'])} dB (at least "
         f'{WARN_PLR_DB:g} dB is wanted after compression).', 'Lower the ratio to keep the dynamics.'),
        ('pumping', pumping,
         f"The release is {setup['release_ms']:g} ms with {setup['bass_content']} bass"
         + (', so the level can be heard pumping with the bass notes.' if pumping == 'warn' else '.'),
         f'Use a release above {FAST_RELEASE_MS:g} ms, better 200 ms or more.'),
        ('limiter', 'warn' if over > TOLERANCE else 'pass',
         f"The peak comes out at {_shown(result['peak_out_dbfs'])} dBFS, and the limiter is at {setup['limiter_dbfs']:g} dBFS"
         + (', so it clips the peaks.' if over > TOLERANCE else '.'),
         'Lower the makeup gain or the threshold, so that the limiter stays idle.'))
    return [{'check': check, 'verdict': verdict, 'message': message, 'advice': None if verdict == 'pass' else advice}
            for check, verdict, message, advice in found]


def _worse_findings(setup, result, native):
    """The findings with the soft knee, or with the hard knee of CamillaDSP where that gives a worse verdict."""
    found = []
    for soft, hard in zip(_findings(setup, result), _findings(setup, native)):
        if _worst([soft['verdict'], hard['verdict']]) != soft['verdict']:
            soft = {**hard, 'message': hard['message'] + ' This is with the hard knee of CamillaDSP.'}
        found.append(soft)
    return found


def _tidy(values):
    return {name: round(value, 6) + 0.0 for name, value in values.items()}


def _judge(stated, preset):
    """(setup, report) of one run."""
    setup, assumed = _setup(stated)
    result, native = _measure(setup, setup['soft_knee_db']), _measure(setup, 0.0)
    findings = _worse_findings(setup, result, native)
    verdict = _worst([item['verdict'] for item in findings])
    return setup, {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'label': setup.get('label'),
        'verdict': verdict, 'ok': verdict != 'fail', 'refused': False, 'inputs': setup, 'assumed': assumed,
        'results': _tidy(result), 'findings': findings,
        'native_hard_knee': {**_tidy(native),
                             'largest_difference_db': round(knee_difference_db(setup['ratio'], setup['soft_knee_db']), 6)},
        'recommendations': [item['advice'] for item in findings if item['advice']], 'safety_note': SAFETY_NOTE}


def analyze(preset=None, **values):
    """The report of one compressor setting for one program."""
    return _judge(_merge(preset, values), preset)[1]


def curve(preset=None, step_db=3, **values):
    """The report of ``analyze`` with the transfer curve from -60 to 0 dBFS as ``points``."""
    if type(step_db) is not int or step_db not in CURVE_STEPS_DB:
        raise DynamicRangeCompressorError(f"step_db: must be one of {', '.join(map(str, CURVE_STEPS_DB))}")
    setup, report = _judge(_merge(preset, values), preset)
    points = []
    for level in range(CURVE_LOW_DBFS, CURVE_HIGH_DBFS + 1, step_db):
        shape = setup['threshold_dbfs'], setup['ratio']
        points.append(_tidy({
            'input_dbfs': level,
            'output_dbfs': output_dbfs(level, *shape, setup['soft_knee_db'], setup['makeup_gain_db']),
            'gain_reduction_db': gain_reduction_db(level, *shape, setup['soft_knee_db']),
            'native_output_dbfs': output_dbfs(level, *shape, 0.0, setup['makeup_gain_db'])}))
    return {**report, 'step_db': step_db, 'points': points}


def compare(preset=None, **values):
    """The report of ``analyze`` with the same program at other ratios as ``ratios``. The verdict is of the stated one."""
    stated = _merge(preset, values)
    setup, report = _judge(stated, preset)
    rows = []
    for ratio in sorted({*COMPARE_RATIOS, setup['ratio']}):
        other = _judge({**stated, 'ratio': ratio}, preset)[1]
        rows.append({'ratio': ratio, 'stated': ratio == setup['ratio'], 'verdict': other['verdict'],
                     'missed': [item['check'] for item in other['findings'] if item['verdict'] != 'pass'],
                     **{name: other['results'][name] for name in ('peak_out_dbfs', 'average_reduction_db', 'plr_out_db',
                                                                  'quiet_margin_db')}})
    return {**report, 'ratios': rows}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _filter(kind, **parameters):
    return {'type': kind, 'parameters': {name: round(value, 6) + 0.0 if type(value) is float else value
                                         for name, value in parameters.items()}}


def _outputs(setup):
    """(number of outputs, the names of the filters of each)."""
    if setup['speaker_mode'] == 'biamp':
        return 4, [['woofer_lowpass']] * 2 + [['tweeter_highpass']] * 2
    if setup['speaker_mode'] == '2.1':
        return 3, [['main_highpass']] * 2 + [['sub_lowpass', 'sub_delay']]
    return 2, [[], []]


def build_camilladsp_config(setup):
    """The configuration of a checked setup as a dict."""
    count, chains = _outputs(setup)
    filters, before = {}, []
    if setup['eq_gain_db'] < 0:
        before.append('eq_cut')
        filters['eq_cut'] = _filter('Biquad', type='Peaking', freq=setup['eq_freq_hz'], gain=setup['eq_gain_db'],
                                    q=setup['eq_q'])
    if setup['shelf_gain_db'] < 0:
        before.append('low_shelf_cut')
        filters['low_shelf_cut'] = _filter('Biquad', type='Lowshelf', freq=setup['shelf_freq_hz'],
                                           gain=setup['shelf_gain_db'], q=setup['shelf_q'])
    mixers = {}
    if setup['speaker_mode'] == 'biamp':
        corner = setup['tweeter_hpf_hz']
        filters['woofer_lowpass'] = _filter('BiquadCombo', type='LinkwitzRileyLowpass', freq=corner, order=4)
        filters['tweeter_highpass'] = _filter('BiquadCombo', type='LinkwitzRileyHighpass', freq=corner, order=4)
        mixers['split'] = _mixer([[(0, 0.0)], [(1, 0.0)], [(0, 0.0)], [(1, 0.0)]])
    elif setup['speaker_mode'] == '2.1':
        corner = setup['sub_crossover_hz']
        filters['main_highpass'] = _filter('BiquadCombo', type='LinkwitzRileyHighpass', freq=corner, order=4)
        filters['sub_lowpass'] = _filter('BiquadCombo', type='LinkwitzRileyLowpass', freq=corner, order=4)
        filters['sub_delay'] = _filter('Delay', delay=setup['sub_delay_ms'], unit='ms')
        mixers['split'] = _mixer([[(0, 0.0)], [(1, 0.0)], [(0, -6.0206), (1, -6.0206)]])
    filters['output_limiter'] = _filter('Limiter', clip_limit=setup['limiter_dbfs'], soft_clip=False)
    config = {
        'devices': {
            'samplerate': setup['sample_rate_hz'], 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:Loopback,1', 'format': setup['sample_format']},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:0', 'format': setup['sample_format']}},
        'filters': filters,
        'processors': {'night_compressor': _filter(
            'Compressor', channels=2, attack=setup['attack_ms'] / 1000, release=setup['release_ms'] / 1000,
            threshold=setup['threshold_dbfs'], factor=setup['ratio'], makeup_gain=setup['makeup_gain_db'])},
        'pipeline': [{'type': 'Filter', 'channels': [channel], 'names': list(before)}
                     for channel in range(2) if before]}
    config['pipeline'].append({'type': 'Processor', 'name': 'night_compressor'})
    if mixers:
        config['mixers'] = mixers
        config['pipeline'].append({'type': 'Mixer', 'name': 'split'})
    config['pipeline'] += [{'type': 'Filter', 'channels': [channel], 'names': [*names, 'output_limiter']}
                           for channel, names in enumerate(chains)]
    return config


def _mixer(outputs):
    return {'channels': {'in': 2, 'out': len(outputs)}, 'mapping': [
        {'dest': number, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in sources]}
        for number, sources in enumerate(outputs)]}


def static_equivalent(config):
    """The configuration with a Gain of the makeup gain instead of each compressor: the most that this one can do."""
    config = copy.deepcopy(config)
    processors = config.pop('processors')
    for step in config['pipeline']:
        if step['type'] == 'Processor':
            parameters = processors[step.pop('name')]['parameters']
            config['filters']['compressor_worst_case'] = _filter('Gain', gain=parameters['makeup_gain'])
            step.update(type='Filter', channels=list(range(parameters['channels'])), names=['compressor_worst_case'])
    return config


def lint_config(config, speaker_mode='stereo'):
    """The report of the DSP linter of this repository."""
    options = {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]} if speaker_mode == 'biamp' else {}
    return lint_dsp_config(config, max_gain_db=0.0, **options)


def _require(condition, message):
    if not condition:
        raise DynamicRangeCompressorError(f'camilladsp: {message}', 'unsafe_config')


def _allowed(value, field):
    low, high, _ = NUMBERS[field]
    return _is_finite(value) and low <= value <= high


def assert_safe_config(config, speaker_mode='stereo'):
    """Check the rules of this engine on a finished configuration, whatever it was built from."""
    _choice(speaker_mode, 'speaker_mode', CHOICES['speaker_mode'])
    try:
        _check_config(config, speaker_mode)
    except (AttributeError, IndexError, KeyError, TypeError):       # a part is missing or of another type
        _require(False, 'the configuration is not complete')


def _check_config(config, speaker_mode):
    devices, filters = config['devices'], config['filters']
    limit = devices.get('volume_limit')
    _require(_is_finite(limit) and limit <= 0, 'volume_limit must be 0 dB or below')
    for side in ('capture', 'playback'):
        _require(devices[side]['format'] in CHOICES['sample_format'], f'the {side} format is not a known one')
    for name, item in filters.items():
        kind, parameters = item['type'], item['parameters']
        _require(kind in ('Biquad', 'BiquadCombo', 'Delay', 'Gain', 'Limiter'), f'{name}: {kind} is not allowed')
        if 'gain' in parameters or kind == 'Gain':
            _require(_allowed(parameters.get('gain'), 'eq_gain_db') and 'scale' not in parameters,
                     f'{name}: the gain must be 0 dB or below')
        if kind == 'Biquad':
            _require(parameters['type'] in ('Peaking', 'Lowshelf'), f'{name}: is not a cut')
            if parameters['type'] == 'Lowshelf':
                _require(_allowed(parameters.get('q'), 'shelf_q'), f'{name}: the Q of a shelf must be 0.7071 or below')
        elif kind == 'BiquadCombo':                 # others, like GraphicEqualizer, can boost without a gain of that name
            _require(parameters['type'] in ('LinkwitzRileyLowpass', 'LinkwitzRileyHighpass'),
                     f'{name}: is not a Linkwitz-Riley crossover')
        elif kind == 'Delay':
            _require(_allowed(parameters.get('delay'), 'sub_delay_ms') and parameters.get('unit') == 'ms',
                     f'{name}: the delay must be 0 to 20 ms')
        elif kind == 'Limiter':
            _require(_allowed(parameters.get('clip_limit'), 'limiter_dbfs'), f'{name}: must be from -12 to -0.1 dBFS')
    for name, mixer in config.get('mixers', {}).items():
        sources = [source for output in mixer['mapping'] for source in output['sources']]
        _require(all(_allowed(source.get('gain'), 'eq_gain_db') for source in sources), f'{name}: a gain is above 0 dB')
        _require(not any('scale' in source for source in sources), f'{name}: a gain must be in dB')
    for name, item in config['processors'].items():
        parameters = item['parameters']
        _require(item['type'] == 'Compressor', f'{name}: must be a Compressor')
        for key, field in (('threshold', 'threshold_dbfs'), ('factor', 'ratio'), ('makeup_gain', 'makeup_gain_db')):
            _require(_allowed(parameters.get(key), field), f'{name}: {key} is out of range')
        for key, field in (('attack', 'attack_ms'), ('release', 'release_ms')):
            low, high, _ = NUMBERS[field]
            value = parameters.get(key)
            _require(_is_finite(value) and low - 1e-6 <= value * 1000 <= high + 1e-6, f'{name}: {key} is out of range')
    steps = config['pipeline']
    _require(not any('bypassed' in step for step in steps), 'no step may be bypassed')
    _require([step['name'] for step in steps if step['type'] == 'Processor'] == list(config['processors']) != [],
             'the compressor must be in the pipeline once')
    last = {}
    for index, step in enumerate(steps):
        if step['type'] == 'Filter':
            last.update(dict.fromkeys(step['channels'], (index, step['names'])))
    split = max(index for index, step in enumerate(steps) if step['type'] != 'Filter')
    for channel in range(devices['playback']['channels']):
        index, names = last.get(channel, (-1, []))
        _require(index > split and names and filters[names[-1]]['type'] == 'Limiter',
                 f'output {channel}: a Limiter must be the last step')
        if speaker_mode == 'biamp' and channel >= 2:
            corners = [filters[name]['parameters']['freq'] for name in names
                       if filters[name]['parameters'].get('type') == 'LinkwitzRileyHighpass']
            _require(corners and _allowed(max(corners), 'tweeter_hpf_hz'),
                     f'output {channel}: a tweeter needs a high-pass of at least 800 Hz')


def _yaml_scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, float):                    # never with an exponent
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


def render_camilladsp_yaml(config, speaker_mode='stereo'):
    """The YAML of a configuration. It is read back and checked again, so that the text itself is what was verified."""
    text = '\n'.join(_yaml_lines(config)) + '\n'
    again = parse_yaml(text)
    _require(again == config, 'the YAML does not say the same as the configuration')
    assert_safe_config(again, speaker_mode)
    return text


def _lint_summary(report):
    return {'verdict': report['verdict'], 'violations': report['violations'], 'warnings': report['warnings']}


def dsp_config(preset=None, **values):
    """The report of ``analyze`` with ``camilladsp_yaml``, ``camilladsp_config`` and what the DSP linter says to it."""
    setup, report = _judge(_merge(preset, values), preset)
    if not report['ok']:
        return {**report, 'camilladsp_yaml': None, 'camilladsp_config': None, 'linter': None, 'notes': [
            'There is no configuration, because the verdict is fail.']}
    mode = setup['speaker_mode']
    config = build_camilladsp_config(setup)
    text = render_camilladsp_yaml(config, mode)
    static = lint_config(static_equivalent(config), mode)
    _require(static['verdict'] == 'pass' and not static['warnings'], 'the static equivalent does not pass the DSP linter')
    notes = [
        'The Compressor of CamillaDSP has a hard knee. The soft knee is only modelled in the analysis; at the threshold '
        f"the difference is {report['native_hard_knee']['largest_difference_db']:.2f} dB.",
        f'Its detector follows the sum of both channels: the same signal on both reads {DETECTOR_SUM_DB:.2f} dB higher, so '
        'compression can start that much below the threshold. Signals of opposite polarity cancel and are not compressed.',
        'The DSP linter does not evaluate processors, so it fails the configuration as it is. Its static equivalent, with '
        'the highest possible gain of the compressor, passes.',
        'Set the device names and check with camilladsp --check before use.']
    return {**report, 'camilladsp_yaml': text, 'camilladsp_config': config, 'linter': {
        'literal': _lint_summary(lint_config(config, mode)), 'static_equivalent': _lint_summary(static)}, 'notes': notes}


ACTIONS = {'analyze': analyze, 'curve': curve, 'compare': compare, 'dsp-config': dsp_config}


def _refusal(error, preset=None, label=None):
    """The report of a refused run. A preset or label that is not valid itself is left out."""
    preset = preset if type(preset) is str and preset in PRESETS else None
    try:
        label = None if label is None else _label(label)
    except DynamicRangeCompressorError:
        label = None
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'label': label, 'verdict': 'fail',
            'ok': False, 'refused': True, 'error': error_payload(error), 'safety_note': SAFETY_NOTE}


def _attempt(action, preset, values):
    """The report of one run of several, also if it is refused."""
    try:
        return ACTIONS[action](preset, **values)
    except DynamicRangeCompressorError as error:
        return _refusal(error, preset, values.get('label'))


def list_presets():
    """Every preset with its description, verdict and values."""
    found = []
    for name, (description, values) in PRESETS.items():
        report = _attempt('analyze', name, {})
        found.append({'name': name, 'description': description, 'verdict': report['verdict'],
                      'refused': report['refused'], 'values': dict(values)})
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_presets', 'presets': found}


def thresholds():
    """Every limit of the verdicts and of the accepted values."""
    def table(limits):
        return {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in limits.items()}

    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND + '_thresholds',
        'verdicts': {
            'quiet_margin_db': {'warn_below': WARN_QUIET_MARGIN_DB, 'fail_below': FAIL_QUIET_MARGIN_DB},
            'continuous_reduction_db': {'warn_above': WARN_REDUCTION_DB, 'fail_above': FAIL_REDUCTION_DB},
            'plr_out_db': {'warn_below': WARN_PLR_DB, 'fail_below': FAIL_PLR_DB},
            'pumping': {'warn_release_ms_up_to': FAST_RELEASE_MS, 'bass_content': 'heavy'}},
        'input_limits': table(LIMITS), 'safety_limits': table(SAFETY_LIMITS),
        'choices': {**{name: list(allowed) for name, allowed in CHOICES.items()}, 'sample_rate_hz': list(SAMPLE_RATES)},
        'defaults': dict(DEFAULTS)}


# ---- JSON input ----------------------------------------------------------------------------------
def _refuse_input(reason):
    raise DynamicRangeCompressorError(f'input: {reason}', 'invalid_input')


def _check_depth(text):
    """Refuse deep nesting before the parser, which is recursive, sees it."""
    depth, quoted, escaped = 0, False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            if depth > MAX_DEPTH:
                _refuse_input(f'must not be nested deeper than {MAX_DEPTH} levels')
        elif char in ']}':
            depth -= 1


def _unique(pairs):
    found = {}
    for name, value in pairs:
        if name in found:
            _refuse_input(f'has the key {ascii(name)[:60]} twice')
        found[name] = value
    return found


def parse_request(data):
    """The request in these bytes of JSON, with the limits on size and depth and without keys that are there twice."""
    if len(data) > MAX_INPUT_BYTES:
        _refuse_input(f'must not have more than {MAX_INPUT_BYTES} bytes')
    try:
        text = data.decode('utf-8')
        _check_depth(text)
        return json.loads(text, object_pairs_hook=_unique,
                          parse_constant=lambda name: _refuse_input(f'{name} is not a finite number'))
    except DynamicRangeCompressorError:
        raise
    except (ValueError, RecursionError):            # also bad UTF-8 and an int with thousands of digits
        _refuse_input('is not valid JSON')


def _requested(request):
    """[(preset, values)] of a request: an object with fields, or one with a list of these as ``runs``."""
    if type(request) is not dict:
        _refuse_input('must be a JSON object')
    runs = [request]
    if 'runs' in request:
        runs = request['runs']
        if len(request) > 1 or type(runs) is not list or not 1 <= len(runs) <= MAX_RUNS:
            _refuse_input(f'runs must be a list of 1 to {MAX_RUNS} objects, and the only key')
    found = []
    for run in runs:
        if type(run) is not dict:
            _refuse_input('every run must be a JSON object')
        _known(name for name in run if name != 'preset')
        for name, value in run.items():
            if value is None:
                _refuse_input(f'{name} must not be null')
        found.append((run.get('preset'), {name: value for name, value in run.items() if name != 'preset'}))
    return found


def _read_request(path):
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
    except ValueError:                              # a NUL in the path
        _refuse_input('is not a valid file name')
    return parse_request(data)


# ---- command line --------------------------------------------------------------------------------
def _write(text, stream):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not isinstance(error, BrokenPipeError) and stream is not sys.stderr:     # such as a full disk
            _complain(f"output: cannot be written ({error.strerror or 'output error'})")
            sys.exit(2)


def _emit(text):
    if sys.stdout is not None:
        _write(text, sys.stdout)


def _complain(message):
    if sys.stderr is not None:                      # an argument can have escape sequences for the terminal
        text = ' '.join(message.split())
        _write('error: ' + ''.join(char if char.isprintable() else '?' for char in text), sys.stderr)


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


_HELP = {
    'label': 'a name for the run', 'soft_knee_db': 'width of the knee, 0 is a hard one',
    'makeup_gain_db': 'gain after compression, never above 0', 'peak_dbfs': 'peak level of the program',
    'average_dbfs': 'average (RMS) level of the program', 'quiet_dbfs': 'level of its quiet passages',
    'spl_offset_dba': 'dBA at the listener for a level of 0 dBFS', 'noise_floor_dba': 'noise of the room',
    'bass_content': 'bass in the program', 'tweeter_hpf_hz': 'crossover to the tweeters, needed with biamp',
    'sub_delay_ms': 'alignment delay of the subwoofer', 'eq_gain_db': 'gain of a peaking cut',
    'shelf_gain_db': 'gain of a low shelf cut'}


def _parser():
    epilog = 'Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.'
    parser = _Parser(prog='python3 -m garage_audio.dynamic_range_compressor_engine', allow_abbrev=False, epilog=epilog,
                     description='Late-night dynamic range control with a compressor that never boosts. Read-only.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for command, text in (('analyze', 'judge a compressor setting for a program'),
                          ('curve', 'print the transfer curve from -60 to 0 dBFS'),
                          ('compare', 'judge the same program at several ratios'),
                          ('dsp-config', 'print a CamillaDSP 4.1 configuration')):
        sub = commands.add_parser(command, help=text, description=text.capitalize() + '.', allow_abbrev=False,
                                  epilog=epilog)
        which = sub.add_mutually_exclusive_group()
        which.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
        which.add_argument('--all', action='store_true', help='every preset; other options replace their values')
        which.add_argument('--input', metavar='FILE', help='JSON object with the same fields, or a list of them as '
                                                           '"runs"; - is stdin; other options replace its values')
        for name in FIELDS:
            kind = float if name in NUMBERS else int if name == 'sample_rate_hz' else str
            if name in NUMBERS:
                low, high, unit = NUMBERS[name]
                about = f'{low:g} to {high:g} {unit}'.rstrip()
            else:
                about = ', '.join(map(str, CHOICES.get(name, SAMPLE_RATES if kind is int else ('ASCII',))))
            sub.add_argument('--' + name.replace('_', '-'), dest=name, type=kind, metavar='N' if kind is not str else 'NAME',
                             help=f'{_HELP[name]}: {about}' if name in _HELP else about)
        if command == 'curve':
            sub.add_argument('--step-db', type=int, default=3, metavar='N',
                             help=f"{', '.join(map(str, CURVE_STEPS_DB))} (default 3)")
        sub.add_argument('--json', action='store_true', help='print JSON')
    for command, text in (('presets', 'list the presets and their verdicts'), ('thresholds', 'print all limits')):
        sub = commands.add_parser(command, help=text, description=text.capitalize() + '.', allow_abbrev=False)
        if command == 'presets':
            which = sub.add_mutually_exclusive_group()
            which.add_argument('--preset', metavar='NAME', help='only this one')
            which.add_argument('--all', action='store_true', help='all of them (default)')
        sub.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _name(report):
    return ' / '.join(name for name in (report['preset'], report['label']) if name)


def _head_lines(report):
    setup, name = report['inputs'], _name(report)
    return [f"Compressor: {report['verdict'].upper()}" + (f' ({name})' if name else ''),
            f"  Curve        threshold {setup['threshold_dbfs']:g} dBFS, ratio {setup['ratio']:g}, knee "
            f"{setup['soft_knee_db']:g} dB, makeup {setup['makeup_gain_db']:g} dB",
            f"  Time         attack {setup['attack_ms']:g} ms, release {setup['release_ms']:g} ms"]


def _analysis_text(report):
    result, native = report['results'], report['native_hard_knee']
    lines = _head_lines(report)
    for name in ('peak', 'average', 'quiet'):
        lines.append(f"  {name.capitalize():<12} {_shown(report['inputs'][name + '_dbfs'])} -> "
                     f"{_shown(result[name + '_out_dbfs'])} "
                     f"dBFS, reduction {_shown(-result[name + '_reduction_db'])} dB")
    lines += [f"  Hard knee    average reduction {_shown(-native['average_reduction_db'])} dB, as in CamillaDSP",
              'Checks:', *(f"  [{item['verdict'].upper()}] {item['check']}: {item['message']}"
                           for item in report['findings'])]
    if report['recommendations']:
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    if report['assumed']:
        lines.append(f"Assumed: {', '.join(report['assumed'])}")
    return '\n'.join([*lines, report['safety_note']])


def _curve_text(report):
    lines = [*_head_lines(report), '   input  output  reduction  hard knee (CamillaDSP)']
    lines += [f"  {point['input_dbfs']:>6.1f}  {point['output_dbfs']:>6.2f}  {-point['gain_reduction_db'] + 0.0:>9.2f}  "
              f"{point['native_output_dbfs']:>9.2f}" for point in report['points']]
    return '\n'.join([*lines, report['safety_note']])


def _compare_text(report):
    lines = [*_head_lines(report), '   ratio  peak out  avg reduction  PLR out  quiet margin  verdict']
    lines += [f"{'*' if row['stated'] else ' ':>2} {row['ratio']:>5g}  {row['peak_out_dbfs']:>8.1f}  "
              f"{-row['average_reduction_db'] + 0.0:>13.1f}  {row['plr_out_db']:>7.1f}  {row['quiet_margin_db']:>12.1f}  "
              f"{row['verdict'].upper()}" + (f" ({', '.join(row['missed'])})" if row['missed'] else '')
              for row in report['ratios']]
    return '\n'.join([*lines, '* is the stated ratio, which gives the verdict.', report['safety_note']])


def _config_text(report):
    """YAML with everything else as comments, so that it can be written to a file as it is."""
    notes = [*_head_lines(report), *(f"[{item['verdict'].upper()}] {item['check']}: {item['message']}"
                                     for item in report['findings'] if item['verdict'] != 'pass'), *report['notes']]
    return '\n'.join([*(f'# {line}' for line in notes), *(report['camilladsp_yaml'] or '').splitlines()])


_TEXTS = {'analyze': _analysis_text, 'curve': _curve_text, 'compare': _compare_text, 'dsp-config': _config_text}


def _set_text(action, reports, verdict):
    comment = '# ' if action == 'dsp-config' else ''
    texts = [f"{comment}Compressor: FAIL ({_name(report) or 'run'})\n{comment}  Refused: {report['error']['message']}"
             if report['refused'] else _TEXTS[action](report).rstrip('\n') for report in reports]
    lines = [('\n---\n' if comment else '\n\n').join(texts), comment.rstrip(), f'{comment}Summary: {verdict.upper()}']
    return '\n'.join(lines + [f"{comment}  {report['verdict'].upper()}  {_name(report) or f'run {number}'}"
                              for number, report in enumerate(reports, 1)])


def _thresholds_text(limits):
    lines = ['Verdicts:',
             f'  Quiet passage     WARN below {WARN_QUIET_MARGIN_DB:g} dB over the noise, FAIL below '
             f'{FAIL_QUIET_MARGIN_DB:g} dB',
             f'  Average reduction WARN above {WARN_REDUCTION_DB:g} dB, FAIL above {FAIL_REDUCTION_DB:g} dB',
             f'  PLR after         WARN below {WARN_PLR_DB:g} dB, FAIL below {FAIL_PLR_DB:g} dB',
             f'  Pumping           WARN with a release up to {FAST_RELEASE_MS:g} ms and heavy bass',
             '  Limiter           WARN if the peak comes out above its ceiling',
             'Accepted values (outside is an error):']
    lines += [f"  {name:<17} {item['min']:g} to {item['max']:g} {item['unit']}".rstrip()
              for name, item in {**limits['input_limits'], **limits['safety_limits']}.items()]
    lines += [f"  {name:<17} {', '.join(map(str, allowed))}" for name, allowed in limits['choices'].items()]
    return '\n'.join(lines)


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _status(reports):
    return 2 if any(item['refused'] for item in reports) else 0 if all(item['ok'] for item in reports) else 1


def _execute(options):
    """The text to print and the exit status."""
    command, as_json = options.pop('command'), options.pop('json')
    if command == 'thresholds':
        return _dump(thresholds()) if as_json else _thresholds_text(thresholds()), 0
    if command == 'presets':
        found = list_presets()
        if options['preset'] is not None:
            name = _choice(options['preset'], 'preset', PRESETS)
            found['presets'] = [item for item in found['presets'] if item['name'] == name]
        return (_dump(found) if as_json else '\n'.join(
            f"{item['verdict'].upper()}  {item['name']:<33} {item['description']}" for item in found['presets'])), 0
    every, path, preset = (options.pop(name) for name in ('all', 'input', 'preset'))
    stated = {name: value for name, value in options.items() if value is not None}
    runs = [(name, {}) for name in PRESETS] if every else [(preset, {})]
    if path is not None:
        runs = _requested(_read_request(path))
    runs = [(name, {**values, **stated}) for name, values in runs]
    if len(runs) == 1:
        report = ACTIONS[command](runs[0][0], **runs[0][1])
        return _dump(report) if as_json else _TEXTS[command](report), _status([report])
    reports = [_attempt(command, *run) for run in runs]
    verdict = _worst([item['verdict'] for item in reports])
    if as_json:
        return _dump({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'verdict': verdict,
                      'ok': verdict != 'fail', 'reports': reports}), _status(reports)
    return _set_text(command, reports, verdict), _status(reports)


def main(argv=None):
    """Run a command and print its result. 0 is pass or warn, 1 fail, 2 invalid values.

    A refusal is one line on stderr, or with ``--json`` an object on stdout and nothing on stderr.
    """
    options = vars(_parser().parse_args(argv))
    as_json, preset = options['json'], options.get('preset')
    try:
        text, status = _execute(options)
    except DynamicRangeCompressorError as error:
        if as_json:
            _emit(_dump(_refusal(error, preset, options.get('label'))))
        else:
            _complain(error.message)
        return 2
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
