"""Gain chain from a digital sample to the listener: amplifier clipping, speaker power, hiss and safe settings.

``analyze(preset=None, **values)`` follows the level through the source, the CamillaDSP trim and limiter, the DAC, the
amplifier and the speaker, and returns a JSON report with a checked CamillaDSP configuration. ``build_config`` and
``render_yaml`` give the configuration alone. The formulas are there on their own: ``vrms_to_dbu``, ``dbu_to_vrms``,
``clip_voltage``, ``amp_gain_db``, ``clip_onset_dbfs``, ``peak_power_w``, ``continuous_power_w``, ``hiss_spl_db``.

Levels: 0 dBFS is a full-scale sine, and ``dac_max_vrms`` is its RMS voltage. The peak of such a sine is sqrt(2) times
that, so its peak power is twice its RMS power. The crest factor is peak over RMS: 3 dB for a sine, 14 dB for music with
its dynamics. P_continuous = P_peak * 10^(-crest / 10).

The limiter ceiling alone has to keep the amplifier from clipping and the speaker below its peak power. The trim keeps
the average power below the thermal rating and the music below the ceiling. ``amp_attenuator_target_db`` is the setting
at which the amplifier does not clip at 0 dBFS even without CamillaDSP.

Everything invalid or unsafe raises ``GainChainError``, on the command line exit status 2. Nothing here plays sound, opens
a device or applies a setting. Only ``--write-config`` writes a file, and it never replaces one.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

from .dsp_linter import DspLinterError, lint_dsp_config
from .gain_staging import DBU_REFERENCE_VRMS, HISS_LEVELS, HISS_WORST

SCHEMA_VERSION = 1
KIND = 'gain_staging_clipping'
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = -12.0, -0.1
SHELF_Q_MAX = 0.7071
TWEETER_HPF_MIN_HZ = 800.0
CLIP_MARGIN_DB = 0.5                        # the recommended settings stay this far below every limit
TOLERANCE_DB = 1e-6
CREST_EXAMPLES = ((3.0, 'sine sweep'), (8.0, 'compressed pop'), (14.0, 'dynamic music'))
TOPOLOGIES = ('stereo', 'biamp')
SHELVES = ('Lowshelf', 'Highshelf')
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)

# Smallest and largest value of each number, both allowed, the unit and what it is.
LIMITS = {
    'dac_max_vrms': (0.05, 30.0, 'Vrms', 'DAC output at 0 dBFS'),
    'dac_snr_db': (40.0, 140.0, 'dB', 'signal-to-noise ratio of the DAC, to 0 dBFS'),
    'amp_sensitivity_vrms': (0.02, 30.0, 'Vrms', 'amplifier input for its rated power, attenuator open'),
    'amp_gain_db': (0.0, 60.0, 'dB', 'voltage gain of the amplifier (default: from sensitivity and power)'),
    'amp_attenuator_db': (-60.0, 0.0, 'dB', 'present amplifier attenuator or pad (default 0)'),
    'amp_rated_w': (1.0, 5000.0, 'W', 'rated RMS power of the amplifier per channel'),
    'amp_load_ohm': (1.0, 32.0, 'ohm', 'load of that rating (default 8)'),
    'amp_snr_db': (40.0, 140.0, 'dB', 'signal-to-noise ratio of the amplifier, to rated power (default 100)'),
    'speaker_impedance_ohm': (1.0, 32.0, 'ohm', 'impedance of the speaker, or of the woofer (default 8)'),
    'speaker_sensitivity_db': (60.0, 120.0, 'dB', 'sensitivity at 1 W and 1 m'),
    'speaker_max_rms_w': (1.0, 5000.0, 'W', 'thermal rating of the speaker'),
    'speaker_max_peak_w': (1.0, 20000.0, 'W', 'peak rating of the speaker'),
    'distance_m': (0.25, 100.0, 'm', 'listening distance (default 2.5)'),
    'crest_factor_db': (0.0, 30.0, 'dB', 'crest factor of the programme (default 8)'),
    'digital_trim_db': (-60.0, 0.0, 'dB', 'CamillaDSP trim to judge (default: the safe one)'),
    'limiter_dbfs': (LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, 'dBFS', 'limiter ceiling to judge (default: the safe one)'),
    'eq_gain_db': (-24.0, 0.0, 'dB', 'cut of a peaking filter (default 0: none)'),
    'eq_freq_hz': (20.0, 18000.0, 'Hz', 'its frequency (default 100)'),
    'eq_q': (0.1, 10.0, '', 'its Q (default 1)'),
    'shelf_gain_db': (-24.0, 0.0, 'dB', 'cut of a shelf (default 0: none)'),
    'shelf_freq_hz': (20.0, 18000.0, 'Hz', 'its frequency (default 100)'),
    'shelf_q': (0.1, SHELF_Q_MAX, '', 'its Q (default 0.7)'),
    'delay_ms': (0.0, 100.0, 'ms', 'delay of the speakers, or of the woofers (default 0)'),
    'tweeter_delay_ms': (0.0, 100.0, 'ms', 'delay of the tweeters (default 0)'),
    'tweeter_hpf_hz': (TWEETER_HPF_MIN_HZ, 18000.0, 'Hz', 'bi-amp crossover, the high-pass of the tweeters'),
    'tweeter_impedance_ohm': (1.0, 32.0, 'ohm', 'impedance of the tweeter'),
    'tweeter_sensitivity_db': (60.0, 120.0, 'dB', 'sensitivity of the tweeter at 1 W and 1 m'),
    'tweeter_max_rms_w': (0.5, 1000.0, 'W', 'thermal rating of the tweeter'),
    'tweeter_max_peak_w': (0.5, 5000.0, 'W', 'peak rating of the tweeter')}
# A value outside these is not only unusable but unsafe.
SAFETY_FIELDS = frozenset({'digital_trim_db', 'limiter_dbfs', 'eq_gain_db', 'shelf_gain_db', 'shelf_q', 'delay_ms',
                           'tweeter_delay_ms', 'tweeter_hpf_hz', 'amp_attenuator_db'})
CHOICES = {'topology': TOPOLOGIES, 'shelf_type': SHELVES, 'sample_rate_hz': SAMPLE_RATES}
DEFAULTS = {
    'topology': 'stereo', 'sample_rate_hz': 48000, 'amp_gain_db': None, 'amp_attenuator_db': 0.0, 'amp_load_ohm': 8.0,
    'amp_snr_db': 100.0, 'speaker_impedance_ohm': 8.0, 'distance_m': 2.5, 'crest_factor_db': 8.0,
    'digital_trim_db': None, 'limiter_dbfs': None, 'eq_gain_db': 0.0, 'eq_freq_hz': 100.0, 'eq_q': 1.0,
    'shelf_type': 'Lowshelf', 'shelf_gain_db': 0.0, 'shelf_freq_hz': 100.0, 'shelf_q': 0.7, 'delay_ms': 0.0,
    'tweeter_delay_ms': 0.0}
REQUIRED = ('dac_max_vrms', 'dac_snr_db', 'amp_sensitivity_vrms', 'amp_rated_w', 'speaker_sensitivity_db',
            'speaker_max_rms_w', 'speaker_max_peak_w')
TWEETER_REQUIRED = ('tweeter_hpf_hz', 'tweeter_impedance_ohm', 'tweeter_sensitivity_db', 'tweeter_max_rms_w',
                    'tweeter_max_peak_w')
TWEETER_FIELDS = (*TWEETER_REQUIRED, 'tweeter_delay_ms')

_HOT_AMP = {'dac_max_vrms': 2.1, 'dac_snr_db': 108.0, 'amp_sensitivity_vrms': 0.8, 'amp_rated_w': 100.0,
            'amp_snr_db': 98.0, 'speaker_sensitivity_db': 87.0, 'speaker_max_rms_w': 80.0, 'speaker_max_peak_w': 250.0}
_BIAMP = {'topology': 'biamp', 'dac_max_vrms': 4.0, 'dac_snr_db': 114.0, 'amp_sensitivity_vrms': 1.2,
          'amp_attenuator_db': -6.0, 'amp_rated_w': 100.0, 'amp_snr_db': 104.0, 'speaker_sensitivity_db': 94.0,
          'speaker_max_rms_w': 150.0, 'speaker_max_peak_w': 600.0, 'crest_factor_db': 14.0, 'distance_m': 3.0,
          'tweeter_hpf_hz': 1800.0, 'tweeter_impedance_ohm': 8.0, 'tweeter_sensitivity_db': 106.0,
          'tweeter_max_rms_w': 25.0, 'tweeter_max_peak_w': 160.0}
# Classes of equipment, not products.
PRESETS = {
    'balanced_usb_pro_amp': {
        'description': 'balanced USB interface (4 Vrms) into a 300 W pro power amp and PA tops',
        'dac_max_vrms': 4.0, 'dac_snr_db': 116.0, 'amp_sensitivity_vrms': 1.4, 'amp_rated_w': 300.0,
        'amp_snr_db': 104.0, 'speaker_sensitivity_db': 97.0, 'speaker_max_rms_w': 300.0, 'speaker_max_peak_w': 1200.0,
        'distance_m': 4.0},
    'hot_consumer_dac_class_d': {
        'description': 'hot consumer DAC (2.1 Vrms) into a high-gain Class-D amp and bookshelf speakers', **_HOT_AMP},
    'active_biamp_tweeter_mismatch': {
        'description': 'active bi-amp: 106 dB compression tweeter over a 94 dB woofer', **_BIAMP},
    'phone_dongle_vintage_amp': {
        'description': 'USB dongle (1 Vrms) that cannot drive an old integrated amp to clipping',
        'dac_max_vrms': 1.0, 'dac_snr_db': 104.0, 'amp_sensitivity_vrms': 1.5, 'amp_rated_w': 40.0, 'amp_snr_db': 90.0,
        'speaker_sensitivity_db': 89.0, 'speaker_max_rms_w': 60.0, 'speaker_max_peak_w': 200.0,
        'crest_factor_db': 14.0},
    'sine_sweep_small_speaker': {
        'description': 'measurement sweep (3 dB crest) into small speakers: the heat sets the trim',
        'dac_max_vrms': 2.0, 'dac_snr_db': 112.0, 'amp_sensitivity_vrms': 1.0, 'amp_rated_w': 100.0,
        'amp_snr_db': 102.0, 'speaker_sensitivity_db': 85.0, 'speaker_max_rms_w': 30.0, 'speaker_max_peak_w': 250.0,
        'crest_factor_db': 3.0, 'distance_m': 1.0},
    'horn_hiss_at_the_bench': {
        'description': 'sensitive horn 1 m from the workbench on a noisy amp: hiss',
        'dac_max_vrms': 2.0, 'dac_snr_db': 100.0, 'amp_sensitivity_vrms': 0.8, 'amp_rated_w': 150.0, 'amp_snr_db': 90.0,
        'speaker_sensitivity_db': 104.0, 'speaker_max_rms_w': 200.0, 'speaker_max_peak_w': 800.0, 'distance_m': 1.0},
    'unsafe_overdriven_class_d': {
        'description': 'REFUSED: the Class-D chain with the trim at 0 dB and the limiter at -0.1 dBFS',
        **_HOT_AMP, 'digital_trim_db': 0.0, 'limiter_dbfs': -0.1},
    'unsafe_pro_level_into_consumer_amp': {
        'description': 'REFUSED: 12.3 Vrms (+24 dBu) into a 0.775 Vrms input, more than the limiter can hold back',
        **_HOT_AMP, 'dac_max_vrms': 12.3, 'amp_sensitivity_vrms': 0.775},
    'unsafe_sweep_overheats_tweeter': {
        'description': 'REFUSED: the bi-amp chain with a sweep (3 dB crest) at a trim meant for music',
        **_BIAMP, 'crest_factor_db': 3.0, 'digital_trim_db': -5.0, 'tweeter_sensitivity_db': 96.0},
    'invalid_limiter_full_scale': {
        'description': 'REFUSED: limiter at 0 dBFS, above the -0.1 dBFS bound', **_HOT_AMP, 'limiter_dbfs': 0.0},
    'invalid_limiter_too_low': {
        'description': 'REFUSED: limiter at -18 dBFS, below the -12 dBFS bound', **_HOT_AMP, 'limiter_dbfs': -18.0},
    'invalid_tweeter_highpass': {
        'description': 'REFUSED: bi-amp tweeter with a high-pass at 500 Hz', **_BIAMP, 'tweeter_hpf_hz': 500.0},
}
ASSUMPTIONS = (
    'The speaker is a resistor of its nominal impedance, and the amplifier gives the same clipping voltage into every '
    'load. Real impedance dips draw more power.',
    'The power of each output is that of the whole signal: what a crossover or an EQ cut removes is not credited.',
    'The limiter works on samples. Peaks between samples can be higher; the margin of 0.5 dB covers only part of that.',
    'Hiss is that of one speaker in free field, with the data-sheet noise of the DAC and the amplifier.')
SAFETY_NOTE = ('Not applied: this is a calculation from stated values, not a measurement. Check the levels with a meter '
               'and start quietly.')


class GainChainError(ValueError):
    """A refusal with a stable ``code``: invalid_argument, missing_field, unknown_field, unsafe or file_error."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a GainChainError."""
    return {'code': error.code, 'message': error.message}


