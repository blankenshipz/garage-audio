#!/usr/bin/env python3
"""Plan a cut-only loudness compensation for listening at low volume in a garage, after ISO 226:2003.

Read-only and standard library only: nothing uses the network, plays sound, writes a file or applies a setting.

  python3 examples/loudness-contour/plan_loudness_contour.py
  python3 examples/loudness-contour/plan_loudness_contour.py --list-presets
  python3 examples/loudness-contour/plan_loudness_contour.py --all
  python3 examples/loudness-contour/plan_loudness_contour.py --preset garage-2-1-ported-sub --listening-spl-db 60
  python3 examples/loudness-contour/plan_loudness_contour.py --listening-spl-db 62 --reference-spl-db 80 \\
      --f3-hz 48 --enclosure-type sealed --session-minutes 90 --json
  python3 examples/loudness-contour/plan_loudness_contour.py --preset nearfield-workbench-bookshelf --emit-yaml

Every contour, differential, filter, high-pass, midrange cut, SNR, headroom, limit, finding and verdict comes from
garage_audio.loudness_contour_advisor; its docstring has the formulas. Its assert_cut_only() checks the filters once
more before anything is printed.

DERIVED here, and not from the advisor:
  * exit_status: 0 or 1, from the status of the advisor, see below;
  * biquad_count: the number of shelves and peaks in the filters;
  * highest_biquad_gain_db: the highest gain among them, never above 0, and null without any;
  * subsonic_hpf_source: "stated" if the filters have the given high-pass, "advisor" if they have the recommended one
    instead, and "none" without a high-pass;
  * for --all: the worst status, ok and exit_status of all presets, preset_count and status_counts.
In the JSON they are under "derived". The status, ok and exit_status that count are at the top level too.

How the inputs are put together:
  * without any value the preset late-night-wrenching is judged;
  * with --preset, an option replaces that one value and the others stay. No option removes a value;
  * with values and no --preset, only these are judged. This takes at least --listening-spl-db and --reference-spl-db;
    the advisor has defaults for the SNR and the limiter and says what else is not judged;
  * --all judges every preset, and the worst status decides. --all and --list-presets refuse values.

--emit-yaml prints only the CamillaDSP snippet of the advisor, for one preset or one set of values. It is refused with
--all, as each snippet fits one listening level and one speaker, and with --json and --format. A plan that fails is
printed too, so check the exit status before you use it.

The values of the presets are ILLUSTRATIVE and not measurements. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr and nothing on
stdout, also with --json. --list-presets exits with 0.
Advisor: docs/loudness-contour-advisor.md
"""
import argparse
import dataclasses
import json
import math
import os
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import loudness_contour_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
ILLUSTRATIVE_NOTE = 'The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.'
DERIVED_NOTE = 'Worked out by this script from the results of the advisor, and not by the advisor.'

