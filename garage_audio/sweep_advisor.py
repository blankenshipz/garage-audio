"""Measurement sweep, reflection gate and microphone calibration advisor (stdlib only).

``plan_measurement_sweep(payload)`` checks a log sweep against the speaker-safety ceilings and estimates its SNR.
``plan_reflection_gate(payload)`` finds the first room reflection and the lowest frequency of a gated measurement.
``validate_mic_calibration(payload)`` checks the points or the text of a microphone calibration file.
``audit_sweep_plan(inputs, result)`` checks a result of these three against its inputs and never raises.

The first three take one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Sweep, with N samples at the sample rate fs:

* Hard ceilings: -12 dBFS in the mode ``measurement`` and -20 dBFS in the mode ``identify``. Nothing raises them.
* Duration T = N / fs. Base SNR = expected level at the microphone - ambient noise, both in dBA.
* Processing gain = 10 * log10(T / 1 s) + 10 * log10(averages). Effective SNR = base SNR + processing gain.

So the gain is relative to ONE sweep of ONE second, and is negative for a shorter one: twice the length or twice the
averages give 3 dB. The full time-bandwidth gain of a deconvolved sweep, 10 * log10(T * B), is larger. The bandwidth
term is left out on purpose, as garage noise is not white; the effective SNR is a cautious planning index and not the
peak-to-noise ratio of the impulse response. Noise is taken as steady and uncorrelated between the averages.

Reflections, with the direct distance d and image sources behind the floor, the ceiling and the nearest side wall:

* Gate t = (shortest reflected path - d) / c. The lowest frequency is 1 / t (one cycle fits); 2 / t is the more
  cautious limit at which two cycles fit.
* Keele splice f = 109 / driver diameter in m, where ka = 1: a nearfield measurement of the cone holds up to there.

Not judged: the rear and front wall, benches, cars and other objects, a speaker and a microphone at different
distances from the side wall, baffle diffraction, and whether the microphone is in the far field of the loudspeaker.

Read-only: nothing here reads a file or a sensor, plays or records sound, uses the network or applies a setting. The
values are taken as stated; calibration text is passed in by the caller.
"""
import json
import math
import re

SCHEMA_VERSION = 1

# Hard speaker-safety ceilings; equal to HARD_CAP_DBFS and IDENTIFY_MAX_DBFS of audio_measure.
MEASUREMENT_CEILING_DBFS = -12.0
IDENTIFY_CEILING_DBFS = -20.0
CEILINGS_DBFS = {'measurement': MEASUREMENT_CEILING_DBFS, 'identify': IDENTIFY_CEILING_DBFS}

# Limits of the input values. A level above the ceiling is a reported failure, so the range goes beyond 0 dBFS.
LEVEL_DBFS, SPL_DBA = (-150.0, 60.0), (0.0, 150.0)
SAMPLE_RATES_HZ, SWEEP_SAMPLES, AVERAGES = (44100, 48000, 96000), (4096, 8388608), (1, 256)
MIC_DISTANCE_M, HEIGHT_M, CEILING_M = (0.05, 20.0), (0.01, 20.0), (1.0, 20.0)
SIDE_WALL_M, DRIVER_MM, SPEED_M_S = (0.05, 50.0), (10.0, 1000.0), (300.0, 360.0)
OFFSET_DB = (-200.0, 200.0)

DEFAULT_SPEED_M_S = 343.0

# Judgements of the sweep and the gate.
MIN_SNR_DB, TARGET_SNR_DB = 25.0, 35.0
KEELE_HZ_M = 109.0

# Judgements of the calibration.
MIN_POINTS, MAX_CORRECTION_DB, MAX_FREQUENCY_HZ = 2, 20.0, 96000.0
LOW_COVERAGE_HZ, HIGH_COVERAGE_HZ = 20.0, 16000.0
PLAUSIBLE_OFFSET_DB = 20.0                  # a larger calibrator offset points to a wrong gain or reading
ORIENTATIONS = ('0deg', '90deg')
EXPECTED_ORIENTATION = {'on_axis_speaker': '0deg', 'room_omni': '90deg'}

