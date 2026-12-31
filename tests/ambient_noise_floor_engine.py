"""The ambient noise floor engine: ratings, masking, exposure, hard bounds, CamillaDSP output, command line and page.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The CamillaDSP check needs
the pinned binary (GARAGE_AUDIO_TEST_CAMILLADSP or the image path) and is skipped, with a message, without it. ci.yml
runs this file without that binary and without PyYAML, so CI skips both the CamillaDSP check and the yaml.safe_load
assertion. Run with PYTHONPATH=. python3 -B tests/ambient_noise_floor_engine.py.
"""
import contextlib
import io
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
from garage_audio import ambient_noise_floor_engine as engine
from garage_audio import dsp_linter

try:
    import yaml as _yaml
except ImportError:
    _yaml = None

DOC = ROOT / 'docs/ambient-noise-floor-engine.md'
MODULE = 'garage_audio.ambient_noise_floor_engine'
BINARY = Path(os.environ.get('GARAGE_AUDIO_TEST_CAMILLADSP', '/opt/garage-audio/dsp/camilladsp'))
QUIET = [46, 40, 35, 31, 27, 23, 19, 15]
MUDDY = [70, 66, 55, 45, 40, 36, 32, 28]
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, None, '80', [80], {}, 1j, 10 ** 400)
EXIT = {'quiet-night-garage': (0, 0), 'mini-split-hvac-idle': (1, 0), 'open-door-suburban-street': (1, 1),
        'rain-on-metal-roof': (1, 1), 'shop-vac-cleanup': (1, 1), 'air-compressor-cycling': (1, 2),
        'table-saw-unsafe-masking': (2, 2), 'unsafe-positive-boost-fail': (2, 2)}        # analyze, masking


def run(*argv):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


def main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def configs():
    """(name, report, layout, ported, tuning) for every layout, sealed and ported, and for the boundary values."""
    for layout in engine.LAYOUTS:
        yield f'{layout}-sealed', engine.dsp_config(MUDDY, layout), layout, False, None
        yield f'{layout}-ported', engine.dsp_config(MUDDY, layout, ported=True, port_tuning_hz=35), layout, True, 35
        # The two ends of every bound. A subsonic high-pass has to stay below the 2.1 crossover.
        for end in (0, 1):
            extra = {'2.1': {'crossover_hz': (40, 200)[end], 'sub_delay_ms': (0, 20)[end]},
                     'biamp': {'tweeter_hpf_hz': (800, 10000)[end]}}.get(layout, {})
            tuning = (15, 100)[end]
            report = engine.dsp_config(
                MUDDY, layout, ported=True, port_tuning_hz=tuning, limiter_dbfs=(-12, -0.1)[end],
                headroom_db=(-24, 0)[end], eq=[(20, 0.1, -24), (20000, 10, -0.00001)],
                shelves=[('low', 20, -24, engine.SHELF_MAX_Q), ('high', 20000, 0, 0.1)], **extra)
            yield f'{layout}-bound-{end}', report, layout, True, tuning


