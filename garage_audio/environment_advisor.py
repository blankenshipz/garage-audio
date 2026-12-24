"""Garage climate, sound drift and hardware endurance advisor (stdlib only).

``compute_air_acoustics`` says how temperature and humidity move the speed of sound, room modes, port tuning and treble
absorption, ``evaluate_environment`` whether the equipment may be switched on and how far to hold it back, and
``compare_seasons`` what changes between two climates. ``audit_environment_plan`` checks a result of these three against
its own inputs and never raises.

Every function takes one dict. ``None`` stands for a value that is not known, and an unknown field is refused. What is
not known never counts as safe: an unknown IP rating is an unsealed device.

The models:

* Water vapour: the saturation pressure and the molar concentration h (in %) of ISO 9613-1.
* Speed of sound: c = 331.3 * sqrt(1 + T / 273.15) * (1 + 0.0016 * h), T in degrees C.
* Density: an ideal gas of dry air and water vapour.
* Absorption: the pure-tone coefficient of ISO 9613-1, stated for -20 to 50 degrees C.
* Room modes (c / 2L) and the tuning of a port (Helmholtz) both follow c. The tuning of a sealed cabinet or a passive
  radiator does not: the stiffness of the air depends on its pressure, not on its temperature.
* Dew point: Magnus-Tetens over water with 17.62 and 243.12 degrees C.
* Frost point: the same over ice, with 22.46 and 272.62 degrees C. Below 0 degrees C frost forms on a surface that is
  still above the dew point, so there the higher of the two is the limit for condensation.

The trims for cold and heat and the warm-up time are cautious rules of thumb, not data of a manufacturer; the data
sheet of the equipment always comes first. A trim is a cut or 0, never a boost.

Read-only: nothing here plays sound, reads a device or applies a setting.
"""
import math
import re

SCHEMA_VERSION = 1

# Limits of the input values.
TEMPERATURE_C, HUMIDITY_PCT, PRESSURE_KPA = (-60.0, 80.0), (0.0, 100.0), (30.0, 110.0)
DISTANCE_M, CLEARANCE_CM, DUTY_HOURS = (0.0, 1000.0), (0.0, 1000.0), (0.0, 24.0)
AMP_MAX_AMBIENT_C, AMP_MIN_OPERATING_C = (25.0, 80.0), (-60.0, 60.0)
FREQUENCY_HZ, MAX_MODES = (1.0, 20_000.0), 32

DEFAULT_TEMPERATURE_C, DEFAULT_HUMIDITY_PCT = 20.0, 50.0
DEFAULT_PRESSURE_KPA, DEFAULT_DISTANCE_M = 101.325, 3.0
DEFAULT_AMP_MAX_C, DEFAULT_AMP_MIN_C = 40.0, -10.0
AMP_TOPOLOGIES = ('class_ab', 'class_d', 'class_a', 'class_h')
ENCLOSURE_TYPES = ('sealed', 'ported', 'passive_radiator', 'open_baffle')
# Cut in dB per degree below COLD_C. An unknown surround counts as rubber.
SURROUNDS = {'rubber': 0.5, 'butyl': 0.5, 'santoprene': 0.5, 'cloth': 0.35, 'foam': 0.25}
DUST_CLASSES = ('clean', 'woodshop', 'metalshop', 'auto_bay')

# ISO 9613-1.
T_ZERO_C, T0, T01, PR_KPA = 273.15, 293.15, 273.16, 101.325
BANDS_HZ = (1000, 2000, 4000, 8000, 16000)
ISO_TEMPERATURE_C = (-20.0, 50.0)
GAS_CONSTANT, DRY_AIR_KG, WATER_KG = 8.314462618, 0.0289652, 0.01801528    # J/(mol K), kg/mol
MAGNUS_A, MAGNUS_B = 17.62, 243.12          # over water
ICE_A, ICE_B = 22.46, 272.62                # over ice

# Judgements. A value exactly on a limit is still on the better side, except a dew point margin of 0.
DEW_MARGIN_C = 3.0
COLD_C, COLDEST_C, MAX_COLD_CUT_DB = 10.0, -20.0, 12.0
WARM_UP_BASE_MIN, WARM_UP_MIN_PER_DB, MAX_WARM_UP_MIN = 10.0, 4.0, 60.0
HOT_C, NEAR_MAX_C, MAX_THERMAL_CUT_DB = 30.0, 5.0, 20.0
CLEARANCE_FAIL_CM, CLEARANCE_WARN_CM = 5.0, 10.0
LONG_DUTY_HOURS = 8.0
HUMID_PCT, DRY_PCT = 80.0, 20.0
SEALED_IP_DIGIT = 5
DRIFT_PCT, ABSORPTION_DRIFT_DB = 2.0, 0.5   # worth a seasonal profile
BRIGHTNESS_HZ, BRIGHTNESS_DB = 8000, 0.1

RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_NODES, MAX_TEXT, MAX_NAME = 12, 2000, 4096, 64       # of a result to audit; names of fields
MAX_DIFFERENCES = 5                         # listed per check of an audit

