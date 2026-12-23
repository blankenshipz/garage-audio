"""The share-safe audit report: limits, drift, routing conflicts, damaged state, sanitization and export.

Standard library only, on temporary directories. No device, sound or network. Every address, name and
token below is made up; the addresses come from the ranges reserved for documentation.
"""
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock

from garage_audio import acoustic_history, audio_config, audit_report as ar, dsp_snapshots, guided_tuning as gt
from garage_audio import listening_scenes as ls, source_routing as sr

MAC_HOME = '/' + 'Users'  # joined: scripts/check-no-host-values.py forbids the literal
CUT = {'freq': 60, 'q': 4, 'gain': -4}
BIAMP = {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'crossover': {'tweeter_highpass_hz': 2000},
         'outputs': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}
BANDS = [{'freq_hz': freq, 'db': 70.0 + index % 2} for index, freq in enumerate((50, 100, 200, 400, 800))]
# label: (text, the part that must not survive). Secrets are joined, so that no scanner takes them for a leak.
PLANTED = {
    'IPv4': ('192.0.2.44', '192.0.2.44'),
    'IPv4 with port': ('192.0.2.45:8080', '192.0.2.45'),
    'fullwidth IPv4': ('１９２.0.2.46', '.0.2.46'),
    'IPv4 with an invisible character': ('192.0.\u200b2.47', '2.47'),
    'IPv6': ('2001:db8::77', 'db8::77'),
    'IPv6 link-local': ('fe80::abcd%eth0', 'fe80::abcd'),
    'local name': ('example-host.local', 'example-host'),
    'local name with underscore': ('my_mixer.local', 'my_mixer'),
    'lan name': ('mixer.example.lan', 'mixer.example'),
    'tailnet name': ('box.tail99.ts.net', 'tail99'),
    'device path': ('/dev/snd/pcmC0D0p', 'pcmC0D0p'),
    'ALSA device': ('hw:CARD=Example,DEV=0', 'CARD=Example'),
    'Linux home': ('/home/example/music', 'example/music'),
    'macOS home': (MAC_HOME + '/example/Music', 'example/Music'),
    'home inside a word': ('see' + MAC_HOME + '/example2', 'example2'),
    'Windows home': ('C:\\Users\\example3', 'example3'),
    'MAC address': ('00:00:5e:00:53:01', '5e:00:53'),
    'MAC with hyphens': ('00-00-5E-00-53-02', '5E-00-53'),
    'MAC with dots': ('0000.5e00.5303', '5e00.5303'),
    'bearer': ('Bearer ' + 'planted0' * 2, 'planted0'),
    'API key': ('sk-' + 'planted1' * 3, 'planted1'),
    'API key pair': ('api_key=' + 'planted2', 'planted2'),
    'token pair': ('token: ' + 'planted3', 'planted3'),
    'password words': ('password is ' + 'planted4', 'planted4'),
    'GitHub token': ('ghp_' + 'Planted5' * 5, 'Planted5'),
    'chat token': ('xoxb-' + 'planted6' * 2, 'planted6'),
    'web token': ('eyJ' + 'planted7' * 2 + '.eyJ' + 'planted7' + '.x', 'planted7'),
    'URL credentials': ('http://someone:planted8@example.com/', 'planted8'),
    'e-mail': ('planted9@example.com', 'planted9'),
}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.state = self.base / 'state'
        self.state.mkdir(mode=0o700)

    def put(self, name, value, mode=0o600):
        path = self.state / name
        path.parent.mkdir(mode=0o700, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
        path.chmod(mode)
        return path

    def scene(self, **changes):
        return {**ls.create('evening', 'Evening', '', {'mains': [dict(CUT)], 'sub': []}, -3, 50, 90), **changes}

    def put_scenes(self, *scenes, **changes):
        self.put('listening-scenes.json', {**ls.EMPTY, 'scenes': list(scenes), **changes})

    def put_snapshot(self, configuration, name='Before', note=''):
        self.put('dsp-snapshots.json', {'schema': 1, 'snapshots': [
            {'id': 'a' * 32, 'name': name, 'note': note, 'created': 1.0, 'revision': 1,
             'configuration': configuration}]})

    def rule(self, identifier='evening-rule', name='Evening rule', priority=100, source='spotify', enabled=True,
             **actions):
        return {'id': identifier, 'name': name, 'enabled': enabled, 'priority': priority, 'source': source,
                'window': None, 'actions': actions or {'max_volume_pct': 50}}

    def put_rules(self, *rules):
        self.put('source-routing.json', {'schema': 1, 'rules': list(rules)})

    def record(self, shift=0.0, pin=False, day=1, label='Seat', bands=BANDS, **options):
        bands = [{**band, 'db': band['db'] + shift * (index == 2)} for index, band in enumerate(bands)]
        return acoustic_history.AcousticHistoryStore(self.state).record_snapshot(
            label, bands, recorded_at=f'2026-01-{day:02}T12:00:00Z', pin_as_reference=pin, **options)

    def session(self, state=None, **changes):
        """Only what the audit reads of a guided-tuning session."""
        state = state or {'configuration': dict(audio_config.DEFAULT),
                          'protection': dict(audio_config.DEFAULT_PROTECTION), 'limiter_enabled': True}
        return {'schema': 1, 'measurement_level_dbfs': -30.0, 'identify_level_dbfs': -30.0,
                'baseline': {'state': state}, 'candidate': None, 'analysis': None, **changes}

    def healthy(self):
        ls.SceneStore(self.state / 'listening-scenes.json').save(self.scene())
        store = dsp_snapshots.SnapshotStore(self.state / 'dsp-snapshots.json')
        store.save('Before', dict(audio_config.DEFAULT), 7, 'note')
        store.save('Bi-amp', BIAMP, 8)
        sr.upsert_rule(self.state, self.rule(scene_id='evening', max_play_minutes=240, cut_only_trim_db=0,
                                             max_volume_pct=100, default_volume_pct=1))
        sr.upsert_rule(self.state, self.rule('off', source='any', priority=1, enabled=False))
        self.record(pin=True)
        self.record(shift=.5, day=2)
        self.put('guided-tuning-session.json', self.session())
        good = self.session()['baseline']
        self.put('guided-tuning-profiles/night.json', {**good, 'baseline': good})

    def report(self, **options):
        report = ar.generate_audit_report(self.state, **options)
        json.dumps(report, allow_nan=False)
        return report

    def found(self, report, severity=None):
        """The finding ids without the record they are about."""
        return {'.'.join(item['id'].split('.')[:2]) for item in report['findings']
                if severity in (None, item['severity'])}

    def tree(self):
        return {str(path): (path.read_bytes() if path.is_file() else None, path.stat().st_mtime_ns)
                for path in self.state.rglob('*')}


class Overall(Base):
    def test_a_fresh_directory(self):
        report = self.report()
        self.assertEqual((report['status'], report['score'], report['findings']), ('pass', 100, []))
        self.assertEqual(set(report['sources'].values()), {'not_configured'})
        self.assertEqual(report['domains']['acoustics']['drift_status'], 'no_baseline')
        self.assertEqual(report['domains']['automation']['builtin_scenes'], len(ls.BUILTINS))
        self.assertTrue(report['domains']['sanitization']['share_safe'])
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_missing_directory_is_no_clean_bill(self):
        report = ar.generate_audit_report(self.base / 'absent')
        self.assertEqual((report['status'], self.found(report)), ('warn', {'safety.state_dir_missing'}))
        self.assertFalse((self.base / 'absent').exists())

    def test_healthy_state(self):
        self.healthy()
        before = self.tree()
        report = self.report()
        self.assertEqual((report['status'], report['score'], report['findings']), ('pass', 100, []))
        self.assertEqual(set(report['sources'].values()), {'configured'})
        domains = report['domains']
        self.assertEqual({section['status'] for section in domains.values()}, {'pass'})
        self.assertEqual((domains['safety']['dsp_snapshots'], domains['safety']['guided_tuning_records']), (2, 2))
        acoustics, automation = domains['acoustics'], domains['automation']
        self.assertEqual((acoustics['snapshot_count'], acoustics['golden_reference_pinned'],
                          acoustics['drift_status'], acoustics['drift_reference']), (2, True, 'nominal', 'pinned'))
        self.assertEqual(set(acoustics['latest']['metrics']), set(acoustic_history.METRICS))
        self.assertEqual((automation['custom_scenes'], automation['rules'], automation['disabled_rules'],
                          automation['conflicts_checked']), (1, 2, 1, True))
        self.assertEqual(domains['sanitization']['redactions_applied'], 0)
        self.assertEqual(self.tree(), before)  # read only

    def test_the_report_is_deterministic_and_dated_only_on_request(self):
        self.healthy()
        self.assertEqual(self.report(), self.report())
        self.assertNotIn('generated_at', self.report())
        dated = self.report(clock=lambda: 0)
        self.assertEqual(dated['generated_at'], '1970-01-01T00:00:00Z')
        self.assertIn('1970-01-01T00:00:00Z', dated['markdown'])

    def test_markdown(self):
        self.put_scenes(self.scene(filters={'mains': [{**CUT, 'gain': 3}], 'sub': []}))
        report = self.report()
        text = report['markdown']
        self.assertEqual(text, ar.render_audit_markdown(report))
        for part in ('# Garage Audio audit report', 'FAIL', '75/100', 'Safe to share', '## Findings',
                     'safety.eq_boost.scene.01', 'Recommendation:', 'Redactions applied: 0', *ar.DOMAINS.values()):
            self.assertIn(part, text)
        bare = self.report(include_markdown=False)
        self.assertNotIn('markdown', bare)
        self.assertEqual(ar.render_audit_markdown(bare), text)

    def test_order_score_and_limit_of_the_findings(self):
        self.put_scenes(*(self.scene(id=f's{n}', sub_trim_db=1) for n in range(ar.MAX_FINDINGS + 5)))
        self.put('acoustic-history.json', b'{')
        report = self.report()
        order = [(ar.SEVERITIES.index(item['severity']), item['id']) for item in report['findings']]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len({item['id'] for item in report['findings']}), ar.MAX_FINDINGS)
        self.assertEqual((report['score'], report['findings_omitted']), (0, 6))
        self.assertEqual(report['finding_counts']['critical'], ar.MAX_FINDINGS + 5)
        self.assertEqual(report['domains']['acoustics']['status'], 'warn')  # though its finding is not listed


