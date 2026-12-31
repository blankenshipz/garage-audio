"""Measurement microphone calibration, SPL reference and loopback verification. Read-only, standard library only.

    python3 -m garage_audio.mic_calibration_engine presets
    python3 -m garage_audio.mic_calibration_engine validate-cal --input my-mic-90deg.txt --expected-orientation 90deg
    python3 -m garage_audio.mic_calibration_engine check-chain --input chain.json --json
    python3 -m garage_audio.mic_calibration_engine compensate --input my-mic.txt --sweep raw-sweep.txt
    python3 -m garage_audio.mic_calibration_engine check-chain --all

Nothing is played, recorded, written or applied. The presets are made-up examples, not measurements.

Conventions
  Calibration file   Each row is frequency in Hz, dB and an optional phase. The dB column is the RESPONSE OF THE
                     MICROPHONE, as in miniDSP, Dayton and REW files, so it is SUBTRACTED:
                     corrected = raw - file_db.
  SPL, calibrator    offset = calibrator_spl - tone_dbfs and SPL = rms_dbfs + offset, with a 94 or 114 dB tone.
  SPL, Sens Factor   The Sens Factor is the deviation of this microphone from the nominal sensitivity of its model, in
                     dB; a positive one is a more sensitive microphone. It is no SPL value by itself, so it needs the
                     nominal reading at 94 dB SPL:
                     SPL = rms_dbfs - (dbfs_at_94db_spl + sens_factor_db) + 94.
                     The default of -18 dBFS is the nominal value of a UMIK-1 at its default gain. This is the formula
                     of garage_audio.ops_mcp.measure, and an estimate until a calibrator confirms it. A calibrator wins
                     over the Sens Factor.
  Cut-only EQ        cut_eq_db = correction_db - max(correction_db) with correction_db = -file_db. It is never above
                     0 dB. It undoes the microphone in the CAPTURE path and is no equalizer for a loudspeaker.

Hard limits, which no option and no preset can raise: sweep at most -12 dBFS, channel identify at most -20 dBFS, EQ
gains at most 0 dB, limiter -12.0 to -0.1 dBFS, delays 0 to 20 ms, playing at most 240 minutes. A value exactly on a
limit is accepted.

Exit status: 0 for PASS or WARN, 1 for FAIL, 2 for invalid input or usage, with one line "error: ..." on stderr.
"""
import argparse
import bisect
import json
import math
import os
import re
import stat
import sys

SCHEMA_VERSION = 1
KIND = 'mic_calibration_engine'

# Hard safety limits.
SWEEP_CEILING_DBFS = -12.0
IDENTIFY_CEILING_DBFS = -20.0
EQ_MAX_GAIN_DB = 0.0
LIMITER_RANGE_DBFS = (-12.0, -0.1)
DELAY_RANGE_MS = (0.0, 20.0)
MAX_PLAY_MINUTES = 240.0

# Limits as (warn, fail), those of garage_audio.measurement_qa. A value exactly on a limit is on the better side.
MIN_ROWS = (20, 10)
COVERAGE_LOW_HZ, COVERAGE_HIGH_HZ = (20.0, 25.0), (20000.0, 18000.0)
COVERAGE_GAP_OCTAVES = (1.0, 3.0)           # between neighbouring rows; not in measurement_qa
CORRECTION_DB, CORRECTION_STEP_DB = (15.0, 25.0), (3.0, 6.0)
SENS_FACTOR_DB = (15.0, 30.0)
SNR_DB = (25.0, 15.0)
CLIP_PEAK_DBFS = -0.5                       # already clipped at the limit itself

OCTAVE_BANDS_HZ = (63, 125, 250, 500, 1000, 2000, 4000, 8000)
LOW_BANDS_HZ, MID_BANDS_HZ = (63, 125), (500, 1000, 2000)
LOW_BAND_DEFICIT_DB = 10.0                  # a low band this far below the mid bands and ...
LOW_BAND_SNR_DB = 30.0                      # ... below this SNR is rumble
LOOPBACK_SPREAD_SAMPLES = (1.0, 10.0)
DRIFT_MIN_SWEEPS, DRIFT_MIN_R2 = 4, 0.95
CALIBRATOR_LEVELS_DB_SPL = (94.0, 114.0)
CALIBRATOR_TONE_DBFS = (-70.0, -0.5)        # outside this the tone was hardly captured properly
NOMINAL_DBFS_AT_94_DB_SPL = -18.0
REFERENCE_DISAGREEMENT_DB = 3.0

# Orientation from the treble: the rise of a straight line, fitted over octaves, from 8 to 20 kHz.
ORIENTATIONS = ('0deg', '90deg')
SIGNATURE_RANGE_HZ, SIGNATURE_MIN_END_HZ = (8000.0, 20000.0), 16000.0
SIGNATURE_DB = 1.5                          # rises at least this much: 0deg; falls at least this much: 90deg
SIGNATURE_STRONG_DB = 2.5                   # needed to contradict what the file itself says

MAX_CAL_BYTES, MAX_JSON_BYTES = 1024 * 1024, 4 * 1024 * 1024
MAX_ROWS, MAX_JSON_DEPTH = 20000, 16
MAX_POINTS, MAX_ARRIVALS, MAX_LIST = 20000, 1000, 256
MAX_MAGNITUDE = 1e6
MIN_FREQ_HZ = 1e-6                          # below this a positive frequency is damage, and its ratios overflow
MAX_NAME_LENGTH = 200
SAFETY_NOTE = ('Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel '
               'identify at or below -20 dBFS.')

