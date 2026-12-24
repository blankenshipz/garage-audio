#!/usr/bin/env python3
"""Plan a listening session in the workshop: noise dose of music and power tools, hearing protection and the play cap.

Read-only and standard library only: nothing uses the network, plays sound, reads or writes a file or applies a setting.

  python3 examples/hearing-safety/plan_safe_session.py
  python3 examples/hearing-safety/plan_safe_session.py --preset woodshop-dust-collector-warn --music-spl 74
  python3 examples/hearing-safety/plan_safe_session.py --preset earmuffs-table-saw-then-music --compare-protection
  python3 examples/hearing-safety/plan_safe_session.py --json \\
      --segment label=saw,duration=30,preset=table_saw,nrr=28,hpd=earmuff \\
      --segment label=music,duration=180,music=78,preset=fan_hvac

Every dose, level, attenuation, limit and verdict comes from garage_audio.hearing_safety_advisor; its docstring has the
formulas. This script only picks the inputs and lays out the result.

How the inputs are put together:
  * without --segment the plan starts from --preset, or from chill-4h-garage if none is given. The report always names
    the preset and lists what was replaced;
  * the session options (--music-spl, --ambient-spl, --ambient-preset, --duration, --peak, --nrr, --nrr-earplug,
    --hpd-type, --derating) each replace that one value of a preset with a single session. --ambient-spl and
    --ambient-preset replace each other. An --hpd-type other than dual drops the earplug of the preset. --nrr 0 is no
    protection. A preset with several segments refuses these options, because it is not clear which one is meant;
  * --segment describes the whole day anew: it replaces all segments of the preset, and refuses the session options;
  * --limiter goes with everything. It is only the starting point of the advice and never changes the status.

The presets are ILLUSTRATIVE, MADE-UP EXAMPLE VALUES and not measurements. Replace them with your own.

This is an acoustic planning tool. It is not a certified dosimeter, not a medical device and no medical advice.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr.
"""
import argparse
import dataclasses
import json
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import hearing_safety_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
LABEL_WIDTH = 22
DEFAULT_PRESET = 'chill-4h-garage'
DISCLAIMER = ('This is an acoustic planning tool. It is not a certified dosimeter, not a medical device and no medical '
              'advice. Measure at the ear before you rely on it.')

# MADE-UP EXAMPLE VALUES, not measurements. The segments have the arguments of advisor.make_segment.
PRESETS = {
    'chill-4h-garage': {
        'description': 'Background music with a fan on, for exactly the 4 hours of the play cap.',
        'segments': [{'label': 'music and fan', 'duration_min': 240.0, 'music_spl_dba': 75.0,
                      'ambient_preset': 'fan_hvac'}]},
    'woodshop-dust-collector-warn': {
        'description': 'Music next to a dust collector for 4 hours without protection. The collector makes most of the '
                       'dose, so turning the music down hardly helps.',
        'segments': [{'label': 'dust collector', 'duration_min': 240.0, 'music_spl_dba': 78.0,
                      'ambient_preset': 'dust_collector'}]},
    'loud-music-over-tools-fail': {
        'description': 'Music turned up until it drowns out a sander, for 90 minutes without protection.',
        'segments': [{'label': 'music over the sander', 'duration_min': 90.0, 'music_spl_dba': 98.0,
                      'ambient_preset': 'random_orbit_sander'}]},
    'earmuffs-table-saw-then-music': {
        'description': 'Table saw with earmuffs, then music with a fan on. The dose is low, but it warns: a bit more '
                       'than 85 dBA is left under the earmuffs.',
        'segments': [{'label': 'table saw', 'duration_min': 45.0, 'ambient_preset': 'table_saw', 'nrr': 30.0,
                      'hpd_type': 'earmuff', 'derating': 'osha'},
                     {'label': 'music and fan', 'duration_min': 150.0, 'music_spl_dba': 78.0,
                      'ambient_preset': 'fan_hvac'}]},
    'impulse-peak-fail': {
        'description': 'Framing nailer close to the ear. The dose is low, but the impulses are above 140 dB, and '
                       'earmuffs get no credit for peaks.',
        'segments': [{'label': 'framing nailer', 'duration_min': 30.0, 'ambient_spl_dba': 88.0, 'peak_spl_db': 141.0,
                      'nrr': 25.0, 'hpd_type': 'earmuff', 'derating': 'osha'}]},
    'planer-dual-protection': {
        'description': 'Thickness planer with earplugs under earmuffs and no music.',
        'segments': [{'label': 'planer', 'duration_min': 30.0, 'ambient_preset': 'planer', 'nrr': 30.0,
                      'nrr_earplug': 33.0, 'hpd_type': 'dual', 'derating': 'osha'}]},
    'six-hour-radio-cap-warn': {
        'description': 'Quiet radio for 6 hours: harmless for the ears, but over the 4-hour play cap.',
        'segments': [{'label': 'radio', 'duration_min': 360.0, 'music_spl_dba': 68.0,
                      'ambient_preset': 'fan_hvac'}]},
}

