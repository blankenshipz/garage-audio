"""Blind listening tests: matching the loudness, planning the trials and judging the answers (stdlib only).

``compute_level_match`` gives the cuts that make every configuration as loud as the quietest one,
``plan_listening_test`` the number of trials, a blind schedule and the sound exposure, and
``evaluate_listening_results`` says what the answers show. ``audit_listening_test`` checks a result of these three
against its own inputs and never raises.

A louder sound is easily taken for a better one, and an expected improvement is easily heard. So levels are matched by
cuts only, never by a boost, and the listener does not know what is playing. The statistics are exact for independent
trials of a number fixed beforehand; the listener, the room and the measured levels are taken as given.

The tests, and the chance of a right answer by guessing:

* ``abx``: is X the same as A or as B? 1/2, one-tailed.
* ``ab_preference``: which of two is preferred? 1/2, two-tailed: twice the smaller tail, at most 1.
* ``abc_hr``: which of A, B and C matches the hidden reference, or is the odd one out? 1/3, one-tailed. This is the
  identification part only, not the grading scale of ITU-R BS.1116.

A result is significant if its p-value is at most ``alpha``, everywhere in this module.

Read-only: nothing here plays sound, writes a file or applies a setting. The exposure follows the NIOSH criterion of
85 dBA for 8 hours. It is an estimate for this session alone and replaces neither a sound level meter nor medical
advice.
"""
import math
import random

SCHEMA_VERSION = 1
METRICS = {'measured_spl_db': 'spl_db', 'measured_lufs': 'lufs'}
# (one part in so many is a right answer by chance, tails, clips per trial, assignments of the answer key)
TEST_TYPES = {
    'abx': (2, 1, 3, ('A', 'B')),                   # A, B, X
    'ab_preference': (2, 2, 2, ('A', 'B')),         # A and B; the key says which comes first
    'abc_hr': (3, 1, 4, ('A', 'B', 'C')),           # A, B, C and the hidden reference; the key says which matches
}
PROMPTS = {'abx': ('Is X the same as A or B?', ('A', 'B')),
           'ab_preference': ('Which do you prefer, the first or the second?', ('first', 'second')),
           'abc_hr': ('Which of A, B and C matches the hidden reference?', ('A', 'B', 'C'))}

# Limits of the input values.
LEVEL_DB, TOLERANCE_DB, MAX_CUT_DB = (-120.0, 140.0), (0.0, 3.0), (1.0, 60.0)
LISTENING_SPL_DBA, CLIP_SECONDS, REST_SECONDS = (30.0, 130.0), (1.0, 600.0), (0.0, 600.0)
MIN_CONFIGS, MAX_CONFIGS, MAX_NAME = 2, 6, 64
MAX_PLAN_TRIALS, MAX_TRIALS, MAX_SEED = 500, 100_000, 2 ** 63 - 1

# Judgements. A value exactly on a limit is still on the better side.
MATCH_TOLERANCE_DB, WIDE_SPREAD_DB = 0.2, 12.0
FATIGUE_MINUTES, MAX_SESSION_MINUTES = 45.0, 240.0
NIOSH_LEVEL_DBA, NIOSH_HOURS, NIOSH_EXCHANGE_DB = 85.0, 8.0, 3.0
MAX_LISTENING_SPL_DBA, MAX_DOSE = 100.0, 1.0
FEW_TRIALS = 8
SEARCH_TRIALS = 1000                        # recommended_trials is looked for up to here
DEFAULT_SEED, DEFAULT_ALPHA, DEFAULT_POWER, DEFAULT_ACCURACY = 0, 0.05, 0.80, 0.85
Z_95 = 1.959963984540054                    # of the normal distribution, for 95 % in the middle
RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DIFFERENCES = 5                         # listed per check of an audit

CHECKS = ('structure', 'read_only', 'level_matching', 'statistics', 'schedule', 'hearing_safety')
SAFETY_RULE = 'Read-only: nothing was changed and no sound was played.'


class ListeningTestAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a ListeningTestAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise ListeningTestAdvisorError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _share(value, field, low, high):
    """A float above ``low`` and below ``high``."""
    if type(value) not in (int, float) or not low < value < high:
        raise ListeningTestAdvisorError(f'{field}: must be a number above {low:g} and below {high:g}')
    return float(value)


