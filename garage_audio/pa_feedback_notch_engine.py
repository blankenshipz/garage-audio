"""Live-microphone PA feedback ring-out, PAG/NAG stability and cut-only notch engine for garages (stdlib only).

``analyze(preset=None, **values)`` takes the fields of ``FIELDS`` and returns a plain JSON report: the gain of the layout,
the stability of the loop before and after the notches, the notch bank and the flags. ``emit_yaml(report)`` gives the
CamillaDSP configuration for it. The formulas are also there on their own. Every invalid or unsafe value raises
``PaFeedbackNotchError``, a ``ValueError``; the command line then ends with exit code 2.

Layout: D0 is talker to listener, D1 microphone to loudspeaker, D2 loudspeaker to listener, Ds talker to microphone.

* Critical distance (Sabine, diffuse field, source with Q = 1): Dc = 0.057 * sqrt(V / RT60), V in m^3 and RT60 in s.
  It is reported and does not change PAG. With D1 beyond Dc the microphone hears mostly diffuse sound, and its null
  helps less than calculated; the notes say so.
* Polar response: r(theta) = a + (1 - a) cos(theta), with a = 1 for omnidirectional, 0.5 for cardioid (null at 180
  degrees) and 0.366 for supercardioid (null at 125.3 degrees). Theta is 0 with the loudspeaker in front of the
  microphone. ``polar_response_db`` = 20 log10(|r|), zero or negative, with a floor of -30 dB. ``polar_rejection_db`` is
  its magnitude. PAG credits at most 12 dB of it, as ``feedback_margin_advisor`` does, because real nulls fill up.
* PAG = 20 log10(D0) + 20 log10(D1) - 20 log10(Ds) - 20 log10(D2) - 10 log10(NOM) - FSM + credited rejection, with FSM
  the target margin. Every doubling of the open microphones (NOM) costs 3.01 dB. This is the free-field PAG of
  ``feedback_margin_advisor``.
* NAG = 20 log10(D0 / Ds): the listener hears the talker as loud as the microphone does. (``feedback_margin_advisor``
  uses an equivalent acoustic distance instead of Ds, which asks for less.) Headroom = PAG - NAG.
* Pre-notch FSM = -max(loop gain) over all peaks. A loop gain of 0 dB oscillates. Post-notch FSM = -max(residual).
* GBF = PAG at an FSM of 0 dB + (post-notch FSM - pre-notch FSM). The trim is not in it: it lowers the gain and does not
  raise what is possible.

Notches: every peak with a loop gain above -FSM_target needs one. The worst get one first, up to ``max_notches``:

* gain = max(max_notch_cut_db, -(loop gain + FSM_target)), rounded down to 0.01 dB. Never above 0 dB.
* Q = freq / bandwidth, clamped to 4 to 25.
* Residual at each peak = loop gain + the sum of all RBJ peaking responses there, at 48 kHz. With A = 10^(gain / 40),
  w = 2 pi f0 / rate and alpha = sin(w) / (2 Q):
  H(z) = ((1 + alpha A) - 2 cos(w) z^-1 + (1 - alpha A) z^-2) / ((1 + alpha / A) - 2 cos(w) z^-1 + (1 - alpha / A) z^-2).
  The high-pass is left out, so residuals of low peaks are on the cautious side.
* If a residual is still above -FSM_target, the shortfall is taken off the whole microphone gain: a broadband trim of
  0 dB or less, with the flag BROADBAND_TRIM_REQUIRED. The emitted configuration contains this trim as a Gain filter.

PA_LOOP_STABLE means post-notch FSM - trim >= target, so it counts the trim: together with BROADBAND_TRIM_REQUIRED it
holds only with the trim applied. It describes the treated loop, also when the untreated one runs away.

The configuration is a Butterworth high-pass, the notches, the trim if there is one, and the Limiter as the last step. It
is only given out if ``dsp_linter`` finds no violation and no warning. Read-only: nothing here plays or applies anything.
"""
from __future__ import annotations

