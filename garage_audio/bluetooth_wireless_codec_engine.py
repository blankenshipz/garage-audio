"""Bluetooth, AirPlay and Wi-Fi codec, lip-sync latency and lossless-path verifier (stdlib only).

``analyze(spec)`` judges one path from the source to the DAC: is anything encoded, resampled or cut, how late is the
sound against the picture, and how likely are 2.4 GHz dropouts. ``compare(spec)`` runs it for every codec, ``recommend(spec)`` ranks
them and ``audit_codec_plan(report)`` works a report out again.

All bitrates and latencies are nominal values, not measurements. The dropout score is a heuristic.

Read-only: it plays nothing, opens no device and uses no network. Only the command line reads an input file.
docs/bluetooth-wireless-codec-engine.md has the formulas, the limits and the examples.
"""
import argparse
import json
import math
import os
import sys

SCHEMA_VERSION = 1
KIND = 'bluetooth_wireless_codec_report'


def _codec(family, kbps, lossless, bits, rates, latency_ms, sensitivity, note):
    return {'family': family, 'bitrate_kbps': kbps, 'lossless': lossless, 'max_bit_depth': bits,
            'sample_rates_hz': rates, 'latency_ms': latency_ms, 'rf_sensitivity': sensitivity, 'note': note}


_CD = (44100,)
_BT = (44100, 48000)
_HIRES = (44100, 48000, 88200, 96000)
_LAN = (44100, 48000, 88200, 96000, 176400, 192000)

# Nominal values. rf_sensitivity scales the dropout score: a higher value needs a cleaner radio band.
CODECS = {
    'SBC': _codec('bluetooth', 328, False, 16, _BT, 220.0, 1.0, 'the codec every Bluetooth audio device has'),
    'AAC': _codec('bluetooth', 256, False, 16, _BT, 200.0, 0.9, 'quality and delay depend on the phone'),
    'aptX': _codec('bluetooth', 352, False, 16, _BT, 150.0, 1.0, 'fixed bitrate'),
    'aptX_HD': _codec('bluetooth', 576, False, 24, _BT, 200.0, 1.15, 'higher bitrate than aptX, still lossy'),
    'aptX_LL': _codec('bluetooth', 352, False, 16, _BT, 40.0, 1.0, 'low latency; both ends must have it'),
    'aptX_Adaptive': _codec('bluetooth', 420, False, 24, (48000, 96000), 80.0, 0.8,
                            'modelled as the 420 kbps mode at 80 ms; the real link changes its bitrate'),
    'LDAC_330': _codec('bluetooth', 330, False, 24, _HIRES, 200.0, 0.8, 'the connection-priority LDAC mode'),
    'LDAC_660': _codec('bluetooth', 660, False, 24, _HIRES, 200.0, 1.15, 'the middle LDAC mode'),
    'LDAC_990': _codec('bluetooth', 990, False, 24, _HIRES, 200.0, 1.5, 'the quality-priority LDAC mode, lossy'),
    'AirPlay_1': _codec('airplay', 900, True, 16, _CD, 2000.0, 1.0, 'ALAC, buffered about 2 seconds'),
    'AirPlay_2': _codec('airplay', 900, True, 16, _CD, 250.0, 1.0,
                        'modelled as realtime ALAC; the buffered mode is slower and is not modelled'),
    'Spotify_Connect_320': _codec('spotify', 320, False, 16, _CD, 200.0, 0.8, 'Ogg Vorbis, lossy'),
    'Snapcast_FLAC': _codec('lan', 900, True, 24, _LAN[:4], 1000.0, 0.9, 'Snapcast with its default buffer'),
    'Music_Assistant_PCM': _codec('lan', 2304, True, 24, _LAN, 500.0, 1.2,
                                  'PCM to a network player; the bitrate follows the rate and depth'),
}

SOURCE_FORMATS = {'flac': True, 'alac': True, 'wav': True, 'pcm': True, 'mp3': False, 'aac': False,
                  'ogg_vorbis': False, 'opus': False}
USE_CASES = ('tv', 'video', 'gaming', 'music')
JUDGED_USE_CASES = ('tv', 'video', 'gaming')
LINKS = ('bluetooth', 'wired', 'wifi_2g4', 'wifi_5g')
CHOICES = {
    'codec': tuple(CODECS), 'use_case': USE_CASES, 'source_format': tuple(SOURCE_FORMATS), 'link': LINKS,
    'wifi_overlap': ('none', 'partial', 'heavy'), 'microwave': ('off', 'on'), 'opener': ('off', 'on'),
    'metal_door': ('none', 'between')}

