"""Outdoor patio and driveway speaker, 70 V / 100 V line and weatherproofing advisor (stdlib only).

``plan_outdoor_coverage(spec)`` works out the level at the far edge of an outdoor area, the drop from front to back and
how far away the sound still reaches the limit of the neighbours.
``plan_70v_distributed_line(spec)`` checks the amplifier load, the cable loss and the high-pass of a 70 V or 100 V line.
``evaluate_weatherproofing(spec)`` compares an IP rating and the wiring with the place a speaker hangs in.
``audit_outdoor_zone_plan(spec)`` runs these three on one whole plan and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Coverage, in the free field, so with 20 log10(distance) and without any gain of a room:

* Near distance = hypot(max(1 m, 0.2 * depth), mount height - ear height), and far distance = hypot(depth, mount
  height - ear height). Corners are further away than that.
* Front-to-back drop = 20 log10(far / near). Above 8 dB warns.
* Peak level at a distance = sensitivity + 10 log10(power) - 20 log10(distance), and average level = peak - crest.
* Required power per speaker is the one for target + crest at the far distance. Each speaker has to reach the target
  alone; what its neighbours add is not counted.
* Headroom = maximum peak level at the far distance - (target + crest). That equals the maximum average level - the
  target, so there is one check for both: below 0 dB fails.
* Quiet distance = 10^((average level of one speaker at 1 m + 10 log10(speaker count) - neighbour limit) / 20). It is
  for full power, takes all speakers as one source with incoherent signals, and leaves out walls, fences, ground, air
  and wind. It compares dB with dBA, which overstates bass. It is only reported.
* A target less than 10 dB above the ambient noise warns.
* Width per speaker = width / speaker count. More than twice the depth is only advised against, since a speaker that
  radiates 90 degrees does not cover that.
* On a 70 V or 100 V line a speaker gets no more than its tap: give the tap as ``speaker_max_watts``.

Distributed line:

* Load = the sum of the taps, and utilization = 100 * load / amplifier rating. Above 100 % fails and above 80 % warns,
  which keeps 20 % in reserve.
* Line impedance = line voltage^2 / load.
* Loop resistance = 2 * cable length * resistance of the copper at 20 C, with all speakers at the far end, which is
  the worst case.
* Loss = 10 log10((line + loop) / line), and as a share 100 * loop / (line + loop). This is the part of the amplifier
  power that heats the cable. Above 1 dB warns and above 2.5 dB fails.
* The level at the speakers drops by 20 log10((line + loop) / line), twice as many dB, because the cable also lowers
  the power that is drawn. ``level_drop_db`` reports it, and it is not judged.
* A high-pass is mandatory, because bass saturates the step-down transformers, and a saturated one is nearly a short
  circuit. None or below 40 Hz fails, below 50 Hz warns, and 50 to 70 Hz is recommended.

Weatherproofing:

* Smallest IP rating: ``covered_eave`` IP44, ``open_patio`` IP55, ``full_rain_sun`` IP65, ``coastal_salt`` IP66. The
  digits for dust and water are compared one by one, and one that is too small fails.
* A water digit of 7 or more is a test under water or with steam and does not include the one with water jets (5 and
  6). It passes with the advice to look for a double rating such as IP66/IP67.
* ``coastal_salt`` always warns, since an IP rating says nothing about corrosion.
* A missing drip loop warns, and fails for ``full_rain_sun`` and ``coastal_salt``.
* Direct sun warns: jackets and enclosures have to be UV-rated.
* Below -20 C or above 50 C warns.
* Wire that is not for direct burial is only advised about, because it is not known if a run goes underground.

Limits, all inclusive:

* Coverage: ``area_depth_m`` 1 to 100, ``area_width_m`` 1 to 200, ``speaker_count`` 1 to 100 (a whole number),
  ``mount_height_m`` 0.1 to 15, ``ear_height_m`` 0.1 to 10, ``speaker_sensitivity_db_1w_1m`` 60 to 120,
  ``speaker_max_watts`` 0.1 to 5000, ``target_spl_db`` 40 to 120, ``crest_factor_db`` 0 to 30,
  ``ambient_noise_dba`` 20 to 110, ``neighbor_limit_dba`` 20 to 100.
* Line: ``tap_watts_list`` 1 to 100 taps of 0.1 to 1000 W, ``amp_rated_watts`` 1 to 20000, ``cable_length_m`` 0.1 to
  2000, ``wire_awg`` 10 to 22 (a whole number), ``hpf_hz`` 1 to 1000. ``line_voltage`` is 70.7 or 100.
* Weather: ``min_ambient_c`` -60 to 60, ``max_ambient_c`` -60 to 80.

Computed values are judged as reported, rounded to 6 decimals, so that a rounding error of the arithmetic does not
decide.

What it cannot know: the weather, the real coverage pattern and dispersion of a speaker, reflections from walls, the
slope of a high-pass, how well a housing was closed, and the local noise ordinance and electrical code.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are taken
as stated.
"""
import json
import math

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed.
COVERAGE_LIMITS = {
    'area_depth_m': (1.0, 100.0), 'area_width_m': (1.0, 200.0), 'speaker_count': (1, 100),
    'mount_height_m': (0.1, 15.0), 'ear_height_m': (0.1, 10.0), 'speaker_sensitivity_db_1w_1m': (60.0, 120.0),
    'speaker_max_watts': (0.1, 5000.0), 'target_spl_db': (40.0, 120.0), 'crest_factor_db': (0.0, 30.0),
    'ambient_noise_dba': (20.0, 110.0), 'neighbor_limit_dba': (20.0, 100.0)}
