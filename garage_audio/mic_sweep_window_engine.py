"""Quasi-anechoic gate window, sweep level and microphone orientation for a garage measurement (stdlib only).

``evaluate(preset=None, **values)`` judges one measurement setup. It takes the fields of ``DEFAULTS`` and returns a plain
JSON dict. Nothing is played, recorded, applied or written: the CamillaDSP configuration in the result is a proposal.

* Speed of sound: c = 331.3 + 0.606 T.
* A reflection is the path from the mirror image of the speaker. Floor, ceiling and one sidewall, which is equally far from
  the speaker and the microphone, are compared; the earliest one limits the window.
* Gate window: t = max(0.5, t_first_reflection - 0.3) ms. Lowest frequency it resolves: f_min = 1000 / t Hz.
* Signal to noise ratio: +3 dB per doubling of the sweep length and per doubling of the coherent averages.

A sweep is never louder than -12 dBFS and a channel identification never louder than -20 dBFS. Poor SNR is answered with
longer sweeps and averages, never with more level. A value that breaks a safety limit raises ``SweepSafetyError``; an
unusable one raises ``SweepWindowError``.
"""
import argparse
import json
import math
import sys

from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import ConsensusError, parse_emitted_yaml, to_yaml

SAMPLE_RATE_HZ = 48000
CHUNK_SIZE = 1024
LEVEL_CEILING_DBFS = {'sweep': -12.0, 'identify': -20.0}
MIN_LEVEL_DBFS = -100.0
LIMITER_RANGE_DBFS = (-12.0, -0.1)
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE = 18.0, 0.75
MAX_SUBSONIC_HZ = 60.0
GUARD_MS, MIN_WINDOW_MS = 0.3, 0.5
NEARFIELD_SHARE = 0.11
TARGET_SNR_DB = 25.0
DB_PER_DOUBLING = 3.0
SWEEP_LENGTHS = (262144, 524288, 1048576)
AVERAGE_COUNTS = (1, 2, 4, 8, 16)
SNR_CLASSES = ((35.0, 'EXCELLENT_THD_AND_EQ'), (25.0, 'GOOD_FOR_EQ'),
               (15.0, 'MARGINAL_USE_LONGER_SWEEP_OR_AVERAGES'), (-math.inf, 'UNUSABLE_TOO_NOISY'))
HEARING_ADVISORY_DBA = 85.0
HEIGHT_TOLERANCE_M = 0.01
ORIENTATIONS = ('0deg', '90deg')
# The orientation that each measurement needs. None: a channel check does not depend on it.
MEASUREMENTS = {'single_speaker_quasi_anechoic': '0deg', 'room_average': '90deg', 'multi_speaker': '90deg',
                'subwoofer_mmm': '90deg', 'channel_identify': None}
BOUNDARIES = ('floor', 'ceiling', 'sidewall')

DEFAULTS = {
    'speaker_height_m': 1.2, 'mic_height_m': 1.2, 'mic_distance_m': 1.0, 'ceiling_height_m': 2.7,
    'sidewall_distance_m': 1.5, 'temp_c': 20.0, 'woofer_diameter_m': 0.165,
    'ambient_noise_floor_dba': 45.0, 'estimated_sweep_spl_dba': 80.0, 'sweep_level_dbfs': None, 'mode': 'sweep',
    'mic_orientation': None, 'cal_file_orientation': None, 'measurement_type': None,
    'fb_hz': None, 'subsonic_hpf_hz': None, 'limiter_dbfs': -12.0, 'output_channels': 2}
TEXT_FIELDS = ('mode', 'mic_orientation', 'cal_file_orientation', 'measurement_type')
LIMITS = {'temp_c': (-40.0, 60.0), 'ambient_noise_floor_dba': (0.0, 140.0), 'estimated_sweep_spl_dba': (0.0, 140.0)}
GEOMETRY_FIELDS = ('mic_distance_m', 'speaker_height_m', 'mic_height_m', 'ceiling_height_m', 'sidewall_distance_m',
                   'woofer_diameter_m')