class Ratings(unittest.TestCase):
    def test_overall_levels(self):
        levels = engine.overall_levels([60] * 8)
        self.assertAlmostEqual(levels['dbz'], 60 + 10 * math.log10(8), places=2)
        self.assertEqual(levels['rumble_excess_db'], round(levels['dbc'] - levels['dba'], 2))
        self.assertLess(levels['dba'], levels['dbz'])
        # Worked by hand from the IEC 61672 octave weights: 10 log10 of the sum of 10^(w/10), added to the level.
        self.assertEqual((levels['dba'], levels['dbc'], levels['dbz']), (66.99, 68.5, 69.03))
        low = engine.overall_levels([80] + [0] * 7)             # A is -26.2 dB and C -0.8 dB at 63 Hz
        self.assertEqual((low['dba'], low['dbc']), (53.8, 79.2))

    def test_nc_tangency_and_table_ends(self):
        for rating, levels in engine.NC_TABLE.items():
            self.assertEqual(engine.nc_rating(levels)['label'], f'NC-{rating}')
        one = list(engine.NC_TABLE[25])
        one[3] = engine.NC_TABLE[40][3]
        self.assertEqual((engine.nc_rating(one)['rating'], engine.nc_rating(one)['band_hz']), (40, 500))
        above = list(engine.NC_TABLE[65])
        above[0] += 0.1
        self.assertEqual(engine.nc_rating(above)['label'], 'above NC-65')
        self.assertIsNone(engine.nc_rating(above)['rating'])
        self.assertEqual(engine.nc_rating([0] * 8)['label'], 'below NC-15')

    def test_rc_tags(self):
        line = [40 + 5 * (4 - index) for index in range(8)]
        self.assertEqual(engine.rc_rating(line)['label'], 'RC-40(N)')
        for changes, tag in ((((1, 5),), 'N'), (((1, 5.1),), 'R'), (((7, 3),), 'N'), (((7, 3.1),), 'H'),
                             (((0, 9), (6, 9)), 'RV')):
            bands = list(line)
            for index, extra in changes:
                bands[index] += extra
            self.assertEqual(engine.rc_rating(bands)['tag'], tag, changes)

    def test_tones(self):
        flat = [40] * 8
        self.assertEqual(engine.find_tones(flat), [])
        for index, hz in enumerate(engine.OCTAVE_BANDS_HZ):
            bands = list(flat)
            bands[index] += 5
            self.assertEqual([item['band_hz'] for item in engine.find_tones(bands)], [hz])
            bands[index] -= 0.1
            self.assertEqual(engine.find_tones(bands), [])
        self.assertIn('consistent with 60 Hz', engine.find_tones([60, 45, 40, 36, 32, 28, 24, 20])[0]['message'])
        # A falling spectrum is not a tone at its low edge.
        self.assertEqual(engine.find_tones([60, 54, 48, 42, 36, 30, 24, 18]), [])
        stated = engine.find_tones([40, 50, 40, 40, 40, 40, 40, 40], [120])
        self.assertEqual(len(stated), 1)
        self.assertIn('hum', stated[0]['message'])
        self.assertNotIn('consistent', stated[0]['message'])


class MaskingAndExposure(unittest.TestCase):
    def test_upward_spread_only_and_only_from_low_bands(self):
        bands = [80] + [0] * 7
        spread = engine.masked_threshold(bands)
        self.assertEqual(spread[0], 80)
        self.assertGreater(spread[1], 50)
        self.assertGreater(spread[1], spread[2])
        high = [0] * 6 + [80, 0]
        self.assertLess(engine.masked_threshold(high)[5], 5)
        self.assertLess(engine.masked_threshold(high)[7], 5)

    def test_minimum_level_reaches_the_target(self):
        for profile in engine.PROFILES:
            report = engine.masking(MUDDY, profile)
            minimum = report['minimum_listening_dba']
            self.assertGreaterEqual(engine.masking(MUDDY, profile, minimum)['detail_margin_db'], 0)
            self.assertLess(engine.masking(MUDDY, profile, minimum - 0.2)['detail_margin_db'], 0)

    def test_noise_and_music_add_up(self):
        self.assertAlmostEqual(engine.exposure(83, 83, 240)['total_dba'], 86.01, places=2)
        self.assertEqual(engine.exposure(83, None, 240)['status'], 'pass')
        self.assertEqual(engine.exposure(83, 83, 240)['status'], 'warn')

    def test_limits(self):
        self.assertEqual(engine.exposure(85, None, 240)['status'], 'warn')       # half of the dose
        self.assertEqual(engine.exposure(88, None, 240)['status'], 'fail')       # the whole dose
        self.assertEqual(engine.exposure(94, None, 60)['status'], 'fail')
        self.assertEqual(engine.exposure(94.1, None, 1)['status'], 'fail')

    def test_unsafe_noise_never_passes_and_never_asks_for_volume(self):
        loud = [100] * 8
        for report in (engine.analyze(loud), engine.masking(loud, listening_dba=30), engine.dsp_config(loud)):
            self.assertEqual(report['status'], 'fail')
            self.assertFalse(report['ok'])
            advice = ' '.join(report['recommendations'])
            self.assertIn('hearing protection', advice)
            self.assertNotRegex(advice.lower(), r'turn (it )?up|raise the volume|increase')
        self.assertFalse(engine.masking(loud)['minimum_is_safe'])

    def test_extreme_levels_give_strict_json(self):
        for level in engine.LEVEL_DB:
            json.dumps(engine.masking([level] * 8, listening_dba=30), allow_nan=False)
            json.dumps(engine.analyze([level] * 8), allow_nan=False)


