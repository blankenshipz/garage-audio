"""Octave-band speech intelligibility (STI and SII) for garages, woodshops and home gyms (stdlib only).

``analyze(values)`` judges one room, voice, listener (or microphone) and noise, per octave band from 125 Hz to 8 kHz.
``camilladsp_config(values)`` and ``render_yaml(config)`` give a cut-only CamillaDSP 4.1 configuration.
For a single-number check with speaker and noise presets, use ``speech_clarity_advisor``.

Per band k:

* Critical distance d_c = 0.057 * sqrt(Q * V / RT60) and direct-to-reverberant ratio DRR = 20 log10(d_c / r).
* Speech at the listener = level at 1 m + male speech spectrum - 20 log10(r) + 10 log10(1 + 10^(-DRR / 10)).
  SNR = that level minus the octave-band noise.
* MTF for the 14 modulation frequencies 0.63 to 12.5 Hz, with g = 10^(DRR / 10) and x = 2 pi F RT60 / 13.8:
  m = abs(g + 1 / (1 + j x)) / (g + 1) * 1 / (1 + 10^(-SNR / 10)). Without direct sound (g = 0) this is the
  classic Houtgast and Steeneken formula.
* Apparent SNR = 10 log10(m / (1 - m)), limited to -15..+15 dB; TI = (SNR + 15) / 30; MTI = mean TI.
* STI = sum(alpha * MTI) - sum(beta * sqrt(MTI_k * MTI_k+1)), limited to 0..1, with the male weights.

SII is a simplified estimate: audibility = (SNR + 15) / 30 limited to 0..1, weighted with the octave-band importance
of ANSI S3.5 (250 Hz to 8 kHz). Reverberant speech counts as speech level; reverberation does not lower it. There is
no hearing threshold, self-masking, upward spread of masking or level distortion.

This is an estimate from entered values and no certified IEC 60268-16 or ANSI S3.5 measurement. It also leaves out
the auditory masking and reception threshold of IEC 60268-16, echoes and distortion. Not for alarm or evacuation
systems. The EQ is not fed back into the model: it is not claimed to raise the STI.

Read-only: nothing here plays sound, opens a device or applies a setting. ``--input`` reads the file that is named.
"""
import argparse
import json
import math
import os
import sys

SCHEMA_VERSION = 1
BANDS_HZ = (125, 250, 500, 1000, 2000, 4000, 8000)
MODULATION_HZ = (0.63, 0.8, 1.0, 1.25, 1.6, 2.0, 2.5, 3.15, 4.0, 5.0, 6.3, 8.0, 10.0, 12.5)
ALPHA = (0.085, 0.127, 0.230, 0.233, 0.309, 0.224, 0.173)
BETA = (0.085, 0.078, 0.065, 0.011, 0.047, 0.095)
SII_IMPORTANCE = (0.0, 0.0617, 0.1671, 0.2373, 0.2648, 0.2142, 0.0549)
# Male speech octave levels relative to the A-weighted level, and the A-weighting of the octave bands, in dB.
SPEECH_SPECTRUM_DB = (2.9, 2.9, -0.8, -6.8, -12.8, -18.8, -24.8)
A_WEIGHTING_DB = (-16.1, -8.6, -3.2, 0.0, 1.2, 1.0, -1.1)
CRITICAL_DISTANCE_FACTOR = 0.057
DECAY = 13.8
APPARENT_SNR_DB = 15.0
RATINGS = ((0.75, 'EXCELLENT'), (0.60, 'GOOD'), (0.45, 'FAIR'), (0.30, 'POOR'), (0.0, 'BAD'))
TIE_STI = 0.005
WARN_DBA, FAIL_DBA = 85.0, 95.0

# Safety bounds, all inclusive.
MAX_EQ_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071                        # sqrt(0.5) = 0.70710678... is above this
LIMITER_DBFS = (-12.0, -0.1)
MAX_SWEEP_DBFS = -12.0
MAX_IDENTIFY_DBFS = -20.0
MIN_TWEETER_HPF_HZ = 800.0
SUB_DELAY_MS = (0.0, 20.0)
MAX_PLAY_CAP_MIN = 240.0

