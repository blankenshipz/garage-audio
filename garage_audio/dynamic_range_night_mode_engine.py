"""Night mode: cut-only dynamic range compression, dialog window and peak control for a neighbor ceiling (stdlib only).

``analyze`` takes the fields in FIELDS as keyword arguments, and an optional ``preset``, and returns plain JSON types.

Levels:

* Usable window = max(0, neighbor_ceiling_dba - (ambient_floor_dba + 10)). Quiet passages should stay 10 dB above the
  ambient floor.
* nominal_listening_dba is the level at the seat of the uncompressed program at its integrated loudness, program_lufs. A
  level of x dBFS therefore gives nominal_listening_dba + (x - program_lufs) dBA. LUFS and dBFS are put on one scale.
* The loud end of the loudness range (LRA) is at program_lufs + LRA / 2, but never above the true peak. The quiet end is
  one LRA below it.

Compressor, with threshold T and ratio R, a hard knee and no makeup gain:

* gain(x) = -(1 - 1/R) * max(0, x - T), so it is never above 0 dB.
* T = program_lufs + the offset of the mode, held within -30 to -6 dBFS.
* B, the part of the LRA below T, is untouched and the part above it is divided by R: compressed LRA = B + (LRA - B) / R.
* R is the base ratio of the mode. If the compressed LRA is then wider than the usable window, R is raised to
  (LRA - B) / (window - B), rounded up to 0.01 and at most 6. If that is not enough, ``lra_fits_window`` is false. A
  stated ratio is used as it is, and bypass always has ratio 1.
* max_gr_db = gain(program_true_peak_dbfs), for a peak that lasts longer than the attack.

Trim: if the compressed peak is above neighbor_ceiling_dba, a cut after the compressor brings it down to the ceiling. It
is rounded away from 0 to 0.01 dB and never below -40 dB. If that is not enough, ``ceiling_met`` is false.

CamillaDSP: the DSP linter of this repository does not evaluate processors, and fails every configuration with an active
one. The emitted configuration therefore has the static worst case of the compressor, a Gain of 0 dB, then the trim and a
Limiter. IT DOES NOT COMPRESS. The settings of the compressor are in comments. ``static_peak_spl_dba`` is the peak of this
configuration alone, and also that of a transient which is over before the attack.

Read-only: nothing here opens a device or a network connection, plays a sound, writes a file or applies a setting. Exit
status of the command: 0 safe result, 2 refused or wrong arguments.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

from .dsp_linter import lint_dsp_config
from .dynamic_range_compressor_engine import parse_yaml

SCHEMA_VERSION = 1
KIND = 'dynamic_range_night_mode'

TOLERANCE = 1e-9                                    # so that float noise does not decide right on a limit
QUIET_MARGIN_DB = 10.0
NARROW_WINDOW_DB = 15.0
WIDE_LRA_LU = 12.0
MAX_AUTO_RATIO = 6.0
MIN_TRIM_DB = -40.0
MAKEUP_GAIN_DB = 0.0                                # not an option: any other value is refused

NIGHT_MODE_COMPRESSION_ACTIVE = 'NIGHT_MODE_COMPRESSION_ACTIVE'
COMPRESSION_BYPASSED = 'COMPRESSION_BYPASSED'
WIDE_CINEMA_LRA_TAMED = 'WIDE_CINEMA_LRA_TAMED'
NEIGHBOR_CEILING_TRIM_APPLIED = 'NEIGHBOR_CEILING_TRIM_APPLIED'
NARROW_DYNAMIC_WINDOW_WARN = 'NARROW_DYNAMIC_WINDOW_WARN'
ZERO_MAKEUP_CUT_ONLY_VERIFIED = 'ZERO_MAKEUP_CUT_ONLY_VERIFIED'

# The base ratio, the threshold in dB above program_lufs, and the times.
MODES = {
    'bypass': {'ratio': 1.0, 'offset_db': 0.0, 'attack_ms': 10.0, 'release_ms': 250.0},
    'gentle_workshop': {'ratio': 2.0, 'offset_db': 0.0, 'attack_ms': 20.0, 'release_ms': 250.0},
    'late_night_cinema': {'ratio': 4.5, 'offset_db': -4.0, 'attack_ms': 10.0, 'release_ms': 600.0},
    'dialog_focus': {'ratio': 3.5, 'offset_db': 2.0, 'attack_ms': 30.0, 'release_ms': 300.0}}

# The smallest and the largest value of each number, both allowed, and the unit. No option relaxes them.
LIMITS = {
    'program_lufs': (-60.0, 0.0, 'LUFS'), 'program_lra_lu': (0.0, 40.0, 'LU'),
    'program_true_peak_dbfs': (-60.0, 0.0, 'dBFS'), 'ambient_floor_dba': (10.0, 100.0, 'dBA'),
    'neighbor_ceiling_dba': (10.0, 115.0, 'dBA'), 'nominal_listening_dba': (30.0, 115.0, 'dBA'),
    'limiter_db': (-12.0, -0.1, 'dBFS'), 'threshold_dbfs': (-30.0, -6.0, 'dBFS'), 'ratio': (1.0, 20.0, ''),
    'attack_ms': (0.0, 1000.0, 'ms'), 'release_ms': (0.0, 5000.0, 'ms')}
ABOVE_ZERO = ('attack_ms', 'release_ms')            # their lower limit itself is not allowed
OVERRIDES = ('threshold_dbfs', 'ratio', 'attack_ms', 'release_ms')
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
DEFAULTS = {
    'program_lufs': -24.0, 'program_lra_lu': 18.0, 'program_true_peak_dbfs': -1.0, 'ambient_floor_dba': 42.0,
    'neighbor_ceiling_dba': 72.0, 'nominal_listening_dba': 62.0, 'compression_mode': 'late_night_cinema',
    'limiter_db': -1.0, 'makeup_gain_db': 0.0, 'allow_positive_makeup_gain': False, 'sample_rate': 48000}
FIELDS = (*DEFAULTS, *OVERRIDES)
SAFETY_NOTE = 'Read-only: nothing was changed and no sound was played.'

_CINEMA = {'program_lufs': -24.0, 'program_lra_lu': 20.0, 'program_true_peak_dbfs': -1.0, 'ambient_floor_dba': 42.0,
           'neighbor_ceiling_dba': 72.0, 'nominal_listening_dba': 62.0, 'compression_mode': 'late_night_cinema'}
PRESETS = {
    'late_night_cinema_20lu_tamed': ('Movie with a loudness range of 20 LU, after the neighbors went to bed.', _CINEMA),
    'gentle_workshop_live_rock_12lu': ('Live rock recording in the evening, gently leveled and trimmed.', {
        'program_lufs': -18.0, 'program_lra_lu': 12.0, 'program_true_peak_dbfs': -1.0, 'ambient_floor_dba': 48.0,
        'neighbor_ceiling_dba': 78.0, 'nominal_listening_dba': 72.0, 'compression_mode': 'gentle_workshop'}),
    'dialog_focus_sports_commentary': ('Sports commentary over a loud crowd, with a fan running.', {
        'program_lufs': -23.0, 'program_lra_lu': 10.0, 'program_true_peak_dbfs': -1.0, 'ambient_floor_dba': 50.0,
        'neighbor_ceiling_dba': 74.0, 'nominal_listening_dba': 66.0, 'compression_mode': 'dialog_focus'}),
    'daytime_streaming_pop_bypass': ('Streaming pop by day: nothing is compressed.', {
        'program_lufs': -14.0, 'program_lra_lu': 5.0, 'program_true_peak_dbfs': -1.0, 'ambient_floor_dba': 48.0,
        'neighbor_ceiling_dba': 85.0, 'nominal_listening_dba': 70.0, 'compression_mode': 'bypass'}),
    'unsafe_positive_makeup_gain': ('REFUSED: asks for +6 dB of makeup gain.', {
        **_CINEMA, 'makeup_gain_db': 6.0, 'allow_positive_makeup_gain': True}),
    'unsafe_ceiling_below_floor': ('REFUSED: the ceiling is below the noise of the garage.', {
        **_CINEMA, 'ambient_floor_dba': 58.0, 'neighbor_ceiling_dba': 50.0})}


class NightModeError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                           # an int that is too large for a float
        return False


def _finite(value, name):
    if not _is_finite(value):
        raise NightModeError(f'{name}: must be a finite number')
    return float(value) + 0.0                       # no -0.0


def _number(value, name):
    low, high, unit = LIMITS[name]
    number, above = _finite(value, name), name in ABOVE_ZERO
    if not low <= number <= high or (above and number == low):
        span = f'above {low:g} and at most {high:g}' if above else f'from {low:g} to {high:g}'
        raise NightModeError(f'{name}: must be {span} {unit}'.rstrip(), 'out_of_range')
    return number


def _makeup_gain(value, allow_positive):
    if type(allow_positive) is not bool:
        raise NightModeError('allow_positive_makeup_gain: must be false')
    if allow_positive:
        raise NightModeError('allow_positive_makeup_gain: positive makeup gain is never allowed', 'unsafe_makeup_gain')
    if _finite(value, 'makeup_gain_db') != MAKEUP_GAIN_DB:
        raise NightModeError('makeup_gain_db: must be 0. This engine only cuts, and finds the trim itself',
                             'unsafe_makeup_gain')
    return MAKEUP_GAIN_DB


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise NightModeError(f"{name}: must be one of {', '.join(allowed)}", f'unknown_{name}')
    return value


def _merge(preset, values):
    """The stated values on top of those of the preset and the defaults. None counts as not stated."""
    for name in values:
        if name not in FIELDS:
            raise NightModeError(f'{ascii(name)[:60]}: is not a known field', 'unknown_field')
    base = {} if preset is None else PRESETS[_choice(preset, 'preset', PRESETS)][1]
    return {**DEFAULTS, **base, **{name: value for name, value in values.items() if value is not None}}


def _setup(stated):
    """The checked fields. An override that is not stated is left out."""
    setup = {'compression_mode': _choice(stated['compression_mode'], 'compression_mode', MODES)}
    setup['makeup_gain_db'] = _makeup_gain(stated['makeup_gain_db'], stated['allow_positive_makeup_gain'])
    setup.update({name: _number(stated[name], name) for name in LIMITS if name in stated})
    rate = stated['sample_rate']
    if type(rate) is not int or rate not in SAMPLE_RATES:
        raise NightModeError(f"sample_rate: must be one of {', '.join(map(str, SAMPLE_RATES))}")
    setup['sample_rate'] = rate
    if setup['neighbor_ceiling_dba'] <= setup['ambient_floor_dba']:
        raise NightModeError('neighbor_ceiling_dba: must be above ambient_floor_dba', 'ceiling_below_floor')
    if setup['program_true_peak_dbfs'] < setup['program_lufs']:
        raise NightModeError('program_true_peak_dbfs: must not be below program_lufs')
    if setup['compression_mode'] == 'bypass' and setup.get('ratio', 1.0) != 1.0:
        raise NightModeError('ratio: must be 1 with compression_mode bypass')
    return setup


# ---- model ---------------------------------------------------------------------------------------
def usable_window_db(neighbor_ceiling_dba, ambient_floor_dba):
    """What is left for the program between the ceiling and 10 dB above the ambient floor."""
    return max(0.0, _finite(neighbor_ceiling_dba, 'neighbor_ceiling_dba')
               - (_finite(ambient_floor_dba, 'ambient_floor_dba') + QUIET_MARGIN_DB))


def gain_reduction_db(level_dbfs, threshold_dbfs, ratio):
    """What the compressor adds to a level in dB. Never above 0."""
    over = max(0.0, _finite(level_dbfs, 'level_dbfs') - _number(threshold_dbfs, 'threshold_dbfs'))
    return -(1 - 1 / _number(ratio, 'ratio')) * over + 0.0


def loudness_ends_dbfs(program_lufs, program_lra_lu, program_true_peak_dbfs):
    """(quiet end, loud end) of the loudness range."""
    loud = min(program_lufs + program_lra_lu / 2, program_true_peak_dbfs)
    return loud - program_lra_lu, loud


def _untouched_lu(quiet_end, lra, threshold):
    """The part of the loudness range that is below the threshold."""
    return min(max(threshold - quiet_end, 0.0), lra)


def compressed_lra_lu(quiet_end, lra, threshold, ratio):
    """The loudness range after the compressor. Never above ``lra``."""
    if ratio == 1:
        return lra                                  # exactly, without float noise
    below = _untouched_lu(quiet_end, lra, threshold)
    return min(lra, below + (lra - below) / ratio)


def fitted_ratio(base_ratio, quiet_end, lra, threshold, window):
    """The base ratio, raised to at most 6 if the compressed loudness range is wider than the window."""
    if compressed_lra_lu(quiet_end, lra, threshold, base_ratio) <= window + TOLERANCE:
        return base_ratio
    below = _untouched_lu(quiet_end, lra, threshold)
    if lra - below <= TOLERANCE:                    # nothing is above the threshold, so no ratio helps
        return base_ratio
    if window - below <= (lra - below) / MAX_AUTO_RATIO:
        return MAX_AUTO_RATIO
    needed = (lra - below) / (window - below)
    return min(MAX_AUTO_RATIO, max(base_ratio, math.ceil(needed * 100 - 1e-6) / 100))


def ceiling_trim_db(peak_spl_dba, neighbor_ceiling_dba):
    """The cut that brings this peak to the ceiling, from -40 to 0 dB."""
    excess = _finite(peak_spl_dba, 'peak_spl_dba') - _finite(neighbor_ceiling_dba, 'neighbor_ceiling_dba')
    if excess <= TOLERANCE:
        return 0.0
    return max(MIN_TRIM_DB, -math.ceil(excess * 100 - 1e-6) / 100)


def _compressor(setup, window):
    """(settings of the compressor, quiet end, loud end)."""
    mode = MODES[setup['compression_mode']]
    lufs, lra = setup['program_lufs'], setup['program_lra_lu']
    quiet, loud = loudness_ends_dbfs(lufs, lra, setup['program_true_peak_dbfs'])
    low, high, _ = LIMITS['threshold_dbfs']
    threshold = setup.get('threshold_dbfs', min(max(lufs + mode['offset_db'], low), high))
    ratio, source = setup.get('ratio'), 'stated'
    if ratio is None:
        ratio = mode['ratio'] if setup['compression_mode'] == 'bypass' else fitted_ratio(
            mode['ratio'], quiet, lra, threshold, window)
        source = 'mode' if ratio == mode['ratio'] else 'raised_to_fit_window'
    return {'base_ratio': mode['ratio'], 'ratio': ratio, 'ratio_source': source, 'threshold_dbfs': threshold,
            'attack_ms': setup.get('attack_ms', mode['attack_ms']),
            'release_ms': setup.get('release_ms', mode['release_ms']),
            'makeup_gain_db': setup['makeup_gain_db'], 'soft_clip': False}, quiet, loud


def _tidy(values):
    return {name: round(value, 6) + 0.0 if type(value) is float else value for name, value in values.items()}


def _measure(setup):
    """(settings of the compressor, results), which are not rounded."""
    window = usable_window_db(setup['neighbor_ceiling_dba'], setup['ambient_floor_dba'])
    compressor, quiet, loud = _compressor(setup, window)
    curve = compressor['threshold_dbfs'], compressor['ratio']
    lra, peak, ceiling = setup['program_lra_lu'], setup['program_true_peak_dbfs'], setup['neighbor_ceiling_dba']
    to_dba = setup['nominal_listening_dba'] - setup['program_lufs']
    narrowed = compressed_lra_lu(quiet, lra, *curve)
    reduction = gain_reduction_db(peak, *curve)
    before = to_dba + peak
    trim = ceiling_trim_db(before + reduction, ceiling)
    final = before + reduction + trim
    quiet_spl = to_dba + quiet + gain_reduction_db(quiet, *curve) + trim
    return compressor, {
        'usable_window_db': window, 'uncompressed_peak_spl_dba': before, 'neighbor_ceiling_excess_db': before - ceiling,
        'loud_end_dbfs': loud, 'quiet_end_dbfs': quiet, 'compressed_lra_lu': narrowed,
        'lra_reduction_lu': lra - narrowed, 'lra_fits_window': narrowed <= window + TOLERANCE, 'max_gr_db': reduction,
        'compressed_peak_spl_dba': before + reduction, 'recommended_trim_db': trim, 'final_peak_spl_dba': final,
        'ceiling_met': final <= ceiling + TOLERANCE,
        'static_peak_spl_dba': to_dba + min(peak + trim, setup['limiter_db']),
        'quiet_passage_spl_dba': quiet_spl, 'quiet_margin_db': quiet_spl - setup['ambient_floor_dba'],
        'peak_into_limiter_dbfs': peak + reduction + trim}


def _flags(setup, compressor, result):
    active = compressor['ratio'] > 1
    found = [NIGHT_MODE_COMPRESSION_ACTIVE if active else COMPRESSION_BYPASSED]
    if active and setup['program_lra_lu'] >= WIDE_LRA_LU:
        found.append(WIDE_CINEMA_LRA_TAMED)
    if result['recommended_trim_db'] < 0:
        found.append(NEIGHBOR_CEILING_TRIM_APPLIED)
    if result['usable_window_db'] < NARROW_WINDOW_DB - TOLERANCE:
        found.append(NARROW_DYNAMIC_WINDOW_WARN)
    return found


def _warnings(setup, compressor, result):
    ceiling = setup['neighbor_ceiling_dba']
    found = (
        (not result['ceiling_met'],
         f"The peak is {result['final_peak_spl_dba']:.1f} dBA even with the largest trim, above the ceiling of "
         f'{ceiling:g} dBA. Turn down the amplifier.'),
        (not result['lra_fits_window'],
         f"The compressed loudness range of {result['compressed_lra_lu']:.1f} LU is wider than the usable window of "
         f"{result['usable_window_db']:.1f} dB."),
        (result['quiet_margin_db'] < QUIET_MARGIN_DB - TOLERANCE,
         f"Quiet passages are {result['quiet_margin_db']:.1f} dB over the ambient floor, less than {QUIET_MARGIN_DB:g} dB. "
         'Lower the noise; do not add makeup gain.'),
        (compressor['ratio'] > 1 and result['max_gr_db'] == 0, 'The program never reaches the threshold.'),
        (result['peak_into_limiter_dbfs'] > setup['limiter_db'] + TOLERANCE, 'The limiter clips the peaks.'),
        (result['static_peak_spl_dba'] > ceiling + TOLERANCE,
         f"Without the compressor, as in the emitted YAML, and for transients shorter than the attack, peaks reach "
         f"{result['static_peak_spl_dba']:.1f} dBA, above the ceiling of {ceiling:g} dBA."))
    return [text for applies, text in found if applies]


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_config(sample_rate, trim_db, limiter_db):
    """The static worst case of the chain: the makeup gain of 0 dB, the trim if there is one, and the limiter."""
    filters = {'compressor_worst_case': {'type': 'Gain', 'parameters': {'gain': MAKEUP_GAIN_DB}}}
    if trim_db < 0:
        filters['neighbor_ceiling_trim'] = {'type': 'Gain', 'parameters': {'gain': trim_db}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': False}}
    device = {'type': 'Alsa', 'channels': 2, 'format': 'S32_LE'}
    return {
        'devices': {'samplerate': sample_rate, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                    'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [channel], 'names': list(filters)} for channel in range(2)]}


def _require(condition, message):
    if not condition:
        raise NightModeError(f'camilladsp: {message}', 'unsafe_config')


def assert_safe_config(config):
    """Check that a configuration only cuts, and return what the DSP linter says to it."""
    try:
        _require(not config.get('processors') and not config.get('mixers'), 'only filters are allowed')
        _require(config['devices']['volume_limit'] == 0, 'volume_limit must be 0 dB')
        filters = config['filters']
        for name, item in filters.items():
            kind, parameters = item['type'], item['parameters']
            _require(kind in ('Gain', 'Limiter'), f'{name}: {kind} is not allowed')
            if kind == 'Gain':
                gain = parameters['gain']
                _require(_is_finite(gain) and gain <= 0 and set(parameters) == {'gain'},
                         f'{name}: the gain must be 0 dB or below')
            else:
                low, high, _ = LIMITS['limiter_db']
                limit = parameters['clip_limit']
                _require(_is_finite(limit) and low <= limit <= high and parameters['soft_clip'] is False,
                         f'{name}: must be a hard limiter from {low:g} to {high:g} dBFS')
        steps = config['pipeline']
        _require([step['channels'] for step in steps] == [[0], [1]]
                 and all(filters[step['names'][-1]]['type'] == 'Limiter' for step in steps),
                 'a Limiter must be the last step of both outputs')
    except (AttributeError, IndexError, KeyError, TypeError):       # a part is missing or of another type
        _require(False, 'the configuration is not complete')
    report = lint_dsp_config(config, max_gain_db=0.0)
    _require(report['verdict'] == 'pass' and not report['violations'] and not report['warnings'],
             'the configuration does not pass the DSP linter')
    return {'verdict': report['verdict'], 'violations': report['violations'], 'warnings': report['warnings']}


def _yaml_scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, float):                    # never with an exponent
        text = f'{value:.9f}'.rstrip('0')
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


def _yaml_comments(compressor, result):
    lines = ['Night mode, static worst case. Set the device names before use.',
             'THIS CONFIGURATION DOES NOT COMPRESS: the compressor is represented by its highest possible gain, 0 dB.',
             f"Peaks reach {result['static_peak_spl_dba']:.1f} dBA with it, and "
             f"{result['final_peak_spl_dba']:.1f} dBA with the compressor."]
    if compressor['ratio'] > 1:
        settings = {'channels': 2, 'attack': compressor['attack_ms'] / 1000, 'release': compressor['release_ms'] / 1000,
                    'threshold': compressor['threshold_dbfs'], 'factor': compressor['ratio'],
                    'makeup_gain': compressor['makeup_gain_db']}
        lines += ['The compressor, for the place of compressor_worst_case (times in seconds). dsp_linter fails a',
                  'configuration with an active processor, because it cannot verify the level:',
                  *_yaml_lines({'processors': {'night_compressor': {'type': 'Compressor', 'parameters': settings}}})]
    else:
        lines.append('Compression is bypassed.')
    return [f'# {line}' for line in lines]


def _render(setup, compressor, result):
    """(YAML, linter report). The text is read back, so that the text itself is what was verified."""
    config = build_config(setup['sample_rate'], result['recommended_trim_db'], round(setup['limiter_db'], 6))
    text = '\n'.join([*_yaml_comments(compressor, result), *_yaml_lines(config)]) + '\n'
    again = parse_yaml(text)
    _require(again == config, 'the YAML does not say the same as the configuration')
    return text, assert_safe_config(again)


# ---- report --------------------------------------------------------------------------------------
def analyze(preset=None, **values):
    """The report of night mode for one program and room. Raises NightModeError for an unsafe request."""
    setup = _setup(_merge(preset, values))
    compressor, result = _measure(setup)
    text, lint = _render(setup, compressor, result)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'ok': True, 'refused': False, 'inputs': setup,
        'compressor': _tidy(compressor), 'results': _tidy(result),
        # The last flag is earned: _render has raised by now if anything in the text could boost.
        'flags': [*_flags(setup, compressor, result), ZERO_MAKEUP_CUT_ONLY_VERIFIED],
        'warnings': _warnings(setup, compressor, result), 'lint': lint, 'camilladsp_yaml': text,
        'safety_note': SAFETY_NOTE}


def refusal(error, preset=None):
    """The report of a refused request. A preset that is not valid itself is left out."""
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND,
            'preset': preset if type(preset) is str and preset in PRESETS else None, 'ok': False, 'refused': True,
            'error': {'code': error.code, 'message': error.message}, 'safety_note': SAFETY_NOTE}


def list_presets():
    """Every preset with its description, values and whether it is refused."""
    found = []
    for name, (description, values) in PRESETS.items():
        try:
            _setup(_merge(name, {}))
            refused = False
        except NightModeError:
            refused = True
        found.append({'name': name, 'description': description, 'refused': refused, 'values': dict(values)})
    return found


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    setup, compressor, result = report['inputs'], report['compressor'], report['results']
    met = 'met' if result['ceiling_met'] else 'NOT MET'
    fits = 'fits' if result['lra_fits_window'] else 'DOES NOT FIT'
    lines = [
        f"Night mode: {setup['compression_mode']}" + (f" ({report['preset']})" if report['preset'] else ''),
        f"  Usable window   {result['usable_window_db']:.1f} dB, from {QUIET_MARGIN_DB:g} dB over the floor of "
        f"{setup['ambient_floor_dba']:g} dBA to the ceiling of {setup['neighbor_ceiling_dba']:g} dBA",
        f"  Compressor      threshold {compressor['threshold_dbfs']:g} dBFS, ratio {compressor['ratio']:g}, attack "
        f"{compressor['attack_ms']:g} ms, release {compressor['release_ms']:g} ms, makeup 0 dB",
        f"  Loudness range  {setup['program_lra_lu']:.1f} -> {result['compressed_lra_lu']:.1f} LU, {fits} the window",
        f"  Peak            {result['uncompressed_peak_spl_dba']:.1f} -> {result['compressed_peak_spl_dba']:.1f} dBA, "
        f"gain reduction {result['max_gr_db']:.1f} dB",
        f"  Ceiling trim    {result['recommended_trim_db']:.2f} dB, final peak {result['final_peak_spl_dba']:.1f} dBA, "
        f'ceiling {met}',
        f"  Quiet passages  {result['quiet_passage_spl_dba']:.1f} dBA, {result['quiet_margin_db']:.1f} dB over the floor",
        f"  Flags           {', '.join(report['flags'])}",
        *(f'  WARN: {text}' for text in report['warnings']),
        f"  dsp_linter      {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
        f"{len(report['lint']['warnings'])} warnings",
        report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.dynamic_range_night_mode_engine', allow_abbrev=False,
        description='Late-night dynamic range control that only turns down. Without a preset, the options replace the '
                    'defaults, a movie at night. Read-only.',
        epilog='Exit status: 0 safe result, 2 refused or wrong arguments.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    for name, (low, high, unit) in LIMITS.items():
        default = f'default {DEFAULTS[name]:g}' if name in DEFAULTS else 'default: from the mode'
        first = f'above {low:g}' if name in ABOVE_ZERO else f'{low:g}'
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='N',
                            help=f'{first} to {high:g} {unit}'.rstrip() + f' ({default})')
    parser.add_argument('--compression-mode', metavar='MODE', help=f"{', '.join(MODES)} (default late_night_cinema)")
    parser.add_argument('--sample-rate', type=int, metavar='N', help=f"{', '.join(map(str, SAMPLE_RATES))}")
    parser.add_argument('--makeup-gain-db', type=float, metavar='N', help='only 0 is accepted')
    parser.add_argument('--allow-positive-makeup-gain', action='store_true', default=None, help='always refused')
    return parser


def _run(argv):
    options = vars(_parser().parse_args(argv))
    preset, listing, as_json, as_yaml = (options.pop(name) for name in ('preset', 'list_presets', 'json', 'emit_yaml'))
    if listing:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if as_json else
              '\n'.join(f"{item['name']:<31} {item['description']}" for item in found))
        return 0
    try:
        report = analyze(preset, **options)
    except NightModeError as error:
        if as_json:
            print(json.dumps(refusal(error, preset), indent=2))
        else:
            print(f'REFUSED: {error.message}', file=sys.stderr)
        return 2
    if as_yaml:
        print(report['camilladsp_yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if as_json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a safe result, 2 a refusal or wrong arguments."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                         # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