DEFAULT_PRESET = 'late-night-wrenching'
# ILLUSTRATIVE values, not measurements: a description and the arguments of advisor.audit_loudness_contour.
PRESETS = {
    'late-night-wrenching': {
        'description': 'Quiet music at 60 dB for late-night work, from sealed speakers down to 55 Hz.',
        'listening_spl_db': 60.0, 'reference_spl_db': 78.0, 'f3_hz': 55.0, 'enclosure_type': 'sealed',
        'system_snr_db': 100.0, 'ambient_noise_dba': 38.0, 'session_minutes': 120.0, 'limiter_dbfs': -1.0},
    'nearfield-workbench-bookshelf': {
        'description': 'Small sealed bookshelf speakers at arm\'s length on the workbench.',
        'listening_spl_db': 68.0, 'reference_spl_db': 80.0, 'f3_hz': 65.0, 'enclosure_type': 'sealed',
        'system_snr_db': 98.0, 'ambient_noise_dba': 45.0, 'session_minutes': 150.0, 'limiter_dbfs': -1.0},
    'garage-2-1-ported-sub': {
        'description': 'A garage 2.1 system with a ported subwoofer that a subsonic high-pass protects.',
        'listening_spl_db': 65.0, 'reference_spl_db': 80.0, 'f3_hz': 34.0, 'enclosure_type': 'ported',
        'subsonic_hpf_hz': 27.0, 'system_snr_db': 104.0, 'ambient_noise_dba': 42.0, 'session_minutes': 120.0,
        'limiter_dbfs': -2.0},
    'reference-level-flat': {
        'description': 'Listening at the reference level, where nothing is to be compensated.',
        'listening_spl_db': 80.0, 'reference_spl_db': 80.0, 'f3_hz': 45.0, 'enclosure_type': 'sealed',
        'system_snr_db': 98.0, 'ambient_noise_dba': 48.0, 'session_minutes': 60.0, 'limiter_dbfs': -1.0},
    'midnight-whisper-deep-cut': {
        'description': 'Whisper level at midnight on a full-range system down to 30 Hz, which takes a deep cut.',
        'listening_spl_db': 50.0, 'reference_spl_db': 82.0, 'f3_hz': 30.0, 'enclosure_type': 'sealed',
        'system_snr_db': 110.0, 'ambient_noise_dba': 32.0, 'session_minutes': 60.0, 'limiter_dbfs': -1.0},
    'ported-sub-without-hpf': {
        'description': 'A ported subwoofer without a subsonic high-pass at low volume.',
        'listening_spl_db': 62.0, 'reference_spl_db': 80.0, 'f3_hz': 36.0, 'enclosure_type': 'ported',
        'system_snr_db': 100.0, 'ambient_noise_dba': 40.0, 'session_minutes': 90.0, 'limiter_dbfs': -1.0},
    'all-day-project-session': {
        'description': 'Five and a half hours of quiet music, longer than the 4-hour play cap.',
        'listening_spl_db': 67.0, 'reference_spl_db': 80.0, 'f3_hz': 50.0, 'enclosure_type': 'sealed',
        'system_snr_db': 98.0, 'ambient_noise_dba': 44.0, 'session_minutes': 330.0, 'limiter_dbfs': -1.0},
    'heater-fan-masking': {
        'description': 'A fan heater that covers the quiet passages, which no equalizer brings back.',
        'listening_spl_db': 64.0, 'reference_spl_db': 78.0, 'f3_hz': 60.0, 'enclosure_type': 'sealed',
        'system_snr_db': 98.0, 'ambient_noise_dba': 58.0, 'session_minutes': 90.0, 'limiter_dbfs': -1.0},
    'noisy-dac-whisper': {
        'description': 'Whisper level through a noisy converter with only 72 dB of SNR.',
        'listening_spl_db': 45.0, 'reference_spl_db': 85.0, 'f3_hz': 40.0, 'enclosure_type': 'sealed',
        'system_snr_db': 72.0, 'ambient_noise_dba': 30.0, 'session_minutes': 60.0, 'limiter_dbfs': -1.0},
    'extreme-attenuation': {
        'description': 'Barely audible music, compensated down to 25 Hz.',
        'listening_spl_db': 35.0, 'reference_spl_db': 85.0, 'f3_hz': 25.0, 'enclosure_type': 'sealed',
        'system_snr_db': 112.0, 'ambient_noise_dba': 25.0, 'session_minutes': 60.0, 'limiter_dbfs': -1.0},
}

# Copied from the report of the advisor to the top level of the JSON output.
COPIED = ('status', 'ok', 'midrange_cut_db', 'residual_snr_db', 'headroom_margin_db')


# ---- plan ----------------------------------------------------------------------------------------
def option(name):
    return '--' + name.replace('_', '-')


def preset_values(name):
    return {key: value for key, value in PRESETS[name].items() if key != 'description'}


def exit_status(ok):
    return 0 if ok else 1


def _derived(report, filters):
    """What the advisor does not say itself: counts and comparisons of its results, no acoustics."""
    gains = [item['parameters']['gain'] for item in filters.values() if item['type'] == 'Biquad']
    used, stated = report['subsonic']['used_hz'], report['subsonic']['stated_hz']
    return {'exit_status': exit_status(report['ok']), 'biquad_count': len(gains),
            'highest_biquad_gain_db': max(gains, default=None),
            'subsonic_hpf_source': 'none' if used is None else 'stated' if used == stated else 'advisor',
            'note': DERIVED_NOTE}