# ---- values --------------------------------------------------------------------------------------
def _is_finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name):
    low, high, unit, _ = LIMITS[name]
    if not _is_finite(value):
        raise GainChainError(f'{name}: must be a finite number')
    if not low <= value <= high:
        raise GainChainError(f'{name}: {value:g} is refused, it must be from {low:g} to {high:g} {unit}'.rstrip(),
                             'unsafe' if name in SAFETY_FIELDS else 'invalid_argument')
    return float(value) + 0.0               # no -0.0


def _finite(value, name, positive=False):
    if not _is_finite(value) or positive and value <= 0:
        raise GainChainError(f"{name}: must be a finite number{' above 0' if positive else ''}")
    return float(value)


def _db20(ratio):
    return 20 * math.log10(ratio)


def _floor(value):
    """Down to 0.1 dB, so that a rounded setting is never louder than the exact one."""
    return math.floor(round(value * 10, 6)) / 10 + 0.0


def _plain(value):
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if type(value) is float:                # the noise voltages are far below 1e-6
        return (round(value, 6) if abs(value) >= 1e-3 else float(f'{value:.6g}')) + 0.0
    return value


# ---- formulas ------------------------------------------------------------------------------------
def vrms_to_dbu(vrms):
    """dBu of a voltage: 0 dBu is sqrt(0.6) = 0.7746 Vrms."""
    return _db20(_finite(vrms, 'vrms', True) / DBU_REFERENCE_VRMS)


