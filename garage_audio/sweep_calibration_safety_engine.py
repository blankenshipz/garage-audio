"""Safe in-room calibration sweeps and channel-identify tones for a garage (stdlib only).

``plan(...)`` checks one exponential (Farina) sweep or one identify tone against the hard safety bounds and gives its
physics: harmonic arrival times, SNR over the garage noise, averages, microphone headroom and capture length.
``dsp_config(...)`` gives a CamillaDSP measurement-mode configuration for that plan, checked by ``check_bounds`` and by
``dsp_linter`` before it is returned. Both take a ``preset`` and keyword values that replace its values.

Sweep from f1 to f2 in T seconds:

* L = T / ln(f2 / f1), f(t) = f1 * exp(t / L).
* After deconvolution the k-th harmonic lies L * ln(k) BEFORE the linear impulse response.

Levels are PEAK levels in dBFS, for the sweep and for the pink identify tone alike. ``amp_watts`` is the average power of
a full-scale sine. RMS level at the microphone = sensitivity + 10 log10(amp_watts) - 20 log10(distance / 1 m) + level
+ 3.01 - crest factor (3.01 dB for a sine, 12 dB for pink noise). Its peak level is 3.01 dB above that of the same sine.

Two processing gains are given, and are not to be mixed up:

* ``duration_gain_db`` = 10 log10(T / 1 s), as in ``sweep_advisor``. The planning SNR uses it, and the 35 dB target and
  the number of averages are judged by it.
* ``time_bandwidth_gain_db`` = 10 log10(T * (f2 - f1)): the ideal peak-to-noise gain of the impulse response in white
  noise. Garage noise is not white, so it is reported and never used to pass a plan.

Every invalid or unsafe value raises ``SweepSafetyError``, a ``ValueError``. Nothing is clamped to a safe value.

Nothing here opens a file, a device or a network connection, plays, records or applies anything.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

from garage_audio import dsp_linter
from garage_audio import sweep_advisor

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.sweep_calibration_safety_engine'

# Hard bounds. A value outside is refused, never clamped.
MAX_SWEEP_DBFS = sweep_advisor.MEASUREMENT_CEILING_DBFS         # -12
MAX_IDENTIFY_DBFS = sweep_advisor.IDENTIFY_CEILING_DBFS         # -20
MIN_TWEETER_START_HZ = 800.0
SUBSONIC_MIN_HZ, SUBSONIC_SHARE = 18.0, 0.7
LIMITER_DBFS = (-12.0, -0.1)
MAX_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071
POST_TAIL_RT60_SHARE = 1.5

# Judgements.
TARGET_SNR_DB = sweep_advisor.TARGET_SNR_DB                     # 35
MIN_IDENTIFY_OVER_AMBIENT_DB = 10.0
MIN_MIC_HEADROOM_DB = 10.0
LOUD_DB = 85.0
MAX_RECOMMENDED_AVERAGES = 64
DB_PER_DOUBLING = 10 * math.log10(2)
SINE_CREST_DB = 10 * math.log10(2)
PINK_CREST_DB = 12.0
HARMONICS = (2, 3, 4, 5)
DEFAULT_LIMITER_DBFS = -9.0
MIN_POST_TAIL_S = 1.0

MODES = ('measurement', 'identify')
SPEAKER_TYPES = ('full_range', 'ported_sub', 'biamp_tweeter')
SAMPLE_RATES_HZ = sweep_advisor.SAMPLE_RATES_HZ
EXIT_CODES = {'pass': 0, 'warn': 1}

# Ranges of the plain numbers: (low, high, unit). A level range goes above its ceiling, which has its own refusal.
LIMITS = {
    'level_dbfs': (-80.0, 60.0, 'dBFS'), 'f1_hz': (10.0, 48000.0, 'Hz'), 'f2_hz': (10.0, 48000.0, 'Hz'),
    'duration_s': (0.5, 60.0, 's'), 'rt60_s': (0.05, 10.0, 's'), 'pre_silence_s': (0.0, 30.0, 's'),
    'post_tail_s': (0.0, 60.0, 's'), 'ambient_dba': (0.0, 120.0, 'dBA'), 'sensitivity_db': (60.0, 120.0, 'dB'),
    'amp_watts': (0.1, 5000.0, 'W'), 'mic_distance_m': (0.05, 20.0, 'm'), 'mic_max_spl_db': (80.0, 170.0, 'dB'),
    'tweeter_protection_hz': (20.0, 10000.0, 'Hz'), 'sub_fb_hz': (10.0, 100.0, 'Hz'),
}
DEFAULTS = {
    'mode': 'measurement', 'speaker_type': 'full_range', 'level_dbfs': -20.0, 'f1_hz': 20.0, 'f2_hz': 20000.0,
    'duration_s': 5.0, 'sample_rate_hz': 48000, 'averages': None, 'pre_silence_s': 0.5, 'post_tail_s': None,
    'rt60_s': 0.5, 'ambient_dba': 36.0, 'sensitivity_db': 88.0, 'amp_watts': 20.0, 'mic_distance_m': 1.0,
    'mic_max_spl_db': 120.0, 'tweeter_protection_hz': None, 'sub_fb_hz': None,
}

PRESETS = {
    'full_range_quiet_garage_5s': {
        'description': 'full-range speaker, quiet garage at night, 20 Hz to 20 kHz in 5 s', 'level_dbfs': -18.0},
    'ported_sub_sweep_22hz_to_200hz': {
        'description': 'ported sub tuned to 30 Hz, swept from just above its 21 Hz floor', 'speaker_type': 'ported_sub',
        'sub_fb_hz': 30.0, 'f1_hz': 22.0, 'f2_hz': 200.0, 'level_dbfs': -20.0, 'rt60_s': 0.9, 'sensitivity_db': 90.0,
        'amp_watts': 100.0},
    'biamp_tweeter_sweep_1200hz_to_20khz': {
        'description': 'bi-amped tweeter alone, protected at 1200 Hz', 'speaker_type': 'biamp_tweeter',
        'tweeter_protection_hz': 1200.0, 'f1_hz': 1200.0, 'level_dbfs': -26.0, 'sensitivity_db': 92.0},
    'noisy_shop_hvac_multi_avg': {
        'description': 'live concrete garage with a fridge and HVAC at 48 dBA, averaged', 'level_dbfs': -22.0,
        'duration_s': 10.0, 'rt60_s': 0.9, 'ambient_dba': 48.0, 'mic_distance_m': 3.0},
    'channel_identify_pink_tone': {
        'description': 'short pink tone, 1 to 4 kHz, to find out which speaker a channel feeds', 'mode': 'identify',
        'level_dbfs': -30.0, 'f1_hz': 1000.0, 'f2_hz': 4000.0, 'duration_s': 2.0, 'mic_distance_m': 2.0},
    'unsafe_sweep_above_minus12_dbfs': {
        'description': 'a sweep at -6 dBFS, which is refused', 'level_dbfs': -6.0},
    'unsafe_identify_above_minus20_dbfs': {
        'description': 'an identify tone at -14 dBFS, which is refused', 'mode': 'identify', 'level_dbfs': -14.0,
        'f1_hz': 1000.0, 'f2_hz': 4000.0, 'duration_s': 2.0},
    'unsafe_tweeter_sweep_below_800hz': {
        'description': 'a bi-amped tweeter swept from 300 Hz, which is refused', 'speaker_type': 'biamp_tweeter',
        'tweeter_protection_hz': 300.0, 'f1_hz': 300.0, 'level_dbfs': -26.0},
}


class SweepSafetyError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low, high, unit=''):
    """A finite float from low to high; a bool, NaN, an infinity or a text is refused."""
    # NaN fails every comparison, and a comparison with a huge int does not overflow.
    if type(value) not in (int, float) or not low <= value <= high:
        raise SweepSafetyError(f'{name}: must be a number from {low:g} to {high:g}{unit and " " + unit}')
    return float(value) + 0.0  # no -0.0


def tweeter_floor_hz(protection_hz=None):
    """max(800, protection): the lowest sweep start and high-pass of a tweeter that is driven on its own."""
    if protection_hz is None:
        return MIN_TWEETER_START_HZ
    return max(MIN_TWEETER_START_HZ, _number(protection_hz, 'tweeter_protection_hz', *LIMITS['tweeter_protection_hz']))


def subsonic_floor_hz(fb_hz):
    """max(18, 0.7 Fb): the lowest sweep start and high-pass of a ported box tuned to Fb."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * _number(fb_hz, 'sub_fb_hz', *LIMITS['sub_fb_hz']))


