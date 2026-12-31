#!/usr/bin/env python3
"""Plan where a speaker stands: bass nulls from walls, floor and ceiling (SBIR) and the comb filter of a workbench.

Read-only and standard library only: nothing uses the network, plays sound, reads or writes a file or applies a setting.

  python3 examples/sbir-reflections/plan_speaker_boundaries.py
  python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset mid-bass-wall-null-warn --front-wall-m 0.25
  python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset bare-steel-workbench-comb-fail --json
  python3 examples/sbir-reflections/plan_speaker_boundaries.py --front-wall-m 0.6 --side-wall-m 1.4 --temperature-c 5
  python3 examples/sbir-reflections/plan_speaker_boundaries.py --all

Every null, notch, delay, level, zone, limit and verdict comes from garage_audio.sbir_reflection_advisor; its docstring
has the formulas. This script only picks the inputs and lays out the result.

How the inputs are put together:
  * without any option the plan is that of the preset flush-wall-with-sub-pass;
  * with --preset, every value option replaces that one value of the preset and the others stay. --path-diff-m
    replaces the bench heights and the distance of the preset. Together as options they are refused;
  * with value options and no --preset, only these values are judged. This takes at least one boundary or a bench;
  * --all plans every preset. The worst status decides, and value options are refused.

A bench needs --speaker-height-m, --ear-height-m and --horizontal-distance-m, or --path-diff-m. What is not given is
listed as not judged and never counts as passed.

The presets are ILLUSTRATIVE EXAMPLE VALUES and not measurements. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import sbir_reflection_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
DEFAULT_PRESET = 'flush-wall-with-sub-pass'
VALUES_NOTE = 'The presets are illustrative example values, not measurements. Replace them with your own.'

# Illustrative example values of this planner, not measurements, in addition to the presets of the advisor.
EXTRA_PRESETS = {
    'plywood-workbench-comb-fail': {
        'description': 'monitors directly on a plywood workbench, which reflects almost as much as steel',
        'front_wall_m': 0.25, 'side_wall_m': 1.60, 'temperature_c': 20.0, 'sub_crossover_hz': 80.0,
        'speaker_height_m': 0.12, 'ear_height_m': 0.42, 'horizontal_distance_m': 0.80, 'surface': 'plywood'},
    'padded-felt-workbench-warn': {
        'description': 'the same monitors with thick felt on the bench: better, but still a comb filter',
        'front_wall_m': 0.25, 'side_wall_m': 1.60, 'temperature_c': 20.0, 'sub_crossover_hz': 80.0,
        'speaker_height_m': 0.12, 'ear_height_m': 0.42, 'horizontal_distance_m': 0.80, 'surface': 'padded_felt'},
}
PRESETS = {**advisor.list_presets(), **EXTRA_PRESETS}

# Argument of advisor.audit_reflections with a number: help. The option has the same name, the limits are the advisor's.
BOUNDARY_OPTIONS = {
    'front_wall_m': 'acoustic center of the speaker to the wall behind it',
    'side_wall_m': 'to the nearer side wall',
    'floor_m': 'to the floor',
    'ceiling_m': 'to the ceiling'}
BENCH_OPTIONS = {
    'speaker_height_m': 'speaker above the bench',
    'ear_height_m': 'ears above the bench',
    'horizontal_distance_m': 'speaker to ears along the bench',
    'path_diff_m': 'how much longer the reflected path is, instead of the three above',
    'direct_distance_m': 'speaker to ears, only with --path-diff-m'}
GENERAL_OPTIONS = {
    'temperature_c': f'air temperature (default: {advisor.DEFAULT_TEMPERATURE_C:g})',
    'sub_crossover_hz': 'crossover to the subwoofer (default: no subwoofer)',
    'limiter_dbfs': f'limiter ceiling that goes with the cuts (default: {advisor.DEFAULT_LIMITER_DBFS:g})'}
# In the order of the report.
FIELDS = (*BOUNDARY_OPTIONS, 'temperature_c', 'sub_crossover_hz', *BENCH_OPTIONS, 'surface', 'limiter_dbfs')
OPTIONS = {name: '--' + name.replace('_', '-') for name in FIELDS}


# ---- plan ----------------------------------------------------------------------------------------
def merge(values, overrides):
    """The values with the overrides. A path difference replaces the bench geometry of the values, as in the advisor."""
    dropped = {'description'}
    if 'path_diff_m' in overrides:
        dropped |= {'speaker_height_m', 'ear_height_m', 'horizontal_distance_m'}
    merged = {**{name: value for name, value in values.items() if name not in dropped}, **overrides}
    return {name: merged[name] for name in FIELDS if name in merged}


def build_plan(preset=None, overrides=None):
    """The whole result as plain JSON. Without a preset only the overrides are judged."""
    overrides = overrides or {}
    values = {} if preset is None else PRESETS[preset]
    inputs = merge(values, overrides)
    report = advisor.audit_reflections(**inputs)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'speaker_boundary_plan', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'status': report.status, 'exit_code': 0 if report.ok else 1,
        'preset': preset, 'preset_description': values.get('description'), 'overrides': overrides, 'inputs': inputs,
        'report': report.to_dict(), 'values_note': VALUES_NOTE}


def build_all():
    """The plans of all presets, with the worst status."""
    plans = [build_plan(name) for name in PRESETS]
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'speaker_boundary_plans', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'status': max((plan['status'] for plan in plans), key=advisor.SEVERITIES.index),
        'exit_code': max(plan['exit_code'] for plan in plans), 'plans': plans, 'values_note': VALUES_NOTE}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='  - ', rest='    '):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def _bullets(title, texts):
    lines = ['', f'{title}:']
    for text in texts or ['none']:
        lines += _wrap(text)
    return lines


def _row(label, text):
    return _wrap(text, f'  {label:<20}', f"  {'':<20}")


def _spoken(name):
    return name.replace('_', ' ')


def _hz(values):
    return ', '.join(f'{value:.1f}' for value in values) + ' Hz'


def _boundary_lines(boundaries):
    if not boundaries:
        return ['  none given']
    lines = []
    for item in boundaries:
        shift = ''
        if item['first_null_hz'] != item['first_null_at_20c_hz']:
            shift = f" (the first one is at {item['first_null_at_20c_hz']:.1f} Hz at 20 C)"
        lines += _row(_spoken(item['boundary']).capitalize(),
                      f"{item['distance_m']:g} m, zone: {_spoken(item['zone'])}")
        lines += _row('', f"nulls at {_hz(item['nulls_hz'])}{shift}")
        lines += _row('', f"first peak at {_hz(item['peaks_hz'][:1])}")
    return lines


def _bench_lines(bench):
    if bench is None:
        return ['  none given']
    lines = _row('Surface', f"{bench['surface']}, {bench['surface_loss_db']:g} dB in the reflection")
    if bench['reflected_distance_m'] is None:
        lines += _row('Path', f"reflected {bench['path_diff_m']:.4g} m longer than direct")
    else:
        lines += _row('Path', f"direct {bench['direct_distance_m']:.3f} m, reflected "
                              f"{bench['reflected_distance_m']:.3f} m, {bench['path_diff_m']:.4g} m longer")
    if bench['reflection_point_m'] is not None:
        lines += _row('Reflection point', f"{bench['reflection_point_m']:.2f} m in front of the speaker")
    lines += _row('Reflection delay', f"{bench['delay_ms']:.2f} ms ({_spoken(bench['window'])})")
    lines += _row('Reflection level', f"{bench['reflected_to_direct_db']:.1f} dB against the direct sound")
    lines += _row('Comb notches', _hz(bench['notches_hz']))
    lines += _row('', f"one every {bench['notch_spacing_hz']:.1f} Hz, each down to {bench['notch_depth_db']:.1f} dB")
    return lines


def _eq_lines(eq):
    lines = ['', 'Equalizer (cut-only, never boost a null):']
    for item in eq['suggestions']:
        lines += _wrap(f"Possible cut for {', '.join(map(_spoken, item['boundaries']))}: {item['type']} at "
                       f"{item['freq_hz']:g} Hz, Q {item['q']:g}, {item['gain_db']:g} dB")
    if not eq['suggestions']:
        lines += _wrap('No cut is suggested.')
    for text in (*(f'No cut for {text}' for text in eq['skipped']), f"Limiter ceiling: {eq['limiter_dbfs']:g} dBFS",
                 *eq['warnings']):
        lines += _wrap(text)
    return lines


def render_text(plan):
    report = plan['report']
    lines = ['Speaker boundary and bench reflection plan', '']
    if plan['preset'] is None:
        lines.append('Preset: none, only the values given by options')
    else:
        lines += [f"Preset: {plan['preset']}", *_wrap(plan['preset_description'], '  ', '  '),
                  '  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.']
        if plan['overrides']:
            lines.append('Overrides:')
            lines += [f'  {OPTIONS[name]} {value if type(value) is str else format(value, ".10g")}'
                      for name, value in plan['overrides'].items()]
    low, high = report['critical_band_hz']
    crossover = report['inputs']['sub_crossover_hz']
    lines += ['', f"OVERALL STATUS: {plan['status']}", '',
              *_row('Speed of sound', f"{report['speed_of_sound_mps']:.1f} m/s at "
                                      f"{report['inputs']['temperature_c']:g} C"),
              *_row('Subwoofer', 'none given' if crossover is None else f'crossover at {crossover:g} Hz'),
              *_row('Critical band', f'{low:g} to {high:g} Hz'),
              '', 'Boundaries:', *_boundary_lines(report['boundaries']),
              '', 'Workbench or desk:', *_bench_lines(report['bench']), '', 'Checks:']
    for item in report['findings']:
        lines += _wrap(f"[{item['severity']}] {item['code']}: {item['message']}", '  ', '    ')
    lines += _bullets('Recommendations', report['recommendations'])
    lines += _eq_lines(report['eq'])
    lines += _bullets('Not judged', report['not_judged'])
    lines += _bullets('Assumptions', report['assumptions'])
    lines += _bullets('Safety note', [report['safety_note']])
    return '\n'.join(lines)


def render_all(result):
    lines = []
    for plan in result['plans']:
        lines += [render_text(plan), '', '-----', '']
    lines.append('All presets:')
    lines += [f"  [{plan['status']}] {plan['preset']}" for plan in result['plans']]
    return '\n'.join([*lines, '', f"WORST STATUS: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    plans = {name: build_plan(name) for name in PRESETS}
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'illustrative_values': True, 'default': DEFAULT_PRESET,
            'presets': [{'preset': name, 'description': plan['preset_description'], 'status': plan['status'],
                         'source': 'planner' if name in EXTRA_PRESETS else 'advisor', 'inputs': plan['inputs']}
                        for name, plan in plans.items()]})
    lines = ['Presets (illustrative example values, not measurements):']
    for name, plan in plans.items():
        default = ' (default)' if name == DEFAULT_PRESET else ''
        lines += _wrap(f"{name} [{plan['status']}]: {plan['preset_description']}{default}", '  ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(limits):
    """An argparse type: a finite decimal number within the limits of the advisor. Refuses NaN and infinities."""
    low, high, unit = limits

    def parse(text):
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
        value = float(text)
        if not low <= value <= high:                # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {low:.10g} to {high:.10g} {unit}')
        return value + 0.0                          # no -0.0
    return parse


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        self.exit(2, 'error: ' + ' '.join(message.split()) + '\n')


def in_options(message):
    """The message of the advisor with the options instead of its parameter names."""
    fields = '|'.join(name for name in OPTIONS if '_' in name)          # "surface" is also a plain word
    return re.sub(rf'\b({fields})\b', lambda found: OPTIONS[found[1]], message)


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name}: {preset['description']}", WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [value options] [--json] | --all | --list-presets',
        description='Plan where a speaker stands: bass nulls from walls, floor and ceiling (SBIR) and the comb filter\n'
                    'of a workbench or desk. Read-only: plays no sound, writes no file, applies nothing.',
        epilog=f'presets (illustrative example values, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the starting values, see below (default: {DEFAULT_PRESET}, unless values are given)')
    start.add_argument('--all', action='store_true', help='plan every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--json', action='store_true', help='print JSON with the whole report of the advisor')

    def add_numbers(group, options):
        # Without a default, only the options that were given are in the result.
        for name, text in options.items():
            low, high, unit = advisor.LIMITS[name]
            group.add_argument(OPTIONS[name], dest=name, type=number((low, high, unit)), metavar=unit.upper(),
                               default=argparse.SUPPRESS, help=f'{text}; {low:.10g} to {high:.10g} {unit}')

    add_numbers(parser.add_argument_group('boundaries'), BOUNDARY_OPTIONS)
    bench = parser.add_argument_group('workbench or desk')
    add_numbers(bench, BENCH_OPTIONS)
    bench.add_argument(OPTIONS['surface'], dest='surface', choices=tuple(advisor.SURFACES), metavar='NAME',
                       default=argparse.SUPPRESS,
                       help=f"{', '.join(advisor.SURFACES)} (default: {advisor.DEFAULT_SURFACE})")
    add_numbers(parser.add_argument_group('air, subwoofer and limiter'), GENERAL_OPTIONS)
    return parser


def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, every, listing, as_json = (overrides.pop(name) for name in ('preset', 'all', 'list_presets', 'json'))
    if every or listing:
        if overrides:
            parser.error(f"{OPTIONS[next(iter(overrides))]}: cannot be combined with "
                         f"{'--all' if every else '--list-presets'}")
        if listing:
            print(list_presets(as_json))
            return 0
        result = build_all()
        print(as_json_text(result) if as_json else render_all(result))
        return result['exit_code']
    if preset is None and not overrides:
        preset = DEFAULT_PRESET
    try:
        plan = build_plan(preset, overrides)
    except advisor.SbirReflectionAdvisorError as error:
        parser.error(in_options(error.message))         # exits with 2
    print(as_json_text(plan) if as_json else render_text(plan))
    return plan['exit_code']


if __name__ == '__main__':
    sys.exit(main())
