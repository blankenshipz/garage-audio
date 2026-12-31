"""Tests of the subwoofer Qtc alignment engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import sub_qtc_alignment_engine as sub
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.sub_qtc_alignment_engine'
DOC = ROOT / 'docs' / 'sub-qtc-alignment-engine.md'
FLAT, BOOMY, PORTED, MISMATCH = SAFE = (
    'butterworth_12in_sealed_qtc_071_optimal', 'under_bench_compact_car_sub_qtc_115_boomy',
    'ported_15in_garage_sub_30hz_fb_guarded', 'ebp_mismatch_low_ebp_in_ported_box_warn')
UNSAFE = ('unsafe_positive_linkwitz_transform_boost', 'unsafe_qts_exceeds_qes')
DIRECT = ('--fs-hz', '25', '--qts', '0.5', '--qes', '0.55', '--vas-liters', '60', '--vb-liters', '60')


def sealed(**more):
    return {'fs_hz': 25.0, 'qts': 0.5, 'qes': 0.55, 'vas_liters': 60.0, 'vb_liters': 60.0,
            'enclosure_type': 'sealed', **more}


def ported(**more):
    return sealed(enclosure_type='ported', **{'fb_hz': 30.0, **more})


def at_qtc(qtc, **more):
    """A sealed box with this Qtc."""
    return sealed(vb_liters=60.0 / ((qtc / 0.5) ** 2 - 1), **more)


def level_db(freq, fc, qtc):
    """The sealed response itself, to check the closed forms against."""
    u = (freq / fc) ** 2
    return 10 * math.log10(u * u / ((1 - u) ** 2 + u / qtc ** 2))


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = sub.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class FormulaTests(unittest.TestCase):
    def test_ebp(self):
        self.assertEqual(sub.efficiency_bandwidth_product(30, 0.5), 60)

    def test_ebp_recommendation_and_its_ends(self):
        for ebp, want in ((49.9, 'sealed'), (50, 'either'), (70, 'either'), (90, 'either'), (90.1, 'ported')):
            self.assertEqual(sub.ebp_recommendation(ebp), want, ebp)

    def test_sealed_alignment_known_values(self):
        self.assertEqual(sub.sealed_alignment(30, 0.4, 90, 30), (3, 0.8, 60))

    def test_qtc_and_fc_scale_alike(self):
        _, qtc, fc = sub.sealed_alignment(27, 0.43, 71, 38)
        self.assertAlmostEqual(qtc / 0.43, fc / 27, places=12)

    def test_effective_volume(self):
        self.assertEqual(sub.effective_volume_liters(40), 40)
        self.assertAlmostEqual(sub.effective_volume_liters(40, True), 46, places=12)

    def test_f3_equals_fc_for_butterworth(self):
        self.assertAlmostEqual(sub.f3_hz(40, 1 / math.sqrt(2)), 40, places=9)

    def test_f3_known_value(self):
        self.assertAlmostEqual(sub.f3_hz(1, 1), math.sqrt((math.sqrt(5) - 1) / 2), places=12)

    def test_f3_of_bessel(self):
        self.assertAlmostEqual(sub.f3_hz(1, 1 / math.sqrt(3)), 1.2720, places=4)

    def test_response_at_f3_is_half_power(self):
        for qtc in (0.3, 0.5, 0.577, 0.7071, 0.9, 1.2, 2, 5):
            self.assertAlmostEqual(level_db(sub.f3_hz(50, qtc), 50, qtc), -10 * math.log10(2), places=9)

    def test_f3_over_fc_falls_with_qtc(self):
        ratios = [sub.f3_hz(1, step / 20) for step in range(6, 60)]
        self.assertEqual(ratios, sorted(ratios, reverse=True))

    def test_no_peak_up_to_butterworth(self):
        for qtc in (0.1, 0.5, 0.577, 0.7, 0.7071, 1 / math.sqrt(2), math.nextafter(1 / math.sqrt(2), 1)):
            peak, _ = sub.resonance_peak(40, qtc)
            self.assertAlmostEqual(peak, 0.0, places=6)
        self.assertEqual(sub.resonance_peak(40, 1 / math.sqrt(2)), (0.0, None))
        self.assertEqual(sub.resonance_peak(40, math.nextafter(1 / math.sqrt(2), 1)), (0.0, None))

    def test_peak_known_value(self):
        self.assertAlmostEqual(sub.resonance_peak(40, 1)[0], 20 * math.log10(1 / math.sqrt(0.75)), places=12)
        self.assertAlmostEqual(sub.resonance_peak(40, 1)[1], 40 * math.sqrt(2), places=9)

    def test_peak_is_the_maximum_of_the_response(self):
        for qtc in (0.8, 0.9, 1.15, 1.2, 2, 4):
            peak, freq = sub.resonance_peak(50, qtc)
            self.assertAlmostEqual(level_db(freq, 50, qtc), peak, places=9)
            self.assertLess(max(level_db(freq * factor, 50, qtc) for factor in (0.5, 0.99, 1.01, 2)), peak)

    def test_subsonic_floor(self):
        self.assertEqual(sub.subsonic_floor_hz('sealed'), 18)
        self.assertEqual(sub.subsonic_floor_hz('ported', 20), 18)
        self.assertEqual(sub.subsonic_floor_hz('ported', 24), 18)
        self.assertEqual(sub.subsonic_floor_hz('ported', 40), 30)


class SealedTests(unittest.TestCase):
    def test_butterworth_box(self):
        report = sub.analyze(sealed())
        found = report['alignment']
        self.assertEqual((found['qtc'], found['fc_hz'], found['f3_hz']), (0.7071, 35.3553, 35.3553))
        self.assertEqual((found['peak_db'], found['peak_hz'], report['damping_filter']), (0.0, None, None))
        self.assertIn(sub.SEALED_QTC_OPTIMAL, report['flags'])

    def test_boomy_box_gets_a_cut(self):
        report = sub.analyze(at_qtc(1.2))
        cut = report['damping_filter']
        self.assertGreater(report['alignment']['peak_db'], 2)
        self.assertAlmostEqual(cut['gain_db'], -report['alignment']['peak_db'], delta=0.0051)
        self.assertLessEqual(cut['gain_db'], 0)
        self.assertAlmostEqual(cut['freq_hz'], report['alignment']['peak_hz'], delta=0.0051)
        self.assertIn(sub.SEALED_HIGH_QTC_BOOMY_DAMPED, report['flags'])

    def test_box_with_the_cut_has_no_hump(self):
        for qtc in (0.86, 1, 1.15, 1.5, 2.5, 5, 10):
            report = sub.analyze(at_qtc(qtc, fs_hz=20, qes=0.5))
            config, fc = parse_emitted_yaml(report['yaml']), report['alignment']['fc_hz']
            freqs = [fc * 2 ** (step / 24) for step in range(-24, 73)]
            chain = analyze_chain_response(config, frequencies_hz=freqs)['channels'][0]['magnitude_db']
            total = [have + level_db(freq, fc, qtc) for have, freq in zip(chain, freqs)]
            self.assertLess(max(total), 0.02, qtc)

    def test_dip_beside_the_cut_is_as_documented(self):
        for qtc, dip in ((1.15, 0.23), (1.5, 0.64)):
            report = sub.analyze(at_qtc(qtc, limiter_db=-1))
            config, found = parse_emitted_yaml(report['yaml']), report['alignment']
            freqs = [found['peak_hz'] * 2 ** (step / 48) for step in range(200)]
            chain = analyze_chain_response(config, frequencies_hz=freqs)['channels'][0]['magnitude_db']
            low = min(have + level_db(freq, found['fc_hz'], qtc) for have, freq in zip(chain, freqs))
            self.assertAlmostEqual(low, -dip, delta=0.03)

    def test_polyfil_lowers_qtc_and_fc(self):
        plain, stuffed = (sub.analyze(sealed(polyfil_stuffing=flag))['alignment'] for flag in (False, True))
        self.assertLess(stuffed['qtc'], plain['qtc'])
        self.assertLess(stuffed['fc_hz'], plain['fc_hz'])
        self.assertEqual(stuffed['vb_eff_liters'], 69)
        self.assertAlmostEqual(stuffed['qtc'], 0.5 * math.sqrt(1 + 60 / 69), places=4)

    def test_flags_by_qtc(self):
        bands = {sub.SEALED_QTC_OPTIMAL, sub.SEALED_HIGH_QTC_BOOMY_DAMPED, sub.SEALED_OVERDAMPED_LARGE_BOX}
        for qtc, want in ((0.52, sub.SEALED_OVERDAMPED_LARGE_BOX), (0.577, None), (0.601, sub.SEALED_QTC_OPTIMAL),
                          (0.799, sub.SEALED_QTC_OPTIMAL), (0.82, None), (0.849, None),
                          (0.851, sub.SEALED_HIGH_QTC_BOOMY_DAMPED), (2, sub.SEALED_HIGH_QTC_BOOMY_DAMPED)):
            report = sub.analyze(at_qtc(qtc))
            self.assertEqual(bands & set(report['flags']), {want} - {None}, qtc)
            self.assertEqual(report['damping_filter'] is not None, qtc > 0.85, qtc)

    def test_default_and_own_high_pass(self):
        self.assertEqual(sub.analyze(sealed())['inputs']['sub_hpf_hz'], 18)
        self.assertEqual(sub.analyze(sealed(sub_hpf_hz=25))['inputs']['sub_hpf_hz'], 25)

    def test_tuning_of_a_sealed_box_is_noted(self):
        self.assertTrue(any('fb_hz' in note for note in sub.analyze(sealed(fb_hz=30))['notes']))

    def test_no_ported_flag(self):
        self.assertNotIn(sub.PORTED_SUBSONIC_GUARD_ACTIVE, sub.analyze(sealed())['flags'])

    def test_absurdly_small_box_is_refused(self):
        for values in (sealed(vb_liters=0.001), sealed(vb_liters=5e-324), sealed(qts=1e-200, qes=1e-200)):
            with self.assertRaises(sub.QtcAlignmentError) as caught:
                sub.analyze(values)
            self.assertEqual(caught.exception.code, 'unusable_alignment')


class EbpTests(unittest.TestCase):
    def test_value_and_recommendation(self):
        report = sub.analyze(sealed(fs_hz=30, qes=0.5))
        self.assertEqual((report['ebp'], report['ebp_favors']), (60, 'either'))

    def test_sealed_mismatch_starts_above_95(self):
        for fs, want in ((47.5, False), (47.6, True)):
            report = sub.analyze(sealed(fs_hz=fs, qts=0.45, qes=0.5))
            self.assertEqual(sub.EBP_ENCLOSURE_MISMATCH_WARN in report['flags'], want, fs)
            self.assertEqual(report['verdict'], 'warn' if want else 'pass')

    def test_ported_mismatch_starts_below_45(self):
        for fs, want in ((22.5, False), (22.4, True)):
            report = sub.analyze(ported(fs_hz=fs, qts=0.45, qes=0.5))
            self.assertEqual(sub.EBP_ENCLOSURE_MISMATCH_WARN in report['flags'], want, fs)

    def test_mismatch_names_the_better_box(self):
        self.assertTrue(any('favors a sealed box' in note for note in sub.analyze(MISMATCH)['notes']))


class PortedTests(unittest.TestCase):
    def test_default_high_pass_is_the_floor(self):
        for fb, floor in ((5.1, 18), (20, 18), (24, 18), (30, 22.5), (40, 30), (120, 90)):
            report = sub.analyze(ported(fb_hz=fb))
            self.assertEqual(report['inputs']['sub_hpf_hz'], floor, fb)
            self.assertEqual(report['alignment']['subsonic_floor_hz'], floor, fb)

    def test_floor_itself_is_accepted_and_less_is_not(self):
        self.assertEqual(sub.analyze(ported(sub_hpf_hz=22.5))['verdict'], 'pass')
        with self.assertRaisesRegex(sub.QtcAlignmentError, '22.5 Hz'):
            sub.analyze(ported(sub_hpf_hz=22.49))

    def test_floor_of_18_hz_for_a_low_tuning(self):
        with self.assertRaises(sub.QtcAlignmentError):
            sub.analyze(ported(fb_hz=20, sub_hpf_hz=17.9))

    def test_higher_corner_is_kept_in_the_yaml(self):
        config = parse_emitted_yaml(sub.analyze(ported(sub_hpf_hz=27))['yaml'])
        self.assertEqual(config['filters']['subsonic_highpass']['parameters']['freq'], 27)

    def test_fourth_order_high_pass(self):
        values = parse_emitted_yaml(sub.analyze(PORTED)['yaml'])['filters']['subsonic_highpass']['parameters']
        self.assertEqual((values['type'], values['order'], values['freq']), ('ButterworthHighpass', 4, 22.5))

    def test_ratios(self):
        found = sub.analyze(ported(vb_liters=90, fb_hz=30))['alignment']
        self.assertEqual((found['vb_vas_ratio'], found['fb_fs_ratio']), (1.5, 1.2))

    def test_unusual_ratios_are_noted(self):
        self.assertEqual(sub.analyze(ported())['notes'], [])
        self.assertIn('Vb / Vas', sub.analyze(ported(vb_liters=10))['notes'][0])
        self.assertIn('Fb / Fs', sub.analyze(ported(fb_hz=60))['notes'][0])

    def test_guard_flag_and_no_sealed_numbers(self):
        report = sub.analyze(ported())
        self.assertIn(sub.PORTED_SUBSONIC_GUARD_ACTIVE, report['flags'])
        self.assertNotIn('qtc', report['alignment'])
        self.assertIsNone(report['damping_filter'])

    def test_polyfil_is_not_counted(self):
        stuffed = sub.analyze(ported(polyfil_stuffing=True))
        self.assertEqual(stuffed['alignment'], sub.analyze(ported())['alignment'])
        self.assertTrue(any('polyfil' in note for note in stuffed['notes']))


class RefusalTests(unittest.TestCase):
    def refused(self, values, field):
        with self.assertRaises(sub.QtcAlignmentError) as caught:
            sub.analyze(values)
        self.assertIn(field, caught.exception.message)

    def test_linkwitz_boost(self):
        self.refused(sealed(allow_positive_linkwitz_boost=True), 'allow_positive_linkwitz_boost')
        self.refused(ported(allow_positive_linkwitz_boost=True), 'allow_positive_linkwitz_boost')
        self.assertTrue(sub.analyze(sealed(allow_positive_linkwitz_boost=False))['ok'])

    def test_fs(self):
        for value in (0, -1, 200.01):
            self.refused(sealed(fs_hz=value), 'fs_hz')
        self.assertTrue(sub.analyze(sealed(fs_hz=200))['ok'])

    def test_qts(self):
        for value in (0, -0.1, 2.51):
            self.refused(sealed(qts=value, qes=3), 'qts')
        self.assertTrue(sub.analyze(sealed(qts=2.5, qes=3))['ok'])

    def test_qes(self):
        for value in (0, -0.1, 3.01):
            self.refused(sealed(qes=value), 'qes')

    def test_qts_above_qes(self):
        self.refused(sealed(qts=0.56), '1/Qts')
        self.assertTrue(sub.analyze(sealed(qts=0.55))['ok'])

    def test_vas(self):
        for value in (0, -5, 2000.1):
            self.refused(sealed(vas_liters=value), 'vas_liters')
        self.assertTrue(sub.analyze(sealed(vas_liters=2000, vb_liters=2000))['ok'])

    def test_vb(self):
        for value in (0, -5, 2000.1):
            self.refused(sealed(vb_liters=value), 'vb_liters')

    def test_missing_tuning(self):
        self.refused(ported(fb_hz=None), 'fb_hz')

    def test_tuning_range(self):
        for value in (-1, 0, 5, 120.1):
            self.refused(ported(fb_hz=value), 'fb_hz')

    def test_sealed_high_pass_floor(self):
        for value in (-20, 0, 17.99):
            self.refused(sealed(sub_hpf_hz=value), 'sub_hpf_hz')
        self.assertTrue(sub.analyze(sealed(sub_hpf_hz=18))['ok'])

    def test_high_pass_that_mutes_the_sub(self):
        self.refused(sealed(sub_hpf_hz=120.1), 'sub_hpf_hz')
        self.assertTrue(sub.analyze(sealed(sub_hpf_hz=120))['ok'])

    def test_limiter(self):
        for value in (-12.01, -0.09, 0, 3):
            self.refused(sealed(limiter_db=value), 'limiter_db')
        for value in (-12, -0.1):
            self.assertEqual(sub.analyze(sealed(limiter_db=value))['inputs']['limiter_db'], value)

    def test_enclosure(self):
        for value in ('bandpass', 'Sealed', '', 1, ['sealed']):
            self.refused(sealed(enclosure_type=value), 'enclosure_type')

    def test_not_a_finite_number(self):
        for field in ('fs_hz', 'qts', 'qes', 'vas_liters', 'vb_liters', 'fb_hz', 'sub_hpf_hz', 'limiter_db'):
            for value in (math.nan, math.inf, -math.inf, '30', True, [30], 10 ** 400):
                with self.subTest(field=field, value=str(value)[:9]):
                    self.refused(ported(**{field: value}), field)

    def test_flags_must_be_bool(self):
        for field in ('polyfil_stuffing', 'allow_positive_linkwitz_boost'):
            self.refused(sealed(**{field: 1}), field)

    def test_missing_fields(self):
        for field in sub.REQUIRED:
            self.refused(sealed(**{field: None}), field)

    def test_unknown_field_and_wrong_type(self):
        self.refused(sealed(boost_db=3), 'unknown field')
        self.refused([1], 'request')

    def test_unknown_preset(self):
        self.refused('no_such_preset', 'preset')


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(sub.PRESETS), SAFE + UNSAFE)
        self.assertEqual([item['name'] for item in sub.list_presets() if item['refused']], list(UNSAFE))

    def test_flat_preset(self):
        report = sub.analyze(FLAT)
        self.assertAlmostEqual(report['alignment']['qtc'], 0.7071, places=4)
        self.assertEqual(report['flags'], [sub.SEALED_QTC_OPTIMAL, sub.NO_POSITIVE_LINKWITZ_BOOST_VERIFIED])

    def test_boomy_preset(self):
        report = sub.analyze(BOOMY)
        self.assertAlmostEqual(report['alignment']['qtc'], 1.15, places=2)
        self.assertEqual(report['flags'], [sub.SEALED_HIGH_QTC_BOOMY_DAMPED, sub.NO_POSITIVE_LINKWITZ_BOOST_VERIFIED])
        self.assertLess(report['damping_filter']['gain_db'], -2)

    def test_ported_preset(self):
        report = sub.analyze(PORTED)
        self.assertEqual(report['inputs']['fb_hz'], 30)
        self.assertEqual(report['flags'], [sub.PORTED_SUBSONIC_GUARD_ACTIVE, sub.NO_POSITIVE_LINKWITZ_BOOST_VERIFIED])

    def test_mismatch_preset(self):
        report = sub.analyze(MISMATCH)
        self.assertLess(report['ebp'], 45)
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn(sub.EBP_ENCLOSURE_MISMATCH_WARN, report['flags'])

    def test_preset_request_is_a_copy(self):
        sub.preset_request(FLAT)['fs_hz'] = 1
        self.assertEqual(sub.preset_request(FLAT)['fs_hz'], 25)


class YamlTests(unittest.TestCase):
    def test_presets_lint_without_violations_and_warnings(self):
        for name in SAFE:
            with self.subTest(name):
                fb = sub.preset_request(name).get('fb_hz')
                options = {'ported_sub_channels': [0], 'port_tuning_hz': fb} if fb else {}
                report = lint_dsp_config(parse_emitted_yaml(sub.emit_camilladsp_yaml(name)), speaker_mode='2.1',
                                         **options)
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_no_gain_is_positive(self):
        for name in SAFE:
            gains = [float(value) for value in re.findall(r'"gain": (-?[\d.]+)', sub.emit_camilladsp_yaml(name))]
            self.assertGreaterEqual(len(gains), 2)
            self.assertLessEqual(max(gains), 0)

    def test_limiter_is_last_on_the_output(self):
        for name in SAFE:
            config = parse_emitted_yaml(sub.emit_camilladsp_yaml(name))
            step = config['pipeline'][-1]
            self.assertEqual((step['channels'], step['names'][-1]), ([0], 'limiter'))
            self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -1)
            self.assertEqual(set(step['names']), set(config['filters']))

    def test_only_the_boomy_box_has_a_peaking_filter(self):
        self.assertEqual([name for name in SAFE if '"Peaking"' in sub.emit_camilladsp_yaml(name)], [BOOMY])
        self.assertFalse([name for name in SAFE if 'LinkwitzTransform' in sub.emit_camilladsp_yaml(name)])

    def test_audit_finds_a_boost_and_a_missing_limiter(self):
        text = sub.emit_camilladsp_yaml(BOOMY)
        self.assertEqual(sub.audit_yaml(text)[1], [])
        self.assertTrue(sub.audit_yaml(text.replace('"gain": -2.12', '"gain": 2.12'))[1])
        self.assertTrue(sub.audit_yaml(text.replace(', "limiter"]', ']'))[1])

    def test_audit_checks_the_ported_high_pass(self):
        text = sub.emit_camilladsp_yaml(PORTED)
        self.assertTrue(sub.audit_yaml(text.replace('"freq": 22.5', '"freq": 12.0'), 30)[1])

    def test_edges_of_the_inputs_lint_clean_or_are_refused(self):
        for values in (sealed(fs_hz=200), sealed(fs_hz=0.5), ported(fb_hz=5.01), ported(fb_hz=120),
                       at_qtc(14), sealed(qts=0.01)):
            try:
                self.assertEqual(sub.analyze(values)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})
            except sub.QtcAlignmentError as error:
                self.assertEqual(error.code, 'unusable_alignment')


class CliTests(unittest.TestCase):
    def test_json(self):
        code, out, err = cli('--preset', BOOMY, '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), sub.analyze(BOOMY))

    def test_emit_yaml(self):
        for name in SAFE:
            code, out, err = cli('--preset', name, '--emit-yaml')
            self.assertEqual((code, out, err), (0, sub.emit_camilladsp_yaml(name), ''))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(sub.PRESETS)))
        self.assertEqual(json.loads(run_main('--list-presets', '--json')[1])['presets'], sub.list_presets())

    def test_unsafe_presets(self):
        for name in (*UNSAFE, 'no_such_preset'):
            for more in ((), ('--emit-yaml',)):
                code, out, err = cli('--preset', name, *more)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))
                self.assertNotIn('Traceback', err)

    def test_refusal_as_json(self):
        code, out, _ = run_main('--preset', UNSAFE[0], '--json')
        self.assertEqual((code, json.loads(out)['error']['code']), (2, 'unsafe_request'))

    def test_direct_input(self):
        code, out, _ = run_main(*DIRECT, '--enclosure-type', 'sealed', '--json')
        self.assertEqual((code, json.loads(out)['alignment']['qtc'], json.loads(out)['name']), (0, 0.7071, 'custom'))

    def test_options_replace_values_of_a_preset(self):
        out = json.loads(run_main('--preset', BOOMY, '--polyfil-stuffing', '--limiter-db', '-3', '--json')[1])
        self.assertEqual((out['name'], out['inputs']['limiter_db']), ('custom', -3))
        self.assertLess(out['alignment']['qtc'], sub.analyze(BOOMY)['alignment']['qtc'])

    def test_unsafe_options(self):
        for more in (('--allow-positive-linkwitz-boost',), ('--fs-hz', 'nan'), ('--fs-hz', 'abc'), ('--qts', '0.6'),
                     ('--limiter-db', '0'), ('--sub-hpf-hz', '10'), ('--enclosure-type', 'ported'),
                     ('--enclosure-type', 'horn')):
            code, out, err = run_main('--preset', FLAT, *more)
            self.assertEqual((code, out), (2, ''), more)
            self.assertIn('error: ', err)

    def test_nothing_given_and_two_formats(self):
        self.assertEqual(run_main()[0], 2)
        self.assertEqual(run_main('--preset', FLAT, '--json', '--emit-yaml')[0], 2)

    def test_deterministic(self):
        self.assertEqual(cli('--preset', PORTED, '--json'), cli('--preset', PORTED, '--json'))


class RepositoryTests(unittest.TestCase):
    def test_registered_as_a_synthetic_test(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertEqual(tests.count('sub_qtc_alignment_engine.py'), 1)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(sub.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_guide_exists_without_a_link_to_a_disabled_feature(self):
        self.assertNotIn('discussions', DOC.read_text(encoding='utf-8').lower())

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 6)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command.replace('\\\n', ' '))
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
