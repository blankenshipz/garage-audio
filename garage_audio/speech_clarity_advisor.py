"""Speech intelligibility, podcast clarity and workshop PA advisor for garages, workshops and covered bays (stdlib).

``audit_speech_clarity(...)`` judges one room, speaker, listener and noise, and gives an EQ and remedies. The parts are
also there on their own: ``room_volume``, ``critical_distance``, ``direct_to_reverberant_ratio``, ``compute_sti``,
``rate_sti``, ``compute_d50``, ``plan_speech_level``, ``recommend_speech_eq``, ``assert_cut_only``, ``list_presets``.

Every invalid value raises ``SpeechClarityAdvisorError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

Critical distance and direct-to-reverberant ratio:

* d_c = 0.057 * sqrt(Q * V / RT60), in metres, with V in m^3 and RT60 in s. Here direct and reverberant sound are
  equally loud. The factor is sqrt(24 * ln(10) / (16 * pi * c)) = 0.0566 for c = 343 m/s, rounded; it comes from
  Sabine's equation, so it assumes a diffuse field, which a small, very dead or half-open bay does not have.
* DRR = 10 log10((d_c / d)^2) = 20 log10(d_c / d), in dB. Q is the directivity factor on the axis of the speaker, so
  this is for a listener on that axis. Off the axis the direct sound is weaker and the DRR lower.
* Typical Q: ``bookshelf_wide`` 2, ``in_ceiling`` 3.5, ``coaxial_monitor`` 5.5, ``horn_pa`` 12. These are midband
  values for typical speakers; take the one from the data sheet if there is one.

STI proxy, after Houtgast and Steeneken:

* m(F) = 1 / sqrt(1 + (2 pi F RT60 / 13.8)^2) * 1 / (1 + 10^(-SNR / 10)), for the 14 modulation frequencies 0.63 to
  12.5 Hz that are used in each octave band.
* Apparent SNR = 10 log10(m / (1 - m)), limited to -15 to +15 dB, and STI = (mean apparent SNR + 15) / 30.
* The SNR is one number, or a dict from octave band (125 to 8000 Hz) to dB. Bands are weighted 0.13, 0.14, 0.11, 0.12,
  0.19, 0.17 and 0.14; bands that are not given are left out and the weights of the others scaled up.
* This formula takes all sound as reverberant, so it is cautious for a listener near the speaker, and Q does not change
  it. With ``drr_db`` the direct sound counts too: with g = 10^(DRR / 10) the first factor becomes
  abs(g + 1 / (1 + j x)) / (g + 1), x = 2 pi F RT60 / 13.8. The audit judges the plain ``sti`` and reports the other as
  ``sti_with_direct_sound``.
* It is a proxy from one midband RT60 and no certified IEC 60268-16 measurement: no echoes, level-dependent masking,
  hearing threshold or distortion.
* Ratings: ``bad`` below 0.30, ``poor`` from 0.30, ``fair`` from 0.45, ``good`` from 0.60, ``excellent`` from 0.75. A
  value exactly on a boundary has the better rating.

D50, the share of the energy that arrives within 50 ms, with direct = 10^(DRR / 10), reverb = 1 and exponential decay:

* late = reverb * exp(-13.8 * 0.05 / RT60), early = direct + reverb - late, and D50 = 100 * early / (early + late).

Levels:

* Noise in dBA: ``quiet_garage`` 35, ``hvac_fan`` 48, ``rain_metal_roof`` 62, ``dust_collector`` 72, ``shop_vac`` 78,
  ``air_compressor`` 82. These are typical values; a meter at the listener is better.
* Speech at the listener = level at 1 m - 20 log10(distance), so direct sound only. That is cautious for the SNR and the
  STI, which use it, but not for hearing safety. The level at 1 m is 75 dBA unless given. Give ``speech_spl_dba``
  instead if it was measured at the listener, or ``snr_db``.
* Total speech at the listener = direct + 10 log10(1 + 10^(-DRR / 10)), the energy sum of the direct sound and the
  reverberant field, which is at direct - DRR. A ``speech_spl_dba`` or ``snr_db`` that was stated for the listener
  already contains the room, so it is the total itself and nothing is added.
* Reported are ``speech_spl_dba`` (direct sound, or the stated level), ``total_speech_spl_dba``,
  ``reverberant_speech_spl_dba`` and ``total_speech_source``: ``direct_plus_reverberant``, or ``stated_at_listener``,
  where the reverberant level is the share that the DRR gives the room in the stated total.
* Required speech level = noise + target SNR. The target is 15 dB unless given; 10 to 15 dB is recommended. Less than
  0.05 dB below the target counts as reached.
* The total decides on loudness: from 85 dBA it warns and from 95 dBA it fails, both inclusive. A required level above
  85 dBA warns too.
* The advice is to raise the speech only if the total then stays below 85 dBA and, for a level at 1 m, that one too.
  Otherwise it is less noise, a shorter distance, absorption or a more directional speaker, and never to turn up.

EQ, only ever a cut:

* A high-pass at 80 Hz (``podcast``), 100 Hz (``sports``) or 120 Hz (``pa``), 20 Hz higher if RT60 is above 0.8 s, and
  never above 120 Hz.
* If RT60 is above 0.6 s, a Peaking cut at 250 Hz (``podcast``) or 300 Hz: 1 dB plus 3 dB per second above that, 4 dB at
  most.
* With ``harsh_highs``, for sibilance or hiss, a Highshelf of -3 dB at 10 kHz.
* ``assert_cut_only`` raises unless every gain is from -12 to 0 dB, and frequency and Q are inside the limits of
  ``audio_config``. No Q is above 0.7071 for a high-pass or a shelf, since these would otherwise rise above 0 dB.

The audit fails for a ``bad`` STI, speech below the noise or a total speech level from 95 dBA. It warns for ``poor`` or
``fair``, an SNR below the target, a D50 below 50 %, a total speech level from 85 dBA, a required level above 85 dBA, or
a listener who is further away than the diagonal of the room.

Limits, all inclusive: each of length, width and height 0.5 to 200 m, volume 1 to 100000 m^3, RT60 0.05 to 20 s, Q
0.1 to 100, distance 0.1 to 200 m, noise and speech 0 to 140 dBA, SNR -60 to 100 dB, target SNR 0 to 30 dB.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are taken
as stated.
"""
import argparse
import json
import math
import sys

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'length_m': (0.5, 200.0, 'm'), 'width_m': (0.5, 200.0, 'm'), 'height_m': (0.5, 200.0, 'm'),
    'volume_m3': (1.0, 100000.0, 'm^3'), 'rt60_s': (0.05, 20.0, 's'), 'q': (0.1, 100.0, ''),
    'distance_m': (0.1, 200.0, 'm'), 'critical_distance_m': (0.0001, 10000.0, 'm'), 'drr_db': (-200.0, 200.0, 'dB'),
    'ambient_dba': (0.0, 140.0, 'dBA'), 'speech_level_1m_dba': (0.0, 140.0, 'dBA'),
    'speech_spl_dba': (0.0, 140.0, 'dBA'), 'snr_db': (-60.0, 100.0, 'dB'), 'target_snr_db': (0.0, 30.0, 'dB'),
    'sti': (0.0, 1.0, '')}

