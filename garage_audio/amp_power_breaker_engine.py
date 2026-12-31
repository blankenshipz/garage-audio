"""Amplifier power draw, shared branch-circuit load and hot-garage heatsink engine (stdlib only).

``analyze(...)`` works out what an amplifier draws and wastes as heat with real program material, what the branch
circuit carries together with the server and the shop tools, how hot the heatsink gets, and the cut-only digital trim
that respects both the NEC 80 % continuous limit and the heatsink limit. ``dsp_config(...)`` gives that trim and a
limiter as a CamillaDSP configuration, checked by ``dsp_linter`` before it is returned. Both take a ``preset`` and
keyword values that replace its values.

Model, with powers in watts:

* audio output  P_out  = rated_rms_watts * channels * utilization * 10 ** ((digital_gain_db - crest_db) / 10)
* AC input      P_in   = P_out / efficiency + quiescent_watts
* heat          P_heat = P_in - P_out
* line current  I      = P / (voltage * power factor), for the amplifier, the server and every tool alike
* heatsink      T      = ambient_c + P_heat * heatsink_rth_c_per_w

The rated power counts as the crest of the program, so a crest factor of 3 dB means half the rated power. For a bench
test with a sine at full rated power, use a crest factor close to 0 dB.

Every load, even an intermittent one such as a door opener, counts as continuous. Every invalid or unsafe value raises
``AmpPowerBreakerError``, a ``ValueError``. These are planning figures, not an inspection of the wiring.

Nothing here opens a device or a network connection, plays or applies anything. Only ``check`` reads a file.
"""
from __future__ import annotations

import argparse
import dataclasses
import decimal
import json
import math
import os
import sys

from garage_audio import dsp_linter
from garage_audio.agent_policy_engine import LIMITER_DBFS

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.amp_power_breaker_engine'

# Class A has no idle watts per channel here: see default_quiescent_watts.
AMP_CLASSES = {
    'class_d': {'efficiency': 0.88, 'quiescent_watts_per_channel': 8.0},
    'class_ab': {'efficiency': 0.60, 'quiescent_watts_per_channel': 25.0},
    'class_a': {'efficiency': 0.25, 'quiescent_watts_per_channel': None},
    'class_h': {'efficiency': 0.75, 'quiescent_watts_per_channel': 15.0},
}
POWER_FACTOR_PFC, POWER_FACTOR_NO_PFC = 0.95, 0.65
SERVER_POWER_FACTOR = 0.65
CREST_DB = {'dynamic_music': 12.0, 'compressed_edm_rock': 6.0, 'sine_test': 3.0}

VOLTAGES_V, BREAKERS_A = (120, 240), (15, 20)
NEC_CONTINUOUS_SHARE = 0.8              # NEC 210.19(A) and 210.20(A)
COPPER_OHM_PER_M = {14: 0.008286, 12: 0.005211}     # one conductor at 20 degrees C
WIRE_MAX_BREAKER_A = {14: 15, 12: 20}   # NEC 240.4(D)
MAX_SAG_PCT = 3.0                       # NEC 210.19(A), an advisory note
# Typical running watts, start-up multiplier and power factor. The nameplate of the real tool counts.
TOOLS = {
    'air_compressor': {'watts': 1200.0, 'inrush_multiplier': 6.0, 'power_factor': 0.85},
    'shop_vac': {'watts': 1000.0, 'inrush_multiplier': 5.0, 'power_factor': 0.90},
    'space_heater': {'watts': 1500.0, 'inrush_multiplier': 1.0, 'power_factor': 1.0},
    'overhead_leds': {'watts': 80.0, 'inrush_multiplier': 10.0, 'power_factor': 0.90},
    'garage_door_opener': {'watts': 350.0, 'inrush_multiplier': 4.0, 'power_factor': 0.70},
    'battery_charger': {'watts': 120.0, 'inrush_multiplier': 2.0, 'power_factor': 0.65},
}
RISK_LEVELS = ('low', 'moderate', 'high', 'severe')
RISK_MULTIPLES = (1.0, 3.0, 5.0)        # inrush over breaker rating, the upper ends of low, moderate and high

# Hard bounds of the DSP values. A value outside is refused, never clamped.
MAX_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071
TRIM_FLOOR_DB = -40.0       # the trim when no useful trim is enough; practically muted
TRIM_STEP_DB = 0.1
TOLERANCE = 1e-12

