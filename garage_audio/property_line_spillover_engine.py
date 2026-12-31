"""Outdoor driveway coverage, property-line spillover and Maekawa barrier diffraction engine (stdlib only).

``analyze(preset name or dict)`` predicts the level on the driveway and at the neighbor's property line, compares the
latter with an ordinance in dBA and dBC, and returns the smallest cuts that comply with a linted CamillaDSP YAML.

Formulas, with distances in m, levels in dB, d = property_line_distance_m and c = speed_of_sound_m_s:

    spreading loss       20 log10(distance)                                 free-field point source, re 1 m
    path difference      delta = sqrt(d1^2 + h^2) + sqrt(d2^2 + h^2) - (d1 + d2)
                         d1 = barrier_distance_from_source_m, d2 = d - d1, h = barrier_height_diff_m
    Fresnel number       N = 2 delta / wavelength,  wavelength = c / f
    barrier loss         IL = min(20, 10 log10(3 + 20 N)),  and IL = 0 without a barrier (h = 0)
    off-axis loss        12 (1 - cos(theta)) / 2 for mid/highs: 0 dB at 0, 6 dB at 90, 12 dB at 180 degrees
                         0 dB for bass, which is omnidirectional
    listener_dba         source_spl_1m_dba - 20 log10(listener_distance_m)          on axis and unobstructed
    property_line_dba    source_spl_1m_dba - 20 log10(d) - IL(1000 Hz) - off-axis loss
    property_line_dbc    source_sub_spl_1m_dbc - 20 log10(d) - IL(63 Hz)
    margin               ordinance limit - property line level

Remediation only cuts:

    broadband trim       min(0, ordinance_limit_dba - property_line_dba)             lowers the dBA and the dBC
    sub shelf cut        min(0, ordinance_limit_dbc - (property_line_dbc + trim))    subwoofer only, dBA unchanged

BASS_PENETRATES_BARRIER_WARN needs IL(1000 Hz) >= 8 dB and IL(63 Hz) < 6 dB. A limit of 5 dB for the bass could never
be met: 8 dB at 1000 Hz needs N >= 0.165, which is N >= 0.0104 at 63 Hz, and that already gives 5.06 dB.

The shelf is a Lowshelf (RBJ) on the subwoofer output. Its corner lies far above the subwoofer band, at
8 * 63 / (Q * 10^(cut / 80)) Hz, so that the band sits on the plateau of the shelf. Its gain is lowered by the few
hundredths of a dB that the slope still costs at 63 Hz, and emitted gains are rounded down to 0.01 dB.

Not modeled: ground and facade reflections (up to 6 dB more), wind and temperature layers, sound around the ends of a
barrier or through it, air absorption, the bass of the main speakers, and other noise. This is a prediction, neither a
measurement nor legal advice. Read-only: nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import cmath
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1
MID_HZ, BASS_HZ = 1000.0, 63.0
MAX_BARRIER_LOSS_DB = 20.0
MAX_OFF_AXIS_LOSS_DB = 12.0
BLOCKED_MID_DB, LEAKY_BASS_DB = 8.0, 6.0    # thresholds of BASS_PENETRATES_BARRIER_WARN
SAMPLE_RATE_HZ, CROSSOVER_HZ, SUBSONIC_HZ = 48000, 80.0, 20.0
MAX_SHELF_HZ = 20000.0
MAX_SHELF_EXCESS_DB = 1.0                   # how much deeper than the cut the gain of the shelf may be
SUB_MIX_DB = -6.03                          # L + R stays below 0 dB
SUM_TOLERANCE_DB = 1e-6                     # above the rounding of _round_down

ORDINANCE_DBA_EXCEEDED = 'ORDINANCE_DBA_EXCEEDED'
ORDINANCE_DBC_BASS_EXCEEDED = 'ORDINANCE_DBC_BASS_EXCEEDED'
BASS_PENETRATES_BARRIER_WARN = 'BASS_PENETRATES_BARRIER_WARN'
BROADBAND_TRIM_APPLIED = 'BROADBAND_TRIM_APPLIED'
SUB_SHELF_CUT_APPLIED = 'SUB_SHELF_CUT_APPLIED'
PROPERTY_LINE_COMPLIANT = 'PROPERTY_LINE_COMPLIANT'

# Hard limits; no option relaxes them, and both ends are allowed. shelf_q and the barrier distance must be above 0.
LIMITS = {
    'source_spl_1m_dba': (40.0, 130.0), 'source_sub_spl_1m_dbc': (40.0, 135.0),
    'listener_distance_m': (0.5, 200.0), 'property_line_distance_m': (0.5, 500.0),
    'speaker_off_axis_to_neighbor_deg': (0.0, 180.0), 'barrier_height_diff_m': (0.0, 20.0),
    'ordinance_limit_dba': (30.0, 100.0), 'ordinance_limit_dbc': (35.0, 110.0),
    'shelf_q': (0.0, 0.7071), 'speed_of_sound_m_s': (300.0, 400.0), 'limiter_db': LIMITER_DBFS}
REQUIRED = ('source_spl_1m_dba', 'source_sub_spl_1m_dbc', 'listener_distance_m', 'property_line_distance_m')
DEFAULTS = {
    'speaker_off_axis_to_neighbor_deg': 0.0, 'barrier_height_diff_m': 0.0, 'barrier_distance_from_source_m': None,
    'ordinance_limit_dba': 55.0, 'ordinance_limit_dbc': 70.0, 'shelf_q': 0.55, 'speed_of_sound_m_s': 343.0,
    'limiter_db': -1.0, 'allow_ordinance_violation': False}
FIELDS = (*REQUIRED, *DEFAULTS)
SAFETY_NOTE = 'Read-only prediction: no sound was played and no setting was applied. Measure at the property line.'


class SpilloverError(ValueError):
    """An input that is refused, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise SpilloverError(f'{field}: must be a finite number')
    return float(value) + 0.0               # no -0.0


