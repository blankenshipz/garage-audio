"""Conversion of saved profiles and room proposals into worker configurations (garage_audio/dsp_model.py)."""
import copy
import json
import unittest
from pathlib import Path

from garage_audio import audio_config, dsp_model, profile
from garage_audio.ops_mcp import room
from garage_audio.ops_mcp.errors import OpsError, SafetyError

ROOT = Path(__file__).resolve().parents[1]
STEREO = dict(audio_config.DEFAULT)
SUB = audio_config.default_configuration([3, 4, 5])
TWO_SUBS = {'schema': 2, 'layout': '2.2', 'headroom_db': -6,
            'outputs': {'main_left': 3, 'main_right': 4, 'sub_1': 5, 'sub_2': 6}}
BIAMP = {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'crossover': {'tweeter_highpass_hz': 2500},
         'outputs': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}
CUT = {'freq': 60, 'q': 2, 'gain': -4}


def saved(crossover_hz=80.0, sub_trim=0.0, bypass=False, **channels):
    value = copy.deepcopy(profile.DEFAULT)
    value.update(crossover_hz=crossover_hz, sub_trim=sub_trim, peq_bypass=bypass)
    for name, fields in channels.items(): value['channels'][name].update(fields)
    return value


def at(trim, delay, **extra):
    return {'trim_db': trim, 'delay_ms': delay, **extra}


class Base(unittest.TestCase):
    def good(self, result):
        self.assertTrue(result['ok'], result['incompatibilities'])
        self.assertEqual(result['incompatibilities'], [])
        self.assertEqual(audio_config.validate_spec(result['spec']), result['spec'])
        self.assertEqual(result['diff'], dsp_model.diff_specs(result['base'], result['spec']))
        for alignment in dsp_model.alignment_of(result['spec']).values():
            self.assertLessEqual(alignment['trim_db'], 0)
            self.assertGreaterEqual(alignment['delay_ms'], 0)
        audio_config.compile_graph(result['spec'], '/dev/null')
        return result['spec']

    def bad(self, result, *expected):
        """``expected``: (code, channel, field, filter_index, value, limit) of every incompatibility."""
        self.assertFalse(result['ok'])
        self.assertIsNone(result['spec'])
        keys = ('code', 'channel', 'field', 'filter_index', 'value', 'limit')
        self.assertEqual([tuple(p[k] for k in keys) for p in result['incompatibilities']], list(expected))
        self.assertTrue(all(p['reason'] for p in result['incompatibilities']))
        json.dumps(result, allow_nan=False)


