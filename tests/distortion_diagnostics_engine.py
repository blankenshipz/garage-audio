"""The distortion diagnostics engine: physics, classification, safety bounds, comparison, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Expected values are worked
out here again or are known by hand, such as -40 dBc = 1 %. Run it with
PYTHONPATH=. python3 -B tests/distortion_diagnostics_engine.py.

``cases`` makes one test method of each row of a table, so that every boundary is reported on its own.
"""
import ast
import contextlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import distortion_diagnostics_engine as dd

MODULE = ROOT / 'garage_audio/distortion_diagnostics_engine.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '1', 'list': [1],
               'object': {}, 'huge_int': 10 ** 400}
STATUS = {'healthy_garage_2_1_clean': 'PASS', 'sub_xmax_odd_harmonic_warn': 'WARN', 'voice_coil_rub_buzz_fail': 'FAIL',
          'garage_door_rattle_62hz_warn': 'WARN', 'tweeter_stress_distortion_fail': 'FAIL',
          'amp_clipping_imd_fail': 'FAIL', 'unsafe_sweep_level_fail': 'FAIL', 'positive_gain_fail': 'FAIL',
          'asymmetrical_suspension_offset_warn': 'WARN', 'biamp_tweeter_hpf_missing_fail': 'FAIL'}
CODE = {'sub_xmax_odd_harmonic_warn': 'SYMMETRICAL_CLIPPING_OR_XMAX',
        'voice_coil_rub_buzz_fail': 'RUB_BUZZ_MECHANICAL_FAULT',
        'garage_door_rattle_62hz_warn': 'ENCLOSURE_OR_GARAGE_RATTLE',
        'tweeter_stress_distortion_fail': 'TWEETER_THERMAL_STRESS_FAIL', 'amp_clipping_imd_fail': 'IMD_CLIPPING_FAIL',
        'unsafe_sweep_level_fail': 'UNSAFE_SWEEP_LEVEL', 'positive_gain_fail': 'POSITIVE_EQ_GAIN',
        'asymmetrical_suspension_offset_warn': 'ASYMMETRICAL_BL_OR_SUSPENSION_OFFSET',
        'biamp_tweeter_hpf_missing_fail': 'TWEETER_HPF_MISSING'}
HEALTHY, FAULTY = 'healthy_garage_2_1_clean', 'voice_coil_rub_buzz_fail'
EXIT = {'PASS': 0, 'WARN': 0, 'FAIL': 1}
LIMIT_ROWS = {f'{metric}_{band}': (metric, band, *limits)
              for metric, bands in dd.LIMITS.items() for band, limits in bands.items()}
BAND_HZ = {'subwoofer': 50.0, 'midwoofer': 500.0, 'tweeter': 5000.0}


def cases(rows):
    """Mark a method so that ``expand`` makes one test of each row, {label: argument or tuple of arguments}."""
    def mark(function):
        function.rows = rows
        return function
    return mark


def expand(cls):
    """Replace the marked methods of a class by one test method for each row."""
    for name, function in list(vars(cls).items()):
        rows = getattr(function, 'rows', None)
        if rows is None:
            continue
        delattr(cls, name)
        for label, row in rows.items():
            row = row if type(row) is tuple else (row,)

            def test(self, function=function, row=row):
                function(self, *row)

            full = f"{name}__{re.sub(r'[^0-9a-zA-Z]+', '_', str(label))}"
            if hasattr(cls, full):
                raise ValueError(f'{full} is there twice')
            test.__name__, test.__doc__ = full, function.__doc__
            setattr(cls, full, test)
    return cls


def point(freq=500.0, spl=90.0, unit='percent', **harmonics):
    """A point with 0.1 % of H2 and H3 unless stated."""
    return {'freq_hz': freq, 'spl_db': spl, 'unit': unit, 'harmonics': {'H2': 0.1, 'H3': 0.1, **harmonics}}


def sweep(*points, **fields):
    return {'sweep_level_dbfs': -18.0, 'points': list(points) or [point()], **fields}


def diagnosed(*points, **fields):
    return dd.diagnose(sweep(*points, **fields))


def codes(report, *severities):
    return {item['code'] for item in report['findings'] if item['severity'] in (severities or ('WARN', 'FAIL'))}


def finding(report, code):
    return next(item for item in report['findings'] if item['code'] == code)


def bass(freqs, peaks, floor=0.1, **more):
    """Points with the given H7 in percent at some frequencies and a low one at the others."""
    return [point(freq, H7=peaks.get(freq, floor), H8=peaks.get(freq, floor), **more) for freq in freqs]


class Case(unittest.TestCase):
    def refused(self, call, *args, text=None, code=None):
        with self.assertRaises(dd.DistortionDiagnosticsError) as caught:
            call(*args)
        if text is not None:
            self.assertIn(text, caught.exception.message)
        if code is not None:
            self.assertEqual(caught.exception.code, code)
        return caught.exception

    def close(self, value, expected, places=6):
        self.assertAlmostEqual(value, expected, places=places)


# ---- physics -------------------------------------------------------------------------------------
@expand
class ConversionTests(Case):
    PAIRS = {'0_dbc': (0, 100.0), '-20_dbc': (-20, 10.0), '-40_dbc': (-40, 1.0), '-60_dbc': (-60, 0.1),
             '-80_dbc': (-80, 0.01), '-100_dbc': (-100, 0.001), 'plus_20_dbc': (20, 1000.0),
             '-6.02_dbc': (20 * math.log10(0.5), 50.0), '-30_dbc': (-30, 3.1622776601683795)}

    @cases(PAIRS)
    def test_dbc_to_percent(self, dbc, percent):
        self.close(dd.dbc_to_percent(dbc), percent)

    @cases(PAIRS)
    def test_percent_to_dbc(self, dbc, percent):
        self.close(dd.percent_to_dbc(percent), dbc)

    @cases({str(value): value for value in (-200, -123.4, -55.5, -1, 7.5)})
    def test_there_and_back(self, dbc):
        self.close(dd.percent_to_dbc(dd.dbc_to_percent(dbc)), dbc)

    def test_no_distortion_has_no_level(self):
        self.assertIsNone(dd.percent_to_dbc(0))

    def test_negative_percent(self):
        self.refused(dd.percent_to_dbc, -0.001, text='percent: must not be negative')

    @cases(NOT_NUMBERS)
    def test_dbc_that_is_no_number(self, value):
        self.refused(dd.dbc_to_percent, value, text='dbc: ')

    @cases(NOT_NUMBERS)
    def test_percent_that_is_no_number(self, value):
        self.refused(dd.percent_to_dbc, value, text='percent: ')

    @cases({'below': -200.001, 'above': 20.001})
    def test_dbc_outside_of_its_range(self, value):
        self.refused(dd.dbc_to_percent, value)

    @cases({'three_four': ([3, 4], 5), 'one': ([2.5], 2.5), 'zeros': ([0, 0], 0), 'four_equal': ([1] * 4, 2)})
    def test_rss(self, values, expected):
        self.close(dd.rss(values), expected)

    @cases(NOT_NUMBERS)
    def test_rss_of_what_is_no_number(self, value):
        self.refused(dd.rss, [1.0, value], text='values: ')

    def test_the_smallest_float_has_a_level(self):
        """Divided by 100 it would be 0, which has no logarithm."""
        self.close(dd.percent_to_dbc(5e-324), 20 * (math.log10(5e-324) - 2))


@expand
class BandTests(Case):
    @cases({'20': (20, 'subwoofer'), '99.999': (99.999, 'subwoofer'), '100': (100, 'midwoofer'),
            '1999.999': (1999.999, 'midwoofer'), '2000': (2000, 'tweeter'), '20000': (20000, 'tweeter')})
    def test_band_of(self, freq, band):
        self.assertEqual(dd.band_of(freq), band)

    @cases({'below': 19.999, 'above': 20000.001, 'zero': 0, 'negative': -50})
    def test_outside_of_the_audio_range(self, freq):
        self.refused(dd.band_of, freq, text='freq_hz: ')


@expand
class PointMetricTests(Case):
    """3, 4 and 12 are the sides of a box with the diagonal 13, so the sums can be checked by hand."""

    def metrics(self, **harmonics):
        return diagnosed(point(**harmonics))['points'][0]

    @cases({'h2_only': ({'H2': 2, 'H3': 0}, 2), 'h2_h3': ({'H2': 3, 'H3': 4}, 5),
            'three': ({'H2': 3, 'H3': 4, 'H4': 12}, 13), 'h9_counts': ({'H2': 0, 'H3': 3, 'H9': 4}, 5),
            'all_equal': ({f'H{order}': 1 for order in range(2, 10)}, math.sqrt(8)), 'none': ({'H2': 0, 'H3': 0}, 0)})
    def test_thd(self, harmonics, expected):
        self.close(self.metrics(**harmonics)['thd_percent'], expected)

    @cases({'1_percent': (1, -40), '10_percent': (10, -20), '100_percent': (100, 0)})
    def test_thd_in_db(self, h2, expected):
        self.close(self.metrics(H2=h2, H3=0)['thd_db'], expected)

    def test_no_thd_has_no_level(self):
        self.assertIsNone(self.metrics(H2=0, H3=0)['thd_db'])

    @cases({f'H{order}': order for order in range(2, 10)})
    def test_each_harmonic_counts_only_where_it_belongs(self, order):
        found = self.metrics(**{'H2': 0, 'H3': 0, f'H{order}': 5})
        self.close(found['thd_percent'], 5)
        self.close(found['even_rms_percent'], 5 if order % 2 == 0 else 0)
        self.close(found['odd_rms_percent'], 5 if order % 2 else 0)
        self.close(found['h3_h5_percent'], 5 if order in (3, 5) else 0)
        if order >= 4:
            self.close(found['rub_buzz_percent'], 5)
            self.close(found['rub_buzz_dbc'], 20 * math.log10(0.05))
        else:
            self.assertIsNone(found['rub_buzz_percent'])

    def test_even_rms(self):
        self.close(self.metrics(H2=3, H4=4, H6=12, H3=9, H5=9)['even_rms_percent'], 13)

    def test_odd_rms(self):
        self.close(self.metrics(H3=3, H5=4, H7=12, H2=9, H4=9)['odd_rms_percent'], 13)

    def test_h3_h5_leaves_out_h7(self):
        self.close(self.metrics(H3=3, H5=4, H7=12)['h3_h5_percent'], 5)

    def test_rub_buzz_leaves_out_h2_and_h3(self):
        self.close(self.metrics(H2=50, H3=50, H4=3, H9=4)['rub_buzz_percent'], 5)

    def test_ratios(self):
        found = self.metrics(H2=6, H3=2, H4=0, H5=0)
        self.close(found['h2_h3_ratio'], 3)
        self.close(found['even_odd_ratio'], 3)

    def test_ratios_without_odd_harmonics(self):
        found = self.metrics(H2=6, H3=0)
        self.assertIsNone(found['h2_h3_ratio'])
        self.assertIsNone(found['even_odd_ratio'])

    def test_unmeasured_harmonics_are_none_and_not_zero(self):
        found = self.metrics(H4=0)
        self.assertEqual(found['harmonics_percent']['H4'], 0)
        for order in range(5, 10):
            self.assertIsNone(found['harmonics_percent'][f'H{order}'])
            self.assertIsNone(found['harmonics_dbc'][f'H{order}'])
        self.assertIsNone(found['h5_percent'])

    @cases({'tiny_h2': (5e-324, 0), 'tiny_h3': (1, 5e-324), 'both': (5e-324, 5e-324), 'largest': (1000, 1000)})
    def test_extreme_values_give_strict_json(self, h2, h3):
        json.dumps(diagnosed(point(H2=h2, H3=h3)), allow_nan=False)

    def test_a_ratio_without_a_finite_value(self):
        self.assertIsNone(self.metrics(H2=1, H3=5e-324)['h2_h3_ratio'])

    def test_a_square_wave(self):
        """A square wave has 1/n of every odd harmonic; its THD up to H9 is 42.88 %."""
        found = self.metrics(H2=0, **{f'H{n}': 100 / n for n in (3, 5, 7, 9)})
        self.close(found['thd_percent'], 100 * math.sqrt(1 / 9 + 1 / 25 + 1 / 49 + 1 / 81), 5)


