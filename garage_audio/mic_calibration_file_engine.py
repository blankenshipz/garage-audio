"""Measurement microphone calibration files: parse, audit and apply them. Read-only, standard library only.

    python3 -m garage_audio.mic_calibration_file_engine --list-presets
    python3 -m garage_audio.mic_calibration_file_engine --preset umik1_0deg_on_axis_clean
    python3 -m garage_audio.mic_calibration_file_engine --input my-mic-90deg.txt --orientation-mode 90deg_ceiling_diffuse
    python3 -m garage_audio.mic_calibration_file_engine --input my-mic.txt --sweep raw-sweep.txt --json
    python3 -m garage_audio.mic_calibration_file_engine --emit-yaml

From Python: ``parse_calibration_text``, ``parse_calibration_file``, ``audit_calibration``, ``interpolate_correction``,
``compensate_sweep``, ``build_measurement_session``, ``analyze`` and ``analyze_preset``. Nothing plays sound, opens an
audio device, writes a file or applies a setting. The presets are made-up examples, not measurements.

Conventions and formulas
  File        UMIK-1, UMIK-2, Dayton EMM-6 and generic text: freq_hz  corr_db  [phase_deg], separated by spaces, tabs or
              commas. Lines that start with # * " or ; are comments. One heading may come before the first row.
  corr_db     The RESPONSE OF THE MICROPHONE, as in garage_audio.mic_calibration_engine: +2 dB means that it reads 2 dB
              too high there. It is therefore SUBTRACTED.
  Sens Factor "Sens Factor = <value> dB" in any line, commented or not. If it is missing, 0.0 dB is used, with a warning.
  Compensation
              compensated_db = raw_db - corr_db(freq_hz) + sens_factor_db
              The Sens Factor is ADDED here. It is one constant, so it moves the whole curve and never changes its shape.
              garage_audio.mic_calibration_engine takes the Sens Factor as extra sensitivity of the microphone and
              SUBTRACTS it for absolute SPL: SPL = rms_dbfs - (dbfs_at_94db_spl + sens_factor_db) + 94. The two levels
              differ by 2 * sens_factor_db. compensated_db is no absolute SPL: use that engine or, better, an acoustic
              calibrator for one, and never apply the Sens Factor twice.
  Interpolation
              Linear in log10(freq_hz): t = log10(f / f0) / log10(f1 / f0), corr = c0 + t * (c1 - c0). Outside the file
              the value of its first or last row is held. Nothing is extrapolated.
  Orientation hf_offset_db = mean(corr_db at 13 log-spaced points, 8 to 16 kHz) - corr_db(1 kHz). Below -2.0 dB the file
              looks like 90deg_ceiling_diffuse, at -2.0 dB or above like 0deg_on_axis: a capsule hears less treble from
              the side. This is a heuristic. A file that does not reach from 1 to 16 kHz is not judged.
  Session     A full-scale signal leaves the emitted pipeline, a gain and then a limiter, at
              effective_ceiling_dbfs = min(gain_db, limiter_dbfs), which must not be above measurement_ceiling_dbfs.
              The gain is measurement_ceiling_dbfs if it is not given.

Warnings, which keep exit status 0. A value exactly on a limit is accepted.
  NARROW_BAND_COVERAGE_WARN           the file starts above 25 Hz or ends below 18000 Hz
  CALIBRATION_FILE_SPIKE_WARNING      more than 3 dB between neighbouring rows
  EXTREME_MIC_CORRECTION_WARN         a correction beyond +-12 dB
  SENS_FACTOR_MISSING_WARN            no Sens Factor
  ORIENTATION_FILE_MISMATCH_SUSPECTED the treble does not fit the declared orientation
  SWEEP_OUTSIDE_COVERAGE_WARN         sweep points for which the first or last row of the file was held

Refused, with MicCalibrationFileError or exit status 2 and one line "error: ..." on stderr: fewer than 3 rows, malformed
rows, NaN or infinity, frequencies that are not positive and strictly increasing, a correction or Sens Factor beyond
+-30 dB, an unknown orientation or preset, a measurement ceiling above -12.0 dBFS, a gain above 0 dB, and a limiter
outside -12.0 to -0.1 dBFS.
"""
import argparse
import bisect
from dataclasses import dataclass
import json
import math
import os
import re
import stat
import sys

