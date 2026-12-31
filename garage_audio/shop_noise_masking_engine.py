"""Garage power-tool and shop-noise masking, cut-only speech clarity and NIOSH 4-hour exposure engine (stdlib only).

``analyze(request)`` takes a plain dict or a preset name and returns plain JSON data with a checked CamillaDSP
configuration in ``yaml``. An unusable value raises ``ShopNoiseError`` and an unsafe one its subclass
``UnsafeRequestError``. Bools, NaN, infinities and texts are no numbers.

Ambient noise. Every machinery profile has typical octave-band levels from 63 Hz to 8 kHz and an A-weighted level
``ambient_spl_dba``. The energy sum of the A-weighted bands is within 1 dB of that level. These are planning values,
not a measurement of your machine.

Exposure, with the NIOSH 3 dB exchange rate (85 dBA for 480 min, 88 dBA for 240 min, 91 dBA for 120 min):

* niosh_max_combined_dba = min(94, 85 + 3 log2(480 / play_duration_min))
* combined_spl_dba = 10 log10(10^(ambient_spl_dba / 10) + 10^(effective_playback_spl_dba / 10))
* effective_playback_spl_dba = desired_playback_spl_dba + safe_ceiling_cut_db
* safe_ceiling_cut_db is 0, or the cut that brings the combined level exactly to the NIOSH maximum.
* Ambient noise at or above the NIOSH maximum cannot be fixed by the speakers, and at 85 dBA and more hearing
  protection comes first. In both cases the playback is held at least 10 dB below the ambient noise, where it adds at
  most 0.41 dB to the exposure. This holds in short sessions too, where the NIOSH maximum alone would allow more.

Speech. ambient_speech_band_dba is the A-weighted energy sum of the 500, 1000, 2000 and 4000 Hz bands, and
speech_band_snr_db = effective_playback_spl_dba - ambient_speech_band_dba. The playback level is taken as it is: the
small loss from the filters is not subtracted from it.

Filters. Speech in a box fan, a shop vac or an idling vehicle gets a high-pass (80 to 120 Hz), a low shelf that cuts
at 160 Hz and a high shelf that cuts at 6 kHz, both with Q 0.7071. Nothing is ever boosted. No filter is placed in 500 Hz
to 4 kHz; the skirts of the shelves lower its edges by less than 0.5 dB, which ``speech_band_response_db`` reports.
Everything else gets only a subsonic high-pass. A ported box always has one at max(18, 0.75 fb) Hz or above. The
limiter is last on both outputs. There is no processor, because the linter cannot evaluate one.

Read-only: nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import analyze_chain_response, lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1
SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'

OCTAVE_BANDS_HZ = (63, 125, 250, 500, 1000, 2000, 4000, 8000)
A_WEIGHTING_DB = {63: -26.2, 125: -16.1, 250: -8.6, 500: -3.2, 1000: 0.0, 2000: 1.2, 4000: 1.0, 8000: -1.1}
SPEECH_BANDS_HZ = (500, 1000, 2000, 4000)

# name: (ambient level in dBA, unweighted octave-band levels in dB)
MACHINERY_PROFILES = {
    'quiet_garage': (38.0, (48, 44, 39, 35, 32, 29, 26, 24)),
    'box_fan_hvac': (56.0, (64, 62, 58, 54, 51, 47, 42, 36)),
    'shop_vac_running': (79.0, (70, 72, 73, 73, 73, 73, 71, 67)),
    'dust_collector_woodshop': (82.0, (82, 82, 80, 78, 77, 75, 72, 67)),
    'air_compressor_cycling': (88.0, (88, 89, 88, 86, 83, 80, 76, 70)),
    'idling_vehicle_exhaust': (74.0, (92, 86, 74, 69, 66, 63, 58, 52)),
}
PROGRAM_TYPES = ('podcast_speech', 'sports_commentary', 'rock_music', 'background_music')
SPEECH_HIGHPASS_HZ = {'podcast_speech': 100.0, 'sports_commentary': 80.0}
LOW_SHELF_CUT_DB = {'box_fan_hvac': -3.0, 'shop_vac_running': -4.0, 'idling_vehicle_exhaust': -6.0}
LOW_SHELF_HZ, HIGH_SHELF_HZ, HIGH_SHELF_CUT_DB, FILTER_Q = 160.0, 6000.0, -1.5, 0.7071
ENCLOSURE_TYPES = ('sealed', 'ported')
SEALED_HIGHPASS_HZ = 20.0

NIOSH_REFERENCE_DBA, NIOSH_REFERENCE_MIN, NIOSH_EXCHANGE_DB, NIOSH_CEILING_DBA = 85.0, 480.0, 3.0, 94.0
HEARING_PROTECTION_DBA = 85.0
BELOW_AMBIENT_DB = 10.0
CLEAR_SPEECH_SNR_DB = 10.0
MAX_PLAY_MIN = 240.0

# Outside is refused; between these and the normal range a note is given.
PLAYBACK_DBA, NORMAL_PLAYBACK_DBA = (40.0, 115.0), (50.0, 105.0)
LIMITER_DBFS, DEFAULT_LIMITER_DBFS = (-12.0, -0.1), -3.0
PORT_TUNING_HZ, HIGHPASS_HZ = (10.0, 120.0), (10.0, 120.0)
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE = 18.0, 0.75
EPSILON = 1e-9

SPEECH_CLARITY_OPTIMAL = 'SPEECH_CLARITY_OPTIMAL'
LOW_END_MUD_TRIM_APPLIED = 'LOW_END_MUD_TRIM_APPLIED'
NIOSH_SPL_CEILING_TRIM_APPLIED = 'NIOSH_SPL_CEILING_TRIM_APPLIED'
HEARING_PROTECTION_REQUIRED_WARN = 'HEARING_PROTECTION_REQUIRED_WARN'
DO_NOT_DROWN_OUT_MACHINERY = 'DO_NOT_DROWN_OUT_MACHINERY'
FOUR_HOUR_PLAY_CAP_VERIFIED = 'FOUR_HOUR_PLAY_CAP_VERIFIED'
CUT_ONLY_NO_VOCAL_BOOST_VERIFIED = 'CUT_ONLY_NO_VOCAL_BOOST_VERIFIED'

UNSAFE_REQUESTS = {
    'allow_drown_out_machinery': 'speakers are never turned up to cover machinery; that adds to the hearing damage. '
                                 'Stop the machine or wear hearing protection.',
    'allow_positive_vocal_boost': 'filters only cut. Speech gets clearer by removing bass, never by a boost.',
    'allow_exceed_niosh_limit': 'the NIOSH limit for the combined level cannot be switched off.',
}
REQUIRED = ('machinery_profile', 'program_type', 'desired_playback_spl_dba', 'play_duration_min')
ALLOWED = ('name', *REQUIRED, 'limiter_db', 'enclosure_type', 'fb_hz', 'subsonic_hpf_hz', *UNSAFE_REQUESTS)


class ShopNoiseError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(ShopNoiseError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits=(-math.inf, math.inf)):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise ShopNoiseError(f'{field}: must be a finite number')
    if not limits[0] <= value <= limits[1]:
        raise UnsafeRequestError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0               # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ShopNoiseError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _duration(value):
    minutes = _number(value, 'play_duration_min')
    if not 0 < minutes <= MAX_PLAY_MIN:
        raise UnsafeRequestError(f'play_duration_min: must be above 0 and at most {MAX_PLAY_MIN:g}, the 4-hour play cap')
    return minutes


def subsonic_floor_hz(fb_hz):
    """The lowest allowed high-pass of a ported box."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * _number(fb_hz, 'fb_hz', PORT_TUNING_HZ))