class Profiles(Base):
    def test_shipped_profiles_convert_and_stay_untouched(self):
        for name, layout in (('basic-stereo', 'stereo'), ('uncalibrated', 'powered-sub-2.1')):
            with self.subTest(profile=name):
                path = ROOT/'profiles'/f'{name}.json'
                value, raw = json.loads(path.read_text()), path.read_bytes()
                before = copy.deepcopy(value)
                result = profile.to_worker_spec(value)
                self.assertEqual(self.good(result)['layout'], layout)
                self.assertEqual(result['diff'], {})
                self.assertEqual((value, path.read_bytes()), (before, raw))
                self.assertEqual(profile.load(path), value)
        self.assertIn('full range', ' '.join(profile.to_worker_spec(saved(sub={'mute': True}))['notes']))

    def test_every_field_is_carried(self):
        value = saved(crossover_hz=100, sub_trim=-2, left={'gain': -1, 'delay_ms': .4, 'peq': [CUT]},
                      sub={'gain': -3, 'delay_ms': 2, 'invert': True, 'peq': [CUT]})
        base = dict(SUB, headroom_db=-9, crossover={'mains_highpass_hz': 90, 'sub_lowpass_hz': 70}, mains_delay_ms=5)
        untouched = copy.deepcopy((value, base))
        spec = self.good(profile.to_worker_spec(value, base))
        self.assertEqual(spec, dict(SUB, headroom_db=-9, crossover_hz=100,
                                    mains_alignment={'left': at(-1, .4), 'right': at(0, 0)},
                                    sub_alignment=at(-5, 2, invert=True),
                                    correction={'left': [CUT], 'right': [], 'sub': [CUT]}))
        self.assertEqual((value, base), untouched)
        self.assertEqual(profile.to_worker_spec(value, spec)['diff'], {})  # converting again changes nothing

    def test_role_based_bases(self):
        value = saved(left={'gain': -1}, sub={'gain': -3, 'invert': True, 'peq': [CUT]})
        spec = self.good(profile.to_worker_spec(value, TWO_SUBS))
        self.assertEqual(spec['alignment'], {'main_left': at(-1, 0), 'sub_1': at(-3, 0, invert=True),
                                             'sub_2': at(-3, 0, invert=True)})
        self.assertEqual(spec['correction'], {'sub_1': [CUT], 'sub_2': [CUT]})
        spec = self.good(profile.to_worker_spec(saved(left={'peq': [CUT]}, sub={'mute': True}), BIAMP))
        self.assertEqual(spec['correction'], {'high_left': [CUT], 'low_left': [CUT]})
        self.assertEqual(spec['crossover'], BIAMP['crossover'])

    def test_out_of_range_values_are_listed_by_field(self):
        value = saved(sub_trim=-10, left={'delay_ms': 30, 'peq': [CUT, dict(CUT, freq=5000), dict(CUT, gain=-15, q=.2)]},
                      right={'peq': [CUT] * 7}, sub={'gain': -20, 'peq': [dict(CUT, freq=400)]})
        profile.validate(value)  # a legitimate saved profile
        self.bad(profile.to_worker_spec(value),
                 ('limit', 'left', 'delay_ms', None, 30, [0, 20]), ('limit', 'sub', 'trim_db', None, -30, [-24, 0]),
                 ('limit', 'left', 'freq', 1, 5000, [20, 1000]), ('limit', 'left', 'q', 2, .2, [.5, 10]),
                 ('limit', 'left', 'gain', 2, -15, [-12, 0]), ('limit', 'right', 'filters', None, 7, 6),
                 ('limit', 'sub', 'freq', 0, 400, [20, 300]))

    def test_what_the_worker_cannot_express(self):
        self.bad(profile.to_worker_spec(saved(left={'mute': True}, right={'invert': True})),
                 ('unsupported', 'left', 'mute', None, True, False), ('unsupported', 'right', 'invert', None, True, False))
        self.bad(profile.to_worker_spec(saved(sub={'mute': True}), SUB), ('unsupported', 'sub', 'mute', None, True, False))
        for base, routes in ((STEREO, ['main_left', 'main_right']), (BIAMP, list(BIAMP['outputs']))):
            self.bad(profile.to_worker_spec(saved(), base), ('not_routed', 'sub', 'delay_ms', None, 0.0, routes),
                     ('not_routed', 'sub', 'trim_db', None, 0.0, routes))

    def test_boosts_and_negative_delays_are_not_shifted_away(self):
        self.bad(profile.to_worker_spec(saved(left={'gain': 3})), ('limit', 'left', 'gain', None, 3, [None, 0]))
        self.bad(profile.to_worker_spec(saved(sub_trim=1)), ('limit', 'sub', 'sub_trim', None, 1, [None, 0]))
        self.bad(profile.to_worker_spec(saved(left={'delay_ms': -1})), ('limit', 'left', 'delay_ms', None, -1, [0, 20]))
        self.bad(profile.to_worker_spec(saved(left={'peq': [dict(CUT, gain=2)]})),
                 ('limit', 'left', 'gain', 0, 2, [-12, 0]))

    def test_unused_settings_are_named(self):
        result = profile.to_worker_spec(saved(bypass=True, left={'peq': [CUT]}), dict(
            SUB, correction={'left': [CUT], 'right': [], 'sub': []}))
        self.assertEqual(self.good(result)['correction']['left'], [])
        self.assertTrue(any('peq_bypass' in note for note in result['notes']))
        result = profile.to_worker_spec(saved(sub={'mute': True, 'peq': [CUT]}))
        self.good(result)
        self.assertTrue(any('not converted' in note for note in result['notes']))

    def test_malformed_input_is_reported_not_raised(self):
        old = saved()
        del old['crossover_hz']  # version-one file
        self.assertEqual(self.good(profile.to_worker_spec(old)), SUB)
        extra, missing = saved(), saved()
        extra['volume'] = 1
        del missing['channels']['left']['peq']
        nonfinite = saved(left={'gain': float('nan')})
        for value in (extra, missing, nonfinite, None, [], {'channels': 3}, saved(left={'mute': 1}),
                      saved(left={'peq': None}), saved(left={'peq': [{'freq': 50}]}), saved(crossover_hz='80')):
            with self.subTest(value=value):
                result = profile.to_worker_spec(value)
                self.assertFalse(result['ok'])
                self.assertTrue(result['incompatibilities'])
                json.dumps(result, allow_nan=False)


