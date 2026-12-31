"""True-peak headroom for streaming codecs and sample rate conversion, as a cut-only pad for CamillaDSP (stdlib only).

``analyze(**inputs)`` predicts the true peak (dBTP) of a stream after its codec and the conversion to the rate of the
DSP, and gives the trim that brings it back under a ceiling. ``emit_camilladsp_yaml(report)`` writes the trim as the
first filter of a CamillaDSP configuration, with a subsonic high-pass after it and the limiter last.

The model is a budget in dB, not a measurement:

    predicted_true_peak = master_sample_peak + master_isp + codec_isp + asrc_isp

* master_isp: what the reconstructed waveform of the master rises above its own samples. It is a straight line through
  0.4 dB at -16 LUFS and 1.8 dB at -6 LUFS (0.14 dB for each LU), clamped to 0.4 to 1.8 dB, so it never falls when the
  master gets louder.
* codec_isp: the allowance of the codec table for what lossy quantisation adds.
* asrc_isp: 0.7 dB for the ringing of the resampling filter if the source and the DSP have different rates, else 0.

The trim is rounded down to 0.01 dB with exact fractions, so the result is never above the ceiling. It is never positive.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
import argparse
import dataclasses
import json
import math
import sys
from fractions import Fraction

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
DEFAULT_DSP_RATE_HZ = 48000
DEFAULT_CEILING_DBTP = -1.0
DEFAULT_LIMITER_DB = -1.0
ENCLOSURES = ('sealed', 'ported')

# Hard limits, both ends included.
SAMPLE_PEAK_DBFS = (-40.0, 0.0)
LUFS = (-40.0, -3.0)
CEILING_DBTP = (-12.0, -0.1)
LIMITER_DB = (-12.0, -0.1)
PORT_TUNING_HZ = (5.0, 200.0)               # as in the DSP linter
SUB_HPF_HZ = (10.0, 200.0)
MIN_PORTED_HPF_HZ, PORTED_HPF_SHARE = 18.0, 0.75
DEFAULT_HPF_HZ = 20.0                       # sealed, or no enclosure given

MASTER_ISP_QUIET = (-16.0, 0.4)             # LUFS, dB
MASTER_ISP_LOUD = (-6.0, 1.8)
ASRC_ISP_DB = 0.7
LIPSYNC_LIMIT_MS = 60.0
LOW_BITRATE_CODECS = frozenset({'spotify_vorbis_96', 'aac_128', 'bt_sbc'})
CHANNELS, CHUNK_SIZE = 2, 1024

FLAG_SAFE = 'TRUE_PEAK_HEADROOM_SAFE'
FLAG_PREVENTED = 'INTER_SAMPLE_CLIPPING_PREVENTED'
FLAG_ASRC = 'ASRC_RESAMPLING_OVERSHOOT_ACTIVE'
FLAG_LOW_BITRATE = 'LOW_BITRATE_CODEC_HEADROOM_WARN'
FLAG_LIPSYNC = 'BLUETOOTH_A_V_LIPSYNC_WARN'
FLAG_CUT_ONLY = 'NO_POSITIVE_MAKEUP_GAIN_VERIFIED'


class StreamingCodecHeadroomError(ValueError):
    """An input that is invalid or unsafe. Nothing is calculated or written for it."""


@dataclasses.dataclass(frozen=True)
class Codec:
    """A codec with its transport. The bitrates of lossless codecs are typical for 16 bit, 44.1 kHz stereo music."""
    name: str
    description: str
    bitrate_kbps: int
    isp_overshoot_db: float
    hf_ceiling_hz: int
    latency_ms: float
    lossless: bool = False


CODECS = {codec.name: codec for codec in (
    Codec('flac_lossless', 'Lossless PCM/FLAC', 900, 0.0, 20000, 15.0, True),
    Codec('airplay_alac', 'AirPlay 1, lossless ALAC 44.1 kHz', 850, 0.0, 20000, 2000.0, True),
    Codec('airplay2_alac', 'AirPlay 2, lossless ALAC', 850, 0.0, 20000, 50.0, True),
    Codec('spotify_vorbis_320', 'Spotify Connect, Ogg Vorbis', 320, 0.8, 20000, 35.0),
    Codec('spotify_vorbis_160', 'Spotify Connect, Ogg Vorbis', 160, 1.3, 18000, 35.0),
    Codec('spotify_vorbis_96', 'Spotify Connect, Ogg Vorbis', 96, 1.8, 15500, 35.0),
    Codec('aac_256', 'AAC-LC', 256, 0.9, 19500, 45.0),
    Codec('aac_128', 'AAC-LC', 128, 1.6, 16500, 55.0),
    Codec('bt_sbc', 'Bluetooth SBC', 328, 2.0, 16000, 160.0),
    Codec('bt_aptx', 'Bluetooth aptX', 352, 1.1, 19000, 70.0),
    Codec('bt_ldac_990', 'Bluetooth LDAC', 990, 0.5, 20000, 110.0),
)}


# ---- checks --------------------------------------------------------------------------------------
def _number(value, name, limits, unit):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StreamingCodecHeadroomError(f'{name}: must be a number')
    low, high = limits
    if not low <= value <= high:            # also refuses NaN and the infinities
        raise StreamingCodecHeadroomError(f'{name}: must be from {low:g} to {high:g} {unit}')
    return float(value)


def _rate(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value not in SAMPLE_RATES_HZ:
        raise StreamingCodecHeadroomError(f"{name}: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))} Hz")
    return int(value)


def _codec(name):
    if not isinstance(name, str) or name not in CODECS:
        raise StreamingCodecHeadroomError(f"codec: must be one of {', '.join(CODECS)}")
    return CODECS[name]


def _refuse_switch(value, name, reason):
    if value is not False:
        raise StreamingCodecHeadroomError(f'{name}: refused, {reason}')


def _exact(value):
    """The decimal number that a float is written as, without a rounding error."""
    return Fraction(repr(value))


# ---- model ---------------------------------------------------------------------------------------
def _master_isp(lufs):
    (quiet, low), (loud, high) = (map(_exact, point) for point in (MASTER_ISP_QUIET, MASTER_ISP_LOUD))
    return min(max(low + (_exact(lufs) - quiet) * (high - low) / (loud - quiet), low), high)


def master_isp_db(master_lufs):
    """Intrinsic overshoot of a master: 0.4 dB up to -16 LUFS, then 0.14 dB for each LU, 1.8 dB from -6 LUFS."""
    return float(_master_isp(_number(master_lufs, 'master_lufs', LUFS, 'LUFS')))


def codec_isp_db(codec):
    """Overshoot allowance of a codec."""
    return _codec(codec).isp_overshoot_db


def asrc_isp_db(source_sample_rate_hz, dsp_sample_rate_hz=DEFAULT_DSP_RATE_HZ):
    """Overshoot of the resampling filter: 0.7 dB if the rates differ, else 0."""
    source = _rate(source_sample_rate_hz, 'source_sample_rate_hz')
    return 0.0 if source == _rate(dsp_sample_rate_hz, 'dsp_sample_rate_hz') else ASRC_ISP_DB


def ported_hpf_floor_hz(fb_hz):
    """Lowest subsonic high-pass for a ported box: 18 Hz, or 0.75 of its tuning if that is higher."""
    tuning = _number(fb_hz, 'fb_hz', PORT_TUNING_HZ, 'Hz')
    return max(MIN_PORTED_HPF_HZ, PORTED_HPF_SHARE * tuning)


def _subsonic(enclosure, fb_hz, sub_hpf_hz):
    """The checked tuning and high-pass."""
    if enclosure is not None and (not isinstance(enclosure, str) or enclosure not in ENCLOSURES):
        raise StreamingCodecHeadroomError(f"enclosure_type: must be one of {', '.join(ENCLOSURES)}")
    corner = None if sub_hpf_hz is None else _number(sub_hpf_hz, 'sub_hpf_hz', SUB_HPF_HZ, 'Hz')
    if enclosure != 'ported':
        if fb_hz is not None:
            raise StreamingCodecHeadroomError('fb_hz: only a ported enclosure has a port tuning')
        return None, DEFAULT_HPF_HZ if corner is None else corner
    if fb_hz is None:
        raise StreamingCodecHeadroomError('fb_hz: a ported enclosure needs its port tuning')
    floor = ported_hpf_floor_hz(fb_hz)
    if corner is None:
        corner = floor
    if corner < floor:
        raise StreamingCodecHeadroomError(
            f'sub_hpf_hz: must be at least {floor:g} Hz for a port tuned to {fb_hz:g} Hz, '
            'because below its tuning a ported driver is not held back')
    return float(fb_hz), corner


@dataclasses.dataclass(frozen=True)
class HeadroomReport:
    """The checked inputs, the budget and the settings of one analysis."""
    codec: str
    codec_description: str
    codec_bitrate_kbps: int
    codec_hf_ceiling_hz: int
    transport_latency_ms: float
    source_sample_rate_hz: int
    dsp_sample_rate_hz: int
    master_sample_peak_dbfs: float
    master_lufs: float
    master_isp_db: float
    codec_isp_db: float
    asrc_isp_db: float
    predicted_true_peak_dbtp: float
    target_true_peak_ceiling_dbtp: float
    headroom_trim_db: float
    post_trim_true_peak_dbtp: float
    limiter_db: float
    enclosure_type: str | None
    fb_hz: float | None
    sub_hpf_hz: float
    flags: tuple

    def to_dict(self):
        """Plain data for JSON."""
        return {'schema_version': SCHEMA_VERSION, 'ok': True, **dataclasses.asdict(self), 'flags': list(self.flags)}


def analyze(*, codec, source_sample_rate_hz, master_sample_peak_dbfs, master_lufs,
            dsp_sample_rate_hz=DEFAULT_DSP_RATE_HZ, target_true_peak_ceiling_dbtp=DEFAULT_CEILING_DBTP,
            limiter_db=DEFAULT_LIMITER_DB, enclosure_type=None, fb_hz=None, sub_hpf_hz=None,
            allow_isp_clipping=False, positive_makeup_gain=False):
    """The HeadroomReport of a stream, or StreamingCodecHeadroomError for anything invalid or unsafe."""
    _refuse_switch(allow_isp_clipping, 'allow_isp_clipping', 'inter-sample peaks above the ceiling can clip the DAC')
    _refuse_switch(positive_makeup_gain, 'positive_makeup_gain', 'the headroom pad only cuts')
    chosen = _codec(codec)
    source = _rate(source_sample_rate_hz, 'source_sample_rate_hz')
    rate = _rate(dsp_sample_rate_hz, 'dsp_sample_rate_hz')
    peak = _number(master_sample_peak_dbfs, 'master_sample_peak_dbfs', SAMPLE_PEAK_DBFS, 'dBFS')
    lufs = _number(master_lufs, 'master_lufs', LUFS, 'LUFS')
    ceiling = _number(target_true_peak_ceiling_dbtp, 'target_true_peak_ceiling_dbtp', CEILING_DBTP, 'dBTP')
    limiter = _number(limiter_db, 'limiter_db', LIMITER_DB, 'dBFS')
    if ceiling > limiter:
        raise StreamingCodecHeadroomError(
            f'target_true_peak_ceiling_dbtp: {ceiling:g} dBTP is above limiter_db ({limiter:g} dBFS), '
            'so the limiter would work on every peak')
    tuning, corner = _subsonic(enclosure_type, fb_hz, sub_hpf_hz)

    asrc = asrc_isp_db(source, rate)
    predicted = _exact(peak) + _master_isp(lufs) + _exact(chosen.isp_overshoot_db) + _exact(asrc)
    excess = predicted - _exact(ceiling)
    trim = Fraction(math.floor(-excess * 100), 100) if excess > 0 else Fraction(0)

    flags = [FLAG_PREVENTED if trim < 0 else FLAG_SAFE]
    if source != rate:
        flags.append(FLAG_ASRC)
    if chosen.name in LOW_BITRATE_CODECS:
        flags.append(FLAG_LOW_BITRATE)
    if chosen.latency_ms > LIPSYNC_LIMIT_MS:
        flags.append(FLAG_LIPSYNC)
    flags.append(FLAG_CUT_ONLY)
    return HeadroomReport(
        codec=chosen.name, codec_description=chosen.description, codec_bitrate_kbps=chosen.bitrate_kbps,
        codec_hf_ceiling_hz=chosen.hf_ceiling_hz, transport_latency_ms=chosen.latency_ms,
        source_sample_rate_hz=source, dsp_sample_rate_hz=rate, master_sample_peak_dbfs=peak, master_lufs=lufs,
        master_isp_db=float(_master_isp(lufs)), codec_isp_db=chosen.isp_overshoot_db, asrc_isp_db=asrc,
        predicted_true_peak_dbtp=float(predicted), target_true_peak_ceiling_dbtp=ceiling,
        headroom_trim_db=float(trim), post_trim_true_peak_dbtp=float(predicted + trim), limiter_db=limiter,
        enclosure_type=enclosure_type, fb_hz=tuning, sub_hpf_hz=corner, flags=tuple(flags))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def camilladsp_config(report):
    """The configuration of a report as a dict: pad first (left out if it is 0 dB), high-pass, limiter last.

    The high-pass is rounded up and the limiter down, so neither gets less safe by rounding.
    """
    filters = {}
    if report.headroom_trim_db < 0.0:
        filters['headroom_pad'] = {'type': 'Gain', 'parameters': {
            'gain': report.headroom_trim_db, 'scale': 'dB', 'inverted': False, 'mute': False}}
    filters['subsonic_highpass'] = {'type': 'Biquad', 'parameters': {
        'type': 'Highpass', 'freq': math.ceil(_exact(report.sub_hpf_hz) * 1000) / 1000, 'q': 0.7}}
    filters['true_peak_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': math.floor(_exact(report.limiter_db) * 1000) / 1000, 'soft_clip': False}}
    return {
        'devices': {'samplerate': report.dsp_sample_rate_hz, 'chunksize': CHUNK_SIZE,
                    'capture': {'type': 'Stdin', 'channels': CHANNELS, 'format': 'S32_LE'},
                    'playback': {'type': 'Stdout', 'channels': CHANNELS, 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(range(CHANNELS)), 'names': list(filters)}]}


def lint_report_config(report, config):
    """The result of the DSP linter for a configuration of this report."""
    ported = report.enclosure_type == 'ported'
    return lint_dsp_config(config, ported_sub_channels=list(range(CHANNELS)) if ported else None,
                           port_tuning_hz=report.fb_hz if ported else None)


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):            # never as 1e-05, which YAML 1.1 reads as text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if isinstance(value, list):
        return f"[{', '.join(map(_scalar, value))}]"
    return str(value)


def _yaml_lines(value, indent=0):
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_scalar(item)}'


_YAML_HEAD = ('# Streaming codec headroom: cut-only pad first, limiter last. Calculated, not measured, and not applied.',
              '# The devices are neutral pipes: put your own capture and playback devices in their place.',
              '# The input must already have the samplerate below. Start with the volume down.')


def render_yaml(config):
    """The text of a configuration as ``camilladsp_config`` makes it."""
    return '\n'.join([*_YAML_HEAD, *_yaml_lines(config)]) + '\n'


def emit_camilladsp_yaml(report):
    """The CamillaDSP configuration of a report, refused unless the DSP linter passes it without a remark."""
    config = camilladsp_config(report)
    result = lint_report_config(report, config)
    if result['verdict'] != 'pass' or result['violations'] or result['warnings']:
        raise StreamingCodecHeadroomError('no configuration is written, because it did not pass the DSP linter')
    return render_yaml(config)


# ---- presets -------------------------------------------------------------------------------------
_LOUD_ROCK = {'codec': 'spotify_vorbis_320', 'source_sample_rate_hz': 44100, 'dsp_sample_rate_hz': 48000,
              'master_sample_peak_dbfs': -0.1, 'master_lufs': -8.0}
PRESETS = {
    'spotify_320_loud_rock_44k_to_48k_trimmed': {
        'description': 'Spotify Connect at 320 kbps, loud rock master, 44.1 kHz into a 48 kHz DSP',
        'inputs': _LOUD_ROCK},
    'bt_sbc_loud_edm_heavy_isp_and_latency_warn': {
        'description': 'Bluetooth SBC from a phone, brickwalled EDM, 44.1 kHz into a 48 kHz DSP',
        'inputs': {'codec': 'bt_sbc', 'source_sample_rate_hz': 44100, 'dsp_sample_rate_hz': 48000,
                   'master_sample_peak_dbfs': -0.1, 'master_lufs': -6.0}},
    'flac_lossless_dynamic_jazz_48k_native_safe': {
        'description': 'lossless dynamic jazz at 48 kHz all the way, needs no pad',
        'inputs': {'codec': 'flac_lossless', 'source_sample_rate_hz': 48000, 'dsp_sample_rate_hz': 48000,
                   'master_sample_peak_dbfs': -3.0, 'master_lufs': -18.0}},
    'airplay2_alac_ported_sub_guarded': {
        'description': 'AirPlay 2 into a system with a ported subwoofer tuned to 30 Hz',
        'inputs': {'codec': 'airplay2_alac', 'source_sample_rate_hz': 44100, 'dsp_sample_rate_hz': 48000,
                   'master_sample_peak_dbfs': -0.3, 'master_lufs': -10.0, 'enclosure_type': 'ported',
                   'fb_hz': 30.0, 'sub_hpf_hz': 25.0}},
    'unsafe_allow_isp_clipping': {
        'description': 'REFUSED: asks to let inter-sample peaks clip',
        'inputs': {**_LOUD_ROCK, 'allow_isp_clipping': True}},
    'unsafe_positive_makeup_gain': {
        'description': 'REFUSED: asks for makeup gain after the pad',
        'inputs': {**_LOUD_ROCK, 'positive_makeup_gain': True}},
}


def list_presets():
    """Name and description of every preset."""
    return [{'name': name, 'description': preset['description']} for name, preset in PRESETS.items()]


def preset_inputs(name):
    """A copy of the inputs of a preset, for ``analyze``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise StreamingCodecHeadroomError(f"preset: must be one of {', '.join(PRESETS)}")
    return dict(PRESETS[name]['inputs'])