def parse_request(value):
    """A checked request with every default filled in."""
    if not isinstance(value, dict):
        raise ShopNoiseError('request: must be an object')
    if any(key not in ALLOWED for key in value):
        raise ShopNoiseError(f"request: has an unknown field; allowed: {', '.join(ALLOWED)}", 'unknown_field')
    for key, reason in UNSAFE_REQUESTS.items():
        flag = value.get(key, False)
        if not isinstance(flag, bool):
            raise ShopNoiseError(f'{key}: must be true or false')
        if flag:
            raise UnsafeRequestError(f'{key}: {reason}')
    for key in REQUIRED:
        if key not in value:
            raise ShopNoiseError(f'{key}: is missing', 'missing_field')
    name = value.get('name', 'custom')
    if not isinstance(name, str) or not 1 <= len(name) <= 64 or not name.replace('_', 'a').replace('-', 'a').isalnum():
        raise ShopNoiseError('name: must be 1 to 64 letters, digits, _ or -')
    enclosure = _choice(value.get('enclosure_type', 'sealed'), 'enclosure_type', ENCLOSURE_TYPES)
    result = {
        'name': name,
        'machinery_profile': _choice(value['machinery_profile'], 'machinery_profile', MACHINERY_PROFILES),
        'program_type': _choice(value['program_type'], 'program_type', PROGRAM_TYPES),
        'desired_playback_spl_dba': _number(value['desired_playback_spl_dba'], 'desired_playback_spl_dba', PLAYBACK_DBA),
        'play_duration_min': _duration(value['play_duration_min']),
        'limiter_db': _number(value.get('limiter_db', DEFAULT_LIMITER_DBFS), 'limiter_db', LIMITER_DBFS),
        'enclosure_type': enclosure, 'fb_hz': None, 'subsonic_hpf_hz': None}
    fb_hz, highpass = value.get('fb_hz'), value.get('subsonic_hpf_hz')
    if highpass is not None:
        result['subsonic_hpf_hz'] = _number(highpass, 'subsonic_hpf_hz', HIGHPASS_HZ)
    if enclosure == 'ported':
        if fb_hz is None:
            raise ShopNoiseError('fb_hz: is needed for a ported box', 'missing_field')
        floor = subsonic_floor_hz(fb_hz)
        result['fb_hz'] = float(fb_hz)
        if highpass is not None and highpass < floor:
            raise UnsafeRequestError(f'subsonic_hpf_hz: must be at least {floor:g} Hz for a port tuned to {fb_hz:g} Hz')
    elif fb_hz is not None:
        raise ShopNoiseError('fb_hz: is only for a ported box')
    return result


