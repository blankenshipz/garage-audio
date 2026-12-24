"""Tests of convert_rew_peq_to_camilladsp.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/rew-interop/test_rew_converter.py -v
"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / 'convert_rew_peq_to_camilladsp.py'
EXAMPLE = HERE / 'example-rew-generic-peq.txt'

sys.path.insert(0, str(HERE.parents[1]))
from garage_audio import dsp_linter  # noqa: E402

spec = importlib.util.spec_from_file_location('convert_rew_peq_to_camilladsp', SCRIPT)
rew = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rew)

CUT = 'Filter 1: ON PK Fc 50.0 Hz Gain -3.0 dB Q 4.0\n'
BOOST = 'Filter 2: ON PK Fc 80.0 Hz Gain 2.5 dB Q 3.0\n'
AUTOEQ = """Preamp: -6.3 dB
Filter 1: ON LSC Fc 105 Hz Gain 6.5 dB Q 0.70
Filter 2: ON PK Fc 125 Hz Gain -2.7 dB Q 0.55
Filter 3: ON HSC Fc 10000 Hz Gain -3.1 dB Q 0.70
"""


def one(line):
    """The only filter of one line, without its slot."""
    (item,), _ = rew.parse(f'Filter 1: {line}')
    item.pop('slot')
    return item


class Parsing(unittest.TestCase):
    def refused(self, text, words='', mode='drop-boosts'):
        with self.assertRaises(rew.ConversionError, msg=text) as caught:
            rew.parse(text, mode)
        self.assertIn(words, str(caught.exception))

    def test_types(self):
        for line, expected in {
            'ON PK Fc 50.0 Hz Gain -3.0 dB Q 4.0': {'type': 'Peaking', 'freq': 50, 'gain': -3, 'q': 4},
            'ON LSC Fc 105 Hz Gain -2 dB Q 0.70': {'type': 'Lowshelf', 'freq': 105, 'gain': -2, 'q': 0.7},
            'ON HSC Fc 9000 Hz Gain -2 dB Q 0.5': {'type': 'Highshelf', 'freq': 9000, 'gain': -2, 'q': 0.5},
            'ON LS Fc 100 Hz Gain -2 dB': {'type': 'Lowshelf', 'freq': 100, 'gain': -2, 'q': 0.7071},
            'ON HS Fc 100 Hz Gain -2 dB': {'type': 'Highshelf', 'freq': 100, 'gain': -2, 'q': 0.7071},
            'ON LS 6dB Fc 100 Hz Gain -2 dB': {'type': 'LowshelfFO', 'freq': 100, 'gain': -2},
            'ON LS 12dB Fc 100 Hz Gain -2 dB': {'type': 'Lowshelf', 'freq': 100, 'gain': -2, 'q': 0.7071},
            'ON HS 6 dB Fc 100 Hz Gain -2 dB': {'type': 'HighshelfFO', 'freq': 100, 'gain': -2},
            'ON HS 12dB Fc 100 Hz Gain -2 dB': {'type': 'Highshelf', 'freq': 100, 'gain': -2, 'q': 0.7071},
            'ON LP Fc 15000 Hz': {'type': 'Lowpass', 'freq': 15000, 'q': 0.7071},
            'ON HP Fc 20 Hz Q 0.6': {'type': 'Highpass', 'freq': 20, 'q': 0.6},
            'ON HP Fc 20 Hz Q 0.71': {'type': 'Highpass', 'freq': 20, 'q': 0.7071},
            'ON PK Fc 1,250 Hz Gain -3.0 dB Q 4.0': {'type': 'Peaking', 'freq': 1250, 'gain': -3, 'q': 4},
        }.items():
            with self.subTest(line):
                self.assertEqual(one(line), expected)

    def test_only_an_assumed_q_is_noted(self):
        _, notes = rew.parse('Filter 1: ON LS 12dB Fc 100 Hz Gain -2 dB\nFilter 2: ON HS Fc 5000 Hz Gain -2 dB')
        self.assertEqual(notes, ['Note: Filter 2: no Q in the file, so Q 0.7071 is used.'])

    def test_off_none_zero_and_headers(self):
        filters, notes = rew.parse('Filter Settings file\nRoom EQ V5.31\nNotes: Fc 3 tried\n# Filter 9: junk\n\n' + CUT
                                   + 'Filter 2: OFF PK Fc 80 Hz Gain 9 dB Q 3\nFilter 3: ON None\n'
                                     'Filter 4: ON PK Fc 90 Hz Gain 0.0 dB Q 3\n')
        self.assertEqual([item['slot'] for item in filters], [1])
        self.assertIn('Filter 2 is OFF', notes[0])
        self.assertIn('Filter 4', notes[1])

    def test_bom_and_crlf(self):
        text = '\ufeff' + (CUT + 'Filter 2: ON None\n').replace('\n', '\r\n')
        self.assertEqual(rew.parse(text), rew.parse(CUT))

    def test_drop_boosts(self):
        filters, notes = rew.parse(CUT + BOOST + 'Filter 3: ON LS Fc 60 Hz Gain 40 dB\n')
        self.assertEqual([item['slot'] for item in filters], [1])
        warnings = [text for text in notes if text.startswith('WARNING')]
        self.assertEqual(len(warnings), 2)
        self.assertIn('Filter 2', warnings[0])
        self.assertIn('Filter 3', warnings[1])

    def test_strict(self):
        self.refused(CUT + BOOST, 'Filter 2', 'strict')
        self.refused(CUT + 'Filter 2: ON HSC Fc 9000 Hz Gain 0.1 dB Q 0.7', 'Filter 2', 'strict')
        self.refused('Preamp: 1 dB\n' + CUT, 'Preamp', 'strict')
        self.assertEqual(rew.parse(CUT, 'strict'), rew.parse(CUT))
        rew.parse(CUT + BOOST.replace('ON', 'OFF'), 'strict')       # a boost that is OFF does nothing

    def test_autoeq(self):
        filters, notes = rew.parse(AUTOEQ)
        self.assertEqual([item['type'] for item in filters], ['Peaking', 'Highshelf'])
        self.assertIn('Preamp -6.3 dB is not imported', notes[0])

    def test_numbers(self):
        line = 'Filter 1: ON PK Fc {} Hz Gain {} dB Q {}'
        for bad in ('NaN', 'nan', 'inf', '-inf', 'Infinity', '1e3', '1e999', 'x', '', '3,5', '\u0663', '-'):
            for place in range(3):
                values = ['50', '-3', '4']
                values[place] = bad
                self.refused(line.format(*values))
        for values in (('0', '-3', '4'), ('-50', '-3', '4'), ('9', '-3', '4'), ('20001', '-3', '4'),
                       ('50', '-12.1', '4'), ('50', '-3', '0'), ('50', '-3', '-1'), ('50', '-3', '11')):
            self.refused(line.format(*values))
        self.refused('Preamp: nan dB\n' + CUT)

    def test_malformed_and_unknown(self):
        for line in ('Filter 1 ON PK Fc 50 Hz Gain -3 dB Q 4', 'Filter: ON PK Fc 50 Hz Gain -3 dB Q 4',
                     'Fliter 1: ON PK Fc 50 Hz Gain -3 dB Q 4', 'ON PK 50 Hz', 'Filter 1:', 'Filter 1: ON',
                     'Filter 1: PK Fc 50 Hz Gain -3 dB Q 4', 'Filter 1: ON PK Fc 50 Hz Gain -3 dB',
                     'Filter 1: ON PK Fc 50 Hz Q 4', 'Filter 1: ON PK Fc 50 Hz Gain -3 dB Q 4 extra',
                     'Filter 1: ON LS Fc 50 Hz Q 0.7', 'Filter 1: ON LP Fc 50 Hz Gain -3 dB',
                     'Filter 1: ON LS 9dB Fc 50 Hz Gain -3 dB', 'Filter 1: ON LSC 12 dB Fc 50 Hz Gain -3 dB',
                     'Filter 1: ON PK Fc 50 Hz Gain -3 dB BW Oct 0.5', 'Filter 1: ON None extra',
                     'Preamp: loud', 'Channel: L'):
            with self.subTest(line):
                self.refused(line + '\nFilter 20: ON PK Fc 60 Hz Gain -3 dB Q 4', 'line 1')
        self.refused('Filter 1: ON XX Fc 50 Hz Gain -3 dB Q 4', 'unknown filter type')

    def test_resonant_filters(self):
        self.refused('Filter 1: ON LSC Fc 50 Hz Gain -3 dB Q 1.0', 'Q')
        self.refused('Filter 1: ON HP Fc 50 Hz Q 1.0', 'Q')

    def test_empty_duplicate_and_too_many(self):
        self.refused('', 'no usable filters')
        self.refused(BOOST, 'after dropping')
        self.refused(CUT + CUT, 'twice')
        many = [f'Filter {n}: ON PK Fc {n * 50} Hz Gain -1 dB Q 4' for n in range(1, 8)]
        self.assertEqual(len(rew.parse('\n'.join(many[:6]))[0]), 6)
        self.refused('\n'.join(many), 'at most 6')


class Building(unittest.TestCase):
    def setUp(self):
        self.filters, _ = rew.parse(EXAMPLE.read_text(encoding='utf-8'))

    def assert_protected(self, config):
        """No gain above 0 dB, and the last filter of every output is the limiter."""
        for item in config['filters'].values():
            self.assertLessEqual(item['parameters'].get('gain', 0), 0)
        last = {}
        for step in config['pipeline']:
            for channel in step.get('channels', []):
                last[channel] = step['names'][-1]
        self.assertEqual(last, dict.fromkeys(range(config['devices']['playback']['channels']), 'output_limiter'))

    def test_snippet(self):
        config = rew.build_snippet(self.filters, channels=3, prefix='room')
        self.assertEqual(list(config), ['filters', 'pipeline'])
        self.assertEqual(config['pipeline'][0]['channels'], [0, 1, 2])
        self.assertEqual(config['pipeline'][0]['names'], ['room_1', 'room_3', 'room_5', 'room_6', 'room_7'])
        self.assertIn('NOT SAFE ON ITS OWN', rew.render_yaml(config, standalone=False))

    def test_stereo_passes_the_linter(self):
        for channels in (1, 2, 4):
            config = rew.build_standalone(self.filters, channels=channels)
            self.assert_protected(config)
            self.assertEqual(config['filters']['output_limiter']['parameters'], {'clip_limit': -1.0, 'soft_clip': True})
            report = dsp_linter.lint_dsp_config(config)
            self.assertEqual((report['verdict'], report['warnings']), ('pass', []))

    def test_biamp_passes_the_linter(self):
        for hpf in (800.0, 2000.0, 8000.0):
            config = rew.build_biamp(self.filters, tweeter_hpf=hpf)
            self.assert_protected(config)
            report = dsp_linter.lint_dsp_config(config, speaker_mode='biamp', tweeter_channels=rew.TWEETERS)
            self.assertEqual((report['verdict'], report['warnings']), ('pass', []))
            for channel in report['channels']:
                key = 'highpass_hz' if channel['label'].startswith('tweeter') else 'lowpass_hz'
                self.assertEqual(channel[key], hpf)

    def test_every_type_passes_the_linter(self):
        filters, _ = rew.parse('Filter 1: ON LS 6dB Fc 100 Hz Gain -12 dB\nFilter 2: ON HS 12dB Fc 5000 Hz Gain -12 dB\n'
                               'Filter 3: ON HP Fc 20 Hz\nFilter 4: ON LP Fc 18000 Hz Q 0.71\n'
                               'Filter 5: ON LS Fc 80 Hz Gain -12 dB\nFilter 6: ON HSC Fc 8000 Hz Gain -12 dB Q 0.71\n'
                               'Filter 7: ON PK Fc 50 Hz Gain -12 dB Q 0.5\nFilter 8: ON HS 6dB Fc 9000 Hz Gain -12 dB\n')
        self.assertEqual(dsp_linter.lint_dsp_config(rew.build_standalone(filters))['verdict'], 'pass')

    def test_limits_hold_without_the_command_line(self):
        for bad in (0.0, -0.05, -12.5, float('nan')):
            with self.assertRaises(rew.ConversionError):
                rew.build_standalone(self.filters, limiter_db=bad)
        with self.assertRaises(rew.ConversionError):
            rew.build_biamp(self.filters, tweeter_hpf=799.9)
        for bad in (0.1, float('nan')):
            with self.assertRaises(rew.ConversionError):
                rew.build_snippet([{'slot': 1, 'type': 'Peaking', 'freq': 50.0, 'q': 1.0, 'gain': bad}])
        with self.assertRaises(rew.ConversionError):
            rew.build_standalone(self.filters, sample_rate=16000)   # 8000 Hz is half of it

    def test_yaml(self):
        self.assertEqual('\n'.join(rew.yaml_lines({
            'a': {'x': 1.0, 'y': -0.00001, 'z': True, 'd': 'hw:X', 'off': 'off'},
            'b': [{'c': [0, 1], 'n': [{'k': 2}]}, {'c': []}]})),
            'a:\n  x: 1.0\n  y: -0.00001\n  z: true\n  d: "hw:X"\n  off: "off"\n'
            'b:\n  - c: [0, 1]\n    n:\n      - k: 2\n  - c: []')


class CommandLine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_main(self, *argv):
        """(exit status, stdout, stderr)"""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                status = rew.main([str(item) for item in argv])
            except SystemExit as stop:
                status = stop.code
        return status, out.getvalue(), err.getvalue()

    def test_example_in_a_subprocess(self):
        for options in ([], ['--standalone', '--lint'], ['--biamp', '--lint']):
            with self.subTest(options):
                done = subprocess.run([sys.executable, str(SCRIPT), str(EXAMPLE), *options], cwd=self.folder,
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('filters:\n', done.stdout)
                self.assertNotIn('rew_peq_2:', done.stdout)
                self.assertIn('WARNING: Filter 2', done.stderr)
                self.assertIn('Filter 4 is OFF', done.stderr)
                self.assertEqual('Verdict: PASS' in done.stderr, bool(options))
                self.assertEqual('output_limiter' in done.stdout, bool(options))

    def test_strict_fails_closed(self):
        done = subprocess.run([sys.executable, str(SCRIPT), str(EXAMPLE), '--mode', 'strict'],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (1, ''))
        self.assertIn('Filter 2', done.stderr)
        self.assertNotIn('Traceback', done.stderr)

    def test_option_ranges(self):
        for options in (['--limiter-db', '0'], ['--limiter-db', '-0.05'], ['--limiter-db', '-12.1'],
                        ['--limiter-db', 'nan'], ['--biamp', '--tweeter-hpf', '799'],
                        ['--biamp', '--tweeter-hpf', 'nan'], ['--biamp', '--woofer-lpf', 'inf'],
                        ['--tweeter-hpf', '2000'], ['--biamp', '--channels', '2'], ['--channels', '0'],
                        ['--prefix', 'a: b'], ['--lint'], ['--format', 'json'], ['--sample-rate', '0']):
            with self.subTest(options):
                status, out, err = self.run_main(EXAMPLE, '--standalone' if '--limiter-db' in options else '--mode=strict',
                                                 *options)
                self.assertEqual((status, out), (2, ''))
                self.assertIn(options[-2] if len(options) > 1 else options[0], err)
        for good in ('-12', '-0.1'):
            self.assertEqual(self.run_main(EXAMPLE, '--standalone', '--limiter-db', good)[0], 0)

    def test_unreadable_input(self):
        bad = self.folder / 'bad.txt'
        bad.write_bytes(b'\xff\xfe\x00')
        big = self.folder / 'big.txt'
        big.write_bytes(b'#' * (rew.MAX_BYTES + 1))
        for path in (self.folder / 'missing.txt', self.folder, bad, big):
            status, out, err = self.run_main(path)
            self.assertEqual((status, out), (1, ''))
            self.assertTrue(err.startswith('Error: '))

    def test_output_file_is_never_replaced(self):
        target = self.folder / 'profile.yml'
        self.assertEqual(self.run_main(EXAMPLE, '--standalone', '--output', target)[:2], (0, ''))
        before = target.read_text(encoding='utf-8')
        self.assertIn('hw:PLAYBACK_PLACEHOLDER', before)
        self.assertEqual(self.run_main(EXAMPLE, '--output', target)[0], 1)
        self.assertEqual(target.read_text(encoding='utf-8'), before)

    def test_failed_lint_writes_nothing(self):
        original = rew.lint
        self.addCleanup(setattr, rew, 'lint', original)
        rew.lint = lambda config, biamp: ('fail', 'Verdict: FAIL')
        target = self.folder / 'profile.yml'
        status, _, err = self.run_main(EXAMPLE, '--standalone', '--lint', '--output', target)
        self.assertEqual(status, 1)
        self.assertIn('Verdict: FAIL', err)
        self.assertFalse(target.exists())

    def test_json_is_the_linted_configuration(self):
        status, out, _ = self.run_main(EXAMPLE, '--biamp', '--format', 'json')
        self.assertEqual(status, 0)
        report = dsp_linter.lint_dsp_config(json.loads(out), speaker_mode='biamp', tweeter_channels=rew.TWEETERS)
        self.assertEqual(report['verdict'], 'pass')


if __name__ == '__main__':
    unittest.main()
