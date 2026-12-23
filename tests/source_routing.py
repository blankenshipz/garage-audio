"""Source-aware routing rules: validation, storage, templates, windows, evaluation, conflicts and the command.

Standard library only, on temporary directories. No device, sound or network. Every address, name and
token below is made up; the addresses come from the ranges reserved for documentation.
"""
import contextlib
import datetime
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock

from garage_audio import cli, private_records
from garage_audio import source_routing as sr

WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri']
PRIVATE = {
    'IPv4': '192.0.2.44',
    'IPv6': '2001:db8::77',
    'tailnet name': 'box.tail99.ts.net',
    'Linux home': '/home/someone',
    'Linux home file': '/home/someone/music',
    'macOS home': '/' + 'Users/someone',
    'macOS home file': '/' + 'Users/someone/Music',
    # Joined here, so that no secret scanner takes this file for a leak.
    'API key': 'sk-' + 'planted0' * 3,
    'GitHub token': 'ghp_' + 'Planted0' * 5,
    'chat token': 'xoxb-' + 'planted0' * 2,
    'bearer token': 'Bearer ' + 'planted0' * 3,
    'credential': 'password=' + 'planted0',
    'e-mail address': 'planted@example.com',
}


def rule(identifier='evening', source='spotify', priority=100, window=None, enabled=True, **actions):
    """A rule; ``window`` is (start, end) or (start, end, days)."""
    if window is not None:
        window = dict(zip(sr.WINDOW_FIELDS, (*window, None)[:3]))
    return {'id': identifier, 'name': identifier.title(), 'enabled': enabled, 'priority': priority,
            'source': source, 'window': window, 'actions': actions or {'max_volume_pct': 50}}


