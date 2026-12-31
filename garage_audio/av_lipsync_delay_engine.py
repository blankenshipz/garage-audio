"""TV and projector A/V lip-sync, DSP pipeline latency and ITU-R BT.1359 sync engine (stdlib only).

``analyze`` adds up the delay of the picture and of the sound, grades the offset between them and says what to set.
``emit_camilladsp_yaml`` writes the delay as a CamillaDSP configuration. Nothing is applied to a running system.

Video path, in ms:

* total_video_ms = tv_display_lag_ms + hdmi_switch_lag_ms

Audio path, in ms:

* source_transport_ms = the nominal value of TRANSPORT_MS, or the one given. Nominal, not measured: real Bluetooth and
  AirPlay devices differ by 100 ms and more.
* camilladsp_pipeline_ms = 2.0 * (chunksize / sample_rate_hz) * 1000.0
* fir_latency_ms = ((fir_taps - 1) / (2 * sample_rate_hz)) * 1000.0 for a linear-phase FIR, and 0.0 for no taps, for
  ``none`` and for ``minimum_phase``. The last is a simplification: a minimum-phase filter still delays a little.
* acoustic_tof_ms = (listener_distance_m / 343.0) * 1000.0
* total_audio_ms = source_transport_ms + alsa_capture_buf_ms + camilladsp_pipeline_ms + fir_latency_ms
  + dac_output_buf_ms + acoustic_tof_ms

Offset and grade:

* audio_minus_video_ms = total_audio_ms - total_video_ms. Below 0 the sound leads the picture, above 0 it lags.
* IDEAL_TIGHT: -15.0 <= offset <= +25.0
* ACCEPTABLE: -45.0 <= offset <= +125.0, outside the ideal
* OUT_OF_SYNC_AUDIO_EARLY: offset < -45.0
* OUT_OF_SYNC_AUDIO_LATE: offset > +125.0

-45 and +125 ms are the detectability thresholds of ITU-R BT.1359, which counts early sound as positive. The tight range
is a target of this engine, not a part of the recommendation. Offsets are graded after rounding to 1e-9 ms.

Remedy:

* Sound early (offset < 0): needed = -offset, recommended_dsp_delay_ms = min(needed, 20.0) and
  remaining_tv_audio_delay_ms = max(0, needed - 20.0), which is for the audio-delay setting of the TV.
* Sound late (offset > +25.0): a delay makes it worse, so it is 0.0 and the ways to save latency are listed:
  linear-phase to minimum-phase FIR saves fir_latency_ms, a smaller chunk saves
  2.0 * (old - new) / sample_rate_hz * 1000.0, and a wired transport saves the difference of the transports.
* Otherwise the delay is 0.0.
* applied_dsp_delay_ms = requested_dsp_delay_ms if given, else recommended_dsp_delay_ms. This is the one in the YAML.
* resulting_offset_ms = audio_minus_video_ms + applied_dsp_delay_ms

Values outside the safety bounds are refused with AvLipsyncDelayError, and with exit status 2 on the command line. The
CamillaDSP delay is always from 0 to 20 ms and the limiter from -12 to -0.1 dBFS.
"""
import argparse
import json
import math
import sys

from .dsp_linter import lint_dsp_config
from .subwoofer_excursion_protection_engine import parse_yaml

SCHEMA_VERSION = 1
SPEED_OF_SOUND_MPS = 343.0
MAX_DSP_DELAY_MS = 20.0
LIMITER_RANGE_DB = (-12.0, -0.1)
IDEAL_RANGE_MS = (-15.0, 25.0)
ACCEPTABLE_RANGE_MS = (-45.0, 125.0)
FIR_WARN_MS = 20.0
MAX_VALUE = 1_000_000                   # far above anything real; keeps every sum finite
MAX_OFFSET_MS = 1e12                    # above any sum of allowed values

TRANSPORT_MS = {'optical_toslink': 2.0, 'hdmi_earc': 4.0, 'usb_line_in': 3.0, 'airplay2': 90.0,
                'bluetooth_sbc': 180.0, 'bluetooth_aptx_ll': 40.0}
WIRELESS = ('airplay2', 'bluetooth_sbc', 'bluetooth_aptx_ll')
SLOW_WIRELESS = ('airplay2', 'bluetooth_sbc')
WIRED_TARGETS = ('optical_toslink', 'hdmi_earc')
FIR_MODES = ('none', 'minimum_phase', 'linear_phase')
CHUNK_TARGETS = (512, 256)              # the first one below the present size is recommended