@expand
class UnitTests(Case):
    SAME = {'dBc': -40, 'dbc': -40, 'percent': 1, '%': 1}

    def h2(self, data):
        return dd.diagnose(data)['points'][0]['harmonics_percent']['H2']

    @cases({unit: (unit, value) for unit, value in SAME.items()})
    def test_unit_of_the_measurement(self, unit, value):
        self.close(self.h2({'unit': unit, 'sweep_level_dbfs': -18, 'points': [
            {'freq_hz': 500, 'spl_db': 90, 'harmonics': {'H2': value, 'H3': value}}]}), 1)

    @cases({unit: (unit, value) for unit, value in SAME.items()})
    def test_unit_of_the_point(self, unit, value):
        self.close(self.h2(sweep(point(unit=unit, H2=value, H3=value))), 1)

    @cases({unit: (unit, value) for unit, value in SAME.items()})
    def test_unit_of_the_harmonic(self, unit, value):
        self.close(self.h2(sweep(point(H2={'value': value, 'unit': unit}))), 1)

    def test_the_closest_unit_counts(self):
        data = sweep(point(unit='dBc', H2=-40, H3={'value': 2, 'unit': 'percent'}), unit='percent')
        found = dd.diagnose(data)['points'][0]
        self.close(found['h2_percent'], 1)
        self.close(found['h3_percent'], 2)

    def test_an_object_without_unit_takes_that_of_the_point(self):
        self.close(self.h2(sweep(point(unit='dBc', H2={'value': -40}, H3=-40))), 1)

    def test_the_unit_is_never_guessed(self):
        self.refused(dd.diagnose, sweep({'freq_hz': 500, 'spl_db': 90, 'harmonics': {'H2': -40, 'H3': -40}}),
                     text='has no unit')

    @cases({'db': 'dB', 'empty': '', 'number': 1, 'list': ['dBc'], 'bool': True, 'upper': 'PERCENT'})
    def test_unknown_unit(self, unit):
        self.refused(dd.diagnose, sweep(point(unit=unit)), text='must be dBc or percent')

    def test_both_units_give_the_same_report(self):
        percent = diagnosed(point(H2=1.0, H3=0.1))
        dbc = diagnosed(point(unit='dBc', H2=-40.0, H3=-60.0))
        self.assertEqual(percent, dbc)


@expand
class CleanSplTests(Case):
    def test_pure_h2_grows_by_1_db_per_db(self):
        spl, by = dd.clean_spl(90, {2: 1.0}, 2.0)
        self.close(spl, 90 + 20 * math.log10(2))
        self.assertEqual(by, 'thd')

    def test_pure_h3_grows_by_2_db_per_db(self):
        self.close(dd.clean_spl(90, {3: 1.0}, 4.0)[0], 90 + 20 * math.log10(4) / 2)

    @cases({f'H{order}': order for order in range(4, 10)})
    def test_higher_orders_grow_faster(self, order):
        self.close(dd.clean_spl(90, {order: 1.0}, 5.0)[0], 90 + 20 * math.log10(5) / (order - 1))

    @cases({f'H{order}': order for order in range(2, 10)})
    def test_only_1_db_per_db_is_credited_downwards(self, order):
        self.close(dd.clean_spl(90, {order: 10.0}, 5.0)[0], 90 - 20 * math.log10(2))

    def test_at_the_limit(self):
        self.close(dd.clean_spl(90, {2: 3.0}, 3.0)[0], 90)

    def test_the_extrapolation_is_capped(self):
        self.assertEqual(dd.clean_spl(90, {2: 0.01}, 3.0), (102.0, 'extrapolation'))

    def test_without_distortion(self):
        self.assertEqual(dd.clean_spl(80, {2: 0.0, 3: 0.0}, 3.0), (92.0, 'extrapolation'))

    def test_mixed_orders_reach_the_limit_exactly(self):
        spl, _ = dd.clean_spl(90, {2: 0.6, 3: 0.4}, 3.0)
        gain = spl - 90
        self.close(math.hypot(0.6 * 10 ** (gain / 20), 0.4 * 10 ** (gain / 10)), 3.0)

    def test_more_distortion_never_gives_more_clean_spl(self):
        levels = [dd.clean_spl(90, {2: value, 3: value / 2}, 3.0)[0] for value in (0.1, 0.5, 1, 2, 3, 5, 20)]
        self.assertEqual(levels, sorted(levels, reverse=True))

    @cases({'zero': 0, 'negative': -1, 'nan': NAN, 'bool': True})
    def test_invalid_limit(self, limit):
        self.refused(dd.clean_spl, 90, {2: 1.0}, limit, text='limit_percent: ')

    @cases({**NOT_NUMBERS, 'negative': -1})
    def test_invalid_harmonic(self, value):
        self.refused(dd.clean_spl, 90, {2: value}, 3.0, text='harmonics.H2: ')

    @cases({'h1': {1: 1.0}, 'h10': {10: 1.0}, 'bool': {True: 1.0}, 'text': {'H2': 1.0}, 'list': [1.0]})
    def test_invalid_harmonics(self, harmonics):
        self.refused(dd.clean_spl, 90, harmonics, 3.0, text='harmonics: ')

    def test_a_tiny_limit(self):
        self.assertTrue(math.isfinite(dd.clean_spl(90, {2: 1000.0}, 5e-324)[0]))


@expand
class HeadroomTests(Case):
    def test_the_worst_point_counts(self):
        band = diagnosed(point(200, 90, H2=1.5, H3=0), point(500, 95, H2=1.5, H3=0))['bands']['midwoofer']
        self.close(band['max_clean_spl_db'], 90 + 20 * math.log10(2), 5)
        self.assertEqual(band['clean_spl_freq_hz'], 200)

    def test_margin(self):
        band = diagnosed(point(H2=3, H3=0), target_spl_db=85)['bands']['midwoofer']
        self.close(band['headroom_margin_db'], 5)

    def test_one_target_for_all_bands(self):
        report = diagnosed(point(50), point(500), point(5000), target_spl_db=85)
        self.assertEqual([band['target_spl_db'] for band in report['bands'].values()], [85] * 3)

    def test_one_target_for_each_band(self):
        targets = {'subwoofer': 95, 'midwoofer': 90, 'tweeter': 85}
        report = diagnosed(target_spl_db=targets)
        self.assertEqual({name: band['target_spl_db'] for name, band in report['bands'].items()}, targets)

    def test_without_target_there_is_no_margin(self):
        report = diagnosed()
        self.assertIsNone(report['bands']['midwoofer']['headroom_margin_db'])
        self.assertTrue(any('midwoofer: headroom' in note for note in report['not_judged']))

    # THD is exactly at the limit of 3 %, so the clean SPL is the measured 90 dB.
    @cases({'reached': (90, None), 'just_missed': (90.01, 'WARN'), 'missed_by_6': (96, 'WARN'),
            'missed_by_more': (96.01, 'FAIL')})
    def test_severity(self, target, severity):
        report = diagnosed(point(H2=3, H3=0), target_spl_db=target)
        found = [item['severity'] for item in report['findings'] if item['code'] == 'CLEAN_HEADROOM_LOW']
        self.assertEqual(found, [severity] if severity else [])

    def test_a_quiet_sweep_proves_no_failure(self):
        report = diagnosed(point(spl=60, H2=0, H3=0), target_spl_db=100)
        self.assertEqual(report['status'], 'WARN')
        self.assertIn('too quiet', finding(report, 'CLEAN_HEADROOM_LOW')['message'])

    def test_a_quiet_point_does_not_hide_a_proven_failure(self):
        """300 Hz is only known to reach 72 dB, but 500 Hz is known to end at 78.98 dB."""
        report = diagnosed(point(300, 60, H2=0, H3=0), point(500, 85, H2=6, H3=0), target_spl_db=100)
        found = finding(report, 'CLEAN_HEADROOM_LOW')
        self.assertEqual((found['severity'], found['freq_hz'], report['status']), ('FAIL', 500, 'FAIL'))
        self.close(found['value'], 85 - 20 * math.log10(2) - 100, 5)
        self.assertNotIn('too quiet', found['message'])

    def test_a_quiet_point_beside_a_small_miss_only_warns(self):
        report = diagnosed(point(300, 60, H2=0, H3=0), point(500, 90, H2=3, H3=0), target_spl_db=95)
        self.assertEqual(finding(report, 'CLEAN_HEADROOM_LOW')['severity'], 'WARN')

    def test_band_aggregates(self):
        band = diagnosed(point(200, H4=0.3), point(300, H4=0.4), point(400, H2=2, H4=0))['bands']['midwoofer']
        self.assertEqual((band['points'], band['worst_freq_hz'], band['peak_rub_buzz_freq_hz']), (3, 400, 300))
        self.close(band['peak_rub_buzz_percent'], 0.4)
        self.close(band['rms_rub_buzz_percent'], 0.5 / math.sqrt(3))
        self.close(band['peak_thd_percent'], math.hypot(2, 0.1))

    def test_a_band_without_points(self):
        report = diagnosed(point(500))
        band = report['bands']['tweeter']
        self.assertEqual(band['points'], 0)
        self.assertIsNone(band['peak_thd_percent'])
        self.assertIsNone(band['max_clean_spl_db'])
        self.assertIn('tweeter: no point was measured', report['not_judged'])


