"""Ambient noise floor, NC / RC rating and spectral masking engine for a garage (stdlib only).

``analyze`` rates eight octave-band levels of the background noise, ``masking`` says what of a kind of programme they
mask and what listening level would clear them, ``compare`` sets two spectra side by side and ``dsp_config`` writes a
cut-only CamillaDSP configuration (``stereo``, ``2.1`` or ``biamp``) that trims the masked and the muddy low bands.

Levels are unweighted octave-band levels in dB SPL at the ear, 63 Hz to 8 kHz. Nothing below 63 Hz is in them.

* Overall: dBA, dBC and dBZ are energy sums of the bands with the weighting at the band centre. C - A is the rumble
  excess; from 20 dB on it is reported.
* NC: the tangency method with the NC-15 to NC-65 octave values of ``noise_floor_advisor``, linear between curves and
  rounded up. Above NC-65 or below NC-15 no number is given.
* RC: the mean of 500, 1000 and 2000 Hz, rounded, and a reference line of -5 dB per octave through it at 1000 Hz. R
  (rumbly) is a band up to 500 Hz more than 5 dB over the line, H (hissy) a band above 500 Hz more than 3 dB over it,
  RV both, N neither. RV here means rumble and hiss, not the vibration tag of the RC Mark II method.
* Tonal spike: a band at least 5 dB above its neighbours. The 63 Hz band is compared with the 125 Hz band plus the rise
  from 250 to 125 Hz, because noise normally rises toward low frequencies; the 8 kHz band with the 4 kHz band.
* Masking: each band is masked by its own noise and, up to 1 kHz maskers, by lower bands, which spread upward at
  10 dB per Bark after an offset of 5 dB. The minimum listening level is the lowest dBA at which every core band of the
  programme reaches its target signal to noise ratio. This is a planning model, not a measurement.
  ``dsp_config`` judges the programme after the band cuts of its configuration, at the volume setting that gives the
  stated level before them; the minimum level it states is that level too.
* Hearing: the NIOSH REL of ``hearing_safety_advisor`` (85 dBA for 8 h, 3 dB exchange) on the energy sum of ambient
  noise and music over the session.

Read-only: nothing here opens a device or a network connection, plays or applies anything. This is no medical advice.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys

from . import dsp_linter
from .hearing_safety_advisor import (MAX_PLAYBACK_DURATION_MIN, HearingSafetyAdvisorError, combine_spl_db,
                                     niosh_allowed_hours, niosh_dose_pct)
from .noise_floor_advisor import (A_WEIGHTING_DB, C_WEIGHTING_DB, LEVEL_DB, NC_CURVES, NOISE_PRESETS, OCTAVE_BANDS_HZ,
                                  RUMBLE_DB)

SCHEMA_VERSION = 1
KIND = 'ambient_noise_floor'

NC_TABLE = {rating: levels for rating, levels in NC_CURVES.items() if rating <= 65}
NC_WARN = 40                                # above this a room is noisy for listening
SPIKE_DB = 5.0
RC_RUMBLE_DB, RC_HISS_DB = 5.0, 3.0
HUM_TONES_HZ, HUM_TOLERANCE_HZ = (60.0, 120.0), 3.0
TONE_HZ = (20.0, 11000.0)
MAX_TONES = 16

# Exposure.
LEVEL_WARN_DBA, LEVEL_FAIL_DBA = 85.0, 94.0         # above, not on, them
DOSE_WARN_PCT, DOSE_FAIL_PCT = 50.0, 100.0          # exactly on them counts
LISTENING_DBA = (30.0, 140.0)
DEFAULT_LISTENING_DBA, DEFAULT_SESSION_MIN = 75.0, 60.0

# Masking.
SPREAD_SLOPE_DB_PER_BARK, SPREAD_OFFSET_DB = 10.0, 5.0
SPREAD_MAX_MASKER_HZ = 1000
# Relative octave-band levels of the programme, the target signal to noise ratio and the bands that have to reach it.
PROFILES = {
    'rock-electronic': {'description': 'rock and electronic music', 'target_snr_db': 10.0,
                        'relative_db': (0, 1, -2, -4, -6, -8, -11, -16), 'core_hz': OCTAVE_BANDS_HZ},
    'acoustic-jazz': {'description': 'acoustic music and jazz', 'target_snr_db': 15.0,
                      'relative_db': (-8, -3, 0, 0, -2, -5, -9, -15), 'core_hz': OCTAVE_BANDS_HZ[1:]},
    'spoken-word': {'description': 'spoken word and podcasts', 'target_snr_db': 15.0,
                    'relative_db': (-24, -10, 0, 2, -2, -7, -13, -22), 'core_hz': (250, 500, 1000, 2000, 4000)}}
DEFAULT_PROFILE = 'rock-electronic'

# The hard bounds, all inclusive.
LIMITER_DBFS = (-12.0, -0.1)
SHELF_MAX_Q = math.sqrt(0.5)
SHELF_Q_DEFAULT = 0.707                     # just under the bound
SWEEP_MAX_DBFS, IDENTIFY_MAX_DBFS, LEVEL_MIN_DBFS = -12.0, -20.0, -90.0
TWEETER_HPF_HZ = (800.0, 10000.0)
SUB_DELAY_MS = (0.0, 20.0)
SUBSONIC_MIN_HZ, SUBSONIC_SHARE, SUBSONIC_MAX_HZ = 18.0, 0.7, 100.0
PORT_TUNING_HZ = (15.0, 100.0)
CROSSOVER_HZ = (40.0, 200.0)
CUT_DB = (-24.0, 0.0)
EQ_Q, EQ_FREQ_HZ = (0.1, 10.0), (20.0, 20000.0)
MAX_EXTRA_FILTERS = 8
LAYOUTS = ('stereo', '2.1', 'biamp')
SAMPLE_RATE_HZ = 48000
AUTO_CUT_MAX_DB, AUTO_EQ_Q = 6.0, 1.4

ASSUMPTIONS = (
    'Octave-band levels at the ear, as typed in. They are not measured here and nothing below 63 Hz is in them.',
    'An octave band cannot resolve 60 from 63 Hz or 120 from 125 Hz: a hum finding without a stated tone only says '
    'that the level is consistent with one.',
    'Masking is a planning model: upward spread of 10 dB per Bark after 5 dB of offset from maskers up to 1 kHz, and '
    'typical programme spectra. It is not a measurement of what can be heard.',
    'Exposure counts the ambient noise and the music of this session only. Other noise of the day adds to it.')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. Never turn up the volume to cover noise: lower '
               'the noise, pause the music or wear hearing protection.')


class AmbientNoiseFloorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of an AmbientNoiseFloorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits, code='invalid_argument'):
    """A finite float inside ``limits``; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high = limits
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise AmbientNoiseFloorError(f'{name}: must be a finite number from {low:.10g} to {high:.10g}', code)
    return float(value) + 0.0               # no -0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise AmbientNoiseFloorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _bands(value, name='bands'):
    if not isinstance(value, (list, tuple)) or len(value) != len(OCTAVE_BANDS_HZ):
        raise AmbientNoiseFloorError(f'{name}: must be {len(OCTAVE_BANDS_HZ)} levels, from 63 Hz to 8 kHz')
    return [_number(level, f'{name} at {hz} Hz', LEVEL_DB) for hz, level in zip(OCTAVE_BANDS_HZ, value)]