# Whole numbers and other numbers: (lowest, highest), both allowed.
INTEGER_LIMITS = {
    'source_rate_hz': (8000, 384000), 'source_bit_depth': (8, 32), 'dac_bit_depth': (8, 32),
    'sample_rate_hz': (8000, 384000), 'chunk_frames': (1, 65536), 'period_frames': (1, 65536), 'periods': (1, 64),
    'fir_taps': (0, 1048576)}
NUMBER_LIMITS = {'codec_latency_ms': (0.0, 10000.0), 'video_offset_ms': (-5000.0, 5000.0), 'distance_m': (0.0, 1000.0)}

# Safety limits, inclusive. None means that this side has no limit.
MAX_EQ_GAIN_DB = 0.0
LIMITER_DBFS = (-12.0, -0.1)
MAX_SWEEP_DBFS = -12.0
MAX_IDENTIFY_DBFS = -20.0
MIN_TWEETER_HPF_HZ = 800.0
SUB_DELAY_MS = (0.0, 20.0)
MAX_PLAY_CAP_MIN = 240.0                    # and more than 0
SAFETY_LIMITS = {
    'eq_gain_db': (None, MAX_EQ_GAIN_DB), 'limiter_dbfs': LIMITER_DBFS, 'sweep_dbfs': (None, MAX_SWEEP_DBFS),
    'identify_dbfs': (None, MAX_IDENTIFY_DBFS), 'tweeter_hpf_hz': (MIN_TWEETER_HPF_HZ, None),
    'sub_delay_ms': SUB_DELAY_MS, 'play_cap_min': (0.0, MAX_PLAY_CAP_MIN)}

DEFAULTS = {
    'codec': None, 'use_case': 'tv', 'source_format': 'flac', 'source_rate_hz': 48000, 'source_bit_depth': 16,
    'dac_bit_depth': 24, 'sample_rate_hz': 48000, 'chunk_frames': 512, 'period_frames': 256, 'periods': 3,
    'fir_taps': 0, 'codec_latency_ms': None, 'video_offset_ms': 0.0, 'link': None, 'distance_m': 3.0,
    'wifi_overlap': 'none', 'microwave': 'off', 'opener': 'off', 'metal_door': 'none', 'eq_gain_db': 0.0,
    'limiter_dbfs': -1.0, 'sweep_dbfs': -12.0, 'identify_dbfs': -20.0, 'tweeter_hpf_hz': None, 'sub_delay_ms': 0.0,
    'play_cap_min': 240.0}
OPTIONAL = ('codec_latency_ms', 'tweeter_hpf_hz')          # None means not given

LIP_SYNC_PASS_MS, LIP_SYNC_WARN_MS = 45.0, 125.0
DROPOUT_WARN_SCORE, DROPOUT_HIGH_SCORE = 40.0, 70.0
MAX_INPUT_BYTES, MAX_DEPTH = 64 * 1024, 8
_RANK = {'PASS': 0, 'WARN': 1, 'FAIL': 2}
SAFETY_NOTE = 'Read-only: nothing was changed or played. Nominal values, not a measurement.'


def _preset(description, **values):
    return {'description': description, 'values': values}


PRESETS = {
    'ma_wired_flac': _preset(
        'Music Assistant, FLAC file, wired network player', codec='Music_Assistant_PCM', use_case='music',
        link='wired', source_rate_hz=44100, sample_rate_hz=44100),
    'spotify_connect_320': _preset(
        'Spotify Connect at 320 kbps for music', codec='Spotify_Connect_320', use_case='music',
        source_format='ogg_vorbis', source_rate_hz=44100, sample_rate_hz=44100),
    'airplay2_garage_tv': _preset(
        'AirPlay 2 from a TV box to the garage', codec='AirPlay_2', use_case='tv', source_format='aac'),
    'sbc_garage_tv': _preset(
        'Bluetooth SBC from the garage TV', codec='SBC', use_case='tv', source_format='aac'),
    'ldac990_weak_signal': _preset(
        'LDAC 990 across the garage next to Wi-Fi', codec='LDAC_990', use_case='music', source_rate_hz=96000,
        source_bit_depth=24, sample_rate_hz=96000, distance_m=10.0, wifi_overlap='partial'),
    'aptx_ll_tv_gaming': _preset(
        'aptX Low Latency for games on the TV', codec='aptX_LL', use_case='gaming', source_format='pcm',
        chunk_frames=256, period_frames=128),
    'airplay_high_fir': _preset(
        'AirPlay 2 with a very long FIR filter and a TV picture delay', codec='AirPlay_2', use_case='tv',
        source_rate_hz=44100, sample_rate_hz=44100, fir_taps=65536, video_offset_ms=-100.0),
    'snapcast_patio_music': _preset(
        'Snapcast FLAC to a second zone', codec='Snapcast_FLAC', use_case='music', link='wifi_5g',
        source_bit_depth=24, distance_m=8.0),
    'aac_phone_music': _preset(
        'AAC file from a phone over Bluetooth', codec='AAC', use_case='music', source_format='aac',
        source_rate_hz=44100, sample_rate_hz=44100),
}


