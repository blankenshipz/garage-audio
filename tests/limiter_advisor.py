"""Voltage limits, the limiter ceiling, high-pass filters, the simulation, the audit and the command.

Standard library only. No device, sound or network.
"""
from concurrent.futures import ThreadPoolExecutor
import copy
import itertools
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from garage_audio import gain_staging
from garage_audio import limiter_advisor as la

ROOT = Path(__file__).resolve().parents[1]
NAN, INF = math.nan, math.inf
BAD_NUMBERS = (NAN, INF, -INF, True, False, '6', [6], {}, 10 ** 400)
CRESTS = {'subwoofer': 6.0, 'woofer': 9.0, 'midrange': 10.0, 'tweeter': 12.0, 'fullrange': 10.0}
PRESETS = ('garage_pa_10', 'compression_tweeter_1in', 'ported_sub_15', 'sealed_sub_12', 'bookshelf_6in',
           'studio_monitor_8in')
PREVIEW = ('camilladsp_preview', 'filters')
# Written in pieces, so that this file does not match its own patterns.
HOST_SPECIFIC = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/d' r'ev/|/ho' r'me/|/Use' r'rs/|\.ts\.n' r'et|\.loc' r'al\b')


def design(kind='woofer', power=100, impedance=8, **options):
    """A plan with a known amplifier; a tweeter gets the high-pass it needs."""
    options = {'amp_gain_db': 32, **({'tweeter_hpf_hz': 2000} if kind == 'tweeter' else {}), **options}
    return la.design_limiter_plan(kind, power, impedance, **options)


def ported(**options):
    return design(**{'enclosure': 'ported', 'ported_tuning_hz': 40, **options})


def with_value(plan, path, value):
    """A copy of the plan with one value replaced or added."""
    plan = copy.deepcopy(plan)
    target = plan
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return plan


def without(plan, path):
    plan = copy.deepcopy(plan)
    target = plan
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return plan


def filter_by_name(plan):
    return {entry['name']: entry for entry in plan['filters']}