class Safety(Base):
    def assert_critical(self, code, score=75):
        report = self.report()
        self.assertEqual(self.found(report, 'critical'), {'safety.' + code}, report['findings'])
        self.assertEqual((report['status'], report['score']), ('fail', score), report['findings'])
        self.assertEqual(report['domains']['safety']['status'], 'fail')
        return report

    def test_dsp_snapshots(self):
        flat = audio_config.DEFAULT
        correction = {'left': [], 'right': [], 'sub': []}
        for code, spec in (
                ('eq_boost', {**flat, 'correction': {**correction, 'left': [{**CUT, 'gain': .1}]}}),
                ('eq_boost', {**flat, 'correction': {**correction, 'left': [
                    {'type': 'Highshelf', 'freq': 4000, 'q': .7, 'gain': 2}]}}),
                ('eq_boost', {**flat, 'correction': {**correction, 'left': [{**CUT, 'gain': '3'}]}}),
                ('eq_boost', {**flat, 'correction': {**correction, 'left': [{**CUT, 'gain': float('nan')}]}}),
                ('eq_boost', {**flat, 'correction': {**correction, 'left': [{**CUT, 'gain': 10 ** 400}]}}),
                ('trim_boost', {**flat, 'sub_alignment': {'trim_db': 1, 'delay_ms': 0, 'invert': False}}),
                ('headroom_weakened', {**flat, 'headroom_db': 0}),
                ('tweeter_highpass_low', {**BIAMP, 'crossover': {'tweeter_highpass_hz': 799}}),
                ('limiter_weakened', {**flat, 'limiter': False}),
                ('limiter_weakened', {**flat, 'limiter': None}),
                ('limiter_weakened', {**flat, 'limiter': {'enabled': False}}),
                ('limiter_weakened', {**flat, 'limiter_bypassed': True}),
                ('limiter_weakened', {**flat, 'limiter_active': False}),
                ('limiter_weakened', {**flat, 'limiter_db': 0}),
                ('duration_out_of_range', {**flat, 'duration_minutes': 241}),
                ('measurement_level_high', {**flat, 'measurement_level_dbfs': -11.9}),
                ('identify_level_high', {**flat, 'identify_level_dbfs': -19})):
            with self.subTest(spec=str(spec)[:200]):
                self.put_snapshot(spec)
                self.assert_critical(code)

    def test_scenes(self):
        for code, changes in (('eq_boost', {'filters': {'mains': [{**CUT, 'gain': 1}], 'sub': []}}),
                              ('trim_boost', {'sub_trim_db': .5}),
                              ('duration_out_of_range', {'duration_minutes': 241}),
                              ('duration_out_of_range', {'duration_minutes': 0}),
                              ('volume_ceiling_out_of_range', {'max_volume_pct': 101}),
                              ('volume_ceiling_out_of_range', {'max_volume_pct': 0}),
                              ('volume_ceiling_out_of_range', {'max_volume_pct': 50.5})):
            with self.subTest(code=code, changes=changes):
                self.put_scenes(self.scene(**changes))
                report = self.assert_critical(code)
                self.assertEqual(report['sources']['listening_scenes'], 'configured')
                self.assertIn('Evening', report['findings'][0]['detail'])

    def test_routing_rules(self):
        for code, actions in (('duration_out_of_range', {'max_play_minutes': 241}),
                              ('volume_ceiling_out_of_range', {'max_volume_pct': 101}),
                              ('volume_ceiling_out_of_range', {'default_volume_pct': 0}),
                              ('trim_boost', {'cut_only_trim_db': 1})):
            with self.subTest(actions=actions):
                self.put_rules(self.rule(**actions))
                report = self.assert_critical(code)
                self.assertFalse(report['domains']['automation']['conflicts_checked'])

    def test_the_active_scene(self):
        active = {'id': 'evening', 'name': 'Evening', 'applied_at': 1, 'expires_at': None, 'max_volume_pct': 50,
                  'configuration': dict(audio_config.DEFAULT), 'sub_trim': {'own': 0, 'applied': -3}}
        self.put_scenes(self.scene(), active=active)
        report = self.report()
        self.assertEqual(report['findings'], [])
        self.assertEqual(report['domains']['automation']['active_scene'], {'id': 'evening', 'name': 'Evening'})
        self.put_scenes(self.scene(), active={**active, 'sub_trim': {'own': 2, 'applied': -3}})
        self.assert_critical('trim_boost')

    def test_guided_tuning(self):
        good = self.session()['baseline']['state']
        for code, session in (
                ('measurement_level_high', self.session(measurement_level_dbfs=-11)),
                ('identify_level_high', self.session(identify_level_dbfs=-19.5)),
                ('eq_boost', self.session(analysis={'recommended_filters': {'left': [{**CUT, 'gain': 2}]}})),
                ('limiter_weakened', self.session({**good, 'limiter_enabled': False})),
                ('limiter_weakened', self.session({**good, 'protection': {**good['protection'], 'limiter_db': 0}})),
                ('limiter_missing', self.session({'configuration': good['configuration']})),
                ('limiter_missing', self.session(candidate={'state': {**good, 'protection': {'soft_clip': False}}})),
                ('tweeter_highpass_low', self.session(
                    {**good, 'protection': {**good['protection'], 'tweeter_highpass_hz': 500}}))):
            with self.subTest(code=code):
                self.put('guided-tuning-session.json', session)
                self.assert_critical(code)

    def test_guided_tuning_profiles(self):
        good = self.session()['baseline']['state']
        self.put('guided-tuning-profiles/night.json', {'state': {**good, 'limiter_enabled': False},
                                                       'baseline': {'state': good}})
        self.assert_critical('limiter_weakened')

    def test_a_record_without_a_dsp_state(self):
        self.put('guided-tuning-profiles/night.json', {'baseline': None})
        report = self.report()
        self.assertEqual((report['status'], self.found(report)), ('warn', {'safety.invalid_configuration'}))

    def test_the_limits_themselves_pass(self):
        self.put_snapshot({**BIAMP, 'crossover': {'tweeter_highpass_hz': 800}})
        self.put('guided-tuning-session.json', self.session(measurement_level_dbfs=-12, identify_level_dbfs=-20))
        self.assertEqual(self.report()['findings'], [])

    def test_a_configuration_that_is_safe_but_not_valid(self):
        self.put_snapshot({**audio_config.DEFAULT, 'crossover_hz': 10})
        report = self.report()
        self.assertEqual((report['status'], self.found(report)), ('warn', {'safety.invalid_configuration'}))