def plan(preset=None, overrides=None):
    """The whole result as plain JSON data. Without a preset only the overrides are judged."""
    overrides = dict(overrides or {})
    inputs = {**(preset_values(preset) if preset else {}), **overrides}
    report = advisor.audit_loudness_contour(**inputs).to_dict()
    filters = advisor.assert_cut_only(report['eq']['camilladsp_filters'])
    derived = _derived(report, filters)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'loudness_contour_plan', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'preset': preset,
        'description': PRESETS[preset]['description'] if preset else None,
        'illustrative': ILLUSTRATIVE_NOTE if preset else None, **{name: report[name] for name in COPIED},
        'exit_status': derived['exit_status'], 'overrides': overrides, 'inputs': inputs, 'derived': derived,
        'advisor': report}


def plan_all():
    """The results of all presets. Derived, not from the advisor: the worst status decides."""
    plans = [plan(name) for name in PRESETS]
    statuses = [item['status'] for item in plans]
    worst = {'status': max(statuses, key=advisor.SEVERITIES.index), 'ok': all(item['ok'] for item in plans)}
    worst['exit_status'] = exit_status(worst['ok'])
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'loudness_contour_plans', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'illustrative': ILLUSTRATIVE_NOTE, **worst,
        'derived': {**worst, 'preset_count': len(plans),
                    'status_counts': {status: statuses.count(status) for status in advisor.SEVERITIES},
                    'note': DERIVED_NOTE},
        'plans': plans}


def checked_yaml(result):
    """The CamillaDSP snippet of the advisor, only for filters that pass its assert_cut_only()."""
    return advisor.camilladsp_yaml(advisor.assert_cut_only(result['advisor']['eq']['camilladsp_filters']))


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='  - ', rest='    '):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def _bullets(title, texts):
    return ['', f'{title}:', *(line for text in texts or ['none'] for line in _wrap(text))]


def _row(label, text):
    return _wrap(text, f'  {label:<20}', ' ' * 22)


def _two(value):
    return f'{round(value, 2) + 0.0:.2f}'           # no -0.0


def _cut(value, up=False):
    """Two decimals, cut to the cautious side: a residual SNR of 74.999 dB must not read as 75.00 dB."""
    return f'{(math.ceil if up else math.floor)(round(value * 100, 4)) / 100 + 0.0:.2f}'


def _value_text(value):
    return f'{value:.10g}' if isinstance(value, float) else str(value)


def _subsonic_text(result):
    subsonic, source = result['advisor']['subsonic'], result['derived']['subsonic_hpf_source']
    stated = 'none given' if subsonic['stated_hz'] is None else f"{subsonic['stated_hz']:.10g} Hz given"
    used = {'none': 'none in the filters', 'stated': 'and in the filters',
            'advisor': f"{subsonic['used_hz'] or 0:.10g} Hz recommended by the advisor and in the filters"}[source]
    return f'{stated}, {used}'


def _figure_lines(result):
    report = result['advisor']
    given, cap = report['inputs'], report['play_cap']
    speaker = 'f3 not given' if given['f3_hz'] is None else f"f3 {given['f3_hz']:.10g} Hz"
    peak = report['peak_frequency_hz']
    rows = [
        ('Listening level', f"{given['listening_spl_db']:.10g} dB SPL"),
        ('Reference level', f"{given['reference_spl_db']:.10g} dB SPL"),
        ('Speaker', f"{speaker}, enclosure {given['enclosure_type'] or 'not given'}"),
        ('Midrange cut', f"{_cut(report['midrange_cut_db'], up=True)} dB"
                         + ('' if peak is None else f', set by {peak:.10g} Hz')),
        ('Volume makeup', f"{_cut(report['volume_makeup_db'], up=True)} dB more on the volume control"),
        ('Residual SNR', f"{_cut(report['residual_snr_db'])} dB left of {report['system_snr_db']:.10g} dB"),
        ('Headroom', f"{_cut(report['headroom_margin_db'])} dB, peaks at {_two(report['peak_level_dbfs'])} dBFS below "
                     f"a limiter at {report['limiter_dbfs']:.10g} dBFS"),
        ('Subsonic high-pass', _subsonic_text(result)),
        ('Ambient margin', 'not judged, no ambient noise given' if report['ambient_margin_db'] is None else
         f"{_cut(report['ambient_margin_db'])} dB, listening level less {given['ambient_noise_dba']:.10g} dBA "
         'of noise'),
        ('Play cap', f"no session given, cap {cap['play_cap_minutes']:.10g} min" if cap['session_minutes'] is None else
         f"{cap['session_minutes']:.10g} min of {cap['play_cap_minutes']:.10g} min, "
         f"{'within' if cap['within_cap'] else 'over'} the cap"),
        ('Largest fit error', f"{_cut(report['eq']['max_fit_error_db'], up=True)} dB between filters and target")]
    return [line for label, text in rows for line in _row(label, text)]


