"""The speaker impedance and wiring engine: load math, power sharing, flags, advice, refusals, YAML and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up.
Run it with python3 -m unittest tests/speaker_impedance_wiring_engine.py from the top folder.
"""
import ast
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import speaker_impedance_wiring_engine as wiring
from garage_audio.dsp_linter import lint_dsp_config

NAME = 'speaker_impedance_wiring_engine'
MODULE = ROOT / f'garage_audio/{NAME}.py'
PAGE = ROOT / 'docs/speaker-impedance-wiring-engine.md'
LINE = '70v_constant_voltage'
SAFE = {'two_8ohm_parallel_on_4ohm_amp_safe': (4.0, 3.0, 'PASS', []),
        'four_8ohm_2s2p_garage_ceiling_safe': (8.0, 6.0, 'PASS', []),
        'three_8ohm_parallel_overload_warning': (2.666667, 2.0, 'FAIL', ['IMPEDANCE_BELOW_AMP_MIN']),
        'mixed_4ohm_8ohm_parallel_imbalance': (2.666667, 2.0, 'WARN', ['POWER_IMBALANCE_PARALLEL']),
        'patio_70v_6_speakers_headroom_safe': (62.481125, 46.860844, 'PASS', [])}
UNSAFE = {'unsafe_allow_below_min_impedance': 'unsafe_override', 'unsafe_70v_tap_exceeds_amp': 'tap_exceeds_amp'}


def setup(topology='parallel', ohms=(8.0, 8.0), **fields):
    base = {'topology': topology, 'speakers': [{'z_nominal_ohm': ohm} for ohm in ohms], 'amp_min_stable_ohm': 4.0,
            'amp_rated_watts': 100.0}
    return {**base, **fields}


def line(taps, rated=100.0, **fields):
    return {'topology': LINE, 'speakers': [{'tap_watts': tap} for tap in taps], 'amp_rated_watts': rated, **fields}


def cli(*args):
    environment = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'COLUMNS': '100'}
    return subprocess.run([sys.executable, '-m', f'garage_audio.{NAME}', *args], cwd=ROOT, env=environment,
                          capture_output=True, text=True, timeout=60)


def parse_yaml(text):
    """The small part of YAML that the engine writes: nested maps, lists of maps and lists on one line."""
    rows = [(len(row) - len(row.lstrip()), row.strip()) for row in text.splitlines()
            if row.strip() and not row.startswith('#') and row != '---']

    def scalar(value):
        if value.startswith('['):
            return [scalar(item.strip()) for item in value[1:-1].split(',') if item.strip()]
        if value in ('true', 'false'):
            return value == 'true'
        if value.startswith('"'):
            return json.loads(value)
        for kind in (int, float):
            try:
                return kind(value)
            except ValueError:
                pass
        return value

    def block(indent):
        if rows[0][1].startswith('- '):
            items = []
            while rows and rows[0][0] == indent and rows[0][1].startswith('- '):
                rows[0] = (indent + 2, rows[0][1][2:])
                items.append(block(indent + 2))
            return items
        result = {}
        while rows and rows[0][0] == indent and not rows[0][1].startswith('- '):
            key, _, value = rows.pop(0)[1].partition(':')
            result[key] = scalar(value.strip()) if value.strip() else block(rows[0][0])
        return result

    parsed = block(0)
    if rows:
        raise ValueError(f'not read: {rows[0]}')
    return parsed


class Case(unittest.TestCase):
    def refused(self, value, code=None, call=wiring.analyze):
        with self.assertRaises(wiring.SpeakerImpedanceWiringError) as caught:
            call(value)
        self.assertIsInstance(caught.exception, ValueError)
        if code is not None:
            self.assertEqual(caught.exception.code, code)

    def flags(self, value):
        return wiring.analyze(value)['flags']

    def advice(self, value):
        return {item['code']: item for item in wiring.analyze(value)['recommendations']}


