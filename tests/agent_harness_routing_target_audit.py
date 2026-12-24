"""The routing, target and audit operations of the agent harness, called as the application calls them.

Standard library only, on temporary directories. No device, sound or network. Every address, name and
token below is made up; the addresses come from the ranges reserved for documentation.
"""
import json
import math
import os
import socket
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import audit_report, source_routing, target_curves
from garage_audio.agent_harness import AUDIT_DIRECTORY, OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

OPERATIONS = {
    'routing.list', 'routing.get', 'routing.upsert', 'routing.delete', 'routing.simulate', 'routing.templates',
    'routing.apply_template', 'routing.conflicts', 'routing.check_conflicts', 'target.list', 'target.get',
    'target.upsert', 'target.delete', 'target.synthesize', 'audit.generate', 'audit.export'}
GRID = [20 * 2 ** (i / 24) for i in range(240)]  # 20 Hz to about 19.9 kHz
# Joined here, so that no secret scanner takes this file for a leak.
PLANTED = ('192.0.2.44', 'mixer.local', '/home/someone', 'sk-' + 'planted0' * 3)


def rule(identifier='evening', source='spotify', priority=100, window=None, name='Evening', **actions):
    return {'id': identifier, 'name': name, 'source': source, 'priority': priority, 'window': window,
            'actions': actions or {'max_volume_pct': 50}}


def curve(identifier='my-curve', **changes):
    return {'id': identifier, 'name': 'My curve',
            'points': [{'freq_hz': 20, 'db': 3}, {'freq_hz': 200, 'db': 0}, {'freq_hz': 20000, 'db': -3}], **changes}


def measurement(*bumps):
    """80 dB with Gaussian bumps in log frequency: (centre Hz, height dB)."""
    return {'freqs_hz': GRID, 'db': [80 + sum(height * math.exp(-.5 * (math.log2(freq / centre) / .15) ** 2)
                                              for centre, height in bumps) for freq in GRID]}


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='garage-harness-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / 'state'
        self.root.mkdir(mode=0o700)
        self.store = Store(self.root)
        self.store.clock = lambda: 1_800_000_000
        self.addCleanup(self.store.close)
        network = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)

    def run_op(self, operation, **args):
        result = self.store.execute(operation, args, None)
        json.dumps(result, allow_nan=False)
        return result

    def failure(self, code, operation, **args):
        with self.assertRaises(AgentFailure) as caught:
            self.run_op(operation, **args)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def invalid(self, operation, **args):
        """Refused by the schema, before any domain code runs."""
        with self.subTest(operation=operation, args=str(args)[:100]), self.assertRaises(ValueError) as caught:
            self.run_op(operation, **args)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def private_file(self, name, text):
        path = self.root / name
        path.write_text(text)
        path.chmod(0o600)
        return path


class Surface(Case):
    def test_exactly_the_documented_operations(self):
        self.assertEqual({name for name in SCHEMAS if name.split('.')[0] in ('routing', 'target', 'audit')}, OPERATIONS)
        contract = (Path(__file__).resolve().parents[1] / 'API_CONTRACT.md').read_text()
        for name in OPERATIONS:
            with self.subTest(name):
                check_schema(OPERATION_SCHEMAS[name])
                self.assertIs(OPERATION_SCHEMAS[name]['additionalProperties'], False)
                self.assertIn(f'`{name}`', contract)

    def test_other_operations_keep_their_argument_types(self):
        self.assertEqual(OPERATION_SCHEMAS['acoustic.record']['properties']['source']['type'], 'string')
        self.assertNotIn('enum', OPERATION_SCHEMAS['acoustic.record']['properties']['source'])
        self.assertEqual(OPERATION_SCHEMAS['agent.session.get']['properties']['id']['pattern'], '^[a-f0-9]{32}$')
        self.assertNotIn('oneOf', OPERATION_SCHEMAS['fleet.delete_target'])

    def test_the_dashboard_can_call_the_reads(self):
        # web/scenes_routing.js calls them only under these names and without a required argument.
        for name in ('routing.list', 'routing.conflicts'):
            self.assertEqual(SCHEMAS[name], ([], []))
            self.assertIsInstance(self.run_op(name)['conflicts'], list)