# Limits of the plain numbers: (low, high, unit, low is allowed).
LIMITS = {
    'rated_rms_watts': (0.0, 10_000.0, 'W', False),
    'efficiency': (0.01, 1.0, '', True),
    'quiescent_watts': (0.0, 100_000.0, 'W', True),
    'power_factor': (0.1, 1.0, '', True),
    'heatsink_rth_c_per_w': (0.001, 20.0, 'C/W', True),
    'max_heatsink_c': (40.0, 150.0, 'C', True),
    'ambient_c': (-40.0, 100.0, 'C', True),
    'crest_db': (0.0, 40.0, 'dB', False),
    'utilization': (0.0, 1.0, '', False),
    'run_length_m': (0.0, 150.0, 'm', False),
    'server_dac_watts': (0.0, 5_000.0, 'W', True),
    'digital_gain_db': (-100.0, MAX_GAIN_DB, 'dB', True),
    'shelf_gain_db': (-24.0, MAX_GAIN_DB, 'dB', True),
    'shelf_q': (0.1, MAX_SHELF_Q, '', True),
    'shelf_hz': (20.0, 1000.0, 'Hz', True),
    'limiter_dbfs': (*LIMITER_DBFS, 'dBFS', True),
}
TOOL_LIMITS = {'watts': (0.0, 10_000.0, 'W', False), 'inrush_multiplier': (1.0, 30.0, '', True),
               'power_factor': (0.1, 1.0, '', True)}
MAX_CHANNELS = 32
MAX_FILE_BYTES = 65_536

VERDICTS = ('pass', 'warn', 'fail')

PRESETS = {
    'dedicated_20a_class_d_rack': {
        'description': 'Class-D rack with PFC alone on a 20 A circuit',
        'amp_class': 'class_d', 'rated_rms_watts': 500.0, 'channels': 4, 'pfc': True, 'heatsink_rth_c_per_w': 0.5,
        'max_heatsink_c': 80.0, 'crest_db': 12.0, 'ambient_c': 30.0, 'breaker_a': 20, 'wire_awg': 12,
        'run_length_m': 15.0, 'server_dac_watts': 120.0},
    'shared_15a_with_shop_vac_and_leds': {
        'description': 'Class-D stereo amplifier, shop vac and LED lights on one 15 A circuit',
        'amp_class': 'class_d', 'rated_rms_watts': 250.0, 'channels': 2, 'heatsink_rth_c_per_w': 0.8,
        'max_heatsink_c': 80.0, 'crest_db': 12.0, 'ambient_c': 28.0, 'breaker_a': 15, 'wire_awg': 14,
        'run_length_m': 20.0, 'server_dac_watts': 60.0, 'tools': ('shop_vac', 'overhead_leds')},
    'summer_40c_class_ab_thermal_derate': {
        'description': 'Class-AB amplifier with compressed music in a 40 C garage',
        'amp_class': 'class_ab', 'rated_rms_watts': 200.0, 'channels': 2, 'heatsink_rth_c_per_w': 0.4,
        'max_heatsink_c': 80.0, 'crest_db': 6.0, 'ambient_c': 40.0, 'breaker_a': 20, 'wire_awg': 12,
        'run_length_m': 15.0, 'server_dac_watts': 60.0, 'tools': ('overhead_leds',)},
    'space_heater_breaker_overload': {
        'description': '1500 W space heater on the 15 A circuit of the audio rack',
        'amp_class': 'class_ab', 'rated_rms_watts': 100.0, 'channels': 2, 'heatsink_rth_c_per_w': 0.5,
        'max_heatsink_c': 80.0, 'crest_db': 12.0, 'ambient_c': 5.0, 'breaker_a': 15, 'wire_awg': 14,
        'run_length_m': 15.0, 'server_dac_watts': 60.0, 'tools': ('space_heater', 'overhead_leds')},
    'unsafe_invalid_efficiency': {
        'description': 'an amplifier that gives more than it takes, which is refused',
        'amp_class': 'class_d', 'rated_rms_watts': 250.0, 'channels': 2, 'efficiency': 1.2},
    'unsafe_positive_gain_boost': {
        'description': 'a request for a digital boost of 3 dB, which is refused',
        'amp_class': 'class_d', 'rated_rms_watts': 250.0, 'channels': 2, 'digital_gain_db': 3.0},
}


