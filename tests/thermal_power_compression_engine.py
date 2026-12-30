"""The thermal power compression engine: two-node heating, losses, safe drive, CamillaDSP output and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The temperatures are worked
out here again by a plain Runge-Kutta integration with small steps, by bisection and from the closed form of a coil whose
resistance does not change. Run it with PYTHONPATH=. python3 -B tests/thermal_power_compression_engine.py.
"""
import ast
import contextlib
import io
import itertools
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import thermal_power_compression_engine as engine
from garage_audio.dsp_linter import lint_dsp_config

MODULE = ROOT / 'garage_audio/thermal_power_compression_engine.py'
DOC = ROOT / 'docs/thermal-power-compression-engine.md'
Refusal = engine.ThermalPowerCompressionError
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '80', 'empty': '',
               'list': [80], 'dict': {}, 'complex': 1j, 'bytes': b'80', 'huge': 10 ** 400}
VERDICTS = {'cool-garage-dynamic-rock': 'PASS', 'summer-42c-garage-subwoofer': 'WARN',
            'compressed-edm-thermal-warn': 'WARN', 'dome-tweeter-high-power-fail': 'FAIL',
            'pa-woofer-4hr-party-cap': 'PASS', 'winter-cold-garage-headroom': 'PASS',
            'aluminum-coil-midwoofer': 'PASS', 'unsafe-overdrive-burnout-fail': 'FAIL'}
ALPHAS = {'copper': 0.00393, 'aluminum': 0.00403}
BASE = {'peak_power_w': 800.0, 'rated_power_w': 200.0, 're_20_ohm': 6.0, 'r_th_vc_c_per_w': 0.5,
        'r_th_mag_c_per_w': 0.4, 'tau_vc_s': 10.0, 'tau_mag_s': 1800.0, 'former': 'kapton', 'sensitivity_db': 90.0}
# (R_vc, R_mag, tau_vc, tau_mag, wire, ambient)
PATHS = {'woofer': (0.5, 0.4, 10.0, 1800.0, 'copper', 20.0), 'cold': (1.3, 1.1, 8.0, 1200.0, 'copper', -20.0),
         'hot': (0.3, 0.3, 25.0, 3600.0, 'aluminum', 55.0), 'tweeter': (5.5, 1.5, 1.5, 600.0, 'aluminum', 25.0),
         'slow_magnet': (0.2, 1.0, 5.0, 36000.0, 'copper', 5.0), 'close': (0.5, 0.5, 30.0, 180.0, 'copper', 45.0)}


def path(name):
    return engine.ThermalPath(*PATHS[name])


def reference_curve(item, power, seconds, steps):
    """(coil, magnet) by classic RK4 with fixed small steps."""
    alpha = ALPHAS[item.wire]

    def slope(coil, magnet):
        taken = power / (1 + alpha * (coil - 20))
        return ((magnet + taken * item.r_th_vc_c_per_w - coil) / item.tau_vc_s,
                (item.ambient_c + taken * item.r_th_mag_c_per_w - magnet) / item.tau_mag_s)
    state, step = (item.ambient_c, item.ambient_c), seconds / steps
    for _ in range(steps):
        a = slope(*state)
        b = slope(*(value + step / 2 * rate for value, rate in zip(state, a)))
        c = slope(*(value + step / 2 * rate for value, rate in zip(state, b)))
        d = slope(*(value + step * rate for value, rate in zip(state, c)))
        state = tuple(value + step / 6 * (p + 2 * q + 2 * r + s) for value, p, q, r, s in zip(state, a, b, c, d))
    return state


def reference_peak(item, power, seconds, steps):
    """The hottest coil of the same integration."""
    alpha, top = ALPHAS[item.wire], item.ambient_c
    r_vc, r_mag, tau_vc, tau_mag = item.r_th_vc_c_per_w, item.r_th_mag_c_per_w, item.tau_vc_s, item.tau_mag_s
    coil, magnet, h = item.ambient_c, item.ambient_c, seconds / steps

    def slope(coil, magnet):
        taken = power / (1 + alpha * (coil - 20))
        return (magnet + taken * r_vc - coil) / tau_vc, (item.ambient_c + taken * r_mag - magnet) / tau_mag
    for _ in range(steps):
        a = slope(coil, magnet)
        b = slope(coil + h / 2 * a[0], magnet + h / 2 * a[1])
        c = slope(coil + h / 2 * b[0], magnet + h / 2 * b[1])
        d = slope(coil + h * c[0], magnet + h * c[1])
        coil += h / 6 * (a[0] + 2 * b[0] + 2 * c[0] + d[0])
        magnet += h / 6 * (a[1] + 2 * b[1] + 2 * c[1] + d[1])
        top = max(top, coil)
    return top


def scalar(text):
    if text.startswith('['):
        return [scalar(item) for item in text[1:-1].split(', ')]
    return {'true': True, 'false': False}[text] if text in ('true', 'false') else number(text)


def number(text):
    for kind in (int, float):
        with contextlib.suppress(ValueError):
            return kind(text)
    return text


def read_yaml(text):
    """The part of YAML that the engine writes: block maps and lists by indentation, and lists of scalars."""
    lines = []
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        body = line.lstrip()
        indent = len(line) - len(body)
        if body.startswith('- '):
            lines.append((indent, '-'))
            indent, body = indent + 2, body[2:]
        lines.append((indent, body))

    def block(at):
        indent = lines[at][0]
        found = [] if lines[at][1] == '-' else {}
        while at < len(lines) and lines[at][0] == indent and (lines[at][1] == '-') == isinstance(found, list):
            if isinstance(found, list):
                value, at = block(at + 1)
                found.append(value)
                continue
            key, _, rest = lines[at][1].partition(':')
            if key in found:
                raise AssertionError(f'{key} twice')
            if rest:
                found[key], at = scalar(rest.strip()), at + 1
            else:
                found[key], at = block(at + 1)
        return found, at
    found, end = block(0)
    if end != len(lines):
        raise AssertionError(f'not read: {lines[end]}')
    return found