class Routing(Case):
    def test_store_and_read_rules(self):
        empty = self.run_op('routing.list')
        self.assertEqual((empty['rules'], empty['conflicts'], empty['rule_count']), ([], [], 0))
        saved = self.run_op('routing.upsert', rule=rule(scene_id='no-such-scene', max_play_minutes=240))
        self.assertTrue(saved['created'])
        self.assertEqual(saved['warnings'][0]['code'], 'unknown_scene')
        path = self.root / source_routing.FILE_NAME
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.run_op('routing.upsert', rule=rule('first', priority=1))
        listed = self.run_op('routing.list')
        self.assertEqual([r['id'] for r in listed['rules']], ['first', 'evening'])
        self.assertEqual(set(listed['rules'][0]), set(source_routing.RULE_FIELDS))
        self.assertEqual(listed['conflicts'], self.run_op('routing.conflicts')['conflicts'])
        for name in ('rule_id', 'id'):
            self.assertEqual(self.run_op('routing.get', **{name: 'evening'})['rule'], saved['rule'])
        self.assertFalse(self.run_op('routing.upsert', rule=rule(max_volume_pct=20))['created'])
        self.assertEqual(self.run_op('routing.get', id='evening')['rule']['actions'], {'max_volume_pct': 20})
        self.assertEqual(self.run_op('routing.delete', rule_id='evening')['rule']['id'], 'evening')
        self.assertTrue(self.run_op('routing.delete', id='first')['deleted'])
        self.assertEqual(self.run_op('routing.list')['rules'], [])

    def test_unknown_ids(self):
        for operation in ('routing.get', 'routing.delete'):
            self.assertIn('absent', self.failure('not_found', operation, rule_id='absent'))
        self.failure('not_found', 'routing.apply_template', template_id='absent')

    def test_invalid_arguments(self):
        for operation in ('routing.get', 'routing.delete'):
            for args in ({}, {'rule_id': 'a', 'id': 'a'}, {'rule_id': '../x'}, {'id': 5}, {'id': 'a\n'}):
                self.invalid(operation, **args)
        self.invalid('routing.list', state_dir='/tmp/x')
        self.invalid('routing.upsert')
        self.invalid('routing.upsert', **rule())
        self.invalid('routing.upsert', rule={'id': 'a', 'name': 'A', 'source': 'any'})
        self.invalid('routing.upsert', rule={**rule(), 'confirm': True})
        self.invalid('routing.upsert', rule=rule(source='vinyl'))
        self.invalid('routing.apply_template')
        self.invalid('routing.simulate')
        self.invalid('routing.simulate', source='spotify', time='25:00')
        self.invalid('routing.simulate', source='spotify', day='monday')
        message = self.failure('invalid_request', 'routing.upsert', rule=rule(notes=f'on {PLANTED[0]}'))
        self.assertNotIn(PLANTED[0], message)
        self.failure('invalid_request', 'routing.upsert', rule=rule(max_volume_pct=20, default_volume_pct=30))
        self.failure('invalid_request', 'routing.upsert', rule={**rule(), 'actions': {}})
        self.assertFalse((self.root / source_routing.FILE_NAME).exists())

    def test_safety_bounds(self):
        unsafe = ({'max_play_minutes': 241}, {'max_play_minutes': 0}, {'cut_only_trim_db': .5},
                  {'max_volume_pct': 101}, {'default_volume_pct': 0}, {'max_play_minutes': 60.5})
        for actions in unsafe:
            self.invalid('routing.upsert', rule=rule(**actions))
            self.invalid('routing.apply_template', template_id='late-night-spotify', overrides={'actions': actions})
            # The module refuses them as well, so the schema is not the only guard.
            with mock.patch('garage_audio.agent_harness._valid', return_value=True):
                self.failure('invalid_request', 'routing.upsert', rule=rule(**actions))
        self.assertFalse((self.root / source_routing.FILE_NAME).exists())

    def test_simulation_merges_the_strictest_caps(self):
        night = {'start_hhmm': '22:00', 'end_hhmm': '07:00', 'days': ['fri']}
        self.run_op('routing.upsert', rule=rule('night', priority=10, window=night, max_volume_pct=60,
                                                default_volume_pct=50, max_play_minutes=200))
        self.run_op('routing.upsert', rule=rule('house', 'any', 90, max_volume_pct=30, max_play_minutes=90,
                                                cut_only_trim_db=-4))
        before = (self.root / source_routing.FILE_NAME).read_bytes()
        result = self.run_op('routing.simulate', source='spotify', day='sat', time='06:59')
        self.assertEqual(result['winning_rule']['id'], 'night')
        self.assertEqual([r['id'] for r in result['matched_rules']], ['night', 'house'])
        self.assertEqual(result['effective_actions'], {'max_volume_pct': 30, 'default_volume_pct': 30,
                                                       'max_play_minutes': 90, 'cut_only_trim_db': -4})
        self.assertEqual({clamp['field'] for clamp in result['safety_clamps']}, set(result['effective_actions']))
        # 2026-01-31 is a Saturday.
        self.assertEqual(self.run_op('routing.simulate', source='spotify', timestamp='2026-01-31T06:59'), result)
        loose = self.run_op('routing.simulate', source='spotify', day='sat', time='06:59', merge_safety_caps=False)
        self.assertEqual(loose['effective_actions']['max_volume_pct'], 60)
        self.assertEqual(self.run_op('routing.simulate', source='spotify', day='sat', time='07:00')
                         ['winning_rule']['id'], 'house')
        self.assertIn(self.run_op('routing.simulate', source='airplay')['day'], source_routing.DAYS)
        self.assertEqual((self.root / source_routing.FILE_NAME).read_bytes(), before)
        self.run_op('routing.delete', id='house')
        self.assertIsNone(self.run_op('routing.simulate', source='airplay')['winning_rule'])

    def test_timestamps(self):
        self.run_op('routing.simulate', source='any', timestamp='2026-01-31T22:30:00Z')
        for text in ('2026-01-31', 'yesterday evening', '2026-02-30T10:00', '0001-01-01T00:00:00+14:00'):
            self.failure('invalid_request', 'routing.simulate', source='any', timestamp=text)
        self.failure('invalid_request', 'routing.simulate', source='any', timestamp='2026-01-31T22:30', day='sat')

    def test_conflicts_under_both_names(self):
        for item in (rule('a-tie', priority=50), rule('b-tie', priority=50, max_volume_pct=40),
                     rule('wide', 'any', 60), rule('hidden', 'airplay', 70)):
            self.run_op('routing.upsert', rule=item)
        found = self.run_op('routing.conflicts')
        self.assertEqual(found, self.run_op('routing.check_conflicts'))
        self.assertEqual({(item['kind'], *item['rule_ids']) for item in found['conflicts']},
                         {('priority_tie', 'a-tie', 'b-tie'), ('shadowed_rule', 'wide', 'hidden')})
        for item in found['conflicts']:  # the fields that web/scenes_routing.js shows
            self.assertLessEqual({'kind', 'severity', 'rule_ids', 'summary', 'recommendation'}, set(item))

    def test_templates(self):
        templates = self.run_op('routing.templates')['templates']
        self.assertEqual(templates, source_routing.list_templates())
        for template in templates:
            applied = self.run_op('routing.apply_template', template_id=template['id'])
            self.assertEqual((applied['created'], applied['rule']), (True, template))
        changes = {'id': 'later', 'window': {'start_hhmm': '23:30'}, 'actions': {'max_volume_pct': 25, 'notes': None}}
        later = self.run_op('routing.apply_template', template_id='late-night-spotify', overrides=changes)['rule']
        self.assertEqual(later['window'], {'start_hhmm': '23:30', 'end_hhmm': '07:00', 'days': None})
        self.assertEqual((later['actions']['max_volume_pct'], later['actions']['max_play_minutes']), (25, 90))
        self.assertNotIn('notes', later['actions'])
        self.failure('already_exists', 'routing.apply_template', template_id='late-night-spotify',
                     overrides={'id': 'later'}, replace=False)
        self.assertEqual(self.run_op('routing.get', id='later')['rule'], later)
        again = self.run_op('routing.apply_template', template_id='late-night-spotify', overrides={'id': 'later'})
        self.assertFalse(again['created'])
        self.assertEqual(again['rule']['actions']['max_volume_pct'], 35)

    def test_limit_and_damaged_file(self):
        for number in range(source_routing.MAX_RULES):
            self.run_op('routing.upsert', rule=rule(f'rule-{number}'))
        self.failure('storage_limit', 'routing.upsert', rule=rule('one-more'))
        path = self.private_file(source_routing.FILE_NAME, '{oops')
        for operation, args in (('list', {}), ('conflicts', {}), ('upsert', {'rule': rule()}), ('delete', {'id': 'a'})):
            self.failure('storage_invalid', f'routing.{operation}', **args)
        self.assertEqual(path.read_text(), '{oops')
        path.unlink()
        path.symlink_to(self.base / 'outside.json')
        self.failure('storage_invalid', 'routing.upsert', rule=rule())
        self.assertFalse((self.base / 'outside.json').exists())