# Session options with a number: argument of advisor.make_segment -> (option, help). The limits are the advisor's.
NUMBERS = {
    'music_spl_dba': ('--music-spl', 'music level at the ear'),
    'ambient_spl_dba': ('--ambient-spl', 'ambient or tool noise at the ear'),
    'duration_min': ('--duration', 'length of the session'),
    'peak_spl_db': ('--peak', 'highest peak level, dBC or dBZ'),
    'nrr': ('--nrr', 'rating on the label of the hearing protection'),
    'nrr_earplug': ('--nrr-earplug', 'rating of the earplug under an earmuff, for --hpd-type dual'),
}
CHOICES = {
    'ambient_preset': ('--ambient-preset', tuple(advisor.AMBIENT_PRESETS), 'typical tool or room noise, with its peak'),
    'hpd_type': ('--hpd-type', tuple(advisor.HPD_TYPES), 'kind of hearing protection'),
    'derating': ('--derating', tuple(advisor.DERATINGS), 'how the NRR is derated'),
}
OPTIONS = {name: values[0] for name, values in (NUMBERS | CHOICES).items()}
# (derating, hpd_type) of --compare-protection. For osha only dual makes a difference.
METHODS = (('osha', None), ('osha', 'dual'), *(('niosh', kind) for kind in advisor.HPD_TYPES))


class PlanInputError(ValueError):
    """Options that do not go together."""


# ---- plan ----------------------------------------------------------------------------------------
def plan_inputs(preset, session, segment_texts):
    """(preset name or None, the segments as dicts) from the options."""
    if segment_texts is not None:
        if session:
            raise PlanInputError(f'{OPTIONS[next(iter(session))]}: cannot be combined with --segment; put the value '
                                 'into the segment')
        segments = []
        for index, text in enumerate(segment_texts, 1):
            try:
                segments.append(advisor.parse_segment(text))
            except advisor.HearingSafetyAdvisorError as error:
                raise PlanInputError(f'--segment {index}: {error.message}') from None
        return preset, segments
    preset = preset or DEFAULT_PRESET
    segments = [dict(segment) for segment in PRESETS[preset]['segments']]
    if session:
        if len(segments) > 1:
            raise PlanInputError(f'{OPTIONS[next(iter(session))]}: preset {preset} has {len(segments)} segments; '
                                 'describe the day with --segment instead')
        if 'ambient_spl_dba' in session and 'ambient_preset' in session:
            raise PlanInputError('--ambient-spl: cannot be combined with --ambient-preset')
        segment = segments[0]
        if 'ambient_spl_dba' in session:
            segment.pop('ambient_preset', None)
        if 'ambient_preset' in session:
            segment.pop('ambient_spl_dba', None)
        if session.get('nrr') == 0 and 'nrr_earplug' not in session and session.get('hpd_type') != 'dual':
            for key in ('nrr', 'nrr_earplug', 'hpd_type', 'derating'):
                segment.pop(key, None)
            if not ({'hpd_type', 'derating'} & set(session)):
                session = {key: value for key, value in session.items() if key != 'nrr'}
        elif session.get('hpd_type', 'dual') != 'dual':
            segment.pop('nrr_earplug', None)
        segment.update(session)
    return preset, segments


def audit(segments, limiter_dbfs):
    """The report of the advisor. A single session is passed as one, so that its errors name no segment number."""
    if len(segments) == 1:
        return advisor.audit_hearing_safety(limiter_dbfs=limiter_dbfs, **{'label': 'segment 1', **segments[0]})
    return advisor.audit_hearing_safety(segments=segments, limiter_dbfs=limiter_dbfs)


