"""The drift monitor: band, channel, runtime and safety rules, trends, the repair plan, presets, files and command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Boundary cases come from
tables; each row is a test of its own. Run it with PYTHONPATH=. python3 -B tests/drift_monitor.py.
"""
import ast
import contextlib
import copy
import dataclasses
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import drift_monitor as dm

MODULE = ROOT / 'garage_audio/drift_monitor.py'
NAN, INF = math.nan, math.inf
PASS, WARN, FAIL = 'PASS', 'WARN', 'FAIL'
WEEK = 604800
STATUS = {'stable-rig': PASS, 'seasonal-mild-drift': WARN, 'chronic-limiter-overdrive': WARN, 'tweeter-dropout': FAIL,
          'sub-offline': FAIL, 'polarity-flip': FAIL, 'hum-creep': FAIL, 'safety-regression': FAIL}
SAFETY_CODES = {'LIMITER_BOUND_REGRESSION', 'POSITIVE_EQ_BOOST_REGRESSION', 'TWEETER_HPF_REGRESSION',
                'SUBSONIC_HPF_REGRESSION', 'PLAY_CAP_REGRESSION', 'SYSTEMD_RESTART_REGRESSION'}


def snap(**changes):
    """A healthy snapshot with levels of 0 dB, so that a level of the current one is also its change.

    An entry of an object is replaced with object__entry=value.
    """
    out = {'bands_db': dict.fromkeys(('sub_bass', 'mid_bass', 'midrange', 'treble'), 0.0),
           'channel_levels_db': {'left': 0.0, 'right': 0.0}, 'phase_deg': 0.0,
           'hum_floor_db': dict.fromkeys(('50', '60', '100', '120'), -90.0),
           'runtime': {'sample_rate_hz': 48000, 'xruns_per_min': 0.0, 'digital_clips': 0, 'limiter_duty_pct': 0.0},
           'safety': {'limiter_dbfs': -1.0, 'peq_gains_db': [-3.0, 0.0], 'play_cap_min': 120.0,
                      'systemd_restart': 'no'}}
    for name, value in changes.items():
        name, _, key = name.partition('__')
        if key:
            out[name][key] = value
        else:
            out[name] = value
    return out


def drift(**changes):
    return dm.analyze_drift(snap(), snap(**changes))


def series(count=5, step=WEEK, **slopes):
    """Weekly snapshots; each object__entry has (start, change per snapshot)."""
    return [snap(timestamp=index * step, **{name: start + index * slope for name, (start, slope) in slopes.items()})
            for index in range(count)]


def codes(report):
    return [(item.code, item.severity) for item in report.findings]


def step(**changes):
    return {'priority': 1, 'action_id': 'rollback_dsp_snapshot', 'title': 'Restore', 'rationale': 'Because.',
            'command_hint': 'dsp_snapshot_list', 'params': {}, 'requires_physical_check': False, **changes}


def nested(depth, kind='list'):
    return '[' * depth + ']' * depth if kind == 'list' else '{"a":' * depth + '1' + '}' * depth


class Case(unittest.TestCase):
    maxDiff = None

    def refused(self, start, function, *args):
        with self.assertRaises(dm.DriftMonitorError) as caught:
            function(*args)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        self.assertNotIn('\n', str(caught.exception))


def table(rows):
    """Class decorator: one test for each row, (name, *arguments of check)."""
    def add(cls):
        for name, *args in rows:
            name = 'test_' + re.sub(r'\W+', '_', name)
            assert not hasattr(cls, name), name

            def test(self, args=tuple(args)):
                self.check(*args)
            test.__name__, test.__qualname__ = name, f'{cls.__name__}.{name}'
            setattr(cls, name, test)
        return cls
    return add


# ---- drift rules ---------------------------------------------------------------------------------
TWEETER, SUB, TONAL = 'TWEETER_DROPOUT_OR_FAULT', 'SUBWOOFER_OFFLINE_OR_MUTED', 'TONAL_DRIFT'
_BANDS = [
    ('treble', -3.0, []), ('treble', -3.01, [(TONAL, WARN)]), ('treble', -6.0, [(TONAL, WARN)]),
    ('treble', -6.01, [(TWEETER, FAIL)]), ('treble', -20.0, [(TWEETER, FAIL)]), ('treble', 6.01, [(TONAL, FAIL)]),
    ('sub_bass', -3.0, []), ('sub_bass', -3.01, [(TONAL, WARN)]), ('sub_bass', -6.0, [(TONAL, WARN)]),
    ('sub_bass', -6.01, [(TONAL, FAIL)]), ('sub_bass', -8.0, [(TONAL, FAIL)]), ('sub_bass', -8.01, [(SUB, FAIL)]),
    ('sub_bass', -30.0, [(SUB, FAIL)]), ('sub_bass', 8.01, [(TONAL, FAIL)])]
for _band in ('treble', 'sub_bass', 'mid_bass', 'midrange'):
    _BANDS += [(_band, 0.0, []), (_band, 3.0, []), (_band, 3.01, [(TONAL, WARN)]), (_band, 6.0, [(TONAL, WARN)]),
               (_band, 6.02, [(TONAL, FAIL)])]
for _band in ('mid_bass', 'midrange'):
    _BANDS += [(_band, -3.0, []), (_band, -3.01, [(TONAL, WARN)]), (_band, -6.0, [(TONAL, WARN)]),
               (_band, -6.01, [(TONAL, FAIL)]), (_band, -20.0, [(TONAL, FAIL)])]


@table([(f"{band} {'minus' if delta < 0 else 'plus'} {abs(delta)}", band, delta, expected)
        for band, delta, expected in _BANDS])
class BandTests(Case):
    def check(self, band, delta, expected):
        report = drift(**{f'bands_db__{band}': delta})
        self.assertEqual(codes(report), expected)
        self.assertEqual(report.metrics['band_delta_db'][band], delta)
        self.assertEqual(report.ok, not any(severity == FAIL for _, severity in expected))

    def test_the_baseline_counts_and_binary_noise_does_not(self):
        self.assertGreater(4.4 - 1.4, 3.0)
        self.assertEqual(codes(dm.analyze_drift(snap(bands_db__midrange=1.4), snap(bands_db__midrange=4.4))), [])

    def test_every_band_is_judged_on_its_own(self):
        report = drift(bands_db={'sub_bass': -9, 'mid_bass': 4, 'midrange': -7, 'treble': -7})
        self.assertEqual(sorted(codes(report)), sorted([(SUB, FAIL), (TONAL, WARN), (TONAL, FAIL), (TWEETER, FAIL)]))

    def test_the_worst_comes_first(self):
        report = drift(bands_db={'sub_bass': 4, 'mid_bass': 0, 'midrange': 0, 'treble': -7})
        self.assertEqual([item.severity for item in report.findings], [FAIL, WARN])


@table([(f'left {left} right {right}', left, right, expected) for left, right, expected in (
    (0.0, 0.0, None), (1.5, 0.0, None), (1.51, 0.0, WARN), (3.0, 0.0, WARN), (3.01, 0.0, FAIL), (0.0, 1.5, None),
    (0.0, 1.51, WARN), (0.0, 3.0, WARN), (0.0, 3.01, FAIL), (81.6, 80.1, None), (83.1, 80.1, WARN))])
class ImbalanceTests(Case):
    def check(self, left, right, expected):
        report = drift(channel_levels_db={'left': left, 'right': right})
        self.assertEqual(codes(report), [('CHANNEL_IMBALANCE', expected)] if expected else [])
        self.assertAlmostEqual(report.metrics['channel_imbalance_db'], left - right)

    def test_the_shift_from_the_baseline(self):
        report = dm.analyze_drift(snap(channel_levels_db={'left': 1, 'right': 0}),
                                  snap(channel_levels_db={'left': 0, 'right': 2}))
        self.assertEqual(report.findings[0].evidence, {'imbalance_db': -2.0, 'shift_db': -3.0})
        self.assertIn('right channel', report.findings[0].message)

    def test_a_balance_that_was_repaired_passes(self):
        report = dm.analyze_drift(snap(channel_levels_db={'left': 5, 'right': 0}), snap())
        self.assertEqual((codes(report), report.metrics['channel_shift_db']), ([], -5.0))