class Acoustics(Base):
    def test_drift(self):
        self.record(pin=True)
        self.record(shift=9, day=2)
        report = self.report()
        self.assertEqual((report['status'], report['score']), ('warn', 92))
        self.assertEqual(self.found(report, 'warning'), {'acoustics.drift_detected'})
        section = report['domains']['acoustics']
        self.assertEqual((section['drift_status'], section['status']), ('drift_detected', 'warn'))
        self.assertIn('max_band_shift_db', {item['metric'] for item in section['drift_findings']})

    def test_one_snapshot_is_no_baseline(self):
        self.record(pin=True)
        report = self.report()
        self.assertEqual((report['score'], report['domains']['acoustics']['drift_status']), (100, 'no_baseline'))

    def test_without_a_golden_reference(self):
        self.record()
        self.record(day=2)
        report = self.report()
        self.assertEqual((report['status'], report['score']), ('pass', 98))
        self.assertEqual(self.found(report), {'acoustics.no_golden_reference'})
        self.assertEqual(report['domains']['acoustics']['drift_reference'], 'earliest')

    def test_snapshots_without_a_common_range(self):
        self.record(pin=True)
        self.record(day=2, bands=[{'freq_hz': 5000, 'db': 70}])
        report = self.report()
        self.assertEqual(self.found(report), {'acoustics.not_comparable'})
        self.assertEqual(report['sources']['acoustic_history'], 'configured')