def compare_protection(report):
    """The same protection by every derating method, for each segment with protection."""
    compared = []
    for segment in report.segments:
        worn = segment.protection
        if worn is None:
            continue
        # osha gives the same for every single protector, so its row stands for all of them.
        used = (worn.derating, worn.hpd_type if worn.derating == 'niosh' or worn.hpd_type == 'dual' else None)
        rows = []
        for derating, kind in METHODS:
            protection = advisor.HearingProtection(worn.nrr, kind, derating,
                                                   worn.nrr_earplug if kind == 'dual' else None)
            result = dataclasses.replace(segment, protection=protection).to_dict()
            rows.append({'derating': derating, 'hpd_type': kind, 'used_in_plan': (derating, kind) == used,
                         'attenuation_db': result['protection']['attenuation_db'],
                         **{name: result[name] for name in ('effective_spl_dba', 'niosh_allowed_hours',
                                                            'niosh_dose_pct')}})
        compared.append({'label': segment.label, 'nrr': worn.nrr, 'nrr_earplug': worn.nrr_earplug,
                         'combined_spl_dba': segment.to_dict()['combined_spl_dba'], 'methods': rows})
    if not compared:
        raise PlanInputError('--compare-protection: no segment has hearing protection; give an NRR')
    return compared


def build_plan(preset=None, session=None, segment_texts=None, limiter_dbfs=None, compare=False):
    """The whole result as plain JSON."""
    session = session or {}
    preset, segments = plan_inputs(preset, session, segment_texts)
    report = audit(segments, advisor.DEFAULT_LIMITER_DBFS if limiter_dbfs is None else limiter_dbfs)
    overrides = dict(session)
    if segment_texts is not None:
        overrides['segments'] = segments
    if limiter_dbfs is not None:
        overrides['limiter_dbfs'] = limiter_dbfs
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'safe_session_plan', 'read_only': True,
        'status': report.status.upper(), 'exit_code': 0 if report.ok else 1,
        'preset': preset, 'preset_description': PRESETS[preset]['description'] if preset else None,
        'segments_from': 'preset' if segment_texts is None else 'options', 'overrides': overrides,
        'protection_comparison': compare_protection(report) if compare else None,
        'report': report.to_dict(), 'disclaimer': DISCLAIMER}


# ---- text ----------------------------------------------------------------------------------------
def fixed(value, *limits):
    """The value with 1 decimal, or with as many as it takes to stay on its side of the limits."""
    for digits in range(1, 7):
        text = f'{value:.{digits}f}'
        if all((float(text) > limit, float(text) < limit) == (value > limit, value < limit) for limit in limits):
            break
    return text


def _level(value):
    return '-' if value is None else fixed(value, advisor.LEVEL_WARN_DBA, advisor.LEVEL_FAIL_DBA)


def _peak(value):
    return '-' if value is None else fixed(value, advisor.PEAK_WARN_DB, advisor.PEAK_FAIL_DB)


def _dose(value):
    return fixed(value, advisor.DOSE_WARN_PCT, advisor.DOSE_FAIL_PCT)


def _wrap(text, first, rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_on_hyphens=False)


def _table(rows, left):
    """The first column to the left and the others to the right. A long first cell gets its own lines."""
    lines = []
    for first, *cells in rows:
        if len(first) > left:
            lines += _wrap(first, '  ')
            first = ''
        lines.append(f'  {first:<{left}}' + ''.join(f'{cell:>9}' for cell in cells))
    return lines


def _segment_lines(segments):
    rows = [('Segment', 'Duration', 'Music', 'Ambient', 'Combined', 'Protect.', 'At ear', 'Peak', 'NIOSH'),
            ('', 'min', 'dBA', 'dBA', 'dBA', 'dB', 'dBA', 'dB', 'dose %')]
    for item in segments:
        worn = item['protection']
        rows.append((item['label'], f"{item['duration_min']:.6g}", _level(item['music_spl_dba']),
                     _level(item['ambient_spl_dba']), _level(item['combined_spl_dba']),
                     '-' if worn is None else f"{-worn['attenuation_db'] + 0.0:.1f}",
                     _level(item['effective_spl_dba']), _peak(item['peak_spl_db']), _dose(item['niosh_dose_pct'])))
    lines = _table(rows, LABEL_WIDTH)
    for item in segments:
        worn = item['protection']
        if worn is not None:
            earplug = '' if worn['nrr_earplug'] is None else f" over an earplug with NRR {worn['nrr_earplug']:g}"
            lines += _wrap(f"Protection, {item['label']}: {worn['hpd_type'] or 'type not stated'}, NRR "
                           f"{worn['nrr']:g}{earplug}, {worn['derating']} derating.", '  ', '    ')
    return lines