def _tones(value):
    if not isinstance(value, (list, tuple)) or len(value) > MAX_TONES:
        raise AmbientNoiseFloorError(f'tone_hz: must be a list of at most {MAX_TONES} frequencies')
    return [_number(item, 'tone_hz', TONE_HZ) for item in value]


def _session(value):
    if type(value) in (int, float) and value > MAX_PLAYBACK_DURATION_MIN:
        raise AmbientNoiseFloorError(f'session_minutes: the play cap is {MAX_PLAYBACK_DURATION_MIN:g} min',
                                     'play_cap_exceeded')
    return _number(value, 'session_minutes', (1.0, MAX_PLAYBACK_DURATION_MIN))


def _tidy(value, digits=2):
    return round(value, digits) + 0.0       # no -0.0


def _finding(severity, code, message):
    return {'severity': severity, 'code': code, 'message': message}


def _worst(statuses):
    order = ('pass', 'warn', 'fail')
    return max(statuses, key=order.index, default='pass')


def _report(kind, findings, recommendations, status=None, **parts):
    status = status or _worst(item['severity'] for item in findings)
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, **parts, 'findings': findings,
            'recommendations': list(dict.fromkeys(recommendations)), 'assumptions': list(ASSUMPTIONS),
            'safety_note': SAFETY_NOTE}


# ---- ratings -------------------------------------------------------------------------------------
def overall_levels(bands):
    """dBA, dBC, dBZ and the rumble excess C - A of eight band levels."""
    bands = _bands(bands)
    a, c, z = (combine_spl_db([level + weight for level, weight in zip(bands, weighting)])
               for weighting in (A_WEIGHTING_DB, C_WEIGHTING_DB, (0.0,) * len(bands)))
    return {'dba': _tidy(a), 'dbc': _tidy(c), 'dbz': _tidy(z), 'rumble_excess_db': _tidy(c - a)}


def nc_rating(bands):
    """{'rating', 'range', 'label', 'band_hz'}; ``rating`` is None outside NC-15 to NC-65."""
    bands = _bands(bands)
    ratings = tuple(NC_TABLE)
    values, above = [], []
    for index, level in enumerate(bands):
        if level > NC_TABLE[ratings[-1]][index]:
            above.append((level - NC_TABLE[ratings[-1]][index], OCTAVE_BANDS_HZ[index]))
        elif level >= NC_TABLE[ratings[0]][index]:
            for low, high in zip(ratings, ratings[1:]):
                start, end = NC_TABLE[low][index], NC_TABLE[high][index]
                if level <= end:
                    values.append((low + (high - low) * (level - start) / (end - start), OCTAVE_BANDS_HZ[index]))
                    break
    if above:
        return {'rating': None, 'range': 'above', 'label': f'above NC-{ratings[-1]}', 'band_hz': max(above)[1]}
    if not values:
        return {'rating': None, 'range': 'below', 'label': f'below NC-{ratings[0]}', 'band_hz': None}
    value, band = max(values, key=lambda item: item[0])
    rating = math.ceil(value - 1e-9)
    return {'rating': rating, 'range': 'within', 'label': f'NC-{rating}', 'band_hz': band}


def rc_rating(bands):
    """The RC number, its tag N, R, H or RV and the excess of each band over the reference line."""
    bands = _bands(bands)
    rc = math.floor(sum(bands[3:6]) / 3 + 0.5)
    excess = [_tidy(level - (rc + 5 * (4 - index)), 6) for index, level in enumerate(bands)]
    rumble = any(value > RC_RUMBLE_DB for value in excess[:4])
    hiss = any(value > RC_HISS_DB for value in excess[4:])
    tag = 'RV' if rumble and hiss else 'R' if rumble else 'H' if hiss else 'N'
    return {'rating': rc, 'tag': tag, 'label': f'RC-{rc}({tag})', 'excess_db': excess}


def _band_of(hz):
    return min(OCTAVE_BANDS_HZ, key=lambda band: abs(math.log2(hz / band)))


def find_tones(bands, tone_hz=()):
    """Tonal spikes of the bands, and the tones the caller states. Each is {'band_hz', 'excess_db', 'message'}."""
    bands, tone_hz = _bands(bands), _tones(tone_hz)
    spikes = {}
    for index, level in enumerate(bands):
        if index == 0:
            expected = bands[1] + max(0.0, bands[1] - bands[2])
        elif index == len(bands) - 1:
            expected = bands[index - 1]
        else:
            expected = max(bands[index - 1], bands[index + 1])
        if _tidy(level - expected, 6) >= SPIKE_DB:
            spikes[OCTAVE_BANDS_HZ[index]] = _tidy(level - expected)
    found, stated = [], set()
    for tone in tone_hz:
        band = _band_of(tone)
        stated.add(band)
        hum = any(abs(tone - mains) <= HUM_TOLERANCE_HZ for mains in HUM_TONES_HZ)
        found.append({'band_hz': band, 'excess_db': spikes.get(band), 'tone_hz': tone,
                      'message': f"A tone at {tone:g} Hz was stated, in the {band} Hz band"
                                 + (': mains, transformer or compressor hum.' if hum else '.')})
    for band, excess in spikes.items():
        if band in stated:
            continue
        hum = {63: ' It is consistent with 60 Hz mains, transformer or compressor hum.',
               125: ' It is consistent with 120 Hz transformer or compressor hum.'}.get(band, '')
        found.append({'band_hz': band, 'excess_db': excess, 'tone_hz': None,
                      'message': f'The {band} Hz band stands {excess:g} dB above its neighbours.{hum}'})
    return found


# ---- exposure ------------------------------------------------------------------------------------
def exposure(ambient_dba, music_dba=None, session_minutes=DEFAULT_SESSION_MIN):
    """The NIOSH judgement of the energy sum of ambient noise and music over one session."""
    minutes = _session(session_minutes)
    levels = [ambient_dba] if music_dba is None else [ambient_dba, music_dba]
    try:
        total = _tidy(combine_spl_db(levels))
        dose = niosh_dose_pct(total, minutes / 60)
    except HearingSafetyAdvisorError as error:
        raise AmbientNoiseFloorError(f'exposure: {error}') from None
    status = ('fail' if total > LEVEL_FAIL_DBA or dose >= DOSE_FAIL_PCT else
              'warn' if total > LEVEL_WARN_DBA or dose >= DOSE_WARN_PCT else 'pass')
    return {'ambient_dba': _tidy(ambient_dba), 'music_dba': None if music_dba is None else _tidy(music_dba),
            'total_dba': total, 'session_minutes': minutes, 'niosh_dose_pct': _tidy(dose, 1),
            'niosh_allowed_minutes': _tidy(niosh_allowed_hours(total) * 60, 1), 'status': status}