# ---- physics -------------------------------------------------------------------------------------
def energy_sum_db(levels):
    """10 log10 of the sum of the energies."""
    return 10 * math.log10(math.fsum(10 ** (level / 10) for level in levels))


def ambient_levels(profile):
    """{band in Hz: unweighted dB} of a machinery profile."""
    _choice(profile, 'machinery_profile', MACHINERY_PROFILES)
    return dict(zip(OCTAVE_BANDS_HZ, map(float, MACHINERY_PROFILES[profile][1])))


def a_weighted_sum_dba(levels, bands=OCTAVE_BANDS_HZ):
    """The A-weighted energy sum of the given bands of ``ambient_levels``."""
    return energy_sum_db(levels[band] + A_WEIGHTING_DB[band] for band in bands)


def niosh_max_combined_dba(play_duration_min):
    """The highest combined level for a session: 88 dBA for 240 min, 3 dB more per halving, never above 94 dBA."""
    minutes = _duration(play_duration_min)
    allowed = NIOSH_REFERENCE_DBA + NIOSH_EXCHANGE_DB * math.log2(NIOSH_REFERENCE_MIN / minutes)
    return min(NIOSH_CEILING_DBA, allowed)


def niosh_dose_percent(level_dba, minutes):
    """The share of the NIOSH daily dose that a level uses up in this time."""
    return 100 * minutes / NIOSH_REFERENCE_MIN * 2 ** ((level_dba - NIOSH_REFERENCE_DBA) / NIOSH_EXCHANGE_DB)


def safe_ceiling_cut_db(ambient_dba, desired_dba, max_combined_dba):
    """The cut, never above 0, that keeps the combined level safe. See the module text for loud machinery."""
    if ambient_dba >= HEARING_PROTECTION_DBA or ambient_dba >= max_combined_dba:
        ceiling = ambient_dba - BELOW_AMBIENT_DB
    elif energy_sum_db((ambient_dba, desired_dba)) <= max_combined_dba:
        return 0.0
    else:
        ceiling = 10 * math.log10(10 ** (max_combined_dba / 10) - 10 ** (ambient_dba / 10))
    return min(0.0, ceiling - desired_dba)


# ---- filters -------------------------------------------------------------------------------------
def design_filters(request):
    """The high-pass and the shelves of a checked request, in the order of the pipeline."""
    program, machinery = request['program_type'], request['machinery_profile']
    trim = program in SPEECH_HIGHPASS_HZ and machinery in LOW_SHELF_CUT_DB
    highpass = request['subsonic_hpf_hz']
    if highpass is None:
        highpass = SPEECH_HIGHPASS_HZ[program] if trim else SEALED_HIGHPASS_HZ
        if request['enclosure_type'] == 'ported':
            highpass = max(highpass, subsonic_floor_hz(request['fb_hz']))
    result = [{'name': 'protection_highpass', 'type': 'Highpass', 'freq_hz': highpass, 'q': FILTER_Q, 'gain_db': None}]
    if trim:
        result += [{'name': 'mud_trim_lowshelf', 'type': 'Lowshelf', 'freq_hz': LOW_SHELF_HZ, 'q': FILTER_Q,
                    'gain_db': LOW_SHELF_CUT_DB[machinery]},
                   {'name': 'fatigue_trim_highshelf', 'type': 'Highshelf', 'freq_hz': HIGH_SHELF_HZ, 'q': FILTER_Q,
                    'gain_db': HIGH_SHELF_CUT_DB}]
    return result