def dbu_to_vrms(dbu):
    """Vrms of a level in dBu, from -200 to 200."""
    if not -200 <= _finite(dbu, 'dbu') <= 200:
        raise GainChainError('dbu: must be from -200 to 200')
    return DBU_REFERENCE_VRMS * 10 ** (dbu / 20)


def output_vrms(dac_max_vrms, level_dbfs):
    """The DAC voltage of a sine at this level."""
    return _finite(dac_max_vrms, 'dac_max_vrms', True) * 10 ** (_finite(level_dbfs, 'level_dbfs') / 20)


def clip_voltage(rated_w, load_ohm):
    """The RMS voltage of the largest unclipped sine: sqrt(P * R)."""
    return math.sqrt(_finite(rated_w, 'rated_w', True) * _finite(load_ohm, 'load_ohm', True))


def amp_gain_db(rated_w, load_ohm, sensitivity_vrms):
    """The voltage gain that belongs to a rated power and an input sensitivity."""
    return _db20(clip_voltage(rated_w, load_ohm) / _finite(sensitivity_vrms, 'sensitivity_vrms', True))


def clip_onset_dbfs(dac_max_vrms, clip_input_vrms, attenuator_db=0.0):
    """The digital level at which the amplifier starts to clip. Above 0 it cannot be reached.

    It is also the overload margin of the amplifier input at 0 dBFS.
    """
    return (_db20(_finite(clip_input_vrms, 'clip_input_vrms', True) / _finite(dac_max_vrms, 'dac_max_vrms', True))
            - _finite(attenuator_db, 'attenuator_db'))


def peak_power_w(sine_vrms, impedance_ohm):
    """The peak power of a signal with the peaks of this sine: (sqrt(2) * V)^2 / R."""
    return 2 * _finite(sine_vrms, 'sine_vrms') ** 2 / _finite(impedance_ohm, 'impedance_ohm', True)