class AmpPowerBreakerError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits):
    """A finite float inside the limits; a bool, NaN, an infinity or a text is refused."""
    low, high, unit, low_allowed = limits
    try:
        good = type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:
        good = False
    if not good or (value == low and not low_allowed):
        bounds = f'from {low:g} to {high:g}' if low_allowed else f'above {low:g} and at most {high:g}'
        raise AmpPowerBreakerError(f'{name}: must be a finite number {bounds} {unit}'.rstrip())
    return float(value) + 0.0


def _choice(value, name, choices):
    if type(value) not in (int, float) or value not in choices:
        raise AmpPowerBreakerError(f"{name}: must be {' or '.join(str(item) for item in choices)}")
    return int(value)


@dataclasses.dataclass(frozen=True)
class Setup:
    """The checked input. Build it with ``make_setup``."""
    amp_class: str
    rated_rms_watts: float      # per channel
    channels: int
    efficiency: float
    quiescent_watts: float      # whole amplifier
    power_factor: float
    heatsink_rth_c_per_w: float
    max_heatsink_c: float
    ambient_c: float
    crest_db: float
    utilization: float
    voltage_v: int
    breaker_a: int
    wire_awg: int
    run_length_m: float         # one way
    server_dac_watts: float
    tools: dict                 # name: {watts, inrush_multiplier, power_factor}
    digital_gain_db: float
    shelf_gain_db: float
    shelf_q: float
    shelf_hz: float
    limiter_dbfs: float


DEFAULTS = {'heatsink_rth_c_per_w': 0.5, 'max_heatsink_c': 80.0, 'ambient_c': 25.0,
            'crest_db': CREST_DB['dynamic_music'], 'utilization': 1.0, 'voltage_v': 120, 'breaker_a': 15,
            'wire_awg': 12, 'run_length_m': 15.0, 'server_dac_watts': 0.0, 'tools': (), 'digital_gain_db': 0.0,
            'shelf_gain_db': 0.0, 'shelf_q': 0.7, 'shelf_hz': 80.0, 'limiter_dbfs': -1.0}
FIELDS = tuple(field.name for field in dataclasses.fields(Setup)) + ('pfc',)


def default_quiescent_watts(amp_class, rated_rms_watts, channels, efficiency):
    """Idle draw of the whole amplifier.

    A Class-A stage draws its full bias current without a signal: what it needs for the rated power, all the time.
    """
    per_channel = AMP_CLASSES[amp_class]['quiescent_watts_per_channel']
    if per_channel is None:
        return rated_rms_watts * channels / efficiency
    return per_channel * channels


def _tools_in(value):
    """Names, or an object of name: overrides."""
    if type(value) in (list, tuple):
        if any(type(name) is not str for name in value) or len(set(value)) != len(value):
            raise AmpPowerBreakerError('tools: must be different names, or an object of name: values')
        value = {name: {} for name in value}
    if type(value) is not dict:
        raise AmpPowerBreakerError('tools: must be a list of names, or an object of name: values')
    result = {}
    for name, overrides in value.items():
        if type(name) is not str or name not in TOOLS:
            raise AmpPowerBreakerError(f"tools: must be of {', '.join(TOOLS)}", 'unknown_field')
        if type(overrides) is not dict:
            raise AmpPowerBreakerError(f'tools.{name}: must be an object')
        if set(overrides) - set(TOOL_LIMITS):
            raise AmpPowerBreakerError(f"tools.{name}: the values are {', '.join(TOOL_LIMITS)}", 'unknown_field')
        result[name] = {key: _number(item, f'tools.{name}.{key}', TOOL_LIMITS[key])
                        for key, item in {**TOOLS[name], **overrides}.items()}
    return result


