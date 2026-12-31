"""Driver excursion, port chuffing and voice-coil heat advisor for garage speakers and subwoofers (stdlib only).

``audit_driver_stress(...)`` judges one driver in one cabinet at one level, and gives a safe level, a high-pass and a
limiter. The parts are also there on their own: ``piston_area``, ``excursion_for_spl``, ``spl_for_excursion``,
``speed_of_sound``, ``port_area``, ``port_air_velocity``, ``recommend_port``, ``coil_temperature``,
``resistance_ratio``, ``power_compression``, ``recommend_highpass``, ``clamp_limiter``, ``assert_limiter``,
``list_presets``.

Every invalid value raises ``DriverExcursionAdvisorError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

Excursion, for a rigid piston that is small against the wavelength:

* p_rms = rho0 * omega^2 * Sd * X_peak / (Omega * r * sqrt(2)), and SPL = 20 log10(p_rms / 20 uPa). X_peak is one-way,
  omega = 2 pi f, r = 1 m and rho0 = 1.204 kg/m^3. Omega is 2 pi for ``half_space`` (floor or wall) and 4 pi for
  ``free_field``. Solved for the cone: X_peak = p_rms * Omega * r * sqrt(2) / (rho0 * omega^2 * Sd).
* So half the frequency needs four times the excursion, twice the pressure (+6.02 dB) needs twice, and ``half_space``
  needs half of ``free_field``. Walls and corners of a real garage add bass on top of this.
* ``frequency_hz`` is the lowest frequency that is played at the target level. 25 Hz at 100 dB takes a 12 inch driver
  about 12 mm in ``half_space``.
* Sd in cm^2 is best taken from the data sheet. From a nominal diameter it is pi / 4 * (fraction * diameter)^2, with an
  effective piston diameter of 0.80 of the nominal one up to 8 inch, 0.82 up to 14 inch and 0.85 above.
* 80 % of Xmax warns. Above 100 % of Xmax or of Xmech fails.
* In a ported cabinet the port helps the cone near the tuning Fb, and the closed-box excursion used here is then too
  high, which is cautious. Below about 0.7 Fb port and cone cancel and it is too low, so playing below 0.8 Fb warns.

Port air velocity:

* v_peak = 2 pi Fb * Sd * X_peak / Sp, with the total port area Sp: at Fb the port moves all the air that the cone would
  have to move in a closed box. X_peak is the one at ``frequency_hz``.
* Below Fb the port has to move more than that, because the cone works against it. So for a ``frequency_hz`` below Fb
  the audit multiplies the velocity by Fb / frequency_hz. With nothing lower at the target level, this is an upper
  estimate.
* Mach = v_peak / c, with c = 331.3 * sqrt(1 + T / 273.15) m/s for the ambient temperature T in C.
* From 17 m/s or Mach 0.05 warns (chuffing), from 34 m/s or Mach 0.10 fails (port compression), whichever comes first:
  that is Mach below 14.6 C and m/s above.

Voice-coil heat, in the steady state:

* T_coil = T_ambient + rated_coil_rise_c * P / P_rms. The rise at the rated power is 150 C unless given, a typical
  value and not one of the data sheet.
* R_hot / R_cold = 1 + alpha * (T_coil - 20 C), with alpha 0.00393 / C for ``copper`` and 0.00403 / C for ``aluminum``.
* Power compression = 10 log10(R_hot / R_cold) dB. This is the loss of electrical power at a constant voltage. The
  motor also gets less efficient, so the SPL can fall by up to twice as much, 20 log10(R_hot / R_cold); this is
  reported as ``worst_case_spl_loss_db``. A coil colder than 20 C has a small negative loss.
* From 2 dB of compression, or from 80 % of the rated power (a high duty), warns. Above the rated power, or from 200 C,
  fails.

Safe level and protection:

* The safe level is the highest one, rounded down to 0.1 dB, at which excursion, port and heat all pass. For the heat,
  ``continuous_power_w`` is taken as the power that the target level needs.
* High-pass: 0.8 Fb for ``ported`` and 20 Hz for ``sealed``, or the frequency at which the target level takes 80 % of
  Xmax, f * sqrt(X_peak / (0.8 Xmax)), if that is higher. So it is the same whichever frequency was audited. 500 Hz at
  most.
* Limiter: -1 dBFS, lowered by as much as the target is above the safe level, without counting on the high-pass. This
  assumes that 0 dBFS plays at the target level at the present gain. It is always from -12.0 to -0.1 dBFS; where
  -12 dBFS is not enough, the amplifier has to be turned down.

Limits, all inclusive: Sd 0.5 to 10000 cm^2, nominal diameter 0.5 to 34 inch, Xmax 0.1 to 100 mm, Xmech 0.1 to 200 mm,
SPL 40 to 160 dB, frequency 5 to 500 Hz, Fb 5 to 200 Hz, port area 0.1 to 10000 cm^2, port diameter 5 to 1000 mm, 1 to
16 ports, power 0.01 to 20000 W, ambient -40 to 80 C, rise at the rated power 50 to 250 C.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are taken
as stated.
"""
import argparse
import json
import math
import sys

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'sd_cm2': (0.5, 10000.0, 'cm^2'), 'nominal_diameter_in': (0.5, 34.0, 'inch'), 'xmax_mm': (0.1, 100.0, 'mm'),
    'xmech_mm': (0.1, 200.0, 'mm'), 'x_peak_mm': (1e-9, 1e11, 'mm'), 'target_spl_db': (40.0, 160.0, 'dB'),
    'frequency_hz': (5.0, 500.0, 'Hz'), 'fb_hz': (5.0, 200.0, 'Hz'), 'port_area_cm2': (0.1, 10000.0, 'cm^2'),
    'port_diameter_mm': (5.0, 1000.0, 'mm'), 'continuous_power_w': (0.01, 20000.0, 'W'),
    'rated_power_w': (0.01, 20000.0, 'W'), 'ambient_c': (-40.0, 80.0, 'C'), 'rated_coil_rise_c': (50.0, 250.0, 'C'),
    'coil_c': (-40.0, 1e9, 'C'), 'limiter_dbfs': (-1e6, 1e6, 'dBFS')}