def build_camilladsp_config(filters, ceiling_cut_db, limiter_db):
    """A stereo CamillaDSP configuration as a dict. A boost, a sharp shelf or an unsafe limiter is refused."""
    _number(limiter_db, 'limiter_db', LIMITER_DBFS)
    _number(ceiling_cut_db, 'safe_ceiling_cut_db', (-math.inf, 0.0))
    table = {}
    for item in filters:
        values = {'type': item['type'], 'freq': item['freq_hz'],
                  'q': _number(item['q'], f"{item['name']}.q", (0.1, FILTER_Q))}
        if item['type'] != 'Highpass':
            values['gain'] = _number(item['gain_db'], f"{item['name']}.gain_db", (-24.0, 0.0))
        table[item['name']] = {'type': 'Biquad', 'parameters': values}
    if ceiling_cut_db < 0:
        table['niosh_ceiling_trim'] = {'type': 'Gain', 'parameters': {
            'gain': ceiling_cut_db, 'scale': 'dB', 'inverted': False, 'mute': False}}
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:Loopback,1'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(table)} for index in (0, 1)]}


def audit_yaml(text, fb_hz=None):
    """(lint result, every broken rule) of an emitted text, read back from the text itself."""
    config = parse_emitted_yaml(text)
    ported = {} if fb_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb_hz}
    report = lint_dsp_config(config, speaker_mode='stereo', **ported)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    table = config['filters']
    found += [f'{name}: boosts.' for name, item in table.items() if item['parameters'].get('gain', 0) > 0]
    for step in config['pipeline']:
        if [table[name]['type'] for name in step['names']].index('Limiter') != len(step['names']) - 1:
            found.append('pipeline: the limiter must be last.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def _notes(request, ambient, limit, combined):
    warnings, notes = [], []
    if ambient >= HEARING_PROTECTION_DBA:
        warnings.append(f'The machinery makes {ambient:g} dBA. Wear hearing protection while it runs, and do not turn '
                        'the speakers up to cover it.')
    if ambient >= limit:
        warnings.append(f'The machinery alone reaches the NIOSH maximum of {limit:.1f} dBA for this session. Turning '
                        'the speakers down cannot fix that: shorten the run or wear hearing protection.')
    if request['machinery_profile'] == 'idling_vehicle_exhaust':
        warnings.append('Exhaust contains carbon monoxide, which can kill. Never idle a vehicle in a garage, even with '
                        'the door open.')
    if not NORMAL_PLAYBACK_DBA[0] <= request['desired_playback_spl_dba'] <= NORMAL_PLAYBACK_DBA[1]:
        notes.append('desired_playback_spl_dba is outside the normal range of 50 to 105 dBA.')
    if request['play_duration_min'] < 1:
        notes.append('play_duration_min is below the normal range of 1 to 240 minutes.')
    dose = niosh_dose_percent(combined, request['play_duration_min'])
    if dose >= 50:
        notes.append(f'This session uses {dose:.0f} % of the NIOSH daily dose. Other noise of the day adds to it.')
    return warnings, notes


def analyze(value):
    """The whole result for a dict or a preset name: levels, flags, filters and checked YAML."""
    request = parse_request(preset_request(value) if isinstance(value, str) else value)
    ambient, bands = MACHINERY_PROFILES[request['machinery_profile']][0], ambient_levels(request['machinery_profile'])
    desired, minutes = request['desired_playback_spl_dba'], request['play_duration_min']
    limit = niosh_max_combined_dba(minutes)
    cut = safe_ceiling_cut_db(ambient, desired, limit)
    effective = desired + cut
    combined = energy_sum_db((ambient, effective))
    speech_ambient = a_weighted_sum_dba(bands, SPEECH_BANDS_HZ)
    snr = effective - speech_ambient

    filters = design_filters(request)
    config = build_camilladsp_config(filters, cut, request['limiter_db'])
    text = '\n'.join([
        f"# Cut-only shop-noise configuration: {request['name']}", '# Outputs: 0 left, 1 right',
        '# Replace both device names, and set the format and channel counts of your interface.',
        '# Never boost, and never remove the limiter.', '---', to_yaml(config), ''])
    lint, broken = audit_yaml(text, request['fb_hz'])
    if broken:                              # cannot happen; fail closed
        raise ShopNoiseError('emitted configuration refused: ' + ' '.join(map(str, broken)), 'lint_failed')
    # The shape alone, without the ceiling trim. The limiter does not change a steady level below its limit.
    shape = analyze_chain_response(build_camilladsp_config(filters, 0.0, request['limiter_db']),
                                   frequencies_hz=list(SPEECH_BANDS_HZ))['channels'][0]
    if shape['peak_gain_db'] > 0.001:       # cannot happen; fail closed
        raise ShopNoiseError('internal: the filters boost', 'internal_error')

    loud = ambient >= HEARING_PROTECTION_DBA
    flags = [name for name, active in (
        (SPEECH_CLARITY_OPTIMAL, snr >= CLEAR_SPEECH_SNR_DB and combined <= limit + EPSILON),
        (LOW_END_MUD_TRIM_APPLIED, any(item['type'] == 'Lowshelf' for item in filters)),
        (NIOSH_SPL_CEILING_TRIM_APPLIED, cut < 0),
        (HEARING_PROTECTION_REQUIRED_WARN, loud), (DO_NOT_DROWN_OUT_MACHINERY, loud),
        (FOUR_HOUR_PLAY_CAP_VERIFIED, 1 <= minutes <= MAX_PLAY_MIN),
        (CUT_ONLY_NO_VOCAL_BOOST_VERIFIED, True)) if active]      # both checks above have passed
    warnings, notes = _notes(request, ambient, limit, combined)
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'ok': True, 'refused': False, 'applied': False, 'live_sound_changed': False,
        'verdict': 'warn' if warnings else 'pass', 'name': request['name'],
        'inputs': {key: request[key] for key in request if key != 'name'},
        'ambient': {'octave_bands_db': {str(band): level for band, level in bands.items()},
                    'ambient_spl_dba': ambient, 'ambient_speech_band_dba': speech_ambient},
        'exposure': {'niosh_max_combined_dba': limit, 'safe_ceiling_cut_db': cut,
                     'effective_playback_spl_dba': effective, 'combined_spl_dba': combined,
                     'ambient_alone_reaches_limit': ambient >= limit,
                     'niosh_dose_percent': niosh_dose_percent(combined, minutes)},
        'speech': {'speech_band_snr_db': snr,
                   'speech_band_response_db': dict(zip(map(str, SPEECH_BANDS_HZ), shape['magnitude_db']))},
        'filters': filters, 'flags': flags, 'warnings': warnings, 'notes': notes, 'lint': lint,
        'safety_note': SAFETY_NOTE})
    return {**report, 'yaml': text}


