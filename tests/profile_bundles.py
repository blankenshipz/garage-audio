"""Profile bundles: export, validation, dry run, import, backup, rollback and the bundle command.

Standard library only, on temporary directories. No device, sound or network.
"""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from garage_audio import audio_config, cli, dsp_snapshots, guided_tuning as gt, listening_scenes as ls
from garage_audio import profile_bundles as pb

ROOT = Path(__file__).resolve().parents[1]
BIAMP = {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'crossover': {'tweeter_highpass_hz': 2500},
         'outputs': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}
CUT = {'freq': 60, 'q': 4, 'gain': -4}
ROOM, PROFILE, OTHER = 'a' * 32, 'b' * 32, 'c' * 32
FIT, VERIFY = '1' * 32, '2' * 32


def scene(identifier='evening', **changes):
    return {**ls.create(identifier, 'Evening', 'Soft', {'mains': [dict(CUT)], 'sub': []}, -3, 50, 90), **changes}


def room(**changes):
    place = {'x': .5, 'y': .5, 'mic_height_m': 1.1, 'orientation': '0'}
    return {'id': ROOM, 'name': 'Workshop', 'version': 3, 'created_at': 1.0, 'updated_at': 2.0, 'archived': False,
            'notes': '', 'annotations': [{'id': FIT, 'kind': 'fit', 'label': 'Seat', **place},
                                         {'id': VERIFY, 'kind': 'verify', 'label': 'Bench', **place}],
            'annotations_confirmed': True, 'photo_id': None, 'photos': [], **changes}


def profile(identifier=PROFILE, **changes):
    return {'id': identifier, 'name': 'Seat', 'version': 4, 'created_at': 1.0, 'updated_at': 2.0, 'archived': False,
            'room_id': ROOM, 'kind': 'seat', 'fit_positions': [{'position_id': FIT, 'weight': 1}],
            'verify_positions': [VERIFY], 'target': {'low_hz': 30, 'high_hz': 200, 'tilt_db': -2}, 'notes': '',
            'channels': ['left', 'right'], 'bindings': [], 'room_snapshot_hash': 'd' * 64, 'binding_room_hash': None,
            'provenance': {'kind': 'planning-only', 'reason': 'new-profile'}, **changes}


def guided(name='night', gain=-4):
    protection = dict(audio_config.DEFAULT_PROTECTION)
    before = gt._snapshot(gt.check_dsp_state({'configuration': audio_config.DEFAULT, 'protection': protection}), 'x')
    spec = {**audio_config.DEFAULT, 'correction': {'left': [{**CUT, 'gain': gain}], 'right': [], 'sub': []}}
    after = gt._snapshot(gt.check_dsp_state({'configuration': spec, 'protection': protection}), 'proposal')
    shared = {'schema': 1, 'name': name, 'session_id': 'e' * 32}
    return ({**shared, 'kind': 'guided-tuning-profile', 'committed_unix': 5.0, 'snapshot_id': after['snapshot_id'],
             'state': after['state'], 'baseline': before, 'target_curve': None, 'applied_live': True,
             'auditioned': True, 'measurement_source': 'synthetic', 'acoustic_improvement_verified': False},
            {**shared, 'kind': 'guided-tuning-snapshot', **after})


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.source, self.target = self.base / 'source', self.base / 'target'
        for path in (self.source, self.target): path.mkdir(mode=0o700)

    def put(self, root, path, value):
        file = root / path
        for parent in reversed(file.relative_to(root).parents):
            (root / parent).mkdir(mode=0o700, exist_ok=True)
        file.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
        file.chmod(0o600)
        return file

    def fill(self, root, scene_name='Evening', gain=-4):
        ls.SceneStore(root / 'listening-scenes.json').save(scene(name=scene_name))
        dsp_snapshots.SnapshotStore(root / 'dsp-snapshots.json').save('Before', dict(audio_config.DEFAULT), 7, 'note')
        self.put(root, f'room-domain/rooms/{ROOM}.json', room())
        self.put(root, f'room-domain/profiles/{PROFILE}.json', profile())
        for suffix, record in zip(('', '.snapshot'), guided(gain=gain)):
            self.put(root, f'guided-tuning-profiles/night{suffix}.json', record)

    def tree(self, root):
        return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in root.rglob('*')}

    def stored(self, root):
        """The tree without the backups, which a rollback keeps."""
        return {k: v for k, v in self.tree(root).items() if not k.startswith(pb.BACKUP_DIRECTORY)}

    def export(self, root=None):
        result = pb.export_bundle(root or self.source, 'test')
        self.assertTrue(result['ok'], result)
        return result['bundle']

    def signed(self, bundle, change=None):
        bundle = copy.deepcopy(bundle)
        if change: change(bundle['sections'])
        bundle['digest'] = audio_config.digest(bundle['sections'])
        return bundle

    def codes(self, bundle):
        report = pb.validate_bundle(bundle)
        json.dumps(report, allow_nan=False)
        self.assertEqual(set(report), {'ok', 'errors', 'warnings', 'safety_summary', 'counts'})
        self.assertEqual(report['ok'], not report['errors'])
        return {error['code'] for error in report['errors']}

    def refused(self, code, result):
        self.assertEqual((result['ok'], result['error']['code']), (False, code), result)
        json.dumps(result, allow_nan=False)


