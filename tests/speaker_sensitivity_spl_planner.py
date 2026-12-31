"""Speaker sensitivity and SPL planner. Synthetic; camilladsp --check runs only if camilladsp is on PATH."""
import contextlib
import io
import json
import math
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import speaker_sensitivity_spl_planner as planner  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.speaker_sensitivity_spl_planner'
DOC = ROOT / 'docs/speaker-sensitivity-spl-planner.md'
EXIT = {'high-eff-pa-two-car-bay': 0, 'bookshelf-workbench-nearfield': 0, 'low-sens-4ohm-amp-warn': 1,
        'driveway-12m-freefield-warn': 1, 'reverberant-concrete-dc-check': 0, 'home-gym-90dba-exposure-warn': 1,
        'underpowered-clip-overload-fail': 2, 'unsafe-positive-eq-fail': 2}
# A plan with round numbers: 1 W and 1 m give 90 dB, free field.
BASE = {'sensitivity_db': 90, 'rated_power_w': 100, 'amp_rms_w': 100, 'layout': 'mono', 'environment': 'free-field',
        'distance_m': 1, 'crest_factor_db': 10, 'target_spl_db': 80}
LAYOUT_VALUES = {'stereo': {}, '2.1': {'sub_rated_w': 100}, 'biamp': {'tweeter_hpf_hz': 2500, 'tweeter_rated_w': 30}}


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = planner.main(list(args))
    return status, out.getvalue(), err.getvalue()


def plan(**values):
    return planner.analyze_plan(**{**BASE, **values})


def codes(report):
    return [item['code'] for item in report['findings']]


def config(layout='stereo', **values):
    return planner.build_camilladsp_config('bookshelf-workbench-nearfield', dsp_layout=layout,
                                           **{**LAYOUT_VALUES[layout], **values})


