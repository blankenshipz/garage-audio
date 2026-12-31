"""Microphone gain-before-feedback, PAG/NAG and workshop PA feedback advisor for garages and rehearsal rooms (stdlib).

``audit_feedback_margin(...)`` judges one microphone and loudspeaker layout: whether the PA can be loud enough for the
farthest listener without howling. It takes the fields of ``FeedbackSetup`` and an optional ``preset``, and returns a
frozen ``FeedbackReport``; ``to_dict()`` is plain JSON. The parts are also there on their own: ``polar_response``,
``polar_rejection_db``, ``effective_rejection_db``, ``null_angle_deg``, ``random_energy_efficiency``, ``nom_loss_db``,
``room_volume_m3``, ``critical_distance_m``, ``effective_distance_m``, ``potential_acoustic_gain_db``,
``needed_acoustic_gain_db``, ``judge_margin``, ``assert_cut_only``, ``camilladsp_filters`` and ``list_presets``.

Every invalid value raises ``FeedbackMarginAdvisorError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

The four distances are required: D0 from the talker to the farthest listener, D1 from the loudspeaker to the
microphone, D2 from the loudspeaker to the farthest listener and Ds from the talker to the microphone. What is assumed
for a value that is not given is listed in ``not_judged``.

Gain, after Boner and Davis:

* PAG = 20 log10(D0) + 20 log10(D1) - 20 log10(Ds) - 20 log10(D2) - 10 log10(NOM) - FSM + polar rejection. This is the
  potential acoustic gain, with FSM as the wanted feedback stability margin and NOM as the number of open microphones.
* NAG = 20 log10(D0 / EAD) is the needed acoustic gain: it makes the farthest listener hear the talker as loud as at
  the equivalent acoustic distance EAD without a PA. For D0 <= EAD it is 0 dB or less, and no PA is needed.
* Headroom = PAG - NAG, and actual FSM = PAG at an FSM of 0 dB - NAG. So headroom = actual FSM - wanted FSM.
* Below 3 dB actual FSM fails, whatever margin is wanted. Otherwise the wanted FSM or more passes and less warns. So
  with a wanted FSM of 3 dB or less nothing warns.

Polar pattern, for the angle between the front of the microphone and the loudspeaker (180 degrees is behind it):

* Response = |A + B cos(angle)|, with A of 1 for ``omni``, 0.5 for ``cardioid``, 0.366 for ``supercardioid``, 0.25 for
  ``hypercardioid`` and 0 for ``figure8``, and B = 1 - A. The nulls are at 180, 125.3, 109.5 and 90 degrees.
* At most 12 dB of the ideal rejection count. Real nulls are narrow, differ with the frequency and fill up when a hand
  covers the grille, and feedback starts at the worst frequency.

Room, if the critical distance or volume and RT60 are given. The verdict then uses the corrected values:

* Dc = 0.057 * sqrt(Q * V / RT60), after Hopkins and Stryker, with V in m^3 and RT60 in s. Direct and reverberant sound
  of the loudspeaker are equally loud there.
* Every distance d, and the EAD, is replaced by d_eff = 1 / sqrt(1 / d^2 + 1 / Dc^2), which never exceeds Dc. So beyond
  Dc it no longer helps to move the loudspeaker away.
* The microphone rejects only the direct sound by its angle. Diffuse sound comes from all sides and is picked up with
  the random energy efficiency REE = A^2 + B^2 / 3. With the direct part p = Dc^2 / (Dc^2 + D1^2) the rejection is
  -10 log10(p * 10^(-rejection / 10) + (1 - p) * REE). Far beyond Dc, 12 dB of a cardioid shrink to 4.8 dB.
* The same holds for the talker: the microphone picks up their diffuse sound with the REE only. So PAG loses
  10 log10((1 / Ds^2 + 1 / Dc^2) / (1 / Ds^2 + REE / Dc^2)), which is next to nothing for a close microphone.
* A room can also raise the margin: if D2 is longer than D1, reverberation carries sound to the farthest listener. That
  is real level but costs clarity; ``speech_clarity_advisor`` judges that part.

Options: each one is calculated again with one value changed and all others kept, so gains do not simply add up:
half of Ds, one open microphone, the loudspeaker in the null, twice D1, and half the RT60. The last is only given for
D1 > Dc, and only if it helps. Printed margins are rounded down, so that one just below a limit does not look like it.

Filters, only ever a cut: a high-pass of 80 to 120 Hz against boom, at most 5 notches of Q 10 to 16 at frequencies that
the caller has found, and a limiter from -12.0 to -0.1 dBFS. No notch is made up here, and no filter counts toward the
margin.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are taken
as stated.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import os
import sys
from typing import Optional

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'd0_m': (0.05, 200.0, 'm'), 'd1_m': (0.05, 200.0, 'm'), 'd2_m': (0.05, 200.0, 'm'), 'ds_m': (0.005, 50.0, 'm'),
    'ead_m': (0.1, 50.0, 'm'), 'fsm_db': (0.0, 20.0, 'dB'), 'speaker_angle_deg': (0.0, 180.0, 'degrees'),
    'dc_m': (0.001, 1000.0, 'm'), 'room_volume_m3': (1.0, 100000.0, 'm^3'), 'room_l_m': (0.5, 200.0, 'm'),
    'room_w_m': (0.5, 200.0, 'm'), 'room_h_m': (0.5, 200.0, 'm'), 'rt60_s': (0.05, 20.0, 's'),
    'speaker_q': (0.1, 100.0, ''), 'hpf_hz': (80.0, 120.0, 'Hz'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'),
    'distance_m': (0.005, 200.0, 'm'), 'rejection_db': (0.0, 60.0, 'dB'), 'actual_fsm_db': (-300.0, 300.0, 'dB')}
MAX_NOM = 128

# A of the response |A + (1 - A) cos(angle)|.
PATTERNS = {'omni': 1.0, 'cardioid': 0.5, 'supercardioid': 0.366, 'hypercardioid': 0.25, 'figure8': 0.0}
DEFAULT_PATTERN, DEFAULT_ANGLE_DEG = 'omni', 0.0        # the cautious ones, without any rejection
IDEAL_REJECTION_LIMIT_DB = 60.0             # stands for the infinite rejection of an ideal null
REAL_REJECTION_LIMIT_DB = 12.0

# The same as in speech_clarity_advisor (tests/feedback_margin_advisor.py compares).
CRITICAL_DISTANCE_FACTOR = 0.057
SPEAKER_PRESETS = {'bookshelf_wide': 2.0, 'in_ceiling': 3.5, 'coaxial_monitor': 5.5, 'horn_pa': 12.0}
DEFAULT_SPEAKER = 'bookshelf_wide'

DEFAULT_EAD_M, DEFAULT_NOM, DEFAULT_FSM_DB = 1.2, 1, 6.0
FAIL_FSM_DB = 3.0                           # below it the PA rings or howls

# What an option may ask for.
MIN_PRACTICAL_DS_M, MAX_PRACTICAL_D1_M, MIN_PRACTICAL_RT60_S = 0.025, 30.0, 0.2
MAX_DC_FACTOR = 2.0                         # for a stated Dc: a quarter of the RT60, whatever that is
MIN_GAIN_DB = 0.05                          # a smaller gain would be printed as 0.0 dB

HPF_TYPES = {'butterworth': 'ButterworthHighpass', 'linkwitz_riley': 'LinkwitzRileyHighpass'}
HPF_ORDERS = (2, 4)
DEFAULT_HPF_HZ, DEFAULT_HPF_ORDER, DEFAULT_HPF_TYPE, DEFAULT_LIMITER_DBFS = 100.0, 4, 'butterworth', -6.0
NOTCH_LIMITS = {'freq_hz': (100.0, 12000.0), 'q': (10.0, 16.0), 'gain_db': (-12.0, 0.0)}
DEFAULT_NOTCH_Q, DEFAULT_NOTCH_GAIN_DB = 14.0, -6.0
MAX_NOTCHES, MANY_NOTCHES = 5, 3
MIN_NOTCH_RATIO = 1.05                      # closer notches add up to one that is deeper than allowed

PRESETS = {
    'close-cardioid-workshop-pa-pass': {
        'description': 'workshop announcements into a handheld cardioid at 5 cm, with the speaker behind it',
        'd0_m': 8.0, 'd1_m': 4.0, 'd2_m': 5.0, 'ds_m': 0.05, 'polar_pattern': 'cardioid', 'speaker_angle_deg': 170.0,
        'room_l_m': 9.0, 'room_w_m': 6.0, 'room_h_m': 3.0, 'rt60_s': 0.9, 'speaker': 'coaxial_monitor'},
    'podium-mic-live-garage-warn': {
        'description': 'two podium microphones at 50 cm in a live concrete garage, far beyond the critical distance',
        'd0_m': 7.0, 'd1_m': 4.0, 'd2_m': 4.0, 'ds_m': 0.50, 'nom': 2, 'polar_pattern': 'cardioid',
        'speaker_angle_deg': 120.0, 'room_volume_m3': 150.0, 'rt60_s': 2.0, 'speaker': 'bookshelf_wide'},
    'omni-mic-behind-speaker-fail': {
        'description': 'an omni microphone at 40 cm, one metre behind the PA speaker, without a null to use',
        'd0_m': 7.0, 'd1_m': 1.0, 'd2_m': 6.0, 'ds_m': 0.40, 'polar_pattern': 'omni', 'speaker_angle_deg': 0.0},
    'band-four-open-mics-warn': {
        'description': 'band rehearsal with four open cardioid microphones and the speakers at the side',
        'd0_m': 5.0, 'd1_m': 1.5, 'd2_m': 3.5, 'ds_m': 0.40, 'nom': 4, 'polar_pattern': 'cardioid',
        'speaker_angle_deg': 90.0, 'room_l_m': 7.0, 'room_w_m': 6.0, 'room_h_m': 2.7, 'rt60_s': 0.7,
        'speaker': 'coaxial_monitor'},
    'karaoke-close-to-speaker-fail': {
        'description': 'two karaoke singers who stand in front of the speaker and point the microphones at it',
        'd0_m': 4.0, 'd1_m': 0.5, 'd2_m': 4.0, 'ds_m': 0.20, 'nom': 2, 'polar_pattern': 'cardioid',
        'speaker_angle_deg': 30.0, 'room_volume_m3': 90.0, 'rt60_s': 0.6, 'speaker': 'coaxial_monitor'},
    'treated-rehearsal-supercardioid-pass': {
        'description': 'a treated rehearsal room with the monitor in the null of a supercardioid vocal microphone',
        'd0_m': 5.0, 'd1_m': 2.0, 'd2_m': 4.0, 'ds_m': 0.05, 'nom': 2, 'polar_pattern': 'supercardioid',
        'speaker_angle_deg': 125.0, 'room_volume_m3': 80.0, 'rt60_s': 0.35, 'speaker': 'coaxial_monitor'},
}

SEVERITIES = ('PASS', 'WARN', 'FAIL')
EQ_WARNINGS = (
    'Notches cannot replace geometry. Move the microphone and the loudspeaker first.',
    'Too many notches destroy the tone and the clarity of the voice: use at most 3 to 5, only at frequencies that '
    'really ring, and never boost.',
    'A limiter does not stop feedback. It only keeps a howl from getting louder, to protect ears and tweeters.',
    'No filter is counted in the margin.')
ASSUMPTIONS = (
    'All open microphones have the same gain, pattern and distances; the talker speaks into the front of one.',
    'The loop has a flat frequency response. A peak in a loudspeaker, microphone or room takes that much margin away.',
    'The loudspeaker sends as much sound toward the microphone as toward the listener. One that points away from the '
    'microphone is better than this.',
    'One critical distance, the one of the loudspeaker, is used for all paths, also those of the talker.',
    'The reverberant field is diffuse; a small or half-open garage has single strong reflections instead.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and does not replace a careful '
               'sound check. Raise the microphone gain slowly from zero, keep a hand on the mute, and keep ears away '
               'from the loudspeakers: a howl can damage hearing and tweeters within seconds.')


class FeedbackMarginAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a FeedbackMarginAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = LIMITS[name]
    if not _is_finite(value) or not low <= value <= high:
        unit = f' {unit}' if unit else ''
        raise FeedbackMarginAdvisorError(f'{name}: must be a finite number from {low:.10g} to {high:.10g}{unit}')
    return float(value) + 0.0               # no -0.0


def _nom(value):
    if type(value) is not int or not 1 <= value <= MAX_NOM:
        raise FeedbackMarginAdvisorError(f'nom: must be a whole number from 1 to {MAX_NOM}')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise FeedbackMarginAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _order(value):
    if type(value) is not int or value not in HPF_ORDERS:
        raise FeedbackMarginAdvisorError('hpf_order: must be 2 or 4')
    return value


def _conflict(name, other):
    raise FeedbackMarginAdvisorError(f'{name}: cannot be given together with {other}', 'conflict')


def _missing(name, reason=''):
    raise FeedbackMarginAdvisorError(f'{name}: is required{reason}', 'missing_field')


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """A dataclass value as JSON types, with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


