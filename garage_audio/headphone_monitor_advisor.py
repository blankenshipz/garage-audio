"""Headphone drive, hearing dose and nearfield workbench advisor (stdlib only).

``evaluate_headphone_drive(spec)`` checks if an amplifier drives a pair of headphones to a target peak level.
``evaluate_hearing_dose(spec)`` works out the noise dose of a listening session and how much shop noise leaks in.
``plan_nearfield_workbench(spec)`` checks the geometry of two monitors on a workbench.
``audit_headphone_monitor_plan(spec)`` runs these three on one whole plan and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Headphone drive:

* dB/Vrms = dB/mW + 10 log10(1000 / headphone impedance), since 1 Vrms gives 1000 / impedance mW.
* Voltage at the load = amplifier voltage * Z / (Z + output impedance). ``amp_max_vrms`` is the voltage before the
  output impedance, so without a load.
* Damping factor = Z / output impedance. Below 8 warns for dynamic and balanced-armature drivers, whose impedance
  changes with the frequency. The impedance of a planar driver is nearly flat, so there it is only noted. An output
  impedance below 0.001 ohm counts as 0, and the damping factor is None then, for "no limit".
* Maximum SPL = the smaller of what the voltage and what ``amp_max_power_mw`` allow, the latter as power into the load.
* Headroom = maximum SPL - target. Below 0 dB fails, and from 0 to below 3 dB warns.
* A sensitivity of 110 dB/mW or more warns, because the noise floor of the amplifier can be heard as hiss.

Hearing dose:

* NIOSH: 85 dBA for 480 min, and half the time for every 3 dB more. Dose = 100 * session / allowed time.
* OSHA: 90 dBA for 480 min, and half the time for every 5 dB more. It is only reported; NIOSH is stricter and decides.
* A dose above 100 % or a level of 100 dBA or more fails. A dose above 50 % warns.
* A session of more than 240 min warns: it is over the 4-hour play cap of Garage Audio.
* Bleed = shop noise - isolation, and margin = listening level - bleed. A margin below 10 dB warns.
* The dose is the one of the music alone. Shop noise that leaks in, and noise during the rest of the day, come on top.

Nearfield workbench:

* Direct path = hypot(distance, ear - tweeter) and path over the desk = hypot(distance, ear + tweeter), with both
  heights above the desk and the distance along the desk.
* First cancellation = speed of sound / (2 * difference of the paths), and first peak = speed of sound / difference.
  Both are None if the difference rounds to 0 um. A cancellation from 200 to 5000 Hz warns.
* Tilt = atan2(ear - tweeter, distance). Positive is up. It is never judged, only advised from 5 degrees.
* Two drivers need a distance of at least 3 * their spacing to sum well. Closer warns.
* Stereo triangle: the spacing of the monitors / the distance should be 0.85 to 1.15. Outside of that warns.
* Nothing here fails: a bad position spoils the sound, but it does not harm ears or equipment.

Limits, all inclusive:

* Drive: ``headphone_impedance_ohm`` 1 to 2000, ``sensitivity_db`` 60 to 150, ``amp_output_impedance_ohm`` 0 to 1000,
  ``amp_max_vrms`` 0.01 to 100, ``amp_max_power_mw`` 0.01 to 100000, ``target_peak_spl_db`` 60 to 130.
* Dose: ``listening_level_dba`` 30 to 140, ``session_minutes`` 0.1 to 1440, ``ambient_shop_dba`` 20 to 120,
  ``passive_isolation_db`` 0 to 60.
* Workbench: ``listening_distance_m`` 0.1 to 10, ``desk_to_tweeter_m`` 0 to 3, ``desk_to_ear_m`` 0 to 3,
  ``driver_spacing_mm`` 10 to 1000, ``monitor_spacing_m`` 0.1 to 10, ``speed_of_sound_mps`` 300 to 370.

Computed values are judged as reported, rounded to 6 decimals, so that a rounding error of the arithmetic does not
decide.

What it cannot know: the true level at the eardrum, the seal of a pad or a tip, the impedance curve of a driver, the
noise floor of an amplifier, and how sensitive somebody's hearing is.

Read-only: nothing here opens a device, records, plays or applies a setting. The values are taken as stated.
"""
import json
import math

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed.
DRIVE_LIMITS = {
    'headphone_impedance_ohm': (1.0, 2000.0), 'sensitivity_db': (60.0, 150.0),
    'amp_output_impedance_ohm': (0.0, 1000.0), 'amp_max_vrms': (0.01, 100.0), 'amp_max_power_mw': (0.01, 100000.0),
    'target_peak_spl_db': (60.0, 130.0)}
