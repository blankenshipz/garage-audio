#!/usr/bin/env python3
"""Workbench Hearing-Dose Budget Calculator: headphone drive, hearing dose and nearfield monitors on a workbench.

Read-only and standard library only: no network, no file writes, no audio device. Every verdict is one of
garage_audio.headphone_monitor_advisor. The whole plan goes through its audit, and each section is evaluated once more
on its own. If the two do not agree, the result is a FAIL.

  python3 examples/headphone-workbench/workbench_hearing_budget.py
  python3 examples/headphone-workbench/workbench_hearing_budget.py --preset sundara-umc1820 --hours 3 --ambient-dba 80
  python3 examples/headphone-workbench/workbench_hearing_budget.py --preset nearfield-bench-shopvac --format json

The values of the presets are stated examples: neither measurements nor data sheet values of these products. Replace
them with your own. An option replaces one value of the preset, and an option for a section that the preset does not
have is refused.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid option or value.
Advisor: docs/headphone-monitor-advisor.md
"""
import argparse
import copy
import json
import math
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import headphone_monitor_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}    # any other word of the advisor is a FAIL
DRIVE, DOSE, BENCH = 'headphone_drive', 'hearing_dose', 'nearfield_workbench'
EVALUATE = {DRIVE: 'evaluate_headphone_drive', DOSE: 'evaluate_hearing_dose', BENCH: 'plan_nearfield_workbench'}
LIMITS = {DRIVE: advisor.DRIVE_LIMITS, DOSE: advisor.DOSE_LIMITS, BENCH: advisor.WORKBENCH_LIMITS}
DAY_MIN = 1440

DEFAULT_PRESET = 'hd650-scarlett'
PRESETS = {
    'hd650-scarlett': {
        'about': 'open-back 300 ohm dynamic headphones on the headphone output of a USB audio interface',
        'plan': {
            DRIVE: {'headphone_impedance_ohm': 300.0, 'sensitivity_db': 97.8, 'sensitivity_unit': 'db_per_mw',
                    'amp_output_impedance_ohm': 10.0, 'amp_max_vrms': 1.7, 'target_peak_spl_db': 105.0,
                    'driver_type': 'dynamic'},
            DOSE: {'listening_level_dba': 78.0, 'session_minutes': 120.0, 'headphone_style': 'open_back',
                   'ambient_shop_dba': 55.0}}},
    'sundara-umc1820': {
        'about': 'open-back planar magnetic headphones on the headphone output of a multi-channel USB interface',
        'plan': {
            DRIVE: {'headphone_impedance_ohm': 37.0, 'sensitivity_db': 94.0, 'sensitivity_unit': 'db_per_mw',
                    'amp_output_impedance_ohm': 22.0, 'amp_max_vrms': 2.0, 'target_peak_spl_db': 105.0,
                    'driver_type': 'planar'},
            DOSE: {'listening_level_dba': 80.0, 'session_minutes': 90.0, 'headphone_style': 'open_back',
                   'ambient_shop_dba': 60.0}}},
    'nearfield-bench-shopvac': {
        'about': 'nearfield monitors on a workbench while a shop vacuum runs',
        'plan': {
            # The advisor needs a headphone style. Open-back with 0 dB of isolation is an uncovered ear.
            DOSE: {'listening_level_dba': 76.0, 'session_minutes': 120.0, 'headphone_style': 'open_back',
                   'passive_isolation_db': 0.0, 'ambient_shop_dba': 85.0},
            BENCH: {'listening_distance_m': 0.9, 'desk_to_tweeter_m': 0.25, 'desk_to_ear_m': 0.45,
                    'driver_spacing_mm': 130.0, 'monitor_spacing_m': 0.9}}},
}
# Option: (section, field of the advisor, unit, help). The limits are those of the advisor.
NUMBERS = {
    'level_dba': (DOSE, 'listening_level_dba', 'dBA', 'average listening level at the ear'),
    'ambient_dba': (DOSE, 'ambient_shop_dba', 'dBA', 'noise in the shop'),
    'isolation_db': (DOSE, 'passive_isolation_db', 'dB', 'isolation of the headphones; by default that '
                     'of the style; not for monitors'),
    'impedance_ohm': (DRIVE, 'headphone_impedance_ohm', 'ohm', 'impedance of the headphones'),
    'sensitivity_db': (DRIVE, 'sensitivity_db', 'dB', 'sensitivity of the headphones, per mW unless '
                       '--sensitivity-unit says otherwise'),
    'amp_output_impedance_ohm': (DRIVE, 'amp_output_impedance_ohm', 'ohm', 'output impedance of the amplifier'),
    'amp_max_vrms': (DRIVE, 'amp_max_vrms', 'Vrms', 'largest voltage of the amplifier without a load'),
    'amp_max_power_mw': (DRIVE, 'amp_max_power_mw', 'mW', 'largest power into these headphones, if it is limited'),
    'target_peak_spl': (DRIVE, 'target_peak_spl_db', 'dB SPL', 'peak level that the amplifier has to reach'),
    'distance_m': (BENCH, 'listening_distance_m', 'm', 'from a monitor to the listener; does not move the monitors'),
    'monitor_spacing_m': (BENCH, 'monitor_spacing_m', 'm', 'from one monitor to the other'),
    'tweeter_height_m': (BENCH, 'desk_to_tweeter_m', 'm', 'tweeter above the desk'),
    'ear_height_m': (BENCH, 'desk_to_ear_m', 'm', 'ear above the desk'),
    'driver_spacing_mm': (BENCH, 'driver_spacing_mm', 'mm', 'from the centre of the woofer to that of the tweeter'),
}
CHOICES = {
    'style': (DOSE, 'headphone_style', tuple(advisor.STYLE_ISOLATION_DB), 'headphone style; not for monitors'),
    'driver_type': (DRIVE, 'driver_type', advisor.DRIVER_TYPES, 'driver of the headphones'),
    'sensitivity_unit': (DRIVE, 'sensitivity_unit', advisor.SENSITIVITY_UNITS, 'needs --sensitivity-db'),
}
WORN_ONLY = ('style', 'isolation_db')       # meaningless without headphones
VALUES_NOTE = ('The values of the preset are stated examples: neither measurements nor data sheet values. Replace them '
               'with your own.')