CRITICAL_DISTANCE_FACTOR = 0.057
DECAY = 13.8                                # ln(10^6), the exponent of a decay by 60 dB
SABINE = 0.161
SPEAKER_PRESETS = {'bookshelf_wide': 2.0, 'in_ceiling': 3.5, 'coaxial_monitor': 5.5, 'horn_pa': 12.0}
DEFAULT_SPEAKER = 'bookshelf_wide'
DIRECTIONAL_Q = 10.0

MODULATION_HZ = (0.63, 0.8, 1.0, 1.25, 1.6, 2.0, 2.5, 3.15, 4.0, 5.0, 6.3, 8.0, 10.0, 12.5)
MAX_APPARENT_SNR_DB = 15.0
BAND_WEIGHTS = {125: 0.13, 250: 0.14, 500: 0.11, 1000: 0.12, 2000: 0.19, 4000: 0.17, 8000: 0.14}
STI_RATINGS = ((0.75, 'excellent'), (0.60, 'good'), (0.45, 'fair'), (0.30, 'poor'), (0.0, 'bad'))
PASS_RATINGS, FAIL_RATINGS = ('excellent', 'good'), ('bad',)
EARLY_S = 0.05
MIN_D50_PCT = 50.0

NOISE_PRESETS = {'quiet_garage': 35.0, 'hvac_fan': 48.0, 'rain_metal_roof': 62.0, 'dust_collector': 72.0,
                 'shop_vac': 78.0, 'air_compressor': 82.0}
DEFAULT_NOISE = 'quiet_garage'
DEFAULT_SPEECH_1M_DBA = 75.0
DEFAULT_TARGET_SNR_DB, MIN_TARGET_SNR_DB = 15.0, 10.0
SNR_TOLERANCE_DB = 0.05                     # a smaller deficit would be printed as 0.0 dB
FATIGUE_DBA = 85.0                          # a total speech level from here warns
HAZARD_DBA = 95.0                           # and from here fails

# The bounds of audio_config: EQ_LIMITS, SHELF_LIMITS and PROTECTION_LIMITS (tests/speech_clarity_advisor.py compares).
EQ_GAIN_DB = (-12.0, 0.0)
PEAKING_HZ, PEAKING_Q = (20.0, 1000.0), (0.5, 10.0)
HIGHSHELF_HZ, HIGHSHELF_Q = (1000.0, 16000.0), (0.4, 0.7071)
HIGHPASS_HZ = (20.0, 120.0)
BUTTERWORTH_Q = math.sqrt(.5)
_FILTER_BOUNDS = {'Peaking': (PEAKING_HZ, PEAKING_Q), 'Highshelf': (HIGHSHELF_HZ, HIGHSHELF_Q),
                  'Highpass': (HIGHPASS_HZ, (0.4, BUTTERWORTH_Q))}