def _db(ratio):
    return 20 * math.log10(ratio)


def _floor(value, step):
    return _tidy(math.floor(_tidy(value / step)) * step)


def _ceil(value, step):
    return _tidy(math.ceil(_tidy(value / step)) * step)


def _one(value):
    """A text with one decimal, never -0.0."""
    return f'{_tidy(value, 1):.1f}'


def _margin(value):
    """A margin as text, rounded down: 2.97 dB must not be printed as the 3.0 dB that it misses."""
    return _one(_floor(value, 0.1))


# ---- microphone ----------------------------------------------------------------------------------
def polar_response(polar_pattern, speaker_angle_deg):
    """The ideal response |A + B cos(angle)| toward the loudspeaker, 1 at the front and 0 in a null."""
    omni = PATTERNS[_choice(polar_pattern, 'polar_pattern', PATTERNS)]
    angle = math.radians(_number(speaker_angle_deg, 'speaker_angle_deg'))
    return min(1.0, abs(omni + (1 - omni) * math.cos(angle)))


def polar_rejection_db(polar_pattern, speaker_angle_deg):
    """The ideal rejection in dB, with 60 dB for a null."""
    floor = 10 ** (-IDEAL_REJECTION_LIMIT_DB / 20)
    return -_db(max(floor, polar_response(polar_pattern, speaker_angle_deg))) + 0.0


