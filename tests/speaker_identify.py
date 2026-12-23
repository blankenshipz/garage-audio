"""Speaker identification: three short tones on exactly one speaker role.

Standard library only; no device, no root. Workers and children are the fakes of
tests/audio_measure.py. The render class needs the pinned CamillaDSP binary (or
GARAGE_AUDIO_TEST_CAMILLADSP naming a local copy) and is skipped without it.
"""
import array
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from garage_audio import audio_config, audio_container, audio_device, audio_measure, audio_public
from garage_audio import measurement_stimulus as stimulus
from garage_audio.audio_config import DEFAULT, DEFAULT_PROTECTION, LAYOUTS, compile_graph, output_roles
from garage_audio.audio_measure import IDENTIFY, hardware_measurement_graph, identify_frequency, measurement_graph

_SPEC = importlib.util.spec_from_file_location('audio_measure_tests', Path(__file__).with_name('audio_measure.py'))
fixtures = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fixtures)

OUTPUT = Path('/nonexistent/out.f32')
CUT = [{'freq': 200, 'q': 2, 'gain': -3}]


def biamp(tweeter=2500, **crossover):
    return {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'outputs': dict(zip(LAYOUTS['bi-amp'], (1, 2, 3, 4))),
            'crossover': {'tweeter_highpass_hz': tweeter, **crossover}}


SPECS = {'stereo': DEFAULT, '2.1': dict(DEFAULT, layout='powered-sub-2.1', sub=5),
         '2.2': dict(audio_config.default_configuration([1, 2, 3, 4], '2.2'), sub_feed='stereo'),
         'bi-amp': dict(biamp(), correction={'low_left': CUT}, alignment={'high_left': {'trim_db': -3, 'delay_ms': 1}})}
ROLES = [(name, role) for name, spec in SPECS.items() for role in output_roles(spec)]


def protection(floor=None):
    return dict(DEFAULT_PROTECTION, **({} if floor is None else {'tweeter_highpass_hz': floor}))


def device_policy(layout):
    """A version 2 device policy with four outputs."""
    return audio_device.validate_policy({
        'version': 2, 'identity': {'vendor': '30be', 'product': '0101', 'serial': 'SYNTHETIC0001', 'alsa_card': 'DAC', 'pcm': 0},
        'capabilities': {'channels': 8, 'format': 'S32_LE', 'samplerate': 48000},
        'device_uid': 1002, 'device_gid': 1003, 'outputs': [1, 2, 3, 4], 'layout': layout})


def program(spec, role, level=-30, floor=None):
    channel = 2 if role.startswith('sub_') else 0
    return stimulus.validate_program(
        stimulus.identify_program(identify_frequency(spec, role, protection(floor)), level, channel), -20.0)


class ProgramTests(unittest.TestCase):
    def test_three_bursts_on_one_channel_and_exact_zeros_elsewhere(self):
        for channel, freq in ((0, 440), (1, 2500), (2, 60)):
            with self.subTest(channel=channel):
                value = stimulus.validate_program(stimulus.identify_program(freq, -20, channel), -20.0)
                self.assertEqual([(s['start_s'], s['seconds'], s['channels']) for s in value],
                                 [(0.0, 0.4, [channel]), (0.7, 0.4, [channel]), (1.4, 0.4, [channel])])
                samples = array.array('f')
                samples.frombytes(b''.join(stimulus.render(value)))
                self.assertEqual(len(samples), 3 * int(1.8 * 48000))
                for other in range(3):
                    peak = max(map(abs, samples[other::3]))
                    if other == channel:
                        self.assertAlmostEqual(peak, 0.1, delta=0.002)
                        self.assertLessEqual(peak, 0.1)
                    else:
                        self.assertEqual(peak, 0.0)

    def test_the_identity_of_a_program_is_stable(self):
        identity = stimulus.program_sha256(stimulus.validate_program(stimulus.identify_program(440, -30, 0), -20.0))
        self.assertEqual(identity, 'a2acc6907b36f832666532de962de31256b28bb166b2b8edbcfd7981214bfb4e')
        self.assertEqual(identity, stimulus.program_sha256(program(DEFAULT, 'main_right')))