# ---- intermodulation -----------------------------------------------------------------------------
METHODS = {'smpte': 'smpte', 'ccif': 'ccif'}


@expand
class ImdTests(Case):
    @cases(METHODS)
    def test_percent(self, method):
        report = diagnosed(imd={f'{method}_percent': 0.5})
        self.assertEqual(report['imd'][method], {'percent': 0.5, 'dbc': round(20 * math.log10(0.005), 6)})

    @cases(METHODS)
    def test_one_sideband(self, method):
        self.close(diagnosed(imd={f'{method}_sidebands_dbc': [-40]})['imd'][method]['percent'], 1)

    @cases(METHODS)
    def test_sidebands_add_up_by_power(self, method):
        self.close(diagnosed(imd={f'{method}_sidebands_dbc': [-46] * 4})['imd'][method]['percent'],
                   2 * 100 * 10 ** (-46 / 20))

    @cases({f'{method}_{label}': (method, value, severity) for method in dd.IMD_LIMITS for label, value, severity in (
        ('clean', 0.2, None), ('at_warn', 1.0, None), ('above_warn', 1.001, 'WARN'), ('at_fail', 3.0, 'WARN'),
        ('above_fail', 3.001, 'FAIL'))})
    def test_severity(self, method, value, severity):
        report = diagnosed(imd={f'{method}_percent': value})
        self.assertEqual(codes(report), {f'IMD_CLIPPING_{severity}'} if severity else set())
        self.assertEqual(report['status'], severity or 'PASS')

    def test_the_text_never_shows_the_limit_as_exceeded_by_itself(self):
        found = finding(diagnosed(imd={'smpte_percent': 1.001}), 'IMD_CLIPPING_WARN')
        self.assertIn('1.001 %, above the limit of 1 %', found['message'])

    @cases(METHODS)
    def test_both_forms_are_refused(self, method):
        self.refused(dd.diagnose, sweep(imd={f'{method}_percent': 1, f'{method}_sidebands_dbc': [-40]}),
                     text='not both')

    @cases(METHODS)
    def test_no_sidebands(self, method):
        self.refused(dd.diagnose, sweep(imd={f'{method}_sidebands_dbc': []}), text='sidebands_dbc: must be a list')

    def test_too_many_sidebands(self):
        diagnosed(imd={'smpte_sidebands_dbc': [-90] * dd.MAX_SIDEBANDS})
        self.refused(dd.diagnose, sweep(imd={'smpte_sidebands_dbc': [-90] * (dd.MAX_SIDEBANDS + 1)}))

    @cases(NOT_NUMBERS)
    def test_percent_that_is_no_number(self, value):
        self.refused(dd.diagnose, sweep(imd={'smpte_percent': value}), text='imd.smpte_percent')

    @cases(NOT_NUMBERS)
    def test_sideband_that_is_no_number(self, value):
        self.refused(dd.diagnose, sweep(imd={'ccif_sidebands_dbc': [-40, value]}), text='imd.ccif_sidebands_dbc[1]')

    def test_negative_percent(self):
        self.refused(dd.diagnose, sweep(imd={'smpte_percent': -0.1}))

    def test_what_is_not_given_is_not_judged(self):
        report = diagnosed(imd={'smpte_percent': 0.1})
        self.assertIsNone(report['imd']['ccif']['percent'])
        self.assertIn('ccif: intermodulation is not given', report['not_judged'])
        self.assertNotIn('smpte: intermodulation is not given', report['not_judged'])

    def test_unknown_method(self):
        self.refused(dd.diagnose, sweep(imd={'din_percent': 1}), code='unknown_field')


# ---- classification ------------------------------------------------------------------------------
def only(metric, value):
    """Harmonics that have this value of one metric, with the pattern that its classifier needs."""
    return {'thd_percent': {'H2': value / math.sqrt(2), 'H3': value / math.sqrt(2)},
            'rub_buzz_percent': {'H2': 0, 'H3': 0, 'H8': value},
            'h2_percent': {'H2': value, 'H3': 0}, 'h3_h5_percent': {'H2': 0, 'H3': value}}[metric]


METRIC_CODE = {'rub_buzz_percent': 'RUB_BUZZ_MECHANICAL_FAULT', 'h2_percent': 'ASYMMETRICAL_BL_OR_SUSPENSION_OFFSET',
               'h3_h5_percent': 'SYMMETRICAL_CLIPPING_OR_XMAX'}


@expand
class LimitTests(Case):
    """Every limit of every band: at it is still on the better side, just above it is not."""

    def severity(self, metric, band, value):
        report = diagnosed(point(BAND_HZ[band], **only(metric, value)))
        if metric == 'thd_percent':
            return report['status'], report
        found = [item['severity'] for item in report['findings'] if item['code'] == METRIC_CODE[metric]]
        return (found or ['PASS'])[0], report

    @cases(LIMIT_ROWS)
    def test_at_the_warn_limit(self, metric, band, warn, _):
        if metric == 'thd_percent':         # H2 and H3 of equal size: below the limits of the single harmonics
            self.close(diagnosed(point(BAND_HZ[band], **only(metric, warn)))['bands'][band]['peak_thd_percent'], warn)
        self.assertNotIn('THD_HIGH', codes(self.severity(metric, band, warn)[1]))
        if metric != 'thd_percent':
            self.assertEqual(self.severity(metric, band, warn)[0], 'PASS')

    @cases(LIMIT_ROWS)
    def test_just_above_the_warn_limit(self, metric, band, warn, _):
        self.assertEqual(self.severity(metric, band, warn * 1.0001)[0], 'WARN')

    @cases({name: row for name, row in LIMIT_ROWS.items() if row[0] != 'thd_percent'})
    def test_at_the_fail_limit(self, metric, band, _, fail):
        self.assertEqual(self.severity(metric, band, fail)[0], 'WARN')

    @cases(LIMIT_ROWS)
    def test_just_above_the_fail_limit(self, metric, band, _, fail):
        self.assertEqual(self.severity(metric, band, fail * 1.0001)[0], 'FAIL')

    @cases({name: row for name, row in LIMIT_ROWS.items() if row[0] != 'thd_percent'})
    def test_the_finding_is_complete(self, metric, band, warn, fail):
        found = finding(self.severity(metric, band, fail * 2)[1], METRIC_CODE[metric])
        self.assertEqual((found['band'], found['freq_hz'], found['threshold']), (band, BAND_HZ[band], fail))
        self.close(found['value'], fail * 2)
        self.assertTrue(found['root_cause'])
        self.assertGreaterEqual(len(found['remediation']), 3)


THIRDS = (31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 315.0, 400.0, 500.0)
RATTLE, RUB = 'ENCLOSURE_OR_GARAGE_RATTLE', 'RUB_BUZZ_MECHANICAL_FAULT'


@expand
class RattleTests(Case):
    @cases({str(freq): freq for freq in THIRDS if 40 <= freq <= 300})
    def test_a_sharp_peak_in_the_bass_is_a_rattle(self, freq):
        report = diagnosed(*bass(THIRDS, {freq: 1.2}))
        self.assertEqual(codes(report) & {RATTLE, RUB}, {RATTLE})
        self.assertEqual(finding(report, RATTLE)['freq_hz'], freq)

    @cases({'315': 315.0, '400': 400.0})
    def test_a_sharp_peak_above_the_bass_is_the_driver(self, freq):
        self.assertEqual(codes(diagnosed(*bass(THIRDS, {freq: 0.8}))), {RUB})

    @cases({'at_40': (40.0, RATTLE), 'below_40': (39.9, RUB), 'at_300': (300.0, RATTLE), 'above_300': (300.1, RUB)})
    def test_edges_of_the_range(self, freq, code):
        report = diagnosed(*bass((freq * 0.8, freq, freq * 1.25), {freq: 1.0}))
        self.assertEqual(codes(report) & {RATTLE, RUB}, {code})

    def test_a_wide_rise_is_the_driver(self):
        report = diagnosed(*bass(THIRDS, dict.fromkeys((100.0, 125.0, 160.0, 200.0), 1.0)))
        self.assertEqual(codes(report), {RUB})
        self.assertEqual(finding(report, RUB)['affected_hz'], [100, 125, 160, 200])

    def test_an_unmeasured_side_is_the_driver(self):
        """Without a neighbour on both sides nobody knows whether the peak is sharp."""
        self.assertEqual(codes(diagnosed(*bass((63.0, 80.0), {63.0: 1.2}))), {RUB})

    def test_neighbours_that_are_too_far_away(self):
        self.assertEqual(codes(diagnosed(*bass((40.0, 63.0, 100.0), {63.0: 1.2}))), {RUB})

    def test_neighbours_without_high_orders_prove_nothing(self):
        self.assertEqual(codes(diagnosed(point(50), point(63, H7=2), point(80))), {RUB})

    @cases({'half': (0.6, RATTLE), 'more_than_half': (0.65, RUB)})
    def test_the_neighbours_must_fall_to_half(self, shoulder, code):
        report = diagnosed(*bass((50.0, 63.0, 80.0), {50.0: shoulder, 63.0: 1.2, 80.0: shoulder}))
        self.assertEqual(codes(report), {code})

    def test_the_skirts_of_a_rattle_belong_to_it(self):
        """In a dense sweep the points beside the peak exceed the limit, too."""
        peaks = {56.0: 1.1, 58.0: 1.6, 60.0: 2.0, 62.0: 1.6, 64.0: 1.1}
        report = diagnosed(*bass((50.0, 52.0, 54.0, *peaks, 66.0, 68.0, 70.0), peaks))
        self.assertEqual(codes(report), {RATTLE})
        self.assertEqual(finding(report, RATTLE)['affected_hz'], list(peaks))

    def test_the_shoulder_of_a_driver_fault_is_no_rattle(self):
        """60 Hz is not sharp, so what lies on its wide upper side cannot be a second, sharp peak."""
        peaks = {60.0: 3, 70.0: 2, 75.0: 2, 79.0: 2, 84.0: 0.6}
        report = diagnosed(*bass((55.0, *peaks, 90.0), peaks, floor=0.3))
        self.assertEqual(codes(report), {RUB})
        self.assertEqual(finding(report, RUB)['affected_hz'], [60, 70, 75, 79])

    def test_two_rattles(self):
        report = diagnosed(*bass(THIRDS, {40.0: 1.2, 80.0: 1.4}))
        self.assertEqual(codes(report), {RATTLE})
        self.assertEqual(finding(report, RATTLE)['affected_hz'], [40, 80])
        self.assertEqual(finding(report, RATTLE)['freq_hz'], 80)

    def test_a_rattle_and_a_driver_fault(self):
        report = diagnosed(*bass((*THIRDS, 1000.0), {63.0: 1.2, 1000.0: 0.8}))
        self.assertEqual(codes(report), {RATTLE, RUB})

    def test_a_strong_rattle_fails(self):
        self.assertEqual(diagnosed(*bass(THIRDS, {63.0: 4.0}))['status'], 'FAIL')

    def test_remedies_name_the_garage(self):
        text = ' '.join(finding(diagnosed(*bass(THIRDS, {63.0: 1.2})), RATTLE)['remediation'])
        for word in ('door', 'drawers', 'screws'):
            self.assertIn(word, text)


