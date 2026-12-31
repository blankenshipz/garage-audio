"""Is a measurement sweep good enough to EQ from? SNR, ADC clipping, rattle THD and sweep length (stdlib only).

``analyze`` takes the levels of a finished log sweep, recorded with a USB microphone such as a UMIK-1, and says per
octave band whether an EQ may trust it. With N = synchronous_averages:

    raw_snr_db              sweep_spl_db - noise_floor_spl_db
    effective_snr_db        raw_snr_db + 10 log10(N)
    min_sweep_duration_s    max(2.0, 2.5 * room_rt60_s)
    recommended_averages    ceil(10 ^ ((25.0 - raw_snr_db) / 10)) of the band with the lowest raw SNR, from 1 to 16

A band is trusted (``eq_trusted``) only if all of these hold; every one that does not is a mask reason:

    LOW_SNR            effective_snr_db >= 20.0
    HIGH_THD           thd_pct <= 5.0
    MIC_CLIPPED        mic_peak_input_dbfs < -1.0
    SWEEP_TOO_SHORT    sweep_duration_s >= min_sweep_duration_s

The verdict:

    INVALID_RETAKE_SWEEP     the ADC clipped, the sweep is too short, or less than 50 % of the bands are trusted
    VALID_FOR_EQ             every band is trusted
    PARTIAL_MASKED_FOR_EQ    anything else: EQ the trusted bands only

Conventions:

- ``octave_bands`` is a dict keyed by the band in Hz, a number or its text ({63: {...}} or {"63": {...}}), or a list of
  dicts with ``freq_hz``. Each band has ``sweep_spl_db``, ``noise_floor_spl_db`` and ``thd_pct``. Not every band has to be
  given; those that are not are in ``bands_not_measured`` and do not count in the verdict.
- Both SPL values are of ONE sweep and in the same bandwidth. N counts all sweeps of an average, so recommended_averages
  is a total and does not come on top of N.
- 10 log10(N) holds for time-aligned sweeps and noise that is not correlated between them. Averaging lowers neither
  distortion nor a hum that is in step with the sweeps.
- Comparisons with calculated values allow for 1e-9, so that rounding never decides at a threshold.

The sweep never goes above -12 dBFS and direct speaker identification never above -20 dBFS: averages improve the SNR, not
level. The configuration is for a FULL-SCALE sweep file: its Gain is sweep_level_dbfs, so that no file can exceed it.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, NAME, SAMPLE_RATE_HZ

SCHEMA_VERSION = 1

# ---- verdicts, flags and mask reasons
VALID_FOR_EQ = 'VALID_FOR_EQ'
PARTIAL_MASKED_FOR_EQ = 'PARTIAL_MASKED_FOR_EQ'
INVALID_RETAKE_SWEEP = 'INVALID_RETAKE_SWEEP'

SWEEP_VALID_ALL_BANDS_TRUSTED = 'SWEEP_VALID_ALL_BANDS_TRUSTED'
LOW_SNR_BANDS_MASKED_WARN = 'LOW_SNR_BANDS_MASKED_WARN'
RATTLE_OR_DISTORTION_THD_MASKED_WARN = 'RATTLE_OR_DISTORTION_THD_MASKED_WARN'
MIC_ADC_CLIPPING_DETECTED = 'MIC_ADC_CLIPPING_DETECTED'
SWEEP_WRAPAROUND_TOO_SHORT = 'SWEEP_WRAPAROUND_TOO_SHORT'
MEASUREMENT_CEILINGS_VERIFIED = 'MEASUREMENT_CEILINGS_VERIFIED'

LOW_SNR, HIGH_THD, MIC_CLIPPED, SWEEP_TOO_SHORT = 'LOW_SNR', 'HIGH_THD', 'MIC_CLIPPED', 'SWEEP_TOO_SHORT'

# ---- hard safety limits; no option relaxes them, and both ends are allowed
SWEEP_LEVEL_DBFS = (-60.0, -12.0)
MAX_IDENTIFY_DBFS = -20.0
AVERAGES = (1, 64)
MAX_DURATION_S, MAX_RT60_S = 60.0, 5.0
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE = 18.0, 0.75      # the share is of the port tuning
MAX_SUBSONIC_HZ = 200.0
PORT_TUNING_HZ = (5.0, 200.0)               # what dsp_linter accepts
ENCLOSURES = ('sealed', 'ported')

# ---- thresholds
BANDS_HZ = (31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0)
MIN_SNR_DB, TARGET_SNR_DB = 20.0, 25.0
MAX_THD_PCT = 5.0
CLIP_DBFS = -1.0
MIN_DURATION_S, DURATION_PER_RT60 = 2.0, 2.5
MAX_RECOMMENDED_AVERAGES = 16
MIN_TRUSTED_SHARE = 0.5
TOLERANCE = 1e-9

SPL_DB = (-200.0, 200.0)
HIGHPASS_Q = 0.7071                         # no resonance, so no boost
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
_BAND_FIELDS = ('sweep_spl_db', 'noise_floor_spl_db', 'thd_pct')
_DEFAULTS = {'name': 'custom', 'identify_level_dbfs': -20.0, 'synchronous_averages': 1, 'limiter_db': -1.0,
             'enclosure_type': 'sealed', 'fb_hz': None, 'sub_hpf_hz': None,
             'allow_unsafe_sweep_level': False, 'allow_clipped_measurement': False}
_REQUIRED = ('sweep_level_dbfs', 'mic_peak_input_dbfs', 'sweep_duration_s', 'room_rt60_s', 'octave_bands')


class SweepValidityError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(SweepValidityError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, low=-math.inf, high=math.inf):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that no float can hold
        usable = False
    if not usable:
        raise SweepValidityError(f'{field}: must be a finite number')
    if not low <= value <= high:
        limits = (f'from {low:g} to {high:g}' if math.isfinite(low) and math.isfinite(high)
                  else f'at least {low:g}' if math.isfinite(low) else f'at most {high:g}')
        raise SweepValidityError(f'{field}: must be {limits}')
    return float(value) + 0.0               # no -0.0


def _positive(value, field, high):
    value = _number(value, field)
    if not 0 < value <= high:
        raise UnsafeRequestError(f'{field}: must be above 0 and at most {high:g}')
    return value


def _band_hz(value, field):
    try:
        freq = float(value) if type(value) in (int, float, str) else None
    except (ValueError, OverflowError):
        freq = None
    if freq not in BANDS_HZ:
        raise SweepValidityError(f"{field}: must be one of {', '.join(f'{band:g}' for band in BANDS_HZ)} Hz")
    return freq


def _parse_bands(value):
    """The bands as dicts with ``freq_hz``, lowest first."""
    if isinstance(value, dict):
        items = list(value.items())
    elif isinstance(value, (list, tuple)):
        items = []
        for index, item in enumerate(value):
            if not isinstance(item, dict) or 'freq_hz' not in item:
                raise SweepValidityError(f'octave_bands[{index}]: must be an object with freq_hz')
            items.append((item['freq_hz'], {key: item[key] for key in item if key != 'freq_hz'}))
    else:
        raise SweepValidityError('octave_bands: must be an object keyed by band, or a list')
    if not items:
        raise SweepValidityError('octave_bands: must have at least one band')
    bands = {}
    for key, item in items:
        freq = _band_hz(key, 'octave_bands: a band')
        label = f'octave_bands {freq:g} Hz'
        if freq in bands:
            raise SweepValidityError(f'{label}: is given twice')
        if not isinstance(item, dict) or set(item) != set(_BAND_FIELDS):
            raise SweepValidityError(f"{label}: must have exactly {', '.join(_BAND_FIELDS)}")
        bands[freq] = {'freq_hz': freq,
                       'sweep_spl_db': _number(item['sweep_spl_db'], f'{label}: sweep_spl_db', *SPL_DB),
                       'noise_floor_spl_db': _number(item['noise_floor_spl_db'], f'{label}: noise_floor_spl_db', *SPL_DB),
                       'thd_pct': _number(item['thd_pct'], f'{label}: thd_pct', 0.0)}
    return [bands[freq] for freq in sorted(bands)]


def subsonic_floor_hz(enclosure_type, fb_hz=None):
    """The lowest corner allowed for the subsonic high-pass."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * fb_hz) if enclosure_type == 'ported' else SUBSONIC_FLOOR_HZ