class ImpedanceMath(Case):
    def load(self, value):
        report = wiring.analyze(value)
        return report['z_nominal_eff_ohm'], report['z_min_eff_ohm']

    def test_formulas(self):
        self.assertAlmostEqual(wiring.parallel_impedance([8, 8]), 4.0)
        self.assertAlmostEqual(wiring.parallel_impedance([4, 8]), 8 / 3)
        self.assertAlmostEqual(wiring.series_impedance([4, 8, 6]), 18.0)
        self.assertAlmostEqual(wiring.series_parallel_impedance([[8, 8], [8, 8]]), 8.0)
        self.assertAlmostEqual(wiring.series_parallel_impedance([[4, 4], [8, 8]]), 16 / 3)

    def test_formulas_refuse_bad_values(self):
        for bad in ([], [0], [-8], [math.nan], ['8'], None, 8):
            for call in (wiring.parallel_impedance, wiring.series_impedance):
                self.refused(bad, call=call)
        self.refused([], call=wiring.series_parallel_impedance)
        self.refused(0, call=wiring.reflected_70v_impedance)

    def test_single(self):
        self.assertEqual(self.load(setup('single', (8,))), (8.0, 6.0))

    def test_two_in_parallel(self):
        self.assertEqual(self.load(setup()), (4.0, 3.0))

    def test_three_in_parallel(self):
        self.assertEqual(self.load(setup(ohms=(8, 8, 8))), (2.666667, 2.0))

    def test_four_in_parallel(self):
        self.assertEqual(self.load(setup(ohms=(8,) * 4)), (2.0, 1.5))

    def test_unequal_in_parallel(self):
        self.assertEqual(self.load(setup(ohms=(6, 12))), (4.0, 3.0))

    def test_series(self):
        self.assertEqual(self.load(setup('series', (4, 8))), (12.0, 9.0))

    def test_2s2p(self):
        self.assertEqual(self.load(setup('series_parallel', (8,) * 4)), (8.0, 6.0))

    def test_2s2p_of_4_ohm(self):
        self.assertEqual(self.load(setup('series_parallel', (4,) * 4)), (4.0, 3.0))

    def test_2s3p_and_3s2p(self):
        self.assertEqual(self.load(setup('series_parallel', (8,) * 6, series_count=2))[0], 5.333333)
        self.assertEqual(self.load(setup('series_parallel', (8,) * 6, series_count=3))[0], 12.0)
        self.assertEqual(self.load(setup('series_parallel', (8,) * 6, parallel_count=2))[0], 12.0)

    def test_branches_are_consecutive(self):
        self.assertEqual(self.load(setup('series_parallel', (4, 4, 8, 8)))[0], 5.333333)      # 8 || 16
        self.assertEqual(self.load(setup('series_parallel', (4, 8, 4, 8)))[0], 6.0)           # 12 || 12

    def test_series_parallel_defaults_to_pairs(self):
        report = wiring.analyze(setup('series_parallel', (8,) * 8))
        self.assertEqual((report['series_count'], report['parallel_count'], report['wiring']), (2, 4, '2S4P'))