def continuous_power_w(peak_w, crest_factor_db):
    """The average power: peak * 10^(-crest / 10)."""
    return _finite(peak_w, 'peak_w') * 10 ** (-_finite(crest_factor_db, 'crest_factor_db') / 10)


def hiss_spl_db(noise_vrms, impedance_ohm, sensitivity_db, distance_m):
    """The SPL of a noise voltage at the speaker: sensitivity + 10 log10(V^2 / R) - 20 log10(d)."""
    volts, distance = _finite(noise_vrms, 'noise_vrms', True), _finite(distance_m, 'distance_m', True)
    return (_finite(sensitivity_db, 'sensitivity_db') + _db20(volts)
            - 10 * math.log10(_finite(impedance_ohm, 'impedance_ohm', True)) - _db20(distance))


# ---- setup ---------------------------------------------------------------------------------------
def list_presets():
    """The values of all presets by name, as a copy."""
    return {name: dict(values) for name, values in PRESETS.items()}


def _setup(preset, values):
    """All checked values. None stands for a value that is not given."""
    for name in values:
        if name not in LIMITS and name not in CHOICES:
            raise GainChainError(f'{name}: is not a known argument', 'unknown_field')
    base = {}
    if preset is not None:
        if type(preset) is not str or preset not in PRESETS:
            raise GainChainError(f"preset: must be one of {', '.join(PRESETS)}")
        base = {key: value for key, value in PRESETS[preset].items() if key != 'description'}
    stated = {**base, **{name: value for name, value in values.items() if value is not None}}
    setup = {**DEFAULTS, **stated}
    for name, allowed in CHOICES.items():
        if type(setup[name]) is not type(allowed[0]) or setup[name] not in allowed:
            raise GainChainError(f"{name}: must be one of {', '.join(map(str, allowed))}")
    biamp = setup['topology'] == 'biamp'
    for name in (*REQUIRED, *(TWEETER_REQUIRED if biamp else ())):
        if name not in setup:
            code = 'unsafe' if name == 'tweeter_hpf_hz' else 'missing_field'
            raise GainChainError(f'{name}: is required' + (' for a bi-amped tweeter' if name in TWEETER_REQUIRED
                                                           else ' without a preset'), code)
    setup = {name: _number(value, name) if name in LIMITS and value is not None else value
             for name, value in setup.items()}
    if not biamp:
        extra = [name for name in TWEETER_FIELDS if name in stated]
        if extra:
            raise GainChainError(f'{extra[0]}: is only for the topology biamp')
        del setup['tweeter_delay_ms']
    for role in ('speaker', *(('tweeter',) if biamp else ())):
        if setup[f'{role}_max_peak_w'] < setup[f'{role}_max_rms_w']:
            raise GainChainError(f'{role}_max_peak_w: must not be below {role}_max_rms_w')
    return setup


# ---- chain ---------------------------------------------------------------------------------------
def _amp(setup):
    """The amplifier behind its attenuator. The lower of the two stated clipping points counts."""
    volts = clip_voltage(setup['amp_rated_w'], setup['amp_load_ohm'])
    derived = amp_gain_db(setup['amp_rated_w'], setup['amp_load_ohm'], setup['amp_sensitivity_vrms'])
    gain = derived if setup['amp_gain_db'] is None else setup['amp_gain_db']
    clip_input = min(setup['amp_sensitivity_vrms'], volts / 10 ** (gain / 20))
    # The gain that is calculated with is never below what the sensitivity says: power and hiss are the worst case.
    gain = max(gain, derived)
    onset = clip_onset_dbfs(setup['dac_max_vrms'], clip_input, setup['amp_attenuator_db'])
    return {'voltage_gain_db': gain, 'attenuator_db': setup['amp_attenuator_db'],
            'effective_gain_db': gain + setup['amp_attenuator_db'], 'gain_from_sensitivity_db': derived,
            'clip_output_vrms': volts, 'clip_input_vrms': clip_input,
            'clip_input_with_attenuator_vrms': clip_input * 10 ** (-setup['amp_attenuator_db'] / 20),
            'input_overload_margin_db': onset, 'clip_onset_dbfs': onset, 'clips_at_0_dbfs': onset < -TOLERANCE_DB}


def _speakers(setup):
    roles = {'speaker': 'speaker'} if setup['topology'] == 'stereo' else {'woofer': 'speaker', 'tweeter': 'tweeter'}
    return {role: {'impedance': setup[f'{prefix}_impedance_ohm'], 'sensitivity': setup[f'{prefix}_sensitivity_db'],
                   'rms_w': setup[f'{prefix}_max_rms_w'], 'peak_w': setup[f'{prefix}_max_peak_w']}
            for role, prefix in roles.items()}


def _offsets(speakers):
    """The cuts that make the drivers equally loud for the same voltage; the least sensitive one has 0 dB."""
    levels = {role: item['sensitivity'] - 10 * math.log10(item['impedance']) for role, item in speakers.items()}
    lowest = min(levels.values())
    return {role: lowest - level for role, level in levels.items()}


def _full_scale(setup, amp, speaker):
    """(peak W at 0 dBFS if nothing clipped, highest level for the peak rating, highest trim for the thermal one)."""
    volts = output_vrms(setup['dac_max_vrms'], amp['effective_gain_db'])
    peak = peak_power_w(volts, speaker['impedance'])
    return (peak, 10 * math.log10(speaker['peak_w'] / peak),
            10 * math.log10(speaker['rms_w'] / peak) + setup['crest_factor_db'])