def _band_lines(report):
    lines = ['', 'Bands in dB (Needed is relative to 1000 Hz; Filters includes the high-pass):',
             f"  {'Hz':>7}{'Needed':>10}{'Target':>10}{'Filters':>10}  Usable band"]
    return lines + [f"  {item['freq_hz']:>7.10g}{_two(item['differential_db']):>10}{_two(item['target_db']):>10}"
                    f"{_two(item['filter_db']):>10}  {'yes' if item['in_usable_band'] else 'no, below f3'}"
                    for item in report['bands']]


def render_text(result):
    report, derived = result['advisor'], result['derived']
    lines = ['Low-volume loudness contour plan', '', f"Status: {result['status']}"]
    if result['preset'] is None:
        lines.append('Preset: none, only the values given by options')
    else:
        lines += [f"Preset: {result['preset']}", *_wrap(result['description'], '  ', '  '),
                  *_wrap(result['illustrative'], '  ', '  ')]
        if result['overrides']:
            lines.append('Overrides:')
            lines += [f'  {option(name)} {_value_text(value)}' for name, value in result['overrides'].items()]
    lines += ['', 'Figures:', *_figure_lines(result), *_band_lines(report), '', 'Findings:']
    for item in report['findings']:
        lines += _wrap(f"[{item['severity']}] {item['code']}: {item['message']}", '  ')
    lines += _bullets('Recommendations', report['recommendations'])
    lines += _bullets('Not judged', report['not_judged'])
    count = derived['biquad_count']
    lines += ['', f"CamillaDSP YAML (cut-only, not applied, {count} shelf or peak filter{'' if count == 1 else 's'}):",
              *(f'  {line}' for line in checked_yaml(result).splitlines())]
    lines += _bullets('Equalizer warnings', report['eq']['warnings'])
    lines += _bullets('Assumptions', report['assumptions'])
    lines += _bullets('Safety note', [report['safety_note']])
    return '\n'.join([*lines, '', f"STATUS: {result['status']}"])