class GraphTests(unittest.TestCase):
    def test_only_the_named_role_reads_a_channel_the_program_uses(self):
        self.assertEqual(len(ROLES), 13)
        for name, role in ROLES:
            with self.subTest(layout=name, role=role):
                spec = SPECS[name]
                used = {channel for segment in program(spec, role) for channel in segment['channels']}
                graph = measurement_graph(spec, OUTPUT, only_role=role)
                mapping = graph['mixers']['route']['mapping']
                self.assertEqual([row['dest'] + 1 for row in mapping], list(output_roles(spec).values()))
                self.assertTrue(all(len(row['sources']) == 1 for row in mapping))
                reads = {row['dest'] + 1: row['sources'][0]['channel'] for row in mapping}
                target = output_roles(spec)[role]
                self.assertEqual([number for number, channel in reads.items() if channel in used], [target])
                self.assertEqual({channel for number, channel in reads.items() if number != target}, {1})

    def test_the_rest_of_the_graph_is_production_with_every_protection(self):
        for name, role in ROLES:
            with self.subTest(layout=name, role=role):
                spec = SPECS[name]
                graph, production = measurement_graph(spec, OUTPUT, only_role=role), compile_graph(spec, OUTPUT)
                self.assertEqual(graph['pipeline'][1:], production['pipeline'][1:])
                self.assertEqual(graph['filters'], production['filters'])
                self.assertTrue(audio_device._protected(graph, [n - 1 for n in output_roles(spec).values()]))
                if name == 'bi-amp':
                    self.assertTrue(audio_device._tweeters_protected(graph, [0, 1]))

    def test_the_hardware_checks_accept_the_four_output_layouts(self):
        for name, role in ROLES:
            if name not in ('2.2', 'bi-amp'):
                continue
            with self.subTest(layout=name, role=role):
                graph = hardware_measurement_graph(measurement_graph(SPECS[name], OUTPUT, channels=8, only_role=role),
                                                   [1, 2, 3, 4], device_policy(name))
                self.assertEqual(graph['devices']['playback']['type'], 'Alsa')

    def test_an_unrouted_role_has_no_graph(self):
        for name, role in (('stereo', 'sub_1'), ('2.1', 'sub_2'), ('2.2', 'high_left'), ('bi-amp', 'main_left')):
            with self.subTest(layout=name, role=role), self.assertRaisesRegex(ValueError, 'speaker role is not routed'):
                measurement_graph(SPECS[name], OUTPUT, only_role=role)


class FrequencyTests(unittest.TestCase):
    def test_no_biamp_output_gets_a_tone_below_the_tweeter_floor(self):
        for spec, floor, high, low in ((biamp(2500), None, 2500, 2500),
                                       (biamp(800, woofer_lowpass_hz=400), None, 800, 800),
                                       (biamp(3000, woofer_lowpass_hz=400), None, 3000, 800),
                                       (biamp(3000, woofer_lowpass_hz=2000), None, 3000, 2000),
                                       (biamp(2500, woofer_lowpass_hz=8000), None, 2500, 2500),
                                       (biamp(3500, woofer_lowpass_hz=400), 3000, 3500, 3000),
                                       (biamp(3000), 3000, 3000, 3000)):
            for role in LAYOUTS['bi-amp']:
                with self.subTest(crossover=spec['crossover'], floor=floor, role=role):
                    tones = {segment['f1'] for segment in program(spec, role, floor=floor)}
                    self.assertEqual(tones, {high if role.startswith('high_') else low})
                    self.assertGreaterEqual(min(tones), max(800, floor or 0))

    def test_subs_and_other_mains(self):
        for name, role in ROLES:
            if name == 'bi-amp':
                continue
            with self.subTest(layout=name, role=role):
                tones = {segment['f1'] for segment in program(SPECS[name], role)}
                self.assertEqual(tones, {60 if role.startswith('sub_') else 440})