DEFAULTS = {
    'tv_display_lag_ms': None, 'hdmi_switch_lag_ms': 0.0, 'source_transport': 'optical_toslink',
    'source_transport_ms': None, 'sample_rate_hz': 48000, 'chunksize': 1024, 'alsa_capture_buf_ms': 4.0,
    'dac_output_buf_ms': 4.0, 'fir_mode': 'none', 'fir_taps': 0, 'listener_distance_m': 3.0,
    'requested_dsp_delay_ms': None, 'limiter_db': -1.0}
LATENCIES = ('tv_display_lag_ms', 'hdmi_switch_lag_ms', 'source_transport_ms', 'alsa_capture_buf_ms',
             'dac_output_buf_ms')
WHOLE = ('sample_rate_hz', 'chunksize', 'fir_taps')

PRESETS = {
    'oled_game_mode_optical_tight': {
        'tv_display_lag_ms': 12.0, 'source_transport': 'optical_toslink', 'chunksize': 256,
        'listener_distance_m': 2.5},
    'garage_projector_65ms_lag_dsp_delay_capped': {
        'tv_display_lag_ms': 65.0, 'source_transport': 'optical_toslink', 'chunksize': 256,
        'listener_distance_m': 3.0},
    'cinema_tv_linear_fir_4096_audio_late': {
        'tv_display_lag_ms': 45.0, 'source_transport': 'hdmi_earc', 'chunksize': 1024,
        'fir_mode': 'linear_phase', 'fir_taps': 4096, 'listener_distance_m': 3.5},
    'bluetooth_sbc_sports_tv_out_of_sync': {
        'tv_display_lag_ms': 20.0, 'source_transport': 'bluetooth_sbc', 'chunksize': 1024,
        'listener_distance_m': 4.0},
    'unsafe_negative_dsp_delay': {'tv_display_lag_ms': 12.0, 'requested_dsp_delay_ms': -5.0},
    'unsafe_dsp_delay_35ms_exceeds_cap': {'tv_display_lag_ms': 65.0, 'requested_dsp_delay_ms': 35.0},
}
UNSAFE_PRESETS = tuple(name for name in PRESETS if name.startswith('unsafe_'))
SAFE_PRESETS = tuple(name for name in PRESETS if name not in UNSAFE_PRESETS)


class AvLipsyncDelayError(ValueError):
    """An input or a configuration that is refused."""


# ---- Checks --------------------------------------------------------------------------------------
def _number(value, field, low=-MAX_VALUE, high=MAX_VALUE):
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise AvLipsyncDelayError(f'{field}: must be a finite number from {low:g} to {high:g}')
    return float(value) + 0.0                                           # no -0.0


def _positive(value, field):
    if _number(value, field) <= 0:
        raise AvLipsyncDelayError(f'{field}: must be above 0')
    return float(value)