VOICE_HIGHPASS_HZ = {'podcast': 80.0, 'sports': 100.0, 'pa': 120.0}
MUD_HZ = {'podcast': 250.0, 'sports': 300.0, 'pa': 300.0}
MODES = tuple(VOICE_HIGHPASS_HZ)
BOOMY_RT60_S, HIGHPASS_STEP_HZ = 0.8, 20.0
TARGET_RT60_S = 0.6
MUD_START_DB, MUD_DB_PER_S, MUD_MAX_DB, MUD_Q = 1.0, 3.0, 4.0, 1.0
SHELF_HZ, SHELF_GAIN_DB = 10000.0, -3.0

SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and no certified STI '
               'measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, '
               'and do not try to drown them out with speakers.')


class SpeechClarityAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SpeechClarityAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits=None):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = limits or LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        unit = f' {unit}' if unit else ''
        raise SpeechClarityAdvisorError(f'{name}: must be a finite number from {low:.10g} to {high:.10g}{unit}')
    return float(value) + 0.0               # no -0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise SpeechClarityAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _flag(value, name):
    if type(value) is not bool:
        raise SpeechClarityAdvisorError(f'{name}: must be true or false')
    return value


def _required(value, name):
    if value is None:
        raise SpeechClarityAdvisorError(f'{name}: is required', 'missing_field')
    return _number(value, name)


def _at_most_one(**given):
    names = [name for name, value in given.items() if value is not None]
    if len(names) > 1:
        raise SpeechClarityAdvisorError(f"{names[1]}: cannot be given together with {names[0]}", 'conflict')


def _band_snrs(value):
    """[(weight, SNR)], with weights that add up to 1, for one number or a dict of octave bands."""
    if type(value) is not dict:
        return [(1.0, _number(value, 'snr_db'))]
    names = {**{band: band for band in BAND_WEIGHTS}, **{str(band): band for band in BAND_WEIGHTS}}
    found = {}
    for key, item in value.items():
        if type(key) not in (int, str) or key not in names:
            raise SpeechClarityAdvisorError(f"snr_db: the bands must be of {', '.join(map(str, BAND_WEIGHTS))} Hz")
        band = names[key]
        if band in found:
            raise SpeechClarityAdvisorError(f'snr_db: the band {band} Hz is given twice')
        found[band] = _number(item, f'snr_db[{band}]', LIMITS['snr_db'])
    if not found:
        raise SpeechClarityAdvisorError('snr_db: needs at least one octave band')
    total = sum(BAND_WEIGHTS[band] for band in found)
    return [(BAND_WEIGHTS[band] / total, found[band]) for band in sorted(found)]


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _db(ratio):
    return 20 * math.log10(ratio)


# ---- room and direct sound -----------------------------------------------------------------------
def room_volume(length_m, width_m, height_m):
    """The volume in m^3 of a rectangular room; it has to be inside the limits of ``volume_m3`` too."""
    volume = (_number(length_m, 'length_m') * _number(width_m, 'width_m') * _number(height_m, 'height_m'))
    return _number(volume, 'volume_m3')


def speaker_q(preset):
    """The directivity factor Q of a named speaker type."""
    return SPEAKER_PRESETS[_choice(preset, 'speaker', SPEAKER_PRESETS)]


def noise_level(preset):
    """The level in dBA of a named noise."""
    return NOISE_PRESETS[_choice(preset, 'noise', NOISE_PRESETS)]


def critical_distance(volume_m3, rt60_s, q):
    """d_c = 0.057 * sqrt(Q * V / RT60) in metres, where direct and reverberant sound are equally loud."""
    return CRITICAL_DISTANCE_FACTOR * math.sqrt(
        _number(q, 'q') * _number(volume_m3, 'volume_m3') / _number(rt60_s, 'rt60_s'))


def direct_to_reverberant_ratio(critical_distance_m, distance_m):
    """DRR = 20 * log10(d_c / d) in dB for a listener on the axis of the speaker."""
    return _db(_number(critical_distance_m, 'critical_distance_m') / _number(distance_m, 'distance_m'))


# ---- intelligibility -----------------------------------------------------------------------------
def modulation_transfer(modulation_hz, rt60_s, snr_db, drr_db=None):
    """m(F), 0 to 1. Without ``drr_db`` all sound is taken as reverberant."""
    frequency = _number(modulation_hz, 'modulation_hz', (0.1, 100.0, 'Hz'))
    x = 2 * math.pi * frequency * _number(rt60_s, 'rt60_s') / DECAY
    noise = 1 / (1 + 10 ** (-_number(snr_db, 'snr_db') / 10))
    if drr_db is None:
        return noise / math.sqrt(1 + x * x)
    direct = 10 ** (_number(drr_db, 'drr_db') / 10)
    return noise * min(1.0, abs(direct + 1 / complex(1, x)) / (direct + 1))