def random_energy_efficiency(polar_pattern):
    """REE = A^2 + B^2 / 3, the energy picked up from a diffuse field relative to an omni."""
    omni = PATTERNS[_choice(polar_pattern, 'polar_pattern', PATTERNS)]
    return omni ** 2 + (1 - omni) ** 2 / 3


def null_angle_deg(polar_pattern):
    """The angle with the best rejection, or None for an omni."""
    omni = PATTERNS[_choice(polar_pattern, 'polar_pattern', PATTERNS)]
    return None if omni == 1 else math.degrees(math.acos(-omni / (1 - omni)))


def direct_fraction(d1_m, dc_m):
    """The part Dc^2 / (Dc^2 + D1^2) of the loudspeaker's energy at the microphone that arrives directly."""
    return 1 / (1 + (_number(d1_m, 'd1_m') / _number(dc_m, 'dc_m')) ** 2)


def effective_rejection_db(polar_pattern, speaker_angle_deg, d1_m=None, dc_m=None):
    """The rejection that counts: at most 12 dB, and with ``d1_m`` and ``dc_m`` only for the direct sound."""
    capped = min(REAL_REJECTION_LIMIT_DB, polar_rejection_db(polar_pattern, speaker_angle_deg))
    if dc_m is None:
        if d1_m is not None:
            _number(d1_m, 'd1_m')           # not used, but still no NaN
        return capped
    direct = direct_fraction(d1_m, dc_m)
    energy = direct * 10 ** (-capped / 10) + (1 - direct) * random_energy_efficiency(polar_pattern)
    return -10 * math.log10(energy) + 0.0


def talker_diffuse_loss_db(polar_pattern, ds_m, dc_m=None):
    """What the microphone does not pick up of the talker's diffuse sound, compared to an omni. 0 dB without a room."""
    efficiency, ds = random_energy_efficiency(polar_pattern), _number(ds_m, 'ds_m')
    if dc_m is None:
        return 0.0
    ratio = (ds / _number(dc_m, 'dc_m')) ** 2
    return 10 * math.log10((1 + ratio) / (1 + efficiency * ratio)) + 0.0


def nom_loss_db(nom):
    """10 log10(NOM): every doubling of the open microphones costs 3 dB."""
    return 10 * math.log10(_nom(nom))


# ---- room ----------------------------------------------------------------------------------------
def room_volume_m3(room_l_m, room_w_m, room_h_m):
    """The volume of a rectangular room; it has to be inside the limits of ``room_volume_m3`` too."""
    volume = _number(room_l_m, 'room_l_m') * _number(room_w_m, 'room_w_m') * _number(room_h_m, 'room_h_m')
    return _number(volume, 'room_volume_m3')


def critical_distance_m(volume_m3, rt60_s, speaker_q=SPEAKER_PRESETS[DEFAULT_SPEAKER]):
    """Dc = 0.057 * sqrt(Q * V / RT60) in metres."""
    return CRITICAL_DISTANCE_FACTOR * math.sqrt(
        _number(speaker_q, 'speaker_q') * _number(volume_m3, 'room_volume_m3') / _number(rt60_s, 'rt60_s'))


def _effective(distance, dc):
    return distance if dc is None else 1 / math.hypot(1 / distance, 1 / dc)


def effective_distance_m(distance_m, dc_m=None):
    """1 / sqrt(1 / d^2 + 1 / Dc^2), or the distance itself without a room."""
    return _effective(_number(distance_m, 'distance_m'), None if dc_m is None else _number(dc_m, 'dc_m'))


# ---- gain ----------------------------------------------------------------------------------------
def potential_acoustic_gain_db(d0_m, d1_m, d2_m, ds_m, nom=DEFAULT_NOM, fsm_db=DEFAULT_FSM_DB, rejection_db=0.0,
                               dc_m=None):
    """PAG in dB, with the distances corrected for the room if ``dc_m`` is given.

    For a directional microphone in a room, ``talker_diffuse_loss_db`` has to be taken off too, as the report does.
    """
    dc = None if dc_m is None else _number(dc_m, 'dc_m')
    d0, d1, d2, ds = (_effective(_number(value, name), dc) for value, name in
                      ((d0_m, 'd0_m'), (d1_m, 'd1_m'), (d2_m, 'd2_m'), (ds_m, 'ds_m')))
    return (_db(d0) + _db(d1) - _db(ds) - _db(d2) - nom_loss_db(nom) - _number(fsm_db, 'fsm_db')
            + _number(rejection_db, 'rejection_db'))


def needed_acoustic_gain_db(d0_m, ead_m=DEFAULT_EAD_M, dc_m=None):
    """NAG = 20 log10(D0 / EAD) in dB. At 0 dB or less no reinforcement is needed."""
    dc = None if dc_m is None else _number(dc_m, 'dc_m')
    return _db(_effective(_number(d0_m, 'd0_m'), dc) / _effective(_number(ead_m, 'ead_m'), dc))


def judge_margin(actual_fsm_db, fsm_db=DEFAULT_FSM_DB):
    """FAIL below 3 dB, else PASS from the wanted margin on and WARN below it."""
    actual, wanted = _tidy(_number(actual_fsm_db, 'actual_fsm_db')), _number(fsm_db, 'fsm_db')
    if actual < FAIL_FSM_DB:
        return 'FAIL'
    return 'PASS' if actual >= _tidy(wanted) else 'WARN'


# ---- cut-only filters ----------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Notch:
    """One narrow cut at a frequency that was found to ring. It is never applied."""

    freq_hz: float
    q: float = DEFAULT_NOTCH_Q
    gain_db: float = DEFAULT_NOTCH_GAIN_DB

    def to_dict(self):
        """The notch as plain JSON."""
        return dataclasses.asdict(self)


def _notch_values(values, name):
    """The checked (freq_hz, q, gain_db)."""
    checked = []
    for key, (low, high) in NOTCH_LIMITS.items():
        if not _is_finite(values[key]) or not low <= values[key] <= high:
            raise FeedbackMarginAdvisorError(f'{name}: {key} must be a finite number from {low:g} to {high:g}',
                                             'unsafe_filter')
        checked.append(float(values[key]) + 0.0)
    return checked


def _check_notch_set(frequencies, name):
    if len(frequencies) > MAX_NOTCHES:
        raise FeedbackMarginAdvisorError(f'{name}: at most {MAX_NOTCHES} notches are allowed, since more destroy the '
                                         'tone', 'unsafe_filter')
    ordered = sorted(frequencies)
    if any(high < low * MIN_NOTCH_RATIO for low, high in zip(ordered, ordered[1:])):
        raise FeedbackMarginAdvisorError(f'{name}: two notches are less than {100 * (MIN_NOTCH_RATIO - 1):.0f} % apart '
                                         'and would add up to a deeper one', 'unsafe_filter')


def _notches(value):
    """A tuple of checked Notch objects from a list of Notch objects or dicts."""
    if type(value) not in (list, tuple):
        raise FeedbackMarginAdvisorError('notches: must be a list')
    found = []
    for index, item in enumerate(value):
        name = f'notches[{index}]'
        values = item.to_dict() if type(item) is Notch else item
        if type(values) is not dict:
            raise FeedbackMarginAdvisorError(f'{name}: must be an object')
        if 'freq_hz' not in values:
            _missing(name, ': freq_hz')
        if not set(values) <= set(NOTCH_LIMITS):
            raise FeedbackMarginAdvisorError(f"{name}: only {', '.join(NOTCH_LIMITS)} are allowed", 'unknown_field')
        found.append(Notch(*_notch_values(
            {'q': DEFAULT_NOTCH_Q, 'gain_db': DEFAULT_NOTCH_GAIN_DB, **values}, name)))
    _check_notch_set([item.freq_hz for item in found], 'notches')
    return tuple(found)