class Identify:
    def identify(self, role='main_left', level=-30, **extra):
        return self.m.execute(IDENTIFY, {'role': role, 'level_dbfs': level, **extra})

    def refused(self, message, *args, **extra):
        before = self.status()
        with self.assertRaisesRegex((PermissionError, ValueError), message):
            self.identify(*args, **extra)
        self.assertEqual((self.children.calls, self.audit(), self.status()), ([], [], before))

    def audited(self, count, seconds=2):
        """The audit lines, once there are ``count``: a run is reported as ended just before its last line is written."""
        end = time.monotonic() + seconds
        while len(lines := self.audit()) < count and time.monotonic() < end:
            time.sleep(.01)
        self.assertGreaterEqual(len(lines), count, 'audit lines missing')
        return lines


class WorkerTests(Identify, fixtures.Base):
    def test_a_run_plays_the_program_and_is_audited_with_its_role(self):
        self.use_sub(SPECS['2.1'])
        reply = self.identify('sub_1')
        self.assertEqual(audio_public._measure(IDENTIFY, reply), reply)
        self.assertEqual(self.settle()['reason'], 'measurement_complete')
        expected = program(SPECS['2.1'], 'sub_1')
        self.assertEqual(reply['program_sha256'], stimulus.program_sha256(expected))
        edge = stimulus.silence(int(.02 * 48000))
        self.assertEqual(self.children.received.read_bytes(), edge + b''.join(stimulus.render(expected)) + edge)
        written = json.loads(Path(self.children.calls[0][0][-1]).read_text())
        self.assertEqual([row['sources'][0]['channel'] for row in written['mixers']['route']['mapping']], [1, 1, 2])
        start, end = self.audited(2)
        self.assertEqual((start['op'], start['role'], start['cap_dbfs'], end['op']),
                         ('identify_start', 'sub_1', -20.0, 'measure_end'))
        self.assertEqual(start['run_id'], end['run_id'])

    def test_refusals_launch_nothing(self):
        self.refused('level -19 dBFS is above the allowed -20 dBFS', level=-19)
        for level in (None, True, '-30', float('nan'), [-30]):
            self.refused('level_dbfs', level=level)
        for role in ('sub_1', 'high_left', 'left', '', None, ['main_left'], {}):
            self.refused('speaker role is not routed', role)
        for extra in ({'freq_hz': 30}, {'program': []}, {'bypass_correction': True}):
            self.refused('exact operation arguments required', **extra)
        with self.assertRaisesRegex(ValueError, 'exact operation arguments'):
            self.m.execute(IDENTIFY, {'role': 'main_left'})
        self.worker.state = 'playing'
        self.refused('pause playback first')
        self.worker.state = 'off'

    def test_abort_stops_it(self):
        self.popen('sleep')
        self.identify()
        self.assertEqual(self.m.execute('audio.measure.abort', {})['reason'], 'measurement_aborted')
        self.assertEqual(self.worker.status()['owned_children'], [])

    def test_play_preempts_it(self):
        self.popen('sleep')
        event = fixtures.ReceiverTests.BASE
        self.worker.event(dict(event, sequence=1, kind='baseline', state='paused'))
        self.identify()
        reply = self.worker.event(dict(event, sequence=2, kind='prepare', state='playing'))
        self.assertEqual(self.status()['reason'], 'measurement_preempted_by_play')
        self.assertTrue(reply['pending_ticket'])

    def test_a_configuration_replaced_during_the_start_is_never_played(self):
        # An expiring trial halts and reverts without the command lock.
        real = stimulus.validate_program

        def revert(*args):
            self.worker.halt('configuration_trial_expired')
            return real(*args)
        with patch.object(stimulus, 'validate_program', revert), \
                self.assertRaisesRegex(RuntimeError, 'measurement launch revoked'):
            self.identify()
        self.assertEqual(self.children.calls, [])

    def test_public_surface(self):
        self.assertIn(IDENTIFY, audio_container.MEASURE_STARTS)
        self.assertEqual(audio_public.SCHEMAS[IDENTIFY], (['role', 'level_dbfs'], []))
        schema = audio_public.OPERATION_SCHEMAS[IDENTIFY]
        self.assertIs(schema['additionalProperties'], False)
        self.assertEqual(set(schema['properties']['role']['enum']), {r for roles in LAYOUTS.values() for r in roles})
        self.assertEqual(schema['properties']['level_dbfs']['maximum'], -20)
        self.assertEqual(audio_public.rejection_reason('speaker role is not routed'), 'role_not_routed')
        with self.assertRaises(ValueError):
            audio_public._measure(IDENTIFY, {'state': 'idle', 'run_id': None, 'reason': None, 'clipped': False})