def _exposure_text(item):
    return (f"{item['total_dba']:g} dBA for {item['session_minutes']:g} min is {item['niosh_dose_pct']:g} % of the "
            f"NIOSH daily dose ({item['niosh_allowed_minutes']:g} min allowed)")


_PROTECT = ('Pause the music and wear hearing protection while the noise lasts.',
            'Lower the noise at its source: close doors, finish or move the machine, add distance.')


# ---- analyze and compare -------------------------------------------------------------------------
def analyze(bands, tone_hz=(), session_minutes=DEFAULT_SESSION_MIN):
    """Rate the background noise. Status is pass, warn or fail."""
    bands = _bands(bands)
    levels, nc, rc = overall_levels(bands), nc_rating(bands), rc_rating(bands)
    tones = find_tones(bands, tone_hz)
    heard = exposure(levels['dba'], None, session_minutes)
    findings, advice = [], []
    if heard['status'] == 'pass':
        findings.append(_finding('pass', 'EXPOSURE_OK', f'The noise alone: {_exposure_text(heard)}.'))
    else:
        code = 'AMBIENT_UNSAFE' if heard['status'] == 'fail' else 'AMBIENT_LOUD'
        findings.append(_finding(heard['status'], code, f'The noise alone is loud: {_exposure_text(heard)}.'))
        advice += _PROTECT
    if nc['range'] == 'above' or nc['range'] == 'within' and nc['rating'] > NC_WARN:
        findings.append(_finding('warn', 'NOISY_ROOM', f"The noise is {nc['label']}, set by the {nc['band_hz']} Hz "
                                 f'band; above NC-{NC_WARN} it masks detail.'))
        advice.append('Lower the noise before judging the sound of the system.')
    else:
        findings.append(_finding('pass', 'NC_OK', f"The noise is {nc['label']}."))
    if rc['tag'] != 'N':
        words = {'R': 'rumbly', 'H': 'hissy', 'RV': 'rumbly and hissy'}[rc['tag']]
        findings.append(_finding('warn', 'SPECTRUM_' + rc['tag'], f"The spectrum is {words}: {rc['label']}."))
        if 'R' in rc['tag']:
            advice.append('Look for rumble: fans, ducts, compressors and traffic; decouple and close openings.')
        if 'H' in rc['tag'] or rc['tag'] == 'RV':
            advice.append('Look for hiss: air leaks, air outlets, rain on metal and electronics.')
    if levels['rumble_excess_db'] >= RUMBLE_DB:
        findings.append(_finding('warn', 'RUMBLE_EXCESS', f"dBC is {levels['rumble_excess_db']:g} dB above dBA: much "
                                 'low-frequency noise.'))
    for tone in tones:
        findings.append(_finding('warn', 'TONAL', tone['message']))
        advice.append('Find the tonal source and check it for hum: transformer, compressor, motor or ground loop.')
    return _report(KIND + '_analysis', findings, advice, bands_hz=list(OCTAVE_BANDS_HZ), bands_db=bands,
                   levels=levels, nc=nc, rc=rc, tones=tones, exposure=heard)


def compare(before, after, session_minutes=DEFAULT_SESSION_MIN):
    """Two spectra and what changed, both over ``session_minutes``. The status is the worse one of the two."""
    first = analyze(before, session_minutes=session_minutes)
    second = analyze(after, session_minutes=session_minutes)
    delta = [_tidy(b - a) for a, b in zip(first['bands_db'], second['bands_db'])]
    change = {name: _tidy(second['levels'][name] - first['levels'][name]) for name in first['levels']}
    findings = [_finding(item['status'], 'BEFORE' if item is first else 'AFTER',
                         f"{'Before' if item is first else 'After'}: {item['levels']['dba']:g} dBA, "
                         f"{item['nc']['label']}, {item['rc']['label']}: {item['status']}.") for item in (first, second)]
    return _report(KIND + '_comparison', findings, [*first['recommendations'], *second['recommendations']],
                   session_minutes=first['exposure']['session_minutes'], before=first, after=second,
                   band_change_db=delta, level_change_db=change)


# ---- masking -------------------------------------------------------------------------------------
def _bark(hz):
    return 13 * math.atan(0.00076 * hz) + 3.5 * math.atan((hz / 7500) ** 2)


def masked_threshold(bands):
    """Per band the energy sum of its own noise and of the upward spread of the bands below it, up to 1 kHz."""
    bands = _bands(bands)
    result = []
    for index, hz in enumerate(OCTAVE_BANDS_HZ):
        parts = [bands[index]]
        parts += [bands[low] - SPREAD_OFFSET_DB - SPREAD_SLOPE_DB_PER_BARK * (_bark(hz) - _bark(masker))
                  for low, masker in enumerate(OCTAVE_BANDS_HZ[:index]) if masker <= SPREAD_MAX_MASKER_HZ]
        result.append(_tidy(combine_spl_db(parts)))
    return result


def _programme(profile):
    """The band levels of the programme relative to its A-weighted level."""
    relative = PROFILES[profile]['relative_db']
    total = combine_spl_db([level + weight for level, weight in zip(relative, A_WEIGHTING_DB)])
    return [level - total for level in relative]


def masking(bands, profile=DEFAULT_PROFILE, listening_dba=DEFAULT_LISTENING_DBA, session_minutes=DEFAULT_SESSION_MIN):
    """Per band signal to noise ratio at ``listening_dba`` and the level that would reach the target."""
    return _masking(bands, profile, listening_dba, session_minutes)


