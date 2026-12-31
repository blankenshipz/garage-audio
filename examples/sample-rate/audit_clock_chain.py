#!/usr/bin/env python3
"""Clock Chain Audit: sample rates, clocks, USB bandwidth and bit depth of a chain with CamillaDSP and a DAC.

Read-only and standard library only: no network, no audio device, no file writes, and nothing is applied. The verdict
is that of garage_audio.sample_rate_advisor.audit_sample_rate_chain. It judges stated values and measures nothing.

  python3 examples/sample-rate/audit_clock_chain.py
  python3 examples/sample-rate/audit_clock_chain.py --preset unsynced-dual-clock-fail --current-rate-adjust on
  python3 examples/sample-rate/audit_clock_chain.py --preset airplay-44k1-to-48k-resample --dac-rate 44100 --json
  python3 examples/sample-rate/audit_clock_chain.py --print-spec | python3 -m garage_audio.sample_rate_advisor

Presets, which are examples and not your system; replace their values with your own by the options:

* usb-dac-48k-clean (default): PASS. A streamer on the same computer plays 48 kHz into a 24-bit USB DAC at 48 kHz. One
  clock, no resampler.
* airplay-44k1-to-48k-resample: WARN. A 44.1 kHz AirPlay or Spotify Connect receiver into a DAC at 48 kHz. The ratio
  160/147 is no whole number, so an AsyncSinc resampler is needed. It is a PASS with --dac-rate 44100.
* unsynced-dual-clock-fail: FAIL. What not to do: a Toslink input with its own clock and rate adjust off. The buffer
  runs empty or full sooner or later. It is a PASS with --current-rate-adjust on.
* hires-96k-camilladsp-budget: PASS. 96 kHz through an ALSA loopback with a clock of its own into 8 channels of 32 bits,
  for an active crossover. Rate adjust tunes the loopback, so no resampler is needed. It needs USB Audio Class 2, and
  is a FAIL with --usb-mode uac1.
* legacy-16bit-no-dither: WARN. 24-bit music into a DAC with 16 bits and no dither. It is a PASS with --dither yes.

Options that replace a value of the preset or of the file:

  --source-rate HZ         --capture-type TYPE            --source-format FORMAT     --usb-mode {auto,uac1,uac2,none}
  --stage-rate HZ          --same-device                  --internal-format FORMAT   --playback-channels N
  --processing-rate HZ     --no-same-device               --playback-format FORMAT   --capture-channels N
  --dac-rate HZ            --clock-relation RELATION      --processed {yes,no}       --capture-format FORMAT
  --quality QUALITY        --current-rate-adjust {on,off} --dither {yes,no}
                           --base-chunksize N             --digital-volume-db DB

--stage-rate can be given up to 8 times, in the order of the chain, and replaces all stages. A processing rate that is
not given is the DAC rate. Write a negative volume as --digital-volume-db=-20 or --digital-volume-db -20.

Other options: --preset NAME, --spec FILE.json (a flat spec of the advisor instead of a preset), --list-presets,
--print-spec (the spec as JSON, without a verdict), --json, --help.

The status is the verdict of the audit. It becomes a FAIL if a cross-check disagrees. The cross-checks call
analyze_sample_rates, plan_clock_domains, recommend_resampler, budget_usb_bandwidth and evaluate_bit_depth directly and
compare their whole reports, the verdict that follows from them and the recommended settings with those of the audit.

Exit status: 0 for PASS or WARN, and for --help, --list-presets and --print-spec; 1 for FAIL; 2 for an invalid option,
value or file, with one line on stderr.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import sample_rate_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}
DEFAULT_PRESET = 'usb-dac-48k-clean'
FILE_DESCRIPTION = 'Spec from a file'

# Preset: what it is, and its flat spec for the advisor.
PRESETS = {
    'usb-dac-48k-clean': ('48 kHz streamer into a 24-bit USB DAC at 48 kHz, one clock', {
        'source_rate_hz': 48000, 'dac_rate_hz': 48000, 'quality': 'balanced',
        'capture_type': 'streamer', 'current_enable_rate_adjust': False, 'base_chunksize': 1024,
        'usb_mode': 'auto', 'playback_channels': 2, 'capture_channels': 0,
        'source_format': 'S24_3_LE', 'internal_format': 'F64_LE', 'playback_format': 'S24_3_LE',
        'processed': True, 'dither': False, 'digital_volume_db': 0.0}),
    'airplay-44k1-to-48k-resample': ('44.1 kHz AirPlay or Spotify Connect receiver into a DAC at 48 kHz', {
        'source_rate_hz': 44100, 'dac_rate_hz': 48000, 'quality': 'balanced',
        'capture_type': 'streamer', 'current_enable_rate_adjust': False, 'base_chunksize': 1024,
        'usb_mode': 'auto', 'playback_channels': 2, 'capture_channels': 0,
        'source_format': 'S16_LE', 'internal_format': 'F64_LE', 'playback_format': 'S24_3_LE',
        'processed': True, 'dither': False, 'digital_volume_db': 0.0}),
    'unsynced-dual-clock-fail': ('BROKEN example: Toslink input with its own clock, and rate adjust is off', {
        'source_rate_hz': 48000, 'dac_rate_hz': 48000, 'quality': 'balanced',
        'capture_type': 'toslink', 'same_device': False, 'current_enable_rate_adjust': False, 'base_chunksize': 1024,
        'usb_mode': 'auto', 'playback_channels': 2, 'capture_channels': 0,
        'source_format': 'S24_3_LE', 'internal_format': 'F64_LE', 'playback_format': 'S24_3_LE',
        'processed': True, 'dither': False, 'digital_volume_db': 0.0}),
    'hires-96k-camilladsp-budget': ('96 kHz through an ALSA loopback into 8 channels of an active crossover', {
        'source_rate_hz': 96000, 'dac_rate_hz': 96000, 'quality': 'accurate',
        'capture_type': 'loopback', 'clock_relation': 'independent', 'current_enable_rate_adjust': True,
        'base_chunksize': 1024, 'usb_mode': 'uac2', 'playback_channels': 8, 'capture_channels': 0,
        'source_format': 'S24_3_LE', 'internal_format': 'F64_LE', 'playback_format': 'S32_LE',
        'processed': True, 'dither': False, 'digital_volume_db': -10.0}),
    'legacy-16bit-no-dither': ('24-bit music into an older 16-bit USB DAC without dither', {
        'source_rate_hz': 48000, 'dac_rate_hz': 48000, 'quality': 'balanced',
        'capture_type': 'streamer', 'current_enable_rate_adjust': False, 'base_chunksize': 1024,
        'usb_mode': 'uac1', 'playback_channels': 2, 'capture_channels': 0,
        'source_format': 'S24_3_LE', 'internal_format': 'F64_LE', 'playback_format': 'S16_LE',
        'processed': True, 'dither': False, 'digital_volume_db': -6.0})}

# The fields that each function of the advisor takes from the flat spec.
SECTION_FIELDS = {
    'sample_rates': ('source_rate_hz', 'stage_rates_hz', 'processing_rate_hz', 'dac_rate_hz'),
    'clock_domains': ('capture_type', 'dac_rate_hz', 'same_device', 'clock_relation', 'base_chunksize',
                      'current_enable_rate_adjust'),
    'resampler': ('dac_rate_hz', 'quality'),
    'usb_bandwidth': ('usb_mode', 'dac_rate_hz', 'playback_channels', 'playback_format', 'capture_channels',
                      'capture_format'),
    'bit_depth': ('source_format', 'internal_format', 'playback_format', 'processed', 'dither', 'digital_volume_db')}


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


def one_of(names):
    return {'choices': tuple(names)}


def switch(on, off):
    """Arguments for an option with two words that stand for True and False."""
    return {'choices': (on, off), 'words': {on: True, off: False}}


HZ, COUNT = {'type': whole, 'metavar': 'HZ'}, {'type': whole, 'metavar': 'N'}

# Field of the advisor: (option, arguments for argparse, help).
OPTIONS = {
    'source_rate_hz': ('--source-rate', HZ, 'rate of the music'),
    'stage_rates_hz': ('--stage-rate', {**HZ, 'action': 'append'},
                       'rate of a stage between the source and CamillaDSP; can be repeated, replaces all stages'),
    'processing_rate_hz': ('--processing-rate', HZ, 'samplerate of CamillaDSP (default: the DAC rate)'),
    'dac_rate_hz': ('--dac-rate', HZ, 'rate of the DAC'),
    'quality': ('--quality', one_of(advisor.QUALITIES), 'of the resampler'),
    'capture_type': ('--capture-type', one_of(advisor.CAPTURE_TYPES), 'where CamillaDSP gets its sound from'),
    'same_device': ('--same-device', {'action': argparse.BooleanOptionalAction},
                    'whether the input is on the interface that also plays'),
    'clock_relation': ('--clock-relation', one_of(advisor.CLOCK_RELATIONS), 'of the input and the DAC'),
    'current_enable_rate_adjust': ('--current-rate-adjust', switch('on', 'off'),
                                   'enable_rate_adjust as it is set in CamillaDSP now'),
    'base_chunksize': ('--base-chunksize', COUNT, f'chunk size at {advisor.BASE_RATE_HZ} Hz'),
    'usb_mode': ('--usb-mode', one_of(advisor.USB_MODES), 'USB Audio Class of the DAC'),
    'playback_channels': ('--playback-channels', COUNT, 'channels to the DAC'),
    'playback_format': ('--playback-format', one_of(advisor.DEVICE_FORMATS), 'sample format of the DAC'),
    'capture_channels': ('--capture-channels', COUNT, 'channels recorded over the same USB connection'),
    'capture_format': ('--capture-format', one_of(advisor.DEVICE_FORMATS),
                       'sample format of the recording (default: that of the DAC)'),
    'source_format': ('--source-format', one_of(advisor.FORMATS), 'sample format of the music'),
    'internal_format': ('--internal-format', one_of(advisor.INTERNAL_FORMATS), 'sample format inside CamillaDSP'),
    'processed': ('--processed', switch('yes', 'no'), 'whether the DSP changes the samples'),
    'dither': ('--dither', switch('yes', 'no'), 'whether the DSP adds dither'),
    'digital_volume_db': ('--digital-volume-db', {'type': finite, 'metavar': 'DB'}, 'digital volume, 0 or negative')}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def build_parser():
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset NAME | --spec FILE] [options] | --list-presets    (see --help)',
                    epilog='Read-only: nothing is played, written or applied. Exit status: 0 PASS or WARN, 1 FAIL, '
                           '2 invalid option, value or file.')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), help=f'the chain to start from (default: {DEFAULT_PRESET})')
    start.add_argument('--spec', metavar='FILE', help='a JSON file with a flat spec of the advisor to start from')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their results')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of the text')
    parser.add_argument('--print-spec', action='store_true', help='print only the spec for the advisor, as JSON')
    group = parser.add_argument_group('values that replace those of the preset or the file')
    for field, (option, arguments, text) in OPTIONS.items():
        arguments = {name: value for name, value in arguments.items() if name != 'words'}
        # Without a default, only the options that were given are in the result.
        group.add_argument(option, dest=field, default=argparse.SUPPRESS, help=text, **arguments)
    return parser


def as_values(given):
    """The options with on, off, yes and no turned into booleans."""
    return {field: OPTIONS[field][1].get('words', {}).get(value, value) if isinstance(value, str) else value
            for field, value in given.items()}


def in_options(error, overrides):
    """The message of the advisor, with the option instead of the field for each value that came from an option."""
    if not overrides or error.code == 'unknown_field':
        return error.message
    fields = '|'.join(sorted(overrides, key=len, reverse=True))
    return re.sub(rf'(?:\bspec\.)?\b({fields})\b(?:\[\d+\])?', lambda found: OPTIONS[found[1]][0], error.message)


def _unique(pairs):
    """An object without a field given twice, of which json would silently keep the last."""
    if len(dict(pairs)) != len(pairs):
        raise advisor.SampleRateAdvisorError('--spec: the file has a field twice')
    return dict(pairs)


def load_spec(path):
    try:
        with open(path, encoding='utf-8') as file:
            text = file.read(advisor.MAX_BYTES + 1)
    except (OSError, ValueError) as error:
        raise advisor.SampleRateAdvisorError(f'--spec: cannot read the file: {type(error).__name__}') from None
    if len(text) > advisor.MAX_BYTES:
        raise advisor.SampleRateAdvisorError(f'--spec: the file is larger than {advisor.MAX_BYTES} characters')
    try:
        spec = json.loads(text, object_pairs_hook=_unique)
    except advisor.SampleRateAdvisorError:
        raise
    except (ValueError, RecursionError):
        raise advisor.SampleRateAdvisorError('--spec: the file is not valid JSON') from None
    if not isinstance(spec, dict):
        raise advisor.SampleRateAdvisorError('--spec: the file must hold a JSON object')
    return spec


# ---- judgement -----------------------------------------------------------------------------------
def call_directly(spec):
    """The reports of the five functions, without the audit. An invalid value raises a SampleRateAdvisorError."""
    parts = {name: {field: spec[field] for field in fields if field in spec}
             for name, fields in SECTION_FIELDS.items()}
    rates = advisor.analyze_sample_rates(parts['sample_rates'])
    clocks = advisor.plan_clock_domains(parts['clock_domains'])
    resampler = advisor.recommend_resampler({
        **parts['resampler'], 'capture_rate_hz': rates['capture_rate_hz'],
        'rate_adjust': clocks['enable_rate_adjust'], 'clock_tunable': clocks['clock_tunable']})
    usb = advisor.budget_usb_bandwidth(parts['usb_bandwidth'])
    if parts['bit_depth'].get('processed') is False and (rates['conversions'] or resampler['resampler']):
        parts['bit_depth']['processed'] = True      # a resampler changes every sample
    return {'sample_rates': rates, 'clock_domains': clocks, 'resampler': resampler, 'usb_bandwidth': usb,
            'bit_depth': advisor.evaluate_bit_depth(parts['bit_depth'])}


def expected_settings(direct):
    """The settings for CamillaDSP as the direct calls give them; None if the DAC cannot carry them."""
    rates, clocks, resampler, usb, depth = (direct[name] for name in SECTION_FIELDS)
    if usb['status'] == 'fail':
        return None
    return {'samplerate': rates['recommended_samplerate_hz'], 'capture_samplerate': rates['capture_rate_hz'],
            'resampler': resampler['resampler'], 'format': usb['inputs']['playback_format'],
            'dither': depth['recommended_dither'],
            **{name: clocks[name] for name in ('chunksize', 'enable_rate_adjust', 'target_level', 'adjust_period')}}


def cross_check(audit, direct):
    """{name: {'agrees', 'audit', 'direct'}}; for a section the two values are its status."""
    checks = {}
    for name, report in direct.items():
        section = audit['sections'].get(name)
        checks[name] = {'agrees': section == report, 'audit': section and section['status'],
                        'direct': report['status']}
    worst = max((report['status'] for report in direct.values()), key=tuple(STATUS_OF).index)
    settings = expected_settings(direct)
    checks['verdict'] = {'agrees': audit['status'] == worst, 'audit': audit['status'], 'direct': worst}
    checks['recommended_camilladsp'] = {'agrees': audit['recommended_camilladsp'] == settings,
                                        'audit': audit['recommended_camilladsp'], 'direct': settings}
    return checks


def verify(spec, preset=None, overrides=None):
    """The whole report, ready for JSON. An invalid spec raises a SampleRateAdvisorError."""
    audit = advisor.audit_sample_rate_chain(spec)
    structure = audit['checks'][0]
    if structure['status'] == 'fail':
        code = 'unknown_field' if 'unknown field' in structure['message'] else 'invalid_argument'
        raise advisor.SampleRateAdvisorError(structure['message'], code)
    direct = call_directly(spec)
    checks = cross_check(audit, direct)
    confirmed = all(check['agrees'] for check in checks.values())
    status = STATUS_OF.get(audit['status'], 'FAIL') if confirmed else 'FAIL'
    return {'schema_version': SCHEMA_VERSION, 'preset': preset,
            'description': PRESETS[preset][0] if preset else FILE_DESCRIPTION, 'applied': False,
            'status': status, 'ok': status != 'FAIL', 'exit_code': 1 if status == 'FAIL' else 0,
            'overrides': overrides or {}, 'spec': spec, 'audit': audit, 'cross_checks': checks,
            'safety_note': advisor.SAFETY_NOTE}


# ---- text ----------------------------------------------------------------------------------------
def plain(value):
    if value is None:
        return 'none'
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, (list, tuple)):
        return ', '.join(map(plain, value)) or 'none'
    if isinstance(value, dict):
        return ', '.join(f'{name} {plain(item)}' for name, item in value.items())
    return str(value).removesuffix('.0')


def rows_as_lines(rows):
    return [f'  {label + ":":<29}{text}' for label, text in rows]


def rate_lines(report):
    lines = ['Conversions:', f"  {'Step':<26}{'From':>10}{'To':>13}  {'Ratio':<14}Kind"]
    for step in report['steps']:
        lines.append(f"  {step['from'] + ' > ' + step['to']:<26}{step['from_hz']:>7} Hz{step['to_hz']:>10} Hz  "
                     f"{step['ratio']:<14}{step['kind']}")
    return [*lines, f"  Conversions: {report['conversions']}, needed: {report['conversions_needed']}"]


def section_lines(sections):
    clocks, resampler, usb, depth = (sections[name] for name in list(SECTION_FIELDS)[1:])
    lines = ['', 'Clock domains:', *rows_as_lines([
        ('Clocks', clocks['clock_domains']), ('enable_rate_adjust', plain(clocks['enable_rate_adjust'])),
        ('chunksize', f"{clocks['chunksize']} frames, {clocks['chunk_ms']:.1f} ms"),
        ('target_level', f"{clocks['target_level']} frames, {clocks['target_level_ms']:.1f} ms"),
        ('adjust_period', f"{clocks['adjust_period']} s" + ('' if clocks['enable_rate_adjust'] else ' (no effect)'))]),
        '', 'Resampler:', *rows_as_lines([('Recommended', plain(resampler['resampler']))]),
        *(f"  {check['message']}" for check in resampler['checks']),
        '', f"USB bandwidth: {plain(usb['total_mbps'])} Mbit/s "
            f"(playback {plain(usb['playback_mbps'])}, capture {plain(usb['capture_mbps'])})"]
    for name, load in usb['classes'].items():
        lines.append(f"  {'>' if name == usb['judged_mode'] else ' '} {name}  {STATUS_OF[load['status']]:<6}"
                     f"{load['utilization_pct']:.1f} % of {load['usable_mbps']:g} Mbit/s, packets of "
                     f"{load['packet_bytes']} of {load['max_packet_bytes']} bytes")
    lines.append('  > is the class that is judged.' if usb['judged_mode'] else '  Not judged: no USB.')
    return [*lines, '', 'Bit depth:', *rows_as_lines([
        ('Playback', f"{depth['playback_bits']} bits, SNR {depth['theoretical_snr_db']:.2f} dB"),
        ('Effective SNR', f"{depth['effective_snr_db']:.2f} dB, limited by: {depth['limited_by']}"),
        ('DSP headroom', f"{depth['dsp_headroom_db']:.2f} dB"),
        ('Dither needed', plain(depth['dither_needed']))])]


def as_text(result):
    audit, sections = result['audit'], result['audit']['sections']
    lines = [f"Clock Chain Audit: {result['preset'] or 'own spec'}", result['description'],
             f"Status: {result['status']}", '', 'Inputs:',
             *rows_as_lines([(field, plain(value) + ('   (given)' if field in result['overrides'] else ''))
                             for field, value in result['spec'].items() if value is not None]), '']
    if all(sections.values()):
        lines += [*rate_lines(sections['sample_rates']), *section_lines(sections)]
    else:
        lines.append('No figures: the audit refused a section that the direct calls accept.')
    lines += ['', 'Checks:', *(f"  [{check['status'].upper()}] {check['name']}: {check['message']}"
                               for check in audit['checks'])]
    for name in ('violations', 'warnings', 'recommendations'):
        lines += ['', f'{name.capitalize()}:', *([f'  - {text}' for text in audit[name]] or ['  none'])]
    settings = audit['recommended_camilladsp']
    lines += ['', 'Recommended CamillaDSP settings:', *(
        ['  none, because the USB connection cannot carry this format'] if settings is None else
        rows_as_lines([(name, json.dumps(value)) for name, value in settings.items()]))]
    lines += ['', 'Cross-checks of the audit with direct calls:']
    for name, check in result['cross_checks'].items():
        text = '' if isinstance(check['direct'], dict) or check['direct'] is None else f": {check['direct']}"
        lines.append(f"  [{'AGREES' if check['agrees'] else 'DIFFERS'}] {name}{text}")
    return '\n'.join([*lines, '', f"Safety note: {result['safety_note']}", f"Result: {result['status']}"])


def list_presets(as_json):
    presets = [{'preset': name, 'description': description, 'default': name == DEFAULT_PRESET,
                'status': verify(spec, name)['status']} for name, (description, spec) in PRESETS.items()]
    if as_json:
        return as_json_text({'schema_version': SCHEMA_VERSION, 'presets': presets})
    return '\n'.join(f"{item['preset']:<30}{item['status']:<6}{item['description']}"
                     + (' (default)' if item['default'] else '') for item in presets)


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    given = vars(parser.parse_args(argv))
    preset, path, listing, as_json, spec_only = (
        given.pop(name) for name in ('preset', 'spec', 'list_presets', 'json', 'print_spec'))
    overrides = as_values(given)
    if listing:
        if spec_only or overrides:
            option = '--print-spec' if spec_only else OPTIONS[next(iter(overrides))][0]
            parser.error(f'{option}: does not apply to --list-presets')
        print(list_presets(as_json))
        return 0
    if path is None:
        preset = preset or DEFAULT_PRESET
    try:
        spec = {**(PRESETS[preset][1] if preset else load_spec(path)), **overrides}
        result = verify(spec, preset, overrides)
    except advisor.SampleRateAdvisorError as error:
        parser.error(in_options(error, overrides))      # exits with 2
    if spec_only:
        print(as_json_text(spec))
        return 0
    print(as_json_text(result) if as_json else as_text(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
