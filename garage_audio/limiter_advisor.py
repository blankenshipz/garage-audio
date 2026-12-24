"""Work out a protection limiter and the high-pass filters that keep a speaker driver alive (stdlib only).

``design_limiter_plan`` turns the ratings of a driver, an amplifier and a DAC into a limiter ceiling in dBFS,
``simulate_protection_margin`` tells what one level does to the driver behind that limiter, and ``audit_limiter_plan``
checks such a plan, also a hand-made one, and never raises.

The levels are those of a sine: 0 dBFS is a sine whose peaks just reach digital full scale, and the driver then gets
``dac_max_vrms * 10^(amp_gain_db / 20)`` volts. The limiter of CamillaDSP is a clamp for peaks without attack, release
or lookahead, so its ceiling is the peak level of the largest sine that passes unchanged. What is driven far above the
ceiling becomes a square wave, which heats up to 3.01 dB more than that sine: every design leaves room for this, the
audit refuses a ceiling that does not, and the simulation counts it.

The safety rule: nothing is ever boosted, the limiter is always on, a ported box always has a subsonic high-pass and a
tweeter always one of at least 800 Hz. Nothing here plays sound, reads a device or applies a setting. Ratings are
nominal: a plan replaces neither the data sheet nor listening for distress.
"""
import json
import math
import re

from .gain_staging import DAC_PRESETS, DEFAULT_PRESET, TWEETER_HPF_HZ, VOLTAGE_VRMS
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
DRIVER_TYPES = ('subwoofer', 'woofer', 'midrange', 'tweeter', 'fullrange')
ENCLOSURES = ('sealed', 'ported', 'horn', 'open_baffle')
DEFAULT_CREST_FACTOR_DB = {'subwoofer': 6.0, 'woofer': 9.0, 'midrange': 10.0, 'tweeter': 12.0, 'fullrange': 10.0}

# Classes of drivers with plausible values, not products. Explicit parameters win over them.
DRIVER_PRESETS = {
    'garage_pa_10': {
        'description': '10 inch PA woofer in a ported box',
        'driver_type': 'woofer', 'enclosure': 'ported', 'rms_power_w': 200.0, 'impedance_ohms': 8.0,
        'sensitivity_db': 95.0, 'ported_tuning_hz': 55.0},
    'compression_tweeter_1in': {
        'description': '1 inch compression driver on a horn',
        'driver_type': 'tweeter', 'enclosure': 'horn', 'rms_power_w': 40.0, 'impedance_ohms': 8.0,
        'sensitivity_db': 107.0, 'tweeter_hpf_hz': 1600.0},
    'ported_sub_15': {
        'description': '15 inch subwoofer in a ported box',
        'driver_type': 'subwoofer', 'enclosure': 'ported', 'rms_power_w': 500.0, 'impedance_ohms': 8.0,
        'sensitivity_db': 96.0, 'ported_tuning_hz': 35.0},
    'sealed_sub_12': {
        'description': '12 inch subwoofer in a sealed box',
        'driver_type': 'subwoofer', 'enclosure': 'sealed', 'rms_power_w': 300.0, 'impedance_ohms': 4.0,
        'sensitivity_db': 87.0},
    'bookshelf_6in': {
        'description': 'passive two-way bookshelf speaker with a 6 inch woofer, ported',
        'driver_type': 'fullrange', 'enclosure': 'ported', 'rms_power_w': 60.0, 'impedance_ohms': 8.0,
        'sensitivity_db': 86.0, 'ported_tuning_hz': 50.0},
    'studio_monitor_8in': {
        'description': '8 inch woofer of a studio monitor, ported',
        'driver_type': 'woofer', 'enclosure': 'ported', 'rms_power_w': 100.0, 'impedance_ohms': 8.0,
        'sensitivity_db': 89.0, 'ported_tuning_hz': 42.0},
}

IMPEDANCE_OHMS, POWER_W, AMP_VRMS = (2.0, 32.0), (0.01, 20_000.0), (0.1, 1000.0)
SENSITIVITY_DB, CREST_FACTOR_DB, AMP_GAIN_DB = (40.0, 130.0), (0.0, 24.0), (0.0, 60.0)
SAFETY_MARGIN_DB, TYPICAL_MARGIN_DB, DEFAULT_MARGIN_DB = (0.0, 24.0), (1.5, 3.0), 2.0
PORT_TUNING_HZ, SUBSONIC_HPF_HZ = (10.0, 200.0), (15.0, 500.0)
SUBSONIC_FACTOR, TWEETER_FLOOR_HZ = 0.75, TWEETER_HPF_HZ[0]
LEVEL_DBFS, TARGET_SPL_DB, DISTANCE_M, FREQUENCY_HZ = (-200.0, 0.0), (0.0, 180.0), (0.1, 1000.0), (1.0, 40000.0)
MAX_FREQUENCIES = 256

# With an unknown gain, a high one is assumed: it gives the lower, safer ceiling.
ASSUMED_AMP_GAIN_DB = 32.0
STRONG_AMP, WEAK_AMP = 2.0, 0.5             # amplifier power relative to the rating of the driver
NEAR_FULL_SCALE_DB, WORKER_MIN_LIMITER_DB = -0.1, -12.0  # what the audio worker accepts as limiter_db
SQUARE_WAVE_DB = 20 * math.log10(math.sqrt(2))  # how much more a square wave heats than a sine of the same peak
HPF_ORDER, MIN_HPF_ORDER = 4, 2
MAX_PASS_Q = 0.7072                         # 1 / sqrt(2), rounded up: a higher Q boosts at the corner
UNLOADED_ATTENUATION_DB = -12.0
DEFAULT_FREQUENCIES_HZ = (20.0, 30.0, 40.0, 60.0, 80.0, 100.0, 200.0, 500.0, 800.0, 2000.0, 8000.0)
# For a limiter that has such controls: a few periods of the lowest frequencies, so that it does not distort them.
TIMING_MS = {  # (lookahead, attack, release)
    'subwoofer': (5.0, 20.0, 400.0), 'woofer': (3.0, 10.0, 250.0), 'midrange': (1.5, 3.0, 120.0),
    'tweeter': (0.5, 0.5, 60.0), 'fullrange': (3.0, 5.0, 250.0)}

MAX_INPUT_BYTES = 4 * 1024 * 1024
SAFETY_RULE = ('Cuts only: the limiter stays on with a ceiling of at most 0 dBFS, a ported box needs a subsonic '
               'high-pass and a tweeter one of at least 800 Hz.')

# Trouble with a file rather than with what was asked for.
RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file'})


class LimiterAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _is_number(value):
    """A finite int or float; a bool is not a number, and an int too large for a float is not finite."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _within(value, limits):
    return _is_number(value) and limits[0] <= value <= limits[1]


def _is_positive(value, high):
    return _is_number(value) and 0 < value <= high


def _number(value, field, limits, unit=''):
    if not _within(value, limits):
        raise LimiterAdvisorError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _positive(value, field, high, unit):
    if not _is_positive(value, high):
        raise LimiterAdvisorError(f'{field}: must be a number above 0 and at most {high:g}{unit}')
    return float(value)


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise LimiterAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _optional(check, value, *rest):
    return None if value is None else check(value, *rest)


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _significant(value):
    return float(f'{value:.9g}')


def _round_down(value):
    """To 0.01 dB, so that a rounded ceiling is never too high."""
    return math.floor(value * 100 + 1e-7) / 100 + 0.0


def _db(ratio):
    return 20 * math.log10(ratio)


def _ratio(level_db):
    return 10 ** (level_db / 20)


# ---- electrical model ----------------------------------------------------------------------------
def _subsonic_floor(tuning_hz):
    return max(SUBSONIC_FACTOR * tuning_hz, SUBSONIC_HPF_HZ[0])


def _reaches(freq_hz, floor_hz):
    return _is_number(freq_hz) and freq_hz >= floor_hz * (1 - 1e-9)


def _levels(rms_power_w, impedance_ohms, crest_factor_db, dac_max_vrms, amp_gain_db, amp_max_vrms):
    """The voltages at the driver, and the digital sine levels that reach them. A level can be above 0 dB."""
    rms = math.sqrt(rms_power_w * impedance_ohms)
    peak = rms * _ratio(crest_factor_db)
    full_scale = dac_max_vrms * _ratio(amp_gain_db)
    levels = {'thermal': _db(rms / full_scale), 'peak': _db(peak / (math.sqrt(2) * full_scale))}
    if amp_max_vrms is not None:
        levels['amplifier'] = _db(amp_max_vrms / full_scale)
    return {'rms': rms, 'peak': peak, 'full_scale': full_scale, 'levels': levels}


def _applied_margin(limit, margin_db):
    """How far the ceiling stays below one limit. For heat, at least as much as a square wave heats more than a sine."""
    return max(margin_db, SQUARE_WAVE_DB) if limit == 'thermal' else margin_db


def _square_wave_vrms(model, ceiling_db):
    """The most the driver gets behind a clamp at this ceiling, whatever the signal, once the amplifier clips too."""
    level = min(ceiling_db, model['levels'].get('amplifier', math.inf))
    return math.sqrt(2) * model['full_scale'] * _ratio(level)


def _clamped_vrms(sine_vrms, limit_vrms):
    """The RMS voltage of a sine whose peaks are cut off at those of a sine of ``limit_vrms``."""
    ratio, square = limit_vrms / sine_vrms, limit_vrms * math.sqrt(2)
    if ratio >= 1:
        return sine_vrms
    if ratio < 1e-4:
        return square  # nothing else is left, and the formula below runs out of digits
    angle = math.asin(ratio)
    mean = 2 / math.pi * ((angle - ratio * math.sqrt(1 - ratio * ratio)) / 2 + ratio * ratio * (math.pi / 2 - angle))
    return min(sine_vrms * math.sqrt(2 * mean), square)


# ---- design --------------------------------------------------------------------------------------
def _with_preset(given, name):
    """The given parameters, completed from the preset where they still fit together."""
    if name is None:
        return given
    preset = {key: value for key, value in DRIVER_PRESETS[_choice(name, 'driver_preset', DRIVER_PRESETS)].items()
              if key != 'description'}
    if given['enclosure'] not in (None, 'ported'):
        preset.pop('ported_tuning_hz', None)
    if given['driver_type'] not in (None, 'tweeter'):
        preset.pop('tweeter_hpf_hz', None)
    return {key: preset.get(key) if value is None else value for key, value in given.items()}


def _amplifier(amp_power_w, amp_gain_db, amp_max_vrms, impedance, dac_vrms):
    """(largest sine in Vrms or None, gain in dB, where the gain came from)."""
    power = _optional(_number, amp_power_w, 'amp_power_w', POWER_W, ' W')
    gain = _optional(_number, amp_gain_db, 'amp_gain_db', AMP_GAIN_DB, ' dB')
    volts = _optional(_number, amp_max_vrms, 'amp_max_vrms', AMP_VRMS, ' Vrms')
    if power is None and gain is None and volts is None:
        raise LimiterAdvisorError('amplifier: give amp_gain_db, and amp_power_w or amp_max_vrms if known',
                                  'missing_parameter')
    limits = [value for value in (volts, None if power is None else math.sqrt(power * impedance)) if value is not None]
    limit = min(limits, default=None)
    if gain is not None:
        return limit, gain, 'amp_gain_db'
    gain = max(ASSUMED_AMP_GAIN_DB, _db(limit / dac_vrms))
    if gain > AMP_GAIN_DB[1]:
        raise LimiterAdvisorError(f'amp_gain_db: is required, because {dac_vrms:g} Vrms from the DAC would need '
                                  f'{gain:.0f} dB', 'missing_parameter')
    return limit, gain, 'assumed'


def _highpasses(driver_type, enclosure, tuning, tweeter_hpf, subsonic_hpf, warnings):
    """(tweeter corner, subsonic corner, filters), each with the floor enforced."""
    filters, is_tweeter = [], driver_type == 'tweeter'
    tweeter_hpf = _optional(_positive, tweeter_hpf, 'tweeter_hpf_hz', TWEETER_HPF_HZ[1], ' Hz')
    if is_tweeter and tweeter_hpf is None:
        raise LimiterAdvisorError(f'tweeter_hpf_hz: a tweeter needs a high-pass of at least {TWEETER_FLOOR_HZ:g} Hz',
                                  'tweeter_hpf_required')
    if tweeter_hpf is not None and tweeter_hpf < TWEETER_FLOOR_HZ:
        raise LimiterAdvisorError(f'tweeter_hpf_hz: must be at least {TWEETER_FLOOR_HZ:g} Hz', 'hpf_too_low')
    if is_tweeter:
        filters.append(_highpass('tweeter_hpf', 'LinkwitzRileyHighpass', tweeter_hpf, True, TWEETER_FLOOR_HZ,
                                 'Lower frequencies move the diaphragm too far.'))
    elif tweeter_hpf is not None:
        warnings.append(f'tweeter_hpf_hz has no use here: the driver is a {driver_type}.')
        tweeter_hpf = None

    floor = SUBSONIC_HPF_HZ[0] if tuning is None else _subsonic_floor(tuning)
    subsonic_hpf = _optional(_positive, subsonic_hpf, 'subsonic_hpf_hz', SUBSONIC_HPF_HZ[1], ' Hz')
    if subsonic_hpf is not None and not _reaches(subsonic_hpf, floor):
        raise LimiterAdvisorError(f'subsonic_hpf_hz: must be at least {floor:g} Hz here', 'hpf_too_low')
    if is_tweeter:
        if subsonic_hpf is not None:
            warnings.append('subsonic_hpf_hz has no use here: the tweeter high-pass is far above it.')
        return tweeter_hpf, None, filters
    if enclosure == 'ported' and subsonic_hpf is None:
        subsonic_hpf = math.ceil(floor * 10 - 1e-7) / 10
        warnings.append(f'No subsonic high-pass was given for the ported box: the plan adds one at {subsonic_hpf:g} '
                        'Hz. Below the port tuning, the air no longer holds the cone back.')
    elif enclosure in ('horn', 'open_baffle') and subsonic_hpf is None:
        warnings.append(f'Below its working range, the enclosure ({enclosure}) hardly holds the cone back: consider '
                        'subsonic_hpf_hz.')
    if subsonic_hpf is not None:
        filters.append(_highpass('subsonic_hpf', 'ButterworthHighpass', subsonic_hpf, enclosure == 'ported', floor,
                                 'Below the port tuning, the cone is unloaded and moves too far.'
                                 if enclosure == 'ported' else 'Limits how far the cone moves.'))
    return None, subsonic_hpf, filters


def _highpass(name, kind, freq, required, floor, reason):
    return {'name': name, 'type': 'highpass', 'enabled': True, 'required': required, 'freq_hz': freq,
            'min_freq_hz': floor, 'order': HPF_ORDER, 'alignment': kind, 'reason': reason}


def _preview(filters, clip_limit):
    names = [entry['name'] for entry in filters]
    return {
        'applied': False,
        'filters': {
            **{entry['name']: {'type': 'BiquadCombo', 'parameters': {
                'type': entry['alignment'], 'freq': entry['freq_hz'], 'order': entry['order']}} for entry in filters},
            'protect_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': clip_limit, 'soft_clip': False}}},
        'pipeline': [{'type': 'Filter', 'channels': [0], 'names': [*names, 'protect_limiter']}]}


def design_limiter_plan(driver_type=None, rms_power_w=None, impedance_ohms=None, *, driver_preset=None,
                        sensitivity_db=None, enclosure=None, ported_tuning_hz=None, amp_power_w=None, amp_gain_db=None,
                        amp_max_vrms=None, dac_preset=None, dac_max_vrms=None, crest_factor_db=None,
                        safety_margin_db=DEFAULT_MARGIN_DB, tweeter_hpf_hz=None, subsonic_hpf_hz=None):
    """The limiter ceiling and the high-pass filters for one driver, as a preview. Nothing is applied.

    A ``driver_preset`` fills in what is not given. ``dac_max_vrms`` wins over the level of ``dac_preset``. Of
    ``amp_power_w`` (into this impedance) and ``amp_max_vrms``, the lower voltage counts. Without ``amp_gain_db``, at
    least 32 dB are assumed, with a warning. The ceiling is the lowest of the thermal, the peak and the amplifier level
    minus ``safety_margin_db``, and at most 0 dBFS. Below the thermal level it always stays at least SQUARE_WAVE_DB, so
    that also a square wave is within the rating.
    """
    given = _with_preset({
        'driver_type': driver_type, 'rms_power_w': rms_power_w, 'impedance_ohms': impedance_ohms,
        'sensitivity_db': sensitivity_db, 'enclosure': enclosure, 'ported_tuning_hz': ported_tuning_hz,
        'tweeter_hpf_hz': tweeter_hpf_hz, 'subsonic_hpf_hz': subsonic_hpf_hz}, driver_preset)
    for field in ('driver_type', 'rms_power_w', 'impedance_ohms'):
        if given[field] is None:
            raise LimiterAdvisorError(f'{field}: is required without a driver_preset', 'missing_parameter')
    kind = _choice(given['driver_type'], 'driver_type', DRIVER_TYPES)
    box = _choice('sealed' if given['enclosure'] is None else given['enclosure'], 'enclosure', ENCLOSURES)
    power = _number(given['rms_power_w'], 'rms_power_w', POWER_W, ' W')
    impedance = _number(given['impedance_ohms'], 'impedance_ohms', IMPEDANCE_OHMS, ' ohm')
    sensitivity = _optional(_number, given['sensitivity_db'], 'sensitivity_db', SENSITIVITY_DB, ' dB')
    crest = _number(DEFAULT_CREST_FACTOR_DB[kind] if crest_factor_db is None else crest_factor_db, 'crest_factor_db',
                    CREST_FACTOR_DB, ' dB')
    margin = _number(safety_margin_db, 'safety_margin_db', SAFETY_MARGIN_DB, ' dB')
    tuning = _optional(_number, given['ported_tuning_hz'], 'ported_tuning_hz', PORT_TUNING_HZ, ' Hz')
    if kind == 'tweeter' and box == 'ported':
        raise LimiterAdvisorError('enclosure: a tweeter cannot be ported')
    if box == 'ported' and tuning is None:
        raise LimiterAdvisorError('ported_tuning_hz: is required for a ported enclosure', 'missing_parameter')
    if box != 'ported' and tuning is not None:
        raise LimiterAdvisorError('ported_tuning_hz: is only for a ported enclosure')

    dac_max_vrms = _optional(_number, dac_max_vrms, 'dac_max_vrms', VOLTAGE_VRMS, ' Vrms')
    if dac_preset is None and dac_max_vrms is None:
        dac_preset = DEFAULT_PRESET
    _optional(_choice, dac_preset, 'dac_preset', DAC_PRESETS)
    dac_vrms = DAC_PRESETS[dac_preset]['max_vrms'] if dac_max_vrms is None else dac_max_vrms
    amp_limit, gain, gain_source = _amplifier(amp_power_w, amp_gain_db, amp_max_vrms, impedance, dac_vrms)

    warnings, steps = [], []
    tweeter_hpf, subsonic, filters = _highpasses(kind, box, tuning, given['tweeter_hpf_hz'], given['subsonic_hpf_hz'],
                                                 warnings)
    model = _levels(power, impedance, crest, dac_vrms, gain, amp_limit)
    levels, full_scale = model['levels'], model['full_scale']
    lowered = {name: level - _applied_margin(name, margin) for name, level in levels.items()}
    binding = min(lowered, key=lowered.get)
    ceilings = {name: _round_down(min(0.0, level)) for name, level in lowered.items()}
    clip_limit = ceilings[binding]

    amp_power = None if amp_limit is None else amp_limit ** 2 / impedance
    if gain_source == 'assumed':
        warnings.append(f'The amplifier gain is not known: {gain:.1f} dB was assumed. With a higher gain, this ceiling '
                        'does not protect the driver.')
        steps.append('Look up or measure the voltage gain of the amplifier, with its level control as used, and '
                     'design again with amp_gain_db.')
    if amp_power is None:
        warnings.append('The largest output of the amplifier is not known, so its clipping was not checked.')
    elif amp_power > STRONG_AMP * power * (1 + 1e-9):  # the power went through a square root and back
        warnings.append(f'The amplifier can deliver {amp_power:.0f} W, {amp_power / power:.1f} times the rating of the '
                        'driver: only the limiter prevents damage.')
        steps.append('Lower the level control of the amplifier, so that the driver does not depend on the limiter.')
    elif amp_power < WEAK_AMP * power * (1 - 1e-9):
        warnings.append(f'The amplifier delivers only {amp_power:.0f} W for a driver of {power:g} W: when pushed, it '
                        'clips, and the harmonics of clipping can destroy tweeters.')
    if binding == 'amplifier':
        steps.append('The ceiling keeps the amplifier out of clipping, which it reaches before the driver its limit.')
    if clip_limit < WORKER_MIN_LIMITER_DB:
        warnings.append(f'The ceiling of {clip_limit:.2f} dBFS is far down, and below the {WORKER_MIN_LIMITER_DB:g} '
                        'dBFS that the audio worker accepts: too much gain follows the limiter.')
        steps.append('Use less amplifier gain or an analog pad, then design again; that also lowers the hiss.')
    if clip_limit > NEAR_FULL_SCALE_DB:
        warnings.append('The system cannot reach the limit of the driver even at 0 dBFS, so the limiter never works '
                        'against heat.')
        steps.append(f'Still set the limiter to {NEAR_FULL_SCALE_DB:g} dBFS or less, for peaks between the samples.')
    if not _within(margin, TYPICAL_MARGIN_DB):
        warnings.append(f'A safety margin of {margin:g} dB is outside the usual {TYPICAL_MARGIN_DB[0]:g} to '
                        f'{TYPICAL_MARGIN_DB[1]:g} dB.')
    if binding == 'thermal' and margin < SQUARE_WAVE_DB and clip_limit < 0:
        steps.append(f'The ceiling is {SQUARE_WAVE_DB:.2f} dB below the thermal limit, more than the safety margin of '
                     f'{margin:g} dB: driven far above it, a clamping limiter makes a square wave, which heats that much '
                     'more than a sine.')
    steps.append('Put the limiter last on the channel, after the high-pass filters, and test at a low level first.')
    lookahead, attack, release = TIMING_MS[kind]
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'driver_type': kind, 'enclosure': box,
        'parameters': {
            'driver_preset': driver_preset, 'rms_power_w': power, 'impedance_ohms': impedance,
            'sensitivity_db': sensitivity, 'crest_factor_db': crest, 'safety_margin_db': margin,
            'ported_tuning_hz': tuning, 'tweeter_hpf_hz': tweeter_hpf, 'subsonic_hpf_hz': subsonic,
            'dac_preset': dac_preset, 'dac_level_source': 'dac_preset' if dac_max_vrms is None else 'dac_max_vrms',
            'dac_max_vrms': _significant(dac_vrms), 'amp_gain_db': _tidy(gain), 'amp_gain_source': gain_source,
            'amp_max_vrms': _optional(_significant, amp_limit)},
        'voltages': {
            'rms_limit_vrms': _significant(model['rms']), 'peak_limit_v': _significant(model['peak']),
            'amp_max_vrms': _optional(_significant, amp_limit), 'amp_power_w': _optional(_significant, amp_power),
            'dac_full_scale_vrms': _significant(dac_vrms),
            'driver_full_scale_vrms': _significant(full_scale),
            'driver_full_scale_after_clipping_vrms': _significant(min(full_scale, amp_limit or math.inf))},
        'limiter': {
            'enabled': True, 'type': 'Limiter', 'clip_limit': clip_limit, 'binding_limit': binding,
            'safety_margin_db': margin, 'rms_ceiling_dbfs': ceilings['thermal'],
            'peak_ceiling_dbfs': ceilings['peak'], 'amp_ceiling_dbfs': ceilings.get('amplifier', 0.0),
            'levels_before_margin_db': {f'{name}_db': _tidy(level) for name, level in levels.items()},
            'timing': {
                'lookahead_ms': lookahead, 'attack_ms': attack, 'release_ms': release,
                'note': 'Only for a limiter with such controls. The CamillaDSP Limiter has none: it clamps at once.'}},
        'filters': filters,
        'camilladsp_preview': _preview(filters, clip_limit),
        'assumptions': [
            '0 dBFS is a full-scale sine; its voltage at the driver is the DAC output times the amplifier gain.',
            'The rating is thermal, in continuous RMS watts into the nominal impedance; real impedance varies.',
            'The peak limit is the RMS limit plus the crest factor. Excursion is not calculated from driver data.',
            'The preview uses channel 0 as a placeholder.'],
        'warnings': warnings, 'recommendations': steps}


# ---- simulation ----------------------------------------------------------------------------------
def _highpass_entry(entry):
    """(corner, order) of an enabled high-pass in ``filters`` that protects; otherwise None."""
    if not isinstance(entry, dict) or entry.get('type') != 'highpass' or entry.get('enabled', True) is not True:
        return None
    freq, order = entry.get('freq_hz'), entry.get('order')
    if not _is_positive(freq, FREQUENCY_HZ[1]) or type(order) is not int or not MIN_HPF_ORDER <= order <= 16:
        return None
    return freq, order


def _attenuation_db(freq, corner, order, alignment):
    """Magnitude of a Butterworth high-pass, or of two of half the order for Linkwitz-Riley."""
    sections = 2 if alignment == 'LinkwitzRileyHighpass' else 1
    exponent = 2 * order / sections * (math.log10(corner) - math.log10(freq))
    power = 10 ** exponent if exponent < 300 else math.inf
    return -10 * sections * (math.log10(1 + power) if power < math.inf else exponent)


def _from_plan(plan):
    """What the simulation needs of a plan. An unsafe plan can be simulated, an unreadable one cannot."""
    if isinstance(plan, dict) and isinstance(plan.get('plan'), dict) and 'parameters' not in plan:
        plan = plan['plan']
    try:
        if not isinstance(plan, dict):
            raise LimiterAdvisorError('must be a dict')
        parameters, limiter, filters = (plan.get(key) for key in ('parameters', 'limiter', 'filters'))
        for name, value, expected in (('parameters', parameters, dict), ('limiter', limiter, dict),
                                      ('filters', filters, (list, tuple))):
            if not isinstance(value, expected):
                raise LimiterAdvisorError(f'{name}: is missing or not a {"dict" if expected is dict else "list"}')
        kind = _choice(plan.get('driver_type'), 'driver_type', DRIVER_TYPES)
        crest = parameters.get('crest_factor_db')
        return plan, {
            'driver_type': kind, 'enclosure': _choice(plan.get('enclosure'), 'enclosure', ENCLOSURES),
            'power': _number(parameters.get('rms_power_w'), 'rms_power_w', POWER_W, ' W'),
            'impedance': _number(parameters.get('impedance_ohms'), 'impedance_ohms', IMPEDANCE_OHMS, ' ohm'),
            'crest': _number(DEFAULT_CREST_FACTOR_DB[kind] if crest is None else crest, 'crest_factor_db',
                             CREST_FACTOR_DB, ' dB'),
            'dac': _number(parameters.get('dac_max_vrms'), 'dac_max_vrms', VOLTAGE_VRMS, ' Vrms'),
            'amp_gain': _number(parameters.get('amp_gain_db'), 'amp_gain_db', AMP_GAIN_DB, ' dB'),
            'amp_limit': _optional(_number, parameters.get('amp_max_vrms'), 'amp_max_vrms', AMP_VRMS, ' Vrms'),
            'sensitivity': _optional(_number, parameters.get('sensitivity_db'), 'sensitivity_db', SENSITIVITY_DB,
                                     ' dB'),
            'tuning': _optional(_number, parameters.get('ported_tuning_hz'), 'ported_tuning_hz', PORT_TUNING_HZ,
                                ' Hz'),
            'ceiling': _number(limiter.get('clip_limit'), 'limiter.clip_limit', LEVEL_DBFS, ' dBFS')
            if limiter.get('enabled') is True else None,
            'highpasses': [(*found, entry.get('alignment')) for entry in filters
                           if (found := _highpass_entry(entry)) is not None]}
    except LimiterAdvisorError as error:
        raise LimiterAdvisorError(f'plan: {error}', 'invalid_plan') from None


def _drive(digital_drive_dbfs, target_spl_db, distance_m, given, full_scale):
    """(level in dBFS, target or None)."""
    if (digital_drive_dbfs is None) == (target_spl_db is None):
        raise LimiterAdvisorError('level: give either digital_drive_dbfs or target_spl_db')
    distance = _optional(_number, distance_m, 'distance_m', DISTANCE_M, ' m')
    if digital_drive_dbfs is not None:
        return _number(digital_drive_dbfs, 'digital_drive_dbfs', LEVEL_DBFS, ' dBFS'), distance, None
    target = _number(target_spl_db, 'target_spl_db', TARGET_SPL_DB, ' dB SPL')
    if distance is None:
        raise LimiterAdvisorError('distance_m: is required with target_spl_db', 'missing_parameter')
    if given['sensitivity'] is None:
        raise LimiterAdvisorError('sensitivity_db: is required for target_spl_db', 'missing_parameter')
    power_db = target - given['sensitivity'] + _db(distance)
    needed = power_db + 10 * math.log10(given['impedance']) - _db(full_scale)
    return max(LEVEL_DBFS[0], min(0.0, needed)), distance, {
        'target_spl_db': target, 'required_power_w': _significant(10 ** (power_db / 10)),
        'required_level_db': _tidy(needed), 'reachable_at_full_scale': needed <= 0}


def simulate_protection_margin(plan=None, *, digital_drive_dbfs=None, target_spl_db=None, distance_m=None,
                               test_frequencies_hz=None, **design_options):
    """What a steady sine of one level does to the driver behind the limiter. Nothing is played or applied.

    Give a ``plan``, or the parameters of ``design_limiter_plan``. The level is ``digital_drive_dbfs``, or follows from
    ``target_spl_db`` at ``distance_m`` in a free field. The heat is that of the sine as the limiter and the amplifier
    clamp it, with a peak at the ceiling. ``frequency_bands`` adds the high-pass filters of the plan at every frequency.
    """
    if plan is None:
        try:
            plan = design_limiter_plan(**design_options)
        except TypeError:
            raise LimiterAdvisorError('unknown parameter: only those of design_limiter_plan are allowed') from None
    elif any(value is not None for value in design_options.values()):
        raise LimiterAdvisorError('plan: give either a plan or driver parameters, not both')
    whole = plan
    plan, given = _from_plan(plan)
    impedance, rating, amp_limit = given['impedance'], given['power'], given['amp_limit']
    model = _levels(rating, impedance, given['crest'], given['dac'], given['amp_gain'], amp_limit)
    full_scale = model['full_scale']
    drive, distance, target = _drive(digital_drive_dbfs, target_spl_db, distance_m, given, full_scale)
    frequencies = _frequencies(test_frequencies_hz)
    ceiling = given['ceiling']
    limiter_vrms = math.inf if ceiling is None else full_scale * _ratio(ceiling)
    limit = min(limiter_vrms, amp_limit or math.inf)

    def output(level):
        """(RMS voltage, watts) of a sine of that level, after the limiter and the amplifier."""
        volts = _clamped_vrms(full_scale * _ratio(level), limit)
        return volts, volts * volts / impedance

    unlimited = full_scale * _ratio(drive)
    volts, watts = output(drive)
    raw_volts = _clamped_vrms(unlimited, amp_limit or math.inf)
    peak = math.sqrt(2) * min(unlimited, limit)
    reduction = 0.0 if ceiling is None else max(0.0, drive - ceiling)
    amp_clips = amp_limit is not None and min(unlimited, limiter_vrms) > amp_limit * (1 + 1e-6)
    thermal_headroom, peak_headroom = 10 * math.log10(rating / watts), _db(model['peak'] / peak)

    bands, floor = _bands(given, drive, output, rating, frequencies)
    protected = floor is None or any(_reaches(freq, floor) for freq, *_ in given['highpasses'])
    audit = audit_limiter_plan(whole)
    warnings = []
    if not audit['ok']:
        warnings.append('The plan fails its safety audit: do not use it.')
    if ceiling is None:
        warnings.append('The limiter is not enabled: nothing holds the level back.')
    if watts > rating * (1 + 1e-6):
        warnings.append(f'The driver gets {watts:.1f} W, {100 * watts / rating:.0f} % of its rating'
                        + (': clamped peaks heat more than a sine. Lower the drive or use more safety margin.'
                           if reduction else '.'))
    if peak_headroom < -1e-6:
        warnings.append(f'The peaks exceed the limit of the driver by {-peak_headroom:.2f} dB.')
    if reduction:
        warnings.append(f'The limiter takes off {reduction:.2f} dB. The CamillaDSP Limiter clamps, so this is audible '
                        'distortion.')
    if amp_clips:
        warnings.append('The amplifier clips.')
    if not protected:
        warnings.append(f'No high-pass of at least {floor:g} Hz protects the driver: '
                        + ('low frequencies can destroy the tweeter.' if given['driver_type'] == 'tweeter' else
                           'below the port tuning, the cone is unloaded and moves too far.'))
    if target is not None and not target['reachable_at_full_scale']:
        warnings.append(f"The target needs {target['required_level_db']:.2f} dB more than full scale: it cannot be "
                        'reached, and 0 dBFS was simulated.')
    elif target is not None and (reduction or amp_clips):
        warnings.append('The target is not reached cleanly: the limiter or the amplifier holds the level back.')
    spl = None
    if given['sensitivity'] is not None:
        # The level of the unclamped part: distortion is no useful loudness.
        spl = given['sensitivity'] + 10 * math.log10(min(unlimited, limit) ** 2 / impedance) - _db(distance or 1.0)
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'driver_type': given['driver_type'],
        'enclosure': given['enclosure'],
        'drive': {'digital_drive_dbfs': _tidy(drive), 'source': 'digital_drive_dbfs' if target is None else
                  'target_spl_db', 'target': target},
        'limiter': {
            'enabled': ceiling is not None, 'clip_limit': ceiling, 'gain_reduction_db': _tidy(reduction),
            'limiting': reduction > 0,
            'headroom_margin_db': None if ceiling is None else _tidy(ceiling - drive)},
        'thermal': {
            'driver_vrms': _significant(volts), 'power_w': _significant(watts), 'rated_power_w': rating,
            'power_pct_of_rating': _tidy(100 * watts / rating), 'headroom_db': _tidy(thermal_headroom),
            'power_without_limiter_w': _significant(raw_volts ** 2 / impedance),
            'within_rating': watts <= rating * (1 + 1e-6)},
        'peak': {
            'driver_peak_v': _significant(peak), 'peak_limit_v': _significant(model['peak']),
            'headroom_db': _tidy(peak_headroom), 'within_limit': peak_headroom >= -1e-6},
        'amplifier': {'max_vrms': amp_limit, 'clips': amp_clips},
        'spl': None if spl is None else {'spl_db': _tidy(spl), 'distance_m': distance or 1.0},
        'excursion': {
            'protection_required': floor is not None, 'min_hpf_hz': floor, 'protected': protected,
            'unloading_risk': given['enclosure'] == 'ported' and not protected,
            'tweeter_risk': given['driver_type'] == 'tweeter' and not protected,
            'frequency_bands': bands},
        'plan_audit': {'ok': audit['ok'], 'applied': False, 'violations': audit['violations']},
        'warnings': warnings}


def _frequencies(values):
    if values is None:
        return DEFAULT_FREQUENCIES_HZ
    if not isinstance(values, (list, tuple)) or not 0 < len(values) <= MAX_FREQUENCIES:
        raise LimiterAdvisorError(f'test_frequencies_hz: must be a list of 1 to {MAX_FREQUENCIES} frequencies')
    return [_number(value, 'test_frequencies_hz', FREQUENCY_HZ, ' Hz') for value in values]


def _bands(given, drive, output, rating, frequencies):
    """(what happens at every frequency, lowest safe corner of the high-pass or None)."""
    tweeter = given['driver_type'] == 'tweeter'
    if tweeter:
        floor = loaded_from = TWEETER_FLOOR_HZ
    elif given['enclosure'] == 'ported':
        # A ported box of unknown tuning can only be held to the lowest corner there is.
        loaded_from = given['tuning'] or SUBSONIC_HPF_HZ[0]
        floor = _subsonic_floor(loaded_from)
    else:
        floor = loaded_from = None
    protected = floor is not None and any(_reaches(freq, floor) for freq, *_ in given['highpasses'])
    bands = []
    for freq in frequencies:
        cut = sum(_attenuation_db(freq, *highpass) for highpass in given['highpasses'])
        volts, watts = output(max(-1000.0, drive + cut))
        risk, reason = 'low', 'within the range where the driver is controlled'
        if loaded_from is not None and freq < loaded_from:
            where = 'below 800 Hz' if tweeter else f'below the port tuning of {loaded_from:g} Hz'
            if not protected:
                risk, reason = 'high', f'{where}, without a sufficient high-pass'
            elif cut > UNLOADED_ATTENUATION_DB:
                risk, reason = 'moderate', f'{where}, and the high-pass takes off only {-cut:.1f} dB'
            else:
                reason = f'{where}, but the high-pass takes off {-cut:.1f} dB'
        bands.append({
            'freq_hz': freq, 'hpf_attenuation_db': _tidy(cut), 'driver_vrms': _significant(volts),
            'power_w': _significant(watts), 'power_pct_of_rating': _tidy(100 * watts / rating),
            'excursion_risk': risk, 'reason': reason})
    return bands, floor


# ---- audit ---------------------------------------------------------------------------------------
MAX_DEPTH, MAX_NODES, MAX_FINDINGS = 32, 100_000, 100
STATED_TOLERANCE, LEVEL_TOLERANCE_DB = 1e-6, 1e-4  # relative, and in dB; the values in a report are rounded
CHECKS = ('structure', 'finite_numbers', 'not_applied', 'zero_gain', 'parameters', 'limiter', 'driver_limit',
          'subsonic_hpf', 'tweeter_hpf', 'digital_drive')
ALWAYS_CHECKED = CHECKS[:7]
_GAIN_KEY = re.compile(r'gain|boost|trim|makeup|volume', re.IGNORECASE)
# Not a gain of the signal processing: the amplifier is what it is, and a reduction is a positive number of dB.
NOT_A_BOOST = ('amp_gain_db', 'amp_gain_source', 'gain_reduction_db')
_LEVEL_KEY = re.compile(r'_dbfs$|^clip_limit$|ceiling', re.IGNORECASE)
_NUMBER_KEY = re.compile(r'_(?:db|hz|w|v|vrms|ohms?|ms|m|pct)$', re.IGNORECASE)
# The only filters the audit can show to be cut-only, with their subtypes. Everything else is a violation.
AUDITABLE_FILTERS = {
    'Limiter': None, 'Gain': None, 'Delay': None,
    'Biquad': ('Highpass', 'Lowpass', 'HighpassFO', 'LowpassFO', 'Peaking'),
    'BiquadCombo': tuple(family + kind for family in ('LinkwitzRiley', 'Butterworth')
                         for kind in ('Highpass', 'Lowpass'))}


def _is_cut(value):
    return _is_number(value) and value <= 0


def _preview_highpass(entry):
    """(corner, order) of a CamillaDSP high-pass that protects; otherwise None."""
    parameters = entry['parameters']
    kind, freq = parameters.get('type'), parameters.get('freq')
    order = parameters.get('order') if entry['type'] == 'BiquadCombo' else 2 if kind == 'Highpass' else 0
    if kind not in ('Highpass', 'LinkwitzRileyHighpass', 'ButterworthHighpass') or type(order) is not int \
            or order < MIN_HPF_ORDER or not _is_positive(freq, FREQUENCY_HZ[1]):
        return None
    return freq, order


class _Audit:
    def __init__(self):
        self.violations, self.warnings, self.failed, self.nodes = [], [], set(), 0
        self.applicable = set(ALWAYS_CHECKED)

    def fail(self, check, message):
        self.failed.add(check)
        self.violations.append(message)

    # ---- everywhere
    def sweep(self, value, where='', depth=0, is_gain=False):
        """Check every gain, level, ``applied`` and number, wherever it is: somebody may copy it."""
        self.nodes += 1
        if depth > MAX_DEPTH or self.nodes > MAX_NODES:
            raise ValueError('too deep or too large')
        if isinstance(value, dict):
            for key, item in value.items():
                name = str(key)[:40]
                at = f'{where}.{name}' if where else name
                self.entry(name, item, at)
                gain = name not in NOT_A_BOOST and (is_gain or bool(_GAIN_KEY.search(name)))
                self.sweep(item, at, depth + 1, gain)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                self.sweep(item, f'{where}[{index}]', depth + 1, is_gain)
        else:
            if type(value) in (int, float) and not _is_number(value):
                self.fail('finite_numbers', f'{where}: is not a finite number')
            if is_gain and not _is_cut(value) and not (where.endswith('scale') and value in (None, 'dB')):
                self.fail('zero_gain', f'{where}: must be a finite number of at most 0 dB')

    def entry(self, name, item, at):
        filled = isinstance(item, (dict, list, tuple)) and len(item) > 0  # its content is swept on its own
        if name == 'applied' and item is not False:
            self.fail('not_applied', f'{at}: must be false; a plan is only a preview')
        elif name == 'scale' and item not in (None, 'dB'):
            self.fail('zero_gain', f'{at}: must be dB; a linear gain cannot be compared with 0 dB')
        elif name == 'bypassed' and item not in (None, False):
            self.fail('limiter', f'{at}: must be false; protection cannot be bypassed')
        elif name == 'digital_drive_dbfs':
            self.drive(item, at)
        elif _LEVEL_KEY.search(name) and not _is_cut(item):
            self.fail('limiter', f'{at}: must be a finite number of at most 0 dBFS')
        elif _NUMBER_KEY.search(name) and item is not None and not filled and not _is_number(item):
            self.fail('finite_numbers', f'{at}: must be a finite number')

    def drive(self, value, at):
        self.applicable.add('digital_drive')
        if not _is_cut(value):
            self.fail('digital_drive', f'{at}: must be a finite number of at most 0 dBFS')

    # ---- the plan
    def plan(self, plan):
        self.sweep(plan)
        if isinstance(plan.get('plan'), dict) and 'parameters' not in plan:
            plan = plan['plan']  # as printed with --json
        if 'applied' not in plan:
            self.fail('not_applied', 'applied: is missing; it must be false')
        kind, box = plan.get('driver_type'), plan.get('enclosure')
        for field, value, allowed in (('driver_type', kind, DRIVER_TYPES), ('enclosure', box, ENCLOSURES)):
            if not isinstance(value, str) or value not in allowed:
                self.fail('structure', f"{field}: must be one of {', '.join(allowed)}")
        parameters, limiter = self.section(plan, 'parameters'), self.section(plan, 'limiter')
        limit = self.parameters(parameters, kind)
        self.stated_voltages(plan.get('voltages'), limit)
        floors = self.floors(parameters, kind, box)
        ceiling = self.limiter(limiter, limit, parameters)
        self.filters(plan.get('filters'), parameters, floors)
        self.preview(plan.get('camilladsp_preview'), ceiling, limit, floors)

    def section(self, plan, name):
        if isinstance(plan.get(name), dict):
            return plan[name]
        self.fail('structure', f'{name}: is missing or not a dict')
        return {}

    def parameters(self, parameters, kind):
        """The model of ``_levels``, or None if it cannot be worked out."""
        good = True
        for field, limits, needed in (
                ('rms_power_w', POWER_W, True), ('impedance_ohms', IMPEDANCE_OHMS, True),
                ('dac_max_vrms', VOLTAGE_VRMS, True), ('amp_gain_db', AMP_GAIN_DB, True),
                ('amp_max_vrms', AMP_VRMS, False), ('crest_factor_db', CREST_FACTOR_DB, False),
                ('safety_margin_db', SAFETY_MARGIN_DB, False), ('sensitivity_db', SENSITIVITY_DB, False)):
            value = parameters.get(field)
            if value is None and not needed:
                continue
            if value is None:
                self.fail('parameters', f'parameters.{field}: is missing')
            elif not _within(value, limits):
                self.fail('parameters', f'parameters.{field}: must be a number from {limits[0]:g} to {limits[1]:g}')
            else:
                continue
            good = False
        if parameters.get('amp_gain_source') == 'assumed':
            self.warnings.append('parameters.amp_gain_db: was only assumed. With a higher gain, the limiter does not '
                                 'protect the driver.')
        crest = parameters.get('crest_factor_db')
        if crest is None:
            crest = DEFAULT_CREST_FACTOR_DB.get(kind) if isinstance(kind, str) else None
        if not good or crest is None:
            self.fail('driver_limit', 'limiter.clip_limit: cannot be checked without valid driver, DAC and amplifier '
                                      'parameters')
            return None
        return _levels(parameters['rms_power_w'], parameters['impedance_ohms'], crest, parameters['dac_max_vrms'],
                       parameters['amp_gain_db'], parameters.get('amp_max_vrms'))

    def stated_voltages(self, voltages, model):
        if voltages is None or model is None:
            return
        if not isinstance(voltages, dict):
            self.fail('structure', 'voltages: must be a dict')
            return
        for field, name in (('rms_limit_vrms', 'rms'), ('peak_limit_v', 'peak'),
                            ('driver_full_scale_vrms', 'full_scale')):
            if field in voltages and not (_is_number(voltages[field]) and math.isclose(
                    voltages[field], model[name], rel_tol=STATED_TOLERANCE)):
                self.fail('driver_limit', f'voltages.{field}: does not follow from the parameters, which give '
                                          f'{model[name]:.4g}')

    def floors(self, parameters, kind, box):
        """{check: lowest safe corner} of the high-pass filters this driver needs."""
        floors, tuning = {}, parameters.get('ported_tuning_hz')
        if box == 'ported':
            if _within(tuning, PORT_TUNING_HZ):
                floors['subsonic_hpf'] = _subsonic_floor(tuning)
            else:
                self.fail('subsonic_hpf', 'parameters.ported_tuning_hz: must be a number from {:g} to {:g} for a '
                                          'ported enclosure'.format(*PORT_TUNING_HZ))
                floors['subsonic_hpf'] = SUBSONIC_HPF_HZ[0]
        elif tuning is not None:
            self.fail('structure', 'parameters.ported_tuning_hz: contradicts the enclosure, which is not ported')
        if kind == 'tweeter':
            floors['tweeter_hpf'] = TWEETER_FLOOR_HZ
        self.applicable.update(floors)
        for check in ('subsonic_hpf', 'tweeter_hpf'):
            stated = parameters.get(f'{check}_hz')
            floor = floors.get(check, TWEETER_FLOOR_HZ if check == 'tweeter_hpf' else SUBSONIC_HPF_HZ[0])
            if stated is not None and not _reaches(stated, floor):
                self.fail(check, f'parameters.{check}_hz: must be a number of at least {floor:g} Hz')
        return floors

    def limiter(self, limiter, model, parameters):
        if limiter.get('enabled') is not True:
            self.fail('limiter', 'limiter.enabled: must be true; the limiter cannot be switched off')
        if limiter.get('type', 'Limiter') != 'Limiter':
            self.fail('limiter', 'limiter.type: must be Limiter')
        for field, name in (('rms_ceiling_dbfs', 'thermal'), ('peak_ceiling_dbfs', 'peak')):
            if model is not None and _is_number(limiter.get(field)) \
                    and limiter[field] > model['levels'][name] + LEVEL_TOLERANCE_DB:
                self.fail('driver_limit', f'limiter.{field}: is above the {name} limit of the driver, which is '
                                          f"{model['levels'][name]:.2f} dBFS")
        ceiling = limiter.get('clip_limit')
        if not _is_cut(ceiling):
            self.fail('limiter', 'limiter.clip_limit: must be a finite number of at most 0 dBFS')
            return None
        self.ceiling(ceiling, 'limiter.clip_limit', model)
        if ceiling > NEAR_FULL_SCALE_DB:
            self.warnings.append(f'limiter.clip_limit: {ceiling:g} dBFS leaves no room for peaks between the samples; '
                                 f'use {NEAR_FULL_SCALE_DB:g} dBFS or less.')
        if model is None:
            return ceiling
        levels, margin = model['levels'], parameters.get('safety_margin_db')
        assumed = 'assumed ' if margin is None else ''
        margin = TYPICAL_MARGIN_DB[0] if margin is None else margin
        allowed = min(levels['thermal'], levels['peak'])
        if allowed - margin + LEVEL_TOLERANCE_DB < ceiling <= allowed + LEVEL_TOLERANCE_DB:
            self.fail('driver_limit', f'limiter.clip_limit: is only {max(allowed - ceiling, 0.0):.2f} dB below the limit '
                                      f'of the driver, less than the {assumed}safety margin of {margin:g} dB')
        if ceiling > levels.get('amplifier', math.inf) + LEVEL_TOLERANCE_DB:
            self.warnings.append('limiter.clip_limit: the amplifier clips before the limiter works.')
        # A clamp turns what is driven far above the ceiling into a square wave, which heats SQUARE_WAVE_DB more. The
        # driver has to survive that whatever margin the plan states: a smaller number there protects nothing.
        square = _square_wave_vrms(model, ceiling)
        if square > model['rms'] * (1 + 1e-6):
            share = f"{100 * (square / model['rms']) ** 2:.0f} % of the rated power"
            safe = model['levels']['thermal'] - SQUARE_WAVE_DB
            self.fail('driver_limit', f'limiter.clip_limit: at {ceiling:g} dBFS a signal driven far above the limiter '
                                      f'becomes a square wave with {share}; use at most {safe:.2f} dBFS')
        self.warnings.append('parameters: the ratings are those the plan states; compare them with the data sheets of '
                             'the driver and the amplifier.')
        return ceiling

    def ceiling(self, ceiling, at, model):
        if model is None:
            return
        allowed = min(model['levels']['thermal'], model['levels']['peak'])
        if ceiling > allowed + LEVEL_TOLERANCE_DB:
            self.fail('driver_limit', f'{at}: {ceiling:g} dBFS lets more through than the driver takes, which is '
                                      f'{allowed:.2f} dBFS')

    def filters(self, filters, parameters, floors):
        if not isinstance(filters, (list, tuple)):
            self.fail('structure', 'filters: is missing or not a list')
            filters = ()
        found = []
        for index, entry in enumerate(filters):
            if not isinstance(entry, dict) or not isinstance(entry.get('type'), str):
                self.fail('structure', f'filters[{index}]: must be a dict with a type')
                continue
            if entry['type'] != 'highpass':
                self.fail('structure', f'filters[{index}]: only entries of the type highpass can be checked')
                continue
            highpass = _highpass_entry(entry)
            if highpass is None:
                self.fail('structure', f'filters[{index}]: must be an enabled high-pass with a freq_hz and an order '
                                       f'of at least {MIN_HPF_ORDER}')
                continue
            found.append(highpass)
        self.protected(found, floors, 'filters')

    def protected(self, highpasses, floors, at):
        for check, floor in floors.items():
            if not any(_reaches(freq, floor) for freq, _ in highpasses):
                what = 'a tweeter' if check == 'tweeter_hpf' else 'a ported enclosure'
                self.fail(check, f'{at}: {what} needs a high-pass of at least {floor:g} Hz')

    # ---- the CamillaDSP preview
    def preview(self, preview, ceiling, model, floors):
        if preview is None:
            self.warnings.append('camilladsp_preview: is missing, so no configuration was checked.')
            return
        filters, pipeline = (preview.get(key) if isinstance(preview, dict) else None
                             for key in ('filters', 'pipeline'))
        if not isinstance(filters, dict) or not isinstance(pipeline, (list, tuple)) or not pipeline:
            self.fail('structure', 'camilladsp_preview: must be a dict with filters and a pipeline')
            return
        if 'applied' not in preview:
            self.fail('not_applied', 'camilladsp_preview.applied: is missing; it must be false')
        limiters, highpasses = set(), {}
        for name, entry in filters.items():
            at = f'camilladsp_preview.filters.{str(name)[:40]}'
            if not self.filter(entry, at):
                continue
            if entry['type'] == 'Limiter':
                limiters.add(name)
                clip = entry['parameters'].get('clip_limit')
                if not _is_cut(clip):
                    self.fail('limiter', f'{at}.parameters.clip_limit: must be a finite number of at most 0 dBFS')
                    continue
                self.ceiling(clip, f'{at}.parameters.clip_limit', model)
                if ceiling is not None and clip > ceiling + LEVEL_TOLERANCE_DB:
                    self.fail('limiter', f'{at}.parameters.clip_limit: is higher than limiter.clip_limit')
            elif (highpass := _preview_highpass(entry)) is not None:
                highpasses[name] = highpass
        self.pipeline(pipeline, filters, limiters, highpasses, floors)

    def filter(self, entry, at):
        """Whether the filter can be read; one that cannot be shown to only cut is a violation."""
        parameters = entry.get('parameters') if isinstance(entry, dict) else None
        if not isinstance(parameters, dict) or not isinstance(entry.get('type'), str):
            self.fail('structure', f'{at}: must have a type and parameters')
            return False
        kind, subtype, q = entry['type'], parameters.get('type'), parameters.get('q')
        if kind not in AUDITABLE_FILTERS:
            self.fail('zero_gain', f'{at}: the type {kind[:40]} cannot be shown to only cut')
        elif AUDITABLE_FILTERS[kind] is None:
            if kind == 'Gain' and 'gain' not in parameters:
                self.fail('zero_gain', f'{at}: has no gain')
        elif not isinstance(subtype, str) or subtype not in AUDITABLE_FILTERS[kind]:
            self.fail('zero_gain', f'{at}: the {kind} type {str(subtype)[:40]} cannot be shown to only cut')
        elif subtype in ('Highpass', 'Lowpass') and not _is_positive(q, MAX_PASS_Q):
            self.fail('zero_gain', f'{at}.parameters.q: must be above 0 and at most {MAX_PASS_Q:g}; a higher Q boosts '
                                   'at the corner')
        elif subtype == 'Peaking' and 'gain' not in parameters:
            self.fail('zero_gain', f'{at}: has no gain')
        else:
            return True
        return kind in AUDITABLE_FILTERS and AUDITABLE_FILTERS[kind] is None

    def pipeline(self, pipeline, filters, limiters, highpasses, floors):
        """On every channel, the high-pass filters come before the limiter, and the limiter comes last."""
        channels = {}
        for index, step in enumerate(pipeline):
            at = f'camilladsp_preview.pipeline[{index}]'
            names, used = (step.get(key) if isinstance(step, dict) else None for key in ('names', 'channels'))
            if not isinstance(names, (list, tuple)) or not isinstance(used, (list, tuple)) or not used \
                    or step.get('type') != 'Filter' or any(type(channel) is not int or channel < 0 for channel in used):
                self.fail('structure', f'{at}: must be a Filter step with channels and names')
                continue
            if any(not isinstance(name, str) or name not in filters for name in names):
                self.fail('structure', f'{at}.names: must be names from filters')
                continue
            for channel in dict.fromkeys(used):
                channels.setdefault(channel, []).extend(names)
        if not channels:
            self.fail('limiter', 'camilladsp_preview.pipeline: no channel has a limiter')
        for channel, names in channels.items():
            at = f'camilladsp_preview.pipeline: channel {channel}'
            if not names or names[-1] not in limiters:
                self.fail('limiter', f'{at} must end with the limiter')
            self.protected([highpasses[name] for name in names if name in highpasses], floors, at)


def audit_limiter_plan(plan, digital_drive_dbfs=None):
    """Check a plan against the fixed limits: ``{'ok', 'safe', 'applied', 'checks', 'violations', 'warnings'}``.

    The plan may come from ``design_limiter_plan``, as ``{'plan': ...}`` as the command line prints it, or from
    anywhere else. The limits of the driver are worked out again from ``parameters``. ``digital_drive_dbfs`` is the
    level the plan is meant for, if there is one. This never raises: what is missing or cannot be read is a violation.
    ``checks`` lists for each group of limits whether it passed; one with ``applicable`` false had nothing to look at.
    """
    audit = _Audit()
    try:
        if digital_drive_dbfs is not None:
            audit.drive(digital_drive_dbfs, 'digital_drive_dbfs')
        if isinstance(plan, dict):
            audit.plan(plan)
        else:
            audit.failed.update(CHECKS)
            audit.violations.append('the plan must be a dict')
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        audit.failed.update(CHECKS)
        audit.violations.append(f'the plan could not be read completely ({type(error).__name__})')
    applicable, ok = audit.applicable | audit.failed, not audit.violations
    return {'schema_version': SCHEMA_VERSION, 'ok': ok, 'safe': ok, 'applied': False,
            'checks': [{'name': name, 'ok': name not in audit.failed, 'applicable': name in applicable}
                       for name in CHECKS],
            'violations': list(dict.fromkeys(audit.violations))[:MAX_FINDINGS],
            'warnings': list(dict.fromkeys(audit.warnings))[:MAX_FINDINGS]}


# ---- command line --------------------------------------------------------------------------------
DESIGN_OPTIONS = {
    'driver_preset': 'driver_preset', 'driver_type': 'driver_type', 'rms_power': 'rms_power_w',
    'impedance': 'impedance_ohms', 'sensitivity': 'sensitivity_db', 'enclosure': 'enclosure',
    'port_tuning_hz': 'ported_tuning_hz', 'amp_power': 'amp_power_w', 'amp_gain_db': 'amp_gain_db',
    'amp_vrms': 'amp_max_vrms', 'dac_preset': 'dac_preset', 'dac_vrms': 'dac_max_vrms',
    'crest_factor_db': 'crest_factor_db', 'safety_margin_db': 'safety_margin_db', 'tweeter_hpf_hz': 'tweeter_hpf_hz',
    'subsonic_hpf_hz': 'subsonic_hpf_hz'}
SIMULATE_OPTIONS = {'digital_drive_dbfs': 'digital_drive_dbfs', 'target_spl_db': 'target_spl_db',
                    'distance_m': 'distance_m', 'frequency_hz': 'test_frequencies_hz'}


def error_payload(error):
    """{'code', 'message'} of a LimiterAdvisorError."""
    return {'code': error.code, 'message': str(error)}


def _read(text, option):
    """The JSON value of an option: the text itself if it starts like an object or a list, otherwise a file."""
    if text.lstrip().startswith(('{', '[')):
        try:
            return json.loads(text)
        except (ValueError, RecursionError):
            raise LimiterAdvisorError(f'{option}: not valid JSON', 'invalid_json') from None
    try:
        return read_json_file(text, option, MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise LimiterAdvisorError(str(error), error.code) from None


def _given(names, args):
    return {field: getattr(args, name) for name, field in names.items() if getattr(args, name) is not None}


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio limiter`` action, or LimiterAdvisorError."""
    if action == 'audit':
        return audit_limiter_plan(_read(args.plan_json, '--plan-json'))
    if action == 'design' and args.list_presets:
        return {'ok': True, 'applied': False, 'presets': {name: dict(preset) for name, preset in
                                                          DRIVER_PRESETS.items()}}
    options = _given(DESIGN_OPTIONS, args)
    if action == 'design':
        plan = design_limiter_plan(**options)
        return {'ok': audit_limiter_plan(plan)['ok'], 'applied': False, 'plan': plan}
    if args.plan_json is not None:
        plan = _read(args.plan_json, '--plan-json')
        if plan is None:  # a file with null is not the same as no plan
            raise LimiterAdvisorError('plan: must be a dict', 'invalid_plan')
        options['plan'] = plan
    return {'ok': True, 'applied': False,
            'simulation': simulate_protection_margin(**options, **_given(SIMULATE_OPTIONS, args))}