def validate(values):
    """All inputs with their defaults, checked, as a new dict."""
    if not isinstance(values, dict):
        raise SpilloverError('input: must be a preset name or an object')
    if any(key not in FIELDS for key in values):
        raise SpilloverError(f"input: has an unknown field; allowed: {', '.join(FIELDS)}", 'unknown_field')
    for field in REQUIRED:
        if field not in values:
            raise SpilloverError(f'{field}: is required')
    given = {**DEFAULTS, **values}
    if type(given['allow_ordinance_violation']) is not bool:
        raise SpilloverError('allow_ordinance_violation: must be true or false')
    if given['allow_ordinance_violation']:
        raise SpilloverError('allow_ordinance_violation: refused; the property line limits cannot be switched off',
                             'unsafe_request')
    result = {}
    for field, (low, high) in LIMITS.items():
        value = _number(given[field], field)
        if field == 'shelf_q' and not 0 < value <= high:
            raise SpilloverError(f'shelf_q: must be above 0 and at most {high:g}', 'out_of_range')
        if not low <= value <= high:
            raise SpilloverError(f'{field}: must be from {low:g} to {high:g}', 'out_of_range')
        result[field] = value
    total, place = result['property_line_distance_m'], given['barrier_distance_from_source_m']
    place = 0.5 * total if place is None else _number(place, 'barrier_distance_from_source_m')
    if not 0 < place < total:
        raise SpilloverError(f'barrier_distance_from_source_m: must be above 0 and below the property line distance '
                             f'of {total:g}', 'out_of_range')
    result['barrier_distance_from_source_m'] = place
    result['allow_ordinance_violation'] = False
    return {field: result[field] for field in FIELDS}


# ---- acoustics -----------------------------------------------------------------------------------
def spreading_loss_db(distance_m):
    """Spherical spreading relative to 1 m; negative (louder) closer than that."""
    return 20 * math.log10(distance_m)


def path_difference_m(source_m, receiver_m, height_m):
    """How much longer the way over the edge is than the direct one."""
    return max(0.0, math.hypot(source_m, height_m) + math.hypot(receiver_m, height_m) - (source_m + receiver_m))