class PhysicsTests(unittest.TestCase):
    def test_sensitivity_from_2v83(self):
        for impedance, change in ((8, -0.0048), (6, -1.2542), (4, -3.0151)):
            with self.subTest(impedance):
                self.assertAlmostEqual(planner.sensitivity_1w_db(90, '2.83v', impedance) - 90, change, places=3)
        self.assertEqual(planner.sensitivity_1w_db(90), 90)

    def test_critical_distance(self):
        self.assertAlmostEqual(planner.critical_distance_m(2, 50, 1), 0.57)
        self.assertAlmostEqual(planner.critical_distance_m(4, 100, 0.25), 2.28)

    def test_direct_equals_reverberant_at_the_critical_distance(self):
        room = {'environment': 'room', 'room_volume_m3': 50, 'rt60_s': 1, 'directivity_q': 2}
        report = plan(**room, distance_m=0.57, target_spl_db=None, amp_rms_w=10)
        self.assertEqual(report['direct_spl_db'], report['reverberant_spl_db'])
        self.assertAlmostEqual(report['combined_spl_db'] - report['direct_spl_db'], 3.0103, places=2)
        far = plan(**room, distance_m=1.14, target_spl_db=None, amp_rms_w=10)
        self.assertEqual(far['reverberant_spl_db'], report['reverberant_spl_db'])
        self.assertAlmostEqual(report['direct_spl_db'] - far['direct_spl_db'], 6.0206, places=2)

    def test_free_field(self):
        report = plan(distance_m=10, target_spl_db=None, amp_rms_w=10)
        self.assertEqual((report['direct_spl_db'], report['combined_spl_db'], report['peak_spl_db']), (70, 70, 80))
        self.assertIsNone(report['reverberant_spl_db'])
        self.assertIsNone(report['critical_distance_m'])

    def test_boundary_gain_is_counted_once(self):
        room = {'environment': 'room', 'room_volume_m3': 80, 'rt60_s': 0.5, 'directivity_q': 2, 'distance_m': 3,
                'target_spl_db': None, 'amp_rms_w': 10}
        free = plan(**room)
        for placement, gain in (('wall', 3), ('corner', 6)):
            report = plan(**room, placement=placement)
            self.assertEqual(report['critical_distance_m'], free['critical_distance_m'])
            for key in ('direct_spl_db', 'reverberant_spl_db', 'combined_spl_db'):
                with self.subTest(placement=placement, key=key):
                    self.assertAlmostEqual(report[key] - free[key], gain, places=2)

    def test_layouts(self):
        values = {'target_spl_db': None, 'amp_rms_w': 10}
        mono, stereo, sub = (plan(layout=name, **values) for name in ('mono', 'stereo', 'pair+sub'))
        self.assertAlmostEqual(stereo['combined_spl_db'] - mono['combined_spl_db'], 3.01, places=3)
        self.assertEqual(sub['combined_spl_db'], stereo['combined_spl_db'])

    def test_amplifier_and_margins(self):
        report = plan()                     # 80 dB needs 0.1 W continuous, 1 W on peaks with a crest of 10 dB
        self.assertEqual((report['continuous_w'], report['required_amp_w'], report['peak_spl_db']), (0.1, 1, 90))
        self.assertEqual((report['amp_margin_db'], report['speaker_margin_db']), (20, 30))
        self.assertEqual(report['max_clean_spl_db'], 100)

    def test_watts_fed_back_reaches_the_target(self):
        names = [name for name in EXIT if name != 'unsafe-positive-eq-fail'
                 and name != 'underpowered-clip-overload-fail']
        for name in names:
            for target in (60, 77.7, 84.3):
                with self.subTest(name=name, target=target):
                    watts = planner.required_power(name, target_spl_db=target)['required_amp_w']
                    again = planner.analyze_plan(name, target_spl_db=target, amp_rms_w=watts)
                    self.assertEqual(again['combined_spl_db'], target)
                    self.assertTrue(0 <= again['amp_margin_db'] < 0.01, again['amp_margin_db'])
                    self.assertNotIn('AMP_CLIPPING', codes(again))
                    values = {key: value for key, value in planner.PRESETS[name].items()
                              if key not in ('description', 'target_spl_db')}
                    flat_out = planner.analyze_plan(**{**values, 'amp_rms_w': watts})
                    self.assertAlmostEqual(flat_out['combined_spl_db'], target, delta=0.01)

    def test_watts_needs_no_amplifier(self):
        report = planner.required_power(**{**BASE, 'amp_rms_w': None})
        self.assertEqual((report['required_amp_w'], report['amp_margin_db'], report['verdict']), (1, None, 'pass'))