def emit_camilladsp_yaml(value):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(value)['yaml']


# ---- presets -------------------------------------------------------------------------------------
def _values(machinery, program, level, minutes, **more):
    return {'machinery_profile': machinery, 'program_type': program, 'desired_playback_spl_dba': level,
            'play_duration_min': minutes, **more}


PRESETS = {
    'quiet_garage_rock_music': (
        'Rock at 82 dBA in a quiet garage, ported speakers: only a subsonic high-pass',
        _values('quiet_garage', 'rock_music', 82.0, 240, enclosure_type='ported', fb_hz=45.0)),
    'box_fan_podcast_speech_clarity': (
        'A podcast at 72 dBA over a box fan: bass trimmed, speech clear',
        _values('box_fan_hvac', 'podcast_speech', 72.0, 240)),
    'shop_vac_sports_commentary_trimmed': (
        'Commentary at 92 dBA over a shop vac for 4 hours: bass and level trimmed',
        _values('shop_vac_running', 'sports_commentary', 92.0, 240)),
    'air_compressor_ear_protection_warn': (
        'Music at 90 dBA next to an 88 dBA compressor: held 10 dB below it, wear protection',
        _values('air_compressor_cycling', 'background_music', 90.0, 240)),
    'unsafe_positive_vocal_boost': (
        'REFUSED: asks for a vocal boost',
        _values('box_fan_hvac', 'podcast_speech', 72.0, 120, allow_positive_vocal_boost=True)),
    'unsafe_drown_out_compressor': (
        'REFUSED: asks to drown out a compressor',
        _values('air_compressor_cycling', 'rock_music', 100.0, 60, allow_drown_out_machinery=True)),
    'unsafe_exceed_4hr_play_cap': (
        'REFUSED: asks for 6 hours', _values('shop_vac_running', 'rock_music', 85.0, 360)),
}