class MinimumImpedance(Case):
    def test_default_is_three_quarters(self):
        row = wiring.analyze(setup('single', (6,)))['speakers'][0]
        self.assertEqual((row['z_min_ohm'], row['z_min_source']), (4.5, 'default'))

    def test_stated_value_is_used(self):
        report = wiring.analyze(setup('single', speakers=[{'z_nominal_ohm': 8, 'z_min_ohm': 3.2}]))
        self.assertEqual((report['z_min_eff_ohm'], report['speakers'][0]['z_min_source']), (3.2, 'stated'))

    def test_dip_is_flagged_although_nominal_is_fine(self):
        report = wiring.analyze(setup('single', speakers=[{'z_nominal_ohm': 8, 'z_min_ohm': 2.9}]))
        self.assertEqual((report['flags'], report['verdict']), (['IMPEDANCE_BELOW_AMP_MIN'], 'FAIL'))
        self.assertIn('minimum 2.900 ohm', report['findings'][0]['message'])
        self.assertNotIn('nominal 8', report['findings'][0]['message'])

    def test_dip_exactly_at_the_floor_passes(self):
        self.assertEqual(self.flags(setup('single', speakers=[{'z_nominal_ohm': 8, 'z_min_ohm': 3.0}])), [])

    def test_dips_in_parallel(self):
        speakers = [{'z_nominal_ohm': 8, 'z_min_ohm': 5}, {'z_nominal_ohm': 8, 'z_min_ohm': 5}]
        report = wiring.analyze(setup(speakers=speakers))
        self.assertEqual((report['z_nominal_eff_ohm'], report['z_min_eff_ohm']), (4.0, 2.5))
        self.assertEqual(report['flags'], ['IMPEDANCE_BELOW_AMP_MIN'])

    def test_dips_in_series_and_2s2p(self):
        speaker = {'z_nominal_ohm': 8, 'z_min_ohm': 5}
        self.assertEqual(wiring.analyze(setup('series', speakers=[speaker] * 2))['z_min_eff_ohm'], 10.0)
        self.assertEqual(wiring.analyze(setup('series_parallel', speakers=[speaker] * 4))['z_min_eff_ohm'], 5.0)

    def test_nominal_at_the_minimum_passes_without_rounding_trouble(self):
        for count in range(2, 20):
            self.assertEqual(self.flags(setup(ohms=(7.3,) * count, amp_min_stable_ohm=7.3 / count)), [], count)

    def test_nominal_just_below_is_flagged(self):
        self.assertEqual(self.flags(setup(amp_min_stable_ohm=4.001)), ['IMPEDANCE_BELOW_AMP_MIN'])


class PowerSharing(Case):
    def rows(self, value, key):
        return [row[key] for row in wiring.analyze(value)['speakers']]

    def near(self, found, wanted, places=5):
        self.assertEqual(len(found), len(wanted))
        for one, other in zip(found, wanted):
            self.assertAlmostEqual(one, other, places)

    def test_parallel_power_follows_one_over_z(self):
        value = setup(ohms=(4, 8), amp_rated_watts=150, amp_min_stable_ohm=2)
        self.near(self.rows(value, 'watts'), [100, 50])
        self.near(self.rows(value, 'share_pct'), [66.666667, 33.333333])

    def test_series_power_follows_z(self):
        self.near(self.rows(setup('series', (4, 8), amp_rated_watts=150), 'watts'), [50, 100])

    def test_series_parallel_power(self):
        # 8 || 16 ohm at 96 W: 64 W and 32 W, then halved inside each branch.
        self.near(self.rows(setup('series_parallel', (4, 4, 8, 8), amp_rated_watts=96), 'watts'), [32, 32, 16, 16])

    def test_mixed_branches_power(self):
        self.near(self.rows(setup('series_parallel', (4, 8, 4, 8), amp_rated_watts=120), 'watts'), [20, 40, 20, 40])

    def test_drive_watts(self):
        self.near(self.rows(setup(drive_watts=10), 'watts'), [5, 5])

    def test_spl(self):
        value = setup('single', speakers=[{'z_nominal_ohm': 8, 'sensitivity_db': 90}])
        self.near(self.rows(value, 'spl_db'), [110])

    def test_spl_delta_from_impedance(self):
        self.near(self.rows(setup(ohms=(4, 8), amp_min_stable_ohm=2), 'spl_delta_db'), [0, -3.0103])

    def test_spl_delta_from_sensitivity(self):
        speakers = [{'z_nominal_ohm': 8, 'sensitivity_db': 86}, {'z_nominal_ohm': 8, 'sensitivity_db': 91}]
        self.near(self.rows(setup(speakers=speakers), 'spl_delta_db'), [-5, 0])

    def test_70v_power_is_the_tap(self):
        self.near(self.rows(line((30, 15)), 'watts'), [30, 15])
        self.near(self.rows(line((30, 15)), 'spl_delta_db'), [0, -3.0103])


