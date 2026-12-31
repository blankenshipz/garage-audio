#!/usr/bin/env python3
"""Latency Chain Audit: Bluetooth, AirPlay or a wire, and what CamillaDSP adds, for a garage TV, music or live playing.

Read-only and standard library only: no network, no file writes, nothing is played and nothing is applied. Every delay,
limit, codec figure and verdict comes from garage_audio.latency_codec_advisor. This script picks the inputs, lays out
the result, and compares the audit of the whole plan with direct calls of the single functions.

  python3 examples/latency-codec/audit_latency_chain.py
  python3 examples/latency-codec/audit_latency_chain.py --list-presets
  python3 examples/latency-codec/audit_latency_chain.py --preset sbc-tv-huge-chunks --transport wired_pcm \\
      --codec pcm_48k_24 --sample-rate 48000 --chunksize 256
  python3 examples/latency-codec/audit_latency_chain.py --preset dj-cue-linear-phase-fir --fir-taps 0 --json
  python3 examples/latency-codec/audit_latency_chain.py --display-video-latency-ms 80 --tolerance-ms 10

The presets are ILLUSTRATIVE EXAMPLE VALUES and not measurements. Replace them with your own by the options:

  tv-spdif-usb-dac (default)   PASS  TV with optical S/PDIF into a wired USB chain, lined up with the picture
  projector-usb-cinema-fir     WARN  slow projector, wired, with a long FIR filter
  aptx-ll-projector            WARN  aptX Low Latency to a projector
  aptx-measured-gaming         WARN  aptX HD (not Low Latency) for gaming, with a measured link delay
  aac-tablet-video             FAIL  Bluetooth AAC next to a picture that does not wait for it
  sbc-tv-huge-chunks           FAIL  Bluetooth SBC and a large CamillaDSP buffer on a TV
  airplay2-bench-music         PASS  music over realtime AirPlay 2
  airplay-2s-buffer-music      WARN  music with a buffer of 2 s, as AirPlay 1 and buffered AirPlay 2 have
  ldac330-bench-music          PASS  LDAC at 330 kbps in a moderate radio band
  ldac990-congested-garage     FAIL  LDAC at 990 kbps in a congested radio band
  dj-cue-iir-low-chunk         PASS  DJ cueing with IIR filters only and small chunks
  guitar-iir-relaxed-buffers   WARN  guitar with IIR filters only and somewhat larger buffers
  dj-cue-linear-phase-fir      FAIL  the DJ cueing chain with a linear-phase FIR filter

Good to know:

* Bluetooth AAC and SBC take longer than the largest delay for tv_video by their nominal value alone, so they are
  always a FAIL there. The advisor has no nominal delay for aptX without Low Latency. Give wired_pcm as the transport
  and the measured delay of the link as --extra-buffer-ms, as aptx-measured-gaming does.
* The lip-sync is checked only with a picture delay, from the preset or from --display-video-latency-ms. The latency
  limits of tv_video do not know that delay, so a slow picture does not relax them.
* --transport and --codec do not change each other. A note says when they do not fit together.
* --fir-taps is for a linear-phase filter. IIR filters have 0 taps.
* The recommended delay is advice, and not part of the total.

Exit status: 0 for PASS or WARN, and for --list-presets and --help; 1 for FAIL; 2 for invalid input, with one line
"error: ..." on stderr.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import latency_codec_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
RANKING = ('pass', 'warn', 'fail')
SECTIONS = ('latency', 'codec', 'lip_sync')
DEFAULT_PRESET = 'tv-spdif-usb-dac'
PLANNING_NOTE = ('These are planning figures from nominal and stated values, not measurements. Real devices differ, '
                 'Bluetooth ones by 100 ms and more.')

DJ_CUE = {'transport': 'wired_pcm', 'codec': 'pcm_48k_24', 'use_case': 'live_monitor', 'sample_rate': 48000,
          'alsa_period_frames': 32, 'alsa_periods': 3, 'chunksize': 64, 'fir_taps': 0, 'dac_group_delay_ms': 0.6,
          'listener_distance_m': 0.6, 'rf_environment': 'moderate'}
# Preset: what it is, and its values by the name of the option.
PRESETS = {
    'tv-spdif-usb-dac': (
        'Garage TV with optical S/PDIF into a wired USB chain, small chunks and a short FIR filter',
        {'transport': 'wired_pcm', 'codec': 'pcm_48k_24', 'use_case': 'tv_video', 'sample_rate': 48000,
         'alsa_period_frames': 128, 'alsa_periods': 4, 'chunksize': 128, 'fir_taps': 1025, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 2.5, 'rf_environment': 'moderate', 'display_video_latency_ms': 50.0}),
    'projector-usb-cinema-fir': (
        'Slow projector in cinema mode, wired USB DAC and a long linear-phase FIR filter',
        {'transport': 'wired_pcm', 'codec': 'pcm_48k_24', 'use_case': 'tv_video', 'sample_rate': 48000,
         'alsa_period_frames': 256, 'alsa_periods': 4, 'chunksize': 256, 'fir_taps': 4097, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 4.5, 'rf_environment': 'moderate', 'display_video_latency_ms': 110.0}),
    'aptx-ll-projector': (
        'Projector with the sound over Bluetooth aptX Low Latency, small chunks and no FIR filter',
        {'transport': 'bt_aptx_ll', 'codec': 'bt_aptx_ll', 'use_case': 'tv_video', 'sample_rate': 48000,
         'alsa_period_frames': 128, 'alsa_periods': 4, 'chunksize': 128, 'fir_taps': 0, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 3.5, 'rf_environment': 'moderate', 'display_video_latency_ms': 75.0}),
    'aptx-measured-gaming': (
        'Gaming on a quick TV over aptX HD (not Low Latency); 75 ms stand for a measured link delay',
        {'transport': 'wired_pcm', 'codec': 'bt_aptx_hd', 'use_case': 'tv_video', 'sample_rate': 48000,
         'alsa_period_frames': 128, 'alsa_periods': 3, 'chunksize': 128, 'fir_taps': 0, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 2.0, 'extra_buffer_ms': 75.0, 'rf_environment': 'moderate',
         'display_video_latency_ms': 22.0}),
    'aac-tablet-video': (
        'Video on a tablet that does not delay its picture, with the sound over Bluetooth AAC',
        {'transport': 'bt_aac', 'codec': 'bt_aac', 'use_case': 'tv_video', 'sample_rate': 44100,
         'alsa_period_frames': 256, 'alsa_periods': 2, 'chunksize': 256, 'fir_taps': 0, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 1.5, 'rf_environment': 'moderate', 'display_video_latency_ms': 30.0}),
    'sbc-tv-huge-chunks': (
        'Garage TV with the sound over Bluetooth SBC and a large CamillaDSP buffer',
        {'transport': 'bt_sbc', 'codec': 'bt_sbc', 'use_case': 'tv_video', 'sample_rate': 44100,
         'alsa_period_frames': 1024, 'alsa_periods': 4, 'chunksize': 4096, 'fir_taps': 0, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 3.5, 'rf_environment': 'moderate', 'display_video_latency_ms': 70.0}),
    'airplay2-bench-music': (
        'Music at the workbench over realtime AirPlay 2, with the pipeline at 44.1 kHz',
        {'transport': 'airplay2', 'codec': 'alac_airplay', 'use_case': 'music', 'sample_rate': 44100,
         'alsa_period_frames': 1024, 'alsa_periods': 3, 'chunksize': 1024, 'fir_taps': 2049, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 4.0, 'rf_environment': 'moderate'}),
    'airplay-2s-buffer-music': (
        'Music with a buffer of 2 s, as AirPlay 1 and buffered AirPlay 2 have: fine to hear, slow to control',
        {'transport': 'airplay2_buffered', 'codec': 'alac_airplay', 'use_case': 'music', 'sample_rate': 44100,
         'alsa_period_frames': 1024, 'alsa_periods': 3, 'chunksize': 1024, 'fir_taps': 0, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 4.0, 'rf_environment': 'moderate'}),
    'ldac330-bench-music': (
        'Music from a phone over Bluetooth LDAC at 330 kbps in a moderate radio band',
        {'transport': 'bt_ldac', 'codec': 'bt_ldac_330', 'use_case': 'music', 'sample_rate': 48000,
         'alsa_period_frames': 1024, 'alsa_periods': 3, 'chunksize': 1024, 'fir_taps': 0, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 3.5, 'rf_environment': 'moderate'}),
    'ldac990-congested-garage': (
        'Music from a phone over Bluetooth LDAC at 990 kbps in a congested radio band',
        {'transport': 'bt_ldac', 'codec': 'bt_ldac_990', 'use_case': 'music', 'sample_rate': 96000,
         'alsa_period_frames': 2048, 'alsa_periods': 3, 'chunksize': 2048, 'fir_taps': 0, 'dac_group_delay_ms': 0.7,
         'listener_distance_m': 3.5, 'rf_environment': 'congested'}),
    'dj-cue-iir-low-chunk': (
        'DJ cueing or a live instrument on a near speaker, wired, with small chunks and IIR filters only', DJ_CUE),
    'guitar-iir-relaxed-buffers': (
        'Guitar through a wired interface with IIR filters only and somewhat larger buffers',
        {**DJ_CUE, 'alsa_period_frames': 128, 'alsa_periods': 2, 'chunksize': 128, 'listener_distance_m': 1.0}),
    'dj-cue-linear-phase-fir': (
        'The DJ cueing or live instrument chain with a linear-phase FIR convolution', {**DJ_CUE, 'fir_taps': 8191}),
}

# The codecs that a transport can carry, by the start of their names. Anything without Bluetooth can come by wire.
CARRIES = {'spotify_connect': 'spotify_', 'airplay2': ('alac_', 'aac_'), 'airplay2_buffered': ('alac_', 'aac_'),
           'bt_aptx_ll': 'bt_aptx_ll', 'bt_aac': 'bt_aac', 'bt_sbc': 'bt_sbc', 'bt_ldac': 'bt_ldac'}


# ---- options -------------------------------------------------------------------------------------
def finite(text):
    """A finite number. The advisor checks the range."""
    try:
        value = math.nan if '_' in text else float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
    return value


def whole(text):
    """A whole number in plain digits. The advisor checks the range."""
    if not re.fullmatch(r'[+-]?[0-9]{1,30}', text):
        raise argparse.ArgumentTypeError(f'must be a whole number, not {text[:40]!r}')
    return int(text)


def pick(names):
    return {'choices': tuple(names)}


NUMBER, COUNT = {'type': finite, 'metavar': 'N'}, {'type': whole, 'metavar': 'N'}

# Option: (its fields in the specs of the advisor as (section, field), arguments for argparse, help).
OPTIONS = {
    'transport': ([('latency', 'transport')], pick(advisor.TRANSPORTS), 'how the sound arrives'),
    'codec': ([('codec', 'codec')], pick(advisor.CODECS), 'codec of the source or of the link'),
    'use_case': ([('latency', 'use_case')], pick(advisor.USE_CASES), 'decides the latency limits'),
    'sample_rate': ([('latency', 'sample_rate_hz'), ('codec', 'pipeline_sample_rate_hz')], COUNT,
                    'rate of the pipeline in Hz, for the buffers and for the resampling'),
    'alsa_period_frames': ([('latency', 'alsa_period_frames')], COUNT, 'frames in one ALSA period'),
    'alsa_periods': ([('latency', 'alsa_periods')], COUNT, 'ALSA periods in the buffer'),
    'chunksize': ([('latency', 'dsp_chunksize')], COUNT, 'CamillaDSP chunksize in frames'),
    'fir_taps': ([('latency', 'fir_taps')], COUNT, 'taps of a linear-phase FIR filter; 0 for IIR filters only'),
    'dac_group_delay_ms': ([('latency', 'dac_group_delay_ms')], NUMBER, 'group delay of the DAC'),
    'listener_distance_m': ([('latency', 'listener_distance_m')], NUMBER, 'distance from the speaker to the ear'),
    'extra_buffer_ms': ([('latency', 'extra_buffer_ms')], NUMBER, 'any other delay, such as a measured link delay'),
    'rf_environment': ([('codec', 'rf_environment')], pick(advisor.RF_ENVIRONMENTS),
                       'how busy the radio band is; judged for Bluetooth codecs only'),
    'display_video_latency_ms': ([('lip_sync', 'tv_video_delay_ms')], NUMBER,
                                 'delay of the picture; turns the lip-sync check on'),
    'tolerance_ms': ([('lip_sync', 'tolerance_ms')], NUMBER,
                     f'lip-sync tolerance (default: {advisor.DEFAULT_TOLERANCE_MS:g}); needs a picture delay')}


class InputError(ValueError):
    """Options that do not go together."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def flag(name):
    return '--' + name.replace('_', '-')


