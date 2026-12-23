"""Room-measurement diagnostics and exports. All curves are SYNTHETIC; standard library only."""
import copy
import csv
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from acoustic_fixtures import RATE, room
from garage_audio import measurement, measurement_diagnostics as diagnostics, rew

ROOT = Path(__file__).resolve().parents[1]
MODE, NULL = (60, 8, .25), (200, -14, .1)


def distance(a, b):
    return abs(math.log2(a/b))


def merged(**rooms):
    """One analysis with a channel from each room() result."""
    result = copy.deepcopy(next(iter(rooms.values())))
    result['channels'] = {name: next(iter(analysis['channels'].values())) for name, analysis in rooms.items()}
    return result


def left(analysis, *args):
    return diagnostics.diagnose(analysis, *args)['channels']['left']


def rows(text):
    return list(csv.reader(io.StringIO(text)))


class Findings(unittest.TestCase):
    def test_mode_is_a_correctable_peak(self):
        for seed in range(1, 6):
            result = left(room([MODE], seed=seed))
            self.assertEqual(len(result['peaks']), 1)
            peak = result['peaks'][0]
            self.assertLess(distance(peak['frequency_hz'], 60), 1/12)
            self.assertAlmostEqual(peak['height_db'], 8, delta=1)
            self.assertTrue(peak['correctable'])
            self.assertEqual(peak['reason'], 'stable_peak')
            self.assertGreater(peak['q'], .5)
            self.assertIsNone(peak['proposed_change_db'])
            self.assertEqual(result['codes'], ['correctable_peaks'])
            self.assertEqual((result['positions'], result['single_position']), (3, False))

    def test_null_is_reported_and_never_cut(self):
        for seed in range(1, 6):
            analysis = room([MODE], nulls=[NULL], seed=seed)
            result = left(analysis)
            self.assertEqual(len(result['nulls']), 1)
            null = result['nulls'][0]
            self.assertLess(distance(null['frequency_hz'], 200), 1/12)
            self.assertGreater(null['depth_db'], 6)
            self.assertLess(null['width_octaves'], .5)
            self.assertEqual(null['advice'], 'do not equalise')
            self.assertIn('null_detected', result['codes'])
            self.assertTrue(all(distance(p['frequency_hz'], 200) > .5 for p in result['peaks']))
            for target in (None, {'low_hz': 40, 'high_hz': 640, 'tilt_db': -6}):
                peq = measurement.propose(analysis, RATE, target)['channels']['left']['peq']
                self.assertTrue(peq)
                self.assertTrue(all(distance(eq['freq'], 200) > .5 and eq['gain'] <= 0 for eq in peq))

    def test_wide_or_shallow_dips_and_the_rolloff_are_not_nulls(self):
        for shape in ({'nulls': [(200, -12, .6)]}, {'nulls': [(200, -5, .1)]}, {'rolloff_hz': 40},
                      {'modes': [(28, 9, .1)], 'rolloff_hz': 50}, {'modes': [(60, 5, .2), (100, 5, .2)]}):
            with self.subTest(shape): self.assertEqual(left(room(**shape))['nulls'], [])

    def test_ripple_in_one_null_is_one_null(self):
        analysis = room(nulls=[(200, -14, .12)], modes=[(200, 2, .03)], variation=0)
        self.assertEqual(len(left(analysis)['nulls']), 1)

    def test_one_position(self):
        result = left(room([MODE], positions=1))
        self.assertEqual((result['positions'], result['single_position']), (1, True))
        self.assertIn('single_position', result['codes'])

    def test_rolloff_corners(self):
        for corner in (30, 35, 50, 80):
            for shape in ({}, {'modes': [(150, 6, .2)]}, {'tilt_db_per_octave': -1}):
                with self.subTest(corner=corner, **shape):
                    result = left(room(rolloff_hz=corner, **shape))
                    self.assertLess(distance(result['rolloff']['minus_3_db_hz'], corner), 1/6)
                    self.assertIn('rolloff_detected', result['codes'])
                    # The fixture is 10 dB down where (corner/f)**8 = 9.
                    self.assertLess(distance(result['rolloff']['minus_10_db_hz'], corner/9**(1/8)), 1/6)

    def test_rolloff_close_to_the_edge_of_the_range(self):
        for corner, tilt in ((22, 0), (22, -1), (25, -1), (25, -2)):
            with self.subTest(corner=corner, tilt=tilt):
                found = left(room(rolloff_hz=corner, tilt_db_per_octave=tilt))['rolloff']['minus_3_db_hz']
                self.assertLess(distance(found, corner), .18 if tilt == -2 else 1/6)

    def test_no_rolloff_in_the_range(self):
        # A low, wide mode lifts the level around it; the flat low end below it is not a roll-off.
        for shape in ({}, {'modes': [MODE]}, {'tilt_db_per_octave': -2}, {'modes': [(40, 10, .5)]},
                      {'modes': [(40, 10, .5)], 'channel': 'sub'}, {'modes': [(60, 12, .7)]},
                      {'modes': [(40, 10, .5)], 'tilt_db_per_octave': -1}):
            with self.subTest(shape):
                (result,) = diagnostics.diagnose(room(**shape))['channels'].values()
                self.assertEqual(result['rolloff'], {'minus_3_db_hz': None, 'minus_10_db_hz': None})
                self.assertNotIn('rolloff_detected', result['codes'])

    def test_slope(self):
        self.assertAlmostEqual(left(room(tilt_db_per_octave=-1.5))['slope_db_per_octave'], -1.5, places=3)
        self.assertEqual(left(room())['slope_db_per_octave'], 0)

    def test_positions_that_disagree(self):
        analysis = room([MODE])
        for point in analysis['channels']['left']['points']:
            if 50 <= point['frequency_hz'] <= 75: point.update(spread_db=9.0)
        result = left(analysis)
        self.assertEqual([p['reason'] for p in result['peaks']], ['positions_disagree'])
        self.assertFalse(result['peaks'][0]['correctable'])
        self.assertEqual(len(result['high_spread']), 1)
        spread = result['high_spread'][0]
        self.assertTrue(50 <= spread['low_hz'] < 60 < spread['high_hz'] <= 75)
        self.assertEqual(spread['maximum_spread_db'], 9)
        self.assertEqual(result['codes'], ['high_spread', 'no_correctable_peaks'])
        self.assertEqual(measurement.propose(analysis, RATE)['channels']['left']['peq'], [])

    def test_peak_missing_at_one_position(self):
        analysis = room([(60, 5, .25)])
        for point in analysis['channels']['left']['points']: point['minimum_db'] = min(point['minimum_db'], 1)
        self.assertEqual([p['reason'] for p in left(analysis)['peaks']], ['not_at_every_position'])

    def test_every_proposed_filter_belongs_to_a_correctable_peak(self):
        for seed in range(1, 6):
            analysis = room([MODE, (150, 6, .2), (420, 5, .3)], nulls=[(250, -10, .08)], seed=seed)
            proposal = measurement.propose(analysis, RATE)
            peaks = [p for p in left(analysis, proposal)['peaks'] if p['correctable']]
            self.assertTrue(proposal['channels']['left']['peq'])
            for eq in proposal['channels']['left']['peq']:
                self.assertLess(min(distance(eq['freq'], p['frequency_hz']) for p in peaks), .25)
            self.assertLess(peaks[0]['proposed_change_db'], -1)

    def test_target_moves_the_reference_for_peaks_only(self):
        analysis = room([(500, 4, .2)], tilt_db_per_octave=-1.5)
        target = {'low_hz': 20, 'high_hz': 1000, 'tilt_db': -1.5*math.log2(50)}
        flat, tilted = left(analysis), left(analysis, None, target)
        self.assertFalse([p for p in flat['peaks'] if distance(p['frequency_hz'], 500) < 1/12])
        self.assertEqual(len(tilted['peaks']), 1)
        self.assertLess(distance(tilted['peaks'][0]['frequency_hz'], 500), 1/12)
        self.assertTrue(tilted['peaks'][0]['correctable'])
        for key in ('nulls', 'rolloff', 'slope_db_per_octave', 'high_spread'): self.assertEqual(flat[key], tilted[key])
        # Peaks outside the band are ignored, as in propose().
        self.assertEqual(left(room([MODE]), None, {'low_hz': 100, 'high_hz': 800, 'tilt_db': 0})['peaks'], [])
        for bad in ({'low_hz': 20}, {'low_hz': 700, 'high_hz': 5000, 'tilt_db': 0}):
            with self.assertRaises(ValueError): diagnostics.diagnose(analysis, target=bad)

    def test_left_right_mismatch(self):
        def mismatch(**rooms): return diagnostics.diagnose(merged(**rooms))['left_right_mismatch_db']
        plain, other = room([MODE], variation=0), room([MODE, (300, 6, .3)], variation=0)
        self.assertIsNone(mismatch(left=plain))
        self.assertIsNone(mismatch(left=plain, sub=room(channel='sub')))
        self.assertEqual(mismatch(left=plain, right=plain), 0)
        self.assertGreater(mismatch(left=plain, right=other), .5)
        shifted = copy.deepcopy(plain)
        for point in shifted['channels']['left']['points']: point['db'] += 4
        self.assertEqual(mismatch(left=plain, right=shifted), 0)  # A level difference is not a shape difference.

    def test_pure_and_json_serialisable(self):
        analysis = room([MODE], nulls=[NULL], rolloff_hz=35)
        proposal = measurement.propose(analysis, RATE)
        before = copy.deepcopy((analysis, proposal))
        first = diagnostics.diagnose(analysis, proposal)
        diagnostics.to_csv(analysis, proposal)
        self.assertEqual((analysis, proposal), before)
        self.assertEqual(first, diagnostics.diagnose(analysis, proposal))
        self.assertEqual(json.loads(json.dumps(first, allow_nan=False)), first)


