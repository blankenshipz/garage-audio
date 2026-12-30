"""Tests of the turntable phono stage engine. Synthetic, standard library only.

Expected values come from formulas written differently here (a mesh solution of the circuit, a numeric peak search),
or from numbers worked out by hand. Every emitted YAML is read back by a small parser, checked by dsp_linter and, if a
``camilladsp`` is on the PATH, by ``camilladsp --check``.
"""
from concurrent.futures import ThreadPoolExecutor
import contextlib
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import turntable_phono_stage_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.turntable_phono_stage_engine'
PAGE = ROOT / 'docs/turntable-phono-stage-engine.md'
CAMILLADSP = shutil.which('camilladsp')
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '1', [], {}, 10 ** 400)
IDEAL = engine.PRESETS['mm-cartridge-ideal-150pf']['chain']
LOADING = {key: IDEAL[key] for key in ('l_cart_mh', 'r_cart_ohm', 'r_load_ohm', 'c_arm_pf', 'c_cable_pf',
                                       'c_preamp_pf')}
# (L in mH, R_cart, R_load, C in pF)
CIRCUITS = tuple(itertools.product((50.0, 300.0, 500.0, 900.0), (200.0, 1200.0), (33000.0, 47000.0, 100000.0),
                                   (60.0, 150.0, 300.0, 600.0))) + (
    (0.05, 10.0, 100.0, 230.0), (0.01, 4.0, 50.0, 100.0), (2.0, 160.0, 1000.0, 400.0))


def nodal(hz, l_mh, coil, load, c_pf):
    """V_out / V_in from the node equation of the output, with real arithmetic only."""
    omega = 2 * math.pi * hz
    reactance = omega * l_mh / 1000
    size = coil * coil + reactance * reactance
    y_re, y_im = coil / size, -reactance / size             # of the coil
    n_re, n_im = y_re + 1 / load, y_im + omega * c_pf * 1e-12
    bottom = n_re * n_re + n_im * n_im
    return (y_re * n_re + y_im * n_im) / bottom, (y_im * n_re - y_re * n_im) / bottom


def nodal_db(hz, *circuit):
    return 20 * math.log10(math.hypot(*nodal(hz, *circuit)) / math.hypot(*nodal(1000.0, *circuit)))


def scalar(text):
    return json.loads(text)                                 # everything the engine writes is JSON on one line


def parse_yaml(text):
    """The block mappings and lists that the engine writes. Anything else is an error."""
    lines = []
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        if not line.strip() or '\t' in line:
            raise ValueError(f'unexpected line {line!r}')
        lines.append((len(line) - len(line.lstrip()), line.strip()))

    def block(index, indent):
        if lines[index][1].startswith('- '):
            items = []
            while index < len(lines) and lines[index][0] == indent and lines[index][1].startswith('- '):
                lines[index] = (indent + 2, lines[index][1][2:])
                item, index = block(index, indent + 2)
                items.append(item)
            return items, index
        found = {}
        while index < len(lines) and lines[index][0] == indent and not lines[index][1].startswith('- '):
            key, colon, rest = lines[index][1].partition(':')
            if not colon or not key.replace('_', '').isalnum() or key in found:
                raise ValueError(f'bad key {key!r}')
            index += 1
            if rest:
                found[key] = scalar(rest)
            else:
                found[key], index = block(index, lines[index][0])
        return found, index
    value, end = block(0, 0)
    if end != len(lines):
        raise ValueError(f'left over: {lines[end]}')
    return value


