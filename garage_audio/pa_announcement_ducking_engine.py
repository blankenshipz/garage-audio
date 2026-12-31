"""PA announcement ducking, speech-to-music SNR and PAG/NAG feedback stability engine (stdlib only).

``analyze(profile)`` judges an announcement over music, and optionally the live microphone it comes from.
``dsp_config(profile)`` makes a cut-only CamillaDSP configuration of the ducked state. Both take a plain dict, as
``--input`` does, and return plain JSON data. An invalid or unsafe value raises ``AnnouncementEngineError``, whose
message starts with the name of the parameter. Bools, NaN, infinities and texts are no numbers.

Ducking. Only the music is turned down, the speech is never turned up:

* duck_snr = min(0, speech LUFS - target SNR - music LUFS).
* duck_peak is the highest gain <= 0 with 10^(speech peak / 20) + 10^((music peak + duck) / 20) <= 10^(limiter / 20).
  The peaks are added as if they came at the same moment with the same sign, which is the worst case.
* duck = min(duck_snr, duck_peak, a deeper duck_db if one is given).
* Speech margin = speech level at the listener in dBA - ambient noise in dBA. 15 dB pass, 10 dB warn, less fails.

Live microphone, after Boner and Davis, as in ``feedback_margin_advisor``:

* PAG = 20 log10((D0 D1) / (D2 Ds)) - 10 log10(NOM) - FSM + directivity credit.
* NAG = 20 log10(D0 / EAD), and headroom = PAG - NAG. 3 dB pass, 0 dB warn, less is a feedback risk.

D0 is talker to farthest listener, D1 loudspeaker to microphone, D2 loudspeaker to listener, Ds talker to microphone.
D1 is above the fraction bar: a microphone farther from the loudspeaker permits more gain.

Not modeled: reverberation, the frequency response of the room and the loudspeaker, and inter-sample peaks.

Read-only: nothing here plays sound, opens a device, writes a file or applies a setting.
"""
import argparse
import copy
from decimal import Decimal
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
PASS, WARN, FAIL, FEEDBACK_RISK, REFUSED = 'PASS', 'WARN', 'FAIL', 'FEEDBACK_RISK', 'REFUSED'
_RANK = {PASS: 0, WARN: 1, FAIL: 2, FEEDBACK_RISK: 3}

# Hard safety limits.
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, DEFAULT_LIMITER_DBFS = -12.0, -0.1, -1.0
MAX_GAIN_DB = 0.0
MAX_SPEECH_PEAK_DBFS, SAFE_SPEECH_PEAK_DBFS = -1.0, -6.0
MIN_FSM_DB, SAFE_FSM_DB = 3.0, 6.0
MIN_NOTCH_Q, MIN_SPEECH_HPF_HZ = 10.0, 100.0
MAX_DUCK_DEPTH_DB = 60.0

# Thresholds of the verdicts.
SPEECH_MARGIN_PASS_DB, SPEECH_MARGIN_WARN_DB = 15.0, 10.0
FEEDBACK_PASS_DB = 3.0

# The smallest and the largest value of each number, both allowed, and the unit.
_DISTANCE = (0.01, 1000.0, 'm')
_TIME = (0.0, 60_000.0, 'ms')
LIMITS = {
    'music_lufs': (-60.0, 0.0, 'LUFS'), 'music_peak_dbfs': (-60.0, 0.0, 'dBFS'),
    'speech_lufs': (-60.0, 0.0, 'LUFS'), 'speech_peak_dbfs': (-60.0, MAX_SPEECH_PEAK_DBFS, 'dBFS'),
    'target_snr_db': (0.0, 30.0, 'dB'), 'limiter_dbfs': (LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, 'dBFS'),
    'duck_db': (-MAX_DUCK_DEPTH_DB, MAX_GAIN_DB, 'dB'),
    'attack_ms': _TIME, 'hold_ms': _TIME, 'release_ms': _TIME, 'announcement_ms': (0.0, 600_000.0, 'ms'),
    'speech_reference_spl_dba': (30.0, 110.0, 'dBA'), 'ambient_dba': (20.0, 110.0, 'dBA'),
    'd0_m': _DISTANCE, 'd1_m': _DISTANCE, 'd2_m': _DISTANCE, 'ds_m': _DISTANCE, 'ead_m': _DISTANCE,
    'fsm_db': (MIN_FSM_DB, 20.0, 'dB'), 'directivity_credit_db': (0.0, 12.0, 'dB'),
    'speech_hpf_hz': (MIN_SPEECH_HPF_HZ, 400.0, 'Hz'),
    'freq_hz': (100.0, 12_000.0, 'Hz'), 'gain_db': (-24.0, MAX_GAIN_DB, 'dB'), 'q': (MIN_NOTCH_Q, 100.0, ''),
}
MAX_NOM, MAX_NOTCHES, MAX_LABEL = 32, 8, 80
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
MAX_INPUT_BYTES, MAX_INPUT_DEPTH = 64 * 1024, 8

