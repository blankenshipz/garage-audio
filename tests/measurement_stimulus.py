"""Worker measurement stimulus: program validation and rendering.

Standard library only. The numeric parity check against ``ops_mcp/measure_math.py`` runs
only where numpy imports (the optional measurement extra) and is skipped otherwise.
"""
import array
import copy
import json
import math
import unittest

from garage_audio import measurement_stimulus as stimulus

try:
    import numpy
    from garage_audio.ops_mcp import measure_math
except ImportError:  # the optional measurement extra is not installed
    numpy = measure_math = None

RATE = 48000
CAP = -18.0


def sweep(**changes):
    return {'kind': 'sweep', 'start_s': 0, 'f1': 20, 'f2': 20000, 'seconds': 1.0,
            'level_dbfs': -20, 'channels': [0], **changes}


def tone(**changes):
    return {'kind': 'tone', 'start_s': 0, 'f1': 1000, 'f2': None, 'seconds': 0.5,
            'level_dbfs': -20, 'channels': [0, 1], **changes}


def rendered(program):
    """Per-channel sample lists of a validated program."""
    data = b''.join(stimulus.render(program))
    samples = array.array('f'); samples.frombytes(data)
    return [samples[channel::stimulus.CHANNELS] for channel in range(stimulus.CHANNELS)]