class Alignment(Base):
    def test_mains_are_set_one_by_one(self):
        for base in (STEREO, dict(SUB, mains_delay_ms=7)):
            values = {'left': 0.0, 'right': .4, **({'sub': 3.0} if base['sub'] else {})}
            spec = self.good(dsp_model.alignment_to_worker_spec(values, None, base))
            self.assertEqual(spec['mains_alignment'], {'left': at(0, 0), 'right': at(0, .4)})
            self.assertNotIn('mains_delay_ms', spec)

    def test_parts_not_in_the_proposal_are_kept(self):
        base = dict(SUB, mains_delay_ms=2, sub_alignment=at(-1, 1, invert=True))
        spec = self.good(dsp_model.alignment_to_worker_spec({}, {'left': -3, 'right': 0, 'sub': -2}, base))
        self.assertEqual(spec['mains_alignment'], {'left': at(-3, 2), 'right': at(0, 2)})
        self.assertEqual(spec['sub_alignment'], at(-2, 1, invert=True))

    def test_a_sub_that_needs_gain_cuts_both_mains(self):
        result = dsp_model.alignment_to_worker_spec(None, {'left': 0, 'right': -1, 'sub': 4}, SUB)
        spec = self.good(result)
        self.assertEqual(spec['mains_alignment'], {'left': at(-4, 0), 'right': at(-5, 0)})
        self.assertNotIn('sub_alignment', spec)
        self.assertIn('sub would need +4 dB', result['notes'][0])
        self.good(dsp_model.alignment_to_worker_spec(None, {'left': 0, 'right': 0, 'sub': 24}, SUB))
        self.bad(dsp_model.alignment_to_worker_spec(None, {'left': 0, 'right': 0, 'sub': 24.5}, SUB),
                 ('limit', 'left', 'trim_db', None, -24.5, [-24, 0]), ('limit', 'right', 'trim_db', None, -24.5, [-24, 0]))

    def test_every_speaker_must_be_covered(self):
        self.bad(dsp_model.alignment_to_worker_spec({'left': 0, 'right': 1}, None, SUB),
                 ('missing_speaker', 'sub', 'delay_ms', None, None, None))
        self.bad(dsp_model.alignment_to_worker_spec(None, {'left': 0, 'right': 0, 'sub_1': 0}, TWO_SUBS),
                 ('missing_speaker', 'sub_2', 'trim_db', None, None, None))
        self.bad(dsp_model.alignment_to_worker_spec({'left': 0, 'main_left': 1, 'right': 0, 'sub': 0}, None, SUB),
                 ('malformed', 'main_left', 'delay_ms', None, 1, None))
        result = dsp_model.alignment_to_worker_spec({'left': 2, 'sub': 0}, None, SUB)
        self.assertEqual(self.good(result)['mains_alignment'], {'left': at(0, 2), 'right': at(0, 2)})
        self.assertIn('both mains', result['notes'][0])

    def test_two_subs(self):
        spec = self.good(dsp_model.alignment_to_worker_spec(
            {'left': 3, 'right': 3, 'sub_1': 0, 'sub_2': 1}, {'left': 0, 'right': 0, 'sub_1': -2, 'sub_2': -4}, TWO_SUBS))
        self.assertEqual(spec['alignment'], {'main_left': at(0, 3), 'main_right': at(0, 3),
                                             'sub_1': at(-2, 0, invert=False), 'sub_2': at(-4, 1, invert=False)})
        # The channel name moves both and keeps the difference between them.
        spec = self.good(dsp_model.alignment_to_worker_spec(
            {'left': 0, 'right': 0, 'sub': 5}, {'left': 0, 'right': 0, 'sub': 0}, spec))
        self.assertEqual([(spec['alignment'][r]['trim_db'], spec['alignment'][r]['delay_ms']) for r in ('sub_1', 'sub_2')],
                         [(0, 5), (-2, 6)])
        self.assertEqual(dsp_model.channel_delays(spec), {'left': 0.0, 'right': 0.0, 'sub': 5.0})

    def test_bi_amp(self):
        values = {'high_left': -3, 'high_right': -3.5, 'low_left': 0, 'low_right': 0}
        spec = self.good(dsp_model.alignment_to_worker_spec({}, values, BIAMP))
        self.assertEqual(spec['alignment'], {'high_left': at(-3, 0), 'high_right': at(-3.5, 0)})
        spec = self.good(dsp_model.alignment_to_worker_spec({}, {'left': -1, 'right': 0}, spec))
        self.assertEqual({role: a['trim_db'] for role, a in dsp_model.alignment_of(spec).items()},
                         {'high_left': -4, 'high_right': -3.5, 'low_left': -1, 'low_right': 0})

    def test_tweeter_high_pass(self):
        for corner, floor in ((500, None), (2500, 3000), (None, None)):
            base = dict(BIAMP, crossover={} if corner is None else {'tweeter_highpass_hz': corner})
            protection = None if floor is None else {'tweeter_highpass_hz': floor}
            with self.subTest(corner=corner, floor=floor):
                self.bad(dsp_model.peq_to_worker_spec('left', [CUT], base, protection),
                         ('limit' if corner else 'malformed', 'tweeter', 'crossover.tweeter_highpass_hz', None, corner,
                          [floor or 800, 8000]))

    def test_unusable_base(self):
        for base in (None, {}, dict(SUB, left=99)):
            self.bad(dsp_model.alignment_to_worker_spec({'left': 0, 'right': 0}, None, base),
                     ('malformed', None, 'base_spec', None, None, None))