def _whole(value, field, low):
    if type(value) is not int or not low <= value <= MAX_VALUE:
        raise AvLipsyncDelayError(f'{field}: must be a whole number from {low} to {MAX_VALUE}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise AvLipsyncDelayError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def preset_values(name):
    """A copy of the fields of a preset."""
    return dict(PRESETS[_choice(name, 'preset', PRESETS)])


def _setup(preset, values):
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise AvLipsyncDelayError(f'{unknown[0]}: unknown field')
    setup = {**DEFAULTS, **(preset_values(preset) if preset is not None else {}), **values}
    if setup['tv_display_lag_ms'] is None:
        raise AvLipsyncDelayError('tv_display_lag_ms: is required')
    for field in LATENCIES:
        if field != 'source_transport_ms' or setup[field] is not None:
            setup[field] = _number(setup[field], field, 0)
    for field in WHOLE:
        setup[field] = _whole(setup[field], field, 0 if field == 'fir_taps' else 1)
    setup['listener_distance_m'] = _positive(setup['listener_distance_m'], 'listener_distance_m')
    _choice(setup['source_transport'], 'source_transport', TRANSPORT_MS)
    _choice(setup['fir_mode'], 'fir_mode', FIR_MODES)
    if setup['requested_dsp_delay_ms'] is not None:
        setup['requested_dsp_delay_ms'] = _number(setup['requested_dsp_delay_ms'], 'requested_dsp_delay_ms', 0,
                                                  MAX_DSP_DELAY_MS)
    setup['limiter_db'] = _number(setup['limiter_db'], 'limiter_db', *LIMITER_RANGE_DB)
    if setup['source_transport_ms'] is None:
        setup['source_transport_ms'] = TRANSPORT_MS[setup['source_transport']]
    return setup


# ---- Formulas ------------------------------------------------------------------------------------
def camilladsp_pipeline_ms(chunksize, sample_rate_hz):
    """2.0 * (chunksize / sample_rate_hz) * 1000.0"""
    return 2.0 * (_whole(chunksize, 'chunksize', 1) / _whole(sample_rate_hz, 'sample_rate_hz', 1)) * 1000.0


def fir_latency_ms(fir_mode, fir_taps, sample_rate_hz):
    """((fir_taps - 1) / (2 * sample_rate_hz)) * 1000.0 for a linear-phase FIR with taps, else 0.0"""
    _choice(fir_mode, 'fir_mode', FIR_MODES)
    _whole(fir_taps, 'fir_taps', 0)
    _whole(sample_rate_hz, 'sample_rate_hz', 1)
    if fir_mode != 'linear_phase' or fir_taps == 0:
        return 0.0
    return ((fir_taps - 1) / (2 * sample_rate_hz)) * 1000.0


def acoustic_tof_ms(listener_distance_m):
    """(listener_distance_m / 343.0) * 1000.0"""
    return (_positive(listener_distance_m, 'listener_distance_m') / SPEED_OF_SOUND_MPS) * 1000.0


def grade_offset(offset_ms):
    """The grade of an offset (audio minus video). The bounds belong to the better grade."""
    offset = _number(offset_ms, 'offset_ms', -MAX_OFFSET_MS, MAX_OFFSET_MS)
    if IDEAL_RANGE_MS[0] <= offset <= IDEAL_RANGE_MS[1]:
        return 'IDEAL_TIGHT'
    if ACCEPTABLE_RANGE_MS[0] <= offset <= ACCEPTABLE_RANGE_MS[1]:
        return 'ACCEPTABLE'
    return 'OUT_OF_SYNC_AUDIO_EARLY' if offset < 0 else 'OUT_OF_SYNC_AUDIO_LATE'


def recommend_delay(offset_ms):
    """(recommended_dsp_delay_ms, remaining_tv_audio_delay_ms) for an offset."""
    needed = max(0.0, -_number(offset_ms, 'offset_ms', -MAX_OFFSET_MS, MAX_OFFSET_MS)) + 0.0
    return min(needed, MAX_DSP_DELAY_MS), max(0.0, needed - MAX_DSP_DELAY_MS)


def _reductions(setup, fir_ms):
    """The ways to save latency that do save some."""
    options = []

    def add(action, before, after, saves, text):
        if round(saves, 6) > 0:
            options.append({'action': action, 'from': before, 'to': after, 'saves_ms': round(saves, 6),
                            'text': f'{text} saves {saves:.2f} ms'})

    add('minimum_phase_fir', 'linear_phase', 'minimum_phase', fir_ms,
        'Change the linear-phase FIR to minimum-phase:')
    old, rate = setup['chunksize'], setup['sample_rate_hz']
    new = next((size for size in CHUNK_TARGETS if size < old), None)
    if new:
        add('reduce_chunksize', old, new, 2.0 * (old - new) / rate * 1000.0, f'Reduce chunksize from {old} to {new}:')
    if setup['source_transport'] in WIRELESS:
        for wired in WIRED_TARGETS:
            add('wired_transport', setup['source_transport'], wired,
                setup['source_transport_ms'] - TRANSPORT_MS[wired],
                f"Change the source from {setup['source_transport']} to {wired}:")
    return options


def _flags(setup, grade, offset, recommended, fir_ms):
    return [flag for flag, is_set in (
        ('AV_SYNC_IDEAL_TIGHT', grade == 'IDEAL_TIGHT'),
        ('AV_SYNC_ACCEPTABLE', grade == 'ACCEPTABLE'),
        ('OUT_OF_SYNC_AUDIO_EARLY', grade == 'OUT_OF_SYNC_AUDIO_EARLY'),
        ('OUT_OF_SYNC_AUDIO_LATE', grade == 'OUT_OF_SYNC_AUDIO_LATE'),
        ('DSP_SYNC_DELAY_APPLIED', recommended > 0),
        ('DSP_DELAY_CAPPED_AT_20MS', -offset > MAX_DSP_DELAY_MS),
        ('LINEAR_PHASE_FIR_LATENCY_WARN', round(fir_ms, 9) >= FIR_WARN_MS),
        ('WIRELESS_TRANSPORT_LATENCY_WARN', setup['source_transport'] in SLOW_WIRELESS)) if is_set]


def _notes(setup, offset, recommended, remaining, applied):
    notes = []
    if applied != recommended:
        notes.append(f'The requested DSP delay of {applied:.2f} ms is used, not the recommended {recommended:.2f} ms.')
        if offset + applied < 0:
            notes.append(f'With it, the TV audio delay to set is {-(offset + applied):.2f} ms.')
        elif offset + applied > IDEAL_RANGE_MS[1]:
            notes.append('With it, the sound is late: a delay cannot help here.')
    elif remaining > 0:
        notes.append(f'Set the remaining {remaining:.2f} ms as the audio delay of the TV or source.')
    if offset > IDEAL_RANGE_MS[1]:
        notes.append('The sound is late. Set any audio delay of the TV to 0 and save latency instead.')
    if setup['fir_mode'] == 'linear_phase' and setup['fir_taps'] > 0:
        notes.append('The CamillaDSP YAML does not contain the FIR filter; it only accounts for its latency.')
    return notes


def analyze(preset=None, **values):
    """The latency of picture and sound, the grade and the remedy as plain JSON types. Fields: see DEFAULTS."""
    setup = _setup(preset, values)
    video = {'tv_display_lag_ms': setup['tv_display_lag_ms'], 'hdmi_switch_lag_ms': setup['hdmi_switch_lag_ms']}
    fir_ms = fir_latency_ms(setup['fir_mode'], setup['fir_taps'], setup['sample_rate_hz'])
    audio = {
        'source_transport_ms': setup['source_transport_ms'],
        'alsa_capture_buf_ms': setup['alsa_capture_buf_ms'],
        'camilladsp_pipeline_ms': camilladsp_pipeline_ms(setup['chunksize'], setup['sample_rate_hz']),
        'fir_latency_ms': fir_ms,
        'dac_output_buf_ms': setup['dac_output_buf_ms'],
        'acoustic_tof_ms': acoustic_tof_ms(setup['listener_distance_m'])}
    total_video, total_audio = math.fsum(video.values()), math.fsum(audio.values())
    offset = round(total_audio - total_video, 9) + 0.0
    grade = grade_offset(offset)
    recommended, remaining = recommend_delay(offset)
    requested = setup['requested_dsp_delay_ms']
    applied = recommended if requested is None else requested
    resulting = round(offset + applied, 9) + 0.0

    def tidy(value):
        return round(value, 6) + 0.0

    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'av_lipsync_delay', 'ok': True, 'applied': False,
        'preset': preset, 'inputs': setup,
        'video_path': {**{name: tidy(value) for name, value in video.items()}, 'total_video_ms': tidy(total_video)},
        'audio_path': {**{name: tidy(value) for name, value in audio.items()}, 'total_audio_ms': tidy(total_audio)},
        'audio_minus_video_ms': tidy(offset), 'grade': grade,
        'recommended_dsp_delay_ms': tidy(recommended), 'remaining_tv_audio_delay_ms': tidy(remaining),
        'applied_dsp_delay_ms': tidy(applied), 'resulting_offset_ms': tidy(resulting),
        'resulting_grade': grade_offset(resulting),
        'latency_reductions': _reductions(setup, fir_ms) if offset > IDEAL_RANGE_MS[1] else [],
        'flags': _flags(setup, grade, offset, recommended, fir_ms),
        'notes': _notes(setup, offset, recommended, remaining, applied)}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def render_camilladsp_yaml(delay_ms, limiter_db=-1.0, sample_rate_hz=48000, chunksize=1024):
    """A stereo configuration with a Delay and a Limiter. The text is read back and checked before it is returned."""
    delay = round(_number(delay_ms, 'delay_ms', 0, MAX_DSP_DELAY_MS), 6)
    limit = round(_number(limiter_db, 'limiter_db', *LIMITER_RANGE_DB), 6)
    _whole(sample_rate_hz, 'sample_rate_hz', 1)
    _whole(chunksize, 'chunksize', 1)

    def decimal(value):                                 # never with an exponent
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text

    text = f"""\
devices:
  samplerate: {sample_rate_hz}
  chunksize: {chunksize}
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:0"
    format: S32_LE
filters:
  lipsync_delay:
    type: Delay
    parameters:
      delay: {decimal(delay)}
      unit: ms
      subsample: false
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: {decimal(limit)}
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [lipsync_delay, output_limiter]
"""
    config = parse_yaml(text)
    filters = config['filters']
    if (filters['lipsync_delay']['parameters']['delay'] != delay
            or filters['output_limiter']['parameters']['clip_limit'] != limit):
        raise AvLipsyncDelayError('camilladsp: the YAML does not say what was asked for')
    report = lint_dsp_config(config)
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise AvLipsyncDelayError('camilladsp: the configuration does not pass the DSP linter')
    return text