class BluetoothWirelessCodecError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """The refusal as a dict, and that nothing was changed."""
    return {'ok': False, 'code': error.code, 'message': error.message, 'applied': False, 'live_sound_changed': False}


# ---- validation ----------------------------------------------------------------------------------
def _short(text):
    """A name of the caller, safe to print: ASCII, one line and short."""
    return ascii(text[:40])


def _number(value, field, low=None, high=None, above=False):
    """A finite float. A bool, a text, None, NaN, an infinity and a huge int are refused."""
    if type(value) not in (int, float):
        raise BluetoothWirelessCodecError(f'{field}: must be a number', 'not_a_number')
    try:
        number = float(value)
    except OverflowError:
        raise BluetoothWirelessCodecError(f'{field}: is too large for a number', 'out_of_range') from None
    if not math.isfinite(number):
        raise BluetoothWirelessCodecError(f'{field}: must be finite, not NaN or an infinity', 'not_finite')
    # The value as given is compared, so that rounding to a float cannot move it inside a limit.
    if low is not None and (value <= low if above else value < low):
        raise BluetoothWirelessCodecError(f"{field}: must be {'more than' if above else 'at least'} {low:g}",
                                          'out_of_range')
    if high is not None and value > high:
        raise BluetoothWirelessCodecError(f'{field}: must be at most {high:g}', 'out_of_range')
    return number + 0.0                     # no -0.0


def _integer(value, field, low, high):
    if type(value) is not int:
        raise BluetoothWirelessCodecError(f'{field}: must be a whole number', 'not_a_number')
    if not low <= value <= high:
        raise BluetoothWirelessCodecError(f'{field}: must be from {low} to {high}', 'out_of_range')
    return value


def _choice(value, field):
    allowed = CHOICES[field]
    if type(value) is not str or value not in allowed:
        raise BluetoothWirelessCodecError(f"{field}: must be one of {', '.join(allowed)}",
                                          'unknown_codec' if field == 'codec' else 'unknown_choice')
    return value


def _check_field(name, value):
    if value is None and name in OPTIONAL:
        return None
    if name in CHOICES:
        return _choice(value, name)
    if name in INTEGER_LIMITS:
        return _integer(value, name, *INTEGER_LIMITS[name])
    if name in NUMBER_LIMITS:
        return _number(value, name, *NUMBER_LIMITS[name])
    return _number(value, name, *SAFETY_LIMITS[name], above=name == 'play_cap_min')


def _inputs(spec, preset, any_link=False):
    """All fields, checked: the defaults, then the preset, then the values of the caller."""
    if spec is None:
        spec = {}
    if type(spec) is not dict:
        raise BluetoothWirelessCodecError('the input must be an object', 'not_an_object')
    values = dict(DEFAULTS)
    if preset is not None:
        if type(preset) is not str or preset not in PRESETS:
            raise BluetoothWirelessCodecError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
        values.update(PRESETS[preset]['values'])
    for name, value in spec.items():
        if type(name) is not str or name not in DEFAULTS:
            shown = _short(name) if type(name) is str else 'that is no text'
            raise BluetoothWirelessCodecError(f'unknown field {shown}', 'unknown_field')
        values[name] = value
    if values['codec'] is None:
        raise BluetoothWirelessCodecError(f"codec: is required, one of {', '.join(CODECS)}", 'missing_field')
    if values['link'] is None:
        family = CODECS[_choice(values['codec'], 'codec')]['family']
        values['link'] = 'bluetooth' if family == 'bluetooth' else 'wifi_5g'
    checked = {name: _check_field(name, values[name]) for name in DEFAULTS}
    bluetooth = CODECS[checked['codec']]['family'] == 'bluetooth'
    if not any_link and bluetooth != (checked['link'] == 'bluetooth'):
        raise BluetoothWirelessCodecError(
            f"link: {checked['codec']} needs {'bluetooth' if bluetooth else 'wired, wifi_2g4 or wifi_5g'}",
            'link_mismatch')
    return checked


# ---- the model -----------------------------------------------------------------------------------
def lip_sync_verdict(total_ms):
    """PASS, WARN or FAIL for the size of the offset, early or late. The value is not rounded."""
    size = abs(_number(total_ms, 'total_ms'))
    if size <= LIP_SYNC_PASS_MS:
        return 'PASS'
    return 'WARN' if size <= LIP_SYNC_WARN_MS else 'FAIL'