@expand
class ClippingTests(Case):
    CODE = 'SYMMETRICAL_CLIPPING_OR_XMAX'

    def test_a_square_wave_is_no_rub_and_buzz(self):
        report = diagnosed(point(H2=0, H4=0, **{f'H{n}': 100 / n for n in (3, 5, 7, 9)}))
        self.assertEqual(codes(report), {self.CODE})
        self.assertEqual(report['status'], 'FAIL')

    def test_high_even_harmonics_are_no_clipping(self):
        report = diagnosed(point(H2=0.1, H3=4, H5=1, H6=1, H8=1))
        self.assertEqual(codes(report) & {RUB, self.CODE}, {RUB, self.CODE})

    def test_high_orders_above_h3_are_no_clipping_alone(self):
        self.assertIn(RUB, codes(diagnosed(point(H2=0.1, H3=2.5, H5=0.5, H7=3, H9=3))))

    def test_the_severity_of_the_tail_is_kept(self):
        """H3 only warns, but the high orders would fail: the verdict must not get better by the classification."""
        report = diagnosed(point(H2=0, H3=3, H5=1.2, H7=1))
        self.assertEqual(codes(report), {self.CODE})
        self.assertEqual(finding(report, self.CODE)['metric'], 'rub_buzz_percent')
        self.assertEqual(report['status'], 'FAIL')

    @cases({'dominant': (2.0, True), 'at_the_ratio': (2.4, True), 'just_below_the_ratio': (2.401, False)})
    def test_odd_must_dominate(self, h2, expected):
        self.assertEqual(self.CODE in codes(diagnosed(point(H2=h2, H3=3.6))), expected)

    def test_even_dominance_is_no_clipping(self):
        self.assertNotIn(self.CODE, codes(diagnosed(point(H2=5, H3=2.4))))

    @cases({'steep': (0.5, True), 'flat': (2.4, False)})
    def test_a_steep_rise_is_told(self, neighbour, steep):
        report = diagnosed(point(50, H2=0, H3=4), point(100, H2=0, H3=neighbour))
        self.assertEqual('rise steeply' in finding(report, self.CODE)['message'], steep)

    def test_a_rise_from_zero_is_steep(self):
        report = diagnosed(point(50, H2=0, H3=4), point(100, H2=0, H3=0))
        self.assertIn('rise steeply', finding(report, self.CODE)['message'])


@expand
class OffsetAndTweeterTests(Case):
    @cases({'at_the_ratio': (2.0, True), 'below': (2.01, False)})
    def test_h2_must_dominate(self, h3, expected):
        report = diagnosed(point(H2=4, H3=h3))
        self.assertEqual('ASYMMETRICAL_BL_OR_SUSPENSION_OFFSET' in codes(report), expected)

    def test_thd_without_a_pattern_is_still_reported(self):
        """Nothing may pass only because no classifier knows it."""
        report = diagnosed(point(H2=4, H3=3))
        self.assertEqual(codes(report), {'THD_HIGH'})
        self.assertEqual(report['status'], 'WARN')

    def test_thd_that_is_worse_than_its_pattern(self):
        report = diagnosed(point(H2=9.2, H3=6.5))
        self.assertEqual(codes(report, 'FAIL'), {'THD_HIGH'})

    def test_thd_is_not_told_twice(self):
        self.assertNotIn('THD_HIGH', codes(diagnosed(point(H2=20, H3=0))))

    @cases({'at_warn': (1.5, None), 'above_warn': (1.51, 'WARN'), 'at_fail': (5.0, 'WARN'),
            'above_fail': (5.01, 'FAIL')})
    def test_tweeter_tiers(self, thd, severity):
        report = diagnosed(point(3000, H2=thd * 0.8, H3=thd * 0.6))
        found = {code for code in codes(report) if code.startswith('TWEETER_THERMAL')}
        self.assertEqual(found, {f'TWEETER_THERMAL_STRESS_{severity}'} if severity else set())

    @cases({'below_2_khz': (1999.0, False), 'at_2_khz': (2000.0, True), 'at_20_khz': (20000.0, True)})
    def test_only_in_the_tweeter_band(self, freq, expected):
        self.assertEqual('TWEETER_THERMAL_STRESS_FAIL' in codes(diagnosed(point(freq, H2=8, H3=6))), expected)

    def test_only_one_tier_for_a_band(self):
        report = diagnosed(point(3000, H2=2, H3=1.5), point(5000, H2=8, H3=6))
        self.assertIn('TWEETER_THERMAL_STRESS_FAIL', codes(report))
        self.assertNotIn('TWEETER_THERMAL_STRESS_WARN', codes(report))
        self.assertEqual(finding(report, 'TWEETER_THERMAL_STRESS_FAIL')['affected_hz'], [3000, 5000])

    def test_tweeter_remedies_name_the_protection(self):
        text = ' '.join(finding(diagnosed(point(3000, H2=8, H3=6)), 'TWEETER_THERMAL_STRESS_FAIL')['remediation'])
        self.assertIn('800 Hz', text)
        self.assertIn('limiter', text)

    def test_the_worst_finding_is_first(self):
        report = diagnosed(point(50, H2=5, H3=0), point(500, H2=0.1, H8=4))
        order = [dd.SEVERITIES.index(item['severity']) for item in report['findings']]
        self.assertEqual(order, sorted(order, reverse=True))


# ---- safety --------------------------------------------------------------------------------------
SAFETY = {  # field: (code, allowed values, refused values)
    'sweep_level_dbfs': ('UNSAFE_SWEEP_LEVEL', (-12.0, -12, -12.000001, -60), (-11.999999, -6, 0, 3)),
    'identify_level_dbfs': ('UNSAFE_IDENTIFY_LEVEL', (-20.0, -20, -20.000001, -60), (-19.999999, -12, 0, 3)),
    'limiter_dbfs': ('LIMITER_OUT_OF_RANGE', (-12.0, -11.999999, -3, -0.100001, -0.1),
                     (-12.000001, -20, -0.099999, 0, 1)),
    'tweeter_hpf_hz': ('TWEETER_HPF_TOO_LOW', (800.0, 800, 800.000001, 3000), (799.999999, 500, 0, -800)),
    'play_cap_min': ('PLAY_CAP_OUT_OF_RANGE', (240.0, 240, 239.999999, 0.000001), (240.000001, 300, 0, -1))}
ALLOWED = {f'{field}_{value!r}': (field, code, value) for field, (code, good, _) in SAFETY.items() for value in good}
UNSAFE = {f'{field}_{value!r}': (field, code, value) for field, (code, _, bad) in SAFETY.items() for value in bad}


def named(rows):
    """Labels that stay unique without signs and dots."""
    return {f'{index:02d}_{label}': row for index, (label, row) in enumerate(rows.items())}


@expand
class SafetyTests(Case):
    @cases(named(ALLOWED))
    def test_allowed(self, field, code, value):
        report = dd.diagnose({**sweep(), field: value})
        self.assertNotIn(code, codes(report))
        self.assertIn('SAFETY_BOUNDS_OK', codes(report, 'PASS'))
        self.assertTrue(report['ok'])

    @cases(named(UNSAFE))
    def test_unsafe(self, field, code, value):
        report = dd.diagnose({**sweep(), field: value})
        self.assertEqual((report['status'], report['ok']), ('FAIL', False))
        found = finding(report, code)
        self.assertEqual((found['severity'], found['value'], found['metric']), ('FAIL', value, field))
        self.assertTrue(found['remediation'])
        self.assertNotIn('SAFETY_BOUNDS_OK', codes(report, 'PASS'))

    @cases({f'{field}_{label}': (field, value) for field in SAFETY for label, value in NOT_NUMBERS.items()})
    def test_no_number(self, field, value):
        self.refused(dd.diagnose, {**sweep(), field: value}, text=f'{field}: must be a finite number')

    @cases({'zero': 0, 'minus_zero': -0.0, 'cut': -0.000001, 'deep_cut': -24})
    def test_eq_cuts(self, gain):
        self.assertTrue(diagnosed(eq=[{'gain_db': gain}])['ok'])

    @cases({'tiny': 0.000001, 'one': 1, 'large': 12.0})
    def test_eq_boosts(self, gain):
        report = diagnosed(eq=[{'gain_db': -3}, {'freq_hz': 70, 'gain_db': gain, 'q': 2}])
        self.assertEqual(codes(report, 'FAIL'), {'POSITIVE_EQ_GAIN'})
        found = finding(report, 'POSITIVE_EQ_GAIN')
        self.assertEqual((found['value'], found['freq_hz'], found['band']), (gain, 70, 'subwoofer'))

    def test_every_boost_is_reported(self):
        report = diagnosed(eq=[{'gain_db': 1}, {'gain_db': -1}, {'gain_db': 2}])
        self.assertEqual([item['metric'] for item in report['findings'] if item['code'] == 'POSITIVE_EQ_GAIN'],
                         ['eq[0].gain_db', 'eq[2].gain_db'])

    @cases(NOT_NUMBERS)
    def test_eq_gain_that_is_no_number(self, value):
        self.refused(dd.diagnose, sweep(eq=[{'gain_db': value}]), text='eq[0].gain_db')

    def test_an_eq_filter_needs_a_gain(self):
        self.refused(dd.diagnose, sweep(eq=[{'freq_hz': 50}]), text='eq[0].gain_db')

    @cases({'zero': 0, 'minus_zero': -0.0, 'inside': 19.999999, 'at_20': 20, 'at_20_float': 20.0})
    def test_delays(self, delay):
        self.assertTrue(diagnosed(delays_ms={'mains': delay})['ok'])

    @cases({'negative': (-0.000001, 0.0), 'very_negative': (-5, 0.0), 'above': (20.000001, 20.0), 'far': (500, 20.0)})
    def test_unsafe_delays(self, delay, threshold):
        report = diagnosed(delays_ms={'subwoofer': 1, 'mains': delay})
        self.assertEqual(codes(report, 'FAIL'), {'DELAY_OUT_OF_RANGE'})
        found = finding(report, 'DELAY_OUT_OF_RANGE')
        self.assertEqual((found['metric'], found['value'], found['threshold']), ('delays_ms.mains', delay, threshold))

    @cases(NOT_NUMBERS)
    def test_delay_that_is_no_number(self, value):
        self.refused(dd.diagnose, sweep(delays_ms={'mains': value}), text='delays_ms.mains')

    def test_an_active_tweeter_needs_a_highpass(self):
        self.assertEqual(codes(diagnosed(active_tweeter=True), 'FAIL'), {'TWEETER_HPF_MISSING'})

    def test_an_active_tweeter_with_a_highpass(self):
        self.assertTrue(diagnosed(active_tweeter=True, tweeter_hpf_hz=800)['ok'])

    def test_an_active_tweeter_with_a_low_highpass(self):
        report = diagnosed(active_tweeter=True, tweeter_hpf_hz=799.9)
        self.assertEqual(codes(report, 'FAIL'), {'TWEETER_HPF_TOO_LOW'})

    def test_a_passive_speaker_needs_none(self):
        report = diagnosed(point(5000), active_tweeter=False)
        self.assertTrue(report['ok'])
        self.assertFalse(any('tweeter_hpf_hz' in note for note in report['not_judged']))

    def test_an_unknown_tweeter_is_not_judged(self):
        self.assertTrue(any('tweeter_hpf_hz' in note for note in diagnosed()['not_judged']))

    @cases({'one': 1, 'zero': 0, 'text': 'true', 'list': []})
    def test_active_tweeter_is_a_bool(self, value):
        self.refused(dd.diagnose, sweep(active_tweeter=value), text='active_tweeter: ')

    def test_all_violations_are_reported_together(self):
        report = diagnosed(sweep_level_dbfs=0, identify_level_dbfs=0, eq=[{'gain_db': 1}], limiter_dbfs=0,
                           active_tweeter=True, delays_ms={'a': -1}, play_cap_min=241)
        self.assertEqual(codes(report, 'FAIL'), {
            'UNSAFE_SWEEP_LEVEL', 'UNSAFE_IDENTIFY_LEVEL', 'POSITIVE_EQ_GAIN', 'LIMITER_OUT_OF_RANGE',
            'TWEETER_HPF_MISSING', 'DELAY_OUT_OF_RANGE', 'PLAY_CAP_OUT_OF_RANGE'})

    def test_a_value_just_outside_is_not_rounded_away(self):
        found = finding(diagnosed(sweep_level_dbfs=-11.999999999), 'UNSAFE_SWEEP_LEVEL')
        self.assertEqual(found['value'], -11.999999999)
        self.assertIn('-11.999999999', found['message'])

    def test_missing_settings_are_not_judged(self):
        notes = ' '.join(diagnosed()['not_judged'])
        for name in ('identify_level_dbfs', 'eq', 'limiter_dbfs', 'play_cap_min', 'delays_ms'):
            self.assertIn(f'{name}: is not given', notes)