class Flags(Case):
    def test_imbalance_threshold(self):
        self.assertEqual(wiring.analyze(setup(ohms=(8, 8 * 10 ** 0.19)))['flags'], [])
        self.assertEqual(self.flags(setup(ohms=(8, 8 * 10 ** 0.2))), ['POWER_IMBALANCE_PARALLEL'])

    def test_imbalance_value(self):
        self.assertAlmostEqual(wiring.analyze(setup(ohms=(8, 16)))['power_imbalance_db'], 3.0103, 4)

    def test_imbalance_between_branches(self):
        self.assertEqual(self.flags(setup('series_parallel', (4, 4, 8, 8))), ['POWER_IMBALANCE_PARALLEL'])

    def test_series_has_no_parallel_imbalance(self):
        self.assertNotIn('POWER_IMBALANCE_PARALLEL', self.flags(setup('series', (4, 16))))

    def test_mixed_series_by_impedance(self):
        report = wiring.analyze(setup('series', (4, 8)))
        self.assertEqual((report['flags'], report['verdict']), (['MIXED_SERIES_SPEAKERS_FR_DISTORTION'], 'WARN'))

    def test_mixed_series_by_model(self):
        speakers = [{'model': name, 'z_nominal_ohm': 8} for name in ('one', 'two')]
        self.assertEqual(self.flags(setup('series', speakers=speakers)), ['MIXED_SERIES_SPEAKERS_FR_DISTORTION'])

    def test_mixed_series_inside_branches(self):
        self.assertEqual(self.flags(setup('series_parallel', (4, 8, 4, 8))), ['MIXED_SERIES_SPEAKERS_FR_DISTORTION'])

    def test_equal_series_with_other_names_is_clean(self):
        speakers = [{'name': name, 'model': 'one', 'z_nominal_ohm': 8} for name in ('left', 'right')]
        self.assertEqual(self.flags(setup('series', speakers=speakers)), [])

    def test_mixed_models_in_parallel_are_no_series(self):
        speakers = [{'model': name, 'z_nominal_ohm': 8} for name in ('one', 'two')]
        self.assertEqual(self.flags(setup(speakers=speakers)), [])

    def test_several_flags(self):
        self.assertEqual(self.flags(setup(ohms=(4, 8))), ['IMPEDANCE_BELOW_AMP_MIN', 'POWER_IMBALANCE_PARALLEL'])


class Line70V(Case):
    def test_reflected_load_and_headroom(self):
        report = wiring.analyze(line((25, 25)))
        self.assertEqual(report['z_nominal_eff_ohm'], 99.9698)          # 4998.49 / 50
        self.assertEqual(report['line_70v'], {'total_tap_watts': 50.0, 'headroom_pct': 50.0,
                                              'recommended_headroom_pct': 20.0})
        self.assertEqual(report['speakers'][0]['reflected_ohm'], 199.9396)

    def test_exactly_20_percent_headroom_is_clean(self):
        self.assertEqual(self.flags(line((40, 40))), [])
        self.assertEqual(self.flags(line((0.1,) * 8, 1.0)), [])

    def test_overload_flag(self):
        self.assertEqual(self.flags(line((40, 41))), ['TAP_OVERLOAD_70V'])

    def test_all_of_the_amplifier_is_a_warning_and_more_is_refused(self):
        self.assertEqual(wiring.analyze(line((50, 50)))['verdict'], 'WARN')
        self.refused(line((50, 50.01)), 'tap_exceeds_amp')

    def test_overload_advice_solves_it(self):
        advice = self.advice(line((45, 45)))
        self.assertEqual(advice['LOWER_TAPS']['max_total_tap_watts'], 80.0)
        self.assertEqual(advice['LARGER_AMP']['min_amp_rated_watts'], 112.5)
        for total in (90, 91.3, 97.77):
            larger = self.advice(line((total,)))['LARGER_AMP']['min_amp_rated_watts']
            self.assertEqual(self.flags(line((total,), larger)), [], total)

    def test_overload_trim(self):
        self.assertEqual(wiring.analyze(line((50, 50)))['protection']['trim_db'], -0.97)     # 10 log10(0.8)

    def test_dip_is_reflected(self):
        value = line((50,), speakers=[{'z_nominal_ohm': 8, 'z_min_ohm': 4, 'tap_watts': 50}])
        self.assertEqual(wiring.analyze(value)['z_min_eff_ohm'], 49.9849)

    def test_stated_amplifier_minimum_counts(self):
        report = wiring.analyze(line((25, 25), amp_min_stable_ohm=120))
        self.assertEqual(report['flags'], ['IMPEDANCE_BELOW_AMP_MIN'])
        self.assertIn('RAISE_LOAD_IMPEDANCE', [item['code'] for item in report['recommendations']])

    def test_bad_taps(self):
        for tap in (0, -5, None, '10', math.nan, True):
            self.refused(line((10, tap)))

    def test_conflicting_fields(self):
        self.refused(line((10,), drive_watts=5), 'conflict')
        self.refused(setup(speakers=[{'z_nominal_ohm': 8, 'tap_watts': 5}] * 2), 'conflict')


