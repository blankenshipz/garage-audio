"""Acoustic leakage and neighbor SPL engine. Synthetic: no audio device, network or host is used."""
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
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import acoustic_leakage_neighbor_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.acoustic_leakage_neighbor_engine'
GUIDE = ROOT / 'docs/acoustic-leakage-neighbor-engine.md'
ARCHIVE = ROOT / 'vendor/dsp/camilladsp-linux-amd64-v4.1.3.tar.gz'
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '1', '', None, [], {}, 1j, 10 ** 400)
UNSAFE = 'unsafe-night-ordinance-violation'
VERDICTS = {
    'closed-insulated-daytime': 'PASS', 'closed-insulated-quiet-hours': 'PASS',
    'uninsulated-steel-door-subwoofer': 'FAIL', 'night-mode-dsp-subwoofer': 'PASS',
    'open-garage-driveway-hangout': 'PASS', 'weatherstrip-gap-leakage': 'WARN', 'weatherstrip-sealed': 'PASS',
    'shared-wall-sleeping-bedroom': 'FAIL', 'cmu-detached-workshop': 'PASS', UNSAFE: 'FAIL'}
FLAT = dict.fromkeys(engine.BAND_NAMES, 80.0)


def surface(kind, area=10.0, **values):
    return {'type': kind, 'area_m2': area, **values}


def garage(*surfaces, **values):
    return {'interior': {'spectrum': dict(FLAT)}, 'distance_m': 10.0,
            'surfaces': list(surfaces) or [surface('open_garage_door')], **values}


def with_dsp(**values):
    return garage(dsp=values)


def shelf(gain=-6.0, **values):
    return {'type': 'Lowshelf', 'freq_hz': 100.0, 'q': 0.7, 'gain_db': gain, **values}


def db(value):
    return 10 * math.log10(value)


def run(*args, stdin=''):
    """(exit code, stdout, stderr) of the command in this process."""
    out, err, old = io.StringIO(), io.StringIO(), sys.stdin
    sys.stdin = io.TextIOWrapper(io.BytesIO(stdin if isinstance(stdin, bytes) else stdin.encode()))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = engine.main(list(args))
            except SystemExit as stop:
                code = stop.code
    finally:
        sys.stdin = old
    return code, out.getvalue(), err.getvalue()


def strict_json(text):
    def refuse(name):
        raise AssertionError(f'{name} in JSON')
    return json.loads(text, parse_constant=refuse)


def each(rows):
    """Make one test method of every row, {name: arguments}, so that each is counted and reported by itself."""
    def mark(function):
        function.rows = rows
        return function
    return mark


def grid(*axes):
    """The rows of every combination of some lists of values."""
    return {'_'.join(map(str, row)): row for row in itertools.product(*axes)}


class Case(unittest.TestCase):
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for name, function in list(vars(cls).items()):
            for label, row in getattr(function, 'rows', {}).items():
                full = f"{name}__{re.sub('[^0-9A-Za-z]+', '_', label)}"
                if hasattr(cls, full):
                    raise ValueError(f'two tests with the name {full}')
                setattr(cls, full, lambda self, function=function, row=row: function(self, *row))
            if hasattr(function, 'rows'):
                delattr(cls, name)

    def refused(self, start, function, *args, **kwargs):
        with self.assertRaises(engine.LeakageEngineError) as caught:
            function(*args, **kwargs)
        self.assertTrue(caught.exception.message.startswith(start), caught.exception.message)
        self.assertNotIn('\n', caught.exception.message)
        return caught.exception


# Typed in again on purpose: a changed table must be a decision in two places, and in the guide.
CURVES = {
    'uninsulated_steel_door': (8, 10, 13, 16, 19, 23, 26, 28, 29),
    'insulated_steel_door_r9': (9, 12, 15, 18, 21, 25, 32, 37, 39),
    'insulated_steel_door_r16': (11, 14, 17, 20, 23, 28, 36, 41, 43),
    'solid_core_door': (14, 17, 21, 25, 28, 30, 32, 35, 37), 'air_gap': (0,) * 9,
    'single_pane_window': (12, 15, 18, 22, 26, 30, 31, 27, 33),
    'double_pane_window': (13, 17, 20, 20, 29, 36, 38, 32, 40),
    'insulated_drywall_wall': (10, 13, 17, 29, 38, 45, 43, 42, 47),
    'cmu_wall': (28, 31, 35, 39, 44, 50, 55, 59, 61), 'open_garage_door': (0,) * 9}
CLOSED = [kind for kind in CURVES if kind not in ('air_gap', 'open_garage_door')]