class Export(Case):
    def test_the_document(self):
        self.fill(self.source)
        before = self.tree(self.source)
        result = pb.export_bundle(self.source, 'My room')
        bundle = result['bundle']
        self.assertEqual(set(bundle), {'format', 'schema_version', 'created_at', 'bundle_name', 'sections', 'digest'})
        self.assertEqual((bundle['format'], bundle['schema_version'], bundle['bundle_name']),
                         ('garage-audio-profile-bundle', 1, 'My room'))
        self.assertEqual(result['counts'], dict.fromkeys(pb.SECTIONS, 1))
        self.assertEqual((result['removed'], result['omitted']), ([], []))
        self.assertEqual(self.codes(bundle), set())
        self.assertNotIn(str(self.base), json.dumps(result))
        self.assertEqual(self.tree(self.source), before)
        self.assertEqual(self.codes(json.loads(json.dumps(bundle))), set())

    def test_built_in_scenes_and_runtime_state_stay(self):
        active = {'id': 'evening', 'name': 'E', 'applied_at': 1, 'expires_at': None, 'max_volume_pct': 5,
                  'configuration': {'runtime_marker': 1}, 'sub_trim': None}
        self.put(self.source, 'listening-scenes.json', {**ls.EMPTY, 'scenes': [scene()], 'active': active})
        text = json.dumps(self.export())
        self.assertNotIn('runtime_marker', text)
        self.assertNotIn('late_night', text)

    def test_nothing_stored_is_an_empty_bundle(self):
        self.assertEqual(self.export()['sections'], {section: [] for section in pb.SECTIONS})
        self.refused('state_dir_missing', pb.export_bundle(self.base / 'nowhere'))
        self.assertFalse((self.base / 'nowhere').exists())

    def test_host_fields_and_values_are_removed(self):
        planted = {'hostname': 'planted-1', 'host': 'planted-2', 'ip': 'planted-3', 'device_path': 'planted-4',
                   'authToken': 'planted-5', 'api_key': 'planted-6', 'sshKey': 'planted-7', 'tailnet': 'planted-8',
                   'password': 'planted-9'}
        values = ('/dev/snd/pcmC1', '192.0.2.44', '2001:db8::77', 'box.tail99.ts.net', 'mixer.local', '/home/someone/x',
                  'Bearer planted-a', '/srv/planted/state', 'hw:Planted,0', 'planted@example.com')
        self.put(self.source, 'listening-scenes.json',
                 {**ls.EMPTY, 'scenes': [{**scene(description='At ' + ' and '.join(values)), **planted}]})
        self.put(self.source, 'dsp-snapshots.json', {'schema': 1, 'snapshots': [
            {'id': OTHER, 'name': 'One', 'note': 'see 192.0.2.44', 'created': 1, 'revision': 1,
             'configuration': {**audio_config.DEFAULT, **planted}, 'device': 'planted-b'}]})
        self.put(self.source, f'room-domain/rooms/{ROOM}.json', room(notes='planted@example.com', host='planted-c'))
        self.put(self.source, f'room-domain/profiles/{PROFILE}.json', profile(notes='/dev/snd/x', **planted))
        record, snapshot = guided()
        self.put(self.source, 'guided-tuning-profiles/night.json', {**record, **planted})
        self.put(self.source, 'guided-tuning-profiles/night.snapshot.json', {**snapshot, 'source': '192.0.2.44'})
        result = pb.export_bundle(self.source)
        text = json.dumps(result)
        for value in ('planted', *(v for v in values if 'planted' not in v), 'someone', 'tail99'):
            self.assertNotIn(value.lower(), text.lower())
        self.assertEqual((result['counts'], result['omitted']), (dict.fromkeys(pb.SECTIONS, 1), []))
        for path in ('listening_scenes[0].hostname', 'listening_scenes[0].description', 'dsp_snapshots[0].device',
                     'dsp_snapshots[0].configuration.sshKey', 'room_profiles[0].notes', 'room_profiles[0].room.host',
                     'guided_tuning_profiles[0].snapshot.source'):
            self.assertIn(path, result['removed'])
        self.assertEqual(self.codes(result['bundle']), set())

    def test_ordinary_text_is_kept(self):
        for text in ('12:30:45', 'Local mix, e.g. lan party', 'a :: b', 'L/R/C mix', 'Bass / Treble 1/2', 'v1.2.3', 'https://example.com/a/b'):
            self.assertEqual(pb._mask(text), text)

    def test_unsafe_records_are_left_out(self):
        self.put(self.source, 'listening-scenes.json', {**ls.EMPTY, 'scenes': [
            scene(), scene('loud', filters={'mains': [{**CUT, 'gain': 3}], 'sub': []})]})
        result = pb.export_bundle(self.source)
        self.assertEqual(result['counts']['listening_scenes'], 1)
        self.assertEqual([item['code'] for item in result['omitted']], ['eq_boost'])

    def test_unsafe_storage_is_refused(self):
        file = self.put(self.source, 'listening-scenes.json', {**ls.EMPTY, 'scenes': []})
        file.chmod(0o644)
        self.refused('state_unreadable', pb.export_bundle(self.source))
        file.unlink()
        file.symlink_to(self.put(self.base, 'elsewhere.json', ls.EMPTY))
        self.refused('state_unreadable', pb.export_bundle(self.source))
        file.unlink()
        (self.source / 'guided-tuning-profiles').symlink_to(self.target)
        self.refused('state_unreadable', pb.export_bundle(self.source))
        (self.source / 'guided-tuning-profiles').unlink()
        (self.source / 'room-domain').mkdir()
        (self.source / 'room-domain').chmod(0o755)
        self.refused('state_unreadable', pb.export_bundle(self.source))
        self.target.chmod(0o755)
        self.refused('state_unreadable', pb.export_bundle(self.target))
        self.refused('invalid_arguments', pb.export_bundle(self.source, 'at 192.0.2.1'))