AUDIT_CHECKS = ('structure', 'read_only', 'cut_only', 'physics', 'safety_verdict')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. Trims are cuts only. Keep every limiter and '
               'thermal protection active, and follow the data sheet where it is stricter.')


class EnvironmentAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of an EnvironmentAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise EnvironmentAdvisorError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise EnvironmentAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise EnvironmentAdvisorError(f'{field}: must be an object')
    for key in value:
        if not isinstance(key, str) or key not in allowed:
            raise EnvironmentAdvisorError(f"{field}.{str(key)[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                          'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise EnvironmentAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _ip_rating(value):
    """``IP54``, ``ip5x`` or 54 as ``IP54`` or ``IP5X``. An X is a digit that was not tested."""
    if type(value) is int and (value == 0 or 10 <= value <= 69):    # 5 could mean IP05 or IP5X
        return f'IP{value:02d}'
    if isinstance(value, str) and re.fullmatch('IP[0-6X][0-9X]', value.upper()):
        return value.upper()
    raise EnvironmentAdvisorError("equipment_ip_rating: must be like 'IP20', 'IP5X' or 54")


def _modes(value):
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= MAX_MODES:
        raise EnvironmentAdvisorError(f'room_modes_hz: must be a list of 1 to {MAX_MODES} frequencies')
    return [_number(item, f'room_modes_hz[{index}]', FREQUENCY_HZ, ' Hz') for index, item in enumerate(value)]


_AIR_FIELDS = ('ambient_temp_c', 'relative_humidity_pct', 'baseline_temp_c', 'baseline_humidity_pct', 'pressure_kpa',
               'distance_m')
_TUNING_FIELDS = ('room_modes_hz', 'port_tuning_hz')
_EQUIPMENT_FIELDS = ('amp_max_ambient_c', 'amp_min_operating_c', 'amp_topology', 'enclosure_type',
                     'surround_material', 'dust_class', 'equipment_ip_rating', 'has_fan_or_filter',
                     'ventilation_clearance_cm', 'duty_hours')
_ENVIRONMENT_FIELDS = (*_AIR_FIELDS, 'equipment_surface_temp_c', *_EQUIPMENT_FIELDS)
_SHARED_FIELDS = (*_AIR_FIELDS[2:], *_EQUIPMENT_FIELDS)     # what is measured in a season belongs to that season
_SEASON_PAIRS = (('winter', 'summer'), ('baseline', 'current'))


def _air_inputs(given, field):
    result = {
        'ambient_temp_c': _number(_required(given, 'ambient_temp_c', field), f'{field}.ambient_temp_c',
                                  TEMPERATURE_C, ' degrees C'),
        'relative_humidity_pct': _number(_required(given, 'relative_humidity_pct', field),
                                         f'{field}.relative_humidity_pct', HUMIDITY_PCT, ' %'),
        'baseline_temp_c': _number(given.get('baseline_temp_c', DEFAULT_TEMPERATURE_C), f'{field}.baseline_temp_c',
                                   TEMPERATURE_C, ' degrees C'),
        'baseline_humidity_pct': _number(given.get('baseline_humidity_pct', DEFAULT_HUMIDITY_PCT),
                                         f'{field}.baseline_humidity_pct', HUMIDITY_PCT, ' %'),
        'pressure_kpa': _number(given.get('pressure_kpa', DEFAULT_PRESSURE_KPA), f'{field}.pressure_kpa',
                                PRESSURE_KPA, ' kPa'),
        'distance_m': _number(given.get('distance_m', DEFAULT_DISTANCE_M), f'{field}.distance_m', DISTANCE_M, ' m')}
    for temp, humidity in (('ambient_temp_c', 'relative_humidity_pct'), ('baseline_temp_c', 'baseline_humidity_pct')):
        if _vapour_percent(result[temp], result[humidity], result['pressure_kpa']) >= 100:
            raise EnvironmentAdvisorError(f'{field}.{humidity}: is impossible at this temperature and pressure; the '
                                          'water vapour alone would have more than the whole air pressure')
    return result


def _tuning_inputs(given):
    modes, port = given.get('room_modes_hz'), given.get('port_tuning_hz')
    return {'room_modes_hz': None if modes is None else _modes(modes),
            'port_tuning_hz': None if port is None else _number(port, 'port_tuning_hz', FREQUENCY_HZ, ' Hz')}


def _environment_inputs(payload, field='payload'):
    given = _object(payload, field, _ENVIRONMENT_FIELDS)
    result = _air_inputs(given, field)
    if result['relative_humidity_pct'] / 100 <= 0:     # the smallest floats underflow to 0 here
        raise EnvironmentAdvisorError(f'{field}.relative_humidity_pct: must be above 0 for a dew point')

    def optional(name, check, *args):
        result[name] = check(given[name], f'{field}.{name}', *args) if name in given else None

    optional('equipment_surface_temp_c', _number, TEMPERATURE_C, ' degrees C')
    result['amp_max_ambient_c'] = _number(given.get('amp_max_ambient_c', DEFAULT_AMP_MAX_C),
                                          f'{field}.amp_max_ambient_c', AMP_MAX_AMBIENT_C, ' degrees C')
    result['amp_min_operating_c'] = _number(given.get('amp_min_operating_c', DEFAULT_AMP_MIN_C),
                                            f'{field}.amp_min_operating_c', AMP_MIN_OPERATING_C, ' degrees C')
    if result['amp_max_ambient_c'] <= result['amp_min_operating_c']:
        raise EnvironmentAdvisorError(f'{field}.amp_max_ambient_c: must be above amp_min_operating_c')
    optional('amp_topology', _choice, AMP_TOPOLOGIES)
    optional('enclosure_type', _choice, ENCLOSURE_TYPES)
    optional('surround_material', _choice, tuple(SURROUNDS))
    result['dust_class'] = _choice(given.get('dust_class', 'clean'), f'{field}.dust_class', DUST_CLASSES)
    result['equipment_ip_rating'] = (_ip_rating(given['equipment_ip_rating'])
                                     if 'equipment_ip_rating' in given else None)
    fan = given.get('has_fan_or_filter')
    if fan is not None and type(fan) is not bool:
        raise EnvironmentAdvisorError(f'{field}.has_fan_or_filter: must be true or false')
    result['has_fan_or_filter'] = fan
    optional('ventilation_clearance_cm', _number, CLEARANCE_CM, ' cm')
    optional('duty_hours', _number, DUTY_HOURS, ' hours')
    return result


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


# ---- air -----------------------------------------------------------------------------------------
def _vapour_percent(temp_c, humidity_pct, pressure_kpa):
    """h of ISO 9613-1: the molar concentration of water vapour in %."""
    saturation = 10 ** (-6.8346 * (T01 / (temp_c + T_ZERO_C)) ** 1.261 + 4.6151)    # over the reference pressure
    return humidity_pct * saturation / (pressure_kpa / PR_KPA)


def _absorption(frequency, temp_c, vapour, pressure_kpa):
    """The coefficient of ISO 9613-1 in dB/m."""
    kelvin, pressure = temp_c + T_ZERO_C, pressure_kpa / PR_KPA
    ratio = kelvin / T0
    oxygen = pressure * (24 + 4.04e4 * vapour * (0.02 + vapour) / (0.391 + vapour))
    nitrogen = pressure * ratio ** -0.5 * (9 + 280 * vapour * math.exp(-4.170 * (ratio ** (-1 / 3) - 1)))
    square = frequency ** 2
    return 8.686 * square * (
        1.84e-11 / pressure * ratio ** 0.5
        + ratio ** -2.5 * (0.01275 * math.exp(-2239.1 / kelvin) / (oxygen + square / oxygen)
                           + 0.1068 * math.exp(-3352.0 / kelvin) / (nitrogen + square / nitrogen)))


def _air(temp_c, humidity_pct, pressure_kpa):
    """The unrounded state of the air."""
    vapour = _vapour_percent(temp_c, humidity_pct, pressure_kpa)
    speed = 331.3 * math.sqrt(1 + temp_c / T_ZERO_C) * (1 + 0.0016 * vapour)
    molar_mass = DRY_AIR_KG + (WATER_KG - DRY_AIR_KG) * vapour / 100
    density = pressure_kpa * 1000 * molar_mass / (GAS_CONSTANT * (temp_c + T_ZERO_C))
    return {'speed': speed, 'density': density, 'vapour': vapour,
            'absorption': [_absorption(band, temp_c, vapour, pressure_kpa) for band in BANDS_HZ]}


def _air_summary(air):
    return {'speed_of_sound_mps': _tidy(air['speed']), 'air_density_kg_m3': _tidy(air['density']),
            'characteristic_impedance_rayl': _tidy(air['density'] * air['speed']),
            'water_vapour_molar_pct': _tidy(air['vapour'])}


def _absorption_rows(first, second, names, distance):
    """Per band the absorption of two states of the air, and the second minus the first."""
    return [{'frequency_hz': band,
             f'{names[0]}_db_per_m': _tidy(a, 9), f'{names[1]}_db_per_m': _tidy(b, 9),
             'delta_db_per_m': _tidy(b - a, 9),
             f'{names[0]}_total_db': _tidy(a * distance), f'{names[1]}_total_db': _tidy(b * distance),
             'delta_total_db': _tidy((b - a) * distance)}
            for band, a, b in zip(BANDS_HZ, first['absorption'], second['absorption'])]


def _shifted(frequency, ratio):
    return {'reference_hz': frequency, 'shifted_hz': _tidy(frequency * ratio),
            'shift_hz': _tidy(frequency * (ratio - 1))}


def _drift(first, second, tuning):
    """What follows the speed of sound; the frequencies in ``tuning`` are those of the first state."""
    ratio = second['speed'] / first['speed']
    shift = _tidy((ratio - 1) * 100)
    modes, port = tuning['room_modes_hz'], tuning['port_tuning_hz']
    return {'speed_of_sound_shift_pct': shift, 'room_mode_shift_pct': shift, 'port_tuning_shift_pct': shift,
            'room_modes': None if modes is None else [_shifted(mode, ratio) for mode in modes],
            'port_tuning': None if port is None else _shifted(port, ratio)}


def _air_part(inputs, tuning):
    current = _air(inputs['ambient_temp_c'], inputs['relative_humidity_pct'], inputs['pressure_kpa'])
    baseline = _air(inputs['baseline_temp_c'], inputs['baseline_humidity_pct'], inputs['pressure_kpa'])
    return {'current': _air_summary(current), 'baseline': _air_summary(baseline),
            **_drift(baseline, current, tuning),
            'absorption': _absorption_rows(baseline, current, ('baseline', 'current'), inputs['distance_m']),
            'within_iso_9613_range': all(ISO_TEMPERATURE_C[0] <= inputs[name] <= ISO_TEMPERATURE_C[1]
                                         for name in ('ambient_temp_c', 'baseline_temp_c'))}


def _check_air(air, findings):
    """Drift is no danger, so this check always passes."""
    shift = air['speed_of_sound_shift_pct']
    findings.add('air_acoustics', [], f'The speed of sound is {shift:+.2f} % from the baseline; room modes and port '
                                      'tuning move alike.')
    if abs(shift) >= DRIFT_PCT:
        findings.advise('Measure the room modes again before you rely on narrow EQ cuts made in another climate.')
    if not air['within_iso_9613_range']:
        findings.advise('Take the absorption as a rough value: ISO 9613-1 is stated for -20 to 50 degrees C.')


def compute_air_acoustics(payload):
    """The sound of the air now and at a baseline.

    ``ambient_temp_c`` and ``relative_humidity_pct`` are required; ``baseline_temp_c`` (20), ``baseline_humidity_pct``
    (50), ``pressure_kpa`` (101.325, for both states) and ``distance_m`` (3) have defaults. ``room_modes_hz`` (a list)
    and ``port_tuning_hz`` are frequencies at the baseline, for which the shifted ones are given.

    Speed of sound: c = 331.3 * sqrt(1 + T / 273.15) * (1 + 0.0016 * h), with T in degrees C and h the molar
    concentration of water vapour in %. The absorption is that of ISO 9613-1 at 1, 2, 4, 8 and 16 kHz, per metre and
    over ``distance_m``; its deltas are the current state minus the baseline.
    """
    given = _object(payload, 'payload', (*_AIR_FIELDS, *_TUNING_FIELDS))
    inputs, tuning = _air_inputs(given, 'payload'), _tuning_inputs(given)
    air, findings = _air_part(inputs, tuning), _Findings()
    _check_air(air, findings)
    return _report('air_acoustics', findings, **air, inputs={**inputs, **tuning})


# ---- equipment -----------------------------------------------------------------------------------
def _check_condensation(inputs, findings):
    temp, surface = inputs['ambient_temp_c'], inputs['equipment_surface_temp_c']
    gamma = math.log(inputs['relative_humidity_pct'] / 100) + MAGNUS_A * temp / (MAGNUS_B + temp)
    dew_point = MAGNUS_B * gamma / (MAGNUS_A - gamma)
    # Both formulas have the same vapour pressure at 0 degrees C, so gamma serves for both.
    frost_point = ICE_B * gamma / (ICE_A - gamma) if dew_point < 0 else None
    limit, name = dew_point, 'dew point'
    if frost_point is not None and frost_point > dew_point:
        limit, name = frost_point, 'frost point'
    coldest = temp if surface is None else min(temp, surface)
    margin = _tidy(coldest - limit)
    found = []
    if margin <= 0:
        found.append(('fail', f'Condensation: the coldest surface, at {coldest:.1f} degrees C, is not above the '
                              f'{name} of {limit:.1f} degrees C. Do not switch the equipment on.',
                      'Keep the equipment off and unplugged until it has warmed up to at least 3 degrees C above the '
                      f'{name} and is dry inside and outside.'))
    elif margin < DEW_MARGIN_C:
        found.append(('warn', f'The coldest surface is only {margin:.1f} degrees C above the {name} of '
                              f'{limit:.1f} degrees C.',
                      'Let cold equipment warm up before use, and warm the garage slowly: a fast or unvented heater '
                      'brings moisture to cold surfaces.'))
    findings.add('condensation', found, f'The coldest surface is {margin:.1f} degrees C above the {name}.')
    if surface is None:
        findings.advise('Measure the surface of equipment that was moved or stood in the cold: without '
                        'equipment_surface_temp_c it is taken to be as warm as the air.')
    return {'dew_point_c': _tidy(dew_point), 'frost_point_c': None if frost_point is None else _tidy(frost_point),
            'dew_point_margin_c': margin}


def _check_cold(inputs, findings):
    """Cold equipment in warm air is still cold, so the colder of air and surface counts."""
    temp, surface = inputs['ambient_temp_c'], inputs['equipment_surface_temp_c']
    coldest = temp if surface is None else min(temp, surface)
    minimum = max(inputs['amp_min_operating_c'], COLDEST_C)
    found, trim, minutes = [], 0.0, 0.0
    if coldest < COLD_C:
        cut = min((COLD_C - coldest) * SURROUNDS[inputs['surround_material'] or 'rubber'], MAX_COLD_CUT_DB)
        trim = _tidy(-cut, 3)
        minutes = _tidy(min(WARM_UP_BASE_MIN + WARM_UP_MIN_PER_DB * cut, MAX_WARM_UP_MIN), 1)
        found.append(('warn', f'At {coldest:g} degrees C the surrounds are stiff.',
                      f'Hold the level at least {-trim:g} dB below the usual ceiling and keep heavy bass out for '
                      f'{minutes:g} minutes of warm-up, counted from when the garage is above 10 degrees C.'))
    if coldest < minimum:
        found.append(('fail', f'{coldest:g} degrees C is below the lowest operating temperature of {minimum:g} '
                              'degrees C.', 'Keep the equipment off and warm the garage slowly first.'))
    findings.add('cold_surround', found, 'The surrounds are warm enough for full excursion.')
    return {'cold_trim_db': trim, 'warm_up_minutes': minutes}


def _check_heat(inputs, findings):
    temp, maximum = inputs['ambient_temp_c'], inputs['amp_max_ambient_c']
    clearance = inputs['ventilation_clearance_cm']
    # An amplifier rated for 30 degrees C or less has to be held back earlier.
    onset = HOT_C if maximum > HOT_C else maximum - NEAR_MAX_C
    factor = _tidy(min(max((maximum - temp) / (maximum - onset), 0.0), 1.0))
    lowest = 10 ** (-MAX_THERMAL_CUT_DB / 10)
    trim = min(_tidy(10 * math.log10(max(factor, lowest)), 3), 0.0)
    hot, found = temp > HOT_C, []
    if temp > maximum:
        found.append(('fail', f'{temp:g} degrees C is above the highest ambient temperature of {maximum:g} degrees C '
                              'for the amplifier.', 'Keep the amplifier off until the garage has cooled down.'))
    elif factor < 1:
        found.append(('warn', f'At {temp:g} degrees C the heatsink has {factor * 100:.0f} % of its thermal headroom.',
                      f'Lower the output by at least {-trim:g} dB and let the amplifier rest between loud passages.'))
    elif maximum - temp < NEAR_MAX_C:
        found.append(('warn', f'{temp:g} degrees C is close to the limit of {maximum:g} degrees C for the amplifier.',
                      'Watch the temperature of the amplifier and improve the airflow.'))
    if clearance is not None and clearance < CLEARANCE_WARN_CM:
        advice = 'Leave at least 10 cm free around the heatsinks and vents.'
        if hot:
            found.append(('fail' if clearance < CLEARANCE_FAIL_CM else 'warn',
                          f'{clearance:g} cm of clearance is too little in a hot garage.', advice))
        else:
            findings.advise(advice)
    findings.add('thermal_derating', found, 'The amplifier has its full thermal headroom.')
    if hot and clearance is None:
        findings.advise('Check that there are at least 10 cm free around the heatsinks: the clearance is not stated.')
    if found and inputs['amp_topology'] == 'class_a':
        findings.advise('Class A gives off its full heat even without a signal: switch it off when it is not used.')
    if found and (inputs['duty_hours'] or 0) > LONG_DUTY_HOURS:
        findings.advise('Plan breaks to cool down: more than 8 hours a day in this heat ages the capacitors.')
    return {'thermal_derating_factor': factor, 'thermal_trim_db': trim}


def _check_dust(inputs, findings):
    dust, rating = inputs['dust_class'], inputs['equipment_ip_rating']
    digit = None if rating is None or rating[2] == 'X' else int(rating[2])
    sealed = digit is not None and digit >= SEALED_IP_DIGIT
    stated = rating or 'an unknown IP rating'
    found = []
    if dust == 'metalshop' and not sealed:
        found.append(('fail', f'Conductive metal dust can short out equipment with {stated}.',
                      'Keep the equipment off and out of the metal dust, or put it into a sealed rack (IP5X or '
                      'better) that is still cooled.'))
    elif dust == 'metalshop' and digit == SEALED_IP_DIGIT:
        found.append(('warn', f'{stated} still lets a little dust in, and metal dust conducts.',
                      'Use IP6X near grinding and cutting, and look for metal dust every week.'))
    elif dust == 'woodshop' and not sealed:
        found.append(('warn', f'Fine sawdust clogs heatsinks, fans and filters of equipment with {stated}.',
                      'Use a dust cover while the equipment is off and cold, and remove it before power-on.'))
    elif dust == 'auto_bay' and not sealed:
        found.append(('warn', f'Dust, exhaust and solvent vapours reach the inside of equipment with {stated}.',
                      'Keep the equipment away from solvents and exhaust, and use a dust cover while it is off.'))
    findings.add('dust_ingress', found, 'No special dust load.' if dust == 'clean'
                 else f'{stated} keeps the dust of this place out.')
    if dust == 'clean':
        days = 90
    else:
        days = 30 if sealed else 7 if dust == 'metalshop' else 14
        fan = inputs['has_fan_or_filter']
        findings.advise(f'Every {days} days, with the power off, inspect and clean the '
                        + ('heatsinks and vents.' if fan is False else 'filters, fans and heatsinks.'))
        if dust == 'auto_bay' and sealed:
            findings.advise('An IP rating covers dust and water, not vapours: keep solvents away all the same.')
    return {'electronics_sealed': sealed, 'inspection_interval_days': days}


def _check_humidity(inputs, findings):
    humidity, found = inputs['relative_humidity_pct'], []
    if humidity > HUMID_PCT:
        found.append(('warn', f'A relative humidity of {humidity:g} % corrodes contacts and circuit boards.',
                      'Use a dehumidifier, or store the equipment dry.'))
    elif humidity < DRY_PCT:
        found.append(('warn', f'A relative humidity of {humidity:g} % favours static discharge.',
                      'Touch a grounded surface before handling cables and electronics.'))
    findings.add('humidity', found, 'The humidity is moderate.')


def _environment(payload, field='payload'):
    inputs, findings = _environment_inputs(payload, field), _Findings()
    air = _air_part(inputs, dict.fromkeys(_TUNING_FIELDS))
    _check_air(air, findings)
    if inputs['enclosure_type'] in ('sealed', 'passive_radiator', 'open_baffle'):
        findings.advise('The port tuning shift does not apply to this cabinet: it has no port.')
    dew, cold = _check_condensation(inputs, findings), _check_cold(inputs, findings)
    heat, dust = _check_heat(inputs, findings), _check_dust(inputs, findings)
    _check_humidity(inputs, findings)
    return _report('environment', findings, power_on_allowed=findings.status() != 'fail',
                   recommended_trim_db=min(cold['cold_trim_db'], heat['thermal_trim_db'], 0.0),
                   **dew, **cold, **heat, **dust, air_acoustics=air, inputs=inputs)


def evaluate_environment(payload):
    """Whether a climate is safe for the equipment, and how far to hold it back.

    ``ambient_temp_c`` and ``relative_humidity_pct`` (above 0) are required. Optional are ``equipment_surface_temp_c``,
    ``baseline_temp_c``, ``baseline_humidity_pct``, ``pressure_kpa``, ``distance_m``, ``amp_max_ambient_c`` (40),
    ``amp_min_operating_c`` (-10), ``amp_topology``, ``enclosure_type``, ``surround_material``, ``dust_class``
    (``clean``), ``equipment_ip_rating``, ``has_fan_or_filter``, ``ventilation_clearance_cm`` and ``duty_hours``.

    The checks are ``air_acoustics``, ``condensation``, ``cold_surround``, ``thermal_derating``, ``dust_ingress`` and
    ``humidity``. ``recommended_trim_db`` is the deeper of the trims for cold and heat, never above 0.
    ``power_on_allowed`` is false if any check fails. ``frost_point_c`` is None unless the dew point is below 0
    degrees C; ``dew_point_margin_c`` is counted from the higher of the two.
    """
    return _environment(payload)


# ---- seasons -------------------------------------------------------------------------------------
_SUMMARY = ('status', 'power_on_allowed', 'dew_point_c', 'frost_point_c', 'dew_point_margin_c', 'cold_trim_db',
            'warm_up_minutes', 'thermal_derating_factor', 'thermal_trim_db', 'recommended_trim_db', 'warnings',
            'violations')


def _seasonal_profile(names, reports, drift, rows):
    """Which presets are worth having, and why."""
    reasons = []
    shift = drift['speed_of_sound_shift_pct']
    largest = max(rows, key=lambda row: abs(row['delta_total_db']))
    moved, dulled = abs(shift) >= DRIFT_PCT, abs(largest['delta_total_db']) >= ABSORPTION_DRIFT_DB
    if moved:
        reasons.append(f'Room modes and port tuning move by {shift:+.2f} % from {names[0]} to {names[1]}, so narrow '
                       'EQ cuts miss their frequency.')
    if dulled:
        reasons.append(f"The absorption at {largest['frequency_hz']} Hz changes by {largest['delta_total_db']:+.2f} dB "
                       f'from {names[0]} to {names[1]}.')
    delta = next(row['delta_total_db'] for row in rows if row['frequency_hz'] == BRIGHTNESS_HZ)
    brighter = None if abs(delta) < BRIGHTNESS_DB else names[0] if delta > 0 else names[1]
    cold = [name for name, report in zip(names, reports) if report['cold_trim_db'] < 0]
    hot = [name for name, report in zip(names, reports) if report['thermal_trim_db'] < 0]
    if cold:
        reasons.append(f"Cold surrounds need a warm-up preset: {', '.join(cold)}.")
    if hot:
        reasons.append(f"Heat needs a derating preset: {', '.join(hot)}.")
    return {'cut_only_dsp_profile_warranted': moved or dulled, 'warm_up_preset_warranted': bool(cold),
            'derating_preset_warranted': bool(hot), 'brighter_season': brighter, 'reasons': reasons}


def compare_seasons(payload):
    """Two climates side by side: ``winter`` and ``summer``, or ``baseline`` and ``current``.

    Each is a dict for ``evaluate_environment``. Fields that describe the equipment, ``baseline_temp_c``,
    ``baseline_humidity_pct``, ``pressure_kpa`` and ``distance_m`` may also stand beside them, for both; a value inside
    a season wins. ``distance_m`` must be the same for both. ``room_modes_hz`` and ``port_tuning_hz`` are frequencies
    in the first season.

    Drift and deltas are the second season minus the first. ``power_on_allowed`` is stated per season. Where one season
    is brighter, the advice is a cut there, never a boost in the other.
    """
    given = _object(payload, 'payload', (*(name for pair in _SEASON_PAIRS for name in pair),
                                         *_SHARED_FIELDS, *_TUNING_FIELDS))
    present = {name for pair in _SEASON_PAIRS for name in pair if name in given}
    names = next((pair for pair in _SEASON_PAIRS if present == set(pair)), None)
    if names is None:
        raise EnvironmentAdvisorError('payload: give either winter and summer, or baseline and current')
    tuning = _tuning_inputs(given)
    shared = {name: given[name] for name in _SHARED_FIELDS if name in given}
    reports = [_environment({**shared, **_object(given[name], name, _ENVIRONMENT_FIELDS)}, name) for name in names]
    inputs = [report['inputs'] for report in reports]
    distance = inputs[0]['distance_m']
    if inputs[1]['distance_m'] != distance:
        raise EnvironmentAdvisorError('distance_m: must be the same in both seasons')

    states = [_air(item['ambient_temp_c'], item['relative_humidity_pct'], item['pressure_kpa']) for item in inputs]
    drift = _drift(*states, tuning)
    rows = _absorption_rows(*states, names, distance)
    profile = _seasonal_profile(names, reports, drift, rows)
    findings = _Findings()
    for name, report in zip(names, reports):
        findings.add(name, [(level, f'{name}: {text}', None) for level, texts in
                            (('fail', report['violations']), ('warn', report['warnings'])) for text in texts],
                     f'{name}: no trouble found.')
        for advice in report['recommendations']:
            findings.advise(f'{name}: {advice}')
    findings.add('seasonal_drift', [], f"The speed of sound changes by {drift['speed_of_sound_shift_pct']:+.2f} % from "
                                       f'{names[0]} to {names[1]}.')
    if profile['brighter_season']:
        findings.advise(f"The treble is brighter in {profile['brighter_season']}: consider a cut in the brighter "
                        'season, after a measurement.')
    if profile['cut_only_dsp_profile_warranted']:
        findings.advise('Keep one cut-only DSP profile per season, each from its own measurement.')
    seasons = {name: {**{key: report[key] for key in _SUMMARY},
                      **_air_summary(state)} for name, report, state in zip(names, reports, states)}
    return _report('season_comparison', findings, compared=list(names), seasons=seasons, **drift, absorption=rows,
                   seasonal_profile=profile, inputs={**dict(zip(names, inputs)), **tuning})


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'air_acoustics': compute_air_acoustics, 'environment': evaluate_environment,
          'season_comparison': compare_seasons}