# ---- input ---------------------------------------------------------------------------------------
@expand
class InputTests(Case):
    @cases({f'{field}_{label}': (field, value) for field in ('freq_hz', 'spl_db')
            for label, value in NOT_NUMBERS.items()})
    def test_point_value_that_is_no_number(self, field, value):
        self.refused(dd.diagnose, sweep({**point(), field: value}), text=f'points[0].{field}')

    @cases({label: value for label, value in NOT_NUMBERS.items() if label != 'object'})
    def test_harmonic_that_is_no_number(self, value):
        self.refused(dd.diagnose, sweep(point(H4=value)), text='points[0].harmonics.H4')

    @cases(NOT_NUMBERS)
    def test_harmonic_with_unit_that_is_no_number(self, value):
        self.refused(dd.diagnose, sweep(point(H4={'value': value, 'unit': 'dBc'})), text='points[0].harmonics.H4')

    @cases({'freq_low': ('freq_hz', 19.99), 'freq_high': ('freq_hz', 20000.01), 'spl_low': ('spl_db', -0.01),
            'spl_high': ('spl_db', 160.01)})
    def test_point_outside_of_its_range(self, field, value):
        self.refused(dd.diagnose, sweep({**point(), field: value}), text=field)

    @cases({'20_hz': 20.0, '20_khz': 20000.0})
    def test_edges_of_the_audio_range(self, freq):
        self.assertEqual(diagnosed(point(freq))['points'][0]['freq_hz'], freq)

    @cases({'negative_percent': ('percent', -0.1), 'dbc_without_sign': ('dBc', 40), 'percent_high': ('percent', 1001),
            'dbc_low': ('dBc', -201)})
    def test_harmonic_outside_of_its_range(self, unit, value):
        self.refused(dd.diagnose, sweep(point(H2={'value': value, 'unit': unit})), text='harmonics.H2')

    @cases({'H2': 'H2', 'H3': 'H3'})
    def test_required_harmonics(self, name):
        bad = point()
        del bad['harmonics'][name]
        self.refused(dd.diagnose, sweep(bad), text=f'harmonics.{name}: is required')

    @cases({'H1': 'H1', 'H10': 'H10', 'lower': 'h2', 'thd': 'THD'})
    def test_unknown_harmonics(self, name):
        self.refused(dd.diagnose, sweep(point(**{name: 1})), code='unknown_field')

    @cases({'sweep_level_dbfs': 'sweep_level_dbfs', 'points': 'points'})
    def test_required_fields(self, name):
        data = sweep()
        del data[name]
        self.refused(dd.diagnose, data, text=f'{name}: is required')

    @cases({'list': [], 'text': 'x', 'none': None, 'number': 1})
    def test_a_measurement_is_an_object(self, value):
        self.refused(dd.diagnose, value, text='measurement: must be an object')

    @cases({'object': {}, 'text': 'x', 'empty': [], 'number': 1})
    def test_points_are_a_list(self, value):
        self.refused(dd.diagnose, {**sweep(), 'points': value}, text='points: must be a list')

    @cases({'number': 1, 'list': [], 'none': None})
    def test_a_point_is_an_object(self, value):
        self.refused(dd.diagnose, {**sweep(), 'points': [value]}, text='points[0]: must be an object')

    @cases({'measurement': {'gain_db': 6}, 'point': {'points': [{**point(), 'gain': 1}]},
            'eq': {'eq': [{'gain_db': -1, 'boost': 3}]}, 'target': {'target_spl_db': {'horn': 90}}})
    def test_unknown_fields_are_refused(self, extra):
        """An unread field could hide a boost or a misspelt limit."""
        self.refused(dd.diagnose, {**sweep(), **extra}, code='unknown_field')

    def test_a_frequency_twice(self):
        self.refused(dd.diagnose, sweep(point(500), point(500.0)), text='more than once')

    def test_points_are_sorted(self):
        report = diagnosed(point(5000), point(50), point(500))
        self.assertEqual([item['freq_hz'] for item in report['points']], [50, 500, 5000])

    def test_number_of_points(self):
        points = [point(20 + index) for index in range(dd.MAX_POINTS + 1)]
        self.assertEqual(len(diagnosed(*points[:-1])['points']), dd.MAX_POINTS)
        self.refused(dd.diagnose, sweep(*points), text='points: must be a list of 1 to')

    def test_number_of_filters(self):
        self.refused(dd.diagnose, sweep(eq=[{'gain_db': 0}] * (dd.MAX_EQ + 1)), text='eq: must be a list')

    def test_number_of_delays(self):
        self.refused(dd.diagnose, sweep(delays_ms={str(index): 0 for index in range(dd.MAX_DELAYS + 1)}))

    @cases({'empty': '', 'long': 'x' * 121, 'newline': 'a\nb', 'escape': '\x1b[31m', 'umlaut': 'T\xfcr', 'number': 1})
    def test_names(self, name):
        self.refused(dd.diagnose, sweep(name=name), text='name: must be printable ASCII')

    def test_a_terminal_escape_in_a_field_is_not_repeated(self):
        error = self.refused(dd.diagnose, {**sweep(), '\x1b[31m' * 50: 1})
        self.assertNotIn('\x1b', error.message)
        self.assertLess(len(error.message), 150)

    def test_null_is_not_given(self):
        given = sweep(limiter_dbfs=None, eq=None, imd=None, name=None, target_spl_db=None, delays_ms=None)
        self.assertEqual(dd.diagnose(given), dd.diagnose(sweep()))

    def test_the_input_is_not_changed(self):
        data = dd.preset_measurement(FAULTY)
        before = json.dumps(data)
        dd.diagnose(data)
        self.assertEqual(json.dumps(data), before)

    def test_missing_high_orders_are_not_judged(self):
        report = diagnosed(point(500), point(600, H4=0.1))
        self.assertTrue(any(note.startswith('1 of 2 points: rub and buzz') for note in report['not_judged']))
        self.assertTrue(any('lower bounds' in note for note in report['not_judged']))