# ---- command line --------------------------------------------------------------------------------
def _db(value):
    return f'{value:+.2f}'


def _report_text(report):
    pad = f'{_db(report.headroom_trim_db)} dB' if report.headroom_trim_db else 'none needed'
    box = report.enclosure_type or 'not given'
    if report.fb_hz is not None:
        box += f', tuned to {report.fb_hz:g} Hz'
    rows = (
        ('Codec', f'{report.codec} ({report.codec_description}, {report.codec_bitrate_kbps} kbps)'),
        ('HF ceiling', f'{report.codec_hf_ceiling_hz} Hz'),
        ('Latency', f'{report.transport_latency_ms:g} ms'),
        ('Sample rate', f'{report.source_sample_rate_hz} Hz -> {report.dsp_sample_rate_hz} Hz'),
        ('Master', f'{report.master_sample_peak_dbfs:g} dBFS sample peak, {report.master_lufs:g} LUFS'),
        ('Master overshoot', f'{_db(report.master_isp_db)} dB'),
        ('Codec overshoot', f'{_db(report.codec_isp_db)} dB'),
        ('ASRC overshoot', f'{_db(report.asrc_isp_db)} dB'),
        ('Predicted peak', f'{_db(report.predicted_true_peak_dbtp)} dBTP'),
        ('Ceiling', f'{_db(report.target_true_peak_ceiling_dbtp)} dBTP'),
        ('Headroom pad', pad),
        ('Peak after pad', f'{_db(report.post_trim_true_peak_dbtp)} dBTP'),
        ('Limiter', f'{_db(report.limiter_db)} dBFS'),
        ('Enclosure', box),
        ('Subsonic HPF', f'{report.sub_hpf_hz:g} Hz'))
    return '\n'.join([*(f'{name:<17} {value}' for name, value in rows), 'Flags',
                      *(f'  {flag}' for flag in report.flags)]) + '\n'


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.streaming_codec_headroom_engine', allow_abbrev=False,
        description='True-peak headroom for streaming codecs, as a cut-only pad. '
                    'Exit status: 0 is a result, 2 a refusal.')
    parser.add_argument('--preset', metavar='NAME', help='start from a preset; the options below replace its values')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--json', action='store_true', help='print JSON; with --emit-yaml the YAML is a field of it')
    parser.add_argument('--emit-yaml', action='store_true', help='print a checked CamillaDSP configuration')
    group = parser.add_argument_group('inputs')
    group.add_argument('--codec', metavar='NAME', help=', '.join(CODECS))
    group.add_argument('--source-sample-rate-hz', type=int, metavar='HZ')
    group.add_argument('--dsp-sample-rate-hz', type=int, metavar='HZ', help=f'default {DEFAULT_DSP_RATE_HZ}')
    group.add_argument('--master-sample-peak-dbfs', type=float, metavar='DB')
    group.add_argument('--master-lufs', type=float, metavar='LUFS')
    group.add_argument('--target-true-peak-ceiling-dbtp', type=float, metavar='DB',
                       help=f'default {DEFAULT_CEILING_DBTP}, not above the limiter')
    group.add_argument('--limiter-db', type=float, metavar='DB', help=f'default {DEFAULT_LIMITER_DB}')
    group.add_argument('--enclosure-type', metavar='TYPE', help=' or '.join(ENCLOSURES))
    group.add_argument('--fb-hz', type=float, metavar='HZ', help='port tuning, for ported')
    group.add_argument('--sub-hpf-hz', type=float, metavar='HZ', help='subsonic high-pass')
    group.add_argument('--allow-isp-clipping', action='store_true', default=None, help='always refused')
    group.add_argument('--positive-makeup-gain', action='store_true', default=None, help='always refused')
    return parser


