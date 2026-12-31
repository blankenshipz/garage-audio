"""Speaker cable gauge, damping factor and impedance-driven response ripple, with a cut-only trim (stdlib only).

``analyze`` takes the cable, the speaker, the amplifier and the protection, and returns the electrical result, its flags,
the thinnest copper gauge that is good enough and a linted CamillaDSP configuration. All impedances are treated as
resistances:

    R_per_m   = copper value * (1.61 for CCA) * (1 + 0.00393 (T - 20))      one conductor, T in C
    R_cable   = 2 * run length * R_per_m                                    there and back
    R_total   = amplifier output impedance + R_cable
    DF_eff    = Z_nom / R_total
    H(Z)      = 20 log10(Z / (Z + R_total)) dB                              never above 0
    loss      = H(Z_nom)
    ripple    = H(Z_peak) - H(Z_min) dB                                     never below 0
    wasted    = R_total / (Z_nom + R_total)                                 share of the delivered amplifier power

A speaker is loudest, relative to an ideal amplifier, where its impedance is highest, which is at the woofer resonance.
From a ripple of 0.5 dB on, that resonance gets one Peaking cut of -ripple dB with a fixed Q of 0.7071. What the cable
loses is never made up with a boost: that costs amplifier headroom and heats the voice coil and the cable further.

A cable is good enough with a ripple of at most 0.25 dB and a DF_eff of at least 20. Every threshold counts as reached
within TOLERANCE (1e-9), so that a value exactly on it does not depend on the rounding of the last bit. The hard safety
limits have no tolerance.

This is a separate engine from ``speaker_wire_damping_engine``, with its own wire constants and targets.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, SAMPLE_RATE_HZ

SCHEMA_VERSION = 1
ENCLOSURES = ('sealed', 'ported')

# ---- wire: ohm per meter of one copper conductor at 20 C, thickest first
COPPER_OHM_PER_M = {10: 0.003277, 12: 0.005211, 14: 0.008286, 16: 0.01317, 18: 0.02095, 20: 0.03331, 22: 0.05296}
MATERIAL_FACTORS = {'copper': 1.0, 'cca': 1.61}
TEMPERATURE_COEFFICIENT, REFERENCE_TEMP_C = 0.00393, 20.0

# ---- flags and their thresholds
CABLE_GAUGE_OPTIMAL = 'CABLE_GAUGE_OPTIMAL'
AUDIBLE_IMPEDANCE_RIPPLE_DAMPED = 'AUDIBLE_IMPEDANCE_RIPPLE_DAMPED'
LOW_DAMPING_FACTOR_WARN = 'LOW_DAMPING_FACTOR_WARN'
HIGH_CABLE_POWER_LOSS_WARN = 'HIGH_CABLE_POWER_LOSS_WARN'
CCA_CONDUCTOR_PENALTY_WARN = 'CCA_CONDUCTOR_PENALTY_WARN'
NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED = 'NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED'
OPTIMAL_RIPPLE_DB, TRIM_RIPPLE_DB, MIN_DF, HIGH_WASTE_PCT = 0.25, 0.5, 20.0, 10.0
TOLERANCE = 1e-9

# ---- hard safety limits; no option relaxes them
RUN_MAX_M, Z_MIN_FLOOR_OHM, AMP_Z_MAX_OHM = 200.0, 1.5, 2.0
AMBIENT_C = (-20.0, 60.0)
HPF_FLOOR_HZ, HPF_FB_SHARE, HPF_MAX_HZ = 18.0, 0.75, 120.0
FB_ABOVE_HZ, FB_MAX_HZ = 5.0, 120.0
Z_NOM_MAX_OHM, Z_PEAK_MAX_OHM, RESONANCE_MAX_HZ, POWER_MAX_W = 100.0, 1000.0, 500.0, 20000.0    # typing errors

TRIM_Q = 0.7071
DEFAULTS = {'conductor_material': 'copper', 'ambient_temp_c': REFERENCE_TEMP_C, 'amp_output_z_ohm': 0.04,
            'amp_power_w': 100.0, 'limiter_db': -1.0, 'enclosure_type': 'sealed'}

REQUIRED = ('run_length_m', 'awg', 'speaker_z_nom_ohm', 'speaker_z_min_ohm', 'speaker_z_peak_ohm',
            'resonance_freq_hz')
FIELDS = (*REQUIRED, *DEFAULTS, 'fb_hz', 'sub_hpf_hz', 'boost_cable_loss_makeup')
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'

PRESETS = {
    'short_12awg_copper_8ohm_optimal': (
        '5 m of 12 AWG copper to an 8 ohm bookshelf speaker: nothing to fix.',
        {'run_length_m': 5.0, 'awg': 12, 'speaker_z_nom_ohm': 8.0, 'speaker_z_min_ohm': 6.4,
         'speaker_z_peak_ohm': 40.0, 'resonance_freq_hz': 55.0}),
    'long_patio_18awg_cca_4ohm_ripple_and_loss': (
        '25 m of 18 AWG CCA to a 4 ohm patio speaker at 35 C: ripple, loss, gets a cut.',
        {'run_length_m': 25.0, 'awg': 18, 'conductor_material': 'cca', 'ambient_temp_c': 35.0,
         'speaker_z_nom_ohm': 4.0, 'speaker_z_min_ohm': 3.2, 'speaker_z_peak_ohm': 25.0, 'resonance_freq_hz': 70.0}),
    'ceiling_rafter_16awg_copper_4ohm_moderate': (
        '6 m of 16 AWG copper along the rafters to a 4 ohm speaker: usable, not optimal.',
        {'run_length_m': 6.0, 'awg': 16, 'speaker_z_nom_ohm': 4.0, 'speaker_z_min_ohm': 3.2,
         'speaker_z_peak_ohm': 24.0, 'resonance_freq_hz': 62.0}),
    'ported_sub_14awg_50ft_guarded': (
        '50 ft of 14 AWG copper to a 4 ohm ported sub tuned to 30 Hz, with the subsonic high-pass.',
        {'run_length_m': 15.24, 'awg': 14, 'speaker_z_nom_ohm': 4.0, 'speaker_z_min_ohm': 3.2,
         'speaker_z_peak_ohm': 30.0, 'resonance_freq_hz': 48.0, 'amp_power_w': 300.0, 'enclosure_type': 'ported',
         'fb_hz': 30.0, 'sub_hpf_hz': 24.0}),
    'unsafe_boost_cable_loss_makeup': (
        'Asks for a boost that makes up for the cable loss. Refused.',
        {'run_length_m': 25.0, 'awg': 18, 'speaker_z_nom_ohm': 4.0, 'speaker_z_min_ohm': 3.2,
         'speaker_z_peak_ohm': 25.0, 'resonance_freq_hz': 70.0, 'boost_cable_loss_makeup': True}),
    'unsafe_1ohm_short_circuit_load': (
        'A load that falls to 1 ohm, close to a short circuit. Refused.',
        {'run_length_m': 5.0, 'awg': 12, 'speaker_z_nom_ohm': 4.0, 'speaker_z_min_ohm': 1.0,
         'speaker_z_peak_ohm': 25.0, 'resonance_freq_hz': 55.0}),
}


class CableDampingError(ValueError):
    """An input that is refused, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- formulas ------------------------------------------------------------------------------------