def run_main(*argv, stdin=b''):
    """(status, stdout, stderr) of main in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(stdin))):
        status = engine.main(list(argv))
    return status, out.getvalue(), err.getvalue()


def side_by_side(call, items):
    """[(item, result)]: a few processes at a time, because most of their time is the start of Python."""
    with ThreadPoolExecutor(4) as pool:
        return list(zip(items, pool.map(call, items)))


class Case(unittest.TestCase):
    def refused(self, starts, call, *args, **values):
        with self.assertRaises(Refusal) as caught:
            call(*args, **values)
        self.assertTrue(str(caught.exception).startswith(starts), str(caught.exception))
        return caught.exception


class Electricity(Case):
    def test_hot_resistance(self):
        for (wire, alpha), cold, coil in itertools.product(ALPHAS.items(), (3.4, 5.6, 8.0),
                                                           (-20, 0, 20, 60, 100, 150, 200, 230)):
            with self.subTest(wire=wire, cold=cold, coil=coil):
                self.assertAlmostEqual(engine.hot_resistance(cold, coil, wire), cold * (1 + alpha * (coil - 20)))

    def test_losses(self):
        for (wire, alpha), coil in itertools.product(ALPHAS.items(), (-20, 5, 20, 45, 80, 120, 170, 200, 230)):
            with self.subTest(wire=wire, coil=coil):
                ratio = 1 + alpha * (coil - 20)
                self.assertAlmostEqual(engine.compression_loss_db(coil, wire), 10 * math.log10(ratio))
                self.assertAlmostEqual(engine.spl_loss_db(coil, wire), 20 * math.log10(ratio))

    def test_known_values(self):
        self.assertAlmostEqual(engine.hot_resistance(6, 120), 8.358)
        self.assertAlmostEqual(engine.compression_loss_db(20 + 1 / 0.00393), 3.0103, 4)
        self.assertEqual(engine.compression_loss_db(20), 0)

    def test_rms_power(self):
        for peak, crest in itertools.product((1, 100, 1500, 20000), (0, 3, 6, 10, 14, 24)):
            with self.subTest(peak=peak, crest=crest):
                self.assertAlmostEqual(engine.rms_power(peak, crest), peak / 10 ** (crest / 10))
        self.assertAlmostEqual(engine.rms_power(1000, 10), 100)

    def test_programs(self):
        self.assertEqual(engine.PROGRAM_CREST_DB, {'test_tone': 3, 'compressed': 6, 'rock': 10, 'acoustic': 14})
        for name, crest in engine.PROGRAM_CREST_DB.items():
            with self.subTest(name=name):
                report = engine.analyze_thermal(**BASE, program=name)
                self.assertAlmostEqual(report['drive']['rms_power_w'], 800 * 10 ** (-crest / 10), 5)
                self.assertEqual(report, engine.analyze_thermal(**BASE, crest_factor_db=crest))

    def test_crossover_shift_warns_only_above_25_percent(self):
        for wire, alpha in ALPHAS.items():
            corner = 20 + 0.25 / alpha
            for offset, warns in ((-0.01, False), (0.01, True)):
                with self.subTest(wire=wire, offset=offset):
                    self.assertIs(engine.crossover_shift(corner + offset, wire)['warning'], warns)
        found = engine.crossover_shift(20 + 1 / 0.00393, 'copper', 2000)
        self.assertAlmostEqual(found['hot_highpass_hz'], 1000)
        self.assertAlmostEqual(found['hot_lowpass_hz'], 4000)

    def test_q_drift(self):
        for coil in (-10, 20, 100, 180):
            with self.subTest(coil=coil):
                found, hot = engine.q_drift(0.4, 4, coil), 0.4 * (1 + 0.00393 * (coil - 20))
                self.assertAlmostEqual(found['qes_hot'], hot)
                self.assertAlmostEqual(found['qts_hot'], 1 / (1 / hot + 1 / 4))


class Heat(Case):
    def test_steady_state_balance(self):
        for name, power in itertools.product(PATHS, (0, 1, 20, 100, 400, 2000)):
            with self.subTest(name=name, power=power):
                item = path(name)
                coil, magnet = engine.steady_state(item, power)
                taken = power / (1 + ALPHAS[item.wire] * (coil - 20))
                self.assertAlmostEqual(magnet, item.ambient_c + taken * item.r_th_mag_c_per_w, 6)
                self.assertAlmostEqual(coil, magnet + taken * item.r_th_vc_c_per_w, 6)

    def test_matches_runge_kutta(self):
        for name, power, minutes in itertools.product(PATHS, (10, 150), (0.05, 1, 10)):
            with self.subTest(name=name, power=power, minutes=minutes):
                item, seconds = path(name), minutes * 60
                expected = reference_curve(item, power, seconds, max(20, math.ceil(seconds / item.tau_vc_s * 20)))
                rise = expected[0] - item.ambient_c
                for value, wanted in zip(engine.simulate(item, power, [seconds])[0], expected):
                    self.assertAlmostEqual(value, wanted, delta=2e-3 * rise)

    def test_small_power_matches_the_linear_solution(self):
        """At 20 C and nearly no heat Re is constant, and the two exponentials are known."""
        item, power = path('woofer'), 0.01
        for seconds in (1, 5, 10, 30, 300, 1800, 7200, 14400):
            with self.subTest(seconds=seconds):
                slow = math.exp(-seconds / 1800)
                share = 1800 / (1800 - 10)
                fast = math.exp(-seconds / 10)
                magnet = 0.4 * power * (1 - slow)
                coil = 0.5 * power * (1 - fast) + 0.4 * power * (1 - share * slow + (share - 1) * fast)
                found = engine.simulate(item, power, [seconds])[0]
                self.assertAlmostEqual((found[0] - 20) / power, coil / power, delta=2e-3)
                self.assertAlmostEqual((found[1] - 20) / power, magnet / power, delta=2e-3)

    def test_rises_monotonically_and_stays_below_the_steady_state(self):
        for name, power in itertools.product(PATHS, (1, 50, 500)):
            item = path(name)
            if item.tau_mag_s < 6 * item.tau_vc_s:
                continue
            with self.subTest(name=name, power=power):
                states = engine.simulate(item, power, range(0, 14401, 60))
                steady = engine.steady_state(item, power)
                self.assertEqual(states[0], (item.ambient_c, item.ambient_c))
                for before, after in zip(states, states[1:]):
                    self.assertGreaterEqual(after[0], before[0] - 1e-7)
                    self.assertGreaterEqual(after[1], before[1] - 1e-7)
                    self.assertGreaterEqual(after[0], after[1])
                self.assertLessEqual(states[-1][0], steady[0] + 1e-6)

    def test_converges_to_the_steady_state(self):
        for name, power in itertools.product(('tweeter', 'close'), (1, 20, 200)):
            with self.subTest(name=name, power=power):
                item = path(name)
                for value, wanted in zip(engine.simulate(item, power, [14400])[0], engine.steady_state(item, power)):
                    self.assertAlmostEqual(value, wanted, 3)

    def test_two_time_constants(self):
        """After some tau_vc the coil is hot on a magnet that is still cold; the magnet follows over tau_mag."""
        for name in ('woofer', 'cold', 'hot', 'tweeter'):
            with self.subTest(name=name):
                item = path(name)
                early, late = engine.simulate(item, 50, [6 * item.tau_vc_s, 14400])
                self.assertGreater(early[0] - early[1], 0.9 * (late[0] - late[1]))
                self.assertLess(early[1] - item.ambient_c, 0.2 * (late[1] - item.ambient_c))

    def test_a_time_does_not_depend_on_the_other_times(self):
        item = path('woofer')
        many = engine.simulate(item, 100, [0, 7, 60, 61.5, 3000, 14400])
        for seconds, state in zip([0, 7, 60, 61.5, 3000, 14400], many):
            with self.subTest(seconds=seconds):
                self.assertEqual(engine.simulate(item, 100, [seconds])[0], state)

    def test_no_power_stays_at_ambient(self):
        for name in PATHS:
            with self.subTest(name=name):
                for value in engine.simulate(path(name), 0, [14400])[0]:
                    self.assertAlmostEqual(value, PATHS[name][5], 9)

    def test_stable_at_extreme_values(self):
        for r_th, tau_vc, tau_mag, power in itertools.product((0.01, 20), (0.5, 600), (601, 36000), (0.01, 20000)):
            with self.subTest(r_th=r_th, tau_vc=tau_vc, tau_mag=tau_mag, power=power):
                item = engine.ThermalPath(r_th, r_th, tau_vc, tau_mag)
                steady = engine.steady_state(item, power)[0]
                for coil, magnet in engine.simulate(item, power, [1, 60, 3600, 14400]):
                    self.assertTrue(20 <= magnet <= coil + 1e-6)
                    self.assertLess(coil - 20, 1.2 * (steady - 20) + 1e-6)

    def test_a_peak_between_two_steps_is_found(self):
        """The coil passes its steady state here, and no asked time may be hotter than the reported peak."""
        for tau_vc, tau_mag, power in ((30, 36, 100), (100, 101, 60), (60, 90, 300), (600, 601, 150)):
            with self.subTest(tau_vc=tau_vc, tau_mag=tau_mag, power=power):
                item = engine.ThermalPath(1, 1, tau_vc, tau_mag)
                times = [14400 * index / 4000 for index in range(4001)]
                states, peak = engine._curve(item, power, times)
                for node in (0, 1):
                    self.assertLessEqual(max(state[node] for state in states), peak[node] + 1e-6)
                self.assertGreater(peak[0], states[-1][0])

    def test_crest_of_a_cubic(self):
        """x * (1 - x)^2 and mirrored forms have known maxima; without a change of sign the ends count."""
        self.assertAlmostEqual(engine._crest(0, 0, 1, -1, 1), 0.25)
        self.assertAlmostEqual(engine._crest(5, 5, 2, -2, 3), 5 + 2 * 3 / 4)
        self.assertAlmostEqual(engine._crest(0, 1, 3, -1e-12, 1), 1 + 0, 6)
        for ends in ((1, 2, 1, 1), (2, 1, -1, -1), (1, 2, 0, 0), (1, 2, -1, 1)):
            with self.subTest(ends=ends):
                self.assertEqual(engine._crest(*ends, 1), 2)

    def test_refusals(self):
        self.refused('tau_mag_s', engine.ThermalPath, 1, 1, 60, 60)
        self.refused('tau_mag_s', engine.ThermalPath, 1, 1, 60, 59)
        self.refused('times_s', engine.simulate, path('woofer'), 1, [2, 1])
        self.refused('times_s', engine.simulate, path('woofer'), 1, [-1])
        self.refused('times_s', engine.simulate, path('woofer'), 1, [14401])
        self.refused('power_w', engine.simulate, path('woofer'), -1, [1])


class SafeDrive(Case):
    def test_largest_power_that_stays_below_the_limit(self):
        for name, limit, minutes in itertools.product(PATHS, (130, 200), (1, 30, 240)):
            with self.subTest(name=name, limit=limit, minutes=minutes):
                item = path(name)
                power = engine.max_rms_power(item, limit, minutes)
                times = [minutes * 60 * index / 50 for index in range(51)]
                self.assertLess(max(coil for coil, _ in engine.simulate(item, power, times)), limit)
                self.assertGreater(max(coil for coil, _ in engine.simulate(item, power * 1.001, times)), limit - 0.02)

    def test_the_safe_power_against_runge_kutta(self):
        """An independent integration stays strictly below the limit, also in a short session of a slow coil."""
        slow = {'slow_coil': (1.0, 0.5, 100.0, 400.0, 'copper', 20.0), 'near': (0.8, 1.2, 30.0, 36.0, 'aluminum', 40.0),
                'slowest': (0.5, 0.5, 600.0, 2400.0, 'copper', -20.0)}
        for (name, values), minutes, limit in itertools.product({**PATHS, **slow}.items(), (1, 5, 60), (130, 230)):
            item = engine.ThermalPath(*values)
            if minutes * 60 / item.tau_vc_s > 400:
                continue
            with self.subTest(name=name, minutes=minutes, limit=limit):
                power = engine.max_rms_power(item, limit, minutes)
                pieces = max(40, math.ceil(minutes * 60 / item.tau_vc_s * 4))
                top = reference_peak(item, power, minutes * 60, pieces * 10)
                self.assertLess(top, limit)
                self.assertGreater(top, limit - 0.3)

    def test_a_limit_next_to_ambient(self):
        for gap in (1e-3, 0.01, 0.1, 1):
            with self.subTest(gap=gap):
                item = path('woofer')
                power = engine.max_rms_power(item, 20 + gap)
                self.assertGreater(power, 0)
                self.assertLess(engine.simulate(item, power, [14400])[0][0], 20 + gap)

    def test_the_text_never_rounds_a_power_limit_up(self):
        for value, text in ((469.26, '469.2'), (0.99, '0.9'), (60.0, '60.0'), (0.3, '0.3'), (150.1, '150.1')):
            with self.subTest(value=value):
                self.assertEqual(engine._watts(value), text)
        for name in VERDICTS:
            with self.subTest(name=name):
                shown = re.search(r'Safe drive +([\d.]+) W', run_main('analyze', '--preset', name)[1])[1]
                self.assertLessEqual(float(shown), engine.analyze_thermal(name)['safe_drive']['safe_rms_power_w'])

    def test_a_longer_session_or_a_hotter_garage_allows_less(self):
        item = path('woofer')
        powers = [engine.max_rms_power(item, 200, minutes) for minutes in (1, 5, 30, 60, 120, 240)]
        self.assertEqual(powers, sorted(powers, reverse=True))
        powers = [engine.max_rms_power(engine.ThermalPath(0.5, 0.4, 10, 1800, 'copper', ambient), 200)
                  for ambient in (-20, 0, 20, 45, 55)]
        self.assertEqual(powers, sorted(powers, reverse=True))

    def test_the_recommended_trim_is_safe(self):
        for peak, crest, ambient, former in itertools.product((50, 900, 20000), (3, 10), (5, 45), ('paper', 'fiberglass')):
            with self.subTest(peak=peak, crest=crest, ambient=ambient, former=former):
                values = {**BASE, 'peak_power_w': peak, 'crest_factor_db': crest, 'ambient_c': ambient, 'former': former}
                report = engine.analyze_thermal(**values)
                safe = report['safe_drive']
                self.assertTrue(-12 <= safe['recommended_limiter_dbfs'] <= -0.1)
                self.assertTrue(-60 <= safe['recommended_trim_db'] <= 0)
                again = engine.analyze_thermal(**values, trim_db=safe['recommended_trim_db'])
                self.assertNotEqual(again['verdict'], 'FAIL')
                self.assertLess(again['temperature']['peak_coil_c'], again['temperature']['max_c'])
                self.assertLessEqual(again['drive']['rms_power_w'], safe['safe_rms_power_w'] + 1e-6)
                self.assertEqual(again['safe_drive']['recommended_trim_db'], safe['recommended_trim_db'])
                self.assertLessEqual(safe['safe_rms_power_w'], BASE['rated_power_w'])

    def test_limiter_that_cannot_reach(self):
        safe = engine.analyze_thermal(**{**BASE, 'peak_power_w': 20000}, crest_factor_db=3)['safe_drive']
        self.assertEqual(safe['recommended_limiter_dbfs'], -12)
        self.assertFalse(safe['limiter_reaches'])
        self.assertLess(safe['recommended_trim_db'], -12)

    def test_what_limits(self):
        self.assertEqual(engine.analyze_thermal(**BASE)['safe_drive']['limited_by'], 'rated_power')
        report = engine.analyze_thermal(**{**BASE, 'rated_power_w': 5000})
        self.assertEqual(report['safe_drive']['limited_by'], 'coil_temperature')

    def test_an_existing_stricter_setting_is_kept(self):
        safe = engine.analyze_thermal(**BASE, trim_db=-20, limiter_dbfs=-7.35)['safe_drive']
        self.assertEqual((safe['recommended_trim_db'], safe['recommended_limiter_dbfs']), (-20, -7.4))

    def test_limit_below_ambient_is_refused(self):
        self.refused('limit_c', engine.max_rms_power, path('hot'), 55)


class Analysis(Case):
    def test_presets(self):
        self.assertEqual(set(engine.PRESETS), set(VERDICTS))
        for name, verdict in VERDICTS.items():
            with self.subTest(name=name):
                report = engine.analyze_thermal(name)
                self.assertEqual(report['verdict'], verdict)
                self.assertEqual(bool(report['violations']), verdict == 'FAIL')
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
                self.assertEqual(engine.analyze_thermal(**report['inputs'])['temperature'], report['temperature'])

    def test_failing_presets_burn_the_coil(self):
        for name in ('dome-tweeter-high-power-fail', 'unsafe-overdrive-burnout-fail'):
            with self.subTest(name=name):
                self.assertLess(engine.analyze_thermal(name)['temperature']['margin_c'], 0)

    def test_preset_conditions(self):
        presets = engine.list_presets()
        self.assertEqual(presets['summer-42c-garage-subwoofer']['ambient_c'], 42)
        self.assertEqual(presets['pa-woofer-4hr-party-cap']['session_minutes'], 240)
        self.assertEqual(presets['aluminum-coil-midwoofer']['wire'], 'aluminum')
        self.assertLess(presets['winter-cold-garage-headroom']['ambient_c'], 0)
        presets['aluminum-coil-midwoofer']['wire'] = 'gold'
        self.assertEqual(engine.PRESETS['aluminum-coil-midwoofer']['wire'], 'aluminum')

    def test_spl_math(self):
        for name in VERDICTS:
            with self.subTest(name=name):
                report = engine.analyze_thermal(name)
                inputs, levels, coil = report['inputs'], report['spl'], report['temperature']['peak_coil_c']
                ratio = 1 + ALPHAS[inputs['wire']] * (coil - 20)
                clean = inputs['sensitivity_db'] + 10 * math.log10(inputs['peak_power_w']) + inputs['limiter_dbfs']
                self.assertAlmostEqual(levels['max_clean_db'], clean, 5)
                self.assertAlmostEqual(levels['derated_max_clean_db'], clean - 20 * math.log10(ratio), 4)
                self.assertAlmostEqual(report['compression']['compression_db'], 10 * math.log10(ratio), 5)
                self.assertAlmostEqual(report['resistance']['hot_ohm'], inputs['re_20_ohm'] * ratio, 5)

    def test_trim_and_limiter_lower_the_clean_peak_once(self):
        clean = 90 + 10 * math.log10(800)
        for trim, limiter in itertools.product((0, -3, -9), (-0.1, -6)):
            with self.subTest(trim=trim, limiter=limiter):
                found = engine.analyze_thermal(**BASE, trim_db=trim, limiter_dbfs=limiter)
                self.assertAlmostEqual(found['spl']['max_clean_db'], clean + min(trim, limiter), 5)

    def test_verdict_boundaries(self):
        good = {'peak_c': 50, 'steady_c': 50, 'former': 'kapton', 'compression_db': 1, 'power_w': 50, 'rated_w': 100}
        self.assertEqual(engine.thermal_verdict(**good), 'PASS')
        for name, value, verdict in (
                ('peak_c', 159.999, 'PASS'), ('peak_c', 160, 'WARN'), ('peak_c', 199.999, 'WARN'), ('peak_c', 200, 'FAIL'),
                ('steady_c', 199.999, 'PASS'), ('steady_c', 200, 'WARN'), ('compression_db', 2.499, 'PASS'),
                ('compression_db', 2.5, 'WARN'), ('compression_db', 3.999, 'WARN'), ('compression_db', 4, 'FAIL'),
                ('power_w', 100, 'PASS'), ('power_w', 100.01, 'WARN'), ('power_w', 150, 'WARN'),
                ('power_w', 150.01, 'FAIL'), ('magnet_c', 79.999, 'PASS'), ('magnet_c', 80, 'WARN')):
            with self.subTest(name=name, value=value):
                self.assertEqual(engine.thermal_verdict(**{**good, name: value}), verdict)
        self.assertEqual(engine.thermal_verdict(**good, re_rise_pct=25, passive=True), 'PASS')
        self.assertEqual(engine.thermal_verdict(**good, re_rise_pct=25.1, passive=True), 'WARN')
        self.assertEqual(engine.thermal_verdict(**good, re_rise_pct=25.1), 'PASS')

    def test_former_limits(self):
        for former, limits in {'paper': (100, 130), 'aluminum': (150, 185), 'kapton': (160, 200),
                               'polyimide': (160, 200), 'fiberglass': (180, 230)}.items():
            with self.subTest(former=former):
                heat = engine.analyze_thermal(**{**BASE, 'former': former})['temperature']
                self.assertEqual((heat['warn_c'], heat['max_c']), limits)

    def test_passive_crossover(self):
        active = engine.analyze_thermal(**{**BASE, 'rated_power_w': 300}, program='compressed')
        passive = engine.analyze_thermal(**{**BASE, 'rated_power_w': 300}, program='compressed',
                                         passive_crossover_hz=2000)
        self.assertGreater(active['resistance']['rise_pct'], 25)
        self.assertTrue(any('passive crossover' in text for text in active['warnings']))
        severity = {item['check']: item['severity'] for item in passive['findings']}
        self.assertEqual(severity['crossover'], 'WARN')
        self.assertLess(passive['crossover_shift']['hot_highpass_hz'], 2000)

    def test_trajectory(self):
        for name, step in itertools.product(VERDICTS, (7, 30, 240)):
            with self.subTest(name=name, step=step):
                report = engine.trajectory(name, step)
                points, session = report['points'], report['inputs']['session_minutes']
                self.assertEqual((points[0]['minutes'], points[-1]['minutes']), (0, session))
                self.assertEqual(len({row['minutes'] for row in points}), len(points))
                self.assertEqual(points[0]['coil_c'], report['inputs']['ambient_c'])
                self.assertEqual(points[-1]['coil_c'], report['temperature']['end_coil_c'])
                coils = [row['coil_c'] for row in points]
                self.assertEqual(coils, sorted(coils))
                self.assertEqual(report['verdict'], VERDICTS[name])
        for step in (0, 0.49, 241, *NOT_NUMBERS.values()):
            with self.subTest(step=str(step)[:20]):
                self.refused('step_minutes', engine.trajectory, 'aluminum-coil-midwoofer', step)

    def test_trajectory_has_no_point_twice(self):
        for step, session in ((2.36, 106.2), (1.94, 11.64), (0.6, 4.2), (0.7, 2.1), (0.5, 240), (10, 10), (240, 1)):
            with self.subTest(step=step, session=session):
                points = engine.trajectory(**BASE, step_minutes=step, session_minutes=session)['points']
                minutes = [row['minutes'] for row in points]
                self.assertEqual((minutes[0], minutes[-1]), (0, session))
                self.assertEqual(minutes, sorted(set(minutes)))
                self.assertEqual(len(minutes), math.ceil(round(session / step, 6)) + 1)

    def test_a_cold_coil_is_not_called_hot(self):
        report = engine.analyze_thermal('winter-cold-garage-headroom')
        texts = {item['check']: item['message'] for item in report['findings']}
        self.assertLess(report['compression']['compression_db'], 0)
        self.assertIn('0.23 dB more power', texts['compression'])
        self.assertIn('Re falls by 5.1 %', texts['crossover'])
        for text in texts.values():
            self.assertNotRegex(text, r'(costs|by|up to) -')

    def test_compare(self):
        report = engine.compare_setups([{'preset': name} for name in VERDICTS])
        ranks = [engine.SEVERITIES.index(row['verdict']) for row in report['ranking']]
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual({row['preset']: row['verdict'] for row in report['ranking']}, VERDICTS)
        self.assertEqual(report['verdict'], 'FAIL')
        for value in ([], [{}], [BASE] * 33, {}, None, 'text'):
            with self.subTest(value=str(value)[:20]):
                self.refused('setups', engine.compare_setups, value)
        self.refused('setups[0]', engine.compare_setups, [{1: 2}, BASE])
        self.refused('setups[1]', engine.compare_setups, [BASE, 1])


class Validation(Case):
    def test_not_numbers(self):
        for name, (kind, value) in itertools.product(engine.LIMITS, NOT_NUMBERS.items()):
            with self.subTest(name=name, kind=kind):
                self.refused(name, engine.analyze_thermal, **{**BASE, name: value})

    def test_dsp_not_numbers(self):
        for name, (kind, value) in itertools.product((*engine.DSP_LIMITS, 'sample_rate_hz'), NOT_NUMBERS.items()):
            with self.subTest(name=name, kind=kind):
                self.refused(name, engine.make_inputs, **BASE, dsp={name: value})

    def test_input_bounds(self):
        for name, (low, high, _) in engine.LIMITS.items():
            good = {**BASE, 'tau_vc_s': 0.5, 'tau_mag_s': 36000.0, 'qes': 0.4, 'qms': 4.0}
            for value in (low, high):
                with self.subTest(name=name, value=value):
                    self.assertEqual(getattr(engine.make_inputs(**{**good, name: value})[0], name), value)
            for value in (math.nextafter(low, -INF), math.nextafter(high, INF)):
                with self.subTest(name=name, value=value):
                    self.refused(name, engine.make_inputs, **{**good, name: value})

    def test_dsp_bounds(self):
        for name, (low, high, _) in engine.DSP_LIMITS.items():
            for value in (low, high):
                with self.subTest(name=name, value=value):
                    self.assertEqual(getattr(engine.make_inputs(**BASE, dsp={name: value})[1], name), value)
            for value in (math.nextafter(low, -INF), math.nextafter(high, INF)):
                with self.subTest(name=name, value=value):
                    self.refused(name, engine.make_inputs, **BASE, dsp={name: value})

    def test_safety_limits_are_the_agreed_ones(self):
        """Written out here, so that a change of a limit in the engine is noticed."""
        limits = {**engine.LIMITS, **engine.DSP_LIMITS}
        for name, edge, wanted in (
                ('session_minutes', 1, 240), ('limiter_dbfs', 0, -12), ('limiter_dbfs', 1, -0.1), ('sweep_dbfs', 1, -12),
                ('identify_dbfs', 1, -20), ('tweeter_hpf_hz', 0, 800), ('sub_delay_ms', 0, 0), ('sub_delay_ms', 1, 20),
                ('trim_db', 1, 0), ('shelf_gain_db', 1, 0), ('shelf_q', 1, 0.7071)):
            with self.subTest(name=name, edge=edge):
                self.assertEqual(limits[name][edge], wanted)
        self.assertEqual(engine.PEQ_LIMITS['gain_db'][1], 0)

    def test_unsafe_values(self):
        for name, value in (('session_minutes', 240.001), ('session_minutes', 0), ('session_minutes', -5),
                            ('peak_power_w', 0), ('peak_power_w', -100), ('rated_power_w', 0), ('rated_power_w', -1),
                            ('limiter_dbfs', 0), ('limiter_dbfs', -12.1), ('trim_db', 0.1), ('sweep_dbfs', -11.9),
                            ('identify_dbfs', -19.9), ('re_20_ohm', 0), ('ambient_c', 80)):
            with self.subTest(name=name, value=value):
                self.refused(name, engine.analyze_thermal, **{**BASE, name: value})

    def test_peq(self):
        good = {'freq_hz': 100.0, 'gain_db': -3.0, 'q': 1.0}
        for name, value in (('gain_db', 0.1), ('gain_db', 6), ('q', 0), ('freq_hz', 0), ('gain_db', NAN), ('q', True),
                            ('gain_db', '-3')):
            with self.subTest(name=name, value=value):
                self.refused(f'peq[1].{name}', engine.build_dsp_config, **BASE, dsp={'peq': [good, {**good, name: value}]})
        for value in ('text', {}, 1, [1], [{}], [{**good, 'type': 'Peaking'}], [good] * 17):
            with self.subTest(value=str(value)[:30]):
                self.refused('peq', engine.build_dsp_config, **BASE, dsp={'peq': value})

    def test_names(self):
        for name in ('wire', 'former', 'role', 'program', 'preset'):
            for value in (0, 1, True, '', 'unknown', 'COPPER', ' copper', [], ['copper'], {}, NAN, b'copper'):
                with self.subTest(name=name, value=value):
                    self.refused(name, engine.analyze_thermal, **{**BASE, name: value})

    def test_fields(self):
        for name in BASE:
            with self.subTest(name=name):
                error = self.refused(name, engine.analyze_thermal, **{**BASE, name: None})
                self.assertEqual(error.code, 'missing_field')
        self.assertEqual(self.refused('input', engine.analyze_thermal, **BASE, boost=1).code, 'unknown_field')
        self.assertEqual(self.refused('dsp', engine.analyze_thermal, **BASE, dsp={'gain': 1}).code, 'unknown_field')
        for value in ([], 1, 'text', True):
            with self.subTest(value=value):
                self.refused('dsp', engine.analyze_thermal, **BASE, dsp=value)
        self.refused('qes', engine.analyze_thermal, **BASE, qes=0.4)
        self.refused('program', engine.analyze_thermal, **BASE, program='rock', crest_factor_db=10)
        self.refused('tau_mag_s', engine.analyze_thermal, **{**BASE, 'tau_vc_s': 100, 'tau_mag_s': 100})


class Dsp(Case):
    def check(self, *args, **values):
        """The configuration, read back from the YAML and checked by the linter and here."""
        result = engine.build_dsp_config(*args, **values)
        config = read_yaml(engine.render_yaml(result))
        self.assertEqual(config, result['config'])
        count = len(result['outputs'])
        tweeters = [index for index, name in enumerate(result['outputs']) if name.startswith('tweeter')]
        lint = lint_dsp_config(config, **({'speaker_mode': 'biamp', 'tweeter_channels': tweeters} if tweeters else {}))
        self.assertEqual((lint['verdict'], lint['warnings'], lint['violations']), ('pass', [], []))
        self.assertEqual(len(lint['channels']), count)
        for channel in lint['channels']:
            self.assertLessEqual(channel['peak_gain_db'], 0.001)
            self.assertTrue(-12 <= channel['limiter_ceiling_db'] <= -0.1)
            if channel['channel'] in tweeters:
                self.assertGreaterEqual(channel['highpass_hz'], 800)
        self.assertEqual(config['pipeline'][-1],
                         {'type': 'Filter', 'channels': list(range(count)), 'names': ['thermal_limiter']})
        self.assertEqual(config['filters']['thermal_limiter']['type'], 'Limiter')
        return config

    def test_presets_in_every_layout(self):
        for name, mode, delay in itertools.product(VERDICTS, (None, 'biamp'), (None, 0, 20)):
            with self.subTest(name=name, mode=mode, delay=delay):
                self.check(name, dsp={'mode': mode, 'sub_delay_ms': delay})

    def test_options(self):
        for rate, corner, shelf in itertools.product(engine.SAMPLE_RATES_HZ, (800, 3000, 8000), (0, -12)):
            with self.subTest(rate=rate, corner=corner, shelf=shelf):
                config = self.check(**BASE, dsp={'mode': 'biamp', 'tweeter_hpf_hz': corner, 'sample_rate_hz': rate,
                                                 'shelf_gain_db': shelf, 'shelf_q': 0.7071, 'sub_delay_ms': 7.5})
                self.assertEqual(config['filters']['tweeter_highpass']['parameters']['freq'], corner)
                self.assertEqual(config['filters']['sub_delay']['parameters']['delay'], 7.5)
                self.assertEqual('thermal_shelf' in config['filters'], shelf < 0)

    def test_shelf_does_not_overshoot(self):
        for gain, q, corner in itertools.product((-0.5, -6, -12), (0.1, 0.5, 0.7071), (20, 80, 500)):
            with self.subTest(gain=gain, q=q, corner=corner):
                self.check(**BASE, dsp={'shelf_gain_db': gain, 'shelf_q': q, 'shelf_hz': corner})

    def test_peq_cuts(self):
        bands = [{'freq_hz': 50 * (index + 1), 'gain_db': -index, 'q': 2} for index in range(16)]
        self.assertEqual(self.check(**BASE, dsp={'peq': bands})['filters']['peq_16']['parameters']['gain'], -15)

    def test_a_tweeter_always_gets_its_highpass(self):
        name = 'dome-tweeter-high-power-fail'
        self.assertIn('tweeter_highpass', self.check(name)['filters'])
        self.refused('mode', engine.build_dsp_config, name, dsp={'mode': 'stereo'})
        self.refused('mode', engine.build_dsp_config, **BASE, dsp={'mode': 'mono'})
        for corner in (0, 100, 799.99):
            with self.subTest(corner=corner):
                self.refused('tweeter_hpf_hz', engine.build_dsp_config, name, dsp={'tweeter_hpf_hz': corner})

    def test_the_trim_is_the_safe_one(self):
        for name in VERDICTS:
            with self.subTest(name=name):
                safe, config = engine.analyze_thermal(name)['safe_drive'], self.check(name)
                self.assertEqual(config['filters']['thermal_trim']['parameters']['gain'], safe['recommended_trim_db'])
                self.assertEqual(config['filters']['thermal_limiter']['parameters']['clip_limit'],
                                 safe['recommended_limiter_dbfs'])

    def test_a_finding_of_the_linter_is_a_refusal(self):
        for lint in ({'verdict': 'warn', 'warnings': ['x'], 'violations': []},
                     {'verdict': 'fail', 'warnings': [], 'violations': ['x']}):
            with self.subTest(verdict=lint['verdict']), mock.patch.object(engine, 'lint_dsp_config', return_value=lint):
                self.assertEqual(self.refused('dsp', engine.build_dsp_config, **BASE).code, 'lint_failed')

    def test_yaml_numbers_have_no_exponent(self):
        """YAML 1.1 reads 1e-05 as a text."""
        result = engine.build_dsp_config(**BASE, dsp={'sub_delay_ms': 0.00001})
        text = engine.render_yaml(result)
        self.assertIn('delay: 0.00001\n', text)
        self.assertNotRegex(text, r'\d[eE][-+]?\d')
        self.assertEqual(read_yaml(text), result['config'])

    def test_devices_are_placeholders(self):
        devices = self.check(**BASE)['devices']
        self.assertEqual((devices['capture']['type'], devices['playback']['type']), ('Stdin', 'Stdout'))


class JsonInput(Case):
    def test_refused(self):
        depth = engine.MAX_INPUT_DEPTH
        for name, data in {
                'empty': b'', 'broken': b'{', 'nan': b'{"a": NaN}', 'infinity': b'[Infinity]', 'minus': b'[-Infinity]',
                'twice': b'{"a": 1, "a": 2}', 'utf16': '{}'.encode('utf-16'), 'bytes': b'"\xff"',
                'deep': b'[' * (depth + 1) + b']' * (depth + 1), 'very_deep': b'[' * 100000,
                'deep_objects': b'{"a":' * 50000, 'digits': b'9' * 5000,
                'large': b' ' * engine.MAX_INPUT_BYTES + b'1', 'trailing': b'{} {}'}.items():
            with self.subTest(name=name):
                self.assertEqual(self.refused('input', engine.parse_json, data).code, 'invalid_input')

    def test_accepted(self):
        depth = engine.MAX_INPUT_DEPTH
        for data in (b'{}', b'[' * depth + b']' * depth, json.dumps('[' * 100 + '\\"{').encode(),
                     b' ' * (engine.MAX_INPUT_BYTES - 1) + b'1'):
            with self.subTest(size=len(data)):
                self.assertEqual(engine.parse_json(data), json.loads(data))

    def test_unclosed_text_takes_no_quadratic_time(self):
        start = time.monotonic()
        self.refused('input', engine.parse_json, b'"' + b'\\"' * 130000)
        self.assertLess(time.monotonic() - start, 5)

    def test_an_overflowing_number_is_refused(self):
        self.refused('peak_power_w', engine.analyze_thermal, **{**BASE, **engine.parse_json(b'{"peak_power_w": 1e999}')})


class CommandLine(Case):
    def test_presets_in_every_command(self):
        for (name, verdict), command, as_json in itertools.product(
                VERDICTS.items(), ('analyze', 'trajectory', 'dsp-config'), (False, True)):
            with self.subTest(name=name, command=command, as_json=as_json):
                argv = [command, '--preset', name, *(['--json'] if as_json else [])]
                status, out, err = run_main(*argv)
                self.assertEqual((status, err), (int(verdict == 'FAIL' and command != 'dsp-config'), ''))
                self.assertEqual(run_main(*argv)[1], out)
                self.assertNotIn(str(ROOT), out)
                if as_json:
                    self.assertEqual(json.loads(out)['preset'], name)
                elif command == 'dsp-config':
                    self.assertEqual(lint_dsp_config(read_yaml(out))['verdict'], 'pass')
                else:
                    self.assertIn(f'{verdict} ({name})', out)

    def test_all(self):
        for command, status in (('analyze', 1), ('trajectory', 1), ('compare', 1), ('dsp-config', 0)):
            with self.subTest(command=command):
                found, out, err = run_main(command, '--all', '--json')
                self.assertEqual((found, err), (status, ''))
                self.assertEqual(len(json.loads(out)['ranking' if command == 'compare' else 'reports']), len(VERDICTS))
                self.assertEqual(run_main(command, '--all')[0], status)

    def test_compare(self):
        good = ['compare', '--preset', 'aluminum-coil-midwoofer', '--preset']
        self.assertEqual(run_main(*good, 'compressed-edm-thermal-warn')[0], 0)
        self.assertEqual(run_main(*good, 'unsafe-overdrive-burnout-fail')[0], 1)
        self.assertEqual(run_main(*good[:3])[0], 2)
        self.assertEqual(run_main('compare')[0], 2)
        data = json.dumps([BASE, {'preset': 'aluminum-coil-midwoofer'}]).encode()
        status, out, _ = run_main('compare', '--input', '-', '--json', stdin=data)
        self.assertEqual((status, len(json.loads(out)['ranking'])), (0, 2))

    def test_lists(self):
        self.assertEqual(json.loads(run_main('presets', '--json')[1]), engine.PRESETS)
        self.assertEqual(json.loads(run_main('thresholds', '--json')[1]), engine.thresholds())
        for command, text in (('presets', 'pa-woofer-4hr-party-cap'), ('thresholds', 'limiter_dbfs')):
            with self.subTest(command=command):
                status, out, err = run_main(command)
                self.assertEqual((status, err), (0, ''))
                self.assertIn(text, out)

    def test_options_replace_values(self):
        for argv, name, value in (
                (['--crest-factor-db', '20'], 'crest_factor_db', 20), (['--program', 'acoustic'], 'crest_factor_db', 14),
                (['--ambient-c', '-10'], 'ambient_c', -10), (['--wire', 'aluminum'], 'wire', 'aluminum'),
                (['--session-minutes', '240'], 'session_minutes', 240)):
            with self.subTest(argv=argv):
                out = run_main('analyze', '--preset', 'cool-garage-dynamic-rock', '--json', *argv)[1]
                self.assertEqual(json.loads(out)['inputs'][name], value)
        data = json.dumps({**BASE, 'crest_factor_db': 9, 'dsp': {'mode': 'biamp', 'sub_delay_ms': 5}}).encode()
        out = run_main('analyze', '--input', '-', '--program', 'rock', '--json', stdin=data)[1]
        self.assertEqual(json.loads(out)['inputs']['crest_factor_db'], 10)
        found = json.loads(run_main('dsp-config', '--input', '-', '--sub-delay-ms', '6', '--json', stdin=data)[1])
        self.assertEqual(found['config']['filters']['sub_delay']['parameters']['delay'], 6)
        self.assertEqual(len(found['outputs']), 5)

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, 'setup.json')
            file.write_text(json.dumps({**BASE, 'step_minutes': 60}), encoding='utf-8')
            status, out, _ = run_main('trajectory', '--input', str(file), '--json')
            self.assertEqual((status, len(json.loads(out)['points'])), (0, 5))
            for name in (folder, str(file) + '.missing', 'a\0b'):
                with self.subTest(name=name[-8:]):
                    status, out, err = run_main('analyze', '--input', name)
                    self.assertEqual((status, out, err), (2, '', 'error: input: cannot be read\n'))

    def test_invalid(self):
        preset = ['--preset', 'cool-garage-dynamic-rock']
        for argv in ([], ['unknown'], ['analyze'], ['analyze', '--preset', 'unknown'], ['analyze', *preset, '--all'],
                     ['analyze', *preset, '--session-minutes', '241'], ['analyze', *preset, '--session-minutes', '-1'],
                     ['analyze', *preset, '--peak-power-w', 'nan'], ['analyze', *preset, '--peak-power-w', 'inf'],
                     ['analyze', *preset, '--peak-power-w', '0'], ['analyze', *preset, '--peak-power-w', 'True'],
                     ['analyze', *preset, '--limiter-dbfs', '0'], ['analyze', *preset, '--trim-db', '1'],
                     ['analyze', *preset, '--sweep-dbfs', '-6'], ['analyze', *preset, '--identify-dbfs', '-12'],
                     ['analyze', *preset, '--program', 'rock', '--crest-factor-db', '9'],
                     ['trajectory', *preset, '--step-minutes', '0'], ['dsp-config', *preset, '--shelf-gain-db', '3'],
                     ['dsp-config', *preset, '--shelf-q', '0.71'], ['dsp-config', *preset, '--sub-delay-ms', '20.1'],
                     ['dsp-config', *preset, '--tweeter-hpf-hz', '799'], ['analyze', *preset, '--sub-delay-ms', '1']):
            with self.subTest(argv=argv):
                status, out, err = run_main(*argv)
                self.assertEqual((status, out), (2, ''))
                self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    def test_invalid_input_as_json(self):
        for data in (b'', b'[]', b'1', b'{"a": NaN}', b'[' * 5000, b'{"peak_power_w": "80"}', b'{"dsp": {"mode": 1}}'):
            with self.subTest(data=data[:20]):
                status, out, err = run_main('analyze', '--input', '-', '--json', stdin=data)
                self.assertEqual((status, err), (2, ''))
                self.assertEqual(set(json.loads(out)['error']), {'code', 'message'})

    def test_help(self):
        for argv in (['--help'], *([name, '--help'] for name in engine.COMMANDS)):
            with self.subTest(argv=argv):
                status, out, err = run_main(*argv)
                self.assertEqual((status, err), (0, ''))
                self.assertIn('usage:', out)


class Process(Case):
    def run_closed(self, *argv):
        """(status, stderr) of the module with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.thermal_power_compression_engine', *argv],
                                  cwd=ROOT, stdin=subprocess.DEVNULL, stdout=writer, stderr=subprocess.PIPE, timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_a_closed_reader_keeps_the_status(self):
        cases = (
                (['analyze', '--preset', 'cool-garage-dynamic-rock'], 0),
                (['analyze', '--preset', 'compressed-edm-thermal-warn', '--json'], 0),
                (['analyze', '--preset', 'unsafe-overdrive-burnout-fail'], 1), (['analyze', '--all', '--json'], 1),
                (['trajectory', '--preset', 'dome-tweeter-high-power-fail'], 1), (['compare', '--all'], 1),
                (['dsp-config', '--all'], 0), (['presets'], 0), (['thresholds', '--json'], 0), (['--help'], 0),
                (['analyze', '--json', '--preset', 'unknown'], 2), (['analyze', '--json', '--input', '-'], 2))
        for (argv, status), found in side_by_side(lambda case: self.run_closed(*case[0]), cases):
            with self.subTest(argv=argv):
                self.assertEqual(found, (status, b''))

    def test_a_closed_stderr_keeps_the_status(self):
        for argv in (['analyze', '--preset', 'unknown'], ['analyze', '--unknown'], []):
            with self.subTest(argv=argv):
                reader, writer = os.pipe()
                os.close(reader)
                try:
                    done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.thermal_power_compression_engine',
                                           *argv], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=writer, timeout=60)
                finally:
                    os.close(writer)
                self.assertEqual((done.returncode, done.stdout), (2, b''))

    def test_without_stderr_nothing_goes_to_stdout(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, 'stderr', None):
            self.assertEqual(engine.main(['analyze', '--preset', 'unknown']), 2)
            self.assertEqual(engine.main(['analyze', '--unknown']), 2)
        self.assertEqual(out.getvalue(), '')

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_a_full_disk_is_no_verdict(self):
        for argv in (['presets'], ['--help'], ['analyze', '--all', '--json'],
                     ['analyze', '--json', '--preset', 'unknown']):
            with self.subTest(argv=argv), open('/dev/full', 'wb') as full:
                done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.thermal_power_compression_engine',
                                       *argv], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=full, stderr=subprocess.PIPE,
                                      timeout=60)
                self.assertEqual((done.returncode, done.stderr), (2, b'error: output: cannot be written\n'))

    def test_a_reader_that_stops_early(self):
        child = subprocess.Popen([sys.executable, '-B', '-m', 'garage_audio.thermal_power_compression_engine',
                                  'trajectory', '--all', '--json', '--step-minutes', '0.5'], cwd=ROOT,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with child:
            child.stdout.read(10)
            child.stdout.close()
            self.assertEqual(child.stderr.read(), b'')
            self.assertEqual(child.wait(60), 1)

    def test_only_the_standard_library_and_the_linter(self):
        found = set()
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {item.name.split('.')[0] for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add('.' * node.level + node.module)
        self.assertEqual({name for name in found if name.startswith('.')}, {'.dsp_linter'})
        self.assertLessEqual({name for name in found if not name.startswith('.')}, sys.stdlib_module_names)


class Documentation(Case):
    """The guide shows the real output, so it cannot drift."""

    COMMAND = 'python3 -m garage_audio.thermal_power_compression_engine '
    PAIR = re.compile(r'^```sh\n([^\n]+)\n```\n\n```(?:text|yaml)\n(.*?)^```$', re.M | re.S)

    def setUp(self):
        self.text = DOC.read_text(encoding='utf-8')

    def test_outputs_are_verbatim(self):
        pairs = self.PAIR.findall(self.text)
        self.assertEqual(len(pairs), len(re.findall(r'^```(?:text|yaml)$', self.text, re.M)), 'an output has no command')
        self.assertGreaterEqual(len(pairs), 8)
        for command, _ in pairs:
            self.assertRegex(command, '^' + re.escape(self.COMMAND) + r'[^;|&<>$`]+(; echo "exit \$\?")?$')

        def run(pair):
            command, shows_status, _ = pair[0].partition('; echo "exit $?"')
            done = subprocess.run([sys.executable, '-B', *shlex.split(command)[1:]], cwd=ROOT, encoding='utf-8',
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
            return done.stdout + (f'exit {done.returncode}\n' if shows_status else '')
        for (command, expected), found in side_by_side(run, pairs):
            with self.subTest(command=command):
                self.assertEqual(found, expected)
        shown = ' '.join(command for command, _ in pairs)
        for command in engine.COMMANDS:
            self.assertIn(self.COMMAND + command, shown)

    def test_the_steps_to_lint_a_configuration(self):
        block = next(text for text in re.findall(r'^```sh\n(.*?)^```$', self.text, re.M | re.S) if 'lint-dsp' in text)
        create, extract, lint = block.splitlines()
        create, _, target = create.partition(' > ')
        with tempfile.TemporaryDirectory() as folder:
            def run(command, **options):
                return subprocess.run([sys.executable, '-B', *shlex.split(command)[1:]], cwd=folder, timeout=60,
                                      env={**os.environ, 'PYTHONPATH': str(ROOT)}, stderr=subprocess.STDOUT, **options)
            with open(Path(folder, target), 'wb') as file:
                self.assertEqual(run(create, stdout=file).returncode, 0)
            self.assertEqual(run(extract, stdout=subprocess.PIPE).returncode, 0)
            done = run(lint + ' --json', stdout=subprocess.PIPE)
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertIn(b'"verdict": "pass"', done.stdout)
            self.assertIn(b'"warnings": []', done.stdout)

    def rows(self, heading):
        """The cells of the first table under a heading, without its two head lines."""
        part = self.text.split(f'\n## {heading}\n', 1)[1].split('\n## ')[0]
        table = re.search(r'(?:^\|.*\n)+', part, re.M)[0].splitlines()[2:]
        return [[cell.strip().strip('`') for cell in line.strip('|').split('|')] for line in table]

    def test_tables(self):
        self.assertEqual({row[0]: row[-1] for row in self.rows('Presets')}, VERDICTS)
        self.assertEqual({row[1]: float(row[2].split()[0]) for row in self.rows('Crest factor')},
                         engine.PROGRAM_CREST_DB)
        for row in self.rows('Crest factor'):
            self.assertEqual(row[3], f'{engine.rms_power(1000, float(row[2].split()[0])):.0f} W')
        self.assertEqual({row[0]: (float(row[1].split()[0]), float(row[2].split()[0]))
                          for row in self.rows('Former limits')}, engine.FORMER_LIMITS_C)
        for row in self.rows('Thermal compression'):
            coil = float(row[0].split()[0])
            self.assertEqual(row[1:], [f'{engine.hot_resistance(1, coil):.2f}',
                                       f'{engine.compression_loss_db(coil):.2f} dB', f'{engine.spl_loss_db(coil):.2f} dB'])

    def test_links_and_safety_bounds(self):
        for page in ('issues', 'pulls'):
            self.assertIn(f'https://github.com/blankenshipz/garage-audio/{page}', self.text)
        self.assertNotIn('discussions', self.text.lower())
        for name in ('trim_db', 'limiter_dbfs', 'sweep_dbfs', 'identify_dbfs', 'session_minutes', 'shelf_gain_db',
                     'shelf_q', 'tweeter_hpf_hz', 'sub_delay_ms'):
            low, high, _ = {**engine.LIMITS, **engine.DSP_LIMITS}[name]
            row = next(line for line in self.text.splitlines() if line.startswith('|') and f'`{name}`' in line)
            self.assertIn(f'{low:g} to {high:g}', row)


if __name__ == '__main__':
    unittest.main()
