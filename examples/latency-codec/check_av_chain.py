#!/usr/bin/env python3
"""A/V Chain Checker: latency budget, codec quality and lip-sync of one audio chain.

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied. The verdicts are
those of garage_audio.latency_codec_advisor: its audit judges the whole plan, and every section is compared with a
direct call of its own function.

  python3 examples/latency-codec/check_av_chain.py --preset garage-tv-wired
  python3 examples/latency-codec/check_av_chain.py --preset projector-bluetooth-sbc --transport wired_pcm \\
      --codec pcm_48k_24 --json

Presets, which are examples and not your chain; replace their values with your own by the options:

* garage-tv-wired: PASS. A TV in cinema mode (85 ms of picture delay) with a wired input, a short FIR filter and small
  buffers. The sound is about 43 ms early, so the report gives the DSP delay that lines it up.
* projector-bluetooth-sbc: FAIL. A projector (60 ms) with the sound over Bluetooth SBC. The sound is more than 200 ms
  late, and no DSP delay can advance it.
* live-instrument-monitor: PASS. An instrument through a wired interface with very small buffers and a near speaker,
  below 10 ms. There is no picture.
* airplay-music-party: WARN. Music over realtime AirPlay 2 with a long FIR filter. The delay does not matter for music,
  but the 44.1 kHz source is resampled to 48 kHz. It is a PASS with --sample-rate 44100. There is no picture.

The lip-sync is judged only where a picture delay is known: from the preset, or from --display-video-latency-ms.
--sample-rate is the rate of the whole pipeline, for the buffers and for the resampling.

The latency limits of tv_video do not know the picture delay, so a slow chain fails them even if a slow picture hides
it. A chain above 10000 ms is more than the lip-sync plan takes, and fails there without an offset.
The recommended DSP delay is not part of the total. Adding it by --extra-buffer-ms shows the lip-sync after the
correction, but it counts against the latency limits too.

The worst section decides. A section without a picture delay is skipped and does not count.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid, missing or unfitting option.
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
STATUSES = ('PASS', 'WARN', 'FAIL')
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL', 'skipped': 'SKIPPED'}

LATENCY, CODEC, LIP_SYNC = SECTIONS = ('latency', 'codec', 'lip_sync')
TITLES = {LATENCY: 'Latency budget', CODEC: 'Codec quality', LIP_SYNC: 'Lip-sync'}
STAGE_TITLES = {
    'transport': 'Transport', 'alsa_buffer': 'ALSA buffer', 'camilladsp': 'CamillaDSP', 'fir': 'FIR filter',
    'dac_group_delay': 'DAC', 'acoustic_flight': 'Way through the air', 'extra_buffer': 'Extra buffer'}
DIRECTIONS = {'audio_early': 'the sound is early', 'audio_late': 'the sound is late', 'aligned': 'aligned'}

# Preset: what it is, and the spec of each section. The audio chain of the lip-sync comes from the latency.
PRESETS = {
    'garage-tv-wired': ('TV in cinema mode with a wired input, a short FIR filter and small buffers', {
        LATENCY: {'transport': 'wired_pcm', 'sample_rate_hz': 48000, 'alsa_period_frames': 256, 'alsa_periods': 3,
                  'dsp_chunksize': 256, 'fir_taps': 513, 'dac_group_delay_ms': 1.0, 'listener_distance_m': 3.0,
                  'extra_buffer_ms': 0.0, 'use_case': 'tv_video'},
        CODEC: {'codec': 'pcm_48k_24', 'pipeline_sample_rate_hz': 48000, 'rf_environment': 'moderate'},
        LIP_SYNC: {'tv_video_delay_ms': 85.0}}),
    'projector-bluetooth-sbc': ('Projector with the sound over Bluetooth SBC', {
        LATENCY: {'transport': 'bt_sbc', 'sample_rate_hz': 48000, 'alsa_period_frames': 512, 'alsa_periods': 3,
                  'dsp_chunksize': 512, 'fir_taps': 0, 'dac_group_delay_ms': 1.0, 'listener_distance_m': 4.0,
                  'extra_buffer_ms': 0.0, 'use_case': 'tv_video'},
        CODEC: {'codec': 'bt_sbc', 'pipeline_sample_rate_hz': 48000, 'rf_environment': 'moderate'},
        LIP_SYNC: {'tv_video_delay_ms': 60.0}}),
    'live-instrument-monitor': ('Instrument through a wired interface to a near speaker, with very small buffers', {
        LATENCY: {'transport': 'wired_pcm', 'sample_rate_hz': 48000, 'alsa_period_frames': 64, 'alsa_periods': 2,
                  'dsp_chunksize': 64, 'fir_taps': 0, 'dac_group_delay_ms': 0.5, 'listener_distance_m': 0.8,
                  'extra_buffer_ms': 0.0, 'use_case': 'live_monitor'},
        CODEC: {'codec': 'pcm_48k_24', 'pipeline_sample_rate_hz': 48000, 'rf_environment': 'clean'},
        LIP_SYNC: {}}),
    'airplay-music-party': ('Music over realtime AirPlay 2 with a long FIR filter, resampled to 48 kHz', {
        LATENCY: {'transport': 'airplay2', 'sample_rate_hz': 48000, 'alsa_period_frames': 1024, 'alsa_periods': 4,
                  'dsp_chunksize': 1024, 'fir_taps': 4097, 'dac_group_delay_ms': 1.0, 'listener_distance_m': 5.0,
                  'extra_buffer_ms': 0.0, 'use_case': 'music'},
        CODEC: {'codec': 'alac_airplay', 'pipeline_sample_rate_hz': 48000, 'rf_environment': 'moderate'},
        LIP_SYNC: {}})}


# ---- options -------------------------------------------------------------------------------------
def finite(text):
    """A finite number. The advisor checks the range."""
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
    return value


def whole(text):
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f'must be a whole number, not {text[:40]!r}') from None


NUMBER, COUNT = {'type': finite, 'metavar': 'N'}, {'type': whole, 'metavar': 'N'}

# Option: (field per section, arguments for argparse, help).
OPTIONS = {
    'transport': ({LATENCY: 'transport'}, {'choices': advisor.TRANSPORTS}, 'how the sound arrives'),
    'codec': ({CODEC: 'codec'}, {'choices': tuple(advisor.CODECS)}, 'codec of the source or link'),
    'use_case': ({LATENCY: 'use_case'}, {'choices': advisor.USE_CASES}, 'sets the latency limits'),
    'sample_rate': ({LATENCY: 'sample_rate_hz', CODEC: 'pipeline_sample_rate_hz'}, COUNT, 'of the pipeline, in Hz'),
    'alsa_period_frames': ({LATENCY: 'alsa_period_frames'}, COUNT, 'frames of one ALSA period'),
    'alsa_periods': ({LATENCY: 'alsa_periods'}, COUNT, 'number of ALSA periods'),
    'chunksize': ({LATENCY: 'dsp_chunksize'}, COUNT, 'chunk size of CamillaDSP'),
    'fir_taps': ({LATENCY: 'fir_taps'}, COUNT, 'taps of a linear-phase FIR filter; 0 for none'),
    'dac_group_delay_ms': ({LATENCY: 'dac_group_delay_ms'}, NUMBER, 'delay of the DAC'),
    'listener_distance_m': ({LATENCY: 'listener_distance_m'}, NUMBER, 'from the speaker to the listener'),
    'extra_buffer_ms': ({LATENCY: 'extra_buffer_ms'}, NUMBER, 'any other delay in the chain'),
    'display_video_latency_ms': ({LIP_SYNC: 'tv_video_delay_ms'}, NUMBER,
                                 'picture delay of the TV or projector; turns the lip-sync check on'),
    'tolerance_ms': ({LIP_SYNC: 'tolerance_ms'}, NUMBER, 'lip-sync tolerance (default: '
                                                         f'{advisor.DEFAULT_TOLERANCE_MS:g}); needs a picture delay'),
    'rf_environment': ({CODEC: 'rf_environment'}, {'choices': advisor.RF_ENVIRONMENTS},
                       'how busy the radio band is; judged for Bluetooth codecs')}


class InputError(ValueError):
    """An option that cannot be used here."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def flag(name):
    return '--' + name.replace('_', '-')