_DUCKING_NEEDED = ('music_lufs', 'music_peak_dbfs', 'speech_lufs', 'speech_peak_dbfs')
_DUCKING_DEFAULTS = {'target_snr_db': 12.0, 'limiter_dbfs': DEFAULT_LIMITER_DBFS, 'attack_ms': 50.0,
                     'hold_ms': 1500.0, 'release_ms': 800.0, 'announcement_ms': 4000.0,
                     'speech_reference_spl_dba': 70.0, 'ambient_dba': 55.0}
_MIC_NEEDED = ('d0_m', 'd1_m', 'd2_m', 'ds_m')
_MIC_DEFAULTS = {'ead_m': 2.0, 'fsm_db': SAFE_FSM_DB, 'directivity_credit_db': 0.0}

SAFETY_NOTE = ('Calculation only: nothing was played or applied. Replace the device placeholders, start with the '
               'volume down and raise it slowly with the microphone open.')

_DOOR = {'music_lufs': -20.0, 'music_peak_dbfs': -6.0, 'speech_lufs': -18.0, 'speech_peak_dbfs': -6.0,
         'speech_reference_spl_dba': 78.0, 'ambient_dba': 60.0}
_WORKBENCH = {'d0_m': 8.0, 'd1_m': 4.0, 'd2_m': 5.0, 'ds_m': 0.5, 'nom': 1, 'ead_m': 2.0, 'fsm_db': 6.0,
              'directivity_credit_db': 4.8}
PRESETS = {
    'tts_door_alert_over_workshop_music': {
        'label': 'TTS door alert over workshop music', 'ducking': _DOOR},
    'backyard_cookout_announcement_duck': {
        'label': 'Announcement over loud music at a cookout',
        'ducking': {'music_lufs': -14.0, 'music_peak_dbfs': -1.0, 'speech_lufs': -16.0, 'speech_peak_dbfs': -6.0,
                    'attack_ms': 80.0, 'hold_ms': 2000.0, 'release_ms': 1200.0,
                    'speech_reference_spl_dba': 75.0, 'ambient_dba': 58.0}},
    'workbench_cardioid_intercom_safe': {
        'label': 'Cardioid intercom microphone at the workbench',
        'ducking': {**_DOOR, 'speech_lufs': -20.0, 'speech_peak_dbfs': -8.0, 'speech_reference_spl_dba': 74.0,
                    'ambient_dba': 56.0},
        'live_mic': _WORKBENCH,
        'filters': {'speech_hpf_hz': 120.0, 'notches': [{'freq_hz': 2500.0, 'q': 14.0, 'gain_db': -6.0}]}},
    'omnidirectional_mic_feedback_howl_risk': {
        'label': 'Three open omni microphones near the loudspeaker', 'ducking': _DOOR,
        'live_mic': {'d0_m': 10.0, 'd1_m': 1.5, 'd2_m': 6.0, 'ds_m': 1.0, 'nom': 3, 'ead_m': 1.5, 'fsm_db': 6.0,
                     'directivity_credit_db': 0.0}},
    # These two are refused on purpose.
    'unsafe_positive_duck_gain': {
        'label': 'Refused: music turned up during speech', 'ducking': {**_DOOR, 'duck_db': 3.0}},
    'unsafe_low_feedback_margin': {
        'label': 'Refused: 1 dB of feedback stability margin', 'ducking': _DOOR,
        'live_mic': {**_WORKBENCH, 'fsm_db': 1.0}},
}