def _recommend(setup, amp, speakers):
    """Settings from the physics alone, without looking at the stated trim and limiter."""
    offsets, onset, ceilings, trims, peaks = _offsets(speakers), amp['clip_onset_dbfs'], {}, {}, {}
    for role, speaker in speakers.items():
        _, peaks[role], thermal = _full_scale(setup, amp, speaker)
        ceilings[role] = min(LIMITER_MAX_DBFS, _floor(min(onset, peaks[role]) - CLIP_MARGIN_DB))
        trims[role] = min(ceilings[role], thermal - CLIP_MARGIN_DB)
    base = min(0.0, *(trims[role] - offsets[role] for role in speakers))
    # As if CamillaDSP was not there: 0 dBFS must neither clip the amplifier nor exceed a peak rating.
    attenuator = _floor(setup['amp_attenuator_db'] + min(0.0, min(onset, *peaks.values()) - CLIP_MARGIN_DB))
    return {'limiter_dbfs': ceilings, 'digital_trim_db': {role: _floor(base + offsets[role]) for role in speakers},
            'base_trim_db': _floor(base), 'amp_attenuator_target_db': attenuator,
            'amp_gain_target_db': amp['voltage_gain_db'] + attenuator,
            'level_match_db': offsets}


def _refuse(message):
    raise GainChainError(message, 'unsafe')


def _attenuator_advice(advice):
    return f"set the amplifier attenuator to {advice['amp_attenuator_target_db']:.1f} dB or lower"


def _settings(setup, speakers, advice):
    """(limiter, trim) of every output: what was stated, else what is recommended."""
    lowest = min(advice['limiter_dbfs'].values())
    if setup['limiter_dbfs'] is None and lowest < LIMITER_MIN_DBFS:
        _refuse(f'limiter_dbfs: this chain needs a ceiling of {lowest:.1f} dBFS, below the bound of '
                f'{LIMITER_MIN_DBFS:g} dBFS; {_attenuator_advice(advice)}')
    limiters = {role: advice['limiter_dbfs'][role] if setup['limiter_dbfs'] is None else setup['limiter_dbfs']
                for role in speakers}
    if setup['digital_trim_db'] is not None:
        trims = {role: setup['digital_trim_db'] + advice['level_match_db'][role] for role in speakers}
    else:                                   # a stated limiter below the recommended one takes the trim with it
        extra = min(0.0, *(limiters[role] - advice['digital_trim_db'][role] for role in speakers))
        trims = {role: _floor(advice['digital_trim_db'][role] + extra) for role in speakers}
    return limiters, trims


def _noise(setup, amp, speaker):
    dac = output_vrms(setup['dac_max_vrms'], amp['effective_gain_db'] - setup['dac_snr_db'])
    own = amp['clip_output_vrms'] * 10 ** (-setup['amp_snr_db'] / 20)
    total = math.hypot(dac, own)
    spl = hiss_spl_db(total, speaker['impedance'], speaker['sensitivity'], setup['distance_m'])
    return {'dac_noise_vrms': dac, 'amp_noise_vrms': own, 'total_noise_vrms': total, 'spl_db': spl,
            'dominant': 'dac' if dac > own else 'amp',
            'risk': next((risk for limit, risk in HISS_LEVELS if spl < limit), HISS_WORST)}


def _output(setup, amp, role, speaker, limiter, trim):
    """Levels, powers and margins of one output. Unsafe ones are refused by _judge."""
    full, peak_level, _ = _full_scale(setup, amp, speaker)
    crest, clipped = setup['crest_factor_db'], peak_power_w(amp['clip_output_vrms'], speaker['impedance'])

    def average(crest_db):                  # clipping flattens peaks, so it can only take the average to the ceiling
        return min(full * 10 ** (min(trim - crest_db, limiter) / 10), clipped)
    peak, continuous = min(full * 10 ** (limiter / 10), clipped), average(crest)
    dac = output_vrms(setup['dac_max_vrms'], limiter)
    loud = speaker['sensitivity'] - _db20(setup['distance_m'])
    return {
        'role': role, 'digital_trim_db': trim, 'limiter_dbfs': limiter, 'dac_at_limiter_vrms': dac,
        'dac_at_limiter_dbu': vrms_to_dbu(dac), 'clip_headroom_db': amp['clip_onset_dbfs'] - limiter,
        'peak_w': peak, 'peak_rating_w': speaker['peak_w'], 'peak_headroom_db': peak_level - limiter,
        'continuous_w': continuous, 'thermal_rating_w': speaker['rms_w'],
        'thermal_margin_db': 10 * math.log10(speaker['rms_w'] / continuous),
        'continuous_spl_db': loud + 10 * math.log10(continuous), 'peak_spl_db': loud + 10 * math.log10(peak),
        'without_dsp': {'peak_w': min(full, clipped),
                        'continuous_w': min(continuous_power_w(full, crest), clipped)},
        'by_crest_factor': [{'crest_factor_db': item, 'signal': label, 'continuous_w': average(item),
                             'thermal_margin_db': 10 * math.log10(speaker['rms_w'] / average(item))}
                            for item, label in CREST_EXAMPLES],
        'hiss': _noise(setup, amp, speaker)}