class Validation(Case):
    def setUp(self):
        super().setUp()
        self.fill(self.source)
        self.bundle = self.export()

    def test_damage_and_versions(self):
        damaged = copy.deepcopy(self.bundle)
        damaged['sections']['listening_scenes'][0]['name'] = 'Changed'
        self.assertEqual(self.codes(damaged), {'digest_mismatch'})
        for version in (2, 0, '1', True, None):
            self.assertEqual(self.codes({**self.bundle, 'schema_version': version}), {'unsupported_schema_version'})
        self.assertEqual(self.codes({**self.bundle, 'format': 'other'}), {'unknown_format'})
        self.assertEqual(self.codes({**self.bundle, 'extra': 1}), {'invalid_structure'})
        self.assertEqual(self.codes({**self.bundle, 'created_at': 'yesterday'}), {'invalid_structure'})
        self.assertIn('digest_mismatch', self.codes({**self.bundle, 'digest': None}))

    def test_bad_content_never_raises(self):
        deep = []
        for _ in range(100000): deep = [deep]
        for bad in (None, 3, [], {}, {**self.bundle, 'sections': None}, {**self.bundle, 'sections': []},
                    {**self.bundle, 'sections': {**self.bundle['sections'], 'dsp_snapshots': deep}},
                    {**self.bundle, 'sections': {**self.bundle['sections'], 'dsp_snapshots': {1: {2}}}}):
            self.assertTrue(self.codes(bad))
        for section in pb.SECTIONS:
            for item in (None, 1, [], {}, {'id': []}, {'name': 1, 'gain': 10 ** 400}, {'filters': float('nan')}):
                bad = copy.deepcopy(self.bundle)
                bad['sections'][section] = [item]
                self.assertTrue(self.codes(bad), (section, item))
            # Every field of a valid record replaced by a value of the wrong type.
            for key in self.bundle['sections'][section][0]:
                for value in ({}, [[]], 'x' * 5000, 10 ** 400, True):
                    bad = self.signed(self.bundle, lambda s: s[section][0].update({key: value}))
                    if key not in ('archived',): self.assertTrue(self.codes(bad), (section, key, value))

    def test_files(self):
        file = self.put(self.base, 'b.json', self.bundle)
        self.assertEqual(self.codes(file), set())
        for data, code in ((b'{', 'bundle_unreadable'), (b'{"a": NaN}', 'bundle_unreadable'),
                           (b'\xff\x00', 'bundle_unreadable'), (b'[' * 200000, 'bundle_unreadable'),
                           (b' ' * (pb.MAX_BYTES + 1), 'bundle_too_large')):
            self.assertEqual(self.codes(self.put(self.base, 'bad.json', data)), {code})
        for path in (self.base / 'none.json', self.base, 'a\0b'):
            self.assertEqual(self.codes(path), {'invalid_arguments'})

    def test_safety_limits(self):
        def in_scene(**changes):
            return lambda s: s['listening_scenes'][0].update(changes)

        def in_configuration(value):
            return lambda s: s['dsp_snapshots'][0].update(configuration=value)

        def in_state(**changes):
            return lambda s: s['guided_tuning_profiles'][0]['profile']['state'].update(changes)
        protection = dict(audio_config.DEFAULT_PROTECTION)
        shelf = {'type': 'Lowshelf', 'freq': 100, 'q': .7, 'gain': .5}
        cases = [
            ('eq_boost', in_scene(filters={'mains': [{**CUT, 'gain': .1}], 'sub': []})),
            ('eq_boost', in_scene(filters={'mains': [], 'sub': [shelf]})),
            ('eq_boost', in_scene(filters={'mains': [{'freq': 60, 'q': 4, 'gain_db': 2}], 'sub': []})),
            ('eq_boost', in_configuration({**audio_config.DEFAULT, 'correction': {
                'left': [{**CUT, 'gain': 6}], 'right': [], 'sub': []}})),
            ('trim_boost', in_scene(sub_trim_db=1)),
            ('duration_out_of_range', in_scene(duration_minutes=241)),
            ('duration_out_of_range', in_scene(duration_minutes=0)),
            ('volume_ceiling_out_of_range', in_scene(max_volume_pct=101)),
            ('volume_ceiling_out_of_range', in_scene(max_volume_pct=0)),
            ('tweeter_highpass_low', in_configuration({**BIAMP, 'crossover': {'tweeter_highpass_hz': 799}})),
            ('tweeter_highpass_low', in_state(protection={**protection, 'tweeter_highpass_hz': 500})),
            ('headroom_weakened', in_configuration({**audio_config.DEFAULT, 'headroom_db': 0})),
            ('limiter_weakened', in_state(limiter_enabled=False)),
            ('limiter_weakened', in_state(protection={**protection, 'limiter_db': 0})),
            ('limiter_weakened', in_state(protection=None)),
            ('limiter_weakened', in_configuration({**audio_config.DEFAULT, 'limiter_bypass': True})),
            ('host_specific', in_scene(description='/dev/snd/pcmC0D0p')),
            ('host_specific', in_scene(description='at 192.0.2.9')),
            ('host_specific', in_scene(name='fe80::1')),
            ('host_specific', in_scene(description='box.tail1.ts.net')),
            ('host_specific', in_configuration({**audio_config.DEFAULT, 'token': 'abc'})),
            ('host_specific', lambda s: s['room_profiles'][0]['room'].update(notes='Bearer abcdef')),
            ('host_specific', in_scene(description='on mixer.local')),
            ('invalid_item', lambda s: s['dsp_snapshots'][0].update(revision=-1)),
            ('invalid_item', lambda s: s['dsp_snapshots'][0].update(revision=2 ** 53)),
            ('invalid_item', in_scene(id='late_night')),
            ('invalid_item', in_scene(surprise=1)),
            ('invalid_item', in_configuration({**audio_config.DEFAULT, 'crossover_hz': 10})),
            ('invalid_item', lambda s: s['room_profiles'][0]['target'].update(tilt_db=13)),
            ('invalid_item', lambda s: s['room_profiles'][0].update(id='../../x')),
            ('invalid_item', lambda s: s['guided_tuning_profiles'][0].update(name='../x')),
            ('invalid_item', lambda s: s['guided_tuning_profiles'][0]['snapshot'].update(sha256='0' * 64)),
            ('duplicate_item', lambda s: s['listening_scenes'].append(s['listening_scenes'][0])),
            ('invalid_structure', lambda s: s.pop('dsp_snapshots')),
        ]
        before = self.tree(self.target)
        for code, change in cases:
            bad = self.signed(self.bundle, change)
            with self.subTest(code=code):
                self.assertIn(code, self.codes(bad))
                for result in (pb.import_bundle(self.target, bad), pb.diff_bundle(self.target, bad)):
                    self.refused('bundle_invalid', result)
                    self.assertTrue(result['error']['details']['errors'])
        self.assertEqual(self.tree(self.target), before)
        for limits in ({'duration_minutes': 240, 'max_volume_pct': 100}, {'duration_minutes': 1, 'max_volume_pct': 1}):
            self.assertEqual(self.codes(self.signed(self.bundle, in_scene(**limits))), set())
        self.assertEqual(self.codes(self.signed(self.bundle, in_configuration(
            {**BIAMP, 'crossover': {'tweeter_highpass_hz': 800}}))), set())
        for revision in (0, 2 ** 53 - 1):
            self.assertEqual(self.codes(self.signed(
                self.bundle, lambda s: s['dsp_snapshots'][0].update(revision=revision))), set())

    def test_errors_do_not_repeat_values(self):
        bad = self.signed(self.bundle, lambda s: s['listening_scenes'][0].update(
            {'description': '192.0.2.9 token=planted', 'planted@example.com': 1}))
        text = json.dumps(pb.validate_bundle(bad))
        for value in ('192.0.2.9', 'planted'): self.assertNotIn(value, text)