def make_inputs(preset=None, **values):
    """The complete, checked inputs of a plan. None stands for a value that is not given."""
    if preset is not None and (type(preset) is not str or preset not in PRESETS):
        raise SweepSafetyError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    for name in values:
        if name not in DEFAULTS:
            raise SweepSafetyError(f"{name[:40]}: unknown field; allowed: {', '.join(DEFAULTS)}", 'unknown_field')
    given = {**DEFAULTS, **PRESETS.get(preset, {}), **{k: v for k, v in values.items() if v is not None}}
    given.pop('description', None)
    for name, allowed in (('mode', MODES), ('speaker_type', SPEAKER_TYPES)):
        if type(given[name]) is not str or given[name] not in allowed:
            raise SweepSafetyError(f"{name}: must be one of {', '.join(allowed)}")
    if type(given['sample_rate_hz']) is not int or given['sample_rate_hz'] not in SAMPLE_RATES_HZ:
        raise SweepSafetyError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")
    if given['averages'] is not None and (type(given['averages']) is not int or not 1 <= given['averages'] <= 256):
        raise SweepSafetyError('averages: must be a whole number from 1 to 256')
    for name, limits in LIMITS.items():
        if given[name] is not None:
            given[name] = _number(given[name], name, *limits)
    _check_safety(given)
    return given