class TransmissionTests(Case):
    def test_the_table_is_complete(self):
        self.assertEqual(list(engine.SURFACES), list(CURVES))
        self.assertEqual(engine.BAND_NAMES, ('31.5', '63', '125', '250', '500', '1000', '2000', '4000', '8000'))

    @each(grid(CURVES, engine.BAND_NAMES))
    def test_one_surface_keeps_its_curve(self, kind, name):
        found = engine.composite_tl([surface(kind, 7.3)])[float(name)]
        self.assertAlmostEqual(found['tl_db'], CURVES[kind][engine.BAND_NAMES.index(name)], 9)
        self.assertEqual(found['shares'], [1.0])

    @each(grid(CLOSED, (0.001, 0.01, 0.1)))
    def test_a_gap_limits_every_element(self, kind, part):
        """The formula by hand, the shares, and the ceiling of -10 log10(open part) that no panel can beat."""
        found = engine.composite_tl([surface(kind, 10 * (1 - part)), surface('air_gap', 10 * part)])
        before = -1
        for band, loss in zip(engine.BANDS_HZ, CURVES[kind]):
            panel = (1 - part) * 10 ** (-loss / 10)
            self.assertAlmostEqual(found[band]['tl_db'], -db(panel + part), 9)
            self.assertLess(found[band]['tl_db'], min(loss, -db(part)) + 1e-9)
            self.assertAlmostEqual(found[band]['shares'][1], part / (panel + part), 12)
            self.assertAlmostEqual(math.fsum(found[band]['shares']), 1, 12)
            if loss > before:               # a better panel makes the same gap count for more
                self.assertGreater(found[band]['shares'][1], part)
            before = loss

    def test_hand_computed_composites(self):
        # 9 m2 with 20 dB and 1 m2 open: (9 * 0.01 + 1) / 10 = 0.109, which is 9.6257 dB.
        found = engine.composite_tl([surface('insulated_steel_door_r16', 9), surface('air_gap', 1)])[250.0]
        self.assertAlmostEqual(found['tl_db'], 9.62574, 5)
        self.assertAlmostEqual(found['shares'][0], 0.09 / 1.09, 12)
        # Thin door 10 dB and block 31 dB at 63 Hz, half each: (0.1 + 0.000794328) / 2 is 12.9760 dB.
        found = engine.composite_tl([surface('uninsulated_steel_door', 5), surface('cmu_wall', 5)])[63.0]
        self.assertAlmostEqual(found['tl_db'], 12.97594, 4)
        # 1 % open area limits any wall to 20 dB.
        found = engine.composite_tl([surface('cmu_wall', 99), surface('air_gap', 1)])[8000.0]
        self.assertAlmostEqual(found['tl_db'], 20.0, 2)

    def test_shares_and_bounds(self):
        for name in engine.PRESETS:
            surfaces = engine.get_preset(name)['surfaces']
            for band, found in engine.composite_tl(surfaces).items():
                with self.subTest(name=name, band=band):
                    curves = [engine.SURFACES[item['type']]['tl_db'][band] for item in surfaces]
                    self.assertAlmostEqual(math.fsum(found['shares']), 1, 12)
                    self.assertTrue(min(curves) - 1e-9 <= found['tl_db'] <= max(curves) + 1e-9)

    def test_only_ratios_of_areas_count(self):
        small = engine.composite_tl([surface('cmu_wall', 3), surface('single_pane_window', 1)])
        large = engine.composite_tl([surface('cmu_wall', 300), surface('single_pane_window', 100)])
        for band in engine.BANDS_HZ:
            with self.subTest(band=band):
                self.assertAlmostEqual(small[band]['tl_db'], large[band]['tl_db'], 9)

    def test_curves_are_plausible(self):
        curves = {name: item['tl_db'] for name, item in engine.SURFACES.items()}
        self.assertTrue(10 <= curves['uninsulated_steel_door'][63.0] <= curves['uninsulated_steel_door'][125.0] <= 15)
        for band in engine.BANDS_HZ:
            with self.subTest(band=band):
                self.assertEqual((curves['air_gap'][band], curves['open_garage_door'][band]), (0, 0))
                self.assertLess(curves['uninsulated_steel_door'][band], curves['insulated_steel_door_r9'][band])
                self.assertLess(curves['insulated_steel_door_r9'][band], curves['insulated_steel_door_r16'][band])
                self.assertEqual(max(curves, key=lambda name: curves[name][band]), 'cmu_wall')

    def test_a_small_gap_dominates_the_highs(self):
        found = engine.analyze(garage(surface('cmu_wall', 30), surface('air_gap', 0.05)))
        for row in found['bands']:
            with self.subTest(band=row['freq_hz']):
                self.assertEqual(row['dominant'], 1)
        for name in ('63', 'dba', 'dbc'):
            with self.subTest(name=name):
                self.assertEqual(found['leakage']['dominant'][name]['type'], 'air_gap')

    def test_the_thin_door_dominates_63_hz(self):
        found = engine.analyze(garage(surface('cmu_wall', 30), surface('uninsulated_steel_door', 10, label='door')))
        weak = found['leakage']['dominant']['63']
        self.assertEqual((weak['label'], weak['index']), ('door', 1))
        self.assertGreater(weak['share'], 0.95)

    def test_element_shares_add_up(self):
        for name in engine.PRESETS:
            elements = engine.analyze(engine.get_preset(name))['leakage']['elements']
            for share in ('area_share', 'dba_share', 'dbc_share'):
                with self.subTest(name=name, share=share):
                    self.assertAlmostEqual(sum(item[share] for item in elements), 1, 6)

    def test_invalid_surfaces(self):
        for value in (*NOT_NUMBERS, 0, 0.0, -1, -0.001, 5e-324, 10001):
            with self.subTest(area=str(value)[:9]):
                self.refused('surfaces[0].area_m2:', engine.composite_tl, [surface('cmu_wall', value)])
                self.refused('surfaces[1].area_m2:', engine.analyze,
                             garage(surface('cmu_wall'), surface('air_gap', value)))
        for value in ('straw', '', None, 3, ['cmu_wall'], True):
            with self.subTest(kind=value):
                self.refused('surfaces[0].type:', engine.composite_tl, [surface(value)])
        for value in ([], {}, None, 'cmu_wall', [surface('cmu_wall')] * 51):
            with self.subTest(surfaces=str(value)[:20]):
                self.refused('surfaces:', engine.composite_tl, value)
        for start, item in (('surfaces[0]:', 3), ('surfaces[0].area_m2: is missing', {'type': 'cmu_wall'}),
                            ('surfaces[0].type: is missing', {'area_m2': 3}),
                            ('surfaces[0]: unknown', surface('cmu_wall', tl_db=90)),
                            ('surfaces[0].label:', surface('cmu_wall', label='a\nb'))):
            with self.subTest(start=start):
                self.refused(start, engine.composite_tl, [item])


class WeightingTests(Case):
    @each(grid(engine.BAND_NAMES, ('dba', 'dbc')))
    def test_weighting_of_a_whole_prediction(self, name, weighting):
        """A tone band alone, through an open door: the difference of dBA or dBC to the band is the IEC value."""
        found = engine.analyze(garage(interior={'spectrum': {**dict.fromkeys(engine.BAND_NAMES, 0.0), name: 140.0}}))
        index = engine.BAND_NAMES.index(name)
        gain = (self.A if weighting == 'dba' else self.C)[index]
        self.assertAlmostEqual(found['receiver'][weighting] - found['bands'][index]['receiver_db'], gain, delta=1e-4)
        self.assertAlmostEqual(found['interior'][weighting], 140 + gain, delta=1e-4)

    # IEC 61672-1, table 3.
    A = (-39.4, -26.2, -16.1, -8.6, -3.2, 0.0, 1.2, 1.0, -1.1)
    C = (-3.0, -0.8, -0.2, 0.0, 0.0, 0.0, -0.2, -0.8, -3.0)

    def test_tables(self):
        for band, a, c in zip(engine.BANDS_HZ, self.A, self.C):
            with self.subTest(band=band):
                self.assertEqual((engine.A_WEIGHTING_DB[band], engine.C_WEIGHTING_DB[band]), (a, c))

    def test_formula_of_the_standard(self):
        def c_gain(freq):
            return 12194 ** 2 * freq ** 2 / ((freq ** 2 + 20.6 ** 2) * (freq ** 2 + 12194 ** 2))

        def a_gain(freq):
            return c_gain(freq) * freq ** 2 / math.sqrt((freq ** 2 + 107.7 ** 2) * (freq ** 2 + 737.9 ** 2))
        for index, band in enumerate(engine.BANDS_HZ):
            exact = 1000 * 10 ** (0.3 * (index - 5))
            for table, gain in ((engine.A_WEIGHTING_DB, a_gain), (engine.C_WEIGHTING_DB, c_gain)):
                with self.subTest(band=band):
                    self.assertAlmostEqual(table[band], 20 * math.log10(gain(exact) / gain(1000)), delta=0.1)

    def test_one_loud_band(self):
        for band, a, c in zip(engine.BANDS_HZ, self.A, self.C):
            spectrum = {**dict.fromkeys(engine.BANDS_HZ, -200.0), band: 90.0}
            for weighting, gain in (('dBA', a), ('dBC', c), ('dBZ', 0)):
                with self.subTest(band=band, weighting=weighting):
                    self.assertAlmostEqual(engine.overall_db(spectrum, weighting), 90 + gain, 6)

    @each(grid(engine.SHAPES, engine.WEIGHTINGS))
    def test_interior_level(self, shape, weighting):
        day = engine.validate_profile(garage(interior={'level_db': 77.5, 'weighting': weighting, 'shape': shape}))
        self.assertAlmostEqual(engine.overall_db(day['interior'], weighting), 77.5, 9)
        first = day['interior'][1000.0]
        for band in engine.BANDS_HZ:
            self.assertAlmostEqual(day['interior'][band] - first, engine.SHAPES[shape][band], 9)