def dropout_score(codec, link, distance_m, wifi_overlap='none', microwave='off', opener='off', metal_door='none'):
    """A heuristic 0 to 100 for radio dropouts. More distance or interference never lowers it."""
    codec, link = _choice(codec, 'codec'), _choice(link, 'link')
    distance = _number(distance_m, 'distance_m', *NUMBER_LIMITS['distance_m'])
    overlap = _choice(wifi_overlap, 'wifi_overlap')
    microwave, opener = _choice(microwave, 'microwave'), _choice(opener, 'opener')
    door = _choice(metal_door, 'metal_door')
    if link == 'wired':
        return 0.0
    points = min(60.0, 2.5 * distance) + (25.0 if door == 'between' else 0.0)
    if link != 'wifi_5g':                   # these disturb the 2.4 GHz band only
        points += {'none': 0.0, 'partial': 15.0, 'heavy': 30.0}[overlap]
        points += (20.0 if microwave == 'on' else 0.0) + (10.0 if opener == 'on' else 0.0)
    return min(100.0, points * CODECS[codec]['rf_sensitivity'])


def _codec_rate(codec, source_rate):
    rates = CODECS[codec]['sample_rates_hz']
    return next((rate for rate in rates if rate >= source_rate), rates[-1])


def _path(inputs):
    codec = CODECS[inputs['codec']]
    source_lossless = SOURCE_FORMATS[inputs['source_format']]
    rate = _codec_rate(inputs['codec'], inputs['source_rate_hz'])
    depth = min(inputs['source_bit_depth'], codec['max_bit_depth'], inputs['dac_bit_depth'])
    resampled = rate != inputs['source_rate_hz'] or inputs['sample_rate_hz'] != rate
    reduced = depth < inputs['source_bit_depth']
    # Spotify Connect passes its own Ogg Vorbis stream on, so that is not encoded a second time.
    passed_on = inputs['codec'] == 'Spotify_Connect_320' and inputs['source_format'] == 'ogg_vorbis'
    reencoded = not source_lossless and not codec['lossless'] and not passed_on
    pcm_kbps = rate * depth * 2 / 1000
    if inputs['codec'] == 'Music_Assistant_PCM':
        kbps = pcm_kbps
    else:
        kbps = min(float(codec['bitrate_kbps']), pcm_kbps)
    return {
        'source_lossless': source_lossless, 'codec_lossless': codec['lossless'],
        'path_lossless': source_lossless and codec['lossless'] and not resampled and not reduced,
        'reencoded': reencoded, 'resampled': resampled, 'codec_rate_hz': rate, 'bit_depth_reduced': reduced,
        'path_bit_depth': depth, 'effective_bitrate_kbps': kbps,
        'dynamic_range_db': round(6.02 * depth + 1.76, 2)}


def _latency(inputs):
    rate = inputs['sample_rate_hz']
    given = inputs['codec_latency_ms']
    parts = {
        'codec_ms': CODECS[inputs['codec']]['latency_ms'] if given is None else given,
        'chunk_ms': 1000 * 2 * inputs['chunk_frames'] / rate,
        'fir_ms': 1000 * max(0, inputs['fir_taps'] - 1) / (2 * rate),
        'alsa_buffer_ms': 1000 * inputs['period_frames'] * inputs['periods'] / rate,
        'video_offset_ms': inputs['video_offset_ms']}
    total = math.fsum(parts.values())
    judged = inputs['use_case'] in JUDGED_USE_CASES
    return {**parts, 'total_ms': total, 'direction': 'late' if total > 0 else 'early' if total < 0 else 'aligned',
            'judged': judged, 'lip_sync': lip_sync_verdict(total)}


def _finding(code, severity, message):
    return {'code': code, 'severity': severity, 'message': message}


