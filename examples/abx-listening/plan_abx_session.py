#!/usr/bin/env python3
"""Plan and judge a blind ABX listening session: equal loudness, enough trials, safe exposure and what the answers show.

Read-only and standard library only: nothing uses the network, plays sound or writes a file. The result is printed.

  python3 examples/abx-listening/plan_abx_session.py --preset peq-target-abx-pass
  python3 examples/abx-listening/plan_abx_session.py --level-a-db 76.4 --level-b-db 75 --trials 20 --seed 4711
  python3 examples/abx-listening/plan_abx_session.py --trials 20 --correct 16 --json

The judgements come from garage_audio.listening_test_advisor (trims, statistics, schedule, exposure) and, if asked for,
garage_audio.loudness_planner (headroom of amplifier and speakers). This script combines and presents them. It adds:
  * --no-level-match: the configurations were compared as measured, without the trims. If they then differ by more than
    0.2 dB the blind test is invalid, whatever the answers say, because the louder one is easily taken for the better;
  * --session-minutes: the real length with breaks and set-up, held against the length and dose limits of the advisor.

A --tolerance-db below 0.2 is stricter. One above 0.2 is accepted with a warning, but never excuses unmatched levels.
--trials without --correct makes a plan only: the answers of the preset belong to its own number of trials.

Status: FAIL if the levels were not matched, or the session is unsafe (above 100 dBA, a noise dose above 1, longer than
240 minutes, no headroom). WARN if an advisor warns, also for a result that is not significant. Otherwise PASS.

The presets are ILLUSTRATIVE ASSUMPTIONS and not measurements. Replace them with your own values by the options.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid arguments.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import listening_test_advisor as advisor  # noqa: E402
from garage_audio import loudness_planner as loudness  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
PASS, WARN, FAIL = 'PASS', 'WARN', 'FAIL'
DEFAULT_PRESET = 'peq-target-abx-pass'
MATCH_DB = advisor.MATCH_TOLERANCE_DB

# ILLUSTRATIVE ASSUMPTIONS, not measurements.
COMMON = {'alpha': advisor.DEFAULT_ALPHA, 'tolerance_db': MATCH_DB, 'level_match': True}
PRESETS = {
    'peq-target-abx-pass': {
        **COMMON,
        'description': 'Equalizer towards a target curve against no equalizer, almost equally loud, clearly heard.',
        'label_a': 'PEQ to target curve', 'label_b': 'No PEQ', 'level_a_db': 75.1, 'level_b_db': 75.0,
        'trials': 16, 'correct': 14, 'target_spl_dba': 75.0, 'clip_seconds': 20.0, 'rest_seconds': 10.0},
    'sub-crossover-inconclusive': {
        **COMMON,
        'description': 'Subwoofer crossover at 80 Hz against 100 Hz, levels matched, answers close to guessing.',
        'label_a': 'Crossover 80 Hz', 'label_b': 'Crossover 100 Hz', 'level_a_db': 76.0, 'level_b_db': 76.8,
        'trials': 16, 'correct': 9, 'target_spl_dba': 76.0, 'clip_seconds': 25.0, 'rest_seconds': 10.0},
    'unmatched-level-fail': {
        **COMMON,
        'description': 'New DSP profile 1.5 dB louder than the old one and compared without trims. Shown because the '
                       'good score proves nothing.',
        'label_a': 'New DSP profile', 'label_b': 'Old DSP profile', 'level_a_db': 79.5, 'level_b_db': 78.0,
        'level_match': False,
        'trials': 16, 'correct': 15, 'target_spl_dba': 78.0, 'clip_seconds': 20.0, 'rest_seconds': 10.0},
    'fatigue-high-spl-warn': {
        **COMMON,
        'description': 'Limiter settings compared loud and for a long time, levels matched. Shown because it warns.',
        'label_a': 'Limiter -1 dBFS', 'label_b': 'Limiter -3 dBFS', 'level_a_db': 88.4, 'level_b_db': 88.0,
        'trials': 24, 'correct': 19, 'target_spl_dba': 88.0, 'clip_seconds': 35.0, 'rest_seconds': 15.0},
}
OVERRIDES = ('level_a_db', 'level_b_db', 'level_mismatch_db', 'tolerance_db', 'trials', 'correct', 'alpha', 'seed',
             'target_spl_dba', 'clip_seconds', 'rest_seconds', 'session_minutes', 'level_match')
HEADROOM = ('listening_preset', 'sensitivity_db', 'amp_watts', 'distance_m')

# Choices of this script.
SESSION_MINUTES = (1.0, 1440.0)             # a session that is too long is a FAIL, not an invalid argument

ASSUMPTIONS_NOTE = 'The preset values are illustrative assumptions, not measurements. Replace them with your own.'
HEADROOM_NOTE = 'The headroom check takes the dBA of the session as average dB SPL; bass needs more power than that.'
KEY_NOTE = 'The answer key is only in the --json output (schedule and seed). Do not show that to the listener.'


class SessionInputError(ValueError):
    """Arguments that contradict each other."""


# ---- inputs --------------------------------------------------------------------------------------
def session_inputs(preset, given):
    """The values of the preset with ``given`` on top; see the module docstring for the rules."""
    values = {**PRESETS[preset], 'seed': None, 'session_minutes': None}
    if 'trials' in given and 'correct' not in given:
        values['correct'] = None
    mismatch = given.get('level_mismatch_db')
    values.update((name, value) for name, value in given.items() if name != 'level_mismatch_db')
    if mismatch is not None:
        if 'level_a_db' in given and 'level_b_db' in given:
            raise SessionInputError('--level-mismatch-db cannot be combined with both --level-a-db and --level-b-db')
        if 'level_b_db' in given:
            values['level_a_db'] = round(values['level_b_db'] + mismatch, 9)
        else:
            values['level_b_db'] = round(values['level_a_db'] - mismatch, 9)
    if values['correct'] is not None and values['correct'] > values['trials']:
        raise SessionInputError(f'--correct {values["correct"]} is more than the {values["trials"]} trials')
    return values


# ---- checks --------------------------------------------------------------------------------------
def check(name, status, message):
    return {'name': name, 'status': status, 'message': message}


def audited(audit, name, good=None):
    """(status, message) of one check of an advisor audit, which has the troubles sorted by topic."""
    item = next(item for item in audit['checks'] if item['name'] == name)
    return item['status'].upper(), good if good and item['status'] == 'pass' else item['message']


def level_check(values, match, audit):
    """Whether what was played was equally loud. Without the trims, the measured difference counts."""
    if values['level_match']:
        return check('level_matching', *audited(audit, 'level_matching'))
    spread, limit = match['spread_db'], min(values['tolerance_db'], MATCH_DB)
    if spread > limit:
        return check('level_matching', FAIL, f'The levels were not matched and differ by {spread:g} dB, more than the '
                     f'{limit:g} dB allowed: the blind test is invalid, the louder one can be told by its loudness.')
    return check('level_matching', PASS, f'Compared without trims, but only {spread:g} dB apart (limit {limit:g} dB).')


def session_length(minutes, computed):
    """The given session length: its noise dose if the sound played all the time."""
    if minutes is None:
        return None
    return {'minutes': minutes, 'needed_minutes': computed['total_minutes'],
            'fits': minutes >= computed['total_minutes'],
            'niosh_dose': round(minutes / 60 / computed['niosh_permitted_hours'], 6)}


def session_check(given):
    minutes, dose, failures, warnings = given['minutes'], given['niosh_dose'], [], []
    if minutes > advisor.MAX_SESSION_MINUTES:
        failures.append(f'The given session of {minutes:g} minutes is longer than {advisor.MAX_SESSION_MINUTES:g}.')
    elif minutes > advisor.FATIGUE_MINUTES:
        warnings.append(f'The given session of {minutes:g} minutes is longer than {advisor.FATIGUE_MINUTES:g}: ears '
                        'get tired.')
    if dose > advisor.MAX_DOSE:
        failures.append(f'Sound during all of the given session would be {dose:.2f} times the daily noise dose that '
                        'NIOSH permits.')
    if not given['fits']:
        warnings.append(f'The trials need {given["needed_minutes"]:.1f} minutes and do not fit into the given '
                        f'{minutes:g}.')
    return check('session_minutes', FAIL if failures else WARN if warnings else PASS,
                 ' '.join(failures + warnings) or f'The trials fit into the given {minutes:g} minutes.')


def plan_headroom(spl, given):
    """The loudness planner's plan for this level. The loudness contour stays flat: it would change the sound."""
    low, high = loudness.LISTENING_SPL_DB
    return loudness.plan_safe_listening(
        given.get('listening_preset'), target_avg_spl_db=spl, listening_spl_db=min(max(spl, low), high),
        reference_spl_db=high, strength=0.0, sensitivity_db_1w1m=given.get('sensitivity_db'),
        amp_power_watts=given.get('amp_watts'), distance_m=given.get('distance_m'))