MAX_PORTS = 16

AIR_DENSITY = 1.204                         # kg/m^3, dry air at 20 C
REFERENCE_PA = 20e-6
SOLID_ANGLES = {'half_space': 2 * math.pi, 'free_field': 4 * math.pi}
LOADINGS, DEFAULT_LOADING = tuple(SOLID_ANGLES), 'half_space'
ENCLOSURES = ('sealed', 'ported')
# (up to this nominal diameter in inch, effective piston diameter over nominal diameter)
PISTON_FRACTIONS = ((8.0, 0.80), (14.0, 0.82), (math.inf, 0.85))
INCH_MM = 25.4

# Judgements. A value exactly on a warning limit warns.
XMAX_WARN_PCT, EXCURSION_FAIL_PCT = 80.0, 100.0
PORT_WARN_MPS, PORT_FAIL_MPS = 17.0, 34.0
PORT_WARN_MACH, PORT_FAIL_MACH = 0.05, 0.10
COMPRESSION_WARN_DB, POWER_WARN_PCT, POWER_FAIL_PCT = 2.0, 80.0, 100.0
COIL_FAIL_C = 200.0

COIL_ALPHAS = {'copper': 0.00393, 'aluminum': 0.00403}
DEFAULT_COIL, COIL_REFERENCE_C = 'copper', 20.0
DEFAULT_AMBIENT_C, DEFAULT_COIL_RISE_C = 20.0, 150.0

SUBSONIC_FACTOR = 0.8                       # high-pass over tuning
SEALED_HIGHPASS_HZ, MAX_HIGHPASS_HZ, HIGHPASS_ORDER = 20.0, 500.0, 4
LIMITER_DBFS = (-12.0, -0.1)
DEFAULT_LIMITER_DBFS = -1.0

PRESETS = {
    'bookshelf_6_5_45hz_no_hpf': {
        'description': '6.5 inch bookshelf speaker that gets bass down to 45 Hz',
        'enclosure': 'ported', 'sd_cm2': 135.0, 'xmax_mm': 5.0, 'xmech_mm': 10.0, 'target_spl_db': 95.0,
        'frequency_hz': 45.0, 'fb_hz': 50.0, 'port_diameter_mm': 50.8, 'port_count': 1, 'continuous_power_w': 20.0,
        'rated_power_w': 60.0},
    'bookshelf_6_5_80hz_hpf': {
        'description': 'the same bookshelf speaker with an 80 Hz high-pass',
        'enclosure': 'ported', 'sd_cm2': 135.0, 'xmax_mm': 5.0, 'xmech_mm': 10.0, 'target_spl_db': 95.0,
        'frequency_hz': 80.0, 'fb_hz': 50.0, 'port_diameter_mm': 50.8, 'port_count': 1, 'continuous_power_w': 20.0,
        'rated_power_w': 60.0},
    'sub_12_ported_3in_port': {
        'description': '12 inch subwoofer with one 3 inch port',
        'enclosure': 'ported', 'sd_cm2': 480.0, 'xmax_mm': 14.0, 'xmech_mm': 22.0, 'target_spl_db': 102.0,
        'frequency_hz': 30.0, 'fb_hz': 28.0, 'port_diameter_mm': 76.2, 'port_count': 1, 'continuous_power_w': 100.0,
        'rated_power_w': 300.0},
    'sub_12_ported_4in_port': {
        'description': 'the same subwoofer with one 4 inch port',
        'enclosure': 'ported', 'sd_cm2': 480.0, 'xmax_mm': 14.0, 'xmech_mm': 22.0, 'target_spl_db': 102.0,
        'frequency_hz': 30.0, 'fb_hz': 28.0, 'port_diameter_mm': 101.6, 'port_count': 1, 'continuous_power_w': 100.0,
        'rated_power_w': 300.0},
}