@table([(f"baseline {str(base).replace('-', 'minus ')} current {str(now).replace('-', 'minus ')}", base, now, delta,
         flipped) for base, now, delta, flipped in (
    (0, 0, 0, False), (0, 149.9, 149.9, False), (0, 150.0, 150, True), (0, 180.0, 180, True), (0, 210.0, 210, True),
    (0, 210.1, 210.1, False), (0, -180, 180, True), (0, 540, 180, True), (0, -540, 180, True), (0, 360, 0, False),
    (0, 720, 0, False), (0, -149.9, 149.9, False), (0, -150, 150, True), (0, -210, 210, True),
    (0, -210.1, 210.1, False), (90, 270, 180, True), (270, 90, 180, True), (350, 10, 340, False),
    (-90, 90, 180, True), (0, 510, 150, True), (0, 509.9, 149.9, False), (0, 570, 210, True), (0, 570.1, 210.1, False),
    (0.1, 150.1, 150, True), (0.3, 210.3, 210, True))])
class PolarityTests(Case):
    def check(self, base, now, delta, flipped):
        report = dm.analyze_drift(snap(phase_deg=base), snap(phase_deg=now))
        self.assertEqual(codes(report), [('POLARITY_INVERSION_REGRESSION', FAIL)] if flipped else [])
        self.assertAlmostEqual(report.metrics['phase_delta_deg'], delta)


@table([(f"{mains} Hz {str(jump).replace('-', 'minus ')} dB", mains, jump, expected)
        for mains in ('50', '60', '100', '120')
        for jump, expected in ((6.0, None), (6.01, WARN), (12.0, WARN), (12.01, FAIL), (-20.0, None))])
class HumTests(Case):
    def check(self, mains, jump, expected):
        report = drift(**{f'hum_floor_db__{mains}': -90 + jump})
        self.assertEqual(codes(report), [('GROUND_LOOP_HUM_CREEP', expected)] if expected else [])
        if expected:
            self.assertEqual(report.findings[0].evidence, {'mains_hz': int(mains), 'jump_db': jump})

    def test_the_largest_jump_counts_once(self):
        report = drift(hum_floor_db={'50': -83, '60': -70, '100': -82, '120': -90})
        self.assertEqual(codes(report), [('GROUND_LOOP_HUM_CREEP', FAIL)])
        self.assertEqual(report.findings[0].evidence, {'mains_hz': 60, 'jump_db': 20.0})

    def test_only_common_frequencies_are_compared(self):
        report = dm.analyze_drift(snap(hum_floor_db={'50': -90}), snap(hum_floor_db={'50': -88, '60': -20}))
        self.assertEqual((codes(report), report.metrics['hum_jump_db']), ([], {'50': 2.0}))
        self.assertTrue(any(note.startswith('hum_floor_db') for note in report.notes))

    def test_without_a_common_frequency_nothing_is_judged(self):
        for base, now in (({}, {}), ({'50': -90}, {'60': -20})):
            report = dm.analyze_drift(snap(hum_floor_db=base), snap(hum_floor_db=now))
            self.assertEqual((report.verdict, report.metrics['max_hum_jump_db']), (PASS, None))
            self.assertTrue(report.notes)


@table([(f'{field} {value}', field, value, code, expected) for field, value, code, expected in (
    ('sample_rate_hz', 48000.0, None, None), ('sample_rate_hz', 44100, 'SAMPLE_RATE_FALLBACK', FAIL),
    ('sample_rate_hz', 96000, 'SAMPLE_RATE_FALLBACK', FAIL),
    ('xruns_per_min', 0, None, None), ('xruns_per_min', 0.1, 'XRUN_DRIFT', WARN),
    ('xruns_per_min', 4.99, 'XRUN_DRIFT', WARN), ('xruns_per_min', 5.0, 'XRUN_DRIFT', FAIL),
    ('xruns_per_min', 50, 'XRUN_DRIFT', FAIL),
    ('digital_clips', 0, None, None), ('digital_clips', 1, 'DIGITAL_CLIPPING', FAIL),
    ('digital_clips', 900, 'DIGITAL_CLIPPING', FAIL),
    ('limiter_duty_pct', 0, None, None), ('limiter_duty_pct', 10.0, None, None),
    ('limiter_duty_pct', 10.01, 'CHRONIC_LIMITER_OVERDRIVE', WARN),
    ('limiter_duty_pct', 25.0, 'CHRONIC_LIMITER_OVERDRIVE', WARN),
    ('limiter_duty_pct', 25.01, 'CHRONIC_LIMITER_OVERDRIVE', FAIL),
    ('limiter_duty_pct', 100, 'CHRONIC_LIMITER_OVERDRIVE', FAIL))])
class RuntimeTests(Case):
    def check(self, field, value, code, expected):
        self.assertEqual(codes(drift(**{f'runtime__{field}': value})), [(code, expected)] if code else [])


# ---- hard safety limits --------------------------------------------------------------------------
_LIMIT, _BOOST, _TWEETER, _SUBSONIC, _CAP, _RESTART = (
    'LIMITER_BOUND_REGRESSION', 'POSITIVE_EQ_BOOST_REGRESSION', 'TWEETER_HPF_REGRESSION', 'SUBSONIC_HPF_REGRESSION',
    'PLAY_CAP_REGRESSION', 'SYSTEMD_RESTART_REGRESSION')
_PORTED = {'enclosure': 'ported', 'port_tuning_hz': 40.0}


@table([
    ('limiter 12.01 below', {'limiter_dbfs': -12.01}, _LIMIT), ('limiter 12.0 below', {'limiter_dbfs': -12.0}, None),
    ('limiter 0.1 below', {'limiter_dbfs': -0.1}, None), ('limiter 0.09 below', {'limiter_dbfs': -0.09}, _LIMIT),
    ('limiter at zero', {'limiter_dbfs': 0}, _LIMIT), ('limiter above zero', {'limiter_dbfs': 3.0}, _LIMIT),
    ('peq flat', {'peq_gains_db': [0.0]}, None), ('peq boost 0.01', {'peq_gains_db': [0.01]}, _BOOST),
    ('peq cut', {'peq_gains_db': [-3.0]}, None), ('peq empty', {'peq_gains_db': []}, None),
    ('peq one boost among cuts', {'peq_gains_db': [-3, -6, 2, -1]}, _BOOST),
    ('tweeter 799.9', {'tweeter_hpf_hz': 799.9}, _TWEETER), ('tweeter 800', {'tweeter_hpf_hz': 800.0}, None),
    ('tweeter 799.9 biamp', {'biamp': True, 'tweeter_hpf_hz': 799.9}, _TWEETER),
    ('tweeter 800 biamp', {'biamp': True, 'tweeter_hpf_hz': 800.0}, None),
    ('tweeter missing biamp', {'biamp': True}, _TWEETER),
    ('tweeter null biamp', {'biamp': True, 'tweeter_hpf_hz': None}, _TWEETER),
    ('tweeter missing without biamp', {'biamp': False}, None),
    ('tweeter low without biamp', {'biamp': False, 'tweeter_hpf_hz': 500}, _TWEETER),
    ('subsonic at the limit', {**_PORTED, 'subsonic_hpf_hz': 30.0}, None),
    ('subsonic below the limit', {**_PORTED, 'subsonic_hpf_hz': 29.99}, _SUBSONIC),
    ('subsonic above the limit', {**_PORTED, 'subsonic_hpf_hz': 35}, None),
    ('subsonic missing', _PORTED, _SUBSONIC), ('subsonic null', {**_PORTED, 'subsonic_hpf_hz': None}, _SUBSONIC),
    ('subsonic limit with binary noise', {'enclosure': 'ported', 'port_tuning_hz': 33.3, 'subsonic_hpf_hz': 24.975},
     None),
    ('subsonic of a sealed box', {'enclosure': 'sealed', 'port_tuning_hz': 40, 'subsonic_hpf_hz': 10}, None),
    ('subsonic without an enclosure', {'port_tuning_hz': 40, 'subsonic_hpf_hz': 10}, None),
    ('play cap 240', {'play_cap_min': 240.0}, None), ('play cap 240.1', {'play_cap_min': 240.1}, _CAP),
    ('play cap 1', {'play_cap_min': 1}, None), ('play cap zero', {'play_cap_min': 0}, _CAP),
    ('play cap negative', {'play_cap_min': -5}, _CAP),
    ('restart no', {'systemd_restart': 'no'}, None), ('restart always', {'systemd_restart': 'always'}, _RESTART),
    ('restart on failure', {'systemd_restart': 'on-failure'}, _RESTART),
    ('restart in capitals', {'systemd_restart': 'No'}, _RESTART)])