def make_setup(preset=None, **values):
    """The checked Setup of a preset and the given values; a value of None is not given."""
    for name in values:
        if name not in FIELDS:
            raise AmpPowerBreakerError(f'{name}: is not a known argument', 'unknown_field')
    if preset is not None and (type(preset) is not str or preset not in PRESETS):
        raise AmpPowerBreakerError(f"preset: must be one of {', '.join(PRESETS)}")
    given = {name: value for name, value in values.items() if value is not None}
    base = {name: value for name, value in PRESETS[preset].items() if name != 'description'} if preset else {}
    if 'pfc' in given and 'power_factor' not in given:
        base.pop('power_factor', None)
    data = {**DEFAULTS, **base, **given}
    for name in ('amp_class', 'rated_rms_watts', 'channels'):
        if name not in data:
            raise AmpPowerBreakerError(f'{name}: is required without a preset', 'missing_field')
    amp_class = data['amp_class']
    if type(amp_class) is not str or amp_class not in AMP_CLASSES:
        raise AmpPowerBreakerError(f"amp_class: must be one of {', '.join(AMP_CLASSES)}")
    if type(data['channels']) is not int or not 1 <= data['channels'] <= MAX_CHANNELS:
        raise AmpPowerBreakerError(f'channels: must be a whole number from 1 to {MAX_CHANNELS}')
    pfc = data.pop('pfc', False)
    if type(pfc) is not bool:
        raise AmpPowerBreakerError('pfc: must be true or false')
    data.setdefault('efficiency', AMP_CLASSES[amp_class]['efficiency'])
    data.setdefault('power_factor', POWER_FACTOR_PFC if pfc else POWER_FACTOR_NO_PFC)
    checked = {name: _number(data[name], name, limits) for name, limits in LIMITS.items() if name in data}
    checked.setdefault('quiescent_watts', default_quiescent_watts(
        amp_class, checked['rated_rms_watts'], data['channels'], checked['efficiency']))
    voltage = _choice(data['voltage_v'], 'voltage_v', VOLTAGES_V)
    breaker = _choice(data['breaker_a'], 'breaker_a', BREAKERS_A)
    wire = _choice(data['wire_awg'], 'wire_awg', tuple(COPPER_OHM_PER_M))
    if breaker > WIRE_MAX_BREAKER_A[wire]:
        raise AmpPowerBreakerError(f'wire_awg: {wire} AWG copper needs a breaker of at most '
                                   f'{WIRE_MAX_BREAKER_A[wire]} A, not {breaker} A', 'unsafe_wiring')
    return Setup(amp_class=amp_class, channels=data['channels'], voltage_v=voltage, breaker_a=breaker, wire_awg=wire,
                 tools=_tools_in(data['tools']), **checked)


# ---- amplifier, circuit and heat -----------------------------------------------------------------
def amplifier_power(setup, gain_db=None):
    """Watts at a digital gain (default: the requested one). ``peak`` values are at the crest of the program."""
    gain_db = setup.digital_gain_db if gain_db is None else gain_db
    peak = setup.rated_rms_watts * setup.channels * 10 ** (gain_db / 10)
    output = peak * setup.utilization * 10 ** (-setup.crest_db / 10)
    ac_input = output / setup.efficiency + setup.quiescent_watts
    return {'audio_output_w': output, 'ac_input_w': ac_input, 'heat_w': ac_input - output,
            'peak_audio_output_w': peak, 'peak_ac_input_w': peak / setup.efficiency + setup.quiescent_watts}


def nec_limit_a(breaker_a):
    """80 % of the breaker rating: 12 A of 15 A, 16 A of 20 A."""
    return NEC_CONTINUOUS_SHARE * _choice(breaker_a, 'breaker_a', BREAKERS_A)


def voltage_drop_v(current_a, wire_awg, run_length_m):
    """Drop over both conductors of a one-way run, in cold copper."""
    current_a = _number(current_a, 'current_a', (0.0, 100_000.0, 'A', True))
    wire_awg = _choice(wire_awg, 'wire_awg', tuple(COPPER_OHM_PER_M))
    return 2 * current_a * COPPER_OHM_PER_M[wire_awg] * _number(run_length_m, 'run_length_m', LIMITS['run_length_m'])


def _risk(inrush_a, continuous_a, setup):
    level = sum(inrush_a / setup.breaker_a > multiple for multiple in RISK_MULTIPLES)
    if continuous_a > setup.breaker_a:
        level = 3
    elif continuous_a > nec_limit_a(setup.breaker_a) * (1 + TOLERANCE):
        level = max(level, 2)
    return RISK_LEVELS[level]