import argparse
import cmath
import json
import math
import re
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
SAMPLE_RATE_HZ = 48000
CRITICAL_DISTANCE_FACTOR = 0.057
PATTERNS = {'cardioid': 0.5, 'supercardioid': 0.366, 'omnidirectional': 1.0}
POLAR_FLOOR_DB = -30.0
CREDITED_REJECTION_LIMIT_DB = 12.0
Q_MIN, Q_MAX = 4.0, 25.0
HPF_ORDER = 4
MAX_NOM, MAX_PEAKS = 128, 256
MANY_NOTCHES = 6
IN_FRONT_DEG = 60.0
STEP_DB = 0.01
TOLERANCE_DB = 1e-9

# The smallest and largest accepted value, both allowed, and the unit.
LIMITS = {
    'd0_m': (0.001, 1000.0, 'm'), 'd1_m': (0.001, 1000.0, 'm'), 'd2_m': (0.001, 1000.0, 'm'),
    'ds_m': (0.001, 1000.0, 'm'), 'angle_deg': (0.0, 180.0, 'degrees'), 'room_volume_m3': (0.1, 1e6, 'm^3'),
    'rt60_s': (0.01, 60.0, 's'), 'target_fsm_db': (3.0, 30.0, 'dB'), 'max_notch_cut_db': (-60.0, 0.0, 'dB'),
    'vocal_hpf_hz': (40.0, 300.0, 'Hz'), 'limiter_db': (-12.0, -0.1, 'dBFS')}
PEAK_LIMITS = {'freq_hz': (20.0, 20000.0, 'Hz'), 'loop_gain_db': (-200.0, 60.0, 'dB'),
               'bandwidth_hz': (0.01, 20000.0, 'Hz')}
WHOLE = {'nom': (1, MAX_NOM), 'max_notches': (1, 12)}
DEFAULTS = {'nom': 1, 'target_fsm_db': 6.0, 'max_notches': 8, 'max_notch_cut_db': -12.0, 'vocal_hpf_hz': 100.0,
            'limiter_db': -1.0, 'allow_positive_notch_boost': False}
FIELDS = ('polar_pattern', *LIMITS, *WHOLE, 'peaks', 'allow_positive_notch_boost')

_KARAOKE = {
    'polar_pattern': 'cardioid', 'd0_m': 4.0, 'd1_m': 2.0, 'd2_m': 3.0, 'ds_m': 0.05, 'angle_deg': 120.0,
    'room_volume_m3': 90.0, 'rt60_s': 1.2, 'nom': 1,
    'peaks': [(400.0, -11.0, 60.0), (1250.0, -2.0, 90.0), (2800.0, -1.0, 160.0)]}