def _apparent_snr(m):
    if m >= 1:
        return MAX_APPARENT_SNR_DB
    if m <= 0:
        return -MAX_APPARENT_SNR_DB
    return max(-MAX_APPARENT_SNR_DB, min(MAX_APPARENT_SNR_DB, 10 * math.log10(m / (1 - m))))


def compute_sti(rt60_s, snr_db, drr_db=None):
    """The STI proxy, 0 to 1. ``snr_db`` is in dB, or a dict by octave band; with ``drr_db`` direct sound counts too."""
    def mean_apparent_snr(snr):
        return math.fsum(_apparent_snr(modulation_transfer(frequency, rt60_s, snr, drr_db))
                         for frequency in MODULATION_HZ) / len(MODULATION_HZ)

    apparent = math.fsum(weight * mean_apparent_snr(snr) for weight, snr in _band_snrs(snr_db))
    return max(0.0, min(1.0, (apparent + MAX_APPARENT_SNR_DB) / (2 * MAX_APPARENT_SNR_DB)))


def rate_sti(sti):
    """The IEC 60268-16 rating. A value exactly on a boundary has the better rating."""
    value = _number(sti, 'sti')
    return next(name for floor, name in STI_RATINGS if value >= floor)


def compute_d50(rt60_s, drr_db):
    """D50 in percent, for an exponential decay plus direct sound."""
    direct = 10 ** (_number(drr_db, 'drr_db') / 10)
    late = math.exp(-DECAY * EARLY_S / _number(rt60_s, 'rt60_s'))
    return 100 * (direct + 1 - late) / (direct + 1)


# ---- levels --------------------------------------------------------------------------------------
def plan_speech_level(ambient_dba, target_snr_db=DEFAULT_TARGET_SNR_DB, distance_m=1.0):
    """The speech level that gives the target SNR at the listener, and if it is too loud to listen to for long."""
    ambient, target = _number(ambient_dba, 'ambient_dba'), _number(target_snr_db, 'target_snr_db')
    distance = _number(distance_m, 'distance_m')
    required = _tidy(ambient + target)
    loud = required > FATIGUE_DBA
    recommendations = []
    if loud:
        recommendations = [
            f'Do not turn up to {required:.1f} dBA. Reduce the noise at its source to at most '
            f'{max(0.0, FATIGUE_DBA - target):.1f} dBA at the listener: switch the machine off while you listen, move '
            'it to another room or into a ventilated enclosure, or put it on a remote switch.',
            'Move the speaker closer to the listener, so that it can play at a lower level for everyone else.',
            'Use a more directional speaker that points at the listener and away from walls and microphones.',
            'If the noise has to stay, wear hearing protection, with a headset for speech.']
    return {'ambient_dba': ambient, 'target_snr_db': target, 'distance_m': distance,
            'required_spl_dba': required, 'required_level_1m_dba': _tidy(required + _db(distance)),
            'fatigue_limit_dba': FATIGUE_DBA, 'exceeds_fatigue_limit': loud,
            'status': 'warn' if loud else 'pass', 'recommendations': recommendations}


def _total_speech(speech, drr, stated):
    """(total, reverberant) speech level at the listener in dBA.

    ``speech`` is the direct sound, to which the room is added, or with ``stated`` a level at the listener, which
    contains the room already.
    """
    if stated:
        return speech, speech - 10 * math.log10(1 + 10 ** (drr / 10))
    return speech + 10 * math.log10(1 + 10 ** (-drr / 10)), speech - drr


def _why_not_raise(goal, speech, total, distance, stated):
    """Why the speech must not be raised to ``goal`` dBA at the listener, or None if it may be."""
    reasons = []
    raised = _tidy(total + max(0.0, goal - speech))     # the reverberant field rises with the direct sound
    if raised >= FATIGUE_DBA:
        reasons.append(f'the total speech level at the listener would be {raised:.1f} dBA')
    near = _tidy(goal + _db(distance))
    if not stated and near >= FATIGUE_DBA:
        reasons.append(f'it takes {near:.1f} dBA at 1 m, which is too loud for anyone near the speaker')
    return ', and '.join(reasons) or None


# ---- EQ ------------------------------------------------------------------------------------------
def assert_cut_only(filters):
    """Return ``filters``, a dict of CamillaDSP filters, or raise if one could boost or is outside the safety bounds."""
    if type(filters) is not dict:
        raise SpeechClarityAdvisorError('filters: must be an object', 'unsafe_filter')
    for name, entry in filters.items():
        parameters = entry.get('parameters') if type(entry) is dict and entry.get('type') == 'Biquad' else None
        kind = parameters.get('type') if type(parameters) is dict else None
        if type(kind) is not str or kind not in _FILTER_BOUNDS:
            raise SpeechClarityAdvisorError(f"filters.{name}: must be a Biquad of the type {', '.join(_FILTER_BOUNDS)}",
                                            'unsafe_filter')
        bounds = dict(zip(('freq', 'q'), _FILTER_BOUNDS[kind]))
        if kind != 'Highpass':              # a high-pass has no gain at all
            bounds['gain'] = EQ_GAIN_DB
        if set(parameters) != {'type', *bounds}:
            raise SpeechClarityAdvisorError(f"filters.{name}: a {kind} has exactly type, {', '.join(bounds)}",
                                            'unsafe_filter')
        for field, (low, high) in bounds.items():
            value = parameters[field]
            if type(value) not in (int, float) or not low <= value <= high:
                raise SpeechClarityAdvisorError(f'filters.{name}.{field}: must be from {low:.10g} to {high:.10g}; '
                                                'this EQ only cuts', 'unsafe_filter')
    return filters