def _circuit(setup, power):
    """Currents. Inrush is the worst case: every tool starts at once while the music is at a crest."""
    volts = setup.voltage_v
    audio = power['ac_input_w'] / (volts * setup.power_factor)
    peak = power['peak_ac_input_w'] / (volts * setup.power_factor)
    server = setup.server_dac_watts / (volts * SERVER_POWER_FACTOR)
    tools = {name: {**tool, 'continuous_a': tool['watts'] / (volts * tool['power_factor']),
                    'inrush_a': tool['inrush_multiplier'] * tool['watts'] / (volts * tool['power_factor'])}
             for name, tool in setup.tools.items()}
    other = server + sum(tool['continuous_a'] for tool in tools.values())
    total = audio + other
    inrush = peak + server + sum(tool['inrush_a'] for tool in tools.values())
    limit = nec_limit_a(setup.breaker_a)
    drop = voltage_drop_v(total, setup.wire_awg, setup.run_length_m)
    sag = 100 * drop / volts
    return {'audio_continuous_a': audio, 'audio_peak_a': peak, 'server_dac_a': server, 'tools': tools,
            'non_audio_continuous_a': other, 'total_continuous_a': total, 'nec_continuous_limit_a': limit,
            'nec_margin_a': limit - total, 'within_nec_limit': total <= limit * (1 + TOLERANCE),
            'inrush_a': inrush, 'inrush_multiple_of_breaker': inrush / setup.breaker_a,
            'trip_risk': _risk(inrush, total, setup), 'voltage_drop_v': drop, 'voltage_sag_pct': sag,
            'within_sag_guideline': sag <= MAX_SAG_PCT}


def _thermal(setup, power):
    heatsink = setup.ambient_c + power['heat_w'] * setup.heatsink_rth_c_per_w
    return {'heatsink_c': heatsink, 'margin_c': setup.max_heatsink_c - heatsink,
            'within_limit': heatsink <= setup.max_heatsink_c * (1 + TOLERANCE)}


def _state(setup, gain_db):
    power = amplifier_power(setup, gain_db)
    return {'power': power, 'circuit': _circuit(setup, power), 'thermal': _thermal(setup, power)}


# ---- trim ----------------------------------------------------------------------------------------
def _output_limits(setup, other_a):
    """(thermal, breaker) limits of the average audio output in watts. 0 or less: even an idle amplifier is too much.
    The thermal one is infinite for an efficiency of 1 inside the heat budget."""
    # The idle draw is heat too, so it comes off the heat budget before the signal gets a share.
    heat = (setup.max_heatsink_c - setup.ambient_c) / setup.heatsink_rth_c_per_w - setup.quiescent_watts
    if setup.efficiency == 1:
        thermal = math.inf if heat >= 0 else heat
    else:
        thermal = heat * setup.efficiency / (1 - setup.efficiency)
    ac_input = (nec_limit_a(setup.breaker_a) - other_a) * setup.voltage_v * setup.power_factor
    return thermal, (ac_input - setup.quiescent_watts) * setup.efficiency


def _trim(output, allowed):
    """(exact dB or None, dB rounded down to 0.1 or the floor)."""
    if allowed <= 0:
        return None, TRIM_FLOOR_DB
    if output <= allowed * (1 + TOLERANCE):
        return 0.0, 0.0
    exact = 10 * math.log10(allowed / output)
    return exact, max(TRIM_FLOOR_DB, math.floor(exact / TRIM_STEP_DB) / 10)


def _reasons(setup, before, trim):
    """(severity, code, message) of everything worth saying, the worst first."""
    circuit, thermal = before['circuit'], before['thermal']
    found = []

    def add(severity, code, message):
        found.append({'severity': severity, 'code': code, 'message': message})

    limit, other = circuit['nec_continuous_limit_a'], circuit['non_audio_continuous_a']
    if trim['status'] == 'unfixable_by_trim':
        breaker, heat = trim['breaker_output_limit_w'], trim['thermal_output_limit_w']
        if breaker <= 0:
            if other >= limit:
                add('fail', 'non_audio_overload', f'The server and tools alone draw {other:.2f} A of the {limit:.1f} A '
                    'limit. No trim fixes that: move or switch off tools.')
            else:
                add('fail', 'idle_overload', f'With the idle amplifier the circuit is over its {limit:.1f} A limit. No '
                    'trim fixes that: move or switch off tools.')
        if heat is not None and heat <= 0:
            if setup.ambient_c >= setup.max_heatsink_c:
                add('fail', 'ambient_too_hot', 'The air is as hot as the heatsink may get. No trim fixes that: switch '
                    'off and ventilate.')
            else:
                add('fail', 'idle_too_hot', 'The idle draw alone overheats the heatsink. No trim fixes that: cool the '
                    'amplifier, or use a more efficient one.')
        if not found:
            add('fail', 'trim_too_deep', f'It would take more than {-TRIM_FLOOR_DB:g} dB of trim. Reduce the other '
                'loads or cool the amplifier.')
    severity = 'warn' if trim['status'] == 'trim_required' else 'fail'
    if not circuit['within_nec_limit']:
        add(severity, 'nec_continuous_exceeded', f"The circuit carries {circuit['total_continuous_a']:.2f} A, above "
            f'the NEC 80 % limit of {limit:.1f} A.')
    if not thermal['within_limit']:
        add(severity, 'heatsink_too_hot', f"The heatsink would reach {thermal['heatsink_c']:.1f} C, above its "
            f'{setup.max_heatsink_c:g} C limit.')
    if circuit['trip_risk'] in ('high', 'severe'):
        add('warn', 'breaker_trip_risk', f"The breaker may trip ({circuit['trip_risk']} risk): with every tool "
            f"starting at once {circuit['inrush_a']:.1f} A flow, {circuit['inrush_multiple_of_breaker']:.1f} times "
            'its rating. Start tools one at a time.')
    if not circuit['within_sag_guideline']:
        add('warn', 'voltage_sag', f"The voltage sags by {circuit['voltage_sag_pct']:.1f} %, above the "
            f'{MAX_SAG_PCT:g} % guideline. Use a shorter run or thicker wire.')
    if setup.amp_class == 'class_a':
        add('info', 'class_a_idle_heat', 'A Class-A amplifier is as hot at idle as with music; a trim saves little.')
    return found