PRESETS = {
    'cardioid_pa_rear_of_speakers_stable': {
        'description': 'cardioid behind the PA line with the speakers in its null: nothing rings',
        'polar_pattern': 'cardioid', 'd0_m': 8.0, 'd1_m': 4.0, 'd2_m': 5.0, 'ds_m': 0.05, 'angle_deg': 180.0,
        'room_volume_m3': 120.0, 'rt60_s': 0.8, 'nom': 1,
        'peaks': [(315.0, -14.0, 40.0), (1600.0, -12.5, 110.0), (3150.0, -15.0, 200.0)]},
    'garage_karaoke_2_ringing_modes': {
        'description': 'karaoke in a concrete garage with two ringing modes', **_KARAOKE},
    'omni_talkback_severe_feedback_runaway': {
        'description': 'open omnidirectional talkback microphone in front of the speaker: it howls',
        'polar_pattern': 'omnidirectional', 'd0_m': 6.0, 'd1_m': 1.0, 'd2_m': 5.0, 'ds_m': 0.4, 'angle_deg': 30.0,
        'room_volume_m3': 90.0, 'rt60_s': 1.8, 'nom': 1,
        'peaks': [(900.0, 3.0, 70.0), (2100.0, 1.0, 150.0), (3600.0, -2.0, 220.0)]},
    'multi_mic_panel_4_open_mics_trim': {
        'description': 'panel with four open microphones and more ringing modes than notches',
        'polar_pattern': 'supercardioid', 'd0_m': 7.0, 'd1_m': 2.5, 'd2_m': 5.0, 'ds_m': 0.3, 'angle_deg': 125.0,
        'room_volume_m3': 150.0, 'rt60_s': 1.5, 'nom': 4,
        'peaks': [(250.0, -3.0, 25.0), (400.0, -1.5, 35.0), (630.0, -0.5, 50.0), (1000.0, -2.0, 80.0),
                  (1600.0, -1.0, 120.0), (2200.0, -2.5, 150.0), (3000.0, -0.8, 200.0), (4100.0, -3.5, 260.0),
                  (5600.0, -4.0, 350.0), (7500.0, -4.5, 450.0)]},
    'unsafe_positive_notch_boost': {
        'description': 'asks for boosting filters: refused', **_KARAOKE, 'allow_positive_notch_boost': True},
    'unsafe_limiter_0db': {
        'description': 'asks for a limiter at 0 dBFS: refused', **_KARAOKE, 'limiter_db': 0.0},
}
DEFAULT_PRESET = 'garage_karaoke_2_ringing_modes'
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and does not replace a careful sound '
               'check. Raise the microphone gain slowly from zero, keep a hand on the mute and ears away from the speakers.')


class PaFeedbackNotchError(ValueError):
    """An invalid or unsafe value was refused."""


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits=None):
    low, high, unit = limits or LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails the comparison
        raise PaFeedbackNotchError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0               # no -0.0


def _whole(value, name):
    low, high = WHOLE[name]
    if type(value) is not int or not low <= value <= high:
        raise PaFeedbackNotchError(f'{name}: must be a whole number from {low} to {high}')
    return value


def _pattern(value):
    if type(value) is not str or value not in PATTERNS:
        raise PaFeedbackNotchError(f"polar_pattern: must be one of {', '.join(PATTERNS)}")
    return value


def _peaks(value):
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= MAX_PEAKS:
        raise PaFeedbackNotchError(f'peaks: must be a list of 1 to {MAX_PEAKS} (freq_hz, loop_gain_db, bandwidth_hz)')
    found = []
    for index, peak in enumerate(value):
        if not isinstance(peak, (list, tuple)) or len(peak) != 3:
            raise PaFeedbackNotchError(f'peaks[{index}]: must be (freq_hz, loop_gain_db, bandwidth_hz)')
        found.append(tuple(_number(item, f'peaks[{index}].{name}', limits)
                           for item, (name, limits) in zip(peak, PEAK_LIMITS.items())))
    return found


def _setup(preset, values):
    if preset is not None and (type(preset) is not str or preset not in PRESETS):
        raise PaFeedbackNotchError(f"preset: must be one of {', '.join(PRESETS)}")
    unknown = [name for name in values if name not in FIELDS]
    if unknown:
        raise PaFeedbackNotchError(f"unknown field: {', '.join(unknown)}")
    merged = {**DEFAULTS, **(PRESETS[preset] if preset else {}), **values}
    missing = [name for name in FIELDS if name not in merged]
    if missing:
        raise PaFeedbackNotchError(f"required: {', '.join(missing)}")
    if merged['allow_positive_notch_boost'] is not False:
        raise PaFeedbackNotchError('allow_positive_notch_boost: must be False; a boost in the loop feeds the howl')
    return {'polar_pattern': _pattern(merged['polar_pattern']),
            **{name: _number(merged[name], name) for name in LIMITS},
            **{name: _whole(merged[name], name) for name in WHOLE},
            'peaks': _peaks(merged['peaks']), 'allow_positive_notch_boost': False}