class AnnouncementEngineError(ValueError):
    """A value that cannot be used. ``code`` is stable, ``message`` starts with the name of the parameter."""

    def __init__(self, message, code='invalid_parameter'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def check_number(name, value, label=None):
    """The value as a finite float inside ``LIMITS[name]``. Bools and texts are refused."""
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # false for NaN; exact for any int
        shown = f'{low:g} to {high:g} {unit}'.rstrip()
        raise AnnouncementEngineError(f'{label or name}: must be a number from {shown}')
    return float(value) + 0.0               # no -0.0


def check_nom(value, label='nom'):
    """The number of open microphones, a whole number."""
    if type(value) is not int or not 1 <= value <= MAX_NOM:
        raise AnnouncementEngineError(f'{label}: must be a whole number from 1 to {MAX_NOM}')
    return value


def _fields(value, label, allowed):
    if type(value) is not dict:
        raise AnnouncementEngineError(f'{label}: must be an object')
    unknown = [key for key in value if key not in allowed]
    if unknown:
        raise AnnouncementEngineError(
            f"{label}: unknown field {ascii(unknown[0])[:60]}; allowed: {', '.join(allowed)}", 'unknown_field')
    return value


def _need(value, label, *names):
    for name in names:
        if name not in value:
            raise AnnouncementEngineError(f'{label}{name}: is missing', 'missing_field')


def _numbers(value, label, needed, defaults, extra=()):
    """The checked numbers of a section, with the defaults."""
    _fields(value, label, (*needed, *defaults, *extra))
    _need(value, f'{label}.', *needed)
    return {name: check_number(name, value.get(name, defaults.get(name)), f'{label}.{name}')
            for name in (*needed, *defaults)}


def validate_notches(items, label='filters.notches'):
    """Checked copies of narrow, cut-only filters."""
    if type(items) is not list or len(items) > MAX_NOTCHES:
        raise AnnouncementEngineError(f'{label}: must be a list of 0 to {MAX_NOTCHES} items')
    return [_numbers(item, f'{label}[{index}]', ('freq_hz', 'q', 'gain_db'), {}) for index, item in enumerate(items)]


def validate_profile(profile):
    """A checked, complete copy of a profile. ``live_mic`` is None without a live microphone."""
    _fields(profile, 'profile', ('label', 'ducking', 'live_mic', 'filters'))
    _need(profile, '', 'ducking')
    label = profile.get('label', 'announcement')
    if type(label) is not str or not 1 <= len(label) <= MAX_LABEL or not label.isprintable():
        raise AnnouncementEngineError(f'label: must be a printable text of 1 to {MAX_LABEL} characters')
    ducking = _numbers(profile['ducking'], 'ducking', _DUCKING_NEEDED, _DUCKING_DEFAULTS, ('duck_db',))
    ducking['duck_db'] = check_number('duck_db', profile['ducking'].get('duck_db', 0.0), 'ducking.duck_db')
    mic = None
    if 'live_mic' in profile:
        mic = _numbers(profile['live_mic'], 'live_mic', _MIC_NEEDED, _MIC_DEFAULTS, ('nom',))
        mic['nom'] = check_nom(profile['live_mic'].get('nom', 1), 'live_mic.nom')
    filters = _fields(profile.get('filters', {}), 'filters', ('speech_hpf_hz', 'notches', 'sample_rate_hz'))
    rate = filters.get('sample_rate_hz', 48000)
    if type(rate) is not int or rate not in SAMPLE_RATES:
        raise AnnouncementEngineError(f"filters.sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES))}")
    return {'label': label, 'ducking': ducking, 'live_mic': mic, 'filters': {
        'speech_hpf_hz': check_number('speech_hpf_hz', filters.get('speech_hpf_hz', 120.0), 'filters.speech_hpf_hz'),
        'notches': validate_notches(filters.get('notches', [])), 'sample_rate_hz': rate}}


# ---- ducking -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0


def _down(value, digits=1):
    """Rounded down, for margins in texts and for gains in the configuration."""
    scale = 10 ** digits
    return math.floor(round(value * scale, 5)) / scale + 0.0    # the inner round removes noise as in 1.1 * 10


def _linear(level_db):
    return 10 ** (level_db / 20)


def worst(verdicts):
    return max(verdicts, key=_RANK.__getitem__)


def snr_duck_db(music_lufs, speech_lufs, target_snr_db=12.0):
    """The cut of the music that the speech needs to be ``target_snr_db`` louder; never above 0."""
    music, speech = check_number('music_lufs', music_lufs), check_number('speech_lufs', speech_lufs)
    return min(0.0, speech - check_number('target_snr_db', target_snr_db) - music)


def peak_duck_db(music_peak_dbfs, speech_peak_dbfs, limiter_dbfs=DEFAULT_LIMITER_DBFS):
    """The highest gain <= 0 of the music that keeps the sum of both peaks at or below the limiter.

    None if the speech alone reaches the limiter, so that no gain of the music is low enough.
    """
    music = check_number('music_peak_dbfs', music_peak_dbfs)
    speech = check_number('speech_peak_dbfs', speech_peak_dbfs)
    room = _linear(check_number('limiter_dbfs', limiter_dbfs)) - _linear(speech)
    return min(0.0, 20 * math.log10(room) - music) if room > 0 else None


def peak_sum_dbfs(*levels):
    """Peaks that come at the same moment with the same sign, added as amplitudes."""
    return 20 * math.log10(math.fsum(map(_linear, levels)))


def duck_envelope(duck_db, attack_ms=50.0, hold_ms=1500.0, release_ms=800.0, announcement_ms=4000.0):
    """The gain of the music over time as corner points, linear in dB between them.

    The speech starts when the attack is over, so that no word is spoken over music that is still loud.
    """
    duck = check_number('duck_db', duck_db)
    start = check_number('attack_ms', attack_ms)
    end = start + check_number('announcement_ms', announcement_ms)
    release = end + check_number('hold_ms', hold_ms)
    stop = release + check_number('release_ms', release_ms)
    points = ((0.0, 0.0), (start, duck), (release, duck), (stop, 0.0))
    return {'speech_start_ms': start, 'speech_end_ms': end, 'total_ms': stop,
            'points': [{'time_ms': time, 'gain_db': _tidy(gain)} for time, gain in points]}


def envelope_gain_db(envelope, time_ms):
    """The gain of the music at a moment of an envelope."""
    points = envelope['points']
    if not points[0]['time_ms'] <= time_ms < points[-1]['time_ms']:
        return 0.0
    for left, right in zip(points, points[1:]):
        if left['time_ms'] <= time_ms < right['time_ms']:
            share = (time_ms - left['time_ms']) / (right['time_ms'] - left['time_ms'])
            return left['gain_db'] + share * (right['gain_db'] - left['gain_db'])
    return 0.0


def _ducking(values):
    """(report of the ducking, exact duck or None if no duck is enough)."""
    speech_peak, limiter = values['speech_peak_dbfs'], values['limiter_dbfs']
    by_snr = snr_duck_db(values['music_lufs'], values['speech_lufs'], values['target_snr_db'])
    by_peak = peak_duck_db(values['music_peak_dbfs'], speech_peak, limiter)
    duck = min(by_snr, values['duck_db'], 0.0 if by_peak is None else by_peak)
    problem, advice = None, []
    if speech_peak > limiter:
        problem = 'speech_exceeds_limiter'
        advice.append(f'The speech alone peaks above the limiter. Turn the speech down by '
                      f'{-_down(limiter - speech_peak):.1f} dB or more; no duck of the music can help.')
    elif by_peak is None or duck < -MAX_DUCK_DEPTH_DB:
        problem = 'duck_too_deep'
        advice.append(f'The music would need a cut of more than {MAX_DUCK_DEPTH_DB:g} dB. Pause it, or change the '
                      'levels of the speech.')
    margin = values['speech_reference_spl_dba'] - values['ambient_dba']
    audible = PASS if margin >= SPEECH_MARGIN_PASS_DB else WARN if margin >= SPEECH_MARGIN_WARN_DB else FAIL
    if audible != PASS:
        advice.append(f'The speech is {margin:.1f} dB above the ambient noise; {SPEECH_MARGIN_PASS_DB:g} dB are good. '
                      'Lower the noise or bring a loudspeaker closer to the listener.')
    hot = speech_peak > SAFE_SPEECH_PEAK_DBFS
    if hot and problem != 'speech_exceeds_limiter':
        advice.append(f'The speech peaks above {SAFE_SPEECH_PEAK_DBFS:g} dBFS. Turn it down for a safe headroom.')
    total = peak_sum_dbfs(speech_peak, values['music_peak_dbfs'] + duck)
    report = {
        'verdict': worst([FAIL if problem else WARN if hot else PASS, audible]), 'problem': problem,
        'speech_exceeds_limiter': problem == 'speech_exceeds_limiter',
        'duck_snr_db': _tidy(by_snr), 'duck_peak_db': None if by_peak is None else _tidy(by_peak),
        'duck_db': _tidy(duck),
        'achieved_snr_db': _tidy(values['speech_lufs'] - (values['music_lufs'] + duck)),
        'peak_sum_dbfs': _tidy(total), 'limiter_headroom_db': _tidy(limiter - total),
        'speech_margin': {'verdict': audible, 'speech_spl_dba': values['speech_reference_spl_dba'],
                          'ambient_dba': values['ambient_dba'], 'margin_db': _tidy(margin)},
        'envelope': None if problem else duck_envelope(duck, **{name: values[name] for name in (
            'attack_ms', 'hold_ms', 'release_ms', 'announcement_ms')}),
        'advice': advice}
    return report, None if problem else duck


# ---- live microphone -----------------------------------------------------------------------------
def potential_acoustic_gain_db(d0_m, d1_m, d2_m, ds_m, nom=1, fsm_db=SAFE_FSM_DB, directivity_credit_db=0.0):
    """PAG: the gain that the layout permits with the stability margin ``fsm_db``."""
    d0, d1, d2, ds = (check_number(name, value) for name, value in zip(_MIC_NEEDED, (d0_m, d1_m, d2_m, ds_m)))
    return (20 * math.log10(d0 * d1 / (d2 * ds)) - 10 * math.log10(check_nom(nom)) - check_number('fsm_db', fsm_db)
            + check_number('directivity_credit_db', directivity_credit_db))


def needed_acoustic_gain_db(d0_m, ead_m):
    """NAG: the gain that lets the farthest listener hear the talker as from ``ead_m``. Below 0 no PA is needed."""
    return 20 * math.log10(check_number('d0_m', d0_m) / check_number('ead_m', ead_m))


def _feedback(mic):
    pag = potential_acoustic_gain_db(**{name: value for name, value in mic.items() if name != 'ead_m'})
    nag = needed_acoustic_gain_db(mic['d0_m'], mic['ead_m'])
    headroom = pag - nag
    verdict = PASS if headroom >= FEEDBACK_PASS_DB else WARN if headroom >= 0 else FEEDBACK_RISK
    longest_ds = mic['ds_m'] * 10 ** ((headroom - FEEDBACK_PASS_DB) / 20)
    advice = []
    if verdict != PASS:
        near = _down(longest_ds, 2)
        advice.append('Move the talker closer to the microphone (reduce Ds)' + (
            f': {near:.2f} m or less passes.' if near >= 0.02 else '. That alone is not enough here.'))
        if mic['directivity_credit_db'] == 0:
            advice.append('Use a directional (cardioid) microphone with its back to the loudspeaker.')
        if mic['nom'] > 1:
            advice.append(f"Reduce the open microphones: one instead of {mic['nom']} gives "
                          f"{10 * math.log10(mic['nom']):.1f} dB.")
        advice.append('Move the microphone farther from the loudspeaker (increase D1).')
    if mic['fsm_db'] < SAFE_FSM_DB:
        advice.append(f'A stability margin below {SAFE_FSM_DB:g} dB can ring. Plan with {SAFE_FSM_DB:g} dB or more.')
        verdict = worst([verdict, WARN])
    return {'verdict': verdict, 'pag_db': _tidy(pag), 'nag_db': _tidy(nag), 'feedback_headroom_db': _tidy(headroom),
            'nom_loss_db': _tidy(10 * math.log10(mic['nom'])), 'fsm_db': mic['fsm_db'],
            'max_ds_for_pass_m': _tidy(longest_ds), 'advice': advice}


# ---- configuration -------------------------------------------------------------------------------
def _build(filters, duck, limiter):
    """The configuration while the music is ducked: music on the inputs 0 and 1, speech on input 2."""
    duck = _down(duck, 4)
    # Speech and music are summed. Without this trim, full-scale inputs would add up to more than 0 dB.
    trim = _down(-20 * math.log10(1 + _linear(duck)), 4)
    speech = {'speech_highpass': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': filters['speech_hpf_hz'], 'order': 2}}}
    for index, item in enumerate(filters['notches'], 1):
        speech[f'speech_notch_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    return {
        'devices': {
            'samplerate': filters['sample_rate_hz'], 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 3, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': {
            'music_duck': {'type': 'Gain', 'parameters': {'gain': duck, 'scale': 'dB'}}, **speech,
            # A soft clipper would already bend the wave below the limit; the peaks are planned to stay below it.
            'output_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}},
        'mixers': {'announcement_mix': {
            'channels': {'in': 3, 'out': 2}, 'labels': ['left', 'right'],
            'mapping': [{'dest': output, 'sources': [{'channel': output, 'gain': trim}, {'channel': 2, 'gain': trim}]}
                        for output in (0, 1)]}},
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['music_duck']},
                     {'type': 'Filter', 'channels': [2], 'names': list(speech)},
                     {'type': 'Mixer', 'name': 'announcement_mix'},
                     {'type': 'Filter', 'channels': [0, 1], 'names': ['output_limiter']}]}


def _scalar(value):
    # A JSON string is a YAML string as well. Some YAML readers take 1e-05 for a text, so no exponent is written.
    if isinstance(value, (str, bool)):
        return json.dumps(value)
    if not math.isfinite(value):
        raise AnnouncementEngineError('yaml: a number must be finite')
    return format(Decimal(repr(value)), 'f')


def to_yaml(value, indent=0):
    """Block YAML of dicts, lists, texts, bools and numbers, in the order given."""
    pad, lines = ' ' * indent, []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict) or isinstance(item, list) and any(isinstance(part, dict) for part in item):
                lines += [f'{pad}{key}:', to_yaml(item, indent + 2)]
            elif isinstance(item, list):
                lines.append(f"{pad}{key}: [{', '.join(map(_scalar, item))}]")
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        lines += [f'{pad}- {to_yaml(item, indent + 2).lstrip()}' for item in value]
    return '\n'.join(lines)