class ValidationTests(unittest.TestCase):
    def refused(self, program, message, cap=CAP):
        with self.assertRaisesRegex(ValueError, message):
            stimulus.validate_program(program, cap)

    def test_valid_program_is_normalised_and_does_not_alias_the_input(self):
        source = [sweep(), tone(start_s=1.5)]
        program = stimulus.validate_program(source, CAP)
        self.assertEqual([s['kind'] for s in program], ['sweep', 'tone'])
        self.assertTrue(all(type(s[key]) is float for s in program for key in ('start_s', 'f1', 'seconds', 'level_dbfs')))
        program[0]['channels'].append(2)
        self.assertEqual(source[0]['channels'], [0])
        self.assertEqual(stimulus.program_seconds(program), 2.0)
        self.assertRegex(stimulus.program_sha256(program), r'^[0-9a-f]{64}$')
        self.assertEqual(stimulus.program_sha256(program), stimulus.program_sha256(copy.deepcopy(program)))

    def test_segment_count(self):
        self.refused([], '1 to 4 segments')
        self.refused([tone(start_s=i, seconds=0.5) for i in range(5)], '1 to 4 segments')
        self.refused({'segments': [sweep()]}, '1 to 4 segments')
        self.assertEqual(len(stimulus.validate_program([tone(start_s=i, seconds=0.5) for i in range(4)], CAP)), 4)

    def test_exact_fields_and_kinds(self):
        self.refused([dict(sweep(), gain=3)], 'exact segment fields')
        self.refused([{k: v for k, v in sweep().items() if k != 'f2'}], 'exact segment fields')
        self.refused(['sweep'], 'exact segment fields')
        self.refused([sweep(kind='noise')], 'kind must be sweep or tone')
        self.refused([tone(f2=2000)], 'tone has f2 null')
        self.refused([sweep(f2=None)], 'f2 must be a number')
        self.refused([sweep(f1=200, f2=200)], 'f2 above f1')
        self.refused([sweep(f1=2000, f2=200)], 'f2 above f1')

    def test_level_cap(self):
        self.refused([sweep(level_dbfs=-17.9)], 'above the allowed -18 dBFS')
        self.refused([sweep(), tone(start_s=2, level_dbfs=-12)], 'above the allowed')
        self.refused([sweep(level_dbfs=0.5)], 'level_dbfs must be a number')
        self.assertTrue(stimulus.validate_program([sweep(level_dbfs=-18)], CAP))
        self.assertTrue(stimulus.validate_program([sweep(level_dbfs=-12)], -12.0))
        for cap in (1, float('nan'), None, '-18', True):
            with self.subTest(cap=cap), self.assertRaisesRegex(ValueError, 'level cap'):
                stimulus.validate_program([sweep()], cap)

    def test_numbers_must_be_finite_and_typed(self):
        for key in ('start_s', 'f1', 'f2', 'seconds', 'level_dbfs'):
            for bad in (float('nan'), float('inf'), '1', None, True, [1]):
                if key == 'f2' and bad is None:
                    continue  # reported as the sweep/tone rule instead
                with self.subTest(key=key, bad=bad):
                    self.refused([sweep(**{key: bad})], key + ' must be a number')

    def test_frequency_limits(self):
        self.refused([sweep(f1=9.9)], 'f1 must be a number from 10 to 22000')
        self.refused([sweep(f2=22000.1)], 'f2 must be a number from 10 to 22000')
        self.refused([tone(f1=23000)], 'f1 must be a number')
        self.assertTrue(stimulus.validate_program([sweep(f1=10, f2=22000)], CAP))

    def test_sub_segments_stay_at_or_below_300_hz(self):
        self.refused([sweep(channels=[2], f2=300.1)], 'sub must stay at or below 300 Hz')
        self.refused([sweep(channels=[0, 1, 2])], 'sub must stay at or below 300 Hz')
        self.refused([tone(channels=[2], f1=400)], 'sub must stay at or below 300 Hz')
        self.assertTrue(stimulus.validate_program([sweep(channels=[2], f2=300)], CAP))
        self.assertTrue(stimulus.validate_program([tone(channels=[0, 1, 2], f1=60)], CAP))
        self.assertTrue(stimulus.uses_sub(stimulus.validate_program([tone(channels=[2], f1=60)], CAP)))
        self.assertFalse(stimulus.uses_sub(stimulus.validate_program([tone()], CAP)))

    def test_channels(self):
        for bad in ([], [3], [-1], [0, 0], [1, 0], [0.0], [True], (0,), None, '0'):
            with self.subTest(bad=bad):
                self.refused([tone(channels=bad)], 'channels must be')

    def test_overlap_order_and_total_length(self):
        self.refused([sweep(seconds=2), tone(start_s=1.9)], 'must not overlap')
        self.refused([tone(start_s=2), sweep(start_s=0)], 'time order')
        self.assertTrue(stimulus.validate_program([sweep(seconds=2), tone(start_s=2)], CAP))  # back to back
        self.refused([sweep(seconds=45.1)], 'seconds must be a number')
        self.refused([sweep(seconds=0.05)], 'seconds must be a number')
        self.refused([sweep(seconds=30), tone(start_s=30, seconds=15.1)], 'at most 45 s')
        self.refused([tone(start_s=44.8, seconds=0.5)], 'at most 45 s')
        self.assertTrue(stimulus.validate_program([sweep(seconds=30), tone(start_s=30, seconds=15)], CAP))

    def test_largest_program_fits_the_worker_frame(self):
        # The worker's public socket takes one JSON frame of at most 4096 bytes.
        from garage_audio import audio_measure
        program = [{'kind': 'sweep', 'start_s': 11.123456 * i, 'f1': 19.123456, 'f2': 21999.123456,
                    'seconds': 10.123456, 'level_dbfs': -59.123456, 'channels': [0, 1]} for i in range(4)]
        self.assertTrue(stimulus.validate_program(program, CAP))
        frame = json.dumps({'operation': 'audio.measure.start',
                            'arguments': {'program': program, 'bypass_correction': False}}, separators=(',', ':'))
        self.assertLess(len(frame.encode()) + 1, stimulus.MAX_FRAME_BYTES)
        self.assertEqual(audio_measure.OPERATION_SCHEMAS['audio.measure.start']['properties']['program'],
                         stimulus.PROGRAM_SCHEMA)