class Import(Case):
    def setUp(self):
        super().setUp()
        self.fill(self.source)
        self.bundle = self.export()

    def test_diff_reads_only(self):
        self.fill(self.target, scene_name='Mine')
        ls.SceneStore(self.target / 'listening-scenes.json').save(scene('own'))
        before = self.tree(self.target)
        with mock.patch.object(pb, '_stage', side_effect=AssertionError):
            result = pb.diff_bundle(self.target, self.bundle)
        self.assertEqual(self.tree(self.target), before)
        self.assertEqual(result['sections']['listening_scenes'],
                         {'added': [], 'updated': ['evening'], 'unchanged': [], 'removed_if_replace': ['own']})
        self.assertEqual(result['sections']['room_profiles']['unchanged'], [PROFILE])
        self.assertEqual(len(result['sections']['dsp_snapshots']['added']), 1)
        self.assertIn('same name', ' '.join(result['warnings']))
        self.assertTrue(pb.diff_bundle(self.base / 'new', self.bundle)['ok'])
        self.assertFalse((self.base / 'new').exists())

    def test_import_into_a_new_directory(self):
        new = self.base / 'new'
        result = pb.import_bundle(new, self.bundle)
        self.assertTrue(result['ok'], result)
        self.assertEqual([len(result['changes'][s]['added']) for s in pb.SECTIONS], [1] * 4)
        self.assertEqual(self.export(new)['digest'], self.bundle['digest'])
        for path in new.rglob('*'):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if path.is_dir() else 0o600, path)
        self.assertEqual(ls.SceneStore(new / 'listening-scenes.json').read()['scenes'], [scene()])
        self.assertEqual(len(dsp_snapshots.SnapshotStore(new / 'dsp-snapshots.json').list()), 1)
        stored = json.loads((new / f'room-domain/rooms/{ROOM}.json').read_text())
        self.assertIs(stored['annotations_confirmed'], False)
        plan = json.loads((new / f'room-domain/profiles/{PROFILE}.json').read_text())
        self.assertEqual((plan['bindings'], plan['room_snapshot_hash']), ([], audio_config.digest(
            {key: stored[key] for key in ('annotations', 'photo_id', 'archived')})))
        self.assertIs(json.loads((new / 'guided-tuning-profiles/night.json').read_text())['applied_live'], False)
        again = pb.import_bundle(new, self.bundle, 'replace')
        self.assertEqual((again['changed'], again['backup_id']), (False, None))

    def test_the_dashboard_can_read_the_result(self):
        try:
            from garage_audio.room_profiles import Store
        except ImportError:
            self.skipTest('jsonschema is not installed')
        self.assertTrue(pb.import_bundle(self.target, self.bundle)['ok'])
        store = Store(self.target)
        listed, = store.execute('listening_profiles.list', {}, None)
        self.assertEqual((listed['status'], listed['invalidated_reason']), ('confirmation-required', None))
        store.execute('rooms.confirm', {'id': ROOM, 'expected_version': 1}, None)
        self.assertEqual(store.execute('listening_profiles.get', {'id': PROFILE}, None)['status'], 'unmeasured')

    def test_merge_keeps_and_replace_removes(self):
        self.fill(self.target, scene_name='Mine', gain=-1)
        store = ls.SceneStore(self.target / 'listening-scenes.json')
        store.save(scene('own'))
        self.put(self.target, f'room-domain/profiles/{OTHER}.json', profile(OTHER))
        for suffix, record in zip(('', '.snapshot'), guided('other')):
            self.put(self.target, f'guided-tuning-profiles/other{suffix}.json', record)
        merged = pb.import_bundle(self.target, self.bundle)
        self.assertEqual([s['id'] for s in store.read()['scenes']], ['evening', 'own'])
        self.assertEqual(store.read()['scenes'][0]['name'], 'Evening')
        self.assertEqual(merged['changes']['guided_tuning_profiles'],
                         {'added': [], 'updated': ['night'], 'unchanged': [], 'removed': []})
        self.assertTrue((self.target / f'room-domain/profiles/{OTHER}.json').exists())
        result = pb.import_bundle(self.target, self.bundle, 'replace')
        self.assertEqual(result['changes']['room_profiles']['removed'], [OTHER])
        self.assertEqual(self.export(self.target)['digest'], self.bundle['digest'])
        self.assertFalse(list(self.target.glob('guided-tuning-profiles/other*')))
        self.assertTrue((self.target / f'room-domain/rooms/{ROOM}.json').exists())

    def test_runtime_state_is_kept(self):
        active = {'id': 'evening', 'name': 'E', 'applied_at': 1, 'expires_at': None, 'max_volume_pct': 5,
                  'configuration': {'a': 1}, 'sub_trim': None}
        revert = {'id': 'evening', 'captured_at': 1, 'configuration': {'a': 2}, 'active': None}
        store = ls.SceneStore(self.target / 'listening-scenes.json')
        store.set_state(active, revert)
        self.put(self.target, 'guided-tuning-session.json', {'live': 1})
        with mock.patch('subprocess.Popen', side_effect=AssertionError), \
                mock.patch('socket.socket', side_effect=AssertionError):
            result = pb.import_bundle(self.target, self.bundle, 'replace')
        self.assertIs(result['playback_touched'], False)
        self.assertEqual([store.read()[key] for key in ('active', 'revert')], [active, revert])
        self.assertEqual(json.loads((self.target / 'guided-tuning-session.json').read_text()), {'live': 1})
        # A scene that is reverted after the import stays reverted after a rollback.
        store.set_state(None, None)
        back = pb.rollback_import(self.target, result['backup_id'])
        self.assertTrue(back['warnings'])
        self.assertEqual(store.read(), ls.EMPTY)

    def test_the_module_has_no_way_to_playback(self):
        code = ('import sys, garage_audio.profile_bundles; print([m for m in ("garage_audio.control_bridge", '
                '"garage_audio.application", "garage_audio.ipc", "garage_audio.playback_lease", "jsonschema") '
                'if m in sys.modules])')
        done = subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), '[]', done.stderr)

    def test_a_profile_without_a_room_is_skipped(self):
        bundle = self.signed(self.bundle, lambda s: s['room_profiles'][0].update(room=None))
        result = pb.import_bundle(self.target, bundle)
        self.assertEqual(result['skipped'], [{'section': 'room_profiles', 'id': PROFILE, 'reason': 'room_missing'}])
        self.assertFalse((self.target / 'room-domain').exists())

    def test_refusals_write_nothing(self):
        self.refused('invalid_arguments', pb.import_bundle(self.target, self.bundle, 'overwrite'))
        self.refused('bundle_invalid', pb.import_bundle(self.base / 'new', {**self.bundle, 'digest': 'x'}))
        self.assertFalse((self.base / 'new').exists())
        store = ls.SceneStore(self.target / 'listening-scenes.json')
        for index in range(ls.MAX_SCENES): store.save(scene(f's{index}'))
        before = self.tree(self.target)
        self.refused('store_full', pb.import_bundle(self.target, self.bundle))
        self.assertIn('would be refused', ' '.join(pb.diff_bundle(self.target, self.bundle)['warnings']))
        self.assertEqual(self.tree(self.target), before)
        self.put(self.target, 'listening-scenes.json', b'{')
        self.refused('state_unreadable', pb.import_bundle(self.target, self.bundle))
        self.assertEqual((self.target / 'listening-scenes.json').read_bytes(), b'{')
        self.assertFalse((self.target / pb.BACKUP_DIRECTORY).exists())

    def test_busy(self):
        import fcntl
        with open(self.put(self.target, 'application.lock', b''), 'a') as lock, mock.patch.object(time, 'sleep'):
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.refused('state_busy', pb.import_bundle(self.target, self.bundle))
        self.assertEqual(list(self.tree(self.target)), ['application.lock'])
        self.assertTrue(pb.import_bundle(self.target, self.bundle)['ok'])