class Refusals(unittest.TestCase):
    def refused(self, code, call, *args, **kwargs):
        with self.assertRaises(engine.AmbientNoiseFloorError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.message)

    def test_not_numbers(self):
        for bad in NOT_NUMBERS:
            self.refused('invalid_argument', engine.analyze, [bad] + QUIET[1:])
            self.refused('invalid_argument', engine.analyze, QUIET, [bad])
            self.refused('invalid_argument', engine.masking, QUIET, listening_dba=bad)
        for bad in (math.nan, -math.inf, True, '80'):
            self.refused('invalid_argument', engine.analyze, QUIET, session_minutes=bad)
        for bad in (None, 5, 'x', QUIET[:7], QUIET + [1]):
            self.refused('invalid_argument', engine.analyze, bad)
        self.refused('invalid_argument', engine.masking, QUIET, ['rock-electronic'])
        self.refused('invalid_argument', engine.dsp_config, QUIET, 'mono')

    def test_hard_bounds(self):
        config = engine.dsp_config
        for code, kwargs in (
                ('play_cap_exceeded', {'session_minutes': 240.1}),
                ('limiter_out_of_bounds', {'limiter_dbfs': 0}), ('limiter_out_of_bounds', {'limiter_dbfs': -12.1}),
                ('positive_gain', {'headroom_db': 0.1}), ('positive_gain', {'eq': [(100, 1, 0.1)]}),
                ('positive_gain', {'shelves': [('low', 80, 1)]}), ('unsafe_q', {'shelves': [('low', 80, -1, 0.708)]}),
                ('level_too_high', {'sweep_dbfs': -11.9}), ('level_too_high', {'identify_dbfs': -19.9}),
                ('subsonic_too_low', {'ported': True, 'port_tuning_hz': 40, 'subsonic_hz': 27.9}),
                ('subsonic_too_low', {'ported': True, 'port_tuning_hz': 20, 'subsonic_hz': 17.9}),
                ('missing_field', {'ported': True}), ('conflict', {'port_tuning_hz': 35}),
                ('conflict', {'sub_delay_ms': 1}), ('invalid_argument', {'ported': 1})):
            self.refused(code, config, QUIET, **kwargs)
        for delay in (-0.1, 20.1):
            self.refused('delay_out_of_bounds', config, QUIET, '2.1', sub_delay_ms=delay)
        self.refused('tweeter_unprotected', config, QUIET, 'biamp', tweeter_hpf_hz=799)
        config(QUIET, sweep_dbfs=-12, identify_dbfs=-20, ported=True, port_tuning_hz=40, subsonic_hz=28)

    def test_the_boost_is_the_reason_even_with_other_errors(self):
        self.refused('positive_gain', engine.dsp_config, [], eq=[(100, 1, 3)])

    def test_emitted_config_is_checked(self):
        report = engine.dsp_config(MUDDY, 'biamp', ported=True, port_tuning_hz=35)
        for code, change in (
                ('positive_gain', lambda c: c['filters']['headroom']['parameters'].update(gain=0.1)),
                ('positive_gain', lambda c: c.update(processors={'x': {}})),
                ('limiter_out_of_bounds', lambda c: c['filters']['limiter']['parameters'].update(clip_limit=0)),
                ('limiter_out_of_bounds', lambda c: c['pipeline'][-1]['names'].pop()),
                ('tweeter_unprotected', lambda c: c['pipeline'][-1]['names'].remove('tweeter_highpass')),
                ('subsonic_too_low', lambda c: c['pipeline'][1]['names'].remove('subsonic'))):
            broken = json.loads(json.dumps(report['config']))
            change(broken)
            self.refused(code, engine.assert_safe_config, broken, [2, 3], [0, 1], 24.5)
        # Gain or lost protection that no positive 'gain' number shows.
        def swap(kind, **parameters):
            return lambda c: c['filters']['headroom'].update(type=kind, parameters=parameters)

        for code, change in (
                ('positive_gain', lambda c: c['filters']['headroom']['parameters'].update(gain=-10, scale='linear')),
                ('positive_gain', swap('Biquad', type='LinkwitzTransform', freq_act=60, q_act=0.7, freq_target=20,
                                       q_target=0.7)),
                ('positive_gain', swap('Biquad', type='Highpass', freq=100, q=10)),
                ('positive_gain', swap('Loudness', reference_level=0, low_boost=20)),
                ('positive_gain', lambda c: c['mixers']['route']['mapping'][0]['sources'][0].update(
                    gain=-10, scale='linear')),
                ('positive_gain', lambda c: c['pipeline'][-1].update(bypassed=True)),
                ('positive_gain', lambda c: c['pipeline'].append({'type': 'Processor', 'name': 'x'})),
                ('positive_gain', lambda c: c['filters']['tweeter_highpass']['parameters'].update(order=1)),
                ('positive_gain', _swap_mixer),
                ('invalid_argument', lambda c: c['filters']['headroom']['parameters'].update(gain=math.nan)),
                ('positive_gain', lambda c: c['mixers']['route']['mapping'][0]['sources'][0].update(gain=math.nan)),
                ('unsafe_q', lambda c: c['filters']['noise_cut_63']['parameters'].update(q=1e9)),
                ('invalid_argument', lambda c: c['filters']['noise_cut_63']['parameters'].update(q=math.nan)),
                ('invalid_argument', lambda c: c['filters']['noise_cut_63']['parameters'].update(freq=math.nan)),
                ('invalid_argument', lambda c: c['filters']['noise_cut_63']['parameters'].update(freq=5)),
                ('invalid_argument',
                 lambda c: c['filters']['tweeter_highpass']['parameters'].update(freq=math.inf))):
            broken = json.loads(json.dumps(report['config']))
            change(broken)
            self.refused(code, engine.assert_safe_config, broken, [2, 3], [0, 1], 24.5)
        summed = engine.dsp_config(MUDDY, '2.1')['config']
        summed['mixers']['route']['mapping'][2]['sources'][0]['gain'] = -3
        self.refused('positive_gain', engine.assert_safe_config, summed)


    def test_exposure_refuses_with_its_own_error(self):
        for bad in (math.nan, math.inf, None):
            self.refused('invalid_argument', engine.exposure, bad)
        self.refused('invalid_argument', engine.exposure, 70, math.nan)