OVERRIDES = {
    'allow_sweep_over_minus_12': 'a sweep is never louder than -12 dBFS; use a longer sweep or more averages',
    'allow_identify_over_minus_20': 'a channel identification is never louder than -20 dBFS',
    'bypass_limiter': 'the output limiter is mandatory and last in the pipeline'}
PRESETS = {
    'center_bay_1m_quasi_anechoic_sweep': {
        'summary': 'One speaker in the middle of the bay, microphone on axis at 1 m, quiet garage',
        'values': {'speaker_height_m': 1.4, 'mic_height_m': 1.4, 'mic_distance_m': 1.0, 'ceiling_height_m': 3.0,
                   'sidewall_distance_m': 2.2, 'sweep_level_dbfs': -14.0, 'ambient_noise_floor_dba': 42.0,
                   'estimated_sweep_spl_dba': 84.0, 'mic_orientation': '0deg', 'cal_file_orientation': '0deg',
                   'measurement_type': 'single_speaker_quasi_anechoic'}},
    'workbench_room_average_90deg_sweep': {
        'summary': 'Room average at the workbench, microphone at the ceiling, sub ported at 28 Hz',
        'values': {'mic_distance_m': 2.2, 'sweep_level_dbfs': -12.0, 'ambient_noise_floor_dba': 45.0,
                   'estimated_sweep_spl_dba': 82.0, 'mic_orientation': '90deg', 'cal_file_orientation': '90deg',
                   'measurement_type': 'room_average', 'fb_hz': 28.0, 'subsonic_hpf_hz': 21.0}},
    'direct_channel_identify_minus20_safe': {
        'summary': 'Quick check of which output is left, right and sub, at -20 dBFS',
        'values': {'mode': 'identify', 'sweep_level_dbfs': -20.0, 'estimated_sweep_spl_dba': 74.0,
                   'measurement_type': 'channel_identify', 'fb_hz': 28.0, 'subsonic_hpf_hz': 21.0,
                   'output_channels': 3}},
    'noisy_hvac_garage_averaging_advisory': {
        'summary': 'HVAC and compressor at 58 dBA: more averages, not more level',
        'values': {'mic_distance_m': 2.0, 'sweep_level_dbfs': -12.0, 'ambient_noise_floor_dba': 58.0,
                   'estimated_sweep_spl_dba': 73.5, 'mic_orientation': '90deg', 'cal_file_orientation': '90deg',
                   'measurement_type': 'room_average'}},
    'unsafe_sweep_above_minus_12_dbfs': {
        'summary': 'REFUSED: asks for a sweep at -6 dBFS',
        'values': {'sweep_level_dbfs': -6.0}},
    'unsafe_identify_above_minus_20_dbfs': {
        'summary': 'REFUSED: asks for a channel identification at -12 dBFS',
        'values': {'mode': 'identify', 'sweep_level_dbfs': -12.0}},
    'unsafe_limiter_bypass': {
        'summary': 'REFUSED: asks for a configuration without a limiter',
        'values': {'sweep_level_dbfs': -12.0, 'bypass_limiter': True}}}
UNSAFE_PRESETS = tuple(name for name in PRESETS if name.startswith('unsafe_'))
SAFE_PRESETS = tuple(name for name in PRESETS if name not in UNSAFE_PRESETS)


class SweepWindowError(ValueError):
    """An unusable value or an unknown name."""
    code = 'invalid_input'


class SweepSafetyError(SweepWindowError):
    """A usable value that asks for something unsafe."""
    code = 'safety_refusal'


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low=-math.inf, high=math.inf):
    if type(value) not in (int, float):
        raise SweepWindowError(f'{name}: must be a number, not {type(value).__name__}')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise SweepWindowError(f'{name}: must be finite')
    if not low <= value <= high:
        raise SweepWindowError(f'{name}: must be from {low:g} to {high:g}, got {value:g}')
    return value


