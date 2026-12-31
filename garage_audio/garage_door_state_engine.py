"""Acoustics of a garage with its door closed, cracked or open, and a cut-only profile for each state.

Standard library only and read-only: it plays nothing, applies nothing, and only calculates and prints.

Geometry, with n doors:
    V = L * W * H                                   S = 2 * (L*W + L*H + W*H)
    S_door = n * door_width * door_height
    S_open = 0 (closed), n * door_width * crack_height (cracked), S_door (open)
    open_area_fraction = S_open / S

Reverberation (Sabine), with alpha_avg the average absorption of the room apart from the door:
    A_closed = alpha_avg * S + (alpha_door - alpha_avg) * S_door
    A_eff    = A_closed - alpha_door * S_open + 1.0 * S_open
    RT60     = 0.161 * V / A_eff                    f_schroeder = 2000 * sqrt(RT60 / V)
The second term of A_closed is the contribution of the door: its area takes alpha_door instead of alpha_avg, so that no
surface counts twice. An opening returns nothing, hence alpha = 1. The coefficients are typical mid-band values:
    uninsulated_steel 0.05, insulated_steel 0.08, wood_carriage 0.10, aluminum_glass 0.06

Lowest axial mode and pressure zone:
    f_mode_1 = c / (2 * max(L, W, H))
    cabin_gain_delta_db = -min(10, 110 * open_area_fraction)            below f_mode_1; never above 0
This is a rule of thumb and not a solution of the wave equation. The slope of 110 dB is chosen so that an open two-car
door, about 6 to 8 % of the surface, loses 6 to 9 dB. A cracked door loses its share.

Helmholtz resonance of a cracked door (the slot is the neck and the garage the volume):
    S_slot = n * door_width * crack_height          L_eff = 0.04 m + 0.85 * sqrt(S_slot / pi)
    f_slot = c / (2 * pi) * sqrt(S_slot / (V * L_eff))
0.04 m is the thickness of the door panel. The end correction is that of a round opening of the same area, so f_slot is
an estimate. It is flagged from 15 to 120 Hz.

Profiles, every gain 0 dB or lower:
    closed    Peaking at f_mode_1 (-5 dB, Q 3) and Highshelf at 4 kHz (-3 dB, Q 0.7071), and at 82 dB or more with a door
              of uninsulated steel also Peaking at 70 Hz (-2 dB, Q 2) in the band where thin panels rattle
    cracked   gain = closed gain * (1 - S_open / S_door) for the first two, no rattle trim
    open      none of them: the cuts are released
What the open door takes from the bass is never boosted back, as that would drive the subwoofer past its excursion and
thermal limits. Every state keeps the subsonic high-pass (fourth order, at max(18, 0.75 * Fb) Hz or higher; 18 Hz or
higher for a sealed box) and a limiter as the last filter of every output.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1

RATTLE_FLAG = 'UNINSULATED_STEEL_RATTLE_RISK'
SLOT_FLAG = 'CRACKED_DOOR_HELMHOLTZ_SLOT_ACTIVE'
NO_BOOST_FLAG = 'NO_POSITIVE_OPEN_DOOR_BASS_BOOST_VERIFIED'

DOOR_STATES = ('closed', 'cracked', 'open')
DOOR_ABSORPTION = {'uninsulated_steel': 0.05, 'insulated_steel': 0.08, 'wood_carriage': 0.10, 'aluminum_glass': 0.06}
ENCLOSURES = ('sealed', 'ported')

SABINE, SCHROEDER = 0.161, 2000.0
CABIN_SLOPE_DB, CABIN_MAX_LOSS_DB = 110.0, 10.0
PANEL_THICKNESS_M, END_CORRECTION = 0.04, 0.85
SLOT_BAND_HZ = (15.0, 120.0)
RATTLE_SPL_DB = 82.0

MODAL_Q = 3.0
GLARE_HZ = 4000.0
RATTLE_HZ, RATTLE_Q = 70.0, 2.0
CROSSOVER_HZ = 80.0
MONO_SUM_DB = -6.03                         # two sources of this gain add up to just below 0 dB
SUBSONIC_FLOOR_HZ, PORT_SHARE = 18.0, 0.75
MAX_SUB_HPF_HZ = 60.0                       # stays below the crossover
MAX_SHELF_Q = 0.7071
SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
LEFT, RIGHT, SUB = 0, 1, 2

# Range of every number: (low, high, unit).
DIMENSION_M = (0.1, 100.0, ' m')
CUT_DB = (-12.0, 0.0, ' dB')
LIMITS = {
    'length_m': DIMENSION_M, 'width_m': DIMENSION_M, 'height_m': DIMENSION_M,
    'door_width_m': DIMENSION_M, 'door_height_m': DIMENSION_M, 'crack_height_m': (0.001, 100.0, ' m'),
    'target_spl_db': (40.0, 130.0, ' dB'), 'fb_hz': (10.0, 80.0, ' Hz'),
    'sub_hpf_hz': (SUBSONIC_FLOOR_HZ, MAX_SUB_HPF_HZ, ' Hz'), 'limiter_db': (-12.0, -0.1, ' dBFS'),
    'speed_of_sound_mps': (300.0, 370.0, ' m/s'), 'alpha_avg': (0.01, 0.9, ''),
    'modal_cut_db': CUT_DB, 'glare_cut_db': CUT_DB, 'rattle_cut_db': CUT_DB, 'shelf_q': (0.1, MAX_SHELF_Q, ''),
}
REQUIRED = ('length_m', 'width_m', 'height_m', 'door_width_m', 'door_height_m', 'door_state', 'door_construction')
DEFAULTS = {
    'door_count': 1, 'crack_height_m': None, 'target_spl_db': 85.0, 'enclosure_type': 'sealed', 'fb_hz': None,
    'sub_hpf_hz': None, 'limiter_db': -1.0, 'speed_of_sound_mps': 343.0, 'boost_bass_when_open': False,
    'alpha_avg': 0.10, 'modal_cut_db': -5.0, 'glare_cut_db': -3.0, 'rattle_cut_db': -2.0, 'shelf_q': MAX_SHELF_Q,
}
OPTIONAL = ('crack_height_m', 'fb_hz', 'sub_hpf_hz')
MAX_DOORS = 8
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
RATTLE_ADVICE = (
    'Tighten the hinge, track and roller-bracket bolts of the door.',
    'Replace worn rollers, and fit weatherstrip so that the closed door is pressed against a soft seal.',
    'Stick acoustic damping pads (butyl or constrained-layer) on the middle of each steel panel. Added weight changes '
    'the balance of the door: have the springs checked.',
)


class GarageDoorStateError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field):
    low, high, unit = LIMITS[field]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        code = 'positive_gain_refused' if field.endswith('_cut_db') and type(value) in (int, float) and value > 0 \
            else 'out_of_range'
        raise GarageDoorStateError(f'{field}: must be a finite number from {low:g} to {high:g}{unit}', code)
    return float(value) + 0.0               # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise GarageDoorStateError(f"{field}: must be one of {', '.join(allowed)}", 'unknown_choice')
    return value


def parse_request(value):
    """A checked copy of the inputs with every default filled in. Raises GarageDoorStateError."""
    if not isinstance(value, dict):
        raise GarageDoorStateError('input: must be an object')
    unknown = [str(key) for key in value if key not in REQUIRED and key not in DEFAULTS]
    if unknown:
        raise GarageDoorStateError(f"input: unknown fields: {', '.join(sorted(unknown))}")
    missing = [key for key in REQUIRED if value.get(key) is None]
    if missing:
        raise GarageDoorStateError(f"input: missing: {', '.join(missing)}")
    data = {**DEFAULTS, **value}

    if type(data['boost_bass_when_open']) is not bool:
        raise GarageDoorStateError('boost_bass_when_open: must be true or false')
    if data['boost_bass_when_open']:
        raise GarageDoorStateError('boost_bass_when_open: refused. A bass boost for an open door overdrives the '
                                   'subwoofer; the engine only releases cuts.', 'boost_refused')
    _choice(data['door_state'], 'door_state', DOOR_STATES)
    _choice(data['door_construction'], 'door_construction', tuple(DOOR_ABSORPTION))
    _choice(data['enclosure_type'], 'enclosure_type', ENCLOSURES)
    for field in LIMITS:
        if data[field] is not None or field not in OPTIONAL:
            data[field] = _number(data[field], field)
    if type(data['door_count']) is not int or not 1 <= data['door_count'] <= MAX_DOORS:
        raise GarageDoorStateError(f'door_count: must be a whole number from 1 to {MAX_DOORS}', 'out_of_range')

    wall = max(data['length_m'], data['width_m'])
    if data['door_width_m'] > wall:
        raise GarageDoorStateError(f'door_width_m: wider than the longest wall ({wall:g} m)', 'door_does_not_fit')
    if data['door_count'] * data['door_width_m'] > wall + 1e-9:
        raise GarageDoorStateError(f'door_count: the doors together are wider than the longest wall ({wall:g} m)',
                                   'door_does_not_fit')
    if data['door_height_m'] > data['height_m']:
        raise GarageDoorStateError('door_height_m: higher than the room', 'door_does_not_fit')
    if data['door_state'] == 'cracked':
        if data['crack_height_m'] is None:
            raise GarageDoorStateError('crack_height_m: needed for a cracked door', 'crack_height')
        if data['crack_height_m'] >= data['door_height_m']:
            raise GarageDoorStateError('crack_height_m: must be below door_height_m; use door_state open for a fully '
                                       'open door', 'crack_height')

    if data['enclosure_type'] == 'ported' and data['fb_hz'] is None:
        raise GarageDoorStateError('fb_hz: the port tuning is needed for a ported box', 'missing_port_tuning')
    if data['enclosure_type'] == 'sealed' and data['fb_hz'] is not None:
        raise GarageDoorStateError('fb_hz: a sealed box has no port tuning; use enclosure_type ported')
    floor = subsonic_floor_hz(data['enclosure_type'], data['fb_hz'])
    if data['sub_hpf_hz'] is None:
        data['sub_hpf_hz'] = floor
    elif data['sub_hpf_hz'] < floor:
        raise GarageDoorStateError(f'sub_hpf_hz: must be at least {floor:g} Hz for this box', 'subsonic_floor')
    return data


# ---- acoustics -----------------------------------------------------------------------------------
def subsonic_floor_hz(enclosure_type, fb_hz=None):
    """The lowest allowed corner of the subsonic high-pass."""
    return max(SUBSONIC_FLOOR_HZ, PORT_SHARE * fb_hz) if enclosure_type == 'ported' else SUBSONIC_FLOOR_HZ


def sabine_rt60_s(volume_m3, absorption_m2):
    return SABINE * volume_m3 / absorption_m2


def schroeder_hz(rt60_s, volume_m3):
    return SCHROEDER * math.sqrt(rt60_s / volume_m3)


def cabin_gain_delta_db(open_area_fraction):
    """The loss below the lowest mode against the closed door: 0 dB or lower."""
    return -min(CABIN_MAX_LOSS_DB, CABIN_SLOPE_DB * open_area_fraction) + 0.0


def helmholtz_slot_hz(slot_area_m2, volume_m3, speed_of_sound_mps=343.0):
    """(resonance in Hz, effective depth of the slot in m)."""
    depth = PANEL_THICKNESS_M + END_CORRECTION * math.sqrt(slot_area_m2 / math.pi)
    return speed_of_sound_mps / (2 * math.pi) * math.sqrt(slot_area_m2 / (volume_m3 * depth)), depth


def acoustics(data):
    """Every calculated number for a request from ``parse_request``."""
    length, width, height = data['length_m'], data['width_m'], data['height_m']
    volume, surface = length * width * height, 2 * (length * width + length * height + width * height)
    doors_wide = data['door_count'] * data['door_width_m']
    door_area = doors_wide * data['door_height_m']
    opening = {'closed': 0.0, 'cracked': data['crack_height_m'] or 0.0, 'open': data['door_height_m']}
    open_area = doors_wide * opening[data['door_state']]
    alpha_door = DOOR_ABSORPTION[data['door_construction']]
    closed = data['alpha_avg'] * surface + (alpha_door - data['alpha_avg']) * door_area
    current = closed - alpha_door * open_area + 1.0 * open_area
    closed_rt60, rt60 = sabine_rt60_s(volume, closed), sabine_rt60_s(volume, current)
    slot = None
    if data['door_state'] == 'cracked':
        slot_hz, depth = helmholtz_slot_hz(open_area, volume, data['speed_of_sound_mps'])
        slot = {'f_slot_hz': slot_hz, 'slot_area_m2': open_area, 'effective_depth_m': depth,
                'in_sub_band': SLOT_BAND_HZ[0] <= slot_hz <= SLOT_BAND_HZ[1]}
    return {
        'room_volume_m3': volume, 'total_surface_area_m2': surface, 'door_area_m2': door_area,
        'open_area_m2': open_area, 'open_area_fraction': open_area / surface,
        'closed_absorption_m2': closed, 'absorption_m2': current,
        'closed_rt60_s': closed_rt60, 'rt60_s': rt60,
        'closed_schroeder_hz': schroeder_hz(closed_rt60, volume), 'schroeder_hz': schroeder_hz(rt60, volume),
        'f_mode_1_hz': data['speed_of_sound_mps'] / (2 * max(length, width, height)),
        'cabin_gain_delta_db': cabin_gain_delta_db(open_area / surface), 'helmholtz_slot': slot}


def rattle_risk(data):
    return (data['door_construction'] == 'uninsulated_steel' and data['door_state'] == 'closed'
            and data['target_spl_db'] >= RATTLE_SPL_DB)


# ---- profiles ------------------------------------------------------------------------------------
def synthesize_profile(data, state):
    """The cuts and the protection of one door state. A released filter is not in ``filters`` at all."""
    share = {'closed': 0.0, 'open': 1.0}.get(state)
    if share is None:
        share = data['crack_height_m'] / data['door_height_m']
    keep = 1.0 - share
    lowest = data['speed_of_sound_mps'] / (2 * max(data['length_m'], data['width_m'], data['height_m']))
    modal, glare = (round(data[key] * keep, 2) + 0.0 for key in ('modal_cut_db', 'glare_cut_db'))
    rattle = data['rattle_cut_db'] if rattle_risk({**data, 'door_state': state}) else 0.0
    rows = (('modal_boom_cut', 'Peaking', round(lowest, 2), MODAL_Q, modal),
            ('panel_rattle_cut', 'Peaking', RATTLE_HZ, RATTLE_Q, rattle),
            ('glare_shelf', 'Highshelf', GLARE_HZ, data['shelf_q'], glare))
    return {'door_state': state, 'released_share': share, 'modal_cut_db': modal, 'glare_cut_db': glare,
            'rattle_cut_db': rattle, 'bass_boost_db': 0.0,
            'filters': [{'name': name, 'type': kind, 'freq_hz': freq, 'q': q, 'gain_db': gain}
                        for name, kind, freq, q, gain in rows if gain < 0],
            'sub_hpf_hz': data['sub_hpf_hz'], 'limiter_db': data['limiter_db']}


def build_camilladsp_config(profile):
    """A 2.1 CamillaDSP configuration as a dict. Outputs: 0 left, 1 right, 2 subwoofer."""
    def combo(kind, freq):
        return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}

    cuts, shelves, table = [], [], {
        'mains_highpass': combo('LinkwitzRileyHighpass', CROSSOVER_HZ),
        'sub_lowpass': combo('LinkwitzRileyLowpass', CROSSOVER_HZ),
        'sub_subsonic': combo('ButterworthHighpass', profile['sub_hpf_hz'])}
    for item in profile['filters']:
        table[item['name']] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
        (cuts if item['type'] == 'Peaking' else shelves).append(item['name'])
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': profile['limiter_db'], 'soft_clip': False}}

    def source(channel, gain):
        return {'channel': channel, 'gain': gain, 'inverted': False}

    # The bass cuts are on all outputs, which keeps the phase of the mains and the subwoofer equal at the crossover.
    mains, sub = ['mains_highpass', *cuts, *shelves, 'limiter'], ['sub_subsonic', 'sub_lowpass', *cuts, 'limiter']
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                    'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                    'playback': {**device, 'channels': 3, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
        'filters': table,
        'mixers': {'stereo_to_2_1': {'channels': {'in': 2, 'out': 3}, 'mapping': [
            {'dest': LEFT, 'sources': [source(0, 0.0)]}, {'dest': RIGHT, 'sources': [source(1, 0.0)]},
            {'dest': SUB, 'sources': [source(0, MONO_SUM_DB), source(1, MONO_SUM_DB)]}]}},
        'pipeline': [{'type': 'Mixer', 'name': 'stereo_to_2_1'},
                     *({'type': 'Filter', 'channels': [index], 'names': names}
                       for index, names in ((LEFT, mains), (RIGHT, mains), (SUB, sub)))]}


def audit_config(config, fb_hz=None):
    """(lint result, every broken rule) of a configuration of this module. ``fb_hz`` is given for a ported box."""
    ported = {} if fb_hz is None else {'ported_sub_channels': [SUB], 'port_tuning_hz': fb_hz}
    report = lint_dsp_config(config, speaker_mode='2.1', **ported)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found, table = [*lint['violations'], *lint['warnings']], config['filters']
    for name, item in table.items():
        values = item['parameters']
        if values.get('gain', 0.0) > 0:
            found.append(f'{name}: boosts.')
        if values.get('type') == 'Highshelf' and values['q'] > MAX_SHELF_Q:
            found.append(f'{name}: the Q of a shelf must be at most {MAX_SHELF_Q}.')
        if item['type'] == 'Limiter' and not LIMITS['limiter_db'][0] <= values['clip_limit'] <= LIMITS['limiter_db'][1]:
            found.append(f'{name}: the limit is out of range.')
    floor = subsonic_floor_hz('sealed' if fb_hz is None else 'ported', fb_hz)
    chains = {step['channels'][0]: step['names'] for step in config['pipeline'] if step['type'] == 'Filter'}
    for index in (LEFT, RIGHT, SUB):
        if not chains.get(index) or table[chains[index][-1]]['type'] != 'Limiter':
            found.append(f'Output {index}: the limiter must be last.')
    if not any(table[name]['parameters'].get('type') == 'ButterworthHighpass'
               and table[name]['parameters']['freq'] >= floor for name in chains.get(SUB, ())):
        found.append(f'Output {SUB}: needs a subsonic high-pass at {floor:g} Hz or higher.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


def _checked_yaml(data, profile):
    """(YAML text, lint result) of a profile; the dict and what is read back from the text are both checked."""
    config = build_camilladsp_config(profile)
    _, broken = audit_config(config, data['fb_hz'])
    text = '\n'.join([
        f"# Cut-only profile for a garage door that is {profile['door_state']}",
        '# Outputs: 0 left, 1 right, 2 subwoofer (mono)',
        '# Replace both device names, and set the format and channel counts of your interface.',
        '# Never boost the bass for an open door, and never remove the high-pass or the limiter.',
        '---', to_yaml(config), ''])
    lint, broken_text = audit_config(parse_emitted_yaml(text), data['fb_hz'])
    if broken or broken_text:
        raise GarageDoorStateError('emitted configuration refused: ' + ' '.join(broken or broken_text), 'lint_failed')
    return text, lint


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def analyze(value):
    """The whole report of a dict of inputs or a preset name, with the checked YAML of the selected state."""
    name = value if isinstance(value, str) else 'custom'
    data = parse_request(preset_request(value) if isinstance(value, str) else value)
    state, found = data['door_state'], acoustics(data)
    states = ('closed', 'open') if state != 'cracked' else DOOR_STATES
    profiles = {key: synthesize_profile(data, key) for key in states}
    checked = {key: _checked_yaml(data, profile) for key, profile in profiles.items()}

    flags, advice, slot = [], [], found['helmholtz_slot']
    if rattle_risk(data):
        flags.append(RATTLE_FLAG)
        advice += RATTLE_ADVICE
    if slot and slot['in_sub_band']:
        flags.append(SLOT_FLAG)
        advice.append(f"The slot resonates near {slot['f_slot_hz']:.1f} Hz. Close the door or open it fully if one bass "
                      'note drones; a wider gap raises the resonance and a narrower one lowers it.')
    if state == 'open':
        flags.append(NO_BOOST_FLAG)         # _checked_yaml has refused every boost
    if state != 'closed':
        advice.append(f"Expect about {-found['cabin_gain_delta_db']:.1f} dB less bass below {found['f_mode_1_hz']:.1f} "
                      'Hz. Do not boost it back: move the subwoofer closer to the listeners or add another one.')
        advice.append('Switch back to the closed profile when the door is shut.')

    now, closed = profiles[state], profiles['closed']
    text, lint = checked[state]
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True, 'name': name,
        'inputs': data, 'acoustics': found, 'flags': flags, 'profiles': profiles,
        'release': {'modal_db': now['modal_cut_db'] - closed['modal_cut_db'],
                    'glare_db': now['glare_cut_db'] - closed['glare_cut_db']},
        'advice': advice, 'lint': lint, 'safety_note': SAFETY_NOTE})
    return {**report, 'yaml': text}


def emit_camilladsp_yaml(value):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(value)['yaml']


# ---- presets -------------------------------------------------------------------------------------
_TWO_CAR = {'length_m': 6.5, 'width_m': 6.0, 'height_m': 2.7, 'door_width_m': 4.9, 'door_height_m': 2.1}
_COMPACT = {'length_m': 5.4, 'width_m': 5.2, 'height_m': 2.2, 'door_width_m': 4.9, 'door_height_m': 2.0}
_ONE_CAR = {'length_m': 6.0, 'width_m': 3.6, 'height_m': 2.5, 'door_width_m': 2.7, 'door_height_m': 2.1}

# name: (description, inputs)
PRESETS = {
    'two_car_closed_uninsulated_steel_rattle': (
        'Two-car garage, thin steel door closed, loud enough to rattle it', {
            **_TWO_CAR, 'door_state': 'closed', 'door_construction': 'uninsulated_steel', 'target_spl_db': 92.0}),
    'two_car_fully_open_driveway_bbq': (
        'Two-car garage, door fully open, ported subwoofer: cuts released, no boost', {
            **_TWO_CAR, 'door_state': 'open', 'door_construction': 'insulated_steel', 'target_spl_db': 88.0,
            'enclosure_type': 'ported', 'fb_hz': 32.0}),
    'two_car_cracked_ventilation_helmholtz': (
        'Compact low two-car garage, door 1.2 m up: the slot resonates in the subwoofer band', {
            **_COMPACT, 'door_state': 'cracked', 'crack_height_m': 1.2, 'door_construction': 'insulated_steel'}),
    'one_car_closed_insulated_workshop': (
        'One-car workshop, insulated door closed: no rattle risk', {
            **_ONE_CAR, 'door_state': 'closed', 'door_construction': 'insulated_steel'}),
    'unsafe_boost_bass_when_open': (
        'REFUSED: asks for a bass boost with the door open', {
            **_TWO_CAR, 'door_state': 'open', 'door_construction': 'insulated_steel', 'boost_bass_when_open': True}),
    'unsafe_crack_exceeds_door_height': (
        'REFUSED: the gap is higher than the door', {
            **_TWO_CAR, 'door_state': 'cracked', 'crack_height_m': 2.4, 'door_construction': 'insulated_steel'}),
}


def preset_request(name):
    """A new dict of the inputs of a preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise GarageDoorStateError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def list_presets():
    return [{'name': name, 'door_state': inputs['door_state'], 'refused': name.startswith('unsafe_'),
             'description': description} for name, (description, inputs) in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    room, state = report['acoustics'], report['inputs']['door_state']
    lines = [f"{report['name']}: door {state}",
             f"  Room              {room['room_volume_m3']:.1f} m3, {room['total_surface_area_m2']:.1f} m2 of surface",
             f"  Open area         {room['open_area_m2']:.2f} m2 ({100 * room['open_area_fraction']:.1f} %)",
             f"  RT60              {room['rt60_s']:.2f} s (closed {room['closed_rt60_s']:.2f} s)",
             f"  Schroeder         {room['schroeder_hz']:.0f} Hz (closed {room['closed_schroeder_hz']:.0f} Hz)",
             f"  Lowest mode       {room['f_mode_1_hz']:.1f} Hz",
             f"  Cabin gain        {room['cabin_gain_delta_db']:.1f} dB against the closed door"]
    if room['helmholtz_slot']:
        lines.append(f"  Slot resonance    {room['helmholtz_slot']['f_slot_hz']:.1f} Hz")
    for key, profile in report['profiles'].items():
        lines.append(f"  Profile {key}{' (selected)' if key == state else ''}:")
        lines += [f"    {item['type']:<10} {item['freq_hz']:>7g} Hz  Q {item['q']:<6g} {item['gain_db']:+.2f} dB"
                  for item in profile['filters']] or ['    no cuts: 0.0 dB']
        lines.append(f"    Highpass   {profile['sub_hpf_hz']:>7g} Hz  subwoofer; limiter {profile['limiter_db']:g} dBFS")
    lines += [f'  FLAG: {flag}' for flag in report['flags']]
    lines += [f'  - {text}' for text in report['advice']]
    lines += [f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings", report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.garage_door_state_engine', allow_abbrev=False,
        description='Acoustics of a closed, cracked or open garage door, and a cut-only profile for it. Read-only.',
        epilog='Input flags describe a garage, or change a preset. Exit status: 0 safe, 2 refused or unusable input.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    inputs = parser.add_argument_group('inputs')
    for field in (*REQUIRED, *DEFAULTS):
        flag, default = '--' + field.replace('_', '-'), DEFAULTS.get(field)
        if field == 'boost_bass_when_open':
            inputs.add_argument(flag, action='store_true', default=None, help='always refused')
        elif field in LIMITS or field == 'door_count':
            inputs.add_argument(flag, type=float if field in LIMITS else int, metavar='N',
                                help=None if default is None else f'default {default:g}')
        else:
            inputs.add_argument(flag, metavar='NAME', help=None if default is None else f'default {default}')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    given = {field: getattr(options, field) for field in (*REQUIRED, *DEFAULTS) if getattr(options, field) is not None}
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<40} {item['description']}" for item in found))
        return 0
    try:
        if options.preset is None and not given:
            raise GarageDoorStateError('input: give --preset, --list-presets or the dimensions of a garage')
        report = analyze({**preset_request(options.preset), **given} if options.preset is not None else given)
    except GarageDoorStateError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.preset is not None:
        report['name'] = options.preset + (' (changed)' if given else '')
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a safe result, 2 refused or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