ASSUMPTIONS = (
    'The cone is a rigid piston, small against the wavelength, and the excursion is the one-way peak of a sine.',
    'No room gain, equalizer, distortion or nonlinear suspension is counted, and the air has the density of 20 C.',
    'A ported cabinet is judged with the closed-box excursion, and the port moves all of that air at its tuning.',
    'The coil temperature is the steady state of a linear model from the rated power, not a measurement.',
    'The stated continuous power is what the target level needs, and 0 dBFS plays at the target level.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data '
               'sheet nor a measurement. Start quietly, and turn down at once if a driver rattles, bottoms out or '
               'smells.')


class DriverExcursionAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a DriverExcursionAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise DriverExcursionAdvisorError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0               # no -0.0


def _count(value, name):
    if type(value) is not int or not 1 <= value <= MAX_PORTS:
        raise DriverExcursionAdvisorError(f'{name}: must be a whole number from 1 to {MAX_PORTS}')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise DriverExcursionAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _required(value, name):
    if value is None:
        raise DriverExcursionAdvisorError(f'{name}: is required', 'missing_field')
    return _number(value, name)


def _conflict(name, other):
    raise DriverExcursionAdvisorError(f'{name}: cannot be given together with {other}', 'conflict')


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _db(ratio):
    return 20 * math.log10(ratio)


def _above(value, step=1.0):
    """The next multiple of ``step`` that is clearly above ``value``."""
    return (math.floor(value / step + 1e-3) + 1) * step


# ---- excursion -----------------------------------------------------------------------------------
def piston_area(nominal_diameter_in):
    """Sd in cm^2, estimated from the nominal diameter with the typical fractions of ``PISTON_FRACTIONS``."""
    nominal = _number(nominal_diameter_in, 'nominal_diameter_in')
    fraction = next(part for limit, part in PISTON_FRACTIONS if nominal <= limit)
    return math.pi / 4 * (fraction * nominal * INCH_MM / 10) ** 2


def _pressure_per_metre(frequency_hz, sd_cm2, loading):
    """The RMS pressure in Pa at 1 m for each metre of peak excursion."""
    omega = 2 * math.pi * _number(frequency_hz, 'frequency_hz')
    area = _number(sd_cm2, 'sd_cm2') * 1e-4
    return AIR_DENSITY * omega ** 2 * area / (SOLID_ANGLES[_choice(loading, 'loading', LOADINGS)] * math.sqrt(2))


def excursion_for_spl(target_spl_db, frequency_hz, sd_cm2, loading=DEFAULT_LOADING):
    """The one-way peak excursion in mm that gives a level at 1 m."""
    pressure = REFERENCE_PA * 10 ** (_number(target_spl_db, 'target_spl_db') / 20)
    return 1000 * pressure / _pressure_per_metre(frequency_hz, sd_cm2, loading)


def spl_for_excursion(x_peak_mm, frequency_hz, sd_cm2, loading=DEFAULT_LOADING):
    """The level in dB at 1 m for a one-way peak excursion."""
    metres = _number(x_peak_mm, 'x_peak_mm') / 1000
    return _db(metres * _pressure_per_metre(frequency_hz, sd_cm2, loading) / REFERENCE_PA)


# ---- port ----------------------------------------------------------------------------------------
def speed_of_sound(ambient_c=DEFAULT_AMBIENT_C):
    """c = 331.3 * sqrt(1 + T / 273.15) in m/s."""
    return 331.3 * math.sqrt(1 + _number(ambient_c, 'ambient_c') / 273.15)


def port_area(port_diameter_mm, port_count=1):
    """The total area in cm^2 of equal round ports."""
    return _count(port_count, 'port_count') * math.pi / 4 * (_number(port_diameter_mm, 'port_diameter_mm') / 10) ** 2