class Export(unittest.TestCase):
    def test_csv_on_one_grid(self):
        analysis = merged(left=room([MODE]), right=room([MODE], seed=2))
        table = rows(diagnostics.to_csv(analysis))
        self.assertEqual(table[0], ['frequency_hz', 'left_db', 'right_db'])
        self.assertEqual(len(table), 1+121)
        for row, point in zip(table[1:], analysis['channels']['right']['points']):
            self.assertAlmostEqual(float(row[0]), point['frequency_hz'], delta=.001)
            self.assertAlmostEqual(float(row[2]), point['db'], delta=.001)

    def test_csv_with_a_sub_and_a_proposal(self):
        analysis = merged(left=room([MODE]), sub=room([MODE], channel='sub'))
        proposal = measurement.propose(analysis, RATE)
        table = rows(diagnostics.to_csv(analysis, proposal))
        self.assertEqual(table[0], ['frequency_hz', 'left_db', 'sub_db', 'left_predicted_db', 'sub_predicted_db'])
        grid = {round(p['frequency_hz'], 3) for c in analysis['channels'].values() for p in c['points']}
        self.assertEqual([float(row[0]) for row in table[1:]], sorted(grid))
        for row in table[1:]:
            self.assertTrue(row[1] and row[3])
            self.assertEqual(bool(row[2]), float(row[0]) <= 300)
            self.assertEqual(bool(row[4]), float(row[0]) <= 300)
        predicted = {float(row[0]): float(row[3]) for row in table[1:]}
        for point in proposal['channels']['left']['predicted_normalized_points']:
            self.assertAlmostEqual(predicted[round(point['frequency_hz'], 3)], point['db'], delta=.001)

    def test_rew_round_trip(self):
        proposed = measurement.propose(room([MODE, (150, 6, .2)]), RATE)['channels']['left']['peq']
        self.assertTrue(proposed)
        exact = [{'freq': 20, 'gain': -20, 'q': .1}, {'freq': 20000.0, 'gain': -6.0, 'q': 20},
                 {'freq': 123.456789, 'gain': -.000001, 'q': .333333}]
        for peq in (proposed, exact, (exact*4)[:rew.MAX_FILTERS]):
            text = diagnostics.filters_to_rew(peq)
            self.assertEqual(len(text.splitlines()), len(peq))
            self.assertEqual(rew.parse(text), peq)
        self.assertEqual(diagnostics.filters_to_rew([{'freq': 63.5, 'gain': -4.25, 'q': 2.0}]),
                         'Filter  1: ON  PK  Fc 63.5 Hz  Gain -4.25 dB  Q 2.0\n')
        self.assertEqual(diagnostics.filters_to_rew([]), '')

    def test_rew_rounds_to_six_decimals(self):
        awkward = [{'freq': 123.4567891234, 'gain': -.00001, 'q': 1/3},
                   {'freq': 20.0000000001, 'gain': -19.9999999999, 'q': .1000000001},
                   {'freq': 19999.9999999999, 'gain': -.0000006, 'q': 19.9999999999}]
        before = copy.deepcopy(awkward)
        read = rew.parse(diagnostics.filters_to_rew(awkward))
        self.assertEqual(read, [{'freq': 123.456789, 'gain': -.00001, 'q': .333333},
                                {'freq': 20, 'gain': -20, 'q': .1},
                                {'freq': 20000, 'gain': -.000001, 'q': 20}])
        self.assertEqual(diagnostics.filters_to_rew(read), diagnostics.filters_to_rew(awkward))
        self.assertEqual(awkward, before)

    def test_rew_refuses_what_the_import_would_refuse_or_skip(self):
        good = {'freq': 60, 'gain': -3, 'q': 2}
        with self.assertRaisesRegex(ValueError, f'at most {rew.MAX_FILTERS}'):
            diagnostics.filters_to_rew([good]*(rew.MAX_FILTERS+1))
        for gain in (0, 0.0, -0.0, -.0000004, -1e-320):
            with self.subTest(gain=gain), self.assertRaisesRegex(ValueError, 'filter 2: the gain is 0 dB'):
                diagnostics.filters_to_rew([good, {'freq': 20, 'gain': gain, 'q': 10}])

    def test_rew_refuses_boosts_and_other_filters(self):
        good = {'freq': 60, 'gain': -3, 'q': 2}
        for change in ({'gain': .001}, {'gain': math.nan}, {'q': 0}, {'freq': 0}, {'freq': '60'}, {'type': 'Lowshelf'},
                       {'q': 1e-320}, {'q': 21}, {'gain': -21}, {'freq': 19}, {'freq': 20001}):
            with self.subTest(change), self.assertRaises(ValueError):
                diagnostics.filters_to_rew([{**good, **change}])