class SafetyTests(unittest.TestCase):
    def test_niosh_boundaries(self):
        for level, verdict in ((85, 'pass'), (85.001, 'warn'), (94, 'warn'), (94.001, 'fail')):
            with self.subTest(level):
                self.assertEqual(plan(target_spl_db=level, amp_rms_w=1000, rated_power_w=1000)['verdict'], verdict)
        self.assertEqual(planner.niosh_allowed_minutes(85), 480)
        self.assertEqual(planner.niosh_allowed_minutes(94), 60)

    def test_clipping_and_overload_boundaries(self):
        self.assertNotIn('AMP_CLIPPING', codes(plan(amp_rms_w=1)))
        self.assertIn('AMP_CLIPPING', codes(plan(amp_rms_w=0.999)))
        self.assertNotIn('SPEAKER_OVERLOAD', codes(plan(rated_power_w=0.1)))
        self.assertEqual(plan(rated_power_w=0.099)['verdict'], 'fail')

    def test_thin_headroom_warns(self):
        self.assertEqual(plan(amp_rms_w=2)['verdict'], 'pass')
        self.assertEqual(codes(plan(amp_rms_w=1.9)), ['AMP_HEADROOM_THIN'])
        self.assertEqual(codes(plan(rated_power_w=0.19)), ['SPEAKER_HEADROOM_THIN'])

    def test_limits(self):
        eq, shelf = {'eq_freq_hz': 100}, {'shelf_freq_hz': 100}
        for name, good, bad, extra in (
                ('limiter_dbfs', (-12, -0.1), (-12.01, -0.09, 0), {}),
                ('eq_gain_db', (0, -12), (0.01, -12.01), eq),
                ('shelf_gain_db', (0, -12), (0.01,), shelf),
                ('shelf_q', (0.7071,), (0.7072,), {**shelf, 'shelf_gain_db': -3}),
                ('sweep_level_dbfs', (-12,), (-11.99,), {}),
                ('identify_level_dbfs', (-20,), (-19.99,), {}),
                ('tweeter_hpf_hz', (800,), (799.9,), {}),
                ('sub_delay_ms', (0, 20), (-0.01, 20.01), {}),
                ('subsonic_hz', (18,), (17.99,), {}),
                ('subsonic_hz', (28,), (27.99,), {'port_tuning_hz': 40}),
                ('play_minutes', (240,), (240.01,), {})):
            for value in good:
                with self.subTest(name=name, value=value):
                    plan(**extra, **{name: value})
            for value in bad:
                with self.subTest(name=name, value=value), self.assertRaises(planner.SpeakerSafetyError):
                    plan(**extra, **{name: value})

    def test_invalid_values_are_refused_not_clamped(self):
        numbers = [name for name in planner.LIMITS if name in planner.DEFAULTS]
        for name in numbers:
            for value in (True, float('nan'), float('inf'), float('-inf'), '1', 10 ** 400):
                with self.subTest(name=name, value=str(value)[:10]), self.assertRaises(planner.SpeakerPlanError):
                    plan(**{name: value})
        for name in ('sensitivity_db', 'rated_power_w', 'amp_rms_w', 'distance_m', 'crest_factor_db'):
            for value in (0, -1):
                with self.subTest(name=name, value=value), self.assertRaises(planner.SpeakerPlanError):
                    plan(**{name: value})

    def test_other_invalid_input(self):
        for values in ({'layout': 'quad'}, {'sensitivity_ref': '2.83v'}, {'impedance_ohm': 5},
                       {'impedance_ohm': True}, {'eq_gain_db': -3}, {'eq_q': 1}, {'room_volume_m3': 50},
                       {'environment': 'room'}, {'crest_factor_db': 9.9}, {'crest_factor_db': 20.1},
                       {'colour': 1}):
            with self.subTest(values=values), self.assertRaises(planner.SpeakerPlanError):
                plan(**values)