def render_all(result):
    lines = ['Low-volume loudness contour plans of all presets', '', *_wrap(ILLUSTRATIVE_NOTE, '', ''), '',
             f"{'Status':<8}{'Exit':<6}{'Preset':<31}{'Listening':>10}{'Reference':>11}{'Cut dB':>9}{'SNR dB':>9}"
             f"{'Headroom dB':>13}"]
    for item in result['plans']:
        given = item['advisor']['inputs']
        lines.append(f"{item['status']:<8}{item['exit_status']:<6}{item['preset']:<31}"
                     f"{given['listening_spl_db']:>10.10g}{given['reference_spl_db']:>11.10g}"
                     f"{_cut(item['midrange_cut_db'], up=True):>9}{_cut(item['residual_snr_db']):>9}"
                     f"{_cut(item['headroom_margin_db']):>13}")
    counts = ', '.join(f'{count} {status}' for status, count in result['derived']['status_counts'].items())
    return '\n'.join([*lines, '', f"{result['derived']['preset_count']} presets: {counts}", '',
                      *_wrap(advisor.SAFETY_NOTE, '', ''), '', f"WORST STATUS: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    plans = {name: plan(name) for name in PRESETS}
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'kind': 'loudness_contour_presets', 'illustrative': ILLUSTRATIVE_NOTE,
            'default': DEFAULT_PRESET,
            'presets': [{'preset': name, 'description': item['description'], 'status': item['status'],
                         'inputs': item['inputs'],
                         'derived': {'exit_status': item['exit_status'], 'note': DERIVED_NOTE}}
                        for name, item in plans.items()]})
    lines = _wrap(ILLUSTRATIVE_NOTE, '', '')
    for name, item in plans.items():
        default = ' (default)' if name == DEFAULT_PRESET else ''
        lines += _wrap(f"{name} [{item['status']}]{default}: {item['description']}", '  ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


def number(text):
    """An argparse type: a decimal number. The advisor checks the range, and refuses 1e999, which is an infinity."""
    if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
    return float(text) + 0.0                        # no -0.0


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {line}\n')

    def print_help(self, file=None):
        if file is None:
            emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


# Argument of the advisor: help. The limits, choices and defaults are the advisor's.
OPTIONS = {
    'listening_spl_db': 'level at which you listen',
    'reference_spl_db': 'level for which the sound was mixed or tuned',
    'f3_hz': 'lowest usable frequency of the speaker, or the tuning of a ported box',
    'enclosure_type': ' or '.join(advisor.ENCLOSURES),
    'subsonic_hpf_hz': 'corner of the subsonic high-pass that you have',
    'system_snr_db': f'SNR of converter and amplifier (default: {advisor.DEFAULT_SYSTEM_SNR_DB:g})',
    'ambient_noise_dba': 'noise in the garage',
    'session_minutes': f'length of the session; above the play cap of {advisor.PLAY_CAP_MIN:g} min it warns',
    'limiter_dbfs': f'limiter ceiling (default: {advisor.DEFAULT_LIMITER_DBFS:g})'}
FIELDS = tuple(field.name for field in dataclasses.fields(advisor.LoudnessContourSetup))


def in_options(message):
    """The message of the advisor with the option instead of its parameter name."""
    return re.sub(rf"^({'|'.join(FIELDS)}):", lambda found: f'{option(found[1])}:', message)


def _arguments(name):
    if name not in advisor.LIMITS:
        return {'metavar': 'NAME', 'help': OPTIONS[name]}
    low, high, unit = advisor.LIMITS[name]
    return {'type': number, 'metavar': 'N', 'help': f'{OPTIONS[name]}; {low:.10g} to {high:.10g} {unit}'}


def build_parser():
    presets = '\n'.join('\n'.join(_wrap(f"{name}: {preset['description']}", '  ', '      '))
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [value options] [--json | --emit-yaml] | --all | --list-presets',
        description='Plan a cut-only loudness compensation for listening at low volume, after ISO 226:2003.\n'
                    'Read-only: uses no network, plays nothing, writes no file, applies nothing.',
        epilog=f'presets (illustrative values, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the starting values, see below (default: {DEFAULT_PRESET}, unless values are given)')
    start.add_argument('--all', action='store_true', help='judge every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('text', 'json'), help='default: text')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print only the CamillaDSP YAML snippet; not with --all, --list-presets, --json or '
                             '--format')
    group = parser.add_argument_group('values; with --preset, each replaces that one value')
    for name in FIELDS:
        # Without a default, only the options that were given are in the result.
        group.add_argument(option(name), dest=name, default=argparse.SUPPRESS, **_arguments(name))
    return parser


def _refuse_conflicts(parser, args, overrides):
    if args['json'] and args['format'] == 'text':
        parser.error('--json: cannot be combined with --format text')
    several = '--all' if args['all'] else '--list-presets' if args['list_presets'] else None
    if several and overrides:
        parser.error(f"{several}: cannot be combined with {', '.join(map(option, overrides))}")
    if args['emit_yaml']:
        other = several or ('--json' if args['json'] else '--format' if args['format'] else None)
        if other:
            parser.error(f'--emit-yaml: cannot be combined with {other}')


def main(argv=None):
    parser = build_parser()
    args = vars(parser.parse_args(argv))
    overrides = {name: args[name] for name in FIELDS if name in args}
    _refuse_conflicts(parser, args, overrides)
    as_json = args['json'] or args['format'] == 'json'
    try:
        if args['list_presets']:
            text, code = list_presets(as_json), 0
        elif args['all']:
            result = plan_all()
            text, code = as_json_text(result) if as_json else render_all(result), result['exit_status']
        else:
            result = plan(args['preset'] or (None if overrides else DEFAULT_PRESET), overrides)
            code = result['exit_status']
            if args['emit_yaml']:
                text = checked_yaml(result).rstrip('\n')        # print() adds it again
            else:
                text = as_json_text(result) if as_json else render_text(result)
    except advisor.LoudnessContourAdvisorError as error:
        parser.error(in_options(error.message))                 # exits with 2
    emit(text)
    return code


if __name__ == '__main__':
    sys.exit(main())
