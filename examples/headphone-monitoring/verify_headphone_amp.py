#!/usr/bin/env python3
"""Verify that a headphone amplifier fits a pair of headphones: damping factor, sensitivity unit, voltage and power
limit, headroom, hiss, and (if a session is stated) the noise dose.

Read-only and standard library only: nothing uses the network, plays sound or writes a file. The result is printed.

  python3 examples/headphone-monitoring/verify_headphone_amp.py
  python3 examples/headphone-monitoring/verify_headphone_amp.py --list-presets
  python3 examples/headphone-monitoring/verify_headphone_amp.py --preset iem-16-ohm-av-receiver \\
      --amp-output-impedance-ohm 1
  python3 examples/headphone-monitoring/verify_headphone_amp.py --headphone-impedance-ohm 300 --sensitivity-db 103 \\
      --sensitivity-unit db_per_vrms --amp-max-vrms 2 --json

The values of the presets are ILLUSTRATIVE and not measurements. Replace them with your own by the options.
Every figure and verdict comes from garage_audio.headphone_monitor_advisor, whose docstring has the formulas and limits.
The overall status is the worst status of the sections that were evaluated.

How the inputs are put together:
  * the values start from --preset, or from studio-80-ohm-dedicated-amp if none is given, and an option replaces one;
  * --sensitivity-unit needs --sensitivity-db, because the same number in the other unit is another pair of headphones.
    --sensitivity-db alone is read in the unit of the preset, and the report says which one that is;
  * --amp-max-power-mw is the power into these headphones. ``none`` removes the limit, so that only the voltage counts;
  * another --headphone-style drops the isolation of the preset, unless --passive-isolation-db is given as well.

The hearing dose is evaluated only if the preset has a session or if dose options are given. For a preset without a
session, --listening-level-dba, --session-minutes and --headphone-style are then all required. Without a session the
report says "not evaluated", and the status says nothing about the ears.

The advisor FAILs a headroom below 0 dB, a dose above 100 % and a level from 100 dBA. A low damping factor and hiss are
matters of sound and only WARN.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr.
Advisor: docs/headphone-monitor-advisor.md
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import headphone_monitor_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
DAY_MIN = 1440
SEVERITY = ('pass', 'warn', 'fail')
DRIVE, DOSE = 'headphone_drive', 'hearing_dose'
# Section: (title, name of the function of the advisor), in the order of the output.
SECTIONS = {DRIVE: ('Amplifier match', 'evaluate_headphone_drive'), DOSE: ('Hearing dose', 'evaluate_hearing_dose')}
DOSE_REQUIRED = ('listening_level_dba', 'session_minutes', 'headphone_style')

ILLUSTRATIVE_NOTE = ('The preset values are ILLUSTRATIVE: neither measurements nor data sheet values of a product. '
                     'Replace them with your own.')
NO_DOSE_NOTE = 'not evaluated, because no session is stated. The status says nothing about the ears.'
NOT_CHECKED_LABEL = 'NOT CHECKED by the advisor (only stated by the preset, no effect on the status)'
ADVISOR_LIMITS = (
    'The advisor takes one impedance for the headphones. It does not know the impedance curve, so it can warn of a '
    'changed frequency response but not say by how many dB or at which frequency.',
    'It has no current limit. A limited current counts only through the power into this load that you state; without '
    'that power, only the voltage is judged.',
    'It does not know the noise floor of the amplifier. Hiss is judged by the sensitivity of the headphones alone.',
    'It does not judge distortion, balanced outputs, gain settings, or the seal of pads and tips.',
    'It does not compare the target peak with the listening level. The target peak is what the amplifier has to '
    'reach for short peaks and not a level to listen at.',
    'The dose is that of the music alone. Shop noise and the rest of the day come on top.')

DEFAULT_PRESET = 'studio-80-ohm-dedicated-amp'
# ILLUSTRATIVE values, not measurements: the specs for the two functions, None for no session. 'stated' lists
# conditions that the advisor cannot judge.
PRESETS = {
    'studio-80-ohm-dedicated-amp': {
        'description': 'Closed-back 80 ohm studio headphones on a dedicated amplifier with a low output impedance, '
                       'for a quiet evening at the workbench.',
        DRIVE: {'headphone_impedance_ohm': 80.0, 'sensitivity_db': 96.0, 'sensitivity_unit': 'db_per_mw',
                'amp_output_impedance_ohm': 0.5, 'amp_max_vrms': 4.0, 'amp_max_power_mw': 200.0,
                'target_peak_spl_db': 110.0, 'driver_type': 'dynamic'},
        DOSE: {'listening_level_dba': 78.0, 'session_minutes': 120.0, 'headphone_style': 'closed_back',
               'ambient_shop_dba': 50.0},
        'stated': ['Impedance peak at the bass resonance: not known, and harmless with this output impedance'],
    },
    'planar-37-ohm-desktop-amp': {
        'description': 'Open-back planar magnetic headphones of low sensitivity on a strong desktop amplifier.',
        DRIVE: {'headphone_impedance_ohm': 37.0, 'sensitivity_db': 91.0, 'sensitivity_unit': 'db_per_mw',
                'amp_output_impedance_ohm': 1.0, 'amp_max_vrms': 5.0, 'amp_max_power_mw': 600.0,
                'target_peak_spl_db': 110.0, 'driver_type': 'planar'},
        DOSE: {'listening_level_dba': 76.0, 'session_minutes': 90.0, 'headphone_style': 'open_back',
               'ambient_shop_dba': 45.0},
        'stated': ['Leakage of the open back into the house: not known'],
    },
    'studio-250-ohm-usb-interface': {
        'description': 'Open-back 250 ohm studio headphones on the headphone output of a USB interface. The voltage '
                       'just reaches the target, with little to spare.',
        DRIVE: {'headphone_impedance_ohm': 250.0, 'sensitivity_db': 96.0, 'sensitivity_unit': 'db_per_mw',
                'amp_output_impedance_ohm': 10.0, 'amp_max_vrms': 1.7, 'target_peak_spl_db': 105.0,
                'driver_type': 'dynamic'},
        DOSE: {'listening_level_dba': 77.0, 'session_minutes': 120.0, 'headphone_style': 'open_back',
               'ambient_shop_dba': 48.0},
        'stated': ['Power into 250 ohm: not stated, so only the voltage is judged'],
    },
    'iem-16-ohm-av-receiver': {
        'description': 'Dynamic 16 ohm in-ear monitors on the headphone jack of an AV receiver, which feeds it from '
                       'the speaker amplifier through large resistors.',
        DRIVE: {'headphone_impedance_ohm': 16.0, 'sensitivity_db': 105.0, 'sensitivity_unit': 'db_per_mw',
                'amp_output_impedance_ohm': 120.0, 'amp_max_vrms': 5.0, 'target_peak_spl_db': 105.0,
                'driver_type': 'dynamic'},
        DOSE: None,
        'stated': ['Change of the frequency response: not known, it needs the impedance curve of the in-ear monitors'],
    },
    'multi-ba-iem-moderate-output': {
        'description': 'In-ear monitors with several balanced armatures and a crossover on a mixer output of moderate '
                       'output impedance.',
        DRIVE: {'headphone_impedance_ohm': 22.0, 'sensitivity_db': 108.0, 'sensitivity_unit': 'db_per_mw',
                'amp_output_impedance_ohm': 4.7, 'amp_max_vrms': 1.5, 'target_peak_spl_db': 105.0,
                'driver_type': 'balanced_armature'},
        DOSE: {'listening_level_dba': 75.0, 'session_minutes': 90.0, 'headphone_style': 'iem_foam',
               'ambient_shop_dba': 60.0, 'passive_isolation_db': 25.0},
        'stated': ['Impedance peaks and dips at the crossover: present, but their size is not known. Where the '
                   'impedance dips below 22 ohm, the damping factor is lower than the one reported'],
    },
    'sensitive-iem-hiss': {
        'description': 'Very sensitive in-ear monitors, with the sensitivity stated per volt, on a desktop amplifier. '
                       'The match is good, but the noise floor can be heard as hiss.',
        DRIVE: {'headphone_impedance_ohm': 32.0, 'sensitivity_db': 128.0, 'sensitivity_unit': 'db_per_vrms',
                'amp_output_impedance_ohm': 1.0, 'amp_max_vrms': 2.0, 'target_peak_spl_db': 105.0,
                'driver_type': 'dynamic'},
        DOSE: {'listening_level_dba': 72.0, 'session_minutes': 120.0, 'headphone_style': 'iem_silicone',
               'ambient_shop_dba': 50.0},
        'stated': ['Noise floor and gain setting of the amplifier: not known'],
    },
    'all-night-mixing-session': {
        'description': 'A good match of 32 ohm headphones and amplifier, but a mixing session of four and a half '
                       'hours at a moderate level.',
        DRIVE: {'headphone_impedance_ohm': 32.0, 'sensitivity_db': 100.0, 'sensitivity_unit': 'db_per_mw',
                'amp_output_impedance_ohm': 0.5, 'amp_max_vrms': 2.0, 'amp_max_power_mw': 100.0,
                'target_peak_spl_db': 110.0, 'driver_type': 'dynamic'},
        DOSE: {'listening_level_dba': 85.0, 'session_minutes': 270.0, 'headphone_style': 'closed_back',
               'ambient_shop_dba': 50.0},
        'stated': ['Noise during the working day before the session: not known'],
    },
    'high-z-300-ohm-bus-powered': {
        'description': 'Open-back 300 ohm headphones on a bus-powered USB interface with a small voltage swing.',
        DRIVE: {'headphone_impedance_ohm': 300.0, 'sensitivity_db': 97.0, 'sensitivity_unit': 'db_per_mw',
                'amp_output_impedance_ohm': 10.0, 'amp_max_vrms': 1.0, 'target_peak_spl_db': 105.0,
                'driver_type': 'dynamic'},
        DOSE: {'listening_level_dba': 74.0, 'session_minutes': 90.0, 'headphone_style': 'open_back',
               'ambient_shop_dba': 48.0},
        'stated': ['Power into 300 ohm: not stated, so only the voltage is judged'],
    },
    'insensitive-planar-dongle': {
        'description': 'Planar magnetic headphones of very low sensitivity on a small USB dongle. The voltage and the '
                       'power are both too low, and the power runs out first.',
        DRIVE: {'headphone_impedance_ohm': 37.0, 'sensitivity_db': 83.0, 'sensitivity_unit': 'db_per_mw',
                'amp_output_impedance_ohm': 10.0, 'amp_max_vrms': 2.0, 'amp_max_power_mw': 30.0,
                'target_peak_spl_db': 105.0, 'driver_type': 'planar'},
        DOSE: None,
        'stated': ['Current limit of the dongle: only stated as the power into this load'],
    },
    'loud-drum-practice': {
        'description': 'Drum practice with closed-back headphones. The amplifier has plenty of level, and the player '
                       'uses it for too long.',
        DRIVE: {'headphone_impedance_ohm': 64.0, 'sensitivity_db': 102.0, 'sensitivity_unit': 'db_per_mw',
                'amp_output_impedance_ohm': 2.0, 'amp_max_vrms': 3.0, 'amp_max_power_mw': 120.0,
                'target_peak_spl_db': 115.0, 'driver_type': 'dynamic'},
        DOSE: {'listening_level_dba': 94.0, 'session_minutes': 120.0, 'headphone_style': 'closed_back',
               'ambient_shop_dba': 85.0},
        'stated': ['Sound of the drums at the ear: only roughly stated as the shop noise, and not part of the dose'],
    },
}


class VerifyInputError(ValueError):
    """Options that do not go together."""


# ---- evaluation ----------------------------------------------------------------------------------
def option(name):
    return '--' + name.replace('_', '-')


def build_specs(preset, overrides):
    """({section: spec or None}, notes on the overrides). The preset itself is not changed."""
    source, notes = PRESETS[preset], []
    specs = {section: dict(source[section]) if source[section] else None for section in SECTIONS}
    drive = specs[DRIVE]
    if 'sensitivity_unit' in overrides and 'sensitivity_db' not in overrides:
        raise VerifyInputError('--sensitivity-unit: needs --sensitivity-db')
    if 'sensitivity_db' in overrides and 'sensitivity_unit' not in overrides:
        notes.append(f"--sensitivity-db is read as {drive['sensitivity_unit']}, the unit of the preset.")
    amp = [name for name in ('headphone_impedance_ohm', 'amp_output_impedance_ohm', 'amp_max_vrms')
           if name in overrides]
    if amp and 'amp_max_power_mw' in drive and 'amp_max_power_mw' not in overrides:
        notes.append(f"The power limit of {drive['amp_max_power_mw']:.10g} mW is still that of the preset, for its "
                     f"amplifier into {drive['headphone_impedance_ohm']:.10g} ohm. Give --amp-max-power-mw as well.")

    given = [name for name in overrides if FIELDS[name] == DOSE]
    if given and specs[DOSE] is None:
        missing = [option(name) for name in DOSE_REQUIRED if name not in overrides]
        if missing:
            raise VerifyInputError(f"{', '.join(map(option, given))}: preset {preset} has no session; add "
                                   + ' and '.join(missing))
        specs[DOSE] = {}
    dose = specs[DOSE]
    if (dose and overrides.get('headphone_style', dose['headphone_style']) != dose['headphone_style']
            and dose.pop('passive_isolation_db', None) is not None and 'passive_isolation_db' not in overrides):
        notes.append('The isolation of the preset was dropped, because it belongs to another headphone style. The '
                     'advisor takes its value for the new style.')
    for name, value in overrides.items():
        specs[FIELDS[name]][name] = value
    return specs, notes


def verify(preset=DEFAULT_PRESET, overrides=None):
    """The whole result as plain JSON data. Every number and every section status is the advisor's."""
    overrides = dict(overrides or {})
    specs, changes = build_specs(preset, overrides)
    reports = {section: None if specs[section] is None else getattr(advisor, function)(specs[section])
               for section, (_, function) in SECTIONS.items()}
    evaluated = {section: report for section, report in reports.items() if report is not None}
    overall = max((report['status'] for report in evaluated.values()), key=SEVERITY.index)
    issues = [{'section': section, **issue} for section, report in evaluated.items() for issue in report['issues']]
    issues.sort(key=lambda issue: SEVERITY.index(issue['severity']), reverse=True)     # stable: failures first
    advice = [issue['recommendation'] for issue in issues]
    advice += [text for report in evaluated.values() for text in report['recommendations']]
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'headphone_amp_verification', 'read_only': True,
        'preset': preset, 'description': PRESETS[preset]['description'],
        'status': overall.upper(), 'exit_code': 1 if overall == 'fail' else 0,
        'section_status': {section: report and report['status'].upper() for section, report in reports.items()},
        'overrides': overrides, 'inputs': specs, 'reports': reports, 'issues': issues,
        'recommendations': list(dict.fromkeys(text for text in advice if text)),
        'notes': {'illustrative': ILLUSTRATIVE_NOTE, 'changes': changes,
                  'not_checked': {'label': NOT_CHECKED_LABEL, 'conditions': list(PRESETS[preset]['stated'])},
                  'advisor_limits': list(ADVISOR_LIMITS), 'safety': advisor.SAFETY_NOTE}}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_on_hyphens=False)