DOSE_NOTE = 'The dose is that of the music alone. Shop noise and the rest of the day come on top.'
MONITOR_NOTE = ('Nobody wears headphones here: open_back with 0 dB of isolation stands for an uncovered ear, so the '
                'shop noise reaches it in full.')


# ---- status --------------------------------------------------------------------------------------
def to_status(word):
    """PASS, WARN or FAIL for a word of the advisor. An unknown one is a FAIL."""
    return STATUS_OF.get(word, 'FAIL') if isinstance(word, str) else 'FAIL'


def worst(statuses):
    """The worst status. Nothing to judge, or an unknown status, is a FAIL."""
    statuses = list(statuses)
    if not statuses or any(status not in STATUSES for status in statuses):
        return 'FAIL'
    return max(statuses, key=STATUSES.index)


def report_status(report):
    """The status of a report of the advisor, from both of its verdict words."""
    return worst(to_status(report.get(name)) for name in ('status', 'verdict'))


def exit_code(status):
    return 0 if status in ('PASS', 'WARN') else 1


# ---- plan ----------------------------------------------------------------------------------------
def flag(name):
    return '--' + name.replace('_', '-')


def build_plan(preset, overrides):
    """The plan of a preset with the given options. ValueError if an option does not fit."""
    plan = copy.deepcopy(PRESETS[preset]['plan'])
    given = {name: value for name, value in overrides.items() if value is not None}
    if 'sensitivity_unit' in given and 'sensitivity_db' not in given:
        raise ValueError('--sensitivity-unit: needs --sensitivity-db')
    if 'style' in given and DRIVE in plan:
        plan[DOSE].pop('passive_isolation_db', None)    # that of the new style
    for name, value in given.items():
        section, field = (DOSE, 'session_minutes') if name == 'minutes' else (NUMBERS.get(name) or CHOICES[name])[:2]
        if section not in plan:
            raise ValueError(f'{flag(name)}: preset {preset} has no {section} section')
        if name in WORN_ONLY and DRIVE not in plan:
            raise ValueError(f'{flag(name)}: preset {preset} has no headphones')
        plan[section][field] = value
    return plan