def recommend_speech_eq(rt60_s, mode='podcast', harsh_highs=False):
    """A cut-only voice EQ.

    ``filters`` holds CamillaDSP filters by name and ``names`` their order for a pipeline step. ``correction`` has the
    cuts without the high-pass in the form that a Garage Audio configuration takes for one main speaker.
    """
    rt60, mode = _number(rt60_s, 'rt60_s'), _choice(mode, 'mode', MODES)
    harsh = _flag(harsh_highs, 'harsh_highs')
    filters, reasons = {}, {}

    def add(name, reason, **parameters):
        filters[name] = {'type': 'Biquad', 'parameters': parameters}
        reasons[name] = reason

    corner = VOICE_HIGHPASS_HZ[mode] + (HIGHPASS_STEP_HZ if rt60 > BOOMY_RT60_S else 0.0)
    add('speech_highpass', 'Removes rumble and the bass boom of a garage, which mask speech.',
        type='Highpass', freq=min(corner, HIGHPASS_HZ[1]), q=BUTTERWORTH_Q)
    if rt60 > TARGET_RT60_S:
        cut = min(MUD_MAX_DB, MUD_START_DB + MUD_DB_PER_S * (rt60 - TARGET_RT60_S))
        add('speech_mud_cut', f'The room rings for {rt60:.2f} s, which makes voices chesty.',
            type='Peaking', freq=MUD_HZ[mode], q=MUD_Q, gain=-_tidy(cut, 2))
    if harsh:
        add('speech_harshness_cut', 'Softens sibilance and hiss.',
            type='Highshelf', freq=SHELF_HZ, q=HIGHSHELF_Q[1], gain=SHELF_GAIN_DB)
    assert_cut_only(filters)
    return {'mode': mode, 'cut_only': True, 'max_gain_db': EQ_GAIN_DB[1], 'filters': filters, 'names': list(filters),
            'reasons': reasons,
            'correction': [dict(entry['parameters']) for entry in filters.values() if 'gain' in entry['parameters']],
            'notes': ['Use this for speech only and take it out again for music.',
                      'With a subwoofer, put the high-pass before the crossover, so that it also covers the subwoofer.',
                      'Keep any higher high-pass that protects a speaker.']}


# ---- audit ---------------------------------------------------------------------------------------
class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.issues, self.recommendations = [], [], []

    def judge(self, name, level, message, *advice):
        self.checks.append({'name': name, 'status': level, 'message': message})
        if level != 'pass':
            self.issues.append({'check': name, 'severity': level, 'message': message,
                                'recommendation': advice[0] if advice else None})
        self.advise(*advice)

    def advise(self, *advice):
        self.recommendations.extend(text for text in advice if text not in self.recommendations)

    def texts(self, level):
        return [issue['message'] for issue in self.issues if issue['severity'] == level]

    def status(self):
        return 'fail' if self.texts('fail') else 'warn' if self.issues else 'pass'


def _volume(volume, sides):
    """(volume, diagonal or None) from the volume or from all three sides."""
    given = {name: value for name, value in sides.items() if value is not None}
    if volume is not None:
        if given:
            raise SpeechClarityAdvisorError(f'volume_m3: cannot be given together with {next(iter(given))}', 'conflict')
        return _number(volume, 'volume_m3'), None
    if not given:
        raise SpeechClarityAdvisorError('volume_m3: is required, or length_m, width_m and height_m', 'missing_field')
    for name in sides:
        _required(sides[name], name)
    return room_volume(**sides), math.hypot(*sides.values())


def _judge_intelligibility(findings, sti, rating, volume, rt60, may_raise):
    """``may_raise`` is whether the speech can be raised to a clear level without getting too loud."""
    level = 'pass' if rating in PASS_RATINGS else 'fail' if rating in FAIL_RATINGS else 'warn'
    advice = []
    if rt60 > TARGET_RT60_S:
        area = SABINE * volume * (1 / TARGET_RT60_S - 1 / rt60)
        advice.append(f'Add about {math.ceil(area)} m^2 of full absorption (area times absorption coefficient) to '
                      f'bring the RT60 from {rt60:.2f} s down to {TARGET_RT60_S:g} s: thick mineral wool panels on '
                      'walls and ceiling, heavy curtains over the bay door, rugs and filled open shelves.')
    elif level != 'pass' and not may_raise:
        advice.append('The room is dry enough, so it is the noise that masks the speech. Reduce the noise at its '
                      'source, or move the speaker closer to the listener.')
    elif level != 'pass':
        advice.append('The room is dry enough, so raise the level of the speech over the noise.')
    findings.judge('intelligibility', level, f'The estimated STI is {sti:.3f}, rated {rating}.', *advice)