class PropagationTests(Case):
    def test_doubling_the_distance(self):
        for distance in (2, 5, 10, 40, 300):
            with self.subTest(distance=distance):
                self.assertAlmostEqual(engine.spreading_loss_db(10, 2 * distance)
                                       - engine.spreading_loss_db(10, distance), 6.0206, 4)

    def test_both_forms_of_the_formula(self):
        for area in (1, 10, 40):
            for distance in (3, 10, 100):
                with self.subTest(area=area, distance=distance):
                    self.assertAlmostEqual(engine.spreading_loss_db(area, distance),
                                           -db(area / (2 * math.pi * distance ** 2)), 9)

    def test_nothing_is_gained_near_the_door(self):
        for distance in (0.01, 0.5, 1.26):
            with self.subTest(distance=distance):
                self.assertEqual(engine.spreading_loss_db(10, distance), 0)

    def test_air_absorption(self):
        for band, loss in zip(engine.BANDS_HZ, (0.03, 0.1, 0.4, 1.0, 1.9, 3.7, 9.7, 32.8, 117.0)):
            for distance in (10, 100, 1000):
                with self.subTest(band=band, distance=distance):
                    self.assertAlmostEqual(engine.air_absorption_db(band, distance), loss * distance / 1000, 9)
        for band in (100, True, '63', None, math.nan):
            with self.subTest(band=band):
                self.refused('band_hz:', engine.air_absorption_db, band, 10)

    @each(grid(CURVES, engine.BAND_NAMES))
    def test_the_whole_way(self, kind, name):
        """Interior, TL, 6 dB of the diffuse field, hemisphere and air, by hand for 10 m2 at 500 m."""
        index = engine.BAND_NAMES.index(name)
        row = engine.analyze(garage(surface(kind, 10), distance_m=500))['bands'][index]
        air = (0.03, 0.1, 0.4, 1.0, 1.9, 3.7, 9.7, 32.8, 117.0)[index] * 0.5
        wanted = 80 - CURVES[kind][index] - 6 + db(10 / (2 * math.pi * 500 ** 2)) - air
        self.assertAlmostEqual(row['receiver_db'], wanted, 5)
        self.assertAlmostEqual(row['facade_db'] - row['spreading_loss_db'] - row['air_absorption_db'], wanted, 5)

    def test_shared_wall(self):
        profile = garage(surface('insulated_drywall_wall', 12), path='shared_wall', receiver_absorption_m2=6)
        del profile['distance_m']
        for row in engine.analyze(profile)['bands']:
            with self.subTest(band=row['freq_hz']):
                wanted = 80 - engine.SURFACES['insulated_drywall_wall']['tl_db'][row['freq_hz']] + db(2)
                self.assertAlmostEqual(row['receiver_db'], wanted, 5)
        self.refused('distance_m: is not used', engine.analyze, {**profile, 'distance_m': 3})

    def test_invalid_distance(self):
        for value in (*NOT_NUMBERS, 0, 0.0, -0.0, -5, 0.009, 10001):
            with self.subTest(value=str(value)[:9]):
                self.refused('distance_m:', engine.analyze, garage(distance_m=value))
                self.refused('distance_m:', engine.spreading_loss_db, 10, value)
        profile = garage()
        del profile['distance_m']
        self.refused('distance_m: is missing', engine.analyze, profile)


LIMITS = {('outdoor', 'daytime'): (55, 70), ('outdoor', 'evening'): (50, 65), ('outdoor', 'quiet_hours'): (45, 60),
          ('shared_wall', 'daytime'): (40, 55), ('shared_wall', 'evening'): (35, 50),
          ('shared_wall', 'quiet_hours'): (30, 45)}


