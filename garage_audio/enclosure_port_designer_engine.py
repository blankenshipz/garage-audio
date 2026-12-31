"""Box volume, Helmholtz port length, pipe resonance and port velocity of a DIY garage subwoofer (stdlib only).

``design`` takes a dict of inputs, or the name of a preset, and returns a plain JSON-ready report with a cut-only
CamillaDSP configuration. ``REQUIRED``, ``DEFAULTS`` and ``LIMITS`` give the inputs, their defaults and their ranges.

Speed of sound at the temperature T in C:

    c = 331.3 sqrt(1 + T / 273.15) m/s

Sealed box with the net volume V_b:

    alpha = V_as / V_b        Q_tc = Q_ts sqrt(1 + alpha)        f_c = f_s sqrt(1 + alpha)
    f_3 = f_c sqrt(a + sqrt(a^2 + 1)) with a = 1 / (2 Q_tc^2) - 1
    peak = 20 log10(Q_tc^2 / sqrt(Q_tc^2 - 0.25)) dB at f_c Q_tc / sqrt(Q_tc^2 - 0.5), only if Q_tc > 1 / sqrt(2)

Ported box tuned to F_b, in SI units:

    S_p = N pi r^2 (round) or N w h (slot)        r_eq = sqrt(S_p / (N pi))
    L_eff = c^2 S_p / (4 pi^2 F_b^2 V_b)          L_phys = L_eff - 2 k r_eq, with k = 0.85 flared, 0.732 unflared
    f_pipe = c / (2 L_eff)                        a warning below 2.5 times the crossover
    v = 2 pi F_b V_d / S_p with V_d = S_d X_max   a warning above 25 m/s flared, 17 m/s unflared
    S_min = 2 pi F_b V_d / v_limit

    gross volume = net volume + driver displacement + S_p L_phys

A ported cone is unloaded below F_b, so its subsonic high-pass is mandatory: at least max(18 Hz, 0.75 F_b). A sealed
box gets an 18 Hz rumble guard. A sealed peak above 1.5 dB is cut. Nothing is ever boosted: no Linkwitz transform.

These are small-signal, lossless formulas for the values typed in, not a measurement. Nothing here plays sound, opens
a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .target_curves import peaking_response_db

SCHEMA_VERSION = 1

# ---- flags
ENCLOSURE_ALIGNMENT_OPTIMAL = 'ENCLOSURE_ALIGNMENT_OPTIMAL'
PORT_CHUFFING_WARN = 'PORT_CHUFFING_WARN'
PORT_PIPE_RESONANCE_IN_PASSBAND_WARN = 'PORT_PIPE_RESONANCE_IN_PASSBAND_WARN'
HIGH_QTC_BOOM_CUT_TRIM_APPLIED = 'HIGH_QTC_BOOM_CUT_TRIM_APPLIED'
PORTED_SUBSONIC_HPF_VERIFIED = 'PORTED_SUBSONIC_HPF_VERIFIED'
CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED = 'CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED'

# ---- hard safety limits; no option relaxes them
LIMITER_DBFS = (-12.0, -0.1)
SUBSONIC_FLOOR_HZ = 18.0
SUBSONIC_SHARE = 0.75                       # of the tuning of a ported box

# ---- physics
END_CORRECTION = {True: 0.85, False: 0.732}             # flared, unflared; per end, times the radius
VELOCITY_LIMIT_M_S = {True: 25.0, False: 17.0}
PIPE_SHARE = 2.5
BUTTERWORTH_Q = 1.0 / math.sqrt(2.0)
BOOM_PEAK_DB = 1.5
TRIM_Q = (0.5, 0.6, 0.7, 0.85, 1.0, 1.2, 1.4, 1.7, 2.0, 2.4, 2.8, 3.4, 4.0, 5.0, 6.0, 8.0, 10.0)
SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
TOLERANCE = 1e-9                            # relative, so that a value exactly at a limit passes

# ---- inputs: the lowest and highest value, both allowed, and the unit
LIMITS = {
    'fs_hz': (15.0, 80.0, 'Hz'),
    'qts': (0.18, 1.0, ''),
    'vas_liters': (5.0, 800.0, 'L'),
    'sd_cm2': (100.0, 2500.0, 'cm2'),
    'xmax_mm': (2.0, 45.0, 'mm'),
    'driver_displacement_liters': (0.5, 15.0, 'L'),
    'net_volume_liters': (10.0, 600.0, 'L'),
    'target_fb_hz': (18.0, 70.0, 'Hz'),
    'port_diameter_cm': (4.0, 30.0, 'cm'),
    'slot_width_cm': (2.0, 120.0, 'cm'),
    'slot_height_cm': (1.0, 60.0, 'cm'),
    'crossover_hz': (50.0, 150.0, 'Hz'),
    'temperature_c': (-10.0, 45.0, 'C'),
    'limiter_db': (*LIMITER_DBFS, 'dBFS'),
}
PORT_COUNT = (1, 4)
CHOICES = {'enclosure_type': ('sealed', 'ported'), 'port_shape': ('round', 'slot')}
PORT_FIELDS = {'round': ('port_diameter_cm',), 'slot': ('slot_width_cm', 'slot_height_cm')}
BOOLEANS = ('port_flared', 'allow_unprotected_ported_box', 'allow_positive_box_eq_boost')
REQUIRED = ('fs_hz', 'qts', 'vas_liters', 'sd_cm2', 'xmax_mm', 'enclosure_type', 'net_volume_liters')
DEFAULTS = {
    'driver_displacement_liters': 3.0, 'target_fb_hz': None, 'port_shape': None, 'port_diameter_cm': None,
    'slot_width_cm': None, 'slot_height_cm': None, 'port_count': 1, 'port_flared': True, 'crossover_hz': 80.0,
    'temperature_c': 20.0, 'limiter_db': -1.0, 'subsonic_hpf_hz': None,
    'allow_unprotected_ported_box': False, 'allow_positive_box_eq_boost': False,
}
FIELDS = (*REQUIRED, *DEFAULTS)
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'


class EnclosureDesignError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(EnclosureDesignError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name):
    low, high, unit = LIMITS[name]
    if not _is_finite(value) or not low <= value <= high:
        kind = UnsafeRequestError if name == 'limiter_db' else EnclosureDesignError
        raise kind(f'{name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip())
    return float(value)


def subsonic_floor_hz(target_fb_hz=None):
    """The lowest allowed subsonic high-pass: of a ported box with its tuning, of a sealed one without."""
    if target_fb_hz is None:
        return SUBSONIC_FLOOR_HZ
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * target_fb_hz)


def _subsonic(values):
    """The high-pass to apply. One below the floor is refused, never raised silently."""
    floor, given = subsonic_floor_hz(values['target_fb_hz']), values['subsonic_hpf_hz']
    if given is None:
        applied = floor
    elif not _is_finite(given):
        raise EnclosureDesignError('subsonic_hpf_hz: must be a finite number')
    elif given < floor * (1 - TOLERANCE):
        raise UnsafeRequestError(f'subsonic_hpf_hz: {given:g} Hz is below the {floor:g} Hz that this '
                                 f"{values['enclosure_type']} box needs at least")
    else:
        applied = max(floor, float(given))
    if applied >= values['crossover_hz']:
        raise EnclosureDesignError(f"subsonic_hpf_hz: {applied:g} Hz is not below the crossover at "
                                   f"{values['crossover_hz']:g} Hz, so nothing would be left to play")
    return applied


def validate(request):
    """A new dict with every field checked and the defaults filled in. ``None`` means not given."""
    if not isinstance(request, dict):
        raise EnclosureDesignError('request: must be an object')
    unknown = [name for name in request if name not in FIELDS]
    if unknown:
        raise EnclosureDesignError(f'request: unknown field {str(unknown[0])[:64]!r}')
    values = {**DEFAULTS, **{name: value for name, value in request.items() if value is not None}}
    for name in BOOLEANS:
        if not isinstance(values[name], bool):
            raise EnclosureDesignError(f'{name}: must be true or false')
    if values['allow_unprotected_ported_box']:
        raise UnsafeRequestError('allow_unprotected_ported_box: refused, a ported cone is unloaded below its tuning')
    if values['allow_positive_box_eq_boost']:
        raise UnsafeRequestError('allow_positive_box_eq_boost: refused, box EQ here only cuts; no Linkwitz boost')
    for name in REQUIRED:
        if name not in values:
            raise EnclosureDesignError(f'{name}: is required')
    for name, allowed in CHOICES.items():
        if values[name] is not None and values[name] not in allowed:
            raise EnclosureDesignError(f"{name}: must be one of {', '.join(allowed)}")
    count = values['port_count']
    if type(count) is not int or not PORT_COUNT[0] <= count <= PORT_COUNT[1]:
        raise EnclosureDesignError('port_count: must be a whole number from {} to {}'.format(*PORT_COUNT))
    ported = values['enclosure_type'] == 'ported'
    needed = ('target_fb_hz', 'port_shape', *PORT_FIELDS.get(values['port_shape'], ())) if ported else ()
    for name in ('target_fb_hz', 'port_shape', *PORT_FIELDS['round'], *PORT_FIELDS['slot']):
        if name in needed and values[name] is None:
            raise EnclosureDesignError(f'{name}: is required for this ported box')
        if name not in needed and values[name] is not None:
            raise EnclosureDesignError(f'{name}: does not apply to this box')
    for name in LIMITS:
        if values[name] is not None:
            values[name] = _number(values[name], name)
    values['subsonic_hpf_hz'] = _subsonic(values)
    return {name: values[name] for name in FIELDS}


# ---- physics -------------------------------------------------------------------------------------
def speed_of_sound(temperature_c=20.0):
    return 331.3 * math.sqrt(1 + temperature_c / 273.15)


def sealed_peak(fc_hz, qtc):
    """(level in dB, frequency) of the peak of a sealed box, or (0.0, None) without one."""
    if qtc <= BUTTERWORTH_Q:
        return 0.0, None
    return (20 * math.log10(qtc ** 2 / math.sqrt(qtc ** 2 - 0.25)),
            fc_hz * qtc / math.sqrt(qtc ** 2 - 0.5))


def sealed_response_db(freq_hz, fc_hz, qtc):
    """Level of a sealed box, relative to its level far above f_c."""
    ratio = (freq_hz / fc_hz) ** 2
    return 20 * math.log10(ratio / math.sqrt((1 - ratio) ** 2 + ratio / qtc ** 2))


def sealed_alignment(fs_hz, qts, vas_liters, net_volume_liters):
    alpha = vas_liters / net_volume_liters
    qtc, fc_hz = qts * math.sqrt(1 + alpha), fs_hz * math.sqrt(1 + alpha)
    term = 1 / (2 * qtc ** 2) - 1
    peak_db, peak_hz = sealed_peak(fc_hz, qtc)
    return {'alpha': alpha, 'qtc': qtc, 'fc_hz': fc_hz,
            'f3_hz': fc_hz * math.sqrt(term + math.sqrt(term ** 2 + 1)), 'peak_db': peak_db, 'peak_hz': peak_hz}


def boom_trim(alignment):
    """The cut for a sealed peak above 1.5 dB, or None. Its Q is the one that leaves the flattest passband."""
    if alignment['peak_db'] <= BOOM_PEAK_DB:
        return None
    fc_hz, qtc = alignment['fc_hz'], alignment['qtc']
    freq, gain = round(alignment['peak_hz'], 2), min(0.0, -round(alignment['peak_db'], 1))
    points = [fc_hz * 2 ** (step / 24) for step in range(97)]

    def levels(q):
        cut = peaking_response_db(points, freq, gain, q, SAMPLE_RATE_HZ)
        return [sealed_response_db(point, fc_hz, qtc) + change for point, change in zip(points, cut)]
    q = min(TRIM_Q, key=lambda value: sum(level ** 2 for level in levels(value)))
    return {'type': 'Peaking', 'freq_hz': freq, 'q': q, 'gain_db': gain, 'highest_level_after_db': max(levels(q))}


def port_area_m2(port_shape, port_count=1, *, port_diameter_cm=None, slot_width_cm=None, slot_height_cm=None):
    """Area of all ports together."""
    single = math.pi * (port_diameter_cm / 2) ** 2 if port_shape == 'round' else slot_width_cm * slot_height_cm
    return port_count * single / 1e4


def port_tuning(area_m2, port_count, flared, target_fb_hz, net_volume_liters, temperature_c=20.0):
    """Lengths and pipe resonance for an area. The physical length can be negative; ``design`` refuses that."""
    c, volume_m3 = speed_of_sound(temperature_c), net_volume_liters / 1000
    radius_m = math.sqrt(area_m2 / (port_count * math.pi))
    effective_m = c ** 2 * area_m2 / (4 * math.pi ** 2 * target_fb_hz ** 2 * volume_m3)
    physical_m = effective_m - 2 * END_CORRECTION[flared] * radius_m
    return {'equivalent_radius_cm': radius_m * 100, 'effective_length_cm': effective_m * 100,
            'physical_length_cm': physical_m * 100, 'pipe_resonance_hz': c / (2 * effective_m)}


def port_volume_velocity(sd_cm2, xmax_mm, target_fb_hz):
    """Peak air flow in m3/s with the whole cone displacement going through the ports at the tuning."""
    return 2 * math.pi * target_fb_hz * (sd_cm2 / 1e4) * (xmax_mm / 1000)


def is_chuffing(velocity_m_s, flared):
    return velocity_m_s > VELOCITY_LIMIT_M_S[flared] * (1 + TOLERANCE)


def _larger_port(values, flow):
    """The smallest quiet ports, and what they do to the length and to the pipe resonance."""
    count, flared = values['port_count'], values['port_flared']
    area_m2 = flow / VELOCITY_LIMIT_M_S[flared]
    tuning = port_tuning(area_m2, count, flared, values['target_fb_hz'], values['net_volume_liters'],
                         values['temperature_c'])
    diameter = 2 * tuning['equivalent_radius_cm']
    return {'minimum_total_area_cm2': area_m2 * 1e4, 'minimum_diameter_per_port_cm': diameter,
            'physical_length_cm': tuning['physical_length_cm'] if tuning['physical_length_cm'] > 0 else None,
            'pipe_resonance_hz': tuning['pipe_resonance_hz'],
            'pipe_resonance_ok': tuning['pipe_resonance_hz'] >= PIPE_SHARE * values['crossover_hz'],
            'diameter_accepted_here': diameter <= LIMITS['port_diameter_cm'][1]}


def ported_alignment(values):
    """Everything about the ports of checked values."""
    count, flared = values['port_count'], values['port_flared']
    area_m2 = port_area_m2(values['port_shape'], count, port_diameter_cm=values['port_diameter_cm'],
                           slot_width_cm=values['slot_width_cm'], slot_height_cm=values['slot_height_cm'])
    tuning = port_tuning(area_m2, count, flared, values['target_fb_hz'], values['net_volume_liters'],
                         values['temperature_c'])
    if tuning['physical_length_cm'] <= 0:
        raise EnclosureDesignError(
            f"port: impossible, the length would be {tuning['physical_length_cm']:.1f} cm. "
            'Use a larger port area, a lower tuning or a smaller box', 'impossible_port')
    flow = port_volume_velocity(values['sd_cm2'], values['xmax_mm'], values['target_fb_hz'])
    velocity = flow / area_m2
    return {'target_fb_hz': values['target_fb_hz'], 'total_area_cm2': area_m2 * 1e4,
            'end_correction': END_CORRECTION[flared], **tuning,
            'pipe_resonance_minimum_hz': PIPE_SHARE * values['crossover_hz'],
            'velocity_m_s': velocity, 'velocity_limit_m_s': VELOCITY_LIMIT_M_S[flared],
            'recommendation': _larger_port(values, flow) if is_chuffing(velocity, flared) else None}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(subsonic_hpf_hz, limiter_db, trim=None):
    """The same chain on both outputs: high-pass, optional cut, limiter last."""
    filters = {'subsonic_hpf': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': subsonic_hpf_hz, 'order': 4}}}
    if trim is not None:
        filters['boom_cut'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': trim['freq_hz'], 'q': trim['q'], 'gain': trim['gain_db']}}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(filters)} for index in (0, 1)]}


def audit_yaml(text, target_fb_hz=None):
    """(lint result, every broken rule) of an emitted text, read back from the text itself."""
    config = parse_emitted_yaml(text)
    ported = {} if target_fb_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': target_fb_hz}
    report = lint_dsp_config(config, **ported)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    if set(config) != {'devices', 'filters', 'pipeline'}:
        found.append('config: only devices, filters and pipeline are allowed.')
    table = config.get('filters') or {}
    for name, item in table.items():
        values = item['parameters']
        if values.get('gain', 0.0) > 0:
            found.append(f'{name}: boosts.')
        if item['type'] == 'Limiter' and not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
            found.append(f'{name}: clip_limit is out of range.')
    floor = subsonic_floor_hz(target_fb_hz) * (1 - TOLERANCE)
    for step in config.get('pipeline') or [{'names': []}]:
        chain = [table[name] for name in step['names']]
        if [item['type'] for item in chain].count('Limiter') != 1 or chain[-1]['type'] != 'Limiter':
            found.append('pipeline: one limiter must be last.')
        if not any(item['parameters'].get('type') == 'ButterworthHighpass' and item['parameters']['order'] == 4
                   and item['parameters']['freq'] >= floor for item in chain):
            found.append('pipeline: the subsonic high-pass is missing or too low.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


def _yaml_text(name, config):
    notes = [f'Cut-only subwoofer protection: {name}', 'Both outputs carry the same subwoofer chain.',
             'The crossover low-pass is not included. Replace both device names.',
             'Never boost, and never remove the high-pass or the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


# ---- report --------------------------------------------------------------------------------------
def design(request):
    """The report of a request dict or of the name of a preset. Raises EnclosureDesignError for a refusal."""
    name = 'custom'
    if isinstance(request, str):
        name, request = request, preset_request(request)
    values = validate(request)
    ported = values['enclosure_type'] == 'ported'
    flags, advice = [], []
    sealed = port = trim = None
    port_liters = 0.0
    if ported:
        port = ported_alignment(values)
        port_liters = port['total_area_cm2'] * port['physical_length_cm'] / 1000
        larger = port['recommendation']
        if larger:
            flags.append(PORT_CHUFFING_WARN)
            length = larger['physical_length_cm']
            advice.append(
                f"The port air reaches {port['velocity_m_s']:.1f} m/s, above {port['velocity_limit_m_s']:g} m/s. Use at "
                f"least {math.ceil(larger['minimum_total_area_cm2'])} cm2 in total, which is "
                f"{math.ceil(larger['minimum_diameter_per_port_cm'] * 10) / 10:.1f} cm diameter for each of "
                f"{values['port_count']}, " + ('but no port length gives this tuning then.' if length is None
                                               else f'and make the port about {length:.1f} cm long.'))
            if not larger['pipe_resonance_ok']:
                advice.append(f"That longer port would resonate at {larger['pipe_resonance_hz']:.0f} Hz, too close to "
                              'the crossover. Use a larger box, a lower crossover or less excursion too.')
        if port['pipe_resonance_hz'] < port['pipe_resonance_minimum_hz'] * (1 - TOLERANCE):
            flags.append(PORT_PIPE_RESONANCE_IN_PASSBAND_WARN)
            advice.append(f"The port resonates like an organ pipe at {port['pipe_resonance_hz']:.0f} Hz, below "
                          f"{port['pipe_resonance_minimum_hz']:g} Hz. Shorten it with a larger box, or lower the crossover.")
    else:
        sealed = sealed_alignment(*(values[key] for key in ('fs_hz', 'qts', 'vas_liters', 'net_volume_liters')))
        trim = boom_trim(sealed)
        if trim:
            flags.append(HIGH_QTC_BOOM_CUT_TRIM_APPLIED)
            advice.append(f"The box is too small: Qtc {sealed['qtc']:.2f} peaks by {sealed['peak_db']:.1f} dB. "
                          f"The cut of {trim['gain_db']:.1f} dB tames it; a larger box removes it.")
    if not flags:
        flags.append(ENCLOSURE_ALIGNMENT_OPTIMAL)
    if ported:
        flags.append(PORTED_SUBSONIC_HPF_VERIFIED)
    flags.append(CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED)

    text = _yaml_text(name, build_camilladsp_config(values['subsonic_hpf_hz'], values['limiter_db'], trim))
    lint, broken = audit_yaml(text, values['target_fb_hz'])
    if broken:                              # never hand out a configuration that was not verified
        raise UnsafeRequestError(f"yaml: {'; '.join(map(str, broken))}")
    return {
        'schema_version': SCHEMA_VERSION, 'ok': True, 'refused': False, 'name': name, 'flags': flags,
        'inputs': values, 'speed_of_sound_m_s': speed_of_sound(values['temperature_c']),
        'sealed': sealed, 'ported': port,
        'volume': {'net_liters': values['net_volume_liters'],
                   'driver_displacement_liters': values['driver_displacement_liters'],
                   'port_displacement_liters': port_liters,
                   'gross_liters': values['net_volume_liters'] + values['driver_displacement_liters'] + port_liters},
        'protection': {'subsonic_hpf_hz': values['subsonic_hpf_hz'],
                       'subsonic_floor_hz': subsonic_floor_hz(values['target_fb_hz']),
                       'boom_trim': trim, 'limiter_db': values['limiter_db']},
        'advice': advice, 'lint': lint, 'yaml': text, 'safety_note': SAFETY_NOTE}


def refusal(error, name=None):
    """The JSON object of a refused request."""
    return {'schema_version': SCHEMA_VERSION, 'ok': False, 'refused': True, 'name': name,
            'error': {'code': error.code, 'message': error.message}, 'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
_PORTED_15 = {'fs_hz': 24.0, 'qts': 0.38, 'vas_liters': 250.0, 'sd_cm2': 810.0, 'xmax_mm': 14.0,
              'driver_displacement_liters': 4.5, 'enclosure_type': 'ported', 'net_volume_liters': 150.0,
              'target_fb_hz': 28.0, 'port_shape': 'round', 'port_diameter_cm': 10.0, 'port_count': 2}
_SEALED_12 = {'fs_hz': 25.0, 'qts': 0.45, 'vas_liters': 75.0, 'sd_cm2': 490.0, 'xmax_mm': 13.0,
              'enclosure_type': 'sealed', 'net_volume_liters': 51.2}
PRESETS = {
    'garage_15in_ported_28hz_flared_optimal': (
        '15 inch, 150 L tuned to 28 Hz, two flared 10 cm ports', _PORTED_15),
    'compact_12in_sealed_qtc_071': ('12 inch, 51.2 L sealed, Qtc 0.71', _SEALED_12),
    'undersized_12in_sealed_boomy_cut_trimmed': (
        '12 inch, 20 L sealed, too small: the peak is cut', {**_SEALED_12, 'qts': 0.55, 'net_volume_liters': 20.0}),
    'small_port_15in_chuffing_warn': (
        '15 inch, 150 L tuned to 28 Hz, one flared 8 cm port: chuffs', {
            **_PORTED_15, 'port_diameter_cm': 8.0, 'port_count': 1}),
    'unsafe_unprotected_ported_sub': (
        'REFUSED: a ported box without subsonic protection', {**_PORTED_15, 'allow_unprotected_ported_box': True}),
    'unsafe_positive_linkwitz_boost': (
        'REFUSED: a Linkwitz transform that boosts', {**_SEALED_12, 'allow_positive_box_eq_boost': True}),
    'unsafe_subsonic_below_floor': (
        'REFUSED: a 15 Hz high-pass for a 28 Hz tuning', {**_PORTED_15, 'subsonic_hpf_hz': 15.0}),
}


def preset_request(name):
    """A new dict of a preset for ``design``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise EnclosureDesignError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def list_presets():
    """Every preset and whether it is refused."""
    result = []
    for name, (description, request) in PRESETS.items():
        try:
            validate(request)
            refused = False
        except EnclosureDesignError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    values, box, port = report['inputs'], report['sealed'], report['ported']
    volume, safe = report['volume'], report['protection']
    lines = [f"{report['name']}: {values['enclosure_type']}, {volume['net_liters']:g} L net",
             *(f'  {flag}' for flag in report['flags'])]
    if box:
        lines += [f"  Qtc {box['qtc']:.3f}, fc {box['fc_hz']:.1f} Hz, F3 {box['f3_hz']:.1f} Hz, "
                  f"alpha {box['alpha']:.2f}",
                  '  Peak           ' + (f"{box['peak_db']:.2f} dB at {box['peak_hz']:.1f} Hz" if box['peak_hz']
                                         else 'none')]
    else:
        lines += [f"  Tuning         {port['target_fb_hz']:g} Hz with {values['port_count']} x {values['port_shape']}, "
                  f"{'flared' if values['port_flared'] else 'unflared'}, {port['total_area_cm2']:.1f} cm2 in total",
                  f"  Port length    {port['physical_length_cm']:.1f} cm each "
                  f"(effective {port['effective_length_cm']:.1f} cm)",
                  f"  Port air       {port['velocity_m_s']:.1f} m/s at Xmax (limit {port['velocity_limit_m_s']:g} m/s)",
                  f"  Pipe resonance {port['pipe_resonance_hz']:.0f} Hz "
                  f"(at least {port['pipe_resonance_minimum_hz']:g} Hz)"]
    lines += [f"  Gross volume   {volume['gross_liters']:.1f} L = {volume['net_liters']:g} net + "
              f"{volume['driver_displacement_liters']:g} driver + {volume['port_displacement_liters']:.1f} port",
              f"  Subsonic HPF   {safe['subsonic_hpf_hz']:g} Hz (at least {safe['subsonic_floor_hz']:g} Hz)"]
    if safe['boom_trim']:
        cut = safe['boom_trim']
        lines.append(f"  Boom cut       {cut['gain_db']:.1f} dB at {cut['freq_hz']:g} Hz, Q {cut['q']:g}")
    lines += [f"  Limiter        {safe['limiter_db']:g} dBFS", *(f'  NOTE: {text}' for text in report['advice']),
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings", report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.enclosure_port_designer_engine', allow_abbrev=False,
        description='Sealed and ported subwoofer boxes: volume, port length, pipe resonance, port air. Read-only.',
        epilog='Exit status: 0 designed, 2 unsafe or unusable input. Inputs given next to --preset replace its values.')
    parser.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    inputs = parser.add_argument_group('inputs')
    for name in FIELDS:
        option = '--' + name.replace('_', '-')
        if name in CHOICES:
            inputs.add_argument(option, choices=CHOICES[name])
        elif name == 'port_flared':
            inputs.add_argument(option, action=argparse.BooleanOptionalAction, help='default: flared')
        elif name in BOOLEANS:
            inputs.add_argument(option, action='store_true', default=None, help='always refused')
        elif name == 'port_count':
            inputs.add_argument(option, type=int, metavar='N', help='{} to {}'.format(*PORT_COUNT))
        else:
            text = ('{:g} to {:g} {}'.format(*LIMITS[name]).rstrip() if name in LIMITS
                    else 'Hz; at least 18, and 0.75 of the tuning if ported')
            inputs.add_argument(option, type=float, metavar='X', help=text)
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<42} {item['description']}" for item in found))
        return 0
    given = {name: getattr(options, name) for name in FIELDS if getattr(options, name) is not None}
    try:
        if options.preset is not None and not given:
            report = design(options.preset)
        else:
            report = design({**(preset_request(options.preset) if options.preset is not None else {}), **given})
    except EnclosureDesignError as error:
        if options.json:
            print(json.dumps(refusal(error, options.preset), indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished design, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
