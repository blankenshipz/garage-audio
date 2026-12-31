"""Howl margin, calibration loopback guard and protective DSP for a garage with open microphones (stdlib).

``analyze(profile)`` judges one set-up: the PAG/NAG margin of a microphone and a loudspeaker, whether a measurement
microphone can loop into the playback during a sweep, the sweep and identify levels, and the requested notches.
``pag_nag``, ``notches``, ``compare``, ``dsp_config``, ``list_presets`` and ``thresholds`` are the other entry points.
Every profile goes through ``validate_profile``, so the Python API and the command line have the same limits.

The gain maths is not here: ``feedback_margin_advisor.audit_feedback_margin`` calculates PAG, NAG and the verdict, so
both modules give the same margin for the same layout. A stated rejection in dB is turned into the angle at which the
polar pattern has that ideal rejection, and then goes through the same maths.

Verdicts are ``pass``, ``warn`` and ``fail``; a set-up with nothing to judge is refused, not passed. Notches are cut-only and never count toward the margin. A frequency that
was calculated from the room is labelled ``predicted``; only one that the caller states is ``measured``. Only measured
and requested notches go into a configuration.

Read-only: no device or network is opened, nothing is played, written or applied. Only ``--input`` reads a file.

Every invalid value raises ``HowlGuardError``, a ``ValueError`` with a stable ``code`` and a message that starts with
the name of the parameter.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys

from . import feedback_margin_advisor as advisor
from . import listening_fatigue_hearing_engine as protective
from .dsp_linter import lint_dsp_config
from .room_acoustics import RoomAcousticsError, analyze_room_modes, analyze_sbir

SCHEMA_VERSION = 1
ENGINE = 'acoustic_feedback_howl_guard'
PASS, WARN, FAIL, SKIPPED = 'pass', 'warn', 'fail', 'skipped'
_RANK = {SKIPPED: 0, PASS: 0, WARN: 1, FAIL: 2}
EXIT_CODES = {PASS: 0, WARN: 1, FAIL: 2}

# The hard safety bounds are those of the other protective engine, so there is one source for them.
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = protective.LIMITER_MIN_DBFS, protective.LIMITER_MAX_DBFS
MAX_EQ_GAIN_DB, MAX_SHELF_Q = protective.MAX_EQ_GAIN_DB, protective.MAX_SHELF_Q
MAX_SWEEP_DBFS, MAX_IDENTIFY_DBFS = protective.MAX_SWEEP_DBFS, protective.MAX_IDENTIFY_DBFS
MIN_TWEETER_HPF_HZ, MAX_SUB_DELAY_MS = protective.MIN_TWEETER_HPF_HZ, protective.MAX_SUB_DELAY_MS
MAX_PLAY_CAP_MIN = protective.MAX_PLAYBACK_MIN
MIN_PORTED_SUBSONIC_HZ, PORTED_SUBSONIC_SHARE = 18.0, 0.7
DEFAULT_LIMITER_DBFS, DEFAULT_SEALED_SUBSONIC_HZ, DEFAULT_SUB_LPF_HZ = -6.0, 20.0, 80.0

NOTCH_Q_MIN, NOTCH_Q_MAX = 8.0, 16.0
NOTCH_MIN_GAIN_DB = advisor.NOTCH_LIMITS['gain_db'][0]
NOTCH_LOW_HZ, NOTCH_HIGH_HZ = advisor.NOTCH_LIMITS['freq_hz']
DEFAULT_NOTCH_Q, DEFAULT_NOTCH_GAIN_DB = advisor.DEFAULT_NOTCH_Q, advisor.DEFAULT_NOTCH_GAIN_DB
MAX_NOTCHES, MIN_NOTCH_RATIO = advisor.MAX_NOTCHES, advisor.MIN_NOTCH_RATIO

# The name here -> the name in feedback_margin_advisor.
PATTERNS = {'omnidirectional': 'omni', 'cardioid': 'cardioid', 'supercardioid': 'supercardioid',
            'hypercardioid': 'hypercardioid'}
MIC_MODELS = ('umik1', 'ecm8000', 'other')
LAYOUTS = protective.LAYOUTS
SAMPLE_RATES = protective.SAMPLE_RATES
PEQ_TYPES = protective.PEQ_TYPES
SUB_BOXES = ('sealed', 'ported')

# The smallest and the largest value of each number, both allowed, and the unit. A level or gain above a safety ceiling
# is inside these limits on purpose where it has to be judged and reported; it never reaches a configuration.
LIMITS = {
    **{name: advisor.LIMITS[name] for name in (
        'd0_m', 'd1_m', 'd2_m', 'ds_m', 'ead_m', 'dc_m', 'fsm_db', 'speaker_angle_deg', 'rejection_db')},
    'sweep_dbfs': (-120.0, 0.0, 'dBFS'), 'identify_dbfs': (-120.0, 0.0, 'dBFS'),
    'play_cap_min': (1.0, MAX_PLAY_CAP_MIN, 'min'),
    'room_l_m': (1.0, 30.0, 'm'), 'room_w_m': (1.0, 30.0, 'm'), 'room_h_m': (1.0, 10.0, 'm'),
    'front_wall_m': (0.05, 20.0, 'm'), 'side_wall_m': (0.05, 20.0, 'm'), 'floor_m': (0.05, 20.0, 'm'),
    'ceiling_m': (0.05, 20.0, 'm'),
    'freq_hz': (20.0, 20000.0, 'Hz'), 'level_db': (-200.0, 200.0, 'dB'),
    'notch_freq_hz': (NOTCH_LOW_HZ, NOTCH_HIGH_HZ, 'Hz'), 'notch_q': (NOTCH_Q_MIN, NOTCH_Q_MAX, ''),
    'notch_gain_db': (NOTCH_MIN_GAIN_DB, 24.0, 'dB'),
    'peq_gain_db': (-24.0, 24.0, 'dB'), 'peq_q': (0.1, 10.0, ''), 'shelf_q': (0.1, MAX_SHELF_Q, 'for a shelf'),
    'limiter_dbfs': (LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, 'dBFS'),
    'tweeter_hpf_hz': (MIN_TWEETER_HPF_HZ, 10000.0, 'Hz'), 'sub_delay_ms': (0.0, MAX_SUB_DELAY_MS, 'ms'),
    'sub_lpf_hz': (40.0, 200.0, 'Hz'), 'subsonic_hz': (10.0, 60.0, 'Hz'), 'port_fb_hz': (15.0, 80.0, 'Hz')}

MAX_NOM = advisor.MAX_NOM
MAX_PEAKS, MAX_PEQ, MAX_LABEL, MAX_REQUESTED = 32, 16, 80, MAX_NOTCHES

GEOMETRY = ('d0_m', 'd1_m', 'd2_m', 'ds_m')
_ROOM = ('room_l_m', 'room_w_m', 'room_h_m')
_WALLS = ('front_wall_m', 'side_wall_m', 'floor_m', 'ceiling_m')
_FLAGS = ('live_monitor', 'monitor_muted')
_PROFILE_NUMBERS = (*GEOMETRY, 'ead_m', 'dc_m', 'fsm_db', 'speaker_angle_deg', 'rejection_db', 'sweep_dbfs',
                    'identify_dbfs', 'play_cap_min', *_ROOM, *_WALLS)
_PROFILE_FIELDS = ('label', 'nom', 'polar_pattern', 'mic_model', *_FLAGS, *_PROFILE_NUMBERS, 'measured_peaks',
                   'notches', 'dsp')
_DSP_NUMBERS = ('limiter_dbfs', 'tweeter_hpf_hz', 'sub_lpf_hz', 'subsonic_hz', 'port_fb_hz', 'sub_delay_ms')
_DSP_FIELDS = ('layout', 'sample_rate_hz', 'sub_box', 'peq', *_DSP_NUMBERS)

SAFETY_NOTE = ('Read-only: nothing was changed or played. This is an estimate from stated values, not a sound check. '
               'Raise the gain slowly from zero, keep a hand on the mute and keep ears away from the loudspeakers.')
PHYSICAL_STEPS = (
    'Mute every microphone that is not in use, and mute its monitoring before a sweep or an identify signal.',
    'Move the microphone closer to the talker and keep it behind the loudspeaker line.',
    'Turn the microphone so that the loudspeaker is in its null, and aim the loudspeaker away from hard walls.',
    'Raise the gain slowly from zero and stop at the first ringing. A notch is no replacement for these steps.')

PRESETS = {
    'umik1-muted-sweep-safe': {
        'label': 'UMIK-1 measurement sweep with its monitoring muted', 'mic_model': 'umik1', 'live_monitor': True,
        'monitor_muted': True, 'sweep_dbfs': -18.0, 'room_l_m': 6.5, 'room_w_m': 5.5, 'room_h_m': 2.7,
        'front_wall_m': 0.6, 'side_wall_m': 0.9},
    'cardioid-shop-intercom-safe': {
        'label': 'Shop intercom into a close cardioid, speaker behind it', 'd0_m': 8.0, 'd1_m': 4.0, 'd2_m': 5.0,
        'ds_m': 0.05, 'polar_pattern': 'cardioid', 'speaker_angle_deg': 170.0, 'dc_m': 2.5},
    'supercardioid-workbench-pa': {
        'label': 'Workbench PA with a supercardioid at 8 cm', 'd0_m': 4.0, 'd1_m': 2.0, 'd2_m': 2.5, 'ds_m': 0.08,
        'polar_pattern': 'supercardioid', 'speaker_angle_deg': 125.0, 'dc_m': 1.8},
    'omni-mic-near-speaker-warn': {
        'label': 'Omni microphone close to the speaker', 'd0_m': 6.0, 'd1_m': 1.5, 'd2_m': 5.0, 'ds_m': 0.21,
        'polar_pattern': 'omnidirectional'},
    'multi-mic-nom-penalty-warn': {
        'label': 'Four open cardioids: the NOM penalty eats the margin', 'd0_m': 7.0, 'd1_m': 3.0, 'd2_m': 4.0,
        'ds_m': 0.5, 'nom': 4, 'polar_pattern': 'cardioid', 'speaker_angle_deg': 180.0, 'dc_m': 2.0},
    'live-monitor-loopback-fail': {
        'label': 'ECM8000 monitored into the playback during a sweep', 'mic_model': 'ecm8000', 'live_monitor': True,
        'monitor_muted': False, 'sweep_dbfs': -18.0},
    'sweep-over-minus12dbfs-fail': {
        'label': 'Sweep louder than the -12 dBFS ceiling', 'mic_model': 'umik1', 'live_monitor': False,
        'sweep_dbfs': -6.0},
    'unsafe-positive-notch-fail': {
        'label': 'A boost asked for as a notch', 'mic_model': 'other', 'live_monitor': False,
        'notches': [{'freq_hz': 2500.0, 'q': 12.0, 'gain_db': 3.0}]}}


class HowlGuardError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    """{'code', 'message'} of a HowlGuardError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def check_number(name, value, label=None):
    """The value as a finite float inside ``LIMITS[name]``; a bool, text, NaN or infinity is refused."""
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise HowlGuardError(f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _fields(value, label, allowed):
    if type(value) is not dict:
        raise HowlGuardError(f'{label}: must be an object')
    for key in value:
        if type(key) is not str or key not in allowed:
            raise HowlGuardError(f'{label}: unknown field {ascii(key)[:60]}', 'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _items(value, label, high):
    if type(value) not in (list, tuple) or len(value) > high:
        raise HowlGuardError(f'{label}: must be a list of at most {high} items')
    return value


def _choice(value, label, allowed):
    if type(value) is not type(allowed[0]) or value not in allowed:
        raise HowlGuardError(f"{label}: must be one of {', '.join(map(str, allowed))}")
    return value


def _required(value, name, path):
    if name not in value:
        raise HowlGuardError(f'{path}{name}: is required', 'missing_field')


def _conflict(name, other):
    raise HowlGuardError(f'{name}: cannot be given together with {other}', 'conflict')


def _peak(value, index):
    path = f'measured_peaks[{index}]'
    value = _fields(value, path, ('freq_hz', 'level_db'))
    _required(value, 'freq_hz', f'{path}.')
    return {'freq_hz': check_number('freq_hz', value['freq_hz'], f'{path}.freq_hz'),
            'level_db': check_number('level_db', value['level_db'], f'{path}.level_db')
            if 'level_db' in value else None}


def _notch(value, index):
    path = f'notches[{index}]'
    value = _fields(value, path, ('freq_hz', 'q', 'gain_db'))
    _required(value, 'freq_hz', f'{path}.')
    defaults = {'q': DEFAULT_NOTCH_Q, 'gain_db': DEFAULT_NOTCH_GAIN_DB, **value}
    return {name: check_number(f'notch_{name}', defaults[name], f'{path}.{name}')
            for name in ('freq_hz', 'q', 'gain_db')}


def _peq(value, index):
    path = f'dsp.peq[{index}]'
    value = _fields(value, path, ('type', 'freq_hz', 'q', 'gain_db'))
    for name in ('freq_hz', 'gain_db'):
        _required(value, name, f'{path}.')
    kind = _choice(value.get('type', 'Peaking'), f'{path}.type', PEQ_TYPES)
    peak = kind == 'Peaking'
    return {'type': kind, 'freq_hz': check_number('freq_hz', value['freq_hz'], f'{path}.freq_hz'),
            'q': check_number('peq_q' if peak else 'shelf_q', value.get('q', 1.0 if peak else 0.7), f'{path}.q'),
            'gain_db': check_number('peq_gain_db', value['gain_db'], f'{path}.gain_db')}


def _dsp(value):
    value = _fields(value, 'dsp', _DSP_FIELDS)
    layout = _choice(value.get('layout', 'stereo'), 'dsp.layout', LAYOUTS)
    for name in _DSP_NUMBERS:
        if name in value:
            check_number(name, value[name], f'dsp.{name}')
    for name, wanted in (('tweeter_hpf_hz', 'biamp'), ('sub_box', '2.1'), ('sub_lpf_hz', '2.1'),
                         ('subsonic_hz', '2.1'), ('port_fb_hz', '2.1'), ('sub_delay_ms', '2.1')):
        if name in value and layout != wanted:
            raise HowlGuardError(f'dsp.{name}: is only for layout {wanted}', 'conflict')
    result = {'layout': layout,
              'sample_rate_hz': _choice(value.get('sample_rate_hz', 48000), 'dsp.sample_rate_hz', SAMPLE_RATES),
              'limiter_dbfs': check_number('limiter_dbfs', value.get('limiter_dbfs', DEFAULT_LIMITER_DBFS),
                                           'dsp.limiter_dbfs'),
              'peq': [_peq(item, index) for index, item in enumerate(_items(value.get('peq', []), 'dsp.peq', MAX_PEQ))],
              **dict.fromkeys(('tweeter_hpf_hz', 'sub_box', 'sub_lpf_hz', 'subsonic_hz', 'port_fb_hz',
                               'sub_delay_ms'))}
    if layout == 'biamp':
        _required(value, 'tweeter_hpf_hz', 'dsp.')         # the crossover of this tweeter is never guessed
        result['tweeter_hpf_hz'] = float(value['tweeter_hpf_hz'])
    if layout == '2.1':
        _required(value, 'sub_box', 'dsp.')                # a ported box unstated as such would be unprotected
        box = result['sub_box'] = _choice(value['sub_box'], 'dsp.sub_box', SUB_BOXES)
        lowpass = result['sub_lpf_hz'] = float(value.get('sub_lpf_hz', DEFAULT_SUB_LPF_HZ))
        result['sub_delay_ms'] = float(value.get('sub_delay_ms', 0.0)) + 0.0
        if box == 'ported':
            _required(value, 'port_fb_hz', 'dsp.')
            tuning = result['port_fb_hz'] = float(value['port_fb_hz'])
            floor = max(MIN_PORTED_SUBSONIC_HZ, PORTED_SUBSONIC_SHARE * tuning)
            corner = float(value.get('subsonic_hz', math.ceil(round(floor * 10, 6)) / 10))
            if corner < floor - 1e-9:
                raise HowlGuardError(f'dsp.subsonic_hz: a box ported to {tuning:g} Hz needs {floor:.10g} Hz or more')
        else:
            if 'port_fb_hz' in value:
                _conflict('dsp.port_fb_hz', 'sub_box sealed')
            corner = float(value.get('subsonic_hz', DEFAULT_SEALED_SUBSONIC_HZ))
        if corner >= lowpass:
            raise HowlGuardError(f'dsp.subsonic_hz: must be below the sub low-pass of {lowpass:g} Hz')
        result['subsonic_hz'] = corner
    return result


def validate_profile(profile):
    """The profile with every value checked and every default filled in."""
    value = _fields(profile, 'profile', _PROFILE_FIELDS)
    result = {name: check_number(name, value[name]) if name in value else None for name in _PROFILE_NUMBERS}
    label = value.get('label', 'set-up')
    if type(label) is not str or not 1 <= len(label) <= MAX_LABEL or not label.isprintable():
        raise HowlGuardError(f'label: must be 1 to {MAX_LABEL} printable characters')
    nom = value.get('nom', 1)
    if type(nom) is not int or not 1 <= nom <= MAX_NOM:
        raise HowlGuardError(f'nom: must be a whole number from 1 to {MAX_NOM}')
    for name in _FLAGS:
        if name in value and type(value[name]) is not bool:
            raise HowlGuardError(f'{name}: must be true or false')
        result[name] = value.get(name)
    pattern = _choice(value.get('polar_pattern', 'omnidirectional'), 'polar_pattern', tuple(PATTERNS))
    given = [name for name in GEOMETRY if result[name] is not None]
    if given and len(given) < len(GEOMETRY):
        _required({}, next(name for name in GEOMETRY if name not in given), '')
    if result['speaker_angle_deg'] is not None and result['rejection_db'] is not None:
        _conflict('rejection_db', 'speaker_angle_deg')
    if result['rejection_db'] and pattern == 'omnidirectional':
        raise HowlGuardError('rejection_db: an omnidirectional microphone rejects nothing, so it must be 0')
    stated = [name for name in _ROOM if result[name] is not None]
    if stated and len(stated) < len(_ROOM):
        _required({}, next(name for name in _ROOM if name not in stated), '')
    if result['front_wall_m'] is None and any(result[name] is not None for name in _WALLS):
        _required({}, 'front_wall_m', '')
    requested = [_notch(item, index) for index, item in
                 enumerate(_items(value.get('notches', []), 'notches', MAX_REQUESTED))]
    ordered = sorted(item['freq_hz'] for item in requested)
    if any(high < low * MIN_NOTCH_RATIO for low, high in zip(ordered, ordered[1:])):
        raise HowlGuardError('notches: two notches are less than 5 % apart and would add up to a deeper one',
                             'unsafe_filter')
    dsp = value.get('dsp')
    return {**result, 'label': label, 'nom': nom, 'polar_pattern': pattern,
            'mic_model': _choice(value.get('mic_model', 'other'), 'mic_model', MIC_MODELS),
            'ead_m': advisor.DEFAULT_EAD_M if result['ead_m'] is None else result['ead_m'],
            'fsm_db': advisor.DEFAULT_FSM_DB if result['fsm_db'] is None else result['fsm_db'],
            'measured_peaks': [_peak(item, index) for index, item in
                               enumerate(_items(value.get('measured_peaks', []), 'measured_peaks', MAX_PEAKS))],
            'notches': requested, 'dsp': None if dsp is None else _dsp(dsp)}


# ---- judgement -----------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _head(action, label):
    return {'schema_version': SCHEMA_VERSION, 'engine': ENGINE, 'action': action, 'read_only': True, 'label': label}


def _worst(statuses):
    """The worst verdict; a skipped check does not count."""
    return max((status for status in statuses if status != SKIPPED), key=_RANK.__getitem__, default=PASS)


def _item(status, message):
    return {'status': status, 'message': message}


def _angle(setup):
    """The stated angle, or the one at which the ideal pattern has the stated rejection, else the front."""
    if setup['speaker_angle_deg'] is not None:
        return setup['speaker_angle_deg']
    rejection = setup['rejection_db']
    if not rejection:
        return advisor.DEFAULT_ANGLE_DEG
    omni = advisor.PATTERNS[PATTERNS[setup['polar_pattern']]]
    cosine = (10 ** (-rejection / 20) - omni) / (1 - omni)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _gain(setup):
    """The PAG/NAG report of feedback_margin_advisor, or None without distances."""
    if setup['d0_m'] is None:
        return None
    found = advisor.audit_feedback_margin(
        **{name: setup[name] for name in (*GEOMETRY, 'ead_m', 'fsm_db', 'nom', 'dc_m')},
        polar_pattern=PATTERNS[setup['polar_pattern']], speaker_angle_deg=_angle(setup))
    budget = found.judged
    return {'pag_db': _tidy(budget.pag_db), 'nag_db': _tidy(budget.nag_db), 'margin_db': _tidy(budget.headroom_db),
            'actual_fsm_db': _tidy(budget.actual_fsm_db), 'fsm_db': setup['fsm_db'],
            'nom_penalty_db': _tidy(-budget.nom_loss_db),
            'polar_rejection_db': _tidy(budget.effective_polar_rejection_db),
            'judged_on': 'free_field' if setup['dc_m'] is None else 'reverberant',
            'verdict': budget.verdict.lower(), 'options': [item.message for item in found.options]}


def _margin_check(gain):
    if gain is None:
        return _item(SKIPPED, 'No distances are given, so PAG and NAG are not judged.')
    text = (f"PAG {gain['pag_db']:.1f} dB, NAG {gain['nag_db']:.1f} dB, margin {gain['margin_db']:+.1f} dB; actual "
            f"stability margin {gain['actual_fsm_db']:.1f} dB of {gain['fsm_db']:g} dB wanted.")
    return _item(gain['verdict'], text)


def _loopback_check(setup):
    live, muted, sweeping = setup['live_monitor'], setup['monitor_muted'], (
        setup['sweep_dbfs'] is not None or setup['identify_dbfs'] is not None)
    if live and not muted:
        name = '' if setup['mic_model'] == 'other' else f"{setup['mic_model']} "
        return _item(FAIL, f'The {name}microphone is monitored into the playback and not muted: a sweep or identify '
                     'signal can loop and howl. Mute its monitoring first.')
    if live is None and muted is False:
        return _item(FAIL, 'monitor_muted is false and live_monitor is not stated, so the microphone is taken to be '
                     'monitored into the playback. Mute its monitoring, or state that it is not live monitored.')
    if live:
        return _item(PASS, 'The microphone is monitored into the playback, and that is muted.')
    if live is False:
        return _item(PASS, 'The microphone does not reach the playback.')
    if sweeping:
        return _item(WARN, 'State whether the microphone is monitored into the playback before a sweep.')
    return _item(SKIPPED, 'Nothing is said about monitoring.')


def _level_check(setup, name, ceiling):
    level = setup[name]
    if level is None:
        return _item(SKIPPED, f'No {name} is given.')
    if level > ceiling:
        return _item(FAIL, f'{name} {level:.10g} dBFS is above the ceiling of {ceiling:g} dBFS. Lower it.')
    return _item(PASS, f'{name} {level:.10g} dBFS is at or below {ceiling:g} dBFS.')


def _boosts(setup):
    """The names of the requested filters that boost."""
    peq = () if setup['dsp'] is None else setup['dsp']['peq']
    return [*(f'notches[{index}]' for index, item in enumerate(setup['notches']) if item['gain_db'] > MAX_EQ_GAIN_DB),
            *(f'dsp.peq[{index}]' for index, item in enumerate(peq) if item['gain_db'] > MAX_EQ_GAIN_DB)]


def _safety_checks(setup):
    boosts = _boosts(setup)
    return {'loopback': _loopback_check(setup),
            'sweep_level': _level_check(setup, 'sweep_dbfs', MAX_SWEEP_DBFS),
            'identify_level': _level_check(setup, 'identify_dbfs', MAX_IDENTIFY_DBFS),
            'cut_only': _item(FAIL, f"{', '.join(boosts)}: a gain above 0 dB is refused. EQ here only cuts.")
            if boosts else _item(PASS, 'No requested filter boosts.')}


_REFUSAL_CODES = {'loopback': 'live_loopback', 'sweep_level': 'level_ceiling', 'identify_level': 'level_ceiling',
                  'cut_only': 'unsafe_filter'}


# ---- ringing -------------------------------------------------------------------------------------
def _predicted(setup):
    """Frequencies that may ring, from the stated room: first reflections, then axial modes."""
    found = []
    try:
        if setup['front_wall_m'] is not None:
            for item in analyze_sbir(*(setup[name] for name in _WALLS))['boundaries']:
                found.append({'freq_hz': item['reinforcement_hz'], 'origin': f"{item['boundary']} reflection"})
        if setup['room_l_m'] is not None:
            report = analyze_room_modes(*(setup[name] for name in _ROOM))
            found += [{'freq_hz': mode['frequency_hz'], 'origin': f"axial mode {mode['label']}"}
                      for mode in report['modes'] if mode['kind'] == 'axial']
    except RoomAcousticsError as error:     # the limits above are inside those of room_acoustics
        raise HowlGuardError(f'room: {error}') from None
    # Those that a notch can reach come first; the order within them says nothing about which one rings.
    return sorted(found, key=lambda item: not NOTCH_LOW_HZ <= item['freq_hz'] <= NOTCH_HIGH_HZ)


def _apart(freq, others):
    return all(max(freq, other) >= min(freq, other) * MIN_NOTCH_RATIO for other in others)


def _candidates(setup):
    """At most MAX_NOTCHES frequencies, measured ones first, the strongest of those first."""
    measured = sorted(setup['measured_peaks'],
                      key=lambda item: (item['level_db'] is None, -(item['level_db'] or 0.0), item['freq_hz']))
    rows = [{'freq_hz': item['freq_hz'], 'source': 'measured',
             'origin': 'stated peak' if item['level_db'] is None else f"stated peak at {item['level_db']:g} dB"}
            for item in measured]
    rows += [{**item, 'source': 'predicted'} for item in _predicted(setup)]
    chosen = []
    for row in rows:
        if len(chosen) < MAX_NOTCHES and _apart(row['freq_hz'], [item['freq_hz'] for item in chosen]):
            chosen.append(row)
    return chosen


def _recommended(setup, candidates):
    """Cut-only notches: the requested cuts, then the candidates that are apart from them."""
    chosen = [{**item, 'source': 'requested'} for item in setup['notches'] if item['gain_db'] <= MAX_EQ_GAIN_DB]
    # A refused boost gets no cut in its place: that would be a silent change of what was asked.
    taken = [item['freq_hz'] for item in setup['notches']]
    for row in candidates:
        freq = row['freq_hz']
        if len(chosen) < MAX_NOTCHES and NOTCH_LOW_HZ <= freq <= NOTCH_HIGH_HZ and _apart(freq, taken):
            chosen.append({'freq_hz': freq, 'q': DEFAULT_NOTCH_Q, 'gain_db': DEFAULT_NOTCH_GAIN_DB,
                           'source': row['source']})
            taken.append(freq)
    return chosen


def _ringing(setup):
    candidates = _candidates(setup)
    steps = list(PHYSICAL_STEPS)
    if any(not NOTCH_LOW_HZ <= row['freq_hz'] <= NOTCH_HIGH_HZ for row in candidates):
        steps.append(f'Below {NOTCH_LOW_HZ:g} Hz use the microphone high-pass and move the microphone, not a notch.')
    if any(row['source'] == 'predicted' for row in candidates):
        steps.append('A predicted frequency is a calculation, not a measurement: confirm it before you cut it.')
    return {'candidates': candidates, 'recommended_notches': _recommended(setup, candidates), 'physical_steps': steps}


# ---- reports -------------------------------------------------------------------------------------
def _judged(setup, checks):
    """Whether a verdict says anything: a check ran, or there is a requested filter for cut_only to judge."""
    return (any(item['status'] != SKIPPED for name, item in checks.items() if name != 'cut_only')
            or bool(setup['notches'] or (setup['dsp'] and setup['dsp']['peq'])))


_SAFETY_INPUTS = ('live_monitor (or monitor_muted false), or sweep_dbfs or identify_dbfs, or a requested notch or '
                  'dsp.peq cut')


def _nothing_to_judge(inputs):
    raise HowlGuardError(f'profile: nothing to judge. Give {inputs}.', 'nothing_to_judge')


def _analyze(setup):
    gain = _gain(setup)
    checks = {'gain_margin': _margin_check(gain), **_safety_checks(setup)}
    verdict = _worst([item['status'] for item in checks.values()]) if _judged(setup, checks) else SKIPPED
    return {**_head('analyze', setup['label']), 'verdict': verdict,
            'checks': checks, 'gain': gain, **_ringing(setup), 'note': SAFETY_NOTE}


def analyze(profile):
    """Every check of one set-up, with its margin, candidate frequencies and notches."""
    report = _analyze(validate_profile(profile))
    if report['verdict'] == SKIPPED:
        _nothing_to_judge(f'd0_m, d1_m, d2_m and ds_m, or {_SAFETY_INPUTS}')
    return report


def pag_nag(profile):
    """PAG, NAG, the margin and the open-loop howl verdict. The distances are required."""
    setup = validate_profile(profile)
    for name in GEOMETRY:
        if setup[name] is None:
            raise HowlGuardError(f'{name}: is required', 'missing_field')
    gain = _gain(setup)
    return {**_head('pag-nag', setup['label']), 'verdict': gain['verdict'], 'gain': gain, 'note': SAFETY_NOTE}


def notches(profile):
    """The safety checks, the candidate ringing frequencies, cut-only notches and physical steps."""
    setup = validate_profile(profile)
    checks = _safety_checks(setup)
    ringing = _ringing(setup)
    if not (_judged(setup, checks) or ringing['candidates']):
        _nothing_to_judge(f'{_SAFETY_INPUTS}, or measured_peaks, front_wall_m or the room sizes')
    return {**_head('notches', setup['label']), 'verdict': _worst([item['status'] for item in checks.values()]),
            'checks': checks, **ringing, 'note': SAFETY_NOTE}


def compare(before, after):
    """Two set-ups next to each other. The verdict is that of ``after``."""
    reports = []
    for side, profile in (('before', before), ('after', after)):
        try:
            reports.append(analyze(profile))
        except HowlGuardError as error:
            raise HowlGuardError(f'{side}: {error.message}', error.code) from None
    old, new = reports
    rows = {}
    for name in ('pag_db', 'nag_db', 'margin_db', 'nom_penalty_db', 'polar_rejection_db'):
        one, two = (None if report['gain'] is None else report['gain'][name] for report in (old, new))
        rows[name] = {'before': one, 'after': two,
                      'change': None if one is None or two is None else _tidy(two - one)}
    change = rows['margin_db']['change']
    keys = [_RANK[report['verdict']] for report in (old, new)]
    if keys[0] != keys[1]:
        result = 'safer' if keys[1] < keys[0] else 'riskier'
    else:
        result = 'same' if not change else 'safer' if change > 0 else 'riskier'
    return {**_head('compare', f"{old['label']} -> {new['label']}"), 'verdict': new['verdict'],
            'before': {'label': old['label'], 'verdict': old['verdict']},
            'after': {'label': new['label'], 'verdict': new['verdict']}, 'result': result, 'metrics': rows,
            'note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def assert_cut_only(filters):
    """Give back CamillaDSP ``filters``, or refuse a gain above 0 dB, a steep shelf or an unsafe limiter."""
    if type(filters) is not dict:
        raise HowlGuardError('filters: must be an object', 'unsafe_filter')
    for name, item in filters.items():
        kind, values = (item.get('type'), item.get('parameters')) if type(item) is dict else (None, None)
        if type(values) is not dict:
            raise HowlGuardError(f'filters[{name}]: needs a type and parameters', 'unsafe_filter')
        if 'gain' in values:
            gain = values['gain']
            if type(gain) not in (int, float) or not -math.inf < gain <= MAX_EQ_GAIN_DB:
                raise HowlGuardError(f'filters[{name}]: gain must be 0 dB or less', 'unsafe_filter')
        if values.get('type') in ('Lowshelf', 'Highshelf'):
            q = values.get('q')
            if type(q) not in (int, float) or not 0 < q <= MAX_SHELF_Q:
                raise HowlGuardError(f'filters[{name}]: a shelf needs q of {MAX_SHELF_Q} or less', 'unsafe_filter')
        if kind == 'Limiter':
            limit = values.get('clip_limit')
            if type(limit) not in (int, float) or not LIMITER_MIN_DBFS <= limit <= LIMITER_MAX_DBFS:
                raise HowlGuardError(f'filters[{name}]: clip_limit is outside {LIMITER_MIN_DBFS:g} to '
                                     f'{LIMITER_MAX_DBFS:g} dBFS', 'unsafe_filter')
    return filters


def _build(dsp, cuts):
    """(configuration, options for the linter). The two capture channels are the program, never a microphone."""
    layout = dsp['layout']
    outputs = {'stereo': ['left', 'right'], '2.1': ['main_left', 'main_right', 'sub'],
               'biamp': ['tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right']}[layout]
    filters = {}
    for index, item in enumerate(cuts, 1):
        filters[f'notch_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    for index, item in enumerate(dsp['peq'], 1):
        filters[f'peq_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    first = list(filters)
    config = {'devices': {
        'samplerate': dsp['sample_rate_hz'], 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PROGRAM_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': len(outputs), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                     'format': 'S32_LE'}}, 'filters': filters}
    pipeline = [{'type': 'Filter', 'channels': [0, 1], 'names': first}] if first else []
    options = {'speaker_mode': layout}
    if layout == 'stereo':
        chains = [([0, 1], [])]
    else:
        if layout == '2.1':
            sources = [[(0, 0.0)], [(1, 0.0)], [(0, -6.03), (1, -6.03)]]    # L + R stays below 0 dB
            filters['main_highpass'] = _combo('LinkwitzRileyHighpass', dsp['sub_lpf_hz'])
            filters['sub_subsonic'] = _combo('ButterworthHighpass', dsp['subsonic_hz'])
            filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', dsp['sub_lpf_hz'])
            filters['sub_delay'] = {'type': 'Delay', 'parameters': {'delay': dsp['sub_delay_ms'], 'unit': 'ms'}}
            chains = [([0, 1], ['main_highpass']), ([2], ['sub_subsonic', 'sub_lowpass', 'sub_delay'])]
            if dsp['sub_box'] == 'ported':
                options.update(ported_sub_channels=[2], port_tuning_hz=dsp['port_fb_hz'])
        else:
            sources = [[(0, 0.0)], [(1, 0.0)], [(0, 0.0)], [(1, 0.0)]]
            filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', dsp['tweeter_hpf_hz'])
            filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', dsp['tweeter_hpf_hz'])
            chains = [([0, 1], ['tweeter_highpass']), ([2, 3], ['woofer_lowpass'])]
            options['tweeter_channels'] = [0, 1]
        config['mixers'] = {'outputs': {
            'channels': {'in': 2, 'out': len(outputs)}, 'labels': outputs,
            'mapping': [{'dest': index, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in source]}
                        for index, source in enumerate(sources)]}}
        pipeline.append({'type': 'Mixer', 'name': 'outputs'})
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': dsp['limiter_dbfs'],
                                                                   'soft_clip': True}}
    pipeline += [{'type': 'Filter', 'channels': channels, 'names': [*names, 'output_limiter']}
                 for channels, names in chains]
    config['pipeline'] = pipeline
    assert_cut_only(filters)
    return config, options


def dsp_config(profile):
    """A linted, cut-only CamillaDSP configuration as a dict and as YAML. Nothing is applied.

    A live loopback, a level above its ceiling or a boost is refused. A weak gain margin is not: the configuration only
    protects, and ``scenario_verdict`` says what the set-up is worth, as does a YAML comment when it is warn or fail. It
    is ``skipped`` when there is nothing to judge.
    """
    setup = validate_profile(profile)
    for name, item in _safety_checks(setup).items():
        if item['status'] == FAIL:
            raise HowlGuardError(f"{name}: {item['message']}", _REFUSAL_CODES[name])
    dsp = setup['dsp'] or _dsp({})
    report = _analyze(setup)
    cuts = [item for item in report['recommended_notches'] if item['source'] != 'predicted']
    config, options = _build(dsp, cuts)
    lint = lint_dsp_config(config, **options)
    if lint['verdict'] != PASS or lint['warnings']:
        raise HowlGuardError('dsp: the linter refuses this configuration: '
                             + ' '.join([*lint['violations'], *lint['warnings']])[:400], 'lint_failed')
    play_cap = MAX_PLAY_CAP_MIN if setup['play_cap_min'] is None else setup['play_cap_min']
    scenario = report['verdict']
    weak = ''
    if scenario in (WARN, FAIL):
        names = ', '.join(name for name, item in report['checks'].items() if item['status'] == scenario)
        weak = (f'# Scenario verdict: {scenario} ({names}).\n'
                '# This configuration only protects; it does not prevent howl. Run analyze on the same set-up.\n')
    text = (f'# Made by garage_audio.{ENGINE}. It was not applied.\n'
            '# Replace both device names. The capture device is the program source, never a measurement microphone.\n'
            '# Keep every gain at 0 dB or below and the limiter last. Start with the amplifiers turned down.\n'
            f'# Stop playback after {play_cap:.10g} min at the latest; CamillaDSP does not enforce this.\n'
            f'{weak}---\n' + protective.to_yaml(config) + '\n')
    return {**_head('dsp-config', setup['label']), 'verdict': PASS, 'scenario_verdict': report['verdict'],
            'layout': dsp['layout'], 'play_cap_min': play_cap, 'notches': cuts,
            'lint': {'verdict': lint['verdict'], 'warnings': len(lint['warnings']), 'options': options},
            'config': config, 'yaml': text, 'note': SAFETY_NOTE}


# ---- listings ------------------------------------------------------------------------------------
def get_preset(name):
    """A copy of the profile of a preset."""
    return copy.deepcopy(PRESETS[_choice(name, 'preset', tuple(PRESETS))])


def list_presets(name=None):
    """Names, labels and verdicts of the presets; with a name, that one with its profile."""
    rows = []
    for key in PRESETS if name is None else [name]:
        profile = get_preset(key)
        rows.append({'name': key, 'label': profile['label'], 'verdict': analyze(profile)['verdict'],
                     **({} if name is None else {'profile': profile})})
    return {**_head('presets', 'presets'), 'presets': rows}


def thresholds():
    """Every limit and threshold of the guard."""
    return {**_head('thresholds', 'thresholds'),
            'margin_db': {'fail_below_actual_fsm': advisor.FAIL_FSM_DB, 'default_wanted_fsm': advisor.DEFAULT_FSM_DB,
                          'max_counted_polar_rejection': advisor.REAL_REJECTION_LIMIT_DB},
            'safety': {'limiter_min_dbfs': LIMITER_MIN_DBFS, 'limiter_max_dbfs': LIMITER_MAX_DBFS,
                       'max_eq_gain_db': MAX_EQ_GAIN_DB, 'max_shelf_q': MAX_SHELF_Q,
                       'max_sweep_dbfs': MAX_SWEEP_DBFS, 'max_identify_dbfs': MAX_IDENTIFY_DBFS,
                       'min_tweeter_hpf_hz': MIN_TWEETER_HPF_HZ, 'max_sub_delay_ms': MAX_SUB_DELAY_MS,
                       'min_ported_subsonic_hz': MIN_PORTED_SUBSONIC_HZ,
                       'ported_subsonic_share_of_fb': PORTED_SUBSONIC_SHARE, 'max_play_cap_min': MAX_PLAY_CAP_MIN},
            'notch': {'min_q': NOTCH_Q_MIN, 'max_q': NOTCH_Q_MAX, 'min_gain_db': NOTCH_MIN_GAIN_DB,
                      'max_gain_db': MAX_EQ_GAIN_DB, 'min_freq_hz': NOTCH_LOW_HZ, 'max_freq_hz': NOTCH_HIGH_HZ,
                      'max_count': MAX_NOTCHES},
            'input': {name: {'min': low, 'max': high} for name, (low, high, _) in sorted(LIMITS.items())}}


# ---- command line --------------------------------------------------------------------------------
def read_input(path):
    """The JSON of a file, or of stdin for '-', with limits on size and depth and without duplicates or NaN."""
    try:
        return protective.read_input(path)
    except protective.FatigueEngineError as error:
        raise HowlGuardError(error.message, error.code) from None


def _notch_lines(report):
    lines = [f"  candidate {row['freq_hz']:.1f} Hz ({row['source']}: {row['origin']})" for row in report['candidates']]
    lines += [f"  notch {row['freq_hz']:.1f} Hz, Q {row['q']:g}, {row['gain_db']:g} dB ({row['source']})"
              for row in report['recommended_notches']]
    return [*lines, *(f'Step: {text}' for text in report['physical_steps'])]


def _check_lines(checks):
    return [f"  {item['status']:<8}{name:<15}{item['message']}" for name, item in checks.items()]


def _text(report):
    action = report['action']
    if action == 'dsp-config':
        return report['yaml'].rstrip('\n')
    if action == 'presets':
        lines = [f"{row['verdict']:<6}{row['name']:<30}{row['label']}" for row in report['presets']]
        lines += [json.dumps(row['profile'], indent=2, allow_nan=False) for row in report['presets']
                  if 'profile' in row]
        return '\n'.join(lines)
    if action == 'thresholds':
        lines = []
        for group in ('margin_db', 'safety', 'notch'):
            lines += [f'{group}:', *(f'  {name}: {value:g}' for name, value in report[group].items())]
        lines.append('input:')
        lines += [f"  {name}: {item['min']:g} to {item['max']:g}" for name, item in report['input'].items()]
        return '\n'.join(lines)
    lines = [f"{report['verdict']}: {report['label']}"]
    if action == 'compare':
        lines.append(f"Result: {report['result']} ({report['before']['verdict']} -> {report['after']['verdict']})")
        for name, row in report['metrics'].items():
            one, two = ('-' if row[key] is None else f'{row[key]:.2f}' for key in ('before', 'after'))
            change = '-' if row['change'] is None else f"{row['change']:+.2f}"
            lines.append(f'  {name:<20}{one:>8} -> {two:>8}  ({change})')
    elif action == 'pag-nag':
        gain = report['gain']
        lines += [f"  PAG {gain['pag_db']:.2f} dB, NAG {gain['nag_db']:.2f} dB, margin {gain['margin_db']:+.2f} dB "
                  f"({gain['judged_on']})",
                  f"  actual stability margin {gain['actual_fsm_db']:.2f} dB of {gain['fsm_db']:g} dB wanted, NOM "
                  f"penalty {gain['nom_penalty_db']:.2f} dB, polar rejection {gain['polar_rejection_db']:.2f} dB",
                  *(f'Option: {text}' for text in gain['options'])]
    else:
        lines += ['Checks:', *_check_lines(report['checks']), *_notch_lines(report)]
    return '\n'.join([*lines, report['note']])


def _silence(stream):
    """Send what is left in a broken stream to nowhere, so that the flush of the interpreter at its end is silent."""
    sink = os.open(os.devnull, os.O_WRONLY)
    os.dup2(sink, stream.fileno())
    os.close(sink)


def _complain(message):
    """One line on stderr. A closed or broken stderr changes neither stdout nor the exit code."""
    if sys.stderr is None:
        return
    try:
        print(f'error: {message}', file=sys.stderr, flush=True)
    except OSError:
        _silence(sys.stderr)


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
        print(text.encode(encoding, 'backslashreplace').decode(encoding), flush=True)
    except OSError as error:
        _silence(sys.stdout)
        if not isinstance(error, BrokenPipeError):
            raise HowlGuardError('output: cannot be written', 'output_failed') from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(' '.join(message.split()))
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _colon(text, names, form, fixed=()):
    """'a:b:c' as a dict of numbers, after ``fixed`` text parts."""
    parts = text.split(':')
    try:
        if not len(fixed) < len(parts) <= len(fixed) + len(names):
            raise ValueError
        return {**dict(zip(fixed, parts)), **dict(zip(names, map(float, parts[len(fixed):])))}
    except ValueError:
        raise argparse.ArgumentTypeError(f'must be {form}, not {ascii(text)}') from None


def _peak_option(text):
    return _colon(text, ('freq_hz', 'level_db'), 'FREQ or FREQ:LEVEL_DB')


def _notch_option(text):
    return _colon(text, ('freq_hz', 'q', 'gain_db'), 'FREQ, FREQ:Q or FREQ:Q:GAIN_DB')


def _peq_option(text):
    return _colon(text, ('freq_hz', 'q', 'gain_db'), 'TYPE:FREQ:Q:GAIN_DB', fixed=('type',))


def _flag(name):
    return '--' + name.replace('_', '-')


def _parser():
    parser = _Parser(prog=f'python3 -m garage_audio.{ENGINE}', allow_abbrev=False,
                     description='Howl margin, calibration loopback guard and cut-only DSP. Read-only.',
                     epilog='Exit codes: 0 pass, 1 warn, 2 fail or refused.')
    commands = parser.add_subparsers(dest='action', metavar='COMMAND', required=True)

    def add(name, text):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument('--json', action='store_true', help='print JSON')
        return command

    for name, text in (('analyze', 'Judge margin, loopback, levels and notches of one set-up.'),
                       ('pag-nag', 'Potential and needed acoustic gain and the howl verdict.'),
                       ('notches', 'Candidate ringing frequencies, cut-only notches and physical steps.'),
                       ('dsp-config', 'Print a protective, cut-only CamillaDSP configuration. Nothing is applied.')):
        command = add(name, text)
        base = command.add_mutually_exclusive_group()
        base.add_argument('--preset', metavar='NAME', help='a built-in set-up; see presets')
        base.add_argument('--input', metavar='FILE', help='a set-up as JSON, or - for stdin')
        for option in _PROFILE_NUMBERS:
            command.add_argument(_flag(option), type=float)
        command.add_argument('--nom', type=int, help='open microphones (default 1)')
        command.add_argument('--polar-pattern', help=', '.join(PATTERNS))
        command.add_argument('--mic-model', help=', '.join(MIC_MODELS))
        for option in _FLAGS:
            command.add_argument(_flag(option), action=argparse.BooleanOptionalAction)
        command.add_argument('--measured-peak', action='append', type=_peak_option, metavar='FREQ[:LEVEL_DB]',
                             dest='measured_peaks', help='a measured ringing peak, repeatable')
        command.add_argument('--notch', action='append', type=_notch_option, metavar='FREQ[:Q[:GAIN_DB]]',
                             dest='notches', help='a wanted cut, repeatable')
        if name == 'dsp-config':
            command.add_argument('--layout', help=f"{', '.join(LAYOUTS)} (default stereo)")
            command.add_argument('--sample-rate-hz', type=int, help='default 48000')
            command.add_argument('--sub-box', help=', '.join(SUB_BOXES))
            for option in _DSP_NUMBERS:
                command.add_argument(_flag(option), type=float)
            command.add_argument('--peq', action='append', type=_peq_option, metavar='TYPE:FREQ:Q:GAIN_DB',
                                 help='another EQ cut, repeatable')
    command = add('compare', 'Compare two set-ups. The exit code is that of the second one.')
    base = command.add_mutually_exclusive_group(required=True)
    base.add_argument('--preset', action='append', metavar='NAME', help='give it twice: before and after')
    base.add_argument('--input', metavar='FILE', help='JSON with before and after, or - for stdin')
    command = add('presets', 'List the built-in set-ups.')
    command.add_argument('--preset', metavar='NAME', help='one of them in full')
    add('thresholds', 'List every limit and threshold.')
    return parser


def _profile(options):
    """The profile of --preset or --input, with the other options on top."""
    given = {name: value for name, value in options.items() if value is not None}
    profile = {}
    if 'preset' in given:
        profile = get_preset(given.pop('preset'))
    elif 'input' in given:
        profile = read_input(given.pop('input'))
        if type(profile) is not dict:
            raise HowlGuardError('input: must be an object', 'invalid_input')
    elif not given:
        raise HowlGuardError('profile: give --preset, --input or the values of the set-up', 'missing_field')
    dsp = {name: given.pop(name) for name in _DSP_FIELDS if name in given}
    profile.update(given)
    if dsp:
        base = profile.get('dsp')
        profile['dsp'] = {**_fields({} if base is None else base, 'dsp', _DSP_FIELDS), **dsp}
    return profile


def _run(options):
    """The report of a command."""
    action = options.pop('action')
    if action == 'thresholds':
        return thresholds()
    if action == 'presets':
        return list_presets(options['preset'])
    if action == 'compare':
        if options['preset'] is not None:
            if len(options['preset']) != 2:
                raise HowlGuardError('preset: must be given twice, before and after')
            return compare(*map(get_preset, options['preset']))
        both = _fields(read_input(options['input']), 'input', ('before', 'after'))
        if len(both) != 2:
            raise HowlGuardError('input: needs before and after', 'missing_field')
        return compare(both['before'], both['after'])
    work = {'analyze': analyze, 'pag-nag': pag_nag, 'notches': notches, 'dsp-config': dsp_config}[action]
    return work(_profile(options))


def main(argv=None):
    """Run a command and print its report. 0 is pass, 1 warn, 2 fail or refused."""
    as_json = False
    try:
        options = vars(_parser().parse_args(argv))
        as_json = options.pop('json')
        report = _run(options)
        _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _text(report))
        return EXIT_CODES[report.get('verdict', PASS)] if report['action'] != 'presets' else 0
    except HowlGuardError as error:
        try:
            if as_json and error.code != 'output_failed':
                _emit(json.dumps({'error': error_payload(error)}, indent=2, allow_nan=False))
                return 2
        except HowlGuardError as second:
            error = second
        _complain(error.message)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(main())