class Recommendations(Case):
    def test_four_parallel_become_2s2p_first(self):
        report = wiring.analyze(setup(ohms=(8,) * 4))
        first = report['recommendations'][0]
        self.assertEqual((first['code'], first['topology'], first['series_count'], first['parallel_count'],
                          first['z_nominal_eff_ohm']), ('REWIRE', 'series_parallel', 2, 2, 8.0))
        self.assertIn('from 2 ohm to 2S2P = 8 ohm', first['message'])

    def test_dedicated_amplifier(self):
        self.assertEqual(self.advice(setup(ohms=(8,) * 4))['DEDICATED_CHANNELS']['channels'], 4)

    def test_every_rewiring_is_clean(self):
        for count in range(2, 13):
            for item in wiring.analyze(setup(ohms=(4,) * count))['recommendations']:
                if item['code'] == 'REWIRE':
                    fields = {key: item[key] for key in ('series_count', 'parallel_count')
                              if item['topology'] == 'series_parallel'}
                    self.assertEqual(self.flags(setup(item['topology'], (4,) * count, **fields)), [])

    def test_unequal_speakers_are_not_put_in_series(self):
        self.assertNotIn('REWIRE', self.advice(setup(ohms=(4, 8))))

    def test_suitable_amplifier_solves_it(self):
        for count in (3, 5, 7):
            value = setup(ohms=(8,) * count)
            most = self.advice(value)['LOWER_OHM_AMP']['max_amp_min_stable_ohm']
            self.assertEqual(self.flags({**value, 'amp_min_stable_ohm': most}), [])

    def test_single_speaker_needs_another_amplifier(self):
        self.assertEqual(list(self.advice(setup('single', (2,)))), ['LOWER_OHM_AMP'])

    def test_dedicated_channels_say_when_a_speaker_alone_is_too_low(self):
        self.assertIn('stable at a lower load', self.advice(setup(ohms=(2, 2)))['DEDICATED_CHANNELS']['message'])

    def test_clean_setup_has_none(self):
        self.assertEqual(self.advice(setup()), {})