class Shelves(Base):
    LOW = {'type': 'Lowshelf', 'freq': 100, 'q': .7, 'gain': -3}
    HIGH = {'type': 'Highshelf', 'freq': 4000, 'q': .7, 'gain': -3}

    def convert(self, channel, *filters, base=SUB):
        return dsp_model.peq_to_worker_spec(channel, list(filters), base)

    def test_shelves_reach_the_worker_configuration(self):
        filters = [self.LOW, self.HIGH, CUT]
        self.assertEqual(self.good(self.convert('left', *filters))['correction']['left'], filters)
        self.assertEqual(self.good(self.convert('sub', self.LOW))['correction']['sub'], [self.LOW])
        spec = self.good(self.convert('sub', self.LOW, base=TWO_SUBS))
        self.assertEqual(spec['correction'], {'sub_1': [self.LOW], 'sub_2': [self.LOW]})
        spec = self.good(self.convert('left', self.HIGH, base=BIAMP))
        self.assertEqual(spec['correction'], {'high_left': [self.HIGH], 'low_left': [self.HIGH]})
        self.good(self.convert('left', *[CUT] * 4, self.LOW, self.HIGH))  # six filters in all

    def test_the_limits_themselves_are_accepted(self):
        limits = audio_config.SHELF_LIMITS
        for shelf, freqs in ((self.LOW, limits['low_freq']), (self.HIGH, limits['high_freq'])):
            for freq in freqs:
                for q in limits['q']:
                    for gain in limits['gain']:
                        self.good(self.convert('left', dict(shelf, freq=freq, q=q, gain=gain)))
        self.good(self.convert('sub', dict(self.LOW, freq=300)))

    def test_type_is_passed_through_only_when_given(self):
        given = [CUT, dict(CUT, type='Peaking'), self.HIGH]
        before = copy.deepcopy(given)
        self.assertEqual(dsp_model.check_filters('left', given), (before, []))
        self.assertEqual(given, before)
        self.assertNotIn('type', dsp_model.check_filters('left', [CUT])[0][0])

    def test_values_outside_the_shelf_limits(self):
        for shelf, freq, limit in ((self.LOW, 501, [20, 500]), (self.LOW, 19, [20, 500]),
                                   (self.HIGH, 999, [1000, 16000]), (self.HIGH, 16001, [1000, 16000])):
            self.bad(self.convert('left', dict(shelf, freq=freq)), ('limit', 'left', 'freq', 0, freq, limit))
        for shelf in (self.LOW, self.HIGH):
            with self.subTest(type=shelf['type']):
                for q in (.39, .71):
                    self.bad(self.convert('left', dict(shelf, q=q)), ('limit', 'left', 'q', 0, q, [.4, .7071]))
                for gain in (.1, -12.1):
                    self.bad(self.convert('left', dict(shelf, gain=gain)),
                             ('limit', 'left', 'gain', 0, gain, [-12, 0]))
        # A peaking filter, named or not, keeps its own limits.
        for eq in (CUT, dict(CUT, type='Peaking')):
            self.bad(self.convert('left', dict(eq, freq=4000)), ('limit', 'left', 'freq', 0, 4000, [20, 1000]))

    def test_one_shelf_of_each_type_per_speaker(self):
        for shelf in (self.LOW, self.HIGH):
            self.bad(self.convert('left', shelf, CUT, shelf), ('limit', 'left', 'type', 2, shelf['type'], 1))

    def test_shelves_count_as_filters(self):
        self.bad(self.convert('left', *[CUT] * 5, self.LOW, self.HIGH), ('limit', 'left', 'filters', None, 7, 6))

    def test_a_sub_takes_a_low_shelf_inside_its_band_only(self):
        kinds = ['Peaking', 'Lowshelf']
        for base, channel in ((SUB, 'sub'), (TWO_SUBS, 'sub'), (TWO_SUBS, 'sub_2')):
            self.bad(self.convert(channel, self.HIGH, base=base),
                     ('unsupported', channel, 'type', 0, 'Highshelf', kinds))
            self.bad(self.convert(channel, dict(self.LOW, freq=301), base=base),
                     ('limit', channel, 'freq', 0, 301, [20, 300]))

    def test_unknown_types(self):
        kinds = list(audio_config.FILTER_TYPES)
        for kind in ('Notch', 'highshelf', '', None, 1, ['Peaking'], {}):
            with self.subTest(type=kind):
                self.bad(self.convert('left', dict(CUT, type=kind)), ('malformed', 'left', 'type', 0, kind, kinds))


