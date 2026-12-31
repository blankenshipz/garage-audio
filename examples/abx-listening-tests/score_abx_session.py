#!/usr/bin/env python3
"""Score finished blind ABX listening sessions. Python 3 standard library only.

    python3 score_abx_session.py                 score the bundled example sessions
    python3 score_abx_session.py my-session.json score your own (one or more files)

Reads JSON files and prints a table. It plays nothing, writes nothing and changes no setting.
A level mismatch takes precedence over any score: a louder B can be told by its loudness alone.

Exit status
    0  every session is valid (significant or inconclusive). Without arguments: every bundled
       session gives its "expected_verdict", which for the bias example is LEVEL_MISMATCH_INVALID
    1  a session of yours has a level mismatch, or a bundled one gives another verdict
    2  a file is unreadable, malformed or outside the speaker-safety bounds
"""
import argparse
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import sys

SCHEMA = 'garage-audio/abx-session'
SIGNIFICANT, INCONCLUSIVE, MISMATCH = 'STATISTICALLY_SIGNIFICANT', 'INCONCLUSIVE', 'LEVEL_MISMATCH_INVALID'
MATCH_LU = Decimal('0.20')
ALPHAS = (Decimal('0.05'), Decimal('0.01'))
MAX_TRIALS = 200
Z95 = 1.959963984540054
TEXTS = ('id', 'title', 'condition_a', 'condition_b', 'notes')
FIELDS = {'schema', 'schema_version', 'data_kind', *TEXTS, 'level_a_lufs', 'level_b_lufs', 'alpha',
          'planned_trials', 'x_key', 'answers', 'safety'}
# field: (lowest, highest, unit). None is no limit.
SAFETY = {
    'eq_max_gain_db': (None, Decimal('0.0'), 'dB, cut-only EQ'),
    'limiter_dbfs': (Decimal('-12.0'), Decimal('-0.1'), 'dBFS'),
    'sweep_peak_dbfs': (None, Decimal('-12.0'), 'dBFS'),
    'play_cap_minutes': (Decimal(1), Decimal(240), 'minutes'),
}
HOST_DETAILS = re.compile(
    r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])'              # IPv4 address
    r'|(?<![0-9a-f])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![0-9a-f])'  # MAC address
    r'|/(?:home|users|root)/|[a-z]:\\'                         # local path
    r'|[\w.+-]+@[\w-]+\.\w'                                    # e-mail address
    r'|\b[\w-]+\.(?:ts\.net|local|lan)\b', re.I)               # private host name


class SessionError(ValueError):
    """The file is not a valid, safe session. The message names every problem."""


def refuse_constant(name):
    raise ValueError(f'{name} is not a number')


def read(path):
    # Decimal keeps -23.10 and -23.30 exactly 0.20 apart; as floats they need not be.
    try:
        return json.loads(path.read_text(encoding='utf-8'), parse_float=Decimal, parse_constant=refuse_constant)
    except (OSError, ValueError, ArithmeticError, RecursionError) as error:
        raise SessionError(f'cannot read JSON: {error}') from None


def number(value, low, high):
    """A real JSON number (true and false are not) within the limits."""
    return (type(value) in (int, Decimal) and (low is None or value >= low) and (high is None or value <= high))


def span(low, high, unit):
    return f'at most {high} {unit}' if low is None else f'{low} to {high} {unit}'


def keys(data, expected, where, optional=()):
    return ([f'{where}{name}: missing' for name in sorted(expected - set(data))]
            + [f'{where}{name}: unknown field' for name in sorted(set(data) - expected - set(optional))])


def validate(data):
    if not isinstance(data, dict):
        raise SessionError('the file must hold one JSON object')
    problems = keys(data, FIELDS, '', ('expected_verdict',))

    def need(name, good, message):
        if name in data and not good(data[name]):
            problems.append(f'{name}: {message}')

    need('schema', lambda v: v == SCHEMA, f'must be "{SCHEMA}"')
    need('schema_version', lambda v: type(v) is int and v == 1, 'must be 1')
    need('data_kind', lambda v: v in ('synthetic', 'listening'), 'must be "synthetic" or "listening"')
    for name in TEXTS:
        need(name, lambda v: isinstance(v, str) and v.strip() and v.isprintable(), 'must be one line of text')
        need(name, lambda v: not isinstance(v, str) or not HOST_DETAILS.search(v),
             'holds a host-specific detail (address, local path, e-mail or host name)')
    for name in ('level_a_lufs', 'level_b_lufs'):
        need(name, lambda v: number(v, -70, 0), 'must be a number from -70 to 0 LUFS')
    need('alpha', lambda v: type(v) is Decimal and v in ALPHAS, 'must be 0.05 or 0.01, chosen before the test')
    planned = data.get('planned_trials')
    counted = type(planned) is int and 1 <= planned <= MAX_TRIALS
    need('planned_trials', lambda v: counted, f'must be a whole number from 1 to {MAX_TRIALS}')
    for name in ('x_key', 'answers'):
        need(name, lambda v: isinstance(v, str) and re.fullmatch('[AB]+', v), 'must be a text of the letters A and B')
        need(name, lambda v: not counted or not isinstance(v, str) or len(v) == planned,
             f'must have one letter for each of the {planned} planned trials')
    need('expected_verdict', lambda v: v in (SIGNIFICANT, INCONCLUSIVE, MISMATCH), 'is not a verdict')
    safety = data.get('safety')
    if isinstance(safety, dict):
        problems += keys(safety, set(SAFETY), 'safety.')
        problems += [f'safety.{name}: must be {span(*limits)}' for name, limits in SAFETY.items()
                     if name in safety and not number(safety[name], *limits[:2])]
    elif 'safety' in data:
        problems.append('safety: must be an object')
    if problems:
        raise SessionError('\n'.join(problems))