def emit_camilladsp_yaml(preset=None, **values):
    """The YAML with the applied delay of ``analyze``."""
    return _yaml_of(analyze(preset, **values))


def _yaml_of(report):
    setup = report['inputs']
    return render_camilladsp_yaml(report['applied_dsp_delay_ms'], setup['limiter_db'], setup['sample_rate_hz'],
                                  setup['chunksize'])


# ---- Command line --------------------------------------------------------------------------------
def list_presets():
    return [{'name': name, 'safe': name in SAFE_PRESETS, 'values': dict(values)} for name, values in PRESETS.items()]


def _text(report):
    lines = [f"A/V lip-sync: {report['preset'] or 'custom'}"]
    for title, part, total in (('Video', 'video_path', 'total_video_ms'), ('Audio', 'audio_path', 'total_audio_ms')):
        lines.append(f'{title} path:')
        lines += [f"  {'total' if name == total else name:<24}{value:9.2f} ms"
                  for name, value in report[part].items()]
    offset = report['audio_minus_video_ms']
    side = 'audio lags video' if offset > 0 else 'audio leads video' if offset < 0 else 'in sync'
    lines += [f'Offset: {offset:+.2f} ms ({side})', f"Grade: {report['grade']}",
              f"DSP delay: {report['applied_dsp_delay_ms']:.2f} ms"
              f" (recommended {report['recommended_dsp_delay_ms']:.2f} ms)",
              f"Remaining TV audio delay: {report['remaining_tv_audio_delay_ms']:.2f} ms",
              f"Offset after the DSP delay: {report['resulting_offset_ms']:+.2f} ms ({report['resulting_grade']})",
              f"Flags: {', '.join(report['flags'])}"]
    if report['latency_reductions']:
        lines += ['Ways to save latency:', *(f"  - {option['text']}" for option in report['latency_reductions'])]
    return '\n'.join([*lines, *(f'Note: {note}' for note in report['notes'])])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.av_lipsync_delay_engine', allow_abbrev=False,
        description='Work out A/V lip-sync and a safe CamillaDSP delay. Read-only.',
        epilog='A value given with a preset replaces that of the preset. '
               'Exit status: 0 report made, whatever its grade; 2 refused input or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print the CamillaDSP configuration; with --json, add it to the report')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    for field, default in DEFAULTS.items():
        options = {'metavar': 'VALUE', 'type': int if field in WHOLE else float}
        if field in ('source_transport', 'fir_mode'):
            options = {'metavar': 'NAME'}
        text = {'source_transport': ', '.join(TRANSPORT_MS), 'fir_mode': ', '.join(FIR_MODES)}.get(field, '')
        given = '' if default is None else f'default {default}'
        parser.add_argument('--' + field.replace('_', '-'), default=argparse.SUPPRESS,
                            help='; '.join(filter(None, (text, given))) or None, **options)
    return parser


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def main(argv=None):
    """Run the command. 0 is a report of any grade, 2 a refusal."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        print(_dump(list_presets()) if options.json else '\n'.join(
            name + ('' if name in SAFE_PRESETS else '  (refused, exit 2)') for name in PRESETS))
        return 0
    values = {field: getattr(options, field) for field in DEFAULTS if hasattr(options, field)}
    try:
        report = analyze(options.preset, **values)
        if options.emit_yaml:
            report['camilladsp_yaml'] = _yaml_of(report)
    except AvLipsyncDelayError as error:
        if options.json:
            print(_dump({'schema_version': SCHEMA_VERSION, 'ok': False, 'error': str(error)}))
        print(f'error: {error}', file=sys.stderr)
        return 2
    if options.json:
        print(_dump(report))
    elif options.emit_yaml:
        print(report['camilladsp_yaml'], end='')
    else:
        print(_text(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