class Automation(Base):
    def test_conflicts(self):
        self.put_rules(self.rule('first'), self.rule('second', max_volume_pct=40),
                       self.rule('early', source='any', priority=1), self.rule('off', enabled=False))
        report = self.report()
        self.assertEqual(report['status'], 'warn')
        self.assertEqual(self.found(report), {'automation.priority_tie', 'automation.shadowed_rule'})
        self.assertEqual({item['severity'] for item in report['findings']}, {'warning'})
        section = report['domains']['automation']
        self.assertEqual((section['priority_ties'], section['shadowed_rules'], section['disabled_rules'],
                          section['enabled_rules']), (1, 2, 1, 3))

    def test_an_unknown_scene(self):
        self.put_rules(self.rule(scene_id='absent'))
        report = self.report()
        self.assertEqual((report['status'], self.found(report)), ('pass', {'automation.unknown_scene'}))


class Damage(Base):
    SOURCES = {'dsp-snapshots.json': 'dsp_snapshots', 'listening-scenes.json': 'listening_scenes',
               'source-routing.json': 'source_routing', 'acoustic-history.json': 'acoustic_history',
               'guided-tuning-session.json': 'guided_tuning', 'guided-tuning-profiles/night.json': 'guided_tuning'}

    def assert_error(self, source):
        report = self.report()
        self.assertEqual(report['sources'][source], 'error')
        self.assertEqual(report['status'], 'warn', report['findings'])
        self.assertIn(source, [item['id'].split('.')[-1] for item in report['findings']
                               if item['severity'] == 'error'])
        self.assertNotIn(str(self.base), json.dumps(report))
        return report

    def test_corrupt_files(self):
        for name, source in self.SOURCES.items():
            for data in (b'{"schema": 1,', b'[]', b'\xff\xfe', b'[' * 200000,
                         b'{"a":' * 60 + b'1' + b'}' * 60, b'{"a": ' + b'9' * 5000 + b'}'):
                with self.subTest(name=name, data=data[:12]):
                    path = self.put(name, data)
                    self.assert_error(source)
                    self.assertEqual(path.read_bytes(), data)
                    path.unlink()

    def test_wrong_structures(self):
        for name, key in (('dsp-snapshots.json', 'snapshots'), ('listening-scenes.json', 'scenes'),
                          ('source-routing.json', 'rules'), ('acoustic-history.json', 'snapshots')):
            for value in ({}, {key: None}, {key: [1, None, 'x', [], {}]}, {key: [{'name': 5}], 'schema': 9}):
                with self.subTest(name=name, value=value):
                    path = self.put(name, value)
                    self.assert_error(self.SOURCES[name])
                    path.unlink()

    def test_one_damaged_file_does_not_hide_the_others(self):
        self.healthy()
        self.put('listening-scenes.json', b'{')
        report = self.assert_error('listening_scenes')
        self.assertEqual(list(report['sources'].values()).count('configured'), 4)

    def test_links_are_not_followed(self):
        outside = self.base / 'outside.json'
        for name, source in self.SOURCES.items():
            with self.subTest(name=name):
                target = self.put(name, {'planted': 'outside'})
                target.rename(outside)
                target.symlink_to(outside)
                self.assert_error(source)
                target.unlink()
        (self.state / 'guided-tuning-profiles').rmdir()
        (self.state / 'guided-tuning-profiles').symlink_to(self.base)
        self.assert_error('guided_tuning')

    def test_a_state_directory_that_is_a_link_or_a_file(self):
        link, file = self.base / 'link', self.base / 'file'
        link.symlink_to(self.state)
        file.touch()
        for path in (link, file):
            report = ar.generate_audit_report(path)
            self.assertEqual((set(report['sources'].values()), report['status']), ({'error'}, 'warn'))

    def test_special_and_large_files(self):
        for name, source in self.SOURCES.items():
            with self.subTest(name=name):
                (self.state / name).parent.mkdir(mode=0o700, exist_ok=True)
                os.mkfifo(self.state / name)  # must not block
                self.assert_error(source)
                (self.state / name).unlink()
        self.put('source-routing.json', b' ' * (sr.MAX_BYTES + 1))
        self.assert_error('source_routing')

    def test_a_file_that_others_can_read_is_still_checked(self):
        self.put_scenes(self.scene())
        (self.state / 'listening-scenes.json').chmod(0o644)
        self.assert_error('listening_scenes')
        self.put_scenes(self.scene(sub_trim_db=3))
        (self.state / 'listening-scenes.json').chmod(0o644)
        self.assertEqual(self.report()['status'], 'fail')