def _findings(inputs, path, latency, rf):
    found, advice = [], []
    codec = inputs['codec']
    total, size = latency['total_ms'], abs(latency['total_ms'])
    where = f"audio is {size:.1f} ms {latency['direction']}" if size else 'audio and picture are aligned'
    if not latency['judged']:
        found.append(_finding('lip_sync_not_judged', 'PASS',
                              f"{where}; reported only, because there is no picture for {inputs['use_case']}"))
    else:
        verdict = latency['lip_sync']
        limit = {'PASS': 'at most 45 ms', 'WARN': 'above 45 and at most 125 ms', 'FAIL': 'above 125 ms'}[verdict]
        found.append(_finding('lip_sync', verdict, f'{where} ({limit})'))
        if verdict != 'PASS' and total < 0:
            advice.append(f'Audio is early. Delay the whole audio chain by about {size:.1f} ms. This is not the '
                          'subwoofer delay setting.')
        elif verdict != 'PASS':
            advice.append('Audio is late. A delay cannot fix that. Use a faster transport such as a wired input, or '
                          'shorter buffers and FIR filters.')
            advice.append('If the TV can delay its picture, set that and enter it as a negative video_offset_ms.')
    if path['path_lossless']:
        found.append(_finding('path_lossless', 'PASS', 'nothing is encoded, resampled or cut on the way, on nominal '
                                                       'values; DSP processing (FIR, EQ, limiter, volume) changes '
                                                       'samples and is not judged'))
    elif not path['codec_lossless']:
        if path['reencoded']:
            found.append(_finding('lossy_reencode', 'WARN', f'a lossy source is encoded again by {codec}, which is '
                                                            'lossy too'))
        elif path['source_lossless']:
            found.append(_finding('lossy_encode', 'WARN', f'{codec} is lossy, so the lossless source does not stay '
                                                          'lossless'))
        else:
            found.append(_finding('lossy_source', 'PASS', f'{codec} passes the lossy stream on; the path is not '
                                                          'lossless'))
    elif not path['source_lossless']:
        found.append(_finding('lossy_source', 'PASS', f'{codec} is a lossless transport, but the source is lossy, so '
                                                      'the path is not lossless'))
    if path['resampled']:
        found.append(_finding('resampled', 'WARN', f"the source is {inputs['source_rate_hz']} Hz, the codec runs at "
                                                   f"{path['codec_rate_hz']} Hz and the DSP at "
                                                   f"{inputs['sample_rate_hz']} Hz"))
        advice.append('Run the source and the DSP at a sample rate that the codec has, so that nothing is resampled.')
    if path['bit_depth_reduced']:
        found.append(_finding('bit_depth_reduced', 'WARN', f"{inputs['source_bit_depth']} bit is cut to "
                                                           f"{path['path_bit_depth']} bit"))
    if rf['score'] >= DROPOUT_WARN_SCORE:
        found.append(_finding('rf_dropout', 'WARN', f"{rf['level']} risk of dropouts on {inputs['link']} "
                                                    f"(heuristic score {rf['score']:.0f} of 100)"))
        advice.append('Move the source closer, remove the interference, or use a wired link if the codec has one.')
        if codec in ('LDAC_660', 'LDAC_990'):
            advice.append('LDAC_330 needs less of the radio band.')
    else:
        found.append(_finding('rf_dropout', 'PASS', f"low risk of dropouts on {inputs['link']} (heuristic score "
                                                    f"{rf['score']:.0f} of 100)"))
    return found, advice


def analyze(spec=None, preset=None):
    """Judge one path. ``spec`` is a dict of the fields in DEFAULTS; it replaces values of the preset."""
    inputs = _inputs(spec, preset)
    codec = CODECS[inputs['codec']]
    path, latency = _path(inputs), _latency(inputs)
    score = dropout_score(inputs['codec'], inputs['link'], inputs['distance_m'], inputs['wifi_overlap'],
                          inputs['microwave'], inputs['opener'], inputs['metal_door'])
    level = 'high' if score >= DROPOUT_HIGH_SCORE else 'moderate' if score >= DROPOUT_WARN_SCORE else 'low'
    rf = {'link': inputs['link'], 'score': score, 'level': level, 'heuristic': True}
    findings, advice = _findings(inputs, path, latency, rf)
    status = max((item['severity'] for item in findings), key=_RANK.__getitem__)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
        'ok': status != 'FAIL', 'status': status, 'preset': preset, 'inputs': inputs,
        'codec': {'name': inputs['codec'], **codec, 'sample_rates_hz': list(codec['sample_rates_hz'])},
        'path': path, 'latency': latency, 'rf': rf,
        'safety': {name: inputs[name] for name in SAFETY_LIMITS},
        'findings': findings, 'recommendations': advice, 'safety_note': SAFETY_NOTE}


def compare(spec=None, preset=None):
    """The same conditions for every codec. The codec, its link and its latency override are replaced."""
    given = {} if spec is None else spec
    if type(given) is dict and preset is None and 'codec' not in given:
        given = {'codec': 'SBC', **given}
    base = _inputs(given, preset, any_link=True)
    rows = []
    for name, codec in CODECS.items():
        if codec['family'] == 'bluetooth':
            link = 'bluetooth'
        else:
            link = 'wifi_5g' if base['link'] == 'bluetooth' else base['link']
        report = analyze({**base, 'codec': name, 'link': link, 'codec_latency_ms': None})
        rows.append({
            'codec': name, 'status': report['status'], 'link': link,
            'bitrate_kbps': report['path']['effective_bitrate_kbps'],
            'path_lossless': report['path']['path_lossless'], 'total_ms': report['latency']['total_ms'],
            'lip_sync': report['latency']['lip_sync'], 'judged': report['latency']['judged'],
            'dropout_score': report['rf']['score']})
    status = max((row['status'] for row in rows), key=_RANK.__getitem__)
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_comparison', 'applied': False,
            'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'use_case': base['use_case'],
            'rows': rows}