class SafetyTests(Case):
    def check(self, safety, code):
        now = snap()
        now['safety'].update(safety)
        report = dm.analyze_drift(snap(), now)
        self.assertEqual(codes(report), [(code, FAIL)] if code else [])
        if code:
            self.assertEqual(report.remediation[0].action_id, 'rollback_dsp_snapshot')

    def test_a_ported_box_without_its_tuning_is_unverified(self):
        report = drift(safety={**snap()['safety'], 'enclosure': 'ported', 'subsonic_hpf_hz': 30})
        self.assertEqual((codes(report), report.ok), ([('SUBSONIC_UNVERIFIED', WARN)], True))

    def test_a_ported_box_without_both_is_noted(self):
        report = drift(safety__enclosure='ported')
        self.assertEqual(report.verdict, PASS)
        self.assertIn('was not checked', ' '.join(report.notes))

    def test_all_at_once(self):
        now = snap()
        now['safety'] = {'limiter_dbfs': 0, 'peq_gains_db': [1], 'play_cap_min': 999, 'systemd_restart': 'always',
                         'biamp': True, 'enclosure': 'ported', 'port_tuning_hz': 40}
        self.assertEqual({code for code, _ in codes(dm.analyze_drift(snap(), now))}, SAFETY_CODES)

    def test_an_old_violation_still_fails(self):
        bad = snap(safety__limiter_dbfs=0)
        report = dm.analyze_drift(bad, bad)
        self.assertEqual(codes(report), [(_LIMIT, FAIL)])

    def test_an_unsafe_baseline_is_not_restored(self):
        report = dm.analyze_drift(snap(safety__limiter_dbfs=0), snap(safety__play_cap_min=600))
        params = report.remediation[0].params
        self.assertNotEqual(params['restore_from'], 'baseline')
        self.assertEqual((params['limiter_dbfs'], params['play_cap_min']), (-1.0, 120.0))
        self.assertIn('Do not restore it', report.notes[0])

    def test_a_safety_value_that_disappeared_is_noted(self):
        report = dm.analyze_drift(snap(safety={**snap()['safety'], 'biamp': True, 'tweeter_hpf_hz': 2000}), snap())
        self.assertIn('biamp, tweeter_hpf_hz stated in the baseline', ' '.join(report.notes))


# ---- validation ----------------------------------------------------------------------------------
_NUMBERS = ('bands_db__sub_bass', 'bands_db__treble', 'channel_levels_db__left', 'phase_deg', 'hum_floor_db__50',
            'runtime__sample_rate_hz', 'runtime__xruns_per_min', 'runtime__limiter_duty_pct', 'safety__limiter_dbfs',
            'safety__play_cap_min', 'safety__tweeter_hpf_hz', 'safety__port_tuning_hz', 'safety__subsonic_hpf_hz')


@table([(f'{field} {kind}', field, value) for field in _NUMBERS
        for kind, value in (('true', True), ('nan', NAN), ('inf', INF), ('text', '5'))])
class NumberTests(Case):
    def check(self, field, value):
        self.refused(field.replace('__', '.') + ':', dm.analyze_drift, snap(), snap(**{field: value}))
        self.refused(field.replace('__', '.') + ':', dm.analyze_drift, snap(**{field: value}), snap())


@table([(name, changes, start) for name, changes, start in (
    ('negative xruns', {'runtime__xruns_per_min': -0.1}, 'runtime.xruns_per_min:'),
    ('negative clips', {'runtime__digital_clips': -1}, 'runtime.digital_clips:'),
    ('fractional clips', {'runtime__digital_clips': 1.5}, 'runtime.digital_clips:'),
    ('clips as a bool', {'runtime__digital_clips': True}, 'runtime.digital_clips:'),
    ('duty below 0', {'runtime__limiter_duty_pct': -1}, 'runtime.limiter_duty_pct:'),
    ('duty above 100', {'runtime__limiter_duty_pct': 100.1}, 'runtime.limiter_duty_pct:'),
    ('sample rate 0', {'runtime__sample_rate_hz': 0}, 'runtime.sample_rate_hz:'),
    ('a huge integer', {'phase_deg': 10 ** 400}, 'phase_deg:'),
    ('gains as a number', {'safety__peq_gains_db': -3}, 'safety.peq_gains_db:'),
    ('gain as a bool', {'safety__peq_gains_db': [-1, False]}, 'safety.peq_gains_db[1]:'),
    ('gain nan', {'safety__peq_gains_db': [NAN]}, 'safety.peq_gains_db[0]:'),
    ('too many gains', {'safety__peq_gains_db': [0] * 257}, 'safety.peq_gains_db:'),
    ('biamp as a number', {'safety__biamp': 1}, 'safety.biamp:'),
    ('unknown enclosure', {'safety__enclosure': 'horn'}, 'safety.enclosure:'),
    ('enclosure as a list', {'safety__enclosure': ['ported']}, 'safety.enclosure:'),
    ('port tuning 0', {'safety__port_tuning_hz': 0}, 'safety.port_tuning_hz:'),
    ('negative tweeter corner', {'safety__tweeter_hpf_hz': -800}, 'safety.tweeter_hpf_hz:'),
    ('restart as a bool', {'safety__systemd_restart': False}, 'safety.systemd_restart:'),
    ('bands as a list', {'bands_db': []}, 'bands_db:'), ('bands empty', {'bands_db': {}}, 'bands_db.sub_bass:'),
    ('an unknown band', {'bands_db__presence': 1}, 'bands_db.presence:'),
    ('an unknown mains frequency', {'hum_floor_db__400': 1}, 'hum_floor_db.400:'),
    ('a mains frequency as a number', {'hum_floor_db': {50: 1}}, 'hum_floor_db:'),
    ('a mistyped safety field', {'safety__tweeter_hpf': 500}, 'safety.tweeter_hpf:'),
    ('an unknown field', {'extra': 1}, 'extra:'), ('runtime null', {'runtime': None}, 'runtime:'),
    ('safety as a text', {'safety': 'ok'}, 'safety:'), ('one channel', {'channel_levels_db': {'left': 1}},
                                                       'channel_levels_db.right:'),
    ('label as a number', {'label': 5}, 'label:'), ('label of two lines', {'label': 'a\nb'}, 'label:'),
    ('label with a surrogate', {'label': '\ud800'}, 'label:'), ('label too long', {'label': 'x' * 121}, 'label:'),
    ('timestamp as a bool', {'timestamp': True}, 'timestamp:'), ('timestamp text', {'timestamp': 'soon'}, 'timestamp:'),
    ('timestamp nan', {'timestamp': NAN}, 'timestamp:'),
    ('timestamp in milliseconds', {'timestamp': 1767225600000}, 'timestamp:'))])
class InvalidTests(Case):
    def check(self, changes, start):
        self.refused(start, dm.analyze_drift, snap(), snap(**changes))