from .crossover_designer_engine import dump_yaml
from .dsp_linter import lint_dsp_config
from .dynamic_range_compressor_engine import parse_yaml

SCHEMA_VERSION = 1
KIND = 'mic_calibration_file_engine'

# Hard safety limits, which no option and no preset can raise.
MEASUREMENT_CEILING_DBFS = -12.0
LIMITER_RANGE_DBFS = (-12.0, -0.1)
MAX_GAIN_DB = 0.0
LOWEST_LEVEL_DB = -60.0                     # for the ceiling and the gain
MIN_ROWS = 3
MAX_CORRECTION_DB = 30.0
MAX_SENS_FACTOR_DB = 30.0

# Limits of the warnings.
COVERAGE_LOW_HZ, COVERAGE_HIGH_HZ = 25.0, 18000.0
SPIKE_DB, EXTREME_DB = 3.0, 12.0
TOLERANCE_DB = 1e-9                         # 0.1 + 0.2 is not a spike

ORIENTATION_MODES = ('0deg_on_axis', '90deg_ceiling_diffuse')
DEFAULT_ORIENTATION = '90deg_ceiling_diffuse'
REFERENCE_HZ, HF_RANGE_HZ, HF_POINTS = 1000.0, (8000.0, 16000.0), 13
ORIENTATION_THRESHOLD_DB = -2.0

MAX_BYTES, MAX_ROWS, MAX_LEVEL_DB = 1024 * 1024, 20000, 1000.0
FREQ_RANGE_HZ = (1e-3, 1e6)                 # a positive frequency outside this is damage
SAMPLE_RATE_HZ = 48000
SAFETY_NOTE = ('Read-only: nothing was played, recorded or applied. Keep every measurement signal at or below '
               '-12 dBFS, and start with the amplifiers turned down.')
FORMULA = 'compensated_db = raw_db - corr_db + sens_factor_db'