def recommend(spec=None, preset=None):
    """Rank the codecs: status, then a lossless path, then less delay (if judged), dropouts and bitrate."""
    table = compare(spec, preset)

    def order(row):
        return (_RANK[row['status']], not row['path_lossless'], abs(row['total_ms']) if row['judged'] else 0.0,
                row['dropout_score'], -row['bitrate_kbps'])

    ranked = sorted(table['rows'], key=order)
    best = ranked[0]
    if best['status'] == 'FAIL':
        advice = ('No codec passes under these conditions. Use a wired input, shorter buffers and FIR filters, or a '
                  'TV picture delay.')
    else:
        advice = f"{best['codec']} fits these conditions best. Check the delay and the sound on your own devices."
    return {**table, 'kind': KIND + '_recommendation', 'ok': best['status'] != 'FAIL', 'status': best['status'],
            'rows': ranked, 'best': best['codec'], 'advice': advice}


def audit_codec_plan(report):
    """Work a report of analyze out again from its inputs. Never raises."""
    violations = []
    try:
        if type(report) is not dict:
            violations.append('the report is not an object')
        else:
            fresh = analyze(report.get('inputs'))
            preset = report.get('preset')
            if preset is None or (type(preset) is str and preset in PRESETS):
                fresh['preset'] = preset
            for name in sorted({*fresh, *report}, key=str):
                # As JSON text, so that True is not 1 and NaN is refused.
                if (name not in report or name not in fresh
                        or json.dumps(report[name], sort_keys=True, allow_nan=False)
                        != json.dumps(fresh[name], sort_keys=True, allow_nan=False)):
                    violations.append(f'{_short(str(name))} does not match the inputs')
    except BluetoothWirelessCodecError as error:
        violations.append(error.message)
    except Exception:                       # a hand-made object can fail in any way
        violations.append('the report is not plain JSON data')
    return {'ok': not violations, 'violations': violations, 'applied': False, 'live_sound_changed': False}


# ---- input file ----------------------------------------------------------------------------------
def _check_depth(text):
    """Refuses deep nesting before json.loads could raise RecursionError."""
    depth, quoted, escaped = 0, False, False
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
            if depth > MAX_DEPTH:
                raise BluetoothWirelessCodecError(f'the input is nested deeper than {MAX_DEPTH} levels', 'too_deep')
        elif char in ']}':
            depth -= 1


def _unique(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise BluetoothWirelessCodecError(f'the input has the field {_short(name)} twice', 'duplicate_key')
        result[name] = value
    return result


def _no_constant(_name):
    raise BluetoothWirelessCodecError('the input has a NaN or an Infinity', 'not_finite')


def parse_input(data):
    """The object in the bytes of an input file."""
    if len(data) > MAX_INPUT_BYTES:
        raise BluetoothWirelessCodecError(f'the input is larger than {MAX_INPUT_BYTES} bytes', 'too_large')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise BluetoothWirelessCodecError('the input is not UTF-8', 'bad_encoding') from None
    _check_depth(text)
    try:
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except BluetoothWirelessCodecError:
        raise
    except ValueError:                      # bad JSON, or an int with too many digits
        raise BluetoothWirelessCodecError('the input is not valid JSON', 'bad_json') from None
    if type(value) is not dict:
        raise BluetoothWirelessCodecError('the input must be a JSON object', 'not_an_object')
    return value


def _read_input(path):
    """At most one byte more than the limit, from a file or (for -) from stdin."""
    try:
        if path == '-':
            if sys.stdin is None:
                raise BluetoothWirelessCodecError('cannot read the input: stdin is closed', 'unreadable')
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as handle:
                data = handle.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:
        reason = getattr(error, 'strerror', None) or 'bad path'
        raise BluetoothWirelessCodecError(f'cannot read the input file: {reason}', 'unreadable') from None
    return parse_input(data or b'')


# ---- command line --------------------------------------------------------------------------------
def _report_text(report):
    inputs, path, latency, rf = report['inputs'], report['path'], report['latency'], report['rf']
    lines = [
        f"Wireless codec check: {report['status']}" + (f" ({report['preset']})" if report['preset'] else ''),
        f"  Codec        {inputs['codec']} over {inputs['link']}, {inputs['use_case']}",
        f"  Source       {inputs['source_format']} {inputs['source_rate_hz']} Hz {inputs['source_bit_depth']} bit",
        f"  Path         {'lossless' if path['path_lossless'] else 'not lossless'}, "
        f"{path['effective_bitrate_kbps']:.0f} kbps nominal, {path['path_bit_depth']} bit, "
        f"{path['dynamic_range_db']:.0f} dB range",
        f"  Latency      codec {latency['codec_ms']:.1f} + chunk {latency['chunk_ms']:.1f} + FIR "
        f"{latency['fir_ms']:.1f} + ALSA {latency['alsa_buffer_ms']:.1f} + video {latency['video_offset_ms']:.1f} ms",
        f"  Offset       {latency['total_ms']:.1f} ms ({latency['direction']})",
        f"  Dropouts     {rf['level']}, heuristic score {rf['score']:.0f} of 100",
        'Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    if report['recommendations']:
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, report['safety_note']])