def _positive(value, name):
    value = _number(value, name)
    if value <= 0:
        raise SweepWindowError(f'{name}: must be more than 0, got {value:g}')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise SweepWindowError(f'{name}: must be one of {", ".join(allowed)}, got {value!r}')
    return value


def check_level(level_dbfs, mode='sweep'):
    """The level, if it is at or below the hard ceiling of the mode."""
    ceiling = LEVEL_CEILING_DBFS[_choice(mode, 'mode', LEVEL_CEILING_DBFS)]
    level = _number(level_dbfs, 'sweep_level_dbfs')
    if level > ceiling:
        raise SweepSafetyError(f'sweep_level_dbfs: {level:g} dBFS is above the {ceiling:g} dBFS ceiling of mode {mode}')
    return _number(level, 'sweep_level_dbfs', MIN_LEVEL_DBFS, ceiling)


def check_limiter(value):
    value = _number(value, 'limiter_dbfs')
    low, high = LIMITER_RANGE_DBFS
    if not low <= value <= high:
        raise SweepSafetyError(f'limiter_dbfs: {value:g} dBFS is outside [{low:g}, {high:g}] dBFS')
    return value


def required_subsonic_hz(fb_hz=None):
    """The lowest allowed subsonic high-pass: max(18, 0.75 fb)."""
    return SUBSONIC_FLOOR_HZ if fb_hz is None else max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * _positive(fb_hz, 'fb_hz'))


def check_subsonic(fb_hz=None, subsonic_hpf_hz=None):
    """The corner to use: the given one if it is high enough, the lowest allowed one for a port, or None."""
    if fb_hz is None and subsonic_hpf_hz is None:
        return None
    floor = required_subsonic_hz(fb_hz)
    corner = floor if subsonic_hpf_hz is None else _positive(subsonic_hpf_hz, 'subsonic_hpf_hz')
    if corner < floor:
        raise SweepSafetyError(f'subsonic_hpf_hz: {corner:g} Hz is below {floor:g} Hz, '
                               f'the larger of {SUBSONIC_FLOOR_HZ:g} Hz and {SUBSONIC_SHARE:g} fb')
    if corner > MAX_SUBSONIC_HZ:
        raise SweepWindowError(f'subsonic_hpf_hz: {corner:g} Hz is above {MAX_SUBSONIC_HZ:g} Hz, not a subsonic filter')
    return corner


def _setup(preset, values):
    if preset is not None and (type(preset) is not str or preset not in PRESETS):
        raise SweepWindowError(f'preset: unknown {preset!r}; one of {", ".join(PRESETS)}')
    values = {**(PRESETS[preset]['values'] if preset else {}), **values}
    # A flag of the preset cannot be switched off again: the preset is refused as a whole.
    for name, reason in OVERRIDES.items():
        asked = values.pop(name, False)
        if type(asked) is not bool:
            raise SweepWindowError(f'{name}: must be true or false')
        if asked or (preset and PRESETS[preset]['values'].get(name)):
            raise SweepSafetyError(f'{name}: refused; {reason}')
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise SweepWindowError(f'{unknown[0]}: unknown parameter')
    setup = {**DEFAULTS, **values}
    mode = _choice(setup['mode'], 'mode', LEVEL_CEILING_DBFS)
    if setup['sweep_level_dbfs'] is None:
        setup['sweep_level_dbfs'] = LEVEL_CEILING_DBFS[mode]
    setup['sweep_level_dbfs'] = check_level(setup['sweep_level_dbfs'], mode)
    setup['limiter_dbfs'] = check_limiter(setup['limiter_dbfs'])
    setup['subsonic_hpf_hz'] = check_subsonic(setup['fb_hz'], setup['subsonic_hpf_hz'])
    if setup['fb_hz'] is not None:
        setup['fb_hz'] = float(setup['fb_hz'])
    for name, limits in LIMITS.items():
        setup[name] = _number(setup[name], name, *limits)
    for name in GEOMETRY_FIELDS:
        setup[name] = _positive(setup[name], name)
    if type(setup['output_channels']) is not int or not 1 <= setup['output_channels'] <= 8:
        raise SweepWindowError('output_channels: must be a whole number from 1 to 8')
    if setup['measurement_type'] is None:
        setup['measurement_type'] = 'channel_identify' if mode == 'identify' else 'single_speaker_quasi_anechoic'
    needed = MEASUREMENTS[_choice(setup['measurement_type'], 'measurement_type', MEASUREMENTS)]
    if setup['mic_orientation'] is None:
        setup['mic_orientation'] = needed or '0deg'
    return setup