def build_parser():
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset NAME] [options] [--json] | --list-presets [--json]    (see --help)',
                    epilog=f'{PLANNING_NOTE} Read-only: nothing is played, written or applied. Exit status: 0 PASS or '
                           'WARN, 1 FAIL, 2 invalid input.')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f"the chain to start from (default: {DEFAULT_PRESET}); one of {', '.join(PRESETS)}")
    start.add_argument('--list-presets', action='store_true', help='list the presets with their overall status')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of text')
    group = parser.add_argument_group('values that replace those of the preset')
    for name, (_, arguments, text) in OPTIONS.items():
        # Without a default, only the options that were given are in the result.
        group.add_argument(flag(name), default=argparse.SUPPRESS, help=text, **arguments)
    return parser


def in_options(message):
    """The message of the advisor with the options instead of its field names."""
    names = {field: flag(name) for name, (fields, _, _) in OPTIONS.items() for _, field in fields}
    return re.sub(r'\bspec\.(\w+)', lambda found: names.get(found[1], found[1]), message)


# ---- judgement -----------------------------------------------------------------------------------
def make_specs(values):
    """{section: spec for the advisor}; lip_sync is None without a picture delay, and still lacks the audio chain."""
    specs = {section: {} for section in SECTIONS}
    for name, value in values.items():
        for section, field in OPTIONS[name][0]:
            specs[section][field] = value
    if 'display_video_latency_ms' not in values:
        if 'tolerance_ms' in values:
            raise InputError('--tolerance-ms: needs a picture delay; give --display-video-latency-ms too')
        specs['lip_sync'] = None
    return specs


