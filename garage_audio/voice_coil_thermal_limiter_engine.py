"""Voice-coil heating over a session, and the cut-only trim and limiter that keep the coil in its limit (stdlib only).

``analyze`` puts the average power of a program into a 2-stage thermal RC network, finds the coil temperature, the power
compression and the time to the limit, and derives the smallest cut that keeps the coil at or below its limit.
``emit_camilladsp_yaml`` writes that cut as a CamillaDSP configuration, which dsp_linter has to pass without a warning.

Power (W). The program peaks reach what the amplifier and the driver allow, and the crest factor gives the average:

    delivered_peak_w = min(amp_max_watts, peak_power_rating_w) * 10^(trim_db / 10)
    delivered_rms_w  = delivered_peak_w / 10^(program_crest_factor_db / 10)
    P_th             = delivered_rms_w                   all electrical power becomes heat (true to a few percent)

The input ``limiter_dbfs`` is not credited: a limiter at -1 dBFS makes the real power a little lower than calculated.

Temperature (C). R_th is given, or R_th = (max_coil_temp_c - 25) / rms_power_rating_w. It has a constant split:

    R_coil = 0.7 * R_th       coil to magnet, fast, tau_coil_sec
    R_mag  = 0.3 * R_th       magnet and frame to the air, slow, tau_magnet_sec
    S(t)      = R_coil * (1 - exp(-t / tau_coil)) + R_mag * (1 - exp(-t / tau_magnet))
    T_coil(t) = T_amb + P_th * S(t)                      exact for constant power, everything at ambient at t = 0
    T_ss      = T_amb + P_th * R_th

Copper. The nominal impedance is taken as the resistance at 20 C:

    R(T)           = R_0 * (1 + 0.00393 * (T_coil - 20))
    compression_db = 10 * log10(R(T) / R_0)              below 0 for a coil colder than 20 C

The falling power of a hot coil is not fed back into the heating, which errs on the hot side.

Time to the limit. None if T_ss <= max_coil_temp_c, else the root of T_coil(t) = max_coil_temp_c by bisection. It can be
later than the end of the session; only a coil above its limit within the session counts as an overload.

Protection. T_coil rises steadily, so its maximum is at the end of the session, t_end:

    P_allowed           = (max_coil_temp_c - T_amb) / S(t_end)
    recommended_trim_db = min(0, 10 * log10(P_allowed / P_th at trim 0))       rounded down to 0.0001 dB
    applied_trim_db     = min(recommended_trim_db, requested_trim_db)
    gain                = applied_trim_db                                     a cut-only Gain filter, lowers the average
    limiter             = clamp(limiter_dbfs + trim, -12, -0.1), never above the input limiter

The whole trim goes into the gain filter, so the average power, and so the heat, falls by the trim whatever the
program does. The limiter is lowered by the same trim (down to -12 dBFS) so that nobody gets the old peaks back.
A limiter alone would only shave peaks: a program that stays as loud would lose crest factor instead of average power.

Each session starts at ambient temperature; one that follows another without a pause ends hotter. This is a calculation
from the stated values, not a measurement. Nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import dataclasses
import json
import math
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import ConsensusError, parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1
COPPER_ALPHA_PER_K = 0.00393
COPPER_REFERENCE_C = 20.0
RATING_AMBIENT_C = 25.0
COIL_FRACTION = 0.7

MAX_SESSION_MIN = 240.0                     # the 4-hour play cap
CREST_DB = (3.0, 30.0)
AMBIENT_C = (-40.0, 70.0)
MAX_COIL_TEMP_C = 260.0
LIMITER_DBFS = (-12.0, -0.1)
MIN_TRIM_DB = -150.0                        # the lowest gain of CamillaDSP

HIGH_COMPRESSION_DB = 2.5
HOT_AMBIENT_C = 35.0
LOW_CREST_DB = 7.0
TEMPERATURE_TOLERANCE_C = 1e-6
CHECKPOINTS_MIN = (1.0, 10.0, 60.0)
SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024

OVERLOAD = 'VOICE_COIL_THERMAL_OVERLOAD'
HIGH_COMPRESSION = 'HIGH_THERMAL_COMPRESSION_WARN'
HOT_AMBIENT = 'HOT_GARAGE_AMBIENT_DERATE'
LOW_CREST = 'LOW_CREST_SUSTAINED_DUTY_WARN'
SAFE = 'THERMAL_MARGIN_SAFE'


class VoiceCoilThermalLimiterError(ValueError):
    """An input that is unusable or unsafe, or a result that did not pass its own check."""

    def __init__(self, message, code='unsafe_request'):
        super().__init__(message)
        self.message, self.code = message, code


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VoiceCoilThermalLimiterError(f'{name}: must be a number', 'invalid_argument')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise VoiceCoilThermalLimiterError(f'{name}: must be finite', 'invalid_argument')
    return value


def _refuse(condition, message):
    if condition:
        raise VoiceCoilThermalLimiterError(message)


@dataclasses.dataclass(frozen=True)
class ThermalSetup:
    """The driver, the amplifier and the session. Every value is checked, so an instance is within the bounds."""
    rms_power_rating_w: float
    peak_power_rating_w: float
    nominal_impedance_ohm: float
    amp_max_watts: float
    program_crest_factor_db: float
    session_duration_min: float
    ambient_temp_c: float = 25.0
    max_coil_temp_c: float = 180.0
    coil_thermal_resistance_k_per_w: float | None = None
    tau_coil_sec: float = 20.0
    tau_magnet_sec: float = 600.0
    requested_trim_db: float = 0.0
    limiter_dbfs: float = -1.0
    allow_thermal_overload: bool = False

    def __post_init__(self):
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if field.name == 'allow_thermal_overload':
                continue
            if field.name == 'coil_thermal_resistance_k_per_w' and value is None:
                continue
            object.__setattr__(self, field.name, _number(value, field.name))
        _refuse(self.allow_thermal_overload is not False,
                'allow_thermal_overload: must be false, a thermal overload is never allowed')
        for name in ('rms_power_rating_w', 'nominal_impedance_ohm', 'amp_max_watts', 'tau_coil_sec', 'tau_magnet_sec',
                     'session_duration_min'):
            _refuse(getattr(self, name) <= 0, f'{name}: must be above 0')
        _refuse(self.session_duration_min > MAX_SESSION_MIN,
                f'session_duration_min: must be at most {MAX_SESSION_MIN:g} (the 4-hour play cap)')
        _refuse(self.peak_power_rating_w < self.rms_power_rating_w,
                'peak_power_rating_w: must not be below rms_power_rating_w')
        for name, (low, high) in (('program_crest_factor_db', CREST_DB), ('ambient_temp_c', AMBIENT_C),
                                  ('limiter_dbfs', LIMITER_DBFS)):
            _refuse(not low <= getattr(self, name) <= high, f'{name}: must be from {low:g} to {high:g}')
        _refuse(self.max_coil_temp_c <= self.ambient_temp_c, 'max_coil_temp_c: must be above ambient_temp_c')
        _refuse(self.max_coil_temp_c > MAX_COIL_TEMP_C, f'max_coil_temp_c: must be at most {MAX_COIL_TEMP_C:g}')
        _refuse(self.requested_trim_db > 0, 'requested_trim_db: must be at most 0, a boost is never allowed')
        _refuse(self.requested_trim_db < MIN_TRIM_DB, f'requested_trim_db: must be at least {MIN_TRIM_DB:g}')
        if self.coil_thermal_resistance_k_per_w is None:
            object.__setattr__(self, 'coil_thermal_resistance_k_per_w',
                               (self.max_coil_temp_c - RATING_AMBIENT_C) / self.rms_power_rating_w)
        _refuse(not 0 < self.coil_thermal_resistance_k_per_w < math.inf,
                'coil_thermal_resistance_k_per_w: must be above 0 (without one it is derived from the ratings, '
                f'which needs a max_coil_temp_c above {RATING_AMBIENT_C:g})')

    @property
    def session_sec(self):
        return self.session_duration_min * 60.0


def parse_setup(values):
    """A ThermalSetup from one, or from a dict with the names of its fields."""
    if isinstance(values, ThermalSetup):
        return values
    if not isinstance(values, dict):
        raise VoiceCoilThermalLimiterError('setup: must be an object', 'invalid_argument')
    fields = dataclasses.fields(ThermalSetup)
    unknown = [str(name) for name in values if name not in {field.name for field in fields}]
    missing = [field.name for field in fields if field.default is dataclasses.MISSING and field.name not in values]
    if unknown or missing:
        raise VoiceCoilThermalLimiterError(
            f"setup: {'unknown' if unknown else 'missing'} {', '.join(unknown or missing)}", 'invalid_argument')
    return ThermalSetup(**values)


# ---- model ---------------------------------------------------------------------------------------
def delivered_power(setup, trim_db=0.0):
    """The peak and the average power in W at a cut of ``trim_db``."""
    trim = _number(trim_db, 'trim_db')
    _refuse(trim > 0, 'trim_db: must be at most 0, a boost is never allowed')
    peak = min(setup.amp_max_watts, setup.peak_power_rating_w) * 10 ** (trim / 10)
    return peak, peak / 10 ** (setup.program_crest_factor_db / 10)


def rise_per_watt(setup, time_sec):
    """S(t), the temperature rise in K per W after ``time_sec`` of constant power."""
    time_sec = _number(time_sec, 'time_sec')
    _refuse(time_sec < 0, 'time_sec: must not be below 0')
    total = setup.coil_thermal_resistance_k_per_w
    return (COIL_FRACTION * total * -math.expm1(-time_sec / setup.tau_coil_sec)
            + (1 - COIL_FRACTION) * total * -math.expm1(-time_sec / setup.tau_magnet_sec))


def coil_temperature(setup, time_sec, trim_db=0.0):
    """T_coil in C after ``time_sec``."""
    return setup.ambient_temp_c + delivered_power(setup, trim_db)[1] * rise_per_watt(setup, time_sec)


def steady_state_temperature(setup, trim_db=0.0):
    return setup.ambient_temp_c + delivered_power(setup, trim_db)[1] * setup.coil_thermal_resistance_k_per_w


def hot_resistance(nominal_impedance_ohm, coil_temp_c):
    """R(T) in ohm."""
    cold = _number(nominal_impedance_ohm, 'nominal_impedance_ohm')
    ratio = 1 + COPPER_ALPHA_PER_K * (_number(coil_temp_c, 'coil_temp_c') - COPPER_REFERENCE_C)
    _refuse(not (ratio > 0 and 0 < cold * ratio < math.inf), 'resistance: must be above 0 and finite')
    return cold * ratio


def power_compression_db(coil_temp_c):
    return 10 * math.log10(hot_resistance(1.0, coil_temp_c))


def time_to_limit_min(setup, trim_db=0.0):
    """Minutes until the coil reaches its limit, also if that is after the session, or None if it never does."""
    limit = setup.max_coil_temp_c
    if steady_state_temperature(setup, trim_db) <= limit:
        return None
    low, high = 0.0, 50.0 * max(setup.tau_coil_sec, setup.tau_magnet_sec)
    if not math.isfinite(high) or coil_temperature(setup, high, trim_db) < limit:
        return None                         # the steady state is above the limit by a rounding error only
    for _ in range(200):
        middle = (low + high) / 2
        if coil_temperature(setup, middle, trim_db) < limit:
            low = middle
        else:
            high = middle
    return high / 60.0


def _floor(value):
    """Down to 0.0001 dB, so that rounding never gives less protection."""
    return math.floor(round(value * 1e4, 3)) / 1e4 + 0.0


def required_trim_db(setup):
    """The smallest cut that keeps the coil at or below its limit for the session, 0 if none is needed."""
    allowed = setup.max_coil_temp_c - setup.ambient_temp_c
    rise = delivered_power(setup)[1] * rise_per_watt(setup, setup.session_sec)
    if rise <= allowed:
        return 0.0
    trim = min(0.0, math.floor(10 * math.log10(allowed / rise) * 1e4) / 1e4)
    if coil_temperature(setup, setup.session_sec, trim) > setup.max_coil_temp_c + TEMPERATURE_TOLERANCE_C:
        raise VoiceCoilThermalLimiterError('trim: does not keep the coil in its limit', 'check_failed')
    return trim


def split_trim(limiter_dbfs, trim_db):
    """The new limiter in dBFS and the gain in dB. The gain carries the whole ``trim_db``; the limiter follows it."""
    ceiling, trim = _number(limiter_dbfs, 'limiter_dbfs'), _number(trim_db, 'trim_db')
    low, high = LIMITER_DBFS
    _refuse(not low <= ceiling <= high, f'limiter_dbfs: must be from {low:g} to {high:g}')
    _refuse(trim > 0, 'trim_db: must be at most 0, a boost is never allowed')
    limiter = min(ceiling, max(low, _floor(ceiling + trim)))
    return limiter, min(0.0, trim)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(limiter_dbfs, gain_db=0.0):
    """A stereo configuration with an optional cut and the limiter as the last filter."""
    limiter, gain = _number(limiter_dbfs, 'limiter_dbfs'), _number(gain_db, 'gain_db')
    _refuse(not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1],
            f'limiter_dbfs: must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g}')
    _refuse(gain > 0, 'gain_db: must be at most 0, a boost is never allowed')
    filters = {}
    if gain < 0:
        filters['thermal_trim'] = {'type': 'Gain', 'parameters': {'gain': gain, 'scale': 'dB'}}
    filters['thermal_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}
    device = {'type': 'Alsa', 'channels': 2, 'format': 'S32_LE'}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def check_yaml(text):
    """The linter report of an emitted text. Raises unless it is cut-only and free of violations and warnings."""
    try:
        config = parse_emitted_yaml(text)
    except ConsensusError as error:
        raise VoiceCoilThermalLimiterError(error.message, 'check_failed') from None
    report = lint_dsp_config(config)
    problems = [*report['violations'], *report['warnings']]
    if report['verdict'] != 'pass' or problems:
        details = '; '.join(map(str, problems)) or report['verdict']
        raise VoiceCoilThermalLimiterError(f'dsp_linter: {details}', 'check_failed')
    filters = config['filters']
    gains = [item['parameters']['gain'] for item in filters.values() if item['type'] == 'Gain']
    last = filters[config['pipeline'][-1]['names'][-1]]
    if any(gain > 0 for gain in gains) or last['type'] != 'Limiter' \
            or not LIMITER_DBFS[0] <= last['parameters']['clip_limit'] <= LIMITER_DBFS[1]:
        raise VoiceCoilThermalLimiterError('yaml: not cut-only with a limiter at the end', 'check_failed')
    return report


def _render_yaml(setup, applied, limiter, gain, source_cut):
    notes = ['Voice-coil thermal protection. Not applied: review it and replace the device placeholders.',
             f'Trim {applied:g} dB: limiter {setup.limiter_dbfs:g} -> {limiter:g} dBFS, gain {gain:g} dB.']
    if applied < 0:
        notes.append('The gain filter carries the whole trim, so the average power falls by the trim.')
    return '\n'.join([*(f'# {note}' for note in notes), '---', to_yaml(build_camilladsp_config(limiter, gain)), ''])


# ---- report --------------------------------------------------------------------------------------
def _state(setup, trim):
    """Power, temperatures and compression at one trim."""
    peak, rms = delivered_power(setup, trim)
    end = coil_temperature(setup, setup.session_sec, trim)
    steady = steady_state_temperature(setup, trim)
    _refuse(not (math.isfinite(peak) and math.isfinite(steady)), 'setup: the values are too large to calculate')
    return {'trim_db': trim, 'delivered_peak_w': peak, 'delivered_rms_w': rms, 'thermal_power_w': rms,
            'checkpoints': [{'time_min': time, 'coil_temp_c': coil_temperature(setup, time * 60, trim)}
                            for time in CHECKPOINTS_MIN if time < setup.session_duration_min],
            'coil_temp_c': end, 'steady_state_temp_c': steady,
            'hot_resistance_ohm': hot_resistance(setup.nominal_impedance_ohm, end),
            'compression_db': power_compression_db(end), 'time_to_limit_min': time_to_limit_min(setup, trim)}


def diagnostics(setup, coil_temp_c, compression_db):
    """The flags for the untrimmed coil temperature and compression at the end of the session."""
    flags = [flag for flag, active in (
        (OVERLOAD, coil_temp_c > setup.max_coil_temp_c),
        (HIGH_COMPRESSION, compression_db >= HIGH_COMPRESSION_DB),
        (HOT_AMBIENT, setup.ambient_temp_c >= HOT_AMBIENT_C),
        (LOW_CREST, setup.program_crest_factor_db <= LOW_CREST_DB)) if active]
    return flags or [SAFE]


def _rounded(value):
    if isinstance(value, float):
        return round(value, 6) + 0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    return [_rounded(item) for item in value] if isinstance(value, list) else value


def analyze(setup, preset=None):
    """The whole report as a dict that JSON can hold. The top-level results are those without any trim."""
    setup = parse_setup(setup)
    untrimmed = _state(setup, 0.0)
    recommended = required_trim_db(setup)
    applied = min(recommended, _floor(setup.requested_trim_db))
    limiter, gain = split_trim(setup.limiter_dbfs, applied)
    source_cut = 0.0
    text = _render_yaml(setup, applied, limiter, gain, source_cut)
    lint = check_yaml(text)
    total = setup.coil_thermal_resistance_k_per_w
    return _rounded({
        'schema_version': SCHEMA_VERSION, 'kind': 'voice_coil_thermal_limiter', 'ok': True, 'applied': False,
        'preset': preset, 'inputs': dataclasses.asdict(setup),
        'network': {'r_total_k_per_w': total, 'r_coil_k_per_w': COIL_FRACTION * total,
                    'r_magnet_k_per_w': (1 - COIL_FRACTION) * total},
        **{key: value for key, value in untrimmed.items() if key != 'trim_db'},
        'recommended_trim_db': recommended, 'applied_trim_db': applied,
        'recommended_limiter_dbfs': limiter, 'gain_db': gain, 'source_reduction_db': source_cut,
        'protected': _state(setup, applied),
        'flags': diagnostics(setup, untrimmed['coil_temp_c'], untrimmed['compression_db']),
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')}, 'camilladsp_yaml': text})


def emit_camilladsp_yaml(setup):
    """The checked CamillaDSP configuration as a text."""
    return analyze(setup)['camilladsp_yaml']


# ---- presets -------------------------------------------------------------------------------------
PRESETS = {
    'compressed_edm_hot_summer_overload': ('12 inch subwoofer, compressed EDM for 3 hours at 40 C', {
        'rms_power_rating_w': 500.0, 'peak_power_rating_w': 2000.0, 'nominal_impedance_ohm': 4.0,
        'amp_max_watts': 2000.0, 'program_crest_factor_db': 5.0, 'ambient_temp_c': 40.0,
        'session_duration_min': 180.0}),
    'acoustic_rock_2hr_safe_headroom': ('8 inch woofer, acoustic rock for 2 hours at 24 C', {
        'rms_power_rating_w': 100.0, 'peak_power_rating_w': 400.0, 'nominal_impedance_ohm': 8.0,
        'amp_max_watts': 250.0, 'program_crest_factor_db': 12.0, 'ambient_temp_c': 24.0,
        'session_duration_min': 120.0}),
    'pa_woofer_4hr_cap_moderate_compression': ('15 inch PA woofer for the full 4 hours at 28 C', {
        'rms_power_rating_w': 600.0, 'peak_power_rating_w': 2400.0, 'nominal_impedance_ohm': 8.0,
        'amp_max_watts': 2400.0, 'program_crest_factor_db': 8.0, 'ambient_temp_c': 28.0,
        'tau_coil_sec': 30.0, 'tau_magnet_sec': 1500.0, 'session_duration_min': 240.0}),
    'oversized_amp_bookshelf_thermal_guard': ('5 inch bookshelf woofer on a 500 W amplifier at 26 C', {
        'rms_power_rating_w': 40.0, 'peak_power_rating_w': 300.0, 'nominal_impedance_ohm': 6.0,
        'amp_max_watts': 500.0, 'program_crest_factor_db': 8.0, 'ambient_temp_c': 26.0,
        'tau_coil_sec': 8.0, 'tau_magnet_sec': 300.0, 'session_duration_min': 90.0}),
}
_ROCK = PRESETS['acoustic_rock_2hr_safe_headroom'][1]
UNSAFE_PRESETS = {
    'unsafe_session_300min_exceeds_4hr_cap': ('refused: 300 minutes are over the 4-hour play cap',
                                              {**_ROCK, 'session_duration_min': 300.0}),
    'unsafe_allow_thermal_overload': ('refused: asks to allow a thermal overload',
                                      {**_ROCK, 'allow_thermal_overload': True}),
}
DEFAULT_PRESET = 'acoustic_rock_2hr_safe_headroom'


def preset_values(name):
    """The inputs of a preset, not checked yet, as a new dict."""
    found = {**PRESETS, **UNSAFE_PRESETS}
    if not isinstance(name, str) or name not in found:
        raise VoiceCoilThermalLimiterError(f"preset: must be one of {', '.join(found)}", 'unknown_preset')
    return dict(found[name][1])


def list_presets():
    return [{'name': name, 'safe': name in PRESETS, 'description': text,
             'flags': analyze(values)['flags'] if name in PRESETS else []}
            for name, (text, values) in {**PRESETS, **UNSAFE_PRESETS}.items()]


# ---- command line --------------------------------------------------------------------------------
def _limit_text(minutes):
    return 'never' if minutes is None else f'after {minutes:.1f} min'


def format_report(report):
    inputs, protected = report['inputs'], report['protected']
    points = ', '.join(f"{point['coil_temp_c']:.1f} C at {point['time_min']:g} min" for point in report['checkpoints'])
    lines = [
        f"Voice-coil thermal limiter: {report['preset'] or 'custom'}",
        f"  Flags              {', '.join(report['flags'])}",
        f"  Session            {inputs['session_duration_min']:g} min at {inputs['ambient_temp_c']:g} C, "
        f"crest factor {inputs['program_crest_factor_db']:g} dB",
        f"  Power              {report['delivered_peak_w']:.1f} W peak, {report['delivered_rms_w']:.1f} W average, "
        f"rated {inputs['rms_power_rating_w']:g} W",
        *([f'  Heating            {points}'] if points else []),
        f"  Coil               {report['coil_temp_c']:.1f} C at the end, {report['steady_state_temp_c']:.1f} C steady, "
        f"limit {inputs['max_coil_temp_c']:g} C",
        f"  Limit reached      {_limit_text(report['time_to_limit_min'])}",
        f"  Resistance         {inputs['nominal_impedance_ohm']:g} ohm at 20 C, {report['hot_resistance_ohm']:.2f} ohm hot",
        f"  Compression        {report['compression_db']:.2f} dB",
        f"  Recommended trim   {report['recommended_trim_db']:.4f} dB (applied {report['applied_trim_db']:.4f} dB)",
        f"  Protection         limiter {report['recommended_limiter_dbfs']:.4f} dBFS, gain {report['gain_db']:.4f} dB",
        f"  With protection    {protected['coil_temp_c']:.1f} C, {protected['delivered_rms_w']:.1f} W average, "
        f"{protected['compression_db']:.2f} dB compression"]
    if report['source_reduction_db'] < 0:
        lines.append(f"  Source             turn it down by {-report['source_reduction_db']:.4f} dB too: "
                     'a limiter alone does not lower the average')
    return '\n'.join(lines)


_OVERRIDES = [field.name for field in dataclasses.fields(ThermalSetup) if field.name != 'allow_thermal_overload']


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.voice_coil_thermal_limiter_engine', allow_abbrev=False,
        description='Voice-coil temperature over a session and the cut-only protection for it. Read-only.',
        epilog='Exit status: 0 calculated (read the flags), 2 refused or unusable input.')
    parser.add_argument('--preset', metavar='NAME', default=DEFAULT_PRESET,
                        help='where the inputs come from, default %(default)s')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--json', action='store_true', help='print JSON, which includes the YAML')
    parser.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    group = parser.add_argument_group('inputs, instead of those of the preset')
    for name in _OVERRIDES:
        group.add_argument(f"--{name.replace('_', '-')}", type=float, metavar='N')
    group.add_argument('--allow-thermal-overload', action='store_true', help='always refused')
    return parser


def main(argv=None):
    """Run the command. Returns 0, or 2 for a refused or unusable input."""
    options = _parser().parse_args(argv)
    try:
        if options.list_presets:
            presets = list_presets()
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': presets}, indent=2) if options.json
                  else '\n'.join(f"{item['name']:<39} {item['description']}"
                                 + (f" [{', '.join(item['flags'])}]" if item['flags'] else '') for item in presets))
            return 0
        values = preset_values(options.preset)
        changes = {name: getattr(options, name) for name in _OVERRIDES if getattr(options, name) is not None}
        if options.allow_thermal_overload:
            changes['allow_thermal_overload'] = True
        report = analyze({**values, **changes}, preset=options.preset + (' (changed)' if changes else ''))
    except VoiceCoilThermalLimiterError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print(report['camilladsp_yaml'].rstrip('\n') if options.emit_yaml else format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