def p_value(correct, trials):
    """Exact one-tailed binomial: the chance of at least this many right by guessing."""
    return sum(math.comb(trials, k) for k in range(correct, trials + 1)) / 2 ** trials


def wilson(correct, trials):
    """Two-sided 95 % Wilson score interval for the true share of right answers."""
    share, square = correct / trials, Z95 ** 2 / trials
    middle = share + square / 2
    half = Z95 * math.sqrt(share * (1 - share) / trials + square / (4 * trials))
    return max(0.0, (middle - half) / (1 + square)), min(1.0, (middle + half) / (1 + square))


def score(data):
    trials = data['planned_trials']
    correct = sum(x == answer for x, answer in zip(data['x_key'], data['answers']))
    difference = data['level_b_lufs'] - data['level_a_lufs']
    p = p_value(correct, trials)
    if abs(difference) > MATCH_LU:
        verdict = MISMATCH
    else:
        verdict = SIGNIFICANT if p < data['alpha'] else INCONCLUSIVE
    return {'correct': correct, 'trials': trials, 'difference': difference, 'p': p,
            'interval': wilson(correct, trials), 'verdict': verdict}


def meaning(data, result):
    if result['verdict'] == MISMATCH:
        louder = 'B' if result['difference'] > 0 else 'A'
        return (f'{louder} is {abs(result["difference"]):.2f} dB louder, limit {MATCH_LU} dB. The score does not count: '
                'match and repeat.')
    if result['verdict'] == SIGNIFICANT:
        return 'The listener can tell A from B. Which one is better needs a blind preference test.'
    return f'The answers fit guessing too (alpha {data["alpha"]}). This does not prove that A and B sound the same.'


def report(rows):
    print('Garage Audio blind ABX scorer')
    print(f'Level match: at most {MATCH_LU} dB. p: exact one-tailed binomial. CI: Wilson, two-sided 95 %.\n')
    width = max(len('Session'), *(len(name) for name, _, _ in rows))
    print(f'{"Session":<{width}}  {"B-A dB":>6}  {"Right":>7}  {"p-value":>8}  {"95% CI":>12}  Verdict')
    print(f'{"-" * width}  {"-" * 6}  {"-" * 7}  {"-" * 8}  {"-" * 12}  {"-" * len(SIGNIFICANT)}')
    for name, _, result in rows:
        right = f'{result["correct"]}/{result["trials"]}'
        interval = '{:.1f}-{:.1f}%'.format(*(100 * end for end in result['interval']))
        # More digits, so that a tiny mismatch above the limit is not shown as 0.20.
        difference = f'{result["difference"]:+.2f}'
        if result['verdict'] == MISMATCH and abs(Decimal(difference)) <= MATCH_LU:
            difference = f'{result["difference"]:+.4f}'
        print(f'{name:<{width}}  {difference:>6}  {right:>7}  {result["p"]:>8.4f}  {interval:>12}  {result["verdict"]}')
    for name, data, result in rows:
        kind = 'SYNTHETIC example data' if data['data_kind'] == 'synthetic' else 'listening data'
        print(f'\n{name} ({kind})')
        print(f'  A: {data["condition_a"]}\n  B: {data["condition_b"]}\n  {meaning(data, result)}')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Score finished blind ABX listening sessions.',
                                     epilog='Exit status: 0 valid, 1 level mismatch, 2 malformed or unsafe file.')
    parser.add_argument('sessions', nargs='*', type=Path, metavar='SESSION.json',
                        help='your session files; without any, the bundled examples')
    given = parser.parse_args(argv).sessions
    paths = given or sorted(Path(__file__).resolve().parent.glob('*.json'))
    if not paths:
        parser.error('no bundled sessions found')
    rows, status = [], 0
    for path in paths:
        try:
            data = read(path)
            validate(data)
        except SessionError as error:
            status = 2
            print('\n'.join(f'ERROR {path.name}: {line}' for line in str(error).split('\n')), file=sys.stderr)
            continue
        result = score(data)
        rows.append((path.name, data, result))
        # The bias example is meant to be invalid, but only when it is shown as an example.
        wrong = result['verdict'] == MISMATCH if given else result['verdict'] != data.get('expected_verdict')
        status = max(status, int(wrong))
        if wrong and not given:
            print(f'ERROR {path.name}: got {result["verdict"]}, expected {data.get("expected_verdict")}', file=sys.stderr)
    if rows:
        report(rows)
    if not given and status == 0:
        print(f'\nAll {len(rows)} bundled sessions are valid files and give the expected verdict.')
    return status


if __name__ == '__main__':
    sys.exit(main())