def _check_safety(given):
    level, start, end, kind = given['level_dbfs'], given['f1_hz'], given['f2_hz'], given['speaker_type']
    if given['mode'] == 'identify':
        if not level <= MAX_IDENTIFY_DBFS:
            raise SweepSafetyError(f'Refused: an identify tone at {level:g} dBFS is above the hard ceiling of '
                                   f'{MAX_IDENTIFY_DBFS:g} dBFS.', 'identify_ceiling')
        if given['averages'] not in (None, 1):
            raise SweepSafetyError('averages: an identify tone is not averaged', 'conflict')
    elif not level <= MAX_SWEEP_DBFS:
        raise SweepSafetyError(f'Refused: a measurement sweep at {level:g} dBFS is above the hard ceiling of '
                               f'{MAX_SWEEP_DBFS:g} dBFS.', 'sweep_ceiling')
    if not end > start:
        raise SweepSafetyError(f'f2_hz: the end of {end:g} Hz must be above the start of {start:g} Hz', 'sweep_range')
    if not end < given['sample_rate_hz'] / 2:
        raise SweepSafetyError(f"f2_hz: {end:g} Hz must be below half the sample rate, "
                               f"{given['sample_rate_hz'] / 2:g} Hz", 'nyquist')
    if given['tweeter_protection_hz'] is not None and kind != 'biamp_tweeter':
        raise SweepSafetyError('tweeter_protection_hz: only for the speaker type biamp_tweeter', 'conflict')
    if given['sub_fb_hz'] is not None and kind == 'biamp_tweeter':
        raise SweepSafetyError('sub_fb_hz: not for the speaker type biamp_tweeter', 'conflict')
    if kind == 'ported_sub' and given['sub_fb_hz'] is None:
        raise SweepSafetyError('sub_fb_hz: a ported sub needs its port tuning frequency', 'missing_field')
    if kind == 'biamp_tweeter':
        floor = tweeter_floor_hz(given['tweeter_protection_hz'])
        if not start >= floor:
            raise SweepSafetyError(f'Refused: a bi-amped tweeter must not be driven below {floor:g} Hz; the start is '
                                   f'{start:g} Hz.', 'tweeter_floor')
    elif given['sub_fb_hz'] is not None:
        floor = subsonic_floor_hz(given['sub_fb_hz'])
        if not start >= floor:
            raise SweepSafetyError(f'Refused: a ported box tuned to {given["sub_fb_hz"]:g} Hz must not be driven below '
                                   f'{floor:g} Hz; the start is {start:g} Hz.', 'subsonic_floor')


# ---- physics -------------------------------------------------------------------------------------
def sweep_constant(duration_s, f1_hz, f2_hz):
    """L = T / ln(f2 / f1) in seconds."""
    duration = _number(duration_s, 'duration_s', *LIMITS['duration_s'])
    start, end = (_number(value, name, *LIMITS[name]) for name, value in (('f1_hz', f1_hz), ('f2_hz', f2_hz)))
    if not end > start:
        raise SweepSafetyError('f2_hz: must be above f1_hz', 'sweep_range')
    return duration / math.log(end / start)


def instantaneous_frequency(t_s, duration_s, f1_hz, f2_hz):
    """f(t) = f1 * exp(t / L) for t from 0 to T."""
    constant = sweep_constant(duration_s, f1_hz, f2_hz)
    return f1_hz * math.exp(_number(t_s, 't_s', 0.0, duration_s, 's') / constant)


def harmonic_lead_s(order, duration_s, f1_hz, f2_hz):
    """L * ln(k): how long before the linear impulse response the k-th harmonic arrives."""
    if type(order) is not int or not 1 <= order <= 100:
        raise SweepSafetyError('order: must be a whole number from 1 to 100')
    return sweep_constant(duration_s, f1_hz, f2_hz) * math.log(order)


def averaging_gain_db(averages):
    """10 log10(N): 3.0103 dB per doubling, for noise that is steady and uncorrelated between the sweeps."""
    if type(averages) is not int or not 1 <= averages <= 256:
        raise SweepSafetyError('averages: must be a whole number from 1 to 256')
    return 10 * math.log10(averages)


def recommended_averages(single_sweep_snr_db):
    """The smallest power of two, at most 64, that takes the SNR to 35 dB."""
    snr, count = _number(single_sweep_snr_db, 'single_sweep_snr_db', -400.0, 400.0), 1
    while count < MAX_RECOMMENDED_AVERAGES and snr + averaging_gain_db(count) < TARGET_SNR_DB - 1e-9:
        count *= 2
    return count


def _tidy(value, digits=4):
    return round(value, digits) + 0.0


def _farina(given):
    """The harmonic arrival times, and whether the second harmonic has decayed before the linear response begins."""
    args = given['duration_s'], given['f1_hz'], given['f2_hz']
    rt60, constant = given['rt60_s'], sweep_constant(*args)
    leads = {order: harmonic_lead_s(order, *args) for order in HARMONICS}
    ratio = math.log(given['f2_hz'] / given['f1_hz'])
    return {
        'sweep_constant_s': _tidy(constant, 6), 'octaves': _tidy(ratio / math.log(2)),
        'harmonics': [{'order': order, 'lead_s': _tidy(lead, 6),
                       # A tail falls 60 dB in rt60, so this much of the harmonic is left at the linear response.
                       'tail_at_linear_ir_db': _tidy(-60 * lead / rt60, 2), 'separated_from_linear_ir': lead >= rt60}
                      for order, lead in leads.items()],
        'h2_h3_gap_s': _tidy(leads[3] - leads[2], 6),
        'h2_h3_separated': leads[3] - leads[2] >= rt60,
        'min_duration_h2_clear_s': _tidy(rt60 * ratio / math.log(2)),
        'min_duration_h2_h3_clear_s': _tidy(rt60 * ratio / math.log(1.5)),
    }