class SnapshotTests(Case):
    def test_every_required_field(self):
        for name in ('bands_db', 'channel_levels_db', 'phase_deg', 'hum_floor_db', 'runtime', 'safety'):
            item = snap()
            del item[name]
            self.refused(f'{name}: is required', dm.analyze_drift, item, snap())

    def test_no_object(self):
        for value in (None, [], 5, 'x', True):
            self.refused('snapshot:', dm.analyze_drift, value, snap())

    def test_the_message_names_the_snapshot(self):
        with self.assertRaisesRegex(dm.DriftMonitorError, r'in the baseline snapshot'):
            dm.analyze_drift({}, snap())
        with self.assertRaisesRegex(dm.DriftMonitorError, r'in the current snapshot'):
            dm.analyze_drift(snap(), {})

    def test_deep_objects_are_refused_without_recursion(self):
        for wrap in (lambda value: [value], lambda value: {'a': value}):
            value = 0
            for _ in range(100_000):
                value = wrap(value)
            self.refused('snapshot: is nested deeper', dm.analyze_drift, snap(extra=value), snap())
            self.refused('remediation: is nested deeper', dm.assert_remediation_safe, [step(params={'a': value})])
            while isinstance(value, (list, dict)):      # freed step by step
                value = value[0] if isinstance(value, list) else value['a']

    def test_endless_objects_are_refused(self):
        loop = []
        loop += [loop, loop]
        self.refused('snapshot: is nested deeper', dm.analyze_drift, snap(extra=loop), snap())

    def test_the_input_is_not_changed(self):
        first, second = dm.preset_snapshots('safety-regression')
        before = copy.deepcopy((first, second))
        dm.analyze_drift(first, second)
        self.assertEqual((first, second), before)

    def test_snapshot_objects_are_accepted_and_checked(self):
        item = dm.Snapshot.from_dict(snap(label='a', timestamp='2026-01-01'))
        self.assertEqual(dm.analyze_drift(item, item).verdict, PASS)
        self.assertEqual(dm.Snapshot.from_dict(item.to_dict()), item)
        self.refused('phase_deg:', dm.analyze_drift, item, dataclasses.replace(item, phase_deg=NAN))

    def test_results_are_frozen(self):
        report = drift(bands_db__treble=-9)
        for item in (report, report.findings[0], report.remediation[0], dm.Snapshot.from_dict(snap())):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                item.verdict = PASS

    def test_timestamps(self):
        for value, epoch in (('1970-01-08T00:00:00Z', WEEK), ('1970-01-08T00:00:00', WEEK),
                             ('1970-01-08T02:00:00+02:00', WEEK), ('1970-01-08', WEEK), (WEEK, WEEK), (0.5, 0.5)):
            self.assertEqual(dm.Snapshot.from_dict(snap(timestamp=value)).epoch_s, epoch)
        dm.Snapshot.from_dict(snap(timestamp='0001-01-01T00:00:00+14:00'))

    def test_swapped_snapshots_are_noted(self):
        report = dm.analyze_drift(snap(timestamp=10), snap(timestamp=5))
        self.assertIn('older than the baseline', ' '.join(report.notes))

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(dm.DriftMonitorError, ValueError))


# ---- trend ---------------------------------------------------------------------------------------
@table([(f'{metric} {slope} per week'.replace('-', 'minus '), field, metric, start, slope, code, severity)
        for field, metric, start, slope, code, severity in (
    ('bands_db__treble', 'treble', 0.0, -0.25, 'TREND_BAND_DRIFT', WARN),
    ('bands_db__treble', 'treble', 0.0, -0.2, None, PASS),
    ('bands_db__sub_bass', 'sub_bass', 80.0, -0.5, 'TREND_BAND_DRIFT', WARN),
    ('bands_db__mid_bass', 'mid_bass', 80.0, 0.5, 'TREND_BAND_DRIFT', WARN),
    ('bands_db__midrange', 'midrange', 80.0, -1.5, 'TREND_BAND_DRIFT', FAIL),
    ('hum_floor_db__60', 'hum_floor', -80.0, 1.0, 'TREND_HUM_CREEP', WARN),
    ('hum_floor_db__60', 'hum_floor', -80.0, 3.0, 'TREND_HUM_CREEP', FAIL),
    ('hum_floor_db__60', 'hum_floor', -40.0, -3.0, None, PASS),
    ('channel_levels_db__left', 'channel_imbalance', 0.0, 0.25, 'TREND_CHANNEL_IMBALANCE', WARN),
    ('channel_levels_db__right', 'channel_imbalance', 0.0, 0.75, 'TREND_CHANNEL_IMBALANCE', FAIL),
    ('channel_levels_db__left', 'channel_imbalance', 1.4, -0.3, None, PASS),
    ('runtime__xruns_per_min', 'xrun_rate', 0.0, 0.2, 'TREND_XRUN_DRIFT', WARN),
    ('runtime__xruns_per_min', 'xrun_rate', 0.0, 1.0, 'TREND_XRUN_DRIFT', FAIL),
    ('runtime__limiter_duty_pct', 'limiter_duty', 1.0, 2.0, 'TREND_LIMITER_OVERDRIVE', WARN),
    ('runtime__limiter_duty_pct', 'limiter_duty', 1.0, 5.0, 'TREND_LIMITER_OVERDRIVE', FAIL),
    ('runtime__limiter_duty_pct', 'limiter_duty', 9.0, -2.0, None, PASS))])
class TrendRuleTests(Case):
    def check(self, field, metric, start, slope, code, severity):
        report = dm.analyze_trend(series(**{field: (start, slope)}))
        self.assertAlmostEqual(report.trends[metric].slope_per_week, slope, places=7)
        self.assertEqual(report.trends[metric].verdict, severity)
        self.assertEqual(codes(report), [(code, severity)] if code else [])