def fresnel_number(difference_m, freq_hz, speed_m_s=343.0):
    return 2 * difference_m * freq_hz / speed_m_s


def barrier_loss_db(source_m, receiver_m, height_m, freq_hz, speed_m_s=343.0):
    """Maekawa insertion loss, 0 to 20 dB."""
    if height_m == 0:
        return 0.0
    number = fresnel_number(path_difference_m(source_m, receiver_m, height_m), freq_hz, speed_m_s)
    return min(MAX_BARRIER_LOSS_DB, 10 * math.log10(3 + 20 * number))


def off_axis_loss_db(angle_deg):
    """Directivity loss of the mid/highs. Bass has none."""
    return MAX_OFF_AXIS_LOSS_DB * (1 - math.cos(math.radians(angle_deg))) / 2


def lowshelf_response_db(freq_hz, corner_hz, q, gain_db, rate_hz=SAMPLE_RATE_HZ):
    """Level of the RBJ low shelf that CamillaDSP uses."""
    size, omega = 10 ** (gain_db / 40), 2 * math.pi * corner_hz / rate_hz
    cosine, slope = math.cos(omega), math.sin(omega) / q * math.sqrt(size)
    more, less = size + 1, size - 1
    top = (size * (more - less * cosine + slope), 2 * size * (less - more * cosine),
           size * (more - less * cosine - slope))
    bottom = (more + less * cosine + slope, -2 * (less + more * cosine), more + less * cosine - slope)
    z = cmath.exp(-2j * math.pi * freq_hz / rate_hz)
    return 20 * math.log10(abs((top[0] + top[1] * z + top[2] * z * z) / (bottom[0] + bottom[1] * z + bottom[2] * z * z)))


def _round_down(gain_db):
    """To 0.01 dB, never less of a cut."""
    return math.floor(round(gain_db * 100, 6)) / 100


def design_sub_shelf(cut_db, q):
    """The Lowshelf that lowers 63 Hz by at least ``cut_db`` (a negative number), or None without a cut."""
    if cut_db >= 0:
        return None
    corner = float(min(MAX_SHELF_HZ, round(8 * BASS_HZ / (q * 10 ** (cut_db / 80)))))
    gain = _round_down(cut_db)
    for _ in range(50):
        missing = lowshelf_response_db(BASS_HZ, corner, q, gain) - cut_db
        if missing <= SUM_TOLERANCE_DB / 2:
            return {'type': 'Lowshelf', 'freq_hz': corner, 'q': q, 'gain_db': gain}
        gain = _round_down(gain - missing)
        if gain < cut_db - MAX_SHELF_EXCESS_DB:     # 63 Hz is on the slope, so the band is not cut evenly
            break
    raise SpilloverError(f'shelf_q: {q:g} is too low for a shelf that cuts 63 Hz by {-cut_db:.1f} dB', 'no_safe_filter')


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(trim_db, shelf, limiter_db):
    """A 2.1 configuration (left, right, sub) as a dict. The limiter ends every output."""
    def combo(kind, freq):
        return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}

    filters = {'broadband_trim': {'type': 'Gain', 'parameters': {'gain': trim_db, 'scale': 'dB'}},
               'main_highpass': combo('LinkwitzRileyHighpass', CROSSOVER_HZ),
               'sub_subsonic': combo('ButterworthHighpass', SUBSONIC_HZ),
               'sub_lowpass': combo('LinkwitzRileyLowpass', CROSSOVER_HZ)}
    sub = ['sub_subsonic', 'sub_lowpass']
    if shelf:
        filters['sub_shelf_cut'] = {'type': 'Biquad', 'parameters': {
            'type': shelf['type'], 'freq': shelf['freq_hz'], 'q': shelf['q'], 'gain': shelf['gain_db']}}
        sub.append('sub_shelf_cut')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': False}}
    sources = ([(0, 0.0)], [(1, 0.0)], [(0, SUB_MIX_DB), (1, SUB_MIX_DB)])
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                    'playback': {**device, 'channels': 3, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
        'filters': filters,
        'mixers': {'outputs': {
            'channels': {'in': 2, 'out': 3}, 'labels': ['main_left', 'main_right', 'sub'],
            'mapping': [{'dest': index, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in source]}
                        for index, source in enumerate(sources)]}},
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['broadband_trim']},
                     {'type': 'Mixer', 'name': 'outputs'},
                     {'type': 'Filter', 'channels': [0, 1], 'names': ['main_highpass', 'output_limiter']},
                     {'type': 'Filter', 'channels': [2], 'names': [*sub, 'output_limiter']}]}


