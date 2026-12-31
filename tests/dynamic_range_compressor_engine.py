"""Dynamic range compressor engine: curve, verdicts, limits, CamillaDSP output and command line. Synthetic, stdlib only."""
import contextlib
import copy
import io
import itertools
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from garage_audio import dynamic_range_compressor_engine as drc

ROOT = Path(__file__).resolve().parents[1]
COMMAND = (sys.executable, '-B', '-m', 'garage_audio.dynamic_range_compressor_engine')
UNSAFE = 'unsafe-positive-makeup-gain-fail'
VERDICTS = {
    'late-night-garage-jazz': 'pass', 'late-night-movie-dialogue': 'pass', 'woodshop-dust-collector-podcast': 'pass',
    'gentle-workshop-rock-leveler': 'pass', 'transparent-audiophile-bypass': 'pass',
    'sub-heavy-fast-release-pump-warn': 'warn', 'overcompressed-squashed-warn': 'warn', UNSAFE: 'fail'}
EMITTING = [name for name in VERDICTS if name != UNSAFE]
THRESHOLDS = (-40.0, -30.0, -18.5, -6.0, -1.0)
RATIOS = (1.0, 1.5, 2.0, 4.0, 10.0)
KNEES = (0.0, 0.5, 3.0, 6.0, 12.0)
CURVES = list(itertools.product(THRESHOLDS, RATIOS, KNEES))
CAMILLADSP = shutil.which('camilladsp') or shutil.which('/opt/garage-audio/dsp/camilladsp')
PAGE = ROOT / 'docs/dynamic-range-compressor-engine.md'


def hard(x, t, r):
    return x if x <= t else t + (x - t) / r


def soft(x, t, r, w):
    if w == 0 or 2 * abs(x - t) > w:
        return hard(x, t, r)
    return x + (1 / r - 1) * (x - t + w / 2) ** 2 / (2 * w)