def build_parser():
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s (--preset PRESET [options] | --list-presets)    (see --help)',
                    epilog='Read-only: nothing is played, written or applied. Exit status: 0 PASS or WARN, 1 FAIL, '
                           '2 invalid, missing or unfitting option.')
    start = parser.add_mutually_exclusive_group(required=True)
    start.add_argument('--preset', choices=tuple(PRESETS), help='the chain to start from')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their verdicts')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--format', choices=('table', 'json'), default='table', help='output format (default: table)')
    output.add_argument('--json', dest='format', action='store_const', const='json', help='same as --format json')
    group = parser.add_argument_group('values that replace those of the preset')
    for name, (_, arguments, text) in OPTIONS.items():
        # Without a default, only the options that were given are in the result.
        group.add_argument(flag(name), default=argparse.SUPPRESS, help=text, **arguments)
    return parser


def build_specs(preset, overrides):
    """{section: spec} of a preset with the options that were given. The lip-sync is {} without a picture delay."""
    specs = {section: dict(spec) for section, spec in PRESETS[preset][1].items()}
    for name, value in overrides.items():
        for section, field in OPTIONS[name][0].items():
            specs[section][field] = value
    if specs[LIP_SYNC] and 'tv_video_delay_ms' not in specs[LIP_SYNC]:
        raise InputError(f'--tolerance-ms: the preset {preset} has no picture, so give --display-video-latency-ms too')
    return specs


