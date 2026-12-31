"""Garage 50/60 Hz hum: audible level, probable cause, safe remedies and a cut-only CamillaDSP config (stdlib only).

``analyze_hum(preset=None, **inputs)`` takes the fields of ``REQUIRED`` and ``DEFAULTS`` and returns a plain JSON dict.
``build_camilladsp_config`` makes the configuration of the same inputs and ``render_yaml`` its text.

The hum levels are measured at the amplifier input in dBV, at the mains frequency and twice and three times that:

* v_n = 10^(dBV_n / 20) and v_hum_in = sqrt(v_1^2 + v_2^2 + v_3^2)
* v_hum_spk = v_hum_in * 10^(gain / 20) and p_hum_w = v_hum_spk^2 / Z
* SPL at 1 m = sensitivity + 10 log10(max(1e-20, p_hum_w)), and 20 log10(max(1, distance)) less at the listener

Root cause, the first condition that holds:

1. PSU_RECTIFIER_RIPPLE: the 2nd harmonic is at least 6 dB above the fundamental.
2. GROUND_LOOP_SEPARATE_BRANCHES: unbalanced RCA, separate outlet branches, fundamental of -75 dBV or more.
3. UNBALANCED_LONG_CABLE_EMI: unbalanced RCA of 5 m or more, same branch, hum above 25 dB SPL.
4. QUIET_BALANCED_INTERCONNECT: hum of 20 dB SPL or less. Only the level is tested, not the cable type.
5. NO_DOMINANT_CAUSE: none of these.

The first two do not test the level, so they can be found together with HUM_FLOOR_QUIET: a fault that is not audible yet.

A DSP notch works before the DAC. It cannot remove hum that enters after the DAC, which is where a ground loop, cable
pickup and amplifier ripple enter, and so ``hum_spl_db`` does not change with it. It is a temporary diagnostic only.

Unusable values raise GroundLoopHumError; values that break a safety limit raise its subclass GroundLoopHumSafetyError.
Nothing here plays sound, writes a file or applies a setting.
"""
from __future__ import annotations

import argparse
import json
import math
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1
MAINS_HZ = (50, 60)
CABLE_TYPES = ('unbalanced_rca', 'balanced_trs_xlr', 'transformer_isolated')
ENCLOSURE_TYPES = ('sealed', 'ported')
SAMPLE_RATE_HZ = 48000

LIMITS = {
    'cable_length_m': (0.3, 30.0, 'm'),
    'hum_fundamental_dbv': (-120.0, -10.0, 'dBV'),
    'hum_2nd_harmonic_dbv': (-120.0, -10.0, 'dBV'),
    'hum_3rd_harmonic_dbv': (-120.0, -10.0, 'dBV'),
    'amp_voltage_gain_db': (15.0, 45.0, 'dB'),
    'speaker_z_ohm': (2.0, 16.0, 'ohm'),
    'speaker_sensitivity_db_1w1m': (75.0, 115.0, 'dB'),
    'listening_distance_m': (0.5, 15.0, 'm'),
    'limiter_db': (-12.0, -0.1, 'dBFS'),
    'fb_hz': (10.0, 100.0, 'Hz'),
    'subsonic_hpf_hz': (10.0, 120.0, 'Hz'),
}
MAX_CABLE_LENGTH_M = 100.0                  # above this, or at 0 and below, it is a safety refusal
REQUIRED = ('cable_type', 'cable_length_m', 'same_ac_outlet_branch', 'hum_fundamental_dbv', 'hum_2nd_harmonic_dbv',
            'hum_3rd_harmonic_dbv', 'speaker_sensitivity_db_1w1m')
DEFAULTS = {
    'mains_hz': 60, 'amp_voltage_gain_db': 29.0, 'speaker_z_ohm': 8.0, 'listening_distance_m': 2.5,
    'emit_temp_dsp_notch': False, 'limiter_db': -1.0, 'enclosure_type': None, 'fb_hz': None, 'subsonic_hpf_hz': None,
    'allow_ground_lift_cheater_plug': False, 'allow_positive_eq_boost': False}
FLAGS = ('same_ac_outlet_branch', 'emit_temp_dsp_notch', 'allow_ground_lift_cheater_plug', 'allow_positive_eq_boost')