def resistance_per_m(awg, material='copper', temp_c=REFERENCE_TEMP_C):
    """Ohm per meter of one conductor."""
    return COPPER_OHM_PER_M[awg] * MATERIAL_FACTORS[material] * (
        1 + TEMPERATURE_COEFFICIENT * (temp_c - REFERENCE_TEMP_C))


def cable_resistance(run_length_m, awg, material='copper', temp_c=REFERENCE_TEMP_C):
    """Ohm of the whole loop; the length is one way."""
    return 2.0 * run_length_m * resistance_per_m(awg, material, temp_c)


def damping_factor(z_nom_ohm, r_total_ohm):
    return z_nom_ohm / r_total_ohm


def level_db(z_ohm, r_total_ohm):
    """The level at an impedance against an ideal amplifier without a cable; never above 0 dB."""
    return 20 * math.log10(z_ohm / (z_ohm + r_total_ohm))


def ripple_db(z_min_ohm, z_peak_ohm, r_total_ohm):
    return max(0.0, level_db(z_peak_ohm, r_total_ohm) - level_db(z_min_ohm, r_total_ohm))


def power_wasted_pct(z_nom_ohm, r_total_ohm):
    return 100 * r_total_ohm / (z_nom_ohm + r_total_ohm)


def meets_targets(ripple, df_eff):
    """Whether a cable is good enough."""
    return ripple <= OPTIMAL_RIPPLE_DB + TOLERANCE and df_eff >= MIN_DF - TOLERANCE