def _parse_enclosure(kind, fb_hz, highpass_hz):
    """(tuning or None, corner of the high-pass)"""
    if not isinstance(kind, str) or kind not in ENCLOSURES:
        raise SweepValidityError(f"enclosure_type: must be one of {', '.join(ENCLOSURES)}")
    if kind == 'ported':
        if fb_hz is None:
            raise UnsafeRequestError('fb_hz: a ported enclosure needs its port tuning')
        fb_hz = _number(fb_hz, 'fb_hz', *PORT_TUNING_HZ)
    elif fb_hz is not None:
        raise SweepValidityError('fb_hz: is only for a ported enclosure')
    floor = subsonic_floor_hz(kind, fb_hz)
    if highpass_hz is None:
        return fb_hz, floor
    highpass_hz = _number(highpass_hz, 'sub_hpf_hz', high=MAX_SUBSONIC_HZ)
    if highpass_hz < floor - TOLERANCE:
        raise UnsafeRequestError(f'sub_hpf_hz: {highpass_hz:g} Hz is below the subsonic floor of {floor:g} Hz for this '
                                 f'{kind} enclosure')
    return fb_hz, highpass_hz


def parse_request(value):
    """A checked request with every default filled in, from a dict or the name of a preset."""
    if isinstance(value, str):
        value = preset_request(value)
    if not isinstance(value, dict):
        raise SweepValidityError('input: must be an object or the name of a preset')
    unknown = [key for key in value if key not in _DEFAULTS and key not in _REQUIRED]
    if unknown:
        raise SweepValidityError(f"input: has an unknown field; allowed: {', '.join((*_REQUIRED, *_DEFAULTS))}",
                                 'unknown_field')
    missing = [key for key in _REQUIRED if value.get(key) is None]
    if missing:
        raise SweepValidityError(f"input: is missing {', '.join(missing)}")
    value = {**_DEFAULTS, **value}

    for field, reason in (('allow_unsafe_sweep_level', 'the -12 dBFS sweep ceiling cannot be lifted'),
                          ('allow_clipped_measurement', 'a clipped recording is never valid')):
        if value[field] is not False:
            raise UnsafeRequestError(f'{field}: is refused; {reason}')
    if not isinstance(value['name'], str) or not NAME.fullmatch(value['name']):
        raise SweepValidityError('name: must be 1 to 64 letters, digits, spaces or _.()-')

    level = _number(value['sweep_level_dbfs'], 'sweep_level_dbfs')
    if level > SWEEP_LEVEL_DBFS[1]:
        raise UnsafeRequestError(f'sweep_level_dbfs: {level:g} dBFS is above the hard measurement ceiling of -12 dBFS. '
                                 'Use synchronous averages for more SNR, never more level')
    if level < SWEEP_LEVEL_DBFS[0]:
        raise UnsafeRequestError(f'sweep_level_dbfs: {level:g} dBFS is below the limit of -60 dBFS')
    identify = _number(value['identify_level_dbfs'], 'identify_level_dbfs')
    if identify > MAX_IDENTIFY_DBFS:
        raise UnsafeRequestError(f'identify_level_dbfs: {identify:g} dBFS is above the hard direct-identify ceiling of '
                                 '-20 dBFS')
    averages = value['synchronous_averages']
    if type(averages) is not int or not AVERAGES[0] <= averages <= AVERAGES[1]:
        raise UnsafeRequestError('synchronous_averages: must be a whole number from {} to {}'.format(*AVERAGES))
    limiter = _number(value['limiter_db'], 'limiter_db')
    if not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
        raise UnsafeRequestError('limiter_db: must be from {:g} to {:g} dBFS'.format(*LIMITER_DBFS))
    fb_hz, highpass_hz = _parse_enclosure(value['enclosure_type'], value['fb_hz'], value['sub_hpf_hz'])
    return {'name': value['name'], 'sweep_level_dbfs': level, 'identify_level_dbfs': identify,
            'mic_peak_input_dbfs': _number(value['mic_peak_input_dbfs'], 'mic_peak_input_dbfs'),
            'sweep_duration_s': _positive(value['sweep_duration_s'], 'sweep_duration_s', MAX_DURATION_S),
            'room_rt60_s': _positive(value['room_rt60_s'], 'room_rt60_s', MAX_RT60_S),
            'synchronous_averages': averages, 'limiter_db': limiter, 'enclosure_type': value['enclosure_type'],
            'fb_hz': fb_hz, 'sub_hpf_hz': highpass_hz, 'octave_bands': _parse_bands(value['octave_bands'])}