class Target(Case):
    def test_store_and_read_curves(self):
        builtin = self.run_op('target.list')
        self.assertEqual((builtin['builtin_count'], builtin['custom_count']), (len(target_curves.BUILTIN_CURVES), 0))
        saved = self.run_op('target.upsert', curve=curve())
        self.assertTrue(saved['created'])
        self.assertEqual(stat.S_IMODE((self.root / target_curves.FILE_NAME).stat().st_mode), 0o600)
        for name in ('curve_id', 'id'):
            self.assertEqual(self.run_op('target.get', **{name: 'my-curve'})['curve'], saved['curve'])
        self.assertTrue(self.run_op('target.get', id='flat-reference')['curve']['builtin'])
        self.assertFalse(self.run_op('target.upsert', curve=curve(name='Renamed'))['created'])
        listed = self.run_op('target.list')
        self.assertEqual((listed['custom_count'], listed['curves'][-1]['name']), (1, 'Renamed'))
        deleted = self.run_op('target.delete', curve_id='my-curve')
        self.assertEqual((deleted['deleted'], deleted['curve_id']), (True, 'my-curve'))
        self.assertEqual(self.run_op('target.list'), builtin)

    def test_refusals(self):
        for name in target_curves.BUILTIN_IDS:
            self.failure('builtin_protected', 'target.delete', id=name)
            self.failure('builtin_protected', 'target.upsert', curve=curve(name))
        for operation in ('target.get', 'target.delete'):
            self.failure('not_found', operation, curve_id='absent')
            for args in ({}, {'curve_id': 'a', 'id': 'a'}, {'id': '../x'}):
                self.invalid(operation, **args)
        self.invalid('target.upsert')
        self.invalid('target.upsert', curve={'id': 'a', 'name': 'A'})
        self.invalid('target.upsert', curve=curve(points=[{'freq_hz': 20, 'db': 0}]))
        self.invalid('target.upsert', curve=curve(points=[{'freq_hz': 20, 'db': 0}, {'freq_hz': 90, 'db': 13}]))
        self.failure('invalid_request', 'target.upsert',
                     curve=curve(points=[{'freq_hz': 90, 'db': 0}, {'freq_hz': 20, 'db': 0}]))
        self.failure('invalid_request', 'target.upsert', curve=curve(name='mixer.local'))
        self.assertFalse((self.root / target_curves.FILE_NAME).exists())
        self.private_file(target_curves.FILE_NAME, '[]')
        self.failure('storage_invalid', 'target.list')

    def test_plan_only_cuts(self):
        self.run_op('target.upsert', curve=curve())
        files = sorted(os.listdir(self.root))
        measured = measurement((63, 8), (400, -9), (2500, 6))  # a dip as well, which must stay a dip
        plans = [self.run_op('target.synthesize', measurement=measured, **choice) for choice in (
            {'target_id': 'my-curve'}, {'target_curve': curve()}, {'target_id': 'harman-garage'})]
        self.assertEqual(plans[0], plans[1])
        for plan in plans:
            self.assertTrue(plan['bands'])
            self.assertIs(plan['applied'], False)
            self.assertEqual(len(plan['camilladsp_filters']), len(plan['bands']))
            for band, entry in zip(plan['bands'], plan['camilladsp_filters']):
                self.assertLessEqual(band['gain_db'], 0)
                self.assertEqual(entry, {'type': 'Biquad', 'parameters': {
                    'type': 'Peaking', 'freq': band['freq_hz'], 'gain': band['gain_db'], 'q': band['q']}})
            self.assertTrue(plan['safety_checks']['cut_only_verified'])
            self.assertTrue(plan['safety_checks']['limiter_preserved'])
            self.assertLess(plan['max_peak_after_db'], plan['max_peak_before_db'])
        self.assertEqual(sorted(os.listdir(self.root)), files)

    def test_tweeter_floor(self):
        measured = measurement((63, 8), (600, 8), (2500, 6))
        plan = self.run_op('target.synthesize', measurement=measured, target_id='flat-reference', tweeter_floor_hz=800)
        self.assertTrue(plan['bands'])
        self.assertTrue(all(band['freq_hz'] >= 800 for band in plan['bands']))
        self.assertEqual(plan['analysed_range_hz'][0], 800)

    def test_unsafe_options(self):
        good = {'measurement': measurement((63, 8)), 'target_id': 'flat-reference'}
        for unsafe in ({'max_cut_db': 3}, {'max_cut_db': 0}, {'max_cut_db': -12.5}, {'tweeter_floor_hz': 799.9},
                       {'tweeter_floor_hz': 0}, {'max_bands': 17}, {'q_range': [.1, 5]}):
            self.invalid('target.synthesize', **good, **unsafe)
            with mock.patch('garage_audio.agent_harness._valid', return_value=True):
                self.failure('invalid_request', 'target.synthesize', **good, **unsafe)
        self.invalid('target.synthesize', **good, max_boost_db=3)
        self.invalid('target.synthesize', **good, limiter=False)

    def test_a_bad_filter_never_leaves(self):
        good = {'measurement': measurement((63, 8)), 'target_id': 'flat-reference'}
        real = target_curves.synthesize_cut_only_peq
        for change in ({'gain': .1}, {'gain': math.nan}, {'freq': 799}, {'type': 'Highpass'}):
            def broken(*args, **options):
                plan = real(*args, **{**options, 'tweeter_floor_hz': None})
                plan['camilladsp_filters'][0]['parameters'].update({'freq': 900, **change})
                return plan
            with self.subTest(change), mock.patch.object(target_curves, 'synthesize_cut_only_peq', broken):
                self.failure('safety_violation', 'target.synthesize', **good, tweeter_floor_hz=800)

    def test_measurement_and_target_arguments(self):
        good = measurement((63, 8))
        self.invalid('target.synthesize', target_id='flat-reference')
        self.invalid('target.synthesize', measurement=good)
        self.invalid('target.synthesize', measurement=good, target_id='flat-reference', target_curve=curve())
        self.invalid('target.synthesize', measurement={'freqs_hz': [20, 30], 'db': [1, 2]}, target_id='flat-reference')
        point = {'freq_hz': 20, 'db': 1}
        for bands in ([], [point], [point, {'freq_hz': 30, 'db': 2}], [point, point, {'freq_hz': 30}]):
            self.invalid('target.synthesize', measurement={'bands': bands}, target_id='flat-reference')
        for points in ([], [point]):
            self.invalid('target.synthesize', measurement=good, target_curve=curve(points=points))
        self.failure('not_found', 'target.synthesize', measurement=good, target_id='absent')
        for bad in ({}, {**good, 'db': good['db'][:-1]}, {**good, 'freqs_hz': GRID[::-1]}):
            self.failure('invalid_request', 'target.synthesize', measurement=bad, target_id='flat-reference')

    def test_a_stored_snapshot_is_a_measurement(self):
        measured = measurement((63, 8))
        self.run_op('acoustic.record', label='Seat', bands=[
            {'freq_hz': freq, 'db': level} for freq, level in zip(measured['freqs_hz'], measured['db'])])
        snapshot = self.run_op('acoustic.history', include_bands=True)['snapshots'][0]
        plan = self.run_op('target.synthesize', measurement=snapshot, target_id='flat-reference')
        self.assertAlmostEqual(plan['bands'][0]['freq_hz'], 63, delta=3)