class Refusals(Case):
    def test_override(self):
        self.refused(setup(allow_below_min_impedance=True), 'unsafe_override')
        self.refused(setup(allow_below_min_impedance=1), 'unsafe_override')
        self.assertEqual(self.flags(setup(allow_below_min_impedance=False)), [])

    def test_impedances(self):
        for bad in (0, -8, math.nan, math.inf, '8', True, None, 10 ** 400):
            self.refused(setup(ohms=(8, bad)))
        for bad in (0, -1, math.nan, '4', True):
            self.refused(setup(speakers=[{'z_nominal_ohm': 8, 'z_min_ohm': bad}] * 2))

    def test_minimum_above_nominal(self):
        self.refused(setup('single', speakers=[{'z_nominal_ohm': 8, 'z_min_ohm': 8.01}]), 'z_min_above_nominal')

    def test_amplifier(self):
        for field in ('amp_min_stable_ohm', 'amp_rated_watts'):
            for bad in (0, -4, math.nan, math.inf, '4', None, False):
                self.refused(setup(**{field: bad}))

    def test_drive_above_rated(self):
        self.refused(setup(drive_watts=100.1), 'out_of_range')

    def test_unbalanced_branches(self):
        for count in (1, 2, 3, 5, 7, 9):
            self.refused(setup('series_parallel', (8,) * count), 'unbalanced_branches')
        for fields in ({'series_count': 4}, {'parallel_count': 4}, {'series_count': 2, 'parallel_count': 2}):
            self.refused(setup('series_parallel', (8,) * 6, **fields), 'unbalanced_branches')

    def test_branch_counts(self):
        for bad in (0, 1, -2, 2.0, '2', True):
            self.refused(setup('series_parallel', (8,) * 4, series_count=bad), 'invalid_count')
        self.refused(setup(series_count=2), 'conflict')

    def test_topology(self):
        for bad in ('ring', '', 7, ['parallel']):
            self.refused(setup(bad), 'unknown_topology')
        self.refused(setup(None), 'missing_field')

    def test_speaker_counts(self):
        for topology in wiring.TOPOLOGIES:
            self.refused(setup(topology, ()), 'empty')
        self.refused(setup('single'), 'invalid_count')
        self.refused(setup('parallel', (8,)), 'invalid_count')
        self.refused(setup(ohms=(8,) * 65), 'invalid_count')

    def test_boosts(self):
        self.refused(setup(trim_db=0.01), 'boost')
        for kind in wiring.EQ_TYPES:
            self.refused(setup(eq=[{'type': kind, 'freq_hz': 100, 'gain_db': 0.1, 'q': 0.7}]), 'boost')

    def test_shelf_q(self):
        for kind in ('Lowshelf', 'Highshelf'):
            band = {'type': kind, 'freq_hz': 100, 'gain_db': -3}
            self.refused(setup(eq=[{**band, 'q': 0.7072}]), 'shelf_q')
            self.assertEqual(self.flags(setup(eq=[{**band, 'q': 0.7071}])), [])

    def test_limiter(self):
        for bad in (-12.01, -0.09, 0, 3):
            self.refused(setup(limiter_dbfs=bad), 'limiter_range')
        for good in (-12.0, -0.1):
            self.assertEqual(wiring.analyze(setup(limiter_dbfs=good))['protection']['limiter_dbfs'], good)

    def test_unknown_fields_and_types(self):
        self.refused(setup(volume=1), 'unknown_field')
        self.refused(setup(speakers=[{'z_nominal_ohm': 8, 'ohm': 8}] * 2), 'unknown_field')
        self.refused(setup(eq=[{'type': 'Highpass', 'freq_hz': 100, 'gain_db': -1}]), 'unknown_eq_type')
        for bad in (None, [], 'parallel', 1):
            self.refused(bad, 'invalid_type')

    def test_label_cannot_add_a_yaml_line(self):
        self.refused(setup(label='x\nfilters: {}'), 'invalid_text')