def _swap_mixer(config):
    """A second mixer that sends the woofer signals to the tweeter outputs, behind the high-pass."""
    config['mixers']['swap'] = {'channels': {'in': 4, 'out': 4}, 'mapping': [
        {'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0}]} for dest in range(4)]}
    config['pipeline'].append({'type': 'Mixer', 'name': 'swap'})


class Advice(unittest.TestCase):
    MARGINAL = '56,66,48,43,39,35,30,25'       # reaches the 10 dB target only without the 6 dB cut at 125 Hz

    def report(self, *argv):
        code, out, err = main(*argv, '--json')
        self.assertEqual(err, '')
        report = json.loads(out)
        return code, report, {item['code']: item['message'] for item in report['findings']}

    def test_the_cuts_of_a_configuration_count_against_detail(self):
        code, before, found = self.report('masking', '--bands', self.MARGINAL)
        self.assertEqual((code, 'DETAIL_OK' in found), (0, True))
        code, report, found = self.report('dsp-config', '--bands', self.MARGINAL)
        self.assertEqual(code, 1)
        self.assertNotIn('DETAIL_OK', found)
        self.assertIn('after the cuts', found['DETAIL_MASKED'])
        # -6 dB, Q 1.4 at 125 Hz, averaged over the octave.
        self.assertAlmostEqual(report['band_cuts_db'][1], -4.6, delta=0.1)
        self.assertAlmostEqual(report['detail_margin_db'], before['detail_margin_db'] + report['band_cuts_db'][1],
                               delta=0.02)
        self.assertAlmostEqual(report['minimum_listening_dba'],
                               before['minimum_listening_dba'] - report['band_cuts_db'][1], delta=0.11)
        self.assertIn(f"{report['minimum_listening_dba']:g} dBA", found['CUTS_COUNTED'])
        # Stated cuts, shelves and the subsonic high-pass count too; headroom does not.
        plain = self.report('dsp-config', '--preset', 'quiet-night-garage')[1]
        self.assertEqual(plain['band_cuts_db'], [0.0] * 8)
        for extra, band in ((('--eq', '1000:1:-12'), 4), (('--shelf', 'high:200:-24'), 7),
                            (('--ported', '--port-tuning-hz', '100'), 0)):
            cut = self.report('dsp-config', '--preset', 'quiet-night-garage', *extra)[1]
            self.assertLess(cut['band_cuts_db'][band], -4, extra)      # the subsonic sits at 70 Hz
            self.assertLess(cut['detail_margin_db'], plain['detail_margin_db'], extra)

    def test_extreme_stacked_cuts_still_give_a_report(self):
        report = engine.dsp_config([140] * 8, ported=True, port_tuning_hz=100, eq=[(63, 0.1, -24)] * 8,
                                   shelves=[('high', 20, -24, 0.1)] * 8)
        self.assertEqual((report['status'], report['minimum_listening_dba']), ('fail', 300.0))
        json.dumps(report, allow_nan=False)

    def test_compare_never_shortens_the_session(self):
        loud = '0,0,0,0,94,0,0,0'               # the whole daily dose in 60 min
        for extra, minutes, code in ((('--after-preset', 'shop-vac-cleanup'), 60, 2),
                                     (('--after-preset', 'quiet-night-garage'), 120, 2),
                                     (('--after-preset', 'shop-vac-cleanup', '--session-minutes', '30'), 30, 1)):
            done, report, _ = self.report('compare', '--before-bands', loud, *extra)
            self.assertEqual((done, report['session_minutes']), (code, minutes), extra)
            self.assertEqual(report['before']['exposure']['session_minutes'], minutes)
            self.assertIn(f'Session  {minutes} min', main('compare', '--before-bands', loud, *extra)[1])
        self.assertEqual(self.report('compare', '--before-preset', 'quiet-night-garage', '--after-bands', loud)[1]
                         ['session_minutes'], 120)

    def test_a_minimum_level_is_not_a_target(self):
        for command in ('masking', 'dsp-config'):
            advice = ' '.join(self.report(command, '--preset', 'open-door-suburban-street')[1]['recommendations'])
            self.assertIn('not a target', advice)
            self.assertIn('lower the noise', advice)
            self.assertNotIn('needs', advice)

    def test_loud_music_is_to_be_turned_down(self):
        for name, level in (('quiet-night-garage', '100'), ('table-saw-unsafe-masking', '95')):
            advice = self.report('masking', '--preset', name, '--listening-dba', level)[1]['recommendations']
            self.assertTrue(advice[0].startswith('Turn the music down'), advice)
        advice = self.report('masking', '--bands', ','.join(['100'] * 8), '--listening-dba', '30')[1]
        self.assertNotIn('Turn the music down', ' '.join(advice['recommendations']))


class Configurations(unittest.TestCase):
    def test_linter_passes_every_layout(self):
        names = []
        for name, report, layout, ported, tuning in configs():
            with self.subTest(name):
                options = engine.lint_options(layout, ported, tuning)
                written = _read_back(report['yaml'])
                self.assertEqual(written, report['config'])
                lint = dsp_linter.lint_dsp_config(written, **options)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                # YAML 1.1 takes an exponent without a decimal point for a string.
                self.assertNotRegex(report['yaml'], r': -?\d+e[-+]')
                if _yaml:                       # not in CI: its job for this file installs no PyYAML
                    self.assertEqual(_yaml.safe_load(report['yaml']), report['config'])
                gains = [float(value) for value in re.findall(r'"?gain"?: (-?[0-9.e+-]+)', report['yaml'])]
                self.assertLessEqual(max(gains), 0)
                self.assertNotIn('processors', report['yaml'])
            names.append(name)
        self.assertEqual(len(names), 12)

    def test_muddy_bands_are_cut(self):
        cuts = engine.dsp_config(MUDDY)['cuts']
        self.assertTrue(cuts)
        self.assertTrue(all(-engine.AUTO_CUT_MAX_DB <= item['gain_db'] < 0 and item['band_hz'] <= 250
                            for item in cuts))

    @unittest.skipUnless(BINARY.exists(), 'SKIPPED camilladsp --check: pinned CamillaDSP 4.1.3 binary not present')
    def test_camilladsp_accepts_every_layout(self):
        env = dict(os.environ)
        if (BINARY.parent / 'lib').is_dir():
            env['LD_LIBRARY_PATH'] = str(BINARY.parent / 'lib')
        version = subprocess.run([str(BINARY), '--version'], capture_output=True, text=True, timeout=20, env=env)
        self.assertIn('4.1.3', version.stdout)
        with tempfile.TemporaryDirectory() as directory:
            checked = 0
            for name, report, *_ in configs():
                path = Path(directory) / f'{name}.yml'
                path.write_text(report['yaml'])
                done = subprocess.run([str(BINARY), '--check', str(path)], capture_output=True, text=True, timeout=20,
                                      env=env)
                self.assertEqual(done.returncode, 0, f'{name}: {done.stdout}{done.stderr}')
                checked += 1
        self.assertEqual(checked, 12)


def _read_back(text):
    """The mapping that the YAML of the module says: nested blocks, with values and list entries as JSON."""
    root = {}
    stack = [(-1, root, None, None)]        # indent, mapping, its parent and its key there
    for line in text.splitlines():
        indent, body = len(line) - len(line.lstrip()), line.strip()
        while indent <= stack[-1][0]:
            stack.pop()
        _, mapping, parent, key = stack[-1]
        if body.startswith('- '):
            if not isinstance(parent[key], list):
                parent[key] = []
            parent[key].append(json.loads(body[2:]))
        elif body.endswith(':'):
            mapping[body[:-1]] = {}
            stack.append((indent, mapping[body[:-1]], mapping, body[:-1]))
        else:
            name, value = body.split(': ', 1)
            mapping[name] = json.loads(value)
    return root


class CommandLine(unittest.TestCase):
    def test_presets_cover_every_exit_code(self):
        self.assertEqual(set(engine.PRESETS), set(EXIT))
        for name, expected in EXIT.items():
            for command, code in zip(('analyze', 'masking'), expected):
                with self.subTest(name=name, command=command):
                    done, out, err = main(command, '--preset', name, '--json')
                    self.assertEqual(done, code, out + err)
                    self.assertEqual(json.loads(out).get('code'), 'positive_gain' if name.startswith('unsafe-') else None)

    def test_every_command_has_json_through_the_entry_point(self):
        for argv, code in ((('analyze', '--preset', 'quiet-night-garage'), 0),
                           (('masking', '--preset', 'quiet-night-garage'), 0),
                           (('compare', '--before-preset', 'shop-vac-cleanup', '--after-preset',
                             'quiet-night-garage'), 1),
                           (('dsp-config', '--preset', 'quiet-night-garage', '--layout', '2.1'), 0),
                           (('presets',), 0), (('thresholds',), 0)):
            done = run(*argv, '--json')
            self.assertEqual((done.returncode, done.stderr), (code, ''), argv)
            json.loads(done.stdout)
            self.assertEqual(run(*argv).returncode, code)

    def test_refusals_have_no_traceback(self):
        for argv, code in ((('analyze', '--bands', 'nan,1,1,1,1,1,1,1'), 'invalid_argument'),
                           (('analyze', '--bands', 'a,b'), 'invalid_argument'),
                           (('masking', '--preset', 'nope'), 'invalid_argument'),
                           (('masking', '--preset', 'quiet-night-garage', '--listening-dba', 'inf'),
                            'invalid_argument'),
                           (('dsp-config', '--preset', 'quiet-night-garage', '--eq', '100:1:3'), 'positive_gain'),
                           (('dsp-config', '--preset', 'quiet-night-garage', '--shelf', 'low:80:-3:1'), 'unsafe_q'),
                           (('dsp-config', '--preset', 'quiet-night-garage', '--eq', '1:2'), 'invalid_argument'),
                           (('dsp-config', '--preset', 'quiet-night-garage', '--shelf', 'low'), 'invalid_argument'),
                           (('dsp-config', '--preset', 'unsafe-positive-boost-fail'), 'positive_gain')):
            done = run(*argv)
            self.assertEqual((done.returncode, done.stdout), (2, ''), argv)
            self.assertTrue(done.stderr.startswith(f'error: {code}: '), done.stderr)
            self.assertNotIn('Traceback', done.stderr)
        self.assertEqual(run('analyze').returncode, 2)

    def test_saved_text_output_is_the_configuration(self):
        done = run('dsp-config', '--preset', 'mini-split-hvac-idle')
        body = ''.join(line + '\n' for line in done.stdout.splitlines() if not line.startswith('#'))
        self.assertEqual(body, engine.dsp_config(engine.PRESETS['mini-split-hvac-idle']['bands'])['yaml'])

    def test_a_closed_pipe_keeps_the_verdict(self):
        for argv, code in ((('analyze', '--preset', 'table-saw-unsafe-masking'), 2), (('presets',), 0),
                           (('--help',), 0)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, stdout=write,
                                      stderr=subprocess.PIPE, text=True, timeout=60)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (code, ''), argv)


class Page(unittest.TestCase):
    def test_every_console_block_is_real(self):
        text = DOC.read_text()
        blocks = re.findall(r'^```sh\n(.*?)^```\n\n```text\n(.*?)^```$', text, re.M | re.S)
        self.assertEqual(len(blocks), text.count('```sh\n'))
        self.assertGreaterEqual(len(blocks), 6)
        for command, expected in blocks:
            command = command.strip()
            self.assertTrue(command.endswith('; echo "exit $?"'), command)
            argv = shlex.split(command.removesuffix('; echo "exit $?"'))
            self.assertEqual(argv[:3], ['python3', '-m', MODULE], command)
            done = run(*argv[3:])
            self.assertEqual(f'{done.stdout}{done.stderr}exit {done.returncode}\n', expected, command)


if __name__ == '__main__':
    unittest.main()