def in_options(message):
    """The message of the advisor with the names of the options instead of those of its fields."""
    names = {field: flag(name) for name, option in OPTIONS.items() for field in option[0].values()}
    return re.sub(r'\bspec\.([a-z_]+)', lambda found: names.get(found[1], found[1]), message)


# ---- judgement -----------------------------------------------------------------------------------
def worst(statuses):
    """The worst status. Skipped sections do not count; nothing to judge, or an unknown status, is a FAIL."""
    statuses = [status for status in statuses if status != 'SKIPPED']
    if not statuses or any(status not in STATUSES for status in statuses):
        return 'FAIL'
    return max(statuses, key=STATUSES.index)


def judge_directly(specs):
    """{section: report} by the single functions, and the audio chain added to the lip-sync spec.

    A value that the advisor refuses raises its error here; the audit would only call it a failure.
    """
    latency = advisor.budget_chain_latency(specs[LATENCY])
    reports = {LATENCY: latency, CODEC: advisor.evaluate_codec_quality(specs[CODEC]), LIP_SYNC: None}
    if specs[LIP_SYNC]:
        total, most = latency['total_ms'], advisor.LIP_SYNC_LIMITS['audio_chain_ms'][1]
        # Judged at the limit, a chain above it still has its other values checked. The audit then refuses the section.
        report = advisor.plan_av_lip_sync_delay({**specs[LIP_SYNC], 'audio_chain_ms': min(total, most)})
        specs[LIP_SYNC]['audio_chain_ms'] = total
        reports[LIP_SYNC] = report if total <= most else None
    return reports


def notes_on(specs):
    """Remarks on values that do not fit together. They do not change the verdict."""
    transport, codec = specs[LATENCY]['transport'], specs[CODEC]['codec']
    if transport.startswith('bt_') != codec.startswith('bt_'):
        return [f'The transport {transport} and the codec {codec} do not belong together: only one of them is '
                'Bluetooth. Give both --transport and --codec.']
    return []


def check_chain(preset, overrides):
    """The whole report, ready for JSON."""
    specs = build_specs(preset, overrides)
    direct = judge_directly(specs)
    audit = advisor.audit_latency_codec_plan({name: spec for name, spec in specs.items() if spec})
    audited = {check['name']: check for check in audit['checks']}
    agrees = audit['sections'] == direct
    sections = {
        name: {'status': STATUS_OF.get(audited[name]['status'], 'FAIL'), 'message': audited[name]['message'],
               'inputs': direct[name]['inputs'] if direct[name] else specs[name] or None,
               'report': audit['sections'][name]} for name in SECTIONS}
    overall = worst([STATUS_OF.get(audit['status']), 'PASS' if agrees else 'FAIL',
                     *(section['status'] for section in sections.values())])
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, 'description': PRESETS[preset][0], 'applied': False,
            'live_sound_changed': False, 'overall_status': overall, 'exit_code': 1 if overall == 'FAIL' else 0,
            'overrides': overrides, 'audit_status': STATUS_OF.get(audit['status'], 'FAIL'), 'audit_agrees': agrees,
            'sections': sections, 'notes': notes_on(specs), 'recommendations': audit['recommendations'],
            'safety_note': audit['safety_note']}


# ---- table ---------------------------------------------------------------------------------------
def plain(value):
    """A number with all of its decimals: 10.000001 must not read as 10."""
    return f'{value:.6f}'.rstrip('0').rstrip('.') if isinstance(value, float) else str(value)