def judge_sections(specs):
    """{section: report} by the single functions. Completes the lip-sync spec with the total of the latency.

    A value that the advisor refuses raises its error. Only a chain that is too long for the lip-sync plan does not:
    that is a result and not a wrong option, so the section has no report then, and the audit fails it.
    """
    reports = {'latency': advisor.budget_chain_latency(specs['latency']),
               'codec': advisor.evaluate_codec_quality(specs['codec']), 'lip_sync': None}
    if specs['lip_sync'] is not None:
        total, longest = reports['latency']['total_ms'], advisor.LIP_SYNC_LIMITS['audio_chain_ms'][1]
        specs['lip_sync']['audio_chain_ms'] = total
        if total <= longest:
            reports['lip_sync'] = advisor.plan_av_lip_sync_delay(specs['lip_sync'])
        else:                               # still refuses a wrong picture delay or tolerance
            advisor.plan_av_lip_sync_delay({**specs['lip_sync'], 'audio_chain_ms': longest})
    return reports


def worst(statuses):
    """The worst status. An unknown one, or none at all, is a fail."""
    statuses = list(statuses)
    if not statuses or any(status not in RANKING for status in statuses):
        return 'fail'
    return max(statuses, key=RANKING.index)


def cross_check(specs, direct, audit):
    """[{'name', 'agrees'}]: the audit against the single functions and the constants of the advisor."""
    latency, audited = direct['latency'], audit['sections']
    agreements = {f'{section}_report': audited.get(section) == direct[section] for section in SECTIONS}
    agreements['transport_delay'] = (
        latency['stages']['transport'] == advisor.TRANSPORT_LATENCY_MS[specs['latency']['transport']])
    agreements['use_case_limits'] = (
        tuple(latency['thresholds'].values()) == advisor.USE_CASE_LIMITS_MS[latency['use_case']])
    agreements['codec_bitrate'] = direct['codec']['bitrate_kbps'] == advisor.CODECS[specs['codec']['codec']][0]
    # A lip-sync plan without a report was refused, which the audit has to call a fail.
    judged = [direct[section]['status'] if direct[section] else 'fail' for section in SECTIONS if specs[section]]
    agreements['verdict'] = audit['status'] == worst(judged)
    return [{'name': name, 'agrees': agrees} for name, agrees in agreements.items()]