def recommend_copper_awg(run_length_m, z_nom_ohm, z_min_ohm, z_peak_ohm, amp_output_z_ohm=0.04,
                         temp_c=REFERENCE_TEMP_C):
    """The thinnest copper gauge that meets both targets. Without one it is 10 AWG, and the targets are not met."""
    for awg in sorted(COPPER_OHM_PER_M, reverse=True):
        total = amp_output_z_ohm + cable_resistance(run_length_m, awg, 'copper', temp_c)
        ripple, df_eff = ripple_db(z_min_ohm, z_peak_ohm, total), damping_factor(z_nom_ohm, total)
        met = meets_targets(ripple, df_eff)
        if met:
            break
    return {'min_copper_awg': awg, 'recommendation_meets_targets': met, 'ripple_db': ripple, 'df_eff': df_eff}


def subsonic_floor_hz(enclosure_type, fb_hz=None):
    """The lowest high-pass corner that is accepted."""
    return max(HPF_FLOOR_HZ, HPF_FB_SHARE * fb_hz) if enclosure_type == 'ported' else HPF_FLOOR_HZ


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise CableDampingError(f'{field}: must be a finite number')
    return float(value)


def _above(value, field, low, high, unit=''):
    value = _number(value, field)
    if not low < value <= high:
        raise CableDampingError(f'{field}: must be above {low:g} and at most {high:g}{unit}', 'unsafe_request')
    return value


def _within(value, field, low, high, unit=''):
    value = _number(value, field)
    if not low <= value <= high:
        raise CableDampingError(f'{field}: must be from {low:g} to {high:g}{unit}', 'unsafe_request')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise CableDampingError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _speaker(given):
    """The three impedances."""
    nominal = _above(given['speaker_z_nom_ohm'], 'speaker_z_nom_ohm', 0, Z_NOM_MAX_OHM, ' ohm')
    lowest = _number(given['speaker_z_min_ohm'], 'speaker_z_min_ohm')
    if lowest < Z_MIN_FLOOR_OHM:
        raise CableDampingError(f'speaker_z_min_ohm: {lowest:g} ohm is refused, as a load below {Z_MIN_FLOOR_OHM:g} '
                                'ohm is close to a short circuit for the amplifier', 'unsafe_request')
    if lowest > nominal:
        raise CableDampingError(f'speaker_z_min_ohm: {lowest:g} ohm is above speaker_z_nom_ohm {nominal:g} ohm',
                                'unsafe_request')
    peak = _number(given['speaker_z_peak_ohm'], 'speaker_z_peak_ohm')
    if peak < nominal:
        raise CableDampingError(f'speaker_z_peak_ohm: {peak:g} ohm is below speaker_z_nom_ohm {nominal:g} ohm',
                                'unsafe_request')
    if peak > Z_PEAK_MAX_OHM:
        raise CableDampingError(f'speaker_z_peak_ohm: must be at most {Z_PEAK_MAX_OHM:g} ohm', 'unsafe_request')
    return {'speaker_z_nom_ohm': nominal, 'speaker_z_min_ohm': lowest, 'speaker_z_peak_ohm': peak}