class Audit(Case):
    def plant(self):
        """Private values in a stored label, and in the name of a rule that breaks the play cap."""
        bands = [{'freq_hz': 100, 'db': 0}, {'freq_hz': 1000, 'db': 0}]
        self.run_op('acoustic.record', label=f'Seat at {PLANTED[0]}', bands=bands)
        broken = [rule(f'r{number}', name=f'Rule {text}', max_play_minutes=999) for number, text in enumerate(PLANTED)]
        return self.private_file(source_routing.FILE_NAME, json.dumps({'schema': 1, 'rules': broken}))

    def assertClean(self, text):
        for value in PLANTED:
            self.assertNotIn(value, text)
        self.assertNotIn(str(self.root), text)

    def test_generate(self):
        result = self.run_op('audit.generate')
        self.assertEqual((result['share_safe'], result['status'], result['score']), (True, 'pass', 100))
        self.assertEqual(result['report']['format'], audit_report.FORMAT)
        self.assertEqual(result['report']['generated_at'], '2027-01-15T08:00:00Z')
        self.assertTrue(result['markdown'].startswith('# Garage Audio audit report'))
        self.assertNotIn('markdown', self.run_op('audit.generate', include_markdown=False))
        self.assertFalse((self.root / AUDIT_DIRECTORY).exists())
        self.invalid('audit.generate', state_dir='/tmp')

    def test_generate_masks_private_values_and_reports_broken_limits(self):
        before = self.plant().read_bytes()
        result = self.run_op('audit.generate')
        self.assertClean(json.dumps(result))
        self.assertGreaterEqual(result['redactions_applied'], len(PLANTED) + 1)
        self.assertIn(audit_report.REDACTED, json.dumps(result['report']['domains']['acoustics']))
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['report']['finding_counts']['critical'], len(PLANTED))
        self.assertTrue(audit_report.is_share_safe(result['report'], result['markdown']))
        self.assertEqual((self.root / source_routing.FILE_NAME).read_bytes(), before)

    def test_a_report_that_is_not_share_safe_is_withheld(self):
        real = audit_report.generate_audit_report

        def flagged(*args, **options):
            report = real(*args, **options)
            report['domains']['sanitization']['share_safe'] = False
            return report

        def leaking(*args, **options):  # the report claims to be safe, and is not
            return {**real(*args, **options), 'nested': [{'deep': {PLANTED[0]: 'x'}}]}
        for broken in (flagged, leaking):
            with mock.patch.object(audit_report, 'generate_audit_report', broken):
                for operation in ('audit.generate', 'audit.export'):
                    self.assertClean(self.failure('report_not_share_safe', operation))
        self.assertFalse((self.root / AUDIT_DIRECTORY).exists())

    def test_export(self):
        self.plant()
        result = self.run_op('audit.export')
        names = ['audit-report-20270115T080000Z.json', 'audit-report-20270115T080000Z.md']
        self.assertEqual([item['name'] for item in result['files']], names)
        self.assertEqual((result['directory'], result['share_safe']), (AUDIT_DIRECTORY, True))
        self.assertClean(json.dumps(result))
        folder = self.root / AUDIT_DIRECTORY
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertEqual(sorted(os.listdir(folder)), names)  # and no temporary file
        for item in result['files']:
            path = folder / item['name']
            self.assertEqual((stat.S_IMODE(path.stat().st_mode), path.stat().st_size), (0o600, item['bytes']))
            self.assertClean(path.read_text())
        generated = self.run_op('audit.generate')
        self.assertEqual(json.loads((folder / names[0]).read_text()), generated['report'])
        self.assertEqual((folder / names[1]).read_text(), generated['markdown'])

    def test_export_formats_and_overwrite(self):
        folder = self.root / AUDIT_DIRECTORY
        self.run_op('audit.export', format='json', filename='weekly')
        self.assertEqual(os.listdir(folder), ['weekly.json'])
        # Refused as a whole: the Markdown file is not written either.
        self.failure('already_exists', 'audit.export', filename='weekly')
        self.assertEqual(os.listdir(folder), ['weekly.json'])
        self.run_op('audit.export', format='markdown', filename='weekly')
        (folder / 'weekly.json').write_text('old')
        self.run_op('audit.export', filename='weekly', overwrite=True)
        self.assertEqual(json.loads((folder / 'weekly.json').read_text())['status'], 'pass')
        self.assertEqual(sorted(os.listdir(folder)), ['weekly.json', 'weekly.md'])
        with mock.patch('garage_audio.agent_harness.MAX_AUDIT_FILES', 2):
            self.failure('storage_limit', 'audit.export', filename='other', format='json')
            self.run_op('audit.export', filename='weekly', overwrite=True)

    def test_export_is_atomic(self):
        self.run_op('audit.export', filename='weekly', format='json')
        path = self.root / AUDIT_DIRECTORY / 'weekly.json'
        before = path.read_bytes()
        with mock.patch('garage_audio.private_records.os.replace', side_effect=OSError('disk')):
            self.failure('storage_invalid', 'audit.export', filename='weekly', format='json', overwrite=True)
        self.assertEqual((path.read_bytes(), os.listdir(path.parent)), (before, ['weekly.json']))

    def test_export_refuses_every_path(self):
        for name in ('../x', '..', '.', 'a/b', '/tmp/x', str(self.base / 'x'), 'a\\b', 'x\x00', 'x\n', '', '~',
                     '.hidden', 'x.json', '-x', 'x' * 65, 5, None):
            self.invalid('audit.export', filename=name)
        for args in ({'path': '/tmp/x'}, {'output_path': 'x'}, {'format': 'html'}, {'overwrite': 'yes'}):
            self.invalid('audit.export', **args)
        self.assertFalse((self.root / AUDIT_DIRECTORY).exists())

    def test_export_follows_no_link(self):
        outside = self.base / 'outside'
        outside.mkdir(mode=0o700)
        folder = self.root / AUDIT_DIRECTORY
        folder.symlink_to(outside)
        self.failure('storage_invalid', 'audit.export', filename='weekly')
        self.assertEqual(os.listdir(outside), [])
        folder.unlink()
        folder.mkdir(mode=0o700)
        victim = outside / 'victim'
        victim.write_text('keep')
        victim.chmod(0o600)
        for make in (os.symlink, os.link):
            make(victim, folder / 'weekly.json')
            for overwrite in (False, True):
                self.failure('storage_invalid', 'audit.export', filename='weekly', overwrite=overwrite)
            self.assertEqual((victim.read_text(), os.listdir(folder)), ('keep', ['weekly.json']))
            (folder / 'weekly.json').unlink()
        folder.chmod(0o755)
        self.failure('storage_invalid', 'audit.export', filename='weekly')


if __name__ == '__main__':
    unittest.main()
