"""Level matching, trial plans, exact statistics and the audit of blind listening tests.

Standard library only. No device, sound or network. The expected probabilities are summed here as exact fractions, and
the Wilson interval comes from solving its defining equation, not from the formulas of the module.
"""
import ast
from collections import Counter
import copy
from fractions import Fraction
import json
import math
from pathlib import Path
import random
import re
import statistics
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import listening_test_advisor as lt

ROOT = Path(__file__).resolve().parents[1]
NAN, INF = math.nan, math.inf
HUGE = 10 ** 400  # an int that no float can hold
BAD_NUMBERS = (True, False, NAN, INF, -INF, HUGE, -HUGE, '5', [5], {})
CHANCE = {'abx': Fraction(1, 2), 'ab_preference': Fraction(1, 2), 'abc_hr': Fraction(1, 3)}
CLIPS = {'abx': 3, 'ab_preference': 2, 'abc_hr': 4}
KEYS = {'abx': 'AB', 'ab_preference': 'AB', 'abc_hr': 'ABC'}


def configs(*levels, metric='measured_spl_db'):
    return [{'id': f'c{index}', 'label': f'Config {index}', metric: level} for index, level in enumerate(levels)]


def trims(report):
    return [row['trim_db'] for row in report['configs']]


def without(data, *keys):
    return {name: value for name, value in data.items() if name not in keys}


def through_json(value):
    return json.loads(json.dumps(value, allow_nan=False))


def statuses(report):
    return {check['name']: check['status'] for check in report['checks']}


def tail(trials, correct, chance):
    """P(X >= correct), exactly."""
    return sum((math.comb(trials, k) * chance ** k * (1 - chance) ** (trials - k)
                for k in range(correct, trials + 1)), Fraction(0))


def exact_p(test_type, trials, correct):
    if test_type != 'ab_preference':
        return tail(trials, correct, CHANCE[test_type])
    half = Fraction(1, 2)
    return min(Fraction(1), 2 * min(tail(trials, correct, half), tail(trials, trials - correct, half)))


def exact_critical(test_type, trials, alpha):
    """The fewest right answers above chance that are significant."""
    return next((k for k in range(math.ceil(trials * CHANCE[test_type]), trials + 1)
                 if exact_p(test_type, trials, k) <= alpha), None)


def exact_power(test_type, trials, alpha, accuracy):
    critical = exact_critical(test_type, trials, alpha)
    return 0.0 if critical is None else float(tail(trials, critical, Fraction(accuracy)))


def wilson(count, total):
    """The proportions that a score test at 5 % just does not reject, found by bisection."""
    z, share = statistics.NormalDist().inv_cdf(0.975), count / total

    def edge(outside):
        inside = share
        for _ in range(100):
            middle = (inside + outside) / 2
            if abs(share - middle) <= z * math.sqrt(middle * (1 - middle) / total):
                inside = middle
            else:
                outside = middle
        return inside
    return edge(0.0), edge(1.0)


def plan(**options):
    """A plan without a trouble, unless the options make one."""
    return lt.plan_listening_test(**{'seed': 7, 'configs': configs(80, 83), **options})


def evaluate(trials, count, test_type='abx', **options):
    if test_type == 'ab_preference':
        options = {'prefer_a': count, 'prefer_b': trials - count, **options}
    else:
        options = {'correct': count, **options}
    return lt.evaluate_listening_results(test_type=test_type, trials=trials, **options)


class Case(unittest.TestCase):
    def refused(self, function, *args, says='', **options):
        with self.subTest(function=function.__name__, args=repr(args)[:200], options=repr(options)[:200]):
            with self.assertRaises(lt.ListeningTestAdvisorError) as caught:
                function(*args, **options)
            self.assertIsInstance(caught.exception, ValueError)
            self.assertEqual(lt.error_payload(caught.exception),
                             {'code': 'invalid_argument', 'message': str(caught.exception)})
            self.assertIn(says, str(caught.exception))

    def consistent(self, report, status=None):
        """What holds for every result."""
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertEqual(report['schema_version'], 1)
        worst = 'fail' if report['violations'] else 'warn' if report['warnings'] else 'pass'
        self.assertEqual((report['status'], report['ok']), (worst, worst != 'fail'))
        if status:
            self.assertEqual(worst, status, report['violations'] + report['warnings'])
        json.dumps(report, allow_nan=False)
        return report