def _parameters(entry, name, keys):
    """The parameters of a filter, which must be exactly these: an unknown one could be a gain."""
    parameters = entry.get('parameters')
    if set(entry) != {'type', 'parameters'} or type(parameters) is not dict or set(parameters) != set(keys):
        raise FeedbackMarginAdvisorError(f"{name}: must have exactly the parameters {', '.join(keys)}", 'unsafe_filter')
    return parameters


def assert_cut_only(filters):
    """Return ``filters``, a dict of CamillaDSP filters, or raise if they could boost or are outside the safe bounds.

    Allowed are at most one high-pass, at most 5 notches and exactly one limiter, as ``camilladsp_filters`` builds them.
    """
    if type(filters) is not dict:
        raise FeedbackMarginAdvisorError('filters: must be an object', 'unsafe_filter')
    frequencies, highpasses, limiters = [], 0, 0
    for key, entry in filters.items():
        name = f'filters[{key}]'
        kind = entry.get('type') if type(entry) is dict else None
        if kind == 'BiquadCombo':
            values = _parameters(entry, name, ('type', 'freq', 'order'))
            low, high, _ = LIMITS['hpf_hz']
            if (values['type'] not in tuple(HPF_TYPES.values()) or type(values['order']) is not int
                    or values['order'] not in HPF_ORDERS or not _is_finite(values['freq'])
                    or not low <= values['freq'] <= high):
                raise FeedbackMarginAdvisorError(
                    f'{name}: must be a Butterworth or Linkwitz-Riley high-pass of order 2 or 4 from {low:g} to '
                    f'{high:g} Hz', 'unsafe_filter')
            highpasses += 1
        elif kind == 'Biquad':
            values = _parameters(entry, name, ('type', 'freq', 'q', 'gain'))
            if values['type'] != 'Peaking':
                raise FeedbackMarginAdvisorError(f'{name}: a Biquad must be of type Peaking', 'unsafe_filter')
            frequencies.append(_notch_values({'freq_hz': values['freq'], 'q': values['q'], 'gain_db': values['gain']},
                                             name)[0])
        elif kind == 'Limiter':
            values = _parameters(entry, name, ('clip_limit', 'soft_clip'))
            low, high, _ = LIMITS['limiter_dbfs']
            if not _is_finite(values['clip_limit']) or not low <= values['clip_limit'] <= high:
                raise FeedbackMarginAdvisorError(
                    f'{name}: clip_limit must be a finite number from {low:g} to {high:g} dBFS', 'unsafe_filter')
            if type(values['soft_clip']) is not bool:
                raise FeedbackMarginAdvisorError(f'{name}: soft_clip must be true or false', 'unsafe_filter')
            limiters += 1
        else:
            raise FeedbackMarginAdvisorError(f'{name}: must be a BiquadCombo, Biquad or Limiter', 'unsafe_filter')
    _check_notch_set(frequencies, 'filters')
    if highpasses > 1:
        raise FeedbackMarginAdvisorError('filters: at most one high-pass is allowed', 'unsafe_filter')
    if limiters != 1:
        raise FeedbackMarginAdvisorError('filters: exactly one limiter is required', 'unsafe_filter')
    return filters