def port_air_velocity(x_peak_mm, sd_cm2, fb_hz, port_area_cm2):
    """The peak air velocity in m/s, 2 pi Fb * Sd * X_peak / Sp."""
    ratio = _number(sd_cm2, 'sd_cm2') / _number(port_area_cm2, 'port_area_cm2')
    return 2 * math.pi * _number(fb_hz, 'fb_hz') * ratio * _number(x_peak_mm, 'x_peak_mm') / 1000


def _quiet_velocity(ambient_c):
    """The lowest velocity in m/s that warns."""
    return min(PORT_WARN_MPS, PORT_WARN_MACH * speed_of_sound(ambient_c))


def recommend_port(x_peak_mm, sd_cm2, fb_hz, ambient_c=DEFAULT_AMBIENT_C, port_diameter_mm=None):
    """The smallest ports that stay below the warning limit, for 1 to 4 ports.

    With ``port_diameter_mm``, ``min_count`` is how many ports of this diameter it takes.
    """
    limit = _quiet_velocity(ambient_c)
    area = port_air_velocity(x_peak_mm, sd_cm2, fb_hz, 1.0) / limit      # the velocity in 1 cm^2, over the limit
    options = []
    for count in range(1, 5):
        diameter = _above(20 * math.sqrt(area / count / math.pi))
        options.append({'count': count, 'min_diameter_mm': diameter, 'min_diameter_in': _tidy(diameter / INCH_MM, 2)})
    return {'max_velocity_mps': _tidy(limit), 'min_area_cm2': _tidy(area), 'options': options,
            'min_count': None if port_diameter_mm is None else int(_above(area / port_area(port_diameter_mm)))}


# ---- voice coil ----------------------------------------------------------------------------------
def coil_temperature(continuous_power_w, rated_power_w, ambient_c=DEFAULT_AMBIENT_C,
                     rated_coil_rise_c=DEFAULT_COIL_RISE_C):
    """The steady coil temperature in C; the rise is proportional to the power."""
    share = _number(continuous_power_w, 'continuous_power_w') / _number(rated_power_w, 'rated_power_w')
    return _number(ambient_c, 'ambient_c') + _number(rated_coil_rise_c, 'rated_coil_rise_c') * share


def resistance_ratio(coil_c, coil_material=DEFAULT_COIL):
    """R_hot / R_cold = 1 + alpha * (T_coil - 20 C)."""
    alpha = COIL_ALPHAS[_choice(coil_material, 'coil_material', COIL_ALPHAS)]
    return 1 + alpha * (_number(coil_c, 'coil_c') - COIL_REFERENCE_C)


def power_compression(coil_c, coil_material=DEFAULT_COIL):
    """10 log10(R_hot / R_cold) in dB, the loss of electrical power at a constant voltage."""
    return 10 * math.log10(resistance_ratio(coil_c, coil_material))


def _cool_power(rated, ambient, rise, material):
    """The lowest power in W that warns: at 80 % of the rating or at 2 dB of compression."""
    warm = COIL_REFERENCE_C + (10 ** (COMPRESSION_WARN_DB / 10) - 1) / COIL_ALPHAS[material]
    return rated * min(POWER_WARN_PCT / 100, (warm - ambient) / rise)


# ---- protection ----------------------------------------------------------------------------------
def clamp_limiter(limiter_dbfs):
    """The nearest ceiling from -12.0 to -0.1 dBFS."""
    return max(LIMITER_DBFS[0], min(LIMITER_DBFS[1], _number(limiter_dbfs, 'limiter_dbfs')))


def assert_limiter(limiter_dbfs):
    """Return the ceiling, or raise if it is not from -12.0 to -0.1 dBFS."""
    if type(limiter_dbfs) not in (int, float) or not LIMITER_DBFS[0] <= limiter_dbfs <= LIMITER_DBFS[1]:
        raise DriverExcursionAdvisorError(
            f'limiter_dbfs: must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS', 'unsafe_limiter')
    return float(limiter_dbfs)


def recommend_highpass(x_peak_mm, xmax_mm, frequency_hz, enclosure, fb_hz=None):
    """The high-pass in Hz, rounded to 0.1 Hz, that keeps the cone in range; see the top of the module."""
    share = _number(x_peak_mm, 'x_peak_mm') / (XMAX_WARN_PCT / 100 * _number(xmax_mm, 'xmax_mm'))
    excursion_hz = _number(frequency_hz, 'frequency_hz') * math.sqrt(share)
    if _choice(enclosure, 'enclosure', ENCLOSURES) == 'ported':
        base = SUBSONIC_FACTOR * _required(fb_hz, 'fb_hz')
    else:
        base = SEALED_HIGHPASS_HZ
    return min(MAX_HIGHPASS_HZ, _tidy(math.ceil(max(base, excursion_hz) * 10 - 1e-6) / 10, 1))