# ---- plan ----------------------------------------------------------------------------------------
def plan(preset=None, **values):
    """The report of one sweep or identify tone, with the verdict pass or warn; or SweepSafetyError if it is refused."""
    given = make_inputs(preset, **values)
    identify, rt60, duration = given['mode'] == 'identify', given['rt60_s'], given['duration_s']
    warnings, notes = [], []

    needed_tail = POST_TAIL_RT60_SHARE * rt60
    if given['post_tail_s'] is None:
        given['post_tail_s'] = max(MIN_POST_TAIL_S, needed_tail)
    elif given['post_tail_s'] < needed_tail - 1e-9:
        raise SweepSafetyError(f"post_tail_s: {given['post_tail_s']:g} s would cut off the room decay; an RT60 of "
                               f'{rt60:g} s needs at least {needed_tail:.4g} s', 'post_tail_too_short')

    # Level at the microphone.
    full_scale = (given['sensitivity_db'] + 10 * math.log10(given['amp_watts'])
                  - 20 * math.log10(given['mic_distance_m']))   # RMS of a full-scale sine
    peak = full_scale + SINE_CREST_DB + given['level_dbfs']
    rms = peak - (PINK_CREST_DB if identify else SINE_CREST_DB)
    headroom = given['mic_max_spl_db'] - peak
    if headroom < 0:
        raise SweepSafetyError(f"Refused: the peak of {peak:.1f} dB SPL at the microphone is {-headroom:.1f} dB above "
                               f"its maximum of {given['mic_max_spl_db']:g} dB. Lower the level.", 'mic_clipping')
    if headroom < MIN_MIC_HEADROOM_DB:
        warnings.append({'code': 'mic_headroom', 'message':
                         f'Only {headroom:.1f} dB of microphone headroom; room gain can use that up. Keep '
                         f'{MIN_MIC_HEADROOM_DB:g} dB or more: lower the level.'})
    if rms >= LOUD_DB:
        notes.append(f'About {rms:.0f} dB SPL at the microphone: leave the garage or wear hearing protection.')

    over_ambient = rms - given['ambient_dba']
    snr = {'signal_over_ambient_db': _tidy(over_ambient)}
    farina = None
    if identify:
        averages = 1
        if over_ambient < MIN_IDENTIFY_OVER_AMBIENT_DB:
            warnings.append({'code': 'identify_masked', 'message':
                             f'The tone is only {over_ambient:.1f} dB above the ambient noise and may not be heard. Go '
                             f'closer or make the garage quieter; do not go above {MAX_IDENTIFY_DBFS:g} dBFS.'})
    else:
        duration_gain = 10 * math.log10(duration)
        bandwidth_gain = 10 * math.log10(duration * (given['f2_hz'] - given['f1_hz']))
        single = over_ambient + duration_gain
        wanted = recommended_averages(single)
        averages = wanted if given['averages'] is None else given['averages']
        gain = averaging_gain_db(averages)
        snr.update({
            'duration_gain_db': _tidy(duration_gain), 'time_bandwidth_gain_db': _tidy(bandwidth_gain),
            'single_sweep_snr_db': _tidy(single), 'recommended_averages': wanted, 'averaging_gain_db': _tidy(gain),
            'effective_snr_db': _tidy(single + gain),
            'ideal_ir_peak_to_noise_db': _tidy(over_ambient + bandwidth_gain + gain), 'target_snr_db': TARGET_SNR_DB})
        if single + gain < TARGET_SNR_DB - 1e-9:
            more = f'{wanted} averages, ' if wanted > averages else ''
            warnings.append({'code': 'low_snr', 'message':
                             f'The planning SNR is {single + gain:.1f} dB with {averages} '
                             f"sweep{'s' * (averages != 1)}, below {TARGET_SNR_DB:g} dB. Use {more}a longer sweep, a "
                             'closer microphone or a quieter garage.'})
        elif wanted > 1:
            notes.append(f'A single sweep has a planning SNR of {single:.1f} dB, so {wanted} synchronous averages are '
                         'recommended.')
        farina = _farina(given)
        second = farina['harmonics'][0]
        if not second['separated_from_linear_ir']:
            warnings.append({'code': 'harmonic_overlap', 'message':
                             f"The second harmonic arrives {second['lead_s']:.3f} s before the linear response, less than "
                             f'the RT60 of {rt60:g} s, so its tail runs into it. Sweep for at least '
                             f"{math.ceil(farina['min_duration_h2_clear_s'] * 10) / 10:.1f} s."})
        elif not farina['h2_h3_separated']:
            notes.append('The linear response is clear of all harmonics, but the tail of the third harmonic runs into the '
                         'second: do not read exact distortion figures from it.')
    if given['f1_hz'] < 100:
        notes.append('The ambient level is A-weighted and hides low-frequency noise: the SNR in the bass is lower than '
                     'planned.')
    if given['speaker_type'] == 'full_range' and given['sub_fb_hz'] is None and given['f1_hz'] < 100:
        notes.append('If this speaker is ported, state its tuning (sub_fb_hz) so that the subsonic floor is enforced.')
    if given['speaker_type'] == 'biamp_tweeter' and given['tweeter_protection_hz'] is None:
        notes.append(f'No tweeter protection frequency given; {MIN_TWEETER_START_HZ:g} Hz is assumed. Check the data '
                     'sheet.')

    capture = given['pre_silence_s'] + duration + given['post_tail_s']
    ported = given['sub_fb_hz'] is not None
    floor = (tweeter_floor_hz(given['tweeter_protection_hz']) if given['speaker_type'] == 'biamp_tweeter'
             else subsonic_floor_hz(given['sub_fb_hz']) if ported else None)
    return {
        'schema_version': SCHEMA_VERSION, 'preset': preset, 'verdict': 'warn' if warnings else 'pass',
        'applied': False, 'inputs': given,
        'bounds': {'level_ceiling_dbfs': MAX_IDENTIFY_DBFS if identify else MAX_SWEEP_DBFS,
                   'level_margin_db': _tidy((MAX_IDENTIFY_DBFS if identify else MAX_SWEEP_DBFS) - given['level_dbfs']),
                   'start_floor_hz': None if floor is None else _tidy(floor)},
        'farina': farina, 'averages': averages, 'snr': snr,
        'microphone': {'rms_spl_db': _tidy(rms), 'peak_spl_db': _tidy(peak),
                       'max_spl_db': given['mic_max_spl_db'], 'headroom_db': _tidy(headroom)},
        'capture': {'pre_silence_s': given['pre_silence_s'], 'signal_s': duration,
                    'post_tail_s': _tidy(given['post_tail_s']), 'min_post_tail_s': _tidy(needed_tail),
                    'total_s': _tidy(capture), 'samples': math.ceil(capture * given['sample_rate_hz'] - 1e-6),
                    'session_s': _tidy(capture * averages)},
        'warnings': warnings, 'notes': notes,
    }