def _table_text(table):
    lines = [f"Codec {'ranking' if 'best' in table else 'comparison'} for {table['use_case']}: {table['status']}",
             f"  {'codec':<20} {'status':<6} {'kbps':>5} {'lossless':<8} {'offset ms':>9} {'dropout':>7}"]
    lines += [f"  {row['codec']:<20} {row['status']:<6} {row['bitrate_kbps']:>5.0f} "
              f"{'yes' if row['path_lossless'] else 'no':<8} {row['total_ms']:>9.1f} {row['dropout_score']:>7.0f}"
              for row in table['rows']]
    if 'advice' in table:
        lines.append(table['advice'])
    return '\n'.join([*lines, SAFETY_NOTE])


def _presets_data():
    return {name: {'description': item['description'], 'values': dict(item['values'])}
            for name, item in PRESETS.items()}


def _thresholds_data():
    return {
        'lip_sync_ms': {'pass_up_to': LIP_SYNC_PASS_MS, 'warn_up_to': LIP_SYNC_WARN_MS},
        'dropout_score': {'warn_from': DROPOUT_WARN_SCORE, 'high_from': DROPOUT_HIGH_SCORE},
        'safety_limits': {name: {'min': low, 'max': high, 'min_excluded': name == 'play_cap_min'}
                          for name, (low, high) in SAFETY_LIMITS.items()},
        'input': {'max_bytes': MAX_INPUT_BYTES, 'max_depth': MAX_DEPTH}}


def _thresholds_text():
    lines = ['Lip-sync, early or late: PASS up to 45 ms, WARN up to 125 ms, FAIL above',
             'Dropout score (heuristic): WARN from 40, high from 70', 'Safety limits, inclusive:']
    for name, (low, high) in SAFETY_LIMITS.items():
        if name == 'play_cap_min':
            text = f'more than {low:g}, at most {high:g}'
        elif low is None:
            text = f'at most {high:g}'
        elif high is None:
            text = f'at least {low:g}'
        else:
            text = f'{low:g} to {high:g}'
        lines.append(f'  {name:<16} {text}')
    return '\n'.join(lines)


class _Done(Exception):
    """The parser has finished: exit status, text for stdout and text for stderr."""

    def __init__(self, status, out='', err=''):
        super().__init__(status)
        self.status, self.out, self.err = status, out, err


class _Parser(argparse.ArgumentParser):
    """Writes nothing itself, so that main can keep the exit status when the reader has left."""

    def print_help(self, file=None):
        raise _Done(0, out=self.format_help())

    def error(self, message):
        line = ' '.join(message.split())[:300]
        raise _Done(2, err=f"error: {line.encode('ascii', 'backslashreplace').decode()}\n")