def headroom_check(plan):
    safety, budget = plan['safety'], plan['budget']
    # The flat contour is limited to the range of the planner, so its level says nothing here.
    warnings = [text for text in safety['warnings'] if not text.startswith('The loudness curve is for')]
    if not safety['safe']:
        return check('headroom', FAIL, 'The amplifier and speakers cannot play this level cleanly: the peaks are '
                     f'{-budget["headroom_margin_db"]:.1f} dB above what they reach.')
    return check('headroom', WARN if warnings else PASS, ' '.join(warnings) or
                 f'{budget["headroom_margin_db"]:.1f} dB of headroom above the peaks.')


def conclusion(valid, evaluation):
    if not valid:
        return 'Invalid blind test: match the levels and repeat it. ' + (
            'The answers do not count.' if evaluation else 'Do not start it like this.')
    if evaluation is None:
        return 'Plan only: no answers were given yet.'
    return {'statistically_significant': 'A difference was heard. This does not say which one is better.',
            'inconclusive': 'No audible difference was shown, which does not prove that there is none.',
            'underpowered': 'Too few trials for any conclusion.'}[evaluation['verdict']]


def plan_session(preset, given, headroom=None):
    """Everything the report shows, as one dict that can be written as JSON."""
    values, headroom = session_inputs(preset, given), headroom or {}
    configs = [{'id': key.upper(), 'label': values[f'label_{key}'], 'measured_spl_db': values[f'level_{key}_db']}
               for key in ('a', 'b')]
    match = advisor.compute_level_match(configs, tolerance_db=values['tolerance_db'])
    plan = advisor.plan_listening_test(
        test_type='abx', trials=values['trials'], alpha=values['alpha'], seed=values['seed'],
        listening_spl_dba=values['target_spl_dba'], clip_seconds=values['clip_seconds'],
        rest_seconds=values['rest_seconds'], configs=configs)
    evaluation = None if values['correct'] is None else advisor.evaluate_listening_results(
        test_type='abx', trials=values['trials'], correct=values['correct'], alpha=values['alpha'])
    audits = {name: advisor.audit_listening_test(report) for name, report in
              (('level_match', match), ('plan', plan), ('evaluation', evaluation)) if report}
    length = session_length(values['session_minutes'], plan['session'])
    power = plan_headroom(values['target_spl_dba'], headroom) if headroom else None

    checks = [level_check(values, match, audits['level_match'])]
    if values['tolerance_db'] > MATCH_DB:
        checks.append(check('tolerance', WARN, f'A tolerance of {values["tolerance_db"]:g} dB is looser than '
                            f'{MATCH_DB:g} dB: such a difference can be heard as better sound.'))
    checks += [check('trials', *audited(audits['plan'], 'statistics',
                                       'The number of trials suits the expected accuracy.')),
               check('hearing_safety', *audited(audits['plan'], 'hearing_safety'))]
    if length:
        checks.append(session_check(length))
    if power:
        checks.append(headroom_check(power))
    if evaluation:
        checks.append(check('result', *audited(
            audits['evaluation'], 'statistics', 'The result is statistically significant.'
            if checks[0]['status'] != FAIL else
            'Significant by the numbers alone, but it does not count without matched levels.')))
    broken = [f'{name}: {item["message"]}' for name, audit in audits.items() for item in audit['checks']
              if item['name'] in ('structure', 'read_only', 'schedule') and item['status'] == 'fail']
    checks.append(check('advisor_audit', FAIL if broken else PASS, ' '.join(broken) or
                        'The advisor results agree with their inputs, and nothing was applied.'))

    found = {item['status'] for item in checks}
    valid = checks[0]['status'] != FAIL
    advice = [] if valid else ['Apply the trims as cuts, measure again, and repeat the whole test with a new seed.']
    advice += plan['recommendations'] + ([evaluation['recommendation']] if evaluation and valid else [])
    advice += power['budget']['guidance'] if power else []
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'abx_session', 'applied': False, 'live_sound_changed': False,
        'status': FAIL if FAIL in found else WARN if WARN in found else PASS, 'preset': preset,
        'preset_description': PRESETS[preset]['description'], 'illustrative_assumptions': True,
        'overrides': {**given, **headroom},
        'inputs': {name: value for name, value in values.items() if name != 'description'},
        'levels_matched': values['level_match'], 'level_mismatch_db': match['spread_db'], 'blind_test_valid': valid,
        'conclusion': conclusion(valid, evaluation), 'level_match': match, 'plan': plan, 'evaluation': evaluation,
        'given_session': length, 'headroom': power, 'audits': audits, 'checks': checks,
        'warnings': [item['message'] for item in checks if item['status'] == WARN],
        'violations': [item['message'] for item in checks if item['status'] == FAIL],
        'recommendations': list(dict.fromkeys(advice)),
        'notes': [ASSUMPTIONS_NOTE, *([HEADROOM_NOTE] if power else [])], 'safety_rule': advisor.SAFETY_RULE}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_long_words=False, break_on_hyphens=False)