def _masking(bands, profile, listening_dba, session_minutes, cut_db=None):
    """``masking``; ``cut_db`` are the levels, 0 or less, by which a configuration lowers each band of the music."""
    bands = _bands(bands)
    _choice(profile, 'profile', PROFILES)
    listening = _number(listening_dba, 'listening_dba', LISTENING_DBA)
    spec, ambient = PROFILES[profile], overall_levels(bands)['dba']
    target, threshold, shape = spec['target_snr_db'], masked_threshold(bands), _programme(profile)
    after = ''
    if cut_db is not None:
        shape = [offset + cut for offset, cut in zip(shape, cut_db)]
        after = ' after the cuts of this configuration'
    rows = []
    for hz, noise, mask, offset in zip(OCTAVE_BANDS_HZ, bands, threshold, shape):
        music = listening + offset
        rows.append({'band_hz': hz, 'ambient_db': noise, 'masking_db': mask, 'music_db': _tidy(music),
                     'snr_db': _tidy(music - mask), 'core': hz in spec['core_hz'], 'masked': music < mask})
    margin = _tidy(min(row['snr_db'] - target for row in rows if row['core']))
    needed = max(target + mask - offset for hz, mask, offset in zip(OCTAVE_BANDS_HZ, threshold, shape)
                 if hz in spec['core_hz'])
    needed = math.ceil(min(max(needed, 0.0), 300.0) * 10 - 1e-6) / 10     # many stacked cuts: the exposure stops at 300
    heard = exposure(ambient, listening, session_minutes)
    wanted = exposure(ambient, needed, session_minutes)
    findings, advice = [], []

    text = f"Ambient and music together: {_exposure_text(heard)}."
    if heard['status'] == 'pass':
        findings.append(_finding('pass', 'EXPOSURE_OK', text))
    else:
        findings.append(_finding(heard['status'], 'LISTENING_UNSAFE' if heard['status'] == 'fail'
                                 else 'LISTENING_LOUD', text))
        advice += _PROTECT
        if listening >= ambient or exposure(listening, None, session_minutes)['status'] != 'pass':
            advice.insert(0, 'Turn the music down: at this level it is a main part of the exposure.')
    too_loud = wanted['total_dba'] > LEVEL_WARN_DBA or wanted['status'] == 'fail'
    if too_loud:
        severity = 'fail' if wanted['status'] == 'fail' else 'warn'
        findings.append(_finding(severity, 'CLEARING_FLOOR_UNSAFE',
                                 f'Clearing this noise{after} would need {needed:g} dBA of '
                                 f"music, {wanted['total_dba']:g} dBA with the noise. Do not play at that level."))
        advice += _PROTECT
    count = sum(row['masked'] for row in rows)
    if margin < 0:
        findings.append(_finding('warn', 'DETAIL_MASKED', f'At {listening:g} dBA the worst core band is '
                                 f'{-margin:g} dB short of the {target:g} dB target{after}; {count} bands are masked.'))
        if not too_loud:
            advice.append('The minimum listening level is not a target: do not turn up over noise, lower the noise '
                          'instead.')
    else:
        findings.append(_finding('pass', 'DETAIL_OK', f'Every core band reaches the {target:g} dB target{after}.'))
    return _report(KIND + '_masking', findings, advice, profile=profile, listening_dba=listening,
                   target_snr_db=target, bands=rows, masked_bands=count, detail_margin_db=margin,
                   minimum_listening_dba=needed, minimum_is_safe=not too_loud, exposure=heard,
                   exposure_at_minimum=wanted)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _biquad(kind, **parameters):
    return {'type': 'Biquad', 'parameters': {'type': kind, **parameters}}


def _combo(kind, freq, order=4):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def _extra_eq(items):
    """Stated peaking cuts as (freq, q, gain); a boost is refused."""
    if not isinstance(items, (list, tuple)) or len(items) > MAX_EXTRA_FILTERS:
        raise AmbientNoiseFloorError(f'eq: must be a list of at most {MAX_EXTRA_FILTERS} filters')
    found = []
    for item in items:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise AmbientNoiseFloorError('eq: a filter is freq, q and gain')
        freq = _number(item[0], 'eq freq', EQ_FREQ_HZ)
        q = _number(item[1], 'eq q', EQ_Q, 'unsafe_q')
        found.append((freq, q, _cut(item[2], 'eq gain')))
    return found


def _cut(value, name):
    if type(value) in (int, float) and value > 0:
        raise AmbientNoiseFloorError(f'{name}: only cuts are allowed, 0 dB or less', 'positive_gain')
    return _number(value, name, CUT_DB)


def _shelves(items):
    """Stated shelves as (kind, freq, gain, q); cuts only and Q up to 0.7071."""
    if not isinstance(items, (list, tuple)) or len(items) > MAX_EXTRA_FILTERS:
        raise AmbientNoiseFloorError(f'shelf: must be a list of at most {MAX_EXTRA_FILTERS} filters')
    found = []
    for item in items:
        if not isinstance(item, (list, tuple)) or len(item) not in (3, 4):
            raise AmbientNoiseFloorError('shelf: a filter is low or high, freq, gain and optionally q')
        kind = _choice(item[0], 'shelf', ('low', 'high'))
        freq = _number(item[1], 'shelf freq', EQ_FREQ_HZ)
        gain = _cut(item[2], 'shelf gain')
        q = _number(item[3] if len(item) == 4 else SHELF_Q_DEFAULT, 'shelf q', (0.1, SHELF_MAX_Q), 'unsafe_q')
        found.append((kind, freq, gain, q))
    return found


def auto_cuts(bands, profile=DEFAULT_PROFILE, listening_dba=DEFAULT_LISTENING_DBA):
    """(freq, gain) of the 63, 125 and 250 Hz bands that are muddy (over the RC line) or masked."""
    rows = masking(bands, profile, listening_dba)['bands']
    excess = rc_rating(bands)['excess_db']
    cuts = []
    for index, row in enumerate(rows[:3]):
        muddy = excess[index] - 3 if excess[index] > RC_RUMBLE_DB else 0.0
        cut = min(AUTO_CUT_MAX_DB, max(muddy, 3.0 if row['masked'] else 0.0))
        if cut > 0:
            cuts.append((row['band_hz'], -_tidy(cut, 1)))
    return cuts


def _band_cuts(filters, names):
    """Per band the mean power gain in dB, over 12 points of the octave, of the named filters in series."""
    if not names:
        return [0.0] * len(OCTAVE_BANDS_HZ)
    points = [hz * 2 ** ((step + 0.5) / 12 - 0.5) for hz in OCTAVE_BANDS_HZ for step in range(12)]
    probe = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'playback': {'channels': 1}, 'capture': {'channels': 1}},
             'filters': {name: filters[name] for name in names},
             'pipeline': [{'type': 'Filter', 'channels': [0], 'names': list(names)}]}
    found = dsp_linter.analyze_chain_response(probe, frequencies_hz=points)['channels'][0]['magnitude_db']
    return [_tidy(min(0.0, 10 * math.log10(sum(10 ** (level / 10) for level in found[start:start + 12]) / 12)))
            for start in range(0, len(points), 12)]