# No two neighbouring parts of these may match the same characters: a hostile line of 1 MB must not take hours.
_NUMBER = re.compile(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?', re.ASCII)
_NON_FINITE = re.compile(r'[+-]?(?:nan|inf|infinity)', re.IGNORECASE)
_COMMENTS = ('*', '#', ';', '//', '"', '!')
_SENS = re.compile(r'sens(?:itivity)?\s*factor\s*[=:]?\s*', re.IGNORECASE)
_AGAIN = re.compile(rf'\bAGain\s*(?:[=:]\s*)?({_NUMBER.pattern})\s*dB', re.IGNORECASE | re.ASCII)
_SERIAL = re.compile(r'\b(?:SERNO|serial(?:\s*(?:number|no\.?))?|S/N)\s*(?:[=:#]\s*)?([A-Z0-9][A-Z0-9-]{2,31})',
                     re.IGNORECASE | re.ASCII)
_AT_1KHZ = re.compile(rf'^\*\s*1000\s*Hz\s+({_NUMBER.pattern})\s*$', re.IGNORECASE | re.ASCII)
_ORIENTATION = {name: re.compile(rf'(?<![\d.]){name[:-3]}[\s_-]*(?:deg|\u00b0)', re.IGNORECASE)
                for name in ORIENTATIONS}
_MODELS = (
    ('minidsp', 'UMIK-1', re.compile(r'umik[-_\s]?1(?!\d)', re.IGNORECASE)),
    ('minidsp', 'UMIK-2', re.compile(r'umik[-_\s]?2(?!\d)', re.IGNORECASE)),
    ('dayton', 'EMM-6', re.compile(r'emm[-_\s]?6(?!\d)', re.IGNORECASE)),
    ('dayton', 'iMM-6', re.compile(r'imm[-_\s]?6(?!\d)', re.IGNORECASE)),
    ('behringer', 'ECM8000', re.compile(r'ecm[-_\s]?8000', re.IGNORECASE)),
    ('rew', None, re.compile(r'\bREW\b|room eq wizard', re.IGNORECASE)))
_BAD_FILE = 'Download the calibration file for the serial number of this microphone again; do not repair it by hand.'


class MicCalibrationError(ValueError):
    """Invalid input: exit status 2."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- values --------------------------------------------------------------------------------------
def _number(value, field, low=-MAX_MAGNITUDE, high=MAX_MAGNITUDE):
    """A finite int or float as a float. No bool, no text, no NaN."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MicCalibrationError(f'{field}: must be a number', 'not_a_number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise MicCalibrationError(f'{field}: must be finite', 'not_finite')
    if not low <= value <= high:
        raise MicCalibrationError(f'{field}: must be from {low:g} to {high:g}', 'out_of_range')
    return value + 0.0                      # no -0.0


def _numbers(values, field, limit, low=-MAX_MAGNITUDE, high=MAX_MAGNITUDE, least=1):
    if not isinstance(values, (list, tuple)):
        raise MicCalibrationError(f'{field}: must be a list of numbers', 'not_a_list')
    if not least <= len(values) <= limit:
        raise MicCalibrationError(f'{field}: must have {least} to {limit} values', 'wrong_length')
    return [_number(value, f'{field}[{index}]', low, high) for index, value in enumerate(values)]


def _object(value, field, known, required=()):
    if not isinstance(value, dict):
        raise MicCalibrationError(f'{field}: must be an object', 'not_an_object')
    for key in value:
        if key not in known:                # a misspelled field must not skip a check in silence
            raise MicCalibrationError(f'{field}: unknown field {ascii(key)[:80]}', 'unknown_field')
    for key in required:
        if key not in value:
            raise MicCalibrationError(f'{field}: needs {key}', 'missing_field')
    return value


def _boolean(value, field):
    if not isinstance(value, bool):
        raise MicCalibrationError(f'{field}: must be true or false', 'not_a_boolean')
    return value


def _text(value, field):
    if not isinstance(value, str) or len(value) > MAX_NAME_LENGTH or not value.isprintable():
        raise MicCalibrationError(f'{field}: must be printable text of at most {MAX_NAME_LENGTH} characters', 'not_text')
    return value


def _orientation(value, field='orientation'):
    if value is None:
        return None
    if isinstance(value, str):
        name = value if value.endswith('deg') else value + 'deg'
        if name in ORIENTATIONS:
            return name
    raise MicCalibrationError(f"{field}: must be one of {', '.join(ORIENTATIONS)}", 'unknown_orientation')


def _tidy(value):
    """Without the rounding noise of a subtraction, so that a value on a limit stays on it."""
    return round(value, 9) + 0.0


def _show(value):
    """Short, but never rounded onto a limit: -11.9999999 stays visible."""
    text = f'{value:g}'
    return text if float(text) == value else repr(value)


class _Findings(list):
    def add(self, severity, code, message, recommendation=None):
        self.append({'code': code, 'severity': severity, 'message': message, 'recommendation': recommendation})

    @property
    def status(self):
        found = {item['severity'] for item in self}
        return 'FAIL' if 'FAIL' in found else 'WARN' if 'WARN' in found else 'PASS'


def _report(check, findings, **values):
    status = findings.status
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'check': check, 'status': status,
            'exit_code': int(status == 'FAIL'), 'ok': status != 'FAIL', 'applied': False, 'live_sound_changed': False,
            **values, 'findings': list(findings), 'safety_note': SAFETY_NOTE}