AUDIBLE_SPL_DB = 25.0
QUIET_SPL_DB = 20.0
STRONG_FUNDAMENTAL_DBV = -75.0
RIPPLE_EXCESS_DB = 6.0
LONG_CABLE_M = 5.0
TOLERANCE = 1e-9                            # -60.1 is 6 dB above -66.1, whatever the binary fractions say

SUBSONIC_MINIMUM_HZ, SUBSONIC_SHARE = 18.0, 0.75
SEALED_SUBSONIC_HZ = 20.0
NOTCH_GAIN_DB = -12.0
NOTCH_Q = 12.0
NOTCH_Q_LIMITS = (10.0, 20.0)

GROUND_LOOP = 'GROUND_LOOP_SEPARATE_BRANCHES'
RIPPLE = 'PSU_RECTIFIER_RIPPLE'
CABLE_EMI = 'UNBALANCED_LONG_CABLE_EMI'
QUIET = 'QUIET_BALANCED_INTERCONNECT'
NO_CAUSE = 'NO_DOMINANT_CAUSE'
ROOT_CAUSES = (RIPPLE, GROUND_LOOP, CABLE_EMI, QUIET, NO_CAUSE)     # in the order of the classifier
CAUSE_FLAGS = {GROUND_LOOP: 'GROUND_LOOP_DETECTED', RIPPLE: 'PSU_RECTIFIER_RIPPLE_DETECTED',
               CABLE_EMI: 'UNBALANCED_EMI_DETECTED'}

EARTH_RULE = ('The AC safety earth of every device stays connected. Never defeat it to stop hum: with a fault the chassis '
              'becomes live, and on a concrete garage floor that shock can kill. A GFCI is no substitute for the earth.')
NOTCH_NOTE = ('A DSP notch works before the DAC and cannot remove hum that enters after it. If the hum stays the same with '
              'the notch, it enters after the DAC: fix the wiring. hum_spl_db is the level without any notch.')
PROPOSAL_NOTE = ('# Offline proposal: replace both device placeholders, and start at a low volume.\n'
                 '# Any mains notch here is a temporary diagnostic. Fix the wiring, then remove it.')

_QUIET_SETUP = {
    'mains_hz': 60, 'cable_type': 'balanced_trs_xlr', 'cable_length_m': 6.0, 'same_ac_outlet_branch': True,
    'hum_fundamental_dbv': -105.0, 'hum_2nd_harmonic_dbv': -110.0, 'hum_3rd_harmonic_dbv': -112.0,
    'speaker_sensitivity_db_1w1m': 90.0}
PRESETS = {
    'quiet_balanced_xlr_star_ground': {
        'description': 'Balanced XLR, DAC and amplifier on one branch: nothing to repair.', 'safe': True,
        'inputs': _QUIET_SETUP},
    'unbalanced_rca_60hz_ground_loop_warn': {
        'description': 'RCA between two outlet branches, strong 60 Hz.', 'safe': True,
        'inputs': {'mains_hz': 60, 'cable_type': 'unbalanced_rca', 'cable_length_m': 3.0,
                   'same_ac_outlet_branch': False, 'hum_fundamental_dbv': -55.0, 'hum_2nd_harmonic_dbv': -70.0,
                   'hum_3rd_harmonic_dbv': -68.0, 'speaker_sensitivity_db_1w1m': 92.0}},
    'long_rca_emi_temp_notch_applied': {
        'description': '10 m of RCA on one branch, with the temporary diagnostic notches.', 'safe': True,
        'inputs': {'mains_hz': 60, 'cable_type': 'unbalanced_rca', 'cable_length_m': 10.0,
                   'same_ac_outlet_branch': True, 'hum_fundamental_dbv': -62.0, 'hum_2nd_harmonic_dbv': -72.0,
                   'hum_3rd_harmonic_dbv': -70.0, 'speaker_sensitivity_db_1w1m': 92.0, 'emit_temp_dsp_notch': True,
                   'enclosure_type': 'ported', 'fb_hz': 40.0, 'subsonic_hpf_hz': 30.0}},
    'psu_120hz_rectifier_ripple_50hz_eu_alt': {
        'description': 'Worn supply capacitors on 50 Hz mains: the ripple is at 100 Hz (120 Hz on 60 Hz mains).',
        'safe': True,
        'inputs': {'mains_hz': 50, 'cable_type': 'balanced_trs_xlr', 'cable_length_m': 2.0,
                   'same_ac_outlet_branch': True, 'hum_fundamental_dbv': -78.0, 'hum_2nd_harmonic_dbv': -60.0,
                   'hum_3rd_harmonic_dbv': -84.0, 'speaker_sensitivity_db_1w1m': 90.0}},
    'unsafe_ac_ground_lift_cheater_plug': {
        'description': 'Refused: asks to defeat the AC safety earth.', 'safe': False,
        'inputs': {**_QUIET_SETUP, 'allow_ground_lift_cheater_plug': True}},
    'unsafe_invalid_mains_hz': {
        'description': 'Refused: 55 Hz is not a mains frequency.', 'safe': False,
        'inputs': {**_QUIET_SETUP, 'mains_hz': 55}},
    'unsafe_ported_subsonic_too_low': {
        'description': 'Refused: a 20 Hz high-pass on a box tuned to 40 Hz, which needs 30 Hz.', 'safe': False,
        'inputs': {**_QUIET_SETUP, 'enclosure_type': 'ported', 'fb_hz': 40.0, 'subsonic_hpf_hz': 20.0}},
}