class TrendTests(Case):
    def test_least_squares_against_a_worked_example(self):
        # x = 0, 1, 2, 4 and y = 0, -1, -1, -3: mean x 1.75, mean y -1.25, Sxy -6.25, Sxx 8.75
        items = [snap(timestamp=x * WEEK, bands_db__treble=y) for x, y in ((0, 0), (1, -1), (2, -1), (4, -3))]
        trend = dm.analyze_trend(items).trends['treble']
        self.assertAlmostEqual(trend.slope_per_week, -6.25 / 8.75, places=8)
        self.assertAlmostEqual(trend.latest, -1.25 - 6.25 / 8.75 * 2.25, places=8)

    def test_projection(self):
        trend = dm.analyze_trend(series(5, bands_db__treble=(70, -0.5))).trends['treble']
        self.assertEqual((trend.fail_limit, trend.latest, trend.weeks_to_limit), (-6.0, -2.0, 8.0))

    def test_days_become_weeks(self):
        trend = dm.analyze_trend(series(8, step=86400, runtime__xruns_per_min=(0, 0.1))).trends['xrun_rate']
        self.assertAlmostEqual(trend.slope_per_week, 0.7, places=7)

    def test_epoch_and_iso_agree(self):
        items = series(3, bands_db__treble=(0, -1))
        dated = copy.deepcopy(items)
        for item, day in zip(dated, ('1970-01-01', '1970-01-08T00:00:00Z', '1970-01-15T01:00:00+01:00')):
            item['timestamp'] = day
        self.assertEqual(dm.analyze_trend(items).trends, dm.analyze_trend(dated).trends)

    def test_the_order_does_not_matter(self):
        items = series(6, bands_db__treble=(0, -0.5), hum_floor_db__60=(-80, 1))
        mixed = [items[index] for index in (3, 0, 5, 1, 4, 2)]
        self.assertEqual(dm.analyze_trend(mixed), dm.analyze_trend(items))
        self.assertEqual(mixed[0]['timestamp'], 3 * WEEK)

    def test_early_warning_before_any_limit(self):
        report = dm.analyze_trend(series(5, bands_db__treble=(0, -0.5)))
        self.assertEqual((report.drift.verdict, report.verdict, report.ok), (PASS, WARN, True))
        self.assertEqual([item.action_id for item in report.remediation], ['re_run_commissioning_suite'])

    def test_steady_readings_pass(self):
        report = dm.analyze_trend(series(4))
        self.assertEqual((report.verdict, report.findings, report.remediation), (PASS, (), ()))
        self.assertTrue(all(trend.weeks_to_limit is None for trend in report.trends.values()))

    def test_the_cumulative_drift_is_included(self):
        report = dm.analyze_trend(series(5, bands_db__treble=(0, -2)))
        self.assertIn((TWEETER, FAIL), codes(report.drift))
        self.assertIn('inspect_tweeter_wiring', [item.action_id for item in report.remediation])

    def test_a_safety_regression_is_included(self):
        items = series(3)
        items[2]['safety']['systemd_restart'] = 'always'
        report = dm.analyze_trend(items)
        self.assertEqual((report.verdict, codes(report.drift)), (FAIL, [(_RESTART, FAIL)]))
        self.assertEqual(report.remediation[0].action_id, 'rollback_dsp_snapshot')

    def test_too_few(self):
        for count in range(3):
            self.refused('snapshots:', dm.analyze_trend, series(count))
        self.assertEqual(dm.analyze_trend(series(3)).snapshot_count, 3)

    def test_too_many(self):
        self.refused('snapshots:', dm.analyze_trend, [None] * 2001)

    def test_no_list(self):
        for value in (None, {}, 'abc', 5):
            self.refused('snapshots:', dm.analyze_trend, value)

    def test_missing_timestamp(self):
        items = series(3)
        del items[1]['timestamp']
        self.refused('timestamp:', dm.analyze_trend, items)

    def test_duplicate_timestamps(self):
        items = series(4)
        items[2]['timestamp'] = '1970-01-08'
        self.refused('timestamp:', dm.analyze_trend, items)

    def test_no_time_span(self):
        self.refused('timestamp:', dm.analyze_trend, [snap(timestamp=5)] * 3)
        self.refused('timestamp:', dm.fit_line, [1.0, 1.0], [0.0, 1.0])

    def test_an_invalid_snapshot_is_named(self):
        items = series(3)
        items[1]['phase_deg'] = None
        with self.assertRaisesRegex(dm.DriftMonitorError, r'^phase_deg: .*in the 2\. snapshot'):
            dm.analyze_trend(items)

    def test_minutes_are_not_extrapolated(self):
        report = dm.analyze_trend(series(3, step=60, bands_db__treble=(0, -1)))
        self.assertEqual((report.verdict, report.findings), (PASS, ()))
        self.assertIn('less than a day', ' '.join(report.notes))

    def test_noise_is_no_trend(self):
        report = dm.analyze_trend(series(3, step=86400, bands_db__treble=(0, -0.2)))
        self.assertLess(report.trends['treble'].slope_per_week, -1)
        self.assertEqual(report.verdict, PASS)

    def test_a_missing_mains_frequency_makes_no_jump(self):
        items = series(3)
        for index, item in enumerate(items):
            item['hum_floor_db'] = {'50': -90, '60': -40} if index else {'50': -90}
        report = dm.analyze_trend(items)
        self.assertEqual(report.trends['hum_floor'].slope_per_week, 0)
        self.assertTrue(report.notes)

    def test_no_hum_at_all(self):
        items = series(3)
        for item in items:
            item['hum_floor_db'] = {}
        report = dm.analyze_trend(items)
        self.assertNotIn('hum_floor', report.trends)
        self.assertTrue(report.notes)

    def test_a_steady_loud_hum_does_not_hide_a_rising_one(self):
        items = series(5, hum_floor_db__60=(-90, 2.9))
        for item in items:
            item['hum_floor_db']['50'] = -60
        report = dm.analyze_trend(items)
        trend = report.trends['hum_floor']
        self.assertEqual((trend.slope_per_week, trend.first, trend.fail_limit), (2.9, -90, -78))
        self.assertEqual(codes(report), [('TREND_HUM_CREEP', WARN)])

    def test_a_balance_that_changes_sides(self):
        for side in ('left', 'right'):
            report = dm.analyze_trend(series(5, **{f'channel_levels_db__{side}': (1.4, -0.7)}))
            trend = report.trends['channel_imbalance']
            self.assertEqual((trend.slope_per_week, trend.first, trend.latest), (0.7, -1.4, 1.4))
            self.assertEqual((report.drift.verdict, codes(report)), (PASS, [('TREND_CHANNEL_IMBALANCE', WARN)]))

    def test_a_balance_that_recovers_on_either_side(self):
        for side in ('left', 'right'):
            report = dm.analyze_trend(series(5, **{f'channel_levels_db__{side}': (2.9, -0.6)}))
            self.assertEqual(report.trends['channel_imbalance'].slope_per_week, -0.6)
            self.assertEqual(report.verdict, PASS)

    def test_offsets_decide_the_order(self):
        # By the text, 15 January 01:00+02:00 is the last one; in UTC it is still 14 January.
        items = [snap(timestamp=stamp, bands_db__treble=level) for stamp, level in (
            ('2026-01-08T00:00:00Z', -1), ('2026-01-15T01:00:00+02:00', -2), ('2026-01-15T00:00:00Z', -3))]
        items.insert(0, snap(timestamp='2026-01-01T23:00:00-05:00'))
        report = dm.analyze_trend(items)
        self.assertEqual(report.drift.metrics['band_delta_db']['treble'], -3)
        self.assertAlmostEqual(report.span_weeks, (13 * 24 - 4) / (7 * 24), places=8)

    def test_exactly_one_day_is_judged(self):
        report = dm.analyze_trend(series(3, step=43200, bands_db__treble=(0, -1)))
        self.assertEqual((report.trends['treble'].verdict, report.notes), (FAIL, ()))

    def test_report_is_json(self):
        report = dm.analyze_trend(series(5, runtime__limiter_duty_pct=(1, 5)))
        data = report.to_dict()
        self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)
        self.assertEqual((data['kind'], data['ok'], data['applied']), ('acoustic-trend-report', False, False))


# ---- repair plan ---------------------------------------------------------------------------------
@table([(f'{code} {number}', changes, actions) for number, (code, changes, actions) in enumerate((
    ('treble', {'bands_db__treble': -9}, ['inspect_tweeter_wiring']),
    ('sub', {'bands_db__sub_bass': -9}, ['check_sub_amp_power']),
    ('tonal', {'bands_db__midrange': 4}, []),
    ('imbalance', {'channel_levels_db__left': 2}, ['re_run_zero_check']),
    ('polarity', {'phase_deg': 180}, ['re_run_zero_check']),
    ('hum', {'hum_floor_db__60': -80}, ['re_run_zero_check']),
    ('sample rate', {'runtime__sample_rate_hz': 44100}, ['re_run_zero_check']),
    ('clips', {'runtime__digital_clips': 1}, ['tighten_limiter_cut_only']),
    ('duty', {'runtime__limiter_duty_pct': 30}, ['tighten_limiter_cut_only']),
    ('few xruns', {'runtime__xruns_per_min': 1}, []),
    ('many xruns', {'runtime__xruns_per_min': 9}, ['rollback_dsp_snapshot']),
    ('limiter', {'safety__limiter_dbfs': 0}, ['rollback_dsp_snapshot', 'tighten_limiter_cut_only']),
    ('boost', {'safety__peq_gains_db': [3]}, ['rollback_dsp_snapshot'])))])
class ActionTests(Case):
    def check(self, changes, actions):
        plan = drift(**changes).remediation
        self.assertEqual([item.action_id for item in plan], [*actions, 're_run_commissioning_suite'])