class BackupAndRollback(Case):
    def setUp(self):
        super().setUp()
        self.fill(self.source)
        self.bundle = self.export()
        self.fill(self.target, scene_name='Mine', gain=-1)
        # Exact bytes, not only the same JSON, have to come back.
        file = self.target / 'listening-scenes.json'
        file.write_bytes(json.dumps(json.loads(file.read_text()), indent=3).encode() + b'\n\n')

    def test_the_backup_comes_first_and_is_private(self):
        before, order, replace = self.tree(self.target), [], os.replace

        def record(source, target, **options):
            order.append(target)
            if len(order) == 1: self.assertEqual(self.stored(self.target), before)
            return replace(source, target, **options)
        with mock.patch.object(os, 'replace', record):
            result = pb.import_bundle(self.target, self.bundle)
        self.assertEqual(order[0], result['backup_id'] + '.json')
        self.assertGreater(len(order), 1)
        folder = self.target / pb.BACKUP_DIRECTORY
        self.assertEqual([p.name for p in folder.iterdir()], [result['backup_id'] + '.json'])
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((folder / order[0]).stat().st_mode), 0o600)
        saved = json.loads((folder / order[0]).read_text())
        self.assertEqual(sorted(item['path'] for item in saved['files']), result['files'])

    def test_rollback_restores_the_exact_bytes(self):
        for mode in pb.MODES:
            before = self.stored(self.target)
            result = pb.import_bundle(self.target, self.bundle, mode)
            after = self.stored(self.target)
            self.assertNotEqual(after, before)
            back = pb.rollback_import(self.target, result['backup_id'])
            self.assertTrue(back['ok'], back)
            self.assertEqual(self.stored(self.target), before)
            self.assertTrue(pb.rollback_import(self.target, back['undo_backup_id'])['ok'])
            self.assertEqual(self.stored(self.target), after)
            self.assertTrue(pb.rollback_import(self.target, result['backup_id'])['ok'])
            self.assertEqual(self.stored(self.target), before)

    def test_rollback_deletes_what_did_not_exist(self):
        new = self.base / 'new'
        result = pb.import_bundle(new, self.bundle)
        self.assertEqual(len(pb.rollback_import(new, result['backup_id'])['deleted']), 6)
        self.assertEqual(self.stored(new), {})

    def failing_import(self, name, fails):
        """A replace import in which call number n of os.<name> fails if fails(n). (result, number of calls)"""
        calls, real = [], getattr(os, name)

        def call(*args, **options):
            calls.append(1)
            if fails(len(calls)): raise OSError(28, 'No space left on device')
            return real(*args, **options)
        with mock.patch.object(os, name, call):
            return pb.import_bundle(self.target, self.bundle, 'replace'), len(calls)

    def vary_target(self):
        """Make the import touch every kind of file: updates, a new directory and deletions."""
        self.put(self.target, f'room-domain/profiles/{PROFILE}.json', profile(name='Mine'))
        self.put(self.target, f'room-domain/profiles/{OTHER}.json', profile(OTHER))
        for file in (self.target / 'guided-tuning-profiles').iterdir(): file.unlink()
        (self.target / 'guided-tuning-profiles').rmdir()

    def test_a_failed_import_changes_nothing(self):
        for vary, renames, deletions in ((lambda: None, 5, 0), (self.vary_target, 6, 1)):
            vary()
            before = self.stored(self.target)
            for name, expected in (('replace', renames), ('unlink', deletions), ('fsync', None)):
                # The number of calls in an import that succeeds, so that every single one can fail once.
                result, total = self.failing_import(name, lambda number: False)
                self.assertTrue(result['ok'], result)
                self.assertTrue(pb.rollback_import(self.target, result['backup_id'])['ok'])
                self.assertEqual(self.stored(self.target), before)
                if expected is not None: self.assertEqual(total, expected)
                codes = []
                for failing in range(1, total + 1):
                    with self.subTest(call=name, failing=failing):
                        result, _ = self.failing_import(name, lambda number: number == failing)
                        self.assertFalse(result['ok'])
                        codes.append(result['error']['code'])
                        self.assertEqual(self.stored(self.target), before)
                        self.assertEqual(list(self.target.rglob('.*')), [])
                if name == 'replace':  # the first rename is the backup itself
                    self.assertEqual(codes, ['backup_failed'] + ['write_failed'] * (total - 1))
                else: self.assertLessEqual(set(codes), {'backup_failed', 'write_failed'})

    def test_a_failed_restore_can_be_rolled_back(self):
        before = self.stored(self.target)
        result, _ = self.failing_import('replace', lambda number: number > 2)  # the backup and one file succeed
        self.refused('restore_failed', result)
        self.assertNotEqual(self.stored(self.target), before)
        self.assertTrue(pb.rollback_import(self.target, result['error']['details']['backup_id'])['ok'])
        self.assertEqual(self.stored(self.target), before)

    def test_bad_backup_ids_and_files(self):
        identifier = pb.import_bundle(self.target, self.bundle)['backup_id']
        before = self.tree(self.target)
        for bad in ('../listening-scenes', '/etc/passwd', '', None, 3, identifier + '/', '../' + identifier,
                    '20260101T000000Z-00000000', identifier + '\n'):
            self.refused('backup_not_found', pb.rollback_import(self.target, bad))
        self.refused('backup_not_found', pb.rollback_import(self.base / 'nowhere', identifier))
        file = self.target / pb.BACKUP_DIRECTORY / (identifier + '.json')
        original = json.loads(file.read_text())
        for path in ('../escape.json', 'guided-tuning-session.json', '/tmp/x', 'room-domain/rooms/../../x.json'):
            record = copy.deepcopy(original)
            record['files'][0]['path'] = path
            del record['digest']
            file.write_text(json.dumps({**record, 'digest': audio_config.digest(record)}))
            self.refused('backup_invalid', pb.rollback_import(self.target, identifier))
        file.write_text(json.dumps({**original, 'reason': 'edited'}))
        self.refused('backup_invalid', pb.rollback_import(self.target, identifier))
        file.write_text(json.dumps(original))
        self.assertEqual({k: v for k, v in self.tree(self.target).items() if 'backups/' not in k},
                         {k: v for k, v in before.items() if 'backups/' not in k})


