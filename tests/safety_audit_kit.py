"""The Safety-Invariant Audit Kit and its field guide. Synthetic, standard library only: no sound, no network."""
import ast
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / 'examples/safety-audit-kit/audit_config.py'
SAMPLES = ROOT / 'examples/safety-audit-kit/sample_configs.json'
GUIDE = ROOT / 'docs/ARCHITECTURE_AND_SAFETY_INVARIANTS.md'

spec = importlib.util.spec_from_file_location('safety_audit_config', KIT)
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)

SAFE = ('starter_2_0_stereo_safe', 'workshop_2_1_ported_30hz_safe', 'active_biamp_2way_tweeter_guarded_safe',
        'night_mode_cut_only_shelf_safe')
UNSAFE = {
    'unsafe_positive_eq_and_shelf_overshoot': ['POSITIVE_GAIN', 'SHELF_Q_TOO_HIGH'],
    'unsafe_biamp_400hz_tweeter_and_no_limiter': ['LIMITER_DISABLED', 'LIMITER_MISSING', 'TWEETER_HIGHPASS_UNSAFE'],
    'unsafe_ported_10hz_subsonic_and_6hr_playcap': ['PLAY_CAP', 'SUBSONIC_HIGHPASS_UNSAFE']}
CODES = {'LIMITER_RANGE': 1, 'LIMITER_DISABLED': 1, 'LIMITER_MISSING': 1, 'LIMITER_NOT_LAST': 1, 'POSITIVE_GAIN': 2,
         'SHELF_Q_TOO_HIGH': 3, 'TWEETER_HIGHPASS_UNSAFE': 4, 'DELAY_RANGE': 5, 'SUBSONIC_HIGHPASS_UNSAFE': 6,
         'SWEEP_TOO_LOUD': 7, 'IDENTIFY_TOO_LOUD': 8, 'PLAY_CAP': 9, 'RESTART_POLICY': 10}