# ---- layout --------------------------------------------------------------------------------------
def critical_distance_m(room_volume_m3, rt60_s):
    """Dc = 0.057 * sqrt(V / RT60) in metres."""
    return CRITICAL_DISTANCE_FACTOR * math.sqrt(_number(room_volume_m3, 'room_volume_m3') / _number(rt60_s, 'rt60_s'))


def polar_response_db(polar_pattern, angle_deg):
    """20 log10(|a + (1 - a) cos(angle)|): 0 dB at the front, never below -30 dB."""
    a = PATTERNS[_pattern(polar_pattern)]
    response = abs(a + (1 - a) * math.cos(math.radians(_number(angle_deg, 'angle_deg'))))
    return min(0.0, 20 * math.log10(max(response, 10 ** (POLAR_FLOOR_DB / 20))))


def polar_rejection_db(polar_pattern, angle_deg):
    """The magnitude of ``polar_response_db``, 0 to 30 dB."""
    return -polar_response_db(polar_pattern, angle_deg) + 0.0


def nom_penalty_db(nom):
    """10 log10(NOM), 3.01 dB for every doubling."""
    return 10 * math.log10(_whole(nom, 'nom'))


def _pag(d0, d1, d2, ds, nom, fsm, rejection):
    return 20 * math.log10(d0 * d1 / (ds * d2)) - nom_penalty_db(nom) - fsm + min(CREDITED_REJECTION_LIMIT_DB, rejection)


def pag_db(d0_m, d1_m, d2_m, ds_m, nom=1, target_fsm_db=6.0, polar_pattern='omnidirectional', angle_deg=0.0):
    """The potential acoustic gain with the target margin kept."""
    distances = [_number(value, name) for value, name in
                 ((d0_m, 'd0_m'), (d1_m, 'd1_m'), (d2_m, 'd2_m'), (ds_m, 'ds_m'))]
    return _pag(*distances, nom, _number(target_fsm_db, 'target_fsm_db'), polar_rejection_db(polar_pattern, angle_deg))


def nag_db(d0_m, ds_m):
    """20 log10(D0 / Ds)."""
    return 20 * math.log10(_number(d0_m, 'd0_m') / _number(ds_m, 'ds_m'))


# ---- notches -------------------------------------------------------------------------------------
def peaking_db(at_hz, freq_hz, gain_db, q, rate=SAMPLE_RATE_HZ):
    """The magnitude in dB of the RBJ peaking biquad at a frequency."""
    omega, size = 2 * math.pi * freq_hz / rate, 10 ** (gain_db / 40)
    alpha, middle = math.sin(omega) / (2 * q), -2 * math.cos(omega)
    z = cmath.exp(-2j * math.pi * at_hz / rate)
    top = (1 + alpha * size) + middle * z + (1 - alpha * size) * z * z
    bottom = (1 + alpha / size) + middle * z + (1 - alpha / size) * z * z
    return 20 * math.log10(abs(top) / abs(bottom))


def _round_down(value):
    """The next lower multiple of 0.01 dB, so that a cut is never too small after rounding."""
    return round(math.floor(value / STEP_DB + 1e-8) * STEP_DB, 2) + 0.0


def design_notches(peaks, target_fsm_db=6.0, max_notches=8, max_notch_cut_db=-12.0):
    """The cut-only notches for the worst peaks above -target, the worst first."""
    target, cap = _number(target_fsm_db, 'target_fsm_db'), _number(max_notch_cut_db, 'max_notch_cut_db')
    ringing = sorted((peak for peak in _peaks(peaks) if peak[1] > -target + TOLERANCE_DB), key=lambda peak: -peak[1])
    notches = []
    for freq, gain, width in ringing[:_whole(max_notches, 'max_notches')]:
        wanted = _round_down(-(gain + target))
        q = freq / width
        notches.append({'freq_hz': round(freq, 6), 'gain_db': min(0.0, max(cap, wanted)),
                        'q': round(min(Q_MAX, max(Q_MIN, q)), 4), 'q_clamped': not Q_MIN <= q <= Q_MAX,
                        'depth_capped': wanted < cap, 'loop_gain_db': gain})
    return notches, len(ringing)