def _judge_direct_sound(findings, d50, drr, critical, distance, q, clear):
    advice = []
    if drr < 0 and not (clear and d50 >= MIN_D50_PCT):
        advice.append(f'The listener is at {distance:.2f} m, outside the critical distance of {critical:.2f} m. Move '
                      'the speaker or the listener closer, or add a second speaker near the listener.')
        if q < DIRECTIONAL_Q:
            advice.append('Use a more directional speaker, such as a horn, and point it at the listener. '
                          f'Q {SPEAKER_PRESETS["horn_pa"]:g} instead of {q:g} raises the direct-to-reverberant ratio '
                          f'by {10 * math.log10(SPEAKER_PRESETS["horn_pa"] / q):.1f} dB.')
    message = f'{d50:.1f} % of the energy arrives within 50 ms (D50)'
    if d50 < MIN_D50_PCT:
        findings.judge('early_energy', 'warn', f'{message}; at least {MIN_D50_PCT:g} % is recommended.', *advice)
    else:
        findings.judge('early_energy', 'pass', f'{message}.', *advice)


def _judge_snr(findings, snr, plan, no_raise, stated, drr):
    """``no_raise`` is why the speech must not be raised to the target, or None. ``stated`` is whether the level at the
    listener was stated and not derived from the one at 1 m."""
    target = plan['target_snr_db']
    missing = _tidy(target - snr)
    met = missing < SNR_TOLERANCE_DB
    digits = 1 if met or round(snr, 1) < target else 2      # never print a missed target as reached
    message = (f'The speech is {abs(snr):.{digits}f} dB {"below" if snr < 0 and not met else "above"} the noise; '
               f'the target is {target:g} dB.')
    if met:
        findings.judge('signal_to_noise', 'pass', message)
    else:
        if plan['exceeds_fatigue_limit']:
            advice = plan['recommendations']
        elif no_raise:
            absorb = '' if stated or drr >= 0 else ', or add absorption, which lowers the reverberant level'
            advice = [f'Reduce the noise by {missing:.1f} dB at its source, or move the speaker and the listener '
                      f'closer together{absorb}. More level is no way out: {no_raise}.']
        else:
            where = '' if stated else f", which is {plan['required_level_1m_dba']:.1f} dBA at 1 m"
            advice = [f"Raise the speech by {missing:.1f} dB to {plan['required_spl_dba']:.1f} dBA at the listener"
                      f'{where}, or reduce the noise by as much.']
        findings.judge('signal_to_noise', 'fail' if snr < 0 else 'warn', message, *advice)
    if target < MIN_TARGET_SNR_DB:
        findings.advise(f'A target SNR of {target:g} dB is low. Use {MIN_TARGET_SNR_DB:g} to '
                        f'{DEFAULT_TARGET_SNR_DB:g} dB.')


def _judge_playback_level(findings, speech, total, plan, stated):
    """The hearing check, on the total level. ``speech`` is the direct sound, or the stated level."""
    required, loud = plan['required_spl_dba'], plan['exceeds_fatigue_limit']
    needs = f'The target needs {required:.1f} dBA at the listener'
    too_much = f'{needs}, above the {FATIGUE_DBA:g} dBA at which listening gets tiring and, over hours, harmful.'
    if total >= FATIGUE_DBA:
        hazard = total >= HAZARD_DBA
        parts = ('as stated there' if stated else
                 f'direct + reverberant; the direct sound alone is {speech:.1f} dBA')
        message = (f'The total speech level at the listener is {total:.1f} dBA ({parts}). From '
                   f'{HAZARD_DBA if hazard else FATIGUE_DBA:g} dBA it is '
                   f'{"a hazard to hearing" if hazard else "tiring and, over hours, harmful"}.')
        advice = (f'Turn down the speech to less than {FATIGUE_DBA:g} dBA in total at the listener. To still follow '
                  'it, reduce the noise, move the speaker and the listener closer together, or add absorption. Wear '
                  'hearing protection for as long as it is this loud.')
        if _tidy(total + required - speech) < FATIGUE_DBA:
            advice += f" {required:.1f} dBA{'' if stated else ' of direct sound'} reaches the target."
        findings.judge('playback_level', 'fail' if hazard else 'warn', f'{message} {too_much}' if loud else message,
                       advice, *plan['recommendations'])
    elif loud:
        findings.judge('playback_level', 'warn', too_much, *plan['recommendations'])
    else:
        findings.judge('playback_level', 'pass', f'{needs}.')