def audit_config(config):
    """(lint result, every broken rule) of a configuration."""
    report = lint_dsp_config(config, speaker_mode='2.1')
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    broken = [str(item) for item in (*lint['violations'], *lint['warnings'])]
    filters = config['filters']
    for name, item in filters.items():
        values = item['parameters']
        if values.get('gain', 0.0) > 0:
            broken.append(f'{name}: boosts.')
        if item['type'] == 'Biquad' and not 0 < values['q'] <= LIMITS['shelf_q'][1]:
            broken.append(f'{name}: Q is out of range.')
        if item['type'] == 'Limiter' and not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
            broken.append(f'{name}: clip_limit is out of range.')
    last = {}
    for step in config['pipeline']:
        if step['type'] == 'Filter':
            last.update({channel: filters[step['names'][-1]]['type'] for channel in step['channels']})
    if last != dict.fromkeys(range(3), 'Limiter'):
        broken.append('pipeline: the limiter must end every output.')
    if lint['verdict'] != 'pass' and not broken:
        broken.append('dsp_linter does not pass the configuration.')
    return lint, broken


def _yaml_text(name, config):
    notes = (f'Cut-only property-line configuration: {name}', 'Outputs: 0 main left, 1 main right, 2 subwoofer',
             'Replace both device names, and set the crossover and the subsonic filter of your speakers.',
             'The limiter protects against clipping. It does not enforce the ordinance: keep the volume of the',
             'measurement at 1 m, and measure at the property line.')
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


# ---- analysis ------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    return value


def _levels(dba, dbc, limit_dba, limit_dbc):
    return {'property_line_dba': dba, 'property_line_dbc': dbc,
            'dba_margin_db': limit_dba - dba, 'dbc_margin_db': limit_dbc - dbc}