def residual_db(peak, notches):
    """The loop gain that is left of one peak after all notches."""
    return peak[1] + sum(peaking_db(peak[0], notch['freq_hz'], notch['gain_db'], notch['q']) for notch in notches)


# ---- analysis ------------------------------------------------------------------------------------
def _tidy(value):
    if isinstance(value, dict):
        return {key: _tidy(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_tidy(item) for item in value]
    return round(value, 6) + 0.0 if type(value) is float else value


def analyze(preset=None, **values):
    """The report of one layout and its loop peaks. Given values win over those of the preset."""
    setup = _setup(preset, values)
    target, peaks = setup['target_fsm_db'], setup['peaks']
    distances = [setup[name] for name in ('d0_m', 'd1_m', 'd2_m', 'ds_m')]
    pattern, angle, nom = setup['polar_pattern'], setup['angle_deg'], setup['nom']
    rejection = polar_rejection_db(pattern, angle)
    dc = critical_distance_m(setup['room_volume_m3'], setup['rt60_s'])
    pag = _pag(*distances, nom, target, rejection)
    nag = nag_db(setup['d0_m'], setup['ds_m'])

    notches, needed = design_notches(peaks, target, setup['max_notches'], setup['max_notch_cut_db'])
    residuals = [residual_db(peak, notches) for peak in peaks]
    pre, post = -max(peak[1] for peak in peaks), -max(residuals)
    shortfall = target - post
    trim = _round_down(-shortfall) if shortfall > TOLERANCE_DB else 0.0
    final = post - trim

    flags = [name for name, active in (
        ('FEEDBACK_RUNAWAY_IMMINENT', pre <= 0),
        ('LOW_STABILITY_MARGIN_WARN', pre < target),
        ('OMNI_MIC_HIGH_RING_RISK', pattern == 'omnidirectional'),
        ('MIC_IN_FRONT_OF_SPEAKER_WARN', angle < IN_FRONT_DEG),
        ('EXCESSIVE_NOTCH_COUNT_WARN', needed > MANY_NOTCHES),
        ('BROADBAND_TRIM_REQUIRED', trim < 0),
        ('PA_LOOP_STABLE', final >= target - TOLERANCE_DB)) if active]

    notes = []
    if setup['d1_m'] > dc:
        notes.append(f"The loudspeaker is beyond the critical distance ({setup['d1_m']:g} m > {dc:.2f} m): the microphone "
                     'hears mostly diffuse sound, so its null helps less than calculated.')
    if pag < nag:
        notes.append('PAG is below NAG: the layout cannot give the listener the level at the microphone with the target margin.')
    if trim < 0:
        notes.append(f'PA_LOOP_STABLE holds only with the {trim:.2f} dB trim, which the emitted configuration contains.')
    if any(notch['q_clamped'] for notch in notches):
        notes.append('A Q was clamped to 4 to 25: the notch is not as wide as the peak. Ring out again to check the skirts.')
    return _tidy({
        'schema_version': SCHEMA_VERSION, 'kind': 'pa_feedback_notch', 'preset': preset, 'overrides': sorted(values),
        'applied': False,
        'inputs': setup, 'critical_distance_m': dc, 'mic_beyond_critical_distance': setup['d1_m'] > dc,
        'polar_response_db': -rejection, 'polar_rejection_db': rejection,
        'polar_rejection_credited_db': min(CREDITED_REJECTION_LIMIT_DB, rejection),
        'nom_penalty_db': nom_penalty_db(nom), 'pag_db': pag, 'nag_db': nag, 'headroom_db': pag - nag,
        'pre_notch_fsm_db': pre, 'post_notch_fsm_db': post, 'notch_improvement_db': post - pre,
        'gbf_db': pag + target + post - pre, 'notches_needed': needed, 'notches': notches,
        'residual_peaks': [{'freq_hz': peak[0], 'loop_gain_db': peak[1], 'residual_db': left}
                           for peak, left in zip(peaks, residuals)],
        'broadband_trim_db': trim, 'post_trim_fsm_db': final, 'flags': flags, 'notes': notes, 'safety_note': SAFETY_NOTE})


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(report):
    """The configuration of a report of ``analyze`` as a dict. Device names are placeholders."""
    setup = report['inputs']
    filters = {'vocal_highpass': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': setup['vocal_hpf_hz'], 'order': HPF_ORDER}}}
    for index, notch in enumerate(report['notches'], 1):
        if not notch['gain_db'] <= 0:
            raise PaFeedbackNotchError('notch: the gain must be 0 dB or below')
        filters[f'feedback_notch_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': notch['freq_hz'], 'gain': notch['gain_db'], 'q': notch['q']}}
    if report['broadband_trim_db'] < 0:
        filters['broadband_trim'] = {'type': 'Gain', 'parameters': {
            'gain': report['broadband_trim_db'], 'inverted': False, 'mute': False}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _number(setup['limiter_db'], 'limiter_db'), 'soft_clip': False}}
    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 256, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 1, 'device': 'hw:Loopback,1', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:0', 'format': 'S32_LE'}},
        'mixers': {'mic_to_pa': {'channels': {'in': 1, 'out': 2}, 'mapping': [
            {'dest': dest, 'sources': [{'channel': 0, 'gain': 0.0}]} for dest in (0, 1)]}},
        'filters': filters,
        'pipeline': [{'type': 'Mixer', 'name': 'mic_to_pa'}] + [
            {'type': 'Filter', 'channels': [channel], 'names': list(filters)} for channel in (0, 1)]}