def audit_speech_clarity(*, volume_m3=None, length_m=None, width_m=None, height_m=None, rt60_s=None, speaker=None,
                         q=None, distance_m=None, noise=None, ambient_dba=None, target_snr_db=DEFAULT_TARGET_SNR_DB,
                         speech_level_1m_dba=None, speech_spl_dba=None, snr_db=None, mode='podcast', harsh_highs=False):
    """Judge how well speech can be followed, and return a report that is plain JSON.

    Required are ``rt60_s``, ``distance_m`` and either ``volume_m3`` or all three sides. Give at most one of ``speaker``
    (else ``bookshelf_wide``) and ``q``, one of ``noise`` (else ``quiet_garage``) and ``ambient_dba``, and one of
    ``speech_level_1m_dba`` (else 75), ``speech_spl_dba`` at the listener and ``snr_db``. For an ``snr_db`` with octave
    bands, the STI uses each band and everything else the weighted mean. Raises ValueError for invalid values.
    """
    volume, diagonal = _volume(volume_m3, {'length_m': length_m, 'width_m': width_m, 'height_m': height_m})
    rt60, distance = _required(rt60_s, 'rt60_s'), _required(distance_m, 'distance_m')
    _at_most_one(speaker=speaker, q=q)
    if q is None:
        speaker = DEFAULT_SPEAKER if speaker is None else speaker
        directivity = speaker_q(speaker)
    else:
        directivity = _number(q, 'q')
    _at_most_one(noise=noise, ambient_dba=ambient_dba)
    if ambient_dba is None:
        noise = DEFAULT_NOISE if noise is None else noise
        ambient = noise_level(noise)
    else:
        ambient = _number(ambient_dba, 'ambient_dba')
    _at_most_one(speech_level_1m_dba=speech_level_1m_dba, speech_spl_dba=speech_spl_dba, snr_db=snr_db)
    plan = plan_speech_level(ambient, target_snr_db, distance)
    eq = recommend_speech_eq(rt60, mode, harsh_highs)

    if snr_db is not None:
        snr = math.fsum(weight * item for weight, item in _band_snrs(snr_db))
        speech, source = ambient + snr, 'snr_db'
    else:
        if speech_spl_dba is not None:
            speech, source = _number(speech_spl_dba, 'speech_spl_dba'), 'speech_spl_dba'
        else:
            level = DEFAULT_SPEECH_1M_DBA if speech_level_1m_dba is None else speech_level_1m_dba
            speech, source = _number(level, 'speech_level_1m_dba') - _db(distance), 'speech_level_1m_dba'
        # At the edges of the limits this can leave the range of an SNR, where the STI is long at 0 or 1.
        snr = max(LIMITS['snr_db'][0], min(LIMITS['snr_db'][1], speech - ambient))
    band_snr = snr if snr_db is None else snr_db

    # Judged as reported, so that a rounding error does not decide.
    snr, speech = _tidy(snr), _tidy(speech)
    critical = critical_distance(volume, rt60, directivity)
    drr = direct_to_reverberant_ratio(critical, distance)
    sti, d50 = _tidy(compute_sti(rt60, band_snr)), _tidy(compute_d50(rt60, drr))
    with_direct = _tidy(compute_sti(rt60, band_snr, drr))
    stated = source != 'speech_level_1m_dba'
    total, reverberant = map(_tidy, _total_speech(speech, drr, stated))
    critical, drr, rating = _tidy(critical), _tidy(drr), rate_sti(sti)
    # A clear voice needs the default target, even if a lower one was asked for.
    clear = max(plan['required_spl_dba'], _tidy(ambient + DEFAULT_TARGET_SNR_DB))

    findings = _Findings()
    _judge_intelligibility(findings, sti, rating, volume, rt60,
                           _why_not_raise(clear, speech, total, distance, stated) is None)
    _judge_snr(findings, snr, plan, _why_not_raise(plan['required_spl_dba'], speech, total, distance, stated), stated,
               drr)
    _judge_playback_level(findings, speech, total, plan, stated)
    _judge_direct_sound(findings, d50, drr, critical, distance, directivity, rating in PASS_RATINGS)
    if diagonal is not None and distance > diagonal:
        findings.judge('geometry', 'warn', f'The listener is {distance:.2f} m away, but the diagonal of the room is '
                       f'only {diagonal:.2f} m.', 'Check the distance and the sides of the room.')
    else:
        findings.judge('geometry', 'pass', 'The distance fits the room.' if diagonal is not None else
                       'Only the volume is given, so the distance is not compared with the room.')

    urgent = [issue['recommendation'] for issue in findings.issues if issue['severity'] == 'fail']
    recommendations = list(dict.fromkeys(text for text in (*urgent, *findings.recommendations) if text))
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': 'speech_clarity_audit', 'applied': False,
            'live_sound_changed': False, 'ok': status != 'fail', 'status': status, 'verdict': status,
            'sti': sti, 'iec_rating': rating, 'sti_with_direct_sound': with_direct,
            'iec_rating_with_direct_sound': rate_sti(with_direct), 'd50_pct': d50,
            'critical_distance_m': critical, 'drr_db': drr, 'snr_db': snr, 'speech_spl_dba': speech,
            'total_speech_spl_dba': total, 'reverberant_speech_spl_dba': reverberant,
            'total_speech_source': 'stated_at_listener' if stated else 'direct_plus_reverberant',
            'required_spl_dba': plan['required_spl_dba'], 'required_level_1m_dba': plan['required_level_1m_dba'],
            'inputs': {'volume_m3': _tidy(volume), 'rt60_s': rt60, 'speaker': speaker, 'q': directivity,
                       'distance_m': distance, 'noise': noise, 'ambient_dba': ambient,
                       'target_snr_db': plan['target_snr_db'], 'speech_source': source, 'mode': mode,
                       'harsh_highs': harsh_highs},
            'eq': eq, 'checks': findings.checks, 'issues': findings.issues, 'recommendations': recommendations,
            'warnings': findings.texts('warn'), 'violations': findings.texts('fail'), 'safety_note': SAFETY_NOTE}