def evaluate(preset, **overrides):
    """The whole report. A value that the advisor refuses raises its error, so that it is no FAIL of the plan."""
    plan = build_plan(preset, overrides)
    reports = {name: getattr(advisor, EVALUATE[name])(section) for name, section in plan.items()}
    audit = advisor.audit_headphone_monitor_plan(plan)
    audited = audit.get('sections') or {}
    agrees = {name: audited.get(name) == report for name, report in reports.items()}
    section_status = {name: report_status(report) if agrees[name] else 'FAIL' for name, report in reports.items()}
    notes = [VALUES_NOTE, DOSE_NOTE, *([] if DRIVE in plan else [MONITOR_NOTE])]
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'preset': preset, 'about': PRESETS[preset]['about'], 'notes': notes, 'inputs': plan,
            'status': worst([report_status(audit), *section_status.values()]), 'section_status': section_status,
            'cross_check': agrees, 'reports': reports,
            # Its sections are left out, because the cross-check compared them with the reports above.
            'audit': {name: value for name, value in audit.items() if name != 'sections'}}


# ---- output --------------------------------------------------------------------------------------
def shown(value, unit=''):
    return 'none' if value is None else f'{value:.2f}'.rstrip('0').rstrip('.') + (unit and f' {unit}')


def cut(value, unit, up=False):
    """Cut to the cautious side, as in the messages of the advisor: 2.999 dB of headroom must not read as 3 dB."""
    return shown((math.ceil if up else math.floor)(round(value * 100, 6)) / 100, unit)


def duration(minutes):
    return 'more than a day' if minutes > DAY_MIN else shown(minutes, 'min')


def drive_rows(report):
    given, factor = report['inputs'], report['damping_factor']
    return [
        ('Headphones', f"{shown(given['headphone_impedance_ohm'], 'ohm')}, {given['driver_type']}, "
                       f"{shown(report['sensitivity_db_per_mw'], 'dB/mW')}"),
        ('Amplifier', f"{shown(given['amp_max_vrms'], 'Vrms')}, {shown(given['amp_output_impedance_ohm'], 'ohm')} "
                      'output impedance'),
        ('Maximum level', f"{shown(report['max_spl_db'], 'dB SPL')}, limited by {report['limited_by']}"),
        ('Headroom', f"{cut(report['headroom_db'], 'dB')} above the target of "
                     f"{shown(given['target_peak_spl_db'], 'dB SPL')}"),
        ('Damping factor', f"{'no limit' if factor is None else shown(factor)} (1/8 rule: at least "
                           f'{advisor.MIN_DAMPING_FACTOR:g})')]


def dose_rows(report):
    given = report['inputs']
    return [
        ('Session', f"{shown(given['session_minutes'], 'min')} at {shown(given['listening_level_dba'], 'dBA')}"),
        ('NIOSH dose', f"{cut(report['niosh_dose_pct'], '%', up=True)}; 100 % after "
                       f"{duration(report['niosh_allowed_minutes'])}"),
        ('OSHA dose', f"{cut(report['osha_dose_pct'], '%', up=True)}; 100 % after "
                      f"{duration(report['osha_allowed_minutes'])} (only reported)"),
        ('Time budget', f"{duration(report['max_minutes_half_dose'])} to 50 % and "
                        f"{duration(report['max_minutes_full_dose'])} to 100 % of the NIOSH dose; "
                        f'play cap {advisor.PLAY_CAP_MIN:g} min'),
        ('Shop noise', f"{shown(given['ambient_shop_dba'], 'dBA')}, {shown(report['bleed_dba'], 'dBA')} at the ear; "
                       f"music minus noise {shown(report['snr_db'], 'dB')}")]


def bench_rows(report):
    given, tilt = report['inputs'], report['tweeter_tilt_deg']
    return [
        ('Desk bounce', f"first notch {shown(report['first_notch_hz'], 'Hz')}, first peak "
                        f"{shown(report['first_peak_hz'], 'Hz')}, path difference {report['path_difference_m']:.3f} m"),
        ('Distance', f"{shown(given['listening_distance_m'], 'm')}; the drivers need "
                     f"{shown(report['min_integration_distance_m'], 'm')} or more"),
        ('Tweeter tilt', f"{shown(abs(tilt), 'degrees')} {'up' if tilt >= 0 else 'down'}"),
        ('Stereo triangle', f"monitors {shown(given['monitor_spacing_m'], 'm')} apart, "
                            f"{shown(report['stereo_ratio'])} times the distance")]


