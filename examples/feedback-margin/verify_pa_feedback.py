#!/usr/bin/env python3
"""Verify that a workshop PA has enough gain before feedback: microphone, loudspeaker, open microphones and room.

Read-only and standard library only: nothing uses the network, plays sound, writes a file or applies a setting.

  python3 examples/feedback-margin/verify_pa_feedback.py
  python3 examples/feedback-margin/verify_pa_feedback.py --list-presets
  python3 examples/feedback-margin/verify_pa_feedback.py --all
  python3 examples/feedback-margin/verify_pa_feedback.py --preset concrete-garage-podium --ds-m 0.2 --nom 1
  python3 examples/feedback-margin/verify_pa_feedback.py --d0-m 8 --d1-m 4 --d2-m 5 --ds-m 0.3 \\
      --polar-pattern cardioid --speaker-angle-deg 180 --notch 2500:14:-4 --json

Every PAG, NAG, FSM, NOM loss, critical distance, polar rejection, filter, limit and verdict comes from
garage_audio.feedback_margin_advisor; its docstring has the formulas. D0 is the distance from the talker to the farthest
listener, D1 from the loudspeaker to the microphone, D2 from the loudspeaker to the farthest listener and Ds from the
talker to the microphone.

DERIVED here, and not from the advisor:
  * margin_shortfall_db: the wanted FSM less the actual FSM, and 0 if the wanted FSM is reached. The advisor also fails
    any margin below 3 dB, so with a smaller wanted FSM a FAIL can have no shortfall;
  * notch_count: the number of notches in the proposal;
  * the worst status of all presets, for --all;
  * exit_status, see below.

How the inputs are put together:
  * without any value the preset workbench-close-announcement is judged;
  * with --preset, an option replaces that one value and the others stay. As in the advisor, --dc-m replaces the whole
    room of the preset, --room-volume-m3 its dimensions, a dimension its volume, and --speaker-q or --speaker the other
    one. The report says what was dropped. --notch replaces all notches of the preset;
  * with values and no --preset, only these are judged. This takes at least the four distances;
  * options that contradict each other, or a room value for a preset with a stated critical distance, are refused;
  * --all judges every preset. The worst status decides, and values are refused.

Notches never change the status. The preset with too many of them warns for its margin, and the notches bring one more
warning about the equalizer. No filter is counted in the margin, and none is applied.

The values of the presets are ILLUSTRATIVE and not measurements. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr and nothing on
stdout, also with --json.
Advisor: docs/feedback-margin-advisor.md
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import feedback_margin_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
ILLUSTRATIVE_NOTE = 'The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.'
DERIVED_NOTE = ('Calculated by this script and not by the advisor: the wanted less the actual FSM, never below 0, and '
                'the number of notches.')

DEFAULT_PRESET = 'workbench-close-announcement'
# ILLUSTRATIVE values, not measurements: a description and the arguments of advisor.audit_feedback_margin.
PRESETS = {
    'workbench-close-announcement': {
        'description': 'Announcements from the workbench into a cardioid at 5 cm, with the loudspeaker behind the '
                       'microphone.',
        'd0_m': 6.0, 'd1_m': 3.0, 'd2_m': 4.0, 'ds_m': 0.05, 'polar_pattern': 'cardioid', 'speaker_angle_deg': 150.0,
        'room_volume_m3': 110.0, 'rt60_s': 1.0, 'speaker': 'bookshelf_wide'},
    'talkback-cardioid-behind-mains': {
        'description': 'A cardioid talkback microphone at 10 cm, set up behind the PA mains and turned so that they '
                       'are close to its null.',
        'd0_m': 9.0, 'd1_m': 3.5, 'd2_m': 7.0, 'ds_m': 0.10, 'polar_pattern': 'cardioid', 'speaker_angle_deg': 165.0,
        'room_l_m': 10.0, 'room_w_m': 7.0, 'room_h_m': 3.2, 'rt60_s': 0.8, 'speaker': 'horn_pa'},
    'supercardioid-null-at-wedge': {
        'description': 'A supercardioid vocal microphone at 5 cm with the wedge monitor in its null. The critical '
                       'distance is stated instead of the room.',
        'd0_m': 2.5, 'd1_m': 1.2, 'd2_m': 1.5, 'ds_m': 0.05, 'polar_pattern': 'supercardioid',
        'speaker_angle_deg': 125.0, 'dc_m': 1.4},
    'outdoor-patio-hypercardioid': {
        'description': 'A hypercardioid microphone on the patio, in the free field without a room.',
        'd0_m': 12.0, 'd1_m': 5.0, 'd2_m': 9.0, 'ds_m': 0.15, 'polar_pattern': 'hypercardioid',
        'speaker_angle_deg': 110.0},
    'concrete-garage-podium': {
        'description': 'Two podium microphones at 50 cm in a live concrete garage, far beyond the critical distance.',
        'd0_m': 8.0, 'd1_m': 3.5, 'd2_m': 5.0, 'ds_m': 0.50, 'nom': 2, 'polar_pattern': 'cardioid',
        'speaker_angle_deg': 135.0, 'room_l_m': 8.0, 'room_w_m': 6.5, 'room_h_m': 2.8, 'rt60_s': 2.2,
        'speaker': 'bookshelf_wide'},
    'band-rehearsal-four-mics': {
        'description': 'Band rehearsal with four open cardioid microphones, which cost 6 dB, and the loudspeakers at '
                       'the side.',
        'd0_m': 5.0, 'd1_m': 1.5, 'd2_m': 3.5, 'ds_m': 0.40, 'nom': 4, 'polar_pattern': 'cardioid',
        'speaker_angle_deg': 100.0, 'room_l_m': 7.0, 'room_w_m': 5.5, 'room_h_m': 2.7, 'rt60_s': 0.7,
        'speaker': 'coaxial_monitor'},
    'over-notched-workshop-pa': {
        'description': 'A workshop PA with a small margin and five notches, where the microphone distance is the real '
                       'problem.',
        'd0_m': 6.0, 'd1_m': 2.0, 'd2_m': 4.0, 'ds_m': 0.50, 'nom': 3, 'polar_pattern': 'cardioid',
        'speaker_angle_deg': 110.0, 'room_volume_m3': 120.0, 'rt60_s': 1.2, 'speaker': 'coaxial_monitor',
        'notches': [{'freq_hz': 315.0, 'q': 10.0, 'gain_db': -4.0}, {'freq_hz': 800.0, 'q': 12.0, 'gain_db': -6.0},
                    {'freq_hz': 1600.0, 'q': 14.0, 'gain_db': -6.0}, {'freq_hz': 2500.0, 'q': 14.0, 'gain_db': -9.0},
                    {'freq_hz': 4000.0, 'q': 16.0, 'gain_db': -6.0}]},
    'omni-in-front-of-speaker': {
        'description': 'An omni microphone at 50 cm from the talker and 80 cm in front of the loudspeaker. It howls, '
                       'and there is no null to use.',
        'd0_m': 6.0, 'd1_m': 0.8, 'd2_m': 5.5, 'ds_m': 0.50, 'polar_pattern': 'omni', 'speaker_angle_deg': 0.0,
        'room_volume_m3': 130.0, 'rt60_s': 1.2, 'speaker': 'coaxial_monitor'},
    'karaoke-in-front-of-speaker': {
        'description': 'Two karaoke singers in front of the loudspeaker who point their microphones at it.',
        'd0_m': 4.5, 'd1_m': 0.5, 'd2_m': 4.0, 'ds_m': 0.20, 'nom': 2, 'polar_pattern': 'cardioid',
        'speaker_angle_deg': 20.0, 'room_volume_m3': 95.0, 'rt60_s': 0.7, 'speaker': 'horn_pa'},
    'six-open-meeting-mics': {
        'description': 'A shop meeting with six open table microphones at 60 cm and loudspeakers in the ceiling.',
        'd0_m': 5.0, 'd1_m': 2.0, 'd2_m': 3.0, 'ds_m': 0.60, 'nom': 6, 'polar_pattern': 'cardioid',
        'speaker_angle_deg': 90.0, 'room_volume_m3': 75.0, 'rt60_s': 0.6, 'speaker': 'in_ceiling'},
}

SIZES, DIRECTIVITY = ('room_l_m', 'room_w_m', 'room_h_m'), ('speaker_q', 'speaker')
# Option: the values of a preset that it replaces besides its own, as in the advisor.
REPLACES = {'dc_m': ('room_volume_m3', *SIZES, 'rt60_s', *DIRECTIVITY), 'room_volume_m3': SIZES,
            **dict.fromkeys(SIZES, ('room_volume_m3',)), 'speaker_q': ('speaker',), 'speaker': ('speaker_q',)}
# Copied from the report of the advisor to the top level of the JSON output.
COPIED = ('judged_on', 'pag_at_zero_fsm_db', 'pag_db', 'nag_db', 'headroom_db', 'actual_fsm_db',
          'effective_polar_rejection_db')


# ---- verification --------------------------------------------------------------------------------
def option(name):
    return '--notch' if name == 'notches' else '--' + name.replace('_', '-')


def merge(preset, overrides):
    """(arguments for the advisor, notes on the dropped values of the preset). The preset itself is not changed."""
    values = {name: value for name, value in PRESETS[preset].items() if name != 'description'} if preset else {}
    notes = []
    for name in overrides:
        dropped = [other for other in REPLACES.get(name, ()) if other in values and other not in overrides]
        for other in dropped:
            del values[other]
        if dropped:
            notes.append(f"{option(name)} replaces {', '.join(map(option, dropped))} of the preset.")
    return {**values, **overrides}, notes


def verify(preset=None, overrides=None):
    """The whole result as plain JSON data. Without a preset only the overrides are judged."""
    overrides = dict(overrides or {})
    inputs, changes = merge(preset, overrides)
    audit = advisor.audit_feedback_margin(**inputs)
    report = audit.to_dict()
    filters = advisor.assert_cut_only(report['eq']['camilladsp_filters'])
    # Derived, not from the advisor: a difference of two of its figures, and a count.
    derived = {'margin_shortfall_db': round(max(0.0, report['inputs']['fsm_db'] - report['actual_fsm_db']), 6),
               'notch_count': sum(item['type'] == 'Biquad' for item in filters.values()), 'note': DERIVED_NOTE}
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'pa_feedback_verification', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'preset': preset,
        'description': PRESETS[preset]['description'] if preset else None,
        'status': audit.status, 'ok': audit.ok, 'exit_status': 0 if audit.ok else 1,
        **{name: report[name] for name in COPIED},
        'overrides': overrides, 'inputs': inputs, 'derived': derived,
        'notes': {'illustrative': ILLUSTRATIVE_NOTE if preset else None, 'changes': changes}, 'advisor': report}


def verify_all():
    """The results of all presets. Derived, not from the advisor: the worst status decides."""
    results = [verify(name) for name in PRESETS]
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'pa_feedback_verifications', 'read_only': True, 'applied': False,
        'live_sound_changed': False,
        'status': max((result['status'] for result in results), key=advisor.SEVERITIES.index),
        'ok': all(result['ok'] for result in results),
        'exit_status': max(result['exit_status'] for result in results),
        'notes': {'illustrative': ILLUSTRATIVE_NOTE}, 'verifications': results}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='  - ', rest='    '):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def _bullets(title, texts):
    return ['', f'{title}:', *(line for text in texts or ['none'] for line in _wrap(text))]


def _row(label, text):
    return _wrap(text, f'  {label:<20}', ' ' * 22)


def _one(value):
    return f'{round(value, 1) + 0.0:.1f}'           # no -0.0


def _cut(value, up=False):
    """One decimal, cut to the cautious side as in the advisor: a margin of 5.97 dB must not read as 6.0 dB."""
    return f'{(math.ceil if up else math.floor)(round(value * 10, 5)) / 10 + 0.0:.1f}'


def _filter_text(item):
    values = item['parameters']
    if item['type'] == 'BiquadCombo':
        return f"{values['type']}, {values['freq']:.10g} Hz, order {values['order']}"
    if item['type'] == 'Biquad':
        return f"{values['type']}, {values['freq']:.10g} Hz, Q {values['q']:.10g}, {values['gain']:.10g} dB"
    return f"Limiter, {values['clip_limit']:.10g} dBFS"


def _value_text(value):
    if isinstance(value, list):
        return ', '.join(':'.join(f'{part:.10g}' for part in item.values()) for item in value)
    return f'{value:.10g}' if isinstance(value, float) else str(value)


def _room_text(room):
    if room is None:
        return 'not given, so this is the free field'
    where = 'beyond' if room['reverberant_limited'] else 'within'
    source = 'stated' if room['rt60_s'] is None else (
        f"from {room['volume_m3']:.10g} m^3, an RT60 of {room['rt60_s']:.10g} s and a Q of {room['speaker_q']:.10g}")
    return f"{room['critical_distance_m']:.2f} m, {source}; the microphone is {where} it"


def _figure_lines(result):
    report, derived = result['advisor'], result['derived']
    given, mic, judged = report['inputs'], report['microphone'], report[report['judged_on']]
    null = 'no null' if mic['null_angle_deg'] is None else f"null at {mic['null_angle_deg']:.0f} degrees"
    rows = [
        ('Distances', f"D0 {given['d0_m']:.10g} m, D1 {given['d1_m']:.10g} m, D2 {given['d2_m']:.10g} m, "
                      f"Ds {given['ds_m']:.10g} m, EAD {given['ead_m']:.10g} m"),
        ('Microphone', f"{mic['polar_pattern']}, {null}, loudspeaker at {mic['speaker_angle_deg']:.10g} degrees"),
        ('Polar rejection', f"{_one(report['effective_polar_rejection_db'])} dB counted, "
                            f"{_one(mic['ideal_rejection_db'])} dB ideal (at most "
                            f'{advisor.REAL_REJECTION_LIMIT_DB:g} dB count)'),
        ('Open microphones', f"NOM {given['nom']}, {_one(judged['nom_loss_db'])} dB loss"),
        ('Critical distance', _room_text(report['room'])),
        ('Judged on', report['judged_on'].replace('_', ' ')),
        ('PAG', f"{_one(report['pag_db'])} dB potential acoustic gain, with the wanted FSM taken off"),
        ('NAG', f"{_one(report['nag_db'])} dB needed acoustic gain"),
        ('Headroom', f"{_cut(report['headroom_db'])} dB (PAG less NAG)"),
        ('Actual FSM', f"{_cut(report['actual_fsm_db'])} dB feedback stability margin (fails below "
                       f'{advisor.FAIL_FSM_DB:g})'),
        ('Wanted FSM', f"{given['fsm_db']:.10g} dB"),
        ('Margin shortfall', f"{_cut(derived['margin_shortfall_db'], up=True)} dB (derived: wanted less actual FSM)")]
    if report['room'] is not None:
        rows.append(('In the free field', f"actual FSM {_cut(report['free_field']['actual_fsm_db'])} dB "
                                          '(only for comparison)'))
    return [line for label, text in rows for line in _row(label, text)]


def render_text(result):
    report = result['advisor']
    lines = ['PA feedback margin', '']
    if result['preset'] is None:
        lines.append('Preset: none, only the values given by options')
    else:
        lines += [f"Preset: {result['preset']}", *_wrap(result['description'], '  ', '  '),
                  *_wrap(result['notes']['illustrative'], '  ', '  ')]
        if result['overrides']:
            lines.append('Overrides:')
            for name, value in result['overrides'].items():
                lines += _wrap(f'{option(name)} {_value_text(value)}', '  ')
        for note in result['notes']['changes']:
            lines += _wrap(note, '  Note: ')
    lines += ['', 'Figures:', *_figure_lines(result), '', 'Checks:']
    for item in report['findings']:
        lines += _wrap(f"[{item['severity']}] {item['code']}: {item['message']}", '  ')
    count = result['derived']['notch_count']
    lines += ['', f"Equalizer proposal (cut-only, not applied, {count} notch{'' if count == 1 else 'es'}):"]
    for name, item in report['eq']['camilladsp_filters'].items():
        lines += _row(name, _filter_text(item))
    lines += _bullets('Equalizer warnings', report['eq']['warnings'])
    lines += _bullets('Recommendations', report['recommendations'])
    lines += _bullets('Not judged', report['not_judged'])
    lines += _bullets('Assumptions', report['assumptions'])
    lines += _bullets('Safety note', [report['safety_note']])
    return '\n'.join([*lines, '', f"STATUS: {result['status']}"])


def render_all(result):
    lines = ['PA feedback margin of all presets', '', *_wrap(ILLUSTRATIVE_NOTE, '', ''), '',
             f"{'Status':<8}{'Preset':<34}{'Actual FSM':>12}{'Wanted FSM':>12}{'NOM':>5}{'Notches':>9}  Judged on"]
    for item in result['verifications']:
        given = item['advisor']['inputs']
        lines.append(f"{item['status']:<8}{item['preset']:<34}{_cut(item['actual_fsm_db']):>9} dB"
                     f"{given['fsm_db']:>9.10g} dB{given['nom']:>5}{item['derived']['notch_count']:>9}  "
                     f"{item['judged_on'].replace('_', ' ')}")
    return '\n'.join([*lines, '', *_wrap(advisor.SAFETY_NOTE, '', ''), '', f"WORST STATUS: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    results = {name: verify(name) for name in PRESETS}
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'kind': 'pa_feedback_presets', 'illustrative': ILLUSTRATIVE_NOTE,
            'default': DEFAULT_PRESET,
            'presets': [{'preset': name, 'description': result['description'], 'status': result['status'],
                         'exit_status': result['exit_status'], 'inputs': result['inputs']}
                        for name, result in results.items()]})
    lines = _wrap(ILLUSTRATIVE_NOTE, '', '')
    for name, result in results.items():
        default = ' (default)' if name == DEFAULT_PRESET else ''
        lines += _wrap(f"{name} [{result['status']}]{default}: {result['description']}", '  ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(text):
    """An argparse type: a decimal number. The advisor checks the range, and refuses 1e999, which is an infinity."""
    if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
    return float(text) + 0.0                        # no -0.0


def whole(text):
    """An argparse type: a whole number. The advisor checks the range."""
    if not re.fullmatch(r'[+-]?[0-9]{1,9}', text):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a whole number of at most 9 digits')
    return int(text)


def notch(text):
    """An argparse type: FREQ[:Q[:GAIN]] as an object for the advisor, which has the defaults and checks the range."""
    parts = text.split(':')
    if len(parts) > len(advisor.NOTCH_LIMITS):
        raise argparse.ArgumentTypeError(f'{text[:40]!r} is not FREQ[:Q[:GAIN]], for example 2500:14:-6')
    return dict(zip(advisor.NOTCH_LIMITS, map(number, parts)))


def emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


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


# Group: {argument of the advisor: help}. The limits, choices and defaults are the advisor's.
OPTIONS = {
    'distances': {
        'd0_m': 'D0, talker to the farthest listener', 'd1_m': 'D1, loudspeaker to the microphone',
        'd2_m': 'D2, loudspeaker to the farthest listener', 'ds_m': 'Ds, talker to the microphone',
        'ead_m': f'equivalent acoustic distance (default: {advisor.DEFAULT_EAD_M:g})'},
    'microphone': {
        'nom': f'open microphones; 1 to {advisor.MAX_NOM} (default: {advisor.DEFAULT_NOM})',
        'fsm_db': f'wanted feedback stability margin (default: {advisor.DEFAULT_FSM_DB:g})',
        'polar_pattern': f"{', '.join(advisor.PATTERNS)} (default: {advisor.DEFAULT_PATTERN})",
        'speaker_angle_deg': 'loudspeaker off the front of the microphone, 180 is behind it (default: '
                             f'{advisor.DEFAULT_ANGLE_DEG:g})'},
    'room and loudspeaker': {
        'rt60_s': 'reverberation time, together with the volume or the dimensions',
        'room_volume_m3': 'volume of the room', 'room_l_m': 'length, instead of the volume', 'room_w_m': 'width',
        'room_h_m': 'height',
        'speaker_q': 'directivity factor of the loudspeaker (default: '
                     f'{advisor.SPEAKER_PRESETS[advisor.DEFAULT_SPEAKER]:g})',
        'speaker': f"instead of --speaker-q: {', '.join(advisor.SPEAKER_PRESETS)}",
        'dc_m': 'critical distance, instead of all the values of the room'},
    'equalizer proposal (cut-only, never applied)': {
        'hpf_hz': f'vocal high-pass (default: {advisor.DEFAULT_HPF_HZ:g})',
        'hpf_order': f"{' or '.join(map(str, advisor.HPF_ORDERS))} (default: {advisor.DEFAULT_HPF_ORDER})",
        'hpf_type': f"{', '.join(advisor.HPF_TYPES)} (default: {advisor.DEFAULT_HPF_TYPE})",
        'notches': f'a ringing frequency to cut, up to {advisor.MAX_NOTCHES} times (default: Q '
                   f'{advisor.DEFAULT_NOTCH_Q:g} and {advisor.DEFAULT_NOTCH_GAIN_DB:g} dB)',
        'limiter_dbfs': f'limiter ceiling (default: {advisor.DEFAULT_LIMITER_DBFS:g})'},
}
FIELDS = tuple(name for options in OPTIONS.values() for name in options)


def in_options(message):
    """The message of the advisor with the options instead of its parameter names."""
    message = re.sub(r'^notches\[(\d+)\]', lambda found: f'--notch number {int(found[1]) + 1}', message)
    return re.sub(rf"(^|\bwith )({'|'.join(FIELDS)})\b", lambda found: found[1] + option(found[2]), message)


def _arguments(name, text):
    if name == 'notches':
        return {'type': notch, 'action': 'append', 'metavar': 'FREQ[:Q[:GAIN]]', 'help': text}
    if name in advisor.LIMITS:
        low, high, unit = advisor.LIMITS[name]
        return {'type': number, 'metavar': 'N', 'help': f'{text}; {low:.10g} to {high:.10g} {unit}'.rstrip()}
    if name in ('nom', 'hpf_order'):
        return {'type': whole, 'metavar': 'N', 'help': text}
    return {'metavar': 'NAME', 'help': text}


def build_parser():
    presets = '\n'.join('\n'.join(_wrap(f"{name}: {preset['description']}", '  ', '      '))
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [value options] [--json] | --all | --list-presets',
        description='Verify that a workshop PA has enough gain before feedback.\n'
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
    for title, options in OPTIONS.items():
        group = parser.add_argument_group(title)
        for name, text in options.items():
            # Without a default, only the options that were given are in the result.
            group.add_argument(option(name), dest=name, default=argparse.SUPPRESS, **_arguments(name, text))
    return parser


def main(argv=None):
    parser = build_parser()
    args = vars(parser.parse_args(argv))
    overrides = {name: args[name] for name in FIELDS if name in args}
    if args['json'] and args['format'] == 'text':
        parser.error('--json: cannot be combined with --format text')
    as_json = args['json'] or args['format'] == 'json'
    if args['all'] or args['list_presets']:
        if overrides:
            parser.error(f"{'--all' if args['all'] else '--list-presets'}: cannot be combined with "
                         f"{', '.join(map(option, overrides))}")
        if args['list_presets']:
            emit(list_presets(as_json))
            return 0
        result = verify_all()
        emit(as_json_text(result) if as_json else render_all(result))
        return result['exit_status']
    preset = args['preset'] or (None if overrides else DEFAULT_PRESET)
    try:
        result = verify(preset, overrides)
    except advisor.FeedbackMarginAdvisorError as error:
        parser.error(in_options(error.message))         # exits with 2
    emit(as_json_text(result) if as_json else render_text(result))
    return result['exit_status']


if __name__ == '__main__':
    sys.exit(main())