def _section(title, rows):
    return ['', f'{title}:', *(f'  {label:<25}{value}' for label, value in rows)]


def _level_lines(data):
    match, matched = data['level_match'], data['levels_matched']
    lines = ['', 'Level match, by cuts only' + (':' if matched else ' (NOT APPLIED, compared as measured):'),
             f'  {"":<3}{"Configuration":<26}{"Measured":>12}{"Trim":>12}{"After trim":>12}{"Residual":>12}']
    for row in match['configs']:
        lines.append(f'  {row["id"]:<3}{row["label"]:<26}{row["measured_level_db"]:>9.2f} dB{row["trim_db"]:>9.3f} dB'
                     f'{row["post_match_level_db"]:>9.2f} dB{row["residual_db"]:>9.3f} dB')
    return lines + [f'  Difference as measured {match["spread_db"]:g} dB, tolerance {match["tolerance_db"]:g} dB']


def _plan_lines(data):
    stats, session, given = data['plan']['statistics'], data['plan']['session'], data['given_session']
    critical, wanted = stats['k_critical'], stats['recommended_trials']
    lines = _section('Trials (ABX, one-tailed)', [
        ('Trials', f'{stats["trials"]} at alpha {stats["alpha"]:g}'),
        ('Needed right answers', 'none is enough' if critical is None else
         f'{critical} (k_critical, p = {stats["p_at_k_critical"]:.4f})'),
        ('Power', f'{stats["power"]:.3f} for a listener who is right {100 * stats["expected_accuracy"]:.0f} % of the '
                  f'time (target {stats["target_power"]:g})'),
        ('Recommended trials', 'no number is enough' if wanted is None else f'at least {wanted}')])
    rows = [('Length', f'{session["total_minutes"]:.1f} min: 3 clips of {session["clip_seconds"]:g} s and '
                       f'{session["rest_seconds"]:g} s rest per trial'),
            ('Listening level', f'{session["listening_spl_dba"]:g} dBA, NIOSH permits '
                                f'{session["niosh_permitted_hours"]:.3g} h a day'),
            ('NIOSH dose', f'{session["niosh_dose"]:.3f} of 1')]
    if given:
        rows.append(('Given session', f'{given["minutes"]:g} min, NIOSH dose {given["niosh_dose"]:.3f} if loud all the '
                                      'time'))
    return lines + _section('Session', rows)