def list_presets():
    """The names and values of all presets."""
    return {'speakers': dict(SPEAKER_PRESETS), 'noises': dict(NOISE_PRESETS), 'modes': dict(VOICE_HIGHPASS_HZ)}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    presets = list_presets()
    parts = (('Speakers (Q)', presets['speakers'], ''), ('Noises', presets['noises'], ' dBA'),
             ('Modes (high-pass)', presets['modes'], ' Hz'))
    return '\n'.join(line for title, items, unit in parts
                     for line in (f'{title}:', *(f'  {name:<16} {value:g}{unit}' for name, value in items.items())))


def _report_text(report):
    added = report['total_speech_source'] == 'direct_plus_reverberant'
    direct = [f"  Direct speech      {report['speech_spl_dba']:.1f} dBA at the listener"] if added else []
    lines = [f"Speech clarity: {report['status'].upper()}",
             f"  STI (proxy)        {report['sti']:.3f}  {report['iec_rating']}",
             f"  with direct sound  {report['sti_with_direct_sound']:.3f}  {report['iec_rating_with_direct_sound']}",
             f"  D50                {report['d50_pct']:.1f} %",
             f"  Critical distance  {report['critical_distance_m']:.2f} m",
             f"  DRR                {report['drr_db']:+.1f} dB",
             f"  SNR                {report['snr_db']:+.1f} dB",
             *direct,
             f"  Total speech       {report['total_speech_spl_dba']:.1f} dBA at the listener "
             f"({'direct + reverberant' if added else 'as stated, room included'})",
             f"  Required speech    {report['required_spl_dba']:.1f} dBA at the listener", 'Checks:']
    lines += [f"  [{check['status']}] {check['name']}: {check['message']}" for check in report['checks']]
    lines.append('EQ (cut-only):')
    for name, entry in report['eq']['filters'].items():
        values = entry['parameters']
        gain = f", {values['gain']:g} dB" if 'gain' in values else ''
        lines.append(f"  {name}: {values['type']} {values['freq']:g} Hz, Q {values['q']:.4g}{gain}")
    if report['recommendations']:
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, report['safety_note']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.speech_clarity_advisor', allow_abbrev=False,
        description='Estimate how well speech can be followed in a garage or workshop. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    for flag, name, text in (
            ('--volume', 'volume_m3', 'volume of the room in m^3, instead of the three sides'),
            ('--length', 'length_m', 'length of the room in m'), ('--width', 'width_m', 'width of the room in m'),
            ('--height', 'height_m', 'height of the room in m'), ('--rt60', 'rt60_s', 'midband RT60 in s (required)'),
            ('--distance', 'distance_m', 'from speaker to listener in m (required)'),
            ('--q', 'q', 'directivity factor, instead of --speaker'),
            ('--ambient', 'ambient_dba', 'noise at the listener in dBA, instead of --noise'),
            ('--speech-level-1m', 'speech_level_1m_dba', f'speech at 1 m in dBA (default {DEFAULT_SPEECH_1M_DBA:g})'),
            ('--speech-spl', 'speech_spl_dba', 'speech measured at the listener in dBA'),
            ('--snr', 'snr_db', 'speech over noise at the listener in dB')):
        parser.add_argument(flag, dest=name, type=float, metavar='N', help=text)
    parser.add_argument('--target-snr', dest='target_snr_db', type=float, metavar='N', default=DEFAULT_TARGET_SNR_DB,
                        help='wanted speech over noise in dB (default %(default)g)')
    parser.add_argument('--speaker', help=f"{', '.join(SPEAKER_PRESETS)} (default {DEFAULT_SPEAKER})")
    parser.add_argument('--noise', help=f"{', '.join(NOISE_PRESETS)} (default {DEFAULT_NOISE})")
    parser.add_argument('--mode', default='podcast', help=f"{', '.join(MODES)} (default %(default)s)")
    parser.add_argument('--harsh-highs', action='store_true', help='also cut sibilance and hiss')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    return parser


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json, listing = options.pop('json'), options.pop('list_presets')
    if listing:
        print(json.dumps(list_presets(), indent=2) if as_json else _presets_text())
        return 0
    try:
        report = audit_speech_clarity(**options)
    except SpeechClarityAdvisorError as error:
        if as_json:
            print(json.dumps(error_payload(error), indent=2, allow_nan=False))
        else:
            print(f'error: {error.message}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