LINE_LIMITS = {
    'tap_watts_list': (0.1, 1000.0), 'amp_rated_watts': (1.0, 20000.0), 'cable_length_m': (0.1, 2000.0),
    'wire_awg': (10, 22), 'hpf_hz': (1.0, 1000.0)}
WEATHER_LIMITS = {'min_ambient_c': (-60.0, 60.0), 'max_ambient_c': (-60.0, 80.0)}

# Coverage.
DEFAULT_MOUNT_HEIGHT_M, DEFAULT_EAR_HEIGHT_M = 2.6, 1.5
DEFAULT_SENSITIVITY_DB, DEFAULT_MAX_WATTS = 88.0, 80.0
DEFAULT_TARGET_SPL_DB, DEFAULT_CREST_DB = 78.0, 12.0
DEFAULT_AMBIENT_DBA, DEFAULT_NEIGHBOR_LIMIT_DBA = 50.0, 55.0
MIN_NEAR_M, NEAR_SHARE = 1.0, 0.2
MAX_DROPOFF_DB = 8.0
MIN_HEADROOM_DB = 0.0
MIN_ABOVE_AMBIENT_DB = 10.0
MAX_WIDTH_PER_DEPTH = 2.0

# Distributed line.
LINE_VOLTAGES = (70.7, 100.0)
DEFAULT_WIRE_AWG = 14
MAX_TAPS = 100
COPPER_OHM_PER_KM = {10: 3.277, 11: 4.132, 12: 5.211, 13: 6.571, 14: 8.286, 15: 10.45, 16: 13.17, 17: 16.61, 18: 20.95,
                     19: 26.42, 20: 33.31, 21: 42.00, 22: 52.96}
MAX_UTILIZATION_PCT, TARGET_UTILIZATION_PCT = 100.0, 80.0
TARGET_LOSS_DB, MAX_LOSS_DB = 1.0, 2.5
MIN_HPF_HZ, TARGET_HPF_HZ, UPPER_HPF_HZ = 40.0, 50.0, 70.0

# Weatherproofing.
MIN_IP = {'covered_eave': (4, 4), 'open_patio': (5, 5), 'full_rain_sun': (6, 5), 'coastal_salt': (6, 6)}
EXPOSURE_TIERS = tuple(MIN_IP)
EXPOSED_TIERS = ('full_rain_sun', 'coastal_salt')
MAX_DUST_DIGIT, IMMERSION_DIGIT = 6, 7
DEFAULT_MIN_AMBIENT_C, DEFAULT_MAX_AMBIENT_C = -5.0, 40.0
COLD_C, HOT_C = -20.0, 50.0

MAX_DEPTH, MAX_KEY, MAX_INT_BITS, MAX_TEXT = 12, 64, 64, 10000
MAX_INPUT_NODES, MAX_BYTES = 1000, 1024 * 1024
MAX_LISTED = 5                              # unknown fields of an audit

AUDIT_CHECKS = ('structure', 'coverage', 'distributed_line', 'weatherproofing')
SAFETY_NOTE = ('Read-only: nothing was changed. This judges stated values and is no measurement. A 70 V or 100 V line '
               'can give a shock: switch the amplifier off and unplug it before you touch the wiring, and follow the '
               'local electrical code. Use a mains outlet with a ground-fault breaker outdoors, secure a speaker '
               'overhead with a safety cable, and check the local noise rules before you play.')


class OutdoorZoneAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of an OutdoorZoneAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _walk(root, name):
    """Refuses what is too large, too deep, endless or not plain JSON."""
    seen, stack = 0, [(name, root, 1)]
    while stack:
        path, value, depth = stack.pop()
        seen += 1
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise OutdoorZoneAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if seen + len(stack) + len(value) > MAX_INPUT_NODES:
                raise OutdoorZoneAdvisorError(f'{name}: has more than {MAX_INPUT_NODES} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise OutdoorZoneAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise OutdoorZoneAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise OutdoorZoneAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise OutdoorZoneAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise OutdoorZoneAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise OutdoorZoneAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise OutdoorZoneAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _integer(value, field, limits):
    """A whole number; a bool and a float such as 2.0 are refused."""
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise OutdoorZoneAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise OutdoorZoneAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    _walk(value, field)
    if type(value) is not dict:
        raise OutdoorZoneAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise OutdoorZoneAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                          'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field='spec'):
    if name not in given:
        raise OutdoorZoneAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _required_number(given, name, limits, unit=''):
    return _number(_required(given, name), f'spec.{name}', limits[name], unit)


def _optional_number(given, name, default, limits, unit=''):
    """The number, the default, or None if there is neither."""
    value = given.get(name, default)
    return None if value is None else _number(value, f'spec.{name}', limits[name], unit)


def _optional_flag(given, name, default):
    value = given.get(name, default)
    if type(value) is not bool:
        raise OutdoorZoneAdvisorError(f'spec.{name}: must be true or false')
    return value


# ---- numbers and reports -------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _cut(value, up=False):
    """The number for a message, cut and not rounded: 17.999 must not read as 18.00, nor with ``up`` -0.999 as -1.00."""
    scaled = _tidy(value * 100)             # 1.15 * 100 is just below 115
    return f'{(math.ceil(scaled) if up else math.floor(scaled)) / 100 + 0.0:.2f}'


def _db(ratio):
    return 20 * math.log10(ratio)


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.issues, self.recommendations = [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            self.issues.append({'check': name, 'severity': level, 'message': text, 'recommendation': advice})
            self.advise(advice)

    def judge(self, name, level, message, advice=None):
        """One check with one message, whatever its status is."""
        self.add(name, [] if level == 'pass' else [(level, message, advice)], message)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def texts(self, level):
        return [issue['message'] for issue in self.issues if issue['severity'] == level]

    def status(self):
        return 'fail' if self.texts('fail') else 'warn' if self.issues else 'pass'


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, 'verdict': status, **parts,
            'checks': findings.checks, 'issues': findings.issues, 'recommendations': findings.recommendations,
            'warnings': findings.texts('warn'), 'violations': findings.texts('fail'), 'safety_note': SAFETY_NOTE}


# ---- coverage ------------------------------------------------------------------------------------
_COVERAGE_FIELDS = tuple(COVERAGE_LIMITS)


def _coverage_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given, limits = _object(spec, 'spec', _COVERAGE_FIELDS), COVERAGE_LIMITS
    return {
        'area_depth_m': _required_number(given, 'area_depth_m', limits, ' m'),
        'area_width_m': _required_number(given, 'area_width_m', limits, ' m'),
        'speaker_count': _integer(_required(given, 'speaker_count'), 'spec.speaker_count', limits['speaker_count']),
        'mount_height_m': _optional_number(given, 'mount_height_m', DEFAULT_MOUNT_HEIGHT_M, limits, ' m'),
        'ear_height_m': _optional_number(given, 'ear_height_m', DEFAULT_EAR_HEIGHT_M, limits, ' m'),
        'speaker_sensitivity_db_1w_1m': _optional_number(given, 'speaker_sensitivity_db_1w_1m',
                                                         DEFAULT_SENSITIVITY_DB, limits, ' dB'),
        'speaker_max_watts': _optional_number(given, 'speaker_max_watts', DEFAULT_MAX_WATTS, limits, ' W'),
        'target_spl_db': _optional_number(given, 'target_spl_db', DEFAULT_TARGET_SPL_DB, limits, ' dB'),
        'crest_factor_db': _optional_number(given, 'crest_factor_db', DEFAULT_CREST_DB, limits, ' dB'),
        'ambient_noise_dba': _optional_number(given, 'ambient_noise_dba', DEFAULT_AMBIENT_DBA, limits, ' dBA'),
        'neighbor_limit_dba': _optional_number(given, 'neighbor_limit_dba', DEFAULT_NEIGHBOR_LIMIT_DBA, limits,
                                               ' dBA')}


def _judge_dropoff(findings, dropoff, depth, near_floor, ear):
    message = f'The level drops by {_cut(dropoff, up=True)} dB from the front to the back of the area'
    if dropoff <= MAX_DROPOFF_DB:
        findings.judge('front_to_back', 'pass', message + '.')
        return
    advice = 'Split the depth into two zones or rows of speakers, each playing at a lower level.'
    # The height above the ears at which far / near is just the allowed ratio.
    ratio = 10 ** (MAX_DROPOFF_DB / 10)
    height = ear + math.sqrt((depth ** 2 - ratio * near_floor ** 2) / (ratio - 1))
    if height <= COVERAGE_LIMITS['mount_height_m'][1]:
        advice += (f' Mounting the speakers higher evens the level out too: {_cut(height, up=True)} m or more would '
                   'do, if the structure allows that and the far edge still gets enough level.')
    findings.judge('front_to_back', 'warn', f'{message}; at most {MAX_DROPOFF_DB:g} dB is recommended. It is too loud '
                   'near the speakers or too quiet at the back.', advice)


def _judge_level(findings, headroom, average, target, power):
    message = f'One speaker reaches an average of {_cut(average)} dB at the far edge'
    if headroom < MIN_HEADROOM_DB:
        findings.judge('target_level', 'fail', f'{message}, less than the target of {target:.10g} dB: it is '
                       f'{_cut(-headroom, up=True)} dB short.',
                       f'The target needs {_cut(power, up=True)} W per speaker. Use speakers that take this power or '
                       'are more sensitive, put them closer to the listeners, or lower the target.')
    else:
        findings.judge('target_level', 'pass', f'{message}, and {_cut(headroom)} dB of headroom above the target peak '
                                               'is left.')


def plan_outdoor_coverage(spec):
    """plan_outdoor_coverage(spec: dict) -> dict: level, front-to-back drop and reach of outdoor speakers.

    Required are ``area_depth_m``, away from the speakers, ``area_width_m`` and ``speaker_count``.

    Optional are ``mount_height_m`` (2.6), ``ear_height_m`` (1.5), ``speaker_sensitivity_db_1w_1m`` (88),
    ``speaker_max_watts`` (80), ``target_spl_db`` (78; the average level at the far edge), ``crest_factor_db`` (12),
    ``ambient_noise_dba`` (50) and ``neighbor_limit_dba`` (55).

    Only a target that one speaker cannot reach at the far edge fails. ``d_quiet_m`` is where all speakers at full
    power have dropped to the limit of the neighbours. It is an estimate and is not judged.
    """
    inputs, findings = _coverage_inputs(spec), _Findings()
    depth, width, count, mount, ear, sensitivity, watts, target, crest, ambient, limit = inputs.values()
    near_floor = max(MIN_NEAR_M, depth * NEAR_SHARE)
    near, far = math.hypot(near_floor, mount - ear), math.hypot(depth, mount - ear)
    dropoff = _tidy(_db(far / near))
    peak_1m = sensitivity + 10 * math.log10(watts)
    peak = peak_1m - _db(far)
    average, headroom = _tidy(peak - crest), _tidy(peak - (target + crest))
    power = _tidy(10 ** ((target + crest - sensitivity + _db(far)) / 10))
    source = peak_1m - crest + 10 * math.log10(count)
    quiet = _tidy(10 ** ((source - limit) / 20))
    above_ambient = _tidy(target - ambient)
    width_each = _tidy(width / count)

    _judge_dropoff(findings, dropoff, depth, near_floor, ear)
    _judge_level(findings, headroom, average, target, power)
    message = f'The target is {_cut(above_ambient)} dB above the ambient noise'
    if above_ambient < MIN_ABOVE_AMBIENT_DB:
        findings.judge('ambient_noise', 'warn', f'{message}; at least {MIN_ABOVE_AMBIENT_DB:g} dB is recommended, or '
                       'the noise covers quiet parts of the music.',
                       'Move the speakers closer to the listeners and raise the target there, or play when it is '
                       'quieter. More level also reaches the neighbours.')
    else:
        findings.judge('ambient_noise', 'pass', message + '.')
    findings.advise(f'At full power the sound drops to {limit:.10g} dBA only about {_cut(quiet, up=True)} m away, by '
                    'estimate. If a neighbour is closer, limit the level, aim the speakers away from the property '
                    'line, and measure there.')
    if width_each > _tidy(MAX_WIDTH_PER_DEPTH * depth):
        findings.advise(f'Each speaker has to cover a width of {_cut(width_each, up=True)} m, more than twice the '
                        'depth. Use more speakers next to each other, and check their coverage pattern.')
    return _report(
        'outdoor_coverage', findings, d_near_m=_tidy(near), d_far_m=_tidy(far), dropoff_db=dropoff,
        near_max_avg_spl_db=_tidy(peak_1m - _db(near) - crest), max_peak_spl_db=_tidy(peak), max_avg_spl_db=average,
        headroom_db=headroom, required_watts_per_speaker=power, source_avg_spl_1m_db=_tidy(source), d_quiet_m=quiet,
        above_ambient_db=above_ambient, width_per_speaker_m=width_each, inputs=inputs)


# ---- distributed line ----------------------------------------------------------------------------
_LINE_FIELDS = ('line_voltage', 'tap_watts_list', 'amp_rated_watts', 'cable_length_m', 'wire_awg', 'hpf_hz')


def _line_voltage(value):
    if type(value) not in (int, float) or value not in LINE_VOLTAGES:
        raise OutdoorZoneAdvisorError('spec.line_voltage: must be 70.7 or 100 V')
    return float(value)


def _taps(value):
    field = 'spec.tap_watts_list'
    if type(value) not in (list, tuple) or not 1 <= len(value) <= MAX_TAPS:
        raise OutdoorZoneAdvisorError(f'{field}: must be a list of 1 to {MAX_TAPS} numbers')
    return [_number(item, f'{field}[{index}]', LINE_LIMITS['tap_watts_list'], ' W')
            for index, item in enumerate(value)]


def _line_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given = _object(spec, 'spec', _LINE_FIELDS)
    return {
        'line_voltage': _line_voltage(given.get('line_voltage', LINE_VOLTAGES[0])),
        'tap_watts_list': _taps(_required(given, 'tap_watts_list')),
        'amp_rated_watts': _required_number(given, 'amp_rated_watts', LINE_LIMITS, ' W'),
        'cable_length_m': _required_number(given, 'cable_length_m', LINE_LIMITS, ' m'),
        'wire_awg': _integer(given.get('wire_awg', DEFAULT_WIRE_AWG), 'spec.wire_awg', LINE_LIMITS['wire_awg']),
        'hpf_hz': _optional_number(given, 'hpf_hz', None, LINE_LIMITS, ' Hz')}


def _loop_ohm(length, awg):
    return 2 * length * COPPER_OHM_PER_KM[awg] / 1000


def _loss_db(line, loop):
    return _tidy(10 * math.log10((line + loop) / line))


def _judge_load(findings, total, utilization, rated, needed):
    message = f'The taps add up to {total:.10g} W, {_cut(utilization, up=True)} % of the {rated:.10g} W amplifier'
    advice = (f'Use an amplifier of at least {_cut(needed, up=True)} W on this line, or lower the taps. Read the tap '
              'of every speaker for the voltage of this line: a 70 V tap takes twice the power on 100 V.')
    if utilization > MAX_UTILIZATION_PCT:
        findings.judge('amp_load', 'fail', f'{message}: the amplifier is overloaded.', advice)
    elif utilization > TARGET_UTILIZATION_PCT:
        findings.judge('amp_load', 'warn', f'{message}; at most {TARGET_UTILIZATION_PCT:g} % is recommended, to keep '
                       '20 % in reserve.', advice)
    else:
        findings.judge('amp_load', 'pass', message + '.')


def _judge_loss(findings, loss, line, length, awg):
    message = f'The cable loses {_cut(loss, up=True)} dB'
    if loss <= TARGET_LOSS_DB:
        findings.judge('cable_loss', 'pass', message + '.')
        return
    fit = [size for size in COPPER_OHM_PER_KM if _loss_db(line, _loop_ohm(length, size)) <= TARGET_LOSS_DB]
    advice = (f'Use a cable of AWG {max(fit)} or thicker (a smaller number).' if fit else
              f'Even AWG {min(COPPER_OHM_PER_KM)} is too thin for this run: split it, or lower the taps.')
    if loss > MAX_LOSS_DB:
        level, message = 'fail', f'{message} on AWG {awg}, more than the maximum of {MAX_LOSS_DB:g} dB.'
    else:
        level, message = 'warn', f'{message} on AWG {awg}; at most {TARGET_LOSS_DB:g} dB is recommended.'
    findings.judge('cable_loss', level, message, f'{advice} A shorter run, and a 100 V system with the same tap '
                                                 'wattages, lose less too.')


def _judge_high_pass(findings, hpf):
    why = 'Bass saturates the step-down transformers of the speakers, which can trip the amplifier.'
    if hpf is None:
        level, message = 'fail', f'No high-pass is stated. {why}'
    elif hpf < MIN_HPF_HZ:
        level, message = 'fail', f'The high-pass at {_cut(hpf)} Hz is below the minimum of {MIN_HPF_HZ:g} Hz. {why}'
    elif hpf < TARGET_HPF_HZ:
        level, message = 'warn', (f'The high-pass at {_cut(hpf)} Hz is low; at least {TARGET_HPF_HZ:g} Hz is '
                                  f'recommended. {why}')
    else:
        level, message = 'pass', f'The high-pass at {_cut(hpf)} Hz keeps bass out of the transformers.'
    findings.judge('high_pass', level, message,
                   f'Set a high-pass of {TARGET_HPF_HZ:g} to {UPPER_HPF_HZ:g} Hz in the amplifier or the DSP before '
                   'this line, so that bass does not saturate the transformers.')


def plan_70v_distributed_line(spec):
    """plan_70v_distributed_line(spec: dict) -> dict: amplifier load, cable loss and high-pass of a 70 V / 100 V line.

    Required are ``tap_watts_list``, the tap of every speaker on the line in W, ``amp_rated_watts``, the rating of the
    amplifier channel at this voltage, and ``cable_length_m``, one way.

    Optional are ``line_voltage`` (70.7, or 100), ``wire_awg`` (14) and ``hpf_hz``. No ``hpf_hz`` stands for no
    high-pass, and that fails.

    It also fails if the taps add up to more than the amplifier gives or if the loss is above 2.5 dB. ``loss_db`` is
    the power lost in the cable, and ``level_drop_db`` how much quieter the speakers get.
    """
    inputs, findings = _line_inputs(spec), _Findings()
    voltage, taps, rated, length, awg, hpf = inputs.values()
    total = math.fsum(taps)
    utilization, needed = _tidy(100 * total / rated), _tidy(100 * total / TARGET_UTILIZATION_PCT)
    line, loop = voltage ** 2 / total, _loop_ohm(length, awg)
    loss = _loss_db(line, loop)

    _judge_load(findings, total, utilization, rated, needed)
    _judge_loss(findings, loss, line, length, awg)
    _judge_high_pass(findings, hpf)
    return _report(
        'distributed_line', findings, speaker_count=len(taps), total_tap_watts=_tidy(total),
        amp_utilization_pct=utilization, recommended_amp_watts=needed, line_impedance_ohm=_tidy(line),
        loop_resistance_ohm=_tidy(loop), loss_db=loss, loss_pct=_tidy(100 * loop / (line + loop)),
        level_drop_db=_tidy(_db((line + loop) / line)), inputs=inputs)


# ---- weatherproofing -----------------------------------------------------------------------------
_WEATHER_FIELDS = ('ip_rating', 'exposure_tier', 'min_ambient_c', 'max_ambient_c', 'uv_direct_sun', 'has_drip_loop',
                   'direct_burial_wire')


def _ip_rating(value):
    """``IP`` and two digits, in capitals. Only ASCII, because other letters turn into an I as a capital as well."""
    text = value.upper() if type(value) is str and value.isascii() else ''
    if len(text) != 4 or text[:2] != 'IP' or not text[2:].isdigit() or int(text[2]) > MAX_DUST_DIGIT:
        raise OutdoorZoneAdvisorError('spec.ip_rating: must be IP and two digits, such as IP65, with the first from 0 '
                                      f'to {MAX_DUST_DIGIT}; write 0 for an X')
    return text


def _weather_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given = _object(spec, 'spec', _WEATHER_FIELDS)
    inputs = {
        'ip_rating': _ip_rating(_required(given, 'ip_rating')),
        'exposure_tier': _choice(_required(given, 'exposure_tier'), 'spec.exposure_tier', EXPOSURE_TIERS),
        'min_ambient_c': _optional_number(given, 'min_ambient_c', DEFAULT_MIN_AMBIENT_C, WEATHER_LIMITS, ' C'),
        'max_ambient_c': _optional_number(given, 'max_ambient_c', DEFAULT_MAX_AMBIENT_C, WEATHER_LIMITS, ' C'),
        'uv_direct_sun': _optional_flag(given, 'uv_direct_sun', True),
        'has_drip_loop': _optional_flag(given, 'has_drip_loop', True),
        'direct_burial_wire': _optional_flag(given, 'direct_burial_wire', False)}
    if inputs['min_ambient_c'] > inputs['max_ambient_c']:
        raise OutdoorZoneAdvisorError(f"spec.min_ambient_c: {inputs['min_ambient_c']:.10g} C must not be above "
                                      f"max_ambient_c, {inputs['max_ambient_c']:.10g} C")
    return inputs


def _judge_digit(findings, name, what, digit, least, tier):
    message = f'The {what} digit {digit} of the IP rating'
    if digit < least:
        findings.judge(name, 'fail', f'{message} is below the {least} that {tier} needs.',
                       f'Use a speaker rated IP{MIN_IP[tier][0]}{MIN_IP[tier][1]} or better, or move it to a more '
                       'sheltered place.')
    else:
        findings.judge(name, 'pass', f'{message} is enough for {tier}, which needs {least}.')


def _judge_temperature(findings, low, high):
    found = []
    if low < COLD_C:
        found.append(('warn', f'It gets as cold as {_cut(low)} C, below {COLD_C:g} C, where surrounds, seals and cable '
                      'jackets turn stiff and crack.',
                      'Check the lowest temperature the speaker and the cable are rated for, do not bend cold cable, '
                      'and start at a low level in the cold.'))
    if high > HOT_C:
        found.append(('warn', f'It gets as hot as {_cut(high, up=True)} C, above {HOT_C:g} C, where voice coils, '
                      'glue and amplifiers have less reserve.',
                      'Check the highest temperature the speaker is rated for, shade it, and keep amplifiers in a '
                      'ventilated place.'))
    findings.add('temperature', found, f'{low:.10g} to {high:.10g} C is within the usual range.')


def evaluate_weatherproofing(spec):
    """evaluate_weatherproofing(spec: dict) -> dict: IP rating, drip loop, sun and temperature of an outdoor speaker.

    Required are ``ip_rating``, ``IP`` and two digits in any case, and ``exposure_tier``: ``covered_eave``,
    ``open_patio``, ``full_rain_sun`` or ``coastal_salt``.

    Optional are ``min_ambient_c`` (-5), ``max_ambient_c`` (40), ``uv_direct_sun`` (true), ``has_drip_loop`` (true) and
    ``direct_burial_wire`` (false).

    It fails if a digit is too small for the tier, and if a drip loop is missing in ``full_rain_sun`` or
    ``coastal_salt``. ``required_ip`` is the smallest rating of the tier.
    """
    inputs, findings = _weather_inputs(spec), _Findings()
    rating, tier, low, high, sun, drip_loop, burial = inputs.values()
    dust, water = int(rating[2]), int(rating[3])
    least_dust, least_water = MIN_IP[tier]

    _judge_digit(findings, 'dust_rating', 'dust', dust, least_dust, tier)
    _judge_digit(findings, 'water_rating', 'water', water, least_water, tier)
    if water >= IMMERSION_DIGIT and tier != 'covered_eave':
        findings.advise(f'A water digit of {water} does not include the test with water jets. Look for a double rating '
                        'such as IP66/IP67 if rain or a hose hits the speaker.')
    if tier == 'coastal_salt':
        findings.judge('corrosion', 'warn', 'Salt air corrodes brackets, screws and terminals, whatever the IP rating '
                       'is.', 'Use marine-grade (316) stainless steel hardware and sealed or gel-filled connectors, '
                       'rinse the salt off, and inspect the mounts every year.')
    else:
        findings.judge('corrosion', 'pass', 'No salt air is stated.')
    if drip_loop:
        findings.judge('drip_loop', 'pass', 'The cable has a drip loop.')
    else:
        findings.judge('drip_loop', 'fail' if tier in EXPOSED_TIERS else 'warn',
                       'The cable has no drip loop, so water runs along it into the speaker or the wall.',
                       'Let the cable hang in a loop below the terminals and below the hole in the wall, and seal the '
                       'hole.')
    if sun:
        findings.judge('uv_exposure', 'warn', 'Direct sun makes jackets and enclosures without a UV rating brittle.',
                       'Use cable with a UV-rated (sunlight-resistant) jacket and an enclosure that is UV-rated, or '
                       'run the cable in conduit.')
    else:
        findings.judge('uv_exposure', 'pass', 'No direct sun is stated.')
    _judge_temperature(findings, low, high)
    if burial:
        findings.judge('underground_wire', 'pass', 'The wire is rated for direct burial.')
    else:
        findings.judge('underground_wire', 'pass', 'The wire is not stated to be for direct burial, which only matters '
                                                   'underground.')
        findings.advise('For every run underground, use wire that is rated for direct burial, or a conduit with wire '
                        'for wet locations.')
    return _report('weatherproofing', findings, required_ip=f'IP{least_dust}{least_water}', dust_digit=dust,
                   water_digit=water, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_SECTIONS = {'coverage': plan_outdoor_coverage, 'distributed_line': plan_70v_distributed_line,
             'weatherproofing': evaluate_weatherproofing}
_FIX_INPUTS = 'Correct the inputs and run the audit again; do not rely on this plan until then.'


def _reason(error):
    """What to say about an exception. An unexpected one may hold anything, so only its type is named."""
    return (error.message if isinstance(error, OutdoorZoneAdvisorError)
            else f'could not be evaluated ({type(error).__name__})')


def _audit_top(spec, findings):
    """The given sections. What is wrong with the top level is reported, and the rest is still judged."""
    if type(spec) is not dict:
        raise OutdoorZoneAdvisorError('the plan: must be an object')
    troubles = []
    unknown = [key for key in spec if type(key) is not str or key not in _SECTIONS]
    for key in unknown[:MAX_LISTED]:
        name = key[:40] if type(key) is str and key.isprintable() else 'a field name that is no short text'
        troubles.append(f"{name}: unknown field; allowed: {', '.join(_SECTIONS)}")
    if len(unknown) > MAX_LISTED:
        troubles.append(f'{len(unknown) - MAX_LISTED} more unknown fields')
    given = {name: spec[name] for name in _SECTIONS if spec.get(name) is not None}
    if not given:
        troubles.append(f"the plan: needs at least one of {', '.join(_SECTIONS)}")
    findings.add('structure', [('fail', text, _FIX_INPUTS) for text in troubles], 'The plan can be read.')
    return given


def _audit_section(name, section, findings):
    """The report of one section, or None if it is refused."""
    try:
        report = _SECTIONS[name](section)
        found = [(issue['severity'], f"{name}.{issue['check']}: {issue['message']}", issue['recommendation'])
                 for issue in report['issues']]
    except Exception as error:
        findings.add(name, [('fail', f'{name}: the section is refused: {_reason(error)}', _FIX_INPUTS)], '')
        return None
    findings.add(name, found, f'The {name} section passes.')
    return report


def _audit(spec, findings, sections):
    given = _audit_top(spec, findings)
    for name in _SECTIONS:
        if name in given:
            sections[name] = _audit_section(name, given[name], findings)
        else:
            findings.skip(name, 'This section is not given.')
    for report in sections.values():
        for advice in report['recommendations'] if report else ():
            findings.advise(advice)


def audit_outdoor_zone_plan(spec):
    """audit_outdoor_zone_plan(spec: dict) -> dict: judge a whole outdoor zone plan; never raises.

    ``spec`` is {``coverage``: a spec for plan_outdoor_coverage, ``distributed_line``: one for
    plan_70v_distributed_line, ``weatherproofing``: one for evaluate_weatherproofing}. At least one is required.

    It fails if a section fails, and if a section or the plan itself is refused.

    ``sections`` holds the reports of the sections, or None for one that is not given or refused. ``issues`` lists
    every trouble with its severity and advice. The advice for failures comes first in ``recommendations``.
    """
    findings, sections = _Findings(), dict.fromkeys(_SECTIONS)
    try:
        _audit(spec, findings, sections)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        findings, sections = _Findings(), dict.fromkeys(_SECTIONS)
        findings.add('structure', [('fail', f'The plan is refused: {_reason(error)}', _FIX_INPUTS)], '')
        for name in AUDIT_CHECKS[1:]:
            findings.skip(name, 'Not checked, because the plan could not be read.')
    urgent = [issue['recommendation'] for issue in findings.issues if issue['severity'] == 'fail']
    findings.recommendations = list(dict.fromkeys(
        advice for advice in (*urgent, *findings.recommendations) if advice))
    return _report('outdoor_zone_audit', findings, sections=sections)