def parse_request(values):
    """The checked fields of a dict, with the defaults filled in. ``None`` counts as not given."""
    if not isinstance(values, dict):
        raise CableDampingError('request: must be an object')
    if any(key not in FIELDS for key in values):
        raise CableDampingError(f"request: has an unknown field; allowed: {', '.join(FIELDS)}", 'unknown_field')
    given = {**DEFAULTS, **{key: value for key, value in values.items() if value is not None}}
    boost = given.get('boost_cable_loss_makeup', False)
    if type(boost) is not bool:
        raise CableDampingError('boost_cable_loss_makeup: must be true or false')
    if boost:
        raise CableDampingError('boost_cable_loss_makeup: refused; a boost that makes up for cable loss uses up '
                                'amplifier headroom and heats the voice coil and the cable. Use a thicker or shorter '
                                'cable. This engine only cuts.', 'unsafe_request')
    for key in REQUIRED:
        if key not in given:
            raise CableDampingError(f'{key}: is missing', 'missing_field')
    awg = _number(given['awg'], 'awg')
    if awg not in COPPER_OHM_PER_M:                 # 12.0 is found as 12
        raise CableDampingError(f"awg: must be one of {', '.join(map(str, COPPER_OHM_PER_M))}", 'unsafe_request')
    checked = {
        'run_length_m': _above(given['run_length_m'], 'run_length_m', 0, RUN_MAX_M, ' m'),
        'awg': int(awg),
        'conductor_material': _choice(given['conductor_material'], 'conductor_material', tuple(MATERIAL_FACTORS)),
        'ambient_temp_c': _within(given['ambient_temp_c'], 'ambient_temp_c', *AMBIENT_C, ' C'),
        **_speaker(given),
        'resonance_freq_hz': _above(given['resonance_freq_hz'], 'resonance_freq_hz', 0, RESONANCE_MAX_HZ, ' Hz'),
        'amp_output_z_ohm': _within(given['amp_output_z_ohm'], 'amp_output_z_ohm', 0, AMP_Z_MAX_OHM, ' ohm'),
        'amp_power_w': _above(given['amp_power_w'], 'amp_power_w', 0, POWER_MAX_W, ' W'),
        'limiter_db': _within(given['limiter_db'], 'limiter_db', *LIMITER_DBFS, ' dBFS'),
        'enclosure_type': _choice(given['enclosure_type'], 'enclosure_type', ENCLOSURES),
        'fb_hz': _above(given['fb_hz'], 'fb_hz', FB_ABOVE_HZ, FB_MAX_HZ, ' Hz') if 'fb_hz' in given else None}
    ported = checked['enclosure_type'] == 'ported'
    if ported and checked['fb_hz'] is None:
        raise CableDampingError('fb_hz: is missing; a ported box needs its tuning for the subsonic high-pass',
                                'missing_field')

    floor = subsonic_floor_hz(checked['enclosure_type'], checked['fb_hz'])
    corner = _number(given.get('sub_hpf_hz', floor), 'sub_hpf_hz')
    if corner < floor:
        reason = f" (the higher of 18 Hz and 0.75 of the tuning of {checked['fb_hz']:g} Hz)" if ported else ''
        raise CableDampingError(f'sub_hpf_hz: {corner:g} Hz is refused, as it is below the floor of {floor:g} Hz'
                                f'{reason}', 'unsafe_request')
    if corner > HPF_MAX_HZ:
        raise CableDampingError(f'sub_hpf_hz: must be at most {HPF_MAX_HZ:g} Hz')
    return {**checked, 'sub_hpf_hz': corner, 'boost_cable_loss_makeup': False}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(request, trim=None):
    """A checked request as a CamillaDSP configuration: one output for this cable, with the limiter last."""
    if request['enclosure_type'] == 'ported':       # 24 dB per octave, as the cone unloads below the tuning
        table = {'subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': request['sub_hpf_hz'], 'order': 4}}}
    else:
        table = {'subsonic_highpass': {'type': 'Biquad', 'parameters': {
            'type': 'Highpass', 'freq': request['sub_hpf_hz'], 'q': 0.7071}}}
    if trim:
        table['cable_ripple_cut'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': trim['freq_hz'], 'q': trim['q'], 'gain': trim['gain_db']}}
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': request['limiter_db'], 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    half = -6.0206                                  # two inputs at half level cannot add up to more than 0 dB
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'channels': 1, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'mixers': {'to_speaker': {'channels': {'in': 2, 'out': 1}, 'mapping': [
                {'dest': 0, 'sources': [{'channel': 0, 'gain': half}, {'channel': 1, 'gain': half}]}]}},
            'pipeline': [{'type': 'Mixer', 'name': 'to_speaker'},
                         {'type': 'Filter', 'channels': [0], 'names': list(table)}]}