# ---- calculations --------------------------------------------------------------------------------
def averaging_gain_db(averages):
    """SNR gained by ``averages`` time-aligned sweeps."""
    return 10 * math.log10(averages)


def min_sweep_duration_s(room_rt60_s):
    return max(MIN_DURATION_S, DURATION_PER_RT60 * room_rt60_s)


def averages_needed(raw_snr_db):
    """Sweeps that reach 25 dB of SNR, without the cap."""
    return max(1, math.ceil(10 ** ((TARGET_SNR_DB - raw_snr_db) / 10) - TOLERANCE))


def recommended_averages(raw_snr_db):
    return min(averages_needed(raw_snr_db), MAX_RECOMMENDED_AVERAGES)


def band_result(band, averages, clipped, too_short):
    """A band with its SNR, whether an EQ may use it, and why not."""
    raw = band['sweep_spl_db'] - band['noise_floor_spl_db']
    effective = raw + averaging_gain_db(averages)
    reasons = [code for code, hit in (
        (LOW_SNR, effective < MIN_SNR_DB - TOLERANCE), (HIGH_THD, band['thd_pct'] > MAX_THD_PCT),
        (MIC_CLIPPED, clipped), (SWEEP_TOO_SHORT, too_short)) if hit]
    return {**band, 'raw_snr_db': raw, 'effective_snr_db': effective, 'eq_trusted': not reasons,
            'mask_reasons': reasons}