_NUMBER = re.compile(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?', re.ASCII)
_NON_FINITE = re.compile(r'[+-]?(?:nan|inf|infinity)', re.IGNORECASE)
_SENS = re.compile(r'sens(?:itivity)?\s*factor\s*[=:]\s*([^\s,;"\']*)', re.IGNORECASE)
_SENS_VALUE = re.compile(rf'({_NUMBER.pattern})(?:dB)?', re.IGNORECASE | re.ASCII)
_COMMENTS = ('#', '*', '"', ';')


class MicCalibrationFileError(ValueError):
    """Unsafe or invalid input: exit status 2."""


# ---- values --------------------------------------------------------------------------------------
def _number(value, field, low=-MAX_LEVEL_DB, high=MAX_LEVEL_DB, unit='dB'):
    """A finite number from ``low`` to ``high`` as a float. No bool and no text."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MicCalibrationFileError(f'{field} must be a number')
    if isinstance(value, float) and not math.isfinite(value):
        raise MicCalibrationFileError(f'{field} must be finite, not NaN or infinity')
    if not low <= value <= high:
        shown = repr(value) if abs(value) < 1e15 else 'a huge number'
        raise MicCalibrationFileError(f'{field} must be from {low:g} to {high:g} {unit}, not {shown}')
    return float(value) + 0.0               # no -0.0


def _frequency(value, field):
    if isinstance(value, (int, float)) and value <= 0:
        raise MicCalibrationFileError(f'{field} must be above 0 Hz')
    return _number(value, field, *FREQ_RANGE_HZ, 'Hz')


def _orientation_mode(value):
    if not isinstance(value, str) or value not in ORIENTATION_MODES:
        raise MicCalibrationFileError(f"orientation_mode must be one of: {', '.join(ORIENTATION_MODES)}")
    return value


def _tidy(value, digits=4):
    return round(value, digits) + 0.0


def _floor(value):
    """Down to 0.01 dB, so that rounding never raises a level."""
    return math.floor(round(value * 100, 6)) / 100


def _check_increasing(freqs, label):
    for before, after in zip(freqs, freqs[1:]):
        if after <= before:
            raise MicCalibrationFileError(f'{label}: the frequencies must be strictly increasing, but {after:g} Hz '
                                          f'follows {before:g} Hz')


# ---- parser --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Calibration:
    """A checked calibration: ``rows`` of (freq_hz, corr_db, phase_deg or None), and the Sens Factor or None."""
    rows: tuple
    sens_factor_db: float = None

    def __post_init__(self):
        if not isinstance(self.rows, (list, tuple)):
            raise MicCalibrationFileError('calibration rows must be a list')
        rows = []
        for number, row in enumerate(self.rows, 1):
            if not isinstance(row, (list, tuple)) or len(row) not in (2, 3):
                raise MicCalibrationFileError(f'calibration row {number} must be freq_hz, corr_db and an optional '
                                              'phase_deg')
            phase = row[2] if len(row) == 3 else None
            rows.append((
                _frequency(row[0], f'calibration row {number}: freq_hz'),
                _number(row[1], f'calibration row {number}: corr_db', -MAX_CORRECTION_DB, MAX_CORRECTION_DB),
                None if phase is None else _number(phase, f'calibration row {number}: phase_deg', -1e6, 1e6, 'deg')))
        if not MIN_ROWS <= len(rows) <= MAX_ROWS:
            raise MicCalibrationFileError(f'calibration: {len(rows)} valid data rows, but {MIN_ROWS} to {MAX_ROWS} '
                                          'are needed')
        _check_increasing([row[0] for row in rows], 'calibration')
        object.__setattr__(self, 'rows', tuple(rows))
        if self.sens_factor_db is not None:
            object.__setattr__(self, 'sens_factor_db', _number(self.sens_factor_db, 'sens_factor_db',
                                                               -MAX_SENS_FACTOR_DB, MAX_SENS_FACTOR_DB))

    @property
    def freqs(self):
        return [row[0] for row in self.rows]

    @property
    def corrections(self):
        return [row[1] for row in self.rows]


def _tokens(line):
    """The columns of a row; None if comma and blank are both separators, as in 20,0 1,5 with decimal commas."""
    if ',' not in line:
        return line.split()
    tokens = [token.strip() for token in line.split(',')]
    return None if any(re.search(r'\s', token) for token in tokens) else tokens


def _parse_rows(text, label):
    """(rows, comment and heading lines) of a text with 2 or 3 columns."""
    if not isinstance(text, str):
        raise MicCalibrationFileError(f'{label} must be text')
    if len(text) > MAX_BYTES:
        raise MicCalibrationFileError(f'{label} is larger than {MAX_BYTES} bytes')
    if '\0' in text:
        raise MicCalibrationFileError(f'{label} is not plain text')
    rows, headers, unclear, has_point, heading = [], [], None, False, False
    for number, raw in enumerate(text.lstrip('\ufeff').splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith(_COMMENTS) or _SENS.search(line):
            headers.append(line)
            continue
        tokens = _tokens(line)
        if any(_NON_FINITE.fullmatch(token) for token in tokens or ()):
            raise MicCalibrationFileError(f'{label} line {number}: NaN and infinity are not allowed')
        if tokens and len(tokens) in (2, 3) and all(map(_NUMBER.fullmatch, tokens)):
            row = tuple(float(token) for token in tokens)
            if not all(map(math.isfinite, row)):
                raise MicCalibrationFileError(f'{label} line {number}: a number is too large')
            rows.append(row)
            has_point = has_point or '.' in line
            if unclear is None and len(row) == 3 and ',' in line and not re.search(r'\s', line):
                unclear = number
            if len(rows) > MAX_ROWS:
                raise MicCalibrationFileError(f'{label} has more than {MAX_ROWS} rows')
        elif not rows and not heading and re.match(r'[^\W\d_]', line) \
                and not any(map(_NUMBER.fullmatch, re.split(r'[\s,]+', line))):
            heading = True                  # such as Freq(Hz) SPL(dB)
        else:
            raise MicCalibrationFileError(f'{label} line {number}: malformed row; expected 2 or 3 numbers')
    if unclear is not None and not has_point:
        raise MicCalibrationFileError(f'{label} line {unclear}: malformed row; it is not clear whether a comma is a '
                                      'separator or a decimal sign, so write decimal points')
    return rows, headers


def _sens_factor(headers):
    """The Sens Factor or None. One that is there but cannot be read is refused, not taken as missing."""
    found = []
    for line in headers:
        header = _SENS.search(line)
        if not header:
            continue
        value = _SENS_VALUE.fullmatch(header[1])
        decimal_comma = header[1][-1:].isdigit() and re.match(r',\d', line[header.end():])
        if not value or decimal_comma:
            raise MicCalibrationFileError('Sens Factor must be a finite number in dB with a decimal point')
        found.append(_number(float(value[1]), 'sens_factor_db', -MAX_SENS_FACTOR_DB, MAX_SENS_FACTOR_DB))
    if len(set(found)) > 1:
        raise MicCalibrationFileError('the calibration states more than one Sens Factor')
    return found[0] if found else None


def parse_calibration_text(text):
    """The Calibration in the text of a calibration file."""
    rows, headers = _parse_rows(text, 'calibration')
    return Calibration(tuple(rows), _sens_factor(headers))


def _read(path, label):
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):     # opening a pipe could wait forever
            raise MicCalibrationFileError(f'{label} is not a regular file')
        with open(path, 'rb') as file:
            data = file.read(MAX_BYTES + 1)
    except (OSError, ValueError, TypeError) as error:
        if isinstance(error, MicCalibrationFileError):
            raise
        raise MicCalibrationFileError(
            f"{label} cannot be read: {getattr(error, 'strerror', None) or 'invalid path'}") from None
    if len(data) > MAX_BYTES:
        raise MicCalibrationFileError(f'{label} is larger than {MAX_BYTES} bytes')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode('latin-1')       # a degree sign in a comment of an old file


def parse_calibration_file(path):
    """The Calibration in a file."""
    return parse_calibration_text(_read(path, 'calibration file'))


def _sweep_rows(rows):
    if not isinstance(rows, (list, tuple)) or not 1 <= len(rows) <= MAX_ROWS:
        raise MicCalibrationFileError(f'sweep must be a list of 1 to {MAX_ROWS} rows')
    checked = []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, (list, tuple)) or len(row) not in (2, 3):
            raise MicCalibrationFileError(f'sweep row {number} must be freq_hz and raw_db')
        checked.append((_frequency(row[0], f'sweep row {number}: freq_hz'),
                        _number(row[1], f'sweep row {number}: raw_db')))
    _check_increasing([row[0] for row in checked], 'sweep')
    return checked


def parse_sweep_text(text):
    """[(freq_hz, raw_db)] of a sweep export; a third column, the phase, is ignored."""
    return _sweep_rows(_parse_rows(text, 'sweep')[0])


def parse_sweep_file(path):
    """[(freq_hz, raw_db)] of a sweep file."""
    return parse_sweep_text(_read(path, 'sweep file'))


# ---- calibration ---------------------------------------------------------------------------------
def _calibration(value):
    if not isinstance(value, Calibration):
        raise MicCalibrationFileError('calibration must be a Calibration, as parse_calibration_text returns it')
    return value


def interpolate_correction(calibration, freqs_hz):
    """corr_db at every frequency: linear in log10(freq_hz), and held at both ends."""
    known, values = _calibration(calibration).freqs, calibration.corrections
    if not isinstance(freqs_hz, (list, tuple)):
        raise MicCalibrationFileError('freqs_hz must be a list')
    result = []
    for freq in (_frequency(freq, 'freqs_hz') for freq in freqs_hz):
        at = bisect.bisect_left(known, freq)
        if at == 0 or at == len(known):
            result.append(values[0 if at == 0 else -1])
        elif known[at] == freq:
            result.append(values[at])
        else:
            share = math.log10(freq / known[at - 1]) / math.log10(known[at] / known[at - 1])
            result.append(values[at - 1] + share * (values[at] - values[at - 1]))
    return result


def compensate_sweep(calibration, sweep_rows):
    """One dict per sweep row, with compensated_db = raw_db - corr_db + sens_factor_db."""
    rows = _sweep_rows(sweep_rows)
    corrections = interpolate_correction(calibration, [freq for freq, _ in rows])
    sens = calibration.sens_factor_db or 0.0
    low, high = calibration.rows[0][0], calibration.rows[-1][0]
    return [{'freq_hz': freq, 'raw_db': raw, 'corr_db': _tidy(corr), 'compensated_db': _tidy(raw - corr + sens),
             'clamped': not low <= freq <= high} for (freq, raw), corr in zip(rows, corrections)]


def orientation_signature(calibration):
    """(hf_offset_db, the orientation it looks like), or (None, None) if the file does not reach from 1 to 16 kHz."""
    freqs, (low, high) = _calibration(calibration).freqs, HF_RANGE_HZ
    if freqs[0] > REFERENCE_HZ or freqs[-1] < high:
        return None, None
    grid = [low * (high / low) ** (index / (HF_POINTS - 1)) for index in range(HF_POINTS)]
    reference, *treble = interpolate_correction(calibration, [REFERENCE_HZ, *grid])
    offset = math.fsum(treble) / HF_POINTS - reference
    return offset, ORIENTATION_MODES[offset < ORIENTATION_THRESHOLD_DB - TOLERANCE_DB]


def audit_calibration(calibration, orientation_mode=DEFAULT_ORIENTATION):
    """Coverage, spikes, extreme values, Sens Factor and orientation. ``findings`` has a code for every warning."""
    mode, freqs = _orientation_mode(orientation_mode), _calibration(calibration).freqs
    values, findings = calibration.corrections, []

    def warn(code, message, advice):
        findings.append({'code': code, 'severity': 'WARN', 'message': message, 'recommendation': advice})

    if freqs[0] > COVERAGE_LOW_HZ or freqs[-1] < COVERAGE_HIGH_HZ:
        warn('NARROW_BAND_COVERAGE_WARN',
             f'The file covers {freqs[0]:g} to {freqs[-1]:g} Hz, not {COVERAGE_LOW_HZ:g} to {COVERAGE_HIGH_HZ:g} Hz.',
             'Do not equalize outside the coverage: the last known correction is only held there.')
    spikes = [{'from_hz': freqs[index], 'to_hz': freqs[index + 1], 'delta_db': _tidy(after - before)}
              for index, (before, after) in enumerate(zip(values, values[1:]))
              if abs(after - before) > SPIKE_DB + TOLERANCE_DB]
    if spikes:
        worst = max(spikes, key=lambda spike: abs(spike['delta_db']))
        warn('CALIBRATION_FILE_SPIKE_WARNING',
             f"{len(spikes)} step(s) above {SPIKE_DB:g} dB between neighbouring rows; the largest is "
             f"{worst['delta_db']:+.2f} dB from {worst['from_hz']:g} to {worst['to_hz']:g} Hz.",
             'Download the file for your serial number again; do not repair it by hand.')
    extreme = [freq for freq, value in zip(freqs, values) if abs(value) > EXTREME_DB]
    if extreme:
        warn('EXTREME_MIC_CORRECTION_WARN',
             f'{len(extreme)} correction(s) beyond +-{EXTREME_DB:g} dB, the first at {extreme[0]:g} Hz.',
             'A measurement microphone hardly needs that much: check that this is a calibration file.')
    if calibration.sens_factor_db is None:
        warn('SENS_FACTOR_MISSING_WARN', 'The file has no Sens Factor; 0.0 dB is used.',
             'The shape of the curve is still valid. Take levels as relative, or use an acoustic calibrator.')
    offset, seen = orientation_signature(calibration)
    if seen and seen != mode:
        warn('ORIENTATION_FILE_MISMATCH_SUSPECTED',
             f'From 8 to 16 kHz the file lies {offset:+.2f} dB from 1 kHz, which looks like {seen} and not like the '
             f'declared {mode}.',
             'Use the 0deg file with the microphone pointing at the speaker, and the 90deg file with it pointing at '
             'the ceiling.')
    return {
        'coverage': {'min_hz': freqs[0], 'max_hz': freqs[-1], 'row_count': len(freqs),
                     'phase_row_count': sum(row[2] is not None for row in calibration.rows)},
        'corrections': {'min_db': min(values), 'max_db': max(values),
                        'max_step_db': _tidy(max(abs(after - before) for before, after in zip(values, values[1:])))},
        'sens_factor': {'present': calibration.sens_factor_db is not None, 'value_db': calibration.sens_factor_db,
                        'used_db': calibration.sens_factor_db or 0.0},
        'orientation': {'declared_mode': mode, 'hf_offset_db': None if offset is None else _tidy(offset),
                        'threshold_db': ORIENTATION_THRESHOLD_DB, 'file_looks_like': seen,
                        'matches': None if seen is None else seen == mode},
        'spikes': spikes, 'findings': findings}


# ---- measurement session -------------------------------------------------------------------------
def build_measurement_session(measurement_ceiling_dbfs=MEASUREMENT_CEILING_DBFS, gain_db=None,
                              limiter_dbfs=LIMITER_RANGE_DBFS[0]):
    """The levels, the CamillaDSP configuration and YAML of a measurement pass, and what the DSP linter says to it."""
    ceiling = _number(measurement_ceiling_dbfs, 'measurement_ceiling_dbfs', LOWEST_LEVEL_DB, MEASUREMENT_CEILING_DBFS,
                      'dBFS')
    gain = _floor(_number(ceiling if gain_db is None else gain_db, 'gain_db', LOWEST_LEVEL_DB, MAX_GAIN_DB))
    limiter = _floor(_number(limiter_dbfs, 'limiter_dbfs', *LIMITER_RANGE_DBFS, 'dBFS'))
    effective = min(gain, limiter)
    if effective > ceiling:
        raise MicCalibrationFileError(f'a gain of {gain:g} dB and a limiter at {limiter:g} dBFS let a full-scale signal '
                                      f'reach {effective:g} dBFS, above the measurement ceiling of {ceiling:g} dBFS')
    config = {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': {
            'measurement_trim': {'type': 'Gain', 'parameters': {'gain': gain, 'scale': 'dB', 'inverted': False,
                                                                'mute': False}},
            'measurement_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}},
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['measurement_trim', 'measurement_limiter']}]}
    text = ('# Measurement pass, not applied. Replace both device placeholders and run camilladsp --check first.\n'
            f'# A full-scale signal leaves at {effective:g} dBFS or below. The microphone calibration is not in here.\n'
            + dump_yaml(config))
    if parse_yaml(text) != config:          # so that the text itself is what the linter judged
        raise MicCalibrationFileError('the YAML does not say the same as the configuration')
    lint = lint_dsp_config(config, speaker_mode='stereo')
    if lint['violations'] or lint['warnings']:
        raise MicCalibrationFileError('the DSP linter does not pass the measurement configuration')
    return {'measurement_ceiling_dbfs': ceiling, 'gain_db': gain, 'limiter_dbfs': limiter,
            'effective_ceiling_dbfs': effective, 'camilladsp_config': config, 'camilladsp_yaml': text,
            'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')}}


def analyze(calibration, orientation_mode=DEFAULT_ORIENTATION, sweep_rows=None,
            measurement_ceiling_dbfs=MEASUREMENT_CEILING_DBFS, gain_db=None, limiter_dbfs=LIMITER_RANGE_DBFS[0]):
    """The whole report, ready for JSON. MicCalibrationFileError if anything is unsafe or invalid."""
    session = build_measurement_session(measurement_ceiling_dbfs, gain_db, limiter_dbfs)
    audit = audit_calibration(calibration, orientation_mode)
    sweep = None if sweep_rows is None else compensate_sweep(calibration, sweep_rows)
    findings = audit.pop('findings')
    held = sum(row['clamped'] for row in sweep or ())
    if held:
        findings.append({
            'code': 'SWEEP_OUTSIDE_COVERAGE_WARN', 'severity': 'WARN',
            'message': f'{held} sweep point(s) lie outside the file; its first or last correction was held there.',
            'recommendation': 'Do not draw conclusions from the sweep at those points.'})
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False, 'ok': True,
            'verdict': 'WARN' if findings else 'PASS', 'flags': [item['code'] for item in findings], **audit,
            'findings': findings, 'compensation': {'formula': FORMULA, 'rows': sweep}, 'measurement_session': session,
            'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
_FREQS = (20, 25, 31.5, 40, 63, 100, 200, 500, 1000, 2000, 4000, 6300, 8000, 10000, 12500, 16000, 20000)
_BASS = (-1.2, -0.8, -0.5, -0.3, -0.1, 0.0, 0.0, 0.0, 0.0, 0.1)
_ON_AXIS = tuple(zip(_FREQS, (*_BASS, 0.2, 0.3, 0.5, 0.8, 1.1, 1.4, 0.9)))
_CEILING = tuple(zip(_FREQS, (*_BASS, -0.3, -1.0, -1.7, -2.6, -3.7, -5.2, -7.1)))
_SPIKY = ((40, -0.4), (63, -0.1), (100, 0.0), (200, 0.1), (500, 5.6), (1000, 0.0), (2000, 0.1), (4000, -0.3),
          (8000, -1.8), (10000, -2.7), (12500, -3.9), (16000, -5.3))
_EXTREME = tuple((freq, 45.0 if freq == 1000 else value) for freq, value in _CEILING)
_SWEEP = ((20, 68.0), (50, 78.5), (100, 81.0), (1000, 75.0), (3000, 74.2), (10000, 70.4), (16000, 66.1), (20000, 61.3))


def _file_text(rows, sens=-0.985):
    header = f'"Sens Factor ={sens}dB, SERNO: 700-0000"\n'
    return header + ''.join(f'{freq}\t{value}\n' for freq, value in rows)


PRESETS = {
    'umik1_90deg_ceiling_clean': {
        'description': 'UMIK-1 style 90deg file, microphone pointing at the ceiling', 'unsafe': False,
        'calibration_text': _file_text(_CEILING), 'orientation_mode': '90deg_ceiling_diffuse'},
    'umik1_0deg_on_axis_clean': {
        'description': 'UMIK-1 style 0deg file, microphone pointing at the speaker', 'unsafe': False,
        'calibration_text': _file_text(_ON_AXIS), 'orientation_mode': '0deg_on_axis'},
    'orientation_mismatch_0deg_file_at_90deg': {
        'description': '0deg file, but the microphone points at the ceiling', 'unsafe': False,
        'calibration_text': _file_text(_ON_AXIS), 'orientation_mode': '90deg_ceiling_diffuse'},
    'corrupted_spike_and_narrow_band': {
        'description': 'Damaged file: a spike at 500 Hz, and only 40 Hz to 16 kHz', 'unsafe': False,
        'calibration_text': _file_text(_SPIKY), 'orientation_mode': '90deg_ceiling_diffuse'},
    'unsafe_measurement_ceiling_0dbfs': {
        'description': 'Refused: a measurement at 0 dBFS', 'unsafe': True,
        'calibration_text': _file_text(_CEILING), 'orientation_mode': '90deg_ceiling_diffuse',
        'measurement_ceiling_dbfs': 0.0},
    'unsafe_extreme_45db_corrupted_file': {
        'description': 'Refused: a correction of 45 dB', 'unsafe': True,
        'calibration_text': _file_text(_EXTREME), 'orientation_mode': '90deg_ceiling_diffuse'},
}
DEFAULT_PRESET = 'umik1_90deg_ceiling_clean'


def list_presets():
    """[{'name', 'description', 'unsafe'}]"""
    return [{'name': name, 'description': item['description'], 'unsafe': item['unsafe']}
            for name, item in PRESETS.items()]


def analyze_preset(name=DEFAULT_PRESET, *, calibration=None, sweep_rows=None, **options):
    """The report of a preset. ``calibration`` replaces its file, and then its made-up sweep is left out too."""
    if not isinstance(name, str) or name not in PRESETS:
        raise MicCalibrationFileError(f"unknown preset; choose one of: {', '.join(PRESETS)}")
    preset = PRESETS[name]
    settings = {key: preset[key] for key in ('orientation_mode', 'measurement_ceiling_dbfs') if key in preset}
    settings.update(options)
    if sweep_rows is None and calibration is None:
        sweep_rows = _SWEEP
    if calibration is None:
        calibration = parse_calibration_text(preset['calibration_text'])
    return analyze(calibration, sweep_rows=sweep_rows, **settings)


# ---- command line --------------------------------------------------------------------------------
def _write(text, stream):
    """Print a text. A reader that has stopped, like head, is no error."""
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _write('error: ' + ' '.join(message.split()), sys.stderr)
        self.exit(2)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.mic_calibration_file_engine', allow_abbrev=False,
                     description='Audit a measurement microphone calibration file and compensate a sweep. Read-only.')
    parser.add_argument('--preset', metavar='NAME', help=f'made-up example (default {DEFAULT_PRESET})')
    parser.add_argument('--input', metavar='PATH', help='calibration .txt file, instead of the one in the preset')
    parser.add_argument('--orientation-mode', metavar='MODE',
                        help=f"how the microphone points: {' or '.join(ORIENTATION_MODES)}")
    parser.add_argument('--sweep', metavar='PATH', help='raw sweep to compensate: freq_hz and raw_db')
    parser.add_argument('--measurement-ceiling-dbfs', type=float, metavar='DBFS', help='-12 or below (default -12)')
    parser.add_argument('--gain-db', type=float, metavar='DB', help='trim, 0 or below (default: the ceiling)')
    parser.add_argument('--limiter-dbfs', type=float, metavar='DBFS', help='-12 to -0.1 (default -12)')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP measurement YAML')
    output.add_argument('--list-presets', action='store_true', help='list the presets')
    return parser


def _report_text(report, title):
    coverage, sens, facing = report['coverage'], report['sens_factor'], report['orientation']
    session, rows = report['measurement_session'], report['compensation']['rows']
    offset = facing['hf_offset_db']
    lines = [
        f"{report['verdict']}  {title}",
        f"  Coverage     {coverage['min_hz']:g} to {coverage['max_hz']:g} Hz, {coverage['row_count']} rows",
        '  Sens Factor  ' + (f"{sens['value_db']:+.3f} dB" if sens['present'] else 'missing, 0.0 dB used'),
        f"  Orientation  declared {facing['declared_mode']}; " + (
            'the file does not reach from 1 to 16 kHz, not judged' if offset is None else
            f"8-16 kHz lies {offset:+.2f} dB from 1 kHz, looks like {facing['file_looks_like']}"),
        f"  Session      ceiling {session['effective_ceiling_dbfs']:g} dBFS (gain {session['gain_db']:g} dB, limiter "
        f"{session['limiter_dbfs']:g} dBFS), DSP linter {session['lint']['verdict']}"]
    for item in report['findings']:
        lines += [f"  [WARN] {item['code']}: {item['message']}", f"         {item['recommendation']}"]
    if rows:
        lines += [f'  {FORMULA}', '     freq_hz    raw_db   corr_db  compensated_db']
        lines += [f"  {row['freq_hz']:10g}{row['raw_db']:10.2f}{row['corr_db']:10.2f}{row['compensated_db']:16.2f}"
                  + ('  held' if row['clamped'] else '') for row in rows]
    return '\n'.join([*lines, f"  {report['safety_note']}"])


def main(argv=None):
    options = _parser().parse_args(argv)
    try:
        if options.list_presets:
            text = '\n'.join(f"{item['name']:<41}{item['description']}" for item in list_presets())
        else:
            given = {name: getattr(options, name) for name in (
                'orientation_mode', 'measurement_ceiling_dbfs', 'gain_db', 'limiter_dbfs')
                if getattr(options, name) is not None}
            name = DEFAULT_PRESET if options.preset is None else options.preset
            report = analyze_preset(
                name, calibration=None if options.input is None else parse_calibration_file(options.input),
                sweep_rows=None if options.sweep is None else parse_sweep_file(options.sweep), **given)
            source = f'preset {name}' if options.input is None else 'calibration file'
            if options.emit_yaml:
                text = report['measurement_session']['camilladsp_yaml'].rstrip('\n')
            elif options.json:
                text = json.dumps({**report, 'preset': None if options.input is not None else name}, indent=2,
                                  allow_nan=False)
            else:
                text = _report_text(report, source)
    except MicCalibrationFileError as error:
        _write('error: ' + ' '.join(str(error).split()), sys.stderr)
        return 2
    _write(text, sys.stdout)
    return 0


if __name__ == '__main__':
    sys.exit(main())