def _total_lines(totals, who):
    rows = [('', 'Dose %', 'TWA dBA')]
    rows += [(title, _dose(totals[f'{name}_dose_pct']), f"{totals[f'{name}_twa_dba']:.1f}")
             for title, name in (('NIOSH REL', 'niosh'), ('OSHA PEL', 'osha_pel'), ('OSHA action level', 'osha_al'))]
    lines = _table(rows, LABEL_WIDTH)
    lines.append(f"  {totals['duration_min']:.10g} min in total, at most {_level(totals['max_effective_spl_dba'])} dBA "
                 f"at the ear, highest known peak {_peak(totals['max_peak_spl_db'])} dB")
    lines.append(f"  WHO weekly allowance: {who['weekly_pct']:.1f} % for one day like this (not judged)")
    return lines


def _playback_lines(playback):
    if playback is None:
        return ['  No music in this plan.']
    over = ', EXCEEDED' if playback['play_cap_exceeded'] else ''
    lines = [f"  Play cap               {playback['duration_min']:.10g} of {playback['play_cap_min']:g} min{over}",
             f"  Loudest music now      {_level(playback['loudest_music_spl_dba'])} dBA",
             f"  Dose without music     {_dose(playback['dose_without_music_pct'])} %"]
    for name in ('dose_100', 'dose_50'):
        part = playback[name]
        title = f"Dose below {part['target_dose_pct']:g} %"
        if not part['achievable']:
            lines.append(f'  {title:<23}not possible by any volume cut: the noise alone is too much')
            continue
        limiter = part['limiter']
        lines.append(f"  {title:<23}music at most {part['max_music_spl_dba']:.1f} dBA, cut {part['cut_db']:.1f} dB, "
                     f"limiter {limiter['recommended_dbfs']:g} dBFS")
        if not limiter['sufficient']:
            lines.append(f"{'':<25}and {limiter['remaining_cut_db']:.1f} dB more at the amplifier")
        if part['cut_db'] == 0:
            lines.append(f"{'':<25}(a limit and no target: there is no need to turn it up)")
        else:
            lines.append(f"{'':<25}or without a cut at most {part['max_playback_min']:g} min of music")
    return lines


def _comparison_lines(compared):
    lines = []
    for item in compared:
        earplug = '' if item['nrr_earplug'] is None else f", earplug NRR {item['nrr_earplug']:g}"
        lines += _wrap(f"{item['label']}: NRR {item['nrr']:g}{earplug}, {_level(item['combined_spl_dba'])} dBA outside",
                       '  ')
        rows = [('Method', 'Protect.', 'At ear', 'Allowed', 'NIOSH'), ('', 'dB', 'dBA', 'h', 'dose %')]
        for row in item['methods']:
            kind = row['hpd_type'] or 'earmuff or earplug'
            rows.append((f"{row['derating']}, {kind}{' (used)' if row['used_in_plan'] else ''}",
                         f"{-row['attenuation_db'] + 0.0:.1f}", _level(row['effective_spl_dba']),
                         f"{row['niosh_allowed_hours']:.1f}" if row['niosh_allowed_hours'] <= 24 else '> 24',
                         _dose(row['niosh_dose_pct'])))
        lines += _table(rows, 34)
    return lines + _wrap('The niosh factors are meant for dBC levels: with dBA levels the real attenuation can be up '
                         'to 7 dB less.', '  ')