_HELP = {
    'codec': ', '.join(CODECS), 'use_case': ', '.join(USE_CASES), 'source_format': ', '.join(SOURCE_FORMATS),
    'link': ', '.join(LINKS), 'wifi_overlap': 'none, partial or heavy', 'microwave': 'off or on',
    'opener': 'garage door opener: off or on', 'metal_door': 'none or between',
    'source_rate_hz': 'sample rate of the source', 'source_bit_depth': 'bit depth of the source',
    'dac_bit_depth': 'bit depth of the DAC', 'sample_rate_hz': 'sample rate of CamillaDSP and ALSA',
    'chunk_frames': 'CamillaDSP chunk size', 'period_frames': 'ALSA period size', 'periods': 'ALSA periods',
    'fir_taps': 'FIR length, 0 for none', 'codec_latency_ms': 'your own codec latency instead of the nominal one',
    'video_offset_ms': 'signed; negative if the TV delays its picture', 'distance_m': 'distance to the source',
    'eq_gain_db': '0 or less', 'limiter_dbfs': '-12.0 to -0.1', 'sweep_dbfs': '-12 or less',
    'identify_dbfs': '-20 or less', 'tweeter_hpf_hz': 'bi-amp tweeter high-pass, 800 or more',
    'sub_delay_ms': '0 to 20', 'play_cap_min': 'more than 0, at most 240'}


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.bluetooth_wireless_codec_engine', allow_abbrev=False,
                     description='Check a wireless codec: lossless path, lip-sync and dropout risk. Read-only.',
                     epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid input or arguments.')
    commands = parser.add_subparsers(dest='command', required=True, parser_class=_Parser, metavar='COMMAND')
    for command, text in (('analyze', 'judge one path'), ('compare', 'all codecs under the same conditions'),
                          ('recommend', 'rank the codecs'), ('presets', 'list the presets'),
                          ('thresholds', 'print the verdict bounds and safety limits')):
        sub = commands.add_parser(command, help=text, description=text, allow_abbrev=False)
        sub.add_argument('--json', action='store_true', help='print JSON')
        if command in ('presets', 'thresholds'):
            continue
        which = sub.add_mutually_exclusive_group()
        which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        if command == 'analyze':
            which.add_argument('--all', action='store_true', help='judge every preset')
        sub.add_argument('--input', metavar='FILE', help='JSON object of fields, - for stdin')
        for name in DEFAULTS:
            number = int if name in INTEGER_LIMITS else float if name not in CHOICES else str
            sub.add_argument('--' + name.replace('_', '-'), dest=name, type=number, metavar='VALUE',
                             help=_HELP[name], default=argparse.SUPPRESS)
    return parser


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _execute(options):
    """(exit status, data for --json, text)."""
    command = options.pop('command')
    options.pop('json')
    if command == 'presets':
        lines = ['Presets:', *(f"  {name:<22} {item['description']}" for name, item in PRESETS.items())]
        return 0, _presets_data(), '\n'.join(lines)
    if command == 'thresholds':
        return 0, _thresholds_data(), _thresholds_text()
    preset, path, every = options.pop('preset'), options.pop('input'), options.pop('all', False)
    spec = _read_input(path) if path is not None else {}
    spec.update(options)                    # options on the command line replace the input file
    if every:
        reports = [analyze(spec, name) for name in PRESETS]
        status = max((item['status'] for item in reports), key=_RANK.__getitem__)
        data = {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'reports': reports}
        summary = [f"  {item['status']}  {item['preset']:<22} {item['latency']['total_ms']:>8.1f} ms"
                   for item in reports]
        text = '\n\n'.join([*map(_report_text, reports), '\n'.join(['Summary:', *summary])])
    elif command == 'analyze':
        data = analyze(spec, preset)
        text = _report_text(data)
    else:
        data = (compare if command == 'compare' else recommend)(spec, preset)
        text = _table_text(data)
    return 1 if data['status'] == 'FAIL' else 0, data, text


def _run(argv):
    """(exit status, stdout, stderr), without writing anything."""
    as_json = '--json' in argv
    try:
        try:
            options = vars(_parser().parse_args(argv))
            as_json = options['json']
            status, data, text = _execute(options)
        except _Done as done:
            if done.status and as_json:
                refusal = BluetoothWirelessCodecError(done.err[len('error: '):].strip(), 'bad_arguments')
                return done.status, _dump(error_payload(refusal)) + '\n', done.err
            return done.status, done.out, done.err
    except BluetoothWirelessCodecError as error:
        return 2, _dump(error_payload(error)) + '\n' if as_json else '', f'error: {error.message}\n'
    return status, (_dump(data) if as_json else text) + '\n', ''


def _emit(stream, text):
    """Write and flush. False if that failed for another reason than a reader that left."""
    if stream is None or not text:          # a closed stdout or stderr is None
        return True
    try:
        stream.write(text)
        stream.flush()
    except (OSError, ValueError) as error:
        try:                                # keep the flush at exit from failing again
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, stream.fileno())
            os.close(null)
        except (OSError, ValueError):
            pass
        return isinstance(error, BrokenPipeError)
    return True


def main(argv=None):
    """0 is pass or warn, 1 fail, 2 invalid input. A reader that leaves early does not change this."""
    status, out, err = _run(sys.argv[1:] if argv is None else list(argv))
    if not _emit(sys.stdout, out):
        status, err = 2, err + 'error: cannot write the output\n'
    _emit(sys.stderr, err)
    return status


if __name__ == '__main__':
    sys.exit(main())