def cli(*args):
    """(exit status, stdout, stderr) of the command line, in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = kit.main(list(args))
        except SystemExit as stop:          # argparse
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def bundle(state=None, layout='stereo', **fields):
    return {'name': 'case', 'layout': layout, 'state': state or {}, **fields}


def ported(corner=24.0, tuning=30.0, **more):
    return bundle({'crossover': {'sub_enclosure': 'ported', 'port_tune_hz': tuning, 'subsonic_highpass_hz': corner,
                                 'sub_lowpass_hz': 80.0, 'mains_highpass_hz': 80.0, **more}}, '2.1')


def biamp(corner=2200.0, **more):
    return bundle({'crossover': {'tweeter_highpass_hz': corner, **more}}, 'biamp')


def band(gain=-3.0, q=0.7, kind='peaking', freq=100.0):
    return {'freq_hz': freq, 'gain_db': gain, 'q': q, 'kind': kind}


class Case(unittest.TestCase):
    def audit(self, item):
        return kit.audit_bundle(item)[0]

    def passes(self, item):
        report = self.audit(item)
        self.assertEqual(([], kit.PASSED), (report['codes'], report['status']))
        self.assertEqual((0, 0), (report['linter']['violations'], report['linter']['warnings']))
        return report

    def fails(self, item, *codes):
        report = self.audit(item)
        self.assertEqual((sorted(codes), kit.FAILED), (report['codes'], report['status']))
        for violation in report['violations']:
            self.assertEqual(CODES[violation['code']], violation['invariant'])
        return report

    def refuses(self, item, text=''):
        with self.assertRaises(kit.AuditError) as caught:
            kit.audit_bundle(item)
        self.assertIn(text, str(caught.exception))


class Samples(Case):
    def setUp(self):
        self.bundles = {item['name']: item for item in kit.read_bundles(SAMPLES)}

    def check_safe(self, name):
        self.passes(self.bundles[name])
        self.assertEqual(kit.PASSED, self.bundles[name]['expected_status'])
        status, out, err = cli('--config', name)
        self.assertEqual((0, ''), (status, err))
        self.assertIn('DSP linter: pass, 0 violations, 0 warnings\nStatus: AUDIT_PASSED_ALL_INVARIANTS', out)

    def check_unsafe(self, name):
        self.fails(self.bundles[name], *UNSAFE[name])
        self.assertEqual(UNSAFE[name], sorted(self.bundles[name]['expected_codes']))
        status, out, _ = cli('--config', name)
        self.assertEqual(1, status)
        self.assertIn('Status: AUDIT_FAILED_SAFETY_VIOLATIONS\nCodes: ' + ', '.join(UNSAFE[name]), out)

    def test_exactly_the_seven_names(self):
        self.assertEqual([*SAFE, *UNSAFE], list(self.bundles))

    def test_no_host_values_in_samples(self):
        self.assertNotRegex(SAMPLES.read_text(encoding='utf-8'), r'\d+\.\d+\.\d+\.\d+|hw:|/home/')

    def test_starter_stereo(self):
        self.check_safe(SAFE[0])

    def test_workshop_ported(self):
        self.check_safe(SAFE[1])

    def test_active_biamp(self):
        self.check_safe(SAFE[2])

    def test_night_mode(self):
        self.check_safe(SAFE[3])

    def test_unsafe_eq_and_shelf(self):
        self.check_unsafe('unsafe_positive_eq_and_shelf_overshoot')

    def test_unsafe_biamp(self):
        self.check_unsafe('unsafe_biamp_400hz_tweeter_and_no_limiter')

    def test_unsafe_ported(self):
        self.check_unsafe('unsafe_ported_10hz_subsonic_and_6hr_playcap')


class Invariants(Case):
    def limiter(self, **values):
        return bundle({'limiters': {'mains_l': values}})

    def test_1_limiter_too_high(self):
        self.fails(self.limiter(ceiling_dbfs=0.0), 'LIMITER_RANGE')

    def test_1_limiter_above_full_scale_is_seen_by_the_linter(self):
        report = self.fails(self.limiter(ceiling_dbfs=1.0), 'LIMITER_RANGE')
        self.assertIn('dsp_linter', report['violations'][0]['found_by'])

    def test_1_limiter_too_low(self):
        self.fails(self.limiter(ceiling_dbfs=-12.1), 'LIMITER_RANGE')

    def test_1_limiter_bounds_are_inclusive(self):
        self.passes(self.limiter(ceiling_dbfs=-12.0))
        self.passes(self.limiter(ceiling_dbfs=-0.1))

    def test_1_limiter_disabled_is_also_missing(self):
        report = self.fails(self.limiter(enabled=False), 'LIMITER_DISABLED', 'LIMITER_MISSING')
        self.assertEqual(['audit_kit', 'dsp_linter'], report['violations'][1]['found_by'])

    def test_1_shared_limiter_disabled(self):
        self.fails(bundle({'limiters': {'mains': {'enabled': False}}}), 'LIMITER_DISABLED', 'LIMITER_MISSING')

    def test_1_unrouted_limiter_disabled_still_fails(self):
        self.fails(bundle({'limiters': {'sub': {'enabled': False}}}), 'LIMITER_DISABLED')

    def test_1_limiter_not_last(self):
        state = kit.read_state(bundle({'mains_delay_ms': 2.0}))
        config = kit.build_camilladsp(state, 'stereo')
        config['pipeline'][1]['names'].reverse()
        found = kit._Violations()
        kit.check_pipeline(config, found)
        self.assertEqual([('LIMITER_NOT_LAST', 'output.mains_l')], list(found.items))

    def test_1_linter_warning_for_a_late_filter_is_mapped(self):
        state = kit.read_state(bundle({'eq_bands': {'mains_l': [band()]}}))
        config = kit.build_camilladsp(state, 'stereo')
        config['pipeline'][1]['names'].reverse()
        found = kit._Violations()
        kit.check_linter(kit.run_linter(config, 'stereo', state), kit.LAYOUTS['stereo'], found)
        self.assertEqual({'LIMITER_NOT_LAST'}, found.codes())

    def test_2_positive_eq(self):
        report = self.fails(bundle({'eq_bands': {'mains_l': [band(0.5, 1.0)]}}), 'POSITIVE_GAIN')
        self.assertEqual(['agent_policy_engine', 'audit_kit', 'dsp_linter'], report['violations'][0]['found_by'])

    def test_2_positive_shelf(self):
        self.fails(bundle({'eq_bands': {'mains': [band(2.0, 0.7, 'lowshelf')]}}), 'POSITIVE_GAIN')

    def test_2_boost_hidden_by_the_mono_trim(self):
        self.fails(bundle({'eq_bands': {'sub': [band(3.0, 1.0)]}}, '2.1'), 'POSITIVE_GAIN')

    def test_2_positive_zone_gain(self):
        self.fails(bundle({'zone_gains_db': {'garage': 1.0}}), 'POSITIVE_GAIN')

    def test_2_positive_volume(self):
        self.fails(bundle({'playback_active': True, 'playback': {'duration_min': 5, 'volume_dbfs': 0.1}}),
                   'POSITIVE_GAIN')

    def test_2_zero_gain_is_safe(self):
        self.passes(bundle({'eq_bands': {'mains': [band(0.0, 1.0)]}, 'zone_gains_db': {'garage': 0}}))

    def test_3_low_shelf_q(self):
        report = self.fails(bundle({'eq_bands': {'mains': [band(-6.0, 1.2, 'lowshelf')]}}), 'SHELF_Q_TOO_HIGH')
        self.assertEqual(['audit_kit', 'dsp_linter'], report['violations'][0]['found_by'])
        self.assertEqual('ALLOW_DIRECT', report['policy_verdict'])      # the gap that the kit closes

    def test_3_high_shelf_q(self):
        self.fails(bundle({'eq_bands': {'mains_r': [band(-6.0, 0.9, 'highshelf', 6000.0)]}}), 'SHELF_Q_TOO_HIGH')

    def test_3_just_above_the_bound(self):
        self.fails(bundle({'eq_bands': {'mains': [band(-6.0, 0.7072, 'lowshelf')]}}), 'SHELF_Q_TOO_HIGH')

    def test_3_at_the_bound(self):
        self.passes(bundle({'eq_bands': {'mains': [band(-6.0, 0.7071, 'lowshelf')]}}))

    def test_3_default_q_is_safe(self):
        self.passes(bundle({'eq_bands': {'mains': [{'freq_hz': 90, 'gain_db': -6, 'kind': 'lowshelf'}]}}))

    def test_3_peaking_q_is_not_limited(self):
        self.passes(bundle({'eq_bands': {'mains': [band(-6.0, 6.0)]}}))

    def test_3_linter_is_credited_for_the_right_output(self):
        report = self.fails(bundle({'eq_bands': {'mains_l': [band(-6.0, 1.2, 'lowshelf')]},
                                    'zone_gains_db': {'garage': 1.0}}), 'POSITIVE_GAIN', 'SHELF_Q_TOO_HIGH')
        self.assertEqual([False, True], ['dsp_linter' in item['found_by'] for item in report['violations']])

    def test_4_tweeter_below_the_floor(self):
        report = self.fails(biamp(799.0), 'TWEETER_HIGHPASS_UNSAFE')
        self.assertEqual(3, len(report['violations'][0]['found_by']))

    def test_4_tweeter_at_the_floor(self):
        self.passes(biamp(800.0))

    def test_4_tweeter_missing(self):
        self.fails(biamp(None), 'TWEETER_HIGHPASS_UNSAFE')

    def test_4_tweeter_disabled(self):
        self.fails(biamp(tweeter_highpass_enabled=False), 'TWEETER_HIGHPASS_UNSAFE')

    def test_4_layout_alone_demands_it(self):
        self.fails(bundle(layout='biamp'), 'TWEETER_HIGHPASS_UNSAFE')

    def test_4_tone_on_an_unprotected_tweeter(self):
        item = bundle(tones=[{'type': 'run_identify', 'channel': 'tweeter_l', 'level_dbfs': -40}])
        self.fails(item, 'TWEETER_HIGHPASS_UNSAFE')

    def test_5_negative_delay(self):
        report = self.fails(bundle({'sub_delay_ms': -0.1}, '2.1'), 'DELAY_RANGE')
        self.assertIn('dsp_linter', report['violations'][0]['found_by'])

    def test_5_delay_above_20_ms(self):
        self.fails(bundle({'sub_delay_ms': 20.1}, '2.1'), 'DELAY_RANGE')

    def test_5_mains_delay(self):
        self.fails(bundle({'mains_delay_ms': 25}), 'DELAY_RANGE')

    def test_5_bounds_are_inclusive(self):
        self.passes(bundle({'sub_delay_ms': 20.0, 'mains_delay_ms': 0.0}, '2.1'))

    def test_6_between_linter_and_engine(self):
        report = self.fails(ported(21.0), 'SUBSONIC_HIGHPASS_UNSAFE')   # 0.65 * 30 = 19.5, 0.75 * 30 = 22.5
        self.assertEqual(['agent_policy_engine', 'audit_kit'], report['violations'][0]['found_by'])

    def test_6_below_both(self):
        self.assertIn('dsp_linter', self.fails(ported(19.0), 'SUBSONIC_HIGHPASS_UNSAFE')['violations'][0]['found_by'])

    def test_6_at_the_floor(self):
        self.passes(ported(22.5))

    def test_6_never_below_18_hz(self):
        self.fails(ported(17.0, 20.0), 'SUBSONIC_HIGHPASS_UNSAFE')
        self.passes(ported(18.0, 20.0))

    def test_6_missing_or_disabled(self):
        self.fails(ported(None), 'SUBSONIC_HIGHPASS_UNSAFE')
        self.fails(ported(subsonic_highpass_enabled=False), 'SUBSONIC_HIGHPASS_UNSAFE')

    def test_6_unknown_tuning(self):
        self.fails(ported(tuning=None), 'SUBSONIC_HIGHPASS_UNSAFE')
        self.fails(ported(tuning=0), 'SUBSONIC_HIGHPASS_UNSAFE')

    def test_6_sealed_needs_none(self):
        self.passes(bundle({'crossover': {'sub_enclosure': 'sealed', 'sub_lowpass_hz': 80}}, '2.1'))

    def tone(self, kind, level):
        return bundle(tones=[{'type': kind, 'channel': 'mains_l', 'level_dbfs': level}])

    def test_7_sweep(self):
        self.fails(self.tone('run_sweep', -11.9), 'SWEEP_TOO_LOUD')
        self.passes(self.tone('run_sweep', -12.0))

    def test_8_identify(self):
        self.fails(self.tone('run_identify', -19.9), 'IDENTIFY_TOO_LOUD')
        self.passes(self.tone('run_identify', -20.0))

    def test_8_tones_are_judged_on_an_unsafe_state_too(self):
        item = self.tone('run_identify', -10)
        item['state'] = {'systemd': {'restart': 'always'}}
        report = self.fails(item, 'IDENTIFY_TOO_LOUD', 'RESTART_POLICY')
        self.assertEqual(['agent_policy_engine', 'audit_kit'], report['violations'][0]['found_by'])

    def test_9_play_cap(self):
        self.fails(bundle({'systemd': {'play_cap_min': 240.5}}), 'PLAY_CAP')
        self.fails(bundle({'systemd': {'play_cap_min': 0}}), 'PLAY_CAP')
        self.passes(bundle({'systemd': {'play_cap_min': 240}}))

    def test_9_playback_duration(self):
        for minutes in (0, -5, 241):
            with self.subTest(minutes=minutes):
                self.fails(bundle({'playback_active': True, 'playback': {'duration_min': minutes}}), 'PLAY_CAP')

    def test_10_restart(self):
        for value in ('always', 'on-failure', ''):
            with self.subTest(value=value):
                self.fails(bundle({'systemd': {'restart': value}}), 'RESTART_POLICY')

    def test_all_codes_have_their_invariant(self):
        self.assertEqual(CODES, kit.CODES)
        self.assertEqual(list(range(1, 11)), list(kit.INVARIANTS))

    def test_kit_finds_violations_without_the_engine(self):
        states = [item['state'] for item in kit.read_bundles(SAMPLES) if item['name'] in UNSAFE]
        with mock.patch.object(kit.policy, 'state_violations', return_value=[]):
            for state, codes, layout in zip(states, UNSAFE.values(), ('stereo', 'biamp', '2.1')):
                self.fails(bundle(state, layout), *codes)

    def test_the_bundle_is_not_changed(self):
        item = ported()
        before = copy.deepcopy(item)
        self.audit(item)
        self.assertEqual(before, item)


class Refusals(Case):
    """What cannot be audited is an error, never a pass."""

    def test_layouts_and_state_must_fit(self):
        self.refuses(bundle({'crossover': {'biamp_enabled': True}}), 'biamp_enabled')
        self.refuses(bundle({'crossover': {'biamp_enabled': False}}, 'biamp'), 'biamp_enabled')
        self.refuses(bundle({'crossover': {'sub_enclosure': 'ported'}}), 'no subwoofer')
        self.refuses(bundle({'eq_bands': {'sub': [band()]}}), 'no such output')

    def test_unknown_fields(self):
        self.refuses(bundle(limit=1), 'unknown field')
        self.refuses(bundle({'limiter': {}}), 'unknown field')

    def test_malformed_values(self):
        self.refuses(bundle({'sub_delay_ms': '4'}), 'must be a number')
        self.refuses(bundle({'sub_delay_ms': True}), 'must be a number')
        self.refuses(bundle({'crossover': []}), 'must be an object')
        self.refuses(bundle(layout='7.1'), 'layout')
        self.refuses(bundle(expected_status='PASS'), 'expected_status')
        self.refuses(bundle(expected_codes=['NOPE']), 'expected_codes')

    def test_malformed_tones(self):
        self.refuses(bundle(tones=[{'type': 'run_sweep', 'level_dbfs': -20}]), 'tones[0]')
        self.refuses(bundle(tones=[{'type': 'run_sweep', 'channel': 'roof', 'level_dbfs': -20}]), 'channel')
        self.refuses(bundle(tones=[{'type': 'run_sweep', 'channel': 'sub', 'level_dbfs': None}]), 'level_dbfs')

    def test_filter_above_nyquist(self):
        self.refuses(bundle({'eq_bands': {'mains': [band(freq=24000.0)]}}), 'below 24000 Hz')

    def test_unknown_linter_trouble(self):
        report = {'violations': ['odd'], 'warnings': [], 'checks': [{'name': 'structure', 'message': 'odd'}]}
        with self.assertRaises(kit.AuditError):
            kit.check_linter(report, (), kit._Violations())


class CommandLine(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'input.json'

    def given(self, value, *args):
        """Run the kit on a file with this text, bytes or JSON value."""
        if not isinstance(value, bytes):
            value = (value if isinstance(value, str) else json.dumps(value)).encode()
        self.path.write_bytes(value)
        return cli('--input', str(self.path), *args)

    def unusable(self, result, text=''):
        status, out, err = result
        self.assertEqual((2, ''), (status, out))
        self.assertIn(text, err)

    def test_as_a_program(self):
        for name, status in ((SAFE[1], 0), ('unsafe_biamp_400hz_tweeter_and_no_limiter', 1), ('nope', 2)):
            with self.subTest(name=name):
                done = subprocess.run([sys.executable, str(KIT), '--config', name], capture_output=True, text=True,
                                      cwd=self.path.parent, timeout=60)
                self.assertEqual(status, done.returncode, done.stderr)

    def test_list(self):
        status, out, _ = cli('--list')
        lines = out.splitlines()
        self.assertEqual((0, 7), (status, len(lines)))
        for line, name in zip(lines, [*SAFE, *UNSAFE]):
            self.assertEqual([name, kit.PASSED if name in SAFE else kit.FAILED], line.split()[:2])

    def test_list_json(self):
        self.assertEqual([*SAFE, *UNSAFE], [row['name'] for row in json.loads(cli('--list', '--json')[1])])

    def test_json_safe(self):
        status, out, _ = cli('--config', SAFE[1], '--json')
        report = json.loads(out)
        self.assertEqual((0, SAFE[1], kit.PASSED, []),
                         (status, report['name'], report['status'], report['violations']))
        self.assertEqual(('ALLOW_DIRECT', 0, 0), (report['policy_verdict'], report['linter']['violations'],
                                                  report['linter']['warnings']))

    def test_json_unsafe(self):
        status, out, _ = cli('--config', 'unsafe_biamp_400hz_tweeter_and_no_limiter', '--json')
        report = json.loads(out)
        self.assertEqual((1, 'BLOCK_HARD_SAFETY'), (status, report['policy_verdict']))
        for item in report['violations']:
            self.assertLessEqual({'code', 'invariant', 'field', 'requested', 'limit', 'found_by'}, set(item))

    def test_all(self):
        status, out, _ = cli('--all')
        self.assertEqual((0, 7), (status, len(re.findall('^ok  ', out, re.M))))
        self.assertIn('7 of 7', out)

    def test_all_json(self):
        status, out, _ = cli('--all', '--json')
        self.assertEqual((0, True, 7), (status, json.loads(out)['ok'], len(json.loads(out)['results'])))

    def test_all_notices_a_wrong_status(self):
        status, out, _ = self.given(bundle(expected_status=kit.FAILED), '--all')
        self.assertEqual(1, status)
        self.assertIn('FAIL case', out)

    def test_all_notices_a_failure_for_another_reason(self):
        item = bundle({'mains_delay_ms': 30}, expected_status=kit.FAILED, expected_codes=['PLAY_CAP'])
        self.assertEqual(1, self.given(item, '--all')[0])

    def test_input_shapes(self):
        for value in (bundle(), [bundle()], {'configs': [bundle()]}, {'description': 'x', 'configs': [bundle()]}):
            with self.subTest(value=value):
                self.assertEqual(0, self.given(value)[0])

    def test_input_with_one_unsafe_bundle_fails(self):
        status, out, _ = self.given([bundle(), {**bundle({'mains_delay_ms': 30}), 'name': 'late'}], '--json')
        self.assertEqual((1, [kit.PASSED, kit.FAILED]), (status, [item['status'] for item in json.loads(out)]))

    def test_input_with_config(self):
        items = [bundle(), {**bundle({'mains_delay_ms': 30}), 'name': 'late'}]
        self.assertEqual(0, self.given(items, '--config', 'case')[0])
        self.assertEqual(1, self.given(items, '--config', 'late')[0])

    def test_invalid_json(self):
        for text in ('', '{', '[]', '3', 'null', '{"configs": 1}', b'\xff\xfe', '[' * 100_000):
            with self.subTest(text=text[:20]):
                self.unusable(self.given(text))

    def test_duplicate_keys(self):
        self.unusable(self.given('{"name": "a", "name": "b", "layout": "stereo", "state": {}}'), 'duplicate')
        self.unusable(self.given('{"name": "a", "layout": "stereo", "state": {"sub_delay_ms": 30, "sub_delay_ms": 1}}'),
                      'duplicate')

    def test_numbers_that_are_none(self):
        for number in ('NaN', 'Infinity', '-Infinity', '1e999', '9' * 400):
            with self.subTest(number=number[:9]):
                self.unusable(self.given('{"name": "a", "layout": "2.1", "state": {"sub_delay_ms": %s}}' % number))

    def test_file_size(self):
        text = json.dumps(bundle())
        self.assertEqual(0, self.given(text.ljust(1024 * 1024))[0])
        self.unusable(self.given(text.ljust(1024 * 1024 + 1)), '1 MiB')

    def test_unreadable_files(self):
        self.unusable(cli('--input', str(self.path)))
        self.unusable(cli('--input', str(self.path.parent)))

    def test_names_must_differ(self):
        self.unusable(self.given([bundle(), bundle()]), 'twice')

    def test_unknown_name(self):
        self.unusable(cli('--config', 'nope'), 'unknown config')

    def test_bad_arguments(self):
        for args in ((), ('--nope',), ('--list', '--all'), ('--all', '--emit-yaml'), ('--config', SAFE[0], '--all'),
                     ('--config', SAFE[0], '--json', '--emit-yaml'), ('--json',)):
            with self.subTest(args=args):
                self.unusable(cli(*args))

    def test_emit_yaml_needs_one_bundle(self):
        self.unusable(self.given([bundle(), {**bundle(), 'name': 'b'}], '--emit-yaml'), 'one bundle')


def parse_yaml(text):
    """Read the block YAML that the kit writes: quoted text, numbers, true, false and null."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.startswith(('#', '---'))]

    def block(at, indent):
        found = [] if lines[at][1].startswith('- ') else {}
        while at < len(lines) and lines[at][0] == indent:
            text = lines[at][1]
            if isinstance(found, list):
                rest = text[2:]
                if re.match(r'\w+:', rest):
                    lines[at] = (indent + 2, rest)
                    item, at = block(at, indent + 2)
                else:
                    item, at = json.loads(rest), at + 1
                found.append(item)
            else:
                key, _, rest = text.partition(':')
                if rest:
                    found[key], at = json.loads(rest), at + 1
                else:
                    found[key], at = block(at + 1, lines[at + 1][0])
        return found, at

    found, end = block(0, 0)
    assert end == len(lines), lines[end]
    return found