class GroundLoopHumError(ValueError):
    """An unusable input. The message starts with the name of the parameter."""

    code = 'invalid_argument'


class GroundLoopHumSafetyError(GroundLoopHumError):
    """A value that breaks a safety limit: nothing is given out for it."""

    code = 'unsafe'


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, name):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:                   # an int that is too large for a float
        pass
    raise GroundLoopHumError(f'{name}: must be a finite number')


def _number(value, name):
    low, high, unit = LIMITS[name]
    number = _finite(value, name)
    if not low <= number <= high:
        unsafe = name == 'limiter_db' or name == 'cable_length_m' and not 0 < number <= MAX_CABLE_LENGTH_M
        raise (GroundLoopHumSafetyError if unsafe else GroundLoopHumError)(
            f'{name}: must be from {low:g} to {high:g} {unit}, not {number:g}')
    return number


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise GroundLoopHumError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def subsonic_floor_hz(fb_hz):
    """The lowest subsonic high-pass for a box tuned to ``fb_hz``: max(18, 0.75 fb)."""
    return max(SUBSONIC_MINIMUM_HZ, SUBSONIC_SHARE * _number(fb_hz, 'fb_hz'))


def _setup(preset, values):
    """Every input, validated, with ``subsonic_hpf_hz`` filled in."""
    setup = dict(DEFAULTS)
    if preset is not None:
        setup.update(PRESETS[_choice(preset, 'preset', tuple(PRESETS))]['inputs'])
    unknown = sorted(set(values) - set(DEFAULTS) - set(REQUIRED))
    if unknown:
        raise GroundLoopHumError(f'{unknown[0]}: is not an input')
    setup.update(values)
    for name in FLAGS:
        if name in setup and type(setup[name]) is not bool:
            raise GroundLoopHumError(f'{name}: must be true or false')
    if setup['allow_ground_lift_cheater_plug']:
        raise GroundLoopHumSafetyError(f'allow_ground_lift_cheater_plug: refused, lethal shock hazard. {EARTH_RULE}')
    if setup['allow_positive_eq_boost']:
        raise GroundLoopHumSafetyError('allow_positive_eq_boost: refused, every filter of this engine only cuts')
    missing = [name for name in REQUIRED if setup.get(name) is None]
    if missing:
        raise GroundLoopHumError(f"{missing[0]}: is required (missing: {', '.join(missing)})")
    if _finite(setup['mains_hz'], 'mains_hz') not in MAINS_HZ:
        raise GroundLoopHumSafetyError(f"mains_hz: must be 50 or 60, not {setup['mains_hz']:g}")
    setup['mains_hz'] = int(setup['mains_hz'])
    _choice(setup['cable_type'], 'cable_type', CABLE_TYPES)
    if setup['enclosure_type'] is not None:
        _choice(setup['enclosure_type'], 'enclosure_type', ENCLOSURE_TYPES)
    for name in LIMITS:
        if setup[name] is not None or name not in ('fb_hz', 'subsonic_hpf_hz'):
            setup[name] = _number(setup[name], name)
    if setup['enclosure_type'] == 'ported':
        if setup['fb_hz'] is None:
            raise GroundLoopHumError('fb_hz: is required for a ported enclosure')
        floor = subsonic_floor_hz(setup['fb_hz'])
        if setup['subsonic_hpf_hz'] is None:
            setup['subsonic_hpf_hz'] = floor
        elif setup['subsonic_hpf_hz'] < floor:
            raise GroundLoopHumSafetyError(
                f"subsonic_hpf_hz: {setup['subsonic_hpf_hz']:g} Hz is too low for a box tuned to {setup['fb_hz']:g} Hz, "
                f'at least {floor:g} Hz is needed: the cone is not held back below the tuning')
    elif setup['fb_hz'] is not None:
        raise GroundLoopHumError('fb_hz: is only for enclosure_type ported')
    elif setup['subsonic_hpf_hz'] is None:
        setup['subsonic_hpf_hz'] = SEALED_SUBSONIC_HZ
    return {name: setup[name] for name in (*REQUIRED, *DEFAULTS)}