class ComplianceTests(Case):
    @each({f'{path}_{period}_{name}_{verdict}': (path, period, name, change, verdict)
           for path, period in LIMITS for name in ('dba', 'dbc')
           for change, verdict in ((0.001, 'FAIL'), (0.0, 'WARN'), (-3.001, 'PASS'))})
    def test_each_ordinance(self, path, period, name, change, verdict):
        """At a limit, just above it and 3 dB below it, with the other limit out of the way."""
        limit = LIMITS[path, period][name == 'dbc']
        other = {'dbc': 130} if name == 'dba' else {'dba': 120}
        profile = garage(path=path, period=period, limits=other)
        if path == 'shared_wall':
            del profile['distance_m']
        plan = engine.analyze(profile)
        self.assertEqual((plan['checks'][name]['limit'], plan['compliance']['limited_by']), (limit, name))
        level = 80 + plan['compliance']['headroom_db'] + change
        found = engine.analyze({**profile, 'interior': {'spectrum': dict.fromkeys(engine.BAND_NAMES, level)}})
        self.assertEqual(found['verdict'], verdict)
        self.assertAlmostEqual(found['checks'][name]['level'], limit + change, 5)

    @each(grid((0.0, 0.001, 0.04, 0.05, 0.1, 0.12, 1.1, 2.1, 2.149, 2.151, 3.0, 9.95, 29.05)))
    def test_the_text_never_promises_too_much(self, excess):
        """The margin, the reduction needed and the advice are one number, and following it is enough."""
        base = engine.analyze(garage(period='evening'))['compliance']['headroom_db']
        profile = garage(period='evening',
                         interior={'spectrum': dict.fromkeys(engine.BAND_NAMES, 80 + base + excess)})
        code, out, _ = run('analyze', '--input', '-', stdin=json.dumps(profile))
        self.assertEqual(code, int(excess > 0))
        needed = re.search(r'reduction needed: ([\d.]+) dB$', out, re.M)[1]
        margins = [float(value) for value in re.findall(r'margin ([-+][\d.]+) dB$', out, re.M)]
        self.assertEqual(min(margins), -float(needed))
        self.assertTrue(excess - 1e-6 <= float(needed) < excess + 0.1, needed)
        advised = re.findall(r'Turn the music down by ([\d.]+) dB', out)
        self.assertEqual(advised, [needed] if excess else [])
        lowered = engine.analyze({**profile, 'dsp': {'volume_db': -float(needed)}})
        self.assertNotEqual(lowered['verdict'], 'FAIL')
        highest = float(re.search(r'level inside: ([\d.]+) dBA', out)[1])
        exact = engine.analyze(profile)['compliance']['max_interior_dba']
        self.assertTrue(exact - 0.1 - 1e-6 < highest <= exact + 1e-6)

    def test_rounding_to_a_safe_tenth(self):
        for value, up, down in ((1.1, 1.1, 1.1), (2.12, 2.2, 2.1), (-2.12, -2.1, -2.2), (0, 0, 0), (-0.04, 0, -0.1),
                                (1e-6, 0.1, 0), (-1e-6, 0, -0.1), (29, 29, 29), (0.3, 0.3, 0.3)):
            with self.subTest(value=value):
                self.assertEqual((str(engine._up(value)), str(engine._down(value))), (f'{up:.1f}', f'{down:.1f}'))

    @each(grid(VERDICTS))
    def test_energy_of_the_elements(self, name):
        """Removing the sound of all elements but one leaves its share of the level at the neighbor."""
        report = engine.analyze(engine.get_preset(name))
        for index, element in enumerate(report['leakage']['elements']):
            for weighting, table in (('dba', engine.A_WEIGHTING_DB), ('dbc', engine.C_WEIGHTING_DB)):
                parts = [row['shares'][index] * 10 ** ((row['receiver_db'] + table[row['freq_hz']]) / 10)
                         for row in report['bands']]
                self.assertAlmostEqual(math.fsum(parts) / 10 ** (report['receiver'][weighting] / 10),
                                       element[f'{weighting}_share'], 5)
        for row in report['bands']:
            self.assertAlmostEqual(math.fsum(row['shares']), 1, 7)

    @each(grid(VERDICTS))
    def test_text_and_json_agree(self, name):
        report = strict_json(run('analyze', '--preset', name, '--json')[1])
        text = run('analyze', '--preset', name)[1]
        shown = re.findall(r'^  (PASS|WARN|FAIL) +([\d.]+) dB([AC]), limit ([\d.]+), margin ([-+][\d.]+) dB$',
                           text, re.M)
        self.assertEqual(len(shown), 2)
        for verdict, level, letter, limit, margin in shown:
            check = report['checks'][f'db{letter.lower()}']
            self.assertEqual((verdict, float(limit)), (check['verdict'], check['limit']))
            self.assertTrue(-1e-6 <= float(level) - check['level'] < 0.1)
            self.assertAlmostEqual(float(level) + float(margin), check['limit'], 6)
        for advice in report['recommendations']:
            self.assertIn(f'Advice: {advice}\n', text)
        self.assertEqual(bool(report['recommendations']), report['verdict'] != 'PASS')

    def test_judgement_on_the_limits(self):
        for limit in (30, 45, 55, 70):
            for level, verdict in ((limit + 0.01, 'FAIL'), (limit, 'WARN'), (limit - 3, 'WARN'),
                                   (limit - 3.01, 'PASS'), (limit - 40, 'PASS'), (limit + 50, 'FAIL')):
                with self.subTest(limit=limit, level=level):
                    self.assertEqual(engine.judge(level, limit), verdict)

    def test_presets(self):
        self.assertEqual(list(engine.PRESETS), list(VERDICTS))
        for name, verdict in VERDICTS.items():
            with self.subTest(name=name):
                self.assertEqual(engine.analyze(engine.get_preset(name))['verdict'], verdict)

    def test_bass_passes_dba_and_fails_dbc(self):
        found = engine.analyze(engine.get_preset('uninsulated-steel-door-subwoofer'))
        self.assertEqual({name: item['verdict'] for name, item in found['checks'].items()},
                         {'dba': 'PASS', 'dbc': 'FAIL'})
        self.assertEqual(found['compliance']['limited_by'], 'dbc')
        self.assertTrue(any('bass' in text for text in found['recommendations']))

    def test_default_and_own_limits(self):
        for path, period, dba, dbc in (
                ('outdoor', 'daytime', 55, 70), ('outdoor', 'evening', 50, 65), ('outdoor', 'quiet_hours', 45, 60),
                ('shared_wall', 'daytime', 40, 55), ('shared_wall', 'evening', 35, 50),
                ('shared_wall', 'quiet_hours', 30, 45)):
            profile = garage(path=path, period=period)
            if path == 'shared_wall':
                del profile['distance_m']
            with self.subTest(path=path, period=period):
                self.assertEqual(engine.validate_profile(profile)['limits'], {'dba': dba, 'dbc': dbc})
                own = engine.validate_profile({**profile, 'limits': {'dbc': 58}})['limits']
                self.assertEqual(own, {'dba': dba, 'dbc': 58})

    def test_the_night_is_stricter(self):
        # 80 dB in every band, an open door of 10 m2: 87.0 - 6 - 20 log10(50 / 1.26) is near 49 dBA at 50 m.
        for period, verdict in (('daytime', 'PASS'), ('evening', 'WARN'), ('quiet_hours', 'FAIL')):
            with self.subTest(period=period):
                self.assertEqual(engine.analyze(garage(period=period, distance_m=50))['verdict'], verdict)

    def test_highest_level_is_exact(self):
        for name in engine.PRESETS:
            profile = engine.get_preset(name)
            plan = engine.analyze(profile)['compliance']
            for change, wanted in ((0, 'WARN'), (0.001, 'FAIL'), (-3.001, 'PASS')):
                with self.subTest(name=name, change=change):
                    moved = copy.deepcopy(profile)
                    moved['interior']['level_db'] += plan['headroom_db'] + change
                    found = engine.analyze(moved)
                    self.assertEqual(found['verdict'], wanted)
                    if not change:
                        self.assertAlmostEqual(found['interior']['dba'], plan['max_interior_dba'], 5)
                        self.assertAlmostEqual(found['interior']['dbc'], plan['max_interior_dbc'], 5)
            with self.subTest(name=name):
                self.assertAlmostEqual(plan['required_reduction_db'], max(0, -plan['headroom_db']), 9)

    def test_bass_cut_only(self):
        profile = garage(surface('uninsulated_steel_door'), interior={'spectrum': {
            **dict.fromkeys(engine.BAND_NAMES, 60.0), '31.5': 95.0, '63': 100.0, '125': 90.0}}, period='quiet_hours')
        cut = engine.analyze(profile)['compliance']['bass_cut_only_db']
        self.assertGreater(cut, 5)
        for extra, verdict in ((1e-4, 'WARN'), (-0.01, 'FAIL')):
            with self.subTest(extra=extra):
                moved = copy.deepcopy(profile)
                for band in ('31.5', '63', '125'):
                    moved['interior']['spectrum'][band] -= cut + extra
                self.assertEqual(engine.analyze(moved)['verdict'], verdict)
        loud = engine.analyze(garage(interior={'spectrum': {**FLAT, '1000': 110.0}}))
        self.assertIsNone(loud['compliance']['bass_cut_only_db'])

    def test_dsp_lowers_the_prediction(self):
        plain = engine.analyze(garage())
        volume = engine.analyze(with_dsp(volume_db=-7.5))
        self.assertAlmostEqual(plain['receiver']['dba'] - volume['receiver']['dba'], 7.5, 5)
        cut = engine.analyze(with_dsp(eq=[shelf(-9)]))
        for before, after in zip(plain['bands'], cut['bands']):
            with self.subTest(band=before['freq_hz']):
                self.assertLessEqual(after['receiver_db'], before['receiver_db'])
        self.assertAlmostEqual(cut['bands'][0]['dsp_db'], -9, delta=0.5)
        self.assertAlmostEqual(cut['bands'][-1]['dsp_db'], 0, delta=0.01)

    def test_compare(self):
        for before, after, result, verdict in (
                ('weatherstrip-gap-leakage', 'weatherstrip-sealed', 'better', 'PASS'),
                ('weatherstrip-sealed', 'weatherstrip-gap-leakage', 'worse', 'WARN'),
                ('uninsulated-steel-door-subwoofer', 'night-mode-dsp-subwoofer', 'better', 'PASS'),
                ('closed-insulated-daytime', UNSAFE, 'worse', 'FAIL'), (UNSAFE, UNSAFE, 'same', 'FAIL')):
            with self.subTest(before=before, after=after):
                found = engine.compare(engine.get_preset(before), engine.get_preset(after))
                self.assertEqual((found['result'], found['verdict']), (result, verdict))
                for item in found['metrics'].values():
                    self.assertAlmostEqual(item['change'], item['after'] - item['before'], 5)

    def test_extreme_values_stay_finite(self):
        for level in (0, 140):
            for area in (1e-6, 10_000):
                for distance in (0.01, 10_000):
                    for kind in ('air_gap', 'cmu_wall'):
                        with self.subTest(level=level, area=area, distance=distance, kind=kind):
                            found = engine.analyze(garage(
                                surface(kind, area), distance_m=distance,
                                interior={'spectrum': dict.fromkeys(engine.BAND_NAMES, level)}))
                            json.dumps(found, allow_nan=False)