def _format_plan(plan):
    given, volts, limiter = plan['parameters'], plan['voltages'], plan['limiter']
    preset = f" ({given['driver_preset']})" if given['driver_preset'] else ''
    yield f"Limiter plan for a {plan['driver_type']}, {plan['enclosure']}{preset}. Nothing was applied."
    yield (f"  Driver           {given['rms_power_w']:g} W into {given['impedance_ohms']:g} ohm: at most "
           f"{volts['rms_limit_vrms']:.2f} Vrms, peaks of {volts['peak_limit_v']:.2f} V")
    amp = 'output not known' if volts['amp_max_vrms'] is None else \
        f"{volts['amp_max_vrms']:.2f} Vrms ({volts['amp_power_w']:.0f} W)"
    yield f"  Amplifier        {amp}, gain {given['amp_gain_db']:.1f} dB" \
          + (' (assumed)' if given['amp_gain_source'] == 'assumed' else '')
    yield (f"  0 dBFS           {volts['dac_full_scale_vrms']:.3f} Vrms from the DAC, "
           f"{volts['driver_full_scale_vrms']:.2f} Vrms at the driver before the amplifier clips")
    yield (f"  Limiter ceiling  {limiter['clip_limit']:.2f} dBFS, set by the {limiter['binding_limit']} limit with a "
           f"margin of {_applied_margin(limiter['binding_limit'], limiter['safety_margin_db']):.3g} dB")
    yield f"  RMS, peak        {limiter['rms_ceiling_dbfs']:.2f} dBFS, {limiter['peak_ceiling_dbfs']:.2f} dBFS"
    for entry in plan['filters']:
        yield (f"  High-pass        {entry['freq_hz']:g} Hz, {6 * entry['order']} dB/octave ({entry['name']}"
               f"{', required' if entry['required'] else ''})")
    timing = limiter['timing']
    yield (f"  Timing           lookahead {timing['lookahead_ms']:g} ms, attack {timing['attack_ms']:g} ms, release "
           f"{timing['release_ms']:g} ms, if the limiter has such controls")
    yield 'Recommended:'
    yield from (f'  - {step}' for step in plan['recommendations'])