# Input fields: lowest and highest value.
LIMITS = {
    'volume_m3': (1.0, 100000.0), 'distance_m': (0.1, 200.0), 'q': (0.1, 100.0), 'rt60_s': (0.05, 20.0),
    'noise_db': (0.0, 130.0), 'speech_dba_1m': (30.0, 110.0), 'limiter_dbfs': LIMITER_DBFS,
    'sweep_dbfs': (-80.0, MAX_SWEEP_DBFS), 'identify_dbfs': (-80.0, MAX_IDENTIFY_DBFS),
    'play_cap_min': (1.0, MAX_PLAY_CAP_MIN), 'tweeter_hpf_hz': (MIN_TWEETER_HPF_HZ, 10000.0),
    'sub_delay_ms': SUB_DELAY_MS}
REQUIRED = ('volume_m3', 'rt60_s', 'noise_db', 'distance_m')
DEFAULTS = {'q': 2.0, 'speech_dba_1m': 65.0, 'limiter_dbfs': -1.0, 'sweep_dbfs': -18.0, 'identify_dbfs': -30.0,
            'play_cap_min': MAX_PLAY_CAP_MIN, 'tweeter_hpf_hz': None, 'sub_delay_ms': None}
PER_BAND = ('rt60_s', 'q', 'noise_db')      # one value for each band
ONE_OR_PER_BAND = ('rt60_s', 'q')           # or one value for all

MAX_JSON_BYTES = 65536
MAX_JSON_DEPTH = 8

SAFETY_NOTE = ('Estimate from entered values, not a certified IEC 60268-16 or ANSI S3.5 measurement. Not for alarm or '
               'evacuation systems. Nothing was played or changed.')


def _preset(description, volume, distance, q, speech, rt60, noise, **more):
    return {'description': description,
            'values': {'volume_m3': volume, 'distance_m': distance, 'q': q, 'speech_dba_1m': speech,
                       'rt60_s': rt60, 'noise_db': noise, **more}}


_SHOP_RT60 = [1.2, 1.1, 1.0, 0.9, 0.9, 0.8, 0.7]
PRESETS = {
    'podcast-treated-corner': _preset(
        'Podcast, treated garage corner, close mic', 60.0, 0.3, 2.0, 65.0,
        [0.5, 0.45, 0.35, 0.3, 0.3, 0.3, 0.25], [40, 34, 28, 24, 20, 16, 12]),
    'podcast-bare-concrete': _preset(
        'Podcast, bare concrete garage, wall echo, mic at 1.5 m', 80.0, 1.5, 2.0, 65.0,
        [1.9, 1.8, 1.7, 1.6, 1.5, 1.2, 0.9], [45, 40, 35, 32, 28, 24, 20]),
    'podcast-box-fan': _preset(
        'Podcast next to a running box fan', 70.0, 0.8, 2.0, 62.0,
        [0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.55], [55, 57, 55, 52, 48, 42, 36]),
    'audiobook-closet-booth': _preset(
        'Audiobook narration in a lined closet booth', 12.0, 0.2, 2.0, 62.0,
        [0.4, 0.3, 0.25, 0.2, 0.2, 0.2, 0.2], [35, 28, 22, 18, 15, 12, 10]),
    'woodshop-dust-collector': _preset(
        'Woodshop instruction with the dust collector running', 150.0, 2.5, 2.0, 75.0,
        _SHOP_RT60, [78, 80, 79, 77, 74, 70, 64]),
    'woodshop-bench-narration': _preset(
        'Woodshop video narration, machines off, close mic', 150.0, 0.5, 2.0, 65.0,
        _SHOP_RT60, [45, 40, 36, 33, 30, 26, 22]),
    'concrete-wall-workshop-talk': _preset(
        'Workshop talk to a group between hard concrete walls', 180.0, 4.0, 2.0, 72.0,
        [2.8, 2.7, 2.5, 2.4, 2.2, 1.8, 1.3], [48, 44, 40, 37, 34, 30, 26]),
    'sports-commentary-garage': _preset(
        'Sports commentary over the TV in a garage', 90.0, 2.0, 5.0, 74.0,
        [1.3, 1.2, 1.1, 1.0, 0.95, 0.85, 0.7], [58, 60, 62, 62, 58, 52, 45]),
    'garage-gym-coach': _preset(
        'Coaching cues in a garage gym, two-way speakers and a subwoofer', 100.0, 3.0, 4.0, 78.0,
        [1.6, 1.5, 1.4, 1.3, 1.2, 1.0, 0.8], [62, 65, 66, 64, 60, 55, 48],
        tweeter_hpf_hz=2000.0, sub_delay_ms=4.0),
    'gym-pa-commentary': _preset(
        'Commentary on a horn PA in a small gym', 400.0, 8.0, 10.0, 85.0,
        [2.2, 2.1, 2.0, 1.9, 1.8, 1.5, 1.1], [60, 62, 64, 65, 62, 57, 50]),
}