class Dsp(Case):
    def test_safe_presets_lint_clean(self):
        for name in SAFE:
            with self.subTest(name):
                config = parse_yaml(wiring.emit_yaml(wiring.get_preset(name)))
                self.assertEqual(config, wiring.analyze(wiring.get_preset(name))['camilladsp'])
                found = lint_dsp_config(config)
                self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))

    def test_every_output_count_has_the_limiter_last(self):
        for count in range(1, 9):
            report = wiring.analyze(setup(output_channels=count, eq=[
                {'type': 'Lowshelf', 'freq_hz': 100, 'gain_db': -3}]))
            steps = [step for step in report['camilladsp']['pipeline'] if step['type'] == 'Filter']
            self.assertEqual([step['channels'] for step in steps], [[index] for index in range(count)])
            for step in steps:
                self.assertEqual(step['names'], ['protection_trim', 'eq_1', 'output_limiter'])

    def test_protection_trim(self):
        self.assertEqual(wiring.analyze(setup())['protection']['trim_db'], 0.0)
        self.assertEqual(wiring.analyze(setup(ohms=(8,) * 4))['protection']['trim_db'], -6.03)   # 20 log10(2 / 4)
        self.assertEqual(wiring.protection_trim_db(setup(ohms=(8,) * 3)), -3.53)

    def test_trim_follows_the_dip(self):
        value = setup('single', speakers=[{'z_nominal_ohm': 8, 'z_min_ohm': 1.5}])
        self.assertEqual(wiring.protection_trim_db(value), -6.03)                                # 20 log10(1.5 / 3)

    def test_deeper_trim_wins(self):
        self.assertEqual(wiring.analyze(setup(ohms=(8,) * 4, trim_db=-2))['protection']['trim_db'], -6.03)
        self.assertEqual(wiring.analyze(setup(ohms=(8,) * 4, trim_db=-9))['protection']['trim_db'], -9.0)

    def test_nothing_is_boosted(self):
        for name in SAFE:
            for item in wiring.analyze(wiring.get_preset(name))['camilladsp']['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)

    def test_overloaded_yaml_carries_a_warning(self):
        self.assertIn('# DO NOT CONNECT', wiring.emit_yaml(setup(ohms=(8,) * 4)))
        self.assertNotIn('DO NOT CONNECT', wiring.emit_yaml(setup()))

    def test_placeholder_devices(self):
        text = wiring.emit_yaml(setup())
        self.assertEqual(re.findall(r'hw:\w+', text), ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])


class Presets(Case):
    def test_names(self):
        self.assertEqual([row['name'] for row in wiring.list_presets()], [*SAFE, *UNSAFE])

    def test_results(self):
        for name, (nominal, lowest, verdict, flags) in SAFE.items():
            with self.subTest(name):
                report = wiring.analyze(wiring.get_preset(name))
                self.assertEqual((report['z_nominal_eff_ohm'], report['z_min_eff_ohm'], report['verdict'],
                                  report['flags']), (nominal, lowest, verdict, flags))

    def test_patio_headroom(self):
        report = wiring.analyze(wiring.get_preset('patio_70v_6_speakers_headroom_safe'))
        self.assertAlmostEqual(report['line_70v']['headroom_pct'], 100 / 3, 5)

    def test_unsafe_ones_are_refused(self):
        for name, code in UNSAFE.items():
            self.refused(wiring.get_preset(name), code)

    def test_copies_and_determinism(self):
        wiring.get_preset('two_8ohm_parallel_on_4ohm_amp_safe')['speakers'].clear()
        value = wiring.get_preset('two_8ohm_parallel_on_4ohm_amp_safe')
        before = json.dumps(value)
        self.assertEqual(wiring.analyze(value), wiring.analyze(value))
        self.assertEqual(json.dumps(value), before)

    def test_unknown(self):
        for name in ('nope', None, []):
            self.refused(name, 'unknown_preset', wiring.get_preset)