def input_rows(report):
    rows = []
    for name, (fields, _, _) in OPTIONS.items():
        section, field = next(iter(fields.items()))
        inputs = report['sections'][section]['inputs']
        if inputs and field in inputs:
            given = '   (given)' if name in report['overrides'] else ''
            rows.append((flag(name)[2:], plain(inputs[field]) + given))
    return rows


def figures(name, result):
    """[(label, text)] of the key figures of a section."""
    if name == LATENCY:
        limits = result['thresholds']
        return [*((STAGE_TITLES.get(stage, stage), f'{value:>10.3f} ms') for stage, value in result['stages'].items()),
                ('Total', f"{result['total_ms']:>10.3f} ms"),
                ('Limits', f"{result['use_case']}: PASS up to {limits['pass_ms']:g} ms, WARN up to "
                           f"{limits['warn_ms']:g} ms")]
    if name == CODEC:
        return [('Codec', f"{result['codec']}, {result['bitrate_kbps']} kbps, "
                          f"{'lossless' if result['lossless'] else 'lossy'}, quality {result['quality_tier']}"),
                ('Source sample rate', f"{result['source_sample_rate_hz']} Hz, "
                                       f"{'resampled' if result['resampling_required'] else 'not resampled'}"),
                ('Radio risk', result['rf_risk'])]
    return [('Picture delay', f"{plain(result['inputs']['tv_video_delay_ms'])} ms"),
            ('Audio chain', f"{plain(result['inputs']['audio_chain_ms'])} ms"),
            ('Offset', f"{plain(result['offset_ms'])} ms, {DIRECTIONS.get(result['direction'], result['direction'])}"),
            ('Recommended DSP delay', f"{plain(result['recommended_dsp_delay_ms'])} ms"),
            ('Left after that', f"{plain(result['residual_offset_ms'])} ms"),
            ('ITU-R BT.1359', f"{result['bt1359_status']} (before the DSP delay)")]


def rows_as_lines(rows):
    return [f'  {label + ":":<26}{text}' for label, text in rows]


def as_table(report):
    lines = [f"A/V Chain Check: {report['preset']}", report['description'], '', 'Inputs:',
             *rows_as_lines(input_rows(report))]
    for name, section in report['sections'].items():
        result = section['report']
        lines += ['', f"{TITLES[name]}: {section['status']}"]
        if result:
            lines += rows_as_lines(figures(name, result))
            lines += [f"  [{STATUS_OF.get(check['status'], 'FAIL')}] {check['name']}: {check['message']}"
                      for check in result['checks']]
        else:
            message = ('No picture delay is given. Use --display-video-latency-ms to check it.'
                       if section['status'] == 'SKIPPED' else
                       f"Not judged. The chain takes {plain(section['inputs']['audio_chain_ms'])} ms, and the lip-sync "
                       f"plan takes at most {advisor.LIP_SYNC_LIMITS['audio_chain_ms'][1]:g} ms.")
            lines.append(f"  [{section['status']}] {name}: {message}")
    if not report['audit_agrees']:
        lines += ['', '[FAIL] audit: The audit and the single functions of the advisor do not agree.']
    for title, texts in (('Notes', report['notes']), ('Recommendations', report['recommendations'])):
        if texts:
            lines += ['', f'{title}:', *(f'  - {text}' for text in texts)]
    return '\n'.join([*lines, '', f"Overall: {report['overall_status']}", f"Safety note: {report['safety_note']}"])


def list_presets(output):
    presets = [{'preset': name, 'description': description, 'overall_status': check_chain(name, {})['overall_status']}
               for name, (description, _) in PRESETS.items()]
    if output == 'json':
        return json.dumps({'schema_version': SCHEMA_VERSION, 'presets': presets}, indent=2, allow_nan=False)
    return '\n'.join(f"{item['preset']:<25}{item['overall_status']:<6}{item['description']}" for item in presets)


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, output, listing = (overrides.pop(name) for name in ('preset', 'format', 'list_presets'))
    if listing:
        if overrides:
            parser.error(f'{flag(next(iter(overrides)))}: does not apply to --list-presets')
        print(list_presets(output))
        return 0
    try:
        report = check_chain(preset, overrides)
    except InputError as error:
        parser.error(str(error))            # exits with 2
    except advisor.LatencyCodecAdvisorError as error:
        parser.error(in_options(error.message))
    print(json.dumps(report, indent=2, allow_nan=False) if output == 'json' else as_table(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