@expand
class ParseTests(Case):
    TEXT = json.dumps(sweep())

    def test_text_and_bytes(self):
        self.assertEqual(dd.parse_measurement(self.TEXT), sweep())
        self.assertEqual(dd.parse_measurement(self.TEXT.encode()), sweep())

    @cases({'nan': 'NaN', 'inf': 'Infinity', 'minus_inf': '-Infinity'})
    def test_constants_that_are_no_json(self, constant):
        self.refused(dd.parse_measurement, f'{{"sweep_level_dbfs": {constant}}}', code='invalid_json')

    def test_an_overflow_is_no_number(self):
        data = dd.parse_measurement(self.TEXT.replace('-18.0', '-1e999'))
        self.refused(dd.diagnose, data, text='sweep_level_dbfs: must be a finite number')

    def test_an_integer_with_too_many_digits(self):
        self.refused(dd.parse_measurement, '{"sweep_level_dbfs": -' + '9' * 5000 + '}', code='invalid_json')

    def test_a_field_twice(self):
        self.refused(dd.parse_measurement, '{"sweep_level_dbfs": -6, "sweep_level_dbfs": -18}', text='more than once')

    @cases({'empty': '', 'cut': '{"points": [', 'text': 'hello', 'comma': '{"unit": "dBc",}', 'two': '{} {}'})
    def test_invalid_json(self, text):
        self.refused(dd.parse_measurement, text, code='invalid_json')

    @cases({'list': '[]', 'number': '1', 'null': 'null', 'text': '"x"'})
    def test_json_that_is_no_object(self, text):
        self.refused(dd.parse_measurement, text, text='must be an object')

    @cases({'none': None, 'dict': {}, 'number': 1})
    def test_no_text(self, value):
        self.refused(dd.parse_measurement, value, text='must be JSON text')

    def test_not_utf_8(self):
        self.refused(dd.parse_measurement, b'{"unit": "\xff"}', text='UTF-8')

    def test_size(self):
        self.assertEqual(dd.MAX_INPUT_BYTES, 2 * 1024 * 1024)
        self.assertEqual(dd.parse_measurement(self.TEXT.ljust(dd.MAX_INPUT_BYTES)), sweep())
        self.refused(dd.parse_measurement, self.TEXT.ljust(dd.MAX_INPUT_BYTES + 1), code='too_large')

    def test_the_size_is_in_bytes(self):
        text = '{"name": "' + '\xe4' * (dd.MAX_INPUT_BYTES // 2) + '"}'
        self.assertLess(len(text), dd.MAX_INPUT_BYTES)
        self.refused(dd.parse_measurement, text, code='too_large')

    @cases({'at_the_limit': (32, False), 'above': (33, True), 'far_above': (100000, True)})
    def test_depth(self, depth, refused):
        text = '{"points": ' + '[' * (depth - 1) + ']' * (depth - 1) + '}'
        if refused:
            self.refused(dd.parse_measurement, text, code='too_large')
        else:
            self.assertIn('points', dd.parse_measurement(text))

    def test_depth_of_objects(self):
        self.refused(dd.parse_measurement, '{"a": ' * 33 + '1' + '}' * 33, code='too_large')

    def test_unclosed_depth(self):
        self.refused(dd.parse_measurement, '[' * 1000000, code='too_large')

    def test_brackets_in_texts_do_not_count(self):
        name = '[' * 50 + '\\"' + '{' * 50
        self.assertEqual(dd.parse_measurement(f'{{"name": "{name}"}}'), {'name': '[' * 50 + '"' + '{' * 50})

    def test_an_unclosed_text_with_many_escapes_is_fast(self):
        """Finding the depth must not take quadratic time."""
        self.refused(dd.parse_measurement, '"' + '\\"' * 1000000, code='invalid_json')


# ---- comparison ----------------------------------------------------------------------------------
def compared(before, after, **fields):
    """Compare two single points."""
    return dd.compare(sweep(point(**before)), sweep(point(**after), **fields))


@expand
class CompareTests(Case):
    @cases({name: name for name in STATUS})
    def test_nothing_is_no_regression_against_itself(self, name):
        report = dd.compare(dd.preset_measurement(name), dd.preset_measurement(name))
        self.assertEqual(report['regression_status'], 'PASS')
        self.assertEqual(report['status'], STATUS[name])
        self.assertEqual((report['baseline']['status'], report['current']['status']), (STATUS[name],) * 2)

    @cases({name: name for name in STATUS})
    def test_healthy_against_each_preset(self, name):
        report = dd.compare(dd.preset_measurement(HEALTHY), dd.preset_measurement(name))
        self.assertGreaterEqual(dd.SEVERITIES.index(report['status']), dd.SEVERITIES.index(STATUS[name]))

    def test_a_repair_is_no_regression(self):
        report = dd.compare(dd.preset_measurement(FAULTY), dd.preset_measurement(HEALTHY))
        self.assertEqual((report['status'], report['regression_status']), ('PASS', 'PASS'))
        self.assertGreater(report['bands']['midwoofer']['max_clean_spl_db']['delta'], 0)

    def test_deltas(self):
        report = compared({'H2': 0.3, 'H3': 0.4, 'H5': 0}, {'H2': 0.6, 'H3': 0.8, 'H5': 0})
        found = report['points'][0]
        self.close(found['thd_percent']['delta'], 0.5)
        self.close(found['thd_db']['delta'], 20 * math.log10(2))
        self.close(found['h2_percent']['delta'], 0.3)
        self.close(found['h3_percent']['delta'], 0.4)
        self.close(found['h5_percent']['delta'], 0)
        self.close(found['h3_h5_percent']['delta'], 0.4)

    def test_rub_buzz_delta(self):
        report = compared({'H4': 0.03, 'H5': 0.04}, {'H4': 0.3, 'H5': 0.4})
        self.close(report['bands']['midwoofer']['rub_buzz_percent']['delta'], 0.45)

    def test_imd_delta(self):
        report = dd.compare(sweep(imd={'smpte_percent': 0.2}), sweep(imd={'smpte_percent': 0.9, 'ccif_percent': 1}))
        self.close(report['imd']['smpte']['delta'], 0.7)
        self.assertIsNone(report['imd']['ccif'])
        self.assertIn('ccif: intermodulation is not given in both', report['not_compared'])

    def test_clean_spl_delta(self):
        report = compared({'H2': 3, 'H3': 0}, {'H2': 6, 'H3': 0})
        self.close(report['bands']['midwoofer']['max_clean_spl_db']['delta'], -20 * math.log10(2))

    # H2 of the midwoofer: the warn limit is 2.5 %, so a rise of 0.625 points warns and one of 2.5 points fails.
    @cases({'small_rise': (0.1, 0.7, 'PASS'), 'rise_at_the_share': (0.5, 1.125, 'PASS'),
            'rise_above_the_share': (0.5, 1.13, 'WARN'), 'large_but_small_ratio': (4, 5.6, 'PASS'),
            'more_than_3_db': (4, 5.7, 'WARN'), 'less_than_6_db': (2.6, 5.15, 'WARN'),
            'more_than_6_db': (2.6, 5.3, 'FAIL'), 'from_zero': (0, 2.6, 'FAIL'), 'fall': (5, 1, 'PASS')})
    def test_h2_regression(self, before, after, severity):
        report = compared({'H2': before, 'H3': 0}, {'H2': after, 'H3': 0})
        found = [item['severity'] for item in report['findings'] if item['code'] == 'H2_REGRESSION']
        self.assertEqual(found, [] if severity == 'PASS' else [severity])

    @cases({f'{code}_{severity}': (code, harmonic, value, severity) for code, harmonic, value, severity in (
        ('RUB_BUZZ_REGRESSION', 'H8', 0.4, 'WARN'), ('RUB_BUZZ_REGRESSION', 'H8', 0.7, 'FAIL'),
        ('ODD_ORDER_REGRESSION', 'H3', 1.0, 'WARN'), ('ODD_ORDER_REGRESSION', 'H3', 2.5, 'FAIL'),
        ('THD_REGRESSION', 'H2', 2.0, 'WARN'), ('THD_REGRESSION', 'H2', 3.5, 'FAIL'))})
    def test_regressions(self, code, harmonic, value, severity):
        before = {'H2': 0.1, 'H3': 0.1, 'H8': 0.05}
        report = compared(before, {**before, harmonic: value})
        found = finding(report, code)
        self.assertEqual((found['severity'], found['source'], found['freq_hz']), (severity, 'regression', 500))
        self.assertTrue(found['remediation'])
        self.assertGreater(found['value'], found['threshold'])

    def test_wear_is_found_before_any_limit_is_exceeded(self):
        report = compared({'H8': 0.1}, {'H8': 0.4})
        self.assertEqual(report['current']['status'], 'PASS')
        self.assertEqual((report['status'], report['regression_status'], report['ok']), ('WARN', 'WARN', True))

    @cases({'small': (0.2, 0.4, None), 'warn': (0.2, 0.6, 'WARN'), 'fail': (0.2, 1.3, 'FAIL')})
    def test_imd_regression(self, before, after, severity):
        report = dd.compare(sweep(imd={'ccif_percent': before}), sweep(imd={'ccif_percent': after}))
        found = [item['severity'] for item in report['findings'] if item['code'] == 'IMD_REGRESSION']
        self.assertEqual(found, [severity] if severity else [])

    @cases({'at_3_db': (3, None), 'above_3_db': (3.01, 'WARN'), 'at_6_db': (6, 'WARN'), 'above_6_db': (6.01, 'FAIL')})
    def test_headroom_regression(self, loss, severity):
        report = compared({'H2': 3, 'H3': 0}, {'H2': 3 * 10 ** (loss / 20), 'H3': 0})
        found = [item['severity'] for item in report['findings'] if item['code'] == 'HEADROOM_REGRESSION']
        self.assertEqual(found, [severity] if severity else [])

    def test_a_quieter_sweep_proves_no_loss_of_headroom(self):
        report = compared({}, {'spl': 70}, sweep_level_dbfs=-38)
        self.assertEqual(codes(report), {'SWEEP_LEVEL_MISMATCH'})
        self.assertTrue(any('too quiet' in note for note in report['not_compared']))

    def test_a_quiet_point_does_not_hide_a_proven_loss(self):
        before = sweep(point(300, 90, H2=3, H3=0), point(500, 90, H2=3, H3=0))
        after = sweep(point(300, 60, H2=0, H3=0), point(500, 90, H2=9, H3=0))
        found = finding(dd.compare(before, after), 'HEADROOM_REGRESSION')
        self.assertEqual(found['severity'], 'FAIL')
        self.close(found['value'], -20 * math.log10(3))

    def test_lost_baseline_points_are_noted(self):
        report = dd.compare(sweep(point(400), point(500), point(600)), sweep(point(500)))
        self.assertTrue(any(note.startswith('2 of 3 baseline points') for note in report['not_compared']))

    def test_missing_rub_and_buzz_is_noted(self):
        self.assertTrue(any('rub and buzz' in note for note in compared({}, {})['not_compared']))
        self.assertFalse(any('rub and buzz' in note for note in compared({'H4': 0}, {'H4': 0})['not_compared']))

    @cases({'rise_from_tiny': (5e-324, 1), 'fall_to_tiny': (1000, 5e-324)})
    def test_extreme_changes_give_strict_json(self, before, after):
        json.dumps(compared({'H2': before, 'H3': 0}, {'H2': after, 'H3': 0}), allow_nan=False)

    @cases({'up': (-1.7e308, 1.7e308, 'current'), 'down': (1.7e308, -1.7e308, 'baseline')})
    def test_absurd_levels_fail_and_do_not_crash(self, before, after, source):
        report = dd.compare(sweep(sweep_level_dbfs=before), sweep(sweep_level_dbfs=after))
        json.dumps(report, allow_nan=False)
        self.assertEqual((report['status'], finding(report, 'UNSAFE_SWEEP_LEVEL')['source']), ('FAIL', source))

    def test_an_old_fault_is_still_a_fault(self):
        report = compared({'H8': 5}, {'H8': 5})
        self.assertEqual((report['regression_status'], report['status']), ('PASS', 'FAIL'))
        self.assertEqual(finding(report, RUB)['source'], 'current')

    @cases({'baseline': 'baseline', 'current': 'current'})
    def test_an_unsafe_sweep_on_either_side_fails(self, side):
        data = {'baseline': sweep(), 'current': sweep()}
        data[side]['sweep_level_dbfs'] = -6
        report = dd.compare(**data)
        self.assertEqual((report['status'], finding(report, 'UNSAFE_SWEEP_LEVEL')['source']), ('FAIL', side))

    @cases({'at_half_db': (-18.5, False), 'above': (-18.51, True)})
    def test_different_sweep_levels(self, level, expected):
        report = compared({}, {'spl': 90 + level + 18}, sweep_level_dbfs=level)
        self.assertEqual('SWEEP_LEVEL_MISMATCH' in codes(report), expected)

    @cases({'at_3_db': (87, False), 'lower': (86.9, True), 'higher': (93.1, True)})
    def test_a_shift_of_the_level(self, spl, expected):
        self.assertEqual('SPL_SHIFT' in codes(compared({}, {'spl': spl})), expected)

    def test_a_shift_that_the_sweep_level_explains(self):
        self.assertNotIn('SPL_SHIFT', codes(compared({}, {'spl': 80}, sweep_level_dbfs=-28)))

    def test_a_lost_band(self):
        report = dd.compare(sweep(point(500), point(5000)), sweep(point(500)))
        found = finding(report, 'BAND_NOT_COMPARED')
        self.assertEqual((found['severity'], found['band']), ('WARN', 'tweeter'))

    @cases({'within': (500 * 2 ** (1 / 49), 1), 'at_the_limit': (500 * 2 ** (1 / 48), 1)})
    def test_near_frequencies_match(self, freq, count):
        self.assertEqual(dd.compare(sweep(point(500)), sweep(point(freq)))['matched_points'], count)

    def test_no_common_frequency(self):
        self.refused(dd.compare, sweep(point(500)), sweep(point(500 * 2 ** (1 / 47))), code='not_comparable')

    def test_the_nearest_frequency_is_taken(self):
        report = dd.compare(sweep(point(498, H2=0.3), point(501, H2=0.2)), sweep(point(500, H2=0.1)))
        self.assertEqual(report['points'][0]['baseline_freq_hz'], 501)

    def test_unmatched_points_are_noted_and_still_judged(self):
        report = dd.compare(sweep(point(500)), sweep(point(500), point(800, H8=5)))
        self.assertIn('1 of 2 current points', report['not_compared'][0])
        self.assertEqual((report['regression_status'], report['status']), ('PASS', 'FAIL'))

    def test_newly_measured_harmonics_are_no_regression(self):
        report = compared({}, {'H8': 0.4})
        self.assertEqual(report['regression_status'], 'PASS')
        self.assertIsNone(report['points'][0]['rub_buzz_percent'])
        self.assertIsNone(report['points'][0]['thd_percent'])
        self.assertTrue(any('different harmonics' in note for note in report['not_compared']))

    @cases({'baseline': 'baseline', 'current': 'current'})
    def test_errors_name_the_side(self, side):
        data = {'baseline': sweep(), 'current': sweep(), side: {**sweep(), 'points': []}}
        self.refused(lambda: dd.compare(**data), text=f'{side}: points: ')

    def test_units_may_differ(self):
        report = dd.compare(sweep(point(unit='percent', H2=1, H3=1)), sweep(point(unit='dBc', H2=-40, H3=-40)))
        self.close(report['points'][0]['thd_percent']['delta'], 0)


# ---- presets and thresholds ----------------------------------------------------------------------
@expand
class PresetTests(Case):
    @cases({name: name for name in STATUS})
    def test_verdict(self, name):
        report = dd.diagnose(dd.preset_measurement(name))
        self.assertEqual((report['status'], report['name']), (STATUS[name], name))
        self.assertEqual(dd.PRESETS[name]['expected_status'], STATUS[name])

    @cases({name: (name, code) for name, code in CODE.items()})
    def test_reason(self, name, code):
        report = dd.diagnose(dd.preset_measurement(name))
        self.assertEqual(finding(report, code)['severity'], STATUS[name])

    @cases({name: name for name in STATUS})
    def test_it_survives_json(self, name):
        data = dd.preset_measurement(name)
        self.assertEqual(dd.diagnose(dd.parse_measurement(json.dumps(data))), dd.diagnose(data))

    @cases({name: name for name in STATUS})
    def test_the_report_is_strict_json(self, name):
        report = dd.diagnose(dd.preset_measurement(name))
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_names(self):
        self.assertEqual(set(dd.PRESETS), set(STATUS))

    def test_the_healthy_one_has_no_complaint(self):
        self.assertEqual(codes(dd.diagnose(dd.preset_measurement(HEALTHY))), set())

    @cases({'garage_door': ('garage_door_rattle_62hz_warn', {RATTLE}),
            'xmax': ('sub_xmax_odd_harmonic_warn', {'SYMMETRICAL_CLIPPING_OR_XMAX'}),
            'sweep': ('unsafe_sweep_level_fail', {'UNSAFE_SWEEP_LEVEL'}),
            'gain': ('positive_gain_fail', {'POSITIVE_EQ_GAIN'}),
            'hpf': ('biamp_tweeter_hpf_missing_fail', {'TWEETER_HPF_MISSING'})})
    def test_only_the_intended_complaint(self, name, expected):
        self.assertEqual(codes(dd.diagnose(dd.preset_measurement(name))), expected)

    def test_copies(self):
        dd.preset_measurement(HEALTHY)['points'].clear()
        dd.list_presets()[HEALTHY]['measurement']['points'].clear()
        self.assertTrue(dd.PRESETS[HEALTHY]['measurement']['points'])

    @cases({'unknown': 'unknown', 'none': None, 'list': [], 'upper': HEALTHY.upper()})
    def test_unknown(self, name):
        self.refused(dd.preset_measurement, name, text='preset: must be one of')


@expand
class ThresholdTests(Case):
    @cases({'max_sweep_level_dbfs': ('max_sweep_level_dbfs', -12), 'identify': ('max_identify_level_dbfs', -20),
            'eq': ('max_eq_gain_db', 0), 'limiter': ('limiter_dbfs', [-12, -0.1]), 'hpf': ('min_tweeter_hpf_hz', 800),
            'delay': ('delay_ms', [0, 20]), 'play_cap': ('max_play_cap_min', 240)})
    def test_safety_bounds_are_fixed(self, name, expected):
        self.assertEqual(dd.thresholds()['safety'][name], expected)

    def test_bands(self):
        self.assertEqual(dd.thresholds()['bands_hz'],
                         {'subwoofer': [20, 100], 'midwoofer': [100, 2000], 'tweeter': [2000, 20000]})

    def test_warn_is_below_fail(self):
        for bands in dd.LIMITS.values():
            for warn, fail in (*bands.values(), *dd.IMD_LIMITS.values()):
                self.assertLess(0, warn)
                self.assertLess(warn, fail)

    def test_strict_json(self):
        self.assertEqual(json.loads(json.dumps(dd.thresholds(), allow_nan=False)), dd.thresholds())


# ---- command line --------------------------------------------------------------------------------
@expand
class CommandLineTests(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, content, name='sweep.json'):
        path = self.folder / name
        path.write_bytes(content if type(content) is bytes else json.dumps(content).encode())
        return str(path)

    def run_main(self, *argv, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        source = io.TextIOWrapper(io.BytesIO(stdin or b''))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, 'stdin', source):
            try:
                code = dd.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    @cases({name: name for name in STATUS})
    def test_diagnose_preset(self, name):
        code, out, err = self.run_main('diagnose', '--preset', name)
        self.assertEqual((code, err), (EXIT[STATUS[name]], ''))
        self.assertTrue(out.startswith(f'Distortion diagnosis: {STATUS[name]} ({name})\n'))
        if name in CODE:
            self.assertIn(CODE[name], out)

    @cases({name: name for name in STATUS})
    def test_diagnose_preset_as_json(self, name):
        code, out, err = self.run_main('diagnose', '--preset', name, '--json')
        self.assertEqual((code, err), (EXIT[STATUS[name]], ''))
        self.assertEqual(json.loads(out), dd.diagnose(dd.preset_measurement(name)))

    def test_diagnose_all(self):
        code, out, err = self.run_main('diagnose', '--all')
        self.assertEqual((code, err), (1, ''))
        self.assertIn('All presets: FAIL', out)
        self.assertEqual(out.count('Distortion diagnosis: '), len(STATUS))

    def test_diagnose_all_as_json(self):
        code, out, _ = self.run_main('diagnose', '--all', '--json')
        self.assertEqual(code, 1)
        self.assertEqual({name: item['status'] for name, item in json.loads(out)['reports'].items()}, STATUS)

    def test_diagnose_file(self):
        code, out, _ = self.run_main('diagnose', '--input', self.file(sweep(name='left speaker')), '--json')
        self.assertEqual((code, json.loads(out)['name']), (0, 'left speaker'))

    def test_diagnose_stdin(self):
        code, out, _ = self.run_main('diagnose', '--input', '-', stdin=json.dumps(sweep(point(H8=9))).encode())
        self.assertEqual(code, 1)
        self.assertIn(RUB, out)

    def test_the_text_tells_cause_and_remedy(self):
        _, out, _ = self.run_main('diagnose', '--preset', FAULTY)
        self.assertIn('Cause: ', out)
        self.assertIn('sawdust', out)
        self.assertIn(dd.SAFETY_NOTE, out)

    def test_the_text_of_a_minimal_measurement(self):
        code, out, err = self.run_main('diagnose', '--input', self.file(sweep()))
        self.assertEqual((code, err), (0, ''))
        self.assertIn('Not judged:', out)
        self.assertNotIn('None', out)

    @cases({'healthy': (HEALTHY, 0), 'rattle': ('garage_door_rattle_62hz_warn', None), 'rub': (FAULTY, 1)})
    def test_compare_presets(self, current, expected):
        argv = ('compare', '--baseline-preset', HEALTHY, '--current-preset', current)
        report = dd.compare(dd.preset_measurement(HEALTHY), dd.preset_measurement(current))
        code, out, err = self.run_main(*argv, '--json')
        self.assertEqual((code, err), (EXIT[report['status']] if expected is None else expected, ''))
        self.assertEqual(json.loads(out), report)
        code, out, _ = self.run_main(*argv)
        self.assertTrue(out.startswith(f"Distortion comparison: {report['status']}, regression "
                                       f"{report['regression_status']}\n"))

    def test_compare_files(self):
        before, after = self.file(sweep(), 'a.json'), self.file(sweep(point(H2=9)), 'b.json')
        self.assertEqual(self.run_main('compare', '--baseline', before, '--current', after)[0], 1)
        self.assertEqual(self.run_main('compare', '--baseline', before, '--current', before)[0], 0)

    def test_compare_a_preset_with_stdin(self):
        code, _, _ = self.run_main('compare', '--baseline-preset', HEALTHY, '--current', '-',
                                   stdin=json.dumps(dd.preset_measurement(HEALTHY)).encode())
        self.assertEqual(code, 0)

    def test_compare_stdin_with_itself(self):
        code, _, err = self.run_main('compare', '--baseline', '-', '--current', '-')
        self.assertEqual(code, 2)
        self.assertIn('stdin', err)

    def test_thresholds(self):
        code, out, err = self.run_main('thresholds')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('max_sweep_level_dbfs: -12', out)
        self.assertIn('max_bytes: 2097152', out)

    def test_thresholds_as_json(self):
        self.assertEqual(json.loads(self.run_main('thresholds', '--json')[1]), dd.thresholds())

    def test_presets(self):
        code, out, err = self.run_main('presets')
        self.assertEqual((code, err), (0, ''))
        for name in STATUS:
            self.assertIn(name, out)

    def test_presets_as_json(self):
        self.assertEqual(json.loads(self.run_main('presets', '--json')[1]), dd.list_presets())

    @cases({'top': (), 'diagnose': ('diagnose',), 'compare': ('compare',), 'thresholds': ('thresholds',),
            'presets': ('presets',)})
    def test_help(self, *argv):
        code, out, err = self.run_main(*argv, '--help')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('Exit status: 0 pass or warn, 1 fail, 2 invalid', ' '.join(out.split()))

    @cases({'nothing': (), 'unknown_command': ('play',), 'no_source': ('diagnose',),
            'two_sources': ('diagnose', '--all', '--preset', HEALTHY), 'unknown_option': ('presets', '--loud'),
            'abbreviation': ('diagnose', '--pre', HEALTHY), 'no_current': ('compare', '--baseline-preset', HEALTHY),
            'no_baseline': ('compare', '--current-preset', HEALTHY), 'no_value': ('diagnose', '--input'),
            'two_baselines': ('compare', '--baseline', 'x', '--baseline-preset', HEALTHY, '--current-preset', HEALTHY)})
    def test_usage_errors(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    @cases({'nan': b'{"sweep_level_dbfs": NaN}', 'no_json': b'x', 'empty': b'', 'not_utf_8': b'\xff\xfe',
            'too_deep': b'[' * 33 + b']' * 33, 'too_large': b' ' * (2 * 1024 * 1024 + 1), 'list': b'[]',
            'bool': json.dumps(sweep(play_cap_min=True)).encode(), 'no_points': b'{"sweep_level_dbfs": -18}',
            'overflow': json.dumps(sweep()).replace('-18.0', '1e999').encode()})
    def test_invalid_input(self, content):
        path = self.file(content)
        code, out, err = self.run_main('diagnose', '--input', path)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        code, out, err = self.run_main('diagnose', '--input', path, '--json')
        self.assertEqual((code, set(json.loads(out))), (2, {'code', 'message'}))
        self.assertTrue(err)

    @cases({'missing': 'missing.json', 'folder': '.', 'null_byte': 'a\0b', 'empty': ''})
    def test_unreadable_input(self, name):
        code, _, err = self.run_main('diagnose', '--input', str(self.folder / name) if name else '')
        self.assertEqual(code, 2)
        self.assertRegex(err, r'\Aerror: input: cannot read [^\n]+\n\Z')

    @cases({'diagnose': ('diagnose', '--preset', 'x'),
            'compare': ('compare', '--baseline-preset', 'x', '--current-preset', HEALTHY)})
    def test_unknown_preset(self, *argv):
        code, _, err = self.run_main(*argv)
        self.assertEqual(code, 2)
        self.assertIn('preset: must be one of', err)

    @cases({'pass': (HEALTHY, 0), 'fail': (FAULTY, 1), 'invalid': ('x', 2)})
    def test_closed_stdout_and_stderr(self, name, code):
        """Python sets both to None then. That must not become a traceback with the exit status of a FAIL."""
        with mock.patch.object(sys, 'stdout', None), mock.patch.object(sys, 'stderr', None):
            self.assertEqual(dd.main(['diagnose', '--preset', name, '--json']), code)


PIPES = {
    'diagnose_pass': (0, 'diagnose', '--preset', HEALTHY),
    'diagnose_pass_json': (0, 'diagnose', '--preset', HEALTHY, '--json'),
    'diagnose_warn': (0, 'diagnose', '--preset', 'garage_door_rattle_62hz_warn'),
    'diagnose_warn_json': (0, 'diagnose', '--preset', 'garage_door_rattle_62hz_warn', '--json'),
    'diagnose_fail': (1, 'diagnose', '--preset', FAULTY),
    'diagnose_fail_json': (1, 'diagnose', '--preset', FAULTY, '--json'),
    'all': (1, 'diagnose', '--all'), 'all_json': (1, 'diagnose', '--all', '--json'),
    'compare_pass': (0, 'compare', '--baseline-preset', HEALTHY, '--current-preset', HEALTHY),
    'compare_fail': (1, 'compare', '--baseline-preset', HEALTHY, '--current-preset', FAULTY),
    'compare_fail_json': (1, 'compare', '--baseline-preset', HEALTHY, '--current-preset', FAULTY, '--json'),
    'thresholds': (0, 'thresholds'), 'thresholds_json': (0, 'thresholds', '--json'),
    'presets': (0, 'presets'), 'presets_json': (0, 'presets', '--json'),
    'help': (0, '--help'), 'diagnose_help': (0, 'diagnose', '--help'), 'compare_help': (0, 'compare', '--help'),
    'thresholds_help': (0, 'thresholds', '--help'), 'presets_help': (0, 'presets', '--help')}
INVALID = {'preset': (2, 'diagnose', '--preset', 'x', '--json'), 'usage': (2, 'diagnose'), 'command': (2, 'play')}


@expand
class ProcessTests(Case):
    def run_module(self, *argv, **options):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.distortion_diagnostics_engine', *argv],
                              cwd=ROOT, stdin=subprocess.DEVNULL, timeout=60, **options)

    def without_reader(self, *argv, both=False):
        """Run with a pipe whose reader has gone as stdout, and with ``both`` as stderr, too."""
        read, write = os.pipe()
        os.close(read)
        try:
            return self.run_module(*argv, stdout=write, stderr=write if both else subprocess.PIPE)
        finally:
            os.close(write)

    @cases(PIPES)
    def test_broken_pipe(self, code, *argv):
        done = self.without_reader(*argv)
        self.assertEqual((done.returncode, done.stderr), (code, b''))

    def test_broken_pipe_with_an_input_error(self):
        """The verdict is kept, and stderr has the one line about the input, but nothing about the pipe."""
        done = self.without_reader('diagnose', '--preset', 'x', '--json')
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stderr, rb'\Aerror: preset: [^\n]+\n\Z')

    @cases({**INVALID, 'pass': PIPES['diagnose_pass'], 'fail': PIPES['diagnose_fail'], 'help': PIPES['help']})
    def test_broken_stdout_and_stderr(self, code, *argv):
        """As with 2>&1 | head."""
        self.assertEqual(self.without_reader(*argv, both=True).returncode, code)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    @cases({'pass': PIPES['diagnose_pass'], 'fail': PIPES['diagnose_fail'], 'json': PIPES['diagnose_pass_json'],
            'help': PIPES['help']})
    def test_a_full_disk_is_no_verdict(self, _, *argv):
        """A report that got lost must look like neither a pass nor a fault of the speaker."""
        with open('/dev/full', 'wb') as full:
            done = self.run_module(*argv, stdout=full, stderr=subprocess.PIPE)
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stderr, rb'\Aerror: output: cannot write: [^\n]+\n\Z')

    def test_a_reader_that_stops_early(self):
        with subprocess.Popen([sys.executable, '-B', '-m', 'garage_audio.distortion_diagnostics_engine', 'diagnose',
                               '--all', '--json'], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            self.assertEqual(process.stdout.readline(), b'{\n')
            process.stdout.close()
            self.assertEqual((process.stderr.read(), process.wait(60)), (b'', 1))

    @cases({'pass': PIPES['diagnose_pass'], 'fail': PIPES['diagnose_fail'], **INVALID})
    def test_exit_status(self, code, *argv):
        self.assertEqual(self.run_module(*argv, capture_output=True).returncode, code)


# ---- the module itself ---------------------------------------------------------------------------
class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_standard_library_only(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'http', 'ctypes'})

    def test_no_environment(self):
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})

    def test_no_host_values(self):
        for text in (self.TEXT, json.dumps(dd.list_presets()), json.dumps(dd.thresholds())):
            self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\bhw:|://', text))

    def test_ascii_and_line_length(self):
        self.assertTrue(self.TEXT.isascii())
        self.assertLessEqual(max(map(len, self.TEXT.splitlines())), 120)

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_advice_is_complete(self):
        for code, (cause, remedies) in dd.ADVICE.items():
            self.assertTrue(cause, code)
            self.assertEqual(bool(remedies), not code.endswith('_OK'), code)

    def test_error_payload(self):
        error = self.refused(dd.diagnose, {})
        self.assertEqual(dd.error_payload(error), {'code': error.code, 'message': str(error)})
        self.assertIsInstance(error, ValueError)