def thresholds():
    """The hard bounds and the judgements, for a program or a person."""
    return {
        'max_sweep_dbfs': MAX_SWEEP_DBFS, 'max_identify_dbfs': MAX_IDENTIFY_DBFS,
        'min_tweeter_start_hz': MIN_TWEETER_START_HZ, 'min_subsonic_start_hz': SUBSONIC_MIN_HZ,
        'subsonic_share_of_fb': SUBSONIC_SHARE, 'limiter_min_dbfs': LIMITER_DBFS[0], 'limiter_max_dbfs': LIMITER_DBFS[1],
        'max_gain_db': MAX_GAIN_DB, 'max_shelf_q': MAX_SHELF_Q, 'min_post_tail_share_of_rt60': POST_TAIL_RT60_SHARE,
        'target_snr_db': TARGET_SNR_DB, 'max_recommended_averages': MAX_RECOMMENDED_AVERAGES,
        'min_mic_headroom_db': MIN_MIC_HEADROOM_DB, 'min_identify_over_ambient_db': MIN_IDENTIFY_OVER_AMBIENT_DB}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _cut(item, name, kind, default_q, max_q, rate):
    """A checked Peaking or Lowshelf cut from (freq, gain) or (freq, gain, q)."""
    if type(item) not in (list, tuple) or len(item) not in (2, 3):
        raise SweepSafetyError(f'{name}: must be (frequency, gain) or (frequency, gain, Q)')
    freq = _number(item[0], f'{name} frequency', 10.0, 0.45 * rate, 'Hz')
    gain = _number(item[1], f'{name} gain', -60.0, 60.0, 'dB')
    if gain > MAX_GAIN_DB:
        raise SweepSafetyError(f'Refused: positive gain ({gain:+g} dB at {freq:g} Hz). Only cuts are allowed.',
                               'boost_refused')
    q = _number(item[2] if len(item) == 3 else default_q, f'{name} Q', 0.1, 20.0)
    if q > max_q:
        raise SweepSafetyError(f'Refused: a shelf Q of {q:g} is above {max_q:g} and would overshoot.', 'shelf_q')
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}


def _highpass(kind, floor):
    # Rounded up to 0.1 Hz, so that rounding cannot take it below the floor.
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': math.ceil(floor * 10 - 1e-9) / 10, 'order': 4}}


def check_bounds(config, *, tweeters=(), tweeter_floor=MIN_TWEETER_START_HZ, ported=(), subsonic_floor=None):
    """Raise SweepSafetyError unless a finished configuration respects every hard bound. It trusts no earlier check."""
    try:
        _check_bounds(config, tweeters, tweeter_floor, ported, subsonic_floor)
    except (KeyError, TypeError, IndexError, AttributeError) as error:
        raise SweepSafetyError(f'The configuration is incomplete ({type(error).__name__}).', 'bounds') from None