class LimitTests(Case):
    """The hard limits, exactly on them and just outside, in the function and through a whole profile."""

    TABLE = (
        ('limiter_dbfs', (-12.0, -12, -0.1, -6), (-12.01, -0.09, 0, 1), lambda v: with_dsp(limiter_dbfs=v)),
        ('gain_db', (0, 0.0, -0.01, -24), (0.01, 3, -24.01), lambda v: with_dsp(eq=[shelf(v)])),
        ('volume_db', (0, 0.0, -100), (0.01, 6, -100.01), lambda v: with_dsp(volume_db=v)),
        ('shelf_q', (0.7071, 0.5, 0.1), (0.7072, 1 / math.sqrt(2), 1, 0, -0.7),
         lambda v: with_dsp(eq=[shelf(q=v)])),
        ('sweep_dbfs', (-12, -12.0, -30), (-11.9, -11.99, 0), lambda v: with_dsp(sweep_dbfs=v)),
        ('identify_dbfs', (-20, -20.0, -40), (-19.9, -19.99, -12), lambda v: with_dsp(identify_dbfs=v)),
        ('tweeter_hpf_hz', (800, 800.0, 2500), (799.9, 799.999, 0, -800),
         lambda v: with_dsp(layout='biamp', tweeter_hpf_hz=v)),
        ('sub_delay_ms', (0, 20, 20.0, 7.5), (-0.01, 20.01, 100), lambda v: with_dsp(layout='2.1', sub_delay_ms=v)),
        ('playback_min', (0, 240, 240.0), (240.01, -0.01, 1440, math.nextafter(240, 300)),
         lambda v: garage(playback_min=v)),
        ('dba', (20, 45.5), (19.9, 121), lambda v: garage(limits={'dba': v})),
        ('dbc', (20, 60.5), (19.9, 131), lambda v: garage(limits={'dbc': v})),
        ('level_db', (0, 140), (-0.1, 140.1), lambda v: garage(interior={'level_db': v})),
        ('band_spl_db', (0, 140), (-0.1, 140.1), lambda v: garage(interior={'spectrum': {**FLAT, '63': v}})),
    )

    @each({f'{name}_{str(value).replace("-", "minus ").replace(".", "p")}': (name, value, profile)
           for name, good, _, profile in TABLE for value in good})
    def test_accepted(self, name, value, profile):
        self.assertEqual(engine.check_number(name, value), value)
        if value == 0:                      # no -0.0 in a report
            self.assertEqual(math.copysign(1, engine.check_number(name, -0.0)), 1)
        engine.validate_profile(profile(value))

    @each({f'{name}_{str(value).replace("-", "minus ").replace(".", "p")}': (name, value, profile)
           for name, _, bad, profile in TABLE for value in bad})
    def test_refused(self, name, value, profile):
        self.refused(f'{name}:', engine.check_number, name, value)
        for function in (engine.validate_profile, engine.analyze, engine.dsp_config):
            self.refused('', function, profile(value))

    @each({row[0]: (row[0], row[3]) for row in TABLE})
    def test_no_numbers(self, name, profile):
        for value in (*NOT_NUMBERS, 1e308, -1e308):
            with self.subTest(value=str(value)[:12]):
                self.refused(f'{name}:', engine.check_number, name, value)
                self.refused('', engine.validate_profile, profile(value))

    @each({f'{row[0]}_{text}': (row[3], text) for row in TABLE
           for text in ('NaN', 'Infinity', '1e999', 'true', '"-6"')})
    def test_no_numbers_in_json(self, profile, text):
        data = json.dumps(profile(-6543.25)).replace('-6543.25', text)
        self.assertIn(text, data)
        code, out, err = run('dsp-config', '--input', '-', stdin=data)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1))

    @each({f'{number:02} {row[0]}': row for number, row in enumerate((
                ('dsp.eq[0].gain_db:', with_dsp(eq=[shelf(0.01)])), ('dsp.eq[0].q:', with_dsp(eq=[shelf(q=0.7072)])),
                ('dsp.limiter_dbfs:', with_dsp(limiter_dbfs=0)), ('limits.dba:', garage(limits={'dba': True})),
                ('interior.spectrum.63:', garage(interior={'spectrum': {**FLAT, '63': '80'}})),
                ('interior.spectrum.63: is missing',
                 garage(interior={'spectrum': {k: v for k, v in FLAT.items() if k != '63'}})),
                ('interior.spectrum: unknown', garage(interior={'spectrum': {**FLAT, '100': 80}})),
                ('interior.spectrum: cannot', garage(interior={'spectrum': FLAT, 'level_db': 80})),
                ('interior.level_db: is missing', garage(interior={})), ('interior:', garage(interior=80)),
                ('interior.shape:', garage(interior={'level_db': 80, 'shape': 'dubstep'})),
                ('interior.weighting:', garage(interior={'level_db': 80, 'weighting': 'dBG'})),
                ('period:', garage(period='night')), ('path:', garage(path='tunnel')), ('limits:', garage(limits=[])),
                ('limits: unknown', garage(limits={'dbz': 50})), ('profile: unknown', garage(boost_db=3)),
                ('profile:', []), ('profile:', None), ('interior: is missing', {'surfaces': []}),
                ('label:', garage(label='')), ('label:', garage(label='x' * 81)), ('dsp:', garage(dsp=[])),
                ('dsp: unknown', with_dsp(boost_db=3)), ('dsp.layout:', with_dsp(layout='quad')),
                ('dsp.layout:', with_dsp(layout=2.1)), ('dsp.sample_rate_hz:', with_dsp(sample_rate_hz=48000.0)),
                ('dsp.sample_rate_hz:', with_dsp(sample_rate_hz=True)),
                ('dsp.sample_rate_hz:', with_dsp(sample_rate_hz=8000)),
                ('dsp.tweeter_hpf_hz: is not used', with_dsp(tweeter_hpf_hz=2000)),
                ('dsp.sub_delay_ms: is not used', with_dsp(layout='biamp', sub_delay_ms=2)),
                ('dsp.eq:', with_dsp(eq={})), ('dsp.eq:', with_dsp(eq=[shelf()] * 9)),
                ('dsp.eq[0].type:', with_dsp(eq=[shelf(type='Notch')])),
                ('dsp.eq[0].freq_hz: is missing', with_dsp(eq=[{'gain_db': -3}])),
                ('receiver_absorption_m2: is not used', garage(receiver_absorption_m2=10))))})
    def test_message(self, start, profile):
        self.refused(start, engine.analyze, profile)
        self.refused(start, engine.dsp_config, profile)

    def test_profiles_are_not_changed(self):
        for name in engine.PRESETS:
            with self.subTest(name=name):
                profile = engine.get_preset(name)
                before = copy.deepcopy(profile)
                engine.analyze(profile)
                engine.dsp_config(profile)
                self.assertEqual(profile, before)
                self.assertEqual(engine.PRESETS[name], before)