def run_main(*argv):
    """(status, stdout, stderr) in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(argv))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def spawn(*argv, **options):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, timeout=60, **options)


class Case(unittest.TestCase):
    def refused(self, call, *args, code=None, **kwargs):
        with self.assertRaises(engine.PhonoStageError) as caught:
            call(*args, **kwargs)
        if code:
            self.assertEqual(caught.exception.code, code)
        self.assertTrue(caught.exception.message.isascii())
        return caught.exception.message

    def codes(self, part):
        return [item['code'] for item in part['findings']]

    def chain(self, **changes):
        return {**IDEAL, **changes}


class LoadingMathTest(Case):
    def test_resonance_by_hand(self):
        # 1 / (2 pi sqrt(0.5 H * 200 pF)) = 1 / (2 pi * 1e-5 s)
        self.assertAlmostEqual(engine.electrical_resonance_hz(500.0, 200.0), 1e5 / (2 * math.pi), places=6)
        self.assertAlmostEqual(engine.electrical_resonance_hz(500.0, 150.0), 18377.6, delta=0.1)
        self.assertAlmostEqual(engine.electrical_resonance_hz(0.05, 230.0), 1484127, delta=1)

    def test_transfer_function(self):
        for circuit in CIRCUITS:
            for hz in engine.RESPONSE_HZ:
                with self.subTest(circuit=circuit, hz=hz):
                    value, expected = engine.transfer_function(hz, *circuit), nodal(hz, *circuit)
                    self.assertAlmostEqual(value.real, expected[0], places=10)
                    self.assertAlmostEqual(value.imag, expected[1], places=10)
                    self.assertAlmostEqual(engine.response_db(hz, *circuit), nodal_db(hz, *circuit), places=8)

    def test_q_is_the_one_of_the_second_order_form(self):
        for circuit in CIRCUITS:
            with self.subTest(circuit=circuit):
                l_mh, coil, load, c_pf = circuit
                # At w0 = sqrt(a / g) the real part of 1 / H is 0, so |H| there is Q / a.
                a = 1 + coil / load
                hz = engine.electrical_resonance_hz(l_mh, c_pf) * math.sqrt(a)
                q, _, _ = engine.loaded_q_and_peak(*circuit)
                self.assertAlmostEqual(math.hypot(*nodal(hz, *circuit)) * a / q, 1.0, places=9)

    def test_peak_is_the_highest_level(self):
        for circuit in CIRCUITS:
            with self.subTest(circuit=circuit):
                q, hz, level = engine.loaded_q_and_peak(*circuit)
                self.assertEqual(hz is None, q <= math.sqrt(0.5))
                if hz is None:
                    self.assertEqual(level, 0.0)
                    resonance = engine.electrical_resonance_hz(circuit[0], circuit[3])
                    levels = [nodal_db(resonance * step / 20, *circuit) for step in range(1, 60)]
                    self.assertEqual(levels, sorted(levels, reverse=True))
                else:
                    self.assertAlmostEqual(level, nodal_db(hz, *circuit), places=8)
                    for share in (0.5, 0.9, 0.99, 1.01, 1.1, 2.0):
                        self.assertLess(nodal_db(hz * share, *circuit), level)

    def test_level_at_1_khz_is_the_reference(self):
        for circuit in CIRCUITS:
            with self.subTest(circuit=circuit):
                self.assertEqual(engine.response_db(1000.0, *circuit), 0.0)

    def test_total_capacitance(self):
        self.assertEqual(engine.total_capacitance_pf(30.0, 70.0, 50.0), 150.0)
        self.assertEqual(engine.total_capacitance_pf(0.0, 0.1, 0.0), 0.1)
        self.refused(engine.total_capacitance_pf, 0.0, 0.0, 0.0)
        self.refused(engine.analyze_loading, {**LOADING, 'c_arm_pf': 0, 'c_cable_pf': 0, 'c_preamp_pf': 0})

    def test_recommended_capacitance(self):
        """Inside of the range the judgement passes, just outside it warns, and the target is the flattest."""
        ranges = 0
        for l_mh, coil, load in itertools.product((100.0, 150.0, 200.0, 350.0, 500.0, 700.0, 1000.0), (300.0, 1000.0),
                                                  (33000.0, 47000.0, 100000.0)):
            with self.subTest(l_mh=l_mh, coil=coil, load=load):
                def judge(c_pf):
                    return engine.analyze_loading({'l_cart_mh': l_mh, 'r_cart_ohm': coil, 'r_load_ohm': load,
                                                   'c_arm_pf': 0, 'c_cable_pf': c_pf, 'c_preamp_pf': 0})['verdict']

                def deviation(c_pf):
                    return max(abs(nodal_db(hz, l_mh, coil, load, c_pf)) for hz in engine.RESPONSE_HZ)
                wanted = engine.recommend_capacitance(l_mh, coil, load)
                low, high, target = wanted['min_pf'], wanted['max_pf'], wanted['target_pf']
                if target is None:
                    self.assertIn('No capacitance', wanted['reason'])
                    self.assertNotIn('PASS', [judge(c_pf) for c_pf in range(50, 501, 25)])
                    continue
                ranges += 1
                self.assertTrue(50 <= low <= target <= high <= 500)
                self.assertGreaterEqual(engine.electrical_resonance_hz(l_mh, high), 12000)
                for step in range(11):
                    c_pf = round(low + (high - low) * step / 10)
                    self.assertEqual(judge(c_pf), 'PASS')
                    self.assertLessEqual(deviation(target), deviation(c_pf) + 1e-9)
                if low > 50:
                    self.assertNotEqual(judge(low - 1), 'PASS')
                if high < 500:
                    self.assertNotEqual(judge(high + 1), 'PASS')
        self.assertGreater(ranges, 30)

    def test_the_recommendation_never_makes_a_good_cartridge_worse(self):
        """200 mH at 150 pF is flat. A target that forces the resonance below 20 kHz would add 5 dB."""
        wanted = engine.recommend_capacitance(200.0, 800.0, 47000.0)
        self.assertEqual((wanted['min_pf'], wanted['max_pf'], wanted['target_pf']), (50.0, 176.0, 50.0))

    def test_capacitance_is_not_always_the_answer(self):
        for l_mh, load, word in ((0.05, 100.0, 'not critical'), (0.05, 47000.0, 'not critical'),
                                 (4000.0, 47000.0, 'as low as possible'), (2000.0, 47000.0, 'No capacitance')):
            with self.subTest(l_mh=l_mh):
                wanted = engine.recommend_capacitance(l_mh, 500.0, load)
                self.assertEqual((wanted['min_pf'], wanted['max_pf'], wanted['target_pf']), (None, None, None))
                self.assertIn(word, wanted['reason'])

    def test_low_inductance_can_still_peak(self):
        """100 mH and 500 pF resonate above 20 kHz and yet peak within the band."""
        part = engine.analyze_loading({**LOADING, 'l_cart_mh': 100.0, 'c_cable_pf': 420.0})
        self.assertGreater(part['resonance_hz'], 20000)
        self.assertEqual((part['verdict'], part['findings'][0]['code']), ('FAIL', 'HF_PEAK'))
        self.assertIn('Aim for', part['findings'][0]['advice'])
        self.assertNotIn('not critical', json.dumps(part))
        part = engine.analyze_loading({**LOADING, 'l_cart_mh': 4000.0, 'c_cable_pf': 900.0})
        self.assertIn('bring it below 500 pF', part['findings'][0]['advice'])


class LoadingJudgementTest(Case):
    def test_report(self):
        part = engine.analyze_loading(LOADING)
        self.assertEqual(part['verdict'], 'PASS')
        self.assertEqual([row['hz'] for row in part['response']], list(engine.RESPONSE_HZ))
        for row in part['response']:
            with self.subTest(hz=row['hz']):
                real, imag = nodal(row['hz'], 500.0, 800.0, 47000.0, 150.0)
                self.assertAlmostEqual(row['phase_deg'], math.degrees(math.atan2(imag, real)), places=5)
                self.assertAlmostEqual(row['db'], nodal_db(row['hz'], 500.0, 800.0, 47000.0, 150.0), places=5)
        self.assertAlmostEqual(part['loading_loss_db'], 20 * math.log10(47000 / 47800), places=5)

    def test_verdicts_over_capacitance(self):
        for cable in range(0, 1000, 20):
            with self.subTest(cable=cable):
                part = engine.analyze_loading({**LOADING, 'c_cable_pf': cable})
                circuit = 500.0, 800.0, 47000.0, 80.0 + cable
                peak = max(nodal_db(hz, *circuit) for hz in range(1000, 20001, 20))
                codes = self.codes(part)
                self.assertAlmostEqual(part['audible_peak_db'], peak, delta=0.01)
                self.assertEqual('HF_PEAK' in codes, peak >= 3.0)
                self.assertEqual('HF_ROLLOFF' in codes, nodal_db(15000, *circuit) < -3 or nodal_db(20000, *circuit) < -6)
                self.assertEqual('RESONANCE_IN_BAND' in codes, part['resonance_hz'] < 12000)
                self.assertEqual(part['verdict'], 'FAIL' if peak > 6 else 'WARN' if codes != ['LOADING_OK'] else 'PASS')
                for item in part['findings']:
                    self.assertEqual(item['advice'] is None, item['verdict'] == 'PASS')

    def test_a_high_peak_fails(self):
        part = engine.analyze_loading({**LOADING, 'r_load_ohm': 100000.0, 'c_cable_pf': 370.0})
        self.assertGreater(part['audible_peak_db'], 6)
        self.assertEqual(part['verdict'], 'FAIL')

    def test_a_peak_above_20_khz_is_not_judged_there(self):
        part = engine.analyze_loading({**LOADING, 'l_cart_mh': 100.0, 'r_load_ohm': 100000.0})
        self.assertGreater(part['peak_hz'], 20000)
        self.assertEqual(part['audible_peak_hz'], 20000)
        self.assertLess(part['audible_peak_db'], part['peak_db'])

    def test_load_resistance(self):
        for kind, load, fine in (('mm', 22000, True), ('mm', 21999, False), ('mm', 100000, True), ('mm', 100001, False),
                                 ('mc', 50, True), ('mc', 49.9, False), ('mc', 1000, True), ('mc', 1001, False),
                                 ('mc', 47000, False)):
            with self.subTest(kind=kind, load=load):
                chain = {**LOADING, 'cartridge_type': kind, 'r_load_ohm': load}
                if kind == 'mc':
                    chain.update(l_cart_mh=0.05, r_cart_ohm=10)
                self.assertEqual('LOAD_UNUSUAL' not in self.codes(engine.analyze_loading(chain)), fine)

    def test_default_load(self):
        for kind, load in (('mm', 47000.0), ('mc', 100.0)):
            chain = {key: value for key, value in LOADING.items() if key != 'r_load_ohm'}
            self.assertEqual(engine.validate_chain({**chain, 'cartridge_type': kind})['r_load_ohm'], load)

    def test_advice_fits_the_cable(self):
        for preamp, words in ((50.0, 'pF for the cable'), (100.0, 'shortest cable, of at most 187 pF'),
                              (400.0, 'lower the capacitance setting')):
            with self.subTest(preamp=preamp):
                part = engine.analyze_loading({**LOADING, 'c_preamp_pf': preamp, 'c_cable_pf': 420.0})
                self.assertIn(words, part['findings'][0]['advice'])


class TonearmTest(Case):
    def test_formula(self):
        # 1000 / (2 pi sqrt(25 * 10)) = 1000 / (2 pi * 15.8114)
        self.assertAlmostEqual(engine.tonearm_resonance_hz(25.0, 10.0), 10.0658, places=4)
        for mass, compliance in itertools.product((8.0, 12.0, 18.0, 25.0, 40.0), (5.0, 10.0, 15.0, 25.0, 35.0)):
            with self.subTest(mass=mass, compliance=compliance):
                stiffness = 1 / (compliance * 1e-6 / 1e-5 * 1e-2)       # cm/dyne to m/N
                self.assertAlmostEqual(engine.tonearm_resonance_hz(mass, compliance),
                                       math.sqrt(stiffness / (mass / 1000)) / (2 * math.pi), places=9)

    def test_grades(self):
        for tenths in range(50, 180, 2):
            hz = tenths / 10
            grade = ('low' if hz < 7 else 'marginal_low' if hz < 8 else 'ideal' if hz <= 12
                     else 'marginal_high' if hz <= 14 else 'high')
            with self.subTest(hz=hz):
                compliance = 1e6 / ((2 * math.pi * hz) ** 2 * 18)
                part = engine.analyze_tonearm({'m_arm_g': 11, 'm_cart_g': 6.5, 'compliance_cu': compliance})
                self.assertAlmostEqual(part['resonance_hz'], hz, places=5)
                self.assertEqual(part['grade'], grade)
                self.assertEqual(part['verdict'], 'PASS' if grade == 'ideal' else 'WARN')

    def test_ideal_mass(self):
        for compliance in (8.0, 15.0, 30.0):
            with self.subTest(compliance=compliance):
                part = engine.analyze_tonearm({'m_arm_g': 11, 'm_cart_g': 6, 'compliance_cu': compliance})
                self.assertAlmostEqual(engine.tonearm_resonance_hz(part['ideal_min_mass_g'], compliance), 12, places=4)
                self.assertAlmostEqual(engine.tonearm_resonance_hz(part['ideal_max_mass_g'], compliance), 8, places=4)

    def test_messages(self):
        low = engine.analyze_tonearm({'m_arm_g': 25, 'm_cart_g': 8, 'compliance_cu': 25})['findings'][0]
        high = engine.analyze_tonearm({'m_arm_g': 6, 'm_cart_g': 5, 'compliance_cu': 6})['findings'][0]
        self.assertIn('ported', low['message'])
        self.assertIn('muddies', high['message'])


class GainTest(Case):
    def gain(self, **changes):
        return engine.analyze_gain({'output_mv': 5.0, 'gain_db': 40.0, 'adc_ceiling_dbu': 18.0, **changes})

    def at_headroom(self, headroom, **changes):
        """A chain whose nominal level is this far below 0 dBFS."""
        volts = math.sqrt(0.6) * 10 ** ((10 - headroom) / 20)
        return self.gain(output_mv=5.0, gain_db=20 * math.log10(volts / 0.005), adc_ceiling_dbu=10.0, **changes)

    def test_units(self):
        self.assertAlmostEqual(engine.vrms_to_dbu(0.7745966692), 0.0, places=8)
        self.assertAlmostEqual(engine.vrms_to_dbu(1.0), 2.218487, places=6)
        self.assertAlmostEqual(engine.vrms_to_dbv(0.316227766), -10.0, places=8)
        self.assertAlmostEqual(engine.dbu_to_vrms(4.0), 1.227653, places=6)
        self.assertAlmostEqual(engine.dbu_to_dbfs(4.0, 22.0), -18.0)
        for dbu in range(-60, 31, 5):
            with self.subTest(dbu=dbu):
                self.assertAlmostEqual(engine.vrms_to_dbu(engine.dbu_to_vrms(dbu)), dbu, places=9)

    def test_by_hand(self):
        part = self.gain()                  # 5 mV * 100 = 0.5 V
        self.assertAlmostEqual(part['nominal_vrms'], 0.5)
        self.assertAlmostEqual(part['nominal_dbv'], -6.0206, places=4)
        self.assertAlmostEqual(part['nominal_dbu'], -3.802113, places=5)
        self.assertAlmostEqual(part['nominal_dbfs'], -21.802113, places=5)
        self.assertAlmostEqual(part['music_peak_dbfs'], -9.802113, places=5)
        self.assertAlmostEqual(part['click_peak_dbfs'], -1.802113, places=5)
        self.assertEqual((part['limiting_stage'], part['verdict']), ('adc', 'PASS'))

    def test_a_nominal_level_above_full_scale_reads_well(self):
        self.assertIn('clips 4.1 dB below it', self.gain(output_mv=7.0, gain_db=55.0, adc_ceiling_dbu=10.0)[
            'findings'][0]['message'])

    def test_grid(self):
        for output, gain, ceiling in itertools.product((0.3, 2.5, 5.0, 9.5), (30.0, 40.0, 50.0, 62.0),
                                                       (4.0, 10.0, 18.0, 24.0)):
            with self.subTest(output=output, gain=gain, ceiling=ceiling):
                part = self.gain(output_mv=output, gain_db=gain, adc_ceiling_dbu=ceiling)
                full_scale = math.sqrt(0.6) * 10 ** (ceiling / 20)
                headroom = 20 * math.log10(full_scale / (output / 1000 * 10 ** (gain / 20)))
                self.assertAlmostEqual(part['adc_headroom_db'], headroom, places=5)
                self.assertAlmostEqual(part['click_margin_db'], headroom - 20, places=5)
                self.assertAlmostEqual(part['max_gain_db_for_18db_adc_headroom'], gain + headroom - 18, places=5)
                self.assertEqual(part['verdict'], 'FAIL' if headroom < 12 else 'WARN' if headroom < 18 else 'PASS')

    def test_exact_limits(self):
        for headroom, verdict, code in (
                (25, 'PASS', 'HEADROOM_OK'), (18, 'PASS', 'HEADROOM_OK'), (17.999, 'WARN', 'HEADROOM_LOW'),
                (12, 'WARN', 'HEADROOM_LOW'), (11.999, 'FAIL', 'MUSIC_CLIPS'), (0, 'FAIL', 'MUSIC_CLIPS'),
                (-3, 'FAIL', 'MUSIC_CLIPS')):
            with self.subTest(headroom=headroom):
                part = self.at_headroom(headroom)
                self.assertEqual((part['verdict'], self.codes(part)), (verdict, [code]))
                part = self.gain(gain_db=20.0, preamp_overload_margin_db=headroom)
                self.assertEqual((part['verdict'], self.codes(part)), (verdict, [code]))
                self.assertEqual(part['limiting_stage'], 'preamp')

    def test_crest_factor(self):
        for crest, headroom, code in ((14, 13.9, 'MUSIC_CLIPS'), (14, 14, 'HEADROOM_LOW'), (20, 19, 'MUSIC_CLIPS'),
                                      (6, 11, 'HEADROOM_TOO_LOW'), (0, 12, 'HEADROOM_LOW')):
            with self.subTest(crest=crest, headroom=headroom):
                part = self.at_headroom(headroom, crest_db=crest)
                self.assertEqual(self.codes(part), [code])
                self.assertAlmostEqual(part['music_peak_dbfs'], crest - headroom, places=5)

    def test_click_allowance_is_reported_but_the_limits_stay(self):
        part = self.at_headroom(19)
        self.assertEqual((part['verdict'], part['clicks_clip']), ('PASS', True))
        self.assertIn('still clip', part['findings'][0]['message'])
        part = self.at_headroom(19, click_allowance_db=15)
        self.assertEqual((part['verdict'], part['clicks_clip'], part['click_margin_db']), ('PASS', False, 4.0))

    def test_advice(self):
        part = self.at_headroom(10)
        gain = part['max_gain_db_for_18db_adc_headroom']
        self.assertEqual(self.gain(gain_db=gain - 1e-5, adc_ceiling_dbu=10.0)['verdict'], 'PASS')
        self.assertIn('cannot undo', part['findings'][0]['advice'])
        self.assertIn('overload level', self.gain(preamp_overload_margin_db=5)['findings'][0]['advice'])


class RumbleTest(Case):
    def test_verdicts(self):
        low_arm = {'m_arm_g': 25, 'm_cart_g': 8, 'compliance_cu': 25}
        for chain, code in (
                ({'enclosure': 'ported'}, 'RUMBLE_HPF_MISSING'),
                ({'enclosure': 'ported', 'rumble_hpf_hz': 17.99}, 'RUMBLE_HPF_TOO_LOW'),
                ({'enclosure': 'ported', 'rumble_hpf_hz': 18}, 'RUMBLE_OK'),
                ({'enclosure': 'ported', 'rumble_hpf_hz': 25.9, 'port_tuning_hz': 40}, 'RUMBLE_HPF_TOO_LOW'),
                ({'enclosure': 'ported', 'rumble_hpf_hz': 26, 'port_tuning_hz': 40}, 'RUMBLE_OK'),
                ({'enclosure': 'ported', 'rumble_hpf_hz': 30}, 'RUMBLE_OK'),
                ({'enclosure': 'ported', 'rumble_hpf_hz': 31}, 'RUMBLE_HPF_HIGH'),
                ({'enclosure': 'sealed'}, 'RUMBLE_OK'), ({'enclosure': 'none'}, 'RUMBLE_OK'),
                ({'enclosure': 'sealed', **low_arm}, 'RUMBLE_HPF_ADVISED'),
                ({'enclosure': 'sealed', 'rumble_hpf_hz': 20, **low_arm}, 'RUMBLE_OK'),
                ({'enclosure': 'none', **low_arm}, 'RUMBLE_OK')):
            with self.subTest(chain=chain):
                self.assertEqual(self.codes(engine.analyze_rumble(chain)), [code])

    def test_a_port_tuned_too_high_for_a_rumble_filter(self):
        """The advice must not lead from one finding into the next."""
        for corner, code in ((None, 'RUMBLE_HPF_MISSING'), (30, 'RUMBLE_HPF_TOO_LOW'), (32.4, 'RUMBLE_HPF_TOO_LOW'),
                             (32.5, 'RUMBLE_OK'), (50, 'RUMBLE_OK'), (50.1, 'RUMBLE_HPF_HIGH')):
            with self.subTest(corner=corner):
                item = engine.analyze_rumble({'enclosure': 'ported', 'port_tuning_hz': 50, 'rumble_hpf_hz': corner})[
                    'findings'][0]
                self.assertEqual(item['code'], code)
                if code != 'RUMBLE_OK':
                    self.assertIn('32.5 to 50 Hz', item['advice'])
        item = engine.analyze_rumble({'enclosure': 'ported', 'port_tuning_hz': 40, 'rumble_hpf_hz': 35})['findings'][0]
        self.assertEqual((item['code'], item['advice']), ('RUMBLE_HPF_HIGH', 'Use 26 to 30 Hz.'))

    def test_corner_for_a_port(self):
        for tuning, corner in ((None, 25.0), (20, 25.0), (38, 25.0), (40, 26.0), (45, 29.3), (46, 29.9)):
            with self.subTest(tuning=tuning):
                self.assertEqual(engine.rumble_hpf_for(tuning), corner)
        self.refused(engine.rumble_hpf_for, 47, code='unsafe_setting')
        self.refused(engine.rumble_hpf_for, 40, 25.0, code='unsafe_setting')
        for corner in (17.9, 19.99, 30.01, 0, -25):
            self.refused(engine.rumble_hpf_for, None, corner)


class ValidationTest(Case):
    def test_ranges(self):
        for fields, check in ((engine.CHAIN_NUMBERS, 'chain'), (engine.DSP_NUMBERS, 'dsp')):
            for name, (low, high, *_) in fields.items():
                def call(value):
                    if check == 'dsp':
                        topology = '2.1' if name in ('sub_delay_ms', 'crossover_hz') else 'biamp'
                        return engine.validate_dsp({'topology': topology, name: value})
                    base = {**IDEAL, 'enclosure': 'ported', 'port_tuning_hz': 30.0}
                    return engine.validate_chain({**base, name: value})
                for value in (low, high):
                    with self.subTest(name=name, value=value):
                        self.assertEqual(call(value)[name], value)
                for value in (low - abs(low) * 1e-6 - 1e-9, high + abs(high) * 1e-6 + 1e-9, *NOT_NUMBERS):
                    with self.subTest(name=name, value=str(value)[:12]):
                        self.assertTrue(self.refused(call, value).startswith(name + ':'))

    def test_hard_limits(self):
        """The numbers of the safety rules, written out, so that a changed constant is noticed."""
        for name, allowed, refused in (
                ('hf_shelf_db', (0.0, -0.1, -12), (0.001, 3, 12)), ('hf_shelf_q', (0.7071, 0.5), (0.70711, 1, 0)),
                ('limiter_dbfs', (-12.0, -0.1), (-12.01, -0.09, 0, 3)), ('sweep_dbfs', (-12, -30), (-11.99, 0)),
                ('identify_dbfs', (-20, -40), (-19.99, -12, 0)), ('tweeter_hpf_hz', (800, 3000), (799.99, 80)),
                ('hpf_hz', (20, 30), (17.99, 19.9, 30.1)), ('sub_delay_ms', (0, 20), (-0.01, 20.01)),
                ('play_cap_minutes', (240, 60), (240.1, 0))):
            for value in allowed:
                with self.subTest(name=name, allowed=value):
                    self.assertEqual(engine.validate_dsp({name: value})[name], value)
            for value in refused:
                with self.subTest(name=name, refused=value):
                    self.refused(engine.validate_dsp, {name: value})

    def test_choices_and_flags(self):
        for check, name, values in (
                (engine.validate_chain, 'cartridge_type', ('MM', '', 1, True, [], {})),
                (engine.validate_chain, 'enclosure', ('open', 0, False)),
                (engine.validate_dsp, 'topology', ('quad', 2.1, ['2.1'])), (engine.validate_dsp, 'hpf_type', ('lr2', 4)),
                (engine.validate_dsp, 'sample_rate_hz', (48000.0, '48000', True, 22050)),
                (engine.validate_dsp, 'auto_hf_compensation', (1, 'yes', 0))):
            for value in values:
                with self.subTest(name=name, value=value):
                    self.assertTrue(self.refused(check, {name: value}).startswith(name))

    def test_incomplete_groups(self):
        for group, names in engine.GROUPS.items():
            for name in names[:len(names) if len(names) > 1 else 0]:
                with self.subTest(group=group, name=name):
                    message = self.refused(engine.validate_chain, {**IDEAL, name: None}, code='missing_field')
                    self.assertTrue(message.startswith(name))
        for name, value in (('r_load_ohm', 100), ('preamp_overload_margin_db', 20), ('port_tuning_hz', 30),
                            ('rumble_hpf_hz', 20)):
            with self.subTest(name=name):
                self.refused(engine.validate_chain, {name: value}, code='missing_field')

    def test_wrong_containers(self):
        for value in (None, [], 'x', 3, True):
            with self.subTest(value=value):
                self.refused(engine.analyze_chain, value)
        self.refused(engine.analyze_chain, {'unknown': 1}, code='unknown_field')
        self.refused(engine.analyze_chain, {'\u2603' * 200: 1}, code='unknown_field')
        self.refused(engine.analyze_chain, {}, code='missing_field')
        self.refused(engine.build_dsp_config, {}, [])

    def test_public_functions_refuse_bad_numbers(self):
        for value in (*NOT_NUMBERS, -1.0):
            with self.subTest(value=str(value)[:12]):
                self.refused(engine.electrical_resonance_hz, 500.0, value)
                self.refused(engine.electrical_resonance_hz, value, 150.0)
                self.refused(engine.tonearm_resonance_hz, value, 15.0)
                self.refused(engine.vrms_to_dbu, value)
                self.refused(engine.response_db, value, 500.0, 800.0, 47000.0, 150.0)
                self.refused(engine.highpass_db, value, 25.0)
        self.refused(engine.electrical_resonance_hz, 500.0, 0)

    def test_inputs_are_not_changed(self):
        chain, dsp = dict(IDEAL), {'auto_hf_compensation': True}
        before = json.dumps([chain, dsp])
        engine.analyze_chain(chain)
        engine.build_dsp_config(chain, dsp)
        self.assertEqual(json.dumps([chain, dsp]), before)


class DspTest(Case):
    def verify(self, built, chain=None):
        """Read the YAML back and lint what was read, without the word of the engine."""
        text = engine.dsp_yaml(built)
        self.assertTrue(text.isascii())
        config = parse_yaml(text)
        self.assertEqual(config, built['config'])
        topology = built['settings']['topology']
        subs = [2] if topology == '2.1' else [0, 1]
        tuning = (chain or {}).get('port_tuning_hz') or 30.0
        report = lint_dsp_config(config, tweeter_channels=[2, 3] if topology == 'biamp' else None,
                                 ported_sub_channels=subs, port_tuning_hz=tuning)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        for channel in report['channels']:
            self.assertGreaterEqual(channel['highpass_hz'], 20.0)
            self.assertLessEqual(channel['peak_gain_db'], 0.01)
            self.assertTrue(-12.0 <= channel['limiter_ceiling_db'] <= -0.1)
        self.check(text)
        return config

    def check(self, text):
        if CAMILLADSP is None:
            return
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as temp:
            path = Path(temp) / 'config.yml'
            path.write_text(text, encoding='utf-8')
            done = subprocess.run([CAMILLADSP, '--check', str(path)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    @unittest.skipIf(CAMILLADSP is None, 'camilladsp is not on the PATH')
    def test_camilladsp_would_object(self):
        """The check above means something: a broken configuration is refused."""
        with self.assertRaises(AssertionError):
            self.check(engine.dsp_yaml(engine.build_dsp_config()).replace('"output_limiter"', '"missing"'))

    def test_presets(self):
        for name, preset in engine.PRESETS.items():
            with self.subTest(name=name):
                self.verify(engine.build_dsp_config(preset['chain'], preset['dsp']), preset['chain'])

    def test_settings(self):
        for topology, kind, corner, shelf in itertools.product(engine.TOPOLOGIES, engine.HPF_TYPES, (20.0, 25.0, 30.0),
                                                               (0.0, -3.0, -12.0)):
            with self.subTest(topology=topology, kind=kind, corner=corner, shelf=shelf):
                config = self.verify(engine.build_dsp_config(None, {
                    'topology': topology, 'hpf_type': kind, 'hpf_hz': corner, 'hf_shelf_db': shelf}))
                self.assertEqual(config['pipeline'][0]['names'][0], 'rumble_highpass')
                self.assertEqual(config['filters']['rumble_highpass']['parameters'],
                                 {'type': engine.HPF_TYPES[kind], 'freq': corner, 'order': 4})
                self.assertEqual('treble_shelf' in config['filters'], shelf < 0)
                self.assertEqual(config['pipeline'][-1]['names'], ['output_limiter'])

    def test_extremes(self):
        for rate, limiter in itertools.product(engine.SAMPLE_RATES, (-12.0, -0.1)):
            for dsp in ({'topology': '2.1', 'sub_delay_ms': 20.0, 'crossover_hz': 200.0},
                        {'topology': '2.1', 'sub_delay_ms': 0.0001, 'crossover_hz': 40.0},
                        {'topology': 'biamp', 'tweeter_hpf_hz': 800.0},
                        {'topology': 'biamp', 'tweeter_hpf_hz': 10000.0, 'hf_shelf_db': -12.0, 'hf_shelf_hz': 18000.0},
                        {'topology': 'stereo', 'hf_shelf_db': -1.0, 'hf_shelf_hz': 2000.0, 'hf_shelf_q': 0.1}):
                with self.subTest(rate=rate, limiter=limiter, dsp=dsp):
                    config = self.verify(engine.build_dsp_config(None, {
                        **dsp, 'sample_rate_hz': rate, 'limiter_dbfs': limiter}))
                    self.assertEqual(config['devices']['samplerate'], rate)
                    self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], limiter)

    def test_port_tuning(self):
        for tuning in range(20, 47, 2):
            with self.subTest(tuning=tuning):
                chain = {'enclosure': 'ported', 'port_tuning_hz': tuning}
                self.verify(engine.build_dsp_config(chain), chain)
        self.refused(engine.build_dsp_config, {'enclosure': 'ported', 'port_tuning_hz': 50}, code='unsafe_setting')
        self.refused(engine.build_dsp_config, {'enclosure': 'ported', 'port_tuning_hz': 40}, {'hpf_hz': 20.0},
                     code='unsafe_setting')

    def test_conflicts(self):
        for topology in ('stereo', 'biamp'):
            self.refused(engine.build_dsp_config, None, {'topology': topology, 'sub_delay_ms': 1.0}, code='conflict')
        self.refused(engine.build_dsp_config, None, {'auto_hf_compensation': True, 'hf_shelf_db': -1.0}, code='conflict')
        self.refused(engine.build_dsp_config, None, {'auto_hf_compensation': True}, code='missing_field')

    def test_filter_formulas_match_the_linter(self):
        points = [5.0, 8.0, 10.0, 20.0, 40.0, 1000.0, 5000.0, 10000.0, 15000.0, 20000.0]
        for kind, rate, shelf in itertools.product(engine.HPF_TYPES, (44100, 48000, 96000), (-2.0, -9.0)):
            with self.subTest(kind=kind, rate=rate, shelf=shelf):
                built = engine.build_dsp_config(None, {'topology': 'stereo', 'hpf_type': kind, 'sample_rate_hz': rate,
                                                       'hf_shelf_db': shelf, 'hf_shelf_hz': 9000.0})
                response = analyze_chain_response(built['config'], frequencies_hz=points)
                levels = next(value for key, value in response['channels'][0].items() if 'magnitude' in key)
                for hz, level in zip(points, levels):
                    expected = engine.highpass_db(hz, 25.0, kind) + engine.highshelf_db(
                        hz, 9000.0, shelf, sample_rate_hz=rate)
                    self.assertAlmostEqual(level, expected, delta=0.02)

    def test_warp_attenuation(self):
        for kind, at_corner in (('lr4', -6.0206), ('butterworth4', -3.0103)):
            with self.subTest(kind=kind):
                self.assertAlmostEqual(engine.highpass_db(25.0, 25.0, kind), at_corner, places=4)
                built = engine.build_dsp_config(None, {'hpf_type': kind})
                self.assertLess(built['rumble_attenuation_db']['8'], -39)

    def test_compensation_only_cuts_and_helps(self):
        for total, load in itertools.product((350.0, 420.0, 500.0, 600.0, 800.0), (47000.0, 80000.0)):
            with self.subTest(total=total, load=load):
                chain = {**LOADING, 'r_load_ohm': load, 'c_cable_pf': total - 80}
                built = engine.build_dsp_config(chain, {'auto_hf_compensation': True})
                values = self.verify(built)['filters']['treble_cut']['parameters']
                self.assertLess(values['gain'], 0)
                circuit = 500.0, 800.0, load, total
                before = [nodal_db(hz, *circuit) for hz in engine.RESPONSE_HZ]
                after = [level + engine.peaking_db(hz, values['freq'], values['gain'], values['q'])
                         for hz, level in zip(engine.RESPONSE_HZ, before)]
                self.assertLess(sum(x * x for x in after), sum(x * x for x in before))
                self.assertLess(max(after), max(before) / 2 + 0.2)
        self.assertIsNone(engine.fit_hf_cut(LOADING))
        built = engine.build_dsp_config(LOADING, {'auto_hf_compensation': True})
        self.assertNotIn('treble_cut', built['config']['filters'])

    def test_a_boost_cannot_be_asked_for(self):
        for call in (lambda: engine.highshelf_db(1000.0, 9000.0, 1.0),
                     lambda: engine.peaking_db(1000.0, 9000.0, 1.0, 1.0),
                     lambda: engine.highshelf_db(1000.0, 9000.0, -1.0, 0.8)):
            self.refused(call)

    def test_unsafe_configurations_are_not_written(self):
        def change(path, value):
            built = engine.build_dsp_config(None, {'hf_shelf_db': -3.0, 'sub_delay_ms': 5.0})
            config = json.loads(json.dumps(built['config']))
            target = config
            for key in path[:-1]:
                target = target[key]
            if value is None:
                del target[path[-1]]
            else:
                target[path[-1]] = value
            return config
        parameters = ('filters', 'treble_shelf', 'parameters')
        for path, value in (
                ((*parameters, 'gain'), 0.5), ((*parameters, 'gain'), math.nan), ((*parameters, 'gain'), True),
                ((*parameters, 'q'), 0.8), ((*parameters, 'type'), 'Lowshelf'),
                (('filters', 'output_limiter', 'parameters', 'clip_limit'), 0.0),
                (('filters', 'output_limiter', 'parameters', 'clip_limit'), -13.0),
                (('filters', 'output_limiter'), None), (('filters', 'rumble_highpass'), None),
                (('filters', 'rumble_highpass', 'parameters', 'freq'), 10.0),
                (('filters', 'rumble_highpass', 'parameters', 'type'), 'LinkwitzRileyLowpass'),
                (('filters', 'sub_delay', 'parameters', 'delay'), 21.0),
                (('filters', 'sub_delay', 'parameters', 'delay'), -1.0),
                (('filters', 'sub_delay', 'parameters', 'unit'), 'mm'),
                (('filters', 'sub_delay'), {'type': 'Gain', 'parameters': {'gain': 3.0}}),
                (('mixers', 'phono_outputs', 'mapping', 0, 'sources', 0, 'gain'), 6.0),
                (('pipeline', 0), None), (('pipeline', -1), None), (('pipeline', 0, 'bypassed'), True),
                (('pipeline', -1, 'channels'), [0, 1]), (('pipeline',), None), (('devices',), None)):
            with self.subTest(path=path, value=value):
                self.refused(engine.to_yaml, change(path, value))
        for value in (None, [], {}, 'x'):
            self.refused(engine.to_yaml, value, code='unsafe_config')

    def test_unsafe_biamp_and_mixer_are_not_written(self):
        for corner, fine in ((800.0, True), (799.99, False), (100.0, False), (math.nan, False), (True, False)):
            with self.subTest(corner=corner):
                config = engine.build_dsp_config(None, {'topology': 'biamp'})['config']
                config['filters']['tweeter_highpass']['parameters']['freq'] = corner
                if fine:
                    self.assertIn('800.0', engine.to_yaml(config))
                else:
                    self.refused(engine.to_yaml, config)
        config = engine.build_dsp_config(None, {'topology': 'biamp'})['config']
        config['pipeline'][3]['channels'] = [2]                     # the right tweeter gets everything
        self.assertIn('tweeter', self.refused(engine.to_yaml, config, code='unsafe_config'))
        for gain, scale, fine in ((-6.03, None, True), (-6.03, 'dB', True), (-6.0, None, False), (0.0, None, False),
                                  (-6.03, 'linear', False)):
            with self.subTest(gain=gain, scale=scale):
                config = engine.build_dsp_config()['config']
                for source in config['mixers']['phono_outputs']['mapping'][2]['sources']:
                    source.update(gain=gain, scale=scale)
                if fine:
                    engine.to_yaml(config)
                else:
                    self.refused(engine.to_yaml, config, code='unsafe_config')
        config = engine.build_dsp_config()['config']
        config['pipeline'].insert(1, {'type': 'Processor', 'name': 'loud'})
        self.refused(engine.to_yaml, config, code='unsafe_config')
        for value in (math.nan, {1, 2}):
            config = engine.build_dsp_config()['config']
            config['devices']['chunksize'] = value
            self.refused(engine.to_yaml, config, code='unsafe_config')

    def test_a_failing_chain_is_not_hidden(self):
        """The configuration of a failing chain is safe and is printed, but it says that the chain fails."""
        for name, verdict, codes, words in (
                ('hot-preamp-adc-clipping-fail', 'FAIL', ['MUSIC_CLIPS'], 'which no DSP can repair'),
                ('unsafe-missing-rumble-hpf-fail', 'FAIL', ['RUMBLE_HPF_MISSING'], 'FAILS without this high-pass'),
                ('mm-long-cable-500pf-bright-warn', 'WARN', [], None), ('mm-cartridge-ideal-150pf', 'PASS', [], None)):
            with self.subTest(name=name):
                preset = engine.get_preset(name)
                built = engine.build_dsp_config(preset['chain'], preset['dsp'])
                self.assertEqual((built['chain_verdict'], built['chain_failures']), (verdict, codes))
                self.verify(built, preset['chain'])
                text = engine.dsp_yaml(built)
                self.assertEqual('FAILS' in text, words is not None)
                self.assertIn(words or '', text)
        self.assertIsNone(engine.build_dsp_config()['chain_verdict'])

    def test_tiny_values_are_valid_yaml(self):
        self.check(engine.dsp_yaml(engine.build_dsp_config(None, {'sub_delay_ms': 1e-9, 'hf_shelf_db': -1e-9})))

    def test_session_limits_are_stated(self):
        text = engine.dsp_yaml(engine.build_dsp_config())
        for words in ('sweeps at most -12 dBFS', 'identification at most -20 dBFS', '240 minutes', 'at most 38.5 Hz'):
            self.assertIn(words, text)


class PresetTest(Case):
    def test_verdicts_match_the_names(self):
        self.assertGreaterEqual(len(engine.PRESETS), 8)
        for name in engine.PRESETS:
            with self.subTest(name=name):
                expected = {'warn': 'WARN', 'fail': 'FAIL'}.get(name.rsplit('-', 1)[1], 'PASS')
                report = engine.analyze_chain(engine.get_preset(name)['chain'])
                self.assertEqual((report['verdict'], report['ok']), (expected, expected != 'FAIL'))
                self.assertEqual(report['not_judged'], [])

    def test_only_the_named_part_is_wrong(self):
        for name, part in (('mm-long-cable-500pf-bright-warn', 'loading'), ('hot-preamp-adc-clipping-fail', 'gain'),
                           ('heavy-tonearm-subsonic-warp-warn', 'tonearm'),
                           ('unsafe-missing-rumble-hpf-fail', 'rumble')):
            with self.subTest(name=name):
                report = engine.analyze_chain(engine.PRESETS[name]['chain'])
                self.assertEqual([key for key in engine.GROUPS if report[key]['verdict'] != 'PASS'], [part])

    def test_a_copy_is_returned(self):
        engine.get_preset('mm-cartridge-ideal-150pf')['chain']['gain_db'] = 99
        self.assertEqual(engine.PRESETS['mm-cartridge-ideal-150pf']['chain']['gain_db'], 40.0)

    def test_parts_not_given_are_not_passed(self):
        report = engine.analyze_chain(LOADING)
        self.assertEqual(report['not_judged'], ['tonearm', 'gain', 'rumble'])
        self.assertNotIn('gain', report)

    def test_compare(self):
        rows = engine.compare_chains([('a', IDEAL), ('b', self.chain(c_cable_pf=370.0)), ('c', LOADING)])['rows']
        self.assertEqual(set(rows[0]['difference'].values()), {0.0})
        self.assertLess(rows[1]['difference']['resonance_hz'], 0)
        self.assertIsNone(rows[2]['difference']['arm_hz'])
        for value in ([('a', IDEAL)], [], None, 'ab', [IDEAL, IDEAL], [(1, IDEAL), ('b', IDEAL)], [('a', None)] * 2):
            self.refused(engine.compare_chains, value)


class JsonInputTest(Case):
    def test_good(self):
        request = engine.parse_request(json.dumps({**IDEAL, 'dsp': {'topology': 'stereo'}}).encode())
        self.assertEqual((request['chain'], request['dsp']), (IDEAL, {'topology': 'stereo'}))
        self.assertEqual(engine.parse_request('{"dsp": null, "gain_db": null}')['dsp'], {})

    def test_bad(self):
        for data in (b'', b'{', b'[]', b'1', b'null', b'"x"', b'\xff\xfe', b'{"gain_db": NaN}', b'{"gain_db": Infinity}',
                     b'{"gain_db": -Infinity}', b'{"gain_db": 1, "gain_db": 2}', b'{"gain_db": ' + b'9' * 5000 + b'}',
                     b'[' * 9 + b']' * 9, b'[' * 60000, b'{"a":' * 5000 + b'1' + b'}' * 5000,
                     b' ' * (engine.MAX_JSON_BYTES + 1), '{"a": "\ud800"}'):
            with self.subTest(data=data[:30], size=len(data)):
                self.refused(engine.parse_request, data, code='invalid_input')
        for data in (None, 1, ['{}'], bytearray(b'{}')):
            self.refused(engine.parse_request, data, code='invalid_input')
        self.refused(engine.parse_request, '{"dsp": {"hpf_hz": 20, "hpf_hz": 25}}', code='invalid_input')
        for text in ('{"gain_db": 1e999}', '{"gain_db": true}', '{"gain_db": "40"}', '{"dsp": []}', '{"x": 1}',
                     '{"dsp": {"limiter_dbfs": 0}}', '{"dsp": {"hf_shelf_db": 3}}', '{"dsp": {"sweep_dbfs": -6}}',
                     '{"dsp": {"play_cap_minutes": 300}}', '{"dsp": {"gain": 1}}'):
            with self.subTest(text=text):
                self.refused(engine.parse_request, text)

    def test_limits_are_exact(self):
        text = json.dumps(IDEAL)
        engine.parse_request(text + ' ' * (engine.MAX_JSON_BYTES - len(text)))
        self.refused(engine.parse_request, text + ' ' * (engine.MAX_JSON_BYTES - len(text) + 1))
        self.assertIn('nested', self.refused(engine.parse_request, '[' * 9 + ']' * 9))
        self.assertIn('object', self.refused(engine.parse_request, '[' * 8 + ']' * 8))
        self.assertEqual(engine._nesting(r'{"[[[\"[[": "{{"}'), 1)

    def test_files(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as temp:
            good = Path(temp) / 'chain.json'
            good.write_text(json.dumps(IDEAL), encoding='utf-8')
            self.assertEqual(engine.read_request(str(good))['chain'], IDEAL)
            pipe = Path(temp) / 'pipe'
            os.mkfifo(pipe)
            for path in (temp, str(good) + 'x', 'a\0b', str(pipe), ''):
                with self.subTest(path=path[-6:]):
                    self.refused(engine.read_request, path, code='input_unreadable')


class CommandLineTest(Case):
    VERDICT_STATUS = {'PASS': 0, 'WARN': 0, 'FAIL': 1}

    def test_every_preset(self):
        for command, name in itertools.product(('analyze', 'loading', 'dsp-config'), engine.PRESETS):
            with self.subTest(command=command, name=name):
                status, out, err = run_main(command, '--preset', name, '--json')
                value = json.loads(out, parse_constant=self.fail)
                self.assertEqual((status, err), (self.VERDICT_STATUS[value.get('verdict', 'PASS')], ''))
                self.assertEqual(value['name'], name)
                text_status, text, err = run_main(command, '--preset', name)
                self.assertEqual((text_status, err), (status, ''))
                if command == 'dsp-config':
                    self.assertEqual(text, value['yaml'])
                    self.assertEqual(parse_yaml(text), value['config'])
                else:
                    self.assertTrue(text.startswith(f"{name}: {value['verdict']}\n"))

    def test_all(self):
        for command, status in (('analyze', 1), ('compare', 1), ('loading', 0), ('dsp-config', 0)):
            with self.subTest(command=command):
                done, out, err = run_main(command, '--all', '--json')
                self.assertEqual((done, err), (status, ''))
                value = json.loads(out)
                rows = next(value[key] for key in ('reports', 'rows', 'configs') if key in value)
                self.assertEqual([row['name'] for row in rows], list(engine.PRESETS))
                self.assertEqual(run_main(command, '--all')[0], status)
        text = run_main('dsp-config', '--all')[1]
        self.assertEqual(len([parse_yaml(part) for part in text.split('---\n')]), len(engine.PRESETS))

    def test_lists(self):
        status, out, err = run_main('presets', '--json')
        self.assertEqual((status, err, len(json.loads(out)['presets'])), (0, '', len(engine.PRESETS)))
        self.assertEqual(len(run_main('presets')[1].splitlines()), len(engine.PRESETS))
        status, out, _ = run_main('thresholds', '--json')
        safety = json.loads(out)['safety']
        self.assertEqual(status, 0)
        self.assertEqual(safety, {
            'max_eq_gain_db': 0.0, 'max_shelf_q': 0.7071, 'limiter_dbfs': [-12.0, -0.1], 'max_sweep_dbfs': -12.0,
            'max_identify_dbfs': -20.0, 'min_tweeter_hpf_hz': 800.0, 'sub_delay_ms': [0.0, 20.0],
            'max_play_minutes': 240.0})
        self.assertIn('max_shelf_q', run_main('thresholds')[1])

    def test_values(self):
        status, out, _ = run_main('analyze', '--preset', 'mm-cartridge-ideal-150pf', '--gain-db', '60', '--json')
        self.assertEqual((status, json.loads(out)['inputs']['gain_db']), (1, 60.0))
        self.assertEqual(run_main('analyze', '--enclosure', 'ported')[0], 1)
        self.assertEqual(run_main('analyze', '--enclosure', 'ported', '--rumble-hpf-hz', '25')[0], 0)
        self.assertEqual(run_main('dsp-config')[0], 0)
        out = run_main('dsp-config', '--topology', 'biamp', '--limiter-dbfs', '-6', '--json')[1]
        self.assertEqual(json.loads(out)['settings']['limiter_dbfs'], -6.0)
        self.assertEqual(run_main('compare', '--preset', 'mm-cartridge-ideal-150pf', '--preset',
                                  'mm-long-cable-500pf-bright-warn')[0], 0)

    def test_refusals(self):
        ideal = ('--preset', 'mm-cartridge-ideal-150pf')
        for argv in ((), ('unknown',), ('analyze',), ('analyze', '--preset', 'unknown'), ('analyze', '--bogus'),
                     ('analyze', *ideal, '--gain-db', '-1'), ('analyze', *ideal, '--gain-db', 'nan'),
                     ('analyze', *ideal, '--gain-db', 'inf'), ('analyze', *ideal, '--gain-db', '1e999'),
                     ('analyze', *ideal, '--gain-db', 'loud'), ('analyze', *ideal, *ideal), ('analyze', *ideal, '--all'),
                     ('analyze', '--all', '--gain-db', '40'), ('analyze', '--input', '/nonexistent/x'),
                     ('analyze', '--gain-db', '40'), ('analyze', *ideal, '--adc-ceiling-dbu', '3.9'),
                     ('analyze', *ideal, '--adc-ceiling-dbu', '24.1'), ('loading', '--enclosure', 'ported'),
                     ('compare',), ('compare', *ideal), ('compare', '--input', '-', '--input', '-'),
                     ('presets', '--preset', 'x'), ('dsp-config', '--limiter-dbfs', '0'),
                     ('dsp-config', '--limiter-dbfs', '-12.1'), ('dsp-config', '--hf-shelf-db', '3'),
                     ('dsp-config', '--hf-shelf-q', '1'), ('dsp-config', '--hpf-hz', '15'),
                     ('dsp-config', '--tweeter-hpf-hz', '799'), ('dsp-config', '--sub-delay-ms', '20.1'),
                     ('dsp-config', '--sweep-dbfs', '-11'), ('dsp-config', '--identify-dbfs', '-19'),
                     ('dsp-config', '--play-cap-minutes', '241'), ('dsp-config', '--sample-rate-hz', '1'),
                     ('dsp-config', '--topology', '\u2603'), ('dsp-config', '--auto-hf-compensation')):
            with self.subTest(argv=argv):
                status, out, err = run_main(*argv)
                self.assertEqual((status, out), (2, ''))
                self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
                if argv and argv[-1] in ('unknown', 'nan') and argv[0] == 'analyze':
                    status, out, _ = run_main(*argv, '--json')
                    self.assertEqual((status, json.loads(out)['ok']), (2, False))

    def test_input_and_stdin(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as temp:
            path = Path(temp) / 'chain.json'
            path.write_text(json.dumps({**IDEAL, 'dsp': {'topology': 'stereo'}}), encoding='utf-8')
            self.assertEqual(run_main('analyze', '--input', str(path))[0], 0)
            self.assertEqual(json.loads(run_main('dsp-config', '--input', str(path), '--json')[1])['settings'][
                'topology'], 'stereo')
            self.assertEqual(run_main('compare', '--preset', 'hot-preamp-adc-clipping-fail', '--input', str(path))[0], 1)
            for text in ('[' * 9000, 'x', '{"gain_db": NaN}', '{"dsp": {"limiter_dbfs": 1}}', ' ' * 70000):
                with self.subTest(text=text[:20]):
                    path.write_text(text, encoding='utf-8')
                    status, out, err = run_main('analyze', '--input', str(path))
                    self.assertEqual((status, out), (2, ''))
                    self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        for text, status in ((json.dumps(IDEAL), 0), ('{', 2)):
            done = spawn('analyze', '--input', '-', input=text, text=True, capture_output=True)
            self.assertEqual(done.returncode, status, done.stderr)
            self.assertNotIn('Traceback', done.stderr)


@unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
class BrokenPipeTest(Case):
    CASES = ((('analyze', '--all', '--json'), 1), (('dsp-config', '--all'), 0), (('--help',), 0),
             *(((command, *options, *form), status) for command, options, status in (
                 ('analyze', ('--preset', 'mm-cartridge-ideal-150pf'), 0),
                 ('analyze', ('--preset', 'hot-preamp-adc-clipping-fail'), 1),
                 ('loading', ('--all',), 0), ('loading', ('--all', '--r-cart-ohm', '1'), 2),
                 ('compare', ('--all',), 1), ('compare', (), 2),
                 ('dsp-config', ('--topology', 'biamp'), 0), ('dsp-config', ('--limiter-dbfs', '0'), 2),
                 ('presets', (), 0), ('presets', ('--preset', 'x'), 2),
                 ('thresholds', (), 0), ('thresholds', ('--bogus',), 2)) for form in ((), ('--json',))),
             *(((command, '--help'), 0) for command in (
                 'analyze', 'loading', 'compare', 'dsp-config', 'presets', 'thresholds')))

    def closed(self, *argv, both=False):
        """(status, stderr) with a stdout, and if wanted a stderr, that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = spawn(*argv, stdout=writer, stderr=writer if both else subprocess.PIPE, text=True)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def every_case(self, **options):
        """(argv, wanted status, status, stderr) of all cases, a few processes at a time."""
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda case: self.closed(*case[0], **options), self.CASES))
        return [(*case, *result) for case, result in zip(self.CASES, results)]

    def test_the_verdict_is_kept(self):
        for argv, status, done, err in self.every_case():
            with self.subTest(argv=argv):
                self.assertEqual(done, status)
                self.assertRegex(err, r'\Aerror: [^\n]+\n\Z' if status == 2 else r'\A\Z')

    def test_nobody_reads_the_errors_either(self):
        """As in ``command 2>&1 | true``: the status is still the one of the command."""
        for argv, status, done, _ in self.every_case(both=True):
            with self.subTest(argv=argv):
                self.assertEqual(done, status)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_a_full_disk_is_an_error(self):
        for argv in (('presets',), ('analyze', '--all'), ('--help',)):
            with self.subTest(argv=argv), open('/dev/full', 'wb') as full:
                done = spawn(*argv, stdout=full, stderr=subprocess.PIPE, text=True)
                self.assertEqual(done.returncode, 2)
                self.assertRegex(done.stderr, r'\Aerror: output: [^\n]+\n\Z')

    def test_an_error_stays_an_error(self):
        status, err = self.closed('analyze', '--preset', 'unknown', '--json')
        self.assertEqual(status, 2)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    def test_a_reader_that_stops(self):
        for argv, status in self.CASES[:2]:
            with self.subTest(argv=argv), subprocess.Popen(
                    [sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE) as process:
                process.stdout.read(1)
                process.stdout.close()
                self.assertEqual(process.stderr.read(), b'')
                self.assertEqual(process.wait(60), status)


class GuideTest(Case):
    """docs/turntable-phono-stage-engine.md shows what the engine really prints."""
    TEXT = PAGE.read_text(encoding='utf-8')

    def row(self, *cells):
        self.assertIn('\n| ' + ' | '.join(cells) + ' |\n', self.TEXT)

    def test_commands_print_what_the_page_shows(self):
        examples = re.findall(r'```sh\n(.*?)\n```\n\n```(?:text|yaml)\n(.*?)```', self.TEXT, re.S)
        self.assertEqual(len(examples), self.TEXT.count('```sh'))
        self.assertGreaterEqual(len(examples), 11)
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as temp:
            path = Path(temp) / 'my-turntable.json'
            path.write_text(re.search(r'```json\n(.*?)```', self.TEXT, re.S)[1], encoding='utf-8')
            for line, shown in examples:
                with self.subTest(line=line):
                    python, option, module, *argv = shlex.split(line)
                    self.assertEqual((python, option, module), ('python3', '-m', MODULE))
                    status, out, err = run_main(*(str(path) if word == path.name else word for word in argv))
                    self.assertEqual(out + err, shown)
                    self.assertEqual(status, 2 if err else int(argv[0] != 'dsp-config' and 'FAIL' in out
                                                               and argv[0] != 'presets'))
        self.assertEqual({shlex.split(line)[3] for line, _ in examples},
                         {'presets', 'analyze', 'loading', 'dsp-config', 'compare'})

    def test_python_example(self):
        (code, shown), = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.S)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            exec(compile(code, str(PAGE), 'exec'), {})
        self.assertEqual(printed.getvalue(), shown)

    def test_reference_tables(self):
        for l_mh in (200, 300, 400, 500, 600, 700):
            cells = []
            for load in (33000, 47000):
                wanted = engine.recommend_capacitance(l_mh, 800, load)
                cells += ['-', '-'] if wanted['target_pf'] is None else [
                    f"{wanted['min_pf']:.0f} to {wanted['max_pf']:.0f}", f"{wanted['target_pf']:.0f}"]
            with self.subTest(l_mh=l_mh):
                self.row(f'{l_mh} mH', *cells)
        for mass in (12, 18, 25, 33):
            with self.subTest(mass=mass):
                self.row(f'{mass} g', *(f'{1000 / (2 * math.pi * math.sqrt(mass * compliance)):.1f}'
                                        for compliance in (8, 12, 15, 20, 30)))
        for output in (0.3, 2.5, 4, 5, 7, 9.5):
            with self.subTest(output=output):
                gains = [ceiling + 20 * math.log10(math.sqrt(0.6) * 1000 / output) - 18
                         for ceiling in (4, 10, 16, 18, 22)]
                self.row(f'{output:g} mV', *(f'{math.floor(gain * 10) / 10:.1f}' for gain in gains))

    def test_presets_and_options(self):
        for name, preset in engine.PRESETS.items():
            with self.subTest(name=name):
                self.row(f'`{name}`', engine.analyze_chain(preset['chain'])['verdict'], preset['description'])
        for name, (low, high, unit, *_) in {**engine.CHAIN_NUMBERS, **engine.DSP_NUMBERS}.items():
            with self.subTest(name=name):
                self.assertIn(f"| `--{name.replace('_', '-')}` | " + f'{low:.10g} to {high:.10g} {unit}'.rstrip() + ' |',
                              self.TEXT)
        for name in (*engine.CHAIN_CHOICES, *engine.DSP_CHOICES, *engine.DSP_FLAGS):
            with self.subTest(name=name):
                self.assertIn(f"| `--{name.replace('_', '-')}` | ", self.TEXT)

    def test_every_finding_is_described(self):
        source = Path(engine.__file__).read_text(encoding='utf-8')
        codes = set(re.findall(r"'((?:HF|RESONANCE|LOAD|HEADROOM|MUSIC|RUMBLE)_[A-Z_]+)'", source)) - {'LOADING_OK'}
        self.assertGreaterEqual(len(codes), 12)
        for code in codes:
            with self.subTest(code=code):
                self.assertIn(f'`{code}`', self.TEXT)

    def test_links(self):
        self.assertNotIn('discussions', self.TEXT.lower())
        for words in ('/garage-audio/issues)', '/garage-audio/pulls)', '(phono-cartridge-advisor.md)',
                      '(guides/analog-and-vinyl-setup.md)'):
            self.assertIn(words, self.TEXT)


if __name__ == '__main__':
    unittest.main()