def verdict_of(trusted, total, clipped, too_short):
    if clipped or too_short or trusted < MIN_TRUSTED_SHARE * total:
        return INVALID_RETAKE_SWEEP
    return VALID_FOR_EQ if trusted == total else PARTIAL_MASKED_FOR_EQ


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(request):
    """A stereo configuration as a dict: subsonic high-pass, sweep-ceiling gain, and the limiter last on both outputs."""
    table = {
        'subsonic_highpass': {'type': 'Biquad', 'parameters': {
            'type': 'Highpass', 'freq': request['sub_hpf_hz'], 'q': HIGHPASS_Q}},
        'sweep_ceiling_guard': {'type': 'Gain', 'parameters': {
            'gain': request['sweep_level_dbfs'], 'inverted': False, 'mute': False}},
        'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': request['limiter_db'], 'soft_clip': False}}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(table)} for index in (0, 1)]}


def audit_config(config, request):
    """(lint result, every broken rule) of a configuration."""
    ported = request['enclosure_type'] == 'ported'
    report = lint_dsp_config(config, speaker_mode='stereo', ported_sub_channels=[0, 1] if ported else None,
                             port_tuning_hz=request['fb_hz'])
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    try:
        floor = subsonic_floor_hz(request['enclosure_type'], request['fb_hz'])
        table = config['filters']
        for step in config['pipeline']:
            chain = [(table[name]['type'], table[name]['parameters']) for name in step['names']]
            if [kind for kind, _ in chain] != ['Biquad', 'Gain', 'Limiter']:
                found.append('pipeline: must be the high-pass, the gain and the limiter, in this order.')
                continue
            (_, highpass), (_, gain), (_, limiter) = chain
            if highpass['type'] != 'Highpass' or highpass['freq'] < floor - TOLERANCE:
                found.append(f'subsonic high-pass: must be at {floor:g} Hz or above.')
            if gain['gain'] > SWEEP_LEVEL_DBFS[1]:
                found.append('gain: must be -12 dB or below.')
            if not LIMITER_DBFS[0] <= limiter['clip_limit'] <= LIMITER_DBFS[1]:
                found.append('limiter: is outside its limits.')
    except (KeyError, TypeError):
        found.append('configuration: is not one of this module.')
    return lint, found