def applied_values(value):
    """Every value of a key ``applied``, wherever it is."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'applied':
                yield item
            yield from applied_values(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from applied_values(item)


class Case(unittest.TestCase):
    def near(self, value, expected, delta=2e-6):
        self.assertAlmostEqual(value, expected, delta=delta)

    def refused(self, function, *args, code='invalid_argument', **options):
        with self.assertRaises(la.LimiterAdvisorError) as caught:
            function(*args, **options)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return str(caught.exception)

    def passes(self, plan, **options):
        report = la.audit_limiter_plan(plan, **options)
        self.assertEqual((report['ok'], report['safe'], report['violations']), (True, True, []))
        self.assertTrue(all(check['ok'] for check in report['checks']))
        return report

    def fails(self, plan, check, part='', **options):
        report = la.audit_limiter_plan(plan, **options)
        self.assertEqual((report['ok'], report['safe'], report['applied']), (False, False, False))
        checks = {entry['name']: entry for entry in report['checks']}
        self.assertEqual((checks[check]['ok'], checks[check]['applicable']), (False, True), report['violations'])
        self.assertTrue(any(part in text for text in report['violations']), report['violations'])
        return report


class Presets(Case):
    def test_driver_presets(self):
        self.assertEqual(tuple(la.DRIVER_PRESETS), PRESETS)
        for name, preset in la.DRIVER_PRESETS.items():
            with self.subTest(name):
                plan = la.design_limiter_plan(driver_preset=name, amp_gain_db=32)
                self.assertEqual((plan['driver_type'], plan['enclosure']), (preset['driver_type'], preset['enclosure']))
                self.assertEqual(plan['parameters']['driver_preset'], name)
                for field in ('rms_power_w', 'impedance_ohms', 'sensitivity_db'):
                    self.assertEqual(plan['parameters'][field], preset[field])
                self.assertEqual(plan['parameters']['ported_tuning_hz'], preset.get('ported_tuning_hz'))
                self.assertEqual(plan['parameters']['tweeter_hpf_hz'], preset.get('tweeter_hpf_hz'))
                self.passes(plan)
        self.assertIsNone(HOST_SPECIFIC.search(json.dumps(la.DRIVER_PRESETS)))

    def test_given_values_win_over_the_preset(self):
        plan = la.design_limiter_plan(driver_preset='garage_pa_10', rms_power_w=100, impedance_ohms=4, amp_gain_db=32)
        self.assertEqual((plan['parameters']['rms_power_w'], plan['parameters']['impedance_ohms']), (100, 4))
        self.assertEqual(plan['parameters']['ported_tuning_hz'], 55)
        # What no longer fits the driver or its box is dropped.
        plan = la.design_limiter_plan(driver_preset='garage_pa_10', enclosure='sealed', amp_gain_db=32)
        self.assertEqual((plan['parameters']['ported_tuning_hz'], plan['filters']), (None, []))
        plan = la.design_limiter_plan('midrange', driver_preset='compression_tweeter_1in', amp_gain_db=32)
        self.assertIsNone(plan['parameters']['tweeter_hpf_hz'])

    def test_dac_presets(self):
        for name, preset in gain_staging.DAC_PRESETS.items():
            given = design(dac_preset=name)['parameters']
            self.assertEqual((given['dac_preset'], given['dac_level_source']), (name, 'dac_preset'))
            self.near(given['dac_max_vrms'], preset['max_vrms'])
        self.assertEqual(design()['parameters']['dac_preset'], 'consumer_2vrms')
        given = design(dac_preset='usb_dongle_1vrms', dac_max_vrms=3)['parameters']
        self.assertEqual((given['dac_max_vrms'], given['dac_level_source']), (3, 'dac_max_vrms'))

    def test_unknown_presets(self):
        for bad in ('other', '', 1, True, [], {}):
            self.refused(la.design_limiter_plan, driver_preset=bad, amp_gain_db=32)
            self.refused(design, dac_preset=bad)


class Voltages(Case):
    def test_rms_and_peak_limit(self):
        for power, impedance, rms in ((200, 8, 40), (100, 4, 20), (50, 2, 10), (2, 8, 4), (32, 32, 32)):
            for crest in (0, 6, 20):
                volts = design(power=power, impedance=impedance, crest_factor_db=crest)['voltages']
                self.near(volts['rms_limit_vrms'], rms)
                self.near(volts['peak_limit_v'], rms * 10 ** (crest / 20), 1e-6 * rms)
        for power, impedance in ((75, 6), (123.4, 5.3)):
            self.near(design(power=power, impedance=impedance)['voltages']['rms_limit_vrms'],
                      math.sqrt(power * impedance))

    def test_default_crest_factor(self):
        self.assertEqual(set(la.DRIVER_TYPES), set(CRESTS))
        for kind, crest in CRESTS.items():
            plan = design(kind, 200)
            self.assertEqual((plan['driver_type'], plan['parameters']['crest_factor_db']), (kind, crest))
            self.near(plan['voltages']['peak_limit_v'], 40 * 10 ** (crest / 20))

    def test_amplifier_rail(self):
        volts = design(amp_power_w=450, impedance=8)['voltages']
        self.assertEqual((volts['amp_max_vrms'], volts['amp_power_w']), (60, 450))
        volts = design(amp_max_vrms=20, impedance=8)['voltages']
        self.assertEqual((volts['amp_max_vrms'], volts['amp_power_w']), (20, 50))
        for given in ({'amp_power_w': 450, 'amp_max_vrms': 20}, {'amp_power_w': 50, 'amp_max_vrms': 60}):
            self.assertEqual(design(**given)['voltages']['amp_max_vrms'], 20)  # the lower one counts
        volts = design()['voltages']
        self.assertEqual((volts['amp_max_vrms'], volts['amp_power_w']), (None, None))

    def test_full_scale(self):
        volts = design(dac_max_vrms=2, amp_gain_db=20, amp_max_vrms=15)['voltages']
        self.near(volts['driver_full_scale_vrms'], 20)
        self.near(volts['driver_full_scale_after_clipping_vrms'], 15)


class Ceiling(Case):
    """0 dBFS is 2 Vrms * 10 = 20 Vrms at the driver in most of these."""

    def ceiling(self, power, **options):
        options = {'dac_max_vrms': 2, 'amp_gain_db': 20, 'safety_margin_db': 0, **options}
        return design(power=power, **options)['limiter']

    def test_thermal(self):
        limiter = self.ceiling(12.5)  # 10 Vrms: half of full scale is -6.0206 dB, rounded down
        # A square wave of the same peak heats 3.0103 dB more, so that much is kept also with a smaller margin.
        self.assertEqual((limiter['clip_limit'], limiter['binding_limit']), (-9.04, 'thermal'))
        self.near(limiter['levels_before_margin_db']['thermal_db'], -6.0206)
        for margin, ceiling in ((2, -9.04), (3, -9.04), (3.1, -9.13), (6, -12.03)):
            limiter = self.ceiling(12.5, safety_margin_db=margin)
            self.assertEqual((limiter['clip_limit'], limiter['rms_ceiling_dbfs']), (ceiling, ceiling))
            self.assertEqual(limiter['safety_margin_db'], margin)

    def test_peak(self):
        # Below a crest factor of 3.01 dB, a sine of the rated voltage already exceeds the peak limit.
        limiter = self.ceiling(12.5, crest_factor_db=0, safety_margin_db=1)
        self.assertEqual((limiter['clip_limit'], limiter['binding_limit']), (-10.04, 'peak'))
        self.near(limiter['levels_before_margin_db']['peak_db'], -9.0309)

    def test_amplifier(self):
        limiter = self.ceiling(12.5, amp_max_vrms=5, safety_margin_db=1)
        self.assertEqual((limiter['clip_limit'], limiter['binding_limit']), (-13.05, 'amplifier'))
        self.assertEqual((limiter['amp_ceiling_dbfs'], limiter['rms_ceiling_dbfs']), (-13.05, -9.04))

    def test_never_above_full_scale(self):
        plan = design(power=5000, dac_max_vrms=1, amp_gain_db=0)
        self.assertEqual(plan['limiter']['clip_limit'], 0.0)
        self.assertEqual(math.copysign(1, plan['limiter']['clip_limit']), 1)
        self.assertTrue(any('cannot reach the limit' in text for text in plan['warnings']))
        self.passes(plan)

    def test_lowest_level_minus_margin_rounded_down(self):
        for kind, power, gain, amp, margin, crest in itertools.product(
                la.DRIVER_TYPES, (5, 77, 1000), (20, 32.3), (None, 9, 70), (0, 1.7, 3), (None, 1, 12)):
            plan = design(kind, power, 6, amp_gain_db=gain, amp_max_vrms=amp, safety_margin_db=margin,
                          crest_factor_db=crest)
            limiter = plan['limiter']
            exact = min(level - (max(margin, 20 * math.log10(math.sqrt(2))) if name == 'thermal_db' else margin)
                        for name, level in limiter['levels_before_margin_db'].items())
            wanted = min(0, exact)
            self.assertLessEqual(limiter['clip_limit'], wanted + 1e-6)
            self.assertGreater(limiter['clip_limit'], wanted - .010001)
            self.assertEqual(limiter['clip_limit'], min(
                limiter['rms_ceiling_dbfs'], limiter['peak_ceiling_dbfs'], limiter['amp_ceiling_dbfs']))
            self.passes(plan)

    def test_margin(self):
        self.assertEqual(design()['parameters']['safety_margin_db'], 2)
        for bad in (-1e-9, -2, 24.1, None, *BAD_NUMBERS):
            self.assertIn('safety_margin_db', self.refused(design, safety_margin_db=bad))
        for margin, unusual in ((0, True), (1.5, False), (3, False), (3.1, True)):
            warnings = design(safety_margin_db=margin)['warnings']
            self.assertEqual(any('outside the usual' in text for text in warnings), unusual)

    def test_assumed_gain(self):
        plan = la.design_limiter_plan('woofer', 100, 8, amp_power_w=200)
        given = plan['parameters']
        self.assertEqual((given['amp_gain_db'], given['amp_gain_source']), (32, 'assumed'))
        self.assertIn('32.0 dB was assumed', plan['warnings'][0])
        self.assertTrue(any('only assumed' in text for text in self.passes(plan)['warnings']))
        # More than that is assumed if the amplifier could not reach its rated output otherwise.
        plan = la.design_limiter_plan('woofer', 100, 8, amp_max_vrms=100, dac_max_vrms=1)
        self.near(plan['parameters']['amp_gain_db'], 40)
        self.refused(la.design_limiter_plan, 'woofer', 100, 8, amp_max_vrms=100, dac_max_vrms=.01,
                     code='missing_parameter')
        self.refused(la.design_limiter_plan, 'woofer', 100, 8, code='missing_parameter')

    def test_amplifier_size(self):
        for power, part in ((201, 'only the limiter prevents damage'), (200, None), (50, None), (49, 'clips')):
            text = ' '.join(design(power=100, amp_power_w=power)['warnings'])
            self.assertEqual('only the limiter prevents damage' in text, power == 201)
            self.assertEqual('when pushed, it clips' in text, power == 49)
            if part:
                self.assertIn(part, text)

    def test_amplifier_of_exactly_twice_or_half_the_rating(self):
        for power, impedance in itertools.product((50, 60, 100, 200, 300, 500), (2, 3, 4, 6, 8, 16)):
            for factor in (2, .5):
                text = ' '.join(design(power=power, impedance=impedance, amp_power_w=factor * power)['warnings'])
                self.assertNotIn('only the limiter prevents damage', text)
                self.assertNotIn('when pushed, it clips', text)

    def test_worker_range(self):
        text = ' '.join(design(power=1, amp_gain_db=32)['warnings'])
        self.assertIn('-12 dBFS that the audio worker accepts', text)


class Highpass(Case):
    def test_enclosures(self):
        self.assertEqual(la.ENCLOSURES, ('sealed', 'ported', 'horn', 'open_baffle'))
        self.assertEqual(design()['enclosure'], 'sealed')
        for box in la.ENCLOSURES:
            plan = design(enclosure=box, ported_tuning_hz=40 if box == 'ported' else None)
            self.assertEqual(plan['enclosure'], box)
            self.assertEqual(len(plan['filters']), 1 if box == 'ported' else 0)
            self.assertEqual(any('hardly holds the cone' in text for text in plan['warnings']),
                             box in ('horn', 'open_baffle'))
            self.passes(plan)

    def test_ported_needs_a_tuning(self):
        self.assertIn('ported_tuning_hz', self.refused(design, enclosure='ported', code='missing_parameter'))
        for box in ('sealed', 'horn', 'open_baffle'):
            self.refused(design, enclosure=box, ported_tuning_hz=40)
        self.refused(design, 'tweeter', enclosure='ported', ported_tuning_hz=40)
        for bad in (0, 9.9, 200.1, *BAD_NUMBERS):
            self.refused(ported, ported_tuning_hz=bad)

    def test_subsonic_floor(self):
        # 0.75 * tuning, but never below 15 Hz; the filter that is added is rounded up to 0.1 Hz.
        for tuning, floor, added in ((10, 15, 15), (20, 15, 15), (24, 18, 18), (35, 26.25, 26.3), (40, 30, 30),
                                     (55, 41.25, 41.3), (200, 150, 150)):
            with self.subTest(tuning):
                plan = ported(ported_tuning_hz=tuning)
                entry = filter_by_name(plan)['subsonic_hpf']
                self.assertEqual((entry['freq_hz'], entry['min_freq_hz']), (added, floor))
                self.assertEqual((entry['required'], entry['enabled'], entry['order']), (True, True, 4))
                self.assertEqual(plan['parameters']['subsonic_hpf_hz'], added)
                self.assertTrue(any('the plan adds one' in text for text in plan['warnings']))
                self.passes(plan)
                accepted = ported(ported_tuning_hz=tuning, subsonic_hpf_hz=floor)
                self.assertEqual(filter_by_name(accepted)['subsonic_hpf']['freq_hz'], floor)
                self.assertFalse(any('the plan adds one' in text for text in accepted['warnings']))
                self.passes(accepted)
                self.assertIn(f'{floor:g} Hz', self.refused(
                    ported, ported_tuning_hz=tuning, subsonic_hpf_hz=floor - .01, code='hpf_too_low'))

    def test_optional_subsonic(self):
        entry = filter_by_name(design(subsonic_hpf_hz=15))['subsonic_hpf']
        self.assertEqual((entry['freq_hz'], entry['required']), (15, False))
        self.refused(design, subsonic_hpf_hz=14.9, code='hpf_too_low')
        for bad in (0, -20, 501, *BAD_NUMBERS):
            self.refused(design, subsonic_hpf_hz=bad)

    def test_tweeter(self):
        self.refused(la.design_limiter_plan, 'tweeter', 40, 8, amp_gain_db=26, code='tweeter_hpf_required')
        for freq in (1, 500, 799.9, math.nextafter(800, 0)):
            self.refused(design, 'tweeter', tweeter_hpf_hz=freq, code='hpf_too_low')
        for freq in (800, 800.0, 2500):
            plan = design('tweeter', tweeter_hpf_hz=freq)
            entry = filter_by_name(plan)['tweeter_hpf']
            self.assertEqual((entry['freq_hz'], entry['min_freq_hz'], entry['required']), (freq, 800, True))
            self.assertEqual(plan['camilladsp_preview']['filters']['tweeter_hpf'], {
                'type': 'BiquadCombo', 'parameters': {'type': 'LinkwitzRileyHighpass', 'freq': freq, 'order': 4}})
            self.passes(plan)
        for bad in (0, -1000, 20001, *BAD_NUMBERS):
            self.refused(design, 'tweeter', tweeter_hpf_hz=bad)

    def test_useless_highpass(self):
        plan = design('woofer', tweeter_hpf_hz=2000)
        self.assertEqual((plan['filters'], plan['parameters']['tweeter_hpf_hz']), ([], None))
        self.assertIn('no use here', ' '.join(plan['warnings']))
        plan = design('tweeter', subsonic_hpf_hz=30)
        self.assertEqual(list(filter_by_name(plan)), ['tweeter_hpf'])
        self.assertIn('no use here', ' '.join(plan['warnings']))


class Plan(Case):
    def test_every_plan_passes_its_audit_and_only_cuts(self):
        for kind, box, power, impedance in itertools.product(la.DRIVER_TYPES, la.ENCLOSURES, (1, 60, 2000), (2, 8, 32)):
            if kind == 'tweeter' and box == 'ported':
                continue
            with self.subTest((kind, box, power, impedance)):
                plan = design(kind, power, impedance, enclosure=box, ported_tuning_hz=40 if box == 'ported' else None,
                              amp_power_w=300)
                self.passes(plan)
                self.assertTrue(plan['limiter']['enabled'])
                self.assertEqual(json.loads(json.dumps(plan, allow_nan=False)), plan)
                preview = plan['camilladsp_preview']
                names = preview['pipeline'][0]['names']
                self.assertEqual(names, list(preview['filters']))
                self.assertEqual(names[-1], 'protect_limiter')
                for name, entry in preview['filters'].items():
                    if name == 'protect_limiter':
                        self.assertEqual(entry, {'type': 'Limiter', 'parameters': {
                            'clip_limit': plan['limiter']['clip_limit'], 'soft_clip': False}})
                        self.assertLessEqual(entry['parameters']['clip_limit'], 0)
                    else:
                        self.assertEqual(entry['type'], 'BiquadCombo')
                        self.assertTrue(entry['parameters']['type'].endswith('Highpass'))
                        self.assertNotIn('gain', entry['parameters'])

    def test_applied_is_false_everywhere(self):
        plan = ported(sensitivity_db=90)
        reports = (plan, la.simulate_protection_margin(plan, digital_drive_dbfs=-3), la.audit_limiter_plan(plan),
                   la.audit_limiter_plan(None))
        for report in reports:
            self.assertIs(report['applied'], False)
            self.assertTrue(all(value is False for value in applied_values(report)))
        self.assertEqual(len(list(applied_values(plan))), 2)

    def test_timing(self):
        for kind in la.DRIVER_TYPES:
            timing = design(kind)['limiter']['timing']
            self.assertTrue(all(timing[f'{name}_ms'] > 0 for name in ('lookahead', 'attack', 'release')))
        self.assertLess(design('tweeter')['limiter']['timing']['release_ms'],
                        design('subwoofer')['limiter']['timing']['release_ms'])

    def test_missing_fields(self):
        complete = {'driver_type': 'woofer', 'rms_power_w': 100, 'impedance_ohms': 8, 'amp_gain_db': 32}
        la.design_limiter_plan(**complete)
        for field in complete:
            given = {**complete, field: None}
            part = 'amplifier' if field == 'amp_gain_db' else field
            self.assertIn(part, self.refused(la.design_limiter_plan, code='missing_parameter', **given))
            self.assertIn(part, self.refused(la.simulate_protection_margin, code='missing_parameter',
                                             digital_drive_dbfs=-6, **given))

    def test_bad_values(self):
        fields = ('rms_power_w', 'impedance_ohms', 'sensitivity_db', 'amp_power_w', 'amp_gain_db', 'amp_max_vrms',
                  'dac_max_vrms', 'crest_factor_db')
        complete = {'driver_type': 'woofer', 'rms_power_w': 100, 'impedance_ohms': 8, 'amp_gain_db': 32}
        for field, bad in itertools.product(fields, (-1, *BAD_NUMBERS)):
            with self.subTest((field, bad if not isinstance(bad, int) else type(bad))):
                given = {**complete, field: bad}
                self.assertIn(field, self.refused(la.design_limiter_plan, **given))
                self.assertIn(field, self.refused(la.simulate_protection_margin, digital_drive_dbfs=-6, **given))
        for field in ('driver_type', 'enclosure'):
            for bad in ('other', '', 'Woofer', 1, True, NAN, [], {}):
                self.assertIn(field, self.refused(la.design_limiter_plan, **{**complete, field: bad}))

    def test_ranges(self):
        for field, low, high in (('impedance', 2, 32), ('power', .01, 20000), ('crest_factor_db', 0, 24),
                                 ('amp_gain_db', 0, 60), ('amp_max_vrms', .1, 1000), ('sensitivity_db', 40, 130)):
            for value in (low, high):
                self.passes(design(**{field: value}))
            for value in (low - .001, high + .001):
                self.refused(design, **{field: value})


class Simulation(Case):
    """100 W into 8 ohm; 0 dBFS is 20 Vrms, 50 W, with a gain of 20 dB and 2 Vrms from the DAC."""

    def simulate(self, drive=-6, plan=None, **options):
        if plan is None:
            plan = design(amp_gain_db=20, dac_max_vrms=2)
        return la.simulate_protection_margin(plan, digital_drive_dbfs=drive, **options)

    def test_below_the_ceiling(self):
        report = self.simulate(-20)
        self.near(report['thermal']['driver_vrms'], 2)
        self.near(report['thermal']['power_w'], .5)
        self.near(report['thermal']['power_pct_of_rating'], .5)
        self.near(report['thermal']['headroom_db'], 10 * math.log10(200))
        self.near(report['peak']['driver_peak_v'], 2 * math.sqrt(2))
        self.near(report['peak']['headroom_db'],
                  20 * math.log10(math.sqrt(800) * 10 ** (9 / 20) / (2 * math.sqrt(2))))
        self.assertEqual((report['limiter']['gain_reduction_db'], report['limiter']['limiting']), (0, False))
        self.assertTrue(report['thermal']['within_rating'] and report['peak']['within_limit'])
        self.assertTrue(report['plan_audit']['ok'])

    def test_gain_reduction_and_headroom(self):
        plan = design(power=12.5, amp_gain_db=20, dac_max_vrms=2, safety_margin_db=2)
        self.assertEqual(plan['limiter']['clip_limit'], -9.04)
        for drive, reduction in ((-20, 0), (-9.04, 0), (-9, .04), (-3, 6.04), (0, 9.04)):
            limiter = self.simulate(drive, plan)['limiter']
            self.near(limiter['gain_reduction_db'], reduction)
            self.near(limiter['headroom_margin_db'], -9.04 - drive)
            self.assertIs(limiter['limiting'], reduction > 0)
        report = self.simulate(0, plan)
        self.near(report['peak']['driver_peak_v'], 20 * math.sqrt(2) * 10 ** (-9.04 / 20))
        self.near(report['thermal']['power_without_limiter_w'], 50)
        self.assertIn('takes off 9.04 dB', ' '.join(report['warnings']))

    def test_clamped_sine(self):
        """The heat of a sine with its peaks cut off agrees with numerical integration."""
        steps = 20000
        for sine, limit in ((1, 1), (1, 2), (1, .9), (1, .5), (3, .1), (10, .01)):
            square = sum(min(abs(math.sqrt(2) * sine * math.sin(math.pi * (index + .5) / steps)),
                             math.sqrt(2) * limit) ** 2 for index in range(steps)) / steps
            self.near(la._clamped_vrms(sine, limit), math.sqrt(square), 1e-5)
        self.near(la._clamped_vrms(1, 1e-6), math.sqrt(2) * 1e-6, 1e-12)  # a square wave

    def test_square_wave_heat(self):
        plan = design(power=1, amp_gain_db=32, safety_margin_db=0)
        self.assertTrue(self.simulate(0, plan)['thermal']['within_rating'])
        plan['limiter']['clip_limit'] = plan['limiter']['levels_before_margin_db']['thermal_db']
        report = self.simulate(0, plan)
        self.assertFalse(report['plan_audit']['ok'])
        self.assertGreater(report['thermal']['power_pct_of_rating'], 150)
        self.assertLess(report['thermal']['power_pct_of_rating'], 200)  # at most 3.01 dB more
        self.assertFalse(report['thermal']['within_rating'])
        self.assertIn('clamped peaks heat more', ' '.join(report['warnings']))
        plan = design(power=1, amp_gain_db=32, safety_margin_db=3.1)
        self.assertTrue(self.simulate(0, plan)['thermal']['within_rating'])

    def test_amplifier_clips(self):
        plan = design(amp_gain_db=20, dac_max_vrms=2, amp_max_vrms=10)
        self.assertFalse(self.simulate(0, plan)['amplifier']['clips'])  # the limiter keeps it out of clipping
        plan['limiter']['enabled'] = False
        report = self.simulate(0, plan)
        self.assertTrue(report['amplifier']['clips'])
        self.near(report['peak']['driver_peak_v'], 10 * math.sqrt(2))
        self.assertIn('The amplifier clips.', report['warnings'])

    def test_unprotected_plan(self):
        plan = design(power=12.5, amp_gain_db=20, dac_max_vrms=2, crest_factor_db=3.0103)
        plan['limiter']['enabled'] = False
        report = self.simulate(0, plan)
        self.near(report['thermal']['power_w'], 50)
        self.near(report['thermal']['headroom_db'], -6.0206)
        self.near(report['peak']['headroom_db'], -6.0206, 1e-4)
        self.assertEqual((report['limiter']['enabled'], report['limiter']['headroom_margin_db']), (False, None))
        self.assertFalse(report['thermal']['within_rating'] or report['peak']['within_limit'])
        self.assertFalse(report['plan_audit']['ok'])
        text = ' '.join(report['warnings'])
        for part in ('fails its safety audit', 'limiter is not enabled', '400 % of its rating', 'peaks exceed'):
            self.assertIn(part, text)

    def test_ported_unloading(self):
        def risks(plan):
            excursion = self.simulate(-10, plan, test_frequencies_hz=[20, 39, 40, 100])['excursion']
            return excursion, [band['excursion_risk'] for band in excursion['frequency_bands']]

        plan = ported()
        excursion, found = risks(plan)
        self.assertEqual((excursion['protected'], excursion['unloading_risk'], excursion['min_hpf_hz']),
                         (True, False, 30))
        self.assertEqual(found, ['low', 'moderate', 'low', 'low'])
        for broken in (with_value(plan, ('filters',), []), with_value(plan, ('filters', 0, 'freq_hz'), 20),
                       with_value(plan, ('filters', 0, 'enabled'), False)):
            excursion, found = risks(broken)
            self.assertEqual((excursion['protection_required'], excursion['protected'], excursion['unloading_risk']),
                             (True, False, True))
            self.assertEqual(found, ['high', 'high', 'low', 'low'])
            self.assertIn('unloaded', ' '.join(self.simulate(-10, broken)['warnings']))

    def test_other_drivers(self):
        excursion = self.simulate()['excursion']
        self.assertEqual((excursion['protection_required'], excursion['unloading_risk'], excursion['tweeter_risk']),
                         (False, False, False))
        plan = design('tweeter')
        excursion = self.simulate(-10, plan)['excursion']
        self.assertEqual((excursion['protected'], excursion['min_hpf_hz']), (True, 800))
        report = self.simulate(-10, with_value(plan, ('filters',), []), test_frequencies_hz=[500, 5000])
        self.assertEqual([band['excursion_risk'] for band in report['excursion']['frequency_bands']], ['high', 'low'])
        self.assertIs(report['excursion']['tweeter_risk'], True)
        self.assertIn('destroy the tweeter', ' '.join(report['warnings']))

    def test_highpass_attenuation(self):
        # Butterworth is 3.01 dB down at the corner, Linkwitz-Riley 6.02 dB; far below both fall by 24 dB per octave.
        for plan, corner, at_corner in ((ported(), 30, -3.0103), (design('tweeter'), 2000, -6.0206)):
            bands = self.simulate(-20, plan, test_frequencies_hz=[corner / 20, corner / 10, corner])['excursion'][
                'frequency_bands']
            self.near(bands[2]['hpf_attenuation_db'], at_corner)
            self.near(bands[1]['hpf_attenuation_db'] - bands[0]['hpf_attenuation_db'], 24.0824, 2e-2)
        full = self.simulate(-20, ported())['thermal']['power_w']
        band = self.simulate(-20, ported(), test_frequencies_hz=[30])['excursion']['frequency_bands'][0]
        self.near(band['power_w'], full / 2)

    def test_target_spl(self):
        plan = design(amp_gain_db=20, dac_max_vrms=2, sensitivity_db=90)
        # 100 dB at 2 m is 106.02 dB at 1 m: 16.02 dB above 1 W, 40 W.
        report = la.simulate_protection_margin(plan, target_spl_db=100, distance_m=2)
        self.near(report['drive']['target']['required_power_w'], 40)
        self.near(report['drive']['digital_drive_dbfs'], 10 * math.log10(40 / 50))
        self.assertEqual(report['drive']['source'], 'target_spl_db')
        self.assertTrue(report['drive']['target']['reachable_at_full_scale'])
        self.near(report['thermal']['power_w'], 40)
        self.assertEqual(report['spl'], {'spl_db': 100.0, 'distance_m': 2.0})

        report = la.simulate_protection_margin(plan, target_spl_db=120, distance_m=2)
        self.assertEqual((report['drive']['digital_drive_dbfs'], report['drive']['target']['reachable_at_full_scale']),
                         (0, False))
        self.assertIn('cannot be reached', ' '.join(report['warnings']))
        loud = design(power=12.5, amp_gain_db=20, dac_max_vrms=2, sensitivity_db=90)
        report = la.simulate_protection_margin(loud, target_spl_db=104, distance_m=1)
        self.assertLess(report['spl']['spl_db'], 104)
        self.assertIn('not reached cleanly', ' '.join(report['warnings']))

    def test_target_needs_more(self):
        plan = design(sensitivity_db=90)
        self.refused(la.simulate_protection_margin, plan, target_spl_db=90, code='missing_parameter')
        self.refused(la.simulate_protection_margin, design(), target_spl_db=90, distance_m=2, code='missing_parameter')
        self.refused(la.simulate_protection_margin, plan)
        self.refused(la.simulate_protection_margin, plan, digital_drive_dbfs=-6, target_spl_db=90, distance_m=2)
        for bad in (-1, 181, *BAD_NUMBERS):
            self.refused(la.simulate_protection_margin, plan, target_spl_db=bad, distance_m=2)
        for bad in (0, -1, 1001, *BAD_NUMBERS):
            self.refused(la.simulate_protection_margin, plan, target_spl_db=90, distance_m=bad)

    def test_refused_drive(self):
        for bad in (1e-9, 3, -201, *BAD_NUMBERS):
            self.assertIn('digital_drive_dbfs', self.refused(self.simulate, bad))
        self.simulate(0)
        self.simulate(-200)

    def test_refused_frequencies(self):
        for bad in ([], [0], [40001], 100, 'x', {}, [100] * 257, [[100]], *([value] for value in BAD_NUMBERS)):
            self.refused(self.simulate, test_frequencies_hz=bad)

    def test_plan_or_parameters(self):
        options = {'driver_preset': 'garage_pa_10', 'amp_gain_db': 32}
        plan = la.design_limiter_plan(**options)
        expected = self.simulate(-6, plan)
        self.assertEqual(la.simulate_protection_margin(digital_drive_dbfs=-6, **options), expected)
        self.assertEqual(self.simulate(-6, {'ok': True, 'applied': False, 'plan': plan}), expected)
        self.assertEqual(json.loads(json.dumps(expected, allow_nan=False)), expected)
        self.refused(self.simulate, -6, plan, amp_gain_db=20)
        self.refused(la.simulate_protection_margin, digital_drive_dbfs=-6, boost_db=3)

    def test_unreadable_plan(self):
        plan = ported()
        for bad in ([], 'plan', 1, {}, *(without(plan, (key,)) for key in (
                'driver_type', 'enclosure', 'parameters', 'limiter', 'filters')),
                *(with_value(plan, ('limiter', 'clip_limit'), value) for value in (1, None, *BAD_NUMBERS)),
                *(with_value(plan, ('parameters', 'rms_power_w'), value) for value in (0, None, *BAD_NUMBERS))):
            self.refused(self.simulate, -6, bad, code='invalid_plan')

    def test_extreme_plans_do_not_crash(self):
        plan = ported()
        self.assertIn('amp_max_vrms', self.refused(
            self.simulate, -6, with_value(plan, ('parameters', 'amp_max_vrms'), 1e-300), code='invalid_plan'))
        report = self.simulate(-6, with_value(plan, ('filters', 0, 'freq_hz'), 5e-324))
        self.assertTrue(report['excursion']['unloading_risk'])
        self.assertFalse(report['plan_audit']['ok'])


class Audit(Case):
    def setUp(self):
        self.good, self.tweeter = ported(), design('tweeter')

    def preview_filter(self, kind, parameters, plan=None):
        """The plan with one more filter in front of the others."""
        plan = copy.deepcopy(self.good if plan is None else plan)
        plan['camilladsp_preview']['filters']['extra'] = {'type': kind, 'parameters': parameters}
        plan['camilladsp_preview']['pipeline'][0]['names'].insert(0, 'extra')
        return plan

    def test_report(self):
        report = self.passes(self.good)
        self.assertEqual([check['name'] for check in report['checks']], list(la.CHECKS))
        applicable = {check['name']: check['applicable'] for check in report['checks']}
        self.assertEqual((applicable['subsonic_hpf'], applicable['tweeter_hpf'], applicable['digital_drive']),
                         (True, False, False))
        self.passes({'ok': True, 'applied': False, 'plan': self.good})
        self.passes(json.loads(json.dumps(self.good)))

    def test_not_a_dict(self):
        for bad in (None, [], [self.good], 'plan', b'{}', 1, 0.5, True, NAN, object(), {1}):
            self.assertEqual(self.fails(bad, 'structure')['violations'], ['the plan must be a dict'])

    def test_missing_fields(self):
        self.fails({}, 'structure')
        for path, check in ((('driver_type',), 'structure'), (('enclosure',), 'structure'),
                            (('parameters',), 'structure'), (('limiter',), 'structure'), (('filters',), 'structure'),
                            (('applied',), 'not_applied'), (('camilladsp_preview', 'applied'), 'not_applied'),
                            (('camilladsp_preview', 'filters'), 'structure'),
                            (('camilladsp_preview', 'pipeline'), 'structure'),
                            (('limiter', 'enabled'), 'limiter'), (('limiter', 'clip_limit'), 'limiter'),
                            (('parameters', 'rms_power_w'), 'parameters'),
                            (('parameters', 'impedance_ohms'), 'parameters'),
                            (('parameters', 'dac_max_vrms'), 'parameters'),
                            (('parameters', 'amp_gain_db'), 'parameters'),
                            (('parameters', 'ported_tuning_hz'), 'subsonic_hpf')):
            with self.subTest(path):
                self.fails(without(self.good, path), check, path[-1])
        report = self.passes(without(self.good, ('camilladsp_preview',)))
        self.assertTrue(any('no configuration was checked' in text for text in report['warnings']))

    def test_applied(self):
        for bad in (True, None, 0, 1, 'false', [], {}):
            self.fails(with_value(self.good, ('applied',), bad), 'not_applied')
            self.fails(with_value(self.good, ('camilladsp_preview', 'applied'), bad), 'not_applied')
            self.fails(with_value(self.good, ('notes',), [{'applied': bad}]), 'not_applied', 'notes[0].applied')
            self.fails({'applied': bad, 'plan': self.good}, 'not_applied')

    def test_bad_numbers(self):
        for path in (('limiter', 'clip_limit'), ('limiter', 'rms_ceiling_dbfs'), ('parameters', 'rms_power_w'),
                     ('parameters', 'impedance_ohms'), ('parameters', 'dac_max_vrms'), ('parameters', 'amp_gain_db'),
                     ('parameters', 'amp_max_vrms'), ('parameters', 'safety_margin_db'),
                     ('parameters', 'crest_factor_db'), ('parameters', 'ported_tuning_hz'),
                     ('voltages', 'rms_limit_vrms'), ('filters', 0, 'freq_hz'),
                     (*PREVIEW, 'protect_limiter', 'parameters', 'clip_limit'),
                     (*PREVIEW, 'subsonic_hpf', 'parameters', 'freq')):
            for bad in BAD_NUMBERS:
                with self.subTest((path, type(bad))):
                    self.assertFalse(la.audit_limiter_plan(with_value(self.good, path, bad))['ok'])
        for bad in (NAN, INF, -INF, 10 ** 400):
            self.fails(with_value(self.good, ('notes',), {'deep': [[bad]]}), 'finite_numbers', 'notes.deep[0][0]')

    def test_limiter_disabled(self):
        for bad in (False, None, 1, 'true'):
            self.fails(with_value(self.good, ('limiter', 'enabled'), bad), 'limiter', 'cannot be switched off')
        self.fails(with_value(self.good, ('limiter', 'type'), 'Compressor'), 'limiter')
        self.fails(with_value(self.good, ('camilladsp_preview', 'pipeline', 0, 'bypassed'), True), 'limiter')

    def test_ceiling(self):
        for bad in (1e-9, .1, 6):
            self.fails(with_value(self.good, ('limiter', 'clip_limit'), bad), 'limiter', 'at most 0 dBFS')
            self.fails(with_value(self.good, (*PREVIEW, 'protect_limiter', 'parameters', 'clip_limit'), bad), 'limiter')
        self.fails(with_value(self.good, ('zones',), [{'peak_ceiling_dbfs': 1}]), 'limiter', 'zones[0]')
        # 100 W into 8 ohm at 79.62 Vrms full scale: the driver takes -8.99 dBFS.
        self.fails(with_value(self.good, ('limiter', 'clip_limit'), -8.9), 'driver_limit', '-8.99 dBFS')
        self.fails(with_value(self.good, ('limiter', 'rms_ceiling_dbfs'), -8.9), 'driver_limit')
        self.fails(with_value(self.good, (*PREVIEW, 'protect_limiter', 'parameters', 'clip_limit'), -10.9), 'limiter',
                   'higher than limiter.clip_limit')
        self.fails(with_value(self.good, ('limiter', 'clip_limit'), -9.5), 'driver_limit',
                   'is only 0.51 dB below the limit of the driver, less than the safety margin of 2 dB')

    def test_changed_parameters(self):
        for field, value in (('rms_power_w', 10), ('impedance_ohms', 2), ('dac_max_vrms', 10), ('amp_gain_db', 50)):
            self.fails(with_value(self.good, ('parameters', field), value), 'driver_limit')
        self.fails(with_value(self.good, ('voltages', 'rms_limit_vrms'), 100), 'driver_limit', 'does not follow')
        self.fails(with_value(self.good, ('voltages',), []), 'structure')

    def test_invalid_ratings(self):
        for field, values in (('impedance_ohms', (0, -8, 1.9, 33)), ('rms_power_w', (0, -100, 20001)),
                              ('amp_max_vrms', (0, -1, 1e-300, 1001)), ('safety_margin_db', (-1, 25))):
            for value in values:
                self.fails(with_value(self.good, ('parameters', field), value), 'parameters', field)

    def test_gain_anywhere(self):
        for path in (('gain_db',), ('makeup_gain',), ('limiter', 'boost_db'), ('parameters', 'digital_trim_db'),
                     ('zones',), ('filters', 0, 'gain_db')):
            for bad in (.01, 6, NAN, True, '3', None):
                value = [{'nested': {'gain': bad}}] if path == ('zones',) else bad
                self.fails(with_value(self.good, path, value), 'zero_gain')
        self.fails(with_value(self.good, ('gains',), {'left': [0, 3]}), 'zero_gain', 'gains.left[1]')
        self.passes(with_value(self.good, ('gain_db',), -3))

    def test_preview_gain(self):
        for gain, ok in ((-6, True), (0, True), (.1, False), (6, False), (NAN, False), (True, False), ('-3', False)):
            for kind, parameters in (('Gain', {'gain': gain}),
                                     ('Biquad', {'type': 'Peaking', 'freq': 100, 'q': 1, 'gain': gain})):
                plan = self.preview_filter(kind, parameters)
                if ok:
                    self.passes(plan)
                else:
                    self.fails(plan, 'zero_gain', 'extra.parameters.gain')
        for kind, parameters in (('Gain', {}), ('Biquad', {'type': 'Peaking', 'freq': 100, 'q': 1})):
            self.fails(self.preview_filter(kind, parameters), 'zero_gain', 'has no gain')
        self.fails(self.preview_filter('Gain', {'gain': -1, 'scale': 'linear'}), 'zero_gain', 'must be dB')
        self.passes(self.preview_filter('Gain', {'gain': -1, 'scale': 'dB'}))

    def test_unknown_filters(self):
        for kind, parameters in (('Conv', {'type': 'Raw'}), ('Loudness', {}), ('Volume', {}), ('Other', {}),
                                 ('Biquad', {'type': 'Free', 'b0': 4}), ('Biquad', {'type': 'LinkwitzTransform'}),
                                 ('Biquad', {}), ('Biquad', {'type': 'Lowshelf', 'freq': 100, 'gain': -3}),
                                 ('Biquad', {'type': ['Highpass']}), ('BiquadCombo', {'type': 'FivePointPeq'})):
            self.fails(self.preview_filter(kind, parameters), 'zero_gain', 'cannot be shown to only cut')
        for entry in (None, [], 'Limiter', {}, {'type': 'Gain'}, {'parameters': {}}, {'type': 1, 'parameters': {}}):
            self.fails(with_value(self.good, (*PREVIEW, 'extra'), entry), 'structure')

    def test_high_q(self):
        for kind in ('Highpass', 'Lowpass'):
            for q, ok in ((.5, True), (.7071, True), (.7072, True), (.7073, False), (1.0, False), (1.5, False), (1.51, False), (10, False), (0, False), (-1, False),
                          (None, False), (NAN, False), (True, False)):
                plan = self.preview_filter('Biquad', {'type': kind, 'freq': 50, 'q': q})
                if ok:
                    self.passes(plan)
                else:
                    self.fails(plan, 'zero_gain', 'boosts at the corner')

    def test_ported_highpass(self):
        self.fails(with_value(self.good, ('filters',), []), 'subsonic_hpf', 'needs a high-pass of at least 30 Hz')
        for path in (('filters', 0, 'freq_hz'), ('parameters', 'subsonic_hpf_hz'),
                     (*PREVIEW, 'subsonic_hpf', 'parameters', 'freq')):
            self.fails(with_value(self.good, path, 29.9), 'subsonic_hpf', '30 Hz')
        self.fails(with_value(self.good, ('camilladsp_preview', 'pipeline', 0, 'names'), ['protect_limiter']),
                   'subsonic_hpf')
        # A higher tuning than the filter was made for, and one so low that 15 Hz counts.
        self.fails(with_value(self.good, ('parameters', 'ported_tuning_hz'), 60), 'subsonic_hpf', '45 Hz')
        low = ported(ported_tuning_hz=12)
        self.fails(with_value(low, ('filters', 0, 'freq_hz'), 14.9), 'subsonic_hpf', '15 Hz')
        self.fails(with_value(self.good, ('enclosure',), 'sealed'), 'structure', 'contradicts the enclosure')

    def test_tweeter_highpass(self):
        self.passes(self.tweeter)
        self.passes(design('tweeter', tweeter_hpf_hz=800))
        self.fails(with_value(self.tweeter, ('filters',), []), 'tweeter_hpf', 'at least 800 Hz')
        for path in (('filters', 0, 'freq_hz'), ('parameters', 'tweeter_hpf_hz'),
                     (*PREVIEW, 'tweeter_hpf', 'parameters', 'freq')):
            for freq in (100, 799.9):
                self.fails(with_value(self.tweeter, path, freq), 'tweeter_hpf', '800 Hz')
        self.fails(with_value(self.good, ('driver_type',), 'tweeter'), 'tweeter_hpf')

    def test_weak_highpass(self):
        for path, value in ((('filters', 0, 'enabled'), False), (('filters', 0, 'order'), 1),
                            (('filters', 0, 'order'), True), (('filters', 0, 'type'), 'lowpass'),
                            (('filters', 0), None), (('filters', 0), {})):
            for plan, check in ((self.good, 'subsonic_hpf'), (self.tweeter, 'tweeter_hpf')):
                self.fails(with_value(plan, path, value), 'structure')
                self.fails(with_value(plan, path, value), check)
        for plan, name, check in ((self.good, 'subsonic_hpf', 'subsonic_hpf'),
                                  (self.tweeter, 'tweeter_hpf', 'tweeter_hpf')):
            for parameters in ({'type': 'ButterworthLowpass', 'freq': 3000, 'order': 4},
                               {'type': 'ButterworthHighpass', 'freq': 3000, 'order': 1}):
                self.fails(with_value(plan, (*PREVIEW, name, 'parameters'), parameters), check)

    def test_pipeline(self):
        step = self.good['camilladsp_preview']['pipeline'][0]
        for pipeline, check in (([{**step, 'names': step['names'][::-1]}], 'limiter'),
                                ([{**step, 'names': ['subsonic_hpf']}], 'limiter'),
                                ([{**step, 'names': []}], 'limiter'), ([step, {**step, 'channels': [1], 'names': []}],
                                                                       'limiter'),
                                ([], 'structure'), (['step'], 'structure'), ([{**step, 'type': 'Mixer'}], 'structure'),
                                ([{**step, 'channels': []}], 'structure'),
                                ([{**step, 'channels': [True]}], 'structure'),
                                ([{**step, 'names': ['gone', 'protect_limiter']}], 'structure')):
            self.fails(with_value(self.good, ('camilladsp_preview', 'pipeline'), pipeline), check)
        self.passes(with_value(self.good, ('camilladsp_preview', 'pipeline'), [
            {**step, 'names': ['subsonic_hpf']}, {**step, 'names': ['protect_limiter']}]))

    def test_digital_drive(self):
        self.assertTrue(self.passes(self.good, digital_drive_dbfs=0)['checks'][-1]['applicable'])
        for bad in (.1, *BAD_NUMBERS):
            self.fails(self.good, 'digital_drive', digital_drive_dbfs=bad)
            self.fails(with_value(self.good, ('digital_drive_dbfs',), bad), 'digital_drive')

    def test_deep_large_and_recursive(self):
        deep = []
        for _ in range(100_000):
            deep = [deep]
        circle = {}
        circle['self'] = circle
        for value in (deep, circle, [0] * 100_001):
            report = self.fails({**self.good, 'notes': value}, 'structure', 'could not be read completely')
            self.assertFalse(any(check['ok'] for check in report['checks']))
        # Taking the list apart from the outside spares the interpreter a deep recursion.
        while deep:
            deep = deep.pop()

    def test_many_findings_are_cut_off(self):
        report = self.fails({**self.good, 'gains': [1] * 500}, 'zero_gain')
        self.assertLessEqual(len(report['violations']), la.MAX_FINDINGS)

    def test_never_raises(self):
        class Broken(dict):
            def get(self, *args):
                raise RuntimeError('broken')

        self.fails(Broken(), 'structure', 'RuntimeError')

        def paths(value, path=()):
            if path:
                yield path
            items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
            for key, item in items:
                yield from paths(item, (*path, key))

        junk = (None, True, -1, 10 ** 400, NAN, '', 'x', [], {}, [None], {'type': []}, {1: 2}, object())
        for plan in (self.good, self.tweeter):
            for path in paths(plan):
                for report in (la.audit_limiter_plan(without(plan, path)),
                               *(la.audit_limiter_plan(with_value(plan, path, value)) for value in junk)):
                    self.assertIs(type(report['ok']), bool)
                    self.assertEqual(report['ok'], not report['violations'])
                    self.assertIs(report['applied'], False)

    def test_input_is_not_changed(self):
        before = copy.deepcopy(self.good)
        la.audit_limiter_plan(self.good)
        la.simulate_protection_margin(self.good, digital_drive_dbfs=-6)
        self.assertEqual(self.good, before)


class SquareWaveHeat(Case):
    """A clamp turns what is driven far above the ceiling into a square wave, 3.01 dB hotter than a sine."""

    def audit(self, plan):
        return la.audit_limiter_plan(copy.deepcopy(plan))

    def test_a_stated_margin_of_3_1_db_or_more_is_enforced(self):
        for margin in (3.1, 6):
            with self.subTest(margin=margin):
                plan = design(power=12.5, amp_gain_db=20, dac_max_vrms=2, safety_margin_db=margin)
                self.passes(plan)
                thermal = plan['limiter']['levels_before_margin_db']['thermal_db']
                plan = with_value(plan, ('limiter', 'clip_limit'), thermal)
                for entry in plan['camilladsp_preview']['filters'].values():
                    if entry['type'] == 'Limiter':
                        entry['parameters']['clip_limit'] = thermal
                self.fails(plan, 'driver_limit', 'square wave')

    @staticmethod
    def at(plan, ceiling, margin):
        """The plan with this ceiling wherever it is stated, and this stated margin; None leaves the margin out."""
        plan = with_value(plan, ('limiter', 'clip_limit'), ceiling)
        plan['limiter']['rms_ceiling_dbfs'] = ceiling
        plan['camilladsp_preview']['filters']['protect_limiter']['parameters']['clip_limit'] = ceiling
        plan['parameters']['safety_margin_db'] = margin
        return plan if margin is not None else without(plan, ('parameters', 'safety_margin_db'))

    def test_no_stated_margin_makes_an_overload_pass(self):
        plan = la.design_limiter_plan('woofer', 200, 8, amp_gain_db=32, amp_power_w=1000, dac_max_vrms=2.0)
        for ceiling, share in ((-5.98, 200), (-7.98, 126), (-8.9, 102)):
            for margin in (0, None, 1.5, 2, 3, 3.5, 24):
                with self.subTest(ceiling=ceiling, margin=margin):
                    self.fails(self.at(plan, ceiling, margin), 'driver_limit', f'a square wave with {share} %')
        for margin in (0, None, 2, 3):
            self.passes(self.at(plan, -8.99, margin))

    def test_a_stated_margin_is_enforced(self):
        plan = design(power=12.5, amp_gain_db=20, dac_max_vrms=2, safety_margin_db=0)  # the driver takes -6.02 dBFS
        self.passes(self.at(plan, -12.03, 6))
        self.fails(self.at(plan, -11.9, 6), 'driver_limit', 'less than the safety margin of 6 dB')
        self.passes(self.at(plan, -11.9, 5.5))
        # Also of the peak limit, where the heat alone would allow more, and with an assumed one if none is stated.
        peak = design(power=12.5, amp_gain_db=20, dac_max_vrms=2, crest_factor_db=0, safety_margin_db=1)
        self.fails(self.at(peak, -9.5, 1), 'driver_limit', 'less than the safety margin of 1 dB')
        self.fails(self.at(peak, -10.04, None), 'driver_limit', 'less than the assumed safety margin of 1.5 dB')
        self.passes(self.at(peak, -10.04, 1))

    def test_every_design_survives_full_drive(self):
        for kind, power, gain, amp, margin in itertools.product(
                la.DRIVER_TYPES, (5, 77, 1000), (20, 32.3, 45), (None, 9, 30, 70), (0, 1.7, 2, 3, 6)):
            with self.subTest((kind, power, gain, amp, margin)):
                plan = design(kind, power, 6, amp_gain_db=gain, amp_max_vrms=amp, safety_margin_db=margin)
                report = la.simulate_protection_margin(plan, digital_drive_dbfs=0)
                self.assertTrue(report['thermal']['within_rating'] and report['plan_audit']['ok'])

    def test_a_design_says_that_it_stays_lower_than_its_margin(self):
        for margin, said in ((0, True), (2, True), (3.1, False)):
            plan = design(power=12.5, amp_gain_db=20, dac_max_vrms=2, safety_margin_db=margin)
            self.assertEqual(any('3.01 dB below the thermal limit' in text for text in plan['recommendations']), said)
            self.assertIn(f'with a margin of {"3.1" if margin == 3.1 else "3.01"} dB', '\n'.join(la._format_plan(plan)))

    def test_the_ratings_of_a_plan_are_said_to_be_unverified(self):
        report = self.passes(design(power=12.5, amp_gain_db=20, dac_max_vrms=2))
        self.assertTrue(any('ratings are those the plan states' in text for text in report['warnings']))

    def test_resonant_highpasses_do_not_add_up(self):
        plan = copy.deepcopy(ported())
        preview = plan['camilladsp_preview']
        for index in range(8):
            preview['filters'][f'hp{index}'] = {'type': 'Biquad', 'parameters': {
                'type': 'Highpass', 'freq': 55.0, 'q': 1.5}}
            preview['pipeline'][0]['names'].insert(0, f'hp{index}')
        self.fails(plan, 'zero_gain', 'boosts at the corner')


class Command(Case):
    PA = ('--driver-preset', 'garage_pa_10', '--amp-gain-db', 32)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def file(self, value):
        path = self.directory / f'plan-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    @staticmethod
    def start(argv):
        return subprocess.run(
            [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'limiter',
             *map(str, argv)], cwd=ROOT, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}, capture_output=True,
            text=True, timeout=60, check=False)

    def run_all(self, commands, status=0):
        """(stdout, stderr) of every command; they do not depend on each other, so a few run at a time."""
        with ThreadPoolExecutor(4) as pool:
            finished = list(pool.map(self.start, commands))
        for argv, done in zip(commands, finished):
            self.assertEqual(done.returncode, status, (argv, done.stdout + done.stderr))
            self.assertNotIn('Traceback', done.stderr)
        return [(done.stdout, done.stderr) for done in finished]

    def run_cli(self, *argv, status=0):
        return self.run_all([argv], status)[0]

    def json_cli(self, *argv, status=0):
        return json.loads(self.run_cli(*argv, '--json', status=status)[0])

    def test_design(self):
        self.assertEqual(self.json_cli('design', *self.PA), {
            'ok': True, 'applied': False, 'plan': la.design_limiter_plan(driver_preset='garage_pa_10', amp_gain_db=32)})
        every = {'--driver-type': 'woofer', '--rms-power': 150, '--impedance': 4, '--sensitivity': 93,
                 '--enclosure': 'ported', '--port-tuning-hz': 40, '--amp-power': 300, '--amp-gain-db': 29,
                 '--amp-vrms': 33, '--dac-preset': 'usb_dongle_1vrms', '--dac-vrms': 1.2, '--crest-factor-db': 8,
                 '--safety-margin-db': 3, '--subsonic-hpf-hz': 35}
        self.assertEqual(self.json_cli('design', *itertools.chain(*every.items()))['plan'], la.design_limiter_plan(
            'woofer', 150, 4, sensitivity_db=93, enclosure='ported', ported_tuning_hz=40, amp_power_w=300,
            amp_gain_db=29, amp_max_vrms=33, dac_preset='usb_dongle_1vrms', dac_max_vrms=1.2, crest_factor_db=8,
            safety_margin_db=3, subsonic_hpf_hz=35))
        text = self.run_cli('design', '--driver-type', 'tweeter', '--rms-power', 40, '--impedance', 8, '--amp-power',
                            100, '--tweeter-hpf-hz', 800)[0]
        for part in ('Nothing was applied', '17.89 Vrms', '(assumed)', '800 Hz, 24 dB/octave (tweeter_hpf, required)',
                     'Safety audit: passed', 'Warning: ', 'Cuts only'):
            self.assertIn(part, text)
        self.assertIsNone(HOST_SPECIFIC.search(text))

    def test_list_presets(self):
        self.assertEqual(self.json_cli('design', '--list-presets'),
                         {'ok': True, 'applied': False, 'presets': la.DRIVER_PRESETS})
        lines = self.run_cli('design', '--list-presets')[0].splitlines()
        self.assertEqual(tuple(line.split()[0] for line in lines), PRESETS)

    def test_simulate(self):
        plan = la.design_limiter_plan(driver_preset='garage_pa_10', amp_gain_db=32)
        expected = la.simulate_protection_margin(plan, digital_drive_dbfs=-3, test_frequencies_hz=[30.0, 100.0])
        argv = ('--digital-drive-dbfs', -3, '--frequency-hz', 30, '--frequency-hz', 100)
        self.assertEqual(self.json_cli('simulate', *self.PA, *argv), {
            'ok': True, 'applied': False, 'simulation': expected})
        for out, _ in self.run_all([('simulate', '--plan-json', source, *argv, '--json') for source in (
                self.file({'ok': True, 'plan': plan}), json.dumps(plan))]):
            self.assertEqual(json.loads(out)['simulation'], expected)
        text = self.run_cli('simulate', *self.PA, '--target-spl-db', 105, '--distance-m', 3)[0]
        for part in ('Nothing was played or applied', '90.00 W, 45.0 % of 200 W', '105.0 dB SPL at 3 m',
                     'excursion risk moderate', 'Cuts only'):
            self.assertIn(part, text)
        plan['limiter']['enabled'] = False
        text = self.run_cli('simulate', '--plan-json', self.file(plan), '--digital-drive-dbfs', 0)[0]
        self.assertIn('Limiter          OFF', text)
        self.assertIn('Warning: The plan fails its safety audit', text)

    def test_audit(self):
        printed = self.run_cli('design', *self.PA, '--json')[0]
        *reports, text = (out for out, _ in self.run_all([
            ('audit', '--plan-json', self.file(printed), '--json'), ('audit', '--plan-json', printed, '--json'),
            ('audit', '--plan-json', printed)]))
        for report in reports:
            self.assertIs(json.loads(report)['ok'], True)
        self.assertIn('Safety audit: passed', text)
        unsafe = json.loads(printed)
        unsafe['plan']['limiter']['enabled'] = False
        path = self.file(unsafe)
        report, text, not_a_plan = (out for out, _ in self.run_all([
            ('audit', '--plan-json', path, '--json'), ('audit', '--plan-json', path),
            ('audit', '--plan-json', '[]')], status=1))
        report = json.loads(report)
        self.assertEqual((report['ok'], report['applied']), (False, False))
        self.assertIn('Safety audit: FAILED\n  - limiter.enabled', text)
        self.assertIn('must be a dict', not_a_plan)

    def test_unreadable_files_are_status_1(self):
        files = ((self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                 (self.file('not JSON'), 'invalid_file'))
        cases = [((*action, '--plan-json', path, '--json'), code) for action in (
            ('audit',), ('simulate', '--digital-drive-dbfs', -6)) for path, code in files]
        for (argv, code), (out, _) in zip(cases, self.run_all([argv for argv, _ in cases], status=1)):
            with self.subTest(argv):
                report = json.loads(out)
                self.assertEqual((report['ok'], report['error']['code']), (False, code))
        out, err = self.run_cli('audit', '--plan-json', self.directory / 'gone.json', status=1)
        self.assertEqual(out, '')
        self.assertIn('[file_unreadable]', err)

    def test_refused_values_are_status_2(self):
        tweeter = ('--driver-type', 'tweeter', '--rms-power', 40, '--impedance', 8, '--amp-gain-db', 26)
        cases = (
            (('design',), 'missing_parameter'),
            (('design', '--driver-preset', 'garage_pa_10'), 'missing_parameter'),
            (('design', *self.PA, '--impedance', 'nan'), 'invalid_argument'),
            (('design', *self.PA, '--safety-margin-db', -1), 'invalid_argument'),
            (('design', *self.PA, '--subsonic-hpf-hz', 30), 'hpf_too_low'),
            (('design', *tweeter), 'tweeter_hpf_required'),
            (('design', *tweeter, '--tweeter-hpf-hz', 799.9), 'hpf_too_low'),
            (('simulate', *self.PA), 'invalid_argument'),
            (('simulate', *self.PA, '--digital-drive-dbfs', 1), 'invalid_argument'),
            (('simulate', *self.PA, '--target-spl-db', 90), 'missing_parameter'),
            (('simulate', '--plan-json', '{}', '--digital-drive-dbfs', -6), 'invalid_plan'),
            (('simulate', '--plan-json', self.file('null'), '--digital-drive-dbfs', -6), 'invalid_plan'),
            (('audit', '--plan-json', '{'), 'invalid_json'))
        printed = self.run_all([(*argv, '--json') for argv, _ in cases], status=2)
        for (argv, code), (out, _) in zip(cases, printed):
            with self.subTest(argv):
                report = json.loads(out)
                self.assertEqual((report['ok'], report['error']['code']), (False, code))
                self.assertTrue(report['error']['message'])
        out, err = self.run_cli('design', *self.PA, '--impedance', 0, status=2)
        self.assertEqual(out, '')
        self.assertIn('garage-audio limiter design: impedance_ohms', err)
        self.assertIn('[invalid_argument]', err)

    def test_usage_errors_are_status_2(self):
        commands = ((), ('apply',), ('audit',), ('design', '--driver-preset', 'other'),
                    ('design', '--driver-type', 'other'), ('design', '--impedance', 'x'), ('design', '--impe', 8))
        for out, err in self.run_all(commands, status=2):
            self.assertEqual(out, '')
            self.assertIn('usage:', err)

    def test_choices_match_the_module(self):
        text = ' '.join(self.run_cli('design', '--help')[0].split())
        for names in (la.DRIVER_PRESETS, la.DRIVER_TYPES, la.ENCLOSURES, gain_staging.DAC_PRESETS):
            self.assertIn('{' + ','.join(names) + '}', text)
        self.assertIn('applies nothing', ' '.join(self.run_cli('--help')[0].split()))


if __name__ == '__main__':
    unittest.main()