MAX_DEPTH, MAX_KEY, MAX_INT_BITS = 12, 64, 64
MAX_POINTS, MAX_TEXT, MAX_TOKEN = 10000, 512 * 1024, 40
MAX_INPUT_NODES, MAX_NODES, MAX_BYTES = 32000, 40000, 2 * 1024 * 1024
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'ceiling', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This judges stated values only. Start a sweep '
               'quietly, stay at or below the ceiling, protect your hearing, and stop at once if a driver sounds '
               'distressed.')


class SweepAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SweepAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _walk(root, name, max_nodes, finite=True):
    """[(path, key, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [(name, None, root, 1)]
    while stack:
        path, key, value, depth = stack.pop()
        found.append((path, key, value))
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise SweepAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise SweepAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise SweepAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise SweepAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if finite and not math.isfinite(value):
                raise SweepAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise SweepAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise SweepAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise SweepAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise SweepAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise SweepAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise SweepAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise SweepAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise SweepAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                    'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field='payload'):
    if name not in given:
        raise SweepAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _required_number(given, name, limits, unit=''):
    return _number(_required(given, name), f'payload.{name}', limits, unit)


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            self.advise(advice)

    def judge(self, name, level, message, advice=None):
        """One check with one message, whatever its status is."""
        self.add(name, [] if level == 'pass' else [(level, message, advice)], message)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def status(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, **parts, 'checks': findings.checks,
            'recommendations': findings.recommendations, 'warnings': findings.warnings,
            'violations': findings.violations, 'safety_note': SAFETY_NOTE}


# ---- measurement sweep ---------------------------------------------------------------------------
_SWEEP_FIELDS = ('mode', 'sweep_level_dbfs', 'sample_rate_hz', 'sweep_length_samples', 'averages',
                 'ambient_noise_dba', 'expected_spl_at_mic_dba', 'sub_low_hz', 'high_hz')


def _sweep_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _SWEEP_FIELDS)
    rate = _required(given, 'sample_rate_hz')
    if type(rate) is not int or rate not in SAMPLE_RATES_HZ:
        raise SweepAdvisorError(f"payload.sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")
    inputs = {
        'mode': _choice(_required(given, 'mode'), 'payload.mode', tuple(CEILINGS_DBFS)),
        'sweep_level_dbfs': _required_number(given, 'sweep_level_dbfs', LEVEL_DBFS, ' dBFS'),
        'sample_rate_hz': rate,
        'sweep_length_samples': _count(_required(given, 'sweep_length_samples'), 'payload.sweep_length_samples',
                                       SWEEP_SAMPLES),
        'averages': _count(_required(given, 'averages'), 'payload.averages', AVERAGES),
        'ambient_noise_dba': _required_number(given, 'ambient_noise_dba', SPL_DBA, ' dBA'),
        'expected_spl_at_mic_dba': _required_number(given, 'expected_spl_at_mic_dba', SPL_DBA, ' dBA'),
        'sub_low_hz': _required_number(given, 'sub_low_hz', (0.0, rate / 2), ' Hz'),
        'high_hz': _required_number(given, 'high_hz', (0.0, rate / 2), ' Hz')}
    if not 0 < inputs['sub_low_hz'] < inputs['high_hz'] < rate / 2:
        raise SweepAdvisorError('payload: sub_low_hz must be above 0 and below high_hz, and high_hz below half the '
                                f'sample rate, {rate / 2:g} Hz')
    return inputs


def _processing_gain(samples, rate, averages):
    return 10 * math.log10(samples / rate) + 10 * math.log10(averages)


def _sweep_options(base, samples, rate, averages):
    """The ways to reach the recommended SNR at an unchanged level: a longer sweep, more averages, or else both."""
    needed = samples * averages * 10 ** ((TARGET_SNR_DB - base - _processing_gain(samples, rate, averages)) / 10)

    def length_for(count):
        length = SWEEP_SAMPLES[0]           # the limits are powers of two
        while length < needed / count:
            length *= 2
        return length

    longest = SWEEP_SAMPLES[1]
    choices = [('longer_sweep', length_for(averages), averages),
               ('more_averages', samples, math.ceil(needed / samples))]
    choices = [item for item in choices if item[1] <= longest and item[2] <= AVERAGES[1]]
    if not choices and math.ceil(needed / longest) <= AVERAGES[1]:
        choices = [('longer_sweep_and_more_averages', longest, math.ceil(needed / longest))]
    return [{'change': change, 'sweep_length_samples': length, 'averages': count,
             'duration_s': _tidy(length / rate), 'total_sweep_time_s': _tidy(length / rate * count),
             'effective_snr_db': _tidy(base + _processing_gain(length, rate, count))}
            for change, length, count in choices]


def plan_measurement_sweep(payload):
    """plan_measurement_sweep(payload: dict) -> dict: the safety and the estimated SNR of a log sweep.

    Every field is required:

    * ``mode``: ``measurement`` (at most -12 dBFS) or ``identify`` (at most -20 dBFS). ``sweep_level_dbfs`` above the
      ceiling is a violation in the report, not an error.
    * ``sample_rate_hz`` (44100, 48000 or 96000), ``sweep_length_samples`` (4096 to 8388608), ``averages`` (1 to 256).
    * ``ambient_noise_dba``, and ``expected_spl_at_mic_dba``: what the sweep gives there at ``sweep_level_dbfs``.
    * ``sub_low_hz`` and ``high_hz``: the range of the sweep, below half the sample rate.

    A sweep that is not above the ambient noise fails. An effective SNR below 25 dB is a warning; below 35 dB it is
    noted in the check and the recommendations only. ``options_for_target_snr`` has the changes that reach 35 dB.

    For a level above the ceiling, ``base_snr_db`` and ``effective_snr_db`` are still those of the stated level, but
    the SNR is judged, and the options are made, for a sweep lowered to the ceiling: see the fields with
    ``at_allowed_level``.
    """
    inputs, findings = _sweep_inputs(payload), _Findings()
    mode, level, rate, samples, averages, ambient, expected, low, high = inputs.values()
    ceiling = CEILINGS_DBFS[mode]
    base, gain = expected - ambient, _processing_gain(samples, rate, averages)
    usable = base - max(0.0, level - ceiling)
    usable_base, effective = _tidy(usable), _tidy(usable + gain)
    lowered = f' once lowered to {ceiling:g} dBFS' if level > ceiling else ''

    findings.judge('level_ceiling', 'fail' if level > ceiling else 'pass',
                   f'The sweep level of {level!r} dBFS is {"above" if level > ceiling else "within"} the hard ceiling '
                   f'of {ceiling:g} dBFS for the mode {mode}.',
                   f'Lower the sweep to {ceiling:g} dBFS or less. No setting or approval lifts this ceiling.')
    quieter = 'Make the garage quieter (fans, compressors, traffic) or move the microphone closer to the loudspeaker.'
    findings.judge('ambient_noise', 'fail' if usable_base <= 0 else 'pass',
                   f'The sweep is {usable_base:.1f} dB above the ambient noise at the microphone{lowered}'
                   + (': it would be buried in the noise.' if usable_base <= 0 else '.'), quieter)

    options = []
    message = f'The effective SNR is {effective:.1f} dB{lowered}'
    if effective < TARGET_SNR_DB:
        message += f'; at least {TARGET_SNR_DB:g} dB is recommended'
        if usable_base > 0:
            options = _sweep_options(usable, samples, rate, averages)
        for option in options:
            findings.advise(f"At the {'allowed' if lowered else 'same'} level, use a sweep of "
                            f"{option['sweep_length_samples']} samples with {option['averages']} "
                            f"average{'s' * (option['averages'] != 1)} for an effective SNR of "
                            f"{math.floor(option['effective_snr_db'] * 10) / 10:.1f} dB.")
        if not options:
            findings.advise(quieter)
    findings.judge('effective_snr', 'warn' if effective < MIN_SNR_DB else 'pass', message + '.')

    return _report(
        'measurement_sweep', findings, mode=mode, max_allowed_level_dbfs=ceiling,
        margin_to_ceiling_db=_tidy(ceiling - level), duration_s=_tidy(samples / rate),
        total_sweep_time_s=_tidy(samples / rate * averages), bandwidth_octaves=_tidy(math.log2(high) - math.log2(low)),
        base_snr_db=_tidy(base), processing_gain_db=_tidy(gain), effective_snr_db=_tidy(base + gain),
        base_snr_at_allowed_level_db=usable_base, effective_snr_at_allowed_level_db=effective,
        minimum_snr_db=MIN_SNR_DB, target_snr_db=TARGET_SNR_DB, options_for_target_snr=options, inputs=inputs)


# ---- reflection gate -----------------------------------------------------------------------------
_GATE_FIELDS = ('mic_distance_m', 'speaker_height_m', 'mic_height_m', 'ceiling_height_m', 'nearest_side_wall_m',
                'driver_diameter_mm', 'speed_of_sound_m_s')
_LONGER_GATE = {'floor': 'raise both the loudspeaker and the microphone',
                'ceiling': 'lower both the loudspeaker and the microphone',
                'side_wall': 'move the loudspeaker and the microphone away from the side wall'}


def _gate_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _GATE_FIELDS)
    inputs = {'mic_distance_m': _required_number(given, 'mic_distance_m', MIC_DISTANCE_M, ' m'),
              'speaker_height_m': _required_number(given, 'speaker_height_m', HEIGHT_M, ' m'),
              'mic_height_m': _required_number(given, 'mic_height_m', HEIGHT_M, ' m'),
              'ceiling_height_m': _required_number(given, 'ceiling_height_m', CEILING_M, ' m'),
              'nearest_side_wall_m': _required_number(given, 'nearest_side_wall_m', SIDE_WALL_M, ' m'),
              'driver_diameter_mm': _required_number(given, 'driver_diameter_mm', DRIVER_MM, ' mm'),
              'speed_of_sound_m_s': _number(given.get('speed_of_sound_m_s', DEFAULT_SPEED_M_S),
                                            'payload.speed_of_sound_m_s', SPEED_M_S, ' m/s')}
    for name in ('speaker_height_m', 'mic_height_m'):
        # A distance of a rounding error only would make the gate zero.
        if inputs['ceiling_height_m'] - inputs[name] < HEIGHT_M[0]:
            raise SweepAdvisorError(f'payload.{name}: must be at least {HEIGHT_M[0]:g} m below ceiling_height_m')
    return inputs


def plan_reflection_gate(payload):
    """plan_reflection_gate(payload: dict) -> dict: the first reflection, the gate and the nearfield splice.

    Required are ``mic_distance_m`` (horizontal), ``speaker_height_m`` and ``mic_height_m`` (both below the ceiling),
    ``ceiling_height_m``, ``nearest_side_wall_m`` (from the loudspeaker and the microphone alike) and
    ``driver_diameter_mm`` (the effective cone). Optional is ``speed_of_sound_m_s`` (343, from 300 to 360).

    * ``f_min_gated_hz``: gated far-field data below it is invalid. ``f_min_high_resolution_hz`` is twice that.
    * ``f_splice_hz``: the nearfield measurement of the cone is valid up to there.
    * ``use_gated_from_hz``: the higher of ``f_min_gated_hz`` and ``f_splice_hz``.
    * ``uncovered_band_hz``: [from, to] if the gate starts above the splice, so that neither measurement is valid in
      between, which is a warning; else None.
    """
    inputs, findings = _gate_inputs(payload), _Findings()
    distance, speaker, mic, ceiling, wall, driver, speed = inputs.values()
    direct = math.hypot(distance, speaker - mic)
    paths = {'floor': math.hypot(distance, speaker + mic),
             'ceiling': math.hypot(distance, 2 * ceiling - speaker - mic),
             'side_wall': math.hypot(distance, 2 * wall, speaker - mic)}
    reflections = [{'surface': surface, 'path_m': _tidy(path), 'excess_m': _tidy(path - direct),
                    'delay_ms': _tidy((path - direct) / speed * 1000)} for surface, path in paths.items()]
    first = min(reflections, key=lambda item: item['path_m'])['surface']  # rounded, so a tie goes to the first
    gate = (paths[first] - direct) / speed
    lowest, cautious = _tidy(1 / gate, 3), _tidy(2 / gate, 3)
    splice = _tidy(KEELE_HZ_M / (driver / 1000), 3)
    gap = lowest > splice
    surface_name = first.replace('_', ' ')
    longer = (f'For a longer gate, {_LONGER_GATE[first]}, or move the microphone closer while it stays in the far '
              'field.')

    findings.judge('first_reflection', 'pass',
                   f'The first reflection comes from the {surface_name}, {gate * 1000:.2f} ms after the direct sound.')
    findings.judge('splice', 'warn' if gap else 'pass',
                   f'Gated data is valid from {lowest:.1f} Hz and nearfield data up to {splice:.1f} Hz'
                   + (': neither is valid in between.' if gap else ', so the two overlap.'), longer)
    findings.advise(f'Gated far-field data below {lowest:.1f} Hz is invalid; do not judge or correct the response '
                    'from it.')
    if gap:
        findings.advise(f'Measure in the nearfield of the driver up to {splice:.1f} Hz, and treat the band up to '
                        f'{lowest:.1f} Hz as unknown until the gate is longer.')
    else:
        findings.advise(f'Below the splice at {splice:.1f} Hz, measure in the nearfield of the driver.')
        if cautious > splice:
            findings.advise(f'Fewer than two cycles fit into the gate at the splice, so detail is coarse below '
                            f'{cautious:.1f} Hz. {longer}')
    findings.advise('For the bass at the listening position use an ungated measurement and a room-mode analysis; a '
                    'gate hides the room.')

    return _report(
        'reflection_gate', findings, direct_path_m=_tidy(direct), reflections=reflections,
        first_reflection_surface=first, first_reflection_path_m=_tidy(paths[first]),
        first_reflection_excess_m=_tidy(paths[first] - direct), t_gate_ms=_tidy(gate * 1000), f_min_gated_hz=lowest,
        f_min_high_resolution_hz=cautious, f_splice_hz=splice, use_gated_from_hz=max(lowest, splice),
        uncovered_band_hz=[splice, lowest] if gap else None, inputs=inputs)


# ---- microphone calibration ----------------------------------------------------------------------
_CALIBRATION_FIELDS = ('points', 'text', 'orientation', 'measurement_type', 'spl_calibrator_offset_db')
_POINT_FIELDS = ('freq_hz', 'correction_db')
_COMMENTS = ('#', '*', '"', ';')
_SEPARATOR = re.compile(r'\s*,\s*|\s+')
_NUMERIC = re.compile(r'[+-]?(?:(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?|nan|inf|infinity)', re.IGNORECASE)
_NEW_FILE = 'Get the calibration file for the serial number of this microphone again from its maker.'


def _text_number(token):
    """The number, which may be a NaN or an infinity, or None if the token is no number."""
    return float(token) if len(token) <= MAX_TOKEN and _NUMERIC.fullmatch(token) else None


def _text_rows(text):
    """[(label, pair or None)] of the data lines; None is for a malformed one.

    Text before the first data line is a header, unless it starts with a number. After it, it is malformed.
    """
    rows = []
    for number, line in enumerate(text.removeprefix('\ufeff').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith(_COMMENTS) or 'sens factor' in line.lower():
            continue
        values = [_text_number(token) for token in _SEPARATOR.split(line)]
        if values[0] is None and not rows:
            continue
        rows.append((f'line {number}', values if len(values) == 2 and None not in values else None))
    return rows


def _point_rows(points):
    """[(label, pair or None)] of the list of points; None is for a malformed one."""
    rows = []
    for index, point in enumerate(points):
        if type(point) is dict:
            pair = [point[name] for name in _POINT_FIELDS] if set(point) == set(_POINT_FIELDS) else None
        else:
            pair = list(point) if type(point) in (list, tuple) and len(point) == 2 else None
        if pair is not None and any(type(value) not in (int, float) for value in pair):  # a bool is no number
            pair = None
        rows.append((f'points[{index}]', pair))
    return rows


def _judge_rows(rows):
    """The valid (frequency, correction) pairs, and per check the texts of what is wrong."""
    valid, troubles, previous = [], {'format': [], 'frequencies': [], 'corrections': []}, None
    for label, pair in rows:
        if pair is None:
            troubles['format'].append(f'{label}: must be two numbers, a frequency and a correction.')
            continue
        if not all(math.isfinite(value) for value in pair):
            troubles['format'].append(f'{label}: has a NaN or an infinity.')
            continue
        frequency, correction = pair
        good = True
        if not 0 < frequency <= MAX_FREQUENCY_HZ:
            troubles['frequencies'].append(f'{label}: the frequency {frequency:g} Hz is not above 0 and at most '
                                           f'{MAX_FREQUENCY_HZ:g} Hz.')
            good = False
        elif previous is not None and frequency <= previous:
            troubles['frequencies'].append(f'{label}: the frequency {frequency:.10g} Hz is not above the '
                                           f'{previous:.10g} Hz before it.')
            good = False
        else:
            previous = frequency
        if abs(correction) > MAX_CORRECTION_DB:
            troubles['corrections'].append(f'{label}: the correction of {correction:.10g} dB is beyond '
                                           f'{MAX_CORRECTION_DB:g} dB.')
            good = False
        if good:
            valid.append((frequency, correction))
    return valid, troubles


def _listed(texts, level, advice):
    """The troubles for one check, cut to the first few."""
    found = [(level, text, advice) for text in texts[:MAX_LISTED]]
    if len(texts) > MAX_LISTED:
        found.append((level, f'{len(texts) - MAX_LISTED} more of this kind.', advice))
    return found


def validate_mic_calibration(payload):
    """validate_mic_calibration(payload: dict) -> dict: whether a microphone calibration is complete and plausible.

    One of these is required, and not both:

    * ``points``: a list of [frequency in Hz, correction in dB] or of {``freq_hz``, ``correction_db``}.
    * ``text``: the content of a .cal or .txt file with two numbers per line, separated by a comma or white space.
      Blank lines, comments (# * " ;), ``Sens Factor`` lines and a header before the first data line are skipped.

    Optional are ``orientation`` (``0deg`` or ``90deg``), ``measurement_type`` (``on_axis_speaker`` expects the 0deg
    file, ``room_omni`` the 90deg one) and ``spl_calibrator_offset_db``, implausible beyond 20 dB either way.

    Bad CONTENT of the calibration is reported with the status ``fail``: no points or fewer than 2, a malformed point,
    a boolean, a NaN or an infinity, a frequency that is not above the one before it or not within 0 to 96000 Hz, or a
    correction beyond 20 dB. A bad PAYLOAD (unknown field, wrong type of a field, too large) raises instead.

    ``point_count`` counts the data lines, ``valid_point_count`` those without a fault. The ranges are of the valid
    points, and None if there are fewer than 2. The points themselves are not repeated in the report.
    """
    _walk(payload, 'payload', MAX_INPUT_NODES, finite=False)
    given, findings = _object(payload, 'payload', _CALIBRATION_FIELDS), _Findings()
    if ('points' in given) == ('text' in given):
        raise SweepAdvisorError('payload: exactly one of points and text is required',
                                'conflicting_fields' if 'points' in given else 'missing_field')
    source = 'points' if 'points' in given else 'text'
    if type(given[source]) not in ((list, tuple) if source == 'points' else (str,)):
        raise SweepAdvisorError(f"payload.{source}: must be a {'list' if source == 'points' else 'text'}")
    orientation, use, offset = (given.get(name) for name in _CALIBRATION_FIELDS[2:])
    if orientation is not None:
        _choice(orientation, 'payload.orientation', ORIENTATIONS)
    if use is not None:
        _choice(use, 'payload.measurement_type', tuple(EXPECTED_ORIENTATION))
    if offset is not None:
        offset = _number(offset, 'payload.spl_calibrator_offset_db', OFFSET_DB, ' dB')
    rows = _point_rows(given['points']) if source == 'points' else _text_rows(given['text'])
    if len(rows) > MAX_POINTS:
        raise SweepAdvisorError(f'payload.{source}: has more than {MAX_POINTS} points', 'too_large')

    valid, troubles = _judge_rows(rows)
    if len(rows) < MIN_POINTS:
        troubles['format'].append(f'The calibration has {len(rows) or "no"} point{"s" * (len(rows) != 1)}; at least '
                                  f'{MIN_POINTS} are needed.')
    for name, message in (('format', f'All {len(rows)} points are pairs of numbers.'),
                          ('frequencies', 'The frequencies rise strictly and are in range.'),
                          ('corrections', f'No correction is beyond {MAX_CORRECTION_DB:g} dB.')):
        findings.add(name, _listed(troubles[name], 'fail', _NEW_FILE), message)

    usable = len(valid) >= MIN_POINTS
    lowest, highest = (_tidy(valid[0][0]), _tidy(valid[-1][0])) if usable else (None, None)
    corrections = [_tidy(correction) for _, correction in valid] if usable else [None]
    if usable:
        found = []
        if valid[0][0] > LOW_COVERAGE_HZ:
            found.append(('warn', f'The calibration starts at {valid[0][0]:.10g} Hz, above {LOW_COVERAGE_HZ:g} Hz.',
                          'Do not trust or correct the deep bass below the first calibrated frequency.'))
        if valid[-1][0] < HIGH_COVERAGE_HZ:
            found.append(('warn', f'The calibration ends at {valid[-1][0]:.10g} Hz, below {HIGH_COVERAGE_HZ:g} Hz.',
                          'Do not trust or correct the treble above the last calibrated frequency.'))
        findings.add('coverage', found, f'The calibration covers {valid[0][0]:.10g} to {valid[-1][0]:.10g} Hz.')
    else:
        findings.skip('coverage', 'There are too few valid points.')
    wanted = EXPECTED_ORIENTATION.get(use)
    if orientation is None or wanted is None:
        findings.skip('orientation', 'The orientation and the measurement type are not both known.')
    else:
        findings.judge('orientation', 'pass' if orientation == wanted else 'warn',
                       f'The calibration is for {orientation}; the measurement type {use} expects {wanted}.',
                       f'Use the {wanted} calibration file and point the microphone accordingly.')
    if offset is None:
        findings.skip('spl_offset', 'No offset of an SPL calibrator is given.')
    else:
        findings.judge('spl_offset', 'warn' if abs(offset) > PLAUSIBLE_OFFSET_DB else 'pass',
                       f'The SPL calibrator offset is {offset:g} dB; up to {PLAUSIBLE_OFFSET_DB:g} dB either way is '
                       'plausible.', 'Check the level of the calibrator (94 or 114 dB), its fit on the capsule and the '
                       'gain of the microphone input, then calibrate again.')

    return _report(
        'mic_calibration', findings, source=source, point_count=len(rows), valid_point_count=len(valid),
        lowest_frequency_hz=lowest, highest_frequency_hz=highest, min_correction_db=min(corrections),
        max_correction_db=max(corrections), orientation=orientation, measurement_type=use,
        expected_orientation=wanted, spl_calibrator_offset_db=offset)


# ---- audit ---------------------------------------------------------------------------------------
_FUNCTIONS = {'plan_measurement_sweep': plan_measurement_sweep, 'plan_reflection_gate': plan_reflection_gate,
              'validate_mic_calibration': validate_mic_calibration}
_FLAGS = ('applied', 'live_sound_changed')
_STRUCTURE_FIELDS = ('schema_version', 'kind', 'inputs', 'safety_note')
_VERDICT_FIELDS = ('ok', 'status', 'checks', 'recommendations', 'warnings', 'violations')
_REDO = 'Do not use this result; make a new one from the inputs.'


def _differences(expected, claimed, path):
    """Yields what is wrong with ``claimed``."""
    if isinstance(expected, dict):
        if not isinstance(claimed, dict):
            yield f'{path}: is not an object.'
            return
        if any(key not in expected for key in claimed):
            yield f'{path}: has an unknown field.'
        for key, value in expected.items():
            if key in claimed:
                yield from _differences(value, claimed[key], f'{path}.{key}')
            else:
                yield f'{path}.{key}: is missing.'
    elif isinstance(expected, list):
        if not isinstance(claimed, (list, tuple)) or len(claimed) != len(expected):
            yield f'{path}: is not a list of {len(expected)} entries.'
            return
        for index, (value, item) in enumerate(zip(expected, claimed)):
            yield from _differences(value, item, f'{path}[{index}]')
    elif type(expected) in (int, float):    # JSON writers can turn 85.0 into 85; a bool is never a number
        if type(claimed) not in (int, float) or claimed != expected:
            yield f'{path}: does not match the recomputed {expected:.10g}.'
    elif type(claimed) is not type(expected) or claimed != expected:
        yield f'{path}: does not match what the inputs give.'


def _ceiling_troubles(payload, result):
    """The hard ceilings once more, from the inputs alone and without the planning function."""
    level = payload.get('sweep_level_dbfs')
    ceiling = MEASUREMENT_CEILING_DBFS if payload.get('mode') == 'measurement' else IDENTIFY_CEILING_DBFS
    if type(level) not in (int, float):
        return ['the sweep level is not a number, so it cannot be within the ceiling.']
    if level > ceiling and (result.get('ok') is not False or result.get('status') != 'fail'):
        return [f'the sweep level of {level!r} dBFS is above the hard ceiling of {ceiling:g} dBFS, but the result does '
                'not fail it.']
    return []


def _audit(inputs, result, findings, facts):
    nodes = _walk({'inputs': inputs, 'result': result}, 'audit', MAX_NODES)
    if type(result) is not dict or not result:
        raise SweepAdvisorError('the result: must be an object from one of the functions of this module')
    findings.add('read_only', _listed(
        [f'{path[:200]}: must be false; this advisor never changes anything.'
         for path in [*(f'audit.result.{flag}' for flag in _FLAGS if flag not in result),
                      *(path for path, key, value in nodes if key in _FLAGS and value is not False)]],
        'fail', 'Find out what was changed, and go back to the last safe configuration.'),
        'The result states that nothing was applied.')

    given = _object(inputs, 'inputs', ('function', 'payload'))
    function = _choice(_required(given, 'function', 'inputs'), 'inputs.function', tuple(_FUNCTIONS))
    payload = _required(given, 'payload', 'inputs')
    if type(payload) is not dict:
        raise SweepAdvisorError('inputs.payload: must be an object')
    facts['audited_function'] = function
    if function == 'plan_measurement_sweep':
        findings.add('ceiling', _listed(_ceiling_troubles(payload, result), 'fail',
                                        'Do not play this sweep; lower it to the ceiling or less.'),
                     'The result does not hide a level above the hard ceiling.')
    else:
        findings.skip('ceiling', 'This result has no sweep level.')
    expected = _FUNCTIONS[function](payload)
    facts['recomputed_ok'], facts['recomputed_status'] = expected['ok'], expected['status']

    texts = {'structure': [], 'figures': [], 'verdict': []}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _FLAGS:
            continue
        name = 'structure' if key in _STRUCTURE_FIELDS else 'verdict' if key in _VERDICT_FIELDS else 'figures'
        texts[name] += _differences(value, result[key], key) if key in result else [f'{key}: is missing.']
    found = {name: _listed(items, 'fail', _REDO) for name, items in texts.items()}
    # A stated risk is an honest result, so it is passed on as a warning.
    found['verdict'] += [('warn', f'Stated risk: {text}', None)
                         for text in (*expected['violations'], *expected['warnings'])]
    for name, message in (('structure', 'The result is complete and belongs to its inputs.'),
                          ('figures', 'The figures agree with the inputs.'),
                          ('verdict', 'The verdict and the advice agree with the inputs.')):
        findings.add(name, found[name], message)
    for advice in expected['recommendations']:
        findings.advise(advice)


def audit_sweep_plan(inputs, result):
    """audit_sweep_plan(inputs: dict, result: dict) -> dict: check a result of this module against its inputs.

    ``inputs`` is {``function``: the name of the function that made the result, ``payload``: what was given to it},
    and ``result`` is what it returned. The whole result is worked out again. A field that is missing, unknown or
    different fails, and so does anything that says that something was applied. A boolean never counts as a number.
    The hard ceilings are checked once more from the payload alone.

    ``ok`` says that the result is genuine, **not** that the plan is safe: an honest result that reports a level above
    the ceiling is ``ok`` with warnings. ``recomputed_ok`` and ``recomputed_status`` are those of the plan itself, or
    None if they could not be worked out.

    This never raises: what cannot be read is an error, and the checks that could not be made are ``skipped``.
    ``errors`` and ``violations`` have the same content; the latter is the name in the other reports.
    """
    findings = _Findings()
    facts = {'audited_function': None, 'recomputed_ok': None, 'recomputed_status': None}
    try:
        _audit(inputs, result, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, SweepAdvisorError)
                  else f'the result could not be read completely ({type(error).__name__})')
        done = {check['name'] for check in findings.checks}
        if 'structure' in done:             # a check broke off halfway; start again with the reason alone
            findings, done = _Findings(), set()
        findings.add('structure', [('fail', reason, _REDO)], '')
        for name in AUDIT_CHECKS[1:]:
            if name not in done:
                findings.skip(name, 'The result could not be evaluated.')
    findings.checks.sort(key=lambda check: AUDIT_CHECKS.index(check['name']))
    return _report('audit', findings, errors=list(findings.violations), **facts)