def _judge(setup, amp, outputs, advice):
    """The findings; everything unsafe is refused here."""
    found = []

    def add(status, code, message):
        found.append({'status': status, 'code': code, 'message': message})
    for item in outputs:
        role, limiter = item['role'], item['limiter_dbfs']
        safe = advice['limiter_dbfs'][role]
        fix = (f'set the limiter to {safe:.1f} dBFS or lower' if safe >= LIMITER_MIN_DBFS
               else _attenuator_advice(advice))
        if item['clip_headroom_db'] < -TOLERANCE_DB:
            _refuse(f'limiter_dbfs: at {limiter:g} dBFS the amplifier is driven {-item["clip_headroom_db"]:.2f} dB into '
                    f'clipping, which starts at {amp["clip_onset_dbfs"]:.2f} dBFS; {fix}')
        if item['peak_headroom_db'] < -TOLERANCE_DB:
            _refuse(f'limiter_dbfs: at {limiter:g} dBFS the {role} gets {item["peak_w"]:.1f} W peak, rated '
                    f'{item["peak_rating_w"]:g} W; {fix}')
        if item['thermal_margin_db'] < -TOLERANCE_DB:
            _refuse(f'digital_trim_db: the {role} gets {item["continuous_w"]:.1f} W continuous at '
                    f'{setup["crest_factor_db"]:g} dB crest, rated {item["thermal_rating_w"]:g} W; set the trim to '
                    f'{advice["base_trim_db"]:.1f} dB or lower')
        if min(item['clip_headroom_db'], item['peak_headroom_db']) < CLIP_MARGIN_DB - TOLERANCE_DB:
            add('WARN', 'LITTLE_HEADROOM', f'The {role} limiter is less than {CLIP_MARGIN_DB:g} dB below clipping or the '
                f'peak rating; {fix}.')
        if item['digital_trim_db'] > limiter + TOLERANCE_DB:
            add('WARN', 'LIMITER_CLIPS_PEAKS', f'The {role} trim is above its limiter ceiling, so the limiter flattens '
                'loud peaks, which is heard as distortion.')
        sweep = item['by_crest_factor'][0]
        if sweep['thermal_margin_db'] < -TOLERANCE_DB:
            add('WARN', 'SWEEP_OVERHEATS', f'The settings are for {setup["crest_factor_db"]:g} dB crest. A full-scale '
                f'sine sweep would put {sweep["continuous_w"]:.1f} W into the {role}, rated '
                f'{item["thermal_rating_w"]:g} W.')
        if item['hiss']['risk'] in ('moderate', HISS_WORST):
            remedy = ('turn down the amplifier attenuator, a digital trim does not help'
                      if item['hiss']['dominant'] == 'dac' else 'only a quieter amplifier or more distance helps')
            add('WARN', 'HISS', f'{item["hiss"]["spl_db"]:.1f} dB SPL of hiss from the {role} '
                f'({item["hiss"]["risk"]}), mostly from the {item["hiss"]["dominant"].upper()}: {remedy}.')
    if amp['clips_at_0_dbfs']:
        add('WARN', 'DSP_IS_THE_ONLY_GUARD', f'Without CamillaDSP, 0 dBFS drives the amplifier '
            f'{-amp["clip_onset_dbfs"]:.2f} dB into clipping: {_attenuator_advice(advice)}.')
    elif advice['amp_attenuator_target_db'] < setup['amp_attenuator_db']:
        add('WARN', 'DSP_IS_THE_ONLY_GUARD', f'Without CamillaDSP, 0 dBFS leaves less than {CLIP_MARGIN_DB:g} dB to '
            f'clipping or goes beyond a peak rating: {_attenuator_advice(advice)}.')
    if setup['amp_gain_db'] is not None and abs(setup['amp_gain_db'] - amp['gain_from_sensitivity_db']) > 1:
        add('WARN', 'GAIN_MISMATCH', f'The stated gain of {setup["amp_gain_db"]:g} dB does not fit the sensitivity, which '
            f'gives {amp["gain_from_sensitivity_db"]:.1f} dB. The worst case of both was taken.')
    if setup['speaker_impedance_ohm'] < setup['amp_load_ohm'] or (
            setup['topology'] == 'biamp' and setup['tweeter_impedance_ohm'] < setup['amp_load_ohm']):
        add('WARN', 'LOW_LOAD', 'A speaker has a lower impedance than the load of the amplifier rating. Check that the '
            'amplifier is made for it: it could clip its current earlier than calculated here.')
    add('PASS', 'NO_CLIPPING', 'At the limiter ceiling the amplifier does not clip, and every speaker is within its '
        'peak and thermal rating.')
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _filter(kind, **parameters):
    return {'type': kind, 'parameters': parameters}