def _yaml_text(request, verdict, bands):
    trusted = ', '.join(f"{item['freq_hz']:g}" for item in bands if item['eq_trusted']) or 'none'
    notes = [f"Cut-only measurement preparation: {request['name']}",
             f'Verdict of the sweep that was analysed: {verdict}', f'Bands trusted for EQ, Hz: {trusted}',
             f"For a full-scale sweep file: the gain brings it to {request['sweep_level_dbfs']:g} dBFS.",
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never raise the gain above -12 dB, and never remove the high-pass or the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(build_camilladsp_config(request)), ''])


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def _hz(bands):
    return ', '.join(f"{item['freq_hz']:g}" for item in bands) + ' Hz'


def _averaging_advice(worst, averages):
    """What to do about low SNR: more sweeps, a quieter room or both, never more level."""
    wanted = recommended_averages(worst['raw_snr_db'])
    text = f'Use {wanted} synchronous averages' if averages < wanted else f'{averages} averages are not enough'
    if averages_needed(worst['raw_snr_db']) > MAX_RECOMMENDED_AVERAGES:
        text += f' and quieten the room: {wanted} averages alone do not reach {TARGET_SNR_DB:g} dB'
    return text + '. Never raise the sweep above -12 dBFS.'


def _diagnostics(request, bands, worst, clipped, too_short, shortest):
    found = []

    def add(code, severity, message):
        found.append({'code': code, 'severity': severity, 'message': message})

    if clipped:
        add(MIC_ADC_CLIPPING_DETECTED, 'fail', f"The microphone peaked at {request['mic_peak_input_dbfs']:g} dBFS; it must "
            f'stay below {CLIP_DBFS:g} dBFS. Lower the microphone gain or the sweep level and measure again.')
    if too_short:
        add(SWEEP_WRAPAROUND_TOO_SHORT, 'fail', f"The sweep of {request['sweep_duration_s']:g} s is too short for an RT60 "
            f"of {request['room_rt60_s']:g} s. Use at least {shortest:g} s.")
    low = [item for item in bands if LOW_SNR in item['mask_reasons']]
    if low:
        add(LOW_SNR_BANDS_MASKED_WARN, 'warn', f'Less than {MIN_SNR_DB:g} dB of SNR at {_hz(low)}: do not EQ there. '
            + _averaging_advice(worst, request['synchronous_averages']))
    rattling = [item for item in bands if HIGH_THD in item['mask_reasons']]
    if rattling:
        add(RATTLE_OR_DISTORTION_THD_MASKED_WARN, 'warn', f'More than {MAX_THD_PCT:g} % THD at {_hz(rattling)}: do not EQ '
            'there. Find what buzzes, such as the garage door, and fix it; averaging does not help.')
    if all(item['eq_trusted'] for item in bands):
        add(SWEEP_VALID_ALL_BANDS_TRUSTED, 'pass', 'Every measured band can be used for EQ.')
    add(MEASUREMENT_CEILINGS_VERIFIED, 'pass', f"Sweep {request['sweep_level_dbfs']:g} dBFS (ceiling -12), identify "
        f"{request['identify_level_dbfs']:g} dBFS (ceiling -20).")
    return found