def dsp_config(bands, layout='stereo', profile=DEFAULT_PROFILE, listening_dba=DEFAULT_LISTENING_DBA,
               session_minutes=DEFAULT_SESSION_MIN, ported=False, port_tuning_hz=None, subsonic_hz=None,
               limiter_dbfs=-1.0, headroom_db=-3.0, crossover_hz=None, sub_delay_ms=None, tweeter_hpf_hz=None, eq=(),
               shelves=(), sweep_dbfs=None, identify_dbfs=None):
    """A report with a cut-only CamillaDSP configuration in ``config`` and ``yaml``."""
    extra, extra_shelves = _extra_eq(eq), _shelves(shelves)           # first, so that a boost is named as the reason
    bands = _bands(bands)
    _choice(layout, 'layout', LAYOUTS)
    limiter = _number(limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, 'limiter_out_of_bounds')
    headroom = _cut(headroom_db, 'headroom_db')
    levels = {}
    for name, value, ceiling in (('sweep_dbfs', sweep_dbfs, SWEEP_MAX_DBFS),
                                 ('identify_dbfs', identify_dbfs, IDENTIFY_MAX_DBFS)):
        if value is not None:
            levels[name] = _number(value, name, (LEVEL_MIN_DBFS, ceiling), 'level_too_high')
    for name, value, owner in (('crossover_hz', crossover_hz, '2.1'), ('sub_delay_ms', sub_delay_ms, '2.1'),
                               ('tweeter_hpf_hz', tweeter_hpf_hz, 'biamp')):
        if value is not None and layout != owner:
            raise AmbientNoiseFloorError(f'{name}: only goes with the {owner} layout', 'conflict')
    if type(ported) is not bool:
        raise AmbientNoiseFloorError('ported: must be true or false')
    subsonic = tuning = None
    if ported:
        if port_tuning_hz is None:
            raise AmbientNoiseFloorError('port_tuning_hz: is required for a ported box', 'missing_field')
        tuning = _number(port_tuning_hz, 'port_tuning_hz', PORT_TUNING_HZ)
        floor = max(SUBSONIC_MIN_HZ, math.ceil(SUBSONIC_SHARE * tuning * 100 - 1e-6) / 100)
        subsonic = _number(floor if subsonic_hz is None else subsonic_hz, 'subsonic_hz', (floor, SUBSONIC_MAX_HZ),
                           'subsonic_too_low')
    elif port_tuning_hz is not None or subsonic_hz is not None:
        raise AmbientNoiseFloorError('port_tuning_hz and subsonic_hz: only go with a ported box', 'conflict')
    crossover = delay = tweeter = None
    if layout == '2.1':
        crossover = _number(80.0 if crossover_hz is None else crossover_hz, 'crossover_hz', CROSSOVER_HZ)
        delay = _number(0.0 if sub_delay_ms is None else sub_delay_ms, 'sub_delay_ms', SUB_DELAY_MS,
                        'delay_out_of_bounds')
        if subsonic is not None and subsonic >= crossover:
            raise AmbientNoiseFloorError('subsonic_hz: must be below crossover_hz', 'conflict')
    if layout == 'biamp':
        tweeter = _number(2000.0 if tweeter_hpf_hz is None else tweeter_hpf_hz, 'tweeter_hpf_hz', TWEETER_HPF_HZ,
                          'tweeter_unprotected')

    cuts = auto_cuts(bands, profile, listening_dba)
    filters = {'headroom': {'type': 'Gain', 'parameters': {'gain': headroom}},
               'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}}
    common = ['headroom']
    for hz, gain in cuts:
        filters[f'noise_cut_{hz}'] = _biquad('Peaking', freq=float(hz), q=AUTO_EQ_Q, gain=gain)
        common.append(f'noise_cut_{hz}')
    if overall_levels(bands)['rumble_excess_db'] >= RUMBLE_DB:
        filters['rumble_shelf'] = _biquad('Lowshelf', freq=80.0, q=SHELF_Q_DEFAULT, gain=-3.0)
        common.append('rumble_shelf')
    for number, (freq, q, gain) in enumerate(extra, 1):
        filters[f'eq_{number}'] = _biquad('Peaking', freq=freq, q=q, gain=gain)
        common.append(f'eq_{number}')
    for number, (kind, freq, gain, q) in enumerate(extra_shelves, 1):
        filters[f'shelf_{number}'] = _biquad('Lowshelf' if kind == 'low' else 'Highshelf', freq=freq, q=q, gain=gain)
        common.append(f'shelf_{number}')
    low = []
    if subsonic is not None:
        filters['subsonic'] = _combo('ButterworthHighpass', subsonic)
        low = ['subsonic']
    # What the music loses in each band. The crossovers add up flat, and headroom is made up at the volume control.
    band_cuts = _band_cuts(filters, [name for name in (*common, *low) if name != 'headroom'])
    judged = _masking(bands, profile, listening_dba, session_minutes, band_cuts)

    mixers, pipeline, outputs = {}, [], 2
    if layout == 'stereo':
        chains = [([0, 1], [*common, *low])]
    elif layout == '2.1':
        outputs = 3
        half = -6.0206                      # two halves, so that the sum is not above 0 dB
        mixers['route'] = {'channels': {'in': 2, 'out': 3}, 'mapping': [
            {'dest': 0, 'sources': [{'channel': 0, 'gain': 0.0}]},
            {'dest': 1, 'sources': [{'channel': 1, 'gain': 0.0}]},
            {'dest': 2, 'sources': [{'channel': 0, 'gain': half}, {'channel': 1, 'gain': half}]}]}
        filters['mains_highpass'] = _combo('LinkwitzRileyHighpass', crossover)
        filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', crossover)
        sub = [*common, *low, 'sub_lowpass']
        if delay:
            filters['sub_delay'] = {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms'}}
            sub.append('sub_delay')
        chains = [([0, 1], [*common, 'mains_highpass']), ([2], sub)]
    else:
        outputs = 4                         # 0 and 1 the woofers, 2 and 3 the tweeters
        mixers['route'] = {'channels': {'in': 2, 'out': 4}, 'mapping': [
            {'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0}]} for dest in range(4)]}
        filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', tweeter)
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', tweeter)
        chains = [([0, 1], [*common, *low, 'woofer_lowpass']), ([2, 3], [*common, 'tweeter_highpass'])]
    if mixers:
        pipeline.append({'type': 'Mixer', 'name': 'route'})
    pipeline += [{'type': 'Filter', 'channels': channels, 'names': [*names, 'limiter']} for channels, names in chains]

    device = {'type': 'Alsa', 'format': 'S32_LE'}
    config = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                          'capture': {**device, 'channels': 2, 'device': 'hw:CHANGE_ME_CAPTURE'},
                          'playback': {**device, 'channels': outputs, 'device': 'hw:CHANGE_ME_PLAYBACK'}},
              'filters': filters, **({'mixers': mixers} if mixers else {}), 'pipeline': pipeline}
    assert_safe_config(config, tweeter_channels=[2, 3] if layout == 'biamp' else [],
                       subsonic_channels=([2] if layout == '2.1' else [0, 1]) if ported else [],
                       subsonic_floor_hz=subsonic)
    lint = dsp_linter.lint_dsp_config(config, **lint_options(layout, ported, tuning))
    findings = list(judged['findings'])
    minimum = judged['minimum_listening_dba']
    unsafe = '' if judged['minimum_is_safe'] else ' (unsafe: do not play at this level)'
    findings.append(_finding('pass', 'CUTS_COUNTED', f'Detail is judged at the volume setting that gives '
                             f"{judged['listening_dba']:g} dBA before the cuts; reaching the target in every core band "
                             f'would take the setting of {minimum:g} dBA{unsafe}.'))
    findings.append(_finding(lint['verdict'], 'DSP_LINT', f"The DSP linter says {lint['verdict']}: "
                             f"{len(lint['violations'])} violations, {len(lint['warnings'])} warnings."))
    advice = [*judged['recommendations'],
              'Replace the CHANGE_ME devices and check the file with camilladsp --check before you load it.']
    if judged['status'] == 'fail':
        advice.insert(0, 'This configuration does not make listening safe: its cuts do not protect your ears.')
    return _report(KIND + '_dsp_config', findings, advice, layout=layout, ported=ported, band_cuts_db=band_cuts,
                   detail_margin_db=judged['detail_margin_db'], minimum_listening_dba=minimum,
                   cuts=[{'band_hz': hz, 'gain_db': gain} for hz, gain in cuts], verification_levels=levels,
                   config=config, yaml=to_yaml(config))


def lint_options(layout, ported=False, port_tuning_hz=None):
    """The options of ``dsp_linter.lint_dsp_config`` that fit a configuration of this module."""
    options = {'speaker_mode': _choice(layout, 'layout', LAYOUTS)}
    if layout == 'biamp':
        options['tweeter_channels'] = [2, 3]
    if ported:
        options.update(ported_sub_channels=[2] if layout == '2.1' else [0, 1], port_tuning_hz=port_tuning_hz)
    return options


_FILTER_SHAPES = {      # (filter type, subtype) and the parameters of each filter this module writes
    ('Gain', None): {'gain'},
    ('Limiter', None): {'clip_limit', 'soft_clip'},
    ('Delay', None): {'delay', 'unit'},
    **{('Biquad', kind): {'type', 'freq', 'q', 'gain'} for kind in ('Peaking', 'Lowshelf', 'Highshelf')},
    **{('BiquadCombo', kind): {'type', 'freq', 'order'}
       for kind in ('ButterworthHighpass', 'LinkwitzRileyHighpass', 'LinkwitzRileyLowpass')}}


def assert_safe_config(config, tweeter_channels=(), subsonic_channels=(), subsonic_floor_hz=None):
    """Refuse a configuration of this module that breaks a hard bound. True if it holds them all.

    The tweeter and the subsonic high-pass are checked only on the channels named in ``tweeter_channels`` and
    ``subsonic_channels``; a caller that leaves one out gets no such check.
    """
    def refuse(message, code):
        raise AmbientNoiseFloorError(f'config: {message}', code)

    if config.get('processors'):
        refuse('processors are not allowed', 'positive_gain')
    if config['devices'].get('volume_limit') != 0:
        refuse('the volume faders must be limited to 0 dB', 'positive_gain')
    if any(step['type'] not in ('Filter', 'Mixer') or step.get('bypassed') for step in config['pipeline']):
        refuse('the pipeline has a processor or a bypassed step', 'positive_gain')
    if any(step['type'] == 'Mixer' for step in config['pipeline'][1:]):     # it would move the signals between outputs
        refuse('a mixer is only allowed as the first step', 'positive_gain')

    def finite(value):
        return type(value) in (int, float) and -1e12 <= value <= 1e12        # NaN fails every comparison

    filters = config['filters']
    for name, item in filters.items():
        parameters = item['parameters']
        # Only what this module writes: other filters, and a linear scale, can add gain without a positive 'gain'.
        keys = _FILTER_SHAPES.get((item['type'], parameters.get('type')))
        if keys is None or set(parameters) != keys or parameters.get('unit', 'ms') != 'ms':
            refuse(f'{name} is not a filter of this module', 'positive_gain')
        if not all(finite(value) for key, value in parameters.items() if key not in ('type', 'unit', 'soft_clip')):
            refuse(f'{name} has a value that is not a finite number', 'invalid_argument')
        if item['type'] == 'Biquad' and not EQ_FREQ_HZ[0] <= parameters['freq'] <= EQ_FREQ_HZ[1]:
            refuse(f'{name} has a frequency outside 20 Hz to 20 kHz', 'invalid_argument')
        if parameters.get('type') == 'Peaking' and not EQ_Q[0] <= parameters['q'] <= EQ_Q[1]:
            refuse(f'{name} has a Q outside 0.1 to 10', 'unsafe_q')
        if item['type'] == 'BiquadCombo' and parameters['order'] != 4:
            refuse(f'{name} is not a fourth order crossover or high-pass', 'positive_gain')
        if parameters.get('gain', 0.0) > 0:
            refuse(f'{name} boosts', 'positive_gain')
        if parameters.get('type') in ('Lowshelf', 'Highshelf') and not 0 < parameters.get('q', 1.0) <= SHELF_MAX_Q:
            refuse(f'{name} has a shelf Q above 0.7071', 'unsafe_q')
        if item['type'] == 'Limiter' and not LIMITER_DBFS[0] <= parameters['clip_limit'] <= LIMITER_DBFS[1]:
            refuse(f'{name} is outside -12 to -0.1 dBFS', 'limiter_out_of_bounds')
        if item['type'] == 'Delay' and not SUB_DELAY_MS[0] <= parameters['delay'] <= SUB_DELAY_MS[1]:
            refuse(f'{name} is outside 0 to 20 ms', 'delay_out_of_bounds')
    for mixer in config.get('mixers', {}).values():
        for row in mixer['mapping']:
            if any(set(source) != {'channel', 'gain'} or not finite(source['gain']) or source['gain'] > 0
                   for source in row['sources']) \
                    or sum(10 ** (source['gain'] / 20) for source in row['sources']) > 1 + 1e-6:
                refuse(f"mixer output {row['dest']} can exceed 0 dB", 'positive_gain')

    def chain(channel):
        return [name for step in config['pipeline'] if step['type'] == 'Filter' and channel in step['channels']
                for name in step['names']]

    def highpass(channel, floor):
        return any(filters[name]['parameters'].get('type', '').endswith('Highpass')
                   and filters[name]['parameters']['freq'] >= floor for name in chain(channel))

    for channel in range(config['devices']['playback']['channels']):
        names = chain(channel)
        if not names or filters[names[-1]]['type'] != 'Limiter':
            refuse(f'output {channel} does not end in a limiter', 'limiter_out_of_bounds')
    if any(not highpass(channel, TWEETER_HPF_HZ[0]) for channel in tweeter_channels):
        refuse('a tweeter has no high-pass at 800 Hz or above', 'tweeter_unprotected')
    if any(subsonic_floor_hz is None or not highpass(channel, max(SUBSONIC_MIN_HZ, subsonic_floor_hz))
           for channel in subsonic_channels):
        refuse('a ported box has no subsonic high-pass', 'subsonic_too_low')
    return True


def _scalar(item):
    """A value as JSON that YAML 1.1 reads the same: it takes 1e-05 for a string, not 1.0e-05."""
    text = json.dumps(item, allow_nan=False)
    if type(item) is float and 'e' in text and '.' not in text:
        text = text.replace('e', '.0e')
    return text


def _yaml_lines(value, indent=0):
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            yield from (f'{pad}  - {json.dumps(entry, allow_nan=False)}' for entry in item)
        else:
            yield f'{pad}{key}: {_scalar(item)}'


def to_yaml(config):
    """YAML of a configuration, written by hand: nested mappings as blocks, values and list entries as JSON."""
    return '\n'.join(_yaml_lines(config)) + '\n'


# ---- presets -------------------------------------------------------------------------------------
def _preset(description, bands, profile=DEFAULT_PROFILE, listening_dba=DEFAULT_LISTENING_DBA,
            session_minutes=DEFAULT_SESSION_MIN, eq=()):
    return {'description': description, 'bands': list(bands), 'profile': profile, 'listening_dba': listening_dba,
            'session_minutes': session_minutes, 'eq': [list(item) for item in eq]}


PRESETS = {
    'quiet-night-garage': _preset('closed garage at night, nothing running', (46, 40, 35, 31, 27, 23, 19, 15),
                                  'acoustic-jazz', 70.0, 120.0),
    'mini-split-hvac-idle': _preset('mini-split idling with a hum near 120 Hz', (56, 62, 48, 43, 39, 35, 30, 25)),
    'open-door-suburban-street': _preset('open bay door on a suburban street',
                                         NOISE_PRESETS['open_bay_street']['octave_bands_db']),
    'rain-on-metal-roof': _preset('rain on a metal roof', (50, 48, 47, 48, 52, 56, 58, 56), 'spoken-word', 75.0),
    'shop-vac-cleanup': _preset('shop vacuum while cleaning up', (68, 70, 74, 77, 78, 75, 70, 64),
                                listening_dba=80.0, session_minutes=30.0),
    'air-compressor-cycling': _preset('piston air compressor cycling',
                                      NOISE_PRESETS['air_compressor']['octave_bands_db'], session_minutes=60.0),
    'table-saw-unsafe-masking': _preset('table saw cutting, music turned up against it',
                                        NOISE_PRESETS['table_saw']['octave_bands_db'], listening_dba=95.0),
    'unsafe-positive-boost-fail': _preset('a request to boost 63 Hz by 3 dB, which is refused',
                                          (46, 40, 35, 31, 27, 23, 19, 15), eq=((63.0, 1.0, 3.0),))}


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def thresholds():
    """Every threshold and hard bound."""
    return {'nc_table': {f'NC-{rating}': list(levels) for rating, levels in NC_TABLE.items()},
            'nc_warn_above': NC_WARN, 'tonal_spike_db': SPIKE_DB, 'rumble_excess_warn_db': RUMBLE_DB,
            'rc_rumble_above_db': RC_RUMBLE_DB, 'rc_hiss_above_db': RC_HISS_DB,
            'exposure': {'niosh': '85 dBA for 8 h, 3 dB exchange', 'level_warn_above_dba': LEVEL_WARN_DBA,
                         'level_fail_above_dba': LEVEL_FAIL_DBA, 'dose_warn_from_pct': DOSE_WARN_PCT,
                         'dose_fail_from_pct': DOSE_FAIL_PCT},
            'masking': {'slope_db_per_bark': SPREAD_SLOPE_DB_PER_BARK, 'offset_db': SPREAD_OFFSET_DB,
                        'max_masker_hz': SPREAD_MAX_MASKER_HZ,
                        'target_snr_db': {name: spec['target_snr_db'] for name, spec in PROFILES.items()}},
            'hard_bounds': {'limiter_dbfs': list(LIMITER_DBFS), 'eq_and_shelf_gain_max_db': 0.0,
                            'shelf_q_max': 0.7071, 'sweep_max_dbfs': SWEEP_MAX_DBFS,
                            'identify_max_dbfs': IDENTIFY_MAX_DBFS, 'tweeter_highpass_min_hz': TWEETER_HPF_HZ[0],
                            'sub_delay_ms': list(SUB_DELAY_MS),
                            'subsonic_min_hz': 'max(18, 0.7 * port tuning)',
                            'play_cap_minutes': MAX_PLAYBACK_DURATION_MIN}}


# ---- command line --------------------------------------------------------------------------------
def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _float(text, name):
    try:
        return float(text)                  # nan and inf are refused by the range checks
    except ValueError:
        raise AmbientNoiseFloorError(f'{name}: must be a number') from None


def _levels(text, name):
    return [_float(part, name) for part in text.split(',')]


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.ambient_noise_floor_engine', allow_abbrev=False,
                     description='Rate the background noise of a garage and what it masks. Read-only.',
                     epilog='Exit status: 0 pass, 1 warn, 2 fail or refused.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')

    def command(name, text):
        item = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        item.add_argument('--json', action='store_true', help='print JSON')
        return item

    def spectrum(item, prefix=''):
        group = item.add_mutually_exclusive_group(required=True)
        group.add_argument(f'--{prefix}preset', metavar='NAME', help=', '.join(PRESETS))
        group.add_argument(f'--{prefix}bands', metavar='L,L,...', help='8 levels in dB, 63 Hz to 8 kHz')

    def session(item, text='1 to 240 (default 60, or the preset)'):
        item.add_argument('--session-minutes', metavar='N', help=text)

    def programme(item):
        item.add_argument('--profile', metavar='NAME', help=', '.join(PROFILES))
        item.add_argument('--listening-dba', metavar='N', help='music level at the ear (default 75, or the preset)')

    item = command('analyze', 'Levels, NC, RC and tones of the noise.')
    spectrum(item)
    session(item)
    item.add_argument('--tone-hz', metavar='N', action='append', default=[], help='a tone you know of; repeatable')
    item = command('masking', 'Signal to noise per band and the minimum listening level.')
    spectrum(item)
    programme(item)
    session(item)
    item = command('compare', 'Two spectra, for example before and after a fix.')
    spectrum(item, 'before-')
    spectrum(item, 'after-')
    session(item, '1 to 240, for both (default: the longest of 60 and the presets)')
    item = command('dsp-config', 'A cut-only CamillaDSP configuration.')
    spectrum(item)
    programme(item)
    session(item)
    item.add_argument('--layout', default='stereo', help=f"{', '.join(LAYOUTS)} (default stereo)")
    item.add_argument('--ported', action='store_true', help='the low box is ported; needs --port-tuning-hz')
    for name, text in (('port-tuning-hz', '15 to 100'), ('subsonic-hz', 'at least max(18, 0.7 x tuning)'),
                       ('limiter-dbfs', '-12 to -0.1 (default -1)'), ('headroom-db', '0 or less (default -3)'),
                       ('crossover-hz', '2.1 only, 40 to 200 (default 80)'), ('sub-delay-ms', '2.1 only, 0 to 20'),
                       ('tweeter-hpf-hz', 'biamp only, 800 to 10000 (default 2000)'),
                       ('sweep-dbfs', 'sweep level you plan, at most -12'),
                       ('identify-dbfs', 'identify level you plan, at most -20')):
        item.add_argument('--' + name, metavar='N', help=text)
    item.add_argument('--eq', metavar='F:Q:G', action='append', default=[], help='a peaking cut; repeatable')
    item.add_argument('--shelf', metavar='low|high:F:G[:Q]', action='append', default=[], help='a shelf cut')
    command('presets', 'The presets.')
    command('thresholds', 'Every threshold and hard bound.')
    return parser


def _resolve(options, prefix=''):
    """The values of the preset or of the stated bands. A preset that asks for a boost is refused."""
    name = options.get(prefix + 'preset')
    if name is None:
        return {'bands': _levels(options[prefix + 'bands'], prefix + 'bands'), 'eq': []}
    values = list_presets()[_choice(name, prefix + 'preset', PRESETS)]
    _extra_eq(values['eq'])
    return values


def _stated(options, values, name, default):
    """The stated number, else that of the preset, else the default."""
    text = options.get(name)
    return values.get(name, default) if text is None else _float(text, name)


def _build(options):
    command = options['command']
    if command == 'compare':
        first, second = _resolve(options, 'before_'), _resolve(options, 'after_')
        # Unless it is stated, never a shorter session than the default or either preset: it would understate a dose.
        longest = max(DEFAULT_SESSION_MIN, *(item.get('session_minutes', DEFAULT_SESSION_MIN)
                                             for item in (first, second)))
        return compare(first['bands'], second['bands'], _stated(options, {}, 'session_minutes', longest))
    values = _resolve(options)
    minutes = _stated(options, values, 'session_minutes', DEFAULT_SESSION_MIN)
    if command == 'analyze':
        return analyze(values['bands'], [_float(text, 'tone_hz') for text in options['tone_hz']], minutes)
    profile = options['profile'] if options['profile'] is not None else values.get('profile', DEFAULT_PROFILE)
    listening = _stated(options, values, 'listening_dba', DEFAULT_LISTENING_DBA)
    if command == 'masking':
        return masking(values['bands'], profile, listening, minutes)
    stated = {name: _float(options[name], name) for name in (
        'port_tuning_hz', 'subsonic_hz', 'limiter_dbfs', 'headroom_db', 'crossover_hz', 'sub_delay_ms',
        'tweeter_hpf_hz', 'sweep_dbfs', 'identify_dbfs') if options[name] is not None}
    eq = [_levels(text.replace(':', ','), 'eq') for text in options['eq']]
    shelves = []
    for text in options['shelf']:
        kind, *numbers = text.split(':')
        shelves.append((kind, *(_float(number, 'shelf') for number in numbers)))
    return dsp_config(values['bands'], options['layout'], profile, listening, minutes, options['ported'], eq=eq,
                      shelves=shelves, **stated)


def _tail(report):
    lines = ['Findings:', *(f"  [{item['severity'].upper()}] {item['code']}: {item['message']}"
                            for item in report['findings'])]
    if report['recommendations']:
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    return lines


def _text(report):
    kind, status = report['kind'].removeprefix(KIND + '_'), report['status'].upper()
    if kind == 'analysis':
        levels = report['levels']
        lines = [f'Ambient noise floor: {status}',
                 f"  Level    {levels['dba']:g} dBA, {levels['dbc']:g} dBC, {levels['dbz']:g} dBZ; C - A "
                 f"{levels['rumble_excess_db']:g} dB",
                 f"  Rating   {report['nc']['label']}, {report['rc']['label']}",
                 '  Band Hz  ' + ''.join(f'{hz:>6}' for hz in report['bands_hz']),
                 '  dB       ' + ''.join(f'{level:>6g}' for level in report['bands_db'])]
    elif kind == 'masking':
        safe = '' if report['minimum_is_safe'] else ' (unsafe: do not play at this level)'
        lines = [f"Masking: {status} ({report['profile']} at {report['listening_dba']:g} dBA)",
                 f"  Masked bands           {report['masked_bands']}",
                 f"  Detail margin          {report['detail_margin_db']:g} dB against {report['target_snr_db']:g} dB",
                 f"  Minimum listening SPL  {report['minimum_listening_dba']:g} dBA{safe}",
                 '  Band Hz  noise dB  masking dB  music dB  SNR dB']
        lines += [f"  {row['band_hz']:<8} {row['ambient_db']:>8g} {row['masking_db']:>11g} {row['music_db']:>9g} "
                  f"{row['snr_db']:>7g}" + (' masked' if row['masked'] else '') for row in report['bands']]
    elif kind == 'comparison':
        change = report['level_change_db']
        lines = [f'Comparison: {status}',
                 f"  Session  {report['session_minutes']:g} min, for the exposure of both",
                 f"  Change   {change['dba']:+g} dBA, {change['dbc']:+g} dBC, {change['dbz']:+g} dBZ",
                 '  Band Hz  ' + ''.join(f'{hz:>6}' for hz in OCTAVE_BANDS_HZ),
                 '  dB       ' + ''.join(f'{level:>+6g}' for level in report['band_change_db'])]
    else:
        # All of it is comments, so that the output can be saved as the configuration.
        head = [f"Cut-only CamillaDSP, {report['layout']}{' ported' if report['ported'] else ''}: {status}",
                *_tail(report), report['safety_note']]
        return '\n'.join([*('# ' + line for line in head), report['yaml'].rstrip('\n')])
    return '\n'.join([*lines, *_tail(report), report['safety_note']])


def _run(argv):
    options = vars(_parser().parse_args(argv))
    command, as_json = options['command'], options['json']
    if command == 'presets':
        _emit(json.dumps(list_presets(), indent=2) if as_json else '\n'.join(
            ['Presets:', *(f"  {name:<28} {values['description']}" for name, values in PRESETS.items())]))
        return 0
    if command == 'thresholds':
        data = thresholds()
        if as_json:
            _emit(json.dumps(data, indent=2))
        else:
            _emit('\n'.join(f'{name}: {json.dumps(value)}' for name, value in data.items()))
        return 0
    try:
        report = _build(options)
    except AmbientNoiseFloorError as error:
        print(f'error: {error.code}: {error.message}', file=sys.stderr)
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2))
        return 2
    _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _text(report))
    return ('pass', 'warn', 'fail').index(report['status'])


def main(argv=None):
    """Run one command. 0 is pass, 1 warn, 2 fail or refused."""
    return _run(argv)


if __name__ == '__main__':
    sys.exit(main())