def run(*args):
    """(status, stdout, stderr) of a command in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = drc.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def refused(self, text, function, *args, **values):
        with self.assertRaisesRegex(drc.DynamicRangeCompressorError, text) as caught:
            function(*args, **values)
        return caught.exception

    def check(self, report, name):
        item, = (item for item in report['findings'] if item['check'] == name)
        return item['verdict']


class CurveTests(Case):
    def test_hard_knee(self):
        for t, r in itertools.product(THRESHOLDS, RATIOS):
            for x in (-60, -40, t - 0.001, t, t + 0.001, -10, 0):
                with self.subTest(t=t, r=r, x=x):
                    self.assertAlmostEqual(drc.output_dbfs(x, t, r), hard(x, t, r), 10)

    def test_soft_knee(self):
        for t, r, w in CURVES:
            for step in range(-8, 9):
                x = t + step * max(w, 1) / 8
                with self.subTest(t=t, r=r, w=w, x=x):
                    self.assertAlmostEqual(drc.output_dbfs(x, t, r, w), soft(x, t, r, w), 10)

    def test_known_values(self):
        for args, wanted in (((-10, -20, 4), -17.5), ((0, -20, 10), -18.0), ((-20, -20, 4, 8), -20.75),
                             ((-16, -20, 4, 8), -19.0), ((-24, -20, 4, 8), -24.0), ((-10, -20, 4, 0, -3), -20.5)):
            with self.subTest(args=args):
                self.assertAlmostEqual(drc.output_dbfs(*args), wanted, 12)

    def test_value_and_slope_are_continuous_at_the_knee(self):
        step = 1e-5
        for t, r, w in CURVES:
            if not w:
                continue
            for edge, slope in ((t - w / 2, 1.0), (t + w / 2, 1 / r)):
                with self.subTest(t=t, r=r, w=w, edge=edge):
                    low, at, high = (drc.output_dbfs(edge + move, t, r, w) for move in (-step, 0, step))
                    self.assertAlmostEqual((at - low) / step, slope, 4)
                    self.assertAlmostEqual((high - at) / step, slope, 4)
                    self.assertAlmostEqual(low, high, 4)

    def test_hard_knee_is_the_limit_of_a_soft_one(self):
        for t, r in itertools.product(THRESHOLDS, RATIOS):
            for x in (t - 1, t, t + 1):
                with self.subTest(t=t, r=r, x=x):
                    self.assertAlmostEqual(drc.output_dbfs(x, t, r, 1e-9), drc.output_dbfs(x, t, r, 0.0), 8)

    def test_monotonic_and_never_a_boost(self):
        for (t, r, w), makeup in itertools.product(CURVES, (0.0, -6.0)):
            with self.subTest(t=t, r=r, w=w, makeup=makeup):
                levels = [step / 4 for step in range(-240, 1)]
                out = [drc.output_dbfs(x, t, r, w, makeup) for x in levels]
                self.assertTrue(all(b >= a - 1e-12 for a, b in zip(out, out[1:])))
                self.assertTrue(all(y <= x + makeup + 1e-12 for x, y in zip(levels, out)))
                self.assertTrue(all(drc.gain_reduction_db(x, t, r, w) <= 0 for x in levels))

    def test_more_ratio_is_more_reduction(self):
        for t, w, x in itertools.product(THRESHOLDS, KNEES, (-35, -12, 0)):
            with self.subTest(t=t, w=w, x=x):
                found = [drc.gain_reduction_db(x, t, r, w) for r in RATIOS]
                self.assertEqual(found, sorted(found, reverse=True))

    def test_knee_difference(self):
        for t, r, w in CURVES:
            with self.subTest(t=t, r=r, w=w):
                most = max(drc.output_dbfs(t + w * step / 40, t, r) - drc.output_dbfs(t + w * step / 40, t, r, w)
                           for step in range(-40, 41))
                self.assertAlmostEqual(most, drc.knee_difference_db(r, w), 10)

    def test_curve_table(self):
        for step in drc.CURVE_STEPS_DB:
            with self.subTest(step=step):
                report = drc.curve('late-night-garage-jazz', step_db=step)
                points = report['points']
                self.assertEqual([point['input_dbfs'] for point in points], list(range(-60, 1, step)))
                for point in points:
                    self.assertAlmostEqual(point['output_dbfs'], soft(point['input_dbfs'], -28, 2.5, 8), 5)
                    self.assertAlmostEqual(point['native_output_dbfs'], hard(point['input_dbfs'], -28, 2.5), 5)
        for step in (0, 4, True, 3.0, '3', None):
            with self.subTest(step=step):
                self.refused('step_db', drc.curve, step_db=step)


class ProgramTests(Case):
    def test_plr_and_quiet_margin(self):
        for t, r, w, makeup in itertools.product((-36.0, -24.0, -10.0), RATIOS, (0.0, 6.0), (0.0, -4.0)):
            with self.subTest(t=t, r=r, w=w, makeup=makeup):
                found = drc.analyze(threshold_dbfs=t, ratio=r, soft_knee_db=w, makeup_gain_db=makeup, peak_dbfs=-2,
                                    average_dbfs=-18, quiet_dbfs=-37, spl_offset_dba=97, noise_floor_dba=41)['results']
                plr = soft(-2, t, r, w) - soft(-18, t, r, w)
                self.assertAlmostEqual(found['plr_in_db'], 16, 6)
                self.assertAlmostEqual(found['plr_out_db'], plr, 5)
                self.assertAlmostEqual(found['plr_reduction_db'], 16 - plr, 5)
                self.assertGreaterEqual(found['plr_reduction_db'], 0)
                self.assertAlmostEqual(found['quiet_margin_db'], soft(-37, t, r, w) + makeup + 97 - 41, 5)

    def test_quiet_margin_verdict(self):
        for noise, wanted in ((39.9, 'pass'), (40, 'pass'), (40.1, 'warn'), (50, 'warn'), (50.1, 'fail'), (90, 'fail')):
            with self.subTest(noise=noise):
                report = drc.analyze(quiet_dbfs=-50, spl_offset_dba=100, noise_floor_dba=noise)
                self.assertEqual(self.check(report, 'quiet_passage'), wanted)
                self.assertEqual(report['ok'], wanted != 'fail')

    def test_reduction_verdict(self):
        for value, wanted in ((0, 'pass'), (-12, 'pass'), (-12.001, 'warn'), (-24, 'warn'), (-24.001, 'fail')):
            with self.subTest(value=value):
                self.assertEqual(drc.reduction_verdict(value), wanted)

    def test_plr_verdict(self):
        for before, after, wanted in ((12, 6, 'pass'), (12, 5.99, 'warn'), (12, 3, 'warn'), (12, 2.99, 'fail'),
                                      (2, 2, 'pass'), (5, 5, 'pass')):
            with self.subTest(before=before, after=after):
                self.assertEqual(drc.plr_verdict(before, after), wanted)

    def test_pumping(self):
        for release, bass, reduction in itertools.product((50, 60, 99.9, 100, 100.1, 250), ('light', 'normal', 'heavy'),
                                                          (0, -5)):
            with self.subTest(release=release, bass=bass, reduction=reduction):
                wanted = 'warn' if release <= 100 and bass == 'heavy' and reduction else 'pass'
                self.assertEqual(drc.pumping_verdict(release, bass, reduction), wanted)
        self.refused('release_ms', drc.pumping_verdict, 49.9, 'heavy', -5)

    def test_verdicts_refuse_what_is_not_a_number(self):
        for bad in (math.nan, math.inf, -math.inf, True, '1', None):
            with self.subTest(bad=bad):
                self.refused('margin_db', drc.quiet_margin_verdict, bad)
                self.refused('reduction_db', drc.reduction_verdict, bad)
                self.refused('plr_in_db', drc.plr_verdict, bad, 5)
                self.refused('input_dbfs', drc.output_dbfs, bad, -20, 2)

    def test_limiter_check(self):
        for ceiling, wanted in ((-1.0, 'pass'), (-1.1, 'warn')):
            with self.subTest(ceiling=ceiling):
                report = drc.analyze(ratio=1, peak_dbfs=-1, limiter_dbfs=ceiling)
                self.assertEqual(self.check(report, 'limiter'), wanted)

    def test_the_hard_knee_of_camilladsp_counts_too(self):
        # The soft knee alone would pass these, but the emitted compressor reduces less at the threshold.
        for check, values in (
                ('limiter', {'threshold_dbfs': -1, 'ratio': 10, 'soft_knee_db': 12, 'peak_dbfs': -1, 'limiter_dbfs': -2}),
                ('plr', {'threshold_dbfs': -20, 'ratio': 3, 'soft_knee_db': 12, 'peak_dbfs': -3, 'average_dbfs': -20})):
            with self.subTest(check=check):
                report = drc.analyze(**values)
                item, = (item for item in report['findings'] if item['check'] == check)
                self.assertEqual((item['verdict'], report['verdict']), ('warn', 'warn'))
                self.assertIn('hard knee of CamillaDSP', item['message'])
                self.assertTrue(item['advice'])
                self.assertEqual(self.check(drc.analyze(**{**values, 'soft_knee_db': 0}), check), 'warn')
        for name in EMITTING:
            with self.subTest(name=name):
                self.assertNotIn('hard knee', json.dumps(drc.analyze(name)['findings']))

    def test_never_better_than_with_a_hard_knee(self):
        order = ('pass', 'warn', 'fail').index
        for t, r, average in itertools.product((-36, -24, -12), RATIOS, (-30, -20, -8)):
            with self.subTest(t=t, r=r, average=average):
                soft_one, hard_one = (drc.analyze(threshold_dbfs=t, ratio=r, average_dbfs=average, soft_knee_db=w)
                                      for w in (12, 0))
                for a, b in zip(soft_one['findings'], hard_one['findings']):
                    self.assertGreaterEqual(order(a['verdict']), order(b['verdict']))

    def test_no_negative_zero(self):
        for values in ({'ratio': 1}, {'ratio': 1, 'peak_dbfs': 0, 'average_dbfs': 0}, {'peak_dbfs': -0.01},
                       {'quiet_dbfs': -60, 'spl_offset_dba': 95, 'noise_floor_dba': 35.01}):
            with self.subTest(values=values):
                args = [part for name, value in values.items() for part in ('--' + name.replace('_', '-'), str(value))]
                self.assertNotRegex(run('analyze', *args)[1], r'-0\.0\b')

    def test_presets(self):
        found = {item['name']: item for item in drc.list_presets()['presets']}
        self.assertEqual({name: item['verdict'] for name, item in found.items()}, VERDICTS)
        self.assertEqual([name for name, item in found.items() if item['refused']], [UNSAFE])
        self.assertEqual(self.check(drc.analyze('sub-heavy-fast-release-pump-warn'), 'pumping'), 'warn')
        self.assertEqual(self.check(drc.analyze('overcompressed-squashed-warn'), 'continuous_reduction'), 'warn')
        bypass = drc.analyze('transparent-audiophile-bypass')['results']
        self.assertEqual([bypass[name + '_reduction_db'] for name in ('peak', 'average', 'quiet')], [0, 0, 0])
        self.refused('makeup_gain_db', drc.analyze, UNSAFE)
        self.assertEqual(drc.analyze(UNSAFE, makeup_gain_db=0)['refused'], False)

    def test_compare(self):
        for name in EMITTING:
            with self.subTest(name=name):
                report = drc.compare(name)
                self.assertEqual(report['verdict'], VERDICTS[name])
                stated, = (row for row in report['ratios'] if row['stated'])
                self.assertEqual(stated['plr_out_db'], report['results']['plr_out_db'])
                plr = [row['plr_out_db'] for row in report['ratios']]
                self.assertEqual(plr, sorted(plr, reverse=True))


class LimitTests(Case):
    WANTED = {
        'threshold_dbfs': (-40, -1), 'ratio': (1, 10), 'soft_knee_db': (0, 12), 'attack_ms': (1, 100),
        'release_ms': (50, 2000), 'limiter_dbfs': (-12, -0.1), 'sub_delay_ms': (0, 20)}
    AT_MOST = {'makeup_gain_db': 0, 'eq_gain_db': 0, 'shelf_gain_db': 0, 'shelf_q': 0.7071, 'sweep_dbfs': -12,
               'identify_dbfs': -20, 'playback_minutes': 240}

    def test_required_bounds(self):
        for name, bounds in self.WANTED.items():
            self.assertEqual(drc.NUMBERS[name][:2], bounds)
        for name, high in self.AT_MOST.items():
            self.assertEqual(drc.NUMBERS[name][1], high)
        self.assertEqual(drc.NUMBERS['tweeter_hpf_hz'][0], 800)

    def test_every_bound(self):
        # Levels that fit together whichever of them is at its bound.
        for name, (low, high, _) in drc.NUMBERS.items():
            values = {'peak_dbfs': 0.0, 'average_dbfs': -20.0, 'quiet_dbfs': -120.0}
            if name == 'peak_dbfs':
                values['average_dbfs'] = -120.0
            elif name == 'quiet_dbfs':
                values['average_dbfs'] = 0.0
            step = (high - low) * 1e-6
            for value in (low + step, high - step, low, high):
                with self.subTest(name=name, value=value):
                    if name == 'playback_minutes' and value == 0:
                        self.refused(name, drc.analyze, playback_minutes=value)
                    else:
                        self.assertEqual(drc.analyze(**{**values, name: value})['inputs'][name], value)
            for value in (low - step, high + step, math.nextafter(low, -math.inf), math.nextafter(high, math.inf)):
                with self.subTest(name=name, value=value):
                    self.refused(name, drc.analyze, **{**values, name: value})

    def test_not_a_number(self):
        for name in drc.NUMBERS:
            for bad in (math.nan, math.inf, -math.inf, True, False, '1', '-12', [], {}, 10 ** 400, 1j):
                with self.subTest(name=name, bad=str(bad)[:9]):
                    self.assertEqual(self.refused(name, drc.analyze, **{name: bad}).code, 'invalid_argument')

    def test_other_fields(self):
        for name, bad in (('sample_rate_hz', 48000.0), ('sample_rate_hz', True), ('sample_rate_hz', 22050),
                          ('sample_format', 'S16LE'), ('speaker_mode', 'mono'), ('bass_content', True),
                          ('bass_content', ['heavy']), ('label', ''), ('label', 'a\nb'), ('label', 'x' * 61),
                          ('label', 5), ('unknown', 1)):
            with self.subTest(name=name, bad=bad):
                self.refused(name, drc.analyze, **{name: bad})
        for bad in ('no-such', '', 5, [], True):
            with self.subTest(preset=bad):
                self.refused('preset', drc.analyze, bad)

    def test_order_of_levels(self):
        for peak, average, quiet in ((-20, -10, -40), (-3, -30, -20)):
            with self.subTest(average=average):
                self.refused('average_dbfs', drc.analyze, peak_dbfs=peak, average_dbfs=average, quiet_dbfs=quiet)

    def test_biamp_needs_a_highpass(self):
        self.refused('tweeter_hpf_hz', drc.analyze, speaker_mode='biamp')
        self.refused('tweeter_hpf_hz', drc.analyze, speaker_mode='biamp', tweeter_hpf_hz=799.99)
        self.assertTrue(drc.analyze(speaker_mode='biamp', tweeter_hpf_hz=800)['ok'])


class InputTests(Case):
    def test_refused_json(self):
        cases = {
            'NaN': b'{"ratio": NaN}', 'Infinity': b'{"ratio": Infinity}', '-Infinity': b'{"ratio": -Infinity}',
            'twice': b'{"ratio": 2, "ratio": 3}', 'deeper': b'[' * 5000, 'more than': b' ' * 65537,
            'not valid JSON': b'{"ratio": 2', 'is not valid': b'\xff\xfe', 'JSON': b'{"ratio": ' + b'9' * 5000 + b'}'}
        for text, data in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.refused(text, drc.parse_request, data).code, 'invalid_input')
        with self.assertRaises(drc.DynamicRangeCompressorError):
            drc.parse_request(b'{"runs": [{"label": "a", "label": "b"}]}')

    def test_depth_and_size_limits_are_exact(self):
        self.assertTrue(drc.parse_request(b'[' * 8 + b']' * 8))
        self.refused('deeper', drc.parse_request, b'[' * 9 + b']' * 9)
        self.assertEqual(drc.parse_request(b'{}'.ljust(65536)), {})
        self.assertEqual(drc.parse_request(b'{"label": "[[[[[[[[[[\\"[["}'), {'label': '[[[[[[[[[["[['})

    def test_files(self):
        cases = (('{"preset": "late-night-garage-jazz"}', 0), ('{"noise_floor_dba": 80}', 1), ('{"ratio": "2"}', 2),
                 ('{"ratio": true}', 2), ('{"ratio": 1e999}', 2), ('{"ratio": null}', 2), ('{"ratio": 0.5}', 2),
                 ('{"nope": 1}', 2), ('[]', 2), ('5', 2), ('{"runs": []}', 2), ('{"runs": [5]}', 2), ('{"preset": 5}', 2),
                 ('{"runs": [{}], "ratio": 2}', 2), ('{"runs": [{}, {"noise_floor_dba": 80}]}', 1),
                 ('{"runs": [{}, {"preset": 5, "label": 7}, {"makeup_gain_db": 0.1}]}', 2),
                 (json.dumps({'runs': [{}] * 64}), 0), (json.dumps({'runs': [{}] * 65}), 2))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'input.json')
            for (text, wanted), extra in itertools.product(cases, ((), ('--json',))):
                with self.subTest(text=text[:50], extra=extra):
                    path.write_text(text)
                    status, out, err = run('analyze', '--input', str(path), *extra)
                    self.assertEqual(status, wanted)
                    if extra:
                        self.assertEqual((json.loads(out)['ok'], err), (wanted == 0, ''))
            status, out, err = run('analyze', '--input', folder)
            self.assertEqual((status, out), (2, ''))
            self.assertNotIn(folder, err)
            self.assertEqual(run('analyze', '--input', str(path) + '.missing')[0], 2)
            self.assertEqual(run('analyze', '--input', 'a\0b')[0], 2)


class CamillaTests(Case):
    def grid(self):
        """The arguments of every configuration that is checked."""
        found = [(name, {}) for name in EMITTING]
        modes = ({}, {'speaker_mode': '2.1', 'sub_delay_ms': 20.0}, {'speaker_mode': '2.1', 'sub_crossover_hz': 200.0},
                 {'speaker_mode': 'biamp', 'tweeter_hpf_hz': 800.0}, {'speaker_mode': 'biamp', 'tweeter_hpf_hz': 20000.0})
        shapes = ({}, {'makeup_gain_db': -5.5, 'eq_gain_db': -9.0, 'eq_q': 10.0, 'shelf_gain_db': -12.0},
                  {'attack_ms': 1.0, 'release_ms': 50.0, 'limiter_dbfs': -12.0, 'sample_format': 'S16_LE', 'ratio': 1.0},
                  {'attack_ms': 100.0, 'release_ms': 2000.0, 'limiter_dbfs': -0.1, 'sample_rate_hz': 44100,
                   'threshold_dbfs': -33.3333333333, 'makeup_gain_db': -1e-7, 'eq_gain_db': -1e-7})
        return found + [(None, {**mode, **shape}) for mode, shape in itertools.product(modes, shapes)]

    def test_configurations(self):
        for preset, values in self.grid():
            with self.subTest(preset=preset, values=values):
                report = drc.dsp_config(preset, **values)
                config, setup = report['camilladsp_config'], report['inputs']
                self.assertEqual(drc.parse_yaml(report['camilladsp_yaml']), config)
                self.assertNotRegex(report['camilladsp_yaml'], r'S16LE|bypassed|\de-\d')
                parameters = config['processors']['night_compressor']['parameters']
                for key, value in (('attack', setup['attack_ms'] / 1000), ('release', setup['release_ms'] / 1000),
                                   ('threshold', setup['threshold_dbfs']), ('factor', setup['ratio']),
                                   ('makeup_gain', setup['makeup_gain_db'])):
                    self.assertAlmostEqual(parameters[key], value, 6)
                self.assertEqual(sum(step['type'] == 'Processor' for step in config['pipeline']), 1)
                outputs = config['devices']['playback']['channels']
                ends = config['pipeline'][-outputs:]
                self.assertEqual([step['channels'] for step in ends], [[channel] for channel in range(outputs)])
                for step in ends:
                    self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')

    def test_linter(self):
        for preset, values in self.grid():
            with self.subTest(preset=preset, values=values):
                report = drc.dsp_config(preset, **values)
                config, mode = report['camilladsp_config'], report['inputs']['speaker_mode']
                static = drc.lint_config(drc.static_equivalent(config), mode)
                self.assertEqual((static['verdict'], static['warnings'], static['violations']), ('pass', [], []))
                literal = drc.lint_config(config, mode)
                self.assertEqual((literal['verdict'], literal['warnings']), ('fail', []))
                for text in literal['violations']:
                    self.assertRegex(text, r'^Output \d: the level cannot be verified\. '
                                           r'The processor night_compressor is not evaluated here\.$')
                self.assertEqual(len(literal['violations']), config['devices']['playback']['channels'])
                self.assertEqual(report['linter']['literal']['violations'], literal['violations'])
                self.assertEqual(report['linter']['static_equivalent']['verdict'], 'pass')

    @unittest.skipUnless(CAMILLADSP, 'needs camilladsp')
    def test_camilladsp_accepts_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'config.yml')
            for preset, values in self.grid():
                with self.subTest(preset=preset, values=values):
                    path.write_text(drc.dsp_config(preset, **values)['camilladsp_yaml'])
                    self.accepted(path)
            for preset in EMITTING:                 # with the comments of the command
                with self.subTest(command=preset):
                    path.write_text(run('dsp-config', '--preset', preset)[1])
                    self.accepted(path)

    def accepted(self, path):
        done = subprocess.run([CAMILLADSP, '--check', str(path)], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=60)
        self.assertEqual(done.returncode, 0, (done.stdout + done.stderr).decode())

    def test_no_configuration_for_a_fail(self):
        report = drc.dsp_config(noise_floor_dba=90)
        self.assertEqual((report['verdict'], report['camilladsp_yaml'], report['camilladsp_config']), ('fail', None, None))
        status, out, _ = run('dsp-config', '--noise-floor-dba', '90')
        self.assertEqual(status, 1)
        self.assertTrue(all(line.startswith('#') for line in out.splitlines()))

    def test_unsafe_configurations_are_refused(self):
        base = drc.dsp_config(speaker_mode='biamp', tweeter_hpf_hz=2000.0, shelf_gain_db=-3.0,
                              eq_gain_db=-3.0)['camilladsp_config']
        base['filters']['late'] = {'type': 'Delay', 'parameters': {'delay': 1.0, 'unit': 'ms'}}
        drc.assert_safe_config(base, 'biamp')
        compressor = ('processors', 'night_compressor', 'parameters')
        changes = (
            (('devices', 'volume_limit'), 10.0), (('devices', 'capture', 'format'), 'S16LE'),
            ((*compressor, 'makeup_gain'), 0.1), ((*compressor, 'makeup_gain'), math.nan),
            ((*compressor, 'makeup_gain'), False), ((*compressor, 'factor'), 0.5), ((*compressor, 'threshold'), 0.0),
            ((*compressor, 'attack'), 10.0), ((*compressor, 'release'), 0.049),
            (('processors', 'night_compressor', 'type'), 'NoiseGate'),
            (('filters', 'eq_cut', 'parameters', 'gain'), 0.1), (('filters', 'eq_cut', 'parameters', 'type'), 'Highshelf'),
            (('filters', 'low_shelf_cut', 'parameters', 'q'), 0.8),
            (('filters', 'low_shelf_cut', 'parameters', 'gain'), 3.0),
            (('filters', 'output_limiter', 'parameters', 'clip_limit'), 0.0),
            (('filters', 'output_limiter', 'parameters', 'clip_limit'), -12.1),
            (('filters', 'late', 'parameters', 'delay'), 20.1), (('filters', 'late', 'parameters', 'unit'), 'mm'),
            (('filters', 'late', 'type'), 'Conv'), (('filters', 'tweeter_highpass', 'parameters', 'freq'), 799.0),
            (('mixers', 'split', 'mapping', 0, 'sources', 0, 'gain'), 0.5),
            (('pipeline', 2, 'bypassed'), True), (('pipeline', 2, 'bypassed'), False),
            (('pipeline', -1, 'names'), ['tweeter_highpass']), (('pipeline', -1, 'names'), ['output_limiter']),
            (('pipeline', -1, 'names'), ['output_limiter', 'tweeter_highpass']), (('pipeline', -1, 'channels'), [2]))
        for path, value in changes:
            with self.subTest(path=path, value=value):
                config = copy.deepcopy(base)
                target = config
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                error = self.refused('camilladsp', drc.assert_safe_config, config, 'biamp')
                self.assertEqual(error.code, 'unsafe_config')
        for name, parameters in (('GraphicEqualizer', {'freq_min': 20, 'freq_max': 20000, 'gains': [12.0]}),
                                 ('Tilt', {'gain': -3.0}), ('FivePointPeq', {'gls': 6.0})):
            with self.subTest(combo=name):
                config = copy.deepcopy(base)
                config['filters']['late'] = {'type': 'BiquadCombo', 'parameters': {'type': name, **parameters}}
                self.refused('Linkwitz-Riley', drc.assert_safe_config, config, 'biamp')
        config = copy.deepcopy(base)                # -8 as a factor is a boost of 18 dB
        config['mixers']['split']['mapping'][0]['sources'][0].update(gain=-8.0, scale='linear')
        self.refused('must be in dB', drc.assert_safe_config, config, 'biamp')
        for broken in (None, [], {}, {**base, 'filters': None}, {**base, 'pipeline': [5]}, {**base, 'processors': {}},
                       {**base, 'devices': {'volume_limit': 0.0}},
                       {**base, 'pipeline': base['pipeline'][:-1] + [{'type': 'Filter', 'channels': [3], 'names': ['no']}]}):
            with self.subTest(broken=str(broken)[:40]):
                self.assertEqual(self.refused('camilladsp', drc.assert_safe_config, broken, 'biamp').code, 'unsafe_config')
        config = copy.deepcopy(base)
        del config['pipeline'][2]                   # without the compressor
        self.refused('compressor', drc.assert_safe_config, config, 'biamp')


class CommandTests(Case):
    def test_presets_in_every_command(self):
        for command, name, extra in itertools.product(drc.ACTIONS, VERDICTS, ((), ('--json',))):
            with self.subTest(command=command, name=name, extra=extra):
                status, out, err = run(command, '--preset', name, *extra)
                self.assertEqual(status, 2 if name == UNSAFE else 0)
                self.assertEqual(err != '', name == UNSAFE and not extra)
                if extra:
                    self.assertEqual(json.loads(out)['verdict'], VERDICTS[name])
                elif name == UNSAFE:
                    self.assertRegex(err, r'\Aerror: makeup_gain_db: [^\n]+\n\Z')

    def test_all(self):
        for command in drc.ACTIONS:
            with self.subTest(command=command):
                status, out, err = run(command, '--all', '--json')
                report = json.loads(out)
                self.assertEqual((status, err, report['verdict']), (2, '', 'fail'))
                self.assertEqual({item['preset']: item['verdict'] for item in report['reports']}, VERDICTS)
                self.assertEqual([item['preset'] for item in report['reports'] if item['refused']], [UNSAFE])
                self.assertEqual(run(command, '--all')[0], 2)
                self.assertEqual(run(command, '--all', '--makeup-gain-db', '0')[0], 0)

    def test_presets_and_thresholds(self):
        for args in (('presets',), ('presets', '--all'), ('presets', '--preset', UNSAFE), ('thresholds',)):
            with self.subTest(args=args):
                self.assertEqual(run(*args)[0], 0)
                status, out, err = run(*args, '--json')
                self.assertEqual((status, err), (0, ''))
                self.assertTrue(json.loads(out))
        self.assertEqual(run('presets', '--preset', 'nope')[0], 2)

    def test_wrong_arguments(self):
        for args in ((), ('nope',), ('analyze', '--pre', 'x'), ('analyze', '--ratio', 'x'), ('analyze', '--ratio', 'nan'),
                     ('analyze', '--ratio', 'inf'), ('analyze', '--ratio', '0.99'), ('analyze', '--all', '--preset', 'x'),
                     ('analyze', '--preset', 'x\x1b[31m'), ('analyze', '--makeup-gain-db', '0.01'),
                     ('dsp-config', '--limiter-dbfs', '0'), ('dsp-config', '--limiter-dbfs', '-12.1'),
                     ('curve', '--step-db', '7'), ('thresholds', '--all'), ('analyze', '--speaker-mode', 'biamp')):
            with self.subTest(args=args):
                status, out, err = run(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertRegex(err, r'\Aerror: [ -~]+\n\Z')

    def test_help(self):
        for args in (('--help',), *((command, '--help') for command in (*drc.ACTIONS, 'presets', 'thresholds'))):
            with self.subTest(args=args):
                self.assertEqual((run(*args)[0], run(*args)[2]), (0, ''))

    def test_options_replace_the_input(self):
        report = json.loads(run('analyze', '--preset', 'late-night-garage-jazz', '--ratio', '1', '--json')[1])
        self.assertEqual((report['inputs']['ratio'], report['inputs']['threshold_dbfs']), (1.0, -28.0))


class ProcessTests(Case):
    CASES = {
        'pass': (('analyze', '--preset', 'late-night-garage-jazz'), 0),
        'warn': (('curve', '--step-db', '1', '--preset', 'overcompressed-squashed-warn', '--json'), 0),
        'fail': (('analyze', '--noise-floor-dba', '90', '--json'), 1), 'fail text': (('compare', '--noise-floor-dba', '90'), 1),
        'config': (('dsp-config', '--preset', 'late-night-movie-dialogue'), 0),
        'invalid': (('analyze', '--preset', UNSAFE, '--json'), 2), 'all': (('dsp-config', '--all', '--json'), 2),
        'help': (('--help',), 0), 'thresholds': (('thresholds',), 0)}

    def start(self, args, stdout, stderr=subprocess.PIPE):
        return subprocess.run([*COMMAND, *args], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                              timeout=60)

    def closed(self, args, both=False):
        """The finished command, with a stdout (and stderr) that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            return self.start(args, writer, writer if both else subprocess.PIPE)
        finally:
            os.close(writer)

    def test_closed_reader(self):
        for name, (args, wanted) in self.CASES.items():
            with self.subTest(name=name):
                done = self.closed(args)
                self.assertEqual((done.returncode, done.stderr), (wanted, b''))

    def test_closed_reader_of_both(self):
        for args, wanted in (*self.CASES.values(), (('analyze', '--preset', UNSAFE), 2), (('analyze', '--nope'), 2)):
            with self.subTest(args=args):
                self.assertEqual(self.closed(args, both=True).returncode, wanted)

    def test_refusal_as_text_keeps_its_one_line(self):
        done = self.closed(('analyze', '--preset', UNSAFE))
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stderr, rb'\Aerror: makeup_gain_db: [^\n]+\n\Z')

    def test_reader_stops_after_one_line(self):
        for name in ('warn', 'fail', 'invalid', 'all', 'config'):
            args, wanted = self.CASES[name]
            with self.subTest(name=name):
                with subprocess.Popen([*COMMAND, *args], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as process:
                    process.stdout.readline()
                    process.stdout.close()
                    self.assertEqual(process.stderr.read(), b'')
                    self.assertEqual(process.wait(60), wanted)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_full_disk(self):
        for name in ('pass', 'fail', 'help'):
            with self.subTest(name=name), open('/dev/full', 'wb') as full:
                done = self.start(self.CASES[name][0], full)
                self.assertEqual(done.returncode, 2)
                self.assertRegex(done.stderr, rb'\Aerror: output: [^\n]+\n\Z')

    def test_stdin(self):
        for data, wanted in ((b'{"ratio": 2}', 0), (b'{"noise_floor_dba": 90}', 1), (b'{"makeup_gain_db": 1}', 2),
                             (b'[' * 60000, 2), (b'', 2), (b' ' * 70000, 2)):
            with self.subTest(data=data[:30]):
                done = subprocess.run([*COMMAND, 'analyze', '--input', '-', '--json'], cwd=ROOT, input=data,
                                      capture_output=True, timeout=60)
                self.assertEqual((done.returncode, done.stderr), (wanted, b''))
                self.assertEqual(json.loads(done.stdout)['ok'], wanted == 0)

    def test_same_output_twice(self):
        for args in (('dsp-config', '--all', '--json'), ('compare', '--all')):
            with self.subTest(args=args):
                first, second = (self.start(args, subprocess.PIPE).stdout for _ in range(2))
                self.assertEqual(first, second)
                self.assertNotIn(str(ROOT).encode(), first)


class GuideTests(Case):
    """The guide says what the engine does. Every ``console`` block is a command and all that it prints."""

    TEXT = PAGE.read_text(encoding='utf-8')
    PREFIX = 'python3 -m garage_audio.dynamic_range_compressor_engine '
    EXAMPLE = re.compile(r'^```console\n\$ ([^\n]+)\n(.*?)^```\n\nExit status: `(\d)`$', re.M | re.S)

    def rows(self, header):
        """The cells of the table that starts with this header."""
        lines = self.TEXT.split(header + '\n', 1)[1].split('\n')[1:]
        return [[cell.strip() for cell in line.strip('|').split('|')]
                for line in itertools.takewhile(lambda line: line.startswith('|'), lines)]

    def test_outputs_are_verbatim(self):
        examples = self.EXAMPLE.findall(self.TEXT)
        self.assertGreaterEqual(len(examples), 12)
        self.assertEqual(len(examples), self.TEXT.count('```console'))
        self.assertEqual({status for _, _, status in examples}, {'0', '1', '2'})
        self.assertLessEqual({'analyze', 'curve', 'compare', 'dsp-config', 'presets'},
                             {shlex.split(command)[3] for command, _, _ in examples})
        for command, output, status in examples:
            with self.subTest(command=command):
                self.assertTrue(command.startswith(self.PREFIX))
                done = subprocess.run([sys.executable, '-B', *shlex.split(command)[1:]], cwd=ROOT, timeout=60,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.assertEqual(done.stdout.decode(), output)
                self.assertEqual(done.returncode, int(status))

    def test_other_commands_work(self):
        commands = [line for block in re.findall(r'^```sh\n(.*?)^```$', self.TEXT, re.M | re.S)
                    for line in block.splitlines()]
        self.assertGreaterEqual(len(commands), 8)
        for command in commands:
            with self.subTest(command=command):
                if command.startswith(self.PREFIX):
                    args = shlex.split(re.split(r' [|>] ', command)[0])[3:]
                    self.assertEqual(run(*args)[0], 2 if '--all' in args else 0)
                else:
                    self.assertIn(command, ('camilladsp --check night.yml',
                                            'python3 scripts/run-synthetic-tests dynamic_range_compressor_engine.py'))

    def test_summary_length(self):
        self.assertIn('--all | tail -n 9\n', self.TEXT)
        lines = run('analyze', '--all')[1].splitlines()[-9:]
        self.assertEqual((lines[0], len(lines)), ('Summary: FAIL', len(VERDICTS) + 1))

    def test_json_example(self):
        block, = re.findall(r'^```json\n(.*?)^```$', self.TEXT, re.M | re.S)
        self.assertEqual(drc.analyze(**drc.parse_request(block.encode()))['verdict'], 'pass')

    def test_tables(self):
        bounds = {row[1].strip('`'): row[2] for row in self.rows('| Setting | Field | Allowed | Why |')}
        self.assertEqual(set(bounds), set(drc.SAFETY_LIMITS))
        for name, (low, high, _) in drc.SAFETY_LIMITS.items():
            with self.subTest(name=name):
                self.assertEqual([float(number) for number in re.findall(r'-?\d+(?:\.\d+)?', bounds[name])], [low, high])
        ratios = (1.5, 2, 2.5, 4, 10)
        rows = self.rows('| Knee | ' + ' | '.join(f'Ratio {ratio:g}' for ratio in ratios) + ' |')
        self.assertEqual(rows, [[f'{knee} dB', *(f'{drc.knee_difference_db(ratio, knee):.2f} dB' for ratio in ratios)]
                                for knee in (3, 6, 8, 12)])
        for program, attack, release, _ in self.rows('| Program | Attack | Release | Why |'):
            with self.subTest(program=program):
                for name, text in (('attack_ms', attack), ('release_ms', release)):
                    for number in re.findall(r'\d+', text):
                        self.assertTrue(drc.NUMBERS[name][0] <= int(number) <= drc.NUMBERS[name][1])

    def test_links_and_host_values(self):
        web = set(re.findall(r'https?://[^\s)]+', self.TEXT))
        self.assertEqual(web, {'https://github.com/blankenshipz/garage-audio/issues',
                               'https://github.com/blankenshipz/garage-audio/pulls'})
        for target in re.findall(r'\]\(([^)#:]+)\)', self.TEXT):
            with self.subTest(target=target):
                self.assertTrue((PAGE.parent / target).is_file())
        for path in (PAGE, ROOT / 'garage_audio/dynamic_range_compressor_engine.py'):
            self.assertNotRegex(path.read_text(encoding='utf-8'), r'/(home|Users|tmp)/|\d{4}-\d\d-\d\d|\d\d:\d\d:\d\d')

    def test_name_is_unique_in_any_case(self):
        names = [path.name.casefold() for path in PAGE.parent.iterdir()]
        self.assertEqual(names.count(PAGE.name.casefold()), 1)


if __name__ == '__main__':
    unittest.main()