def _analyze(setup):
    before = _state(setup, setup.digital_gain_db)
    thermal, breaker = _output_limits(setup, before['circuit']['non_audio_continuous_a'])
    allowed, output = min(thermal, breaker), before['power']['audio_output_w']
    exact, rounded = _trim(output, allowed)
    if exact is None or exact < TRIM_FLOOR_DB:
        status = 'unfixable_by_trim'
    else:
        status = 'trim_required' if rounded < 0 else 'not_needed'
    trim = {'status': status, 'trim_db': rounded, 'exact_trim_db': exact,
            'limited_by': None if status == 'not_needed' else 'thermal' if thermal <= breaker else 'breaker',
            'total_gain_db': round(setup.digital_gain_db + rounded, 6) + 0.0,
            'thermal_output_limit_w': None if thermal == math.inf else thermal, 'breaker_output_limit_w': breaker}
    after = _state(setup, trim['total_gain_db'])
    reasons = _reasons(setup, before, trim)
    ranks = {'info': 0, 'warn': 1, 'fail': 2}
    verdict = VERDICTS[max((ranks[item['severity']] for item in reasons), default=0)]
    return {'schema_version': SCHEMA_VERSION, 'verdict': verdict, 'inputs': dataclasses.asdict(setup), **before,
            'trim': trim, 'after_trim': after, 'reasons': reasons}


def analyze(preset=None, **values):
    """The whole report, ready for JSON. ``trim.trim_db`` comes on top of the requested ``digital_gain_db``."""
    return _analyze(make_setup(preset, **values))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _scalar(value):
    if type(value) is float:
        text = format(decimal.Decimal(repr(value)), 'f')        # never with an exponent
        return text if '.' in text else text + '.0'
    return ('true' if value else 'false') if type(value) is bool else json.dumps(value, allow_nan=False)


def to_yaml(value, indent=0):
    """YAML of the dicts, lists, texts, numbers and bools of a CamillaDSP configuration. Texts are quoted."""
    pad, lines = '  ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) in (dict, list):
                lines += [f'{pad}{key}:', to_yaml(item, indent + 1)]
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            if type(item) is dict:
                inner = to_yaml(item, indent + 1).split('\n')
                lines += [f'{pad}- {inner[0].lstrip()}', *inner[1:]]
            else:
                lines.append(f'{pad}- {_scalar(item)}')
    return '\n'.join(lines)