class Command(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.directory = Path(directory.name)
        cls.analysis = merged(left=room([MODE], nulls=[NULL]), right=room(seed=2))
        cls.proposal = measurement.propose(cls.analysis, RATE)
        cls.session = {'id': 'x', 'state': 'proposed', 'plan': {'channels': ['left', 'right']}, 'files': [],
                       'analysis': cls.analysis, 'proposal': cls.proposal}

    def run_command(self, content, *options):
        path = self.directory/'saved.json'
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        return self.run_file(path, *options)

    def run_file(self, path, *options):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.measurement_diagnostics', str(path), *options],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)

    def assert_refused(self, done, message=''):
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertEqual(done.stdout, '')
        self.assertNotIn('Traceback', done.stderr)
        self.assertTrue(done.stderr.strip())
        self.assertIn(message, done.stderr)

    def test_every_saved_shape(self):
        expected = diagnostics.diagnose(self.analysis, self.proposal)
        for saved in (self.session, {'ok': True, 'result': self.session, 'error': None}):
            done = self.run_command(saved, '--format', 'json')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(json.loads(done.stdout), expected)
        done = self.run_command(self.analysis, '--format', 'json')
        self.assertEqual(json.loads(done.stdout), diagnostics.diagnose(self.analysis))
        self.assertEqual([p.name for p in self.directory.iterdir()], ['saved.json'])

    def test_text_csv_and_channel(self):
        done = self.run_command(self.session)
        self.assertEqual(done.returncode, 0, done.stderr)
        for part in ('left: 3 positions', 'do not equalise', 'can be cut', 'not acoustic proof'):
            self.assertIn(part, done.stdout)
        done = self.run_command(self.session, '--channel', 'right')
        self.assertNotIn('left: 3', done.stdout)
        done = self.run_command(self.session, '--format', 'csv', '--channel', 'left')
        self.assertEqual(rows(done.stdout)[0], ['frequency_hz', 'left_db', 'left_predicted_db'])

    def test_rew(self):
        done = self.run_command(self.session, '--format', 'rew', '--channel', 'left')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(rew.parse(done.stdout), self.proposal['channels']['left']['peq'])
        self.assert_refused(self.run_command(self.session, '--format', 'rew', '--channel', 'right'), 'no filters')
        self.assert_refused(self.run_command(self.session, '--format', 'rew'), 'one channel')
        self.assert_refused(self.run_command(self.analysis, '--format', 'rew', '--channel', 'left'), 'no proposal')

    def test_the_target_of_the_proposal_is_used(self):
        target = {'low_hz': 40.0, 'high_hz': 640.0, 'tilt_db': -6.0}
        proposal = measurement.propose(self.analysis, RATE, target)
        done = self.run_command({**self.session, 'proposal': proposal}, '--format', 'json')
        self.assertEqual(json.loads(done.stdout), diagnostics.diagnose(self.analysis, proposal, target))

    def test_unusable_files(self):
        self.assert_refused(self.run_file(self.directory/'missing.json'), 'cannot read')
        self.assert_refused(self.run_file(self.directory), 'cannot read')
        for text in ('', '{', 'Freq SPL', '['*100000):
            with self.subTest(text[:9]): self.assert_refused(self.run_command(text), 'not valid JSON')
        path = self.directory/'saved.json'
        path.write_bytes(b'\xff\xfe\x00')
        self.assert_refused(self.run_file(path), 'not valid JSON')

    def test_malformed_content(self):
        point = {'frequency_hz': 20, 'db': 0, 'minimum_db': 0, 'spread_db': 0}

        def curve(*points): return {'channels': {'left': {'points': list(points), 'positions': ['seat']}}}
        documents = (
            None, [], 1, {}, {'ok': False, 'result': None, 'error': {}}, {'result': {'files': []}},
            {'plan': {'channels': ['left']}, 'channels': ['left']}, {'channels': []}, {'channels': {}},
            {'channels': {'left': None}}, {'analysis': {}}, {'channels': {'left': {'points': [point]*3}}},
            curve(), curve(point, point, point), curve(point, 1, 2), curve(*[{**point, 'db': None}]*3),
            curve(*[{**point, 'frequency_hz': hz} for hz in (-1, 2, 3)]),
            curve(*[{**point, 'frequency_hz': hz, 'db': math.nan} for hz in (1, 2, 3)]),
            curve(*[{**point, 'frequency_hz': hz, 'db': 10**400} for hz in (1, 2, 3)]),
            {**self.analysis, 'warnings': 5},
            *({**self.session, 'proposal': proposal} for proposal in (
                [], {}, {'channels': {'left': 1}, 'sample_rate': RATE}, {**self.proposal, 'sample_rate': 0},
                {'channels': {'left': {'peq': [{'freq': 60, 'gain': 3, 'q': 1}]}}, 'sample_rate': RATE},
                {'channels': {'left': {'peq': [{'freq': 60, 'gain': -1e9, 'q': 1}]}}, 'sample_rate': RATE},
                {'channels': {'left': {'peq': [], 'target_fit': {'target': 'flat'}}}, 'sample_rate': RATE})))
        for document in documents:
            with self.subTest(str(document)[:90]): self.assert_refused(self.run_command(document))

    def test_malformed_maximum(self):
        target = {'low_hz': 40.0, 'high_hz': 640.0, 'tilt_db': -6.0}
        session = {**self.session, 'proposal': measurement.propose(self.analysis, RATE, target)}
        for value in ('3', None, True, [], math.nan, math.inf):
            saved = copy.deepcopy(session)
            saved['analysis']['channels']['left']['points'][5]['maximum_db'] = value
            for style in ('text', 'json', 'csv'):
                with self.subTest(value=value, style=style):
                    self.assert_refused(self.run_command(saved, '--format', style), 'malformed')
        saved = copy.deepcopy(session)  # It is optional.
        for point in saved['analysis']['channels']['left']['points']: del point['maximum_db']
        self.assertEqual(self.run_command(saved).returncode, 0)

    def test_csv_never_holds_a_level_that_is_not_finite(self):
        saved = copy.deepcopy(self.session)
        saved['proposal']['channels']['left']['peq'] = [{'freq': 60, 'gain': -3, 'q': 1e-320}]
        self.assert_refused(self.run_command(saved, '--format', 'csv'), 'filter q')
        saved = merged(left=self.room_level(1.7e308), sub=room(channel='sub'))
        self.assert_refused(self.run_command(saved, '--format', 'csv'), 'too large')

    @staticmethod
    def room_level(level):
        analysis = room()
        for index, point in enumerate(analysis['channels']['left']['points']): point['db'] = level*(-1)**index
        return analysis

    def test_bad_arguments(self):
        self.assert_refused(self.run_command(self.session, '--channel', 'centre'), 'unknown channel')
        self.assert_refused(self.run_command(self.session, '--format', 'wav'))
        self.assertEqual(diagnostics.find_analysis(self.session), (self.analysis, self.proposal))


if __name__ == '__main__':
    unittest.main()