_FLAGS = ('applied', 'live_sound_changed')
_STRUCTURE_FIELDS = ('schema_version', 'kind', 'compared', 'inputs', 'safety_note')
_VERDICT_FIELDS = ('ok', 'status', 'power_on_allowed', 'checks', 'recommendations', 'warnings', 'violations',
                   'electronics_sealed', 'inspection_interval_days', 'seasonal_profile')
_GAIN_KEY = re.compile(r'(?:.*_)?(?:trim|gain|boost|cut)_db|recommended_.*_db')
_SEVERITY = {'pass': 0, 'warn': 1, 'fail': 2}
_REDO = 'Do not use this result; make a new one from the measured values.'


def _walk(root):
    """[(path, key, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [('result', None, root, 1)]
    while stack:
        path, key, value, depth = stack.pop()
        found.append((path, key, value))
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise EnvironmentAdvisorError(f'the result: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > MAX_NODES:
                raise EnvironmentAdvisorError(f'the result: has more than {MAX_NODES} values', 'too_large')
            if type(value) is dict:
                for name, item in value.items():
                    if type(name) is not str or len(name) > MAX_NAME:
                        raise EnvironmentAdvisorError('the result: has a field name that is no short text')
                    stack.append((f'{path}.{name}', name, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise EnvironmentAdvisorError(f'the result: has a text of more than {MAX_TEXT} characters',
                                              'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise EnvironmentAdvisorError('the result: has a NaN or an infinity')
        elif value is not None and type(value) not in (int, bool):
            raise EnvironmentAdvisorError('the result: has a value that is not plain JSON')
    return found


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
    elif type(expected) is float:           # JSON writers can turn 78.0 into 78
        if type(claimed) not in (int, float) or not math.isclose(expected, claimed, rel_tol=RELATIVE_TOLERANCE):
            yield f'{path}: does not match the recomputed {expected:.6g}.'
    elif type(claimed) is not type(expected) or claimed != expected:
        yield f'{path}: does not match what the inputs give.'


def _hidden_risks(expected, claimed):
    """Claims that are better than what the inputs give."""
    pairs = [('', expected, claimed)]
    seasons = claimed.get('seasons')
    for name, value in expected.get('seasons', {}).items():
        pairs.append((f'{name}: ', value, seasons.get(name) if isinstance(seasons, dict) else None))
    for prefix, value, claim in pairs:
        claim = claim if isinstance(claim, dict) else {}
        status = claim.get('status')
        rank = _SEVERITY.get(status, -1) if isinstance(status, str) else -1
        if rank < _SEVERITY[value['status']]:
            risks = ' '.join(value['violations'] or value['warnings'])
            yield f"{prefix}the inputs give the status {value['status']}, which the result does not state. {risks}"
        if value.get('power_on_allowed') is False and claim.get('power_on_allowed') is not False:
            yield f'{prefix}the equipment must stay off, which the result does not state.'


def _audit(result, findings, facts):
    if type(result) is not dict or not result:
        raise EnvironmentAdvisorError('the result: must be an object from one of the functions of this module')
    nodes = _walk(result)
    findings.add('read_only', [
        ('fail', f'{path}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in dict.fromkeys([*(f'result.{flag}' for flag in _FLAGS if flag not in result),
                                   *(path for path, key, value in nodes if key in _FLAGS and value is not False)])
    ][:MAX_DIFFERENCES], 'The result states that nothing was applied.')
    boosts = [('fail', f'{path}: is a boost; only cuts are allowed.', 'Never boost to make up for the climate.')
              for path, key, value in nodes
              if key and _GAIN_KEY.fullmatch(key) and type(value) in (int, float) and value > 0][:MAX_DIFFERENCES]
    findings.add('cut_only', boosts, 'No trim is above 0 dB.')

    kind = _choice(result.get('kind'), 'kind', tuple(_KINDS))
    facts['audited_kind'] = kind
    inputs = result.get('inputs')
    if type(inputs) is not dict:
        raise EnvironmentAdvisorError('inputs: is missing or not an object')
    expected = _KINDS[kind](inputs)
    facts['recomputed_status'] = expected['status']

    texts = {'structure': [], 'physics': [], 'safety_verdict': list(_hidden_risks(expected, result))}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _FLAGS:
            continue
        name = ('structure' if key in _STRUCTURE_FIELDS else 'safety_verdict' if key in _VERDICT_FIELDS
                else 'physics')
        texts[name] += _differences(value, result[key], key) if key in result else [f'{key}: is missing.']
    found = {}
    for name, items in texts.items():
        found[name] = [('fail', text, _REDO) for text in items[:MAX_DIFFERENCES]]
        if len(items) > MAX_DIFFERENCES:
            found[name].append(('fail', f'{name}: {len(items) - MAX_DIFFERENCES} more differences.', _REDO))
    # A stated risk is an honest result, so it is passed on as a warning.
    found['safety_verdict'] += [('warn', f'Stated risk: {text}', None)
                                for text in (*expected['violations'], *expected['warnings'])]
    for name, message in (('structure', 'The result is complete and belongs to its inputs.'),
                          ('physics', 'The figures agree with the inputs.'),
                          ('safety_verdict', 'The verdict agrees with the inputs.')):
        findings.add(name, found[name], message)
    for advice in expected['recommendations']:
        findings.advise(advice)
    if kind == 'environment':
        facts['power_on_allowed'] = expected['power_on_allowed'] and not findings.violations


def audit_environment_plan(payload):
    """Check a result of ``compute_air_acoustics``, ``evaluate_environment`` or ``compare_seasons``.

    Everything is worked out again from ``inputs``. A field that is missing, unknown or different fails, and so does a
    result that says anything was applied, has a positive trim, or hides a risk. The audit relies on ``inputs``: it
    cannot tell whether those are what was really measured.

    ``ok`` says that the result is genuine, **not** that the garage is safe: an honest result with the status ``fail``
    is ``ok`` with warnings. ``recomputed_status`` is the status of the climate itself, or None if it could not be
    worked out. ``power_on_allowed`` is true only for a genuine ``environment`` result without a failed check.

    This never raises: what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings, facts = _Findings(), {'audited_kind': None, 'recomputed_status': None, 'power_on_allowed': False}
    try:
        _audit(payload, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, EnvironmentAdvisorError)
                  else f'the result could not be read completely ({type(error).__name__})')
        done = {check['name'] for check in findings.checks}
        if 'structure' in done:             # a check broke off halfway; start again with the reason alone
            findings, done = _Findings(), set()
        facts['power_on_allowed'] = False
        findings.add('structure', [('fail', reason, _REDO)], '')
        for name in AUDIT_CHECKS[1:]:
            if name not in done:
                findings.skip(name, 'The result could not be evaluated.')
    findings.checks.sort(key=lambda check: AUDIT_CHECKS.index(check['name']))
    return _report('audit', findings, **facts)