class Sanitization(Base):
    def assert_clean(self, report, secrets=tuple(hidden for _, hidden in PLANTED.values())):
        texts = {'JSON': json.dumps(report, ensure_ascii=False), 'Markdown': ar.render_audit_markdown(report)}
        for kind, text in texts.items():
            for hidden in secrets:
                for form in {hidden, ar._escape(hidden)}: self.assertNotIn(form, text, kind)
        self.assertTrue(report['domains']['sanitization']['share_safe'])

    def test_planted_everywhere(self):
        for label, (text, hidden) in PLANTED.items():
            with self.subTest(label):
                bad = {'mains': [{**CUT, 'gain': 3}], 'sub': []}
                self.put_scenes(self.scene(name=text, description=text, filters=bad), active={
                    'id': text, 'name': text, 'sub_trim': None})
                self.put_snapshot({**audio_config.DEFAULT, 'headroom_db': 0, text: {'gain': 1}}, text, text)
                self.put_rules(self.rule(text, text, max_volume_pct=101, notes=text))
                self.put('acoustic-history.json', b'')
                self.record(label='Seat', pin=True)
                path = self.state / 'acoustic-history.json'
                document = json.loads(path.read_bytes())
                document['snapshots'][0].update(label=text, notes=text, topology=text, tags=[text],
                                                dsp_summary={text: text})
                path.write_text(json.dumps(document))
                report = self.report()
                self.assertEqual(report['status'], 'fail')
                self.assert_clean(report, [hidden])
                self.assertGreater(report['domains']['sanitization']['redactions_applied'], 5)
                self.assertIn('sanitization.redacted', self.found(report, 'info'))
                self.assertIn(ar.REDACTED, json.dumps(report))

    def test_values_that_the_stores_accept(self):
        """A drift report from the real store: it masks credentials, but keeps addresses."""
        self.record(pin=True)
        self.record(day=2, label='Seat near 192.0.2.44', notes='Bearer ' + 'planted0' * 2)
        report = self.report()
        self.assertEqual(report['status'], 'pass')
        self.assertEqual(report['domains']['acoustics']['latest']['label'], 'Seat near [redacted]')
        self.assert_clean(report)

    def test_a_long_name_is_masked_before_it_is_cut(self):
        for length in range(60, 82):
            self.put_scenes(self.scene(name='x' * length + ' 192.0.2.44', sub_trim_db=1))
            report = self.report()
            self.assert_clean(report, ['192.'])

    def test_a_profile_file_name(self):
        name = '00-00-5e-00-53-01'
        self.put(f'guided-tuning-profiles/{name}.json', {'state': None, 'baseline': None})
        self.assert_clean(self.report(), [name])

    def test_deep_sanitize_covers_keys(self):
        clean, count = ar.sanitize({'192.0.2.1': 1, '192.0.2.2': ['/home/example', {'x': 'fine'}],
                                    'password': 'hunter', 'nested': {'example-host.local': None}})
        self.assertEqual(clean, {'[redacted]': 1, '[redacted] (2)': ['[redacted]', {'x': 'fine'}],
                                 'password': '[redacted]', 'nested': {'[redacted]': None}})
        self.assertEqual(count, 5)
        self.assertEqual(ar.sanitize(clean), (clean, 0))

    def test_ordinary_text_stays(self):
        for text in ('Evening', 'Late Night 22:00-07:00', '2026-01-01T12:00:00Z', 'EQ 1.5 dB at 80 Hz', '2.1',
                     'bass/treble', 'Garage & Party', 'Sofa, left', 'correction.left[0].gain'):
            self.assertEqual(ar.sanitize(text), (text, 0))

    def test_names_cannot_become_markup(self):
        name = '<b> @someone [x](http) | `c`\n# Head'
        self.put_scenes(self.scene(name=name, sub_trim_db=1))
        text = self.report()['markdown']
        self.assertNotIn('<b>', text)
        self.assertNotIn('@', text)
        self.assertNotIn('[x](', text)
        self.assertNotIn('\n# Head', text)

    def test_awkward_names_stay_share_safe(self):
        for name in ('Key:', 'token', 'x:\\', '\\\\x', 'a:"', '"', 'password', 'x:_y', '~/x', '\ud800'):
            with self.subTest(name=ascii(name)):
                self.put_scenes(self.scene(name=name, sub_trim_db=1))
                report = self.report()
                self.assertTrue(report['domains']['sanitization']['share_safe'])
                self.assertEqual(self.found(report, 'critical'), {'safety.trim_boost'})
                report['markdown'].encode()

    def test_the_second_scan_decides(self):
        with mock.patch.object(ar._Sanitizer, 'mask', lambda self, text: text):
            self.put_scenes(self.scene(name='192.0.2.44', sub_trim_db=1))
            report = self.report()
            self.assertFalse(report['domains']['sanitization']['share_safe'])
            self.assertEqual(report['status'], 'fail')
            self.assertIn('Do not share', report['markdown'])
            with self.assertRaises(ValueError):
                ar.write_audit_report(self.state, self.base / 'report.md')
        self.assertFalse((self.base / 'report.md').exists())