class Command(Case):
    def setUp(self):
        super().setUp()
        self.fill(self.source)
        self.file = self.base / 'bundle.json'

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['bundle', *map(str, args)])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def process(self, expected, *args):
        done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.cli', 'bundle', *map(str, args), '--json'],
                              cwd=ROOT, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (expected, ''), done.stdout)
        return json.loads(done.stdout)

    def test_the_whole_way_as_json(self):
        state = ('--state-dir', self.target)
        written = self.process(0, 'export', '--output', self.file, '--name', 'one', '--state-dir', self.source)
        self.assertEqual((written['file'], stat.S_IMODE(self.file.stat().st_mode)), (str(self.file), 0o600))
        self.assertTrue(self.process(0, 'validate', self.file)['ok'])
        self.assertEqual(self.process(0, 'diff', self.file, *state)['sections']['listening_scenes']['added'], ['evening'])
        self.assertEqual(self.tree(self.target), {})
        done = self.process(0, 'import', self.file, '--mode', 'replace', *state)
        self.assertEqual(done['mode'], 'replace')
        self.assertTrue(self.process(0, 'rollback', done['backup_id'], *state)['ok'])
        self.assertEqual(self.stored(self.target), {})

    def test_refusals_exit_1(self):
        state = ('--state-dir', self.target)
        self.assertEqual(self.run_cli('export', '--output', self.file, '--state-dir', self.source)[0], 0)
        original = self.file.read_bytes()
        reply = self.process(1, 'export', '--output', self.file, '--state-dir', self.source)
        self.assertEqual(reply['error']['code'], 'output_exists')
        self.assertEqual(self.file.read_bytes(), original)
        self.file.write_bytes(original.replace(b'Evening', b'Morning'))
        self.assertEqual(self.process(1, 'validate', self.file)['errors'][0]['code'], 'digest_mismatch')
        for action in ('diff', 'import'):
            self.assertEqual(self.process(1, action, self.file, *state)['error']['code'], 'bundle_invalid')
        self.assertEqual(self.process(1, 'rollback', '../x', *state)['error']['code'], 'backup_not_found')
        code, out, err = self.run_cli('import', self.file, *state)
        self.assertEqual((code, out), (1, ''))
        self.assertIn('[digest_mismatch]', err)
        self.assertEqual(self.tree(self.target), {})

    def test_usage_errors_exit_2(self):
        for args in ((), ('export',), ('validate',), ('import', 'x', '--mode', 'other'), ('rollback',), ('unknown',),
                     ('validate', self.base / 'none.json'), ('import', self.base / 'none.json'),
                     ('export', '--output', self.base / 'no' / 'x.json', '--state-dir', self.source)):
            self.assertEqual(self.run_cli(*args)[0], 2, args)

    def test_text_output(self):
        self.assertIn('Wrote', self.run_cli('export', '--output', self.file, '--state-dir', self.source)[1])
        self.assertIn('is valid', self.run_cli('validate', self.file)[1])
        state = ('--state-dir', self.target)
        self.assertIn('Nothing was written', self.run_cli('diff', self.file, *state)[1])
        text = self.run_cli('import', self.file, *state)[1]
        identifier = re.search(r'bundle rollback (\S+)', text).group(1)
        self.assertIn('Rolled back', self.run_cli('rollback', identifier, *state)[1])

    def test_the_default_directory(self):
        with mock.patch.dict(os.environ, {'GARAGE_DASHBOARD_DATA_DIR': str(self.source)}):
            self.assertEqual(self.run_cli('export', '--output', self.file)[0], 0)
        (self.base / 'state').mkdir(mode=0o700)
        with mock.patch.dict(os.environ), contextlib.chdir(self.base):
            os.environ.pop('GARAGE_DASHBOARD_DATA_DIR', None)
            self.assertEqual(self.run_cli('import', 'bundle.json')[0], 0)
        self.assertTrue((self.base / 'state' / 'listening-scenes.json').exists())


if __name__ == '__main__':
    unittest.main()