def analyze(value):
    """Prediction, flags, cuts and checked YAML of a preset name or a dict of inputs."""
    name = value if isinstance(value, str) else 'custom'
    given = validate(preset_values(value) if isinstance(value, str) else value)
    distance, height = given['property_line_distance_m'], given['barrier_height_diff_m']
    speed, near = given['speed_of_sound_m_s'], given['barrier_distance_from_source_m']
    limit_dba, limit_dbc = given['ordinance_limit_dba'], given['ordinance_limit_dbc']
    spreading, aim = spreading_loss_db(distance), off_axis_loss_db(given['speaker_off_axis_to_neighbor_deg'])
    difference = path_difference_m(near, distance - near, height)
    loss_mid, loss_bass = (barrier_loss_db(near, distance - near, height, freq, speed) for freq in (MID_HZ, BASS_HZ))

    listener_loss = spreading_loss_db(given['listener_distance_m'])
    listener_dba = given['source_spl_1m_dba'] - listener_loss
    listener_dbc = given['source_sub_spl_1m_dbc'] - listener_loss
    dba = given['source_spl_1m_dba'] - spreading - loss_mid - aim
    dbc = given['source_sub_spl_1m_dbc'] - spreading - loss_bass

    trim = min(0.0, limit_dba - dba)
    shelf_cut = min(0.0, limit_dbc - (dbc + trim))
    # Adding a cut back can miss the limit by a rounding error of the last bit, so an exact cut lands on the limit.
    after_dba = limit_dba if trim < 0 else dba
    after_dbc = limit_dbc if shelf_cut < 0 else dbc + trim

    shelf = design_sub_shelf(shelf_cut, given['shelf_q'])
    emitted_trim = _round_down(trim)
    shelf_at_bass = lowshelf_response_db(BASS_HZ, shelf['freq_hz'], shelf['q'], shelf['gain_db']) if shelf else 0.0
    text = _yaml_text(name, build_camilladsp_config(emitted_trim, shelf, given['limiter_db']))
    lint, broken = audit_config(parse_emitted_yaml(text))
    if dba + emitted_trim > limit_dba + SUM_TOLERANCE_DB:
        broken.append('the emitted trim misses the dBA limit.')
    if dbc + emitted_trim + shelf_at_bass > limit_dbc + SUM_TOLERANCE_DB:
        broken.append('the emitted cuts miss the dBC limit.')
    if broken:                              # cannot happen; fail closed
        raise SpilloverError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')

    flags = [flag for flag, raised in (
        (ORDINANCE_DBA_EXCEEDED, dba > limit_dba), (ORDINANCE_DBC_BASS_EXCEEDED, dbc > limit_dbc),
        (BASS_PENETRATES_BARRIER_WARN, loss_mid >= BLOCKED_MID_DB and loss_bass < LEAKY_BASS_DB),
        (BROADBAND_TRIM_APPLIED, trim < 0), (SUB_SHELF_CUT_APPLIED, shelf_cut < 0),
        (PROPERTY_LINE_COMPLIANT, after_dba <= limit_dba and after_dbc <= limit_dbc)) if raised]
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'live_sound_changed': False, 'name': name,
        'inputs': given,
        'losses': {
            'listener_spreading_db': listener_loss, 'property_line_spreading_db': spreading, 'off_axis_mid_db': aim,
            'off_axis_bass_db': 0.0, 'path_difference_m': difference,
            'fresnel_number_1000hz': fresnel_number(difference, MID_HZ, speed),
            'fresnel_number_63hz': fresnel_number(difference, BASS_HZ, speed),
            'barrier_1000hz_db': loss_mid, 'barrier_63hz_db': loss_bass},
        'before': {'listener_dba': listener_dba, 'listener_sub_dbc': listener_dbc,
                   **_levels(dba, dbc, limit_dba, limit_dbc)},
        'remediation': {'recommended_broadband_trim_db': trim, 'recommended_sub_shelf_cut_db': shelf_cut,
                        'emitted_broadband_trim_db': emitted_trim, 'emitted_sub_shelf': shelf},
        'after': {'listener_dba': listener_dba + trim, 'listener_sub_dbc': listener_dbc + trim + shelf_cut,
                  **_levels(after_dba, after_dbc, limit_dba, limit_dbc)},
        'flags': flags, 'lint': lint, 'safety_note': SAFETY_NOTE})
    return {**report, 'yaml': text}


def emit_camilladsp_yaml(value):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(value)['yaml']


# ---- presets -------------------------------------------------------------------------------------
def _preset(description, spl, sub, listener, line, **more):
    return description, {'source_spl_1m_dba': spl, 'source_sub_spl_1m_dbc': sub, 'listener_distance_m': listener,
                         'property_line_distance_m': line, **more}


PRESETS = {
    'saturday_bbq_daytime_65dba_compliant': _preset(
        'Daytime barbecue, speakers turned 60 degrees away, no fence: compliant as it is', 88.0, 94.0, 4.0, 20.0,
        speaker_off_axis_to_neighbor_deg=60.0, ordinance_limit_dba=65.0, ordinance_limit_dbc=75.0),
    'evening_patio_55dba_fence_bass_penetration': _preset(
        'Evening patio behind a fence that stops the treble but not the bass', 82.0, 105.0, 4.0, 16.0,
        speaker_off_axis_to_neighbor_deg=45.0, barrier_height_diff_m=1.0),
    'open_driveway_on_axis_broadband_trim': _preset(
        'Speakers aimed over an open driveway at the neighbor: everything is trimmed', 92.0, 96.0, 5.0, 15.0,
        ordinance_limit_dba=65.0, ordinance_limit_dbc=75.0),
    'rear_aimed_speakers_quiet_night_compliant': _preset(
        'Quiet night, speakers facing away from the neighbor: compliant as it is', 78.0, 84.0, 3.0, 12.0,
        speaker_off_axis_to_neighbor_deg=150.0),
    'unsafe_allow_ordinance_violation': _preset(
        'REFUSED: asks to ignore the ordinance', 92.0, 96.0, 5.0, 15.0, allow_ordinance_violation=True),
    'unsafe_shelf_q_1_2': _preset(
        'REFUSED: a shelf with Q 1.2 overshoots into a boost', 82.0, 105.0, 4.0, 16.0, shelf_q=1.2)}