def _result_lines(data):
    result, power = data['evaluation'], data['headroom']
    lines = []
    if power:
        budget = power['budget']
        lines += _section('Headroom', [
            ('Speakers and amplifier', f'{budget["inputs"]["sensitivity_db_1w1m"]:g} dB (1 W, 1 m), '
                                       f'{budget["inputs"]["amp_power_watts"]:g} W, '
                                       f'{budget["inputs"]["distance_m"]:g} m away'),
            ('Margin above the peaks', f'{budget["headroom_margin_db"]:.1f} dB')])
    if result:
        interval = result['wilson_ci_95']
        lines += _section('Result' if data['blind_test_valid'] else 'Result (INVALID, the levels were not matched)', [
            ('Right answers', f'{result["inputs"]["correct"]}/{result["inputs"]["trials"]} '
                              f'({100 * result["proportion"]:.1f} %)'),
            ('p-value', f'{result["p_value"]:.4g}'),
            ('Verdict', result['verdict'].replace('_', ' ')),
            ('Wilson 95 % interval', f'{100 * interval["low"]:.1f} to {100 * interval["high"]:.1f} % right')])
    return lines


def render_text(data):
    lines = ['ABX listening session', '', f'Preset: {data["preset"]}', *_wrap(data['preset_description'], '  '),
             *_wrap(f'ILLUSTRATIVE ASSUMPTIONS: {ASSUMPTIONS_NOTE}', '  ')]
    if data['overrides']:
        lines.append('Overrides:')
        for name, value in data['overrides'].items():
            # The seed gives the answer key away.
            shown = '(given, not shown)' if name == 'seed' else f'{value:g}' if type(value) is float else value
            lines.append(f'  {name} = {shown}')
    lines += ['', f'OVERALL STATUS: {data["status"]}', *_wrap(data['conclusion'], '  ')]
    lines += _level_lines(data) + _plan_lines(data) + _result_lines(data) + ['', 'Checks:']
    for item in data['checks']:
        lines += _wrap(f'{item["status"]}  {item["name"]}: {item["message"]}', '  ', '        ')
    for title, texts in (('Violations', data['violations']), ('Warnings', data['warnings']),
                         ('Advice', data['recommendations']),
                         ('Notes', [*data['notes'], KEY_NOTE, data['safety_rule']])):
        lines += ['', f'{title}:']
        for text in texts or ['none']:
            lines += _wrap(text, '  - ', '    ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit=''):
    """An argparse type: a finite decimal number within ``limits``. Refuses NaN and infinities."""
    def parse(text):
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
        value = float(text)
        if not limits[0] <= value <= limits[1]:     # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
        return value + 0.0                          # no -0.0
    return parse


def whole(low, high):
    """An argparse type: a whole number, written without a decimal point."""
    def parse(text):
        if not re.fullmatch(r'[+-]?[0-9]{1,30}', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a whole number')
        if not low <= int(text) <= high:
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {low} to {high}')
        return int(text)
    return parse


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        self.exit(2, 'error: ' + ' '.join(message.split()) + '\n')


def build_parser():
    presets = '\n'.join(textwrap.fill(f'{name}: {preset["description"]}', WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Plan and judge a blind ABX listening session. Read-only: plays no sound, writes no file.',
        epilog=f'presets (illustrative assumptions, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL: levels not matched, or an unsafe session\n'
               '  2  invalid arguments')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help='the starting values (default: %(default)s)')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and exit')
    parser.add_argument('--json', action='store_true', help='print JSON with all advisor results and the answer key')

    group = parser.add_argument_group('levels: each option replaces one value of the preset')
    for key in ('a', 'b'):
        group.add_argument(f'--level-{key}-db', type=number(advisor.LEVEL_DB, ' dB'), metavar='DB',
                           help=f'measured level of configuration {key.upper()} at the seat')
    group.add_argument('--level-mismatch-db', type=number((0.0, advisor.LEVEL_DB[1] - advisor.LEVEL_DB[0]), ' dB'),
                       metavar='DB', help='A is this much louder than B, instead of giving both levels')
    group.add_argument('--tolerance-db', type=number(advisor.TOLERANCE_DB, ' dB'), metavar='DB',
                       help=f'allowed difference (default: {MATCH_DB:g}); a looser one warns')
    group.add_argument('--level-match', action=argparse.BooleanOptionalAction,
                       help='whether the trims are applied (default: as in the preset)')

    group = parser.add_argument_group('test')
    group.add_argument('--trials', type=whole(1, advisor.MAX_PLAN_TRIALS), metavar='N',
                       help='fixed beforehand; without --correct only a plan is made')
    group.add_argument('--correct', type=whole(0, advisor.MAX_PLAN_TRIALS), metavar='N', help='right answers')
    group.add_argument('--alpha', type=number((0.0, 0.5)), metavar='P', help='significance level, above 0, below 0.5')
    group.add_argument('--seed', type=whole(0, advisor.MAX_SEED), metavar='N',
                       help='of the hidden schedule; keep it from the listener')

    group = parser.add_argument_group('session')
    group.add_argument('--target-spl-dba', type=number(advisor.LISTENING_SPL_DBA, ' dBA'), metavar='DBA',
                       help='listening level at the seat')
    group.add_argument('--clip-seconds', type=number(advisor.CLIP_SECONDS, ' s'), metavar='S', help='length of a clip')
    group.add_argument('--rest-seconds', type=number(advisor.REST_SECONDS, ' s'), metavar='S', help='rest per trial')
    group.add_argument('--session-minutes', type=number(SESSION_MINUTES, ' minutes'), metavar='MIN',
                       help='real length with breaks and set-up, checked in addition to the computed one')

    group = parser.add_argument_group('headroom', 'any of these adds the check of the loudness planner')
    group.add_argument('--listening-preset', choices=tuple(loudness.LISTENING_PRESETS),
                       help='use the crest factor of this loudness planner preset; the level is that of the session')
    group.add_argument('--sensitivity-db', type=number(loudness.SENSITIVITY_DB, ' dB'), metavar='DB',
                       help='of one speaker at 1 W and 1 m')
    group.add_argument('--amp-watts', type=number((0.0, loudness.AMP_WATTS), ' W'), metavar='W', help='per speaker')
    group.add_argument('--distance-m', type=number((0.0, loudness.DISTANCE_M), ' m'), metavar='M',
                       help='speakers to seat')
    return parser


def list_presets(as_json):
    if as_json:
        return json.dumps({'illustrative_assumptions': True, 'presets': PRESETS}, indent=2, allow_nan=False)
    return '\n'.join(['Illustrative assumptions, not measurements:',
                      *(f'{name}: {preset["description"]}' for name, preset in PRESETS.items())])


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_presets:
        print(list_presets(args.json))
        return 0
    given, headroom = ({name: getattr(args, name) for name in names if getattr(args, name) is not None}
                       for names in (OVERRIDES, HEADROOM))
    try:
        data = plan_session(args.preset, given, headroom)
    except (SessionInputError, advisor.ListeningTestAdvisorError, loudness.LoudnessError) as error:
        parser.error(str(error))
    print(json.dumps(data, indent=2, allow_nan=False) if args.json else render_text(data))
    return 1 if data['status'] == FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
