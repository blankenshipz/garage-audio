#!/usr/bin/env python3
"""Amp Match Verifier: does one amplifier channel suit its speakers, their wiring and the speaker cable?

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied. The verdict is that
of garage_audio.amp_matching.evaluate_amp_matching, and audit_amp_matching_plan has to agree with it.

  python3 examples/amp-matching/verify_amp_match.py
  python3 examples/amp-matching/verify_amp_match.py --preset parallel-2ohm-overload --wiring series
  python3 examples/amp-matching/verify_amp_match.py --preset pro-pa-garage-mains --target-spl 100 --json

Presets, which are examples and not your system; replace their values with your own by the options:

* class-d-bookshelf (default): PASS. A small Class-D amplifier (50 W at 8 ohm, 80 W at 4 ohm) with two 8 ohm bookshelf
  speakers, one on each channel.
* pro-pa-garage-mains: PASS. A PA amplifier (500 W at 8 ohm, 800 W at 4 ohm) with one 8 ohm PA speaker on each channel.
* parallel-2ohm-overload: FAIL. What not to do: two 4 ohm speakers in parallel on one channel of a receiver that takes
  no less than 4 ohm. The load is 2 ohm, and 1.6 ohm at its lowest. It is a PASS with --wiring series.
* underpowered-clip-risk: WARN. An 18 W amplifier with insensitive speakers, asked for 82 dB SPL at 4 m. It clips on
  the peaks, which would also exceed the peak rating of the speakers. At 88 dB SPL even the average is too much for the
  amplifier, which is a FAIL.

Everything is for ONE channel: the ratings, the speakers and the level. A second channel is not added to the level.

Options that replace a value of the preset:

  --amp-watts-8ohm W       --speaker-rms-watts W       --wiring {parallel,series,series_parallel}
  --amp-watts-4ohm W       --speaker-impedance OHM     --speakers-per-string N   (only for series_parallel)
  --amp-min-impedance OHM  --speaker-min-impedance OHM --target-spl DB           (average level)
  --awg N                  --sensitivity DB            --distance M
  --cable-length M         --speaker-count N           --crest-factor DB

Other options: --preset NAME, --list-presets, --json, --help.

No preset states a minimum speaker impedance, so 0.8 times the nominal one is assumed until --speaker-min-impedance is
given. An amplifier with a minimum above 4 ohm has no 4 ohm rating: with such an --amp-min-impedance, the 4 ohm rating
of the preset is left out, and a note says so.

The status is the verdict of the advisor. It becomes a FAIL if the audit disagrees or a cross-check finds another
number. The cross-checks compare the same quantity in two other modules:

* cable: cabling_advisor.evaluate_speaker_run gets the gauge, the length, the impedance of the whole load and the
  damping factor at that load. Resistance and effective damping factor must match. Its own verdict is shown, but does
  not decide: it judges the loss at the minimum impedance, not at the nominal one.
* headroom: loudness_planner.compute_spl_budget gets the peak power that is safe for each speaker, after the cable.
  The headroom must match. It knows only one or two speakers.

A module that does not take the values is reported as not available, and does not count.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid or unfitting option, with one line on stderr.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import amp_matching as advisor  # noqa: E402
from garage_audio import cabling_advisor as cabling  # noqa: E402
from garage_audio import loudness_planner as loudness  # noqa: E402

SCHEMA_VERSION = 1
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}
DEFAULT_PRESET = 'class-d-bookshelf'
LOWEST_AMP_RATING_OHM = 4.0
RESISTANCE_TOLERANCE_OHM, DAMPING_TOLERANCE, HEADROOM_TOLERANCE_DB = 1e-5, 1e-4, 0.1

# Preset: what it is, and its values by the name of the option.
PRESETS = {
    'class-d-bookshelf': ('Small Class-D amplifier with one 8 ohm bookshelf speaker on each channel', {
        'amp_watts_8ohm': 50.0, 'amp_watts_4ohm': 80.0, 'amp_min_impedance': 4.0, 'speaker_rms_watts': 60.0,
        'speaker_impedance': 8.0, 'sensitivity': 87.0, 'speaker_count': 1, 'wiring': 'parallel', 'target_spl': 80.0,
        'distance': 2.5, 'crest_factor': 12.0, 'awg': 16, 'cable_length': 3.0}),
    'pro-pa-garage-mains': ('PA amplifier with one 8 ohm PA speaker on each channel', {
        'amp_watts_8ohm': 500.0, 'amp_watts_4ohm': 800.0, 'amp_min_impedance': 4.0, 'speaker_rms_watts': 350.0,
        'speaker_impedance': 8.0, 'sensitivity': 97.0, 'speaker_count': 1, 'wiring': 'parallel', 'target_spl': 95.0,
        'distance': 5.0, 'crest_factor': 12.0, 'awg': 12, 'cable_length': 10.0}),
    'parallel-2ohm-overload': ('UNSAFE example: two 4 ohm speakers in parallel on one channel of a 4 ohm receiver', {
        'amp_watts_8ohm': 100.0, 'amp_watts_4ohm': 160.0, 'amp_min_impedance': 4.0, 'speaker_rms_watts': 100.0,
        'speaker_impedance': 4.0, 'sensitivity': 89.0, 'speaker_count': 2, 'wiring': 'parallel', 'target_spl': 85.0,
        'distance': 3.0, 'crest_factor': 12.0, 'awg': 14, 'cable_length': 5.0}),
    'underpowered-clip-risk': ('18 W amplifier with insensitive speakers and a demanding target level', {
        'amp_watts_8ohm': 18.0, 'amp_watts_4ohm': 25.0, 'amp_min_impedance': 4.0, 'speaker_rms_watts': 60.0,
        'speaker_impedance': 8.0, 'sensitivity': 84.0, 'speaker_count': 1, 'wiring': 'parallel', 'target_spl': 82.0,
        'distance': 4.0, 'crest_factor': 12.0, 'awg': 16, 'cable_length': 5.0})}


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


def number(unit):
    return {'type': finite, 'metavar': unit}


COUNT = {'type': whole, 'metavar': 'N'}

# Option: (part of the plan, or None for the plan itself; its field there; arguments for argparse; help).
OPTIONS = {
    'amp_watts_8ohm': ('amplifier', 'rated_power_8ohm_w', number('W'), 'power of one channel at 8 ohm'),
    'amp_watts_4ohm': ('amplifier', 'rated_power_4ohm_w', number('W'), 'power of one channel at 4 ohm'),
    'amp_min_impedance': ('amplifier', 'min_rated_impedance_ohm', number('OHM'), 'lowest load the amplifier takes'),
    'speaker_rms_watts': ('speaker', 'rms_power_w', number('W'), 'continuous rating of one speaker'),
    'speaker_impedance': ('speaker', 'nominal_impedance_ohm', number('OHM'), 'nominal impedance of one speaker'),
    'speaker_min_impedance': ('speaker', 'min_impedance_ohm', number('OHM'),
                              'lowest impedance of one speaker (default: '
                              f'{advisor.MIN_IMPEDANCE_RATIO:g} times the nominal one)'),
    'sensitivity': ('speaker', 'sensitivity_db_1w1m', number('DB'), 'of one speaker, in dB at 1 W and 1 m'),
    'speaker_count': ('speaker', 'count', COUNT, 'speakers on one channel'),
    'wiring': (None, 'wiring', {'choices': ('parallel', 'series', 'series_parallel')}, 'how they are connected'),
    'speakers_per_string': (None, 'speakers_per_string', COUNT, 'speakers in series in each string, only for '
                            f'series_parallel (default: {advisor.DEFAULT_SPEAKERS_PER_STRING})'),
    'target_spl': (None, 'target_spl_db', number('DB'), 'wanted average level at the listener, in dB SPL'),
    'distance': (None, 'distance_m', number('M'), 'from the speakers to the listener, in metres'),
    'crest_factor': (None, 'crest_factor_db', number('DB'), 'how far the peaks are above the average'),
    'awg': ('cable', 'awg', COUNT, 'gauge of the speaker cable; a smaller number is thicker'),
    'cable_length': ('cable', 'length', number('M'), 'length of the speaker cable, one way, in metres')}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def flag(name):
    return '--' + name.replace('_', '-')


def build_parser():
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset NAME] [options] | --list-presets    (see --help)',
                    epilog='Read-only: nothing is played, written or applied. Exit status: 0 PASS or WARN, 1 FAIL, '
                           '2 invalid or unfitting option.')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), help=f'the system to start from (default: {DEFAULT_PRESET})')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their results')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of the text')
    group = parser.add_argument_group('values that replace those of the preset, for one channel')
    for name, (_, _, arguments, text) in OPTIONS.items():
        # Without a default, only the options that were given are in the result.
        group.add_argument(flag(name), default=argparse.SUPPRESS, help=text, **arguments)
    return parser


def in_options(message):
    """The message of the advisor with the names of the options instead of those of its fields."""
    names = {field: flag(name) for name, (_, field, _, _) in OPTIONS.items()}
    fields = '|'.join(sorted(names, key=len, reverse=True))
    return re.sub(rf'(?:\b(?:amplifier|cable|speakers\[0\])\.)?\b({fields})\b', lambda found: names[found[1]], message)


# ---- judgement -----------------------------------------------------------------------------------
def build_values(preset, overrides):
    """({option: value}, notes) of a preset with the options that were given."""
    values, notes = {**PRESETS[preset][1], **overrides}, []
    if values['amp_min_impedance'] > LOWEST_AMP_RATING_OHM and 'amp_watts_4ohm' not in overrides:
        del values['amp_watts_4ohm']
        notes.append('The 4 ohm rating of the preset was left out, because the amplifier takes no load that low.')
    return {name: values[name] for name in OPTIONS if name in values}, notes


def build_plan(values):
    """The arguments of evaluate_amp_matching."""
    plan = {'amplifier': {}, 'speaker': {}, 'cable': {}}
    for name, value in values.items():
        part, field, _, _ = OPTIONS[name]
        (plan if part is None else plan[part])[field] = value
    plan['speakers'] = [plan.pop('speaker')]
    return plan


def compare_wirings(plan):
    """The load of the same speakers under every wiring that is possible; [] for a single speaker."""
    if plan['speakers'][0]['count'] < 2:
        return []
    rows = []
    for wiring in OPTIONS['wiring'][2]['choices']:
        per_string = plan.get('speakers_per_string') if wiring == 'series_parallel' else None
        try:
            report = advisor.calculate_speaker_load(plan['speakers'], wiring, per_string,
                                                    plan['amplifier']['min_rated_impedance_ohm'])
        except advisor.AmpMatchingError:
            continue        # this number of speakers cannot be split into strings
        rows.append({'selected': wiring == plan['wiring'], 'verdict': report['verdict'],
                     **{name: report['load'][name] for name in (
                         'wiring', 'speakers_per_string', 'nominal_impedance_ohm', 'min_impedance_ohm',
                         'overload_severity')}})
    return rows


def cross_check_cable(report):
    load, cable = report['load'], report['cable']
    try:
        run = cabling.evaluate_speaker_run({
            'awg': cable['awg'], 'conductor': cable['conductor_material'], 'length_m': cable['length_m'],
            'nominal_impedance_ohm': load['nominal_impedance_ohm'], 'min_impedance_ohm': load['min_impedance_ohm'],
            'amp_damping_factor': load['nominal_impedance_ohm'] / cable['amp_output_impedance_ohm']})
    except cabling.CablingAdvisorError as error:
        return {'available': False, 'reason': str(error)}
    agrees = (math.isclose(run['round_trip_resistance_ohm'], cable['resistance_ohm'], rel_tol=0,
                           abs_tol=RESISTANCE_TOLERANCE_OHM)
              and math.isclose(run['damping_factor_speaker'], cable['effective_damping_factor'],
                               rel_tol=DAMPING_TOLERANCE))
    return {'available': True, 'agrees': agrees, 'verdict': run['verdict'],
            **{name: run[name] for name in ('round_trip_resistance_ohm', 'damping_factor_speaker', 'loss_db_min',
                                            'recommended_copper_awg')}}


def cross_check_headroom(report):
    room, count = report['spl'], report['load']['speaker_count']
    speaker = report['power']['speakers'][0]
    try:
        budget = loudness.compute_spl_budget(
            sensitivity_db_1w1m=speaker['sensitivity_db_1w1m'],
            amp_power_watts=report['power']['safe_peak_power_w'] / count, distance_m=room['distance_m'],
            speaker_count=count, crest_factor_db=room['crest_factor_db'], target_avg_spl_db=room['target_spl_db'],
            thermal_power_limit_watts=speaker['rms_power_w'])
    except loudness.LoudnessError as error:
        return {'available': False, 'reason': str(error)}
    agrees = math.isclose(budget['headroom_margin_db'], room['headroom_db'], rel_tol=0,
                          abs_tol=HEADROOM_TOLERANCE_DB)
    return {'available': True, 'agrees': agrees,
            **{name: budget[name] for name in ('headroom_margin_db', 'thermal_margin_db', 'clipping_risk')}}


def audit_agrees(report, audit):
    """The audit has the same checks, after one of its own for the structure of the plan."""
    return audit['verdict'] == report['verdict'] and audit['checks'][1:] == report['checks']


def verify(preset, overrides):
    """The whole report, ready for JSON."""
    values, notes = build_values(preset, overrides)
    plan = build_plan(values)
    report = advisor.evaluate_amp_matching(**plan)
    audit = advisor.audit_amp_matching_plan(report)
    agrees = audit_agrees(report, audit)
    cross_checks = {'cable': cross_check_cable(report), 'headroom': cross_check_headroom(report)}
    confirmed = agrees and all(check.get('agrees', True) for check in cross_checks.values())
    status = STATUS_OF.get(report['verdict'], 'FAIL') if confirmed else 'FAIL'
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, 'description': PRESETS[preset][0], 'applied': False,
            'status': status, 'exit_code': 1 if status == 'FAIL' else 0, 'overrides': overrides, 'inputs': values,
            'advisor': report, 'wiring_comparison': compare_wirings(plan),
            'audit': {'verdict': audit['verdict'], 'agrees': agrees, 'violations': audit['violations'],
                      'warnings': audit['warnings']},
            'cross_checks': cross_checks, 'notes': notes, 'safety_note': advisor.SAFETY_RULE}


# ---- text ----------------------------------------------------------------------------------------
def plain(value):
    """A value with all of its digits: 4.0000001 must not read as 4."""
    return str(value).removesuffix('.0')


def rows_as_lines(rows):
    return [f'  {label + ":":<25}{text}' for label, text in rows]


def figure_lines(report):
    load, power, level, cable = (report[name] for name in ('load', 'power', 'spl', 'cable'))
    speaker = power['speakers'][0]
    assumed = ' (assumed)' if load['min_impedance_assumed'] else ''
    return [
        'Load:', *rows_as_lines([
            ('Wiring', f"{load['wiring']}, speakers: {load['speaker_count']}"),
            ('Nominal impedance', f"{load['nominal_impedance_ohm']:.2f} ohm"),
            ('Minimum impedance', f"{load['min_impedance_ohm']:.2f} ohm{assumed}"),
            ('Amplifier minimum', f"{load['amp_min_impedance_ohm']:.2f} ohm"),
            ('Overload severity', load['overload_severity'])]),
        '', 'Power:', *rows_as_lines([
            ('Amplifier delivers', f"{power['amp_power_w']:.1f} W (limited by: {power['limited_by']})"),
            ('Speakers receive', f"{power['speaker_power_w']:.1f} W together, "
                                 f"{speaker['available_power_w']:.1f} W each"),
            ('Speaker rating', f"{speaker['rms_power_w']:.1f} W continuous each"),
            ('Power ratio', f"{speaker['power_ratio']:.2f} times the rating"),
            ('Needed for the target', f"{power['required_average_power_w']:.1f} W average, "
                                      f"{power['required_peak_power_w']:.1f} W on peaks")]),
        '', f"Level at {plain(level['distance_m'])} m:", *rows_as_lines([
            ('Target', f"{plain(level['target_spl_db'])} dB SPL average, "
                       f"{plain(level['target_spl_db'] + level['crest_factor_db'])} dB on peaks"),
            ('Loudest average', f"{level['max_average_spl_db']:.1f} dB SPL"),
            ('Loudest peaks', f"{level['peak_spl_db']:.1f} dB SPL"),
            ('Headroom', f"{level['headroom_db']:+.1f} dB")]),
        '', 'Cable:', *rows_as_lines([
            ('Run', f"{cable['awg']} AWG {cable['conductor_material']}, {plain(cable['length_m'])} m one way"),
            ('Resistance', f"{cable['resistance_ohm']:.3f} ohm, {cable['resistance_pct_of_load']:.1f} % of the load"),
            ('Loss', f"{cable['power_loss_db']:.2f} dB"),
            ('Damping factor', f"{cable['effective_damping_factor']:.1f} at the speakers")])]


def wiring_lines(rows):
    lines = ['', 'The same speakers, wired differently (> is the selected one):',
             f"    {'Wiring':<34}{'Nominal':>12}{'Minimum':>12}  {'Overload':<15}Load"]
    for row in rows:
        name = row['wiring']
        if name == 'series_parallel':
            name += f" ({row['speakers_per_string']} per string)"
        lines.append(f"  {'>' if row['selected'] else ' '} {name:<34}{row['nominal_impedance_ohm']:>8.2f} ohm"
                     f"{row['min_impedance_ohm']:>8.2f} ohm  {row['overload_severity']:<15}"
                     f"{STATUS_OF.get(row['verdict'], 'FAIL')}")
    return lines


def cross_check_lines(checks):
    lines = []
    for name, check in checks.items():
        if not check['available']:
            text = f"not available ({check['reason']})"
        elif name == 'cable':
            text = (f"{check['round_trip_resistance_ohm']:.3f} ohm by cabling_advisor, whose verdict is "
                    f"{check['verdict']}")
        else:
            text = f"{check['headroom_margin_db']:+.1f} dB by loudness_planner"
        mark = {True: 'AGREES', False: 'DIFFERS', None: 'SKIPPED'}[check.get('agrees')]
        lines.append(f'  [{mark}] {name}: {text}')
    return lines


def as_text(result):
    report = result['advisor']
    lines = [f"Amp Match Check: {result['preset']}", result['description'], '', 'Inputs, for one channel:',
             *rows_as_lines([(flag(name)[2:], plain(value) + ('   (given)' if name in result['overrides'] else ''))
                             for name, value in result['inputs'].items()]),
             '', *figure_lines(report)]
    if result['wiring_comparison']:
        lines += wiring_lines(result['wiring_comparison'])
    lines += ['', 'Checks:', *(f"  [{check['status'].upper()}] {check['name']}: {check['message']}"
                               for check in report['checks'])]
    for name in ('violations', 'warnings', 'recommendations'):
        lines += ['', f'{name.capitalize()}:', *([f'  - {text}' for text in report[name]] or ['  none'])]
    if result['notes']:
        lines += ['', 'Notes:', *(f'  - {text}' for text in result['notes'])]
    audit = result['audit']
    lines += ['', 'Cross-checks:',
              f"  [{'AGREES' if audit['agrees'] else 'DIFFERS'}] audit: the verdict of the audit is {audit['verdict']}",
              *cross_check_lines(result['cross_checks'])]
    return '\n'.join([*lines, '', f"Safety note: {result['safety_note']}", f"Result: {result['status']}"])


def list_presets(as_json):
    presets = [{'preset': name, 'description': description, 'default': name == DEFAULT_PRESET,
                'status': verify(name, {})['status']} for name, (description, _) in PRESETS.items()]
    if as_json:
        return json.dumps({'schema_version': SCHEMA_VERSION, 'presets': presets}, indent=2, allow_nan=False)
    return '\n'.join(f"{item['preset']:<24}{item['status']:<6}{item['description']}"
                     + (' (default)' if item['default'] else '') for item in presets)


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, listing, as_json = (overrides.pop(name) for name in ('preset', 'list_presets', 'json'))
    if listing:
        if overrides:
            parser.error(f'{flag(next(iter(overrides)))}: does not apply to --list-presets')
        print(list_presets(as_json))
        return 0
    try:
        result = verify(preset or DEFAULT_PRESET, overrides)
    except advisor.AmpMatchingError as error:
        parser.error(in_options(error.message))     # exits with 2
    print(json.dumps(result, indent=2, allow_nan=False) if as_json else as_text(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