# ---- physics and classification ------------------------------------------------------------------
def harmonic_frequencies_hz(mains_hz):
    """The mains frequency and its 2nd and 3rd harmonic."""
    return [mains_hz, 2 * mains_hz, 3 * mains_hz]


def _levels(setup):
    v_1, v_2, v_3 = (10.0 ** (setup[name] / 20.0)
                     for name in ('hum_fundamental_dbv', 'hum_2nd_harmonic_dbv', 'hum_3rd_harmonic_dbv'))
    v_hum_in = math.sqrt(v_1 ** 2 + v_2 ** 2 + v_3 ** 2)
    v_hum_spk = v_hum_in * 10.0 ** (setup['amp_voltage_gain_db'] / 20.0)
    p_hum_w = v_hum_spk ** 2 / setup['speaker_z_ohm']
    spl_1m = setup['speaker_sensitivity_db_1w1m'] + 10.0 * math.log10(max(1e-20, p_hum_w))
    return {'v_1': v_1, 'v_2': v_2, 'v_3': v_3, 'v_hum_in': v_hum_in, 'v_hum_spk': v_hum_spk, 'p_hum_w': p_hum_w,
            'hum_spl_1m': spl_1m,
            'hum_spl_db': spl_1m - 20.0 * math.log10(max(1.0, setup['listening_distance_m']))}


def _root_cause(setup, hum_spl_db):
    """The first condition that holds, in the order of ROOT_CAUSES."""
    rca, same_branch = setup['cable_type'] == 'unbalanced_rca', setup['same_ac_outlet_branch']
    if setup['hum_2nd_harmonic_dbv'] - setup['hum_fundamental_dbv'] >= RIPPLE_EXCESS_DB - TOLERANCE:
        return RIPPLE
    if rca and not same_branch and setup['hum_fundamental_dbv'] >= STRONG_FUNDAMENTAL_DBV:
        return GROUND_LOOP
    if rca and same_branch and setup['cable_length_m'] >= LONG_CABLE_M and hum_spl_db > AUDIBLE_SPL_DB:
        return CABLE_EMI
    return QUIET if hum_spl_db <= QUIET_SPL_DB else NO_CAUSE