class DocumentationTests(Case):
    """The page of the engine: its outputs are those of the commands above them, and no code or preset is missing."""
    TEXT = (ROOT / 'docs/distortion-diagnostics-engine.md').read_text(encoding='utf-8')

    def test_outputs_are_verbatim(self):
        """Run every command in the order of the page, as later ones read the files of earlier ones."""
        found = re.findall(r'^```sh\n(.*?)^```\n(?:\n```text\n(.*?)^```\n)?', self.TEXT, re.S | re.M)
        self.assertGreater(len(found), 10)
        with tempfile.TemporaryDirectory() as folder:
            for command, expected in found:
                done = subprocess.run(
                    ['sh', '-c', f'python3() {{ "$PYTHON" -B "$@"; }}\n{command}'], cwd=folder, timeout=60, text=True,
                    env={**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHON': sys.executable}, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                if expected:
                    with self.subTest(command=command):
                        self.assertEqual(done.stdout, expected)

    def test_every_code_and_preset_is_explained(self):
        listed = set(re.findall(r'^\| `(\w+)` \|', self.TEXT, re.M)) | set(re.findall(r'`([A-Z_]+)`', self.TEXT))
        known = set(dd.ADVICE) - {'TWEETER_THERMAL_STRESS', 'IMD_CLIPPING'}
        known |= {f'{code}_{severity}' for code in ('TWEETER_THERMAL_STRESS', 'IMD_CLIPPING')
                  for severity in ('WARN', 'FAIL')}
        self.assertLessEqual(known | set(dd.PRESETS), listed)


if __name__ == '__main__':
    unittest.main()