def _format_simulation(report):
    limiter, thermal, peak = report['limiter'], report['thermal'], report['peak']
    yield f"Protection margin of a {report['driver_type']}, {report['enclosure']}. Nothing was played or applied."
    yield f"  Drive            {report['drive']['digital_drive_dbfs']:.2f} dBFS"
    if limiter['enabled']:
        yield (f"  Limiter          ceiling {limiter['clip_limit']:.2f} dBFS, takes off "
               f"{limiter['gain_reduction_db']:.2f} dB, margin {limiter['headroom_margin_db']:.2f} dB")
    else:
        yield '  Limiter          OFF'
    yield (f"  Heat             {thermal['power_w']:.2f} W, {thermal['power_pct_of_rating']:.1f} % of "
           f"{thermal['rated_power_w']:g} W, headroom {thermal['headroom_db']:.2f} dB")
    yield (f"  Peaks            {peak['driver_peak_v']:.2f} V of {peak['peak_limit_v']:.2f} V, headroom "
           f"{peak['headroom_db']:.2f} dB")
    if report['spl'] is not None:
        yield f"  Level            {report['spl']['spl_db']:.1f} dB SPL at {report['spl']['distance_m']:g} m"
    for band in report['excursion']['frequency_bands']:
        yield (f"  {band['freq_hz']:>7g} Hz       {band['power_w']:.2f} W, excursion risk {band['excursion_risk']}: "
               f"{band['reason']}")


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    if 'presets' in report:
        return '\n'.join(f"{name:<24} {preset['description']}, {preset['rms_power_w']:g} W, "
                         f"{preset['impedance_ohms']:g} ohm" for name, preset in report['presets'].items())
    if action == 'simulate':
        report = report['simulation']
        lines = [*_format_simulation(report)]
    else:
        lines = [f"Safety audit: {'passed' if report['ok'] else 'FAILED'}"]
        if action == 'audit':
            lines += [f'  - {text}' for text in report['violations']]
        else:
            report = report['plan']
            lines = [*_format_plan(report), *lines]
    return '\n'.join([*lines, *(f'Warning: {text}' for text in report['warnings']), SAFETY_RULE])