def _remediation(setup, cause, notches):
    """Physical and electrical fixes, those for the cause first, and the temporary notches last."""
    ripple = 2 * setup['mains_hz']
    fixes = {
        'star_ground': ('Star-ground the system: plug the DAC and the amplifier, with their three-prong plugs, into one '
                        'GFCI-protected branch, within its current rating.'),
        'balanced': 'Replace the RCA run with balanced TRS/XLR, which rejects 40-60 dB of common-mode hum (CMRR).',
        'isolate': ('Put a passive 1:1 audio isolation transformer or DI box in the signal line. It breaks the loop in '
                    'the audio cable, and every AC earth stays connected.'),
        'reroute': 'Route signal cables away from AC lines, and cross them at a right angle (perpendicular).',
        'shorten': 'Shorten the unbalanced run: keep it below 5 m, and put the DAC next to the amplifier.',
        'psu': (f'Have a qualified technician service the PSU filter capacitors and the rectifier: {ripple} Hz is '
                'full-wave ripple. The capacitors hold a dangerous charge even when unplugged.'),
    }
    if setup['cable_type'] != 'unbalanced_rca':
        del fixes['shorten']
        if setup['cable_type'] == 'balanced_trs_xlr':
            fixes['balanced'] = 'Keep the balanced TRS/XLR connection (40-60 dB CMRR), balanced at both ends.'
        else:
            fixes['isolate'] = 'Keep the passive 1:1 audio isolation transformer in the signal line.'
    if cause != RIPPLE:
        del fixes['psu']
    first = {RIPPLE: ('psu',), CABLE_EMI: ('balanced', 'shorten', 'reroute')}.get(cause, ())
    order = [name for name in first if name in fixes] + [name for name in fixes if name not in first]
    items = [{'kind': 'physical', 'id': name, 'action': fixes[name]} for name in order]
    if notches:
        items.append({'kind': 'temporary_dsp', 'id': 'temp_notch', 'action': (
            'Last, as a temporary diagnostic only: compare the hum with and without the cut-only DSP notches, then '
            'remove them. They do not repair anything, and they cannot reach hum that enters after the DAC.')})
    return [{'priority': index, **item} for index, item in enumerate(items, 1)]


def _notches(setup, hum_spl_db):
    if not setup['emit_temp_dsp_notch'] or hum_spl_db <= AUDIBLE_SPL_DB:
        return []
    return [{'type': 'Peaking', 'freq_hz': float(freq), 'gain_db': NOTCH_GAIN_DB, 'q': NOTCH_Q}
            for freq in harmonic_frequencies_hz(setup['mains_hz'])]


def analyze_hum(preset=None, **values):
    """The whole result as a plain dict. ``values`` replace those of the preset."""
    setup = _setup(preset, values)
    levels = _levels(setup)
    spl = levels['hum_spl_db']
    cause, notches = _root_cause(setup, spl), _notches(setup, spl)
    flags = ['AUDIBLE_MAINS_HUM_WARN' if spl > AUDIBLE_SPL_DB else 'HUM_FLOOR_QUIET']
    if cause in CAUSE_FLAGS:
        flags.append(CAUSE_FLAGS[cause])
    if notches:
        flags.append('TEMP_CUT_ONLY_NOTCH_APPLIED')
    flags.append('AC_SAFETY_GROUND_PRESERVED_VERIFIED')
    config = _config(setup, notches)
    lint = _assert_config_safe(config, setup['fb_hz'])
    return {
        'schema_version': SCHEMA_VERSION, 'ok': True, 'preset': preset, 'inputs': setup,
        'harmonic_frequencies_hz': harmonic_frequencies_hz(setup['mains_hz']), **levels,
        'root_cause': cause, 'flags': flags, 'remediation': _remediation(setup, cause, notches), 'notches': notches,
        'safety': {'ac_safety_earth': EARTH_RULE, 'notch_note': NOTCH_NOTE, 'cut_only': True,
                   'limiter_db': setup['limiter_db'], 'subsonic_hpf_hz': setup['subsonic_hpf_hz'],
                   'lint_verdict': lint['verdict'], 'lint_violations': len(lint['violations']),
                   'lint_warnings': len(lint['warnings'])},
        'camilladsp_config': config, 'camilladsp_yaml': _yaml(config)}