def camilladsp_filters(notches=(), limiter_dbfs=DEFAULT_LIMITER_DBFS, hpf_hz=DEFAULT_HPF_HZ,
                       hpf_order=DEFAULT_HPF_ORDER, hpf_type=DEFAULT_HPF_TYPE):
    """The CamillaDSP filters for the microphone channel, in the order in which they belong into the pipeline."""
    filters = {'feedback_hpf': {'type': 'BiquadCombo', 'parameters': {
        'type': HPF_TYPES[_choice(hpf_type, 'hpf_type', HPF_TYPES)], 'freq': _number(hpf_hz, 'hpf_hz'),
        'order': _order(hpf_order)}}}
    for number, item in enumerate(_notches(notches), 1):
        filters[f'feedback_notch_{number}'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': item.freq_hz, 'q': item.q, 'gain': item.gain_db}}
    filters['feedback_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _number(limiter_dbfs, 'limiter_dbfs'), 'soft_clip': False}}
    return assert_cut_only(filters)


# ---- inputs and results --------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class FeedbackSetup:
    """The stated values of one layout, validated. None stands for a value that is not given.

    The room is optional. It is given by ``dc_m``, or by ``rt60_s`` with ``room_volume_m3`` or all three dimensions and
    an optional ``speaker_q`` or ``speaker`` type. ``notches`` is a list of Notch objects or dicts.
    """

    d0_m: Optional[float] = None
    d1_m: Optional[float] = None
    d2_m: Optional[float] = None
    ds_m: Optional[float] = None
    ead_m: float = DEFAULT_EAD_M
    nom: int = DEFAULT_NOM
    fsm_db: float = DEFAULT_FSM_DB
    polar_pattern: str = DEFAULT_PATTERN
    speaker_angle_deg: Optional[float] = None
    dc_m: Optional[float] = None
    room_volume_m3: Optional[float] = None
    room_l_m: Optional[float] = None
    room_w_m: Optional[float] = None
    room_h_m: Optional[float] = None
    rt60_s: Optional[float] = None
    speaker_q: Optional[float] = None
    speaker: Optional[str] = None
    hpf_hz: float = DEFAULT_HPF_HZ
    hpf_order: int = DEFAULT_HPF_ORDER
    hpf_type: str = DEFAULT_HPF_TYPE
    notches: tuple = ()
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS

    def __post_init__(self):
        for name in ('d0_m', 'd1_m', 'd2_m', 'ds_m'):
            if getattr(self, name) is None:
                _missing(name)
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if field.name in LIMITS and not (value is None and field.default is None):
                object.__setattr__(self, field.name, _number(value, field.name))
        _nom(self.nom)
        _choice(self.polar_pattern, 'polar_pattern', PATTERNS)
        _order(self.hpf_order)
        _choice(self.hpf_type, 'hpf_type', HPF_TYPES)
        object.__setattr__(self, 'notches', _notches(self.notches))
        if self.speaker is not None:
            _choice(self.speaker, 'speaker', SPEAKER_PRESETS)
        self._check_room()

    def _check_room(self):
        sizes = ('room_l_m', 'room_w_m', 'room_h_m')
        given = [name for name in ('room_volume_m3', *sizes, 'rt60_s', 'speaker_q', 'speaker')
                 if getattr(self, name) is not None]
        if self.dc_m is not None and given:
            _conflict(given[0], 'dc_m')
        if not given:
            return
        if self.speaker_q is not None and self.speaker is not None:
            _conflict('speaker', 'speaker_q')
        stated = [name for name in sizes if name in given]
        if self.room_volume_m3 is not None and stated:
            _conflict(stated[0], 'room_volume_m3')
        if 0 < len(stated) < len(sizes):
            _missing(next(name for name in sizes if name not in stated), f' together with {stated[0]}')
        if self.room_volume_m3 is None and not stated:
            _missing('room_volume_m3', f' together with {given[0]}, or the three dimensions')
        if self.rt60_s is None:
            _missing('rt60_s', f' together with {given[0]}')
        self.volume_m3                      # refuses dimensions with a volume out of bounds

    @property
    def angle_deg(self):
        """The stated angle, or 0 degrees, where no microphone rejects anything."""
        return DEFAULT_ANGLE_DEG if self.speaker_angle_deg is None else self.speaker_angle_deg

    @property
    def volume_m3(self):
        """The volume of the room, or None."""
        if self.room_l_m is None:
            return self.room_volume_m3
        return room_volume_m3(self.room_l_m, self.room_w_m, self.room_h_m)

    @property
    def q(self):
        """The directivity factor of the loudspeaker."""
        return SPEAKER_PRESETS[self.speaker or DEFAULT_SPEAKER] if self.speaker_q is None else self.speaker_q

    @property
    def critical_distance_m(self):
        """The stated or calculated critical distance, or None without a room."""
        if self.rt60_s is None:
            return self.dc_m
        return critical_distance_m(self.volume_m3, self.rt60_s, self.q)

    def to_dict(self):
        """The inputs as plain JSON, not rounded."""
        return {**dataclasses.asdict(self), 'notches': [item.to_dict() for item in self.notches]}


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement."""

    code: str
    category: str
    severity: str
    message: str
    recommendation: str

    def to_dict(self):
        """The finding as plain JSON."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class Microphone:
    """The ideal rejection of the microphone toward the loudspeaker, and what counts of it."""

    polar_pattern: str
    speaker_angle_deg: float
    ideal_response: float
    ideal_rejection_db: float
    free_field_rejection_db: float
    null_angle_deg: Optional[float]
    random_energy_efficiency: float

    def to_dict(self):
        """The microphone as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Room:
    """The critical distance, and how much of the loudspeaker reaches the microphone directly.

    ``reverberant_limited`` means that the microphone is beyond the critical distance.
    """

    critical_distance_m: float
    volume_m3: Optional[float]
    rt60_s: Optional[float]
    speaker_q: Optional[float]
    direct_fraction: float
    reverberant_limited: bool

    def to_dict(self):
        """The room as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class GainBudget:
    """Potential and needed gain, either for the free field or corrected for the room, and their verdict."""

    d0_eff_m: float
    d1_eff_m: float
    d2_eff_m: float
    ds_eff_m: float
    ead_eff_m: float
    nom_loss_db: float
    effective_polar_rejection_db: float
    talker_diffuse_loss_db: float
    pag_at_zero_fsm_db: float
    pag_db: float
    nag_db: float
    headroom_db: float
    actual_fsm_db: float
    verdict: str

    def to_dict(self):
        """The budget as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class PlacementOption:
    """One change with its gain, everything else kept.

    ``value_for_target`` is the value of ``parameter`` that alone brings the wanted margin. It is None if the margin is
    there already or cannot be reached that way, and for ``use_directional_mic`` it needs the cardioid too.
    ``max_gain_db`` is the most that more of the same can bring, if there is a limit.
    """

    action: str
    parameter: str
    current: float
    proposed: float
    gain_db: float
    resulting_fsm_db: float
    max_gain_db: Optional[float]
    value_for_target: Optional[float]
    message: str

    def to_dict(self):
        """The option as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class FeedbackReport:
    """The judged layout. ``room`` and ``reverberant`` are None if no room is given."""

    status: str
    preset: Optional[str]
    setup: FeedbackSetup
    microphone: Microphone
    room: Optional[Room]
    free_field: GainBudget
    reverberant: Optional[GainBudget]
    options: tuple
    findings: tuple
    not_judged: tuple

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    @property
    def judged(self):
        """The GainBudget that the verdict is for: the one with the room, if there is one."""
        return self.free_field if self.reverberant is None else self.reverberant

    def recommendations(self):
        """What to do if the margin is too small: first the judgement, then the options from the largest gain on."""
        if self.status == 'PASS':
            return ()
        return (*(item.recommendation for item in self.findings if item.recommendation != _NOTHING),
                *(item.message for item in self.options))

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same judgement again."""
        setup, judged = self.setup, self.judged.to_dict()
        texts = {level: [item.message for item in self.findings if item.severity == level] for level in SEVERITIES}
        eq = {'camilladsp_filters': camilladsp_filters(setup.notches, setup.limiter_dbfs, setup.hpf_hz,
                                                       setup.hpf_order, setup.hpf_type),
              'warnings': list(_eq_warnings(setup))}
        return {'schema_version': SCHEMA_VERSION, 'kind': 'feedback_margin', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'status': self.status, 'preset': self.preset,
                'inputs': setup.to_dict(), 'judged_on': 'free_field' if self.reverberant is None else 'reverberant',
                **{name: judged[name] for name in ('pag_at_zero_fsm_db', 'pag_db', 'nag_db', 'headroom_db',
                                                   'actual_fsm_db', 'effective_polar_rejection_db')},
                'microphone': self.microphone.to_dict(), 'room': None if self.room is None else self.room.to_dict(),
                'free_field': self.free_field.to_dict(),
                'reverberant': None if self.reverberant is None else self.reverberant.to_dict(),
                'options': [item.to_dict() for item in self.options], 'eq': eq,
                'findings': [item.to_dict() for item in self.findings],
                'recommendations': list(self.recommendations()), 'warnings': texts['WARN'],
                'violations': texts['FAIL'], 'not_judged': list(self.not_judged), 'assumptions': list(ASSUMPTIONS),
                'safety_note': SAFETY_NOTE}


# ---- calculation ---------------------------------------------------------------------------------
def _budget(setup, dc):
    """The GainBudget for a critical distance, or for the free field if that is None."""
    rejection = effective_rejection_db(setup.polar_pattern, setup.angle_deg, setup.d1_m, dc)
    distances = (setup.d0_m, setup.d1_m, setup.d2_m, setup.ds_m)
    talker_loss = talker_diffuse_loss_db(setup.polar_pattern, setup.ds_m, dc)
    at_zero = potential_acoustic_gain_db(*distances, setup.nom, 0.0, rejection, dc) - talker_loss
    needed = needed_acoustic_gain_db(setup.d0_m, setup.ead_m, dc)
    potential, actual = at_zero - setup.fsm_db, at_zero - needed
    return GainBudget(*(_effective(value, dc) for value in (*distances, setup.ead_m)), nom_loss_db(setup.nom),
                      rejection, talker_loss, at_zero, potential, needed, potential - needed, actual,
                      judge_margin(actual, setup.fsm_db))


def _microphone(setup):
    pattern, angle = setup.polar_pattern, setup.angle_deg
    return Microphone(pattern, angle, polar_response(pattern, angle), polar_rejection_db(pattern, angle),
                      effective_rejection_db(pattern, angle), null_angle_deg(pattern),
                      random_energy_efficiency(pattern))


def _room(setup):
    dc = setup.critical_distance_m
    if dc is None:
        return None
    return Room(dc, setup.volume_m3, setup.rt60_s, None if setup.rt60_s is None else setup.q,
                direct_fraction(setup.d1_m, dc), setup.d1_m > dc)


def _pickup(setup, dc):
    """The energy at the microphone: a direct part to be divided by D1^2, and in a room a diffuse part."""
    direct = 10 ** (-effective_rejection_db(setup.polar_pattern, setup.angle_deg) / 10)
    return direct, 0.0 if dc is None else random_energy_efficiency(setup.polar_pattern) / dc ** 2


def _distance_limit_db(setup, dc):
    """The most that a larger D1 can bring in a room, where only the direct part falls."""
    direct, diffuse = _pickup(setup, dc)
    return 10 * math.log10(1 + direct / setup.d1_m ** 2 / diffuse)


class _Options:
    """Collects the changes that bring at least 0.05 dB."""

    def __init__(self, setup, dc, actual):
        self.setup, self.dc, self.actual, self.items = setup, dc, actual, []
        self.short = _tidy(max(setup.fsm_db, FAIL_FSM_DB) - actual)     # above 0 if the margin is too small

    def gain(self, dc=None, **changes):
        return _budget(dataclasses.replace(self.setup, **changes), dc or self.dc).actual_fsm_db - self.actual

    def add(self, action, parameter, current, proposed, gain, message, limit=None, target=None):
        if gain >= MIN_GAIN_DB:
            self.items.append(PlacementOption(action, parameter, current, proposed, gain, self.actual + gain, limit,
                                              target, message))

    def closer_microphone(self):
        current, target, text = self.setup.ds_m, None, ''
        if current / 2 < MIN_PRACTICAL_DS_M:
            return
        gain = self.gain(ds_m=current / 2)
        if self.short > 0:
            diffuse = _pickup(self.setup, self.dc)[1]
            wanted = _floor(1 / math.sqrt((1 / current ** 2 + diffuse) * 10 ** (self.short / 10) - diffuse), 0.001)
            if wanted >= MIN_PRACTICAL_DS_M:
                target, text = wanted, f' {100 * wanted:.1f} cm or less reaches the wanted margin alone.'
            else:
                text = ' No practical distance reaches the wanted margin alone.'
        self.add('move_mic_closer', 'ds_m', current, current / 2, gain,
                 f'Move the microphone closer to the talker: {100 * current / 2:.1f} instead of {100 * current:.1f} cm '
                 f'brings {gain:+.1f} dB.{text}', target=target)

    def fewer_microphones(self):
        nom, target, text = self.setup.nom, None, ''
        if nom == 1:
            return
        gain = self.gain(nom=1)
        if self.short > 0:
            wanted = math.floor(_tidy(nom * 10 ** (-self.short / 10)))
            if wanted >= 1:
                target, text = wanted, f' At most {wanted} open reaches the wanted margin alone.'
            else:
                text = ' That alone does not reach the wanted margin.'
        self.add('mute_unused_mics', 'nom', nom, 1, gain,
                 f'Mute or gate the unused microphones: 1 instead of {nom} open brings {gain:+.1f} dB.{text}', gain,
                 target)

    def angle_target(self, gain, angle):
        """The angle, if it brings the wanted margin alone, and the text for that."""
        if self.short <= 0:
            return None, ''
        if _tidy(gain - self.short) >= 0:
            return angle, ' That alone reaches the wanted margin.'
        return None, ' That alone does not reach the wanted margin.'

    def speaker_in_null(self):
        setup, null = self.setup, null_angle_deg(self.setup.polar_pattern)
        if null is None:
            gain = self.gain(polar_pattern='cardioid', speaker_angle_deg=180.0)
            target, text = self.angle_target(gain, 180.0)
            self.add('use_directional_mic', 'speaker_angle_deg', setup.angle_deg, 180.0, gain,
                     'An omni has no null. A cardioid with the loudspeaker straight behind it, at 180 degrees, brings '
                     f'{gain:+.1f} dB.{text}', gain, target)
            return
        gain = self.gain(speaker_angle_deg=null)
        target, text = self.angle_target(gain, null)
        self.add('aim_mic_null', 'speaker_angle_deg', setup.angle_deg, null, gain,
                 f'Put the loudspeaker into the null of the {setup.polar_pattern}, {null:.0f} degrees off its front '
                 f'instead of {setup.angle_deg:.0f}, and in front of the microphone line, not behind the talker: this '
                 f'brings {gain:+.1f} dB.{text}', gain, target)

    def farther_speaker(self):
        setup, current = self.setup, self.setup.d1_m
        if 2 * current > MAX_PRACTICAL_D1_M:
            return
        gain, limit, target, text = self.gain(d1_m=2 * current), None, None, ''
        direct, diffuse = _pickup(setup, self.dc)
        energy = direct / current ** 2 + diffuse
        if self.dc is not None:
            limit = _distance_limit_db(setup, self.dc)
            text = (f' The critical distance of {self.dc:.2f} m caps this: no distance brings more than '
                    f'{limit:+.1f} dB.')
        if self.short > 0:
            left = energy * 10 ** (-self.short / 10) - diffuse
            wanted = _ceil(math.sqrt(direct / left), 0.1) if left > 0 else math.inf
            if wanted <= MAX_PRACTICAL_D1_M:
                target = wanted
                text += f' {wanted:.1f} m or more reaches the wanted margin alone.'
            else:
                text += ' No practical distance reaches the wanted margin alone.'
        self.add('move_speaker_away', 'd1_m', current, 2 * current, gain,
                 f'Move the loudspeaker away from the microphone, without moving it away from the listener: '
                 f'{2 * current:.1f} instead of {current:.1f} m brings {gain:+.1f} dB.{text}', limit, target)

    def target_dc(self):
        """The smallest critical distance above the present one that brings the wanted margin, or None.

        With u = 1 / Dc^2 the wanted margin is a quadratic equation, as each of the four paths is a + b u.
        """
        setup, efficiency = self.setup, random_energy_efficiency(self.setup.polar_pattern)
        k = setup.nom * 10 ** (max(setup.fsm_db, FAIL_FSM_DB) / 10)
        listener, talker, ead = (1 / value ** 2 for value in (setup.d2_m, setup.ds_m, setup.ead_m))
        loop = _pickup(setup, None)[0] / setup.d1_m ** 2
        a = efficiency * (1 - k)            # never 0, as k is 2 or more
        b = efficiency * listener + talker - k * (loop + efficiency * ead)
        c = listener * talker - k * loop * ead
        root = b * b - 4 * a * c
        if root < 0:
            return None
        found = [(-b + sign * math.sqrt(root)) / (2 * a) for sign in (1, -1)]
        found = [value for value in found if 0 < value < 1 / self.dc ** 2]
        return 1 / math.sqrt(max(found)) if found else None

    def reverberation_target(self):
        """The RT60, or the critical distance if that is stated, for the wanted margin, and the text for it."""
        if self.short <= 0:
            return None, ''
        setup, wanted = self.setup, self.target_dc()
        if wanted is not None:
            if setup.rt60_s is None:
                target = dc = _ceil(wanted, 0.01)
                practical, text = dc <= MAX_DC_FACTOR * self.dc, f' A critical distance of {dc:.2f} m'
            else:
                target = _floor(setup.rt60_s * (self.dc / wanted) ** 2, 0.01)
                practical, text = target >= MIN_PRACTICAL_RT60_S, f' An RT60 of {target:.2f} s'
                dc = self.dc * math.sqrt(setup.rt60_s / target) if practical else None
            if practical and _tidy(self.gain(dc) - self.short) >= 0:
                return target, f'{text} reaches the wanted margin alone.'
        return None, ' No practical RT60 reaches the wanted margin alone.'

    def less_reverberation(self):
        setup = self.setup
        if self.dc is None or setup.d1_m <= self.dc:
            return
        dc = self.dc * math.sqrt(2)         # what half the RT60 does
        gain, (target, text) = self.gain(dc), self.reverberation_target()
        if setup.rt60_s is None:
            self.add('reduce_rt60', 'dc_m', self.dc, dc, gain,
                     'Absorb the reverberation: half the RT60 raises the critical distance from '
                     f'{self.dc:.2f} to {dc:.2f} m and brings {gain:+.1f} dB.{text}', target=target)
        elif setup.rt60_s / 2 >= MIN_PRACTICAL_RT60_S:
            self.add('reduce_rt60', 'rt60_s', setup.rt60_s, setup.rt60_s / 2, gain,
                     f'Absorb the reverberation: an RT60 of {setup.rt60_s / 2:.2f} instead of {setup.rt60_s:.2f} s '
                     f'raises the critical distance from {self.dc:.2f} to {dc:.2f} m and brings {gain:+.1f} dB.{text}',
                     target=target)


def _options(setup, dc, actual):
    """All options, those with the largest gain first."""
    options = _Options(setup, dc, actual)
    for method in (options.closer_microphone, options.fewer_microphones, options.speaker_in_null,
                   options.farther_speaker, options.less_reverberation):
        method()
    return tuple(sorted(options.items, key=lambda item: -_tidy(item.gain_db)))


def _eq_warnings(setup):
    if len(setup.notches) > MANY_NOTCHES:
        return (f'{len(setup.notches)} notches are many: with more than {MANY_NOTCHES}, the geometry is the real '
                'problem.', *EQ_WARNINGS)
    return EQ_WARNINGS


# ---- judgement -----------------------------------------------------------------------------------
_NOTHING = 'No change is needed for this check.'


def _judge_loop(setup, judged, options):
    actual, wanted = judged.actual_fsm_db, setup.fsm_db
    text = (f'The feedback stability margin is {_margin(actual)} dB, for {wanted:g} dB wanted '
            f'(PAG {_one(judged.pag_db)} dB, NAG {_one(judged.nag_db)} dB)')
    if judged.verdict == 'PASS':
        return Finding('FEEDBACK_MARGIN_OK', 'feedback', 'PASS', f'{text}.', _NOTHING)
    best = (f' The largest single gain here is {options[0].gain_db:.1f} dB, from {options[0].action.replace("_", " ")}.'
            if options else '')
    if judged.verdict == 'WARN':
        return Finding('RINGING_RISK', 'feedback', 'WARN',
                       f'{text}. Voices can ring, and any added gain or an opened microphone can start a howl.',
                       f'Find {max(0.1, _ceil(wanted - actual, 0.1)):.1f} dB more margin by geometry before you use '
                       f'notches.{best}')
    more = max(0.1, _ceil(max(wanted, FAIL_FSM_DB) - actual, 0.1))
    level = ('The PA will howl at the level that is needed.' if _tidy(judged.nag_db) > 0 else
             'A PA would howl here, but no reinforcement is needed at this distance.')
    return Finding('FEEDBACK_IMMINENT', 'feedback', 'FAIL',
                   f'{text}, less than the {FAIL_FSM_DB:g} dB it takes. {level}',
                   f'Keep the microphone muted, or the PA {more:.1f} dB below the needed level, until the geometry is '
                   f'better.{best}')


def _judge_need(setup, judged):
    if _tidy(judged.nag_db) > 0:
        return Finding('REINFORCEMENT_NEEDED', 'level', 'PASS',
                       f'The farthest listener at {setup.d0_m:g} m needs {_one(judged.nag_db)} dB of gain to hear the '
                       f'talker as from {setup.ead_m:g} m.', _NOTHING)
    return Finding('NO_REINFORCEMENT_NEEDED', 'level', 'PASS',
                   f'The farthest listener at {setup.d0_m:g} m is not beyond the equivalent acoustic distance of '
                   f'{setup.ead_m:g} m (NAG {_one(judged.nag_db)} dB), so no acoustic reinforcement is needed.',
                   'Leave the PA off for this listener.')


def _judge_room(setup, room, free, judged):
    change = _tidy(judged.actual_fsm_db - free.actual_fsm_db)
    where = 'beyond' if room.reverberant_limited else 'within'
    text = (f'The microphone is {setup.d1_m:g} m from the loudspeaker, {where} the critical distance of '
            f'{room.critical_distance_m:.2f} m, and {100 * room.direct_fraction:.0f} % of that sound arrives directly.')
    if room.reverberant_limited:
        text += (' A larger distance between them brings at most '
                 f'{_distance_limit_db(setup, room.critical_distance_m):.1f} dB more.')
    margin = f'the free-field margin of {_margin(free.actual_fsm_db)} dB'
    if abs(change) < MIN_GAIN_DB:
        return Finding('ROOM_KEEPS_MARGIN', 'room', 'PASS', f'{text} The room hardly changes {margin}.', _NOTHING)
    if change < 0:
        return Finding('ROOM_LOWERS_MARGIN', 'room', 'PASS', f'{text} The room takes {_one(-change)} dB from {margin}.',
                       _NOTHING)
    return Finding('ROOM_RAISES_MARGIN', 'room', 'PASS',
                   f'{text} The room adds {_one(change)} dB to {margin}, {_raise_reason(setup, free, judged)}',
                   _NOTHING)


def _raise_reason(setup, free, judged):
    """The largest of the three ways in which a room can raise the margin."""
    def lift(distance, effective):
        return _db(distance / effective)

    reasons = {
        'as reverberation carries to the farthest listener. That costs clarity.':
            lift(setup.d2_m, judged.d2_eff_m) - lift(setup.d1_m, judged.d1_eff_m),
        'as the microphone rejects more of the diffuse sound than of the direct sound at this angle.':
            judged.effective_polar_rejection_db - free.effective_polar_rejection_db,
        'as it picks up the reverberation of the talker too. That costs clarity.':
            lift(setup.ds_m, judged.ds_eff_m) - judged.talker_diffuse_loss_db - lift(setup.ead_m, judged.ead_eff_m)}
    return max(reasons, key=reasons.get)


def _not_judged(setup):
    found = []
    if setup.critical_distance_m is None:
        found.append('room: no critical distance or RT60 is given, so this is the free field. A live garage can have '
                     'much less margin.')
    elif setup.rt60_s is not None and setup.speaker_q is None and setup.speaker is None:
        found.append(f'speaker_q: not given, so {setup.q:g} is assumed ({DEFAULT_SPEAKER}).')
    if setup.speaker_angle_deg is None and setup.polar_pattern != 'omni':
        found.append('speaker_angle_deg: not given, so the loudspeaker is assumed in front of the microphone, without '
                     'any rejection.')
    names = ('d0_m', 'd1_m', 'd2_m', 'ds_m')
    longest = max(names, key=lambda name: getattr(setup, name))
    others = math.fsum(getattr(setup, name) for name in names if name != longest)
    if _tidy(getattr(setup, longest) - others) > 0:
        found.append(f'geometry: {longest} is longer than the other three distances together, which is not possible. '
                     'Measure again.')
    return tuple(found)


def _merge_preset(preset, stated):
    """The stated values over those of the preset. Another way to state the room or Q replaces the one there."""
    if preset is None:
        return stated
    base = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
    del base['description']
    sizes, directivity = ('room_l_m', 'room_w_m', 'room_h_m'), ('speaker_q', 'speaker')
    dropped = set()
    if 'dc_m' in stated:
        dropped.update(('room_volume_m3', *sizes, 'rt60_s', *directivity))
    if 'room_volume_m3' in stated:
        dropped.update(sizes)
    if any(name in stated for name in sizes):
        dropped.add('room_volume_m3')
    if any(name in stated for name in directivity):
        dropped.update(directivity)
    return {**{name: value for name, value in base.items() if name not in dropped}, **stated}


def audit_feedback_margin(preset=None, **values):
    """Judge one layout and return a FeedbackReport.

    The arguments are the fields of ``FeedbackSetup``; they replace those of the ``preset``. None stands for a value
    that is not given. The status is the verdict on the actual feedback stability margin, with the room if one is given.
    Raises ValueError for invalid values.
    """
    fields = {field.name for field in dataclasses.fields(FeedbackSetup)}
    for name in values:
        if name not in fields:
            raise FeedbackMarginAdvisorError(f'{name}: is not a known argument', 'unknown_field')
    stated = {name: value for name, value in values.items() if value is not None}
    setup = FeedbackSetup(**_merge_preset(preset, stated))

    room, free = _room(setup), _budget(setup, None)
    dc = None if room is None else room.critical_distance_m
    reverberant = None if room is None else _budget(setup, dc)
    judged = reverberant or free
    options = _options(setup, dc, judged.actual_fsm_db)
    findings = [_judge_loop(setup, judged, options), _judge_need(setup, judged)]
    if room is not None:
        findings.append(_judge_room(setup, room, free, judged))
    return FeedbackReport(judged.verdict, preset, setup, _microphone(setup), room, free, reverberant, options,
                          tuple(findings), _not_judged(setup))


def list_presets():
    """The values of all presets by name."""
    return {name: dict(values) for name, values in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<37} {values['description']}" for name, values in PRESETS.items())])


def _budget_text(title, budget):
    return (f"  {title:<18} PAG {_one(budget['pag_db'])} dB, NAG {_one(budget['nag_db'])} dB, headroom "
            f"{_margin(budget['headroom_db'])} dB, actual FSM {_margin(budget['actual_fsm_db'])} dB")


def _report_text(report):
    inputs, mic, room = report['inputs'], report['microphone'], report['room']
    lines = [f"Gain before feedback: {report['status']}",
             f"  Distances          D0 {inputs['d0_m']:g} m, D1 {inputs['d1_m']:g} m, D2 {inputs['d2_m']:g} m, "
             f"Ds {inputs['ds_m']:g} m, EAD {inputs['ead_m']:g} m",
             f"  Microphone         {mic['polar_pattern']}, loudspeaker at {mic['speaker_angle_deg']:g} degrees, "
             f"{report['effective_polar_rejection_db']:.1f} dB rejection, {inputs['nom']} open",
             _budget_text('Free field', report['free_field'])]
    if room is not None:
        lines += [f"  Critical distance  {room['critical_distance_m']:.2f} m",
                  _budget_text('With the room', report['reverberant'])]
    for name, item in report['eq']['camilladsp_filters'].items():
        values = item['parameters']
        if item['type'] == 'BiquadCombo':
            text = f"{values['type']} {values['freq']:g} Hz, order {values['order']}"
        elif item['type'] == 'Biquad':
            text = f"{values['type']} {values['freq']:g} Hz, Q {values['q']:g}, {values['gain']:g} dB"
        else:
            text = f"{values['clip_limit']:g} dBFS"
        lines.append(f"  {name.removeprefix('feedback_').replace('_', ' ').capitalize():<18} {text}")
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, texts in (('Not judged:', report['not_judged']), ('Recommendations:', report['recommendations']),
                         ('Equalizer:', report['eq']['warnings']), ('Assumptions:', report['assumptions'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    return '\n'.join([*lines, report['safety_note']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _notch_option(text):
    """FREQ[:Q[:GAIN]] as a dict."""
    try:
        values = [float(part) for part in text.split(':')]
    except ValueError:
        values = []
    if not 1 <= len(values) <= len(NOTCH_LIMITS):
        raise argparse.ArgumentTypeError('must be FREQ[:Q[:GAIN]], for example 2500:14:-6')
    return dict(zip(NOTCH_LIMITS, values))


_HELP = {
    'd0_m': 'D0, talker to the farthest listener', 'd1_m': 'D1, loudspeaker to the microphone',
    'd2_m': 'D2, loudspeaker to the farthest listener', 'ds_m': 'Ds, talker to the microphone',
    'ead_m': f'equivalent acoustic distance (default {DEFAULT_EAD_M:g})',
    'nom': f'number of open microphones (default {DEFAULT_NOM})',
    'fsm_db': f'wanted feedback stability margin (default {DEFAULT_FSM_DB:g})',
    'polar_pattern': f"{', '.join(PATTERNS)} (default {DEFAULT_PATTERN})",
    'speaker_angle_deg': 'loudspeaker off the front of the microphone, 180 is behind it (default 0)',
    'dc_m': 'critical distance, instead of room and RT60', 'room_volume_m3': 'volume of the room',
    'room_l_m': 'length of the room, instead of its volume', 'room_w_m': 'width', 'room_h_m': 'height',
    'rt60_s': 'reverberation time', 'speaker_q': 'directivity factor of the loudspeaker (default 2)',
    'speaker': f"instead of --speaker-q: {', '.join(SPEAKER_PRESETS)}",
    'hpf_hz': f'vocal high-pass, 80 to 120 (default {DEFAULT_HPF_HZ:g})',
    'hpf_order': f'2 or 4 (default {DEFAULT_HPF_ORDER})',
    'hpf_type': f"{', '.join(HPF_TYPES)} (default {DEFAULT_HPF_TYPE})",
    'limiter_dbfs': f'limiter ceiling, -12.0 to -0.1 (default {DEFAULT_LIMITER_DBFS:g})'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.feedback_margin_advisor', allow_abbrev=False,
        description='Judge the gain before feedback of a microphone and loudspeaker layout. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    for name, text in _HELP.items():
        kind = float if name in LIMITS else int if name in ('nom', 'hpf_order') else str
        unit = LIMITS[name][2] if name in LIMITS else ''
        parser.add_argument('--' + name.replace('_', '-'), dest=name, type=kind,
                            metavar='NAME' if kind is str else 'N', help=f'{text}, in {unit}' if unit else text)
    parser.add_argument('--notch', dest='notches', action='append', type=_notch_option, metavar='FREQ[:Q[:GAIN]]',
                        help=f'a ringing frequency to cut, up to {MAX_NOTCHES} times (Q {DEFAULT_NOTCH_Q:g} and '
                             f'{DEFAULT_NOTCH_GAIN_DB:g} dB unless given)')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    return parser


def _emit(text: str) -> None:
    """Print to stdout. A closed pipe, such as "| head", keeps the exit status and gives no traceback."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sys.stdout.fileno())   # what is still buffered goes there when Python exits
        finally:
            os.close(devnull)


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json, listing = options.pop('json'), options.pop('list_presets')
    if listing:
        _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        report = audit_feedback_margin(**options).to_dict()
    except FeedbackMarginAdvisorError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