class RoomAndProfileAgree(Base):
    """The dashboard and the ops MCP server must end at the same configuration."""

    def test_same_input_same_configuration(self):
        delays, gains = {'left': 3.0, 'right': 2.6, 'sub': 0.0}, {'left': -4.0, 'right': -3.5, 'sub': 0.0}
        filters = {'left': [CUT], 'right': [], 'sub': [dict(CUT, freq=40)]}
        value = saved(**{ch: {'delay_ms': delays[ch], 'gain': gains[ch], 'peq': filters[ch]} for ch in delays})
        for base in (SUB, dict(SUB, layout='2.1', mains_delay_ms=1), TWO_SUBS,
                     dict(TWO_SUBS, layout='2.1', outputs={'main_left': 1, 'main_right': 2, 'sub_1': 3})):
            with self.subTest(base=base):
                spec, _ = room._worker_spec(None, {'kind': 'alignment', 'delay_ms': delays, 'gain_db': gains},
                                            {'configuration': base})
                for channel, items in filters.items():
                    spec, _ = room._worker_spec(None, {'kind': 'peq', 'channel': channel, 'filters': items},
                                                {'configuration': spec})
                self.assertEqual(spec, self.good(profile.to_worker_spec(value, base)))

    def test_room_errors_carry_the_fields(self):
        for proposal, error, code in (
                ({'kind': 'alignment', 'delay_ms': {'left': 0, 'right': 25}}, SafetyError, 'limit'),
                ({'kind': 'peq', 'channel': 'left', 'filters': [dict(CUT, gain=1)]}, SafetyError, 'limit'),
                ({'kind': 'peq', 'channel': 'sub', 'filters': [CUT]}, OpsError, 'not_routed')):
            with self.subTest(proposal=proposal), self.assertRaises(error) as caught:
                room._worker_spec(None, proposal, {'configuration': STEREO})
            self.assertEqual(caught.exception.details['incompatibilities'][0]['code'], code)


if __name__ == '__main__':
    unittest.main()
