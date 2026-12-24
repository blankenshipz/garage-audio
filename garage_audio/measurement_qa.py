"""Check a microphone calibration, a sweep or a set of sweeps before a correction is built on it (stdlib only).

``audit_calibration_file`` reads a REW, UMIK-1 or generic calibration text, ``audit_sweep_quality`` judges the levels
and the timing of one sweep, and ``audit_measurement_session`` tells whether repeated sweeps agree well enough for PEQ.

Read-only: nothing here plays or records sound, opens a device or applies a setting. The levels are those the caller
measured, and a sweep played above -12 dBFS always fails. What was not measured is reported as skipped, not as passed,
and a session in which no sweep has a signal-to-noise ratio is not ready for PEQ.
"""
import json
import math
import os
import re
import stat
import statistics

SCHEMA_VERSION = 1
MAX_PLAYBACK_LEVEL_DBFS = -12.0             # hard ceiling for measurement playback
BAND_RANGES_HZ = {
    'sub_bass': (20.0, 80.0), 'bass': (80.0, 250.0), 'mid': (250.0, 4000.0), 'treble': (4000.0, 20000.0)}
BANDS = tuple(BAND_RANGES_HZ)
ORIENTATIONS = ('0deg', '90deg')

# Limits as (warn, fail). A value exactly on a limit is still on the better side, unless noted.
SENS_FACTOR_DB = (15.0, 30.0)
MIN_ROWS = (20, 10)
COVERAGE_LOW_HZ, COVERAGE_HIGH_HZ = (20.0, 25.0), (20000.0, 18000.0)
OFFSET_DB, OFFSET_STEP_DB = (15.0, 25.0), (3.0, 6.0)
INPUT_HIGH_DBFS = (-3.0, -0.5)              # already reached at the limit itself
INPUT_LOW_DBFS = (-35.0, -45.0)
SNR_DB = (25.0, 15.0)
TIMING_MS, THD_PCT = (0.5, 2.0), (2.0, 5.0)
SPREAD_DB = (1.5, 3.0)                      # standard deviation, range, and distance of one sweep from the median
SWEEP_COUNT = (2, 16)

MAX_MAGNITUDE = 1e6                         # beyond this no input value makes sense
MAX_INPUT_BYTES = 4 * 1024 * 1024
MAX_LABEL_LENGTH = 64
MAX_TEXTS, MAX_TEXT_LENGTH = 20, 200        # of a calibration report from elsewhere
SAFETY_RULE = 'Read-only: nothing was played, recorded or applied. Keep sweep playback at or below -12 dBFS.'

# Trouble with a file rather than with what was asked for.
RUNTIME_CODES = frozenset({'io_error', 'invalid_json', 'invalid_file'})