def _check_bounds(config, tweeters, tweeter_floor, ported, subsonic_floor):
    def refuse(text):
        raise SweepSafetyError(f'Refused: {text}.', 'bounds')

    for name, item in config['filters'].items():
        kind, values = item['type'], item['parameters']
        if kind == 'Limiter':
            if not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
                refuse(f'{name}: the limiter must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS')
        elif kind == 'Gain':
            if not values['gain'] <= MAX_GAIN_DB or values.get('scale', 'dB') != 'dB':
                refuse(f'{name}: the gain must not be above 0 dB')
        elif kind == 'Biquad' and values['type'] in ('Peaking', 'Lowshelf'):
            if not values['gain'] <= MAX_GAIN_DB:
                refuse(f'{name}: the gain must not be above 0 dB')
            if values['type'] == 'Lowshelf' and not values['q'] <= MAX_SHELF_Q:
                refuse(f'{name}: the shelf Q must not be above {MAX_SHELF_Q:g}')
        elif not (kind == 'BiquadCombo' and values['type'] in ('LinkwitzRileyHighpass', 'ButterworthHighpass')):
            refuse(f'{name}: this filter type is not allowed')
    for mixer in config.get('mixers', {}).values():
        for route in mixer['mapping']:
            if not sum(10 ** (source['gain'] / 20) for source in route['sources']) <= 1.0:
                refuse('a mixer output could be louder than its input')
    chains = {}
    for step in config['pipeline']:
        if step['type'] == 'Filter':
            for channel in step['channels']:
                chains.setdefault(channel, []).extend(config['filters'][name] for name in step['names'])
        elif step['type'] != 'Mixer' or chains:
            refuse('the pipeline has a step that is not allowed there')
    for channel in range(config['devices']['playback']['channels']):
        chain = chains.get(channel, [])
        if not chain or chain[-1]['type'] != 'Limiter':
            refuse(f'output {channel} does not end in a limiter')
        highpass = max((f['parameters']['freq'] for f in chain if f['type'] == 'BiquadCombo'), default=0.0)
        if channel in tweeters and not highpass >= max(MIN_TWEETER_START_HZ, tweeter_floor):
            refuse(f'output {channel}: a tweeter needs a high-pass of {max(MIN_TWEETER_START_HZ, tweeter_floor):g} Hz '
                   'or more')
        if channel in ported and (subsonic_floor is None or not highpass >= max(SUBSONIC_MIN_HZ, subsonic_floor)):
            refuse(f'output {channel}: a ported box needs a high-pass of max(18, 0.7 Fb) Hz or more')


def _scalar(value):
    return ('true' if value else 'false') if type(value) is bool else json.dumps(value, allow_nan=False)


def to_yaml(value, indent=0):
    """YAML of the dicts, lists, texts, numbers and bools of a CamillaDSP configuration. Texts are quoted."""
    pad, lines = '  ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) in (dict, list) and item:
                lines += [f'{pad}{key}:', to_yaml(item, indent + 1)]
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            if type(item) is dict:
                inner = to_yaml(item, indent + 1).split('\n')
                lines += [f'{pad}- {inner[0].lstrip()}', *inner[1:]]
            else:
                lines.append(f'{pad}- {_scalar(item)}')
    return '\n'.join(lines)