def preset_values(name):
    """The inputs of a preset, as a new dict."""
    if not isinstance(name, str) or name not in PRESETS:
        raise SpilloverError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def list_presets():
    """Name, description and whether it is refused, of every preset."""
    result = []
    for name, (description, values) in PRESETS.items():
        try:
            validate(values)
            refused = False
        except SpilloverError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    before, after, losses = report['before'], report['after'], report['losses']
    given, cuts = report['inputs'], report['remediation']
    shelf = cuts['emitted_sub_shelf']
    lines = [f"{report['name']}: {', '.join(report['flags'])}",
             f"  Loss to the property line at {given['property_line_distance_m']:g} m    1000 Hz    63 Hz",
             f"    distance      {losses['property_line_spreading_db']:>24.2f} {losses['property_line_spreading_db']:>8.2f} dB",
             f"    aiming        {losses['off_axis_mid_db']:>24.2f} {losses['off_axis_bass_db']:>8.2f} dB",
             f"    barrier       {losses['barrier_1000hz_db']:>24.2f} {losses['barrier_63hz_db']:>8.2f} dB",
             '                          limit   before    after   margin',
             *(f"  Property line {unit}    {given['ordinance_limit_' + key]:>7.2f} {before['property_line_' + key]:>8.2f} "
               f"{after['property_line_' + key]:>8.2f} {after[key + '_margin_db']:>+8.2f}"
               for unit, key in (('dBA', 'dba'), ('dBC', 'dbc'))),
             f"  Listener at {given['listener_distance_m']:g} m: {before['listener_dba']:.2f} -> "
             f"{after['listener_dba']:.2f} dBA, subwoofer {before['listener_sub_dbc']:.2f} -> "
             f"{after['listener_sub_dbc']:.2f} dBC",
             f"  Broadband trim {cuts['recommended_broadband_trim_db']:.2f} dB, "
             f"sub shelf cut {cuts['recommended_sub_shelf_cut_db']:.2f} dB"]
    if shelf:
        lines.append(f"  Emitted shelf: Lowshelf {shelf['freq_hz']:g} Hz, Q {shelf['q']:g}, {shelf['gain_db']:.2f} dB, "
                     'subwoofer only')
    lines += [f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings", report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.property_line_spillover_engine', allow_abbrev=False,
        description='Driveway level, property-line spillover and cut-only remediation. Read-only.',
        epilog='Input options replace the values of a preset. Without a preset, the levels at 1 m and both distances are '
               'required. Exit status: 0 analysed, 2 refused or invalid.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    inputs = parser.add_argument_group('inputs')
    for field in FIELDS[:-1]:
        default = DEFAULTS.get(field)
        limits = '{:g} to {:g}'.format(*LIMITS[field]) if field in LIMITS else 'default half way'
        inputs.add_argument('--' + field.replace('_', '-'), type=float, metavar='N',
                            help=limits + ('' if default is None else f', default {default:g}'))
    inputs.add_argument('--allow-ordinance-violation', action='store_true', default=None, help='always refused')
    return parser


def _run(argv):
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<43} {item['description']}" for item in found))
        return 0
    changes = {field: getattr(options, field) for field in FIELDS if getattr(options, field) is not None}
    if options.preset is None and not changes:
        parser.error('give --preset, --list-presets or the inputs')
    try:
        if options.preset is not None and not changes:
            report = analyze(options.preset)
        else:
            report = analyze({**(preset_values(options.preset) if options.preset is not None else {}), **changes})
    except SpilloverError as error:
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
    """Run the command line. 0 is a finished analysis, 2 a refused or invalid input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