class SpeechSTIError(ValueError):
    """A refusal with a stable ``code``. Its message is one line."""

    def __init__(self, message, code='invalid_argument'):
        message = ' '.join(message.split())
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'error': {'code': error.code, 'message': error.message}}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits):
    """A finite float inside the limits; bools, texts, NaN, infinities and huge ints are refused."""
    low, high = limits
    refusal = f'{name}: must be a finite number from {low:g} to {high:g}'
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpeechSTIError(refusal)
    try:
        number = float(value)
    except OverflowError:
        raise SpeechSTIError(refusal) from None
    if not math.isfinite(number) or not low <= number <= high:
        raise SpeechSTIError(refusal)
    return number + 0.0


def validate(values):
    """All inputs as a new dict with defaults filled in; per-band fields become lists of seven floats."""
    if type(values) is not dict:
        raise SpeechSTIError('input: must be a JSON object')
    unknown = [key for key in values if key not in LIMITS]
    if unknown:
        raise SpeechSTIError(f'input: unknown field {ascii(unknown[0])[:60]}', 'unknown_field')
    missing = [name for name in REQUIRED if name not in values]
    if missing:
        raise SpeechSTIError(f'{missing[0]}: is required', 'missing_field')
    result = {}
    for name, limits in LIMITS.items():
        value = values.get(name, DEFAULTS.get(name))
        if value is None and name not in values and name in DEFAULTS:
            result[name] = None
        elif name in PER_BAND:
            if type(value) not in (list, tuple):
                if name not in ONE_OR_PER_BAND:
                    raise SpeechSTIError(f'{name}: must be a list of {len(BANDS_HZ)} numbers, 125 Hz to 8 kHz')
                value = [value] * len(BANDS_HZ)
            if len(value) != len(BANDS_HZ):
                raise SpeechSTIError(f'{name}: must have {len(BANDS_HZ)} values, 125 Hz to 8 kHz')
            result[name] = [_number(item, f'{name}[{band}]', limits) for band, item in zip(BANDS_HZ, value)]
        else:
            result[name] = _number(value, name, limits)
    return result