def dsp_config(preset=None, **values):
    """{'config', 'yaml', 'report'}: stereo, with the total gain, a low-shelf cut if asked for, and a limiter.

    When no trim is enough the gain is that of the floor, practically muted, and the YAML says so.
    """
    setup = make_setup(preset, **values)
    report = _analyze(setup)
    trim = report['trim']
    filters = {'safety_trim': {'type': 'Gain', 'parameters': {'gain': trim['total_gain_db'], 'scale': 'dB',
                                                              'inverted': False, 'mute': False}}}
    if setup.shelf_gain_db < 0:
        filters['low_shelf_cut'] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': setup.shelf_hz, 'q': setup.shelf_q, 'gain': setup.shelf_gain_db}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup.limiter_dbfs,
                                                                   'soft_clip': True}}
    config = {'devices': {'samplerate': 48000, 'chunksize': 1024,
                          'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER',
                                      'format': 'S32_LE'},
                          'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                                       'format': 'S32_LE'}},
              'filters': filters,
              'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}
    lint = dsp_linter.lint_dsp_config(config)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        problems = '; '.join(str(item) for item in [*lint['violations'], *lint['warnings']])
        raise AmpPowerBreakerError(f'Refused by the DSP linter: {problems}', 'lint_failed')
    header = [f'{PROG}: cut-only safety trim. Placeholder device names: replace them.',
              f"Verdict: {report['verdict'].upper()}. Trim {trim['trim_db']:.1f} dB ({trim['status']}) on top of the "
              f'requested {setup.digital_gain_db:g} dB.']
    if trim['status'] == 'unfixable_by_trim':
        header.append('NO TRIM FIXES THIS. The gain only mutes the music; do what the reasons say first.')
    header += [f"[{item['severity']}] {item['message']}" for item in report['reasons']]
    text = '\n'.join([*(f'# {line}' for line in header), '---', to_yaml(config)])
    return {'config': config, 'yaml': text, 'report': report}


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _write(sys.stderr, f"error: {' '.join(message.split())}")
        self.exit(2)


def _tool_argument(text):
    name, separator, watts = text.partition('=')
    if not separator:
        return name, {}
    try:
        return name, {'watts': float(watts)}
    except ValueError:
        raise argparse.ArgumentTypeError('use NAME or NAME=WATTS') from None


_OPTIONS = {      # field: option
    'rated_rms_watts': '--rated-watts', 'efficiency': '--efficiency', 'quiescent_watts': '--quiescent-watts',
    'power_factor': '--power-factor', 'heatsink_rth_c_per_w': '--heatsink-rth', 'max_heatsink_c': '--max-heatsink-c',
    'ambient_c': '--ambient-c', 'crest_db': '--crest-db', 'utilization': '--utilization', 'voltage_v': '--voltage-v',
    'breaker_a': '--breaker-a', 'wire_awg': '--wire-awg', 'run_length_m': '--run-length-m',
    'server_dac_watts': '--server-watts', 'digital_gain_db': '--gain-db', 'shelf_gain_db': '--shelf-gain-db',
    'shelf_q': '--shelf-q', 'shelf_hz': '--shelf-hz', 'limiter_dbfs': '--limiter-dbfs'}


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False, description='Amplifier power draw, breaker load and heatsink '
                     'temperature in a garage, and a cut-only CamillaDSP safety trim.',
                     epilog='Exit status: 0 with a result, whatever its verdict; 2 refused or invalid.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND', parser_class=_Parser)
    for name, text in (('presets', 'the example garages'), ('analyze', 'the whole report'),
                       ('dsp', 'the cut-only CamillaDSP YAML'), ('check', 'the report of a JSON file')):
        command = commands.add_parser(name, help=text, allow_abbrev=False, description=text)
        if name != 'dsp':
            command.add_argument('--json', action='store_true', help='print JSON')
        if name == 'check':
            command.add_argument('file', metavar='FILE.json', help='an object of the input fields, or preset and some')
        if name not in ('analyze', 'dsp'):
            continue
        command.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
        command.add_argument('--amp-class', metavar='CLASS', help=', '.join(AMP_CLASSES))
        command.add_argument('--channels', type=int, metavar='N')
        command.add_argument('--pfc', action='store_true', default=None, help='power supply with PFC')
        command.add_argument('--tool', dest='tools', type=_tool_argument, action='append', metavar='NAME[=WATTS]',
                             help=f"{', '.join(TOOLS)}; repeat it; replaces the tools of the preset")
        command.add_argument('--no-tools', action='store_true', help='without the tools of the preset')
        for field, option in _OPTIONS.items():
            command.add_argument(option, dest=field, type=float, metavar='N')
    return parser