def _yaml_scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, float):            # never with an exponent
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if isinstance(value, str) and not re.fullmatch(r'[A-Za-z_]\w*', value):
        return json.dumps(value)
    return str(value)


def _yaml_lines(value, indent=0):
    lines, pad = [], ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            lines += [f'{pad}{key}:', *_yaml_lines(item, indent + 2)]
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            lines.append(f'{pad}{key}:')
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                lines += [f'{pad}  - {first.lstrip()}', *rest]
        else:
            lines.append(f'{pad}{key}: {_yaml_scalar(item)}')
    return lines


def emit_yaml(report):
    """The CamillaDSP YAML of a report. It is refused unless the DSP linter finds no violation and no warning."""
    config = build_camilladsp_config(report)
    lint = lint_dsp_config(config, max_gain_db=0.0)
    if lint['violations'] or lint['warnings']:
        raise PaFeedbackNotchError('camilladsp: ' + ' '.join(lint['violations'] + lint['warnings']))
    head = ['# PA feedback notch bank. Set the device names and run camilladsp --check before use.',
            '# Put it only on the microphone bus: music does not need these cuts.']
    return '\n'.join(head + _yaml_lines(config)) + '\n'


# ---- command line --------------------------------------------------------------------------------
def list_presets():
    """Name, description and whether the preset is refused."""
    found = []
    for name, preset in PRESETS.items():
        try:
            flags, refused = analyze(name)['flags'], False
        except PaFeedbackNotchError:
            flags, refused = [], True
        found.append({'name': name, 'description': preset['description'], 'refused': refused, 'flags': flags})
    return found


