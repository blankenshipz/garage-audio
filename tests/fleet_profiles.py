"""Fleet registry, bundle sync planner, rollout log and the fleet.* operations.

Synthetic records in temporary directories. No sound, no hardware, no network.
"""
import copy
import json
import math
import os
import socket
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import audio_config, fleet_profiles as fp, guided_tuning, listening_scenes, private_records
from garage_audio import profile_bundles as pb
from garage_audio.agent_harness import OPERATION_SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

BACKUP = '20260102T030405Z-0a1b2c3d'
DIGEST, OTHER_DIGEST = 'a' * 64, 'b' * 64
CUT = {'freq': 60, 'q': 4, 'gain': -4}
STEREO = {'schema': 2, 'layout': '2.0', 'headroom_db': -6, 'outputs': {'main_left': 1, 'main_right': 2}}
WITH_SUB = {'schema': 2, 'layout': '2.1', 'headroom_db': -6, 'outputs': {'main_left': 1, 'main_right': 2, 'sub_1': 3}}
TWO_SUBS = {**WITH_SUB, 'layout': '2.2', 'outputs': {**WITH_SUB['outputs'], 'sub_2': 4}}
PRIVATE = ('at 192.0.2.44', 'at 2001:db8::77', 'mixer.local', 'mixer.lan', 'box.tail99.ts.net', 'uses /dev/snd/pcmC1',
           'sk-abcdefgh1234', 'Bearer abcdefghijkl', 'password=hunter2', 'ghp_abcdefgh12345678')


def biamp(corner=2500):
    return {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'crossover': {'tweeter_highpass_hz': corner},
            'outputs': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}


def scene(sub=(), trim=None):
    return listening_scenes.create('evening', 'Evening', '', {'mains': [dict(CUT)], 'sub': list(sub)}, trim, 50, 90)


def dsp(configuration):
    return {'id': 'c' * 32, 'name': 'One', 'note': '', 'created': 1, 'revision': 1, 'configuration': configuration}


def room_profile(*channels):
    return {'id': 'b' * 32, 'room_id': 'd' * 32, 'name': 'Seat', 'kind': 'seat', 'notes': '', 'archived': False,
            'fit_positions': [{'position_id': '1' * 32, 'weight': 1}], 'verify_positions': ['2' * 32],
            'channels': list(channels), 'target': {'low_hz': 30, 'high_hz': 200, 'tilt_db': -2}, 'room': None}


def guided(configuration):
    state = guided_tuning.check_dsp_state({'configuration': configuration,
                                           'protection': dict(audio_config.DEFAULT_PROTECTION)})
    taken = guided_tuning._snapshot(state, 'synthetic')
    return {'name': 'night', 'snapshot': None, 'profile': {
        'schema': 1, 'kind': 'guided-tuning-profile', 'name': 'night', 'session_id': 'e' * 32, 'committed_unix': 5.0,
        'snapshot_id': taken['snapshot_id'], 'state': taken['state'], 'baseline': taken, 'target_curve': None,
        'applied_live': False, 'auditioned': True, 'measurement_source': 'synthetic',
        'acoustic_improvement_verified': False}}


def bundle(**sections):
    sections = {name: copy.deepcopy(sections.get(name, [])) for name in pb.SECTIONS}
    return {'format': pb.FORMAT, 'schema_version': pb.SCHEMA_VERSION, 'created_at': '2026-01-01T00:00:00Z',
            'bundle_name': 'Workshop', 'sections': sections, 'digest': audio_config.digest(sections)}


class FleetCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='garage-fleet-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / fp.FILENAME

    def add(self, target_id='main', topology='2.0', **fields):
        return fp.upsert_target(self.root, {'target_id': target_id, 'name': 'Main', 'topology': topology, **fields})

    def tree(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def refused(self, call, *args, **kwargs):
        with self.assertRaises(fp.FleetProfileError) as caught:
            call(*args, **kwargs)
        return str(caught.exception)


class RegistryTests(FleetCase):
    def test_file_is_private_and_survives_a_reload(self):
        self.assertEqual(fp.list_targets(self.root), {'total': 0, 'max_targets': 32, 'targets': []})
        self.assertEqual(self.tree(), {}, 'reading must not create a file')
        stored = fp.upsert_target(self.root, {
            'target_id': 'garage-1', 'name': ' Garage  main ', 'topology': 'biamp', 'tweeter_hpf_floor_hz': 2000,
            'tags': ['Main', 'main', 'floor_1'], 'notes': 'line 1\r\nline 2', 'last_drift_status': 'nominal'},
            clock=lambda: 0)
        self.assertEqual(stored, {
            'target_id': 'garage-1', 'name': 'Garage main', 'topology': 'biamp', 'has_subwoofer': False,
            'tweeter_hpf_floor_hz': 2000.0, 'tags': ['main', 'floor_1'], 'notes': 'line 1\nline 2',
            'current_bundle_digest': None, 'last_drift_status': 'nominal', 'updated_at': '1970-01-01T00:00:00Z'})
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(set(self.tree()), {fp.FILENAME, fp.LOCK_FILENAME})
        self.assertEqual(fp.list_targets(self.root)['targets'], [stored])

    def test_a_missing_state_directory(self):
        self.assertEqual(fp.list_targets(self.root / 'new')['total'], 0)
        self.assertFalse((self.root / 'new').exists())
        fp.upsert_target(self.root / 'new', {'target_id': 'a', 'name': 'A', 'topology': '2.0'})
        self.assertEqual(stat.S_IMODE((self.root / 'new').stat().st_mode), 0o700)

    def test_subwoofer_default_follows_the_topology(self):
        for topology, expected in (('2.0', False), ('2.1', True), ('biamp', False), ('sub_only', True),
                                   ('custom', False)):
            with self.subTest(topology):
                self.assertIs(self.add('x-' + topology.replace('.', ''), topology)['has_subwoofer'], expected)
        self.assertTrue(self.add('mine', 'biamp', has_subwoofer=True)['has_subwoofer'])
        self.assertTrue(fp.upsert_target(self.root, {'target_id': 'mine', 'name': 'Two'})['has_subwoofer'])
        self.assertFalse(fp.upsert_target(self.root, {'target_id': 'mine', 'topology': '2.0'})['has_subwoofer'])

    def test_an_update_keeps_what_it_does_not_name(self):
        first = self.add(topology='biamp', tweeter_hpf_floor_hz=2000, current_bundle_digest=DIGEST,
                         last_drift_status='drift_detected', tags=['x'], notes='n')
        changed = fp.upsert_target(self.root, {'target_id': 'main', 'name': 'New'})
        self.assertEqual({**changed, 'updated_at': 0}, {**first, 'name': 'New', 'updated_at': 0})
        cleared = fp.upsert_target(self.root, {'target_id': 'main', 'current_bundle_digest': None,
                                               'last_drift_status': None, 'tweeter_hpf_floor_hz': None})
        self.assertEqual([cleared[k] for k in ('current_bundle_digest', 'last_drift_status', 'tweeter_hpf_floor_hz')],
                         [None] * 3)
        self.assertEqual(fp.upsert_target(self.root, {'target_id': 'main', 'current_bundle_digest': OTHER_DIGEST})
                         ['current_bundle_digest'], OTHER_DIGEST)

    def test_at_most_32_targets(self):
        for number in range(32):
            self.add(f't{number}')
        self.assertIn('32', self.refused(self.add, 'one-more'))
        self.add('t0', name='Still editable')
        self.assertEqual(fp.delete_target(self.root, 't1'), {'deleted': True, 'target_id': 't1'})
        self.add('one-more')
        self.assertEqual(fp.list_targets(self.root)['total'], 32)

    def test_tag_filter_and_unknown_targets(self):
        self.add('a', tags=['Upstairs'])
        self.add('b')
        listed = fp.list_targets(self.root, 'UPSTAIRS')
        self.assertEqual(([t['target_id'] for t in listed['targets']], listed['total']), (['a'], 2))
        with self.assertRaises(fp.TargetNotFound):
            fp.delete_target(self.root, 'c')

    def test_bad_fields_are_refused(self):
        good = {'target_id': 'a', 'name': 'A', 'topology': '2.0'}
        for change in ({'color': 'red'}, {'updated_at': '2026-01-01T00:00:00Z'}, {'target_id': 'Upper'},
                       {'target_id': '-a'}, {'target_id': 'a\n'}, {'target_id': 'a' * 65}, {'target_id': None},
                       {'name': ' '}, {'name': 'x' * 121}, {'topology': '5.1'}, {'topology': []}, {'has_subwoofer': 1},
                       {'has_subwoofer': None}, {'tweeter_hpf_floor_hz': 799.9}, {'tweeter_hpf_floor_hz': math.nan},
                       {'tweeter_hpf_floor_hz': math.inf}, {'tweeter_hpf_floor_hz': True}, {'tags': 'main'},
                       {'tags': ['x'] * 17}, {'tags': ['x' * 41]}, {'notes': 'x' * 2001}, {'notes': None},
                       {'current_bundle_digest': 'A' * 64}, {'last_drift_status': 'fine'}):
            with self.subTest(str(change)[:60]):
                self.refused(fp.upsert_target, self.root, {**good, **change})
        for target in ({'target_id': 'a', 'name': 'A'}, {'target_id': 'a', 'topology': '2.0'}, [], None):
            self.refused(fp.upsert_target, self.root, target)
        self.assertFalse(self.path.exists())

    def test_private_values_are_refused_and_not_repeated(self):
        self.add()
        before = self.path.read_bytes()
        for value in PRIVATE:
            for field in ({'name': value}, {'notes': 'see ' + value}, {'tags': [value]}):
                with self.subTest(value=value, field=next(iter(field))):
                    self.assertNotIn(value.split()[-1], self.refused(self.add, **field))
            with self.subTest(value=value, field='audit'):
                message = self.refused(fp.record_sync_event, self.root, 'main', DIGEST, None, 'failed', notes=value)
                self.assertNotIn(value.split()[-1], message)
                self.refused(fp.record_sync_event, self.root, 'main', DIGEST, None, 'failed', bundle_name=value)
        self.refused(self.add, 'sk-abcdefgh1234')
        self.refused(self.add, notes='192.0.\u200b2.44')  # an invisible character does not hide it
        self.assertEqual(self.path.read_bytes(), before)
        self.add(notes='Set at 12:30, L/R 1/2, version 1.2.3')  # ordinary text


class StorageTests(FleetCase):
    def test_a_damaged_file_is_refused_and_never_overwritten(self):
        self.add(notes='fine')
        good = json.loads(self.path.read_bytes())
        address = copy.deepcopy(good)
        address['targets'][0]['notes'] = '192.0.2.44'
        extra = copy.deepcopy(good)
        extra['targets'][0]['x'] = 1
        for value in ('{oops', '[]', '', {**good, 'version': 2}, {**good, 'targets': good['targets'] * 2}, address,
                      extra, {**good, 'events': [{}]}):
            content = (value if isinstance(value, str) else json.dumps(value)).encode()
            with self.subTest(content[:40]):
                self.path.write_bytes(content)
                self.refused(fp.list_targets, self.root)
                self.refused(self.add)
                self.assertEqual(self.path.read_bytes(), content)

    def test_links_and_open_modes_are_refused(self):
        outside = self.root / 'outside.json'
        outside.write_bytes(b'{}')
        outside.chmod(0o600)
        for name in (fp.FILENAME, fp.LOCK_FILENAME):
            (self.root / name).unlink(missing_ok=True)
            (self.root / name).symlink_to(outside)
            with self.subTest(name), self.assertRaises(OSError):
                self.add()
            (self.root / name).unlink()
        self.assertEqual(outside.read_bytes(), b'{}')
        self.add()
        self.path.chmod(0o644)
        with self.assertRaises(OSError):
            fp.list_targets(self.root)
        self.path.chmod(0o600)
        self.root.chmod(0o755)
        with self.assertRaises(OSError):
            self.add()

    def test_a_failed_write_keeps_the_old_file(self):
        self.add()
        before = self.tree()
        with patch.object(private_records.os, 'replace', side_effect=OSError('disk')), self.assertRaises(OSError):
            self.add(name='New')
        self.assertEqual(self.tree(), before)

    def test_a_file_replaced_while_it_is_read(self):
        """The opened file then has no name left, which must not look like unsafe storage."""
        self.add()
        check, replaced = private_records.check, []

        def replace_first(info, directory=False):
            if not directory and not replaced:
                replaced.append(True)
                copy_of_it = self.root / 'copy'
                copy_of_it.write_bytes(self.path.read_bytes())
                copy_of_it.chmod(0o600)
                os.replace(copy_of_it, self.path)
                info = os.stat_result((*info[:3], 0, *info[4:]))  # as fstat reports it now
            return check(info, directory)

        with patch.object(private_records, 'check', replace_first):
            self.assertEqual(fp.list_targets(self.root)['total'], 1)
        self.assertEqual(replaced, [True])

    def test_concurrent_writes_lose_nothing(self):
        errors = []

        def work(number):
            try:
                for index in range(4):
                    self.add(f't{number}-{index}')
                    fp.list_targets(self.root)
            except Exception as error:  # reported by the main thread
                errors.append(error)

        threads = [threading.Thread(target=work, args=(number,), daemon=True) for number in range(6)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(fp.list_targets(self.root)['total'], 24)


class PlannerTests(FleetCase):
    def plan(self, document, target_ids=None):
        before = self.tree()
        with patch.object(socket, 'socket', side_effect=AssertionError('a plan opens no socket')):
            result = fp.plan_bundle_sync(self.root, document, target_ids)
        json.dumps(result, allow_nan=False)
        self.assertEqual(self.tree(), before, 'a plan writes nothing')
        return result

    def verdict(self, document, topology='2.0', **fields):
        self.add('only', topology, **fields)
        item = self.plan(document, ['only'])['targets'][0]
        fp.delete_target(self.root, 'only')
        return item['status'], [reason['code'] for reason in item['reasons']]

    def test_the_result(self):
        self.add('a')
        self.add('b', 'biamp')
        document = bundle(listening_scenes=[scene()], dsp_snapshots=[dsp(STEREO)])
        result = self.plan(document)
        self.assertEqual(set(result), {'ok', 'bundle_name', 'digest', 'bundle_validation', 'targets', 'summary'})
        self.assertEqual((result['ok'], result['bundle_name'], result['digest']), (True, 'Workshop', document['digest']))
        self.assertEqual(result['summary'], {'compatible': 1, 'needs_review': 1, 'incompatible': 0, 'total': 2})
        first, second = result['targets']
        self.assertEqual({key: first[key] for key in first if key != 'risk_notes'}, {
            'target_id': 'a', 'name': 'Main', 'topology': '2.0', 'status': 'compatible', 'reasons': [],
            'sections': {'listening_scenes': 1, 'dsp_snapshots': 1, 'room_profiles': 0, 'guided_tuning_profiles': 0},
            'backup_recommended': True})
        self.assertEqual((second['status'], second['backup_recommended']), ('needs_review', True))
        reason, = second['reasons']
        self.assertEqual(reason['code'], 'non_biamp_layout_for_biamp_target')
        self.assertIn('layout 2.0.', reason['message'])
        self.assertIn('can feed tweeters without a high-pass', reason['message'])
        self.assertFalse(any('tweeters' in note for item in result['targets'] for note in item['risk_notes']))

    def test_selection(self):
        for name in 'abc': self.add(name)
        self.assertEqual([t['target_id'] for t in self.plan(bundle(), ['c', 'a', 'c'])['targets']], ['c', 'a'])
        with self.assertRaises(fp.TargetNotFound):
            self.plan(bundle(), ['a', 'unknown'])
        for bad in ([], 'a', ['A'], [None]):
            self.refused(self.plan, bundle(), bad)

    def test_an_empty_registry(self):
        self.assertEqual(self.plan(bundle())['summary']['total'], 0)
        self.assertEqual(self.tree(), {})

    def test_biamp_content_needs_a_biamp_target(self):
        for document in (bundle(dsp_snapshots=[dsp(biamp())]), bundle(guided_tuning_profiles=[guided(biamp())])):
            for topology in ('2.0', 'custom'):
                self.assertEqual(self.verdict(document, topology), ('incompatible', ['biamp_topology_mismatch']))
            self.assertEqual(self.verdict(document, 'biamp'), ('compatible', []))

    def test_a_non_biamp_layout_needs_review_on_a_biamp_target(self):
        code = 'non_biamp_layout_for_biamp_target'
        stereo = dict(audio_config.DEFAULT)
        for layout, spec in (('2.0', STEREO), ('2.1', WITH_SUB), ('2.2', TWO_SUBS), ('2.0', {**stereo, 'layout': 'stereo'}),
                             ('2.1', {**stereo, 'layout': 'powered-sub-2.1', 'sub': 5})):
            with self.subTest(spec['layout']):
                document = bundle(dsp_snapshots=[dsp(spec)])
                self.assertEqual(self.verdict(document, 'biamp', has_subwoofer=True), ('needs_review', [code]))
                self.add('b', 'biamp')
                self.assertIn(f'layout {layout}.', self.plan(document, ['b'])['targets'][0]['reasons'][0]['message'])
        self.assertEqual(self.verdict(bundle(guided_tuning_profiles=[guided(audio_config.DEFAULT)]), 'biamp'),
                         ('needs_review', [code]))
        self.assertEqual(self.verdict(bundle(dsp_snapshots=[dsp(WITH_SUB)]), 'biamp'),
                         ('needs_review', [code, 'sub_content_without_subwoofer']))
        # A bi-amp configuration beside it does not hide it, and a blocking reason still decides.
        mixed = bundle(dsp_snapshots=[dsp(biamp(1500)), {**dsp(STEREO), 'id': 'd' * 32, 'name': 'Two'}])
        self.assertEqual(self.verdict(mixed, 'biamp'), ('needs_review', [code]))
        self.assertEqual(self.verdict(mixed, 'biamp', tweeter_hpf_floor_hz=2000),
                         ('incompatible', ['tweeter_highpass_below_floor', code]))
        # Records without a layout do not trigger it.
        self.assertEqual(self.verdict(bundle(listening_scenes=[scene()]), 'biamp'), ('compatible', []))

    def test_tweeter_floor(self):
        document = bundle(dsp_snapshots=[dsp(biamp(1500))])
        self.assertEqual(self.verdict(document, 'biamp', tweeter_hpf_floor_hz=1501),
                         ('incompatible', ['tweeter_highpass_below_floor']))
        self.assertEqual(self.verdict(document, 'biamp', tweeter_hpf_floor_hz=1500), ('compatible', []))
        self.assertEqual(self.verdict(bundle(dsp_snapshots=[dsp(biamp(800))]), 'biamp'), ('compatible', []))

    def test_the_lowest_corner_decides(self):
        low = {**dsp(biamp(900)), 'id': 'd' * 32, 'name': 'Two'}
        self.assertEqual(self.verdict(bundle(dsp_snapshots=[dsp(biamp(3000)), low]), 'biamp',
                                      tweeter_hpf_floor_hz=1000)[0], 'incompatible')

    def test_subwoofer_content(self):
        legacy = {**audio_config.DEFAULT, 'layout': 'powered-sub-2.1', 'sub': 5}
        shelf = {'type': 'Lowshelf', 'freq': 60, 'q': .7, 'gain': -4}
        for document in (bundle(room_profiles=[room_profile('left', 'right', 'sub')]),
                         bundle(listening_scenes=[scene(trim=-3)]), bundle(listening_scenes=[scene(trim=0)]),
                         bundle(listening_scenes=[scene(sub=[shelf])]),
                         *(bundle(dsp_snapshots=[dsp(spec)]) for spec in (WITH_SUB, TWO_SUBS, legacy))):
            with self.subTest(str(document['sections'])[:60]):
                self.assertEqual(self.verdict(document), ('needs_review', ['sub_content_without_subwoofer']))
                self.assertEqual(self.verdict(document, '2.1'), ('compatible', []))

    def test_what_is_not_subwoofer_content(self):
        # The protection record of a guided profile always has a sub high-pass, also for plain stereo.
        for document in (bundle(room_profiles=[room_profile('left', 'right')]), bundle(listening_scenes=[scene()]),
                         bundle(dsp_snapshots=[dsp(dict(audio_config.DEFAULT))]),
                         bundle(guided_tuning_profiles=[guided(audio_config.DEFAULT)])):
            self.assertEqual(self.verdict(document), ('compatible', []))

    def test_drift_and_already_synced(self):
        document = bundle(listening_scenes=[scene()])
        self.assertEqual(self.verdict(document, last_drift_status='drift_detected'),
                         ('needs_review', ['target_drift_detected']))
        self.assertEqual(self.verdict(document, last_drift_status='nominal'), ('compatible', []))
        self.assertEqual(self.verdict(document, current_bundle_digest=document['digest']),
                         ('needs_review', ['already_synced']))
        self.add(current_bundle_digest=document['digest'])
        self.assertFalse(self.plan(document)['targets'][0]['backup_recommended'])

    def test_incompatible_wins_and_every_reason_is_listed(self):
        document = bundle(dsp_snapshots=[dsp(biamp(900))], listening_scenes=[scene(trim=-3)])
        self.assertEqual(self.verdict(document, tweeter_hpf_floor_hz=1000, last_drift_status='drift_detected'),
                         ('incompatible', ['biamp_topology_mismatch', 'tweeter_highpass_below_floor',
                                           'sub_content_without_subwoofer', 'target_drift_detected']))

    def test_unsafe_bundles_are_refused(self):
        self.add()
        tampered = bundle(listening_scenes=[scene()])
        tampered['sections']['listening_scenes'][0]['name'] = 'Changed'
        boost = scene()
        boost['filters']['mains'][0]['gain'] = 3
        for code, document in (('digest_mismatch', tampered), ('eq_boost', bundle(listening_scenes=[boost])),
                               ('tweeter_highpass_low', bundle(dsp_snapshots=[dsp(biamp(799))])),
                               ('duration_out_of_range', bundle(listening_scenes=[{**scene(), 'duration_minutes': 241}])),
                               ('host_specific', bundle(dsp_snapshots=[{**dsp(STEREO), 'note': '192.0.2.44'}])),
                               ('unknown_format', {}), ('unknown_format', [])):
            with self.subTest(code):
                result = self.plan(document)
                self.assertEqual(set(result), {'ok', 'bundle_validation', 'targets', 'summary'})
                self.assertIn(code, [error['code'] for error in result['bundle_validation']['errors']])
                self.assertEqual((result['ok'], result['targets'], result['summary']['total']), (False, [], 0))

    def test_a_path_is_not_opened(self):
        file = self.root / 'bundle.json'
        file.write_text(json.dumps(bundle()))
        self.assertTrue(pb.validate_bundle(str(file))['ok'])
        self.assertFalse(self.plan(str(file))['ok'])


class HistoryTests(FleetCase):
    def record(self, status='applied', digest=DIGEST, target='main', backup=BACKUP, **options):
        return fp.record_sync_event(self.root, target, digest, backup, status, **options)

    def current(self):
        return fp.list_targets(self.root)['targets'][0]['current_bundle_digest']

    def test_an_event(self):
        self.add()
        result = self.record(mode='replace', bundle_name='Workshop', notes='Checked by ear', clock=lambda: 60)
        event = result['event']
        self.assertRegex(event['event_id'], '^[a-f0-9]{32}$')
        self.assertEqual({k: v for k, v in event.items() if k != 'event_id'}, {
            'recorded_at': '1970-01-01T00:01:00Z', 'target_id': 'main', 'bundle_digest': DIGEST,
            'bundle_name': 'Workshop', 'backup_id': BACKUP, 'mode': 'replace', 'status': 'applied',
            'notes': 'Checked by ear'})
        self.assertEqual((result['target']['current_bundle_digest'], result['target']['updated_at']),
                         (DIGEST, '1970-01-01T00:01:00Z'))
        self.assertEqual(fp.list_sync_history(self.root), {'total': 1, 'max_events': 128, 'events': [event]})

    def test_only_an_applied_bundle_becomes_current(self):
        self.add()
        for status in ('failed', 'skipped', 'rolled_back'):
            self.record(status, backup=None)
            self.assertIsNone(self.current())
        self.record()
        self.assertEqual(self.current(), DIGEST)
        self.record('failed', OTHER_DIGEST)
        self.record('rolled_back', OTHER_DIGEST)
        self.assertEqual(self.current(), DIGEST)
        self.record('rolled_back')
        self.assertIsNone(self.current(), 'the target no longer has this bundle')

    def test_rotation(self):
        self.add()
        for number in range(5):
            self.record(notes=str(number), max_events=3)
        self.assertEqual([e['notes'] for e in fp.list_sync_history(self.root)['events']], ['4', '3', '2'])
        for number in range(130):
            self.record(notes=f'n{number}')
        self.assertEqual(fp.list_sync_history(self.root)['total'], 128)
        self.assertEqual(len(fp.list_sync_history(self.root)['events']), 50)
        self.assertEqual([e['notes'] for e in fp.list_sync_history(self.root, limit=2)['events']], ['n129', 'n128'])
        for bad in (0, 1025, True, 1.5):
            self.refused(fp.FleetStore, self.root, max_events=bad)

    def test_filter_and_deleted_targets(self):
        self.add('main')
        self.add('other')
        self.record()
        self.record(target='other')
        fp.delete_target(self.root, 'main')
        self.assertEqual([e['target_id'] for e in fp.list_sync_history(self.root, 'main')['events']], ['main'])
        with self.assertRaises(fp.TargetNotFound):
            self.record()

    def test_bad_arguments(self):
        self.add()
        before = self.path.read_bytes()
        for options in ({'status': 'done'}, {'mode': 'force'}, {'digest': 'x'}, {'backup': '../x'}, {'backup': 1},
                        {'bundle_name': ''}, {'target': '../x'}):
            with self.subTest(options):
                self.refused(self.record, **options)
        for limit in (0, True, 'x', 5000):
            self.refused(fp.list_sync_history, self.root, limit=limit)
        self.assertEqual(self.path.read_bytes(), before)


class HarnessTests(FleetCase):
    """The operations through ``agent_harness.Store.execute``, as the application calls it."""

    def setUp(self):
        super().setUp()
        self.harness = Store(self.root)
        self.addCleanup(self.harness.close)

    def run_op(self, operation, **args):
        result = self.harness.execute('fleet.' + operation, args, None)
        json.dumps(result, allow_nan=False)
        return result

    def failure(self, code, operation, **args):
        with self.assertRaises(AgentFailure) as caught:
            self.run_op(operation, **args)
        self.assertEqual(caught.exception.code, code)

    def test_the_whole_journey(self):
        target = {'target_id': 'garage', 'name': 'Garage', 'topology': '2.1', 'tags': ['main'],
                  'tweeter_hpf_floor_hz': None, 'last_drift_status': None, 'current_bundle_digest': None}
        self.assertTrue(self.run_op('upsert_target', target=target)['has_subwoofer'])
        self.assertEqual(self.run_op('targets', tag='main')['total'], 1)
        document = bundle(listening_scenes=[scene(trim=-3)])
        plan = self.run_op('plan_sync', bundle=document, target_ids=['garage'])
        self.assertEqual(plan['targets'][0]['status'], 'compatible')
        self.run_op('record_sync', target_id='garage', bundle_digest=plan['digest'], backup_id=BACKUP,
                    status='applied', mode='merge', bundle_name=plan['bundle_name'], notes='ok')
        self.assertEqual(self.run_op('plan_sync', bundle=document)['targets'][0]['reasons'][0]['code'],
                         'already_synced')
        self.assertEqual(self.run_op('history', target_id='garage', limit=128)['total'], 1)
        self.run_op('record_sync', target_id='garage', bundle_digest=DIGEST, backup_id=None, status='failed')
        self.assertFalse(self.run_op('plan_sync', bundle={})['ok'])
        self.assertTrue(self.run_op('delete_target', target_id='garage')['deleted'])
        self.assertEqual(self.run_op('history')['total'], 2)

    def test_failures_have_stable_codes(self):
        self.failure('not_found', 'delete_target', target_id='absent')
        self.failure('not_found', 'plan_sync', bundle=bundle(), target_ids=['absent'])
        self.failure('not_found', 'record_sync', target_id='absent', bundle_digest=DIGEST, backup_id=None,
                     status='failed')
        self.failure('invalid_request', 'upsert_target', target={'target_id': 'a'})
        self.failure('invalid_request', 'upsert_target',
                     target={'target_id': 'a', 'name': 'mixer.local', 'topology': '2.0'})
        self.path.write_bytes(b'{oops')
        self.path.chmod(0o600)
        self.failure('invalid_request', 'targets')
        self.path.unlink()
        self.path.symlink_to(self.root / 'elsewhere.json')
        self.failure('storage_invalid', 'targets')

    def test_schema_violations_are_refused(self):
        target = {'target_id': 'a', 'name': 'A', 'topology': '2.0'}
        event = {'target_id': 'a', 'bundle_digest': DIGEST, 'backup_id': None, 'status': 'applied'}
        cases = [('targets', {'tag': ''}), ('targets', {'path': '/tmp/x'}), ('upsert_target', {}),
                 ('upsert_target', target), ('upsert_target', {'target': target, 'extra': 1}),
                 ('upsert_target', {'target': {**target, 'extra': 1}}),
                 ('upsert_target', {'target': {**target, 'topology': '2.2'}}),
                 ('upsert_target', {'target': {**target, 'tweeter_hpf_floor_hz': 799}}),
                 ('delete_target', {'target_id': '../x'}), ('plan_sync', {}), ('plan_sync', {'bundle': '/tmp/x'}),
                 ('plan_sync', {'bundle': {}, 'target_ids': []}), ('plan_sync', {'bundle': {}, 'apply': True}),
                 ('history', {'limit': 0}), ('history', {'limit': 129}), ('record_sync', {**event, 'extra': 1}),
                 ('record_sync', {**event, 'status': 'done'}), ('record_sync', {**event, 'mode': 'force'}),
                 ('record_sync', {k: v for k, v in event.items() if k != 'backup_id'})]
        for operation, args in cases:
            with self.subTest(operation=operation, args=str(args)[:80]), self.assertRaises(ValueError) as caught:
                self.run_op(operation, **args)
            self.assertNotIsInstance(caught.exception, fp.FleetProfileError)
        self.assertFalse(self.path.exists())

    def test_exactly_the_documented_operations(self):
        fleet = {name: schema for name, schema in OPERATION_SCHEMAS.items() if name.startswith('fleet.')}
        self.assertEqual(set(fleet), {f'fleet.{name}' for name in (
            'targets', 'upsert_target', 'delete_target', 'plan_sync', 'history', 'record_sync')})
        for schema in fleet.values():
            check_schema(schema)
        self.assertEqual(OPERATION_SCHEMAS['acoustic.history']['properties']['limit']['maximum'], 64)


if __name__ == '__main__':
    unittest.main()