def _dsp(checked, duck, verdict):
    config = _build(checked['filters'], duck, checked['ducking']['limiter_dbfs'])
    lint = lint_dsp_config(config)
    if lint['verdict'] != 'pass' or lint['warnings']:
        reason = [*lint['violations'], *lint['warnings']][:1]
        raise AnnouncementEngineError(f'dsp: the configuration is not safe: {ascii(reason)[:300]}', 'unsafe_config')
    head = ['# Cut-only announcement mix, by garage_audio.pa_announcement_ducking_engine.',
            '# This is the ducked state, for the time of the announcement. Inputs: 0 and 1 music, 2 speech.',
            '# Replace the device placeholders. Start with the volume down.', f'# Verdict: {verdict}']
    if verdict == FEEDBACK_RISK:
        head.append('# DANGER OF HOWLING: keep the microphone muted until the layout passes.')
    trim = config['mixers']['announcement_mix']['mapping'][0]['sources'][0]['gain']
    return {'mix_trim_db': trim, 'config': config, 'yaml': '\n'.join([*head, '---', to_yaml(config), '']),
            'lint': {'verdict': lint['verdict'], 'violations': len(lint['violations']),
                     'warnings': len(lint['warnings'])}}


# ---- reports -------------------------------------------------------------------------------------
def analyze(profile):
    """The judged announcement. ``dsp`` is None if no duck of the music is enough."""
    checked = validate_profile(profile)
    ducking, duck = _ducking(checked['ducking'])
    feedback = None if checked['live_mic'] is None else _feedback(checked['live_mic'])
    verdict = worst([ducking['verdict'], *([feedback['verdict']] if feedback else [])])
    return {'schema_version': SCHEMA_VERSION, 'action': 'analyze', 'label': checked['label'], 'verdict': verdict,
            'ducking': ducking, 'feedback': feedback,
            'dsp': None if duck is None else _dsp(checked, duck, verdict), 'inputs': checked, 'note': SAFETY_NOTE}