class ShelfTests(Case):
    @each(grid(engine.SHELF_TYPES, (44100, 48000, 192000), (10, 150, 20000), ('0', '0.1', '6', '24')))
    def test_no_overshoot(self, kind, rate, freq, cut):
        for q in (0.1, 0.5, 0.7071):
            with self.subTest(q=q):
                item = shelf(-float(cut), type=kind, q=q, freq_hz=freq)
                self.assertLessEqual(engine.eq_peak_db([item], rate), 1e-6)
                engine.assert_cut_only([item], rate)

    def test_monotonic(self):
        for kind, sign in (('Lowshelf', 1), ('Highshelf', -1)):
            for gain in (-1, -12, -24):
                with self.subTest(kind=kind, gain=gain):
                    item = shelf(gain, type=kind, q=0.7071, freq_hz=500)
                    values = [sign * engine.eq_response_db(item, 10 * 1.05 ** step) for step in range(150)]
                    self.assertTrue(all(b >= a - 1e-6 for a, b in zip(values, values[1:])))

    def test_a_higher_q_would_boost(self):
        for kind in engine.SHELF_TYPES:
            with self.subTest(kind=kind):
                self.assertGreater(engine.eq_peak_db([shelf(-12, type=kind, q=1.2)]), 0.1)
                self.refused('eq[0].q:', engine.assert_cut_only, [shelf(-12, type=kind, q=1.2)])

    def test_response_agrees_with_the_linter(self):
        freqs = [31.5, 63, 125, 500, 2000, 8000, 16000]
        for kind, q in (('Lowshelf', 0.7), ('Highshelf', 0.5), ('Peaking', 3)):
            item = shelf(-9, type=kind, q=q, freq_hz=400)
            config = engine._build(engine.validate_profile(with_dsp(eq=[item]))['dsp'], -1.0)[0]
            wanted = analyze_chain_response(config, frequencies_hz=freqs)['channels'][0]['magnitude_db']
            for freq, value in zip(freqs, wanted):
                with self.subTest(kind=kind, freq=freq):
                    self.assertAlmostEqual(engine.eq_response_db(item, freq), value, delta=0.01)


SETUPS = [*(f'{name}/{layout}' for name in VERDICTS for layout in ('stereo', '2.1', 'biamp')), *VERDICTS,
          *(f'{layout}-{rate}' for rate in (44100, 48000, 88200, 96000, 176400, 192000)
            for layout in ('stereo', '2.1', 'biamp'))]