def _config(setup, outputs):
    filters, steps, biamp = {}, [], setup['topology'] == 'biamp'
    shared = []
    if setup['eq_gain_db'] < 0:
        filters['eq_cut'] = _filter('Biquad', type='Peaking', freq=setup['eq_freq_hz'], q=setup['eq_q'],
                                    gain=setup['eq_gain_db'])
        shared.append('eq_cut')
    if setup['shelf_gain_db'] < 0:
        filters['shelf_cut'] = _filter('Biquad', type=setup['shelf_type'], freq=setup['shelf_freq_hz'],
                                       q=setup['shelf_q'], gain=setup['shelf_gain_db'])
        shared.append('shelf_cut')
    for index, item in enumerate(outputs):
        role, names = item['role'], []
        filters[f'{role}_trim'] = _filter('Gain', gain=_plain(item['digital_trim_db']), inverted=False, mute=False)
        names += [f'{role}_trim', *shared]
        if biamp:
            kind = 'Highpass' if role == 'tweeter' else 'Lowpass'
            filters[f'{role}_{kind.lower()}'] = _filter('BiquadCombo', type=f'LinkwitzRiley{kind}',
                                                        freq=setup['tweeter_hpf_hz'], order=4)
            names.append(f'{role}_{kind.lower()}')
        delay = setup['tweeter_delay_ms' if role == 'tweeter' else 'delay_ms']
        if delay > 0:
            filters[f'{role}_delay'] = _filter('Delay', delay=delay, unit='ms', subsample=False)
            names.append(f'{role}_delay')
        filters[f'{role}_limiter'] = _filter('Limiter', clip_limit=item['limiter_dbfs'], soft_clip=False)
        names.append(f'{role}_limiter')
        steps.append({'type': 'Filter', 'channels': [2 * index, 2 * index + 1], 'names': names})
    count = 2 * len(outputs)
    config = {
        'title': 'Safe gain staging, cut-only',
        'devices': {
            'samplerate': setup['sample_rate_hz'], 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters}
    if biamp:
        config['mixers'] = {'biamp': {'channels': {'in': 2, 'out': count}, 'mapping': [
            {'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0, 'inverted': False}]}
            for dest in range(count)]}}
        steps.insert(0, {'type': 'Mixer', 'name': 'biamp'})
    config['pipeline'] = steps
    return config


def lint_options(config):
    """The options with which ``lint_dsp_config`` checks a configuration of this engine: 2 and 3 are tweeters."""
    return {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]} if 'mixers' in config else {'speaker_mode': 'stereo'}


def check_config(config):
    """The linter report of a safe configuration of this engine. Every unsafe value or linter finding is refused."""
    try:
        if config['devices']['volume_limit'] > 0:
            _refuse('config: volume_limit must not be above 0 dB')
        for mixer in config.get('mixers', {}).values():
            for target in mixer['mapping']:
                for source in target['sources']:
                    _number(source['gain'], 'digital_trim_db')
        for item in config['filters'].values():
            kind, values = item['type'], item['parameters']
            if kind not in ('Gain', 'Biquad', 'BiquadCombo', 'Delay', 'Limiter'):
                _refuse(f'config: a filter of the type {kind} is refused')
            if values.get('scale') not in (None, 'dB'):
                _refuse('config: a linear gain is refused')
            if 'gain' in values and not (_is_finite(values['gain']) and values['gain'] <= 0):
                _refuse('config: a gain above 0 dB is refused')
            if kind == 'Biquad' and values['type'].endswith('shelf'):
                _number(values['q'], 'shelf_q')
            if values.get('type') == 'LinkwitzRileyHighpass':
                _number(values['freq'], 'tweeter_hpf_hz')
            if kind == 'Delay':
                _number(values['delay'], 'delay_ms')
            if kind == 'Limiter':
                _number(values['clip_limit'], 'limiter_dbfs')
        report = lint_dsp_config(config, **lint_options(config))
    except (KeyError, TypeError, AttributeError):
        raise GainChainError('config: is not a configuration of this engine') from None
    except DspLinterError as error:
        raise GainChainError(f'config: {error}') from None
    if report['violations'] or report['warnings'] or report['verdict'] != 'pass':
        _refuse('config: ' + ' '.join(report['violations'] + report['warnings']))
    return report


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    if type(value) is float:                # never with an exponent, which some readers take for a text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent=0):
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_yaml_scalar(item)}'


def render_yaml(config):
    """The YAML text of a configuration of ``build_config``. One that was made unsafe is refused."""
    check_config(config)
    return '\n'.join(_yaml_lines(config)) + '\n'


# ---- analysis ------------------------------------------------------------------------------------
def analyze(preset=None, **values):
    """The report of one chain, as plain JSON, with its CamillaDSP configuration.

    The values are the names in ``LIMITS`` and ``CHOICES`` and replace those of the ``preset``. Without
    ``digital_trim_db`` and ``limiter_dbfs`` the recommended ones are used; stated ones are judged and, if unsafe,
    refused with GainChainError.
    """
    setup = _setup(preset, values)
    amp, speakers = _amp(setup), _speakers(setup)
    advice = _recommend(setup, amp, speakers)
    limiters, trims = _settings(setup, speakers, advice)
    for role, trim in trims.items():
        if trim < LIMITS['digital_trim_db'][0]:
            _refuse(f'digital_trim_db: the {role} needs {trim:.1f} dB, below the bound of -60 dB; '
                    f'{_attenuator_advice(advice)}')
    outputs = [_output(setup, amp, role, speaker, limiters[role], trims[role]) for role, speaker in speakers.items()]
    findings = _judge(setup, amp, outputs, advice)
    config = _config(setup, outputs)
    lint = check_config(config)
    volts = setup['dac_max_vrms']
    return _plain({
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'status': 'WARN' if any(item['status'] == 'WARN' for item in findings) else 'PASS', 'preset': preset,
        'inputs': setup,
        'dac': {'at_0_dbfs_vrms': volts, 'at_0_dbfs_dbu': vrms_to_dbu(volts), 'snr_db': setup['dac_snr_db'],
                'noise_vrms': output_vrms(volts, -setup['dac_snr_db'])},
        'amp': amp, 'outputs': outputs, 'recommended': advice, 'findings': findings,
        'linter': {name: lint[name] for name in ('verdict', 'violations', 'warnings')},
        'camilladsp_config': config, 'camilladsp_yaml': render_yaml(config),
        'assumptions': ASSUMPTIONS, 'safety_note': SAFETY_NOTE})


def build_config(preset=None, **values):
    """The checked CamillaDSP configuration of ``analyze``, as a dict. The devices are placeholders."""
    return analyze(preset, **values)['camilladsp_config']


def write_config(report, directory):
    """Write the YAML of a report into an existing directory and return its path. No file is ever replaced."""
    path = Path(directory) / f"gain-staging-{(report['preset'] or 'custom').replace('_', '-')}.yml"
    try:
        with open(path, 'x', encoding='utf-8') as file:
            file.write(report['camilladsp_yaml'])
    except FileExistsError:
        raise GainChainError(f'write_config: {path} exists and is not replaced', 'file_error') from None
    except (OSError, ValueError) as error:
        raise GainChainError(f"write_config: cannot write {path}: {getattr(error, 'strerror', None) or error}",
                             'file_error') from None
    return str(path)