# ---- audit ---------------------------------------------------------------------------------------
class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.findings = [], []

    def judge(self, name, level, message, advice=None):
        self.checks.append({'name': name, 'status': level, 'message': message})
        if level != 'pass':
            self.findings.append({'check': name, 'severity': level, 'message': message, 'recommendation': advice})

    def texts(self, level):
        return [item['message'] for item in self.findings if item['severity'] == level]

    def status(self):
        return 'fail' if self.texts('fail') else 'warn' if self.findings else 'pass'


def _judge_excursion(findings, part, frequency):
    used, highest = part['xmax_utilization_pct'], part['xmax_limited_spl_db']
    level = 'fail' if used > EXCURSION_FAIL_PCT else 'warn' if used >= XMAX_WARN_PCT else 'pass'
    findings.judge('excursion', level, f"The cone moves {part['x_peak_mm']:.2f} mm one-way at {frequency:g} Hz, "
                   f"{used:.1f} % of Xmax ({part['xmax_mm']:g} mm).",
                   f'Stay well below {highest:.1f} dB at {frequency:g} Hz, raise the high-pass, or use more or larger '
                   'drivers.')
    used = part['xmech_utilization_pct']
    if used is not None:
        findings.judge('mechanical_limit', 'fail' if used > EXCURSION_FAIL_PCT else 'pass',
                       f"The cone uses {used:.1f} % of Xmech ({part['xmech_mm']:g} mm).",
                       'Turn down now: beyond Xmech the coil hits the back plate or the suspension tears.')


def _judge_port(findings, part, frequency):
    velocity, mach, fb = part['peak_velocity_mps'], part['mach'], part['fb_hz']
    level = ('fail' if velocity >= PORT_FAIL_MPS or mach >= PORT_FAIL_MACH else
             'warn' if velocity >= PORT_WARN_MPS or mach >= PORT_WARN_MACH else 'pass')
    advice = None
    if level != 'pass':
        wanted = part['recommended_port']
        one, two = wanted['options'][:2]
        advice = (f"Use at least {wanted['min_area_cm2']:.0f} cm^2 of port: one of {one['min_diameter_mm']:g} mm or "
                  f"two of {two['min_diameter_mm']:g} mm. ")
        if wanted['min_count'] is not None:
            advice += (f"With the present {part['port_diameter_mm']:g} mm it takes {wanted['min_count']}. ")
        advice += 'A larger port has to be longer for the same tuning.'
    findings.judge('port_velocity', level,
                   f'The air in the port reaches {velocity:.1f} m/s (Mach {mach:.3f}) at '
                   f'{min(fb, frequency):g} Hz.', advice)
    if frequency < SUBSONIC_FACTOR * fb * (1 - 1e-9):
        findings.judge('tuning', 'warn', f'{frequency:g} Hz is below {SUBSONIC_FACTOR:g} of the tuning of {fb:g} Hz, '
                       'where the port no longer holds the cone. The real excursion is higher than stated.',
                       f'Put a high-pass at {SUBSONIC_FACTOR * fb:.1f} Hz or above.')
    else:
        findings.judge('tuning', 'pass', f'{frequency:g} Hz is in the range that the tuning of {fb:g} Hz supports.')


def _judge_heat(findings, part):
    used, coil, loss = part['power_utilization_pct'], part['coil_c'], part['compression_db']
    findings.judge('thermal_power', 'fail' if used > POWER_FAIL_PCT else 'warn' if used >= POWER_WARN_PCT else 'pass',
                   f"{part['continuous_power_w']:g} W continuous is {used:.1f} % of the rated "
                   f"{part['rated_power_w']:g} W.",
                   'Reduce the continuous power, give the driver pauses to cool, or share the power among more '
                   'drivers.')
    findings.judge('coil_temperature', 'fail' if coil >= COIL_FAIL_C else 'pass',
                   f'The voice coil settles near {coil:.0f} C.',
                   f'Turn down: from {COIL_FAIL_C:g} C the adhesive and the insulation of the coil fail.')
    findings.judge('power_compression', 'warn' if loss >= COMPRESSION_WARN_DB else 'pass',
                   f'The hot coil costs {loss:.2f} dB of power.',
                   'Do not turn up to make up for it, which only adds heat. Use a more efficient or a second driver.')


def _merge_preset(preset, given):
    """The stated values over those of the preset. A stated value also replaces its alternatives in the preset."""
    if preset is None:
        return given
    base = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
    del base['description']
    stated = {name: value for name, value in given.items() if value is not None}
    if 'nominal_diameter_in' in stated:
        base.pop('sd_cm2', None)
    if 'port_area_cm2' in stated:
        base.pop('port_diameter_mm', None)
        base.pop('port_count', None)
    if stated.get('enclosure') == 'sealed':
        for name in ('fb_hz', 'port_diameter_mm', 'port_count'):
            base.pop(name, None)
    return {**given, **base, **stated}