# ---- loudness ------------------------------------------------------------------------------------
class LevelMatch(Case):
    def match(self, *levels, status='pass', metric='measured_spl_db', **options):
        return self.consistent(lt.compute_level_match(configs(*levels, metric=metric), **options), status)

    def test_the_quietest_is_the_target(self):
        report = self.match(80, 83, 78)
        self.assertEqual(trims(report), [-2, -5, 0])
        self.assertEqual((report['kind'], report['metric']), ('level_match', 'spl_db'))
        self.assertEqual((report['target_level_db'], report['spread_db']), (78, 5))
        self.assertEqual([row['post_match_level_db'] for row in report['configs']], [78, 78, 78])
        self.assertEqual([row['measured_level_db'] for row in report['configs']], [80, 83, 78])
        self.assertEqual([row['id'] for row in report['configs']], ['c0', 'c1', 'c2'])

    def test_lufs(self):
        report = self.match(-23, -18.5, metric='measured_lufs')
        self.assertEqual((report['metric'], report['target_level_db'], trims(report)), ('lufs', -23, [0, -4.5]))

    def test_equal_levels(self):
        for count in range(2, 7):
            values = trims(self.match(*[77.7] * count))
            self.assertEqual(values, [0] * count)
            self.assertTrue(all(math.copysign(1, value) == 1 for value in values), 'a trim of -0.0')

    def test_never_a_boost(self):
        source = random.Random(1)
        for _ in range(500):
            levels = [source.uniform(-120, 140) for _ in range(source.randint(2, 6))]
            report = self.consistent(lt.compute_level_match(configs(*levels), max_cut_db=60))
            self.assertLessEqual(max(trims(report)), 0)
            self.assertEqual(trims(report)[levels.index(min(levels))], 0)
            for level, row in zip(levels, report['configs']):
                self.assertAlmostEqual(level + row['trim_db'], min(levels), delta=0.000501)
                self.assertLessEqual(row['residual_db'], 0.0005)

    def test_the_spread(self):
        for spread, status in ((0, 'pass'), (12, 'pass'), (12.1, 'warn'), (24, 'warn'), (24.1, 'fail')):
            with self.subTest(spread):
                self.assertEqual(self.match(70, 70 + spread, status=status)['spread_db'], spread)

    def test_the_largest_cut(self):
        self.match(70, 75, max_cut_db=5)
        self.match(70, 75.1, max_cut_db=5, status='fail')
        self.match(70, 110, max_cut_db=60, status='warn')
        for value in (0.9, 60.1, None, *BAD_NUMBERS):
            self.refused(lt.compute_level_match, configs(70, 75), max_cut_db=value, says='max_cut_db')

    def test_the_tolerance(self):
        # A trim has steps of 0.001 dB, so only a tolerance below that can fail.
        report = self.match(70, 70.0004, tolerance_db=0, status='fail')
        self.assertEqual(report['configs'][1]['residual_db'], 0.0004)
        self.match(70, 70.0004, tolerance_db=0.001)
        self.match(70, 73, tolerance_db=0)
        self.assertEqual(self.match(70, 73, tolerance_db=3)['tolerance_db'], 3)
        for value in (-0.1, 3.1, None, *BAD_NUMBERS):
            self.refused(lt.compute_level_match, configs(70, 75), tolerance_db=value, says='tolerance_db')

    def test_refused_configurations(self):
        one, two = configs(70, 75)
        for value in (None, {}, 'ab', 5, [], [one], configs(*range(70, 77)), [one, None], [one, 'x'],
                      [one, {**two, 'extra': 1}], [one, {**two, 1: 1}],                  # unknown keys
                      [one, without(two, 'measured_spl_db')], [one, {**two, 'measured_spl_db': None}],
                      [one, {**two, 'measured_lufs': -20}],                              # both metrics
                      [one, {**without(two, 'measured_spl_db'), 'measured_lufs': -20}],  # mixed metrics
                      [one, {**two, 'id': one['id']}], [one, {**two, 'id': f" {one['id']} "}],
                      [one, without(two, 'id')], [one, without(two, 'label')]):
            self.refused(lt.compute_level_match, value)
        for name in ('', '  ', 'x' * 65, 'a\nb', 5, None, True, ['a']):
            self.refused(lt.compute_level_match, [one, {**two, 'id': name}], says='id')
            self.refused(lt.compute_level_match, [one, {**two, 'label': name}], says='label')
        for level in (*BAD_NUMBERS, -120.1, 140.1):
            self.refused(lt.compute_level_match, [one, {**two, 'measured_spl_db': level}], says='measured_spl_db')

    def test_the_limits_are_allowed(self):
        self.match(*[-120] * 6)
        self.match(140, 140)
        lt.compute_level_match([{**config, 'id': config['id'] + 'x' * 62} for config in configs(70, 71)])

    def test_the_input_is_not_changed(self):
        value = configs(80, 83)
        before = copy.deepcopy(value)
        lt.compute_level_match(value)
        self.assertEqual(value, before)