ROWS = {DRIVE: ('Headphone drive', drive_rows), DOSE: ('Hearing dose', dose_rows),
        BENCH: ('Nearfield workbench', bench_rows)}


def as_table(result):
    lines = ['Workbench hearing-dose budget', f"Preset: {result['preset']} ({result['about']})"]
    for name, report in result['reports'].items():
        title, rows = ROWS[name]
        lines += ['', f"[{result['section_status'][name]}] {title}"]
        lines += [f'  {label:<16} {text}' for label, text in rows(report)]
        lines += [f"  {to_status(check['status'])}  {check['name']}: {check['message']}" for check in report['checks']]
        if not result['cross_check'][name]:
            lines.append('  FAIL  cross_check: the audit and the advisor function do not agree')
    advice = result['audit'].get('recommendations') or ['none']
    lines += ['', 'Recommendations:', *(f'  - {text}' for text in advice)]
    lines += ['', 'Notes:', *(f'  - {text}' for text in (*result['notes'], advisor.SAFETY_NOTE))]
    return '\n'.join([*lines, '', f"Overall verdict: {result['status']}"])


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit, factor=1):
    """An argparse type for a finite number within the limits of the advisor, which apply after ``factor``."""
    low, high = limits

    def parse(text):
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
        if not low <= value * factor <= high:
            raise argparse.ArgumentTypeError(f'must be from {low / factor:.4g} to {high / factor:.10g} {unit}')
        return value * factor
    return parse


def build_parser():
    listed = '\n'.join(f"  {name}{' (default)' if name == DEFAULT_PRESET else ''}\n      {preset['about']}"
                       for name, preset in PRESETS.items())
    parser = argparse.ArgumentParser(
        description=__doc__.split('\n\n')[0], allow_abbrev=False, usage='%(prog)s [options]    (see --help)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f'presets:\n{listed}\n\n{VALUES_NOTE}\nAn option replaces one value of the preset. One for a section '
               'that the preset does not have is refused.\n\nExit status: 0 PASS or WARN, 1 FAIL, 2 invalid option or '
               'value.')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET, metavar='NAME',
                        help='one of the presets below')
    parser.add_argument('--format', choices=('table', 'json'), default='table', help='table unless given')
    parser.add_argument('--json', action='store_const', const='json', dest='format', help='same as --format json')

    groups = {DOSE: parser.add_argument_group('hearing dose'),
              DRIVE: parser.add_argument_group('headphone drive (presets with headphones)'),
              BENCH: parser.add_argument_group('nearfield workbench (presets with monitors)')}
    session, limits = groups[DOSE].add_mutually_exclusive_group(), advisor.DOSE_LIMITS['session_minutes']
    session.add_argument('--hours', type=number(limits, 'h', 60), dest='minutes', metavar='H',
                         help='listening time of one day in hours')
    session.add_argument('--minutes', type=number(limits, 'min'), metavar='MIN', help='the same in minutes')
    for name, (section, field, unit, text) in NUMBERS.items():
        low, high = LIMITS[section][field]
        groups[section].add_argument(flag(name), type=number((low, high), unit), metavar='N',
                                     help=f'{text} ({low:g} to {high:g} {unit})')
    for name, (section, _, allowed, text) in CHOICES.items():
        groups[section].add_argument(flag(name), choices=allowed, metavar='NAME', help=f"{text}: {', '.join(allowed)}")
    return parser


def main(argv=None):
    parser = build_parser()
    options = vars(parser.parse_args(argv))
    preset, output = options.pop('preset'), options.pop('format')
    try:
        result = evaluate(preset, **options)
        text = json.dumps(result, indent=2, allow_nan=False) if output == 'json' else as_table(result)
    except ValueError as error:             # also the error of the advisor
        parser.error(str(error))            # exits with 2
    except Exception as error:              # fail closed, without a traceback
        parser.error(f'the plan could not be evaluated ({type(error).__name__})')
    try:
        print(text, flush=True)
    except BrokenPipeError:                 # the reader, like head, has stopped; the verdict still counts
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return exit_code(result['status'])


if __name__ == '__main__':
    sys.exit(main())