class Export(Base):
    def setUp(self):
        super().setUp()
        self.output = self.base / 'report.md'

    def test_both_formats(self):
        self.healthy()
        for fmt, name in (('markdown', 'report.md'), ('json', 'report.json')):
            previous = os.umask(0)
            try:
                result = ar.write_audit_report(self.state, self.base / name, fmt=fmt)
            finally:
                os.umask(previous)
            path = self.base / name
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual((result['ok'], result['file'], result['bytes'], result['score']),
                             (True, str(path), path.stat().st_size, 100))
        self.assertEqual(self.output.read_text(), self.report()['markdown'])
        self.assertEqual(json.loads((self.base / 'report.json').read_text()), self.report(include_markdown=False))
        self.assertEqual({p.name for p in self.base.iterdir()}, {'state', 'report.md', 'report.json'})

    def test_overwriting(self):
        self.output.write_text('mine')
        with self.assertRaises(FileExistsError):
            ar.write_audit_report(self.state, self.output)
        self.assertEqual(self.output.read_text(), 'mine')
        self.output.chmod(0o644)
        ar.write_audit_report(self.state, self.output, overwrite=True)
        self.assertTrue(self.output.read_text().startswith('# Garage Audio'))
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)

    def test_a_link_is_replaced_and_not_followed(self):
        target = self.base / 'target'
        target.write_text('mine')
        self.output.symlink_to(target)
        with self.assertRaises(FileExistsError):
            ar.write_audit_report(self.state, self.output)
        ar.write_audit_report(self.state, self.output, overwrite=True)
        self.assertEqual((target.read_text(), self.output.is_symlink()), ('mine', False))

    def test_a_file_made_meanwhile_is_kept(self):
        generate = ar.generate_audit_report

        def late(*args, **kwargs):
            self.output.write_text('theirs')
            return generate(*args, **kwargs)
        with mock.patch.object(ar, 'generate_audit_report', late), self.assertRaises(FileExistsError):
            ar.write_audit_report(self.state, self.output)
        self.assertEqual(self.output.read_text(), 'theirs')
        self.assertEqual({p.name for p in self.base.iterdir()}, {'state', 'report.md'})

    def test_a_failure_leaves_nothing_behind(self):
        for overwrite in (False, True):
            with mock.patch.object(ar.os, 'replace', side_effect=OSError('planned')), self.assertRaises(OSError):
                ar.write_audit_report(self.state, self.output, overwrite=overwrite)
            self.assertEqual({p.name for p in self.base.iterdir()}, {'state'})

    def test_state_files_are_never_replaced(self):
        self.healthy()
        before = self.tree()
        for name in ('listening-scenes.json', 'guided-tuning-profiles/night.json',
                     'guided-tuning-session.previous.json'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                ar.write_audit_report(self.state, self.state / name, fmt='json', overwrite=True)
        self.assertEqual(self.tree(), before)

    def test_unknown_format(self):
        with self.assertRaises(ValueError):
            ar.write_audit_report(self.state, self.output, fmt='html')
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