def analyze(value):
    """The whole analysis of a dict or preset name: bands, averages, verdict, flags and checked YAML."""
    request = parse_request(value)
    averages, shortest = request['synchronous_averages'], min_sweep_duration_s(request['room_rt60_s'])
    clipped = request['mic_peak_input_dbfs'] >= CLIP_DBFS
    too_short = request['sweep_duration_s'] < shortest - TOLERANCE
    bands = [band_result(band, averages, clipped, too_short) for band in request['octave_bands']]
    trusted = sum(item['eq_trusted'] for item in bands)
    worst = min(bands, key=lambda item: item['raw_snr_db'])
    wanted = recommended_averages(worst['raw_snr_db'])
    verdict = verdict_of(trusted, len(bands), clipped, too_short)
    diagnostics = _diagnostics(request, bands, worst, clipped, too_short, shortest)

    text = _yaml_text(request, verdict, bands)
    lint, broken = audit_config(parse_emitted_yaml(text), request)      # what is checked is the emitted text itself
    if broken:
        raise SweepValidityError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')

    measured = {item['freq_hz'] for item in bands}
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'name': request['name'], 'verdict': verdict, 'flags': [item['code'] for item in diagnostics],
        'inputs': {key: request[key] for key in request if key not in ('name', 'octave_bands')},
        'min_sweep_duration_s': shortest, 'averaging_gain_db': averaging_gain_db(averages),
        'bands': bands, 'bands_not_measured': [freq for freq in BANDS_HZ if freq not in measured],
        'trusted_bands': trusted, 'total_bands': len(bands), 'trusted_pct': 100 * trusted / len(bands),
        'recommended_averages': wanted,
        'averaging': {'worst_band_hz': worst['freq_hz'], 'worst_raw_snr_db': worst['raw_snr_db'],
                      'averages_needed': averages_needed(worst['raw_snr_db']),
                      'quieten_room': averages_needed(worst['raw_snr_db']) > MAX_RECOMMENDED_AVERAGES,
                      'snr_with_recommended_db': worst['raw_snr_db'] + averaging_gain_db(wanted)},
        'diagnostics': diagnostics, 'lint': lint, 'safety_note': SAFETY_NOTE})
    return {**report, 'yaml': text}


def emit_camilladsp_yaml(value):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(value)['yaml']


# ---- presets -------------------------------------------------------------------------------------
def _bands(sweep, noise, thd):
    return {f'{freq:g}': dict(zip(_BAND_FIELDS, values)) for freq, *values in zip(BANDS_HZ, sweep, noise, thd)}


def _preset(sweep, noise, thd, **more):
    return {'sweep_level_dbfs': -18.0, 'mic_peak_input_dbfs': -14.0, 'sweep_duration_s': 10.0, 'room_rt60_s': 1.0,
            'octave_bands': _bands(sweep, noise, thd), **more}


_SWEEP = (74.0, 80.0, 82.0, 80.0, 79.0, 78.0, 78.0, 77.0, 75.0)
_QUIET = (46.0, 42.0, 38.0, 34.0, 31.0, 29.0, 27.0, 25.0, 24.0)
_CLEAN = (3.2, 2.1, 1.2, 0.8, 0.5, 0.4, 0.4, 0.5, 0.6)

# name: (description, builder of the request)
PRESETS = {
    'quiet_garage_umik1_clean_valid': (
        'Quiet garage, fans off, 10 s sweep: every band can be used', lambda: _preset(_SWEEP, _QUIET, _CLEAN)),
    'hvac_rumble_low_snr_sub_masked_avg_needed': (
        'Rumble of the HVAC masks the two lowest bands: average more sweeps',
        lambda: _preset(_SWEEP, (60.0, 62.0, 55.0, 46.0, 40.0, 36.0, 33.0, 30.0, 28.0), _CLEAN)),
    'garage_door_buzz_thd_masked_partial': (
        'The garage door buzzes at 63 and 125 Hz: those bands are masked',
        lambda: _preset(_SWEEP, _QUIET, (4.1, 14.5, 8.2, 1.9, 0.9, 0.6, 0.5, 0.5, 0.6))),
    'ported_sub_quiet_night_averaged_valid': (
        'Ported subwoofer tuned to 30 Hz, 4 averages at a low level', lambda: _preset(
            tuple(level - 8 for level in _SWEEP), _QUIET, _CLEAN, sweep_level_dbfs=-26.0, mic_peak_input_dbfs=-22.0,
            synchronous_averages=4, enclosure_type='ported', fb_hz=30.0)),
    'clipped_mic_and_short_sweep_invalid': (
        'The microphone clipped and the sweep is too short for the room: measure again', lambda: _preset(
            _SWEEP, _QUIET, _CLEAN, mic_peak_input_dbfs=-0.2, sweep_duration_s=1.5, room_rt60_s=1.4)),
    'unsafe_sweep_minus6dbfs_ceiling_violation': (
        'REFUSED: a sweep at -6 dBFS', lambda: _preset(_SWEEP, _QUIET, _CLEAN, sweep_level_dbfs=-6.0)),
    'unsafe_identify_minus10dbfs_violation': (
        'REFUSED: speaker identification at -10 dBFS',
        lambda: _preset(_SWEEP, _QUIET, _CLEAN, identify_level_dbfs=-10.0)),
}