def _port_inputs(values, enclosure):
    """(Fb, total area, diameter or None, count or None), or None for a sealed cabinet."""
    names = ('fb_hz', 'port_area_cm2', 'port_diameter_mm', 'port_count')
    fb, area, diameter, count = (values[name] for name in names)
    if enclosure == 'sealed':
        for name in names:
            if values[name] is not None:
                _conflict(name, 'a sealed enclosure')
        return None
    fb = _required(fb, 'fb_hz')
    if area is not None:
        for name in ('port_diameter_mm', 'port_count'):
            if values[name] is not None:
                _conflict(name, 'port_area_cm2')
        return fb, _number(area, 'port_area_cm2'), None, None
    if diameter is None:
        raise DriverExcursionAdvisorError('port_area_cm2: is required for a ported enclosure, or port_diameter_mm',
                                          'missing_field')
    count = 1 if count is None else count
    return fb, port_area(diameter, count), float(diameter), count


def _protection(target, safe_spl, highpass):
    wanted = min(DEFAULT_LIMITER_DBFS, DEFAULT_LIMITER_DBFS - (target - safe_spl))
    limiter = assert_limiter(clamp_limiter(_tidy(wanted, 1)))
    return {'highpass_hz': highpass, 'highpass_order': HIGHPASS_ORDER, 'limiter_dbfs': limiter,
            'limiter_sufficient': _tidy(wanted, 1) >= LIMITER_DBFS[0],
            'filters': {
                'driver_highpass': {'type': 'BiquadCombo', 'parameters': {
                    'type': 'ButterworthHighpass', 'freq': highpass, 'order': HIGHPASS_ORDER}},
                'driver_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}}}


def audit_driver_stress(*, preset=None, enclosure=None, sd_cm2=None, nominal_diameter_in=None, xmax_mm=None,
                        xmech_mm=None, target_spl_db=None, frequency_hz=None, loading=None, fb_hz=None,
                        port_area_cm2=None, port_diameter_mm=None, port_count=None, continuous_power_w=None,
                        rated_power_w=None, coil_material=None, ambient_c=None, rated_coil_rise_c=None):
    """Judge excursion, port noise and heat of one driver, and return a report that is plain JSON.

    Required, from the arguments or a ``preset``, are ``enclosure``, one of ``sd_cm2`` and ``nominal_diameter_in``,
    ``xmax_mm``, ``target_spl_db`` at 1 m, ``frequency_hz``, ``continuous_power_w`` and ``rated_power_w``. ``ported``
    also needs ``fb_hz`` and either ``port_area_cm2``, the total, or ``port_diameter_mm`` with an optional
    ``port_count``; ``sealed`` takes none of these. None stands for a value that is not given. Raises ValueError for
    invalid values.
    """
    values = _merge_preset(preset, {
        'enclosure': enclosure, 'sd_cm2': sd_cm2, 'nominal_diameter_in': nominal_diameter_in, 'xmax_mm': xmax_mm,
        'xmech_mm': xmech_mm, 'target_spl_db': target_spl_db, 'frequency_hz': frequency_hz, 'loading': loading,
        'fb_hz': fb_hz, 'port_area_cm2': port_area_cm2, 'port_diameter_mm': port_diameter_mm, 'port_count': port_count,
        'continuous_power_w': continuous_power_w, 'rated_power_w': rated_power_w, 'coil_material': coil_material,
        'ambient_c': ambient_c, 'rated_coil_rise_c': rated_coil_rise_c})

    def default(name, fallback):
        return fallback if values[name] is None else values[name]

    if values['enclosure'] is None:
        raise DriverExcursionAdvisorError('enclosure: is required', 'missing_field')
    enclosure = _choice(values['enclosure'], 'enclosure', ENCLOSURES)
    loading = _choice(default('loading', DEFAULT_LOADING), 'loading', LOADINGS)
    material = _choice(default('coil_material', DEFAULT_COIL), 'coil_material', COIL_ALPHAS)
    if values['nominal_diameter_in'] is not None:
        if values['sd_cm2'] is not None:
            _conflict('nominal_diameter_in', 'sd_cm2')
        sd, sd_source = piston_area(values['nominal_diameter_in']), 'nominal_diameter_in'
    elif values['sd_cm2'] is None:
        raise DriverExcursionAdvisorError('sd_cm2: is required, or nominal_diameter_in', 'missing_field')
    else:
        sd, sd_source = _number(values['sd_cm2'], 'sd_cm2'), 'sd_cm2'
    xmax = _required(values['xmax_mm'], 'xmax_mm')
    xmech = None if values['xmech_mm'] is None else _number(values['xmech_mm'], 'xmech_mm')
    if xmech is not None and xmech < xmax:
        raise DriverExcursionAdvisorError(f'xmech_mm: must be at least xmax_mm, which is {xmax:g} mm')
    target, frequency, power, rated = (_required(values[name], name) for name in (
        'target_spl_db', 'frequency_hz', 'continuous_power_w', 'rated_power_w'))
    ambient = _number(default('ambient_c', DEFAULT_AMBIENT_C), 'ambient_c')
    rise = _number(default('rated_coil_rise_c', DEFAULT_COIL_RISE_C), 'rated_coil_rise_c')
    port = _port_inputs(values, enclosure)

    # Judged as reported, so that a rounding error does not decide.
    x_peak = excursion_for_spl(target, frequency, sd, loading)
    excursion = {
        'x_peak_mm': _tidy(x_peak), 'xmax_mm': xmax, 'xmech_mm': xmech, 'sd_cm2': _tidy(sd), 'sd_source': sd_source,
        'xmax_utilization_pct': _tidy(100 * x_peak / xmax),
        'xmech_utilization_pct': None if xmech is None else _tidy(100 * x_peak / xmech),
        'xmax_limited_spl_db': _tidy(spl_for_excursion(xmax, frequency, sd, loading))}
    spl_limits = {'excursion': target + _db(XMAX_WARN_PCT / 100 * xmax / x_peak), 'port_velocity': None,
                  'thermal': target + 10 * math.log10(_cool_power(rated, ambient, rise, material) / power)}
    velocity_part = None
    if port is not None:
        fb, area, diameter, count = port
        x_port = x_peak * max(1.0, fb / frequency)                  # below Fb the port moves more than the total
        velocity = port_air_velocity(x_port, sd, fb, 1.0) / area    # so that many large ports are no invalid area
        sound = speed_of_sound(ambient)
        velocity_part = {
            'peak_velocity_mps': _tidy(velocity), 'mach': _tidy(velocity / sound), 'speed_of_sound_mps': _tidy(sound),
            'fb_hz': fb, 'port_area_cm2': _tidy(area), 'port_diameter_mm': diameter, 'port_count': count,
            'recommended_port': recommend_port(x_port, sd, fb, ambient, diameter)}
        spl_limits['port_velocity'] = target + _db(_quiet_velocity(ambient) / velocity)
    coil = coil_temperature(power, rated, ambient, rise)
    loss = power_compression(coil, material)
    thermal = {
        'continuous_power_w': power, 'rated_power_w': rated, 'power_utilization_pct': _tidy(100 * power / rated),
        'coil_material': material, 'ambient_c': ambient, 'rated_coil_rise_c': rise,
        'coil_rise_c': _tidy(coil - ambient), 'coil_c': _tidy(coil), 'reference_c': COIL_REFERENCE_C,
        'resistance_ratio': _tidy(resistance_ratio(coil, material)), 'compression_db': _tidy(loss),
        'worst_case_spl_loss_db': _tidy(2 * loss)}

    findings = _Findings()
    _judge_excursion(findings, excursion, frequency)
    if velocity_part is not None:
        _judge_port(findings, velocity_part, frequency)
    _judge_heat(findings, thermal)

    spl_limits = {name: None if value is None else _tidy(math.floor(value * 10 - 1e-3) / 10, 1)
                  for name, value in spl_limits.items()}
    limited_by = min((name for name in spl_limits if spl_limits[name] is not None), key=spl_limits.get)
    safe_spl = spl_limits[limited_by]
    highpass = recommend_highpass(x_peak, xmax, frequency, enclosure, None if port is None else port[0])
    protection = _protection(target, safe_spl, highpass)

    failed = [item for item in findings.findings if item['severity'] == 'fail']
    recommendations = [item['recommendation'] for item in failed]
    recommendations += [item['recommendation'] for item in findings.findings if item not in failed]
    if safe_spl < target:
        recommendations.append(f'Play at most {safe_spl:.1f} dB at 1 m instead of {target:g} dB.')
    recommendations.append(f'Set a high-pass of order {HIGHPASS_ORDER} at {highpass:g} Hz and a limiter at '
                           f"{protection['limiter_dbfs']:g} dBFS in CamillaDSP.")
    if not protection['limiter_sufficient']:
        recommendations.append('The limiter alone is not enough. Turn the amplifier down too: the whole reduction is '
                               f'{target - safe_spl:.1f} dB.')
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': 'driver_stress_audit', 'applied': False,
            'live_sound_changed': False, 'ok': status != 'fail', 'status': status,
            'inputs': {'preset': preset, 'enclosure': enclosure, 'loading': loading, 'target_spl_db': target,
                       'frequency_hz': frequency},
            'excursion': excursion, 'port_velocity': velocity_part, 'thermal': thermal,
            'safe_max_spl_db': safe_spl, 'spl_limits_db': spl_limits, 'limited_by': limited_by,
            'protection': protection, 'checks': findings.checks, 'findings': findings.findings,
            'recommendations': recommendations, 'warnings': findings.texts('warn'),
            'violations': findings.texts('fail'), 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


def list_presets():
    """The values of all presets by name."""
    return {name: dict(values) for name, values in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<26} {values['description']}" for name, values in PRESETS.items())])


def _report_text(report):
    excursion, port, thermal = report['excursion'], report['port_velocity'], report['thermal']
    air = 'not applicable (sealed)' if port is None else f"{port['peak_velocity_mps']:.1f} m/s, Mach {port['mach']:.3f}"
    lines = [f"Driver stress: {report['status'].upper()}",
             f"  Excursion          {excursion['x_peak_mm']:.2f} mm, {excursion['xmax_utilization_pct']:.1f} % of Xmax",
             f"  Xmax-limited SPL   {excursion['xmax_limited_spl_db']:.1f} dB at 1 m",
             f'  Port air velocity  {air}',
             f"  Voice coil         {thermal['coil_c']:.0f} C, {thermal['compression_db']:.2f} dB power compression",
             f"  Safe maximum SPL   {report['safe_max_spl_db']:.1f} dB at 1 m, limited by {report['limited_by']}",
             f"  High-pass          {report['protection']['highpass_hz']:g} Hz",
             f"  Limiter            {report['protection']['limiter_dbfs']:g} dBFS", 'Checks:']
    lines += [f"  [{check['status']}] {check['name']}: {check['message']}" for check in report['checks']]
    for title, name in (('Recommendations:', 'recommendations'), ('Assumptions:', 'assumptions')):
        lines += [title, *(f'  - {text}' for text in report[name])]
    return '\n'.join([*lines, report['safety_note']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.driver_excursion_advisor', allow_abbrev=False,
        description='Estimate cone excursion, port noise and voice-coil heat of a speaker driver. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    parser.add_argument('--preset', help=f"{', '.join(PRESETS)}; other options replace its values")
    parser.add_argument('--enclosure', help=', '.join(ENCLOSURES))
    for flag, name, text in (
            ('--sd', 'sd_cm2', 'cone area Sd in cm^2'),
            ('--diameter', 'nominal_diameter_in', 'nominal driver diameter in inch, instead of --sd'),
            ('--xmax', 'xmax_mm', 'one-way linear excursion in mm'),
            ('--xmech', 'xmech_mm', 'one-way mechanical limit in mm (optional)'),
            ('--spl', 'target_spl_db', 'target level in dB at 1 m'),
            ('--frequency', 'frequency_hz', 'lowest frequency at that level in Hz'),
            ('--fb', 'fb_hz', 'port tuning in Hz'),
            ('--port-area', 'port_area_cm2', 'total port area in cm^2'),
            ('--port-diameter', 'port_diameter_mm', 'port diameter in mm, instead of --port-area'),
            ('--power', 'continuous_power_w', 'continuous power in W'),
            ('--rated-power', 'rated_power_w', 'thermal RMS rating of the driver in W'),
            ('--ambient', 'ambient_c', f'garage temperature in C (default {DEFAULT_AMBIENT_C:g})'),
            ('--coil-rise', 'rated_coil_rise_c',
             f'coil temperature rise in C at the rated power (default {DEFAULT_COIL_RISE_C:g})')):
        parser.add_argument(flag, dest=name, type=float, metavar='N', help=text)
    parser.add_argument('--port-count', type=int, metavar='N', help='number of equal ports (default 1)')
    parser.add_argument('--loading', help=f"{', '.join(LOADINGS)} (default {DEFAULT_LOADING})")
    parser.add_argument('--coil', dest='coil_material', help=f"{', '.join(COIL_ALPHAS)} (default {DEFAULT_COIL})")
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    return parser


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json, listing = options.pop('json'), options.pop('list_presets')
    if listing:
        print(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        report = audit_driver_stress(**options)
    except DriverExcursionAdvisorError as error:
        if as_json:
            print(json.dumps(error_payload(error), indent=2, allow_nan=False))
        else:
            print(f'error: {error.message}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