def notes_on(specs):
    """Remarks on a transport and a codec that do not fit together. They do not change the status."""
    transport, codec = specs['latency']['transport'], specs['codec']['codec']
    if transport == 'wired_pcm' and codec.startswith('bt_'):
        return [f'The codec {codec} is a Bluetooth one, but the transport wired_pcm counts no delay for a link. That '
                'is right only if --extra-buffer-ms holds the measured delay of the link.']
    fits = codec.startswith(CARRIES[transport]) if transport in CARRIES else not codec.startswith('bt_')
    return [] if fits else [f'The transport {transport} does not carry the codec {codec}. Give both --transport and '
                            '--codec.']


def audit_chain(preset, overrides):
    """The whole report, ready for JSON. A refused value raises InputError or a LatencyCodecAdvisorError."""
    description, values = PRESETS[preset]
    specs = make_specs({**values, **overrides})
    direct = judge_sections(specs)
    audit = advisor.audit_latency_codec_plan({section: spec for section, spec in specs.items() if spec})
    checks = cross_check(specs, direct, audit)
    agree = all(check['agrees'] for check in checks)
    overall = worst([audit['status'], 'pass' if agree else 'fail']).upper()
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, 'description': description, 'applied': False,
            'live_sound_changed': False, 'overall_status': overall, 'exit_code': 1 if overall == 'FAIL' else 0,
            'overrides': overrides, 'specs': specs,
            'section_status': {check['name']: check['status'].upper() for check in audit['checks']
                               if check['name'] in SECTIONS},
            'sections': direct, 'audit': audit, 'cross_checks': checks, 'cross_checks_agree': agree,
            'notes': [PLANNING_NOTE, *notes_on(specs)], 'recommendations': audit['recommendations'],
            'safety_note': advisor.SAFETY_NOTE}