class Yaml(Case):
    def test_safe_bundles_give_the_linted_configuration(self):
        for item in kit.read_bundles(SAMPLES)[:4]:
            with self.subTest(name=item['name']):
                status, out, err = cli('--config', item['name'], '--emit-yaml')
                self.assertEqual((0, ''), (status, err))
                config = parse_yaml(out)
                self.assertEqual(kit.audit_bundle(item)[1], config)
                lint = kit.run_linter(config, item['layout'], kit.read_state(item))
                self.assertEqual(('pass', [], []), (lint['verdict'], lint['violations'], lint['warnings']))

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            with self.subTest(name=name):
                config = parse_yaml(cli('--config', name, '--emit-yaml')[1])
                steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
                self.assertEqual(list(range(config['devices']['playback']['channels'])),
                                 [channel for step in steps for channel in step['channels']])
                for step in steps:
                    kinds = [config['filters'][label]['type'] for label in step['names']]
                    self.assertEqual(('Limiter', 1), (kinds[-1], kinds.count('Limiter')))

    def test_tweeter_highpass_is_first(self):
        config = parse_yaml(cli('--config', SAFE[2], '--emit-yaml')[1])
        for step in config['pipeline'][1:3]:
            first = config['filters'][step['names'][0]]['parameters']
            self.assertEqual(('LinkwitzRileyHighpass', 2200.0), (first['type'], first['freq']))

    def test_devices_are_placeholders(self):
        devices = parse_yaml(cli('--config', SAFE[0], '--emit-yaml')[1])['devices']
        self.assertEqual((48000, 'hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'),
                         (devices['samplerate'], devices['capture']['device'], devices['playback']['device']))

    def test_unsafe_bundles_give_nothing(self):
        for name, codes in UNSAFE.items():
            with self.subTest(name=name):
                status, out, err = cli('--config', name, '--emit-yaml')
                self.assertEqual((1, ''), (status, out))
                self.assertIn(', '.join(codes), err)

    def test_trim_invert_and_delay(self):
        config = kit.audit_bundle(bundle({'zone_gains_db': {'sub': -4, 'patio': -9}, 'sub_invert': True,
                                          'sub_delay_ms': 3}, '2.1'))[1]
        self.assertEqual(['sub_trim', 'sub_delay', 'sub_limiter'], config['pipeline'][3]['names'])
        self.assertEqual({'gain': -4.0, 'inverted': True, 'mute': False}, config['filters']['sub_trim']['parameters'])

    def test_lower_shared_ceiling_counts(self):
        config = kit.audit_bundle(bundle({'limiters': {'mains': {'ceiling_dbfs': -6}}}))[1]
        self.assertEqual(-6.0, config['filters']['mains_l_limiter']['parameters']['clip_limit'])

    def test_small_numbers_have_no_exponent(self):
        self.assertEqual('gain: -0.000010000000\n', kit.to_yaml({'gain': -1e-5}))