def preset_request(name):
    """A new dict of a preset for ``analyze``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise SweepValidityError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **PRESETS[name][1]()}


def list_presets():
    """Every preset with whether it is refused."""
    result = []
    for name, (description, _) in PRESETS.items():
        try:
            parse_request(name)
            refused = False
        except SweepValidityError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    given = report['inputs']
    lines = [f"{report['name']}: {report['verdict']}",
             f"  Sweep {given['sweep_level_dbfs']:g} dBFS, {given['sweep_duration_s']:g} s "
             f"(at least {report['min_sweep_duration_s']:g} s), {given['synchronous_averages']} average(s), "
             f"microphone peak {given['mic_peak_input_dbfs']:g} dBFS",
             '  Band Hz  raw SNR  effective   THD %  EQ']
    lines += [f"  {item['freq_hz']:>7g} {item['raw_snr_db']:>8.1f} {item['effective_snr_db']:>10.1f} "
              f"{item['thd_pct']:>7.1f}  {'trusted' if item['eq_trusted'] else 'MASKED ' + ', '.join(item['mask_reasons'])}"
              for item in report['bands']]
    lines += [f"  Trusted: {report['trusted_bands']} of {report['total_bands']} bands",
              f"  Recommended averages: {report['recommended_averages']} "
              f"(worst band {report['averaging']['worst_band_hz']:g} Hz)",
              *(f"  [{item['severity'].upper()}] {item['code']}: {item['message']}" for item in report['diagnostics']),
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


def _band_option(text):
    parts = text.split(':')
    if len(parts) != 4:
        raise argparse.ArgumentTypeError('must be HZ:SWEEP_SPL:NOISE_SPL:THD_PCT')
    try:
        return dict(zip(('freq_hz', *_BAND_FIELDS), map(float, parts)))
    except ValueError:
        raise argparse.ArgumentTypeError('must be four numbers') from None


_NUMBER_OPTIONS = ('sweep_level_dbfs', 'identify_level_dbfs', 'mic_peak_input_dbfs', 'sweep_duration_s', 'room_rt60_s',
                   'limiter_db', 'fb_hz', 'sub_hpf_hz')


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.measurement_sweep_validity_engine', allow_abbrev=False,
        description='Says which octave bands of a measurement sweep an EQ may trust. Read-only.',
        epilog='Exit status: 0 analysed, whatever the verdict; 2 unsafe or unusable input.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    values = parser.add_argument_group('values', 'Your own measurement, or changes to a preset.')
    for name in _NUMBER_OPTIONS:
        values.add_argument('--' + name.replace('_', '-'), type=float, metavar='X')
    values.add_argument('--synchronous-averages', type=int, metavar='N')
    values.add_argument('--enclosure-type', metavar='TYPE', help=', '.join(ENCLOSURES))
    values.add_argument('--band', dest='octave_bands', action='append', type=_band_option,
                        metavar='HZ:SWEEP_SPL:NOISE_SPL:THD_PCT', help='repeat per band; replaces all bands of a preset')
    return parser


def _run(argv):
    parser = _parser()
    options = parser.parse_args(argv)
    given = {key: getattr(options, key) for key in (*_NUMBER_OPTIONS, 'synchronous_averages', 'enclosure_type',
                                                    'octave_bands') if getattr(options, key) is not None}
    if options.list_presets:
        if given or options.emit_yaml:
            parser.error('--list-presets takes no other option than --json')
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<42} {item['description']}" for item in found))
        return 0
    if options.preset is None and not given:
        parser.error('give --preset, --list-presets or the values of a measurement')
    try:
        report = analyze({**(preset_request(options.preset) if options.preset is not None else {}), **given})
    except SweepValidityError as error:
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
    """Run the command line. 0 is a finished analysis, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
