"""Acoustic history: storage, rotation, metrics, redaction, comparison, drift and the acoustic.* operations.

Synthetic numbers in temporary directories. No sound, no hardware, no network.
"""
import json
import math
import os
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import acoustic_history
from garage_audio.acoustic_history import (
    DEFAULT_FILENAME, DEFAULT_MAX_SNAPSHOTS, DEFAULT_THRESHOLDS, DERIVED_METRICS, OPTIONAL_METRICS,
    AcousticHistoryError, AcousticHistoryStore, SnapshotNotFound)
from garage_audio.agent_harness import OPERATION_SCHEMAS, AgentFailure, Store

FREQS = (50, 100, 1000, 10000)
REFERENCE = (76, 74, 75, 75)  # mean 75, variance 0.5
UNKNOWN = 'f' * 32


def bands(*levels, freqs=FREQS):
    return [{'freq_hz': freq, 'db': level} for freq, level in zip(freqs, levels, strict=True)]


class HistoryCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='garage-acoustic-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / DEFAULT_FILENAME
        self.store = AcousticHistoryStore(self.root)

    def record(self, *levels, label='Room', **options):
        return self.store.record_snapshot(label, bands(*(levels or REFERENCE)), **options)

    def disk(self):
        return json.loads(self.path.read_text(encoding='utf-8'))

    def labels(self):
        return [snapshot['label'] for snapshot in self.disk()['snapshots']]