def dsp_config(preset=None, *, limiter_dbfs=DEFAULT_LIMITER_DBFS, trim_db=0.0, eq=(), shelves=(), **values):
    """{'config', 'yaml', 'plan', 'lint_options'} of the measurement mode for a plan, or SweepSafetyError.

    Outputs: full_range is left, right; ported_sub is left, right, sub; biamp_tweeter is tweeter L, tweeter R, woofer L,
    woofer R. Only the speaker type under test is routed: the other outputs get no signal, and still end in a limiter.
    The limiter clips hard above its threshold and is transparent below; a soft one would add distortion to the sweep.
    """
    report = plan(preset, **values)
    given, kind = report['inputs'], report['inputs']['speaker_type']
    limiter = _number(limiter_dbfs, 'limiter_dbfs', *LIMITER_DBFS, 'dBFS')
    trim = _number(trim_db, 'trim_db', -60.0, 60.0, 'dB')
    if trim > MAX_GAIN_DB:
        raise SweepSafetyError(f'Refused: positive gain (trim of {trim:+g} dB). Only cuts are allowed.', 'boost_refused')
    for name, items in (('eq', eq), ('shelves', shelves)):
        if type(items) not in (list, tuple) or len(items) > 20:
            raise SweepSafetyError(f'{name}: must be a list of at most 20 filters')

    filters, common = {}, []
    if kind == 'biamp_tweeter':
        filters['tweeter_highpass'] = _highpass('LinkwitzRileyHighpass', report['bounds']['start_floor_hz'])
        common.append('tweeter_highpass')
    elif given['sub_fb_hz'] is not None:
        filters['subsonic_highpass'] = _highpass('ButterworthHighpass', subsonic_floor_hz(given['sub_fb_hz']))
        common.append('subsonic_highpass')
    if trim:
        filters['measurement_trim'] = {'type': 'Gain', 'parameters': {'gain': trim, 'scale': 'dB'}}
        common.append('measurement_trim')
    rate = given['sample_rate_hz']
    for prefix, items, band, default_q, max_q in (('eq', eq, 'Peaking', 1.0, 20.0),
                                                  ('shelf', shelves, 'Lowshelf', 0.7, MAX_SHELF_Q)):
        for number, item in enumerate(items, 1):
            filters[f'{prefix}_{number}'] = _cut(item, f'{prefix} {number}', band, default_q, max_q, rate)
            common.append(f'{prefix}_{number}')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}

    labels, tested, mapping = {
        'full_range': (['left', 'right'], [0, 1], None),
        'ported_sub': (['left', 'right', 'sub'], [2], [(2, [(0, -6.03), (1, -6.03)])]),
        'biamp_tweeter': (['tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right'], [0, 1],
                          [(0, [(0, 0.0)]), (1, [(1, 0.0)])]),
    }[kind]
    config = {'devices': {'samplerate': rate, 'chunksize': 1024,
                          'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER',
                                      'format': 'S32_LE'},
                          'playback': {'type': 'Alsa', 'channels': len(labels), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                                       'format': 'S32_LE'}},
              'filters': filters}
    pipeline = []
    if mapping:
        config['mixers'] = {'measurement': {'channels': {'in': 2, 'out': len(labels)}, 'labels': labels, 'mapping': [
            {'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in sources]}
            for dest, sources in mapping]}}
        pipeline.append({'type': 'Mixer', 'name': 'measurement'})
    pipeline += [{'type': 'Filter', 'channels': [index],
                  'names': [*(common if index in tested else ()), 'output_limiter']} for index in range(len(labels))]
    config['pipeline'] = pipeline

    tweeters = tested if kind == 'biamp_tweeter' else []
    ported = tested if given['sub_fb_hz'] is not None else []
    tweeter_floor = tweeter_floor_hz(given['tweeter_protection_hz'])
    check_bounds(config, tweeters=tweeters, tweeter_floor=tweeter_floor, ported=ported,
                 subsonic_floor=subsonic_floor_hz(given['sub_fb_hz']) if ported else None)
    options = {'speaker_mode': {'full_range': 'stereo', 'ported_sub': '2.1', 'biamp_tweeter': 'biamp'}[kind],
               'tweeter_channels': tweeters or None, 'tweeter_hpf_floor_hz': tweeter_floor,
               'ported_sub_channels': ported or None, 'port_tuning_hz': given['sub_fb_hz'] if ported else None}
    lint = dsp_linter.lint_dsp_config(config, **options)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        problems = '; '.join(lint['violations'] + lint['warnings'])
        raise SweepSafetyError(f'Refused by the DSP linter: {problems}', 'lint_failed')

    muted = [f'{index} {label}' for index, label in enumerate(labels) if index not in tested]
    header = [f'{PROG}: measurement mode for {kind}, cut-only. Placeholder device names: replace them.',
              'Outputs: ' + ', '.join(f'{index} {label}' for index, label in enumerate(labels))
              + (f". Silent: {', '.join(muted)}." if muted else '.'),
              f"Signal: {given['mode']}, {given['f1_hz']:g} to {given['f2_hz']:g} Hz, {given['duration_s']:g} s, peak "
              f"{given['level_dbfs']:g} dBFS (hard ceiling {report['bounds']['level_ceiling_dbfs']:g} dBFS), "
              f"{report['averages']} time{'s' * (report['averages'] != 1)}.",
              'This does not limit the player to that level: set it there. Load your normal configuration afterwards.',
              *(f"Warning: {item['message']}" for item in report['warnings'])]
    if kind == 'ported_sub':
        header.append('Play the same signal in both input channels: one alone is 6 dB quieter at the sub.')
    text = '\n'.join([*(f'# {line}' for line in header), '---', to_yaml(config)])
    return {'config': config, 'yaml': text, 'plan': report, 'lint_options': options}


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _write(sys.stderr, f"error: {' '.join(message.split())}")
        self.exit(2)

    def print_help(self, file=None):
        _write(file or sys.stdout, self.format_help().rstrip('\n'))


def _filter_argument(text):
    parts = text.split(':')
    if len(parts) not in (2, 3):
        raise argparse.ArgumentTypeError('use FREQ:GAIN or FREQ:GAIN:Q')
    try:
        return tuple(float(part) for part in parts)
    except ValueError:
        raise argparse.ArgumentTypeError('use numbers: FREQ:GAIN or FREQ:GAIN:Q') from None


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False, description='Plan and check safe calibration sweeps and '
                     'channel-identify tones. Only calculates: it plays and records nothing.',
                     epilog='Exit status: 0 pass, 1 warnings, 2 refused or wrong arguments.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND', parser_class=_Parser)
    for name, text in (('plan', 'check a sweep or tone'), ('dsp-config', 'a CamillaDSP measurement-mode YAML'),
                       ('presets', 'the examples'), ('thresholds', 'the limits used')):
        command = commands.add_parser(name, help=text, allow_abbrev=False, description=text)
        add = command.add_argument
        add('--json', action='store_true', help='print JSON')
        if name in ('presets', 'thresholds'):
            continue
        add('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
        add('--mode', choices=MODES)
        add('--speaker-type', choices=SPEAKER_TYPES)
        add('--sample-rate-hz', type=int, metavar='HZ', help=', '.join(map(str, SAMPLE_RATES_HZ)))
        add('--averages', type=int, metavar='N', help='default: the recommended number')
        for field, (low, high, unit) in LIMITS.items():
            top = {'level_dbfs': '-12, or -20 to identify'}.get(field, f'{high:g}')
            add(f"--{field.replace('_', '-')}", type=float, metavar='N', help=f'{low:g} to {top} {unit}')
        if name == 'dsp-config':
            add('--limiter-dbfs', type=float, metavar='N', help='-12 to -0.1 dBFS, default -9')
            add('--trim-db', type=float, metavar='N', help='0 dB or below')
            add('--eq', type=_filter_argument, action='append', metavar='FREQ:GAIN[:Q]', help='a peaking cut')
            add('--shelf', dest='shelves', type=_filter_argument, action='append', metavar='FREQ:GAIN[:Q]',
                help='a low-shelf cut, Q at most 0.7071')
    return parser


def preset_verdicts():
    """{name: 'pass', 'warn' or 'refused'}"""
    found = {}
    for name in PRESETS:
        try:
            found[name] = plan(name)['verdict']
        except SweepSafetyError:
            found[name] = 'refused'
    return found


def _plan_text(report):
    given, mic, capture, snr = (report[key] for key in ('inputs', 'microphone', 'capture', 'snr'))
    bounds, farina = report['bounds'], report['farina']
    lines = [f"Verdict: {report['verdict'].upper()}",
             *(f"  [warn] {item['code']}: {item['message']}" for item in report['warnings']),
             f"Signal: {given['mode']}, {given['speaker_type']}, {given['f1_hz']:g} to {given['f2_hz']:g} Hz, "
             f"{given['duration_s']:g} s at {given['level_dbfs']:g} dBFS peak "
             f"({bounds['level_margin_db']:g} dB below the hard ceiling)"]
    if bounds['start_floor_hz'] is not None:
        lines.append(f"Lowest allowed start: {bounds['start_floor_hz']:g} Hz")
    if farina:
        lines.append(f"Farina: L = {farina['sweep_constant_s']:.4f} s; harmonics before the linear response:")
        lines += [f"  H{item['order']}  {item['lead_s']:.3f} s  tail {item['tail_at_linear_ir_db']:.1f} dB  "
                  f"{'clear' if item['separated_from_linear_ir'] else 'overlaps'}" for item in farina['harmonics']]
    lines.append(f"Microphone: {mic['rms_spl_db']:.1f} dB SPL, peak {mic['peak_spl_db']:.1f} dB, headroom "
                 f"{mic['headroom_db']:.1f} dB")
    if farina:
        lines += [f"SNR: {snr['signal_over_ambient_db']:.1f} dB over ambient {snr['duration_gain_db']:+.1f} dB for the "
                  f"duration = {snr['single_sweep_snr_db']:.1f} dB for one sweep",
                  f"  {report['averages']} average{'s' * (report['averages'] != 1)} {snr['averaging_gain_db']:+.1f} dB = "
                  f"{snr['effective_snr_db']:.1f} dB (target {snr['target_snr_db']:g} dB, recommended averages "
                  f"{snr['recommended_averages']})",
                  f"  ideal impulse response peak to noise {snr['ideal_ir_peak_to_noise_db']:.1f} dB (time-bandwidth gain "
                  f"{snr['time_bandwidth_gain_db']:.1f} dB)"]
    else:
        lines.append(f"Level over ambient: {snr['signal_over_ambient_db']:.1f} dB")
    lines.append(f"Capture: {capture['pre_silence_s']:g} + {capture['signal_s']:g} + {capture['post_tail_s']:g} = "
                 f"{capture['total_s']:g} s, {report['averages']} time{'s' * (report['averages'] != 1)} = "
                 f"{capture['session_s']:g} s")
    return '\n'.join(lines + [f'Note: {note}' for note in report['notes']])


def _run(options):
    """(text for stdout, exit status)."""
    command, as_json = options.pop('command'), options.pop('json')

    def dump(value):
        return json.dumps(value, indent=2, allow_nan=False)

    if command == 'presets':
        verdicts = preset_verdicts()
        if as_json:
            return dump({name: {'verdict': verdicts[name], **item} for name, item in PRESETS.items()}), 0
        return '\n'.join(f"{name:<36} {verdicts[name]:<8} {item['description']}" for name, item in PRESETS.items()), 0
    if command == 'thresholds':
        found = thresholds()
        return (dump(found) if as_json else '\n'.join(f'{name:<30} {value:g}' for name, value in found.items())), 0
    given = {key: value for key, value in options.items() if value is not None}
    if command == 'dsp-config':
        result = dsp_config(**given)
        return dump(result) if as_json else result['yaml'], EXIT_CODES[result['plan']['verdict']]
    report = plan(**given)
    return dump(report) if as_json else _plan_text(report), EXIT_CODES[report['verdict']]


def _write(stream, text):
    """Print and flush. A closed pipe is not an error; the stream then goes to the null device, so that the flush at
    interpreter shutdown is silent too."""
    try:
        stream.write(text + '\n')
        stream.flush()
    except BrokenPipeError:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)


def main(argv=None):
    """0 pass, 1 warnings, 2 refused or invalid."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        text, status = _run(options)
    except SweepSafetyError as error:
        if as_json:
            _write(sys.stdout, json.dumps({'verdict': 'refused', 'code': error.code, 'message': error.message}, indent=2))
        _write(sys.stderr, f'error: {error.message}')
        return 2
    _write(sys.stdout, text)
    return status


if __name__ == '__main__':
    sys.exit(main())