def _cut(value, up=False):
    """Two decimals, cut to the cautious side as in the messages of the advisor: 2.999 must not read as 3.00."""
    return f'{(math.ceil if up else math.floor)(round(value * 100, 6)) / 100 + 0.0:.2f}'


def _duration(minutes):
    return 'more than a day' if minutes > DAY_MIN else f'{_cut(minutes)} min'


def _drive_rows(report):
    given, factor, by_power = report['inputs'], report['damping_factor'], report['power_limited_spl_db']
    power = given['amp_max_power_mw']
    return [
        ('Headphones', f"{given['headphone_impedance_ohm']:.10g} ohm, {given['driver_type']}"),
        ('Stated sensitivity', f"{given['sensitivity_db']:.10g} {given['sensitivity_unit']}"),
        ('Sensitivity', f"{report['sensitivity_db_per_mw']:.2f} dB/mW = {report['sensitivity_db_per_vrms']:.2f} "
                        'dB/Vrms'),
        ('Amplifier', f"{given['amp_max_vrms']:.10g} Vrms without a load, {given['amp_output_impedance_ohm']:.10g} ohm "
                      f"output impedance, {'no stated power limit' if power is None else f'{power:.10g} mW'}"),
        ('Damping factor', f"{'no limit' if factor is None else _cut(factor)} (1/8 rule: at least "
                           f'{advisor.MIN_DAMPING_FACTOR:g})'),
        ('Voltage at the load', f"{report['max_load_vrms']:.3f} Vrms, {report['divider_loss_db']:.2f} dB lost in the "
                                'output impedance'),
        ('Limit by voltage', f"{report['voltage_limited_spl_db']:.2f} dB SPL"),
        ('Limit by power', 'not stated' if by_power is None else f'{by_power:.2f} dB SPL'),
        ('Maximum SPL', f"{report['max_spl_db']:.2f} dB SPL, limited by {report['limited_by']}"),
        ('Target peak', f"{given['target_peak_spl_db']:.10g} dB SPL; needs "
                        f"{_cut(report['required_amp_vrms'], up=True)} Vrms from the amplifier and "
                        f"{_cut(report['required_power_mw'], up=True)} mW"),
        ('Headroom', f"{_cut(report['headroom_db'])} dB (fails below {advisor.MIN_HEADROOM_DB:g}, warns below "
                     f'{advisor.TARGET_HEADROOM_DB:g})')]