class CommandLine(Case):
    def run_input(self, text, *args):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'setup.json')
            path.write_text(text, encoding='utf-8')
            return cli('--input', str(path), *args)

    def test_presets_exit_zero_with_json(self):
        keys = {'verdict', 'topology', 'z_nominal_eff_ohm', 'z_min_eff_ohm', 'speakers', 'flags', 'recommendations',
                'protection', 'camilladsp', 'lint', 'applied'}
        for name, (nominal, _, _, flags) in SAFE.items():
            with self.subTest(name):
                result = cli('--preset', name, '--json')
                self.assertEqual((result.returncode, result.stderr), (0, ''))
                report = json.loads(result.stdout)
                self.assertLessEqual(keys, set(report))
                self.assertEqual((report['z_nominal_eff_ohm'], report['flags']), (nominal, flags))
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_unsafe_presets_exit_2(self):
        for name, code in UNSAFE.items():
            for option in ((), ('--emit-yaml',)):
                result = cli('--preset', name, *option)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn('error:', result.stderr)
            self.assertEqual(json.loads(cli('--preset', name, '--json').stdout)['error']['code'], code)

    def test_unsafe_inputs_exit_2(self):
        band = {'type': 'Lowshelf', 'freq_hz': 100, 'gain_db': -1, 'q': 1}
        for value in (setup(ohms=(0, 8)), setup(amp_rated_watts=0), setup('series_parallel', (8,) * 5),
                      line((0,)), line((101,)), setup(trim_db=1), setup(eq=[band]), setup(limiter_dbfs=0),
                      setup('ring'), setup(ohms=()), setup(ohms=(8, math.nan)), []):
            result = self.run_input(json.dumps(value))
            self.assertEqual((result.returncode, result.stdout), (2, ''), value)
            self.assertNotIn('Traceback', result.stderr)

    def test_input(self):
        result = self.run_input(json.dumps(setup('series')), '--json')
        self.assertEqual((result.returncode, json.loads(result.stdout)['z_nominal_eff_ohm']), (0, 16.0))

    def test_unreadable_input(self):
        self.assertEqual(self.run_input('{').returncode, 2)
        self.assertEqual(cli('--input', 'no/such/file.json').returncode, 2)

    def test_usage_errors_exit_2(self):
        for args in ((), ('--preset', 'nope'), ('--preset', 'nope', '--list-presets'), ('--list-presets', '--emit-yaml')):
            self.assertEqual(cli(*args).returncode, 2, args)

    def test_emit_yaml(self):
        for name in SAFE:
            result = cli('--preset', name, '--emit-yaml')
            self.assertEqual((result.returncode, result.stdout), (0, wiring.emit_yaml(wiring.get_preset(name))))

    def test_list_presets(self):
        result = cli('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(re.findall(r'^\S+', result.stdout, re.M), [*SAFE, *UNSAFE])
        self.assertEqual(json.loads(cli('--list-presets', '--json').stdout)['presets'], wiring.list_presets())


class Repository(Case):
    def test_registered_last(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and node.targets[0].id == 'TESTS')
        self.assertEqual((tests[-1], tests.count(f'{NAME}.py')), (f'{NAME}.py', 1))
        first = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[first + 1:first + 3], ('thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_imports_nothing_that_could_act(self):
        found = set()
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {item.name for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add('.' * node.level + node.module)
        self.assertEqual(found, {'argparse', 'copy', 'json', 'math', 'sys', '.dsp_linter', '.multisub_optimizer_engine'})

    def test_page_examples_are_verbatim(self):
        page = PAGE.read_text(encoding='utf-8')
        examples = re.findall(r'```console\n\$ python3 -m garage_audio\.\w+ ([^\n]*)\n(.*?)```', page, re.S)
        self.assertGreaterEqual(len(examples), 4)
        for command, output in examples:
            with self.subTest(command):
                result = cli(*shlex.split(command))
                self.assertEqual(result.stdout + result.stderr, output)

    def test_page_input_example(self):
        value = json.loads(re.search(r'```json\n(.*?)```', PAGE.read_text(encoding='utf-8'), re.S)[1])
        report = wiring.analyze(value)
        self.assertEqual((report['z_nominal_eff_ohm'], report['z_min_eff_ohm'], report['verdict']), (8.0, 4.6, 'PASS'))

    def test_page_names_every_flag_and_preset(self):
        page = PAGE.read_text(encoding='utf-8')
        for word in (*SAFE, *UNSAFE, wiring.BELOW_MIN, wiring.MIXED_SERIES, wiring.IMBALANCE, wiring.TAP_OVERLOAD):
            self.assertIn(word, page)
        self.assertNotIn('/discussions', page)


if __name__ == '__main__':
    unittest.main()