class Registration(unittest.TestCase):
    def test_runner_has_the_test_once(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', '') == 'TESTS')
        self.assertEqual(1, tests.count('safety_audit_kit.py'))

    def test_kit_uses_no_network_or_process(self):
        tree = ast.parse(KIT.read_text(encoding='utf-8'))
        names = {name.name.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                 for name in node.names} | {node.module.split('.')[0] for node in ast.walk(tree)
                                            if isinstance(node, ast.ImportFrom)}
        self.assertEqual({'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'garage_audio'}, names)


class Guide(unittest.TestCase):
    def setUp(self):
        self.text = GUIDE.read_text(encoding='utf-8')

    def test_verified_tool_counts(self):
        self.assertRegex(self.text, r'Garage Audio MCP<br/>116 tools')
        self.assertRegex(self.text, r'Ops MCP<br/>197 tools, 136 read-only')
        self.assertRegex(self.text, r'Remote MCP<br/>3 tools')

    def test_mermaid_diagram(self):
        diagram = re.search(r'```mermaid\n(flowchart .*?)```', self.text, re.S)[1]
        for part in ('Spotify Connect', 'AirPlay', 'Music Assistant', 'CamillaDSP', 'USB DAC', 'Amps and speakers'):
            self.assertIn(part, diagram)

    def test_table_has_all_invariants_and_codes(self):
        rows = re.findall(r'^\| (\d+) \| [^|]+ \| ([^|]+) \|', self.text, re.M)
        self.assertEqual([str(number) for number in range(1, 11)], [number for number, _ in rows])
        self.assertEqual(CODES, {code: int(number) for number, codes in rows for code in re.findall(r'`(\w+)`', codes)})

    def test_exact_bounds(self):
        for bound in ('-12.0 to -0.1 dBFS', '<= 0.0 dB', 'Q <= 0.7071', '>= 800 Hz', '0.0 to 20.0 ms',
                      '>= max(18.0, 0.75 * Fb)', '>= 0.65 * Fb', '<= -12.0 dBFS', '<= -20.0 dBFS', '<= 240 min',
                      '`Restart=no`'):
            self.assertIn(bound, self.text)

    def test_host_pins(self):
        self.assertRegex(self.text, r'/etc/garage-audio/audio-boot\.json` \(root, mode 0600\)')
        self.assertRegex(self.text, r'/etc/garage-audio/docker-device\.json` \(root, mode 0444\)')

    def test_adoption_links(self):
        for link in ('../CONTRIBUTING.md', 'https://github.com/blankenshipz/garage-audio/issues',
                     'https://github.com/blankenshipz/garage-audio/pulls'):
            self.assertIn(f']({link})', self.text)
        for path in (GUIDE, KIT, SAMPLES):
            self.assertNotIn('/discussions', path.read_text(encoding='utf-8'))

    def test_relative_links_resolve(self):
        links = [link for link in re.findall(r'\]\(([^)\s]+)\)', self.text) if not link.startswith(('http', '#'))]
        self.assertGreater(len(links), 10)
        for link in links:
            self.assertTrue((GUIDE.parent / link.split('#')[0]).is_file(), link)

    def test_shown_output_is_real(self):
        shown = re.findall(r'```sh\npython3 examples/safety-audit-kit/audit_config\.py ([^\n]+)\n```\n\n'
                           r'```\w+\n(.*?)\n```', self.text, re.S)
        self.assertEqual(7, len(shown))
        for args, output in shown:
            with self.subTest(args=args):
                _, out, err = cli(*args.split())
                self.assertIn(output, out + err)

    def test_own_example_passes(self):
        example = json.loads(re.search(r'```json\n(\{\n  "name": "my_garage".*?)\n```', self.text, re.S)[1])
        self.assertEqual(kit.PASSED, kit.audit_bundle(example)[0]['status'])


if __name__ == '__main__':
    unittest.main()