# ---- text ----------------------------------------------------------------------------------------
STAGES = {'transport': 'Transport', 'alsa_buffer': 'ALSA buffer', 'camilladsp': 'CamillaDSP chunks',
          'fir': 'FIR filter', 'dac_group_delay': 'DAC group delay', 'acoustic_flight': 'Air to the ear',
          'extra_buffer': 'Extra buffer'}
DIRECTIONS = {'audio_early': 'the audio is early', 'audio_late': 'the audio is late', 'aligned': 'aligned'}


def exact(value):
    """A number with all of its decimals: 45.000001 must not read as 45."""
    return f'{value:.6f}'.rstrip('0').rstrip('.') if isinstance(value, float) else str(value)


def table(rows):
    return [f'  {label:<22}{text}' for label, text in rows]


def checks_of(report):
    return [f"  [{check['status'].upper()}] {check['name']}: {check['message']}" for check in report['checks']]


def input_lines(result):
    rows = []
    for name, (fields, _, _) in OPTIONS.items():
        section, field = fields[0]
        # The inputs of a report also have the defaults of the advisor.
        report, spec = result['sections'][section], result['specs'][section]
        inputs = report['inputs'] if report else spec or {}
        if field in inputs:
            rows.append((flag(name), exact(inputs[field]) + ('  (given)' if name in result['overrides'] else '')))
    return [f'  {label:<28}{text}' for label, text in rows]


def latency_lines(report):
    limits = report['thresholds']
    return [*table([(STAGES.get(stage, stage), f'{delay:>12.3f} ms') for stage, delay in report['stages'].items()]),
            '  ' + '-' * 37, *table([
                ('Total', f"{report['total_ms']:>12.3f} ms"),
                ('Limits', f"{report['use_case']}: PASS up to {limits['pass_ms']:g} ms, WARN up to "
                           f"{limits['warn_ms']:g} ms, else FAIL")]), *checks_of(report)]