# ---- command line --------------------------------------------------------------------------------
def _report_text(report):
    inputs, dac, amp, advice = (report[name] for name in ('inputs', 'dac', 'amp', 'recommended'))
    onset = amp['clip_onset_dbfs']
    lines = [
        f"Gain chain: {report['status']}" + (f" ({report['preset']})" if report['preset'] else ''),
        f"  DAC at 0 dBFS      {dac['at_0_dbfs_vrms']:.3f} Vrms ({dac['at_0_dbfs_dbu']:+.2f} dBu), SNR "
        f"{dac['snr_db']:g} dB",
        f"  Amplifier          {inputs['amp_rated_w']:g} W into {inputs['amp_load_ohm']:g} ohm "
        f"({amp['clip_output_vrms']:.2f} Vrms), gain {amp['voltage_gain_db']:.2f} dB, attenuator "
        f"{amp['attenuator_db']:.1f} dB",
        f"  Amp clips from     {onset:.2f} dBFS" + (
            f' (input overloaded by {-onset:.2f} dB at 0 dBFS)' if amp['clips_at_0_dbfs']
            else ' (never reached: the input has that much margin at 0 dBFS)')]
    for item in report['outputs']:
        hiss = item['hiss']
        lines += [
            f"{item['role'].capitalize()}:",
            f"  Trim and limiter   {item['digital_trim_db']:.1f} dB, {item['limiter_dbfs']:.1f} dBFS "
            f"({item['clip_headroom_db']:.2f} dB below clipping)",
            f"  DAC at the limiter {item['dac_at_limiter_vrms']:.3f} Vrms ({item['dac_at_limiter_dbu']:+.2f} dBu)",
            f"  Peak power         {item['peak_w']:.1f} W of {item['peak_rating_w']:g} W, {item['peak_spl_db']:.1f} dB "
            f"SPL at {inputs['distance_m']:g} m",
            f"  Continuous power   {item['continuous_w']:.1f} W of {item['thermal_rating_w']:g} W at "
            f"{inputs['crest_factor_db']:g} dB crest, thermal margin {item['thermal_margin_db']:.2f} dB",
            *(f"    {row['crest_factor_db']:>2g} dB {row['signal']:<15}{row['continuous_w']:>8.1f} W, margin "
              f"{row['thermal_margin_db']:.2f} dB" for row in item['by_crest_factor']),
            f"  Without the DSP    up to {item['without_dsp']['peak_w']:.1f} W peak, "
            f"{item['without_dsp']['continuous_w']:.1f} W continuous",
            f"  Hiss               {hiss['spl_db']:.1f} dB SPL at {inputs['distance_m']:g} m ({hiss['risk']}), mostly "
            f"from the {hiss['dominant'].upper()}"]
    lines += ['Recommended:', *(
        f"  {role.capitalize():<18} trim {advice['digital_trim_db'][role]:.1f} dB, limiter "
        f"{advice['limiter_dbfs'][role]:.1f} dBFS" for role in advice['limiter_dbfs']),
        f"  Amp attenuator     {advice['amp_attenuator_target_db']:.1f} dB (gain "
        f"{advice['amp_gain_target_db']:.2f} dB): no clipping at 0 dBFS even without the DSP",
        'Checks:', *(f"  [{item['status']}] {item['code']}: {item['message']}" for item in report['findings']),
        f"  DSP linter: {report['linter']['verdict']}, {len(report['linter']['violations'])} violations, "
        f"{len(report['linter']['warnings'])} warnings", report['safety_note']]
    return '\n'.join(lines)


def _emit(text):
    """Print a text. A reader that has stopped, like head, is no error."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.gain_staging_clipping_engine', allow_abbrev=False,
        description='Calculate amplifier clipping, speaker power and hiss of a gain chain, and safe CamillaDSP settings.',
        epilog='Exit status: 0 safe (also with warnings), 2 refused: unsafe or invalid values, or a file that cannot be '
               'written.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help='start from a preset; other options replace its values')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true', help='print JSON')
    form.add_argument('--yaml', action='store_true', help='print only the CamillaDSP configuration')
    parser.add_argument('--write-config', metavar='DIR',
                        help='also write the configuration into this existing directory; no file is replaced')
    for name, allowed in CHOICES.items():
        parser.add_argument('--' + name.replace('_', '-'), type=type(allowed[0]), metavar='VALUE',
                            help=f"{', '.join(map(str, allowed))} (default {DEFAULTS[name]})")
    for name, (low, high, unit, text) in LIMITS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='N',
                            help=f'{text}; {low:g} to {high:g} {unit}'.rstrip())
    return parser


def main(argv=None):
    """Print the report of the given chain. 0 is safe, 2 refused; a refusal emits no configuration."""
    options = vars(_parser().parse_args(argv))
    as_json, as_yaml, listing, directory = (options.pop(name)
                                            for name in ('json', 'yaml', 'list_presets', 'write_config'))
    if listing:
        _emit(json.dumps(list_presets(), indent=2) if as_json else '\n'.join(
            ['Presets:', *(f"  {name:<36}{values['description']}" for name, values in PRESETS.items())]))
        return 0
    try:
        report = analyze(**options)
        written = None if directory is None else write_config(report, directory)
    except GainChainError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if as_json:
        _emit(json.dumps({**report, 'written': written}, indent=2, allow_nan=False))
    elif as_yaml:
        _emit(report['camilladsp_yaml'].rstrip('\n'))
    else:
        _emit(_report_text(report) + (f'\nWritten: {written}' if written else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