class Base(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.state = self.base / 'state'
        self.path = self.state / 'source-routing.json'

    def save(self, *rules):
        for item in rules:
            sr.upsert_rule(self.state, item)

    def refused(self, function, *args, code='invalid_rule', field='', **kwargs):
        with self.assertRaises(sr.RoutingError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertIn(field, str(caught.exception))
        return str(caught.exception)

    def evaluate(self, source='spotify', at='12:00', day='mon', **options):
        return sr.evaluate_source(self.state, source, at, day, **options)

    def winner(self, *args, **options):
        found = self.evaluate(*args, **options)['winning_rule']
        return found and found['id']


class Validation(Base):
    def test_sources(self):
        self.assertEqual(sr.CANONICAL_SOURCES, ('spotify', 'airplay', 'music_assistant', 'line_in', 'optical',
                                                'bluetooth', 'any'))
        for source in sr.CANONICAL_SOURCES:
            for given in (source, source.upper(), f'  {source.title()} '):
                self.assertEqual(sr.validate_rule(rule(source=given))['source'], source)
        for source in ('', 'tidal', 'line in', 'line-in', None, 3, ['spotify']):
            with self.subTest(source=source):
                self.refused(sr.validate_rule, rule(source=source), field='source')
                self.refused(self.evaluate, source, field='source')

    def test_priority(self):
        for priority in (1, 1000):
            self.assertEqual(sr.validate_rule(rule(priority=priority))['priority'], priority)
        for priority in (0, -1, 1001, 1.0, '5', True, None):
            with self.subTest(priority=priority):
                self.refused(sr.validate_rule, rule(priority=priority), field='priority')

    def test_slugs(self):
        for slug in ('a', '7', 'late-night_2', 'a' * 64):
            self.assertEqual(sr.validate_rule(rule(slug))['id'], slug)
        bad = ('', '-a', '_a', 'Upper', 'a b', 'a.b', '../a', 'a/b', 'a\n', 'é')
        for slug in (*bad, 'a' * 65, None, 5):
            with self.subTest(slug=slug):
                self.refused(sr.validate_rule, {**rule(), 'id': slug}, field='id')
        for slug in (*bad, 'a' * 41, 5):
            with self.subTest(scene=slug):
                self.refused(sr.validate_rule, rule(scene_id=slug), field='actions.scene_id')

    def test_unknown_and_missing_fields(self):
        base = rule(window=('08:00', '10:00'))
        for changed in ({**base, 'volume': 3}, {**base, 'window': {**base['window'], 'zone': 'UTC'}},
                        {**base, 'actions': {'max_volume_pct': 5, 'boost_db': 3}}):
            self.refused(sr.validate_rule, changed, field='unknown field')
        for field in ('id', 'name', 'source', 'actions'):
            self.refused(sr.validate_rule, {k: v for k, v in base.items() if k != field}, field=f'missing {field}')
        for value in (None, [], 'rule', 1):
            self.refused(sr.validate_rule, value, field='must be an object')

    def test_empty_actions(self):
        for actions in ({}, {'scene_id': None}, dict.fromkeys(sr.ACTION_FIELDS)):
            self.refused(sr.validate_rule, {**rule(), 'actions': actions}, field='at least one')
        for actions in (None, [], 'quiet'):
            self.refused(sr.validate_rule, {**rule(), 'actions': actions}, field='actions')

    def test_defaults_and_normalization(self):
        given = {'id': 'a', 'name': '  Quiet  ', 'source': 'any', 'actions': {'scene_id': 'night', 'notes': None}}
        self.assertEqual(sr.validate_rule(given), {
            'id': 'a', 'name': 'Quiet', 'enabled': True, 'priority': 100, 'source': 'any', 'window': None,
            'actions': {'scene_id': 'night'}})
        self.assertEqual(given['name'], '  Quiet  ')
        for enabled in (1, 'true', None):
            self.refused(sr.validate_rule, {**rule(), 'enabled': enabled}, field='enabled')

    def test_texts(self):
        for field, limit in (('name', 120), ('notes', 240)):
            def build(text):
                return {**rule(), 'name': text} if field == 'name' else rule(notes=text)
            sr.validate_rule(build('é' * limit))
            for text in ('', '  ', 'é' * (limit + 1), 'a\x1b[31m', 'a\u202eb', 5):
                with self.subTest(field=field, text=text):
                    self.refused(sr.validate_rule, build(text), field=field)


class SafetyBounds(Base):
    def test_trim_only_cuts(self):
        for trim in (-24, -24.0, -6, -.5, 0, 0.0):
            self.assertEqual(sr.validate_rule(rule(cut_only_trim_db=trim))['actions']['cut_only_trim_db'], trim)
        zero = sr.validate_rule(rule(cut_only_trim_db=-0.0))['actions']['cut_only_trim_db']
        self.assertEqual(str(zero), '0.0')
        for trim in (.5, 1e-9, -24.5, -24.0001, float('nan'), float('inf'), float('-inf'), '-3', True, False):
            with self.subTest(trim=trim):
                self.refused(sr.validate_rule, rule(cut_only_trim_db=trim), field='actions.cut_only_trim_db')

    def test_whole_number_limits(self):
        for field, low, high in (('max_play_minutes', 1, 240), ('max_volume_pct', 1, 100),
                                 ('default_volume_pct', 1, 100)):
            for value in (low, high):
                self.assertEqual(sr.validate_rule(rule(**{field: value}))['actions'], {field: value})
            for value in (low - 1, high + 1, -5, 30.0, '30', True, float('nan'), float('inf')):
                with self.subTest(field=field, value=value):
                    self.refused(sr.validate_rule, rule(**{field: value}), field=f'actions.{field}')

    def test_default_volume_is_not_above_the_maximum(self):
        sr.validate_rule(rule(default_volume_pct=40, max_volume_pct=40))
        self.refused(sr.validate_rule, rule(default_volume_pct=41, max_volume_pct=40),
                     field='actions.default_volume_pct')

    def test_a_refused_rule_is_not_stored(self):
        self.save(rule())
        before = self.path.read_bytes()
        self.refused(sr.upsert_rule, self.state, rule(cut_only_trim_db=.5))
        self.assertEqual(self.path.read_bytes(), before)


class Hygiene(Base):
    def test_private_values_are_refused_and_not_repeated(self):
        for label, value in PRIVATE.items():
            for field, changed in (('name', {**rule(), 'name': f'At {value} now'}),
                                   ('notes', rule(notes=f'At {value} now')),
                                   ('id', {**rule(), 'id': value}),
                                   ('source', rule(source=value)),
                                   ('scene_id', rule(scene_id=value)),
                                   ('rule', {**rule(), value: 1}),
                                   ('window', {**rule(), 'window': {'start_hhmm': value, 'end_hhmm': '10:00'}}),
                                   ('window', {**rule(), 'window': {'start_hhmm': '09:00', 'end_hhmm': '10:00',
                                                                    'days': [value]}}),
                                   ('actions', {**rule(), 'actions': {value: 1}})):
                with self.subTest(label=label, field=field):
                    message = self.refused(sr.upsert_rule, self.state, changed, field=field)
                    self.assertNotIn(value, message)
        self.assertFalse(self.path.exists())

    def test_random_text_is_not_an_id(self):
        self.refused(sr.validate_rule, rule('0a1b2c3d' * 4), field='id')

    def test_ordinary_text_is_accepted(self):
        for text in ('Weekdays 08:00-18:00', 'Vinyl, side A/B', 'Version 1.2.3', 'At -6 dB & 50%'):
            self.assertEqual(sr.validate_rule(rule(notes=text))['actions']['notes'], text)

    def test_templates_are_clean(self):
        for template in sr.list_templates():
            self.assertEqual(sr._private(json.dumps(template)), [])


class Storage(Base):
    def test_file_is_private_and_alone(self):
        old = os.umask(0)
        try:
            self.save(rule('a'), rule('b'), rule('a', priority=5))
        finally:
            os.umask(old)
        sr.set_rule_enabled(self.state, 'a', False)
        sr.delete_rule(self.state, 'b')
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        self.assertEqual([item.name for item in self.state.iterdir()], ['source-routing.json'])
        data = json.loads(self.path.read_text())
        self.assertEqual((data['schema'], [item['id'] for item in data['rules']]), (1, ['a']))

    def test_a_failed_write_keeps_the_old_file(self):
        self.save(rule('a'))
        before = self.path.read_bytes()
        with mock.patch.object(private_records.os, 'replace', side_effect=OSError('planted')):
            with self.assertRaises(OSError):
                self.save(rule('b'))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([item.name for item in self.state.iterdir()], ['source-routing.json'])

    def test_rule_limit(self):
        self.assertEqual(sr.MAX_RULES, 32)
        self.save(*(rule(f'r{number:02}') for number in range(32)))
        self.refused(sr.upsert_rule, self.state, rule('one-more'), code='rule_limit')
        self.assertIsNone(sr.get_rule(self.state, 'one-more'))
        self.save(rule('r05', priority=1))
        self.assertEqual(len(sr.list_rules(self.state)), 32)
        self.assertEqual(sr.get_rule(self.state, 'r05')['priority'], 1)
        sr.delete_rule(self.state, 'r00')
        self.save(rule('one-more'))
        self.assertEqual(len(sr.list_rules(self.state)), 32)

    def test_crud(self):
        self.assertEqual(sr.list_rules(self.state), [])
        self.assertIsNone(sr.get_rule(self.state, 'a'))
        self.assertFalse(self.state.exists())  # reading creates nothing
        self.save(rule('c', priority=20), rule('b', priority=20), rule('z', priority=1), rule('a', priority=300))
        self.assertEqual([item['id'] for item in sr.list_rules(self.state)], ['z', 'b', 'c', 'a'])
        replaced = sr.upsert_rule(self.state, rule('b', 'optical', 400, scene_id='night'))
        self.assertEqual(sr.get_rule(self.state, 'b'), replaced)
        self.assertEqual(replaced['actions'], {'scene_id': 'night'})  # as a whole, not merged
        self.assertEqual([item['id'] for item in sr.list_rules(self.state)], ['z', 'c', 'a', 'b'])
        for enabled in (False, False, True):
            self.assertIs(sr.set_rule_enabled(self.state, 'b', enabled)['enabled'], enabled)
            self.assertEqual(sr.get_rule(self.state, 'b'), {**replaced, 'enabled': enabled})
        self.refused(sr.set_rule_enabled, self.state, 'b', 1, field='enabled')
        self.assertEqual(sr.delete_rule(self.state, 'b'), replaced)
        self.assertEqual([item['id'] for item in sr.list_rules(self.state)], ['z', 'c', 'a'])

    def test_rule_not_found(self):
        for prepare in (lambda: None, lambda: self.save(rule('a'))):  # without and with a state directory
            prepare()
            for call in (lambda: sr.delete_rule(self.state, 'gone'),
                         lambda: sr.set_rule_enabled(self.state, 'gone', True)):
                with self.assertRaises(sr.RuleNotFound) as caught:
                    call()
                self.assertEqual((str(caught.exception), caught.exception.code),
                                 ('There is no rule gone', 'rule_not_found'))
        with self.assertRaises(sr.RuleNotFound) as caught:
            sr.delete_rule(self.state, PRIVATE['Linux home'])
        self.assertEqual(str(caught.exception), 'There is no such rule')

    def test_an_invalid_file_is_left_alone(self):
        self.save(rule('a'))
        good = json.loads(self.path.read_text())
        item = good['rules'][0]
        for data in (b'{', b'[]', json.dumps({**good, 'schema': 2}).encode(), json.dumps({**good, 'more': 1}).encode(),
                     json.dumps({**good, 'rules': [item, item]}).encode(),
                     json.dumps({**good, 'rules': [{**item, 'id': f'r{n}'} for n in range(33)]}).encode(),
                     json.dumps({**good, 'rules': [{**item, 'actions': {'cut_only_trim_db': 3}}]}).encode(),
                     b' ' * (sr.MAX_BYTES + 1)):
            with self.subTest(data=data[:60]):
                self.path.write_bytes(data)
                self.refused(sr.list_rules, self.state, code='rules_unreadable')
                self.refused(sr.upsert_rule, self.state, rule('b'), code='rules_unreadable')
                self.assertEqual(self.path.read_bytes(), data)

    def test_an_exposed_or_linked_file_is_refused(self):
        self.save(rule('a'))
        self.path.chmod(0o644)
        self.refused(sr.list_rules, self.state, code='rules_unreadable')
        self.path.chmod(0o600)
        self.path.rename(self.base / 'elsewhere.json')
        self.path.symlink_to(self.base / 'elsewhere.json')
        self.refused(sr.upsert_rule, self.state, rule('b'), code='rules_unreadable')
        self.assertTrue(self.path.is_symlink())

    def test_another_writer(self):
        self.save(rule('a'))
        with sr._directory(self.state) as fd, mock.patch.object(sr.time, 'sleep'):
            sr._lock(fd)
            self.refused(sr.upsert_rule, self.state, rule('b'), code='state_busy')
        self.save(rule('b'))


class Templates(Base):
    IDS = ['late-night-spotify', 'vinyl-reference', 'tv-speech-clarity', 'daytime-workshop']

    def test_list_and_get(self):
        templates = sr.list_templates()
        self.assertEqual([item['id'] for item in templates], self.IDS)
        for template in templates:
            self.assertEqual(sr.validate_rule(template), template)
            self.assertEqual(sr.get_template(template['id']), template)
        templates[0]['actions']['max_volume_pct'] = 100  # a copy
        self.assertEqual(sr.get_template(self.IDS[0])['actions']['max_volume_pct'], 35)
        with self.assertRaises(sr.RuleNotFound):
            sr.get_template('gone')

    def test_install(self):
        for identifier in self.IDS:
            self.assertEqual(sr.install_template(self.state, identifier), sr.get_template(identifier))
        self.assertEqual(len(sr.list_rules(self.state)), 4)
        self.assertEqual(sr.scene_warnings(self.state, sr.list_rules(self.state)), [])
        with self.assertRaises(sr.RuleNotFound):
            sr.install_template(self.state, 'gone')

    def test_install_with_overrides(self):
        template = sr.get_template('late-night-spotify')
        saved = sr.install_template(self.state, 'late-night-spotify', {
            'id': 'weekend', 'priority': 5, 'window': {'days': ['sat', 'fri']},
            'actions': {'max_volume_pct': 25, 'notes': None}})
        self.assertEqual(saved, {
            **template, 'id': 'weekend', 'priority': 5, 'window': {**template['window'], 'days': ['fri', 'sat']},
            'actions': {**{k: v for k, v in template['actions'].items() if k != 'notes'}, 'max_volume_pct': 25}})
        self.assertEqual(sr.list_rules(self.state), [saved])
        self.assertEqual(sr.get_template('late-night-spotify'), template)
        self.assertIsNone(sr.install_template(self.state, 'late-night-spotify', {'window': None})['window'])

    def test_overrides_are_validated(self):
        for overrides in ({'actions': {'max_volume_pct': 10}},  # below the default volume of the template
                          {'actions': {'cut_only_trim_db': 1}}, {'colour': 'red'}, {'source': 'tidal'}, []):
            with self.subTest(overrides=overrides):
                self.refused(sr.install_template, self.state, 'late-night-spotify', overrides)
        self.assertEqual(sr.list_rules(self.state), [])


class Windows(Base):
    def matches(self, window, *moments):
        self.save(rule('w', window=window))
        return [self.winner('spotify', at, day) == 'w' for day, at in moments]

    def test_daytime(self):
        self.assertEqual(self.matches(('08:00', '18:00'), ('mon', '07:59'), ('mon', '08:00'), ('sun', '17:59'),
                                      ('mon', '18:00')), [False, True, True, False])

    def test_overnight(self):
        self.assertEqual(self.matches(('22:00', '07:00'), ('mon', '21:59'), ('mon', '22:00'), ('mon', '23:59'),
                                      ('tue', '00:00'), ('tue', '06:59'), ('tue', '07:00'), ('tue', '12:00')),
                         [False, True, True, True, True, False, False])

    def test_until_midnight(self):
        self.assertEqual(self.matches(('22:00', '00:00', ['fri']), ('fri', '23:59'), ('sat', '00:00')), [True, False])

    def test_days(self):
        self.assertEqual(self.matches(('08:00', '18:00', WEEKDAYS), ('fri', '12:00'), ('sat', '12:00'),
                                      ('sun', '12:00'), ('mon', '12:00')), [True, False, False, True])

    def test_overnight_days_name_the_start(self):
        self.assertEqual(self.matches(('22:00', '07:00', ['fri']), ('fri', '02:00'), ('fri', '22:00'),
                                      ('sat', '02:00'), ('sat', '06:59'), ('sat', '07:00'), ('sat', '22:00'),
                                      ('sun', '02:00')), [False, True, True, True, False, False, False])

    def test_sunday_night_continues_on_monday(self):
        self.assertEqual(self.matches(('22:00', '07:00', ['sun']), ('sun', '23:00'), ('mon', '02:00'),
                                      ('sun', '02:00'), ('tue', '02:00')), [True, True, False, False])

    def test_invalid(self):
        for value in ('24:00', '7:00', '07:60', '0700', '07:00:00', ' 07:00', '07:00\n', '٠٧:٠٠', '', None, 700):
            with self.subTest(value=value):
                self.refused(sr.validate_rule, rule(window=(value, '12:01')), field='window.start_hhmm')
                self.refused(sr.validate_rule, rule(window=('12:01', value)), field='window.end_hhmm')
                if value is not None:  # None means now
                    self.refused(self.evaluate, at=value, field='at_time')
        self.refused(sr.validate_rule, rule(window=('09:00', '09:00')), field='must differ')
        self.refused(sr.validate_rule, {**rule(), 'window': {'start_hhmm': '09:00'}}, field='window.end_hhmm')
        for days in ([], 'fri', ['friday'], [4], [None]):
            with self.subTest(days=days):
                self.refused(sr.validate_rule, rule(window=('09:00', '10:00', days)), field='window.days')
        self.refused(self.evaluate, day='someday', field='day')

    def test_days_are_normalized(self):
        saved = sr.validate_rule(rule(window=('09:00', '10:00', ['SUN', ' mon ', 'sun'])))
        self.assertEqual(saved['window']['days'], ['mon', 'sun'])

    def test_datetime_supplies_time_and_day(self):
        self.save(rule('w', window=('22:00', '07:00', ['fri'])))
        saturday = datetime.datetime(2024, 1, 6, 2, 0)
        result = sr.evaluate_source(self.state, 'spotify', saturday)
        self.assertEqual((result['day'], result['at_time'], result['winning_rule']['id']), ('sat', '02:00', 'w'))
        self.assertEqual(self.winner(at=datetime.time(2, 0), day='sat'), 'w')

    def test_default_is_now(self):
        class Clock(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2024, 1, 6, 2, 0)
        with mock.patch.object(sr.datetime, 'datetime', Clock):
            result = sr.evaluate_source(self.state, 'any')
            self.assertEqual((result['day'], result['at_time']), ('sat', '02:00'))
            self.assertEqual(sr.simulate_matrix(self.state)['day'], 'sat')


class Evaluation(Base):
    def test_no_rule(self):
        result = self.evaluate()
        self.assertEqual((result['matched_rules'], result['winning_rule'], result['effective_actions'],
                          result['safety_clamps']), ([], None, {}, []))
        self.assertIn('No enabled rule', result['explanation'])

    def test_priority_then_id(self):
        self.save(rule('b', priority=20), rule('c', priority=10), rule('a', priority=20))
        self.assertEqual([item['id'] for item in self.evaluate()['matched_rules']], ['c', 'a', 'b'])
        self.assertEqual(self.winner(), 'c')
        sr.delete_rule(self.state, 'c')
        self.assertEqual(self.winner(), 'a')
        self.assertEqual(self.evaluate(), self.evaluate())

    def test_any(self):
        self.save(rule('all', 'any', 50), rule('mine', 'spotify', 60), rule('other', 'airplay', 1))
        self.assertEqual([item['id'] for item in self.evaluate()['matched_rules']], ['all', 'mine'])
        self.assertEqual([item['id'] for item in self.evaluate('optical')['matched_rules']], ['all'])
        self.assertEqual([item['id'] for item in self.evaluate('any')['matched_rules']], ['all'])
        self.assertEqual(self.evaluate(' Spotify ')['source'], 'spotify')

    def three(self):
        self.save(rule('win', priority=1, scene_id='night', max_volume_pct=80, default_volume_pct=60,
                       max_play_minutes=30),
                  rule('mid', 'any', 2, scene_id='reference', max_volume_pct=40, default_volume_pct=10,
                       max_play_minutes=120, cut_only_trim_db=-3),
                  rule('low', priority=3, max_volume_pct=50, max_play_minutes=45, cut_only_trim_db=-9))

    def test_the_strictest_caps_win(self):
        self.three()
        result = self.evaluate()
        self.assertEqual(result['winning_rule']['id'], 'win')
        self.assertEqual(result['effective_actions'], {
            'scene_id': 'night', 'max_volume_pct': 40, 'default_volume_pct': 40, 'max_play_minutes': 30,
            'cut_only_trim_db': -9.0})
        self.assertEqual([(c['field'], c['from'], c['to'], c['rule_ids']) for c in result['safety_clamps']],
                         [('max_volume_pct', 80, 40, ['mid']), ('default_volume_pct', 60, 40, ['mid']),
                          ('cut_only_trim_db', None, -9.0, ['low'])])
        self.assertIn('max_volume_pct is 40 instead of 80 because of mid', result['explanation'])
        self.assertEqual(result['winning_rule']['actions']['max_volume_pct'], 80)  # the rule itself is unchanged

    def test_without_merging(self):
        self.three()
        result = self.evaluate(merge_safety_caps=False)
        self.assertEqual(result['effective_actions'], sr.get_rule(self.state, 'win')['actions'])
        self.assertEqual((result['safety_clamps'], len(result['matched_rules'])), ([], 3))
        self.refused(self.evaluate, merge_safety_caps='no', field='merge_safety_caps')

    def test_default_volume_is_clamped_to_a_limit_of_another_rule(self):
        self.save(rule('win', priority=1, default_volume_pct=60), rule('cap', 'any', 2, max_volume_pct=25))
        self.assertEqual(self.evaluate()['effective_actions'], {'max_volume_pct': 25, 'default_volume_pct': 25})

    def test_looser_caps_change_nothing(self):
        self.save(rule('win', priority=1, max_volume_pct=20), rule('loose', priority=2, max_volume_pct=90))
        result = self.evaluate()
        self.assertEqual((result['effective_actions'], result['safety_clamps']), ({'max_volume_pct': 20}, []))

    def test_only_matching_rules_add_caps(self):
        self.save(rule('win', priority=1, max_volume_pct=80), rule('off', enabled=False, max_volume_pct=5),
                  rule('night', window=('22:00', '07:00'), max_volume_pct=10),
                  rule('tv', 'optical', max_volume_pct=15))
        self.assertEqual(self.evaluate()['effective_actions'], {'max_volume_pct': 80})
        self.assertEqual(self.evaluate(at='23:00')['effective_actions'], {'max_volume_pct': 10})

    def test_disabled_rules_are_ignored(self):
        self.save(rule('a', priority=1), rule('b', priority=2))
        sr.set_rule_enabled(self.state, 'a', False)
        self.assertEqual([item['id'] for item in self.evaluate()['matched_rules']], ['b'])
        sr.set_rule_enabled(self.state, 'a', True)
        self.assertEqual(self.winner(), 'a')


class Conflicts(Base):
    def found(self, *rules):
        self.save(*rules)
        report = sr.detect_conflicts(self.state)
        self.assertEqual(report['conflict_count'], len(report['conflicts']))
        for item in report['conflicts']:
            self.assertEqual(item['rule_ids'], [item['higher_rule_id'], item['lower_rule_id']])
            self.assertTrue(item['summary'] and item['recommendation'])
        return [(item['kind'], item['severity'], *item['rule_ids']) for item in report['conflicts']]

    def test_none(self):
        self.assertEqual(sr.detect_conflicts(self.state),
                         {'rule_count': 0, 'enabled_count': 0, 'conflict_count': 0, 'conflicts': []})

    def test_tie(self):
        self.assertEqual(self.found(rule('b', max_volume_pct=30), rule('a', 'any', max_volume_pct=40)),
                         [('priority_tie', 'warning', 'a', 'b')])

    def test_tie_with_the_same_actions(self):
        self.assertEqual(self.found(rule('a'), rule('b')), [('priority_tie', 'info', 'a', 'b')])

    def test_tie_on_partly_overlapping_windows(self):
        self.assertEqual(self.found(rule('a', window=('22:00', '07:00', ['fri']), max_volume_pct=9),
                                    rule('b', window=('06:00', '09:00', ['sat']))),
                         [('priority_tie', 'warning', 'a', 'b')])

    def test_any_shadows_a_source(self):
        self.assertEqual(self.found(rule('all', 'any', 10), rule('mine', 'spotify', 20)),
                         [('shadowed_rule', 'warning', 'all', 'mine')])
        self.assertEqual(sr.detect_conflicts(self.state)['conflicts'][0]['sources'], ['any', 'spotify'])

    def test_always_shadows_a_window(self):
        self.assertEqual(self.found(rule('always', priority=10), rule('night', priority=20, window=('22:00', '07:00'))),
                         [('shadowed_rule', 'warning', 'always', 'night')])

    def test_a_wider_window_shadows_a_narrower_one(self):
        self.assertEqual(self.found(rule('wide', priority=1, window=('20:00', '09:00')),
                                    rule('narrow', priority=2, window=('01:00', '05:00', ['sat']))),
                         [('shadowed_rule', 'warning', 'wide', 'narrow')])

    def test_no_conflict(self):
        cases = {
            'adjacent windows': (rule('a', window=('08:00', '12:00')), rule('b', window=('12:00', '18:00'))),
            'other days': (rule('a', window=('08:00', '12:00', ['mon'])), rule('b', window=('08:00', '12:00', ['tue']))),
            'night before': (rule('a', window=('22:00', '07:00', ['fri'])),
                             rule('b', window=('01:00', '05:00', ['fri']))),
            'other sources': (rule('a', 'spotify'), rule('b', 'airplay')),
            'disabled': (rule('a', enabled=False), rule('b')),
            'disabled shadow': (rule('a', 'any', 1, enabled=False), rule('b', priority=2)),
            'exception before the general rule': (rule('a', 'spotify', 1), rule('b', 'any', 2)),
            'window before the general rule': (rule('a', priority=1, window=('22:00', '07:00')), rule('b', priority=2)),
        }
        for name, rules in cases.items():
            with self.subTest(name):
                self.assertEqual(self.found(*rules), [])


class Simulation(Base):
    def test_defaults(self):
        self.save(rule('night', 'any', 10, ('22:00', '07:00'), max_volume_pct=20))
        report = sr.simulate_matrix(self.state, day='mon')
        self.assertEqual(report['sources'], ['spotify', 'airplay', 'music_assistant', 'line_in', 'optical', 'bluetooth'])
        self.assertEqual(report['times'], ['08:00', '13:00', '19:00', '23:00'])
        self.assertEqual([(cell['source'], cell['time']) for cell in report['matrix']],
                         [(source, at) for source in report['sources'] for at in report['times']])
        for cell in report['matrix']:
            expected = ('night', 20) if cell['time'] == '23:00' else (None, None)
            self.assertEqual((cell['winning_rule_id'], cell['max_volume_pct']), expected)

    def test_custom_and_unchanged_store(self):
        self.save(rule('fri', priority=1, window=('22:00', '07:00', ['fri']), max_volume_pct=60),
                  rule('cap', 'any', 2, max_volume_pct=30))
        before = self.path.read_bytes()
        options = {'sources': ['Spotify', 'any', 'spotify'], 'times': ['02:00', '12:00'], 'day': 'SAT'}
        report = sr.simulate_matrix(self.state, **options)
        self.assertEqual((report['day'], report['sources']), ('sat', ['spotify', 'any']))
        self.assertEqual([(cell['winning_rule_id'], cell['max_volume_pct'], len(cell['safety_clamps']))
                          for cell in report['matrix']],
                         [('fri', 30, 1), ('cap', 30, 0), ('cap', 30, 0), ('cap', 30, 0)])
        loose = sr.simulate_matrix(self.state, **options, merge_safety_caps=False)
        self.assertEqual(loose['matrix'][0]['max_volume_pct'], 60)
        self.assertEqual(self.path.read_bytes(), before)

    def test_agrees_with_evaluate(self):
        for identifier in Templates.IDS:
            sr.install_template(self.state, identifier)
        for cell in sr.simulate_matrix(self.state, day='wed')['matrix']:
            result = self.evaluate(cell['source'], cell['time'], 'wed')
            self.assertEqual(cell['winning_rule_id'], (result['winning_rule'] or {}).get('id'))
            self.assertEqual(cell['max_volume_pct'], result['effective_actions'].get('max_volume_pct'))

    def test_invalid(self):
        for options in ({'sources': []}, {'sources': 'spotify'}, {'sources': ['tidal']}, {'times': []},
                        {'times': ['25:00']}, {'day': 'x'}, {'merge_safety_caps': 1}):
            with self.subTest(options=options):
                self.refused(sr.simulate_matrix, self.state, **options)


class Command(Base):
    def run_cli(self, action, *args, state=True):
        out, err = io.StringIO(), io.StringIO()
        where = ('--state-dir', self.state) if state and action != 'templates' else ()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['routing', *map(str, (action, *args, *where))])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def report(self, *args, code=0):
        status, out, err = self.run_cli(*args, '--json')
        self.assertEqual((status, err), (code, ''), out)
        report = json.loads(out)
        self.assertIs(report['ok'], code == 0)
        return report if code == 0 else report['error']

    def text(self, *args):
        status, out, err = self.run_cli(*args)
        self.assertEqual((status, err), (0, ''))
        return out

    def rule_file(self, value):
        path = self.base / 'rule.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    ADD = ('--id', 'night', '--name', 'Night', '--source', 'spotify', '--priority', 7, '--window-start', '22:00',
           '--window-end', '07:00', '--days', 'fri, sat', '--scene', 'late_night', '--max-volume', 30,
           '--default-volume', 20, '--max-play-minutes', 60, '--cut-only-trim-db=-4.5', '--notes', 'Quiet')

    def test_templates(self):
        self.assertEqual(self.report('templates')['templates'], sr.list_templates())
        text = self.text('templates')
        for identifier in Templates.IDS:
            self.assertIn(identifier, text)

    def test_add_and_list(self):
        self.assertEqual(self.report('list'), {'ok': True, 'rule_count': 0, 'rules': [], 'warnings': []})
        self.assertIn('no routing rules', self.text('list'))
        report = self.report('add', *self.ADD)
        expected = rule('night', priority=7, window=('22:00', '07:00', ['fri', 'sat']), scene_id='late_night',
                        max_volume_pct=30, default_volume_pct=20, max_play_minutes=60, cut_only_trim_db=-4.5,
                        notes='Quiet')
        self.assertEqual((report['created'], report['rule'], report['warnings']), (True, expected, []))
        self.assertEqual(self.report('list')['rules'], [expected])
        text = self.text('list')
        for part in ('night', 'spotify', '22:00-07:00 fri,sat', 'at most 30%', '60 min', '-4.5 dB', 'Quiet'):
            self.assertIn(part, text)

    def test_upsert(self):
        self.assertIn('Added:', self.text('upsert', *self.ADD))
        self.assertIn('Replaced:', self.text('upsert', *self.ADD))
        report = self.report('upsert', '--id', 'night', '--name', 'N', '--source', 'any', '--max-volume', 9, '--disabled')
        self.assertFalse(report['created'])
        self.assertEqual(sr.list_rules(self.state),
                         [{**rule('night', 'any', enabled=False, max_volume_pct=9), 'name': 'N'}])

    def test_add_template(self):
        self.assertEqual(self.report('add', '--template', 'vinyl-reference')['rule'],
                         sr.get_template('vinyl-reference'))
        changed = self.report('add', '--template', 'late-night-spotify', '--id', 'mine', '--max-volume', 25,
                              '--days', 'fri')['rule']
        template = sr.get_template('late-night-spotify')
        self.assertEqual(changed, {**template, 'id': 'mine', 'window': {**template['window'], 'days': ['fri']},
                                   'actions': {**template['actions'], 'max_volume_pct': 25}})
        self.assertEqual(self.report('add', '--template', 'gone', code=1)['code'], 'rule_not_found')

    def test_add_file(self):
        self.assertEqual(self.report('add', '--file', self.rule_file(rule('filed')))['rule'], rule('filed'))
        for path, code in ((self.rule_file('{'), 'file_unreadable'), (self.base / 'none.json', 'file_unreadable'),
                           (self.base, 'file_unreadable')):
            self.assertEqual(self.report('add', '--file', path, code=1)['code'], code)
        big = self.rule_file(' ' * (sr.MAX_BYTES + 1))
        self.assertEqual(self.report('add', '--file', big, code=1)['code'], 'file_unreadable')
        for value in ([], rule(cut_only_trim_db=2), {**rule(), 'extra': 1}):
            self.assertEqual(self.report('add', '--file', self.rule_file(value), code=1)['code'], 'invalid_rule')
        self.assertEqual([item['id'] for item in sr.list_rules(self.state)], ['filed'])

    def test_unknown_scene_is_a_warning(self):
        args = ('add', '--id', 'a', '--name', 'A', '--source', 'any', '--scene', 'not-made-yet')
        self.assertEqual([item['code'] for item in self.report(*args)['warnings']], ['unknown_scene'])
        self.assertIn('there is no scene not-made-yet yet', self.text(*args))

    def test_enable_disable_remove(self):
        self.save(rule('a'))
        self.assertIs(self.report('disable', 'a')['rule']['enabled'], False)
        self.assertIn('(disabled)', self.text('list'))
        self.assertIs(self.report('enable', 'a')['rule']['enabled'], True)
        self.assertEqual(self.text('disable', 'a'), 'a is disabled.\n')
        self.assertEqual(self.text('enable', 'a'), 'a is enabled.\n')
        self.assertEqual(self.report('remove', 'a')['removed'], rule('a'))
        self.save(rule('a'))
        self.assertEqual(self.text('remove', 'a'), 'Removed a.\n')
        for action in ('enable', 'disable', 'remove'):
            self.assertEqual(self.report(action, 'a', code=1),
                             {'code': 'rule_not_found', 'message': 'There is no rule a'})
            self.assertEqual(self.run_cli(action, 'a'),
                             (1, '', f'garage-audio routing {action}: There is no rule a [rule_not_found]\n'))

    def test_evaluate(self):
        self.save(rule('win', priority=1, max_volume_pct=80), rule('cap', 'any', 2, max_volume_pct=30))
        args = ('evaluate', '--source', 'spotify', '--time', '12:00', '--day', 'mon')
        self.assertEqual(self.report(*args), {'ok': True, **self.evaluate()})
        self.assertEqual(self.report(*args)['effective_actions'], {'max_volume_pct': 30})
        self.assertEqual(self.report(*args, '--no-merge-safety-caps')['effective_actions'], {'max_volume_pct': 80})
        text = self.text(*args)
        self.assertIn('Rule win (priority 1) applies', text)
        self.assertIn('at most 30%', text)
        sr.delete_rule(self.state, 'cap')
        self.assertIn('No enabled rule matches', self.text('evaluate', '--source', 'optical'))

    def test_conflicts(self):
        self.assertEqual(self.report('conflicts')['conflict_count'], 0)
        self.save(rule('all', 'any', 1), rule('mine', priority=2))
        self.assertEqual(self.report('conflicts'), {'ok': True, **sr.detect_conflicts(self.state)})
        text = self.text('conflicts')
        self.assertIn('1 conflicts among 2 enabled rules', text)
        self.assertIn('[shadowed_rule]', text)

    def test_simulate(self):
        self.save(rule('win', priority=1, max_volume_pct=80), rule('cap', 'any', 2, max_volume_pct=30))
        self.assertEqual(len(self.report('simulate')['matrix']), 24)
        args = ('simulate', '--sources', 'spotify, optical', '--times', '09:00,21:30', '--day', 'sun')
        report = self.report(*args)
        self.assertEqual(report, {'ok': True, **sr.simulate_matrix(
            self.state, ['spotify', 'optical'], ['09:00', '21:30'], 'sun')})
        self.assertEqual(self.report(*args, '--no-merge-safety-caps')['matrix'][0]['max_volume_pct'], 80)
        text = self.text(*args)
        self.assertIn('Dry run for sun. Nothing was changed.', text)
        self.assertEqual(text.count('(limited by other rules)'), 2)

    def test_refusals_exit_1(self):
        add = ('add', '--id', 'a', '--name', 'A', '--source')
        for args in ((*add, 'tidal', '--max-volume', 5), (*add, 'any'), (*add, 'any', '--max-volume', 101),
                     (*add, 'any', '--cut-only-trim-db', '0.5'), (*add, 'any', '--cut-only-trim-db', 'nan'),
                     (*add, 'any', '--max-play-minutes', 241), (*add, 'any', '--max-volume', 5, '--default-volume', 6),
                     (*add, 'any', '--max-volume', 5, '--window-start', '09:00'), ('add', '--id', 'a'),
                     ('evaluate', '--source', 'tidal'), ('evaluate', '--source', 'any', '--time', '25:00'),
                     ('simulate', '--sources', 'spotify,'), ('simulate', '--day', 'x')):
            with self.subTest(args=args):
                self.assertEqual(self.report(*args, code=1)['code'], 'invalid_rule')
                status, out, err = self.run_cli(*args)
                self.assertEqual((status, out), (1, ''))
                self.assertIn('[invalid_rule]', err)
        self.assertFalse(self.state.exists())

    def test_a_private_value_is_not_printed(self):
        status, out, err = self.run_cli('add', '--id', 'a', '--name', PRIVATE['IPv4'], '--source', 'any',
                                        '--max-volume', 5)
        self.assertEqual((status, out), (1, ''))
        self.assertNotIn(PRIVATE['IPv4'], err)

    def test_storage_errors_exit_1(self):
        self.state.write_text('not a directory')
        for args in (('list',), ('remove', 'a'), ('add', *self.ADD)):
            error = self.report(*args, code=1)
            self.assertEqual(error['code'], 'storage_failed')
            self.assertNotIn(str(self.base), error['message'])
        self.state.unlink()
        self.save(rule('a'))
        self.path.write_text('{')
        self.assertEqual(self.report('list', code=1)['code'], 'rules_unreadable')

    def test_usage_errors_exit_2(self):
        path = self.rule_file(rule('filed'))
        for args in (('unknown',), ('remove',), ('evaluate',), ('add', '--file', path, '--template', 'vinyl-reference'),
                     ('add', '--file', path, '--id', 'b'), ('add', '--file', path, '--max-volume', 5),
                     ('add', '--file', path, '--disabled'), ('add', '--file', path, '--days', 'fri'),
                     ('upsert', '--file', path, '--notes', 'x'), ('add', '--priority', 'high'),
                     ('add', '--max-volume', '5.5'), ('list', '--unknown')):
            with self.subTest(args=args):
                status, out, err = self.run_cli(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertIn('usage:', err)
        self.assertFalse(self.state.exists())

    def test_the_default_directory(self):
        with mock.patch.dict(os.environ, {'GARAGE_DASHBOARD_DATA_DIR': str(self.state)}):
            self.assertEqual(self.run_cli('add', *self.ADD, state=False)[0], 0)
        self.assertTrue(self.path.exists())
        self.path.unlink()
        with mock.patch.dict(os.environ), contextlib.chdir(self.base):
            os.environ.pop('GARAGE_DASHBOARD_DATA_DIR', None)
            self.assertEqual(self.run_cli('add', *self.ADD, state=False)[0], 0)
        self.assertTrue(self.path.exists())


if __name__ == '__main__':
    unittest.main()