class PersistenceTests(HistoryCase):
    def test_file_is_private_and_survives_a_reload(self):
        self.store.list_snapshots()
        self.assertFalse(self.path.exists(), 'reading must not create the file')
        first = self.record(label='First', tags=['Main', 'main'], notes='line 1\nline 2', active_scene='Movie',
                            dsp_summary={'filters': 3}, recorded_at='2026-01-05T20:00:00+02:00',
                            pin_as_reference=True)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(os.listdir(self.root), [DEFAULT_FILENAME], 'no temporary file may stay')
        self.assertEqual((first['tags'], first['recorded_at']), (['main'], '2026-01-05T18:00:00Z'))

        reloaded = AcousticHistoryStore(self.root)
        self.assertEqual(reloaded.get_snapshot(first['id']), first)
        self.assertEqual(reloaded.list_snapshots()['reference_id'], first['id'])

    def test_a_loose_mode_is_tightened_by_the_next_write(self):
        self.record()
        self.path.chmod(0o644)
        self.record()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_path_may_name_the_file_and_new_directories(self):
        path = self.root / 'new' / 'custom.json'
        AcousticHistoryStore(path).record_snapshot('Room', bands(*REFERENCE))
        self.assertTrue(path.is_file())

    def test_missing_or_empty_file_is_an_empty_history(self):
        empty = {'reference_id': None, 'total': 0, 'max_snapshots': DEFAULT_MAX_SNAPSHOTS, 'snapshots': []}
        self.assertEqual(self.store.list_snapshots(), empty)
        for content in (b'', b' \n'):
            with self.subTest(content):
                self.path.write_bytes(content)
                self.assertEqual(self.store.list_snapshots(), empty)
                self.record()
                self.assertEqual(self.store.list_snapshots()['total'], 1)

    def test_a_damaged_file_is_refused_and_never_overwritten(self):
        snapshot = self.record(pin_as_reference=True)
        good = self.disk()
        damaged = {
            'truncated': self.path.read_bytes()[:-20], 'not JSON': b'{oops', 'not UTF-8': b'\xff\xfe\x00',
            'list': b'[]', 'null': b'null', 'no keys': b'{}',
            'version': json.dumps({**good, 'version': 2}).encode(),
            'snapshots': json.dumps({**good, 'snapshots': {}}).encode(),
            'dangling reference': json.dumps({**good, 'reference_id': UNKNOWN}).encode(),
            'repeated id': json.dumps({**good, 'snapshots': good['snapshots'] * 2}).encode(),
            'NaN level': json.dumps({**good, 'snapshots': [{**snapshot, 'bands': bands(math.nan, 1, 2, 3)}]}).encode(),
        }
        for name, content in damaged.items():
            with self.subTest(name):
                self.path.write_bytes(content)
                for call in (self.store.list_snapshots, self.store.detect_drift, self.record,
                             lambda: self.store.pin_reference(snapshot['id']),
                             lambda: self.store.delete_snapshot(snapshot['id'])):
                    with self.assertRaises(AcousticHistoryError):
                        call()
                self.assertEqual(self.path.read_bytes(), content)
                self.assertEqual(os.listdir(self.root), [DEFAULT_FILENAME])

    def test_a_symlink_is_not_followed(self):
        outside = self.root / 'outside.json'
        outside.write_bytes(b'')
        self.path.symlink_to(outside)
        with self.assertRaises(OSError):
            self.record()
        self.assertEqual(outside.read_bytes(), b'')

    def test_a_failed_write_keeps_the_old_file(self):
        self.record()
        before = self.path.read_bytes()
        with patch.object(acoustic_history.os, 'replace', side_effect=OSError('disk')):
            with self.assertRaises(OSError):
                self.record()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(os.listdir(self.root), [DEFAULT_FILENAME])

    def test_concurrent_writes_lose_nothing(self):
        errors, start = [], threading.Barrier(6)

        def work(number):
            try:
                start.wait(10)
                for index in range(4):
                    self.record(label=f'{number}-{index}')
                    json.loads(self.path.read_bytes())  # a reader never sees half a file
            except Exception as error:  # reported by the main thread
                errors.append(error)

        threads = [threading.Thread(target=work, args=(number,), daemon=True) for number in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(sorted(self.labels()), [f'{n}-{i}' for n in range(6) for i in range(4)])
        self.assertEqual(AcousticHistoryStore(self.root).list_snapshots()['total'], 24)


class RotationTests(HistoryCase):
    def setUp(self):
        super().setUp()
        self.store = AcousticHistoryStore(self.root, max_snapshots=4)

    def test_oldest_unpinned_is_evicted_first(self):
        for number in range(6):
            self.record(label=str(number))
        self.assertEqual(self.store.list_snapshots()['total'], 4)
        self.assertEqual(self.labels(), ['2', '3', '4', '5'])

    def test_the_pinned_reference_is_never_evicted(self):
        reference = self.record(label='golden')
        self.store.pin_reference(reference['id'])
        for number in range(8):
            self.record(label=str(number))
            self.assertEqual(self.labels()[0], 'golden')
        self.assertEqual(self.labels(), ['golden', '5', '6', '7'])
        self.assertEqual(self.store.list_snapshots()['reference_id'], reference['id'])

    def test_importing_an_old_measurement_keeps_it(self):
        for number in range(4):
            self.record(label=str(number), recorded_at=f'2026-02-0{number + 1}T00:00:00Z')
        self.record(label='imported', recorded_at='2020-01-01T00:00:00Z')
        self.assertEqual(self.labels(), ['1', '2', '3', 'imported'])
        self.assertEqual(self.store.list_snapshots()['snapshots'][-1]['label'], 'imported')

    def test_a_single_place_taken_by_the_reference(self):
        self.store = AcousticHistoryStore(self.root, max_snapshots=1)
        self.record(label='golden', pin_as_reference=True)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(AcousticHistoryError, 'pinned reference'):
            self.record(label='refused')
        self.assertEqual(self.path.read_bytes(), before)
        replacement = self.record(label='new golden', pin_as_reference=True)
        self.assertEqual(self.labels(), ['new golden'])
        self.assertEqual(self.disk()['reference_id'], replacement['id'])

    def test_deleting_the_reference_clears_it(self):
        reference, other = self.record(pin_as_reference=True), self.record(label='Other')
        self.assertEqual(self.store.delete_snapshot(reference['id']),
                         {'deleted': True, 'id': reference['id'], 'reference_id': None})
        self.assertIsNone(self.disk()['reference_id'])
        self.assertEqual(self.labels(), ['Other'])
        self.assertFalse(self.store.get_snapshot(other['id'])['pinned_reference'])
        with self.assertRaises(SnapshotNotFound):
            self.store.get_snapshot(reference['id'])

    def test_deleting_another_snapshot_keeps_the_reference(self):
        reference, other = self.record(pin_as_reference=True), self.record()
        self.assertEqual(self.store.delete_snapshot(other['id'])['reference_id'], reference['id'])

    def test_a_new_pin_replaces_the_old_one(self):
        first, second = self.record(pin_as_reference=True), self.record()
        result = self.store.pin_reference(second['id'])
        self.assertEqual(result['reference_id'], second['id'])
        self.assertTrue(result['snapshot']['pinned_reference'])
        self.assertFalse(self.store.get_snapshot(first['id'])['pinned_reference'])
        third = self.record(pin_as_reference=True)
        self.assertEqual([s['id'] for s in self.disk()['snapshots'] if s['pinned_reference']], [third['id']])

    def test_bad_limits_are_refused(self):
        for value in (0, -1, True, 2.0, None):
            with self.subTest(value), self.assertRaises(AcousticHistoryError):
                AcousticHistoryStore(self.root, max_snapshots=value)


class MetricTests(HistoryCase):
    def test_bands_are_sorted_and_repeats_averaged(self):
        snapshot = self.store.record_snapshot('Room', bands(70, 80, 60, 74, freqs=(1000, 50, 200, 1000)))
        self.assertEqual(snapshot['bands'], bands(80, 60, 72, freqs=(50, 200, 1000)))

    def test_metrics_are_derived(self):
        metrics = self.record(80, 70, 74, 76)['metrics']
        self.assertEqual({name: metrics[name] for name in DERIVED_METRICS}, {
            'avg_spl_db': 75, 'peak_db': 80, 'dip_db': 70, 'spread_db': 10,
            'variance_db2': 13, 'worst_peak_hz': 50, 'worst_dip_hz': 100})
        self.assertEqual([metrics[name] for name in OPTIONAL_METRICS], [None] * 3)

    def test_given_metrics_win_and_null_ones_are_derived(self):
        metrics = self.record(80, 70, 74, 76, metrics={
            'avg_spl_db': 77.5, 'peak_db': 82, 'variance_db2': None, 'headroom_db': 9})['metrics']
        self.assertEqual((metrics['avg_spl_db'], metrics['peak_db'], metrics['headroom_db']), (77.5, 82, 9))
        self.assertEqual((metrics['spread_db'], metrics['variance_db2']), (12, 13))

    def test_bad_bands_are_refused(self):
        good = {'freq_hz': 100, 'db': 70}
        cases = {'empty': [], 'not a list': good, 'extra field': [{**good, 'q': 1}], 'no level': [{'freq_hz': 100}],
                 'too many': [good] * (acoustic_history.MAX_BANDS + 1)}
        for value in (math.nan, math.inf, -math.inf, 1000.1, -1000.1, True, '70', None):
            cases[f'db {value!r}'] = [{**good, 'db': value}]
        for value in (math.nan, math.inf, 0, -20, 1_000_001, True, '100', None):
            cases[f'freq_hz {value!r}'] = [{**good, 'freq_hz': value}]
        for name, value in cases.items():
            with self.subTest(name), self.assertRaises(AcousticHistoryError):
                self.store.record_snapshot('Room', value)
        self.assertFalse(self.path.exists())

    def test_bad_metrics_are_refused(self):
        for metrics in ({'loudness': 1}, {'peak_db': math.nan}, {'headroom_db': math.inf}, {'spread_db': -1},
                        {'variance_db2': -1}, {'worst_peak_hz': 0}, {'peak_db': 60, 'dip_db': 70}, [1]):
            with self.subTest(metrics), self.assertRaises(AcousticHistoryError):
                self.record(metrics=metrics)
        self.assertFalse(self.path.exists())


class RedactionTests(HistoryCase):
    # text: (the part that must disappear, what must stay)
    TEXTS = {
        'Bearer hunterbearer99': ('hunterbearer99', 'Bearer'),
        'sk-hunter0': ('sk-hunter0', ''),
        'sk-hunterlong0123456789abcdef': ('hunterlong', ''),
        'api_key=hunterapi': ('hunterapi', 'api_key='),
        'token=huntertoken': ('huntertoken', 'token='),
        'password=hunterpw': ('hunterpw', 'password='),
        'https://user:hunterurl@host/x': ('hunterurl', '@host/x'),
    }

    def test_every_text_field_is_redacted_before_it_is_stored(self):
        for text, (secret, kept) in self.TEXTS.items():
            with self.subTest(text):
                snapshot = self.record(
                    label=f'Room {text}', notes=f'first line\n{text}', active_scene=text, tags=['main', text],
                    source=text, dsp_summary={'note': text, 'nested': [{'deep': text}], text: 1})
                raw = self.path.read_text(encoding='utf-8')
                for place, content in (('returned', json.dumps(snapshot)), ('disk', raw)):
                    self.assertNotIn(secret, content.lower(), place)
                for value in (snapshot['label'], snapshot['notes'], snapshot['active_scene'],
                              snapshot['source'], snapshot['dsp_summary']['note'],
                              snapshot['dsp_summary']['nested'][0]['deep']):
                    self.assertIn('[redacted]', value)
                    self.assertIn(kept, value)
                self.assertIn('[redacted]', snapshot['tags'][1])
                self.assertEqual(self.store.get_snapshot(snapshot['id']), snapshot)

    def test_secret_keys_of_the_dsp_summary(self):
        summary = self.record(dsp_summary={'access_token': 'hunter2', 'password': {'a': 'hunter2'},
                                           'filters': 3, 'limiter': True})['dsp_summary']
        self.assertEqual(summary, {'access_token': '[redacted]', 'password': '[redacted]',
                                   'filters': 3, 'limiter': True})
        self.assertNotIn('hunter2', self.path.read_text(encoding='utf-8'))

    def test_ordinary_text_is_unchanged(self):
        notes = 'Mic at the sofa, 1.1 m high. Sub gain -3 dB.'
        self.assertEqual(self.record(notes=notes)['notes'], notes)


class CompareTests(HistoryCase):
    def compare(self, before, after):
        return self.store.compare_snapshots(before['id'], after['id'])

    def test_exact_grid(self):
        before = self.record(80, 70, 74, 76, metrics={
            'channel_imbalance_db': 1.5, 'sub_level_db': 80, 'headroom_db': 10})
        after = self.record(77, 74, 74, 75, metrics={
            'channel_imbalance_db': 0.5, 'sub_level_db': 79, 'headroom_db': 12})
        result = self.compare(before, after)
        self.assertEqual((result['before_id'], result['after_id']), (before['id'], after['id']))
        self.assertEqual(result['bands'][0], {'freq_hz': 50, 'before_db': 80, 'after_db': 77, 'delta_db': -3})
        self.assertEqual([band['delta_db'] for band in result['bands']], [-3, 4, 0, -1])
        self.assertAlmostEqual(result['rms_delta_db'], math.sqrt(26 / 4), places=6)
        self.assertEqual((result['mean_delta_db'], result['max_shift_hz'], result['max_shift_db'],
                          result['max_abs_shift_db']), (0, 100, 4, 4))
        self.assertEqual((result['variance_before'], result['variance_after']), (13, 1.5))
        self.assertAlmostEqual(result['smoothness_improvement_pct'], 11.5 / 13 * 100, places=6)
        self.assertEqual((result['channel_imbalance_delta_db'], result['sub_level_delta_db'],
                          result['headroom_delta_db']), (-1, -1, 2))
        self.assertEqual(result['verdict'], 'improved')
        for text in ('Overall improved.', '+4.0 dB at 100 Hz', '13.00 to 1.50', 'Headroom changed by +2.0 dB.'):
            self.assertIn(text, result['summary'])

        reverse = self.compare(after, before)
        self.assertEqual((reverse['max_shift_db'], reverse['verdict']), (-4, 'regressed'))
        self.assertLess(reverse['smoothness_improvement_pct'], 0)

    def test_identical_responses_are_neutral(self):
        result = self.compare(self.record(), self.record())
        self.assertEqual((result['verdict'], result['rms_delta_db'], result['smoothness_improvement_pct']),
                         ('neutral', 0, 0))
        self.assertIsNone(result['headroom_delta_db'])
        self.assertIn('No band changed level.', result['summary'])

    def test_verdict_weights(self):
        def verdict(imbalance, headroom, levels=REFERENCE):
            before = self.record(metrics={'channel_imbalance_db': -1, 'headroom_db': 10})
            after = self.record(*levels, metrics={'channel_imbalance_db': imbalance, 'headroom_db': headroom})
            return self.compare(before, after)['verdict']
        self.assertEqual(verdict(-1, 11), 'improved')
        self.assertEqual(verdict(-1, 10.9), 'neutral')
        self.assertEqual(verdict(-1.5, 10), 'regressed')
        self.assertEqual(verdict(1, 10), 'neutral', 'the size of the imbalance counts, not its side')
        self.assertEqual(verdict(-1.5, 11), 'neutral', 'one better, one worse')
        self.assertEqual(verdict(-1.5, 10, (75, 75, 75, 75)), 'improved', 'smoothness counts double')

    def test_different_grids_are_interpolated_in_log_frequency(self):
        before = self.store.record_snapshot('Coarse', bands(60, 80, freqs=(100, 10000)))
        after = self.store.record_snapshot('Fine', bands(50, 60, 72, 75, 90, freqs=(20, 100, 1000, 2000, 5000)))
        result = self.compare(before, after)
        self.assertEqual([band['freq_hz'] for band in result['bands']], [100, 1000, 2000, 5000])
        self.assertAlmostEqual(result['bands'][1]['before_db'], 70)
        self.assertAlmostEqual(result['bands'][1]['delta_db'], 2)
        self.assertAlmostEqual(result['bands'][2]['before_db'], 60 + 10 * math.log10(20), places=6)

    def test_ranges_that_touch_or_do_not_overlap(self):
        low = self.store.record_snapshot('Low', bands(70, 71, freqs=(20, 100)))
        touching = self.store.record_snapshot('Mid', bands(72, 73, freqs=(100, 500)))
        high = self.store.record_snapshot('High', bands(72, 73, freqs=(1000, 5000)))
        self.assertEqual([band['delta_db'] for band in self.compare(low, touching)['bands']], [1])
        with self.assertRaisesRegex(AcousticHistoryError, 'share no frequency range'):
            self.compare(low, high)

    def test_flat_before_response(self):
        flat = self.record(75, 75, 75, 75)
        for levels, expected in (((74, 74, 74, 74), 0), ((75.5, 74.5, 75.5, 74.5), -25), ((80, 70, 80, 70), -100)):
            with self.subTest(levels):
                result = self.compare(flat, self.record(*levels))
                self.assertEqual((result['variance_before'], result['smoothness_improvement_pct']), (0, expected))

    def test_unknown_ids(self):
        known = self.record()['id']
        for pair in ((known, UNKNOWN), (UNKNOWN, known)):
            with self.assertRaises(SnapshotNotFound):
                self.store.compare_snapshots(*pair)


class DriftTests(HistoryCase):
    BASE = {'channel_imbalance_db': 0.2, 'sub_level_db': 80, 'headroom_db': 12}

    def drift(self, levels=REFERENCE, thresholds=None, **metrics):
        """Drift of a new measurement from a new pinned reference."""
        self.record(metrics=self.BASE, pin_as_reference=True)
        current = self.record(*levels, metrics={**self.BASE, **metrics})
        return self.store.detect_drift(current['id'], thresholds=thresholds)

    def only_finding(self, result, metric, severity='warning'):
        self.assertEqual(result['status'], 'drift_detected')
        self.assertEqual([(f['metric'], f['severity']) for f in result['findings']], [(metric, severity)])
        self.assertTrue(result['recommended_actions'])
        return result['findings'][0]

    def test_insufficient_data(self):
        def check(result, snapshot_id, reference_id):
            self.assertEqual((result['status'], result['snapshot_id'], result['reference_id']),
                             ('insufficient_data', snapshot_id, reference_id))
            self.assertEqual((result['comparison'], result['findings']), (None, []))
            self.assertIn('acoustic.record', result['recommended_actions'][0])
        check(self.store.detect_drift(), None, None)
        only = self.record()['id']
        check(self.store.detect_drift(), only, only)
        self.record()
        check(self.store.detect_drift(only, only), only, only)

    def test_nominal(self):
        result = self.drift((77, 75, 76, 76), headroom_db=11)
        self.assertEqual((result['status'], result['findings']), ('nominal', []))
        self.assertEqual(result['thresholds'], DEFAULT_THRESHOLDS)
        self.assertEqual(result['comparison']['max_shift_db'], 1)
        self.assertIn('No drift from the pinned reference', result['summary'])

    def test_band_shift(self):
        # Moving one band changes the variance too; the high limit leaves only the shift.
        finding = self.only_finding(self.drift((73, 74, 75, 75), {'smoothness_regression_pct': 1000}),
                                    'max_band_shift_db')
        self.assertEqual((finding['delta'], finding['threshold']), (-3, 3))
        self.assertIn('50 Hz', finding['explanation'])
        self.assertEqual(self.drift((78.9, 74, 75, 75), {'smoothness_regression_pct': 1000})['status'], 'nominal')
        result = self.drift((82, 80, 81, 81))
        self.only_finding(result, 'max_band_shift_db', 'critical')
        self.assertIn('diagnostics_analyze', result['recommended_actions'][0])

    def test_binary_noise_does_not_hide_a_shift_at_the_threshold(self):
        self.assertLess(33.3 - 30.3, 3)
        self.record(30.3, 30.3, 30.3, 30.3, pin_as_reference=True)
        self.record(33.3, 33.3, 33.3, 33.3)
        self.only_finding(self.store.detect_drift(), 'max_band_shift_db')

    def test_sub_level_drop(self):
        result = self.drift(sub_level_db=76.5)
        self.assertEqual(self.only_finding(result, 'sub_level_drop_db')['delta'], -3.5)
        self.assertIn('Check speaker/subwoofer wiring and subwoofer level', result['recommended_actions'])
        self.only_finding(self.drift(sub_level_db=73), 'sub_level_drop_db', 'critical')
        for level in (76.6, 90, None):
            self.assertEqual(self.drift(sub_level_db=level)['status'], 'nominal', level)

    def test_channel_imbalance(self):
        # The change or the imbalance itself, whichever is larger.
        self.assertEqual(self.only_finding(self.drift(channel_imbalance_db=2), 'channel_imbalance_db')['delta'], 2)
        self.assertEqual(self.only_finding(self.drift(channel_imbalance_db=-1.8), 'channel_imbalance_db')['delta'], -2)
        self.only_finding(self.drift(channel_imbalance_db=-4), 'channel_imbalance_db', 'critical')
        self.assertEqual(self.drift(channel_imbalance_db=1.9)['status'], 'nominal')

    def test_channel_imbalance_without_a_reference_value(self):
        self.record(pin_as_reference=True)
        self.record(metrics={'channel_imbalance_db': -2.5})
        finding = self.only_finding(self.store.detect_drift(), 'channel_imbalance_db')
        self.assertEqual(finding['delta'], -2.5)

    def test_headroom_drop(self):
        result = self.drift(headroom_db=9)
        self.assertEqual(self.only_finding(result, 'headroom_drop_db')['delta'], -3)
        self.assertIn('keep the limiter on', result['recommended_actions'][0])
        self.only_finding(self.drift(headroom_db=6), 'headroom_drop_db', 'critical')
        self.assertEqual(self.drift(headroom_db=20)['status'], 'nominal')

    def test_smoothness_regression(self):
        result = self.drift((76.1, 73.8, 75, 75))  # variance about 0.67 instead of 0.5
        finding = self.only_finding(result, 'smoothness_regression_pct')
        self.assertLess(finding['delta'], -25)
        self.assertIn('Start guided_tuning to re-fit cut-only EQ', result['recommended_actions'])
        self.only_finding(self.drift((77, 74, 75, 74)), 'smoothness_regression_pct', 'critical')
        self.assertEqual(self.drift((75, 75, 75, 75))['status'], 'nominal', 'smoother is not drift')

    def test_several_findings_share_actions(self):
        result = self.drift((84, 74, 75, 75), sub_level_db=70, headroom_db=5, channel_imbalance_db=5)
        self.assertEqual({f['metric'] for f in result['findings']}, set(DEFAULT_THRESHOLDS))
        self.assertEqual(len(result['recommended_actions']), len(set(result['recommended_actions'])))
        self.assertIn('5 finding(s)', result['summary'])

    def test_custom_thresholds(self):
        result = self.drift((77, 75, 76, 76), {'max_band_shift_db': 0.75})
        self.assertEqual(self.only_finding(result, 'max_band_shift_db')['threshold'], 0.75)
        self.assertEqual(result['thresholds'], {**DEFAULT_THRESHOLDS, 'max_band_shift_db': 0.75})
        self.assertEqual(self.drift(sub_level_db=70, thresholds={'sub_level_drop_db': 11})['status'], 'nominal')
        for thresholds in ({'unknown': 1}, {'headroom_drop_db': 0}, {'headroom_drop_db': math.nan}, [1]):
            with self.subTest(thresholds), self.assertRaises(AcousticHistoryError):
                self.store.detect_drift(thresholds=thresholds)

    def test_choice_of_reference(self):
        def day(number):
            return self.record(recorded_at=f'2026-01-0{number}T00:00:00Z')['id']
        middle, newest, earliest = day(2), day(3), day(1)  # by time, not by order of recording

        def chosen(**arguments):
            result = self.store.detect_drift(**arguments)
            return result['snapshot_id'], result['reference_id'], result['reference_is_pinned']
        self.assertEqual(chosen(), (newest, earliest, False))
        self.store.pin_reference(middle)
        self.assertEqual(chosen(), (newest, middle, True))
        self.assertEqual(chosen(reference_id=earliest), (newest, earliest, False))
        self.assertEqual(chosen(snapshot_id=earliest), (earliest, middle, True))
        for arguments in ({'snapshot_id': UNKNOWN}, {'reference_id': UNKNOWN}):
            with self.assertRaises(SnapshotNotFound):
                self.store.detect_drift(**arguments)


class HarnessTests(unittest.TestCase):
    """The operations through ``agent_harness.Store.execute``, as the application calls it."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='garage-acoustic-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.harness = Store(self.root)
        self.addCleanup(self.harness.close)

    def run_op(self, operation, **args):
        result = self.harness.execute('acoustic.' + operation, args, None)
        json.dumps(result, allow_nan=False)
        return result

    def refused(self, code, operation, **args):
        with self.assertRaises(AgentFailure) as caught:
            self.run_op(operation, **args)
        self.assertEqual(caught.exception.code, code)

    def test_the_whole_journey(self):
        before = self.run_op('record', label='Accepted', bands=bands(*REFERENCE), tags=['main'],
                             metrics={'sub_level_db': 80}, recorded_at='2026-01-01T00:00:00Z')
        after = self.run_op('record', label='Check', bands=bands(*REFERENCE), tags=['main', 'check'],
                            notes='password=hunter2', source='sweep', topology='2.1', active_scene=None,
                            dsp_summary=None, metrics={'sub_level_db': 74, 'headroom_db': None},
                            recorded_at='2026-01-02T00:00:00Z', pin_as_reference=False)
        self.assertEqual(after['notes'], 'password=[redacted]')

        listed = self.run_op('history')
        self.assertEqual((listed['total'], listed['max_snapshots'], listed['reference_id']), (2, 64, None))
        self.assertEqual([s['id'] for s in listed['snapshots']], [after['id'], before['id']])
        self.assertEqual({s['band_count'] for s in listed['snapshots']}, {4})
        self.assertNotIn('bands', self.run_op('history', include_bands=False)['snapshots'][0])
        self.assertEqual(self.run_op('history', include_bands=True)['snapshots'][0]['bands'], bands(*REFERENCE))
        self.assertEqual([s['id'] for s in self.run_op('history', limit=1)['snapshots']], [after['id']])
        tagged = self.run_op('history', tag='CHECK')
        self.assertEqual(([s['id'] for s in tagged['snapshots']], tagged['total']), ([after['id']], 2))
        self.assertEqual(self.run_op('history', tag='absent')['snapshots'], [])

        self.assertFalse(self.run_op('drift')['reference_is_pinned'])
        pinned = self.run_op('pin_reference', snapshot_id=before['id'])
        self.assertEqual((pinned['reference_id'], pinned['snapshot']['pinned_reference']), (before['id'], True))

        compared = self.run_op('compare', before_id=before['id'], after_id=after['id'])
        self.assertEqual((compared['sub_level_delta_db'], compared['verdict']), (-6, 'neutral'))
        drift = self.run_op('drift')
        self.assertEqual((drift['status'], drift['reference_is_pinned']), ('drift_detected', True))
        self.assertEqual([f['metric'] for f in drift['findings']], ['sub_level_drop_db'])
        self.assertEqual(self.run_op('drift', snapshot_id=after['id'], reference_id=before['id'],
                                     thresholds={'sub_level_drop_db': 7})['status'], 'nominal')

    def test_state_is_kept_under_the_harness_root(self):
        snapshot = self.run_op('record', label='Room', bands=bands(*REFERENCE), pin_as_reference=True)
        path = self.root / 'acoustic-history.json'
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(path.read_bytes())['reference_id'], snapshot['id'])
        other = Store(self.root)
        self.addCleanup(other.close)
        self.assertEqual(other.execute('acoustic.history', {'include_bands': True}, None)['snapshots'],
                         [{**snapshot, 'band_count': 4}])

    def test_failures_have_stable_codes(self):
        known = self.run_op('record', label='Room', bands=bands(*REFERENCE))['id']
        self.refused('not_found', 'pin_reference', snapshot_id=UNKNOWN)
        self.refused('not_found', 'compare', before_id=known, after_id=UNKNOWN)
        self.refused('not_found', 'drift', snapshot_id=UNKNOWN)
        self.refused('not_found', 'drift', reference_id=UNKNOWN)
        self.refused('invalid_request', 'record', label='Room', bands=bands(*REFERENCE), recorded_at='yesterday')
        path = self.root / DEFAULT_FILENAME
        path.write_bytes(b'{oops')
        self.refused('invalid_request', 'history')
        self.refused('invalid_request', 'record', label='Room', bands=bands(*REFERENCE))
        self.assertEqual(path.read_bytes(), b'{oops')
        path.unlink()
        path.symlink_to(self.root / 'elsewhere.json')
        self.refused('storage_invalid', 'history')

    def test_schema_violations_are_refused(self):
        good = {'label': 'Room', 'bands': bands(*REFERENCE)}
        cases = [('record', args) for args in (
            {}, {'label': 'Room'}, {**good, 'label': ''}, {**good, 'label': 'x' * 121}, {**good, 'bands': []},
            {**good, 'bands': [{'freq_hz': 0, 'db': 70}]}, {**good, 'bands': [{'freq_hz': 100, 'db': math.nan}]},
            {**good, 'bands': [{'freq_hz': 100, 'db': 1001}]}, {**good, 'bands': [{'freq_hz': 100}]},
            {**good, 'metrics': {'loudness': 1}}, {**good, 'metrics': {'variance_db2': -1}},
            {**good, 'pin_as_reference': 1}, {**good, 'tags': 'main'}, {**good, 'path': '/tmp/x'})]
        cases += [('history', {'limit': 0}), ('history', {'limit': 65}), ('history', {'include_bands': 'yes'}),
                  ('history', {'tag': ''}), ('compare', {'before_id': UNKNOWN}), ('pin_reference', {}),
                  ('pin_reference', {'snapshot_id': '../x'}), ('drift', {'thresholds': {'unknown': 1}}),
                  ('drift', {'thresholds': {'headroom_drop_db': 0}}), ('drift', {'snapshot_id': None})]
        for operation, args in cases:
            with self.subTest(operation=operation, args=str(args)[:80]), self.assertRaises(ValueError) as caught:
                self.run_op(operation, **args)
            self.assertNotIsInstance(caught.exception, AcousticHistoryError)
        self.assertFalse((self.root / DEFAULT_FILENAME).exists())

    def test_exactly_the_documented_operations(self):
        self.assertEqual({name for name in OPERATION_SCHEMAS if name.startswith('acoustic.')},
                         {f'acoustic.{name}' for name in ('history', 'record', 'compare', 'pin_reference', 'drift')})


if __name__ == '__main__':
    unittest.main()