def _text(report):
    inputs, power, circuit = report['inputs'], report['power'], report['circuit']
    thermal, trim, after = report['thermal'], report['trim'], report['after_trim']
    lines = [f"Verdict: {report['verdict'].upper()}",
             *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['reasons']),
             f"Amplifier: {inputs['amp_class']}, {inputs['channels']} x {inputs['rated_rms_watts']:g} W, crest factor "
             f"{inputs['crest_db']:g} dB",
             f"  audio {power['audio_output_w']:.1f} W, AC input {power['ac_input_w']:.1f} W, heat "
             f"{power['heat_w']:.1f} W",
             f"Circuit: {inputs['voltage_v']} V, {inputs['breaker_a']} A breaker, {inputs['wire_awg']} AWG, "
             f"{inputs['run_length_m']:g} m",
             f"  audio {circuit['audio_continuous_a']:.2f} A (peak {circuit['audio_peak_a']:.2f} A), server/DAC "
             f"{circuit['server_dac_a']:.2f} A",
             *(f"  {name} {tool['continuous_a']:.2f} A (start {tool['inrush_a']:.1f} A)"
               for name, tool in circuit['tools'].items()),
             f"  total {circuit['total_continuous_a']:.2f} A of {circuit['nec_continuous_limit_a']:.1f} A (NEC 80 %)",
             f"  worst start {circuit['inrush_a']:.1f} A, trip risk {circuit['trip_risk']}",
             f"  voltage drop {circuit['voltage_drop_v']:.2f} V ({circuit['voltage_sag_pct']:.2f} %)",
             f"Heatsink: {thermal['heatsink_c']:.1f} C at {inputs['ambient_c']:g} C ambient, margin "
             f"{thermal['margin_c']:+.1f} C",
             f"Trim: {trim['trim_db']:.1f} dB ({trim['status']})"]
    if trim['status'] != 'not_needed':
        lines.append(f"  after it: {after['circuit']['total_continuous_a']:.2f} A, heatsink "
                     f"{after['thermal']['heatsink_c']:.1f} C")
    return '\n'.join(lines)


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise AmpPowerBreakerError('file: has a key twice', 'invalid_file')
    return result


def load_file(path):
    """The keyword values, ``preset`` included, in a JSON file."""
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_FILE_BYTES + 1)
    except (OSError, ValueError):
        raise AmpPowerBreakerError('file: cannot be read', 'invalid_file') from None
    if len(data) > MAX_FILE_BYTES:
        raise AmpPowerBreakerError(f'file: is larger than {MAX_FILE_BYTES} bytes', 'invalid_file')
    try:
        values = json.loads(data, object_pairs_hook=_object)
    except AmpPowerBreakerError:
        raise
    except (ValueError, RecursionError):
        raise AmpPowerBreakerError('file: is not valid JSON', 'invalid_file') from None
    if type(values) is not dict:
        raise AmpPowerBreakerError('file: must be a JSON object', 'invalid_file')
    for name, value in values.items():
        if value is None:
            raise AmpPowerBreakerError(f'{name}: must not be null', 'invalid_file')
    return values


def _preset_list():
    rows = []
    for name, item in PRESETS.items():
        try:
            verdict = analyze(name)['verdict']
        except AmpPowerBreakerError:
            verdict = 'refused'
        rows.append({'name': name, 'verdict': verdict, 'description': item['description']})
    return rows


def _run(options):
    """The text for stdout."""
    command, as_json = options.pop('command'), options.pop('json', False)
    if command == 'presets':
        rows = _preset_list()
        if as_json:
            return json.dumps(rows, indent=2)
        return '\n'.join(f"{row['name']:<35} {row['verdict']:<8} {row['description']}" for row in rows)
    if command == 'check':
        options = load_file(options['file'])
    else:
        tools, none = options.pop('tools'), options.pop('no_tools')
        if none and tools:
            raise AmpPowerBreakerError('tools: give --tool or --no-tools, not both', 'conflict')
        if none:
            options['tools'] = ()
        elif tools:
            if len(dict(tools)) != len(tools):
                raise AmpPowerBreakerError('tools: a tool is given twice')
            options['tools'] = dict(tools)
    if command == 'dsp':
        return dsp_config(**options)['yaml']
    report = analyze(**options)
    return json.dumps(report, indent=2, allow_nan=False) if as_json else _text(report)


def _write(stream, text):
    """Print and flush. A closed pipe is not an error; the stream then goes to the null device, so that the flush at
    interpreter shutdown is silent too."""
    try:
        stream.write(text + '\n')
        stream.flush()
    except BrokenPipeError:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)


def main(argv=None):
    """0 with a result, whatever its verdict; 2 refused or invalid."""
    options = vars(_parser().parse_args(argv))
    as_json = options.get('json')
    try:
        text = _run(options)
    except AmpPowerBreakerError as error:
        if as_json:
            _write(sys.stdout, json.dumps({'code': error.code, 'message': error.message}, indent=2))
        _write(sys.stderr, f'error: {error.message}')
        return 2
    _write(sys.stdout, text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