def _yaml_text(name, config):
    notes = [f'Cut-only speaker cable trim: {name}', 'Output: 0 the speaker on this cable, from both inputs',
             'Replace both device names, and set the format and channel counts of your interface.',
             'There is no crossover here: add the one of your system.',
             'Never boost to make up for cable loss, and never remove the limiter or the subsonic high-pass.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text, fb_hz=None):
    """(lint result, every broken rule) of an emitted text, read back from the text. ``fb_hz`` is for a ported box."""
    config = parse_emitted_yaml(text)
    ported = {} if fb_hz is None else {'ported_sub_channels': [0], 'port_tuning_hz': fb_hz}
    report = lint_dsp_config(config, speaker_mode='2.1', **ported)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    gains = [item['parameters'].get('gain', 0) for item in config['filters'].values()]
    gains += [source['gain'] for mixer in config['mixers'].values() for row in mixer['mapping']
              for source in row['sources']]
    if max(gains) > 0:
        found.append('gain: something boosts.')
    if config['filters'][config['pipeline'][-1]['names'][-1]]['type'] != 'Limiter':
        found.append('pipeline: the limiter must be last.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- analysis ------------------------------------------------------------------------------------
def _rounded(values):
    """Resistances to 1e-6, everything else to 1e-4."""
    return {key: round(value, 6 if key.endswith(('_ohm', '_ohm_per_m')) else 4) + 0.0       # no -0.0
            if isinstance(value, float) else value for key, value in values.items()}


def _electrical(request):
    nominal, lowest, peak = (request[f'speaker_z_{key}_ohm'] for key in ('nom', 'min', 'peak'))
    wire = request['awg'], request['conductor_material'], request['ambient_temp_c']
    cable = cable_resistance(request['run_length_m'], *wire)
    total = request['amp_output_z_ohm'] + cable
    cable_pct = 100 * cable / (nominal + total)
    wasted = power_wasted_pct(nominal, total)
    return {'conductor_ohm_per_m': resistance_per_m(*wire), 'cable_ohm': cable, 'total_ohm': total,
            'df_eff': damping_factor(nominal, total), 'loss_db': level_db(nominal, total),
            'h_peak_db': level_db(peak, total), 'h_min_db': level_db(lowest, total),
            'ripple_db': ripple_db(lowest, peak, total), 'power_wasted_pct': wasted,
            'watts_lost_in_cable': request['amp_power_w'] * wasted / 100,
            'cable_only_wasted_pct': cable_pct, 'cable_only_watts': request['amp_power_w'] * cable_pct / 100}


def _notes(request, found, advice, optimal, trim):
    notes = []
    awg = advice['min_copper_awg']
    if trim:
        notes.append('The cut evens out the resonance, but it brings back neither damping nor level. A thicker or '
                     'shorter cable does.')
    elif not optimal and OPTIMAL_RIPPLE_DB + TOLERANCE < found['ripple_db']:
        notes.append(f'A ripple between {OPTIMAL_RIPPLE_DB:g} and {TRIM_RIPPLE_DB:g} dB is not optimal, but too small '
                     'for a cut.')
    if request['conductor_material'] == 'cca':
        notes.append('CCA has 1.61 times the resistance of copper of the same gauge.')
    if not advice['recommendation_meets_targets']:
        source = request['amp_output_z_ohm']
        reachable = source == 0 or meets_targets(
            ripple_db(request['speaker_z_min_ohm'], request['speaker_z_peak_ohm'], source),
            damping_factor(request['speaker_z_nom_ohm'], source))
        notes.append(f'Even {awg} AWG copper misses the targets at this length: a shorter run is needed.' if reachable
                     else 'The output impedance of the amplifier alone misses the targets: no cable can meet them.')
    if request['enclosure_type'] == 'sealed' and request['fb_hz'] is not None:
        notes.append('fb_hz is ignored: a sealed box has no tuning.')
    return notes


def preset_request(name):
    """The fields of a preset, as a new dict."""
    if not isinstance(name, str) or name not in PRESETS:
        raise CableDampingError(f"preset: unknown; use one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def analyze(value, name=None):
    """The result, flags and linted YAML of a dict of FIELDS or a preset name. Refusals raise CableDampingError."""
    if isinstance(value, str):
        value, name = preset_request(value), value
    name = name if name in PRESETS else 'custom'
    request = parse_request(value)
    try:
        found = _electrical(request)
        advice = recommend_copper_awg(
            request['run_length_m'], request['speaker_z_nom_ohm'], request['speaker_z_min_ohm'],
            request['speaker_z_peak_ohm'], request['amp_output_z_ohm'], request['ambient_temp_c'])
        if not all(map(math.isfinite, (*found.values(), *advice.values()))):
            raise ArithmeticError
    except ArithmeticError:
        raise CableDampingError('request: these values give no finite result; check the units',
                                'unusable_result') from None

    ripple, flags, trim = found['ripple_db'], [], None
    optimal = meets_targets(ripple, found['df_eff'])
    if optimal:
        flags.append(CABLE_GAUGE_OPTIMAL)
    if ripple >= TRIM_RIPPLE_DB - TOLERANCE:
        flags.append(AUDIBLE_IMPEDANCE_RIPPLE_DAMPED)
        trim = {'type': 'Peaking', 'freq_hz': request['resonance_freq_hz'], 'q': TRIM_Q, 'gain_db': -round(ripple, 4)}
    if found['df_eff'] < MIN_DF - TOLERANCE:
        flags.append(LOW_DAMPING_FACTOR_WARN)
    if found['power_wasted_pct'] >= HIGH_WASTE_PCT - TOLERANCE:
        flags.append(HIGH_CABLE_POWER_LOSS_WARN)
    if request['conductor_material'] == 'cca':
        flags.append(CCA_CONDUCTOR_PENALTY_WARN)

    ported = request['enclosure_type'] == 'ported'
    text = _yaml_text(name, build_camilladsp_config(request, trim))
    lint, broken = audit_yaml(text, request['fb_hz'] if ported else None)
    if broken:                                      # fail closed
        raise CableDampingError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')
    verdict = 'warn' if any(flag.endswith('_WARN') for flag in flags) else 'pass'
    flags.append(NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED)
    return {'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'live_sound_changed': False, 'name': name,
            'verdict': verdict, 'inputs': request, 'electrical': _rounded(found), 'recommendation': _rounded(advice),
            'subsonic_floor_hz': subsonic_floor_hz(request['enclosure_type'], request['fb_hz']),
            'resonance_trim': trim, 'flags': flags, 'notes': _notes(request, found, advice, optimal, trim),
            'lint': lint, 'safety_note': SAFETY_NOTE, 'yaml': text}


def emit_camilladsp_yaml(value):
    """Only the checked configuration text of ``analyze``."""
    return analyze(value)['yaml']


def list_presets():
    result = []
    for name, (description, values) in PRESETS.items():
        try:
            parse_request(values)
            refused = False
        except CableDampingError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    given, found, trim, advice = (report[key] for key in ('inputs', 'electrical', 'resonance_trim', 'recommendation'))
    box = f"ported, Fb {given['fb_hz']:g} Hz" if given['enclosure_type'] == 'ported' else 'sealed'
    lines = [f"{report['name']}: {report['verdict']}",
             f"  Cable      {given['run_length_m']:g} m one way, {given['awg']} AWG {given['conductor_material']}, "
             f"{given['ambient_temp_c']:g} C: {found['cable_ohm']:.3f} ohm",
             f"  Speaker    {given['speaker_z_nom_ohm']:g} ohm, lowest {given['speaker_z_min_ohm']:g}, "
             f"peak {given['speaker_z_peak_ohm']:g} at {given['resonance_freq_hz']:g} Hz, {box}",
             f"  Damping    factor {found['df_eff']:.1f} with {found['total_ohm']:.3f} ohm in total",
             f"  Loss       {found['loss_db']:.2f} dB, {found['power_wasted_pct']:.1f} % of the power, "
             f"{found['watts_lost_in_cable']:.1f} W of {given['amp_power_w']:g} W",
             f"  Ripple     {found['ripple_db']:.2f} dB",
             '  Trim       ' + (f"Peaking {trim['gain_db']:.2f} dB at {trim['freq_hz']:g} Hz, Q {trim['q']:g}"
                                if trim else 'none needed'),
             f"  Copper     {advice['min_copper_awg']} AWG " + (
                 'is the thinnest that meets the targets' if advice['recommendation_meets_targets']
                 else 'is recommended, but misses the targets')
             + f": ripple {advice['ripple_db']:.2f} dB, factor {advice['df_eff']:.1f}",
             f"  Protection high-pass {given['sub_hpf_hz']:g} Hz (floor {report['subsonic_floor_hz']:g} Hz), "
             f"limiter {given['limiter_db']:g} dBFS",
             *(f'  [{flag}]' for flag in report['flags']), *(f'  Note: {text}' for text in report['notes']),
             f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
             f"{len(report['lint']['warnings'])} warnings", report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.speaker_cable_damping_engine', allow_abbrev=False,
        description='Speaker cable gauge, damping factor and response ripple, with a cut-only trim. Read-only.',
        epilog='Exit status: 0 analysed, 2 unsafe or unusable input.')
    parser.add_argument('--preset', metavar='NAME', help='an example; the options below replace its values')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--conductor-material', metavar='TYPE', help=' or '.join(MATERIAL_FACTORS) + '; default copper')
    parser.add_argument('--enclosure-type', metavar='TYPE', help=' or '.join(ENCLOSURES) + '; default sealed')
    for field, text in (('run_length_m', 'cable length, one way'),
                        ('awg', 'gauge: ' + ', '.join(map(str, COPPER_OHM_PER_M))),
                        ('ambient_temp_c', f"default {DEFAULTS['ambient_temp_c']:g}"),
                        ('speaker_z_nom_ohm', 'nominal impedance'), ('speaker_z_min_ohm', 'lowest impedance'),
                        ('speaker_z_peak_ohm', 'impedance at the resonance'),
                        ('resonance_freq_hz', 'woofer or box resonance'),
                        ('amp_output_z_ohm', f"amplifier output impedance; default {DEFAULTS['amp_output_z_ohm']:g}"),
                        ('amp_power_w', f"default {DEFAULTS['amp_power_w']:g}"),
                        ('fb_hz', 'port tuning, mandatory for a ported box'),
                        ('sub_hpf_hz', 'subsonic high-pass; default: the lowest that is safe'),
                        ('limiter_db', f"limiter in dBFS; default {DEFAULTS['limiter_db']:g}")):
        parser.add_argument('--' + field.replace('_', '-'), type=float, metavar='N', help=text)
    parser.add_argument('--boost-cable-loss-makeup', action='store_true', default=None, help='always refused')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<42} {item['description']}" for item in found))
        return 0
    given = {field: getattr(options, field) for field in FIELDS if getattr(options, field) is not None}
    try:
        base = preset_request(options.preset) if options.preset is not None else {}
        report = analyze({**base, **given}, None if given else options.preset)
    except CableDampingError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished analysis, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                         # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