def _dose_rows(report):
    given = report['inputs']
    return [
        ('Session', f"{given['session_minutes']:.10g} min at {given['listening_level_dba']:.10g} dBA"),
        ('NIOSH dose', f"{_cut(report['niosh_dose_pct'], up=True)} % (fails above {advisor.MAX_DOSE_PCT:g}, warns "
                       f'above {advisor.TARGET_DOSE_PCT:g})'),
        ('Time at this level', f"{_duration(report['max_minutes_half_dose'])} to half the dose, "
                               f"{_duration(report['max_minutes_full_dose'])} to the full dose"),
        ('OSHA dose', f"{_cut(report['osha_dose_pct'], up=True)} % (only reported)"),
        ('Shop noise', f"{given['ambient_shop_dba']:.10g} dBA, less {given['passive_isolation_db']:.10g} dB of "
                       f"isolation ({given['headphone_style']}): {report['bleed_dba']:.2f} dBA at the ear"),
        ('Music above noise', f"{_cut(report['snr_db'])} dB (warns below {advisor.MIN_SNR_DB:g})")]


ROWS = {DRIVE: _drive_rows, DOSE: _dose_rows}


def _value_text(value):
    return 'none' if value is None else f'{value:.10g}' if isinstance(value, float) else value


def render_text(data):
    notes = data['notes']
    lines = ['Headphone and amplifier match', '', f"Preset: {data['preset']}", *_wrap(data['description'], '  '),
             *_wrap(notes['illustrative'], '  ')]
    if data['overrides']:
        lines.append('Overrides:')
        lines += [f'  {option(name)} = {_value_text(value)}' for name, value in data['overrides'].items()]
    for text in notes['changes']:
        lines += _wrap(text, '  Note: ', '    ')
    lines += ['', f"OVERALL STATUS: {data['status']}"]

    for section, (title, _) in SECTIONS.items():
        report = data['reports'][section]
        if report is None:
            lines += ['', *_wrap(f'{title}: {NO_DOSE_NOTE}')]
            continue
        lines += ['', f"{title}: {data['section_status'][section]}"]
        for label, value in ROWS[section](report):
            lines += _wrap(value, f'  {label:<21}', ' ' * 23)
        lines.append('  Checks:')
        for check in report['checks']:
            lines += _wrap(f"{check['status'].upper()}  {check['name']}: {check['message']}", '  - ', '    ')

    issues = [f"{issue['severity'].upper()}  {issue['section']}.{issue['check']}" for issue in data['issues']]
    for title, texts in (('Issues', issues), ('Recommendations', data['recommendations']),
                         (notes['not_checked']['label'], notes['not_checked']['conditions']),
                         ('Limits of the advisor', notes['advisor_limits']), ('Safety', [notes['safety']])):
        lines += ['', f'{title}:']
        for text in texts or ['none']:
            lines += _wrap(text, '  - ', '    ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit, none_allowed=False):
    """An argparse type: a finite decimal number within the limits of the advisor. Refuses NaN and infinities."""
    def parse(text):
        if none_allowed and text == 'none':
            return None
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
        value = float(text)
        if not limits[0] <= value <= limits[1]:     # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {limits[0]:.10g} to {limits[1]:.10g} {unit}')
        return value + 0.0                          # no -0.0
    return parse


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {line}\n')


def _numeric(limits, unit, metavar, text, **extra):
    return {'type': number(limits, unit, **extra), 'metavar': metavar,
            'help': f'{text} ({limits[0]:.10g} to {limits[1]:.10g} {unit})'}


_DRIVE_MAX, _DOSE_MAX = advisor.DRIVE_LIMITS, advisor.DOSE_LIMITS
# Section: {field of the advisor: arguments of its option}. The limits and choices are the advisor's.
OPTIONS = {
    DRIVE: {
        'headphone_impedance_ohm': _numeric(_DRIVE_MAX['headphone_impedance_ohm'], 'ohm', 'OHM',
                                            'impedance of the headphones'),
        'sensitivity_db': _numeric(_DRIVE_MAX['sensitivity_db'], 'dB', 'DB',
                                   'sensitivity of the headphones, in the unit of the preset unless '
                                   '--sensitivity-unit is given'),
        'sensitivity_unit': {'choices': advisor.SENSITIVITY_UNITS, 'help': 'needs --sensitivity-db'},
        'amp_output_impedance_ohm': _numeric(_DRIVE_MAX['amp_output_impedance_ohm'], 'ohm', 'OHM',
                                             'output impedance of the amplifier'),
        'amp_max_vrms': _numeric(_DRIVE_MAX['amp_max_vrms'], 'Vrms', 'VRMS',
                                 'largest voltage of the amplifier without a load'),
        'amp_max_power_mw': _numeric(_DRIVE_MAX['amp_max_power_mw'], 'mW', 'MW',
                                     'largest power into these headphones, or none for no stated limit',
                                     none_allowed=True),
        'target_peak_spl_db': _numeric(_DRIVE_MAX['target_peak_spl_db'], 'dB SPL', 'DB',
                                       'peak level that the amplifier has to reach'),
        'driver_type': {'choices': advisor.DRIVER_TYPES}},
    DOSE: {
        'listening_level_dba': _numeric(_DOSE_MAX['listening_level_dba'], 'dBA', 'DBA',
                                        'average level at the ear'),
        'session_minutes': _numeric(_DOSE_MAX['session_minutes'], 'min', 'MIN', 'listening time of one day'),
        'headphone_style': {'choices': tuple(advisor.STYLE_ISOLATION_DB)},
        'ambient_shop_dba': _numeric(_DOSE_MAX['ambient_shop_dba'], 'dBA', 'DBA', 'noise in the shop'),
        'passive_isolation_db': _numeric(_DOSE_MAX['passive_isolation_db'], 'dB', 'DB',
                                         'isolation of the headphones; by default that of the style')},
}
FIELDS = {name: section for section, options in OPTIONS.items() for name in options}


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name}: {preset['description']}", WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Verify that a headphone amplifier fits a pair of headphones.\n'
                    'Read-only: uses no network, plays nothing, writes no file.',
        epilog=f'presets (illustrative values, not measurements):\n{presets}\n\nlimits of the advisor:\n'
               + '\n'.join('\n'.join(_wrap(text, '  - ', '    ')) for text in ADVISOR_LIMITS)
               + '\n\nexit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    parser.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                        help=f'the starting values (default: {DEFAULT_PRESET})')
    parser.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--json', action='store_true', help='print JSON')
    for section, text in (
            (DRIVE, None),
            (DOSE, 'Evaluated only if the preset has a session or if these options are given. A preset\n'
                   'without a session needs ' + ', '.join(map(option, DOSE_REQUIRED[:2]))
                   + f'\nand {option(DOSE_REQUIRED[2])}.')):
        group = parser.add_argument_group(f'overrides: {SECTIONS[section][0]}', text)
        for name, arguments in OPTIONS[section].items():
            # SUPPRESS, because None is a value: --amp-max-power-mw none
            group.add_argument(option(name), default=argparse.SUPPRESS, **arguments)
    return parser