def preset_values(name):
    """A copy of the values of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise SpeechSTIError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {key: list(value) if type(value) is list else value for key, value in PRESETS[name]['values'].items()}


# ---- physics -------------------------------------------------------------------------------------
def critical_distance(volume_m3, rt60_s, q):
    """d_c in metres."""
    return CRITICAL_DISTANCE_FACTOR * math.sqrt(
        _number(q, 'q', LIMITS['q']) * _number(volume_m3, 'volume_m3', LIMITS['volume_m3'])
        / _number(rt60_s, 'rt60_s', LIMITS['rt60_s']))


def direct_to_reverberant_db(critical_distance_m, distance_m):
    return 20 * math.log10(critical_distance_m / distance_m)


def mtf(modulation_hz, rt60_s, snr_db, drr_db=None):
    """Modulation transfer 0..1. ``rt60_s`` 0 means no reverberation, ``snr_db`` None means no noise,
    ``drr_db`` None means no direct sound."""
    x = 2 * math.pi * modulation_hz * rt60_s / DECAY
    reverberant = 1 / complex(1, x)
    if drr_db is None:
        room = abs(reverberant)
    else:
        direct = 10 ** (drr_db / 10)
        room = abs(direct + reverberant) / (direct + 1)
    noise = 1.0 if snr_db is None else 1 / (1 + 10 ** (-snr_db / 10))
    return min(1.0, room * noise)


def transmission_index(m):
    """TI 0..1 from the apparent SNR, which is limited to +/-15 dB."""
    if m >= 1:
        apparent = APPARENT_SNR_DB
    elif m <= 0:
        apparent = -APPARENT_SNR_DB
    else:
        apparent = max(-APPARENT_SNR_DB, min(APPARENT_SNR_DB, 10 * math.log10(m / (1 - m))))
    return (apparent + APPARENT_SNR_DB) / (2 * APPARENT_SNR_DB)


def mti(rt60_s, snr_db, drr_db=None):
    return math.fsum(transmission_index(mtf(f, rt60_s, snr_db, drr_db)) for f in MODULATION_HZ) / len(MODULATION_HZ)


def sti_from_mti(values):
    """The weighted STI of seven MTI values, limited to 0..1."""
    total = math.fsum(a * m for a, m in zip(ALPHA, values))
    redundancy = math.fsum(b * math.sqrt(values[k] * values[k + 1]) for k, b in enumerate(BETA))
    return max(0.0, min(1.0, total - redundancy))


def sii_from_snr(snrs):
    """The simplified SII of seven band SNRs."""
    return math.fsum(weight * max(0.0, min(1.0, (snr + 15) / 30)) for weight, snr in zip(SII_IMPORTANCE, snrs))


def rate(sti):
    """The rating of an unrounded STI. A value on a boundary has the better rating."""
    return next(name for floor, name in RATINGS if sti >= floor)


def shown_sti(sti, digits=3):
    """The STI rounded for print, never across a rating boundary."""
    value = round(sti, digits)
    if rate(value) != rate(sti):            # only rounding up can cross
        value = round(value - 10 ** -digits, digits)
    return value


def dominant_bottleneck(sti, without_noise, without_reverberation):
    """'none' if already excellent, else 'noise', 'reverberation' or, within 0.005 STI, 'both'."""
    if sti >= RATINGS[0][0]:
        return 'none'
    noise, reverberation = without_noise - sti, without_reverberation - sti
    if abs(noise - reverberation) <= TIE_STI:
        return 'both'
    return 'noise' if noise > reverberation else 'reverberation'


def _a_weighted(levels):
    return 10 * math.log10(math.fsum(10 ** ((level + a) / 10) for level, a in zip(levels, A_WEIGHTING_DB)))


def analyze(values):
    """The report for one set of inputs, as a dict ready for JSON."""
    inputs = validate(values)
    distance = inputs['distance_m']
    bands, speech_levels = [], []
    for index, hz in enumerate(BANDS_HZ):
        rt60, noise = inputs['rt60_s'][index], inputs['noise_db'][index]
        dc = critical_distance(inputs['volume_m3'], rt60, inputs['q'][index])
        drr = direct_to_reverberant_db(dc, distance)
        speech = (inputs['speech_dba_1m'] + SPEECH_SPECTRUM_DB[index] - 20 * math.log10(distance)
                  + 10 * math.log10(1 + 10 ** (-drr / 10)))
        speech_levels.append(speech)
        snr = speech - noise
        bands.append({'hz': hz, 'rt60_s': rt60, 'noise_db': noise, 'speech_db': speech, 'snr_db': snr,
                      'critical_distance_m': dc, 'drr_db': drr, 'mti': mti(rt60, snr, drr),
                      'mti_without_noise': mti(rt60, None, drr), 'mti_without_reverberation': mti(0.0, snr, drr)})
    sti = sti_from_mti([band['mti'] for band in bands])
    without_noise = sti_from_mti([band['mti_without_noise'] for band in bands])
    without_reverberation = sti_from_mti([band['mti_without_reverberation'] for band in bands])
    rating = rate(sti)
    bottleneck = dominant_bottleneck(sti, without_noise, without_reverberation)
    speech_dba, noise_dba = _a_weighted(speech_levels), _a_weighted(inputs['noise_db'])
    warnings = []
    loudest = max(speech_dba, noise_dba)
    if loudest >= WARN_DBA:
        warnings.append(f'Level at the listener reaches {WARN_DBA:g} dBA or more: wear hearing protection and do not '
                        'turn the speech up to beat the noise.')
    status = 'fail' if rating == 'BAD' or loudest >= FAIL_DBA else \
        'warn' if rating in ('POOR', 'FAIR') or warnings else 'pass'
    dc_1k = bands[BANDS_HZ.index(1000)]['critical_distance_m']
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'status': status,
            'sti': sti, 'rating': rating, 'sii': sii_from_snr([band['snr_db'] for band in bands]),
            'bottleneck': bottleneck, 'sti_without_noise': without_noise,
            'sti_without_reverberation': without_reverberation, 'critical_distance_1khz_m': dc_1k,
            'distance_m': distance, 'speech_dba': speech_dba, 'noise_dba': noise_dba, 'bands': bands,
            'eq': _voice_eq(inputs), 'recommendations': _advice(bottleneck, distance, dc_1k),
            'warnings': warnings, 'inputs': inputs, 'safety_note': SAFETY_NOTE}


def _advice(bottleneck, distance, dc):
    texts = []
    if bottleneck in ('noise', 'both'):
        texts.append('Lower the noise at its source: stop the fan or dust collector while you talk, or move it out.')
    if bottleneck in ('reverberation', 'both'):
        texts.append('Add absorption: mineral wool panels, curtains or moving blankets on parallel hard walls.')
    if distance > dc:
        texts.append(f'The listener is beyond the critical distance of {dc:.2f} m: move closer or use a headset.')
    texts.append('The EQ only cuts. It is not part of the estimate and is not claimed to raise the STI.')
    return texts


# ---- EQ and CamillaDSP ---------------------------------------------------------------------------
def _biquad(kind, freq, q, gain=None):
    parameters = {'type': kind, 'freq': freq, 'q': q}
    if gain is not None:
        parameters['gain'] = gain
    return {'type': 'Biquad', 'parameters': parameters}


def eq_filters(values):
    """The voice EQ: an 80 Hz high-pass, and in a live room cuts of the boom. No gain is above 0 dB."""
    return _voice_eq(validate(values))


def _voice_eq(inputs):
    """``eq_filters`` for inputs that ``validate`` returned; their unset optional fields are None."""
    rt125, rt250 = inputs['rt60_s'][0], inputs['rt60_s'][1]
    filters = {'rumble_highpass': _biquad('Highpass', 80.0, MAX_SHELF_Q)}
    longest = max(rt125, rt250)
    if longest > 0.6:
        cut = -round(min(4.0, 1.0 + 3.0 * (longest - 0.6)), 2)
        filters['boom_cut'] = _biquad('Peaking', 160.0 if rt125 > rt250 else 250.0, 1.0, cut)
    if rt125 > 1.5:
        filters['low_shelf_cut'] = _biquad('Lowshelf', 120.0, MAX_SHELF_Q, -2.0)
    assert_safe_filters(filters)
    return filters


def assert_safe_filters(filters):
    """Raise unless every filter is one of the allowed kinds and inside the safety bounds."""
    def refuse(name, why):
        raise SpeechSTIError(f'filters.{name}: {why}', 'unsafe_filter')

    if type(filters) is not dict:
        refuse('*', 'must be an object')
    for name, entry in filters.items():
        parameters = entry.get('parameters') if type(entry) is dict else None
        if type(parameters) is not dict:
            refuse(name, 'needs a type and parameters')
        kind, sub = entry.get('type'), parameters.get('type')
        if kind == 'Limiter' and set(parameters) == {'clip_limit'}:
            _number(parameters['clip_limit'], f'filters.{name}.clip_limit', LIMITER_DBFS)
        elif kind == 'Delay' and set(parameters) == {'delay', 'unit'} and parameters['unit'] == 'ms':
            _number(parameters['delay'], f'filters.{name}.delay', SUB_DELAY_MS)
        elif kind == 'BiquadCombo' and sub in ('LinkwitzRileyHighpass', 'LinkwitzRileyLowpass') \
                and set(parameters) == {'type', 'freq', 'order'} and parameters['order'] == 4:
            floor = MIN_TWEETER_HPF_HZ if name == 'tweeter_highpass' else 20.0
            _number(parameters['freq'], f'filters.{name}.freq', (floor, 10000.0))
            if name == 'tweeter_highpass' and sub != 'LinkwitzRileyHighpass':
                refuse(name, 'must be a high-pass')
        elif kind == 'Biquad' and sub in ('Highpass', 'Peaking', 'Lowshelf', 'Highshelf') \
                and name != 'tweeter_highpass':
            expected = {'type', 'freq', 'q'} | (set() if sub == 'Highpass' else {'gain'})
            if set(parameters) != expected:
                refuse(name, 'has wrong parameters')
            _number(parameters['freq'], f'filters.{name}.freq', (20.0, 20000.0))
            _number(parameters['q'], f'filters.{name}.q', (0.1, 10.0 if sub == 'Peaking' else MAX_SHELF_Q))
            if sub != 'Highpass':
                _number(parameters['gain'], f'filters.{name}.gain', (-24.0, MAX_EQ_GAIN_DB))
        else:
            refuse(name, 'is not an allowed filter')
    return filters


def camilladsp_config(values):
    """A host-agnostic CamillaDSP 4.1 configuration as a dict: stereo in, placeholder devices, a limiter last on every
    output. ``tweeter_hpf_hz`` gives woofer and tweeter outputs, ``sub_delay_ms`` adds a subwoofer output."""
    inputs = validate(values)
    crossover, sub_delay = inputs['tweeter_hpf_hz'], inputs['sub_delay_ms']
    filters = eq_filters(values)
    voice = list(filters)
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': inputs['limiter_dbfs']}}
    mains, tweeters = [0, 1], []
    routes = [[(0, 0.0)], [(1, 0.0)]]
    if crossover is not None:
        tweeters = [2, 3]
        routes += [[(0, 0.0)], [(1, 0.0)]]
        for name, kind in (('woofer_lowpass', 'Lowpass'), ('tweeter_highpass', 'Highpass')):
            filters[name] = {'type': 'BiquadCombo', 'parameters': {
                'type': 'LinkwitzRiley' + kind, 'freq': crossover, 'order': 4}}
    sub = None
    if sub_delay is not None:
        sub = len(routes)
        routes.append([(0, -6.1), (1, -6.1)])       # the mono sum stays below 0 dB
        filters['sub_highpass'] = _biquad('Highpass', 30.0, MAX_SHELF_Q)
        filters['sub_lowpass'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'LinkwitzRileyLowpass', 'freq': 80.0, 'order': 4}}
        filters['sub_delay'] = {'type': 'Delay', 'parameters': {'delay': sub_delay, 'unit': 'ms'}}

    def step(channels, names):
        return {'type': 'Filter', 'channels': channels, 'names': names}

    pipeline = [{'type': 'Mixer', 'name': 'outputs'}]
    if tweeters:
        pipeline += [step(mains, voice + ['woofer_lowpass', 'limiter']),
                     step(tweeters, ['tweeter_highpass', 'limiter'])]  # the voice EQ acts below the crossover only
    else:
        pipeline.append(step(mains, voice + ['limiter']))
    if sub is not None:
        pipeline.append(step([sub], ['sub_highpass', 'sub_lowpass', 'sub_delay', 'limiter']))
    assert_safe_filters(filters)
    mapping = [{'dest': dest, 'sources': [{'channel': source, 'gain': gain} for source, gain in sources]}
               for dest, sources in enumerate(routes)]
    return {'devices': {'samplerate': 48000, 'chunksize': 1024,
                        'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                        'playback': {'type': 'Stdout', 'channels': len(routes), 'format': 'F32_LE'}},
            'mixers': {'outputs': {'channels': {'in': 2, 'out': len(routes)}, 'mapping': mapping}},
            'filters': filters, 'pipeline': pipeline}


def _scalar(value):
    if type(value) is int:
        return str(value)
    if type(value) is float:                # fixed notation: YAML 1.1 reads 1e-05 as a text
        text = f'{value + 0.0:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is str and value and all(c.isascii() and (c.isalnum() or c == '_') for c in value):
        return value
    raise SpeechSTIError('yaml: unsupported value', 'internal')


def _yaml(value, indent):
    pad = ' ' * indent
    lines = []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) is dict or type(item) is list and item and type(item[0]) is dict:
                lines += [f'{pad}{_scalar(key)}:', *_yaml(item, indent + 2)]
            elif type(item) is list:
                lines.append(f"{pad}{_scalar(key)}: [{', '.join(map(_scalar, item))}]")
            else:
                lines.append(f'{pad}{_scalar(key)}: {_scalar(item)}')
    else:
        for item in value:
            block = _yaml(item, indent + 2)
            lines += [f'{pad}- {block[0].lstrip()}', *block[1:]]
    return lines


def render_yaml(config):
    """The configuration as YAML text, after its filters and mixer gains have been checked again."""
    assert_safe_filters(config['filters'])
    for mixer in config['mixers'].values():
        for route in mixer['mapping']:
            for source in route['sources']:
                _number(source['gain'], 'mixer.gain', (-24.0, MAX_EQ_GAIN_DB))
    return '\n'.join(['# Cut-only voice EQ for CamillaDSP 4.1. Set the devices before use. Not applied.',
                      *_yaml(config, 0)]) + '\n'


# ---- JSON input ----------------------------------------------------------------------------------
def _depth(text):
    """The deepest nesting of [ and { outside of strings."""
    depth = deepest = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            deepest = max(deepest, depth)
        elif char in ']}':
            depth -= 1
    return deepest


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SpeechSTIError(f'input: duplicate key {ascii(key)[:60]}', 'invalid_json')
        result[key] = value
    return result


def _constant(name):
    raise SpeechSTIError(f'input: {name} is not allowed', 'invalid_json')


def parse_json(data):
    """An object from JSON bytes, with guards for size, depth, duplicate keys, NaN and Infinity."""
    if len(data) > MAX_JSON_BYTES:
        raise SpeechSTIError(f'input: is larger than {MAX_JSON_BYTES} bytes', 'too_large')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise SpeechSTIError('input: is not UTF-8 text', 'invalid_json') from None
    if _depth(text) > MAX_JSON_DEPTH:
        raise SpeechSTIError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_deep')
    try:
        value = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except SpeechSTIError:
        raise
    except (ValueError, RecursionError):
        raise SpeechSTIError('input: is not valid JSON', 'invalid_json') from None
    if type(value) is not dict:
        raise SpeechSTIError('input: must be a JSON object', 'invalid_json')
    return value


def read_input(path):
    """The object in a file, or on stdin for '-'."""
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_JSON_BYTES + 1)
        else:
            with open(path, 'rb') as handle:
                data = handle.read(MAX_JSON_BYTES + 1)
    except (OSError, ValueError, AttributeError):
        raise SpeechSTIError('input: cannot be read', 'unreadable') from None
    return parse_json(data)


# ---- command line --------------------------------------------------------------------------------
def thresholds():
    return {'ratings': {name: floor for floor, name in RATINGS},
            'safety': {'max_eq_gain_db': MAX_EQ_GAIN_DB, 'max_shelf_q': MAX_SHELF_Q,
                       'limiter_dbfs': list(LIMITER_DBFS), 'max_sweep_dbfs': MAX_SWEEP_DBFS,
                       'max_identify_dbfs': MAX_IDENTIFY_DBFS, 'min_tweeter_hpf_hz': MIN_TWEETER_HPF_HZ,
                       'sub_delay_ms': list(SUB_DELAY_MS), 'max_play_cap_min': MAX_PLAY_CAP_MIN},
            'inputs': {name: list(limits) for name, limits in LIMITS.items()}}


def _rounded(report):
    """The report for JSON: six decimals, and an STI that agrees with its rating."""
    def walk(value):
        if type(value) is float:
            return round(value, 6) + 0.0
        if type(value) is dict:
            return {key: walk(item) for key, item in value.items()}
        if type(value) is list:
            return [walk(item) for item in value]
        return value

    result = walk(report)
    result['sti'] = shown_sti(report['sti'], 6)
    return result


def format_report(name, report):
    lines = [f'Speech intelligibility: {name}',
             f"  Status           {report['status']}",
             f"  STI              {shown_sti(report['sti']):.3f}  {report['rating']}",
             f"  SII (simplified) {report['sii']:.3f}",
             f"  Bottleneck       {report['bottleneck']}",
             f"  Without noise    STI {report['sti_without_noise']:.3f}",
             f"  Without reverb   STI {report['sti_without_reverberation']:.3f}",
             f"  Distance         {report['distance_m']:g} m; critical distance at 1 kHz "
             f"{report['critical_distance_1khz_m']:.2f} m",
             f"  At the listener  speech {report['speech_dba']:.1f} dBA, noise {report['noise_dba']:.1f} dBA",
             '  Hz    RT60 s  SNR dB   D_c m    MTI']
    lines += [f"  {band['hz']:<5} {band['rt60_s']:>6.2f} {band['snr_db']:>7.1f} {band['critical_distance_m']:>7.2f} "
              f"{band['mti']:>6.3f}" for band in report['bands']]
    lines.append('Voice EQ (cut only):')
    for label, entry in report['eq'].items():
        p = entry['parameters']
        gain = f", {p['gain']:g} dB" if 'gain' in p else ''
        lines.append(f"  {label:<16} {p['type']} {p['freq']:g} Hz, Q {p['q']:g}{gain}")
    lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    lines += [f'Warning: {text}' for text in report['warnings']]
    return '\n'.join([*lines, report['safety_note']])


def format_comparison(rows):
    lines = [f"{'Name':<30} {'STI':>5}  {'Rating':<9} {'SII':>5}  {'Bottleneck':<13} Status"]
    lines += [f"{name:<30} {shown_sti(report['sti']):>5.3f}  {report['rating']:<9} {report['sii']:>5.3f}  "
              f"{report['bottleneck']:<13} {report['status']}" for name, report in rows]
    best = max(rows, key=lambda row: row[1]['sti'])[0]
    return '\n'.join([*lines, f'Highest STI: {best}', SAFETY_NOTE])


def format_presets():
    return '\n'.join(['Presets:', *(f"  {name:<30} {entry['description']}" for name, entry in PRESETS.items())])


def format_thresholds():
    lines = ['STI ratings (a value on a boundary has the better rating):']
    lines += [f'  {name:<10} from {floor:.2f}' for floor, name in RATINGS]
    lines.append('Safety bounds (inclusive):')
    lines += [f'  {key:<20} {value}' for key, value in thresholds()['safety'].items()]
    lines.append('Input ranges (inclusive):')
    lines += [f'  {key:<20} {low:g} to {high:g}' for key, (low, high) in LIMITS.items()]
    return '\n'.join(lines)


def _emit(text, stream_name='stdout'):
    """Print. A reader that left is no error and must not change the exit status or cause noise."""
    stream = getattr(sys, stream_name)
    if stream is None:                              # a closed descriptor
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # so that the flush at exit does not fail again
        os.dup2(sink, stream.fileno())
        os.close(sink)


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Usage(message)

    def print_help(self, file=None):
        _emit(self.format_help().rstrip('\n'))


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.speech_intelligibility_sti_engine', allow_abbrev=False,
                     description='Estimate STI and SII from entered values. Read-only.',
                     epilog='Exit status: 0 pass or warn (and dsp-config, presets, thresholds), 1 fail, '
                            '2 invalid values or arguments.')
    commands = parser.add_subparsers(dest='command', required=True, parser_class=_Parser)
    for command, text in (('analyze', 'STI, SII, rating and bottleneck'), ('compare', 'compare two or more setups'),
                          ('dsp-config', 'cut-only CamillaDSP 4.1 YAML'), ('presets', 'list the presets'),
                          ('thresholds', 'ratings and limits')):
        sub = commands.add_parser(command, help=text, description=text, allow_abbrev=False)
        sub.add_argument('--json', action='store_true', help='print JSON')
        if command in ('analyze', 'compare', 'dsp-config'):
            sub.add_argument('--preset', action='append', metavar='NAME', help='a preset (see presets)')
            sub.add_argument('--input', action='append', metavar='FILE',
                             help="JSON object, '-' for stdin; its fields replace those of --preset")
        if command in ('analyze', 'compare'):
            sub.add_argument('--all', action='store_true', help='all presets')
    return parser


def _single(args):
    """(name, values) of at most one preset and one input, which replaces fields of the preset."""
    presets, inputs = args.preset or [], args.input or []
    if len(presets) > 1 or len(inputs) > 1:
        raise SpeechSTIError('arguments: give --preset and --input at most once', 'usage')
    if not presets and not inputs:
        raise SpeechSTIError('arguments: give --preset NAME or --input FILE', 'usage')
    values = preset_values(presets[0]) if presets else {}
    if inputs:
        values.update(read_input(inputs[0]))
    return (presets[0] if presets else 'input') + (' with input' if presets and inputs else ''), values


def _run(args):
    """(exit status, text)"""
    as_json = args.json

    def dump(value):
        return json.dumps(value, indent=2, allow_nan=False)

    if args.command == 'presets':
        return 0, dump(PRESETS) if as_json else format_presets()
    if args.command == 'thresholds':
        return 0, dump(thresholds()) if as_json else format_thresholds()
    if args.command == 'dsp-config':
        name, values = _single(args)
        config = camilladsp_config(values)
        text = render_yaml(config)
        return 0, dump({'applied': False, 'name': name, 'config': config, 'yaml': text}) if as_json \
            else text.rstrip('\n')
    if args.all and (args.preset or args.input):
        raise SpeechSTIError('arguments: --all cannot be given with --preset or --input', 'usage')
    if args.command == 'analyze' and not args.all:
        rows = [_single(args)]
    elif args.all:
        rows = [(name, preset_values(name)) for name in PRESETS]
    else:
        inputs = args.input or []
        if inputs.count('-') > 1:
            raise SpeechSTIError('arguments: stdin can be read only once', 'usage')
        rows = [(name, preset_values(name)) for name in args.preset or []]
        rows += [(f'input {number}', read_input(path)) for number, path in enumerate(inputs, 1)]
        if len(rows) < 2:
            raise SpeechSTIError('arguments: compare needs two or more of --preset and --input, or --all', 'usage')
    reports = [(name, analyze(values)) for name, values in rows]
    status = 1 if any(report['status'] == 'fail' for _, report in reports) else 0
    if args.command == 'analyze' and not args.all:
        name, report = reports[0]
        return status, dump(_rounded(report)) if as_json else format_report(name, report)
    if as_json:
        return status, dump([{'name': name, **_rounded(report)} for name, report in reports])
    return status, format_comparison(reports)


def main(argv=None):
    """0 is pass or warn, 1 fail, 2 invalid values or arguments."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        status, text = _run(_parser().parse_args(argv))
    except (_Usage, SpeechSTIError) as caught:
        error = caught if isinstance(caught, SpeechSTIError) else SpeechSTIError(f'arguments: {caught}', 'usage')
        message = error.message.encode('ascii', 'backslashreplace').decode('ascii')
        if '--json' in argv:
            _emit(json.dumps(error_payload(error), indent=2))
        _emit(f'error: {message}', 'stderr')
        return 2
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