def codec_lines(report):
    return [*table([
        ('Codec', f"{report['codec']}, {'lossless' if report['lossless'] else 'lossy'}, quality tier "
                  f"{report['quality_tier']}"),
        ('Bitrate', f"{report['bitrate_kbps']} kbps (nominal)"),
        ('Source rate', f"{report['source_sample_rate_hz']} Hz, "
                        f"{'resampled' if report['resampling_required'] else 'not resampled'}"),
        ('Radio risk', report['rf_risk'])]), *checks_of(report)]


def lip_sync_lines(report, spec):
    if spec is None:
        return ['  Not checked: no picture delay. Give --display-video-latency-ms to check it.']
    if report is None:
        return [f"  Not planned: the audio chain takes {exact(spec['audio_chain_ms'])} ms, and the advisor plans up to "
                f"{advisor.LIP_SYNC_LIMITS['audio_chain_ms'][1]:g} ms."]
    inputs = report['inputs']
    return [*table([
        ('Picture delay', f"{exact(inputs['tv_video_delay_ms'])} ms"),
        ('Audio chain', f"{exact(inputs['audio_chain_ms'])} ms"),
        ('Offset', f"{exact(report['offset_ms'])} ms, {DIRECTIONS.get(report['direction'], report['direction'])}"),
        ('Recommended delay', f"{exact(report['recommended_dsp_delay_ms'])} ms in the DSP"),
        ('Offset after that', f"{exact(report['residual_offset_ms'])} ms"),
        ('ITU-R BT.1359', f"{report['bt1359_status']} (without the recommended delay)")]), *checks_of(report)]


def as_text(result):
    sections, status = result['sections'], result['section_status']
    lines = [f"Latency Chain Audit: {result['preset']}", f"{result['description']} (illustrative example values)", '',
             'Inputs', *input_lines(result),
             '', f"Latency: {status.get('latency')}", *latency_lines(sections['latency']),
             '', f"Codec: {status.get('codec')}", *codec_lines(sections['codec']),
             '', f"Lip-sync: {status.get('lip_sync')}",
             *lip_sync_lines(sections['lip_sync'], result['specs']['lip_sync'])]
    differing = [check['name'] for check in result['cross_checks'] if not check['agrees']]
    lines += ['', 'Cross-checks: ' + (f"FAIL, the advisor disagrees with itself on {', '.join(differing)}" if differing
                                      else 'PASS, the audit and the single functions of the advisor agree')]
    for title, texts in (('Notes', result['notes']), ('Recommendations', result['recommendations'])):
        if texts:
            lines += ['', title, *(f'  - {text}' for text in texts)]
    return '\n'.join([*lines, '', f"Safety note: {result['safety_note']}", f"Overall: {result['overall_status']}"])


def as_json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(json_wanted):
    presets = [{'preset': name, 'overall_status': audit_chain(name, {})['overall_status'], 'description': description,
                'default': name == DEFAULT_PRESET} for name, (description, _) in PRESETS.items()]
    if json_wanted:
        return as_json({'schema_version': SCHEMA_VERSION, 'note': f'Illustrative example values. {PLANNING_NOTE}',
                        'presets': presets})
    return '\n'.join([*(f"{item['preset']:<28}{item['overall_status']:<6}{item['description']}"
                        f"{' (default)' if item['default'] else ''}" for item in presets),
                      f'Illustrative example values. {PLANNING_NOTE}'])


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, listing, json_wanted = (overrides.pop(name) for name in ('preset', 'list_presets', 'json'))
    if listing:
        if overrides:
            parser.error(f'{flag(next(iter(overrides)))}: does not apply to --list-presets')
        print(list_presets(json_wanted))
        return 0
    try:
        result = audit_chain(preset or DEFAULT_PRESET, overrides)
    except InputError as error:
        parser.error(str(error))            # exits with 2
    except advisor.LatencyCodecAdvisorError as error:
        parser.error(in_options(error.message))
    print(as_json(result) if json_wanted else as_text(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
