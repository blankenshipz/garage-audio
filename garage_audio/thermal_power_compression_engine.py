"""Voice-coil and magnet heating with two time constants, power compression, SPL derating and a safe drive (stdlib only).

``analyze_thermal(...)`` judges one driver, one drive and one session and returns plain JSON. It takes the fields of
``ThermalInputs`` and an optional ``preset``. The parts are also there on their own: ``rms_power``, ``wire_alpha``,
``hot_resistance``, ``compression_loss_db``, ``spl_loss_db``, ``steady_state``, ``simulate``, ``trajectory``,
``max_rms_power``, ``safe_drive``, ``thermal_verdict``, ``compare_setups``, ``thresholds``, ``build_dsp_config``,
``render_yaml`` and ``parse_json``. Every invalid value raises ``ThermalPowerCompressionError``, a ``ValueError``.

Drive
    P_rms = P_peak * 10^(-crest_db / 10) * 10^(trim_db / 10). ``peak_power_w`` is the peak power of the amplifier for a
    signal at 0 dBFS, into Re_20. The amplifier holds its voltage: V^2 = P_rms * Re_20. An existing limiter is not
    counted as cooling, because it lowers the average of the music by less than its peaks.

Heat, from the coil to the magnet structure to the air
    Re(T)          = Re_20 * (1 + alpha * (T - 20 C)),  alpha 0.00393 / C for copper, 0.00403 / C for aluminum
    P(T_vc)        = V^2 / Re(T_vc)
    tau_vc  * dT_vc  / dt = T_mag + P(T_vc) * R_vc  - T_vc       the coil: seconds, on top of the magnet
    tau_mag * dT_mag / dt = T_amb + P(T_vc) * R_mag - T_mag      the magnet: slow heat soak over the session

    Both nodes start at ambient temperature. In the steady state T_vc = T_amb + P(T_vc) * (R_vc + R_mag), which is a
    quadratic equation and is solved exactly. A hot coil takes less power, so there is always exactly one solution.

    The curve is integrated with SDIRK2, an L-stable method of second order whose implicit stages are solved exactly. It
    stays stable at any step, so the steps start at a share of tau_vc and grow with time. For tau_mag of at least
    6 * tau_vc, as in every real driver, both temperatures rise monotonically. If the two are closer, the coil can pass
    its steady state slightly; every judgement therefore uses the peak of the session and not its end. A peak between
    two steps is read from the cubic through both. The safe power aims 0.05 C below the limit, which is more than the
    error of the integration.

Losses
    ``compression_db``  10 * log10(Re(T) / Re_20): the loss of electrical power at a constant voltage.
    ``spl_loss_db``     20 * log10(Re(T) / Re_20): the loss of level. The current falls with Re, and so does the
                        efficiency, thus above the resonance the SPL loses twice the dB of the power. The derated SPL
                        uses this one, the worst case. Both are negative for a coil below 20 C.

Limits by former, in C (warn, max). These are typical values; the data sheet of the driver comes first.
    paper 100 / 130    aluminum 150 / 185    kapton (also polyimide) 160 / 200    fiberglass 180 / 230

Verdict, the worst of all findings
    FAIL  peak T_vc >= T_max; compression >= 4 dB; P_rms > 1.5 * rated
    WARN  peak T_vc >= T_warn; steady state >= T_max; compression >= 2.5 dB; P_rms > rated; magnet >= 80 C; Re more
          than 25 % above Re_20 with a passive crossover (``passive_crossover_hz``)
    PASS  everything else

Bounds: ambient -20 to 55 C, which covers an unheated garage in winter and a closed one in summer; session 1 to 240 min.
All gains are cut-only, a limiter is from -12.0 to -0.1 dBFS, a sweep at most -12 dBFS, a direct identify tone at most
-20 dBFS, a bi-amped tweeter has a high-pass at 800 Hz or above, and a subwoofer delay is from 0 to 20 ms.

Read-only: nothing here plays sound, opens a device or changes a setting.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import decimal
import functools
import json
import math
import os
import re
import sys
from typing import Optional

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'thermal_power_compression'

REFERENCE_C = 20.0
WIRE_ALPHAS = {'copper': 0.00393, 'aluminum': 0.00403}
FORMER_LIMITS_C = {'paper': (100.0, 130.0), 'aluminum': (150.0, 185.0), 'kapton': (160.0, 200.0),
                   'polyimide': (160.0, 200.0), 'fiberglass': (180.0, 230.0)}
PROGRAM_CREST_DB = {'test_tone': 3.0, 'compressed': 6.0, 'rock': 10.0, 'acoustic': 14.0}
ROLES = ('woofer', 'subwoofer', 'fullrange', 'tweeter')
MODES = ('stereo', 'biamp')
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'peak_power_w': (0.01, 20000.0, 'W'), 'rated_power_w': (0.5, 20000.0, 'W'), 're_20_ohm': (0.1, 100.0, 'ohm'),
    'r_th_vc_c_per_w': (0.01, 20.0, 'C/W'), 'r_th_mag_c_per_w': (0.01, 20.0, 'C/W'),
    'tau_vc_s': (0.5, 600.0, 's'), 'tau_mag_s': (30.0, 36000.0, 's'), 'sensitivity_db': (70.0, 115.0, 'dB'),
    'crest_factor_db': (0.0, 24.0, 'dB'), 'ambient_c': (-20.0, 55.0, 'C'), 'session_minutes': (1.0, 240.0, 'min'),
    'trim_db': (-60.0, 0.0, 'dB'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'sweep_dbfs': (-60.0, -12.0, 'dBFS'),
    'identify_dbfs': (-60.0, -20.0, 'dBFS'), 'qes': (0.05, 10.0, ''), 'qms': (0.1, 100.0, ''),
    'passive_crossover_hz': (20.0, 20000.0, 'Hz')}
DSP_LIMITS = {
    'tweeter_hpf_hz': (800.0, 8000.0, 'Hz'), 'sub_delay_ms': (0.0, 20.0, 'ms'), 'sub_lowpass_hz': (40.0, 200.0, 'Hz'),
    'shelf_gain_db': (-12.0, 0.0, 'dB'), 'shelf_hz': (20.0, 500.0, 'Hz'), 'shelf_q': (0.1, 0.7071, '')}
PEQ_LIMITS = {'freq_hz': (20.0, 20000.0, 'Hz'), 'gain_db': (-24.0, 0.0, 'dB'), 'q': (0.1, 10.0, '')}
MATH_LIMITS = {'coil_c': (-100.0, 20000.0, 'C'), 'power_w': (0.0, 1e6, 'W'), 'time_s': (0.0, 14400.0, 's'),
               'step_minutes': (0.5, 240.0, 'min'), 'loss_db': (-100.0, 100.0, 'dB'), 'any_c': (-100.0, 1e6, 'C')}
MAX_PEQ = 16
PLAY_CAP_MIN = 240.0

SEVERITIES = ('PASS', 'WARN', 'FAIL')
WARN_COMPRESSION_DB, FAIL_COMPRESSION_DB = 2.5, 4.0
FAIL_POWER_RATIO = 1.5
MAGNET_WARN_C = 80.0                        # an ordinary neodymium grade starts to lose its magnetism here
CROSSOVER_RISE_PCT = 25.0

MAX_INPUT_BYTES = 256 * 1024
MAX_INPUT_DEPTH = 8
MAX_SETUPS = 32

GAMMA = 1 - math.sqrt(0.5)                  # of SDIRK2
FIRST_STEP, STEP_GROWTH, LAST_STEP = 0.01, 0.02, 0.02   # of tau_vc, of the time so far, of tau_mag
SOLVER_TOLERANCE = 1e-6
SOLVER_MARGIN_C = 0.05                      # more than the error of the integration near a limit
SOLVER_MAX_W = 1e6

_COMMON = {'wire': 'copper', 'program': 'rock', 'role': 'woofer'}
PRESETS = {
    'cool-garage-dynamic-rock': {
        'description': '10 inch woofer with dynamic rock in a garage at 12 C', **_COMMON,
        'peak_power_w': 400.0, 'rated_power_w': 150.0, 're_20_ohm': 5.8, 'r_th_vc_c_per_w': 0.7,
        'r_th_mag_c_per_w': 0.6, 'tau_vc_s': 12.0, 'tau_mag_s': 1800.0, 'former': 'kapton', 'sensitivity_db': 90.0,
        'ambient_c': 12.0, 'session_minutes': 120.0, 'qes': 0.42, 'qms': 4.5},
    'summer-42c-garage-subwoofer': {
        'description': '12 inch subwoofer with compressed bass music in a closed garage at 42 C', **_COMMON,
        'program': 'compressed', 'role': 'subwoofer', 'peak_power_w': 1200.0, 'rated_power_w': 500.0, 're_20_ohm': 3.6,
        'r_th_vc_c_per_w': 0.28, 'r_th_mag_c_per_w': 0.3, 'tau_vc_s': 25.0, 'tau_mag_s': 3000.0, 'former': 'kapton',
        'sensitivity_db': 88.0, 'ambient_c': 42.0, 'session_minutes': 180.0, 'qes': 0.5, 'qms': 6.0},
    'compressed-edm-thermal-warn': {
        'description': '12 inch PA woofer with compressed EDM close to its rated power at 30 C', **_COMMON,
        'program': 'compressed', 'peak_power_w': 1100.0, 'rated_power_w': 300.0, 're_20_ohm': 5.4,
        'r_th_vc_c_per_w': 0.4, 'r_th_mag_c_per_w': 0.35, 'tau_vc_s': 15.0, 'tau_mag_s': 2400.0, 'former': 'aluminum',
        'sensitivity_db': 95.0, 'ambient_c': 30.0, 'session_minutes': 120.0, 'qes': 0.38, 'qms': 5.0},
    'dome-tweeter-high-power-fail': {
        'description': '1 inch dome tweeter with far too much compressed power', **_COMMON, 'program': 'compressed',
        'role': 'tweeter', 'wire': 'aluminum', 'peak_power_w': 200.0, 'rated_power_w': 15.0, 're_20_ohm': 5.2,
        'r_th_vc_c_per_w': 5.5, 'r_th_mag_c_per_w': 1.5, 'tau_vc_s': 1.5, 'tau_mag_s': 600.0, 'former': 'aluminum',
        'sensitivity_db': 91.0, 'ambient_c': 25.0, 'session_minutes': 60.0, 'qes': 0.9, 'qms': 3.0},
    'pa-woofer-4hr-party-cap': {
        'description': '15 inch PA woofer with rock for the whole play cap of 4 hours at 28 C', **_COMMON,
        'peak_power_w': 1600.0, 'rated_power_w': 600.0, 're_20_ohm': 5.5, 'r_th_vc_c_per_w': 0.22,
        'r_th_mag_c_per_w': 0.2, 'tau_vc_s': 25.0, 'tau_mag_s': 3600.0, 'former': 'fiberglass', 'sensitivity_db': 97.0,
        'ambient_c': 28.0, 'session_minutes': 240.0, 'qes': 0.35, 'qms': 7.0},
    'winter-cold-garage-headroom': {
        'description': 'bookshelf woofer with acoustic music in a garage at -5 C', **_COMMON, 'program': 'acoustic',
        'peak_power_w': 120.0, 'rated_power_w': 60.0, 're_20_ohm': 5.6, 'r_th_vc_c_per_w': 1.3,
        'r_th_mag_c_per_w': 1.1, 'tau_vc_s': 8.0, 'tau_mag_s': 1200.0, 'former': 'paper', 'sensitivity_db': 86.0,
        'ambient_c': -5.0, 'session_minutes': 90.0, 'qes': 0.45, 'qms': 4.0},
    'aluminum-coil-midwoofer': {
        'description': '6.5 inch midwoofer with an aluminum coil and rock at 22 C', **_COMMON, 'wire': 'aluminum',
        'peak_power_w': 200.0, 'rated_power_w': 80.0, 're_20_ohm': 6.2, 'r_th_vc_c_per_w': 1.0,
        'r_th_mag_c_per_w': 0.9, 'tau_vc_s': 7.0, 'tau_mag_s': 1500.0, 'former': 'aluminum', 'sensitivity_db': 89.0,
        'ambient_c': 22.0, 'session_minutes': 120.0, 'qes': 0.4, 'qms': 3.5},
    'unsafe-overdrive-burnout-fail': {
        'description': 'subwoofer driven with a test tone far above its rated power at 35 C', **_COMMON,
        'program': 'test_tone', 'role': 'subwoofer', 'peak_power_w': 3000.0, 'rated_power_w': 400.0, 're_20_ohm': 3.4,
        'r_th_vc_c_per_w': 0.35, 'r_th_mag_c_per_w': 0.35, 'tau_vc_s': 20.0, 'tau_mag_s': 2400.0, 'former': 'kapton',
        'sensitivity_db': 88.0, 'ambient_c': 35.0, 'session_minutes': 60.0, 'qes': 0.48, 'qms': 6.0},
}

ASSUMPTIONS = (
    'The impedance is taken as the DC resistance. Near the resonance it is higher and the coil takes less power.',
    'The thermal resistances are constant. Cooling by the moving cone and a room that warms up are not calculated.',
    'The magnetic field is constant. A hot magnet loses some of it, and the SPL with it.',
    'The trim lowers the average power only for the crest factor that was given. Music with less crest is hotter.')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. If '
               'a speaker smells hot or fades, turn it down and let it cool.')


class ThermalPowerCompressionError(ValueError):
    """A refusal with a stable ``code``. The message starts with the name of the value."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name, limits=LIMITS, label=None):
    """A finite float within the limits; a bool, NaN, an infinity or a text is refused."""
    low, high, unit = limits[name]
    if not _is_finite(value) or not low <= value <= high:
        raise ThermalPowerCompressionError(
            f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _choice(value, name, allowed):
    if type(value) not in (str, int) or value not in allowed:
        raise ThermalPowerCompressionError(f"{name}: must be one of {', '.join(map(str, allowed))}")
    return value


def _checked(cls, values, label):
    """A dataclass from a dict whose names come from outside."""
    fields = {field.name: field for field in dataclasses.fields(cls)}
    if type(values) is not dict:
        raise ThermalPowerCompressionError(f'{label}: must be an object')
    for name in values:
        if name not in fields:
            raise ThermalPowerCompressionError(f'{label}: has an unknown field {str(name)[:40]!r}', 'unknown_field')
    for name, field in fields.items():
        if name not in values and field.default is dataclasses.MISSING:
            raise ThermalPowerCompressionError(f'{name}: is required without a preset', 'missing_field')
    return cls(**values)


# ---- numbers -------------------------------------------------------------------------------------
def _plain(value):
    """JSON types with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return round(value, 6) + 0.0 if type(value) is float else value


def _floor(value, step=0.1):
    """Down to a multiple of the step: a rounded level or power is never above the exact one."""
    return round(math.floor(value / step + 1e-9) * step, 6) + 0.0


def _watts(value):
    """A power limit as text, rounded down like the limit itself."""
    return f'{_floor(value):.1f}'


def _db(ratio):
    return 10 * math.log10(ratio)


def _worst(levels):
    return max(levels, key=SEVERITIES.index)


# ---- electricity ---------------------------------------------------------------------------------
def rms_power(peak_power_w, crest_factor_db):
    """The continuous power in W: P_peak * 10^(-crest / 10)."""
    return _number(peak_power_w, 'peak_power_w') * 10 ** (-_number(crest_factor_db, 'crest_factor_db') / 10)


def wire_alpha(wire):
    """The temperature coefficient of resistance in 1 / C, at 20 C."""
    return WIRE_ALPHAS[_choice(wire, 'wire', WIRE_ALPHAS)]


def _ratio(coil_c, wire):
    return 1 + wire_alpha(wire) * (_number(coil_c, 'coil_c', MATH_LIMITS) - REFERENCE_C)


def hot_resistance(re_20_ohm, coil_c, wire='copper'):
    """Re(T) = Re_20 * (1 + alpha * (T - 20 C)) in ohm."""
    return _number(re_20_ohm, 're_20_ohm') * _ratio(coil_c, wire)


def compression_loss_db(coil_c, wire='copper'):
    """10 log10(Re(T) / Re_20): the loss of electrical power at a constant voltage."""
    return _db(_ratio(coil_c, wire))


def spl_loss_db(coil_c, wire='copper'):
    """20 log10(Re(T) / Re_20): the loss of SPL at a constant voltage, above the resonance."""
    return 2 * compression_loss_db(coil_c, wire)


def crossover_shift(coil_c, wire='copper', crossover_hz=None):
    """What the hot coil does to first-order passive filters: a series capacitor and a series inductor."""
    ratio = _ratio(coil_c, wire)
    found = {'re_rise_pct': 100 * (ratio - 1), 'warning': 100 * (ratio - 1) > CROSSOVER_RISE_PCT,
             'highpass_factor': 1 / ratio, 'lowpass_factor': ratio}
    if crossover_hz is not None:
        corner = _number(crossover_hz, 'passive_crossover_hz')
        found.update(nominal_hz=corner, hot_highpass_hz=corner / ratio, hot_lowpass_hz=corner * ratio)
    return found


def q_drift(qes, qms, coil_c, wire='copper'):
    """Qes grows with Re, and Qts and the Qtc of a sealed box follow it."""
    cold, mechanical = _number(qes, 'qes'), _number(qms, 'qms')
    hot = cold * _ratio(coil_c, wire)
    qts = [value * mechanical / (value + mechanical) for value in (cold, hot)]
    return {'qes_cold': cold, 'qes_hot': hot, 'qts_cold': qts[0], 'qts_hot': qts[1],
            'qts_shift_pct': 100 * (qts[1] / qts[0] - 1)}


# ---- heat ----------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class ThermalPath:
    """The two nodes of a driver and the air around it."""

    r_th_vc_c_per_w: float
    r_th_mag_c_per_w: float
    tau_vc_s: float
    tau_mag_s: float
    wire: str = 'copper'
    ambient_c: float = REFERENCE_C

    def __post_init__(self):
        for name in ('r_th_vc_c_per_w', 'r_th_mag_c_per_w', 'tau_vc_s', 'tau_mag_s', 'ambient_c'):
            object.__setattr__(self, name, _number(getattr(self, name), name))
        wire_alpha(self.wire)
        if self.tau_mag_s <= self.tau_vc_s:
            raise ThermalPowerCompressionError('tau_mag_s: must be above tau_vc_s')


def _heated(base, heat, alpha):
    """T of T = base + heat / (1 + alpha * (T - 20 C)): a coil on something at ``base``."""
    start = 1 + alpha * (base - REFERENCE_C)
    return base + 2 * heat / (start + math.sqrt(start * start + 4 * alpha * heat))


def steady_state(path, power_w):
    """(coil, magnet) in C after an endless time. ``power_w`` is the continuous power at 20 C."""
    power, alpha = _number(power_w, 'power_w', MATH_LIMITS), wire_alpha(path.wire)
    coil = _heated(path.ambient_c, power * (path.r_th_vc_c_per_w + path.r_th_mag_c_per_w), alpha)
    return coil, path.ambient_c + power / (1 + alpha * (coil - REFERENCE_C)) * path.r_th_mag_c_per_w


def _crest(before, after, rise, fall, step):
    """The highest value of the cubic through two values with their slopes, where it rises first and falls then."""
    if not rise > 0 > fall:
        return max(before, after)
    chord = (after - before) / step
    # The slope at a share x of the step is rise + 2 * bend * x + 3 * twist * x^2, and it crosses zero once.
    bend, twist = 3 * chord - 2 * rise - fall, rise + fall - 2 * chord
    x = rise / (math.sqrt(max(0.0, bend * bend - 3 * twist * rise)) - bend)
    return max(before, after, before + step * x * (rise + x * (bend + x * twist)))


def _curve(path, power, times):
    """(the states at the times in s, which rise, and the highest coil and magnet temperature up to the last one)."""
    alpha, ambient = wire_alpha(path.wire), path.ambient_c
    r_vc, r_mag, tau_vc, tau_mag = path.r_th_vc_c_per_w, path.r_th_mag_c_per_w, path.tau_vc_s, path.tau_mag_s

    def implicit(coil, magnet, step):
        """The exact solution of one implicit Euler step."""
        fast, slow = step / tau_vc, step / tau_mag
        base = (coil + fast * (magnet + slow * ambient) / (1 + slow)) / (1 + fast)
        heat = power * fast * (r_vc + slow * r_mag / (1 + slow)) / (1 + fast)
        hot = _heated(base, heat, alpha)
        taken = power / (1 + alpha * (hot - REFERENCE_C))
        return hot, (magnet + slow * (ambient + taken * r_mag)) / (1 + slow)

    def advance(coil, magnet, step):
        first = implicit(coil, magnet, GAMMA * step)
        share = (1 - GAMMA) / GAMMA
        return implicit(coil + share * (first[0] - coil), magnet + share * (first[1] - magnet), GAMMA * step)

    def slopes(coil, magnet):
        taken = power / (1 + alpha * (coil - REFERENCE_C))
        return (magnet + taken * r_vc - coil) / tau_vc, (ambient + taken * r_mag - magnet) / tau_mag

    def higher(peak, before, after, step):
        """The peak after one more step."""
        return tuple(max(top, _crest(*values, step)) for top, *values in
                     zip(peak, before, after, slopes(*before), slopes(*after)))

    now, state, found = 0.0, (ambient, ambient), []
    peak = state
    for time in times:
        while True:
            step = max(FIRST_STEP * tau_vc, min(STEP_GROWTH * now, LAST_STEP * tau_mag))
            if now + step > time:
                break
            before, state, now = state, advance(*state, step), now + step
            peak = higher(peak, before, state, step)
        # A side step: the asked times do not change the steps, so the same time always has the same temperature.
        found.append(advance(*state, time - now) if time > now else state)
    if found and times[-1] > now:
        peak = higher(peak, state, found[-1], times[-1] - now)
    return found, peak


def simulate(path, power_w, times_s):
    """[(coil, magnet)] in C at the times in s, which must not fall. Both nodes start at ambient temperature."""
    power = _number(power_w, 'power_w', MATH_LIMITS)
    times = [_number(value, 'time_s', MATH_LIMITS, 'times_s') for value in times_s]
    if any(later < earlier for earlier, later in zip(times, times[1:])):
        raise ThermalPowerCompressionError('times_s: must not fall')
    return _curve(path, power, times)[0]


@functools.lru_cache(maxsize=1024)
def _solve_power(path, limit, seconds):
    target = max(limit - SOLVER_MARGIN_C, (limit + path.ambient_c) / 2)     # the second one next to ambient

    def below(power):
        return _curve(path, power, (seconds,))[1][0] < target
    # The power that ends there after an endless time is the first guess; a short session allows more.
    low, high = 0.0, (limit - path.ambient_c) / (path.r_th_vc_c_per_w + path.r_th_mag_c_per_w)
    while below(high):
        if high >= SOLVER_MAX_W:
            return SOLVER_MAX_W
        low, high = high, min(2 * high, SOLVER_MAX_W)
    while high - low > SOLVER_TOLERANCE * high:
        middle = (low + high) / 2
        low, high = (middle, high) if below(middle) else (low, middle)
    return low


def max_rms_power(path, limit_c, session_minutes=PLAY_CAP_MIN):
    """The largest continuous power at 20 C, in W, that keeps the coil strictly below ``limit_c`` for the session."""
    limit = _number(limit_c, 'any_c', MATH_LIMITS, 'limit_c')
    if limit <= path.ambient_c:
        raise ThermalPowerCompressionError('limit_c: must be above ambient_c')
    return _solve_power(path, limit, _number(session_minutes, 'session_minutes') * 60)


# ---- inputs --------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class ThermalInputs:
    """The checked inputs. The fields without a default come from the data sheet of the driver and the amplifier."""

    peak_power_w: float
    rated_power_w: float
    re_20_ohm: float
    r_th_vc_c_per_w: float
    r_th_mag_c_per_w: float
    tau_vc_s: float
    tau_mag_s: float
    former: str
    sensitivity_db: float
    crest_factor_db: float = 10.0
    wire: str = 'copper'
    role: str = 'woofer'
    ambient_c: float = REFERENCE_C
    session_minutes: float = PLAY_CAP_MIN
    trim_db: float = 0.0
    limiter_dbfs: float = -0.1
    qes: Optional[float] = None
    qms: Optional[float] = None
    passive_crossover_hz: Optional[float] = None
    sweep_dbfs: Optional[float] = None
    identify_dbfs: Optional[float] = None

    def __post_init__(self):
        optional = {field.name for field in dataclasses.fields(self) if field.default is None}
        for name in LIMITS:
            value = getattr(self, name)
            if value is not None or name not in optional:
                object.__setattr__(self, name, _number(value, name))
        for name, allowed in (('wire', WIRE_ALPHAS), ('former', FORMER_LIMITS_C), ('role', ROLES)):
            _choice(getattr(self, name), name, allowed)
        if (self.qes is None) != (self.qms is None):
            raise ThermalPowerCompressionError('qes: needs qms as well, and the other way round')
        self.path()                         # tau_mag above tau_vc

    def path(self):
        """The thermal side alone."""
        return ThermalPath(self.r_th_vc_c_per_w, self.r_th_mag_c_per_w, self.tau_vc_s, self.tau_mag_s, self.wire,
                           self.ambient_c)

    def nominal_power(self):
        """The continuous power without the trim, in W."""
        return rms_power(self.peak_power_w, self.crest_factor_db)

    def power(self):
        """The continuous power at 20 C, in W, with the trim."""
        return self.nominal_power() * 10 ** (self.trim_db / 10)


@dataclasses.dataclass(frozen=True)
class DspOptions:
    """What ``build_dsp_config`` puts around the trim and the limiter. ``mode`` is biamp for a tweeter by default."""

    mode: Optional[str] = None
    tweeter_hpf_hz: float = 2500.0
    sub_delay_ms: Optional[float] = None    # adds a subwoofer output
    sub_lowpass_hz: float = 80.0
    shelf_gain_db: float = 0.0
    shelf_hz: float = 80.0
    shelf_q: float = 0.7
    peq: tuple = ()
    sample_rate_hz: int = 48000

    def __post_init__(self):
        if self.mode is not None:
            _choice(self.mode, 'mode', MODES)
        for name in DSP_LIMITS:
            value = getattr(self, name)
            if value is not None or name != 'sub_delay_ms':
                object.__setattr__(self, name, _number(value, name, DSP_LIMITS))
        if type(self.sample_rate_hz) is not int:
            raise ThermalPowerCompressionError('sample_rate_hz: must be a whole number')
        _choice(self.sample_rate_hz, 'sample_rate_hz', SAMPLE_RATES_HZ)
        if type(self.peq) not in (list, tuple) or len(self.peq) > MAX_PEQ:
            raise ThermalPowerCompressionError(f'peq: must be a list of at most {MAX_PEQ} bands')
        bands = []
        for index, band in enumerate(self.peq):
            if type(band) is not dict or set(band) != set(PEQ_LIMITS):
                raise ThermalPowerCompressionError(f"peq[{index}]: must have exactly {', '.join(PEQ_LIMITS)}")
            bands.append({name: _number(band[name], name, PEQ_LIMITS, f'peq[{index}].{name}') for name in PEQ_LIMITS})
        object.__setattr__(self, 'peq', tuple(bands))


def make_inputs(preset=None, **values):
    """(ThermalInputs, DspOptions) from the values over those of the preset.

    ``program`` names a crest factor and ``dsp`` holds the fields of ``DspOptions``. None is a value that is not given.
    """
    stated = {name: value for name, value in values.items() if value is not None}
    if 'program' in stated and 'crest_factor_db' in stated:
        raise ThermalPowerCompressionError('program: is a crest factor, so give either this or crest_factor_db')
    merged = {}
    if preset is not None:
        if type(preset) is not str:
            raise ThermalPowerCompressionError('preset: must be a name')
        merged = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
        del merged['description']
        if 'crest_factor_db' in stated:
            del merged['program']
    merged.update(stated)
    dsp = _checked(DspOptions, merged.pop('dsp', {}), 'dsp')
    if 'program' in merged:
        merged['crest_factor_db'] = PROGRAM_CREST_DB[_choice(merged.pop('program'), 'program', PROGRAM_CREST_DB)]
    return _checked(ThermalInputs, merged, 'input'), dsp


# ---- verdict -------------------------------------------------------------------------------------
def _levels(peak_c, steady_c, former, compression_db, power_w, rated_w, magnet_c, re_rise_pct, passive):
    warn_c, max_c = FORMER_LIMITS_C[former]

    def level(fail, warn):
        return 'FAIL' if fail else 'WARN' if warn else 'PASS'
    return {'coil': level(peak_c >= max_c, peak_c >= warn_c or steady_c >= max_c),
            'compression': level(compression_db >= FAIL_COMPRESSION_DB, compression_db >= WARN_COMPRESSION_DB),
            'power': level(power_w > FAIL_POWER_RATIO * rated_w, power_w > rated_w),
            'magnet': level(False, magnet_c >= MAGNET_WARN_C),
            'crossover': level(False, passive and re_rise_pct > CROSSOVER_RISE_PCT)}


def thermal_verdict(peak_c, steady_c, former, compression_db, power_w, rated_w, magnet_c=REFERENCE_C, re_rise_pct=0.0,
                    passive=False):
    """PASS, WARN or FAIL from the results alone, with exactly the limits of the analysis."""
    for name, value in (('peak_c', peak_c), ('steady_c', steady_c), ('magnet_c', magnet_c)):
        _number(value, 'any_c', MATH_LIMITS, name)
    _number(compression_db, 'loss_db', MATH_LIMITS, 'compression_db')
    if not _is_finite(re_rise_pct):
        raise ThermalPowerCompressionError('re_rise_pct: must be a finite number')
    if type(passive) is not bool:
        raise ThermalPowerCompressionError('passive: must be true or false')
    return _worst(_levels(peak_c, steady_c, _choice(former, 'former', FORMER_LIMITS_C), compression_db,
                          _number(power_w, 'power_w', MATH_LIMITS), _number(rated_w, 'rated_power_w'), magnet_c,
                          re_rise_pct, passive).values())


# ---- safe drive ----------------------------------------------------------------------------------
def safe_drive(inputs):
    """The continuous power, the trim and the limiter that keep the coil below T_max for the whole session.

    ``safe_rms_power_w`` is the lower one of the thermal ceiling and the rated power, rounded down.
    ``recommended_trim_db`` replaces ``trim_db`` and is what holds the average power. ``recommended_limiter_dbfs`` caps
    the peaks at the same power; ``limiter_reaches`` is False where it would have to be below -12 dBFS.
    """
    path, (warn_c, max_c) = inputs.path(), FORMER_LIMITS_C[inputs.former]
    ceiling = max_rms_power(path, max_c, inputs.session_minutes)
    exact = min(ceiling, inputs.rated_power_w)
    safe = _floor(exact, 0.001)
    needed = min(0.0, _db(safe / inputs.nominal_power()))
    low, high, _ = LIMITS['limiter_dbfs']
    trim = _floor(min(inputs.trim_db, needed))
    if inputs.nominal_power() * 10 ** (trim / 10) > safe:
        trim = _floor(trim - 0.1)           # _floor forgives a rounding error, a power limit does not
    return {'thermal_ceiling_rms_w': _floor(ceiling, 0.001),
            'below_warn_rms_w': _floor(max_rms_power(path, warn_c, inputs.session_minutes), 0.001),
            'safe_rms_power_w': safe, 'safe_peak_power_w': _floor(safe * 10 ** (inputs.crest_factor_db / 10), 0.001),
            'limited_by': 'coil_temperature' if ceiling < inputs.rated_power_w else 'rated_power',
            'recommended_trim_db': trim,
            'recommended_limiter_dbfs': min(high, max(low, _floor(min(inputs.limiter_dbfs, needed)))),
            'limiter_reaches': needed >= low}


# ---- analysis ------------------------------------------------------------------------------------
def _point(inputs, minutes, state):
    coil, magnet = state
    ratio = _ratio(coil, inputs.wire)
    return {'minutes': minutes, 'coil_c': coil, 'magnet_c': magnet, 're_ohm': inputs.re_20_ohm * ratio,
            'dissipated_w': inputs.power() / ratio, 'compression_db': _db(ratio), 'spl_loss_db': 2 * _db(ratio)}


def _findings(inputs, levels, peak, steady, compression, shift, safe):
    warn_c, max_c = FORMER_LIMITS_C[inputs.former]
    power, rated = inputs.power(), inputs.rated_power_w
    advice = (f"Set the trim to {safe['recommended_trim_db']:.1f} dB and the limiter to "
              f"{safe['recommended_limiter_dbfs']:.1f} dBFS: at most {_watts(safe['safe_rms_power_w'])} W continuous.")
    if not safe['limiter_reaches']:
        advice += ' The limiter cannot go low enough alone, so the trim has to stay.'
    cooler = f"Below {_watts(safe['below_warn_rms_w'])} W continuous the coil stays under {warn_c:g} C."
    loss = f'The hot coil costs {compression:.2f} dB of power and up to {2 * compression:.2f} dB of SPL.'
    if compression < 0:
        loss = (f'The coil stays below 20 C: it takes {-compression:.2f} dB more power and gives up to '
                f'{-2 * compression:.2f} dB more SPL than at 20 C.')
    texts = {
        'coil': (f'The coil reaches {peak[0]:.1f} C in {inputs.session_minutes:g} min and {steady[0]:.1f} C in the '
                 f'steady state; the {inputs.former} former warns at {warn_c:g} C and ends at {max_c:g} C.',
                 advice if levels['coil'] == 'FAIL' else cooler),
        'compression': (loss, 'Do not turn up against the loss: that only heats the coil further.'),
        'power': (f'The drive is {power:.1f} W continuous of {rated:g} W rated.', advice),
        'magnet': (f'The magnet structure reaches {peak[1]:.1f} C.', 'Take breaks or move more air past the driver.'),
        'crossover': (f"Re {'rises' if shift['re_rise_pct'] >= 0 else 'falls'} by {abs(shift['re_rise_pct']):.1f} %. A "
                      f"passive first-order high-pass moves to "
                      f"{shift['highpass_factor']:.2f} and a low-pass to {shift['lowpass_factor']:.2f} of its "
                      f'frequency.', 'Lower the drive, or cross over actively before the amplifier.')}
    return [{'check': name, 'severity': levels[name], 'message': text,
             'recommendation': None if levels[name] == 'PASS' else hint} for name, (text, hint) in texts.items()]


def _analyze(inputs, preset):
    path, power = inputs.path(), inputs.power()
    (end,), peak = _curve(path, power, (inputs.session_minutes * 60,))
    steady = steady_state(path, power)
    compression = compression_loss_db(peak[0], inputs.wire)
    shift = crossover_shift(peak[0], inputs.wire, inputs.passive_crossover_hz)
    levels = _levels(peak[0], steady[0], inputs.former, compression, power, inputs.rated_power_w, peak[1],
                     shift['re_rise_pct'], inputs.passive_crossover_hz is not None)
    safe = safe_drive(inputs)
    findings = _findings(inputs, levels, peak, steady, compression, shift, safe)
    warn_c, max_c = FORMER_LIMITS_C[inputs.former]
    clean = inputs.sensitivity_db + _db(inputs.peak_power_w) + min(inputs.trim_db, inputs.limiter_dbfs)
    average = inputs.sensitivity_db + _db(power)
    warnings = [item['message'] for item in findings if item['severity'] == 'WARN']
    if shift['warning'] and inputs.passive_crossover_hz is None:
        warnings.append(f"Re rises by {shift['re_rise_pct']:.1f} %: a passive crossover on this driver would shift. No "
                        'passive_crossover_hz was given, so this does not change the verdict.')
    return _plain({
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
        'verdict': _worst(levels.values()), 'preset': preset, 'inputs': dataclasses.asdict(inputs),
        'drive': {'rms_power_w': power, 'v_rms': math.sqrt(power * inputs.re_20_ohm),
                  'hot_power_w': power / _ratio(peak[0], inputs.wire)},
        'temperature': {'peak_coil_c': peak[0], 'end_coil_c': end[0], 'steady_coil_c': steady[0],
                        'peak_magnet_c': peak[1], 'end_magnet_c': end[1], 'steady_magnet_c': steady[1],
                        'coil_rise_c': peak[0] - inputs.ambient_c, 'warn_c': warn_c, 'max_c': max_c,
                        'margin_c': max_c - peak[0]},
        'resistance': {'cold_ohm': inputs.re_20_ohm, 'hot_ohm': hot_resistance(inputs.re_20_ohm, peak[0], inputs.wire),
                       'rise_pct': shift['re_rise_pct']},
        'compression': {'compression_db': compression, 'spl_loss_db': 2 * compression},
        'spl': {'max_clean_db': clean, 'derated_max_clean_db': clean - 2 * compression, 'average_db': average,
                'derated_average_db': average - 2 * compression},
        'crossover_shift': shift,
        'q_drift': None if inputs.qes is None else q_drift(inputs.qes, inputs.qms, peak[0], inputs.wire),
        'safe_drive': safe, 'findings': findings, 'warnings': warnings,
        'violations': [item['message'] for item in findings if item['severity'] == 'FAIL'],
        'assumptions': ASSUMPTIONS, 'safety_note': SAFETY_NOTE})


def analyze_thermal(preset=None, **values):
    """Judge one driver over one session; see ``make_inputs`` for the arguments. Returns plain JSON."""
    return _analyze(make_inputs(preset, **values)[0], preset)


def trajectory(preset=None, step_minutes=10.0, **values):
    """The analysis in short, with ``points`` every ``step_minutes`` and at the end of the session."""
    step = _number(step_minutes, 'step_minutes', MATH_LIMITS)
    inputs = make_inputs(preset, **values)[0]
    report = _analyze(inputs, preset)
    end = inputs.session_minutes
    # The last multiple can miss the end by a rounding error only, and then it is the same point.
    minutes = [index * step for index in range(math.ceil(end / step)) if index * step < end - 1e-6] + [end]
    states = simulate(inputs.path(), inputs.power(), [value * 60 for value in minutes])
    points = [_point(inputs, *item) for item in zip(minutes, states)]
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_trajectory',
            **{name: report[name] for name in ('applied', 'live_sound_changed', 'verdict', 'preset', 'inputs',
                                               'temperature')},
            'step_minutes': step, 'points': _plain(points), 'safety_note': SAFETY_NOTE}


def compare_setups(setups):
    """Judge several setups, each a dict of arguments of ``analyze_thermal``, and rank them, the coolest first."""
    if type(setups) not in (list, tuple) or not 2 <= len(setups) <= MAX_SETUPS:
        raise ThermalPowerCompressionError(f'setups: must be a list of 2 to {MAX_SETUPS} setups')
    rows = []
    for index, setup in enumerate(setups):
        if type(setup) is not dict or any(type(name) is not str for name in setup):
            raise ThermalPowerCompressionError(f'setups[{index}]: must be an object')
        report = analyze_thermal(**setup)
        rows.append({'index': index, 'preset': report['preset'], 'verdict': report['verdict'],
                     **{name: report[part][name] for part, name in (
                         ('temperature', 'peak_coil_c'), ('temperature', 'peak_magnet_c'), ('temperature', 'margin_c'),
                         ('compression', 'compression_db'), ('spl', 'derated_max_clean_db'), ('drive', 'rms_power_w'),
                         ('safe_drive', 'safe_rms_power_w'))}})
    rows.sort(key=lambda row: (SEVERITIES.index(row['verdict']), -row['margin_c'], row['index']))
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_comparison', 'applied': False,
            'live_sound_changed': False, 'verdict': _worst(row['verdict'] for row in rows), 'ranking': rows,
            'safety_note': SAFETY_NOTE}


def thresholds():
    """All fixed limits and rules, as plain JSON."""
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_thresholds',
            'former_limits_c': {name: {'warn': warn, 'max': limit} for name, (warn, limit) in FORMER_LIMITS_C.items()},
            'wire_alpha_per_c': dict(WIRE_ALPHAS), 'program_crest_db': dict(PROGRAM_CREST_DB),
            'verdict': {'warn_compression_db': WARN_COMPRESSION_DB, 'fail_compression_db': FAIL_COMPRESSION_DB,
                        'fail_power_ratio': FAIL_POWER_RATIO, 'warn_magnet_c': MAGNET_WARN_C,
                        'crossover_rise_pct': CROSSOVER_RISE_PCT},
            'input_ranges': {name: {'min': low, 'max': high, 'unit': unit}
                             for name, (low, high, unit) in {**LIMITS, **DSP_LIMITS}.items()},
            'peq_ranges': {name: {'min': low, 'max': high, 'unit': unit}
                           for name, (low, high, unit) in PEQ_LIMITS.items()}}


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _mixer(options, tweeters):
    """Stereo in; woofers (and tweeters) left and right, then the subwoofer as the sum of both, all without a boost."""
    rows = [[(0, 0.0)], [(1, 0.0)]] * (2 if tweeters else 1)
    if options.sub_delay_ms is not None:
        rows = [*rows, [(0, -6.1), (1, -6.1)]]
    return {'channels': {'in': 2, 'out': len(rows)},
            'mapping': [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in sources]}
                        for dest, sources in enumerate(rows)]}


def build_dsp_config(preset=None, **values):
    """A CamillaDSP 4 configuration with the safe trim and limiter of the driver, checked with ``dsp_linter``.

    Returns {'config', 'lint', 'outputs', 'trim_db', 'limiter_dbfs'}. The trim is on every output, so that the balance
    stays. The devices are Stdin and Stdout as placeholders. Raises if the linter finds anything at all.
    """
    inputs, options = make_inputs(preset, **values)
    mode = options.mode or ('biamp' if inputs.role == 'tweeter' else 'stereo')
    if inputs.role == 'tweeter' and mode != 'biamp':
        raise ThermalPowerCompressionError('mode: a tweeter needs biamp, because only that has its high-pass')
    safe, sub = safe_drive(inputs), options.sub_delay_ms is not None
    trim, ceiling = safe['recommended_trim_db'], safe['recommended_limiter_dbfs']

    def crossover(kind, freq):
        return {'type': 'BiquadCombo', 'parameters': {'type': 'LinkwitzRiley' + kind, 'freq': freq, 'order': 4}}
    filters = {'thermal_trim': {'type': 'Gain', 'parameters': {'gain': trim, 'scale': 'dB'}}}
    common = ['thermal_trim']
    if options.shelf_gain_db < 0:
        filters['thermal_shelf'] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': options.shelf_hz, 'gain': options.shelf_gain_db, 'q': options.shelf_q}}
        common.append('thermal_shelf')
    for index, band in enumerate(options.peq, 1):
        filters[f'peq_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': band['freq_hz'], 'gain': band['gain_db'], 'q': band['q']}}
        common.append(f'peq_{index}')
    mains = [0, 1]
    chains = [(mains, list(common))]
    outputs = ['woofer_left', 'woofer_right'] if mode == 'biamp' else ['main_left', 'main_right']
    if sub:
        filters['mains_highpass'] = crossover('Highpass', options.sub_lowpass_hz)
        chains[0][1].append('mains_highpass')
    if mode == 'biamp':
        filters['woofer_lowpass'] = crossover('Lowpass', options.tweeter_hpf_hz)
        filters['tweeter_highpass'] = crossover('Highpass', options.tweeter_hpf_hz)
        chains[0][1].append('woofer_lowpass')
        chains.append(([2, 3], [*common, 'tweeter_highpass']))
        outputs += ['tweeter_left', 'tweeter_right']
    if sub:
        filters['sub_lowpass'] = crossover('Lowpass', options.sub_lowpass_hz)
        filters['sub_delay'] = {'type': 'Delay', 'parameters': {
            'delay': options.sub_delay_ms, 'unit': 'ms', 'subsample': False}}
        chains.append(([len(outputs)], [*common, 'sub_lowpass', 'sub_delay']))
        outputs.append('subwoofer')
    filters['thermal_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}

    pipeline = [{'type': 'Mixer', 'name': 'routing'}] if len(outputs) > 2 else []
    pipeline += [{'type': 'Filter', 'channels': channels, 'names': names} for channels, names in chains]
    pipeline.append({'type': 'Filter', 'channels': list(range(len(outputs))), 'names': ['thermal_limiter']})
    config = {'devices': {'samplerate': options.sample_rate_hz, 'chunksize': 1024,
                          'capture': {'type': 'Stdin', 'channels': 2, 'format': 'S32_LE'},
                          'playback': {'type': 'Stdout', 'channels': len(outputs), 'format': 'S32_LE'}},
              'filters': filters}
    if len(outputs) > 2:
        config['mixers'] = {'routing': _mixer(options, mode == 'biamp')}
    config['pipeline'] = pipeline
    lint = lint_dsp_config(config, **({'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]} if mode == 'biamp' else {}))
    if lint['verdict'] != 'pass' or lint['warnings']:
        texts = [*lint['violations'], *lint['warnings']]
        raise ThermalPowerCompressionError(f'dsp: the configuration did not pass the linter: {texts}', 'lint_failed')
    return {'config': config, 'outputs': outputs, 'trim_db': trim, 'limiter_dbfs': ceiling,
            'lint': {'verdict': lint['verdict'], 'warnings': len(lint['warnings'])}}


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return '[' + ', '.join(map(_scalar, value)) + ']'
    if isinstance(value, float):
        return format(decimal.Decimal(repr(value)), 'f')    # YAML 1.1 reads 1e-05 as a text
    return str(value)


def _yaml_lines(value, indent):
    space = ' ' * indent
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict) or isinstance(item, list) and item and isinstance(item[0], dict):
                yield f'{space}{key}:'
                yield from _yaml_lines(item, indent + 2)
            else:
                yield f'{space}{key}: {_scalar(item)}'
    else:
        for item in value:
            first, *rest = _yaml_lines(item, indent + 2)
            yield f'{space}- {first.lstrip()}'
            yield from rest


def render_yaml(result):
    """The configuration of ``build_dsp_config`` as YAML."""
    head = ['# Thermal protection for CamillaDSP 4: cut-only, and a limiter as the last step. Not applied.',
            '# Replace the Stdin and Stdout devices by your own and check the outputs at a low level.',
            f"# Outputs from 0: {', '.join(result['outputs'])}"]
    return '\n'.join([*head, *_yaml_lines(result['config'], 0)]) + '\n'


# ---- JSON input ----------------------------------------------------------------------------------
def _refuse(message):
    raise ThermalPowerCompressionError(f'input: {message}', 'invalid_input')


def _object(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        _refuse('has the same key twice')
    return found


def parse_json(data):
    """Strict JSON from bytes: limited in size and depth, without NaN, infinities and keys that are there twice."""
    if len(data) > MAX_INPUT_BYTES:
        _refuse(f'is larger than {MAX_INPUT_BYTES} bytes')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        _refuse('is not UTF-8')
    depth = 0
    for mark in re.findall(r'"(?:[^"\\]|\\.)*"?|[\[{\]}]', text, re.S):
        depth += (mark in '[{') - (mark in ']}')
        if depth > MAX_INPUT_DEPTH:
            _refuse(f'is nested deeper than {MAX_INPUT_DEPTH} levels')
    try:
        return json.loads(text, object_pairs_hook=_object,
                          parse_constant=lambda name: _refuse(f'{name} is not a number'))
    except ThermalPowerCompressionError:
        raise
    except (ValueError, RecursionError):    # also an integer with thousands of digits
        _refuse('is not valid JSON')


def _read_input(name):
    try:
        if name == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(name, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError, AttributeError):   # ValueError: a null byte; AttributeError: a closed stdin is None
        _refuse('cannot be read')
    return parse_json(data)


# ---- command line --------------------------------------------------------------------------------
def _analysis_text(report):
    inputs, drive, heat, safe = (report[name] for name in ('inputs', 'drive', 'temperature', 'safe_drive'))
    losses, levels, drift = report['compression'], report['spl'], report['q_drift']
    lines = [f"Thermal power compression: {report['verdict']}" + (f" ({report['preset']})" if report['preset'] else ''),
             f"  Drive        {inputs['peak_power_w']:g} W peak, {inputs['crest_factor_db']:g} dB crest, trim "
             f"{inputs['trim_db']:g} dB: {drive['rms_power_w']:.1f} W continuous of {inputs['rated_power_w']:g} W",
             f"  Session      {inputs['session_minutes']:g} min at {inputs['ambient_c']:g} C",
             f"  Coil         {heat['peak_coil_c']:.1f} C peak, {heat['steady_coil_c']:.1f} C steady, warn "
             f"{heat['warn_c']:g} C, max {heat['max_c']:g} C",
             f"  Magnet       {heat['peak_magnet_c']:.1f} C peak, {heat['steady_magnet_c']:.1f} C steady",
             f"  Resistance   {report['resistance']['cold_ohm']:.2f} -> {report['resistance']['hot_ohm']:.2f} ohm "
             f"({report['resistance']['rise_pct']:+.1f} %)",
             f"  Compression  {losses['compression_db']:.2f} dB of power, up to {losses['spl_loss_db']:.2f} dB of SPL",
             f"  Max clean    {levels['max_clean_db']:.1f} -> {levels['derated_max_clean_db']:.1f} dB SPL peak at 1 m"]
    if drift:
        lines.append(f"  Qts          {drift['qts_cold']:.3f} -> {drift['qts_hot']:.3f}")
    lines += [f"  Safe drive   {_watts(safe['safe_rms_power_w'])} W continuous, limited by {safe['limited_by']}; trim "
              f"{safe['recommended_trim_db']:.1f} dB, limiter {safe['recommended_limiter_dbfs']:.1f} dBFS", 'Checks:']
    for item in report['findings']:
        lines.append(f"  [{item['severity']}] {item['check']}: {item['message']}")
        if item['recommendation']:
            lines.append(f"         {item['recommendation']}")
    return '\n'.join([*lines, report['safety_note']])


def _trajectory_text(report):
    return '\n'.join([
        f"Trajectory: {report['verdict']}" + (f" ({report['preset']})" if report['preset'] else ''),
        '  minutes   coil C  magnet C  Re ohm  power W  loss dB  SPL loss dB',
        *(f"  {row['minutes']:>7g} {row['coil_c']:>8.1f} {row['magnet_c']:>9.1f} {row['re_ohm']:>7.2f} "
          f"{row['dissipated_w']:>8.1f} {row['compression_db']:>8.2f} {row['spl_loss_db']:>12.2f}"
          for row in report['points'])])


def _comparison_text(report):
    return '\n'.join([
        f"Comparison: {report['verdict']}", f"  verdict  {'setup':<32}   coil C  margin C  loss dB  safe W",
        *(f"  {row['verdict']:<8} {row['preset'] or 'setup ' + str(row['index']):<32} {row['peak_coil_c']:>8.1f} "
          f"{row['margin_c']:>9.1f} {row['compression_db']:>8.2f} {_watts(row['safe_rms_power_w']):>7}"
          for row in report['ranking'])])


def _thresholds_text(report):
    rules = report['verdict']
    lines = ['Former limits:', *(f"  {name:<11} warn {item['warn']:g} C, max {item['max']:g} C"
                                 for name, item in report['former_limits_c'].items()),
             'Crest factors:', *(f'  {name:<11} {value:g} dB' for name, value in report['program_crest_db'].items()),
             'Verdict:',
             f"  compression: warn from {rules['warn_compression_db']:g} dB, fail from "
             f"{rules['fail_compression_db']:g} dB",
             f"  power: warn above the rating, fail above {rules['fail_power_ratio']:g} times the rating",
             f"  magnet: warn from {rules['warn_magnet_c']:g} C",
             f"  passive crossover: warn above {rules['crossover_rise_pct']:g} % of Re", 'Ranges:']
    lines += [f"  {name:<21} {item['min']:g} to {item['max']:g} {item['unit']}".rstrip()
              for name, item in [*report['input_ranges'].items(),
                                 *(('peq ' + name, item) for name, item in report['peq_ranges'].items())]]
    return '\n'.join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _write(sys.stderr, f"error: {' '.join(message.split())}\n")
        self.exit(2)


COMMANDS = {
    'analyze': 'judge a driver over a session', 'trajectory': 'temperature and compression over the session',
    'compare': 'rank two or more setups', 'dsp-config': 'print a checked CamillaDSP configuration with the safe drive',
    'presets': 'list the presets', 'thresholds': 'print all limits and verdict rules'}
_CHOICES = {'program': PROGRAM_CREST_DB, 'wire': WIRE_ALPHAS, 'former': FORMER_LIMITS_C, 'role': ROLES}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.thermal_power_compression_engine', allow_abbrev=False,
        description='Calculate voice-coil and magnet heating and what it costs in level. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (the worst of several), 2 invalid input or an output that '
               'cannot be written. dsp-config ends with 0 if '
               'the configuration it prints passed the linter, whatever the verdict of the drive it corrects.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND', parser_class=_Parser)
    for name, text in COMMANDS.items():
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument('--json', action='store_true', help='print JSON')
        if name in ('presets', 'thresholds'):
            continue
        command.add_argument('--preset', action='append', metavar='NAME',
                             help='start from a preset; may be repeated' + ('' if name == 'compare' else
                                                                            ' to handle several'))
        command.add_argument('--all', action='store_true', help='every preset')
        command.add_argument('--input', metavar='FILE', help="JSON object with the fields below in snake case, 'preset' "
                             "and 'dsp', or - for stdin" + ('; here a list of them' if name == 'compare' else ''))
        for field in LIMITS:
            low, high, unit = LIMITS[field]
            command.add_argument('--' + field.replace('_', '-'), dest=field, type=float, metavar='N',
                                 help=f'{low:g} to {high:g} {unit}'.rstrip())
        for field, allowed in _CHOICES.items():
            command.add_argument('--' + field, metavar='NAME', help=', '.join(allowed))
        if name == 'trajectory':
            command.add_argument('--step-minutes', type=float, metavar='N', help='0.5 to 240, default 10')
        if name == 'dsp-config':
            command.add_argument('--mode', metavar='NAME', help=', '.join(MODES))
            command.add_argument('--sample-rate-hz', type=int, metavar='N', help='default 48000')
            for field, (low, high, unit) in DSP_LIMITS.items():
                command.add_argument('--' + field.replace('_', '-'), dest=field, type=float, metavar='N',
                                     help=f'{low:g} to {high:g} {unit}'.rstrip())
    return parser


def _setups(options):
    """The setups of a command as dicts, from --all, --preset or --input, under the options that were given."""
    names = [*LIMITS, *_CHOICES]
    stated = {name: options[name] for name in names if options[name] is not None}
    dsp = {field.name: options[field.name] for field in dataclasses.fields(DspOptions)
           if options.get(field.name) is not None}
    if (options['preset'] is not None) + options['all'] + (options['input'] is not None) > 1:
        raise ThermalPowerCompressionError('arguments: give only one of --preset, --all and --input')
    setups = [{'preset': name} for name in (PRESETS if options['all'] else options['preset'] or ())] or [{}]
    if options['input'] is not None:
        value = _read_input(options['input'])
        setups = value if options['command'] == 'compare' else [value]
        if type(setups) is not list or not 1 <= len(setups) <= MAX_SETUPS:
            _refuse(f'must be a list of 2 to {MAX_SETUPS} objects')
        if any(type(item) is not dict for item in setups):
            _refuse('every setup must be an object')
    found = []
    for setup in setups:
        merged = {**setup, **stated}
        for given, other in (('program', 'crest_factor_db'), ('crest_factor_db', 'program')):
            if given in stated and other not in stated:
                merged.pop(other, None)     # an option replaces the other way to say the same
        if dsp:
            nested = setup.get('dsp', {})
            merged['dsp'] = {**nested, **dsp} if type(nested) is dict else nested
        found.append(merged)
    return found


def _several(reports, kind):
    if len(reports) == 1:
        return reports[0]
    found = {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_{kind}_set', 'reports': reports}
    if 'verdict' in reports[0]:
        found['verdict'] = _worst(item['verdict'] for item in reports)
    return found


def _dsp_report(setup):
    result = build_dsp_config(**setup)
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_dsp_config', 'applied': False,
            'live_sound_changed': False, 'preset': setup.get('preset'), **result, 'yaml': render_yaml(result),
            'safety_note': SAFETY_NOTE}


def _execute(options):
    """(data for JSON, text, exit status)."""
    command = options['command']
    if command == 'presets':
        names = '\n'.join(f"  {name:<32} {values['description']}" for name, values in PRESETS.items())
        return list_presets(), 'Presets:\n' + names, 0
    if command == 'thresholds':
        found = thresholds()
        return found, _thresholds_text(found), 0
    setups = _setups(options)
    if command == 'compare':
        found = compare_setups(setups)
        return found, _comparison_text(found), int(found['verdict'] == 'FAIL')
    if command == 'dsp-config':
        reports = [_dsp_report(setup) for setup in setups]
        return _several(reports, 'dsp_config'), '---\n'.join(item['yaml'] for item in reports).rstrip('\n'), 0
    if command == 'trajectory':
        step = {} if options['step_minutes'] is None else {'step_minutes': options['step_minutes']}
        reports = [trajectory(**{**setup, **step}) for setup in setups]
        render = _trajectory_text
    else:
        reports, render = [analyze_thermal(**setup) for setup in setups], _analysis_text
    failed = any(item['verdict'] == 'FAIL' for item in reports)
    return _several(reports, command), '\n\n'.join(map(render, reports)), int(failed)


def _silence(stream):
    """The reader of the stream left. Keep the flush at exit from failing again."""
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)
    except (OSError, ValueError, AttributeError):   # the stream is no file
        pass


def _write(stream, text):
    """Write and flush. False if that failed, for example on a full disk; a reader that left early is no failure."""
    if stream is None:                      # closed before the start
        return True
    try:
        stream.write(text)
        stream.flush()
    except BrokenPipeError:
        _silence(stream)
    except OSError:
        _silence(stream)
        return False
    return True


def _print(text, status):
    """Print the text and return the status, or 2 if the text could not be written."""
    if _write(sys.stdout, text):
        return status
    _write(sys.stderr, 'error: output: cannot be written\n')
    return 2


def main(argv=None):
    """Run the command line. 0 is pass or warn, 1 fail, 2 invalid input or an output that cannot be written.

    A reader that leaves before the end does not change this.
    """
    try:
        options = vars(_parser().parse_args(argv))
    except BrokenPipeError:                 # only --help prints here
        _silence(sys.stdout)
        return 0
    except SystemExit as leaving:
        return _print('', leaving.code or 0)    # flushes what --help printed
    try:
        data, text, status = _execute(options)
    except ThermalPowerCompressionError as error:
        if options['json']:
            return _print(json.dumps({'error': {'code': error.code, 'message': error.message}}, indent=2) + '\n', 2)
        _write(sys.stderr, f'error: {error.message}\n')
        return 2
    return _print((json.dumps(data, indent=2, allow_nan=False) if options['json'] else text) + '\n', status)


if __name__ == '__main__':
    sys.exit(main())