class MeasurementQAError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a MeasurementQAError."""
    return {'code': error.code, 'message': error.message}


# ---- validation and verdicts ---------------------------------------------------------------------
def _number(value, field, low=-MAX_MAGNITUDE):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not low <= value <= MAX_MAGNITUDE:  # NaN fails every comparison
        raise MeasurementQAError(f'{field}: must be a finite number from {low:g} to {MAX_MAGNITUDE:g}')
    return float(value) + 0.0  # no -0.0


def _optional(source, key, prefix='', low=-MAX_MAGNITUDE):
    value = source.get(key)
    return None if value is None else _number(value, prefix + key, low)


def _tidy(value):
    return round(value, 6) + 0.0


def _above(value, limits):
    return 'fail' if value > limits[1] else 'warn' if value > limits[0] else 'pass'


def _below(value, limits):
    return 'fail' if value < limits[1] else 'warn' if value < limits[0] else 'pass'


class _Findings:
    """The checks of one report. A skipped check does not change the verdict."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, status, message, recommendation=None):
        self.checks.append({'name': name, 'status': status, 'message': message})
        self.note(status, message, recommendation)

    def note(self, status, message, recommendation=None):
        if status not in ('fail', 'warn'):
            return
        (self.violations if status == 'fail' else self.warnings).append(message)
        if recommendation:
            self.recommend(recommendation)

    def recommend(self, text):
        if text not in self.recommendations:
            self.recommendations.append(text)

    @property
    def verdict(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'


# ---- calibration file ----------------------------------------------------------------------------
_NUMBER = re.compile(r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?', re.ASCII)
_NON_FINITE = re.compile(r'[+-]?(?:nan|inf|infinity)', re.IGNORECASE)
_SENS_HEADER = re.compile(r'sens(?:itivity)?\s*factor\s*[=:]?\s*', re.IGNORECASE)
# The number has to end there, so that a decimal comma is not cut down to the digits before it.
_SENS_VALUE = re.compile(rf'({_NUMBER.pattern})\s*(?:dB\b|(?=[\s,;"\']|$))(?!,\d)', re.IGNORECASE | re.ASCII)
_DEGREES = r'(?<![\d.]){}[\s_-]*(?:deg|°)'
_ORIENTATION = {
    '0deg': re.compile(_DEGREES.format('0') + r'|\bon[\s_-]*axis', re.IGNORECASE),
    '90deg': re.compile(_DEGREES.format('90') + r'|\bvertical', re.IGNORECASE)}
_COMMENTS = ('*', '#', '//', ';')
_BAD_FILE = 'Download the calibration file of this microphone again'


def _expected_orientation(value):
    if value is None:
        return None
    if isinstance(value, str):
        for orientation in ORIENTATIONS:
            if value.strip().lower() in (orientation, orientation[:-3]):
                return orientation
    raise MeasurementQAError("expected_orientation: must be '0deg' or '90deg'")


def _columns(line):
    """The columns of a text line. In a line with white space, a comma inside a number separates nothing: it is a decimal
    comma or groups thousands. Nobody knows which, so it stays in its column, which is then malformed."""
    return re.split(r'\s*,\s+|\s+', line) if re.search(r'\s', line) else line.split(',')


def _text_row(tokens):
    """(freq_hz, offset_db) of the columns of a text line, or None if they are malformed."""
    if len(tokens) not in (2, 3) or not all(_NUMBER.fullmatch(token) for token in tokens):
        return None
    values = [float(token) for token in tokens]
    return tuple(values[:2]) if all(abs(value) <= MAX_MAGNITUDE for value in values) else None


def _is_header(line, tokens, has_rows):
    """Whether a line without a comment sign is a heading rather than a damaged row."""
    if _SENS_HEADER.search(line):           # its value is checked on its own
        return True
    if any(_NON_FINITE.fullmatch(token) for token in tokens):
        return False
    if any(pattern.search(line) for pattern in _ORIENTATION.values()):
        return True
    if has_rows or _NUMBER.fullmatch(tokens[0].replace(',', '.')):
        return False
    return re.search(r'[^\W\d_]{2}', line) is not None


def _parse_text(text):
    """(rows, line numbers of malformed rows, header lines)."""
    rows, malformed, headers, unclear, points = [], [], [], [], False
    for number, raw in enumerate(text.lstrip('\ufeff').splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith(_COMMENTS):
            headers.append(line)
            continue
        tokens = _columns(line)
        row = _text_row(tokens)
        if row is not None:
            rows.append(row)
            points = points or '.' in line
            if len(tokens) == 3 and line.count(',') == 2 and not re.search(r'\s', line):
                unclear.append(number)
        elif _is_header(line, tokens, bool(rows)):
            headers.append(line)
        else:
            malformed.append(number)
    # 1000,0,5 is an offset of 0 and a phase of 5, or an offset of 0,5: without a decimal point anywhere nobody knows.
    return rows, malformed if points else sorted(malformed + unclear), headers


def _parse_rows(rows):
    parsed = []
    for index, row in enumerate(rows):
        field = f'rows[{index}]'
        if isinstance(row, dict):
            if 'freq_hz' not in row or 'offset_db' not in row:
                raise MeasurementQAError(f'{field}: needs freq_hz and offset_db')
            values = [row['freq_hz'], row['offset_db']]
            if row.get('phase_deg') is not None:
                values.append(row['phase_deg'])
        elif isinstance(row, (list, tuple)) and len(row) in (2, 3):
            values = row
        else:
            raise MeasurementQAError(f'{field}: must be (freq_hz, offset_db[, phase_deg]) or an object with them')
        values = [_number(value, f'{field}.{name}')
                  for value, name in zip(values, ('freq_hz', 'offset_db', 'phase_deg'))]
        parsed.append(tuple(values[:2]))
    return parsed


def _check_sens_factor(headers, findings):
    for line in headers:
        header = _SENS_HEADER.search(line)
        if header is None:
            continue
        value = _SENS_VALUE.match(line, header.end())
        sens_db = float(value[1]) if value else math.inf
        if abs(sens_db) > MAX_MAGNITUDE:
            findings.add('sens_factor', 'fail', 'The Sens Factor header has no usable value in dB', _BAD_FILE)
            return None
        findings.add('sens_factor', _above(abs(sens_db), SENS_FACTOR_DB), f'Sens Factor is {sens_db:g} dB',
                     'Check that the Sens Factor belongs to this microphone')
        return sens_db + 0.0
    findings.add('sens_factor', 'skipped', 'There is no Sens Factor header')
    return None


def _check_orientation(headers, expected, findings):
    found = [name for name in ORIENTATIONS if any(_ORIENTATION[name].search(line) for line in headers)]
    detected = found[0] if len(found) == 1 else None
    state = detected or ('ambiguous' if found else 'not stated')
    if expected is None:
        findings.add('orientation', 'skipped', f'Orientation is {state}; none was expected')
    elif detected is None:
        findings.add('orientation', 'warn', f'Orientation is {state} in the file, expected {expected}',
                     f'Confirm that the file is the {expected} calibration')
    else:
        findings.add('orientation', 'pass' if detected == expected else 'fail',
                     f'Orientation is {detected}, expected {expected}',
                     f'Use the {expected} calibration file, or turn the microphone to match {detected}')
    return detected


def audit_calibration_file(text_or_rows, *, expected_orientation=None):
    """Check the text of a calibration file, or its rows, for completeness and plausible corrections."""
    expected = _expected_orientation(expected_orientation)
    if isinstance(text_or_rows, str):
        rows, malformed, headers = _parse_text(text_or_rows)
    elif isinstance(text_or_rows, (list, tuple)):
        rows, malformed, headers = _parse_rows(text_or_rows), [], []
    else:
        raise MeasurementQAError('calibration: must be text or a list of rows')
    findings = _Findings()
    sens_db = _check_sens_factor(headers, findings)
    detected = _check_orientation(headers, expected, findings)

    if malformed:
        where = ', '.join(map(str, malformed[:5])) + (', ...' if len(malformed) > 5 else '')
        findings.add('row_format', 'fail', f'{len(malformed)} malformed or non-finite rows (line {where})', _BAD_FILE)
    else:
        findings.add('row_format', 'pass', 'Every row is numeric')
    findings.add('row_count', _below(len(rows), MIN_ROWS), f'{len(rows)} calibration points',
                 'Use the complete calibration file, with at least 20 points')

    low = high = max_offset = max_step = None
    if rows:
        freqs, offsets = [row[0] for row in rows], [row[1] for row in rows]
        low, high = min(freqs), max(freqs)
        wider = 'Use a calibration file that covers 20 Hz to 20 kHz'
        findings.add('coverage_low', _above(low, COVERAGE_LOW_HZ), f'Lowest frequency is {low:g} Hz', wider)
        findings.add('coverage_high', _below(high, COVERAGE_HIGH_HZ), f'Highest frequency is {high:g} Hz', wider)
        bad = next((f'{freq:g} Hz is not above 0' for freq in freqs if freq <= 0), None) or next(
            (f'{after:g} Hz follows {before:g} Hz' for before, after in zip(freqs, freqs[1:]) if after <= before), None)
        findings.add('monotonic', 'fail' if bad else 'pass',
                     f'Frequencies do not rise strictly: {bad}' if bad else 'Frequencies rise strictly', _BAD_FILE)
        max_offset = max(map(abs, offsets))
        findings.add('offset_bounds', _above(max_offset, OFFSET_DB), f'Largest offset is {max_offset:g} dB',
                     'Check that the file holds offsets in dB for this microphone')
        max_step = max((_tidy(abs(after - before)) for before, after in zip(offsets, offsets[1:])), default=0.0)
        findings.add('offset_steps', _above(max_step, OFFSET_STEP_DB),
                     f'Largest step between neighbouring points is {max_step:g} dB',
                     'Look for damaged or missing rows at the largest step')
    return {
        'schema_version': SCHEMA_VERSION, 'ok': findings.verdict != 'fail', 'applied': False,
        'verdict': findings.verdict,
        'summary': {'row_count': len(rows), 'freq_min_hz': low, 'freq_max_hz': high, 'max_abs_offset_db': max_offset,
                    'max_step_db': max_step, 'sens_factor_db': sens_db, 'detected_orientation': detected,
                    'expected_orientation': expected},
        'checks': findings.checks, 'violations': findings.violations, 'warnings': findings.warnings,
        'recommendations': findings.recommendations}


# ---- one sweep -----------------------------------------------------------------------------------
SWEEP_OPTIONS = ('playback_level_dbfs', 'peak_input_dbfs', 'noise_floor_dbfs', 'loopback_drift_ms',
                 'timing_jitter_ms', 'thd_pct')
SWEEP_KEYS = (*SWEEP_OPTIONS, 'bands', 'label', 'sweep_id')
BAND_KEYS = ('signal_db', 'noise_db', 'snr_db', 'level_db')
MAX_UNKNOWN_KEYS = 8                        # that a warning names


def _unknown_keys(sweep):
    """The keys of a sweep and its bands that nothing reads, sorted. They are often misspelled measurements."""
    found = [str(key) for key in sweep if key not in SWEEP_KEYS]
    for name, entry in (sweep.get('bands') or {}).items():
        found += [f'bands.{name}.{key}' for key in entry if key not in BAND_KEYS]
    return sorted(found)


def _label(sweep):
    value = sweep.get('label')
    if value is None:
        value = sweep.get('sweep_id')
    if value is None:
        return None
    if type(value) is int and abs(value) <= MAX_MAGNITUDE:
        return str(value)
    if not isinstance(value, str) or len(value) > MAX_LABEL_LENGTH or not value.isprintable():
        raise MeasurementQAError(f'label: must be printable text of at most {MAX_LABEL_LENGTH} characters')
    return value


def _band_values(bands):
    """({band: snr_db}, {band: level_db}) in the order of BANDS."""
    if bands is None:
        return {}, {}
    if not isinstance(bands, dict):
        raise MeasurementQAError('bands: must be an object with one entry per band')
    if not all(name in BAND_RANGES_HZ for name in bands):
        raise MeasurementQAError(f"bands: the bands are {', '.join(BANDS)}")
    snrs, levels = {}, {}
    for name in BANDS:
        if name not in bands:
            continue
        entry, prefix = bands[name], f'bands.{name}.'
        if not isinstance(entry, dict):
            raise MeasurementQAError(f'bands.{name}: must be an object')
        signal, noise, snr, level = (_optional(entry, key, prefix)
                                     for key in BAND_KEYS)
        if (signal is None) != (noise is None):
            raise MeasurementQAError(f'bands.{name}: signal_db and noise_db belong together')
        if signal is None and snr is None and level is None:
            raise MeasurementQAError(f'bands.{name}: needs signal_db and noise_db, snr_db or level_db')
        ratios = [snr] if snr is not None else []
        if signal is not None:
            ratios.append(_tidy(signal - noise))
        if ratios:
            snrs[name] = min(ratios)
        if level is not None or signal is not None:
            levels[name] = signal if level is None else level
    return snrs, levels


def audit_sweep_quality(sweep):
    """Check the levels, signal-to-noise ratio, timing and distortion that were measured for one sweep."""
    if not isinstance(sweep, dict):
        raise MeasurementQAError('sweep: must be an object')
    for key in ('playback_level_dbfs', 'peak_input_dbfs'):
        if sweep.get(key) is None:
            raise MeasurementQAError(f'{key}: is required')
    playback, peak = (_number(sweep[key], key) for key in ('playback_level_dbfs', 'peak_input_dbfs'))
    noise = _optional(sweep, 'noise_floor_dbfs')
    timing = {key: _optional(sweep, key) for key in ('loopback_drift_ms', 'timing_jitter_ms')}
    thd = _optional(sweep, 'thd_pct', low=0.0)
    band_snrs, band_levels = _band_values(sweep.get('bands'))
    label = _label(sweep)
    findings, unknown = _Findings(), _unknown_keys(sweep)
    if unknown:
        names = ', '.join(f"'{_printable(key)}'" for key in unknown[:MAX_UNKNOWN_KEYS])
        findings.add('unknown_fields', 'warn', f'{len(unknown)} unknown fields were not used: {names}'
                     + (', ...' if len(unknown) > MAX_UNKNOWN_KEYS else ''),
                     f"Correct or remove the unknown fields. Those of a sweep are {', '.join(SWEEP_KEYS)}")

    too_loud = playback > MAX_PLAYBACK_LEVEL_DBFS
    findings.add('playback_level', 'fail' if too_loud else 'pass',
                 f'Playback level is {playback} dBFS, the ceiling is {MAX_PLAYBACK_LEVEL_DBFS:g} dBFS',
                 'Keep sweep playback level at or below -12 dBFS')
    status = 'fail' if peak >= INPUT_HIGH_DBFS[1] else 'warn' if peak >= INPUT_HIGH_DBFS[0] else 'pass'
    findings.add('input_overload', status, f'Input peak is {peak:g} dBFS' + (
        ': clipped or about to clip' if status == 'fail' else ': little headroom' if status == 'warn' else ''),
        'Lower mic preamp gain')
    status = _below(peak, INPUT_LOW_DBFS)
    findings.add('input_level', status,
                 f'Input peak is {peak:g} dBFS' + ('' if status == 'pass' else ': too quiet'),
                 'Raise mic preamp gain or move mic closer')

    broadband = None if noise is None else _tidy(peak - noise)
    ratios = {**({} if broadband is None else {'broadband': broadband}), **band_snrs}
    for name, snr in ratios.items():
        findings.add(f'snr_{name}', _below(snr, SNR_DB), f'Signal-to-noise ratio is {snr:g} dB ({name})',
                     'Reduce ambient noise / close garage door')
    if not ratios:
        findings.add('snr', 'skipped', 'Signal-to-noise ratio is unknown: no noise floor was given')
    for key, name in (('loopback_drift_ms', 'Loopback drift'), ('timing_jitter_ms', 'Timing jitter')):
        value = timing[key]
        if value is None:
            findings.add(key[:-3], 'skipped', f'{name} was not given')
        else:
            findings.add(key[:-3], _above(abs(value), TIMING_MS), f'{name} is {value:g} ms',
                         'Use a loopback reference and one clock for playback and capture')
    if thd is None:
        findings.add('thd', 'skipped', 'Distortion was not given')
    else:
        findings.add('thd', _above(thd, THD_PCT), f'Distortion is {thd:g} %',
                     'Lower the playback level and look for rattles or an overdriven stage')
    return {
        'schema_version': SCHEMA_VERSION, 'ok': findings.verdict != 'fail', 'applied': False,
        'verdict': findings.verdict, 'safety_violation': too_loud, 'label': label,
        'metrics': {'playback_level_dbfs': playback, 'peak_input_dbfs': peak, 'noise_floor_dbfs': noise,
                    'broadband_snr_db': broadband, **timing, 'thd_pct': thd, 'band_level_db': band_levels},
        'band_snr_db': band_snrs, 'checks': findings.checks, 'violations': findings.violations,
        'warnings': findings.warnings, 'recommendations': findings.recommendations}


# ---- a session of sweeps -------------------------------------------------------------------------
def _session_levels(reports):
    """({band: {sweep index: level}}, whether the bands cover every sweep). The broadband peak is always one of them."""
    levels = {}
    for name in BANDS:
        found = {index: report['metrics']['band_level_db'][name] for index, report in enumerate(reports)
                 if name in report['metrics']['band_level_db']}
        if len(found) >= 2:
            levels[name] = found
    covered = bool(levels) and all(len(found) == len(reports) for found in levels.values())
    levels['broadband'] = {index: report['metrics']['peak_input_dbfs'] for index, report in enumerate(reports)}
    return levels, covered


UNVERIFIED = 'unverified'
CALIBRATION_FIELDS = frozenset({'schema_version', 'ok', 'applied', 'verdict', 'summary', 'checks', 'violations', 'warnings',
                                'recommendations'})
SUMMARY_NUMBERS = ('freq_min_hz', 'freq_max_hz', 'max_abs_offset_db', 'max_step_db')
SUMMARY_FIELDS = frozenset({'row_count', *SUMMARY_NUMBERS, 'sens_factor_db', 'detected_orientation', 'expected_orientation'})


def _expected_statuses(summary):
    """{check: possible statuses}, worked out again from the summary, or None if it is not one of this module."""
    count, sens = summary['row_count'], summary['sens_factor_db']
    detected, expected = summary['detected_orientation'], summary['expected_orientation']
    values = [summary[name] for name in SUMMARY_NUMBERS]
    if type(count) is not int or count < 0 or any(value not in (None, *ORIENTATIONS) for value in (detected, expected)):
        return None
    if any((value is None) != (count == 0) for value in values):
        return None
    for value in (*values, sens):
        if value is not None:
            _number(value, 'summary')
    found = {
        'sens_factor': ('skipped', 'fail') if sens is None else (_above(abs(sens), SENS_FACTOR_DB),),
        'orientation': ('skipped' if expected is None else 'warn' if detected is None else
                        'pass' if detected == expected else 'fail',),
        'row_format': ('pass', 'fail'), 'row_count': (_below(count, MIN_ROWS),)}
    if count:
        low, high, offset, step = values
        rising = low > 0 and (high > low or count == 1)
        found.update(coverage_low=(_above(low, COVERAGE_LOW_HZ),), coverage_high=(_below(high, COVERAGE_HIGH_HZ),),
                     monotonic=('pass', 'fail') if rising else ('fail',), offset_bounds=(_above(abs(offset), OFFSET_DB),),
                     offset_steps=(_above(abs(step), OFFSET_STEP_DB),))
    return found


def _is_calibration_report(report):
    """Whether this is a complete report of ``audit_calibration_file`` that agrees with its own summary."""
    try:
        summary, checks = report['summary'], report['checks']
        if set(report) != CALIBRATION_FIELDS or set(summary) != SUMMARY_FIELDS or report['applied'] is not False \
                or type(report['schema_version']) is not int or report['schema_version'] != SCHEMA_VERSION:
            return False
        expected = _expected_statuses(summary)
        if expected is None or [check['name'] for check in checks] != list(expected) \
                or not all(check['status'] in expected[check['name']] for check in checks):
            return False
        messages = {status: [check['message'] for check in checks if check['status'] == status]
                    for status in ('fail', 'warn')}
        verdict = 'fail' if messages['fail'] else 'warn' if messages['warn'] else 'pass'
        return (report['verdict'] == verdict and report['ok'] is (verdict != 'fail')
                and list(report['violations']) == messages['fail'] and list(report['warnings']) == messages['warn'])
    except (KeyError, TypeError, AttributeError, MeasurementQAError):
        return False


def _printable(text):
    """A text of a report from elsewhere on one line, without control characters and of limited length."""
    text = ' '.join(''.join(char if char.isprintable() else ' ' for char in text[:4 * MAX_TEXT_LENGTH]).split())
    return text if len(text) <= MAX_TEXT_LENGTH else text[:MAX_TEXT_LENGTH - 3] + '...'


def _add_calibration(calibration, findings):
    """The verdict of the calibration, whose findings become those of the session.

    A report that is incomplete or contradicts itself is ``unverified``, unless it says itself that it failed."""
    if calibration is None:
        return None
    if isinstance(calibration, str):
        calibration = audit_calibration_file(calibration)
    if not isinstance(calibration, dict) or calibration.get('verdict') not in ('pass', 'warn', 'fail'):
        raise MeasurementQAError('calibration_report: must be a report of audit_calibration_file or calibration text')
    texts = {}
    for key in ('violations', 'warnings', 'recommendations'):
        value = calibration.get(key, [])
        if not isinstance(value, (list, tuple)) or not all(isinstance(text, str) for text in value):
            raise MeasurementQAError(f'calibration_report.{key}: must be a list of texts')
        texts[key] = [text for text in map(_printable, value[:MAX_TEXTS]) if text]
    verdict = calibration['verdict']
    if calibration.get('ok') is False or calibration.get('violations'):
        verdict = 'fail'
    for key, status in (('violations', 'fail'), ('warnings', 'warn')):
        for text in texts[key] or ([f'the audit gave {verdict}'] if status == verdict else []):
            findings.note(status, f'Calibration: {text}')
    for text in texts['recommendations']:
        findings.recommend(text)
    if verdict != 'fail' and not _is_calibration_report(calibration):
        verdict = UNVERIFIED
        findings.note('warn', 'Calibration: the report is incomplete or contradicts itself, so its verdict does not count',
                      'Give the text of the calibration file, or the complete report of its audit')
    return verdict


def audit_measurement_session(sweeps, *, calibration_report=None):
    """Check 2 to 16 sweeps of the same setup, one by one and against each other."""
    if not isinstance(sweeps, (list, tuple)) or not SWEEP_COUNT[0] <= len(sweeps) <= SWEEP_COUNT[1]:
        raise MeasurementQAError(f'sweeps: must be a list of {SWEEP_COUNT[0]} to {SWEEP_COUNT[1]} sweeps')
    reports, names = [], []
    for index, sweep in enumerate(sweeps):
        try:
            reports.append(audit_sweep_quality(sweep))
        except MeasurementQAError as error:
            raise MeasurementQAError(f'sweeps[{index}]: {error.message}', error.code) from None
        label = reports[-1]['label']
        names.append(f'Sweep {index + 1}' + (f' ({label})' if label else ''))

    findings = _Findings()
    calibration_verdict = _add_calibration(calibration_report, findings)
    for name, report in zip(names, reports):
        for status, key in (('fail', 'violations'), ('warn', 'warnings')):
            for text in report[key]:
                findings.note(status, f'{name}: {text}')
        for text in report['recommendations']:
            findings.recommend(text)

    repeat = 'Repeat the sweeps without moving the microphone or changing any level'
    repeatability, worst = {}, {}
    compared, covered = _session_levels(reports)
    for band, levels in compared.items():
        median, spread = statistics.median(levels.values()), _tidy(statistics.stdev(levels.values()))
        # The deviation, and the distance from the median, are smaller than what lies between the outermost sweeps, and
        # more sweeps of the same two groups make them smaller still.
        apart = _tidy(max(levels.values()) - min(levels.values()))
        status = max(_above(spread, SPREAD_DB), _above(apart, SPREAD_DB), key=('pass', 'warn', 'fail').index)
        repeatability[band] = {'std_dev_db': spread, 'median_db': _tidy(median), 'sweep_count': len(levels),
                               'status': status}
        findings.note(status, f'Two sweeps are {apart:g} dB apart ({band})' if len(levels) == 2 else
                      f'Sweeps are up to {apart:g} dB apart, with a standard deviation of {spread:g} dB ({band})', repeat)
        for index, level in levels.items():
            deviation = _tidy(level - median)
            if index not in worst or abs(deviation) > abs(worst[index][1]):
                worst[index] = band, deviation
    outliers = []
    for index, (band, deviation) in sorted(worst.items()):
        status = _above(abs(deviation), SPREAD_DB)
        if status == 'pass':
            continue
        outliers.append({'index': index, 'label': reports[index]['label'], 'band': band, 'deviation_db': deviation,
                         'status': status})
        findings.note(status, f'{names[index]}: {deviation:+g} dB from the median of the session ({band})',
                      'Repeat the outlier sweeps')
    if covered and repeatability['broadband']['status'] == 'pass' \
            and all(entry['band'] != 'broadband' for entry in outliers):
        del repeatability['broadband']  # it agrees as well, and the bands say more

    has_snr = any(report['band_snr_db'] or report['metrics']['broadband_snr_db'] is not None for report in reports)
    if not has_snr:
        findings.note('warn', 'No sweep has a signal-to-noise ratio, so the session is not ready for PEQ',
                      'Measure the noise floor and give it as noise_floor_dbfs, or a ratio per band')
    unsafe = any(report['safety_violation'] for report in reports)
    ok = findings.verdict != 'fail'
    return {
        'schema_version': SCHEMA_VERSION, 'ok': ok, 'applied': False,
        'ready_for_peq': ok and not unsafe and has_snr and calibration_verdict != UNVERIFIED,
        'verdict': findings.verdict, 'safety_violation': unsafe, 'sweep_count': len(reports),
        'repeatability': repeatability, 'outlier_sweeps': outliers, 'sweep_reports': reports,
        'calibration_verdict': calibration_verdict, 'violations': findings.violations,
        'warnings': findings.warnings, 'recommendations': findings.recommendations}


# ---- command line --------------------------------------------------------------------------------
def _read_file(path, option):
    """The bytes of a regular file of limited size."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise MeasurementQAError(f'{option}: not a regular file', 'io_error')
            data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise MeasurementQAError(f'{option}: {error.strerror or "cannot be read"}', 'io_error') from None
    except MeasurementQAError:
        raise
    except ValueError:  # a null byte in the path
        raise MeasurementQAError(f'{option}: not a usable path', 'invalid_file') from None
    if len(data) > MAX_INPUT_BYTES:
        raise MeasurementQAError(f'{option}: larger than {MAX_INPUT_BYTES} bytes', 'invalid_file')
    return data


def _read_calibration(path, option):
    data = _read_file(path, option)
    if b'\0' in data:
        raise MeasurementQAError(f'{option}: not a plain text file', 'invalid_file')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:  # older tools write a degree sign in Latin-1
        return data.decode('latin-1')


def _read_json(text, option):
    """The JSON value of an option: the text itself if it starts like an object or a list, otherwise a file."""
    data = text if text.lstrip().startswith(('{', '[')) else _read_file(text, option)
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise MeasurementQAError(f'{option}: not valid JSON', 'invalid_json') from None


def _sweep_of(args):
    given = {name: getattr(args, name) for name in SWEEP_OPTIONS if getattr(args, name) is not None}
    if args.sweep_json is not None:
        if given or args.bands_json is not None:
            raise MeasurementQAError('--sweep-json: cannot be combined with options for single values')
        return _read_json(args.sweep_json, '--sweep-json')
    if 'playback_level_dbfs' not in given or 'peak_input_dbfs' not in given:
        raise MeasurementQAError('give --sweep-json, or both --playback-level-dbfs and --peak-input-dbfs')
    if args.bands_json is not None:
        given['bands'] = _read_json(args.bands_json, '--bands-json')
    return given


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio mic-check`` action, or MeasurementQAError."""
    if action == 'calibration':
        return audit_calibration_file(_read_calibration(args.file, '--file'),
                                      expected_orientation=args.expected_orientation)
    if action == 'sweep':
        return audit_sweep_quality(_sweep_of(args))
    if action != 'session':
        raise MeasurementQAError('action: must be calibration, sweep or session')
    calibration = None
    if args.calibration_file is not None:
        calibration = audit_calibration_file(_read_calibration(args.calibration_file, '--calibration-file'),
                                             expected_orientation=args.expected_orientation)
    elif args.expected_orientation is not None:
        raise MeasurementQAError('--expected-orientation: needs --calibration-file')
    session = _read_json(args.session_json, '--session-json')
    if isinstance(session, dict):
        session = session.get('sweeps')
    return audit_measurement_session(session, calibration_report=calibration)


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    title = {'calibration': 'Microphone calibration', 'sweep': 'Sweep quality', 'session': 'Measurement session'}
    lines = [f"{title[action]}: {report['verdict'].upper()}"]
    if action == 'session':
        lines.append(f"  Ready for PEQ: {'yes' if report['ready_for_peq'] else 'NO'}, {report['sweep_count']} sweeps, "
                     f"calibration {report['calibration_verdict'] or 'not given'}")
        lines += [f"  {band}: standard deviation {entry['std_dev_db']:g} dB over {entry['sweep_count']} sweeps "
                  f"[{entry['status']}]" for band, entry in report['repeatability'].items()]
        lines += [f'Violation: {text}' for text in report['violations']]
        lines += [f'Warning: {text}' for text in report['warnings']]
    else:
        lines += [f"  [{check['status']}] {check['message']}" for check in report['checks']]
    lines += [f'Recommended: {text}' for text in report['recommendations']]
    return '\n'.join([*lines, SAFETY_RULE])