# ---- statistics ----------------------------------------------------------------------------------
class Statistics(Case):
    def test_known_values(self):
        for trials, correct, expected in ((8, 8, 1 / 256), (8, 7, 9 / 256), (4, 4, 0.0625), (16, 0, 1.0)):
            self.assertEqual(evaluate(trials, correct)['p_value'], expected)
        self.assertAlmostEqual(evaluate(16, 12)['p_value'], 0.0384, places=4)
        self.assertAlmostEqual(evaluate(16, 11)['p_value'], 0.105, places=3)
        self.assertEqual(evaluate(3, 3, 'abc_hr')['p_value'], 1 / 27)
        self.assertEqual(evaluate(6, 6, 'ab_preference')['p_value'], 2 / 64)

    def test_against_the_sum(self):
        for test_type in lt.TEST_TYPES:
            for trials in (1, 2, 5, 8, 13, 16, 25, 40):
                for correct in range(trials + 1):
                    with self.subTest(test_type=test_type, trials=trials, correct=correct):
                        report = evaluate(trials, correct, test_type)
                        self.assertTrue(math.isclose(
                            report['p_value'], exact_p(test_type, trials, correct), rel_tol=1e-12))

    def test_two_tailed(self):
        for count in range(21):
            self.assertEqual(evaluate(20, count, 'ab_preference')['p_value'],
                             evaluate(20, 20 - count, 'ab_preference')['p_value'])
        self.assertEqual(evaluate(20, 10, 'ab_preference')['p_value'], 1.0)

    def test_many_trials(self):
        report = self.consistent(evaluate(5000, 2600))
        self.assertTrue(math.isclose(report['p_value'], sum(math.comb(5000, k) for k in range(2600, 5001)) / 2 ** 5000,
                                     rel_tol=1e-12))
        self.assertEqual(evaluate(5000, 5000)['p_value'], 0.0)  # too small for a float

    def test_critical_and_power(self):
        for test_type in lt.TEST_TYPES:
            for trials in (1, 4, 5, 6, 8, 16, 30):
                for alpha in (0.01, 0.05, 0.2):
                    with self.subTest(test_type=test_type, trials=trials, alpha=alpha):
                        shown = plan(test_type=test_type, trials=trials, alpha=alpha)['statistics']
                        critical = exact_critical(test_type, trials, alpha)
                        self.assertEqual(shown['k_critical'], critical)
                        if critical is None:
                            self.assertIsNone(shown['p_at_k_critical'])
                        else:
                            self.assertAlmostEqual(shown['p_at_k_critical'],
                                                   float(exact_p(test_type, trials, critical)), places=12)
                        self.assertAlmostEqual(shown['power'], exact_power(test_type, trials, alpha, 0.85), places=6)
        shown = plan(trials=16)['statistics']
        self.assertEqual(shown['k_critical'], 12)
        self.assertAlmostEqual(shown['p_at_k_critical'], 0.0384, places=4)

    def test_alpha_itself_is_significant(self):
        self.assertEqual(evaluate(4, 4, alpha=0.0625)['verdict'], 'statistically_significant')
        self.assertEqual(plan(trials=4, alpha=0.0625)['statistics']['k_critical'], 4)

    def test_power_grows_with_the_trials(self):
        for test_type in lt.TEST_TYPES:
            values = [plan(test_type=test_type, trials=trials, expected_accuracy=0.7)['statistics']['power']
                      for trials in (10, 20, 40, 80)]  # below that, the saw-tooth is larger
            self.assertEqual(values, sorted(set(values)))
        self.assertEqual(plan(expected_accuracy=1)['statistics']['power'], 1.0)

    def test_recommended_trials(self):
        for test_type, wanted in (('abx', 13), ('ab_preference', 15), ('abc_hr', 5)):
            with self.subTest(test_type):
                self.assertEqual(plan(test_type=test_type)['statistics']['recommended_trials'], wanted)
                self.assertEqual(evaluate(16, 10, test_type)['recommended_trials'], wanted)
                powers = [exact_power(test_type, trials, 0.05, 0.85) for trials in range(1, wanted + 1)]
                self.assertGreaterEqual(powers.pop(), 0.8)
                self.assertLess(max(powers), 0.8)
        # A perfect listener still needs the fewest trials that can be significant.
        self.assertEqual(plan(expected_accuracy=1)['statistics']['recommended_trials'], 5)
        self.assertIsNone(plan(expected_accuracy=0.501)['statistics']['recommended_trials'])

    def test_wilson(self):
        known = evaluate(16, 13)['wilson_ci_95']
        self.assertAlmostEqual(known['low'], 0.5699, places=4)
        self.assertAlmostEqual(known['high'], 0.9341, places=4)
        for trials in (1, 4, 16, 50):
            for correct in {0, 1, trials // 2, trials}:
                shown = evaluate(trials, correct)['wilson_ci_95']
                low, high = wilson(correct, trials)
                self.assertAlmostEqual(shown['low'], low, places=5)
                self.assertAlmostEqual(shown['high'], high, places=5)


# ---- evaluation ----------------------------------------------------------------------------------
class Evaluation(Case):
    def test_verdicts(self):
        for trials, correct, test_type, verdict, status in (
                (16, 13, 'abx', 'statistically_significant', 'pass'),
                (16, 12, 'abx', 'statistically_significant', 'pass'),
                (16, 11, 'abx', 'inconclusive', 'warn'), (16, 0, 'abx', 'inconclusive', 'warn'),
                (4, 4, 'abx', 'underpowered', 'warn'), (4, 0, 'abx', 'underpowered', 'warn'),
                (5, 5, 'abx', 'statistically_significant', 'warn'),   # significant, but few trials
                (2, 2, 'abc_hr', 'underpowered', 'warn'), (3, 3, 'abc_hr', 'statistically_significant', 'warn'),
                (5, 5, 'ab_preference', 'underpowered', 'warn'),
                (6, 6, 'ab_preference', 'statistically_significant', 'warn'),
                (20, 16, 'ab_preference', 'statistically_significant', 'pass'),
                (20, 4, 'ab_preference', 'statistically_significant', 'pass')):
            with self.subTest(test_type=test_type, trials=trials, correct=correct):
                report = self.consistent(evaluate(trials, correct, test_type), status)
                self.assertEqual((report['kind'], report['verdict']), ('evaluation', verdict))
                self.assertEqual(report['proportion'], correct / trials)
                self.assertTrue(report['recommendation'])

    def test_the_recommendation(self):
        self.assertIn('Keep the simpler', evaluate(16, 11)['recommendation'])
        self.assertIn('at least 13 trials', evaluate(4, 4)['recommendation'])
        self.assertIn('ab_preference', evaluate(16, 13)['recommendation'])
        self.assertTrue(evaluate(20, 16, 'ab_preference')['recommendation'].startswith('A is preferred'))
        self.assertTrue(evaluate(20, 4, 'ab_preference')['recommendation'].startswith('B is preferred'))

    def test_ties(self):
        report = self.consistent(evaluate(20, 14, 'ab_preference', prefer_b=3), 'pass')
        self.assertEqual((report['ties'], report['counted_trials']), (3, 17))
        for name in ('p_value', 'proportion', 'wilson_ci_95'):
            self.assertEqual(report[name], evaluate(17, 14, 'ab_preference')[name])
        report = self.consistent(evaluate(10, 0, 'ab_preference', prefer_b=0), 'warn')
        self.assertEqual((report['ties'], report['p_value'], report['proportion'], report['verdict']),
                         (10, 1.0, None, 'underpowered'))
        self.assertEqual(report['wilson_ci_95'], {'low': 0.0, 'high': 1.0})

    def test_the_answers_must_fit_the_test(self):
        run = lt.evaluate_listening_results
        for test_type in ('abx', 'abc_hr'):
            for answers in ({}, {'prefer_a': 5, 'prefer_b': 5}, {'correct': 5, 'prefer_a': 5},
                            {'correct': 5, 'prefer_b': 0}, {'correct': 11}, {'correct': -1}):
                self.refused(run, test_type=test_type, trials=10, **answers)
        for answers in ({}, {'correct': 5}, {'prefer_a': 5}, {'prefer_b': 5}, {'prefer_a': 6, 'prefer_b': 5},
                        {'prefer_a': 5, 'prefer_b': 5, 'correct': 5}, {'prefer_a': -1, 'prefer_b': 5}):
            self.refused(run, test_type='ab_preference', trials=10, **answers)

    def test_refused_values(self):
        run = lt.evaluate_listening_results
        for value in (*BAD_NUMBERS, 0, -1, 10.0, 100_001, None):
            self.refused(run, trials=value, correct=0, says='trials')
        for value in (*BAD_NUMBERS, 5.0):
            self.refused(run, trials=10, correct=value, says='correct')
            self.refused(run, test_type='ab_preference', trials=10, prefer_a=value, prefer_b=0, says='prefer_a')
            self.refused(run, test_type='ab_preference', trials=10, prefer_a=0, prefer_b=value, says='prefer_b')
        for value in (*BAD_NUMBERS, 0, 0.5, None):
            self.refused(run, trials=10, correct=5, alpha=value, says='alpha')
        for value in ('ABX', '', None, 1, ['abx'], {}):
            self.refused(run, test_type=value, trials=10, correct=5, says='test_type')


# ---- plan ----------------------------------------------------------------------------------------
class Plan(Case):
    def test_defaults(self):
        report = self.consistent(lt.plan_listening_test(), 'warn')
        self.assertEqual((report['kind'], report['test_type'], len(report['schedule'])), ('plan', 'abx', 16))
        self.assertIsNone(report['level_match'])
        self.assertIn('No levels were given', report['warnings'][0])
        self.assertTrue(any('fixed seed' in text for text in report['recommendations']))
        self.assertEqual(report['schedule'], lt.plan_listening_test(seed=0)['schedule'])
        self.consistent(plan(), 'pass')

    def test_the_seed(self):
        for test_type in lt.TEST_TYPES:
            self.assertEqual(plan(test_type=test_type, seed=5), plan(test_type=test_type, seed=5))
            schedules = {json.dumps(plan(test_type=test_type, seed=seed)['schedule']) for seed in range(20)}
            self.assertGreater(len(schedules), 15)
        state = random.getstate()
        plan()
        self.assertEqual(random.getstate(), state, 'the global generator was used')
        self.assertEqual(plan(seed=2 ** 63 - 1)['seed'], 2 ** 63 - 1)
        for value in (*BAD_NUMBERS, -1, 1.0, 2 ** 63):
            self.refused(plan, seed=value, says='seed')

    def test_the_schedule_is_balanced(self):
        for test_type, letters in KEYS.items():
            for trials in (*range(1, 14), 16, 100, 500):
                for seed in range(3):
                    schedule = plan(test_type=test_type, trials=trials, seed=seed)['schedule']
                    self.assertEqual([row['trial'] for row in schedule], list(range(1, trials + 1)))
                    counts = Counter(row['hidden_assignment'] for row in schedule)
                    self.assertLessEqual(set(counts), set(letters))
                    shares = [counts[letter] for letter in letters]
                    self.assertLessEqual(max(shares) - min(shares), 1)

    def test_the_worksheet_does_not_reveal_the_key(self):
        for test_type in lt.TEST_TYPES:
            one, other = (plan(test_type=test_type, seed=seed) for seed in (1, 2))
            self.assertNotEqual(one['schedule'], other['schedule'])
            self.assertEqual(one['worksheet'], other['worksheet'])
            self.assertEqual(len(one['worksheet']), len(one['schedule']))
            for index, row in enumerate(one['worksheet'], 1):
                self.assertEqual(set(row), {'trial', 'prompt', 'choices', 'response'})
                self.assertEqual((row['trial'], row['response']), (index, ''))
                self.assertEqual(len(row['choices']), len(KEYS[test_type]))

    def test_refused_values(self):
        for value in ('ABX', '', None, 1, ['abx'], {}):
            self.refused(plan, test_type=value, says='test_type')
        for name, values in (('trials', (0, -1, 501, 16.0, None)), ('alpha', (0, 0.5, -0.1, None)),
                             ('target_power', (0, 1, None)), ('expected_accuracy', (0, 1.01, None)),
                             ('listening_spl_dba', (29.9, 130.1, None)), ('clip_seconds', (0.9, 600.1, None)),
                             ('rest_seconds', (-0.1, 600.1, None))):
            for value in (*values, *BAD_NUMBERS):
                self.refused(plan, says=name, **{name: value})
        for value in ([], {}, configs(80), [*configs(80), *configs(-20, metric='measured_lufs')]):
            self.refused(plan, configs=value, says='configs')

    def test_the_expected_accuracy_must_be_above_chance(self):
        for test_type in ('abx', 'ab_preference'):
            self.refused(plan, test_type=test_type, expected_accuracy=0.5, says='chance')
            self.refused(plan, test_type=test_type, expected_accuracy=0.4, says='chance')
        self.refused(plan, test_type='abc_hr', expected_accuracy=1 / 3, says='chance')
        plan(test_type='abc_hr', expected_accuracy=0.4)

    def test_too_few_trials(self):
        report = self.consistent(plan(trials=4), 'warn')
        self.assertEqual((report['statistics']['k_critical'], report['statistics']['power']), (None, 0.0))
        self.assertIn('Plan at least 13 trials.', report['recommendations'])
        self.consistent(plan(trials=12), 'warn')
        self.consistent(plan(trials=13), 'pass')
        # 15 trials are enough here, but the 16th needs one more right answer.
        self.consistent(plan(test_type='ab_preference', trials=15), 'pass')
        report = self.consistent(plan(test_type='ab_preference', trials=16), 'warn')
        self.assertTrue(any('saw-tooth' in text for text in report['recommendations']))

    def test_the_length(self):
        for test_type, clips in CLIPS.items():
            session = plan(test_type=test_type, trials=20, clip_seconds=12, rest_seconds=9)['session']
            self.assertEqual(session['presentations_per_trial'], clips)
            self.assertEqual(session['total_seconds'], 20 * (clips * 12 + 9))
            self.assertAlmostEqual(session['total_minutes'], 20 * (clips * 12 + 9) / 60, places=6)
        # Each trial takes 60 s.
        for trials, status in ((45, 'pass'), (46, 'warn'), (240, 'warn'), (241, 'fail')):
            with self.subTest(trials):
                report = self.consistent(plan(trials=trials, clip_seconds=20, rest_seconds=0), status)
                self.assertEqual(report['session']['total_minutes'], trials)

    def test_the_level(self):
        for level, status in ((85, 'pass'), (85.1, 'warn'), (100, 'warn'), (100.1, 'fail')):
            with self.subTest(level):
                # 16 trials of 12 s, so that the dose stays small.
                report = self.consistent(plan(listening_spl_dba=level, clip_seconds=4, rest_seconds=0), status)
                self.assertLess(report['session']['niosh_dose'], 1)

    def test_the_noise_dose(self):
        for level, hours in ((85, 8), (88, 4), (91, 2), (100, 0.25), (82, 16)):
            session = plan(listening_spl_dba=level)['session']
            self.assertAlmostEqual(session['niosh_permitted_hours'], hours, places=6)
            self.assertAlmostEqual(session['niosh_dose'], session['total_seconds'] / 3600 / hours, places=6)
        # 15 minutes at 100 dBA are the whole dose of a day.
        self.assertEqual(self.consistent(plan(trials=15, listening_spl_dba=100, clip_seconds=20, rest_seconds=0),
                                         'warn')['session']['niosh_dose'], 1)
        report = self.consistent(plan(trials=16, listening_spl_dba=100, clip_seconds=20, rest_seconds=0), 'fail')
        self.assertTrue(any('NIOSH' in text for text in report['violations']))

    def test_the_level_match(self):
        report = plan()
        self.assertEqual(report['level_match'], lt.compute_level_match(configs(80, 83)))
        self.consistent(plan(configs=configs(80, 93)), 'warn')
        report = self.consistent(plan(configs=configs(80, 110)), 'fail')
        self.assertEqual(report['level_match']['status'], 'fail')
        self.assertTrue(set(report['level_match']['violations']) <= set(report['violations']))

    def test_the_advice_for_the_levels(self):
        def advice(*levels, **options):
            return ' '.join(plan(configs=configs(*levels), **options)['recommendations'])
        self.assertIn('Apply every trim as a cut', advice(80, 83))
        self.assertNotIn('every other pair', advice(80, 83))
        self.assertIn('every other pair', advice(80, 83, 81))
        self.assertNotIn('turn the volume down', advice(81, 83))
        self.assertIn('turn the volume down', advice(81.1, 83))

    def test_f04_a_matched_level_far_above_the_plan(self):
        for levels, planned, status in (((112.0, 112.1), 78, 'fail'), ((100.1, 101), 78, 'fail'),
                                        ((100, 101), 78, 'warn'), ((81.1, 83), 78, 'warn'), ((81, 120), 78, None), ((81.1, 83), 78.1, 'pass'),
                                        ((84, 85), 84, 'pass')):
            with self.subTest(levels=levels, planned=planned):
                report = plan(configs=configs(*levels), listening_spl_dba=planned)
                troubles = [text for text in report['violations'] + report['warnings'] if 'matched level' in text]
                self.assertEqual(len(troubles), status in ('warn', 'fail'))
                if status:
                    self.consistent(report, status)
                if status == 'fail':
                    self.assertIn('112' if levels[0] == 112 else '100.1', report['violations'][0])

    def test_f04_lufs_are_no_level_at_the_ears(self):
        self.consistent(plan(configs=configs(112.0, 112.1, metric='measured_lufs')), 'pass')


# ---- audit ---------------------------------------------------------------------------------------
class Audit(Case):
    def audit(self, value, status):
        report = self.consistent(lt.audit_listening_test(value), status)
        self.assertEqual(report['kind'], 'audit')
        self.assertEqual(tuple(check['name'] for check in report['checks']), lt.CHECKS)
        found = set(statuses(report).values())
        self.assertLessEqual(found, {'pass', 'warn', 'fail', 'skipped'})
        self.assertEqual('fail' in found, status == 'fail')
        return report

    def tampered(self, source, change, check):
        """The audit fails at ``check`` after ``change`` was made to a copy."""
        value = through_json(source)
        change(value)
        self.assertNotEqual(json.dumps(value), json.dumps(source), 'nothing was changed')  # 0 == False
        report = self.audit(value, 'fail')
        self.assertEqual(statuses(report)[check], 'fail', report['violations'])
        return report

    def test_genuine_results(self):
        for source, status in (
                (lt.compute_level_match(configs(80, 83, 78)), 'pass'),
                (lt.compute_level_match(configs(-23, -18.3, metric='measured_lufs'), tolerance_db=1), 'pass'),
                (lt.compute_level_match(configs(70, 90)), 'warn'), (lt.compute_level_match(configs(70, 100)), 'fail'),
                (plan(), 'pass'), (plan(test_type='abc_hr', trials=17), 'pass'),
                (plan(test_type='ab_preference', trials=15), 'pass'), (plan(trials=4), 'warn'),
                (lt.plan_listening_test(), 'warn'), (plan(listening_spl_dba=101), 'fail'),
                (plan(configs=configs(70, 100)), 'fail'),
                (evaluate(16, 13), 'pass'), (evaluate(16, 11), 'warn'), (evaluate(4, 4), 'warn'),
                (evaluate(16, 9, 'abc_hr'), 'pass'), (evaluate(20, 14, 'ab_preference', prefer_b=3), 'pass'),
                (evaluate(10, 0, 'ab_preference', prefer_b=0), 'warn')):
            with self.subTest(kind=source['kind'], inputs=source['inputs']):
                before = copy.deepcopy(source)
                self.assertEqual(self.audit(source, status), self.audit(through_json(source), status))
                self.assertEqual(source, before)

    def test_the_checks_of_each_kind(self):
        for source, checks in ((lt.compute_level_match(configs(80, 83)), {'level_matching'}),
                               (evaluate(16, 13), {'statistics'}), (plan(), set(lt.CHECKS))):
            found = statuses(self.audit(source, 'pass'))
            self.assertEqual({name for name in found if found[name] == 'pass'}, checks | {'structure', 'read_only'})

    def test_whole_numbers_from_other_json_writers(self):
        def whole(value):
            if isinstance(value, dict):
                return {key: whole(item) for key, item in value.items()}
            if isinstance(value, list):
                return [whole(item) for item in value]
            return int(value) if type(value) is float and value.is_integer() else value
        self.audit(whole(plan()), 'pass')

    def test_the_flags(self):
        for source in (lt.compute_level_match(configs(80, 83)), plan(), evaluate(16, 13)):
            parts = [lambda value: value]
            if source['kind'] == 'plan':
                parts.append(lambda value: value['level_match'])
            for part in parts:
                for flag in ('applied', 'live_sound_changed'):
                    for claim in (True, None, 0, 'false', []):
                        self.tampered(source, lambda value: part(value).update({flag: claim}), 'read_only')
                    self.tampered(source, lambda value: part(value).pop(flag), 'read_only')

    def test_a_positive_trim(self):
        report = self.tampered(lt.compute_level_match(configs(80, 83)),
                               lambda value: value['configs'][0].update(trim_db=3.0), 'level_matching')
        self.assertIn('positive trim', report['violations'][0])
        report = self.tampered(plan(), lambda value: value['level_match']['configs'][0].update(trim_db=0.001),
                               'level_matching')
        self.assertIn('positive trim', report['violations'][0])

        def unreadable(value):              # still told if the inputs are of no use
            value['configs'][0]['trim_db'] = 3.0
            del value['inputs']
        report = self.tampered(lt.compute_level_match(configs(80, 83)), unreadable, 'structure')
        self.assertIn('positive trim', ' '.join(report['violations']))

    def test_wrong_levels(self):
        source = lt.compute_level_match(configs(80, 83))
        for change in (lambda value: value['configs'][1].update(trim_db=-2.0),
                       lambda value: value['configs'][1].update(residual_db=1.0),
                       lambda value: value['configs'].pop(), lambda value: value.update(spread_db=0.0),
                       lambda value: value['inputs']['configs'][1].update(measured_spl_db=90)):
            self.tampered(source, change, 'level_matching')

    def test_a_missing_level_match(self):
        for change in (lambda value: value.update(level_match=None), lambda value: value.pop('level_match')):
            report = self.tampered(plan(), change, 'level_matching')
            self.assertIn('level match is missing', report['violations'][0])
        self.tampered(plan(), lambda value: value['inputs'].update(configs=None), 'level_matching')

    def test_wrong_statistics(self):
        source = evaluate(16, 11)
        for change in (lambda value: value.update(p_value=0.04), lambda value: value.update(p_value=0.10505),
                       lambda value: value.update(proportion=0.9), lambda value: value['wilson_ci_95'].update(low=0.6),
                       lambda value: value['inputs'].update(correct=12), lambda value: value.update(alpha=0.2)):
            self.tampered(source, change, 'statistics')
        report = self.tampered(source, lambda value: value.update(verdict='statistically_significant'), 'statistics')
        self.assertIn('claimed to be significant', report['violations'][0])
        self.assertIn('0.1051', report['violations'][0])
        for change in (lambda value: value['statistics'].update(k_critical=11),
                       lambda value: value['statistics'].update(power=0.99),
                       lambda value: value['statistics'].pop('recommended_trials')):
            self.tampered(plan(), change, 'statistics')

    def test_a_wrong_schedule(self):
        other = {'A': 'B', 'B': 'A'}
        for change in (lambda value: value['schedule'][0].update(
                           hidden_assignment=other[value['schedule'][0]['hidden_assignment']]),
                       lambda value: value['schedule'].pop(), lambda value: value.update(seed=8),
                       lambda value: value['worksheet'][0].update(hidden_assignment='A'),
                       lambda value: value['worksheet'][0].update(response='A')):
            self.tampered(plan(), change, 'schedule')

    def test_a_wrong_exposure(self):
        for name, value in (('niosh_dose', 0.001), ('listening_spl_dba', 70), ('total_minutes', 1)):
            self.tampered(plan(), lambda data: data['session'].update({name: value}), 'hearing_safety')

    def test_f04_the_audit_of_a_matched_level_far_above_the_plan(self):
        for levels, status in (((112.0, 112.1), 'fail'), ((90, 91), 'warn')):
            source = plan(configs=configs(*levels))
            for value in (source, through_json(source)):
                report = self.audit(value, status)
                self.assertEqual(statuses(report)['hearing_safety'], status)
                self.assertNotIn('fail', {statuses(report)[name] for name in lt.CHECKS if name != 'hearing_safety'})
            self.tampered(source, lambda value: value.update(ok=True, status='pass', violations=[], warnings=[]),
                          'structure')

    def test_a_hidden_failure(self):
        """A failed result does not pass by saying that it is fine."""
        self.tampered(plan(listening_spl_dba=110), lambda value: value.update(ok=True, status='pass', violations=[]),
                      'hearing_safety')

    def test_every_field_is_needed_and_no_other(self):
        for source in (lt.compute_level_match(configs(80, 83)), plan(), evaluate(16, 13)):
            for name in source:
                self.audit(without(source, name), 'fail')
            for name in source['inputs']:
                self.audit({**source, 'inputs': without(source['inputs'], name)}, 'fail')
            for extra in ({'extra': 1}, {1: 1}, {'extra': None}):
                self.audit({**source, **extra}, 'fail')
                self.audit({**source, 'inputs': {**source['inputs'], **extra}}, 'fail')
        self.tampered(plan(), lambda value: value['session'].update(extra=1), 'hearing_safety')

    def test_junk_anywhere(self):
        def paths(value, path=()):
            if path:
                yield path
            items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
            for key, item in items:
                yield from paths(item, (*path, key))

        for source in (lt.compute_level_match(configs(80, 83)), plan(trials=4),
                       evaluate(20, 14, 'ab_preference', prefer_b=3)):
            for path in paths(source):
                for junk in (*BAD_NUMBERS, None, object(), [None], {1: 2}):
                    value = copy.deepcopy(source)
                    target = value
                    for key in path[:-1]:
                        target = target[key]
                    if type(target[path[-1]]) is type(junk) and target[path[-1]] == junk:
                        continue
                    target[path[-1]] = junk
                    report = lt.audit_listening_test(value)
                    self.assertEqual(report['status'], 'fail', (source['kind'], path, junk))
                    json.dumps(report, allow_nan=False)

    def test_a_bool_is_not_a_number(self):
        source = lt.evaluate_listening_results(trials=1, correct=1)
        for name in ('trials', 'correct'):
            self.audit({**source, 'inputs': {**source['inputs'], name: True}}, 'fail')
        self.audit({**source, 'counted_trials': True}, 'fail')
        self.audit({**source, 'ties': False}, 'fail')
        self.audit({**source, 'schema_version': True}, 'fail')
        self.audit({**source, 'ok': 1}, 'fail')

    def test_malformed_results(self):
        loop = {}
        loop.update(kind='plan', inputs=loop, level_match=loop, configs=[loop])
        deep = []
        for _ in range(5000):
            deep = [deep]

        class Hostile(dict):
            def get(self, *_):
                raise RuntimeError('no')

            def items(self):
                raise RuntimeError('no')
        good = plan()
        for value in (None, {}, [], [good], (), 'plan', b'plan', 1, 1.5, True, NAN, INF, object(), deep, loop, {1: 2},
                      Hostile(good), {'kind': 'plan'}, {'kind': 'audit'}, {'kind': ['plan']}, {'kind': None},
                      {'inputs': good['inputs']}, {**good, 'kind': 'level_match'}, {**good, 'kind': 'evaluation'},
                      {**good, 'inputs': Hostile(good['inputs'])}, {**good, 'inputs': deep},
                      {**good, 'level_match': Hostile(good['level_match'])}, {**good, 'level_match': deep},
                      {**good, 'level_match': loop}, {**good, 'schedule': loop}, {**good, 'schedule': deep},
                      lt.audit_listening_test(good)):
            with self.subTest(value=type(value).__name__):
                self.audit(value, 'fail')
        report = self.audit(None, 'fail')
        self.assertEqual(statuses(report), {'structure': 'fail', **dict.fromkeys(lt.CHECKS[1:], 'skipped')})


# ---- repository ----------------------------------------------------------------------------------
class Repository(Case):
    PAGE = ROOT / 'docs/listening-test-advisor.md'

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(), re.MULTILINE)
        self.assertEqual(names.count(Path(__file__).name), 1)

    def test_the_module_only_calculates(self):
        tree = ast.parse(Path(lt.__file__).read_text())
        imports = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(imports, {'math', 'random'})
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)])
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        self.assertFalse(names & {'open', 'exec', 'eval', 'print', '__import__'})

    def test_the_examples_in_the_documentation(self):
        """The Python examples run one after the other, and each gives the JSON below it, as far as that is shown."""
        text = self.PAGE.read_text()
        examples = re.findall(r'<!-- example: (\w+) -->\n+```python\n(.*?)```\n+(?:The result, shortened:\n+)?'
                              r'```json\n(.*?)```', text, re.DOTALL)
        self.assertEqual(len(examples), text.count('<!-- example:'))
        self.assertEqual(text.count('```json'), len(examples), 'a JSON block that is not verified')
        self.assertEqual({name for name in ('compute_level_match', 'plan_listening_test', 'evaluate_listening_results',
                                            'audit_listening_test') for _, code, _ in examples if name in code},
                         {'compute_level_match', 'plan_listening_test', 'evaluate_listening_results',
                          'audit_listening_test'})
        names = {}
        for name, code, shown in examples:
            with self.subTest(name):
                exec(compile(code, str(self.PAGE), 'exec'), names)
                self.contains(names[name], json.loads(shown))

    def contains(self, result, shown):
        if isinstance(shown, dict):
            for key, value in shown.items():
                self.contains(result[key], value)
        elif isinstance(shown, list) and shown and isinstance(shown[0], dict):
            self.assertEqual(len(result), len(shown))
            for one, other in zip(result, shown):
                self.contains(one, other)
        else:
            self.assertEqual(result, shown)

    def test_the_tables_in_the_documentation(self):
        text = self.PAGE.read_text()
        rows = re.findall(r'^\| (\d+) \| (\d+|none) \| (\d+|none) \| (\d+|none) \|$', text, re.MULTILINE)
        self.assertGreater(len(rows), 4)
        for trials, *shown in rows:
            self.assertEqual(shown, [str(exact_critical(test_type, int(trials), 0.05) or 'none')
                                     for test_type in ('abx', 'ab_preference', 'abc_hr')], trials)
        rows = re.findall(r'^\| `(\w+)` \| [^|]+ \| 1/(\d) \| (one|two)-tailed \| (\d+) \| (\d+) \|$', text,
                          re.MULTILINE)
        self.assertEqual({name: tuple(map(str, shown)) for name, *shown in rows}, {
            name: (str(CHANCE[name].denominator), 'two' if name == 'ab_preference' else 'one', str(CLIPS[name]),
                   str(plan(test_type=name)['statistics']['recommended_trials'])) for name in lt.TEST_TYPES})

    def test_the_documentation_does_not_name_a_host(self):
        # scripts/check-no-host-values.py knows the values of real hosts; this page has no address, path or device at all.
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/home/|\bhw:|@', self.PAGE.read_text()))

    def test_the_links_in_the_documentation(self):
        text = self.PAGE.read_text()
        anchors = {re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                   for title in re.findall(r'^#+ (.+)$', text, re.MULTILINE)}
        for target in re.findall(r'\]\(([^)]+)\)', text):
            path, _, anchor = target.partition('#')
            with self.subTest(target):
                self.assertTrue((self.PAGE.parent / path).is_file() if path else anchor in anchors)


if __name__ == '__main__':
    unittest.main()