# ---- files and JSON ------------------------------------------------------------------------------
def _read_file(path, limit):
    """The text of a regular file of at most ``limit`` bytes."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):     # opening a pipe or a device could block
            raise MicCalibrationError('input file: is not a regular file', 'invalid_file')
        with open(path, 'rb') as stream:
            data = stream.read(limit + 1)
    except (OSError, ValueError) as error:
        if isinstance(error, MicCalibrationError):
            raise
        reason = (getattr(error, 'strerror', None) or 'invalid path').lower()
        raise MicCalibrationError(f'input file: cannot be read: {reason}', 'io_error') from None
    if len(data) > limit:
        raise MicCalibrationError(f'input file: is larger than {limit} bytes', 'too_large')
    if b'\0' in data:
        raise MicCalibrationError('input file: is not plain text', 'invalid_file')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:              # older tools write a degree sign in Latin-1
        return data.decode('latin-1')


def _check_depth(text):
    """Refuse deep nesting before the recursive JSON parser sees it."""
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
            if depth > MAX_JSON_DEPTH:
                raise MicCalibrationError(f'JSON: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_deep')
        elif char in ']}':
            depth -= 1


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise MicCalibrationError('JSON: an object has the same key twice', 'invalid_json')
    return result


def _constant(name):
    raise MicCalibrationError(f'JSON: {name} is not allowed', 'not_finite')


def load_spec(text):
    """The JSON text of a measurement chain as a dict."""
    if not isinstance(text, str):
        raise MicCalibrationError('JSON: must be text', 'invalid_json')
    if len(text) > MAX_JSON_BYTES:
        raise MicCalibrationError(f'JSON: is larger than {MAX_JSON_BYTES} bytes', 'too_large')
    _check_depth(text)
    try:
        spec = json.loads(text, object_pairs_hook=_unique, parse_constant=_constant)
    except json.JSONDecodeError as error:
        raise MicCalibrationError(f'JSON: {error.msg} in line {error.lineno}', 'invalid_json') from None
    except MicCalibrationError:
        raise
    except ValueError:                      # an integer with thousands of digits
        raise MicCalibrationError('JSON: a number has too many digits', 'invalid_json') from None
    if not isinstance(spec, dict):
        raise MicCalibrationError('JSON: must be an object', 'not_an_object')
    return spec


# ---- calibration file ----------------------------------------------------------------------------
def _find_orientation(texts):
    """(orientation or None, whether both are named)."""
    found = [name for name in ORIENTATIONS if any(_ORIENTATION[name].search(text) for text in texts)]
    return (found[0] if len(found) == 1 else None), len(found) > 1


def _sens_factor(headers):
    """(value or None, whether there is a header without a usable value)."""
    for line in headers:
        header = _SENS.search(line)
        if header:
            value = _NUMBER.match(line, header.end())
            rest = line[value.end():].lstrip() if value else ''
            if value and (not rest or rest[:2].lower() == 'db' or rest[0] in ',;"\'') \
                    and not re.match(r',\d', rest) and abs(float(value[0])) <= MAX_MAGNITUDE:
                return float(value[0]) + 0.0, False
            return None, True
    return None, False


def parse_calibration(text_or_path, *, orientation=None, source='auto'):
    """Read a calibration file into a dict; ``validate_calibration`` judges it.

    ``source`` is 'text', 'path' or 'auto': then a path object or a string of one line is a path, and a string with a
    line break is the text. Damaged rows are recorded, not raised. MicCalibrationError is raised for a missing, binary
    or oversized file and for wrong arguments. ``orientation`` is used if the file does not name one.
    """
    stated = _orientation(orientation)
    if source not in ('auto', 'text', 'path'):
        raise MicCalibrationError('source: must be auto, text or path')
    if isinstance(text_or_path, os.PathLike) and source != 'text':
        source = 'path'
    elif not isinstance(text_or_path, str):
        raise MicCalibrationError('calibration: must be text or a path', 'not_text')
    elif source == 'auto':
        source = 'text' if '\n' in text_or_path or '\r' in text_or_path else 'path'
    file_name = None
    if source == 'path':
        text = _read_file(text_or_path, MAX_CAL_BYTES)
        file_name = os.path.basename(os.fsdecode(text_or_path))
    else:
        text = text_or_path
        if len(text) > MAX_CAL_BYTES:
            raise MicCalibrationError(f'calibration: is larger than {MAX_CAL_BYTES} bytes', 'too_large')
        if '\0' in text:
            raise MicCalibrationError('calibration: is not plain text', 'invalid_file')

    points, headers, malformed, non_finite, unclear, decimal_point = [], [], [], [], [], False
    delimiters, phases = set(), 0
    for number, raw in enumerate(text.lstrip('\ufeff').splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith(_COMMENTS) or _SENS.search(line):
            headers.append(line)
            continue
        tokens = re.split(r'\s*,\s*|\s+', line)
        numeric = [bool(_NUMBER.fullmatch(token)) for token in tokens]
        if len(tokens) in (2, 3) and all(numeric):
            row = [float(token) + 0.0 for token in tokens]
            if not all(map(math.isfinite, row)):
                non_finite.append(number)
                continue
            if any(abs(value) > MAX_MAGNITUDE for value in row) or 0 < row[0] < MIN_FREQ_HZ:
                malformed.append(number)
                continue
            points.append((row[0], row[1], row[2] if len(row) == 3 else None))
            if len(points) > MAX_ROWS:
                raise MicCalibrationError(f'calibration: has more than {MAX_ROWS} rows', 'too_large')
            phases += len(row) == 3
            decimal_point = decimal_point or '.' in line
            delimiters.add('comma' if ',' in line else 'tab' if '\t' in line else 'space')
            if len(row) == 3 and line.count(',') == 2 and not re.search(r'\s', line):
                unclear.append(number)
        elif any(_NON_FINITE.fullmatch(token) for token in tokens):
            non_finite.append(number)
        elif not points and re.match(r'[^\d.+-]', line) and re.search(r'[^\W\d_]{2}', line):
            headers.append(line)            # a heading without a comment sign; "20.0xx 1.5" is a damaged row
        else:
            malformed.append(number)
    if not decimal_point:                   # 1000,0,5 may be 0 dB with a phase of 5, or 0,5 dB: nobody knows
        malformed = sorted(malformed + unclear)

    sens_factor, sens_invalid = _sens_factor(headers)
    names = [*headers, file_name or '']
    vendor, model = next(((maker, name) for maker, name, pattern in _MODELS
                          if any(pattern.search(item) for item in names)), (None, None))
    if vendor is None and any(_SENS.search(line) for line in headers):
        vendor = 'minidsp'                  # only its files have this header; it does not name the model
    declared, ambiguous = _find_orientation(headers)
    origin = 'header' if declared else None
    if declared is None and not ambiguous and file_name:
        declared, ambiguous = _find_orientation([file_name])
        origin = 'file_name' if declared else None
    if declared is None and stated:
        declared, origin = stated, 'argument'

    def first(pattern, kind=str):
        match = next(filter(None, map(pattern.search, headers)), None)
        return kind(match[1]) if match else None
    return {
        'vendor': vendor, 'model': model, 'format': vendor or 'generic', 'file_name': file_name,
        'serial': first(_SERIAL), 'sens_factor_db': sens_factor, 'sens_factor_invalid': sens_invalid,
        'again_db': first(_AGAIN, float), 'sensitivity_1khz_db': first(_AT_1KHZ, float),
        'orientation': declared, 'orientation_source': origin, 'orientation_ambiguous': ambiguous,
        'delimiter': delimiters.pop() if len(delimiters) == 1 else 'mixed' if delimiters else None,
        'phase_rows': phases, 'header_lines': len(headers), 'malformed_lines': malformed,
        'non_finite_lines': non_finite, 'points': points}


def _order_fault(freqs):
    """What is wrong with the frequencies, or None."""
    return next((f'{_show(freq)} Hz is not above 0' for freq in freqs if freq <= 0), None) or next(
        (f'{_show(after)} Hz follows {_show(before)} Hz'
         for before, after in zip(freqs, freqs[1:]) if after <= before), None)


def _curve(cal):
    """(frequencies, dB values) that can be interpolated."""
    if not isinstance(cal, dict) or not isinstance(cal.get('points'), (list, tuple)):
        raise MicCalibrationError('calibration: must be the result of parse_calibration')
    freqs, values = [], []
    for index, point in enumerate(cal['points']):
        if not isinstance(point, (list, tuple)) or len(point) not in (2, 3):
            raise MicCalibrationError(f'calibration: points[{index}] must be frequency, dB and an optional phase')
        freqs.append(_number(point[0], f'points[{index}] frequency'))
        values.append(_number(point[1], f'points[{index}] dB'))
    fault = _order_fault(freqs)
    if not freqs or fault:
        raise MicCalibrationError(f"calibration: {fault or 'has no points'}", 'calibration_unusable')
    return freqs, values


def interpolate_correction(cal, freqs):
    """The dB column of the file at ``freqs``, one float each: straight lines over log10(frequency).

    Outside the file this is the first or the last value; ``extrapolated_flags`` says where.
    """
    known, values = _curve(cal)
    result = []
    for freq in _numbers(freqs, 'freqs', MAX_POINTS, low=MIN_FREQ_HZ):
        index = bisect.bisect_left(known, freq)
        if index == 0:
            result.append(values[0])
        elif index == len(known):
            result.append(values[-1])
        elif known[index] == freq:
            result.append(values[index])
        else:
            low, high = known[index - 1], known[index]
            share = math.log10(freq / low) / math.log10(high / low)
            result.append(values[index - 1] + share * (values[index] - values[index - 1]))
    return result


def extrapolated_flags(cal, freqs):
    """For each frequency, whether it is outside the file."""
    known, _ = _curve(cal)
    return [not known[0] <= freq <= known[-1] for freq in _numbers(freqs, 'freqs', MAX_POINTS, low=MIN_FREQ_HZ)]


def orientation_signature(cal):
    """The treble of the file: its fitted rise from 8 to 20 kHz and the orientation that looks like.

    On axis (0deg) the pressure in front of the capsule makes the response rise; at 90deg it falls. This is a heuristic:
    microphones differ, so a small rise or fall says nothing.
    """
    freqs, _ = _curve(cal)
    low, high = SIGNATURE_RANGE_HZ
    top = min(high, freqs[-1])
    if freqs[0] > low or top < SIGNATURE_MIN_END_HZ:
        return {'rise_db': None, 'orientation': None}
    grid = _log_grid(low, top, 13)
    octaves, levels = [math.log2(freq / low) for freq in grid], interpolate_correction(cal, grid)
    slope, _ = _fit(octaves, levels)
    rise = _tidy(slope * math.log2(high / low))
    return {'rise_db': rise, 'orientation': '0deg' if rise >= SIGNATURE_DB else '90deg' if rise <= -SIGNATURE_DB else None}


def _fit(xs, ys):
    """(slope, R squared) of the straight line through the points."""
    x_mean, y_mean = math.fsum(xs) / len(xs), math.fsum(ys) / len(ys)
    sxx = math.fsum((x - x_mean) ** 2 for x in xs)
    syy = math.fsum((y - y_mean) ** 2 for y in ys)
    sxy = math.fsum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    return sxy / sxx, (sxy * sxy / (sxx * syy) if syy else 0.0)


def _log_grid(low, high, count):
    grid = [low * (high / low) ** (index / (count - 1)) for index in range(count)]
    grid[-1] = high
    return grid


def _judge_orientation(cal, expected, signature, findings):
    declared, seen, rise = cal['orientation'], signature['orientation'], signature['rise_db']
    advice = 'Use the calibration file for the direction in which the microphone points: 0deg at the speaker, 90deg ' \
             'at the ceiling.'
    if cal['orientation_ambiguous']:
        findings.add('INFO', 'ORIENTATION_AMBIGUOUS', 'The file names both 0deg and 90deg')
    reasons = []
    if declared and expected and declared != expected:
        reasons.append(f'the file is for {declared}, but the microphone is used at {expected}')
    against = declared or expected
    if seen and against and seen != against and abs(rise) >= (SIGNATURE_STRONG_DB if declared else SIGNATURE_DB):
        reasons.append(f'the treble {"rises" if rise > 0 else "falls"} by {abs(rise):.1f} dB from 8 to 20 kHz, which '
                       f'looks like a {seen} file and not {against}')
    if reasons:
        findings.add('WARN', 'ORIENTATION_MISMATCH_WARN', 'Orientation: ' + '; '.join(reasons), advice)
    elif declared is None:
        findings.add('INFO', 'ORIENTATION_NOT_STATED', 'The file does not state its orientation' + (
            f'; its treble looks like {seen}' if seen else ''), advice)


def _judge_limits(findings, value, limits, code, message, recommendation, above=True):
    """WARN or FAIL beyond the limits; the code gets the suffix."""
    beyond = [value > limit if above else value < limit for limit in limits]
    if any(beyond):
        severity = 'FAIL' if beyond[1] else 'WARN'
        findings.add(severity, f'{code}_{severity}', message, recommendation)


def _lines(numbers):
    return ', '.join(map(str, numbers[:5])) + (', ...' if len(numbers) > 5 else '')


def _judge_calibration(cal, expected, findings):
    """Adds the findings and returns the summary."""
    summary = {key: value for key, value in cal.items() if key not in ('points', 'malformed_lines', 'non_finite_lines')}
    summary.update(expected_orientation=expected, row_count=len(cal['points']), freq_min_hz=None, freq_max_hz=None,
                   max_abs_correction_db=None, max_step_db=None, treble_rise_db=None, signature_orientation=None)
    if cal['non_finite_lines']:
        findings.add('FAIL', 'CAL_NON_FINITE_FAIL', 'Values that are not finite in line '
                     + _lines(cal['non_finite_lines']), _BAD_FILE)
    if cal['malformed_lines']:
        findings.add('FAIL', 'CAL_ROW_MALFORMED_FAIL', 'Not frequency, dB and optional phase in line '
                     + _lines(cal['malformed_lines']), _BAD_FILE)
    if cal['sens_factor_invalid']:
        findings.add('FAIL', 'CAL_SENS_FACTOR_INVALID_FAIL', 'The Sens Factor header has no usable value in dB', _BAD_FILE)
    elif cal['sens_factor_db'] is not None:
        _judge_limits(findings, abs(cal['sens_factor_db']), SENS_FACTOR_DB, 'CAL_SENS_FACTOR',
                      f"The Sens Factor is {_show(cal['sens_factor_db'])} dB",
                      'Check that the Sens Factor belongs to this microphone.')
    rows = len(cal['points'])
    freqs, values = [point[0] for point in cal['points']], [point[1] for point in cal['points']]
    low, high, fault = min(freqs, default=0.0), max(freqs, default=0.0), _order_fault(freqs)
    # Few rows alone may be a coarse but whole file. With damage or a missing end they are what is left of one: FAIL.
    broken = bool(cal['non_finite_lines'] or cal['malformed_lines'] or fault or low > COVERAGE_LOW_HZ[1]
                  or high < COVERAGE_HIGH_HZ[1])
    _judge_limits(findings, rows, (MIN_ROWS[0], MIN_ROWS[0] if broken else MIN_ROWS[1]), 'CAL_TOO_FEW_ROWS',
                  f'The file has {rows} usable rows', _BAD_FILE, above=False)
    if not rows:
        return summary

    biggest = max(map(abs, values))
    step, where = max(((_tidy(abs(after - before)), freq) for before, after, freq in zip(values, values[1:], freqs[1:])),
                      default=(0.0, None))
    summary.update(freq_min_hz=low, freq_max_hz=high, max_abs_correction_db=biggest, max_step_db=step)
    if fault:
        findings.add('FAIL', 'CAL_NOT_MONOTONIC_FAIL', f'The frequencies do not rise strictly: {fault}', _BAD_FILE)
    wider = 'Use a file that covers 20 Hz to 20 kHz; do not trust the response outside the file.'
    _judge_limits(findings, low, COVERAGE_LOW_HZ, 'CAL_COVERAGE_LOW', f'The file starts at {_show(low)} Hz', wider)
    _judge_limits(findings, high, COVERAGE_HIGH_HZ, 'CAL_COVERAGE_HIGH', f'The file ends at {_show(high)} Hz', wider,
                  above=False)
    if low > COVERAGE_LOW_HZ[0] or high < COVERAGE_HIGH_HZ[0]:
        findings.add('INFO', 'CAL_EXTRAPOLATED', 'Between the end of the file and 20 Hz or 20 kHz its last value is held')
    if not fault:
        gap, start, end = max(((_tidy(math.log2(after / before)), before, after)
                               for before, after in zip(freqs, freqs[1:])), default=(0.0, low, high))
        _judge_limits(findings, gap, COVERAGE_GAP_OCTAVES, 'CAL_COVERAGE_GAP',
                      f'No rows between {_show(start)} and {_show(end)} Hz, {gap:.1f} octaves', _BAD_FILE)
    phases = sum(len(point) == 3 and point[2] is not None for point in cal['points'])
    if 0 < phases < rows:
        findings.add('WARN', 'CAL_PHASE_INCOMPLETE_WARN', f'Only {phases} of {rows} rows have a phase, so some rows may '
                     'be cut off', _BAD_FILE)
    _judge_limits(findings, biggest, CORRECTION_DB, 'CAL_CORRECTION_SIZE',
                  f'The largest correction is {_show(biggest)} dB', 'Check that the column holds dB for this microphone.')
    _judge_limits(findings, step, CORRECTION_STEP_DB, 'CAL_CORRECTION_STEP',
                  f'A step of {_show(step)} dB between neighbouring rows' + (f' at {_show(where)} Hz' if where else ''),
                  'Look for damaged or missing rows there.')
    signature = {'rise_db': None, 'orientation': None} if fault else orientation_signature(cal)
    summary.update(treble_rise_db=signature['rise_db'], signature_orientation=signature['orientation'])
    _judge_orientation(cal, expected, signature, findings)
    return summary


def _as_cal(cal):
    if isinstance(cal, dict):
        if not _CAL_KEYS <= cal.keys():
            raise MicCalibrationError('calibration: must be the result of parse_calibration')
        return cal
    return parse_calibration(cal)


_CAL_KEYS = frozenset({'points', 'malformed_lines', 'non_finite_lines', 'sens_factor_invalid', 'sens_factor_db',
                       'orientation', 'orientation_ambiguous'})


def validate_calibration(cal, *, expected_orientation=None):
    """Judge a calibration: the result of ``parse_calibration``, or what that function takes.

    ``expected_orientation`` is how the microphone is used.
    """
    cal, findings = _as_cal(cal), _Findings()
    summary = _judge_calibration(cal, _orientation(expected_orientation, 'expected_orientation'), findings)
    return _report('validate-cal', findings, calibration=summary)


def compensate_sweep(cal, freqs, levels_db, *, expected_orientation=None):
    """Take the microphone out of a raw sweep and return a report.

    points[].corrected_db is raw - file value. points[].cut_eq_db is the same correction as a cut-only curve, moved down
    so that its highest value is 0 dB; ``makeup_db`` is by how much. A calibration that is a FAIL gives no points.
    """
    cal, findings = _as_cal(cal), _Findings()
    freqs = _numbers(freqs, 'freqs', MAX_POINTS, low=MIN_FREQ_HZ)
    levels = _numbers(levels_db, 'levels_db', MAX_POINTS)
    if len(freqs) != len(levels):
        raise MicCalibrationError('levels_db: needs one level for every frequency', 'wrong_length')
    fault = _order_fault(freqs)
    if fault:
        raise MicCalibrationError(f'freqs: must rise strictly: {fault}')
    summary = _judge_calibration(cal, _orientation(expected_orientation, 'expected_orientation'), findings)
    points, makeup = [], None
    if findings.status == 'FAIL':
        findings.add('INFO', 'NOT_COMPENSATED', 'Nothing was compensated, because the calibration is not usable')
    else:
        correction = [0.0 - value for value in interpolate_correction(cal, freqs)]
        makeup = max(correction)
        flags = extrapolated_flags(cal, freqs)
        points = [{'freq_hz': freq, 'raw_db': level, 'correction_db': value, 'corrected_db': level + value,
                   'cut_eq_db': min(0.0, value - makeup), 'extrapolated': flag}
                  for freq, level, value, flag in zip(freqs, levels, correction, flags)]
        if any(flags):
            findings.add('WARN', 'COMPENSATION_EXTRAPOLATED_WARN',
                         f'{sum(flags)} of {len(flags)} points are outside the calibration file; its end value is used',
                         'Do not trust or equalize the response there.')
    return _report('compensate', findings, calibration=summary, points=points, makeup_db=makeup,
                   max_cut_eq_db=max((point['cut_eq_db'] for point in points), default=None),
                   note='cut_eq_db undoes the microphone in the capture path; it is no equalizer for a loudspeaker.')


# ---- measurement chain ---------------------------------------------------------------------------
_CHAIN_KEYS = ('name', 'description', 'calibration_text', 'expected_orientation', 'sweep_level_dbfs',
               'identify_level_dbfs', 'rms_dbfs', 'peak_dbfs', 'noise_rms_dbfs', 'sens_factor_db', 'dbfs_at_94db_spl',
               'calibrator', 'bands', 'loopback', 'microphone', 'dsp')
_DBFS = {'low': -300.0, 'high': 60.0}       # what can be meant as dBFS; the limits below judge it


def spl_offset_from_calibrator(calibrator_spl, measured_dbfs):
    """What to add to dBFS for dB SPL, from the tone of a 94 or 114 dB calibrator."""
    level = _number(calibrator_spl, 'calibrator.level_db_spl')
    if level not in CALIBRATOR_LEVELS_DB_SPL:
        raise MicCalibrationError('calibrator.level_db_spl: must be 94 or 114', 'out_of_range')
    return _tidy(level - _number(measured_dbfs, 'calibrator.measured_dbfs', **_DBFS))


def spl_offset_from_sens_factor(sens_factor_db, dbfs_at_94db_spl=NOMINAL_DBFS_AT_94_DB_SPL):
    """What to add to dBFS for dB SPL, from the Sens Factor. An estimate; see the conventions of this module."""
    return _tidy(94.0 - (_number(dbfs_at_94db_spl, 'dbfs_at_94db_spl', **_DBFS)
                         + _number(sens_factor_db, 'sens_factor_db')))


def _judge_spl(spec, cal, findings):
    sens = spec.get('sens_factor_db')
    sens = None if sens is None and cal is None else cal['sens_factor_db'] if sens is None else _number(
        sens, 'sens_factor_db')
    nominal = spec.get('dbfs_at_94db_spl')
    nominal = None if nominal is None else _number(nominal, 'dbfs_at_94db_spl', **_DBFS)
    estimate = tone = None
    # The default nominal is that of a UMIK-1; another model, and any microphone on a preamp, needs its own.
    microphone = spec.get('microphone')
    other_model = cal is not None and cal['model'] not in (None, 'UMIK-1') or (
        isinstance(microphone, dict) and microphone.get('type') == 'xlr')
    if sens is not None and (nominal is not None or not other_model):
        estimate = spl_offset_from_sens_factor(sens, NOMINAL_DBFS_AT_94_DB_SPL if nominal is None else nominal)
    if spec.get('calibrator') is not None:
        entry = _object(spec['calibrator'], 'calibrator', ('level_db_spl', 'measured_dbfs'),
                        ('level_db_spl', 'measured_dbfs'))
        tone = spl_offset_from_calibrator(entry['level_db_spl'], entry['measured_dbfs'])
        if not CALIBRATOR_TONE_DBFS[0] <= entry['measured_dbfs'] < CALIBRATOR_TONE_DBFS[1]:
            findings.add('WARN', 'CALIBRATOR_LEVEL_IMPLAUSIBLE_WARN',
                         f"The calibrator tone was captured at {_show(float(entry['measured_dbfs']))} dBFS",
                         'Check the seat of the calibrator on the capsule and the input gain, and measure the tone again.')
    if tone is not None and estimate is not None and abs(_tidy(tone - estimate)) > REFERENCE_DISAGREEMENT_DB:
        findings.add('WARN', 'SPL_REFERENCE_DISAGREE_WARN',
                     f'Calibrator and Sens Factor differ by {abs(tone - estimate):.1f} dB; the calibrator is used',
                     'Check the input gain, the calibrator level and that the file belongs to this microphone.')
    offset, basis = (tone, 'calibrator') if tone is not None else (
        estimate, None if estimate is None else 'sens_factor_nominal_unverified')
    rms = spec.get('rms_dbfs')
    rms = None if rms is None else _number(rms, 'rms_dbfs', **_DBFS)
    if offset is None:
        findings.add('INFO', 'SPL_NOT_CALIBRATED', 'There is no SPL reference, so levels stay in dBFS')
    elif tone is None:
        findings.add('INFO', 'SPL_ESTIMATE_ONLY', 'SPL is an estimate from the Sens Factor and a nominal sensitivity',
                     'Use a 94 or 114 dB calibrator for a verified level.')
    return {'basis': basis, 'offset_db': offset, 'sens_factor_db': sens, 'rms_dbfs': rms,
            'spl_db': None if offset is None or rms is None else _tidy(rms + offset)}


def _judge_levels(spec, findings):
    sweep = _number(spec['sweep_level_dbfs'], 'sweep_level_dbfs', **_DBFS)
    if sweep > SWEEP_CEILING_DBFS:
        findings.add('FAIL', 'UNSAFE_SWEEP_LEVEL', f'The sweep is at {_show(sweep)} dBFS, above the hard ceiling of '
                     f'{SWEEP_CEILING_DBFS:g} dBFS', 'Lower the sweep to -12 dBFS or less.')
    values = {'sweep_level_dbfs': sweep}
    for name in ('identify_level_dbfs', 'peak_dbfs'):
        values[name] = None if spec.get(name) is None else _number(spec[name], name, **_DBFS)
    identify, peak = values['identify_level_dbfs'], values['peak_dbfs']
    if identify is not None and identify > IDENTIFY_CEILING_DBFS:
        findings.add('FAIL', 'UNSAFE_IDENTIFY_LEVEL', f'Channel identify is at {_show(identify)} dBFS, above the hard '
                     f'ceiling of {IDENTIFY_CEILING_DBFS:g} dBFS', 'Lower channel identify to -20 dBFS or less.')
    if peak is not None and peak >= CLIP_PEAK_DBFS:
        findings.add('FAIL', 'MIC_PREAMP_CLIPPED_FAIL', f'The captured peak is {_show(peak)} dBFS: the preamp or the '
                     'converter clips', 'Lower the microphone gain, not only the digital level, and measure again.')
    rms = spec.get('rms_dbfs')
    if peak is not None and rms is not None and _number(rms, 'rms_dbfs', **_DBFS) > peak:
        findings.add('WARN', 'LEVELS_INCONSISTENT_WARN', 'The RMS level is above the peak level, which is impossible',
                     'Check that both levels are from the same recording.')
    return values


def _power_sum(levels):
    top = max(levels)
    return top + 10 * math.log10(math.fsum(10 ** ((level - top) / 10) for level in levels))


def _judge_snr(spec, findings):
    bands, snrs, overall = spec.get('bands'), {}, None
    rms, noise = spec.get('rms_dbfs'), spec.get('noise_rms_dbfs')
    if noise is not None:
        noise = _number(noise, 'noise_rms_dbfs', **_DBFS)
        if rms is None:
            raise MicCalibrationError('noise_rms_dbfs: needs rms_dbfs', 'missing_field')
        overall = _tidy(_number(rms, 'rms_dbfs', **_DBFS) - noise)
    if bands is not None:
        _object(bands, 'bands', tuple(map(str, OCTAVE_BANDS_HZ)))
        levels = {}
        for band in OCTAVE_BANDS_HZ:
            if str(band) in bands:
                entry = _object(bands[str(band)], f'bands.{band}', ('signal_dbfs', 'noise_dbfs'),
                                ('signal_dbfs', 'noise_dbfs'))
                levels[band] = [_number(entry[key], f'bands.{band}.{key}', **_DBFS)
                                for key in ('signal_dbfs', 'noise_dbfs')]
                snrs[band] = _tidy(levels[band][0] - levels[band][1])
        if not levels:
            raise MicCalibrationError('bands: needs at least one octave band', 'missing_field')
        if overall is None:
            overall = _tidy(_power_sum([level[0] for level in levels.values()])
                            - _power_sum([level[1] for level in levels.values()]))
        missing = [str(band) for band in OCTAVE_BANDS_HZ if band not in levels]
        if missing:
            findings.add('WARN', 'SNR_BANDS_MISSING_WARN', f"No levels for the octave bands {', '.join(missing)} Hz",
                         'Measure the noise floor and the sweep in all octave bands.')
    if overall is None:
        return {'overall_db': None, 'bands_db': {}, 'mid_band_mean_db': None}

    quieter = 'Remove the noise, move the microphone closer, or use a longer sweep or more averages; never exceed -12 dBFS.'
    short = [f'{band} Hz ({snr:.1f} dB)' for band, snr in snrs.items() if snr < SNR_DB[1]]
    if overall < SNR_DB[1] or short:
        parts = ([f'overall {overall:.1f} dB'] if overall < SNR_DB[1] else []) + short
        findings.add('FAIL', 'SNR_INSUFFICIENT_FAIL', f"SNR below {SNR_DB[1]:g} dB: {', '.join(parts)}", quieter)
    mids = [snrs[band] for band in MID_BANDS_HZ if band in snrs]
    mid = _tidy(math.fsum(mids) / len(mids)) if mids else None
    rumble = [band for band in LOW_BANDS_HZ if band in snrs and mid is not None and snrs[band] < LOW_BAND_SNR_DB
              and _tidy(mid - snrs[band]) >= LOW_BAND_DEFICIT_DB]
    if rumble:
        findings.add('WARN', 'NOISE_FLOOR_LOW_BAND_WARN',
                     'Low-frequency rumble: ' + ', '.join(f'{band} Hz has {snrs[band]:.1f} dB SNR' for band in rumble)
                     + f', the mid bands have {mid:.1f} dB',
                     'Switch off HVAC, air compressor and fridge during the sweep, and do not equalize bass from this data.')
    thin = [f'{band} Hz ({snr:.1f} dB)' for band, snr in snrs.items()
            if SNR_DB[1] <= snr < SNR_DB[0] and band not in rumble]
    if SNR_DB[1] <= overall < SNR_DB[0]:
        thin.insert(0, f'overall {overall:.1f} dB')
    if thin:
        findings.add('WARN', 'SNR_LOW_WARN', f"SNR below {SNR_DB[0]:g} dB: {', '.join(thin)}", quieter)
    return {'overall_db': overall, 'bands_db': {str(band): snr for band, snr in snrs.items()}, 'mid_band_mean_db': mid}


def _judge_loopback(entry, findings):
    if entry is None:
        return None
    _object(entry, 'loopback', ('sample_rate_hz', 'arrivals_samples', 'arrivals_ms', 'sweep_interval_s'),
            ('sample_rate_hz',))
    rate = _number(entry['sample_rate_hz'], 'loopback.sample_rate_hz', 8000, 768000)
    given = [key for key in ('arrivals_samples', 'arrivals_ms') if entry.get(key) is not None]
    if len(given) != 1:
        raise MicCalibrationError('loopback: needs either arrivals_samples or arrivals_ms', 'missing_field')
    arrivals = _numbers(entry[given[0]], f'loopback.{given[0]}', MAX_ARRIVALS, -1e9, 1e9, least=2)
    if given[0] == 'arrivals_ms':
        arrivals = [value * rate / 1000 for value in arrivals]
    interval = entry.get('sweep_interval_s')
    interval = None if interval is None else _number(interval, 'loopback.sweep_interval_s', 0.01, 86400)

    count = len(arrivals)
    spread = round(max(arrivals) - min(arrivals), 6)
    slope, r2 = _fit(range(count), arrivals)
    total = round(abs(slope) * (count - 1), 6)
    drifting = count >= DRIFT_MIN_SWEEPS and r2 >= DRIFT_MIN_R2 and total > LOOPBACK_SPREAD_SAMPLES[0]
    jitter, ppm = spread, None
    if drifting:                            # the trend is judged as drift, what is left of it as jitter
        rest = [value - slope * index for index, value in enumerate(arrivals)]
        jitter = round(max(rest) - min(rest), 6)
    if interval is not None:
        ppm = round(slope / (interval * rate) * 1e6, 6) + 0.0
    _judge_limits(findings, jitter, LOOPBACK_SPREAD_SAMPLES, 'LOOPBACK_JITTER',
                  f'The loopback arrival varies by {jitter:.2f} samples ({jitter / rate * 1000:.4f} ms) over {count} sweeps',
                  'Use one interface for playing and recording, a fixed buffer size and no resampling; then sweep again.')
    if drifting:
        _judge_limits(findings, total, LOOPBACK_SPREAD_SAMPLES, 'CLOCK_DRIFT',
                      f'The loopback arrival moves by {slope:+.3f} samples per sweep, {total:.2f} in total'
                      + ('' if ppm is None else f', about {ppm:+.2f} ppm'),
                      'Play and record with the same clock: one interface, or word clock between the devices.')
    return {'sample_rate_hz': rate, 'sweeps': count, 'spread_samples': spread, 'spread_ms': spread / rate * 1000,
            'jitter_samples': jitter, 'clock_drift': drifting, 'drift_samples_per_sweep': round(slope, 6) + 0.0,
            'drift_ppm': ppm}


def _judge_microphone(entry, findings):
    if entry is None:
        return None
    _object(entry, 'microphone', ('type', 'phantom_48v'), ('type',))
    kind, phantom = entry['type'], entry.get('phantom_48v')
    if kind not in ('usb', 'xlr'):
        raise MicCalibrationError('microphone.type: must be usb or xlr')
    if phantom is not None:
        _boolean(phantom, 'microphone.phantom_48v')
    if kind == 'xlr' and not phantom:
        state = 'is off' if phantom is False else 'is not stated'
        findings.add('FAIL' if phantom is False else 'WARN', f"PHANTOM_POWER_MISSING_{'FAIL' if phantom is False else 'WARN'}",
                     f'An XLR measurement microphone needs +48 V, which {state}',
                     'Turn gain and amplifiers down, then switch on +48 V for this input only.')
    if kind == 'usb' and phantom:
        findings.add('WARN', 'PHANTOM_POWER_UNNEEDED_WARN', 'A USB microphone does not use +48 V',
                     'Switch +48 V off unless another microphone needs it.')
    return {'type': kind, 'phantom_48v': phantom}


def _judge_dsp(entry, findings):
    if entry is None:
        return None
    _object(entry, 'dsp', ('eq_gains_db', 'limiter_dbfs', 'delays_ms', 'play_minutes'))
    values = {'eq_gains_db': None, 'limiter_dbfs': None, 'delays_ms': None, 'play_minutes': None}
    if entry.get('eq_gains_db') is not None:
        gains = values['eq_gains_db'] = _numbers(entry['eq_gains_db'], 'dsp.eq_gains_db', MAX_LIST, least=0)
        boost = max(gains, default=0.0)
        if boost > EQ_MAX_GAIN_DB:
            findings.add('FAIL', 'EQ_BOOST_FORBIDDEN', f'An EQ gain is {_show(boost)} dB; only cuts are allowed',
                         'Cut the peaks instead of filling the dips.')
    if entry.get('limiter_dbfs') is not None:
        limiter = values['limiter_dbfs'] = _number(entry['limiter_dbfs'], 'dsp.limiter_dbfs')
        if not LIMITER_RANGE_DBFS[0] <= limiter <= LIMITER_RANGE_DBFS[1]:
            findings.add('FAIL', 'LIMITER_OUT_OF_RANGE', f'The limiter is at {_show(limiter)} dBFS, not within -12.0 to '
                         '-0.1 dBFS', 'Set the limiter within -12.0 to -0.1 dBFS.')
    if entry.get('delays_ms') is not None:
        delays = values['delays_ms'] = _numbers(entry['delays_ms'], 'dsp.delays_ms', MAX_LIST, least=0)
        bad = [delay for delay in delays if not DELAY_RANGE_MS[0] <= delay <= DELAY_RANGE_MS[1]]
        if bad:
            findings.add('FAIL', 'DELAY_OUT_OF_RANGE', f'A delay is {_show(bad[0])} ms, not within 0 to 20 ms',
                         'Keep every delay within 0 to 20 ms.')
    if entry.get('play_minutes') is not None:
        minutes = values['play_minutes'] = _number(entry['play_minutes'], 'dsp.play_minutes')
        if not 0 < minutes <= MAX_PLAY_MINUTES:
            findings.add('FAIL', 'PLAY_CAP_EXCEEDED', f'Playing for {_show(minutes)} minutes is not above 0 and at most '
                         f'{MAX_PLAY_MINUTES:g}', 'Set a play time of at most 240 minutes.')
    return values


def verify_measurement_chain(spec):
    """Judge a measurement chain, given as a dict, and return a report.

    Only ``sweep_level_dbfs`` is required; ``not_judged`` names what was not given. None counts as not given.
    MicCalibrationError is raised for values of the wrong kind and for unknown fields, never for merely bad ones.
    """
    _object(spec, 'spec', _CHAIN_KEYS, ('sweep_level_dbfs',))
    for key in ('name', 'description'):
        if spec.get(key) is not None:
            _text(spec[key], key)
    expected = _orientation(spec.get('expected_orientation'), 'expected_orientation')
    findings, cal, summary = _Findings(), None, None
    levels = _judge_levels(spec, findings)
    if spec.get('calibration_text') is not None:
        cal = parse_calibration(spec['calibration_text'], source='text')
        summary = _judge_calibration(cal, expected, findings)
    spl = _judge_spl(spec, cal, findings)
    snr = _judge_snr(spec, findings)
    loopback = _judge_loopback(spec.get('loopback'), findings)
    microphone = _judge_microphone(spec.get('microphone'), findings)
    dsp = _judge_dsp(spec.get('dsp'), findings)
    given = {'calibration file': summary, 'channel identify level': levels['identify_level_dbfs'],
             'clipping': levels['peak_dbfs'], 'signal-to-noise ratio': snr['overall_db'],
             'octave bands': snr['bands_db'] or None, 'loopback timing': loopback, 'phantom power': microphone,
             'DSP limits': dsp}
    return _report('check-chain', findings, name=spec.get('name'), levels=levels, spl=spl, snr=snr, loopback=loopback,
                   microphone=microphone, dsp=dsp, calibration=summary,
                   not_judged=[name for name, value in given.items() if value is None])


# ---- presets -------------------------------------------------------------------------------------
def _example(*headers, treble=0.0, phase=False):
    """A made-up calibration file: 31 rows from 20 Hz to 20 kHz."""
    lines = [*headers, '* SYNTHETIC EXAMPLE: calculated, belongs to no real microphone']
    for index in range(31):
        freq = 20 * 10 ** (index / 10)
        row = [f'{freq:.3f}', f'{treble * (freq / 20000) ** 2 - 0.8 * 20 / freq:.3f}']
        lines.append('\t'.join([*row, f'{-20 * freq / 20000:.2f}'] if phase else row))
    return '\n'.join(lines) + '\n'


def _bands(signal, noise):
    return {str(band): {'signal_dbfs': level, 'noise_dbfs': floor}
            for band, level, floor in zip(OCTAVE_BANDS_HZ, signal, noise)}


def _corrupt(text):
    """An interrupted download with a damaged row."""
    lines = text.splitlines()
    lines[8] = '79.6xx\t#REF'
    return '\n'.join(lines[:14]) + '\n'


_UMIK_0 = _example('"Sens Factor =-1.2345dB, SERNO: 7001234, 0deg"', '* UMIK-1', treble=3.0)
_UMIK_90 = _example('"Sens Factor =-1.2345dB, SERNO: 7001234, 90deg"', '* UMIK-1', treble=-4.0)
_ECM_0 = _example('* ECM8000, 0deg', '* Freq(Hz) dB phase(deg)', treble=2.6, phase=True)
_SIGNAL = (-42.0, -40.0, -39.0, -38.0, -38.0, -39.0, -41.0, -44.0)
_QUIET = (-78.0, -84.0, -90.0, -93.0, -95.0, -96.0, -96.0, -96.0)
_RUMBLE = (-60.0, -61.0, -84.0, -91.0, -94.0, -95.0, -96.0, -96.0)
_CLEAN = {
    'calibration_text': _UMIK_0, 'expected_orientation': '0deg', 'sweep_level_dbfs': -18.0,
    'identify_level_dbfs': -26.0, 'rms_dbfs': -30.0, 'peak_dbfs': -14.0, 'bands': _bands(_SIGNAL, _QUIET),
    'microphone': {'type': 'usb', 'phantom_48v': False},
    'dsp': {'eq_gains_db': [-3.0, -1.5, 0.0], 'limiter_dbfs': -3.0, 'delays_ms': [0.0, 2.35], 'play_minutes': 60}}
_PRESETS = {
    'umik1_0deg_garage_clean': ('PASS', {
        **_CLEAN, 'description': 'UMIK-1 kind on axis with its 0deg file in a quiet garage'}),
    'umik1_90deg_room_sweep': ('PASS', {
        **_CLEAN, 'calibration_text': _UMIK_90, 'expected_orientation': '90deg',
        'description': 'UMIK-1 kind points at the ceiling with its 90deg file for a room sweep'}),
    'ecm8000_umc1820_48v_loopback': ('PASS', {
        **_CLEAN, 'calibration_text': _ECM_0, 'microphone': {'type': 'xlr', 'phantom_48v': True},
        'calibrator': {'level_db_spl': 94, 'measured_dbfs': -22.4},
        'loopback': {'sample_rate_hz': 48000, 'sweep_interval_s': 10.0,
                     'arrivals_samples': [512.0, 512.1, 511.9, 512.0, 512.1, 512.0]},
        'description': 'ECM8000 kind on a UMC1820 kind of interface with +48 V, 94 dB calibrator and a loopback cable'}),
    'high_hvac_noise_floor_warn': ('WARN', {
        **_CLEAN, 'bands': _bands(_SIGNAL, _RUMBLE),
        'description': 'HVAC and a fridge run during the sweep: rumble at 63 and 125 Hz'}),
    'clipped_preamp_fail': ('FAIL', {
        **_CLEAN, 'rms_dbfs': -9.0, 'peak_dbfs': -0.1, 'description': 'the microphone gain is too high: a deliberate FAIL'}),
    'unsafe_sweep_level_fail': ('FAIL', {
        **_CLEAN, 'sweep_level_dbfs': -6.0, 'description': 'a sweep above the hard ceiling: a deliberate FAIL'}),
    'corrupt_cal_file_fail': ('FAIL', {
        **_CLEAN, 'calibration_text': _corrupt(_UMIK_0),
        'description': 'an interrupted download with a damaged row: a deliberate FAIL'}),
    'swapped_orientation_warn': ('WARN', {
        **_CLEAN, 'calibration_text': _UMIK_90,
        'description': 'the microphone points at the speaker, but the 90deg file is loaded'}),
    'usb_clock_drift_warn': ('WARN', {
        **_CLEAN, 'loopback': {'sample_rate_hz': 48000, 'sweep_interval_s': 10.0,
                               'arrivals_samples': [512.0, 513.0, 514.1, 515.0, 516.0, 517.1]},
        'description': 'playing and recording run on two clocks: the loopback moves from sweep to sweep'}),
}
PRESETS = tuple(_PRESETS)


def preset_spec(name):
    """A fresh copy of the measurement chain of a preset."""
    if not isinstance(name, str) or name not in _PRESETS:
        raise MicCalibrationError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return json.loads(json.dumps({'name': name, **_PRESETS[name][1]}))


def list_presets():
    """Description and expected status of ``verify_measurement_chain`` for every preset."""
    return {name: {'description': spec['description'], 'expected_status': status}
            for name, (status, spec) in _PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _emit(text):
    """Print to stdout. A closed pipe, such as "| head", keeps the exit status and gives no traceback."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sys.stdout.fileno())   # what is still buffered goes there when Python exits
        finally:
            os.close(devnull)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")

    def _print_message(self, message, file=None):
        if message and file is sys.stdout:  # --help into a closed pipe
            _emit(message.rstrip('\n'))
        else:
            super()._print_message(message, file)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.mic_calibration_engine', allow_abbrev=False,
                     description='Check a measurement microphone calibration, its levels and its timing. Read-only.',
                     epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid input or usage.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for name, text, what in (('validate-cal', 'judge a calibration file', 'calibration file'),
                             ('check-chain', 'judge levels, SPL, noise, timing and DSP limits', 'JSON file'),
                             ('compensate', 'take the microphone out of a sweep', 'calibration file')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument('--input', metavar='FILE', help=what)
        source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        source.add_argument('--all', action='store_true', help='all presets')
        command.add_argument('--json', action='store_true', help='print JSON')
        command.add_argument('--expected-orientation', metavar='DEG', help='how the microphone is used: 0deg or 90deg')
        if name != 'check-chain':
            command.add_argument('--orientation', metavar='DEG', help='of the file, if it does not name one')
        if name == 'compensate':
            data = command.add_mutually_exclusive_group()
            data.add_argument('--sweep', metavar='FILE', help='raw sweep: rows of frequency and dB')
            data.add_argument('--points', type=int, metavar='N', help='without a sweep: a flat 0 dB sweep of N points '
                                                                      'from 20 Hz to 20 kHz, 2 to 2000 (default 31)')
    listing = commands.add_parser('presets', help='list the presets', description='list the presets', allow_abbrev=False)
    listing.add_argument('--preset', metavar='NAME', help='print the measurement chain of this preset as JSON')
    listing.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _read_sweep(path):
    """(frequencies, levels) of a raw sweep; its rows are read like those of a calibration file."""
    raw = parse_calibration(path, source='path')
    bad = sorted(raw['malformed_lines'] + raw['non_finite_lines'])
    if bad:
        raise MicCalibrationError(f'sweep: not frequency and dB in line {_lines(bad)}')
    if not raw['points']:
        raise MicCalibrationError('sweep: has no rows')
    return [point[0] for point in raw['points']], [point[1] for point in raw['points']]


def _run(options, preset=None):
    """The report of one file or preset."""
    spec = preset_spec(preset) if preset is not None else None
    expected = options['expected_orientation']
    if options['command'] == 'check-chain':
        if spec is None:
            spec = load_spec(_read_file(options['input'], MAX_JSON_BYTES))
        if expected is not None:
            spec['expected_orientation'] = expected
        report = verify_measurement_chain(spec)
    else:
        cal = parse_calibration(options['input'] if spec is None else spec['calibration_text'],
                                orientation=options['orientation'], source='path' if spec is None else 'text')
        if expected is None and spec is not None:
            expected = spec['expected_orientation']
        if options['command'] == 'validate-cal':
            report = validate_calibration(cal, expected_orientation=expected)
        else:
            if options['sweep'] is not None:
                freqs, levels = _read_sweep(options['sweep'])
            else:
                count = 31 if options['points'] is None else options['points']
                if not 2 <= count <= 2000:
                    raise MicCalibrationError('--points: must be from 2 to 2000', 'out_of_range')
                freqs = _log_grid(*(limit[0] for limit in (COVERAGE_LOW_HZ, COVERAGE_HIGH_HZ)), count)
                levels = [0.0] * count
            report = compensate_sweep(cal, freqs, levels, expected_orientation=expected)
    return report if preset is None else {**report, 'preset': preset}


def _db(value, unit='dB'):
    return 'not known' if value is None else f'{value:.2f} {unit}'


def _report_text(report):
    name = report.get('preset') or report.get('name')
    lines = [f"{report['check']}{f' {ascii(name)[1:-1]}' if name else ''}: {report['status']}"]
    cal = report['calibration']
    if cal:
        span = '' if cal['freq_min_hz'] is None else f", {cal['freq_min_hz']:g} to {cal['freq_max_hz']:g} Hz"
        lines += [f"  Calibration  {cal['model'] or cal['vendor'] or 'generic'}, serial {cal['serial'] or 'not stated'}, "
                  f"{cal['row_count']} rows{span}",
                  f"  Orientation  file {cal['orientation'] or 'not stated'}, used at "
                  f"{cal['expected_orientation'] or 'not stated'}; Sens Factor {_db(cal['sens_factor_db'])}"]
    if report['check'] == 'check-chain':
        levels, spl, snr, loop = (report[key] for key in ('levels', 'spl', 'snr', 'loopback'))
        lines += [f"  Levels       sweep {_show(levels['sweep_level_dbfs'])} dBFS, captured peak "
                  f"{_db(levels['peak_dbfs'], 'dBFS')}",
                  f"  SPL          {_db(spl['spl_db'], 'dB SPL')}"
                  + (f" (offset {spl['offset_db']:.2f} dB, {spl['basis']})" if spl['basis'] else ''),
                  f"  SNR          overall {_db(snr['overall_db'])}"]
        if snr['bands_db']:
            lines.append('               ' + ', '.join(f'{band} Hz {value:.1f}' for band, value in snr['bands_db'].items()))
        if loop:
            lines.append(f"  Loopback     {loop['sweeps']} sweeps, spread {loop['spread_samples']:.2f} samples, drift "
                         f"{_db(loop['drift_ppm'], 'ppm')}")
        if report['not_judged']:
            lines.append(f"  Not judged   {', '.join(report['not_judged'])}")
    if report.get('points'):
        lines.append(f"  {'Hz':>10} {'raw dB':>9} {'corrected':>9} {'cut EQ':>9}")
        lines += [f"  {point['freq_hz']:>10.1f} {point['raw_db']:>9.2f} {point['corrected_db']:>9.2f} "
                  f"{point['cut_eq_db'] + 0.0:>9.2f}{'  outside the file' if point['extrapolated'] else ''}"
                  for point in report['points']]
        lines.append(f"  {report['note']}")
    for item in report['findings']:
        lines.append(f"  [{item['severity']}] {item['code']}: {item['message']}")
        if item['recommendation']:
            lines.append(f"         {item['recommendation']}")
    return '\n'.join(lines)


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _presets_command(options):
    if options['preset'] is not None:
        _emit(_json(preset_spec(options['preset'])))
    elif options['json']:
        _emit(_json({'schema_version': SCHEMA_VERSION, 'kind': KIND, 'check': 'presets', 'status': 'PASS',
                     'exit_code': 0, 'applied': False, 'findings': [], 'presets': list_presets()}))
    else:
        _emit('\n'.join(['Presets (made-up examples) and their check-chain result:',
                         *(f"  {name:<30} {item['expected_status']}  {item['description']}"
                           for name, item in list_presets().items())]))
    return 0


def main(argv=None):
    """Run the command. 0 is pass or warn, 1 fail, 2 invalid input."""
    options = vars(_parser().parse_args(argv))
    try:
        if options['command'] == 'presets':
            return _presets_command(options)
        if not options['all']:
            report = _run(options, options['preset'])
            _emit(_json(report) if options['json'] else '\n'.join([_report_text(report), SAFETY_NOTE]))
            return report['exit_code']
        results = [_run(options, name) for name in PRESETS]
    except MicCalibrationError as error:
        if options['json']:
            _emit(_json({'schema_version': SCHEMA_VERSION, 'kind': KIND, 'check': options['command'], 'status': 'ERROR',
                         'exit_code': 2, 'ok': False, 'applied': False, 'live_sound_changed': False, 'findings': [],
                         'error': {'code': error.code, 'message': error.message}}))
        print(f"error: {' '.join(error.message.split())}", file=sys.stderr)
        return 2
    statuses = {report['status'] for report in results}
    status = next(name for name in ('FAIL', 'WARN', 'PASS') if name in statuses)
    if options['json']:
        _emit(_json({'schema_version': SCHEMA_VERSION, 'kind': KIND, 'check': options['command'], 'status': status,
                     'exit_code': int(status == 'FAIL'), 'ok': status != 'FAIL', 'applied': False,
                     'live_sound_changed': False,
                     'findings': [{'preset': report['preset'], **item} for report in results for item in report['findings']],
                     'results': results, 'safety_note': SAFETY_NOTE}))
    else:
        _emit('\n\n'.join([*map(_report_text, results), f'Overall: {status}\n{SAFETY_NOTE}']))
    return int(status == 'FAIL')


if __name__ == '__main__':
    sys.exit(main())