def list_presets(as_json):
    rows = []
    for name in PRESETS:
        data = verify(name)
        rows.append({'preset': name, 'status': data['status'], 'exit_code': data['exit_code'],
                     'section_status': data['section_status'], 'description': data['description']})
    if as_json:
        return json.dumps({'schema_version': SCHEMA_VERSION, 'kind': 'headphone_amp_presets',
                           'illustrative': ILLUSTRATIVE_NOTE, 'default': DEFAULT_PRESET, 'presets': rows},
                          indent=2, allow_nan=False)
    lines = _wrap(ILLUSTRATIVE_NOTE)
    for row in rows:
        default = ' (default)' if row['preset'] == DEFAULT_PRESET else ''
        lines += _wrap(f"{row['preset']} [{row['status']}]{default}: {row['description']}", '  ', '      ')
    return '\n'.join(lines)


def main(argv=None):
    parser = build_parser()
    args = vars(parser.parse_args(argv))
    overrides = {name: args[name] for name in FIELDS if name in args}
    if args['list_presets']:
        given = [option(name) for name in (['preset'] if args['preset'] else []) + list(overrides)]
        if given:
            parser.error(f"--list-presets: cannot be combined with {', '.join(given)}")
        print(list_presets(args['json']))
        return 0
    try:
        data = verify(args['preset'] or DEFAULT_PRESET, overrides)
    except (VerifyInputError, advisor.HeadphoneMonitorAdvisorError) as error:
        parser.error(str(error))
    print(json.dumps(data, indent=2, allow_nan=False) if args['json'] else render_text(data))
    return data['exit_code']


if __name__ == '__main__':
    sys.exit(main())