def list_presets():
    """Name, description and ``safe`` of every preset."""
    return [{'name': name, 'description': item['description'], 'safe': item['safe']} for name, item in PRESETS.items()]


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _config(setup, notches):
    """Stereo: subsonic high-pass, the notches if any, limiter."""
    if setup['enclosure_type'] == 'ported':             # 24 dB per octave, as the cone unloads below the tuning
        highpass = {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': setup['subsonic_hpf_hz'], 'order': 4}}
    else:
        highpass = {'type': 'Biquad', 'parameters': {'type': 'Highpass', 'freq': setup['subsonic_hpf_hz'], 'q': 0.7071}}
    filters = {'subsonic_highpass': highpass}
    for item in notches:
        filters[f"temp_notch_{item['freq_hz']:g}hz"] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': setup['limiter_db'], 'soft_clip': False}}
    return {
        'title': 'Mains hum diagnostic, cut-only',
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def _assert_config_safe(config, port_tuning_hz=None):
    """The linter result. Refuses a boost, a wide notch, a wrong order, an unsafe limiter and any linter finding."""
    try:
        filters = config['filters']
        first, *middle, last = [filters[name] for name in config['pipeline'][0]['names']]
        ordered = (len(config['pipeline']) == 1 and len(filters) == len(middle) + 2 and 'mixers' not in config
                   and first['parameters']['type'] in ('Highpass', 'ButterworthHighpass')
                   and last['type'] == 'Limiter' and all(item['parameters']['type'] == 'Peaking' for item in middle))
        notches = [(_finite(item['parameters']['gain'], 'gain'), _finite(item['parameters']['q'], 'q'))
                   for item in middle]
        if ordered:
            _number(last['parameters']['clip_limit'], 'limiter_db')
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as error:
        if isinstance(error, GroundLoopHumError):
            raise
        raise GroundLoopHumError('config: is not a configuration of build_camilladsp_config') from None
    if not ordered:
        raise GroundLoopHumSafetyError('config: must be a high-pass, only notches, and the limiter last')
    for gain, q in notches:
        if gain > 0:
            raise GroundLoopHumSafetyError('config: a boost is refused')
        if not NOTCH_Q_LIMITS[0] <= q <= NOTCH_Q_LIMITS[1]:
            raise GroundLoopHumSafetyError('config: the Q of a notch must be from 10 to 20')
    options = {} if port_tuning_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': port_tuning_hz}
    try:
        lint = lint_dsp_config(config, **options)
    except DspLinterError as error:
        raise GroundLoopHumSafetyError(f'config: {error}') from None
    if lint['violations'] or lint['warnings']:
        raise GroundLoopHumSafetyError('config: ' + ' '.join(lint['violations'] + lint['warnings']))
    return lint


def build_camilladsp_config(preset=None, **values):
    """A CamillaDSP 4.1 configuration as a dict, without any finding of ``dsp_linter``. The devices are placeholders."""
    return analyze_hum(preset, **values)['camilladsp_config']


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent):
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_yaml_scalar(item)}'


def _yaml(config):
    return PROPOSAL_NOTE + '\n' + '\n'.join(_yaml_lines(config, 0)) + '\n'


def render_yaml(config, port_tuning_hz=None):
    """The YAML text of a configuration of ``build_camilladsp_config``. One that was made unsafe is refused."""
    _assert_config_safe(config, port_tuning_hz)
    return _yaml(config)


# ---- command line --------------------------------------------------------------------------------
_OPTIONS = {                                # option: input
    '--cable-length': 'cable_length_m', '--hum-fundamental': 'hum_fundamental_dbv',
    '--hum-2nd': 'hum_2nd_harmonic_dbv', '--hum-3rd': 'hum_3rd_harmonic_dbv', '--amp-gain': 'amp_voltage_gain_db',
    '--speaker-z': 'speaker_z_ohm', '--sensitivity': 'speaker_sensitivity_db_1w1m',
    '--distance': 'listening_distance_m', '--limiter': 'limiter_db', '--fb': 'fb_hz',
    '--subsonic-hpf': 'subsonic_hpf_hz'}


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.ground_loop_hum_engine', allow_abbrev=False, argument_default=argparse.SUPPRESS,
        description='Find the cause of 50/60 Hz hum and list the safe fixes. Without inputs: every safe preset.',
        epilog='Exit status: 0 for a result, 2 for a refusal or invalid values.')
    parser.add_argument('--preset', metavar='NAME', help='start from a preset; the other inputs replace its values')
    parser.add_argument('--list-presets', action='store_true')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP YAML of one setup')
    parser.add_argument('--mains-hz', dest='mains_hz', type=float, metavar='HZ', help='50 or 60')
    parser.add_argument('--cable-type', dest='cable_type', metavar='TYPE', help=', '.join(CABLE_TYPES))
    branch = parser.add_mutually_exclusive_group()
    branch.add_argument('--same-branch', dest='same_ac_outlet_branch', action='store_true')
    branch.add_argument('--separate-branches', dest='same_ac_outlet_branch', action='store_false')
    for option, name in _OPTIONS.items():
        low, high, unit = LIMITS[name]
        parser.add_argument(option, dest=name, type=float, metavar='N', help=f'{low:g} to {high:g} {unit}')
    parser.add_argument('--enclosure', dest='enclosure_type', metavar='TYPE', help=', '.join(ENCLOSURE_TYPES))
    parser.add_argument('--temp-notch', dest='emit_temp_dsp_notch', action='store_true',
                        help='add temporary diagnostic notches if the hum is audible')
    parser.add_argument('--allow-ground-lift-cheater-plug', dest='allow_ground_lift_cheater_plug',
                        action='store_true', help='always refused')
    parser.add_argument('--allow-positive-eq-boost', dest='allow_positive_eq_boost', action='store_true',
                        help='always refused')
    return parser