class HardwareTests(Identify, fixtures.HardwareAdmissionTests):
    # Only the fixture is wanted; tests/audio_measure.py runs the inherited tests itself.
    locals().update(dict.fromkeys(n for n in dir(fixtures.HardwareAdmissionTests) if n.startswith('test_')))

    def device(self, layout, spec):
        self.worker.device_policy, self.worker.outputs = device_policy(layout), [1, 2, 3, 4]
        self.use_sub(spec)

    def test_runs_without_a_record_inside_the_policy(self):
        self.device('bi-amp', biamp(3500, woofer_lowpass_hz=400))
        self.policy(measurement=True, measurement_max_dbfs=-40.0, protection=protection(3000))
        self.refused('above the allowed -40 dBFS', 'low_left', -39)
        self.policy(measurement=True, measurement_max_dbfs=-12.0, protection=protection(3000))
        self.refused('above the allowed -20 dBFS', 'low_left', -19)
        reply = self.identify('low_left')
        self.assertEqual(self.settle()['state'], 'complete')
        self.assertEqual(reply['program_sha256'],
                         stimulus.program_sha256(stimulus.validate_program(stimulus.identify_program(3000, -30, 0), -20.0)))
        self.assertEqual((self.ledger(), self.audit()[0]['role']), ({}, 'low_left'))
        self.assertEqual(len(fixtures.FakeLease.opened), 1)

    def test_the_owners_off_switch_refuses_it(self):
        self.policy(measurement=False)
        self.refused('measurement disabled by root policy')

    def test_an_unconfigured_biamp_never_makes_a_sound(self):
        self.device('bi-amp', audio_config.default_configuration([1, 2, 3, 4], 'bi-amp'))
        for role in LAYOUTS['bi-amp']:
            self.refused('speaker role is not routed', role)
        for role in ('main_left', 'main_right'):  # the stereo placeholder's own roles
            self.refused('output map differs', role)
        self.assertEqual(fixtures.FakeLease.opened, [])


@unittest.skipUnless(fixtures.BINARY.exists(), 'pinned CamillaDSP binary required')
class RenderTests(unittest.TestCase):
    def test_the_real_dsp_leaves_every_other_output_at_exact_zero(self):
        env = dict(os.environ)
        if Path('/opt/garage-audio/dsp/lib').is_dir(): env['LD_LIBRARY_PATH'] = '/opt/garage-audio/dsp/lib'
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        for name, role in ROLES:
            with self.subTest(layout=name, role=role):
                spec, output, config = SPECS[name], Path(holder.name) / 'out.f32', Path(holder.name) / 'graph.yaml'
                config.write_text(json.dumps(measurement_graph(spec, output, only_role=role)))
                done = subprocess.run([str(fixtures.BINARY), str(config)], env=env, timeout=30, capture_output=True,
                                      input=b''.join(stimulus.render(program(spec, role, -20))) + stimulus.silence(12000))
                self.assertEqual(done.returncode, 0, done.stderr.decode(errors='replace')[-400:])
                rendered = array.array('f')
                rendered.frombytes(output.read_bytes())
                peaks = [max(map(abs, rendered[index::12])) for index in range(12)]
                target = output_roles(spec)[role] - 1
                self.assertGreater(peaks[target], 0.001)
                self.assertLessEqual(peaks[target], 0.1)
                self.assertEqual([peak for index, peak in enumerate(peaks) if index != target], [0.0] * 11)


if __name__ == '__main__':
    unittest.main()