class PlanTests(Case):
    def test_every_code_has_a_known_action(self):
        self.assertLessEqual({action for actions in dm.CODE_ACTIONS.values() for action in actions}, set(dm.ACTIONS))
        self.assertLessEqual(SAFETY_CODES, set(dm.CODE_ACTIONS))

    def test_steps_are_unique_and_numbered(self):
        plan = drift(channel_levels_db__left=5, phase_deg=180, hum_floor_db__60=-50, bands_db__treble=-9,
                     bands_db__sub_bass=-9, runtime__digital_clips=5, safety__limiter_dbfs=0).remediation
        self.assertEqual([item.priority for item in plan], list(range(1, 7)))
        self.assertEqual({item.action_id for item in plan}, set(dm.ACTIONS))
        self.assertEqual([item.action_id for item in plan if item.requires_physical_check],
                         ['inspect_tweeter_wiring', 'check_sub_amp_power', 're_run_zero_check'])

    def test_a_pass_needs_no_plan(self):
        self.assertEqual(drift().remediation, ())

    def test_the_ceiling_is_never_raised(self):
        for base, now, expected in ((-1, -3, -3), (-6, -1, -6), (0, -2, -2), (-1, 0, -1), (0, 0, -1), (-1, -20, -1)):
            report = dm.analyze_drift(snap(safety__limiter_dbfs=base),
                                      snap(safety__limiter_dbfs=now, runtime__digital_clips=1))
            params = next(item.params for item in report.remediation if item.action_id == 'tighten_limiter_cut_only')
            self.assertEqual(params['limiter_dbfs'], expected)
            self.assertLess(params['gain_trim_db'], 0)

    def test_the_subsonic_target_follows_the_present_tuning(self):
        def ported(tuning, corner):
            return snap(safety={**snap()['safety'], 'enclosure': 'ported', 'port_tuning_hz': tuning,
                                'subsonic_hpf_hz': corner})
        params = dm.analyze_drift(ported(30, 23), ported(50, 23)).remediation[0].params
        self.assertEqual((params['port_tuning_hz'], params['subsonic_hpf_hz']), (50, 37.5))

    def test_a_missing_tweeter_corner_gets_the_smallest_safe_one(self):
        self.assertEqual(drift(safety__biamp=True).remediation[0].params['tweeter_hpf_hz'], 800.0)

    def test_every_generated_plan_is_accepted_as_objects_and_as_json(self):
        reports = [dm.run_preset(name) for name in STATUS]
        reports.append(dm.analyze_trend(series(5, bands_db__treble=(0, -3), hum_floor_db__60=(-80, 5))))
        for report in reports:
            self.assertIsNone(dm.assert_remediation_safe(report.remediation))
            self.assertIsNone(dm.assert_remediation_safe(json.loads(json.dumps(report.to_dict()))['remediation']))


@table([(f'{number} {name}', {name: value, **more}) for number, (name, value, more) in enumerate((
    ('peq_gains_db', [-3, 0.1], {}), ('peq_gains_db', 3, {}), ('gain_db', 0.01, {}), ('max_peq_gain_db', 6, {}),
    ('gain_trim_db', 1, {}), ('gain_db', NAN, {}), ('gain_db', True, {}), ('gain_db', '-3', {}),
    ('limiter_dbfs', -12.01, {}), ('limiter_dbfs', -0.09, {}), ('limiter_dbfs', 0, {}), ('limiter_dbfs', None, {}),
    ('tweeter_hpf_hz', 799.9, {}), ('tweeter_hpf_hz', None, {}),
    ('subsonic_hpf_hz', 29.99, {'port_tuning_hz': 40}), ('subsonic_hpf_hz', 30, {}),
    ('subsonic_hpf_hz', 30, {'port_tuning_hz': 0}), ('play_cap_min', 240.1, {}), ('play_cap_min', 0, {}),
    ('systemd_restart', 'always', {}), ('systemd_restart', 'on-failure', {}), ('systemd_restart', None, {}),
    ('treble_boost', 3, {}), ('play_cap_hours', 5, {}), ('restore_from', 'boost treble by 3 dB', {})))])
class UnsafeParameterTests(Case):
    def check(self, params):
        self.refused('remediation[0].params', dm.assert_remediation_safe, [step(params=params)])
        self.refused('remediation[1].params', dm.assert_remediation_safe, [step(), step(params=params)])


@table([(f'{number} {text[:40]}', text) for number, text in enumerate((
    'Boost the treble by 3 dB', 'Apply +2 dB at 8 kHz', 'gain_db=3', 'Set the PEQ gain to 1.5 dB', 'raise bass 4 dB',
    'Reduce the bass and boost the treble by 3 decibels', 'gain: 2', 'Set the limiter to 0 dBFS', 'limiter_dbfs=-0.05',
    'limiter_dbfs = 0', 'Move the limiter ceiling to -14 dBFS', 'Limiter: \u221213 dBFS', 'run at 0 dBFS',
    'Set the limiter to 0', 'Set the tweeter HPF to 500 Hz', 'tweeter_hpf_hz=799', 'Cross the tweeter at 0.5 kHz',
    'Use a 600 Hz high-pass', '700 Hz for the tweeter', 'Set the subsonic HPF to 20 Hz', 'subsonic_hpf_hz: 10',
    'Raise the play cap to 300 minutes', 'play_cap_min=241', 'play cap 5 h', 'Set Restart=always',
    'systemd_restart: on-failure', 'Use the restart policy always', 'restart "unless-stopped"', 'Restart = "yes"',
    'Set the tweeter high-pass to 2000 Hz and the limiter to 1 dBFS', 'Set the limiter threshold to 0',
    'Disable the limiter', 'Bypass the subsonic filter', 'Remove the tweeter high-pass', 'Turn off the play cap',
    'Turn the limiter off', 'limiter_enabled=false', 'play_cap: none', 'The limiter is now disabled',
    'Check the fuse; then switch off the HPF'))])
class UnsafeTextTests(Case):
    def check(self, text):
        for name in ('title', 'rationale', 'command_hint'):
            self.refused(f'remediation[0].{name}:', dm.assert_remediation_safe,
                         [step(**{name: text}, params={'port_tuning_hz': 40})])


class SafeStepTests(Case):
    def test_safe_texts(self):
        for text in ('Cut the bass by 3 dB', 'Set the gain to -3 dB', 'Set the limiter to -12.0 dBFS',
                     'limiter_dbfs=-1',
                     'Set the tweeter HPF to 800 Hz', 'tweeter_hpf_hz=2,200', 'Set the subsonic HPF to 30 Hz',
                     'Cap playback at 240 minutes', 'play cap 4 h', 'Restart=no', 'Restart the amplifier',
                     'Reduce the gain by 6 dB, then keep the limiter at -1 dBFS', 'Check hum at 50 Hz and 60 Hz',
                     'Never bypass the limiter', 'Do not disable the tweeter high-pass', "Don't remove the play cap",
                     'Turn the amplifier off', 'Check that the limiter is not disabled'):
            with self.subTest(text=text):
                dm.assert_remediation_safe([step(title=text, params={'port_tuning_hz': 40})])

    def test_limits_themselves_are_safe(self):
        for limiter in (-12.0, -0.1):
            dm.assert_remediation_safe([step(params={
                'limiter_dbfs': limiter, 'peq_gains_db': [0.0, -3], 'tweeter_hpf_hz': 800, 'port_tuning_hz': 40,
                'subsonic_hpf_hz': 30, 'play_cap_min': 240, 'systemd_restart': 'no'})])

    def test_an_empty_plan_is_safe(self):
        dm.assert_remediation_safe([])

    def test_malformed_steps(self):
        for changes, start in (({'action_id': 'boost_treble'}, 'remediation[0].action_id'),
                               ({'action_id': None}, 'remediation[0].action_id'),
                               ({'priority': 0}, 'remediation[0].priority'),
                               ({'priority': True}, 'remediation[0].priority'),
                               ({'params': []}, 'remediation[0].params'),
                               ({'requires_physical_check': 1}, 'remediation[0].requires'),
                               ({'title': None}, 'remediation[0].title'),
                               ({'title': 'x' * 2001}, 'remediation[0].title'),
                               ({'extra': 1}, 'remediation[0].extra')):
            self.refused(start, dm.assert_remediation_safe, [step(**changes)])

    def test_missing_fields_and_wrong_types(self):
        self.refused('remediation[0].priority', dm.assert_remediation_safe, [{}])
        for value in (None, {}, 'x', 5):
            self.refused('remediation:', dm.assert_remediation_safe, value)
            self.refused('remediation[0]', dm.assert_remediation_safe, [value])

    def test_a_changed_step_object(self):
        for item in dm.run_preset('safety-regression').remediation:
            bad = dataclasses.replace(item, params={**item.params, 'limiter_dbfs': 0.0})
            self.refused('remediation[0].params.limiter_dbfs', dm.assert_remediation_safe, [bad])

    def test_reports_call_the_check(self):
        original, dm.ACTIONS = dm.ACTIONS, {**dm.ACTIONS, 'inspect_tweeter_wiring': ('Boost it by 3 dB', True, 'x')}
        try:
            self.refused('remediation[0].title', dm.run_preset, 'tweeter-dropout')
        finally:
            dm.ACTIONS = original