class ConfigTests(unittest.TestCase):
    def test_every_layout_lints_clean(self):
        for layout, outputs in (('stereo', 2), ('2.1', 3), ('biamp', 4)):
            for extra in ({}, {'eq_freq_hz': 120, 'eq_gain_db': -4, 'shelf_freq_hz': 100, 'shelf_gain_db': -12},
                          *([{'port_tuning_hz': 45, 'sub_delay_ms': 20}] if layout == '2.1' else [])):
                with self.subTest(layout=layout, extra=extra):
                    built = config(layout, **extra)
                    self.assertEqual(built['devices']['playback']['channels'], outputs)
                    lint = lint_dsp_config(built, **planner._lint_options(outputs, extra.get('port_tuning_hz')))
                    self.assertEqual((lint['verdict'], lint['warnings']), ('pass', []))
                    self.assertIn('not applied', planner.render_yaml(built, extra.get('port_tuning_hz')))

    def test_limiter_threshold(self):
        self.assertEqual(planner.limiter_threshold_dbfs(100, 100), -3.02)
        self.assertEqual(planner.limiter_threshold_dbfs(1000, 100), -0.1)
        self.assertEqual(planner.limiter_threshold_dbfs(2 * 100 * 10 ** -1.2, 100), -12)
        with self.assertRaises(planner.SpeakerSafetyError):
            planner.limiter_threshold_dbfs(12.6, 100)
        for rated, amp in ((80, 50), (13, 100), (150, 90)):
            square_wave_w = 2 * amp * 10 ** (planner.limiter_threshold_dbfs(rated, amp) / 10)
            self.assertLessEqual(square_wave_w, rated)

    def test_each_driver_gets_its_own_limiter(self):
        built = config('biamp', tweeter_rated_w=10, tweeter_amp_rms_w=25)
        self.assertEqual(built['filters']['limiter_main']['parameters']['clip_limit'], -0.97)
        self.assertEqual(built['filters']['limiter_tweeter']['parameters']['clip_limit'], -6.99)
        built = config('2.1', sub_rated_w=50, sub_amp_rms_w=200)
        self.assertEqual(built['filters']['limiter_sub']['parameters']['clip_limit'], -9.04)

    def test_refused_configs(self):
        for layout, values in (('biamp', {'tweeter_hpf_hz': None}), ('biamp', {'tweeter_rated_w': None}),
                               ('biamp', {'tweeter_hpf_hz': 799}), ('biamp', {'tweeter_rated_w': 1}),
                               ('2.1', {'sub_rated_w': None}), ('2.1', {'port_tuning_hz': 100, 'sub_crossover_hz': 70}),
                               ('stereo', {'limiter_dbfs': -0.5}), ('stereo', {'amp_rms_w': 1000}),
                               ('stereo', {'target_spl_db': 95}), ('stereo', {'amp_rms_w': 0.01})):
            with self.subTest(layout=layout, values=values), self.assertRaises(planner.SpeakerPlanError):
                planner.build_camilladsp_config('bookshelf-workbench-nearfield', dsp_layout=layout,
                                                **{**LAYOUT_VALUES[layout], **values})
        self.assertEqual(config(limiter_dbfs=-6)['filters']['limiter_main']['parameters']['clip_limit'], -6)

    def test_the_first_reason_stays_first(self):
        with self.assertRaises(planner.SpeakerSafetyError) as caught:
            planner.build_camilladsp_config('underpowered-clip-overload-fail')
        message = caught.exception.message
        self.assertLess(message.index('amplifier clips'), message.index('speaker overheats'))

    def test_ported_outputs_are_high_passed_and_linted(self):
        for layout, ported in (('stereo', [0, 1]), ('biamp', [0, 1]), ('2.1', [2])):
            with self.subTest(layout):
                built = config(layout, port_tuning_hz=40)
                self.assertEqual(built['filters']['subsonic_highpass']['parameters']['freq'], 28)
                fed = [channel for step in built['pipeline'] if 'subsonic_highpass' in step.get('names', ())
                       for channel in step['channels']]
                self.assertEqual(fed, ported)
                options = planner._lint_options(built['devices']['playback']['channels'], 40)
                self.assertEqual(options['ported_sub_channels'], ported)
                lint = lint_dsp_config(built, **options)
                self.assertEqual((lint['verdict'], lint['warnings']), ('pass', []))
                for step in built['pipeline']:
                    if 'names' in step:
                        step['names'] = [name for name in step['names'] if name != 'subsonic_highpass']
                lint = lint_dsp_config(built, **options)
                self.assertEqual(lint['verdict'], 'fail')
                self.assertEqual({item['name'] for item in lint['checks'] if item['status'] == 'fail'},
                                 {'subsonic_highpass'})
                with self.assertRaises(planner.SpeakerSafetyError):
                    planner.render_yaml(built, 40)

    def test_a_given_corner_needs_no_port(self):
        for layout in ('stereo', 'biamp'):
            with self.subTest(layout):
                self.assertNotIn('subsonic_highpass', config(layout)['filters'])
                built = config(layout, subsonic_hz=30)
                self.assertEqual(built['filters']['subsonic_highpass']['parameters']['freq'], 30)
                self.assertIn('subsonic_highpass', built['pipeline'][-2 if layout == 'biamp' else -1]['names'])

    def test_subsonic_bound_in_every_layout(self):
        for layout in planner.DSP_LAYOUTS:
            for port, lowest in ((None, 18), (40, 28)):
                with self.subTest(layout=layout, port=port):
                    built = config(layout, port_tuning_hz=port, subsonic_hz=lowest)
                    self.assertEqual(built['filters']['subsonic_highpass']['parameters']['freq'], lowest)
                    with self.assertRaises(planner.SpeakerSafetyError):
                        config(layout, port_tuning_hz=port, subsonic_hz=lowest - 0.01)

    def test_unused_fields_are_refused(self):
        other = {'tweeter_hpf_hz': 2500, 'tweeter_rated_w': 5, 'tweeter_amp_rms_w': 20, 'sub_rated_w': 100,
                 'sub_amp_rms_w': 50, 'sub_crossover_hz': 80, 'sub_delay_ms': 0, 'play_minutes': 60,
                 'sweep_level_dbfs': -20, 'identify_level_dbfs': -30}
        owner = {name: layout for layout, names in planner.LAYOUT_FIELDS.items() for name in names}
        cases = [(layout, {name: value}) for layout in planner.DSP_LAYOUTS for name, value in other.items()
                 if owner.get(name) != layout]
        cases += [('stereo', {'sensitivity_ref': '1w1m', 'impedance_ohm': 8}),
                  ('stereo', {'environment': 'free-field', 'directivity_q': 2})]
        for layout, values in cases:
            name = list(values)[-1]
            preset = 'bookshelf-workbench-nearfield'
            if values.get('environment'):
                preset = 'driveway-12m-freefield-warn'
            given = {**LAYOUT_VALUES[layout], **values}
            with self.subTest(layout=layout, name=name):
                with self.assertRaises(planner.SpeakerPlanError) as caught:
                    planner.build_camilladsp_config(preset, dsp_layout=layout, **given)
                self.assertEqual(caught.exception.code, 'unused_field')
                args = ['dsp-config', '--preset', preset, '--dsp-layout', layout]
                for key, value in given.items():
                    args += ['--' + key.replace('_', '-'), str(value)]
                for extra in ((), ('--json',)):
                    status, out, err = run(*args, *extra)
                    self.assertEqual(status, 2)
                    self.assertIn(name, err)
                    self.assertIn(layout, err)
                    if extra:
                        self.assertNotIn('yaml', json.loads(out))
                        self.assertNotIn('config', json.loads(out))
                    else:
                        self.assertEqual(out, '')

    def test_a_2_1_config_without_port_tuning_says_so(self):
        args = ('dsp-config', '--preset', 'bookshelf-workbench-nearfield', '--dsp-layout', '2.1',
                '--sub-rated-w', '100')
        status, out, _ = run(*args)
        self.assertEqual(status, 0)
        self.assertIn('# NOTE: The sub high-pass is at 20 Hz, the default', out)
        self.assertIn('--port-tuning-hz', json.loads(run(*args, '--json')[1])['notes'][0])
        self.assertNotIn('# NOTE', run(*args, '--port-tuning-hz', '40')[1])

    def test_a_tampered_config_is_not_rendered(self):
        def boost(value):
            value['filters']['limiter_main']['parameters']['clip_limit'] = 0.0

        def processor(value):
            value['processors'] = {'c': {'type': 'Compressor', 'parameters': {'makeup_gain': 12}}}

        def hot_mixer(value):
            value['mixers']['outputs']['mapping'][2]['sources'][0]['gain'] = 0.0

        def bare_tweeter(value):
            value['pipeline'][2]['names'] = ['limiter_tweeter']

        def gain_filter(value):
            value['filters']['limiter_main'] = {'type': 'Gain', 'parameters': {'gain': -1}}

        for layout, change in (('stereo', boost), ('stereo', processor), ('2.1', hot_mixer),
                               ('biamp', bare_tweeter), ('stereo', gain_filter)):
            built = config(layout)
            change(built)
            with self.subTest(change.__name__), self.assertRaises(planner.SpeakerSafetyError):
                planner.render_yaml(built)
        with self.assertRaises(planner.SpeakerPlanError):
            planner.render_yaml({})

    def test_camilladsp_accepts_every_layout(self):
        binary = shutil.which('camilladsp')
        if binary is None:
            self.skipTest('camilladsp --check was NOT run: camilladsp is not on PATH')
        with tempfile.TemporaryDirectory() as folder:
            for layout in planner.DSP_LAYOUTS:
                path = Path(folder) / f'{layout}.yml'
                path.write_text(planner.render_yaml(config(layout)), encoding='utf-8')
                with self.subTest(layout):
                    done = subprocess.run([binary, '--check', str(path)], capture_output=True, text=True, timeout=60)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class CommandLineTests(unittest.TestCase):
    def test_exactly_the_presets_with_their_exit_codes(self):
        self.assertEqual(set(planner.PRESETS), set(EXIT))
        for name, code in EXIT.items():
            for extra in ((), ('--json',)):
                with self.subTest(name=name, extra=extra):
                    status, out, err = run('analyze', '--preset', name, *extra)
                    self.assertEqual(status, code)
                    if extra:
                        self.assertEqual(json.loads(out)['verdict'], ('pass', 'warn', 'fail')[code])
                    if name == 'unsafe-positive-eq-fail':
                        self.assertIn('eq_gain_db', err)

    def test_every_command_supports_json(self):
        for args, code in ((('distance', '--preset', 'reverberant-concrete-dc-check'), 0),
                           (('watts', '--preset', 'low-sens-4ohm-amp-warn'), 1), (('compare', '--all'), 2),
                           (('dsp-config', '--preset', 'bookshelf-workbench-nearfield'), 0),
                           (('dsp-config', '--preset', 'low-sens-4ohm-amp-warn'), 1), (('presets',), 0),
                           (('thresholds',), 0)):
            with self.subTest(args=args):
                status, out, err = run(*args, '--json')
                self.assertEqual((status, err), (code, ''))
                json.loads(out)
                self.assertEqual(run(*args)[0], code)

    def test_refused_dsp_config_emits_none(self):
        for name in ('underpowered-clip-overload-fail', 'unsafe-positive-eq-fail'):
            status, out, err = run('dsp-config', '--preset', name)
            self.assertEqual((status, out), (2, ''))
            self.assertTrue(err.startswith('error: '))
            status, out, _ = run('dsp-config', '--preset', name, '--json')
            self.assertEqual(status, 2)
            self.assertNotIn('yaml', json.loads(out))

    def test_argument_errors(self):
        for args in ((), ('nothing',), ('analyze',), ('analyze', '--preset', 'x'), ('analyze', '--bogus'),
                     ('compare',), ('compare', '--all', '--preset', 'high-eff-pa-two-car-bay'),
                     ('analyze', '--preset', 'a', '--preset', 'b'), ('analyze', '--sensitivity-db', 'True'),
                     ('analyze', '--preset', 'high-eff-pa-two-car-bay', '--distance-m', 'nan'),
                     ('analyze', '--preset', 'high-eff-pa-two-car-bay', '--distance-m', '-inf'),
                     ('distance',), ('watts',)):
            with self.subTest(args=args):
                status, _, err = run(*args)
                self.assertEqual((status, err.count('\n')), (2, 1))

    def test_help(self):
        self.assertEqual(run('--help')[0], 0)
        self.assertEqual(run('analyze', '--help')[0], 0)

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    def test_broken_pipe(self):
        for args, code in ((('analyze', '--preset', 'low-sens-4ohm-amp-warn'), 1), (('compare', '--all'), 2),
                           (('presets', '--json'), 0), (('analyze',), 2), (('analyze', '--json'), 2), (('--help',), 0)):
            reader, writer = os.pipe()
            os.close(reader)
            try:
                done = subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, stdout=writer,
                                      stderr=subprocess.PIPE, text=True, timeout=60)
            finally:
                os.close(writer)
            with self.subTest(args=args):
                self.assertEqual((done.returncode, done.stderr), (code, ''))


class DocumentTests(unittest.TestCase):
    def test_console_blocks_match_the_command_line(self):
        text = DOC.read_text(encoding='utf-8')
        blocks = [part.split('\n```', 1)[0] for part in text.split('```console\n')[1:]]
        self.assertGreaterEqual(len(blocks), 4)
        for block in blocks:
            command, expected = block.split('\n', 1)
            words = shlex.split(command.removeprefix('$ '))
            self.assertEqual(words[:3], ['python3', '-m', MODULE])
            with self.subTest(command):
                status, out, err = run(*words[3:])
                self.assertEqual(out + err, expected + '\n')


if __name__ == '__main__':
    unittest.main()