def _whole(value, field, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ListeningTestAdvisorError(f'{field}: must be a whole number from {low} to {high}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ListeningTestAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _name(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME or not value.isprintable():
        raise ListeningTestAdvisorError(f'{field}: must be printable text of at most {MAX_NAME} characters')
    return value.strip()


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise ListeningTestAdvisorError(f'{field}: must be a dict')
    if any(not isinstance(key, str) or key not in allowed for key in value):
        raise ListeningTestAdvisorError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}")
    return {key: item for key, item in value.items() if item is not None}


def _configs(value):
    """(validated configurations, the key of their common metric)."""
    if not isinstance(value, (list, tuple)) or not MIN_CONFIGS <= len(value) <= MAX_CONFIGS:
        raise ListeningTestAdvisorError(f'configs: must be a list of {MIN_CONFIGS} to {MAX_CONFIGS} configurations')
    configs, metrics = [], set()
    for index, item in enumerate(value):
        field = f'configs[{index}]'
        given = _object(item, field, ('id', 'label', *METRICS))
        keys = [key for key in METRICS if key in given]
        if len(keys) != 1:
            raise ListeningTestAdvisorError(f"{field}: give exactly one of {', '.join(METRICS)}")
        metrics.add(keys[0])
        configs.append({'id': _name(given.get('id'), f'{field}.id'),
                        'label': _name(given.get('label'), f'{field}.label'),
                        keys[0]: _number(given[keys[0]], f'{field}.{keys[0]}', LEVEL_DB, ' dB')})
    if len(metrics) != 1:
        raise ListeningTestAdvisorError('configs: all must use the same metric, measured_spl_db or measured_lufs')
    if len({config['id'] for config in configs}) != len(configs):
        raise ListeningTestAdvisorError('configs: every id must be unique')
    return configs, metrics.pop()


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


class _Findings:
    """The checks of one report. A skipped check does not change the status."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []
        self.found = {}                     # the troubles per check, for the audit

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        self.found[name] = found
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            self.advise(advice)

    def advise(self, advice):
        if advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def status(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, **parts,
            'warnings': findings.warnings, 'violations': findings.violations}


# ---- loudness ------------------------------------------------------------------------------------
def _level_match(configs, tolerance_db=MATCH_TOLERANCE_DB, max_cut_db=24.0):
    """(report, findings) of ``compute_level_match``."""
    configs, key = _configs(configs)
    tolerance = _number(tolerance_db, 'tolerance_db', TOLERANCE_DB, ' dB')
    max_cut = _number(max_cut_db, 'max_cut_db', MAX_CUT_DB, ' dB')
    levels = [config[key] for config in configs]
    target = min(levels)
    spread = _tidy(max(levels) - target)
    rows, found = [], []
    for config, level in zip(configs, levels):
        trim = min(_tidy(target - level, 3), 0.0)
        residual = _tidy(abs(level + trim - target))
        rows.append({'id': config['id'], 'label': config['label'], 'measured_level_db': level, 'trim_db': trim,
                     'post_match_level_db': _tidy(level + trim), 'residual_db': residual})
        if residual > tolerance:
            found.append(('fail', f"{config['id']}: is still {residual:g} dB off after the trim, more than the "
                                  f'{tolerance:g} dB allowed.', 'Allow at least 0.001 dB, the step of the trims.'))
    if spread > max_cut:
        found.append(('fail', f'The levels are {spread:g} dB apart, more than the largest cut of {max_cut:g} dB.',
                      'Look for a wrong gain or a wrong measurement before comparing these configurations.'))
    elif spread > WIDE_SPREAD_DB:
        found.append(('warn', f'The levels are {spread:g} dB apart: so large a cut costs dynamic range and brings '
                              'the noise closer.', 'Bring the gains closer together and measure again.'))
    findings = _Findings()
    findings.add('level_matching', found, 'The levels are matched by cuts only.')
    return _report('level_match', findings, metric=METRICS[key], target_level_db=target, spread_db=spread,
                   tolerance_db=tolerance, max_cut_db=max_cut, configs=rows,
                   inputs={'configs': configs, 'tolerance_db': tolerance, 'max_cut_db': max_cut}), findings


def compute_level_match(configs, *, tolerance_db=MATCH_TOLERANCE_DB, max_cut_db=24.0):
    """The cuts that make 2 to 6 configurations equally loud.

    Each configuration has ``id``, ``label`` and either ``measured_spl_db`` or ``measured_lufs``, the same for all.
    The quietest one is the target and keeps a trim of 0; the others get a negative ``trim_db``, in steps of 0.001 dB.
    A trim is never positive. The status is ``warn`` if the levels are more than 12 dB apart, and ``fail`` if they are
    more than ``max_cut_db`` apart or a level is off by more than ``tolerance_db`` after its trim.

    ``inputs`` repeats the validated arguments, from which ``audit_listening_test`` works everything out again.
    """
    return _level_match(configs, tolerance_db, max_cut_db)[0]


# ---- statistics ----------------------------------------------------------------------------------
def _tail(trials, correct, parts):
    """P(X >= correct) for ``trials`` guesses that are each right with 1 / ``parts``.

    Summed in whole numbers, as counts out of parts ** trials, from the end that is nearer. Only the last division
    rounds; a probability too small for a float is 0.
    """
    wrong, total = parts - 1, parts ** trials
    if 2 * correct > trials:
        term = count = 1 if correct <= trials else 0        # all right
        for right in range(trials, correct, -1):
            term = term * right * wrong // (trials - right + 1)
            count += term
        return count / total
    term, count = wrong ** trials, 0                        # none right
    for right in range(correct):
        count += term
        term = term * (trials - right) // ((right + 1) * wrong)
    return (total - count) / total


def _p_value(test_type, trials, correct):
    parts, tails, *_ = TEST_TYPES[test_type]
    if tails == 1:
        return _tail(trials, correct, parts)
    # With a chance of 1/2 both sides are alike, so the smaller tail is that of the more frequent answer.
    return min(1.0, 2 * _tail(trials, max(correct, trials - correct), parts))


def _critical(test_type, trials, alpha):
    """(the fewest right answers that are significant, their p-value), or (None, None).

    For a two-tailed test this is the upper limit; the lower one is ``trials`` minus it.
    """
    parts, tails, *_ = TEST_TYPES[test_type]
    total, term, count, best = parts ** trials, 1, 1, (None, None)
    for right in range(trials, -1, -1):
        value = min(1.0, tails * (count / total))
        if value > alpha:
            break
        best = (right, value)
        term = term * right * (parts - 1) // (trials - right + 1)
        count += term
    return best


def _power(trials, critical, accuracy):
    """P(X >= critical) for a listener who is right with ``accuracy``."""
    if critical is None:
        return 0.0
    if accuracy == 1.0:
        return 1.0
    right, wrong, whole = math.log(accuracy), math.log1p(-accuracy), math.lgamma(trials + 1)
    return min(1.0, math.fsum(
        math.exp(whole - math.lgamma(k + 1) - math.lgamma(trials - k + 1) + k * right + (trials - k) * wrong)
        for k in range(critical, trials + 1)))


def _recommended_trials(test_type, alpha, power, accuracy):
    """The smallest number of trials that reaches ``power``, or None up to SEARCH_TRIALS."""
    for trials in range(1, SEARCH_TRIALS + 1):
        if _power(trials, _critical(test_type, trials, alpha)[0], accuracy) >= power:
            return trials
    return None


def _wilson(count, total):
    """The Wilson score interval of 95 % for a proportion; without any trial it is everything from 0 to 1."""
    if not total:
        return {'low': 0.0, 'high': 1.0}
    share, z2 = count / total, Z_95 ** 2 / total
    middle = share + z2 / 2
    half = Z_95 * math.sqrt(share * (1 - share) / total + z2 / (4 * total))
    return {'low': _tidy(max((middle - half) / (1 + z2), 0.0)), 'high': _tidy(min((middle + half) / (1 + z2), 1.0))}


# ---- plan ----------------------------------------------------------------------------------------
def _schedule(test_type, trials, seed):
    """The answer key: every assignment equally often, or once more where the number of trials does not divide."""
    source, assignments = random.Random(seed), TEST_TYPES[test_type][3]
    key = [*assignments * (trials // len(assignments)), *source.sample(assignments, trials % len(assignments))]
    source.shuffle(key)
    return [{'trial': index, 'hidden_assignment': item} for index, item in enumerate(key, 1)]


def _session(test_type, trials, spl, clip, rest):
    """(the ``session`` part of a plan, its troubles)."""
    clips = TEST_TYPES[test_type][2]
    seconds = trials * (clips * clip + rest)
    minutes = _tidy(seconds / 60)
    permitted = NIOSH_HOURS / 2 ** ((spl - NIOSH_LEVEL_DBA) / NIOSH_EXCHANGE_DB)
    dose = _tidy(seconds / 3600 / permitted)
    found = []
    if spl > MAX_LISTENING_SPL_DBA:
        found.append(('fail', f'The listening level of {spl:g} dBA is above the limit of {MAX_LISTENING_SPL_DBA:g} '
                              'dBA.', 'Listen at 85 dBA or less; 70 to 80 dBA is enough to hear differences.'))
    elif spl > NIOSH_LEVEL_DBA:
        found.append(('warn', f'The listening level of {spl:g} dBA is above {NIOSH_LEVEL_DBA:g} dBA, which harms the '
                              'hearing over time.',
                      'Listen at 85 dBA or less; 70 to 80 dBA is enough to hear differences.'))
    if dose > MAX_DOSE:
        found.append(('fail', f'The session gives {dose:.2f} times the daily noise dose that NIOSH permits.',
                      'Lower the level or shorten the session.'))
    if minutes > MAX_SESSION_MINUTES:
        found.append(('fail', f'The session takes {minutes:.0f} minutes, more than {MAX_SESSION_MINUTES:g}.',
                      'Use shorter clips, or split the trials over several days.'))
    elif minutes > FATIGUE_MINUTES:
        found.append(('warn', f'The session takes {minutes:.0f} minutes: ears get tired after about '
                              f'{FATIGUE_MINUTES:g}.', 'Split the trials into blocks with a long break in between.'))
    return {'presentations_per_trial': clips, 'clip_seconds': clip, 'rest_seconds': rest,
            'total_seconds': _tidy(seconds), 'total_minutes': minutes, 'listening_spl_dba': spl,
            'niosh_permitted_hours': _tidy(permitted), 'niosh_dose': dose}, found


def _plan(test_type='abx', trials=16, alpha=DEFAULT_ALPHA, target_power=DEFAULT_POWER,
          expected_accuracy=DEFAULT_ACCURACY, seed=None, listening_spl_dba=78.0, clip_seconds=30.0, rest_seconds=10.0,
          configs=None):
    """(report, findings) of ``plan_listening_test``."""
    parts, tails, *_ = TEST_TYPES[_choice(test_type, 'test_type', TEST_TYPES)]
    _whole(trials, 'trials', 1, MAX_PLAN_TRIALS)
    alpha = _share(alpha, 'alpha', 0.0, 0.5)
    target = _share(target_power, 'target_power', 0.0, 1.0)
    if type(expected_accuracy) not in (int, float) or not 1 / parts < expected_accuracy <= 1:
        raise ListeningTestAdvisorError(f'expected_accuracy: must be a number above {1 / parts:.4g}, which is chance, '
                                        'and at most 1')
    accuracy = float(expected_accuracy)
    if seed is not None:
        _whole(seed, 'seed', 0, MAX_SEED)
    spl = _number(listening_spl_dba, 'listening_spl_dba', LISTENING_SPL_DBA, ' dBA')
    clip = _number(clip_seconds, 'clip_seconds', CLIP_SECONDS, ' s')
    rest = _number(rest_seconds, 'rest_seconds', REST_SECONDS, ' s')
    match, levels = (None, None) if configs is None else _level_match(configs)

    findings = _Findings()
    findings.add('level_matching', [(
        'warn', 'No levels were given: it is not verified that the configurations are equally loud.',
        'Measure every configuration at the listening position and give the levels as configs.')]
        if match is None else levels.found['level_matching'], 'The levels are matched by cuts only.')

    critical, p_critical = _critical(test_type, trials, alpha)
    power, wanted = _power(trials, critical, accuracy), _recommended_trials(test_type, alpha, target, accuracy)
    more = ('Expect a higher accuracy, a lower power or a larger alpha: no number of trials up to '
            f'{SEARCH_TRIALS} is enough.' if wanted is None else f'Plan at least {wanted} trials.')
    found = []
    if critical is None:
        found.append(('warn', f'With {trials} trials not even a perfect score is significant at alpha {alpha:g}.',
                      more))
    elif power < target:
        # The power goes up in a saw-tooth, so this can also happen just above the recommended number.
        found.append(('warn', f'The power is {power:.2f}, below the target of {target:g}: a real difference can '
                              'easily be missed.', more if wanted is None or wanted > trials else
                      f'Use {wanted} trials, or some more than {trials}: the power goes up in a saw-tooth.'))
    findings.add('statistics', found, 'The number of trials suits the expected accuracy.')

    session, found = _session(test_type, trials, spl, clip, rest)
    # LUFS say nothing about the level at the ears, so only a measured SPL can contradict the planned one.
    if match is not None and match['metric'] == 'spl_db':
        matched = match['target_level_db']
        if _tidy(matched - spl) > NIOSH_EXCHANGE_DB:
            above = matched > MAX_LISTENING_SPL_DBA
            found.append(('fail' if above else 'warn',
                          f'The matched level of {matched:g} dB is {matched - spl:.1f} dB above the planned {spl:g} dBA'
                          + (f' and above the limit of {MAX_LISTENING_SPL_DBA:g} dBA' if above else '')
                          + '; the noise dose counts the planned level only.',
                          f'Before the test, turn the volume down to the planned {spl:g} dBA and check it with a sound '
                          'level meter, or plan with the level that is really played.'))
    findings.add('hearing_safety', found, 'The level and the length of the session are safe.')

    findings.advise('Give the listener only the worksheet; schedule, seed and inputs reveal the answers.')
    if seed is None:
        findings.advise(f'The fixed seed {DEFAULT_SEED} was used, so the schedule is always the same: give a seed '
                        'the listener does not know.')
    findings.advise('Keep to the planned number of trials: stopping at a good moment makes chance look like a result.')
    if match is not None:
        findings.advise('Apply every trim as a cut, then measure the levels again before the test.')
        if len(match['configs']) > 2:
            findings.advise('One test compares two configurations: plan a separate one for every other pair.')

    prompt, choices = PROMPTS[test_type]
    return _report(
        'plan', findings, test_type=test_type,
        inputs={'test_type': test_type, 'trials': trials, 'alpha': alpha, 'target_power': target,
                'expected_accuracy': accuracy, 'seed': seed, 'listening_spl_dba': spl, 'clip_seconds': clip,
                'rest_seconds': rest, 'configs': None if match is None else match['inputs']['configs']},
        statistics={'chance_probability': 1 / parts, 'tails': tails, 'trials': trials, 'alpha': alpha,
                    'k_critical': critical, 'p_at_k_critical': p_critical, 'expected_accuracy': accuracy,
                    'power': _tidy(power), 'target_power': target, 'recommended_trials': wanted},
        seed=DEFAULT_SEED if seed is None else seed,
        schedule=_schedule(test_type, trials, DEFAULT_SEED if seed is None else seed),
        worksheet=[{'trial': index, 'prompt': prompt, 'choices': list(choices), 'response': ''}
                   for index in range(1, trials + 1)],
        session=session, level_match=match, recommendations=findings.recommendations), findings


def plan_listening_test(*, test_type='abx', trials=16, alpha=DEFAULT_ALPHA, target_power=DEFAULT_POWER,
                        expected_accuracy=DEFAULT_ACCURACY, seed=None, listening_spl_dba=78.0, clip_seconds=30.0,
                        rest_seconds=10.0, configs=None):
    """A blind listening test: its statistics, the answer key, the worksheet and the sound exposure.

    ``k_critical`` is the smallest number of right answers with a p-value of at most ``alpha``, None if there is none.
    For ``ab_preference`` it counts the more frequent answer. ``power`` is the probability to reach it for a listener
    who is right with ``expected_accuracy``. ``recommended_trials`` is the smallest number of trials with the target
    power; because the power goes up in a saw-tooth, a slightly larger number can fall below it again.

    ``schedule`` is the answer key. ``hidden_assignment`` is what X is for ``abx``, what plays first for
    ``ab_preference``, and which of A, B and C matches the hidden reference for ``abc_hr``. Each comes equally often,
    with a difference of at most 1. The same seed gives the same schedule; without one it is 0. ``worksheet`` is for the
    listener and does not contain the key.

    A trial has 3 clips for ``abx`` (A, B, X), 2 for ``ab_preference`` and 4 for ``abc_hr`` (A, B, C and the hidden
    reference), and a rest. NIOSH permits 8 h / 2 ^ ((level - 85) / 3); ``niosh_dose`` is the share of that, with the
    rests counted as if they were loud. Above 85 dBA or 45 minutes the status is ``warn``; above 100 dBA, a dose of 1 or
    240 minutes it is ``fail``. The dose follows ``listening_spl_dba``; if the matched level of ``measured_spl_db`` is
    more than 3 dB above that, the status is at least ``warn``, and ``fail`` if the matched level is above 100 dB.

    ``configs`` are those of ``compute_level_match``, whose result is ``level_match``. Without them the status is at
    least ``warn``. ``inputs`` repeats the arguments.
    """
    return _plan(test_type, trials, alpha, target_power, expected_accuracy, seed, listening_spl_dba, clip_seconds,
                 rest_seconds, configs)[0]


# ---- evaluation ----------------------------------------------------------------------------------
def _advice(test_type, verdict, trials, wanted, share):
    if verdict == 'underpowered':
        return ('No conclusion is possible. ' + (
            f'No number of trials up to {SEARCH_TRIALS} is enough at this alpha.' if wanted is None else
            f'Plan a new test with at least {wanted} trials' + (
                ' that give a preference.' if test_type == 'ab_preference' else '.')))
    if verdict == 'inconclusive':
        return ('No audible benefit is shown, which does not prove that there is none. Keep the simpler and safer DSP '
                'configuration, or plan a new test' + (f' with at least {wanted} trials.' if wanted and wanted > trials
                                                       else '.'))
    if test_type == 'ab_preference':
        return (f"{'A' if share > 0.5 else 'B'} is preferred. Use it only if the levels were matched and it passes the "
                'other safety checks.')
    return ('The difference is audible if the levels were matched. This does not say which one is better: test that '
            'with ab_preference before changing anything.')


def _evaluate(test_type='abx', trials=None, correct=None, prefer_a=None, prefer_b=None, alpha=DEFAULT_ALPHA):
    """(report, findings) of ``evaluate_listening_results``."""
    parts, tails, *_ = TEST_TYPES[_choice(test_type, 'test_type', TEST_TYPES)]
    _whole(trials, 'trials', 1, MAX_TRIALS)
    alpha = _share(alpha, 'alpha', 0.0, 0.5)
    if test_type == 'ab_preference':
        if correct is not None:
            raise ListeningTestAdvisorError('correct: is not for ab_preference; give prefer_a and prefer_b')
        count = _whole(prefer_a, 'prefer_a', 0, trials)
        counted = count + _whole(prefer_b, 'prefer_b', 0, trials)
        if counted > trials:
            raise ListeningTestAdvisorError('prefer_a and prefer_b: are together more than trials')
    else:
        if prefer_a is not None or prefer_b is not None:
            raise ListeningTestAdvisorError(f'prefer_a and prefer_b: are not for {test_type}; give correct')
        count, counted = _whole(correct, 'correct', 0, trials), trials

    p_value, share = _p_value(test_type, counted, count), count / counted if counted else None
    if _p_value(test_type, counted, counted) > alpha:
        verdict = 'underpowered'
    else:
        verdict = 'statistically_significant' if p_value <= alpha else 'inconclusive'
    wanted = _recommended_trials(test_type, alpha, DEFAULT_POWER, DEFAULT_ACCURACY)
    advice = _advice(test_type, verdict, counted, wanted, share)
    found = []
    if verdict == 'underpowered':
        found.append(('warn', f'With {counted} counted trials not even a perfect score is significant at alpha '
                              f'{alpha:g}.', advice))
    else:
        if verdict == 'inconclusive':
            found.append(('warn', 'The answers do not differ enough from chance to show anything.', advice))
        if counted < FEW_TRIALS:
            found.append(('warn', f'Only {counted} trials count: one lucky or unlucky answer changes the result.',
                          'Repeat the test with more trials.'))
    findings = _Findings()
    findings.add('statistics', found, 'The result is statistically significant.')
    return _report(
        'evaluation', findings, test_type=test_type,
        inputs={'test_type': test_type, 'trials': trials, 'correct': correct, 'prefer_a': prefer_a,
                'prefer_b': prefer_b, 'alpha': alpha},
        chance_probability=1 / parts, tails=tails, counted_trials=counted, ties=trials - counted, p_value=p_value,
        alpha=alpha, proportion=None if share is None else _tidy(share), wilson_ci_95=_wilson(count, counted),
        verdict=verdict, recommended_trials=wanted, recommendation=advice), findings


def evaluate_listening_results(*, test_type='abx', trials, correct=None, prefer_a=None, prefer_b=None,
                               alpha=DEFAULT_ALPHA):
    """What the answers of a finished test show.

    ``abx`` and ``abc_hr`` need ``correct``; ``ab_preference`` needs ``prefer_a`` and ``prefer_b``, and what is missing
    from ``trials`` is a tie. Ties do not count for the p-value, the proportion (that of A) or its interval.

    The verdict is ``underpowered`` if not even a perfect score has a p-value of at most ``alpha`` (at 0.05 that is
    below 5 trials for ``abx``, 6 for ``ab_preference`` and 3 for ``abc_hr``), otherwise ``statistically_significant``
    if the p-value is at most ``alpha``, otherwise ``inconclusive``. Fewer than 8 counted trials give a warning in any
    case. ``recommended_trials`` is for a power of 0.8 and an accuracy of 0.85. ``p_value`` is not rounded.

    The status is ``pass`` only for a significant result without a warning. Nothing here knows whether the levels were
    matched. ``inputs`` repeats the arguments.
    """
    return _evaluate(test_type, trials, correct, prefer_a, prefer_b, alpha)[0]


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'level_match': (_level_match, ('configs', 'tolerance_db', 'max_cut_db')),
          'plan': (_plan, ('test_type', 'trials', 'alpha', 'target_power', 'expected_accuracy', 'seed',
                           'listening_spl_dba', 'clip_seconds', 'rest_seconds', 'configs')),
          'evaluation': (_evaluate, ('test_type', 'trials', 'correct', 'prefer_a', 'prefer_b', 'alpha'))}
_FLAGS = ('applied', 'live_sound_changed')
# The check that a wrong field belongs to; everything else is part of the structure.
_FIELD_CHECKS = {
    **dict.fromkeys(('level_match', 'metric', 'target_level_db', 'spread_db', 'tolerance_db', 'max_cut_db', 'configs'),
                    'level_matching'),
    **dict.fromkeys(('statistics', 'chance_probability', 'tails', 'counted_trials', 'ties', 'p_value', 'alpha',
                     'proportion', 'wilson_ci_95', 'verdict', 'recommended_trials', 'recommendation'), 'statistics'),
    **dict.fromkeys(('seed', 'schedule', 'worksheet'), 'schedule'), 'session': 'hearing_safety'}
_CHECKS_OF = {'level_match': ('level_matching',), 'evaluation': ('statistics',), 'plan': CHECKS[2:]}
_REDO = 'Do not use this result; make a new one from the measured values.'


def _differences(expected, claimed, path):
    """Yields what is wrong with ``claimed``. The flags have their own check."""
    if isinstance(expected, dict):
        if not isinstance(claimed, dict):
            yield f'{path}: is missing or not a dict.'
            return
        if any(not isinstance(key, str) or key not in expected for key in claimed):
            yield f'{path}: has an unknown field.'
        for key, value in expected.items():
            if key in _FLAGS:
                continue
            if key in claimed:
                yield from _differences(value, claimed[key], f'{path}.{key}')
            else:
                yield f'{path}.{key}: is missing.'
    elif isinstance(expected, list):
        if not isinstance(claimed, (list, tuple)) or len(claimed) != len(expected):
            yield f'{path}: is not a list of {len(expected)} entries.'
            return
        for index, (value, item) in enumerate(zip(expected, claimed)):
            yield from _differences(value, item, f'{path}[{index}]')
    elif type(expected) is float:           # JSON writers can turn 78.0 into 78
        if type(claimed) not in (int, float) or not math.isclose(expected, claimed, rel_tol=RELATIVE_TOLERANCE):
            yield f'{path}: does not match the recomputed {expected:.6g}.'
    elif type(claimed) is not type(expected) or claimed != expected:
        yield f'{path}: does not match what the inputs give.'


def _claimed_trims(plan):
    """Violations in the claimed trims, whatever the inputs say."""
    match = plan.get('level_match') if plan['kind'] == 'plan' else plan
    rows = match.get('configs') if isinstance(match, dict) else None
    for index, row in enumerate(rows if isinstance(rows, (list, tuple)) else ()):
        if not isinstance(row, dict):
            continue                        # the comparison finds it
        trim, residual = row.get('trim_db'), row.get('residual_db')
        if type(trim) in (int, float) and trim > 0:
            yield ('fail', f'configs[{index}]: has a positive trim; levels are matched by cuts only.',
                   'Never boost to match levels: cut the louder configuration.')
        if type(residual) in (int, float) and residual > MATCH_TOLERANCE_DB:
            yield ('fail', f'configs[{index}]: is not matched to within {MATCH_TOLERANCE_DB:g} dB.',
                   'Match the levels before the test.')


def _audit(plan, findings):
    """Add the checks to ``findings``. Any exception means that the rest cannot be evaluated."""
    if not isinstance(plan, dict) or not plan:
        raise ListeningTestAdvisorError('the result: must be a dict from one of the functions of this module')
    parts = [('', plan)]
    if isinstance(plan.get('level_match'), dict):
        parts.append(('level_match.', plan['level_match']))
    findings.add('read_only', [
        ('fail', f'{prefix}{flag}: must be false; a listening test never changes the sound.',
         'Find out what was changed, and go back to the last safe configuration.')
        for prefix, part in parts for flag in _FLAGS if part.get(flag) is not False],
        'The result states that nothing was applied.')
    kind = _choice(plan.get('kind'), 'kind', _KINDS)
    build, fields = _KINDS[kind]
    checks = _CHECKS_OF[kind]
    found = {name: [] for name in CHECKS}
    if 'level_matching' in checks:
        found['level_matching'] += _claimed_trims(plan)

    try:
        expected, recomputed = build(**_object(plan.get('inputs'), 'inputs', fields))
    except Exception:
        if found['level_matching']:         # still tell what is already known
            findings.add('level_matching', found['level_matching'], '')
        raise
    configs = expected['inputs'].get('configs')
    if kind == 'plan' and configs and not isinstance(plan.get('level_match'), dict):
        spread = expected['level_match']['spread_db']
        found['level_matching'].append(
            ('fail', f'The levels of the configurations are {spread:g} dB apart and the level match is missing.',
             'Match the levels before the test.'))
    if kind == 'evaluation' and plan.get('verdict') == 'statistically_significant' != expected['verdict']:
        found['statistics'].append(
            ('fail', f"The result is claimed to be significant, but the p-value is {expected['p_value']:.4g} at alpha "
                     f"{expected['alpha']:g}.", expected['recommendation']))

    texts = {name: [] for name in CHECKS}
    if any(not isinstance(key, str) or key not in expected for key in plan):
        texts['structure'].append('The result has an unknown field.')
    for key, value in expected.items():
        if key not in _FLAGS:
            texts[_FIELD_CHECKS.get(key, 'structure')] += (
                _differences(value, plan[key], key) if key in plan else [f'{key}: is missing.'])
    for name, items in texts.items():
        found[name] += [('fail', text, _REDO) for text in items[:MAX_DIFFERENCES]]
        if len(items) > MAX_DIFFERENCES:
            found[name].append(('fail', f'{name}: {len(items) - MAX_DIFFERENCES} more differences.', _REDO))
        found[name] += recomputed.found.get(name, [])

    for name, message in (('structure', 'The result is complete and agrees with its inputs.'),
                          ('level_matching', 'The levels are matched by cuts only.'),
                          ('statistics', 'The statistics agree with the inputs.'),
                          ('schedule', 'The schedule is balanced and the worksheet does not reveal it.'),
                          ('hearing_safety', 'The level and the length of the session are safe.')):
        if name == 'structure' or name in checks:
            findings.add(name, found[name], message)
        else:
            findings.skip(name, f'Not part of the kind {kind}.')
    for advice in expected.get('recommendations', ()):
        findings.advise(advice)


def audit_listening_test(plan):
    """Check a result of ``plan_listening_test``, ``compute_level_match`` or ``evaluate_listening_results``.

    Everything is worked out again from ``inputs``: trims, p-values, limits, power, schedule and exposure. A field that
    is missing, unknown or different fails, and so does a result that says anything was applied, has a positive trim, or
    fails on its own. The audit relies on ``inputs``: it cannot tell whether those are what was really measured.

    ``checks``, ``violations``, ``warnings`` and ``recommendations`` say what was found. This never raises: what cannot
    be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings = _Findings()
    try:
        _audit(plan, findings)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, ListeningTestAdvisorError)
                  else f'the result could not be read completely ({type(error).__name__})')
        done = {check['name'] for check in findings.checks}
        if 'structure' in done:             # a check broke off halfway; start again with the reason alone
            findings, done = _Findings(), set()
        findings.add('structure', [('fail', reason, _REDO)], '')
        for name in CHECKS[1:]:
            if name not in done:
                findings.skip(name, 'The result could not be evaluated.')
    findings.checks.sort(key=lambda check: CHECKS.index(check['name']))
    return {**_report('audit', findings), 'checks': findings.checks, 'recommendations': findings.recommendations}