class RenderTests(unittest.TestCase):
    def test_length_format_and_chunking(self):
        program = stimulus.validate_program([sweep(seconds=0.5), tone(start_s=0.75, seconds=0.25)], CAP)
        chunks = list(stimulus.render(program, chunk_frames=1000))
        self.assertTrue(all(type(chunk) is bytes for chunk in chunks))
        self.assertEqual(sum(map(len, chunks)), RATE * 4 * stimulus.CHANNELS)
        self.assertEqual({len(chunk) for chunk in chunks}, {1000 * 4 * stimulus.CHANNELS})
        self.assertEqual(b''.join(chunks), b''.join(stimulus.render(program)))  # chunk size changes nothing
        self.assertEqual(len(stimulus.silence(10)), 10 * 4 * stimulus.CHANNELS)
        self.assertFalse(any(stimulus.silence(10)))

    def test_peak_is_at_or_below_the_level(self):
        for level in (-12.0, -18.0, -20.0, -37.3):
            program = stimulus.validate_program([sweep(level_dbfs=level, seconds=0.5),
                                                 tone(start_s=0.5, level_dbfs=level, seconds=0.2)], -12.0)
            left = rendered(program)[0]
            peak, limit = max(abs(v) for v in left), 10 ** (level / 20)
            with self.subTest(level=level):
                self.assertLessEqual(peak, limit)  # never above, even after float32 rounding
                self.assertGreater(peak, limit * 0.999)

    def test_channel_placement_and_gaps_are_exact(self):
        program = stimulus.validate_program([
            sweep(seconds=0.25, f2=200, channels=[2]),
            tone(start_s=0.5, seconds=0.25, channels=[0]),
            tone(start_s=1.0, seconds=0.25, channels=[0, 1], f1=440)], CAP)
        left, right, sub = rendered(program)
        frames = lambda seconds: int(round(seconds * RATE))  # noqa: E731
        self.assertEqual(len(left), frames(1.25))
        self.assertTrue(any(sub[:frames(0.25)]))
        self.assertFalse(any(sub[frames(0.25):]))
        self.assertFalse(any(left[:frames(0.5)]))
        self.assertTrue(any(left[frames(0.5):frames(0.75)]))
        self.assertFalse(any(left[frames(0.75):frames(1.0)]))
        self.assertFalse(any(right[:frames(1.0)]))
        self.assertEqual(list(left[frames(1.0):]), list(right[frames(1.0):]))
        self.assertTrue(any(right[frames(1.0):]))

    def test_segments_start_and_end_at_zero(self):
        for values in (stimulus.log_sweep(20, 20000, 0.5, RATE, -20), stimulus.tone(1000, 0.5, RATE, -20)):
            self.assertEqual(values[0], 0.0)
            self.assertLess(abs(values[-1]), 1e-3)
            self.assertEqual(len(values), RATE // 2)

    def test_fade_constants_match_measure_math_source(self):
        # Holds without numpy: the constants are read from the source text.
        from pathlib import Path
        import re
        source = (Path(__file__).resolve().parents[1] / 'garage_audio/ops_mcp/measure_math.py').read_text()
        self.assertEqual(float(re.search(r'^FADE_IN_S = ([0-9.]+)', source, re.M).group(1)), stimulus.FADE_IN_S)
        self.assertEqual(float(re.search(r'^FADE_OUT_S = ([0-9.]+)', source, re.M).group(1)), stimulus.FADE_OUT_S)
        self.assertIn(f'int({stimulus.TONE_FADE_S} * rate)', source)

    @unittest.skipIf(numpy is None, 'numpy (optional measurement extra) not installed')
    def test_numeric_parity_with_measure_math(self):
        for f1, f2, seconds, level in ((20, 20000, 2.0, -20), (20, 200, 1.0, -30), (10, 22000, 0.1, -12), (500, 600, 0.3, -18)):
            ours = numpy.array(stimulus.log_sweep(f1, f2, seconds, RATE, level))
            theirs = measure_math.log_sweep(f1, f2, seconds, RATE, level)
            with self.subTest(sweep=(f1, f2, seconds)):
                self.assertEqual(ours.shape, theirs.shape)
                self.assertLess(float(numpy.max(numpy.abs(ours - theirs))), 1e-6)
        for freq, seconds, level in ((1000, 0.5, -20), (40, 0.1, -12), (15000, 1.0, -40)):
            ours = numpy.array(stimulus.tone(freq, seconds, RATE, level))
            theirs = measure_math.tone(freq, seconds, RATE, level)
            with self.subTest(tone=(freq, seconds)):
                self.assertEqual(ours.shape, theirs.shape)
                self.assertLess(float(numpy.max(numpy.abs(ours - theirs))), 1e-6)

    @unittest.skipIf(numpy is None, 'numpy (optional measurement extra) not installed')
    def test_rendered_float32_matches_measure_math(self):
        program = stimulus.validate_program([sweep(seconds=1.0, channels=[1]), tone(start_s=1.25, channels=[0])], CAP)
        left, right, _ = rendered(program)
        reference = measure_math.log_sweep(20, 20000, 1.0, RATE, -20)
        self.assertLess(float(numpy.max(numpy.abs(numpy.array(right[:RATE]) - reference))), 1e-6)
        reference = measure_math.tone(1000, 0.5, RATE, -20)
        start = int(1.25 * RATE)
        self.assertLess(float(numpy.max(numpy.abs(numpy.array(left[start:start + RATE // 2]) - reference))), 1e-6)


if __name__ == '__main__':
    unittest.main()