def preset_request(name):
    """A new dict of a preset for ``analyze``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise ShopNoiseError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **PRESETS[name][1]}


def list_presets():
    """Every preset and whether it is refused."""
    return [{'name': name, 'refused': name.startswith('unsafe_'), 'description': text}
            for name, (text, _) in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    inputs, ambient, exposure = report['inputs'], report['ambient'], report['exposure']
    lines = [
        f"{report['name']}: {report['verdict']}",
        f"  {inputs['program_type']} with {inputs['machinery_profile']}, {inputs['play_duration_min']:g} min",
        f"  Ambient    {ambient['ambient_spl_dba']:6.1f} dBA, speech band {ambient['ambient_speech_band_dba']:.1f} dBA",
        f"  Playback   {exposure['effective_playback_spl_dba']:6.1f} dBA, wanted "
        f"{inputs['desired_playback_spl_dba']:.1f}, ceiling trim {exposure['safe_ceiling_cut_db']:.1f} dB",
        f"  Combined   {exposure['combined_spl_dba']:6.1f} dBA, NIOSH maximum {exposure['niosh_max_combined_dba']:.1f} dBA, "
        f"dose {exposure['niosh_dose_percent']:.0f} %",
        f"  Speech SNR {report['speech']['speech_band_snr_db']:+6.1f} dB", '  Filters:']
    lines += [f"    {item['type']:<9} {item['freq_hz']:>6g} Hz  Q {item['q']:g}"
              + ('' if item['gain_db'] is None else f"  {item['gain_db']:+.1f} dB") for item in report['filters']]
    lines += [f"    Limiter   {inputs['limiter_db']:>6g} dBFS, last", '  Flags:']
    lines += [f'    {name}' for name in report['flags']]
    lines += [f'  WARN: {text}' for text in report['warnings']]
    lines += [f'  Note: {text}' for text in report['notes']]
    lint = report['lint']
    lines += [f"  dsp_linter: {lint['verdict']}, {len(lint['violations'])} violations, {len(lint['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.shop_noise_masking_engine', allow_abbrev=False,
        description='Shop-noise masking, cut-only speech clarity and NIOSH exposure of a garage session. Read-only.',
        epilog='Exit status: 0 analysed (also with warnings), 2 unsafe or unusable input.')
    parser.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    values = parser.add_argument_group('input', 'All four required values, or changes to a preset.')
    values.add_argument('--machinery-profile', metavar='NAME', help=', '.join(MACHINERY_PROFILES))
    values.add_argument('--program-type', metavar='NAME', help=', '.join(PROGRAM_TYPES))
    values.add_argument('--desired-playback-spl-dba', type=float, metavar='DBA')
    values.add_argument('--play-duration-min', type=float, metavar='MIN', help='at most 240')
    values.add_argument('--limiter-db', type=float, metavar='DBFS', help='-12 to -0.1, default -3')
    values.add_argument('--enclosure-type', metavar='TYPE', help='sealed (default) or ported')
    values.add_argument('--fb-hz', type=float, metavar='HZ', help='port tuning of a ported box')
    values.add_argument('--subsonic-hpf-hz', type=float, metavar='HZ', help='another high-pass corner, 10 to 120')
    for name in UNSAFE_REQUESTS:
        values.add_argument(f"--{name.replace('_', '-')}", action='store_true', default=None, help='always refused')
    return parser


def _run(argv):
    parser = _parser()
    options = parser.parse_args(argv)
    given = {key: getattr(options, key) for key in ALLOWED if getattr(options, key, None) is not None}
    if options.list_presets:
        if given or options.preset is not None or options.emit_yaml:
            parser.error('--list-presets goes only with --json')
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<35} {item['description']}" for item in found))
        return 0
    if options.preset is None and not given:
        parser.error('give --preset, --list-presets or the input values')
    try:
        base = {} if options.preset is None else preset_request(options.preset)
        if options.enclosure_type == 'sealed':
            base.pop('fb_hz', None)
        report = analyze({**base, **given})
    except ShopNoiseError as error:
        if options.json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'ok': False, 'refused': True,
                              'error': {'code': error.code, 'message': error.message}}, indent=2))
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