def _text(result):
    setup = result['inputs']
    branch = 'same branch' if setup['same_ac_outlet_branch'] else 'separate branches'
    first, second, third = result['harmonic_frequencies_hz']
    lines = [
        f"Setup:      {result['preset'] or 'custom'}: {setup['cable_type']}, {setup['cable_length_m']:g} m, {branch}",
        f"Hum input:  {first} Hz {setup['hum_fundamental_dbv']:g} dBV, {second} Hz {setup['hum_2nd_harmonic_dbv']:g} dBV, "
        f"{third} Hz {setup['hum_3rd_harmonic_dbv']:g} dBV; total {result['v_hum_in'] * 1000:.4f} mV",
        f"Hum level:  {result['hum_spl_db']:.1f} dB SPL at {setup['listening_distance_m']:g} m "
        f"({result['hum_spl_1m']:.1f} dB at 1 m)",
        f"Root cause: {result['root_cause']}",
        f"Flags:      {', '.join(result['flags'])}",
        'Fixes, in this order:']
    lines += [f"  {item['priority']}. {item['action']}" for item in result['remediation']]
    if result['notches']:
        lines.append('Notches:    ' + ', '.join(f"{item['freq_hz']:g} Hz {item['gain_db']:g} dB Q {item['q']:g}"
                                                for item in result['notches']))
        lines.append(f'Note:       {NOTCH_NOTE}')
    return '\n'.join([*lines, f'Safety:     {EARTH_RULE}'])


def _run(options):
    as_json, as_yaml = options.pop('json', False), options.pop('emit_yaml', False)
    if options.pop('list_presets', False):
        rows = list_presets()
        return json.dumps({'presets': rows}, indent=2) if as_json else '\n'.join(
            f"{row['name']:<40} {'safe' if row['safe'] else 'REFUSED':<8} {row['description']}" for row in rows)
    if options:
        result = analyze_hum(**options)
        if as_json:
            return json.dumps(result, indent=2, allow_nan=False)
        return result['camilladsp_yaml'].rstrip('\n') if as_yaml else _text(result)
    if as_yaml and not as_json:
        raise GroundLoopHumError('--emit-yaml: needs one setup, from --preset or the inputs')
    results = [analyze_hum(name) for name, item in PRESETS.items() if item['safe']]
    if as_json:
        return json.dumps({'schema_version': SCHEMA_VERSION, 'ok': True, 'results': results}, indent=2, allow_nan=False)
    return '\n\n'.join(map(_text, results))


def main(argv=None):
    """Run the command line and return the exit status: 0 for a result, 2 for a refusal or invalid values."""
    try:
        options = vars(_parser().parse_args(argv))
    except SystemExit as stop:              # --help or a wrong argument
        return stop.code or 0
    as_json = options.get('json', False)
    try:
        text = _run(options)
    except GroundLoopHumError as error:
        label = 'REFUSED' if error.code == 'unsafe' else 'error'
        print(f'{label}: {error}', file=sys.stderr)
        if as_json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': str(error)}}, indent=2))
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