DOSE_LIMITS = {
    'listening_level_dba': (30.0, 140.0), 'session_minutes': (0.1, 1440.0), 'ambient_shop_dba': (20.0, 120.0),
    'passive_isolation_db': (0.0, 60.0)}
WORKBENCH_LIMITS = {
    'listening_distance_m': (0.1, 10.0), 'desk_to_tweeter_m': (0.0, 3.0), 'desk_to_ear_m': (0.0, 3.0),
    'driver_spacing_mm': (10.0, 1000.0), 'monitor_spacing_m': (0.1, 10.0), 'speed_of_sound_mps': (300.0, 370.0)}

# Headphone drive.
SENSITIVITY_UNITS = ('db_per_mw', 'db_per_vrms')
DRIVER_TYPES = ('dynamic', 'planar', 'balanced_armature')
DEFAULT_TARGET_PEAK_SPL_DB = 105.0
MIN_DAMPING_FACTOR = 8.0
NO_OUTPUT_IMPEDANCE_OHM = 0.001             # less counts as 0
MIN_HEADROOM_DB, TARGET_HEADROOM_DB = 0.0, 3.0
HISS_SENSITIVITY_DB_PER_MW = 110.0

# Hearing dose.
STYLE_ISOLATION_DB = {'open_back': 2.0, 'closed_back': 14.0, 'iem_silicone': 20.0, 'iem_foam': 28.0}
DEFAULT_AMBIENT_DBA = 55.0
FULL_SHIFT_MIN = 480.0
NIOSH_LEVEL_DBA, NIOSH_EXCHANGE_DB = 85.0, 3.0
OSHA_LEVEL_DBA, OSHA_EXCHANGE_DB = 90.0, 5.0
MAX_DOSE_PCT, TARGET_DOSE_PCT = 100.0, 50.0
MAX_LEVEL_DBA = 100.0                       # this level itself fails
PLAY_CAP_MIN = 240.0
MIN_SNR_DB = 10.0

# Nearfield workbench.
DEFAULT_DRIVER_SPACING_MM, DEFAULT_SPEED_OF_SOUND_MPS = 130.0, 343.0
CRITICAL_BAND_HZ = (200.0, 5000.0)
INTEGRATION_FACTOR = 3.0
TRIANGLE_RATIO = (0.85, 1.15)
TILT_ADVICE_DEG = 5.0

MAX_DEPTH, MAX_KEY, MAX_INT_BITS, MAX_TEXT = 12, 64, 64, 10000
MAX_INPUT_NODES, MAX_BYTES = 1000, 1024 * 1024
MAX_LISTED = 5                              # unknown fields of an audit

AUDIT_CHECKS = ('structure', 'headphone_drive', 'hearing_dose', 'nearfield_workbench')
SAFETY_NOTE = ('Read-only: nothing was changed. This judges stated values, is no measurement and is no medical advice. '
               'Turn the volume all the way down before you put headphones on or plug them in, and raise it slowly. If '
               'your ears ring or sound feels dull, stop and rest them.')


class HeadphoneMonitorAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a HeadphoneMonitorAdvisorError."""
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
                raise HeadphoneMonitorAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if seen + len(stack) + len(value) > MAX_INPUT_NODES:
                raise HeadphoneMonitorAdvisorError(f'{name}: has more than {MAX_INPUT_NODES} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise HeadphoneMonitorAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise HeadphoneMonitorAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters',
                                                   'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise HeadphoneMonitorAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise HeadphoneMonitorAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits',
                                                   'too_large')
        elif value is not None and type(value) is not bool:
            raise HeadphoneMonitorAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise HeadphoneMonitorAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise HeadphoneMonitorAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}'
                                           f'{unit}')
    return float(value) + 0.0  # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise HeadphoneMonitorAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    _walk(value, field)
    if type(value) is not dict:
        raise HeadphoneMonitorAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise HeadphoneMonitorAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                               'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field='spec'):
    if name not in given:
        raise HeadphoneMonitorAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _required_number(given, name, limits, unit=''):
    return _number(_required(given, name), f'spec.{name}', limits[name], unit)


def _optional_number(given, name, default, limits, unit=''):
    """The number, the default, or None if there is neither."""
    value = given.get(name, default)
    return None if value is None else _number(value, f'spec.{name}', limits[name], unit)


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


# ---- headphone drive -----------------------------------------------------------------------------
_DRIVE_FIELDS = ('headphone_impedance_ohm', 'sensitivity_db', 'sensitivity_unit', 'amp_output_impedance_ohm',
                 'amp_max_vrms', 'amp_max_power_mw', 'target_peak_spl_db', 'driver_type')


def _drive_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given = _object(spec, 'spec', _DRIVE_FIELDS)
    return {
        'headphone_impedance_ohm': _required_number(given, 'headphone_impedance_ohm', DRIVE_LIMITS, ' ohm'),
        'sensitivity_db': _required_number(given, 'sensitivity_db', DRIVE_LIMITS, ' dB'),
        'sensitivity_unit': _choice(given.get('sensitivity_unit', SENSITIVITY_UNITS[0]), 'spec.sensitivity_unit',
                                    SENSITIVITY_UNITS),
        'amp_output_impedance_ohm': _required_number(given, 'amp_output_impedance_ohm', DRIVE_LIMITS, ' ohm'),
        'amp_max_vrms': _required_number(given, 'amp_max_vrms', DRIVE_LIMITS, ' Vrms'),
        'amp_max_power_mw': _optional_number(given, 'amp_max_power_mw', None, DRIVE_LIMITS, ' mW'),
        'target_peak_spl_db': _optional_number(given, 'target_peak_spl_db', DEFAULT_TARGET_PEAK_SPL_DB, DRIVE_LIMITS,
                                               ' dB'),
        'driver_type': _choice(given.get('driver_type', DRIVER_TYPES[0]), 'spec.driver_type', DRIVER_TYPES)}


def _judge_damping(findings, factor, load, driver):
    if factor is None:
        findings.judge('damping_factor', 'pass', 'The amplifier has no output impedance to speak of.')
        return
    message = f'The damping factor is {_cut(factor)}'
    if factor >= MIN_DAMPING_FACTOR:
        findings.judge('damping_factor', 'pass', message + '.')
    elif driver == 'planar':
        findings.judge('damping_factor', 'pass', f'{message}, below {MIN_DAMPING_FACTOR:g}. The impedance of a planar '
                       'driver is nearly flat, so its frequency response hardly changes.')
    else:
        findings.judge('damping_factor', 'warn', f'{message}; at least {MIN_DAMPING_FACTOR:g} is recommended. The '
                       'frequency response can tilt where the impedance of the driver has peaks or dips.',
                       f'Use an amplifier with an output impedance of at most {_cut(load / MIN_DAMPING_FACTOR)} ohm.')


def _judge_headroom(findings, margin, limited_by, amp_vrms, power_mw, load):
    spare = TARGET_HEADROOM_DB
    advice = (f'To reach the target with {spare:g} dB to spare, the amplifier needs '
              f'{_cut(amp_vrms * 10 ** (spare / 20), up=True)} Vrms before its output impedance and '
              f'{_cut(power_mw * 10 ** (spare / 10), up=True)} mW into {load:.10g} ohm. More sensitive headphones or a '
              'lower target help as well.')
    message = f'The {limited_by} limit of the amplifier leaves {_cut(margin)} dB of headroom above the target peak'
    if margin < MIN_HEADROOM_DB:
        level, message = 'fail', f'{message}: the target is not reached and the amplifier clips.'
    elif margin < TARGET_HEADROOM_DB:
        level, message = 'warn', f'{message}; at least {TARGET_HEADROOM_DB:g} dB is recommended.'
    else:
        level, message = 'pass', message + '.'
    findings.judge('headroom', level, message, advice)


def evaluate_headphone_drive(spec):
    """evaluate_headphone_drive(spec: dict) -> dict: whether an amplifier drives headphones to a target peak level.

    Required are ``headphone_impedance_ohm``, ``sensitivity_db``, ``amp_output_impedance_ohm`` (0 is allowed) and
    ``amp_max_vrms``, the largest voltage of the amplifier without a load.

    Optional:

    * ``sensitivity_unit``: ``db_per_mw`` (the default) or ``db_per_vrms``.
    * ``amp_max_power_mw``: the largest power into this load, if the current of the amplifier is limited.
    * ``target_peak_spl_db`` (105).
    * ``driver_type``: ``dynamic`` (the default), ``planar`` or ``balanced_armature``.

    Only a headroom below 0 dB fails. ``limited_by`` is ``voltage`` or ``power``.
    """
    inputs, findings = _drive_inputs(spec), _Findings()
    load, stated, unit, source, amp_vrms, amp_mw, target, driver = inputs.values()
    offset = 10 * math.log10(1000 / load)
    per_mw = stated if unit == 'db_per_mw' else stated - offset
    per_vrms = per_mw + offset
    divider = load / (load + source)
    factor = None if source < NO_OUTPUT_IMPEDANCE_OHM else _tidy(load / source)

    needed_vrms = 10 ** ((target - per_vrms) / 20)
    needed_mw = 10 ** ((target - per_mw) / 10)
    load_vrms = amp_vrms * divider
    by_voltage = _tidy(per_vrms + _db(load_vrms))
    by_power = None if amp_mw is None else _tidy(per_mw + 10 * math.log10(amp_mw))
    limited_by = 'voltage' if by_power is None or by_voltage <= by_power else 'power'
    loudest = by_voltage if limited_by == 'voltage' else by_power
    margin = _tidy(loudest - target)

    _judge_damping(findings, factor, load, driver)
    _judge_headroom(findings, margin, limited_by, needed_vrms / divider, needed_mw, load)
    sensitivity = _tidy(per_mw)
    message = f'The sensitivity is {_cut(sensitivity)} dB/mW'
    if sensitivity >= HISS_SENSITIVITY_DB_PER_MW:
        findings.judge('noise_floor', 'warn', f'{message}. From {HISS_SENSITIVITY_DB_PER_MW:g} dB/mW the noise floor '
                       'of an amplifier can be heard as hiss, and a small turn of the volume is a large step.',
                       'Use the low gain setting and an amplifier with a low noise floor, or an attenuator made for '
                       'in-ear monitors.')
    else:
        findings.judge('noise_floor', 'pass', message + '.')

    return _report(
        'headphone_drive', findings, sensitivity_db_per_mw=sensitivity, sensitivity_db_per_vrms=_tidy(per_vrms),
        damping_factor=factor, divider_loss_db=_tidy(-_db(divider)), required_load_vrms=_tidy(needed_vrms, 9),
        required_amp_vrms=_tidy(needed_vrms / divider, 9), required_power_mw=_tidy(needed_mw, 12),
        max_load_vrms=_tidy(load_vrms, 9), voltage_limited_spl_db=by_voltage, power_limited_spl_db=by_power,
        max_spl_db=loudest, limited_by=limited_by, headroom_db=margin, inputs=inputs)


# ---- hearing dose --------------------------------------------------------------------------------
_DOSE_FIELDS = ('listening_level_dba', 'session_minutes', 'headphone_style', 'ambient_shop_dba',
                'passive_isolation_db')


def _dose_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given = _object(spec, 'spec', _DOSE_FIELDS)
    style = _choice(_required(given, 'headphone_style'), 'spec.headphone_style', tuple(STYLE_ISOLATION_DB))
    return {
        'listening_level_dba': _required_number(given, 'listening_level_dba', DOSE_LIMITS, ' dBA'),
        'session_minutes': _required_number(given, 'session_minutes', DOSE_LIMITS, ' min'),
        'headphone_style': style,
        'ambient_shop_dba': _optional_number(given, 'ambient_shop_dba', DEFAULT_AMBIENT_DBA, DOSE_LIMITS, ' dBA'),
        'passive_isolation_db': _optional_number(given, 'passive_isolation_db', STYLE_ISOLATION_DB[style], DOSE_LIMITS,
                                                 ' dB')}


def _allowed_minutes(level, reference, exchange):
    return FULL_SHIFT_MIN * 2 ** ((reference - level) / exchange)


def _judge_dose(findings, dose, level, minutes, half_dose_minutes):
    message = f'The session takes {_cut(dose, up=True)} % of the daily NIOSH dose'
    if dose > MAX_DOSE_PCT:
        status, message = 'fail', f'{message}, more than the maximum of {MAX_DOSE_PCT:g} %.'
    elif dose > TARGET_DOSE_PCT:
        status, message = 'warn', f'{message}; at most {TARGET_DOSE_PCT:g} % leaves room for the rest of the day.'
    else:
        status, message = 'pass', message + '.'
    quieter = NIOSH_LEVEL_DBA - NIOSH_EXCHANGE_DB * math.log2(100 / TARGET_DOSE_PCT * minutes / FULL_SHIFT_MIN)
    advice = f'For {minutes:.10g} min, listen at no more than {_cut(min(quieter, MAX_LEVEL_DBA - 1))} dBA'
    if level < MAX_LEVEL_DBA:
        advice += f', or at this level for no more than {_cut(min(half_dose_minutes, PLAY_CAP_MIN))} min a day'
    findings.judge('niosh_dose', status, message, advice + '.')


def _judge_bleed(findings, style, ambient, bleed, snr):
    message = f'The music is {_cut(snr)} dB above the shop noise that reaches the ear'
    if snr >= MIN_SNR_DB:
        findings.judge('shop_noise', 'pass', message + '.')
    elif style == 'open_back':
        findings.judge('shop_noise', 'warn', f'{message}; at least {MIN_SNR_DB:g} dB is recommended. You are fighting '
                       f'shop noise of {ambient:.10g} dBA with open-back headphones.',
                       'Use closed-back headphones or in-ear monitors, or listen when the shop is quiet. Do not turn '
                       'the music up to cover the noise.')
    else:
        findings.judge('shop_noise', 'warn', f'{message}; at least {MIN_SNR_DB:g} dB is recommended.',
                       'Use headphones or tips with more isolation, check the seal, or listen when the shop is quiet. '
                       'Do not turn the music up to cover the noise.')
    if bleed >= NIOSH_LEVEL_DBA:
        findings.advise(f'The shop noise alone reaches the ear with {_cut(bleed)} dBA. It is not part of the dose '
                        'here. Wear hearing protection until the shop is quieter.')


def evaluate_hearing_dose(spec):
    """evaluate_hearing_dose(spec: dict) -> dict: the noise dose of a session and the shop noise that leaks in.

    Required are ``listening_level_dba``, the average level at the ear, ``session_minutes``, the total of one day, and
    ``headphone_style`` (``open_back``, ``closed_back``, ``iem_silicone`` or ``iem_foam``).

    Optional are ``ambient_shop_dba`` (55) and ``passive_isolation_db``, which is 2, 14, 20 or 28 for the four styles in
    this order.

    It fails with a NIOSH dose above 100 % or from 100 dBA. It warns with a dose above 50 %, more than 240 minutes, or
    music less than 10 dB above the shop noise. ``max_minutes_full_dose`` and ``max_minutes_half_dose`` come from the
    dose alone, are cut and not rounded up, and can be longer than the 240 minutes or even a day.
    """
    inputs, findings = _dose_inputs(spec), _Findings()
    level, minutes, style, ambient, isolation = inputs.values()
    niosh = _allowed_minutes(level, NIOSH_LEVEL_DBA, NIOSH_EXCHANGE_DB)
    osha = _allowed_minutes(level, OSHA_LEVEL_DBA, OSHA_EXCHANGE_DB)
    dose = _tidy(100 * minutes / niosh)
    full, half = (math.floor(niosh * percent / 100 * 1e6) / 1e6 for percent in (MAX_DOSE_PCT, TARGET_DOSE_PCT))
    bleed = _tidy(ambient - isolation)
    snr = _tidy(level - bleed)

    _judge_dose(findings, dose, level, minutes, half)
    message = f'The listening level is {level:.10g} dBA'
    if level >= MAX_LEVEL_DBA:
        findings.judge('listening_level', 'fail', f'{message}. From {MAX_LEVEL_DBA:g} dBA it can harm the hearing '
                       'within minutes.', f'Turn the level down, to {NIOSH_LEVEL_DBA:g} dBA or less.')
    else:
        findings.judge('listening_level', 'pass', message + '.')
    message = f'The session lasts {minutes:.10g} min'
    if minutes > PLAY_CAP_MIN:
        findings.judge('session_length', 'warn', f'{message}, more than the play cap of {PLAY_CAP_MIN:g} min.',
                       f'Keep the sessions of one day to {PLAY_CAP_MIN:g} min in total, with breaks in between.')
    else:
        findings.judge('session_length', 'pass', message + '.')
    _judge_bleed(findings, style, ambient, bleed, snr)

    return _report(
        'hearing_dose', findings, niosh_allowed_minutes=_tidy(niosh), niosh_dose_pct=dose,
        osha_allowed_minutes=_tidy(osha), osha_dose_pct=_tidy(100 * minutes / osha), max_minutes_full_dose=full,
        max_minutes_half_dose=half, bleed_dba=bleed, snr_db=snr, inputs=inputs)


# ---- nearfield workbench -------------------------------------------------------------------------
_WORKBENCH_FIELDS = ('listening_distance_m', 'desk_to_tweeter_m', 'desk_to_ear_m', 'driver_spacing_mm',
                     'monitor_spacing_m', 'speed_of_sound_mps')


def _workbench_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given = _object(spec, 'spec', _WORKBENCH_FIELDS)
    distance = _required_number(given, 'listening_distance_m', WORKBENCH_LIMITS, ' m')
    inputs = {
        'listening_distance_m': distance,
        'desk_to_tweeter_m': _required_number(given, 'desk_to_tweeter_m', WORKBENCH_LIMITS, ' m'),
        'desk_to_ear_m': _required_number(given, 'desk_to_ear_m', WORKBENCH_LIMITS, ' m'),
        'driver_spacing_mm': _optional_number(given, 'driver_spacing_mm', DEFAULT_DRIVER_SPACING_MM, WORKBENCH_LIMITS,
                                              ' mm'),
        'monitor_spacing_m': _optional_number(given, 'monitor_spacing_m', distance, WORKBENCH_LIMITS, ' m'),
        'speed_of_sound_mps': _optional_number(given, 'speed_of_sound_mps', DEFAULT_SPEED_OF_SOUND_MPS,
                                               WORKBENCH_LIMITS, ' m/s')}
    if not inputs['desk_to_tweeter_m'] and not inputs['desk_to_ear_m']:
        raise HeadphoneMonitorAdvisorError('spec: desk_to_tweeter_m or desk_to_ear_m must be above 0')
    return inputs


def _judge_notch(findings, notch, bounce):
    if notch is None:
        findings.judge('desk_bounce', 'pass', 'The path over the desk is as long as the direct one, so it cancels '
                                              'nothing.')
        return
    low, high = CRITICAL_BAND_HZ
    message = f'The reflection from the desk cancels the direct sound at about {_cut(notch, up=notch > high)} Hz'
    if low <= notch <= high:
        findings.judge('desk_bounce', 'warn', f'{message}, within {low:g} to {high:g} Hz, where it colours the sound '
                       'most. Every desk between a monitor and a listener does this.',
                       f'Weaken the reflection: put a desk mat or an absorber about {bounce:.2f} m in front of the '
                       'monitors, and use stands or pads that angle them at your ears. A thin mat only works at high '
                       'frequencies. Raising the monitors moves the notch down but does not remove it. Do not '
                       'fill the notch with EQ.')
    else:
        findings.judge('desk_bounce', 'pass', f'{message}, outside of {low:g} to {high:g} Hz, where it matters most.')


def plan_nearfield_workbench(spec):
    """plan_nearfield_workbench(spec: dict) -> dict: desk reflection, tilt, distance and stereo triangle.

    Required are ``listening_distance_m``, from a monitor to the listener along the desk, and the heights above the desk
    ``desk_to_tweeter_m`` and ``desk_to_ear_m``. One of the heights may be 0.

    Optional are ``driver_spacing_mm`` (130; from the centre of the woofer to the one of the tweeter),
    ``monitor_spacing_m`` (the listening distance) and ``speed_of_sound_mps`` (343).

    It never fails. It warns if the first cancellation is from 200 to 5000 Hz, which is so on most desks, if the
    listener is closer than 3 times the driver spacing, or if the spacing of the monitors is not 0.85 to 1.15 times the
    distance. ``tweeter_tilt_deg`` is positive if the monitor has to look up. ``reflection_point_m`` is where the desk
    reflects, measured from the monitor.
    """
    inputs, findings = _workbench_inputs(spec), _Findings()
    distance, tweeter, ear, drivers, spacing, speed = inputs.values()
    direct = math.hypot(distance, ear - tweeter)
    reflected = math.hypot(distance, ear + tweeter)
    delta = reflected - direct
    bounces = _tidy(delta) > 0
    notch = _tidy(speed / (2 * delta)) if bounces else None
    bounce = _tidy(distance * tweeter / (tweeter + ear)) if bounces else None
    tilt = _tidy(math.degrees(math.atan2(ear - tweeter, distance)))
    closest = _tidy(INTEGRATION_FACTOR * drivers / 1000)
    ratio = _tidy(spacing / distance)

    _judge_notch(findings, notch, bounce)
    message = f'The listener is {distance:.10g} m away'
    if _tidy(distance) < closest:
        findings.judge('driver_integration', 'warn', f'{message}, closer than the {closest:.10g} m that these two '
                       'drivers need to sum well.',
                       f'Sit at least {closest:.10g} m away, or use small or coaxial monitors.')
    else:
        findings.judge('driver_integration', 'pass', f'{message}; {closest:.10g} m or more is enough for the drivers '
                                                     'to sum well.')
    low, high = TRIANGLE_RATIO
    message = f'The monitors are {_cut(ratio, up=ratio > 1)} times the listening distance apart'
    if low <= ratio <= high:
        findings.judge('stereo_triangle', 'pass', message + '.')
    else:
        findings.judge('stereo_triangle', 'warn', f'{message}; {low:g} to {high:g} times is recommended. The stereo '
                       f"image {'collapses to the middle' if ratio < low else 'gets a hole in the middle'}.",
                       f'Put the monitors about {distance:.10g} m apart, as far as you sit from them.')
    if abs(tilt) >= TILT_ADVICE_DEG:
        findings.advise(f"Tilt the monitors {'up' if tilt > 0 else 'down'} by about {abs(tilt):.0f} degrees, so that "
                        'the tweeters point at your ears.')

    return _report(
        'nearfield_workbench', findings, direct_path_m=_tidy(direct), reflected_path_m=_tidy(reflected),
        path_difference_m=_tidy(delta), first_notch_hz=notch, first_peak_hz=_tidy(speed / delta) if bounces else None,
        reflection_point_m=bounce, tweeter_tilt_deg=tilt, min_integration_distance_m=closest,
        stereo_ratio=ratio, ideal_monitor_spacing_m=distance, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_SECTIONS = {'headphone_drive': evaluate_headphone_drive, 'hearing_dose': evaluate_hearing_dose,
             'nearfield_workbench': plan_nearfield_workbench}
_FIX_INPUTS = 'Correct the inputs and run the audit again; do not rely on this plan until then.'


def _reason(error):
    """What to say about an exception. An unexpected one may hold anything, so only its type is named."""
    return (error.message if isinstance(error, HeadphoneMonitorAdvisorError)
            else f'could not be evaluated ({type(error).__name__})')


def _audit_top(spec, findings):
    """The given sections. What is wrong with the top level is reported, and the rest is still judged."""
    if type(spec) is not dict:
        raise HeadphoneMonitorAdvisorError('the plan: must be an object')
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


def audit_headphone_monitor_plan(spec):
    """audit_headphone_monitor_plan(spec: dict) -> dict: judge a whole headphone and monitor plan; never raises.

    ``spec`` is {``headphone_drive``: a spec for evaluate_headphone_drive, ``hearing_dose``: one for
    evaluate_hearing_dose, ``nearfield_workbench``: one for plan_nearfield_workbench}. At least one is required.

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
    return _report('headphone_monitor_audit', findings, sections=sections)