class ConfigTests(Case):
    """Night modes of every preset and layout, linted and checked by the real CamillaDSP."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        binary = shutil.which('camilladsp') or os.environ.get('GARAGE_AUDIO_TEST_CAMILLADSP')
        if not binary and ARCHIVE.is_file():
            with tarfile.open(ARCHIVE) as archive:
                binary = Path(cls.folder.name) / 'camilladsp'
                binary.write_bytes(archive.extractfile('camilladsp').read())
            binary.chmod(0o755)
        cls.binary = binary and str(binary)
        cls.reports = {}
        for name in engine.PRESETS:
            for layout in engine.LAYOUTS:
                profile = engine.get_preset(name)
                kept = {key: value for key, value in profile.get('dsp', {}).items() if key in ('eq', 'volume_db')}
                profile['dsp'] = {**kept, 'layout': layout}
                cls.reports[f'{name}/{layout}'] = engine.dsp_config(profile)
            cls.reports[name] = engine.dsp_config(engine.get_preset(name))
        cuts = [shelf(-6), shelf(-3, type='Peaking', freq_hz=3000, q=2), shelf(-6, type='Highshelf', freq_hz=9000)]
        for rate in engine.SAMPLE_RATES:
            for layout, values in (('stereo', {}), ('2.1', {'sub_delay_ms': 20, 'sub_lpf_hz': 100}),
                                   ('biamp', {'tweeter_hpf_hz': 800})):
                cls.reports[f'{layout}-{rate}'] = engine.dsp_config(with_dsp(
                    layout=layout, sample_rate_hz=rate, limiter_dbfs=-0.1, eq=cuts, **values))

    def test_every_setup_is_tested(self):
        self.assertEqual(set(SETUPS), set(self.reports))
        self.assertEqual((engine.LAYOUTS, engine.SAMPLE_RATES),
                         (('stereo', '2.1', 'biamp'), (44100, 48000, 88200, 96000, 176400, 192000)))

    @each(grid(SETUPS))
    def test_linter(self, name):
        found = self.reports[name]
        options = {'tweeter_channels': [0, 1]} if found['layout'] == 'biamp' else {}
        lint = lint_dsp_config(found['config'], speaker_mode=found['layout'], **options)
        self.assertEqual((lint['verdict'], lint['warnings'], lint['violations']), ('pass', [], []))

    def test_camilladsp_version(self):
        if not self.binary:
            self.skipTest('CamillaDSP is not available')
        version = subprocess.run([self.binary, '--version'], capture_output=True, text=True, timeout=30)
        self.assertIn('4.1.3', version.stdout)

    @each(grid(SETUPS))
    def test_camilladsp_accepts(self, name):
        if not self.binary:
            self.skipTest('CamillaDSP is not available')
        path = Path(self.folder.name) / 'config.yml'
        path.write_text(self.reports[name]['yaml'], encoding='utf-8')
        done = subprocess.run([self.binary, '--check', str(path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('Config is valid', done.stdout + done.stderr)

    @each(grid(SETUPS))
    def test_night_mode_passes(self, name):
        found = self.reports[name]
        self.assertEqual((found['verdict'], found['after']['verdict']), ('PASS', 'PASS'))
        self.assertLessEqual(found['after']['dba'], found['before']['dba'])
        self.assertLessEqual(found['after']['dbc'], found['before']['dbc'])
        self.assertLessEqual(found['night_mode']['eq_peak_db'], 0)

    @each(grid(SETUPS))
    def test_protection(self, name):
        found = self.reports[name]
        config = found['config']
        kinds = [item['parameters'].get('type') for item in config['filters'].values()]
        self.assertIn('Lowshelf', kinds)
        for item in config['filters'].values():
            values = item['parameters']
            self.assertLessEqual(values.get('gain', 0), 0)
            if values.get('type') in engine.SHELF_TYPES:
                self.assertLessEqual(values['q'], 0.7071)
            if item['type'] == 'Limiter':
                self.assertTrue(-12 <= values['clip_limit'] <= -0.1)
            if item['type'] == 'Delay':
                self.assertTrue(0 <= values['delay'] <= 20)
        limited = {channel for step in config['pipeline'] if step['type'] == 'Filter'
                   and step['names'][-1] == 'output_limiter' for channel in step['channels']}
        self.assertEqual(limited, set(range(config['devices']['playback']['channels'])))
        if found['layout'] == 'biamp':
            self.assertGreaterEqual(config['filters']['tweeter_highpass']['parameters']['freq'], 800)
            self.assertIn({'type': 'Filter', 'channels': [0, 1],
                           'names': ['tweeter_highpass', 'output_limiter']}, config['pipeline'])

    def test_the_limiter_follows_the_volume(self):
        for stated, volume, wanted in ((-1, 0, -1), (-1, -5, -6), (-0.1, -0.5, -0.6), (-6, -40, -12), (-12, -1, -12)):
            with self.subTest(stated=stated, volume=volume):
                found = engine.dsp_config(garage(distance_m=1000, dsp={'limiter_dbfs': stated, 'volume_db': volume}))
                self.assertAlmostEqual(found['night_mode']['limiter_dbfs'], wanted, delta=0.011)
                self.assertGreaterEqual(found['night_mode']['limiter_dbfs'], -12)

    def test_hopeless_garage(self):
        profile = garage(distance_m=0.01, limits={'dba': 20, 'dbc': 20},
                         interior={'spectrum': dict.fromkeys(engine.BAND_NAMES, 140)})
        self.assertEqual(self.refused('interior:', engine.dsp_config, profile).code, 'no_safe_level')

    def test_yaml_numbers(self):
        self.assertEqual(engine.to_yaml({'a': 1e-05, 'b': [1, 2.5], 'c': 'no', 'd': True}),
                         'a: 0.00001\nb: [1, 2.5]\nc: "no"\nd: true')
        for value in (math.nan, math.inf):
            with self.subTest(value=value):
                self.refused('yaml:', engine.to_yaml, {'gain': value})


class InputTests(Case):
    def test_bad_json(self):
        depth = engine.MAX_INPUT_DEPTH
        for data in (b'', b'{', b'nope', b'\xff', b'{"a": NaN}', b'{"a": Infinity}', b'{"a": -Infinity}',
                     b'{"a": 1, "a": 2}', b'[' * (depth + 1) + b']' * (depth + 1), b'[' * 100_000,
                     b' ' * (engine.MAX_INPUT_BYTES + 1), b'{"a":' * 5000):
            with self.subTest(data=data[:20]):
                self.assertEqual(self.refused('input:', engine.parse_json, data).code, 'invalid_input')
                code, out, err = run('analyze', '--input', '-', stdin=data)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1))

    def test_good_json(self):
        depth = engine.MAX_INPUT_DEPTH
        engine.parse_json(b'[' * depth + b']' * depth)
        self.assertEqual(engine.parse_json(b'{"a": "[[[[[[[[[[[[[[[[[[[[[\\"["}'), {'a': '[' * 21 + '"['})

    def test_huge_numbers_in_json(self):
        for text in ('1e999', '-1e999', '1' * 400, 'true', '"10"', 'null'):
            with self.subTest(text=text[:9]):
                data = json.dumps(garage()).replace('"distance_m": 10.0', f'"distance_m": {text}')
                code, out, err = run('analyze', '--input', '-', stdin=data)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: distance_m:'), err)

    def test_file_and_stdin(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'garage.json'
            path.write_text(json.dumps(engine.get_preset(UNSAFE)), encoding='utf-8')
            wanted = run('analyze', '--preset', UNSAFE, '--json')
            self.assertEqual(run('analyze', '--input', str(path), '--json'), wanted)
            self.assertEqual(run('analyze', '--input', '-', '--json', stdin=path.read_bytes()), wanted)
            for bad in (folder, str(path) + '.no', 'a\0b'):
                with self.subTest(path=ascii(bad)[-8:]):
                    code, _, err = run('analyze', '--input', bad)
                    self.assertEqual((code, err[:29]), (2, 'error: input: cannot be read '))


class CommandTests(Case):
    def test_exit_codes(self):
        for name, verdict in VERDICTS.items():
            for as_json in ((), ('--json',)):
                with self.subTest(name=name, as_json=as_json):
                    code, out, err = run('analyze', '--preset', name, *as_json)
                    self.assertEqual((code, err), (int(verdict == 'FAIL'), ''))
                    self.assertEqual(strict_json(out)['verdict'] if as_json else out.split(':')[0], verdict)
                    code, out, err = run('dsp-config', '--preset', name, *as_json)
                    self.assertEqual((code, err), (0, ''))
                    code, out, err = run('presets', '--preset', name, *as_json)
                    self.assertEqual((code, err), (0, ''))
        for args, wanted in ((('analyze', '--all'), 1), (('dsp-config', '--all'), 0), (('compare', '--all'), 1),
                             (('presets',), 0), (('presets', '--all'), 0), (('thresholds',), 0),
                             (('compare', '--preset', UNSAFE, '--preset', 'weatherstrip-sealed'), 0),
                             (('compare', '--preset', 'weatherstrip-sealed', '--preset', UNSAFE), 1)):
            with self.subTest(args=args):
                code, out, err = run(*args)
                self.assertEqual((code, err), (wanted, ''))
                self.assertTrue(out)
                code, out, err = run(*args, '--json')
                self.assertEqual((code, err), (wanted, ''))
                strict_json(out)

    @each({f'{number:02} {" ".join(args)[-60:]}': (args,) for number, args in enumerate((
            (), ('dance',), ('analyze',), ('analyze', '--preset', 'nope'), ('analyze', '--pre', UNSAFE),
            ('analyze', '--preset', UNSAFE, '--all'), ('analyze', '--all', '--distance-m', '3'),
            ('dsp-config',), ('compare',), ('compare', '--preset', UNSAFE), ('compare', '--al'),
            ('compare', '--preset', UNSAFE, '--preset', 'nope'), ('presets', '--preset', 'nope'),
            ('thresholds', '--js'), ('analyze', '--preset', UNSAFE, '--distance-m', '0'),
            ('analyze', '--preset', UNSAFE, '--distance-m', '-3'),
            ('analyze', '--preset', UNSAFE, '--distance-m', 'nan'),
            ('analyze', '--preset', UNSAFE, '--distance-m', 'inf'),
            ('dsp-config', '--preset', UNSAFE, '--limiter-dbfs', '-0.09'),
            ('dsp-config', '--preset', UNSAFE, '--limiter-dbfs', '-12.01'),
            ('dsp-config', '--preset', UNSAFE, '--volume-db', '0.01'),
            ('dsp-config', '--preset', UNSAFE, '--sub-delay-ms', '20.01'),
            ('dsp-config', '--preset', UNSAFE, '--layout', 'biamp', '--tweeter-hpf-hz', '799.9'),
            ('dsp-config', '--preset', UNSAFE, '--playback-min', '240.01'),
            ('dsp-config', '--preset', UNSAFE, '--sweep-dbfs', '-11.9'),
            ('dsp-config', '--preset', UNSAFE, '--identify-dbfs', '-19.9'),
            ('analyze', '--preset', UNSAFE, '--distance-m', '1e308'),
            ('analyze', '--preset', UNSAFE, '--distance-m=-0.0'), ('analyze', '--preset', UNSAFE, '--boost-db', '3'),
            ('analyze', '--preset', UNSAFE, '--distance-m', 'ten'),
            ('analyze', '--preset', UNSAFE, '--limit-dba', '1e999'),
            ('analyze', '--preset', UNSAFE, '--sample-rate-hz', '9' * 5000),
            ('analyze', '--preset', UNSAFE, '--sample-rate-hz', '48000.0'), ('analyze', '--preset', 'a\nb'),
            ('analyze', '--preset', UNSAFE, '--layout', 'quad'), ('analyze', '--preset', UNSAFE, '--period', 'night'),
            ('analyze', '--input', '/no/such/garage.json'), ('analyze', '--input', ''),
            ('analyze', '--preset', UNSAFE, '--receiver-absorption-m2', '10'), ('thresholds', 'extra'),
            ('analyze', '--preset', UNSAFE, '--sub-lpf-hz', '39.9'), ('analyze', '--preset', UNSAFE, '--layout'),
            ('dsp-config', '--preset', UNSAFE, '--layout', 'stereo', '--sub-delay-ms', '3')))})
    def test_usage_error(self, args):
        code, out, err = run(*args)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1))
        self.assertTrue(err.startswith('error: '))

    def test_json_errors(self):
        code, out, err = run('analyze', '--preset', 'nope', '--json')
        self.assertEqual((code, err, strict_json(out)['error']['code']), (2, '', 'unknown_name'))

    def test_options_on_top_of_a_preset(self):
        code, out, _ = run('analyze', '--preset', UNSAFE, '--json', '--distance-m', '2000', '--period', 'daytime',
                           '--limit-dba', '60', '--limit-dbc', '80', '--volume-db', '-10', '--layout', 'biamp')
        found = strict_json(out)
        self.assertEqual((code, found['distance_m'], found['period']), (0, 2000, 'daytime'))
        self.assertEqual((found['checks']['dba']['limit'], found['checks']['dbc']['limit']), (60, 80))
        self.assertEqual((found['dsp']['volume_db'], found['dsp']['layout']), (-10, 'biamp'))
        for layout in engine.LAYOUTS:
            for name in engine.PRESETS:
                with self.subTest(name=name, layout=layout):
                    self.assertEqual(run('dsp-config', '--preset', name, '--layout', layout)[0], 0)

    def test_compare_input(self):
        both = {'before': garage(), 'after': garage(surface('cmu_wall'))}
        code, out, _ = run('compare', '--input', '-', '--json', stdin=json.dumps(both))
        self.assertEqual((code, strict_json(out)['result']), (0, 'better'))
        for value in ({'before': garage()}, [], {**both, 'third': 1}, {'before': 1, 'after': 2}):
            with self.subTest(value=str(value)[:20]):
                self.assertEqual(run('compare', '--input', '-', stdin=json.dumps(value))[0], 2)

    def test_thresholds(self):
        safety = engine.thresholds()['safety']
        self.assertEqual(safety, {
            'limiter_min_dbfs': -12, 'limiter_max_dbfs': -0.1, 'eq_gain_max_db': 0, 'shelf_q_max': 0.7071,
            'sweep_max_dbfs': -12, 'identify_max_dbfs': -20, 'tweeter_hpf_min_hz': 800, 'sub_delay_min_ms': 0,
            'sub_delay_max_ms': 20, 'playback_max_min': 240})


def guide_blocks():
    """[(language, text)] of the fenced blocks of the guide."""
    return re.findall(r'^```(\w*)\n(.*?)^```$', GUIDE.read_text(encoding='utf-8'), re.M | re.S)


def guide_examples():
    """{name: (command, output, garage.json)}: every sh block, the block after it and the last JSON before it."""
    blocks, rows, garage_json = guide_blocks(), {}, ''
    for (language, command), (_, output) in zip(blocks, [*blocks[1:], ('', '')]):
        if language == 'json':
            garage_json = command
        elif language == 'sh':
            rows[f"{len(rows) + 1:02} {command.partition(MODULE)[2].partition(';')[0]}"] = (
                command, output, garage_json)
    return rows


class GuideTests(Case):
    """docs/acoustic-leakage-neighbor-engine.md shows what the engine really prints, and its tables are the engine's."""

    @each(guide_examples())
    def test_output(self, command, output, garage_json):
        match = re.fullmatch(rf'python3 -m {re.escape(MODULE)} (.+); echo "exit \$\?"\n', command)
        self.assertIsNotNone(match, f'not in the form that can be compared: {command}')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'garage.json'
            path.write_text(garage_json, encoding='utf-8')
            args = [str(path) if arg == 'garage.json' else arg for arg in shlex.split(match[1])]
            code, out, err = run(*args)
        self.assertEqual(f'{err}{out}exit {code}\n', output)

    def rows(self, first):
        """The table below a header that starts with a cell, as lists of texts without markup."""
        lines = GUIDE.read_text(encoding='utf-8').split('\n')
        start = next(index for index, line in enumerate(lines) if line.startswith(f'| {first} |'))
        return [[cell.strip().strip('`') for cell in line.strip('|').split('|')]
                for line in itertools.takewhile(lambda line: line.startswith('|'), lines[start + 2:])]

    def test_transmission_loss_table(self):
        found = {row[0]: [float(cell) for cell in row[2:]] for row in self.rows('Element')}
        self.assertEqual(found, {kind: list(item['tl_db'].values()) for kind, item in engine.SURFACES.items()})

    def test_ordinance_table(self):
        found = {(row[0], row[1]): (float(row[2]), float(row[3])) for row in self.rows('Path')}
        self.assertEqual(found, {(path, period): (item['dba'], item['dbc'])
                                 for path, periods in engine.ORDINANCE.items() for period, item in periods.items()})

    def test_safety_table(self):
        found = {row[0]: (float(row[1]), float(row[2])) for row in self.rows('Field')}
        self.assertEqual(found, {name: engine.LIMITS['shelf_q' if name == 'q' else name][:2] for name in found})
        for name in ('limiter_dbfs', 'gain_db', 'volume_db', 'q', 'sweep_dbfs', 'identify_dbfs', 'tweeter_hpf_hz',
                     'sub_delay_ms', 'playback_min'):
            with self.subTest(name=name):
                self.assertIn(name, found)

    def test_weighting_table(self):
        found = {row[0]: [float(cell) for cell in row[1:]] for row in self.rows('Weighting')}
        self.assertEqual(found, {'A': list(WeightingTests.A), 'C': list(WeightingTests.C)})

    def test_presets_table(self):
        self.assertEqual({row[0]: row[1] for row in self.rows('Preset')}, VERDICTS)

    def test_python_example(self):
        code = next(text for language, text in guide_blocks() if language == 'python')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(code, 'guide', 'exec'), {})
        blocks = guide_blocks()
        self.assertEqual(out.getvalue(), blocks[blocks.index(('python', code)) + 1][1])

    def test_links_to_the_project(self):
        text = GUIDE.read_text(encoding='utf-8')
        self.assertNotIn('discussions', text.lower())
        for link in re.findall(r'https://github\.com/[^\s)>]+', text):
            self.assertRegex(link, r'^https://github\.com/blankenshipz/garage-audio/(issues|pulls)$')