def format_report(report):
    """The report as text."""
    setup = report['inputs']
    lines = [
        f"PA feedback notch engine: {report['preset'] or 'custom'}"
        + (f" with other {', '.join(report['overrides'])}" if report['preset'] and report['overrides'] else ''),
        f"  Distances          D0 {setup['d0_m']:g} m, D1 {setup['d1_m']:g} m, D2 {setup['d2_m']:g} m, Ds {setup['ds_m']:g} m",
        f"  Microphone         {setup['polar_pattern']}, speaker at {setup['angle_deg']:g} degrees, "
        f"{report['polar_rejection_db']:.1f} dB rejection ({report['polar_rejection_credited_db']:.1f} dB credited)",
        f"  Open microphones   {setup['nom']}, penalty {report['nom_penalty_db']:.2f} dB",
        f"  Critical distance  {report['critical_distance_m']:.2f} m",
        f"  Gain               PAG {report['pag_db']:.2f} dB, NAG {report['nag_db']:.2f} dB, "
        f"headroom {report['headroom_db']:.2f} dB, GBF {report['gbf_db']:.2f} dB",
        f"  Stability margin   {report['pre_notch_fsm_db']:.2f} dB before, {report['post_notch_fsm_db']:.2f} dB after notches, "
        f"{report['post_trim_fsm_db']:.2f} dB with trim (target {setup['target_fsm_db']:g} dB)",
        f"  Notches            {len(report['notches'])} of {report['notches_needed']} needed"]
    lines += [f"    {notch['freq_hz']:8.1f} Hz  {notch['gain_db']:6.2f} dB  Q {notch['q']:5.2f}" for notch in report['notches']]
    lines += [f"  Broadband trim     {report['broadband_trim_db']:.2f} dB",
              f"  High-pass          {setup['vocal_hpf_hz']:g} Hz Butterworth, order {HPF_ORDER}",
              f"  Limiter            {setup['limiter_db']:g} dBFS, last in the pipeline",
              f"  Flags              {', '.join(report['flags'])}"]
    return '\n'.join(lines + [f'  Note: {note}' for note in (*report['notes'], report['safety_note'])])


def _peak_argument(text):
    try:
        freq, gain, width = map(float, text.split(','))
    except ValueError:
        raise argparse.ArgumentTypeError('must be FREQ_HZ,LOOP_GAIN_DB,BANDWIDTH_HZ') from None
    return freq, gain, width


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.pa_feedback_notch_engine',
                                     description='PA feedback stability and cut-only notches. Changes nothing.',
                                     epilog='Exit codes: 0 report given, 2 refused. The report can still warn: read the flags.')
    parser.add_argument('--preset', default=DEFAULT_PRESET, metavar='NAME',
                        help=f'start from this preset (default {DEFAULT_PRESET}); the options below replace its values')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--json', action='store_true', help='print JSON; with --emit-yaml it contains the YAML')
    parser.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    parser.add_argument('--polar-pattern', metavar='NAME', help=', '.join(PATTERNS))
    for name in LIMITS:
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='X', help=LIMITS[name][2])
    for name in WHOLE:
        parser.add_argument('--' + name.replace('_', '-'), type=int, metavar='N')
    parser.add_argument('--peak', dest='peaks', action='append', type=_peak_argument, metavar='HZ,DB,HZ',
                        help='frequency, loop gain and bandwidth of a peak; repeat it. Replaces all peaks of the preset')
    return parser


def main(argv=None):
    options = _parser().parse_args(argv)
    try:
        if options.list_presets:
            presets = list_presets()
            print(json.dumps({'presets': presets}, indent=2) if options.json else '\n'.join(
                f"{item['name']}: {item['description']}" for item in presets))
            return 0
        values = {name: getattr(options, name) for name in FIELDS if getattr(options, name, None) is not None}
        report = analyze(options.preset, **values)
        text = emit_yaml(report) if options.emit_yaml else None
    except PaFeedbackNotchError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    if options.json:
        print(json.dumps(report if text is None else {**report, 'camilladsp_yaml': text}, indent=2, allow_nan=False))
    else:
        print(format_report(report) if text is None else text, end='\n' if text is None else '')
    return 0


if __name__ == '__main__':
    sys.exit(main())