# ---- presets and command -------------------------------------------------------------------------
class CommandCase(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def write(self, name, data):
        path = self.dir / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')
        return str(path)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = dm.main(args)
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def fails(self, *args):
        code, out, err = self.run_main(*args)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        self.assertNotIn('Traceback', err)
        return err

    def module(self, *args, **options):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.drift_monitor', *args], cwd=ROOT, text=True,
                              stdin=subprocess.DEVNULL, timeout=120, **options)


@table([(name, name, verdict) for name, verdict in STATUS.items()])
class PresetTests(CommandCase):
    MAIN = {'tweeter-dropout': TWEETER, 'sub-offline': SUB, 'polarity-flip': 'POLARITY_INVERSION_REGRESSION',
            'hum-creep': 'GROUND_LOOP_HUM_CREEP', 'chronic-limiter-overdrive': 'CHRONIC_LIMITER_OVERDRIVE',
            'seasonal-mild-drift': TONAL}

    def check(self, name, verdict):
        report = dm.run_preset(name)
        self.assertEqual((report.verdict, report.ok), (verdict, verdict != FAIL))
        if name in self.MAIN:
            self.assertIn(self.MAIN[name], [item.code for item in report.findings])
        status = 1 if verdict == FAIL else 0
        code, out, err = self.run_main('--preset', name)
        self.assertEqual((code, err, out.splitlines()[0]), (status, '', f'Acoustic drift [{name}]: {verdict}'))
        code, out, err = self.run_main('--preset', name, '--json')
        self.assertEqual((code, err, json.loads(out)), (status, '', report.to_dict()))
        code, out, err = self.run_main('--preset', name, '--emit-markdown')
        self.assertEqual((code, err), (status, ''))
        self.assertTrue(out.startswith(f'# Acoustic drift: {name}\n\n**Verdict: {verdict}**\n'))

    def test_the_list(self):
        self.assertEqual({name: item['expected_verdict'] for name, item in dm.list_presets().items()}, STATUS)

    def test_the_safety_preset_breaks_every_limit(self):
        self.assertEqual({item.code for item in dm.run_preset('safety-regression').findings}, SAFETY_CODES)

    def test_snapshots_are_new_each_time(self):
        dm.preset_snapshots('stable-rig')[1]['safety']['peq_gains_db'].append(9)
        self.assertEqual(dm.run_preset('stable-rig').verdict, PASS)

    def test_unknown_names(self):
        for name in ('', 'unknown', None, 5, ['stable-rig']):
            self.refused('preset:', dm.run_preset, name)


class CommandTests(CommandCase):
    def test_list_presets(self):
        code, out, err = self.run_main('--list-presets')
        self.assertEqual((code, err, len(out.splitlines())), (0, '', 9))
        for name in STATUS:
            self.assertIn(name, out)

    def test_list_presets_as_json_and_markdown(self):
        self.assertEqual(json.loads(self.run_main('--list-presets', '--json')[1]), dm.list_presets())
        self.assertEqual(self.run_main('--list-presets', '--emit-markdown')[1].count('\n'), 10)

    def test_all(self):
        code, out, err = self.run_main('--all')
        self.assertEqual((code, err), (1, ''))
        for name, verdict in STATUS.items():
            self.assertIn(f'Acoustic drift [{name}]: {verdict}\n', out)

    def test_all_as_json(self):
        code, out, _ = self.run_main('--all', '--json')
        data = json.loads(out)
        self.assertEqual((code, data['ok'], data['verdict']), (1, False, FAIL))
        self.assertEqual({name: item['verdict'] for name, item in data['reports'].items()}, STATUS)

    def test_all_as_markdown(self):
        self.assertEqual(self.run_main('--all', '--emit-markdown')[1].count('**Verdict:'), 8)

    def test_two_files(self):
        base = self.write('base.json', snap(label='before'))
        for changes, status, verdict in (({}, 0, PASS), ({'bands_db__treble': 4}, 0, WARN),
                                         ({'bands_db__treble': -9}, 1, FAIL)):
            now = self.write('now.json', snap(label='after', **changes))
            code, out, err = self.run_main('--baseline', base, '--current', now, '--json')
            data = json.loads(out)
            self.assertEqual((code, err, data['verdict']), (status, '', verdict))
            self.assertEqual((data['baseline_label'], data['current_label']), ('before', 'after'))

    def test_a_byte_order_mark_is_accepted(self):
        path = self.write('a.json', '\ufeff' + json.dumps(snap()))
        self.assertEqual(self.run_main('--baseline', path, '--current', path)[0], 0)

    def test_trend_file_forms(self):
        items = series(4, bands_db__treble=(0, -0.5))
        named = {f'week {index}': item for index, item in enumerate(items)}
        expected = dm.analyze_trend(items).to_dict()
        for data in (items, {'snapshots': items}, {'snapshots': named}, named):
            code, out, err = self.run_main('--trend', self.write('trend.json', data), '--json')
            result = json.loads(out)
            self.assertEqual((code, err, result['verdict'], result['trends']), (0, '', WARN, expected['trends']))
        self.assertEqual(result['drift']['current_label'], 'week 3')

    def test_trend_directory(self):
        for index, item in enumerate(series(4, bands_db__treble=(0, -3))):
            self.write(f'{9 - index}.json', item)       # the names are in the wrong order
        self.write('notes.txt', 'not a snapshot')
        code, out, err = self.run_main('--trend', str(self.dir), '--json')
        data = json.loads(out)
        self.assertEqual((code, err, data['snapshot_count']), (1, '', 4))
        self.assertAlmostEqual(data['trends']['treble']['slope_per_week'], -3)

    def test_trend_text_and_markdown(self):
        path = self.write('trend.json', series(5, bands_db__treble=(0, -0.5)))
        self.assertTrue(self.run_main('--trend', path)[1].startswith('Acoustic trend: WARN\n'))
        self.assertIn('`TREND_BAND_DRIFT`', self.run_main('--trend', path, '--emit-markdown')[1])

    def test_unusable_trends(self):
        self.assertIn('trend: the directory needs', self.fails('--trend', str(self.dir)))
        for data in (snap(), 5, 'null', [], {}, series(2), {'snapshots': 5}, [snap()] * 3, {'': 1, 'b': 2, 'c': 3}):
            self.fails('--trend', self.write('trend.json', data))

    def test_markdown_is_escaped(self):
        self.assertEqual(dm._cell('a|b <i> [x](y) `z`'), r'a\|b \<i\> \[x\](y) \`z\`')

    def test_missing_files(self):
        gone, here = str(self.dir / 'gone.json'), self.write('a.json', snap())
        self.assertIn('does not exist', self.fails('--baseline', gone, '--current', here))
        self.assertIn('does not exist', self.fails('--baseline', here, '--current', gone))
        self.fails('--trend', gone)
        self.fails('--trend', '\0')
        self.assertIn('not a regular file', self.fails('--baseline', str(self.dir), '--current', here))

    def test_a_named_pipe_does_not_block(self):
        os.mkfifo(self.dir / 'pipe.json')
        self.assertIn('not a regular file', self.fails('--trend', str(self.dir / 'pipe.json')))

    def test_bad_json(self):
        good = self.write('good.json', snap())
        for text in ('', '{', '[1,]', 'x', '{"a":1}{', '"\\', '{"phase_deg": NaN}', '[Infinity]', '{"a": 1, "a": 2}',
                     '9' * 5000):
            with self.subTest(text=text[:20]):
                bad = self.write('bad.json', text)
                self.assertIn('not valid JSON', self.fails('--baseline', bad, '--current', good))
                self.assertIn('not valid JSON', self.fails('--trend', bad))

    def test_numbers_that_overflow(self):
        text = json.dumps(snap(phase_deg=12345)).replace('12345', '1e999')
        self.assertIn('phase_deg:', self.fails('--baseline', self.write('a.json', text), '--current',
                                               self.write('b.json', snap())))

    def test_no_utf_8(self):
        path = self.dir / 'a.json'
        path.write_bytes(b'"\xff"')
        self.assertIn('not UTF-8', self.fails('--trend', str(path)))

    def test_deep_json(self):
        good = self.write('good.json', snap())
        for depth in (33, 500, 200_000):
            for kind in ('list', 'dict'):
                with self.subTest(depth=depth, kind=kind):
                    bad = self.write('deep.json', nested(depth, kind))
                    self.assertIn('nested deeper', self.fails('--baseline', bad, '--current', good))
                    self.assertIn('nested deeper', self.fails('--baseline', good, '--current', bad))
                    self.assertIn('nested deeper', self.fails('--trend', bad))

    def test_brackets_in_a_text_are_no_depth(self):
        for text in ('[' * 100, '\\"' + '{' * 100, '\\\\'):
            self.assertEqual(dm.parse_json(json.dumps([text, 1])), [text, 1])
        self.assertEqual(dm.parse_json(nested(32)), json.loads(nested(32)))

    def test_a_large_file(self):
        path = self.write('big.json', ' ' * (4 * 1024 * 1024 + 1))
        self.assertIn('larger than', self.fails('--trend', path))

    def test_wrong_arguments(self):
        for args in ((), ('--json',), ('--preset',), ('--preset', ''), ('--preset', 'unknown'), ('--preset', 'a\nb'),
                     ('--nope',), ('extra',), ('--all', '--list-presets'), ('--all', '--preset', 'stable-rig'),
                     ('--baseline', 'a'), ('--current', 'a'), ('--all', '--trend', 'a'), ('--pre', 'stable-rig'),
                     ('--all', '--json', '--emit-markdown')):
            with self.subTest(args=args):
                self.fails(*args)

    def test_help(self):
        code, out, err = self.run_main('--help')
        self.assertEqual((code, err), (0, ''))
        for option in ('--list-presets', '--preset', '--all', '--baseline', '--current', '--trend', '--json',
                       '--emit-markdown'):
            self.assertIn(option, out)