REQUIRED = ('codec', 'source_sample_rate_hz', 'master_sample_peak_dbfs', 'master_lufs')


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False) + '\n'


def _execute(options):
    as_json, emit, name = (options.pop(key) for key in ('json', 'emit_yaml', 'preset'))
    if options.pop('list_presets'):
        presets = list_presets()
        if as_json:
            return _dump({'schema_version': SCHEMA_VERSION, 'ok': True, 'presets': presets})
        return ''.join(f"{preset['name']}\n    {preset['description']}\n" for preset in presets)
    inputs = {} if name is None else preset_inputs(name)
    inputs.update((key, value) for key, value in options.items() if value is not None)
    missing = [f"--{key.replace('_', '-')}" for key in REQUIRED if key not in inputs]
    if missing:
        raise StreamingCodecHeadroomError(f"missing {', '.join(missing)}; or use --preset, see --list-presets")
    report = analyze(**inputs)
    text = emit_camilladsp_yaml(report) if emit else None
    if as_json:
        return _dump(report.to_dict() | ({'camilladsp_yaml': text} if emit else {}))
    return text if emit else _report_text(report)


def main(argv=None):
    """Run the command line. 0 is a result, 2 a refusal, with the reason on stderr."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        text = _execute(options)
    except StreamingCodecHeadroomError as error:
        if as_json:
            sys.stdout.write(_dump({'schema_version': SCHEMA_VERSION, 'ok': False, 'error': str(error)}))
        print(f'error: {error}', file=sys.stderr)
        return 2
    sys.stdout.write(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