# ---- geometry and gate ---------------------------------------------------------------------------
def speed_of_sound(temp_c=20.0):
    return 331.3 + 0.606 * _number(temp_c, 'temp_c', *LIMITS['temp_c'])


def reflection_geometry(speaker_height_m, mic_height_m, mic_distance_m, ceiling_height_m, sidewall_distance_m, temp_c=20.0,
                        woofer_diameter_m=0.165):
    """Path length and delay of each first reflection, the gate window, and the splice below it."""
    values = dict(zip(GEOMETRY_FIELDS, (mic_distance_m, speaker_height_m, mic_height_m, ceiling_height_m,
                                        sidewall_distance_m, woofer_diameter_m)))
    distance, speaker, mic, ceiling, side, woofer = (_positive(value, name) for name, value in values.items())
    for name, height in (('speaker_height_m', speaker), ('mic_height_m', mic)):
        if height >= ceiling:
            raise SweepWindowError(f'{name}: must be below ceiling_height_m')
    c = speed_of_sound(temp_c)
    paths = {'floor': math.hypot(distance, speaker + mic),
             'ceiling': math.hypot(distance, (ceiling - speaker) + (ceiling - mic)),
             'sidewall': math.hypot(distance, 2 * side)}
    limiting = min(BOUNDARIES, key=paths.get)
    first_ms = 1000 * (paths[limiting] - distance) / c
    window_ms = max(MIN_WINDOW_MS, first_ms - GUARD_MS)
    slant = math.hypot(distance, speaker - mic)
    return {
        'speed_of_sound_mps': c, 'd_direct_m': distance, 'direct_arrival_ms': 1000 * distance / c,
        'reflections': {name: {'path_m': path, 'extra_path_m': path - distance, 'arrival_ms': 1000 * path / c,
                               'delay_after_direct_ms': 1000 * (path - distance) / c}
                        for name, path in paths.items()},
        'limiting_boundary': limiting, 't_first_reflection_ms': first_ms, 't_window_ms': window_ms,
        'f_min_window_hz': 1000 / window_ms, 'window_contains_reflection': window_ms >= first_ms,
        'slant_direct_m': slant,
        'slant_window_ms': max(MIN_WINDOW_MS, 1000 * (paths[limiting] - slant) / c - GUARD_MS),
        'splice_below_hz': 1000 / window_ms, 'd_nearfield_max_m': NEARFIELD_SHARE * woofer,
        'nearfield_valid_below_hz': c / (math.pi * woofer)}


# ---- signal to noise ratio -----------------------------------------------------------------------
def classify_snr(snr_db):
    snr = _number(snr_db, 'snr_db')
    return next(label for low, label in SNR_CLASSES if snr >= low)


def improvement_db(sweep_length, averages):
    """SNR gained over one sweep of the shortest length."""
    if sweep_length not in SWEEP_LENGTHS:
        raise SweepWindowError(f'sweep_length: must be one of {", ".join(map(str, SWEEP_LENGTHS))}')
    if type(averages) is not int or averages < 1:
        raise SweepWindowError('averages: must be a whole number from 1')
    return DB_PER_DOUBLING * (math.log2(sweep_length / SWEEP_LENGTHS[0]) + math.log2(averages))