def dsp_config(profile):
    """{'mix_trim_db', 'config', 'yaml', 'lint'} of a profile; refused if no duck of the music is enough."""
    report = analyze(profile)
    if report['dsp'] is None:
        raise AnnouncementEngineError(f"ducking: no safe configuration exists: {report['ducking']['problem']}",
                                      'no_safe_config')
    return report['dsp']


def get_preset(name):
    """A copy of the profile of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise AnnouncementEngineError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_name')
    return copy.deepcopy(PRESETS[name])


def list_presets():
    """Every preset with its verdict; REFUSED for the unsafe ones."""
    rows = []
    for name in PRESETS:
        profile = get_preset(name)
        try:
            verdict = analyze(profile)['verdict']
        except AnnouncementEngineError:
            verdict = REFUSED
        rows.append({'name': name, 'label': profile['label'], 'verdict': verdict})
    return {'schema_version': SCHEMA_VERSION, 'action': 'presets', 'presets': rows}


# ---- input ---------------------------------------------------------------------------------------
def parse_json(data):
    """JSON from bytes, with limits on size and depth, and without duplicate names, NaN or infinities."""
    def refuse(text):
        raise AnnouncementEngineError(f'input: {text}', 'invalid_input')

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            refuse('a name is there twice in one object')
        return result

    def depth(value):
        parts = value.values() if isinstance(value, dict) else value if isinstance(value, list) else None
        return 0 if parts is None else 1 + max(map(depth, parts), default=0)

    if len(data) > MAX_INPUT_BYTES:
        refuse(f'must be {MAX_INPUT_BYTES} bytes or less')
    try:
        value = json.loads(data.decode('utf-8'), object_pairs_hook=pairs,
                           parse_constant=lambda name: refuse(f'{name} is not allowed'))
        deep = depth(value) > MAX_INPUT_DEPTH
    except AnnouncementEngineError:
        raise
    except (ValueError, RecursionError):
        refuse('is not valid JSON in UTF-8')
    if deep:
        refuse(f'must not be nested deeper than {MAX_INPUT_DEPTH} levels')
    return value


def read_input(path):
    """The JSON of a file, or of stdin for '-'."""
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError, AttributeError) as error:      # a NUL in the name; stdin is None
        reason = getattr(error, 'strerror', None) or 'not readable'
        raise AnnouncementEngineError(f'input: cannot be read ({reason})', 'input_unreadable') from None
    return parse_json(data)


# ---- command line --------------------------------------------------------------------------------
def _presets_text(report):
    return '\n'.join(f"{row['name']:<40}{row['verdict']:<15}{row['label']}" for row in report['presets'])


def _analyze_text(report):
    duck, inputs = report['ducking'], report['inputs']['ducking']
    by_peak = 'not possible' if duck['duck_peak_db'] is None else f"{duck['duck_peak_db']:.2f} dB"
    speech = duck['speech_margin']
    lines = [f"{report['verdict']}: {report['label']}", f"Ducking: {duck['verdict']}",
             f"  music gain {duck['duck_db']:.2f} dB (for the SNR {duck['duck_snr_db']:.2f} dB, for the peaks {by_peak})",
             f"  speech over music {duck['achieved_snr_db']:.2f} dB, target {inputs['target_snr_db']:g} dB",
             f"  peak sum {duck['peak_sum_dbfs']:.2f} dBFS, limiter {inputs['limiter_dbfs']:g} dBFS, "
             f"headroom {duck['limiter_headroom_db']:.2f} dB",
             f"  speech {speech['speech_spl_dba']:g} dBA, ambient {speech['ambient_dba']:g} dBA, "
             f"margin {_down(speech['margin_db']):.1f} dB ({speech['verdict']})"]
    if duck['envelope']:
        points = ' -> '.join(f"{item['time_ms']:g} ms {item['gain_db']:.2f} dB" for item in duck['envelope']['points'])
        lines.append(f'  envelope {points}')
    if report['feedback']:
        item = report['feedback']
        lines += [f"Live microphone: {item['verdict']}",
                  f"  PAG {item['pag_db']:.2f} dB, NAG {item['nag_db']:.2f} dB, "
                  f"headroom {_down(item['feedback_headroom_db']):+.1f} dB, FSM {item['fsm_db']:g} dB"]
    if report['dsp']:
        lines.append(f"DSP: cut-only, lint {report['dsp']['lint']['verdict']}, "
                     f"mix trim {report['dsp']['mix_trim_db']:.2f} dB")
    advice = [*duck['advice'], *(report['feedback'] or {'advice': []})['advice']]
    return '\n'.join([*lines, *(f'Advice: {text}' for text in advice), report['note']])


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
            raise AnnouncementEngineError('output: cannot be written', 'output_failed') from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(' '.join(message.split()))
        self.exit(2)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.pa_announcement_ducking_engine', allow_abbrev=False,
                     description='Cut-only music ducking for announcements, and PAG/NAG feedback safety. Read-only.',
                     epilog='Exit codes: 0 PASS or WARN, 1 FAIL or FEEDBACK_RISK, 2 invalid or unsafe input.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help='a built-in set-up; see --list-presets')
    source.add_argument('--input', metavar='FILE', help='a set-up as JSON, or - for stdin')
    source.add_argument('--list-presets', action='store_true', help='list the built-in set-ups with their verdicts')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--yaml', action='store_true', help='print the CamillaDSP configuration; nothing is applied')
    return parser


def main(argv=None):
    """Print the report of a set-up. 0 is PASS or WARN, 1 FAIL or FEEDBACK_RISK, 2 invalid or unsafe input."""
    options = _parser().parse_args(argv)
    try:
        if options.list_presets:
            if options.yaml:
                raise AnnouncementEngineError('yaml: cannot be combined with list-presets', 'conflict')
            report, render = list_presets(), _presets_text
        else:
            profile = get_preset(options.preset) if options.preset is not None else read_input(options.input)
            report, render = analyze(profile), _analyze_text
        if options.yaml:
            text = dsp_config(profile)['yaml'].rstrip('\n')
        else:
            text = json.dumps(report, indent=2, allow_nan=False) if options.json else render(report)
        _emit(text)
        return 1 if report.get('verdict') in (FAIL, FEEDBACK_RISK) else 0
    except AnnouncementEngineError as error:
        try:
            if options.json and error.code != 'output_failed':
                _emit(json.dumps({'error': error_payload(error)}, indent=2, allow_nan=False))
                return 2
        except AnnouncementEngineError as second:
            error = second
        _complain(error.message)
        return 2
    except KeyboardInterrupt:               # such as at --input - without a pipe
        return 130


if __name__ == '__main__':
    sys.exit(main())