class ProcessTests(CommandCase):
    def closed_pipe(self, *args):
        """(exit status, stderr) if nobody reads stdout any more, as after "| head"."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = self.module(*args, stdout=writer, stderr=subprocess.PIPE)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_closed_pipe_pass(self):
        for form in ((), ('--json',), ('--emit-markdown',)):
            self.assertEqual(self.closed_pipe('--preset', 'stable-rig', *form), (0, ''))

    def test_closed_pipe_warn(self):
        self.assertEqual(self.closed_pipe('--preset', 'seasonal-mild-drift'), (0, ''))

    def test_closed_pipe_fail(self):
        for form in ((), ('--json',), ('--emit-markdown',)):
            self.assertEqual(self.closed_pipe('--preset', 'tweeter-dropout', *form), (1, ''))

    def test_closed_pipe_all(self):
        self.assertEqual(self.closed_pipe('--all', '--json'), (1, ''))

    def test_closed_pipe_help_and_list(self):
        self.assertEqual(self.closed_pipe('--help'), (0, ''))
        self.assertEqual(self.closed_pipe('--list-presets'), (0, ''))

    def test_closed_pipe_invalid(self):
        """Status 2 is kept. Its stderr is the error line itself and nothing about the pipe."""
        for args in (('--preset', 'unknown'), ('--nope',)):
            code, err = self.closed_pipe(*args)
            self.assertEqual((code, err.count('\n')), (2, 1), err)
            self.assertTrue(err.startswith('error: '))

    def test_closed_pipe_in_every_other_form(self):
        trend = self.write('trend.json', series(3))
        for args, status in ((('--list-presets', '--json'), 0), (('--list-presets', '--emit-markdown'), 0),
                             (('--all',), 1), (('--all', '--emit-markdown'), 1), (('--trend', trend), 0),
                             (('--trend', trend, '--json'), 0), (('--trend', trend, '--emit-markdown'), 0)):
            with self.subTest(args=args):
                self.assertEqual(self.closed_pipe(*args), (status, ''))

    def test_closed_pipe_on_stderr_keeps_status_2(self):
        for args in (('--preset', 'unknown'), ('--nope',), ('--trend', str(self.dir / 'gone.json'))):
            reader, writer = os.pipe()
            os.close(reader)
            try:
                self.assertEqual(self.module(*args, stdout=subprocess.PIPE, stderr=writer).returncode, 2)
            finally:
                os.close(writer)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_a_full_disk_is_no_pass(self):
        for args in (('--help',), ('--preset', 'stable-rig'), ('--preset', 'tweeter-dropout', '--json')):
            with self.subTest(args=args), open('/dev/full', 'w') as full:
                done = self.module(*args, stdout=full, stderr=subprocess.PIPE)
                self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1), done.stderr)
                self.assertTrue(done.stderr.startswith('error: stdout: '))

    def test_reader_that_stops_after_one_line(self):
        with subprocess.Popen([sys.executable, '-B', '-m', 'garage_audio.drift_monitor', '--all', '--json'], cwd=ROOT,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            self.assertEqual(process.stdout.readline(), b'{\n')
            process.stdout.close()
            self.assertEqual((process.stderr.read(), process.wait(120)), (b'', 1))

    def test_deep_json_as_a_module(self):
        bad = self.write('deep.json', nested(500, 'dict'))
        done = self.module('--baseline', bad, '--current', bad, capture_output=True)
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: baseline: '))

    def test_a_label_that_the_terminal_cannot_show(self):
        with io.TextIOWrapper(io.BytesIO(), encoding='ascii') as out, contextlib.redirect_stdout(out):
            dm._emit('caf\u00e9')
            self.assertEqual(out.buffer.getvalue(), b'caf\\xe9\n')


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')

    def test_only_the_standard_library(self):
        for node in ast.walk(ast.parse(self.TEXT)):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [node.module] if isinstance(node, ast.ImportFrom) else [item.name for item in node.names]
                for name in names:
                    self.assertIn(name.split('.')[0], sys.stdlib_module_names)
                    self.assertNotIn(name.split('.')[0], ('socket', 'subprocess', 'urllib', 'http'))

    def test_no_host_specific_values(self):
        for text in (self.TEXT, Path(__file__).read_text(encoding='utf-8'), json.dumps(
                {name: dm.run_preset(name).to_dict() for name in STATUS})):
            self.assertEqual(re.findall(r'\b\d{1,3}(?:\.\d{1,3}){3}\b', text), [])      # no address at all
            self.assertIsNone(re.search(r'/(?:home|Users)/\w|\b\w+@\w+\.\w+|\b(?:[0-9a-f]{2}:){5}', text, re.I))

    def test_report_is_plain_json_and_changes_nothing(self):
        for name in STATUS:
            data = dm.run_preset(name).to_dict()
            self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)
            self.assertEqual((data['applied'], data['live_sound_changed']), (False, False))


if __name__ == '__main__':
    unittest.main()