def snr_analysis(ambient_noise_floor_dba, estimated_sweep_spl_dba, sweep_level_dbfs=-12.0, mode='sweep'):
    """Class of one 262144-sample sweep at this level, and the length and averages that reach 25 dB at the same level."""
    level = check_level(sweep_level_dbfs, mode)
    noise = _number(ambient_noise_floor_dba, 'ambient_noise_floor_dba', *LIMITS['ambient_noise_floor_dba'])
    signal = _number(estimated_sweep_spl_dba, 'estimated_sweep_spl_dba', *LIMITS['estimated_sweep_spl_dba'])
    snr = round(signal - noise, 9)          # 60.1 - 35.1 is 25, not 24.999...
    options = []
    for length in SWEEP_LENGTHS:
        count = next((count for count in AVERAGE_COUNTS if snr + improvement_db(length, count) >= TARGET_SNR_DB), None)
        options.append({'sweep_length_samples': length, 'averages': count,
                        'effective_snr_db': None if count is None else snr + improvement_db(length, count)})
    reached = [item for item in options if item['averages'] is not None]
    if reached:
        best = min(reached, key=lambda item: (item['averages'], item['sweep_length_samples']))
        length, count = best['sweep_length_samples'], best['averages']
    else:
        length, count = SWEEP_LENGTHS[-1], AVERAGE_COUNTS[-1]
    effective = snr + improvement_db(length, count)
    return {'snr_db': snr, 'snr_class': classify_snr(snr), 'target_snr_db': TARGET_SNR_DB,
            'target_reached': bool(reached), 'recommended_sweep_length_samples': length,
            'recommended_sweep_seconds': length / SAMPLE_RATE_HZ, 'recommended_averages': count,
            'effective_snr_db': effective, 'effective_snr_class': classify_snr(effective),
            'recommended_level_dbfs': level, 'level_ceiling_dbfs': LEVEL_CEILING_DBFS[mode], 'options': options}


# ---- microphone orientation ----------------------------------------------------------------------
def orientation_check(mic_orientation, measurement_type, cal_file_orientation=None):
    """Compare how the microphone points with the measurement and with its calibration file."""
    _choice(mic_orientation, 'mic_orientation', ORIENTATIONS)
    needed = MEASUREMENTS[_choice(measurement_type, 'measurement_type', MEASUREMENTS)]
    if cal_file_orientation is not None:
        _choice(cal_file_orientation, 'cal_file_orientation', ORIENTATIONS)
    issues = []
    if needed and mic_orientation != needed:
        issues.append({'code': 'ORIENTATION_MEASUREMENT_MISMATCH', 'message':
                       f'{measurement_type} needs the microphone at {needed}, but it is at {mic_orientation}.'})
    if cal_file_orientation not in (None, mic_orientation):
        issues.append({'code': 'CAL_FILE_ORIENTATION_MISMATCH', 'message':
                       f'The calibration file is for {cal_file_orientation}, but the microphone is at {mic_orientation}: '
                       'the treble will be wrong. Load the other file.'})
    return {'mic_orientation': mic_orientation, 'cal_file_orientation': cal_file_orientation,
            'measurement_type': measurement_type, 'needed_orientation': needed,
            'status': 'MISMATCH' if issues else 'OK', 'issues': issues}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_config(sweep_level_dbfs=-12.0, mode='sweep', *, fb_hz=None, subsonic_hpf_hz=None, limiter_dbfs=-12.0,
                 output_channels=2):
    """A one-to-one passthrough: flat gain, a subsonic high-pass if asked for, and the limiter last on every channel."""
    level, limit = check_level(sweep_level_dbfs, mode), check_limiter(limiter_dbfs)
    corner = check_subsonic(fb_hz, subsonic_hpf_hz)
    filters = {'measurement_gain': {'type': 'Gain', 'parameters': {'gain': level, 'inverted': False, 'mute': False}}}
    if corner is not None:
        filters['subsonic_highpass'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': corner, 'order': 4}}
    filters['safety_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limit, 'soft_clip': False}}
    device = {'type': 'Alsa', 'channels': output_channels, 'format': 'S32_LE'}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [channel], 'names': list(filters)}
                         for channel in range(output_channels)]}