class PipeTests(Case):
    @staticmethod
    def start(args, **streams):
        return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, stdin=subprocess.DEVNULL, timeout=60,
                              **streams)

    def test_closed_pipe_keeps_the_exit_code(self):
        for args, code in ((('analyze', '--preset', UNSAFE), 1), (('analyze', '--all', '--json'), 1),
                           (('analyze', '--preset', 'weatherstrip-gap-leakage'), 0), (('compare', '--all'), 1),
                           (('dsp-config', '--preset', UNSAFE), 0), (('dsp-config', '--all', '--json'), 0),
                           (('presets', '--all'), 0), (('thresholds', '--json'), 0), (('--help',), 0),
                           (('analyze', '--preset', 'nope', '--json'), 2)):
            with self.subTest(args=args):
                reader, writer = os.pipe()
                os.close(reader)            # nobody reads, from the start
                try:
                    done = self.start(args, stdout=writer, stderr=subprocess.PIPE)
                finally:
                    os.close(writer)
                self.assertEqual((done.returncode, done.stderr), (code, b''))

    def test_reader_that_stops_early(self):
        for args, code in ((('analyze', '--all', '--json'), 1), (('dsp-config', '--all', '--json'), 0)):
            with self.subTest(args=args):
                child = subprocess.Popen([sys.executable, '-m', MODULE, *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.assertEqual(child.stdout.read(1), b'{')
                child.stdout.close()        # more than a pipe holds is still to come
                errors = child.stderr.read()
                child.stderr.close()
                self.assertEqual((child.wait(timeout=60), errors), (code, b''))

    def test_broken_stderr_keeps_the_exit_code(self):
        for args, code in ((('analyze', '--preset', 'nope'), 2), (('dance',), 2), ((), 2), (('thresholds',), 0),
                           (('analyze', '--preset', UNSAFE), 1)):
            for both in (False, True):
                with self.subTest(args=args, both=both):
                    reader, writer = os.pipe()
                    os.close(reader)
                    try:
                        done = self.start(args, stdout=writer if both else subprocess.PIPE, stderr=writer)
                    finally:
                        os.close(writer)
                    self.assertEqual(done.returncode, code)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_full_disk_is_reported(self):
        with open('/dev/full', 'wb') as full:
            done = self.start(('thresholds',), stdout=full, stderr=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stderr), (2, b'error: output: cannot be written\n'))


if __name__ == '__main__':
    unittest.main()