def render_text(plan):
    report = plan['report']
    lines = ['Safe listening session plan', '']
    if plan['segments_from'] == 'options':
        lines.append('Segments: your own, from --segment'
                     + (f" (they replace those of preset {plan['preset']})" if plan['preset'] else ''))
    else:
        lines += [f"Preset: {plan['preset']}", *_wrap(plan['preset_description'], '  '),
                  '  MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.']
    replaced = {name: value for name, value in plan['overrides'].items() if name != 'segments'}
    if replaced:
        lines.append('Overrides:')
        names = {**OPTIONS, 'limiter_dbfs': '--limiter'}
        lines += [f"  {names[name]} {f'{value:.10g}' if type(value) is float else value}"
                  for name, value in replaced.items()]
    lines += ['', f"OVERALL STATUS: {plan['status']}", '', 'Segments:', *_segment_lines(report['segments']),
              '', 'Totals of the day:', *_total_lines(report['totals'], report['who']),
              '', 'Playback advice:', *_playback_lines(report['playback'])]
    if plan['protection_comparison'] is not None:
        lines += ['', 'Hearing protection compared:', *_comparison_lines(plan['protection_comparison'])]
    lines += ['', 'Checks:']
    for check in report['checks']:
        lines += _wrap(f"{check['status'].upper()}  {check['name']}: {check['message']}", '  - ', '    ')
    for title, texts in (('Recommendations', report['recommendations']),
                         ('Notes', [*report['assumptions'], report['safety_note'], plan['disclaimer']])):
        lines += ['', f'{title}:']
        for text in texts or ['none']:
            lines += _wrap(text, '  - ', '    ')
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


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name}: {preset['description']}", WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Plan a listening session in the workshop: NIOSH and OSHA noise dose of music and tools, hearing\n'
                    'protection and the 4-hour play cap. Read-only: plays no sound, writes no file, applies nothing.',
        epilog=f'presets (made-up example values, not measurements):\n{presets}\n\n'
               f'{DISCLAIMER}\n\nexit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    parser.add_argument('--preset', choices=tuple(PRESETS),
                        help=f'the starting values (default: {DEFAULT_PRESET}, unless --segment is given)')
    parser.add_argument('--list-presets', action='store_true', help='list the session and ambient presets and exit')
    parser.add_argument('--json', action='store_true', help='print JSON with the whole report of the advisor')
    parser.add_argument('--compare-protection', action='store_true',
                        help='show what the same NRR is worth by the osha and niosh methods and by kind of protection')
    low, high, unit = advisor.LIMITS['limiter_dbfs']
    parser.add_argument('--limiter', dest='limiter_dbfs', type=number((low, high, unit)), metavar='DBFS',
                        help=f'present limiter ceiling, {low:g} to {high:g} {unit} (default: '
                             f'{advisor.DEFAULT_LIMITER_DBFS:g}); only for the advice, goes with everything')
    group = parser.add_argument_group(
        'single session', 'Each option replaces one value of a preset with a single session. --ambient-spl and\n'
        '--ambient-preset replace each other; an --hpd-type other than dual drops the earplug of the\n'
        'preset; --nrr 0 is no protection. Refused with --segment and with presets of several segments.')
    for name, (option, text) in NUMBERS.items():
        low, high, unit = advisor.LIMITS[name]
        group.add_argument(option, dest=name, type=number((low, high, unit)), metavar=unit.upper(),
                           help=f'{text}, {low:g} to {high:g} {unit}')
    for name, (option, choices, text) in CHOICES.items():
        group.add_argument(option, dest=name, choices=choices, help=text)
    group = parser.add_argument_group('several segments')
    group.add_argument('--segment', dest='segments', action='append', metavar='KEY=VALUE,...',
                       help='one part of the day; repeat it for more. Together they replace all segments of the '
                            f"preset. Keys: {', '.join(advisor.SEGMENT_KEYS)}; preset is an ambient preset")
    return parser


def list_presets(as_json):
    presets = {name: {**preset, 'status': audit(preset['segments'], advisor.DEFAULT_LIMITER_DBFS).status.upper()}
               for name, preset in PRESETS.items()}
    ambient = advisor.list_presets()
    if as_json:
        return json.dumps({'illustrative_assumptions': True, 'default': DEFAULT_PRESET, 'presets': presets,
                           'ambient_presets': ambient}, indent=2, allow_nan=False)
    lines = ['Session presets (made-up example values, not measurements):']
    for name, preset in presets.items():
        lines += _wrap(f"{name} [{preset['status']}]: {preset['description']}", '  ', '      ')
    lines += ['', 'Ambient presets for --ambient-preset and for preset= in --segment (typical values):']
    lines += [f"  {name:<20} {values['spl_dba']:5.0f} dBA, peak {values['peak_spl_db']:3.0f} dB  "
              f"{values['description']}" for name, values in ambient.items()]
    return '\n'.join(lines)


def show(text):
    """Print it even where the terminal cannot show every character of a label."""
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    print(text.encode(encoding, 'backslashreplace').decode(encoding))


def main(argv=None):
    parser = build_parser()
    options = vars(parser.parse_args(argv))
    listing, as_json = options.pop('list_presets'), options.pop('json')
    if listing:
        given = [name for name, value in options.items() if value is not None and value is not False]
        if given:
            names = {**OPTIONS, 'limiter_dbfs': '--limiter', 'segments': '--segment',
                     'compare_protection': '--compare-protection', 'preset': '--preset'}
            parser.error(f"--list-presets: cannot be combined with {', '.join(names[name] for name in given)}")
        show(list_presets(as_json))
        return 0
    session = {name: options[name] for name in OPTIONS if options[name] is not None}
    try:
        plan = build_plan(options['preset'], session, options['segments'], options['limiter_dbfs'],
                          options['compare_protection'])
    except (PlanInputError, advisor.HearingSafetyAdvisorError) as error:
        parser.error(str(error))
    show(json.dumps(plan, indent=2, allow_nan=False) if as_json else render_text(plan))
    return plan['exit_code']


if __name__ == '__main__':
    sys.exit(main())