def render_yaml(config, mode='sweep'):
    notes = ['Measurement configuration, a proposal. Replace the placeholder devices in a copy.',
             f'Mode {mode}: never above {LEVEL_CEILING_DBFS[mode]:g} dBFS. The gain expects a full-scale (0 dBFS) stimulus.',
             'No crossover: not for active speakers, whose tweeters need their high-pass. Never remove the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text, mode='sweep', fb_hz=None):
    """Read an emitted text back and refuse it unless every safety rule holds. Returns the linter summary."""
    try:
        config = parse_emitted_yaml(text)
        filters, channels = config['filters'], config['devices']['playback']['channels']
        chains = {channel: [] for channel in range(channels)}
        for step in config['pipeline']:
            if step['type'] != 'Filter' or step.get('bypassed'):
                raise SweepSafetyError('pipeline: only active Filter steps are allowed')
            for channel in step['channels']:
                chains[channel] += [filters[name] for name in step['names']]
        for channel, chain in chains.items():
            kinds = [item['type'] for item in chain]
            if kinds.count('Limiter') != 1 or kinds[-1] != 'Limiter':
                raise SweepSafetyError(f'pipeline: the limiter is not last on channel {channel}')
            check_limiter(chain[-1]['parameters']['clip_limit'])
            if kinds.count('Gain') != 1:
                raise SweepSafetyError(f'pipeline: channel {channel} needs exactly one measurement gain')
            check_level(chain[kinds.index('Gain')]['parameters']['gain'], mode)
            corners = [item['parameters'] for item in chain if item['type'] == 'BiquadCombo']
            if len(kinds) != 2 + len(corners):
                raise SweepSafetyError(f'pipeline: channel {channel} has a filter that does not belong here')
            for item in corners:
                if item['type'] != 'ButterworthHighpass' or item['order'] != 4:
                    raise SweepSafetyError('subsonic_highpass: must be a ButterworthHighpass of order 4')
                check_subsonic(fb_hz, item['freq'])
            if fb_hz is not None and not corners:
                raise SweepSafetyError(f'pipeline: channel {channel} has no subsonic high-pass for the port')
    except (ConsensusError, KeyError, TypeError, IndexError, AttributeError):
        raise SweepWindowError('yaml: is not a configuration of this engine') from None
    ported = {} if fb_hz is None else {'ported_sub_channels': list(chains), 'port_tuning_hz': fb_hz}
    lint = lint_dsp_config(config, **ported)
    if lint['violations'] or lint['warnings']:
        raise SweepSafetyError('config: ' + ' '.join(map(str, lint['violations'] + lint['warnings'])))
    return {'verdict': lint['verdict'], 'violations': len(lint['violations']), 'warnings': len(lint['warnings'])}


# ---- evaluation ----------------------------------------------------------------------------------
def _tidy(value):
    if isinstance(value, dict):
        return {key: _tidy(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_tidy(item) for item in value]
    return round(value, 6) + 0.0 if isinstance(value, float) else value


def _advice(setup, geometry, snr, orientation):
    flags, advice = [], []

    def add(flag, text):
        flags.append(flag)
        advice.append(text)
    if setup['measurement_type'] == 'single_speaker_quasi_anechoic':
        advice.append(f"Gate at {geometry['t_window_ms']:.2f} ms. Below {geometry['f_min_window_hz']:.0f} Hz splice in a "
                      f"nearfield sweep, at most {1000 * geometry['d_nearfield_max_m']:.0f} mm from the woofer, or a "
                      'ground-plane sweep.')
        if geometry['window_contains_reflection']:
            add('WINDOW_CONTAINS_REFLECTION',
                f"The first reflection comes after {geometry['t_first_reflection_ms']:.2f} ms, "
                f"inside the {MIN_WINDOW_MS:g} ms minimum window: move away from the {geometry['limiting_boundary']}.")
        if abs(setup['speaker_height_m'] - setup['mic_height_m']) > HEIGHT_TOLERANCE_M:
            add('UNEQUAL_HEIGHTS', 'Speaker and microphone are not equally high, so the direct sound comes later than '
                f"assumed. Gate at {geometry['slant_window_ms']:.2f} ms, or level the microphone.")
        if geometry['f_min_window_hz'] > geometry['nearfield_valid_below_hz']:
            add('SPLICE_ABOVE_NEARFIELD_RANGE', 'The window ends above the range of a nearfield sweep '
                f"({geometry['nearfield_valid_below_hz']:.0f} Hz): use a ground-plane sweep or more space.")
    elif orientation['needed_orientation'] == '90deg':
        advice.append('Do not gate this measurement: the gate window is only for one speaker measured on axis.')
    if snr['snr_db'] < TARGET_SNR_DB:
        plan = (f"{snr['recommended_averages']} x {snr['recommended_sweep_length_samples']} samples at "
                f"{snr['recommended_level_dbfs']:g} dBFS give {snr['effective_snr_db']:.1f} dB")
        if snr['target_reached']:
            add('LOW_SNR', f'{plan}. Do not raise the level.')
        else:
            add('SNR_TARGET_NOT_REACHED', f'Even {plan}. Switch the noise off or move the microphone closer; do not '
                'raise the level.')
    if setup['estimated_sweep_spl_dba'] >= HEARING_ADVISORY_DBA:
        add('HEARING_PROTECTION', f"{setup['estimated_sweep_spl_dba']:g} dBA: leave the garage or wear hearing protection.")
    for issue in orientation['issues']:
        add(issue['code'], issue['message'])
    return flags, advice


def evaluate(preset=None, **values):
    """Judge one setup and return a JSON dict. ``values`` replace those of the preset."""
    setup = _setup(preset, values)
    geometry = reflection_geometry(**{name: setup[name] for name in (*GEOMETRY_FIELDS, 'temp_c')})
    snr = snr_analysis(setup['ambient_noise_floor_dba'], setup['estimated_sweep_spl_dba'], setup['sweep_level_dbfs'],
                       setup['mode'])
    orientation = orientation_check(setup['mic_orientation'], setup['measurement_type'], setup['cal_file_orientation'])
    config = build_config(setup['sweep_level_dbfs'], setup['mode'], fb_hz=setup['fb_hz'],
                          subsonic_hpf_hz=setup['subsonic_hpf_hz'], limiter_dbfs=setup['limiter_dbfs'],
                          output_channels=setup['output_channels'])
    text = render_yaml(config, setup['mode'])
    lint = audit_yaml(text, setup['mode'], setup['fb_hz'])
    flags, recommendations = _advice(setup, geometry, snr, orientation)
    return {'preset': preset, 'inputs': setup, 'geometry': _tidy(geometry), 'snr': _tidy(snr), 'orientation': orientation,
            'limiter': {'clip_limit_dbfs': setup['limiter_dbfs'], 'last_in_pipeline': True},
            'flags': flags, 'recommendations': recommendations, 'lint': lint, 'camilladsp_config': config, 'yaml': text}


def refused_presets():
    """The unsafe presets, each with the reason for its refusal."""
    rows = []
    for name in UNSAFE_PRESETS:
        try:
            evaluate(name)
        except SweepSafetyError as error:
            rows.append({'preset': name, 'refused': True, 'reason': str(error)})
        else:
            raise SweepWindowError(f'{name}: was not refused')
    return rows


# ---- command line --------------------------------------------------------------------------------
def report_text(result):
    setup, geometry, snr, mic = (result[key] for key in ('inputs', 'geometry', 'snr', 'orientation'))
    lines = [f"== {result['preset'] or 'custom setup'} ==",
             f"speed of sound   {geometry['speed_of_sound_mps']:.2f} m/s",
             f"direct           {geometry['d_direct_m']:.3f} m, {geometry['direct_arrival_ms']:.2f} ms"]
    for name, item in geometry['reflections'].items():
        lines.append(f"{name:<16} {item['path_m']:.3f} m, {item['delay_after_direct_ms']:.2f} ms after the direct sound"
                     + (' (first)' if name == geometry['limiting_boundary'] else ''))
    subsonic = setup['subsonic_hpf_hz']
    lines += [f"gate window      {geometry['t_window_ms']:.2f} ms, valid from {geometry['f_min_window_hz']:.1f} Hz",
              f"nearfield        at most {1000 * geometry['d_nearfield_max_m']:.1f} mm from the woofer",
              f"level            {setup['sweep_level_dbfs']:g} dBFS, mode {setup['mode']}, "
              f"ceiling {snr['level_ceiling_dbfs']:g} dBFS",
              f"SNR              {snr['snr_db']:.1f} dB: {snr['snr_class']}",
              f"sweep plan       {snr['recommended_averages']} x {snr['recommended_sweep_length_samples']} samples: "
              f"{snr['effective_snr_db']:.1f} dB, {snr['effective_snr_class']}",
              f"microphone       {mic['mic_orientation']}, file {mic['cal_file_orientation'] or 'not given'}, "
              f"{mic['measurement_type']}: {mic['status']}",
              'subsonic         ' + (f'{subsonic:g} Hz, Butterworth, order 4' if subsonic else 'none'),
              f"limiter          {setup['limiter_dbfs']:g} dBFS, last in the pipeline",
              f"dsp_linter       {result['lint']['verdict']}, {result['lint']['violations']} violations, "
              f"{result['lint']['warnings']} warnings",
              f"flags            {', '.join(result['flags']) or 'none'}"]
    return '\n'.join(lines + [f'- {text}' for text in result['recommendations']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SweepWindowError(message)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.mic_sweep_window_engine', allow_abbrev=False,
        description='Gate window, sweep level and microphone orientation. Read-only. Without arguments: all presets.',
        epilog='Exit status: 0 evaluated, 2 refused as unsafe or invalid.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME')
    which.add_argument('--list-presets', action='store_true')
    which.add_argument('--all-presets', action='store_true', help='evaluate the safe presets, show the unsafe as refused')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    for name in DEFAULTS:
        kind = str if name in TEXT_FIELDS else int if name == 'output_channels' else float
        parser.add_argument('--' + name.replace('_', '-'), type=kind, metavar='TEXT' if kind is str else 'X')
    for name in OVERRIDES:
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', help='always refused')
    return parser


def _run(options):
    given = {name: getattr(options, name) for name in DEFAULTS if getattr(options, name) is not None}
    asked = {name: True for name in OVERRIDES if getattr(options, name)}
    if asked:
        _setup(None, asked)                 # raises
    if options.list_presets:
        rows = [{'name': name, 'safe': name in SAFE_PRESETS, 'summary': item['summary']}
                for name, item in PRESETS.items()]
        return (json.dumps({'presets': rows}, indent=2) if options.json
                else '\n'.join(f"{row['name']}\n    {row['summary']}" for row in rows))
    many = options.all_presets or not (options.preset is not None or given)
    if many and given:
        raise SweepWindowError('--all-presets: takes no values of its own; use --preset')
    results = [evaluate(name) for name in SAFE_PRESETS] if many else [evaluate(options.preset, **given)]
    refused = refused_presets() if many else []
    if options.json:
        return json.dumps({'results': results, 'refused': refused} if many else results[0], indent=2, allow_nan=False)
    if options.emit_yaml:
        return '\n'.join(f"# {result['preset'] or 'custom setup'}\n{result['yaml']}" for result in results).rstrip('\n')
    return '\n\n'.join([*map(report_text, results),
                        *(f"== {row['preset']} ==\nREFUSED: {row['reason']}" for row in refused)])


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        text = _run(_parser().parse_args(argv))
    except SweepWindowError as error:
        if '--json' in argv:
            print(json.dumps({'error': {'code': error.code, 'message': str(error)}}, indent=2))
        print(f'error: {error}', file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
