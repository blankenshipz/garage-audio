"""The multi-sub modal engine: physics, search, shared EQ, safety limits, CamillaDSP output, command line and guide.

Synthetic only: nothing here opens a device or a network socket, and all rooms are made up. ``each`` turns one test into
a method for every case, so that a failure names its case. Run it with
python3 -m unittest tests/multi_sub_modal_engine.py.
"""
import ast
import cmath
import contextlib
import copy
import functools
import io
import json
import math
import os
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter
from garage_audio import multi_sub_modal_engine as me

MODULE = ROOT / 'garage_audio/multi_sub_modal_engine.py'
GUIDE = ROOT / 'docs/MULTI_SUB_MODAL_OPTIMIZATION.md'
COMMAND = 'python3 -m garage_audio.multi_sub_modal_engine'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '1', 'empty': '',
               'list': [1], 'object': {}, 'complex': 1j, 'huge': 10 ** 400, 'minus_huge': -10 ** 400}
PRESETS = tuple(me.PRESETS)
PORTED = 'ported_corners_sealed_rear'
DIMENSIONS = (6.0, 5.0, 2.5)
NEUTRAL = {'delay_ms': 0.0, 'polarity': 1, 'trim_db': 0.0}
CUT = {'freq_hz': 45.0, 'gain_db': -4.0, 'q': 2.0}


def each(cases):
    """Mark a test that runs once for every case: a dict of label to value, or a list of values."""
    cases = cases if isinstance(cases, dict) else {str(case): case for case in cases}

    def mark(method):
        method.cases = cases
        return method
    return mark


def expand(cls):
    for name, method in list(vars(cls).items()):
        for number, (label, case) in enumerate(getattr(method, 'cases', {}).items()):
            def test(self, method=method, case=case):
                method(self, case)
            test.__doc__ = method.__doc__
            full = f"{name}_{number:02d}_{re.sub(r'[^A-Za-z0-9]+', '_', label)}"
            assert not hasattr(cls, full), full
            setattr(cls, full, test)
        if hasattr(method, 'cases'):
            delattr(cls, name)
    return cls


def array(count=2, **changes):
    """A small layout with this many sealed subs."""
    places = ([0.3, 0.4, 0.3], [5.6, 4.5, 0.4], [0.4, 4.6, 0.3], [5.7, 0.3, 0.5], [3.0, 0.3, 0.3])
    return {'dimensions_m': list(DIMENSIONS), 'rt60_s': 0.5,
            'subs': [{'position_m': place, 'enclosure': 'sealed'} for place in places[:count]],
            'seats': [{'position_m': [3.0, 2.0, 1.2]}, {'position_m': [4.0, 3.5, 1.4]}, {'position_m': [2.0, 1.2, 1.1]}],
            **changes}


def with_sub(**changes):
    """``array`` with changes to its second sub; None takes a field away."""
    layout = array()
    layout['subs'][1].update(changes)
    layout['subs'][1] = {key: value for key, value in layout['subs'][1].items() if value is not None}
    return layout


def ported(tuning, highpass=None):
    return with_sub(enclosure='ported', fb_hz=tuning, subsonic_hpf_hz=highpass)


@functools.lru_cache(maxsize=None)
def _plan(text, count):
    return me.optimize_layout(json.loads(text), count)


def plan(layout, count=me.DEFAULT_EQ_BANDS):
    """The plan for a preset or a dict. Do not change it: it is shared."""
    return _plan(json.dumps(layout), count)


def level(layout, settings=None, eq=(), freqs=None, seat=0):
    return me.seat_levels(layout, settings, eq, freqs)['seats'][seat]['levels_db']


def read_yaml(text):
    """The part of YAML that the module writes. Strict: anything else is an error."""
    lines = [line for line in text.splitlines() if not line.startswith('#') and line != '---']
    if any('\t' in line or line != line.rstrip() or not line for line in lines):
        raise AssertionError('tab, trailing space or empty line')

    def scalar(word):
        if word.startswith('"'):
            return json.loads(word)
        if word in ('true', 'false'):
            return word == 'true'
        if re.fullmatch(r'-?\d+', word):
            return int(word)
        if re.fullmatch(r'-?\d+\.\d+', word):
            return float(word)
        if not re.fullmatch(r'[A-Za-z_]\w*', word) or word.lower() in ('null', 'yes', 'no', 'on', 'off', 'y', 'n'):
            raise AssertionError(f'{word} needs quotes')
        return word

    def value(word):
        return [scalar(item) for item in word[1:-1].split(', ')] if word.startswith('[') else scalar(word)

    def block(at, indent):
        result = [] if lines[at][indent:].startswith('- ') else {}
        while at < len(lines):
            depth = len(lines[at]) - len(lines[at].lstrip())
            if depth < indent:
                break
            if depth > indent:
                raise AssertionError(lines[at])
            if isinstance(result, list):
                lines[at] = ' ' * (indent + 2) + lines[at][indent + 2:]
                item, at = block(at, indent + 2)
                result.append(item)
                continue
            key, _, rest = lines[at][indent:].partition(':')
            if key in result:
                raise AssertionError(f'{key} twice')
            at += 1
            if rest:
                result[key] = value(rest[1:])
            else:
                result[key], at = block(at, len(lines[at]) - len(lines[at].lstrip()))
        return result, at

    return block(0, 0)[0]


class Case(unittest.TestCase):
    def refused(self, function, *args, code=None):
        with self.assertRaises(me.ModalEngineError) as caught:
            function(*args)
        if code:
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(me.error_payload(caught.exception), {'code': caught.exception.code, 'message': str(caught.exception)})
        return caught.exception.message

    def refused_everywhere(self, layout, code=None):
        """No public function that takes a layout accepts this one."""
        settings = [NEUTRAL] * 2
        calls = {'optimize_layout': (), 'evaluate_layout': (), 'seat_levels': (), 'modal_excitation': (),
                 'build_camilladsp_config': (settings,), 'emit_camilladsp_yaml': (settings,), 'verify_config': ({},)}
        messages = {self.refused(getattr(me, name), layout, *more, code=code) for name, more in calls.items()}
        self.assertEqual(len(messages), 1)
        return messages.pop()

    def lint(self, layout, config):
        """The linter itself, not through the module, with one run for every port tuning."""
        subs = (me.preset_layout(layout) if isinstance(layout, str) else layout)['subs']
        tuned = {index: sub['fb_hz'] for index, sub in enumerate(subs) if sub['enclosure'] == 'ported'}
        for options in [{'ported_sub_channels': [index], 'port_tuning_hz': tuning} for index, tuning in tuned.items()] or [{}]:
            report = dsp_linter.lint_dsp_config(config, **options)
            self.assertEqual((report['violations'], report['warnings'], report['verdict']), ([], [], 'pass'))
        return report['channels']

    def protected(self, layout, config):
        """Every output has, in its own step of the pipeline, a high-pass that is high enough and the limiter at the end."""
        subs = (me.preset_layout(layout) if isinstance(layout, str) else layout)['subs']
        steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
        self.assertEqual([step['channels'] for step in steps], [[index] for index in range(len(subs))])
        for sub, step in zip(subs, steps):
            self.assertNotIn('bypassed', step)
            chain = [config['filters'][name] for name in step['names']]
            self.assertEqual(chain[-1]['type'], 'Limiter')
            self.assertTrue(-12.0 <= chain[-1]['parameters']['clip_limit'] <= -0.1)
            corners = [item['parameters'] for item in chain if item['parameters'].get('type') == 'ButterworthHighpass']
            self.assertEqual([item['order'] for item in corners], [4])
            self.assertGreaterEqual(corners[0]['freq'], max(18.0, 0.75 * (sub.get('fb_hz') or 0.0)))
        self.lint(layout, config)


# ---- physics -------------------------------------------------------------------------------------
@expand
class ModeTests(Case):
    @each({'length': ([1, 0, 0], 343 / 12), 'width': ([0, 1, 0], 34.3), 'height': ([0, 0, 1], 68.6),
           'second_length': ([2, 0, 0], 343 / 6), 'tangential': ([1, 1, 0], math.hypot(343 / 12, 34.3)),
           'tangential_height': ([0, 1, 1], math.hypot(34.3, 68.6))})
    def test_frequency(self, case):
        found = {tuple(mode['indices']): mode['freq_hz'] for mode in me.room_modes(DIMENSIONS)}
        self.assertAlmostEqual(found[tuple(case[0])], case[1], places=3)

    def test_all_axial_and_tangential_modes_of_the_band_and_no_others(self):
        wanted = set()
        for indices in ((x, y, z) for x in range(9) for y in range(9) for z in range(9)):
            freq = 343 / 2 * math.sqrt(sum((index / size) ** 2 for index, size in zip(indices, DIMENSIONS)))
            if 20 <= freq <= 120 and indices.count(0) in (1, 2):
                wanted.add(indices)
        modes = me.room_modes(DIMENSIONS)
        self.assertEqual({tuple(mode['indices']) for mode in modes}, wanted)
        self.assertEqual([mode['freq_hz'] for mode in modes], sorted(mode['freq_hz'] for mode in modes))
        for mode in modes:
            self.assertEqual(mode['kind'], {1: 'tangential', 2: 'axial'}[mode['indices'].count(0)])

    def test_the_sum_also_has_the_oblique_and_the_uniform_mode(self):
        kinds = {me._kind(indices) for _, indices in me._modes(DIMENSIONS, me.MODE_CEILING_HZ)}
        self.assertEqual(kinds, {'uniform', 'axial', 'tangential', 'oblique'})

    @each({'corner': ((0, 0, 0), 1), 'far_wall': ((6, 0, 0), -1), 'middle_is_a_node': ((3, 0, 0), 0),
           'quarter': ((1.5, 0, 0), math.sqrt(0.5))})
    def test_shape_of_the_first_length_mode(self, case):
        self.assertAlmostEqual(me._shape((1, 0, 0), DIMENSIONS, case[0]), case[1])


@expand
class PressureTests(Case):
    @each([25.0, 34.3, 61.7, 100.0])
    def test_the_sum_over_the_modes(self, freq):
        """Against the formula of the module's docstring, written out again."""
        source, seat, rt60 = (0.3, 0.4, 0.3), (3.0, 2.0, 1.2), 0.5
        width, total = math.log(1000) / (math.pi * rt60), 0
        for indices in ((x, y, z) for x in range(12) for y in range(12) for z in range(12)):
            mode = 343 / 2 * math.sqrt(sum((index / size) ** 2 for index, size in zip(indices, DIMENSIONS)))
            if mode <= 300:
                shape = 1.0
                for index, size, here, there in zip(indices, DIMENSIONS, source, seat):
                    shape *= (2 if index else 1) * math.cos(index * math.pi * here / size) * math.cos(
                        index * math.pi * there / size)
                total += shape / (mode ** 2 - freq ** 2 + 1j * width * freq)
        total *= 343 ** 2 / (math.pi * 6 * 5 * 2.5)
        found = me._transfer(DIMENSIONS, rt60, (source,), (seat,), (freq,))[0][0][0]
        self.assertAlmostEqual(abs(found - total), 0, places=9)

    def test_reciprocity(self):
        """Source and listener can change places."""
        first, second, freqs = (0.3, 0.4, 0.3), (3.9, 3.1, 1.2), (30.0, 57.0, 99.0)
        there, back = (me._transfer(DIMENSIONS, 0.5, (one,), (other,), freqs)[0][0]
                       for one, other in ((first, second), (second, first)))
        for one, other in zip(there, back):
            self.assertAlmostEqual(abs(one - other), 0, places=9)

    def test_two_subs_at_one_place_are_6_db_louder_than_one(self):
        place = {'position_m': [0.3, 0.4, 0.3], 'enclosure': 'sealed'}
        both = level(array(subs=[place, dict(place)]))
        layout = me._parse(array(subs=[place, dict(place)]))
        one = [me._db(value) for value in me._sources(layout, me.BAND_FREQS_HZ)[0][0]]
        for pair in zip(both, one):
            self.assertAlmostEqual(pair[0] - pair[1], 20 * math.log10(2), places=2)

    def test_opposite_polarity_at_one_place_cancels(self):
        place = {'position_m': [0.3, 0.4, 0.3], 'enclosure': 'sealed'}
        levels = level(array(subs=[place, dict(place)]), [NEUTRAL, {**NEUTRAL, 'polarity': -1}])
        self.assertLess(max(levels), -200)

    def test_half_a_period_of_delay_is_an_inversion(self):
        for freq in (25.0, 50.0, 80.0):
            delayed = level(array(), [NEUTRAL, {**NEUTRAL, 'delay_ms': 500 / freq}], freqs=[freq])
            inverted = level(array(), [NEUTRAL, {**NEUTRAL, 'polarity': -1}], freqs=[freq])
            self.assertAlmostEqual(delayed[0], inverted[0], places=3)

    def test_the_same_trim_on_all_subs_is_a_volume(self):
        before, after = level(array()), level(array(), [{**NEUTRAL, 'trim_db': -7.5}] * 2)
        for one, other in zip(before, after):
            self.assertAlmostEqual(one - other, 7.5, places=2)

    def test_the_same_delay_on_all_subs_changes_no_level(self):
        self.assertEqual(level(array()), level(array(), [{**NEUTRAL, 'delay_ms': 9.3}] * 2))

    def test_a_longer_decay_makes_a_higher_peak(self):
        """At its resonance a mode is as loud as its decay is long: 6 dB for twice the time, less what the others add."""
        freq = 343 / 12
        short, long = (me._transfer(DIMENSIONS, rt60, ((0.0, 0.0, 0.0),), ((6.0, 0.0, 0.0),), (freq,))[0][0][0]
                       for rt60 in (1.0, 2.0))
        self.assertAlmostEqual(me._db(long) - me._db(short), 6.02, delta=0.3)

    def test_highpass(self):
        self.assertAlmostEqual(me._db(me._highpass(20.0, 20.0)), -3.0103, places=3)
        self.assertAlmostEqual(me._db(me._highpass(20.0, 2.0)), -80, places=2)
        self.assertAlmostEqual(me._db(me._highpass(20.0, 200.0)), 0, places=3)

    @each([-0.5, -4.0, -12.0])
    def test_peaking_cut(self, gain):
        band = me._Band(50.0, gain, 2.0)
        self.assertAlmostEqual(me._db(me._peaking(band, 50.0)), gain, places=6)
        self.assertTrue(all(me._db(me._peaking(band, freq)) <= 1e-9 for freq in range(10, 200)))


@expand
class CancellationTests(Case):
    def test_midwall_subs_do_not_drive_the_length_mode(self):
        modes = {tuple(mode['indices']): mode for mode in me.modal_excitation('dual_opposed_midwall')}
        self.assertEqual(modes[1, 0, 0]['before_db'], -60)      # both are in its node
        self.assertEqual(modes[0, 1, 0]['before_db'], -60)      # on opposite walls, so they cancel it
        self.assertGreater(modes[0, 2, 0]['before_db'], -3)     # and add up here

    def test_an_inverted_opposite_sub_drives_the_odd_mode_again(self):
        settings = [NEUTRAL, {**NEUTRAL, 'polarity': -1}]
        modes = {tuple(mode['indices']): mode for mode in me.modal_excitation('dual_opposed_midwall', settings)}
        self.assertGreater(modes[0, 1, 0]['after_db'], -3)
        self.assertEqual(modes[0, 2, 0]['after_db'], -60)

    def test_four_corners_cancel_every_odd_mode_along_the_floor(self):
        for mode in me.modal_excitation('four_corner_bay'):
            x, y, _ = mode['indices']
            if x % 2 or y % 2:
                self.assertEqual(mode['before_db'], -60, mode)

    @each(PRESETS)
    def test_change_is_the_difference(self, name):
        modes = plan(name)['modes']
        self.assertEqual([mode['indices'] for mode in modes],
                         [mode['indices'] for mode in me.room_modes(me.PRESETS[name]['dimensions_m'])])
        for mode in modes:
            self.assertAlmostEqual(mode['change_db'], mode['after_db'] - mode['before_db'], places=6)
            self.assertTrue(-60 <= min(mode['before_db'], mode['after_db']))
            self.assertLessEqual(max(mode['before_db'], mode['after_db']), 0)


@expand
class MetricTests(Case):
    def test_by_hand(self):
        """Two seats, two frequencies: variances 1 and 4, means 11 and 22."""
        self.assertEqual(me._measure([[10.0, 20.0], [12.0, 24.0]]), (2.5, 11.0, 16.5))
        self.assertEqual(me._metrics([[10.0, 20.0], [12.0, 24.0]]), {
            'seat_variance_db2': 2.5, 'seat_std_db': 1.581, 'ripple_db': 11.0, 'worst_seat_ripple_db': 12.0,
            'mean_level_db': 16.5})

    def test_equal_seats_have_no_variance(self):
        seat = {'position_m': [3.0, 2.0, 1.2]}
        self.assertEqual(me.evaluate_layout(array(seats=[seat, dict(seat)]))['seat_variance_db2'], 0)

    def test_evaluate_agrees_with_the_levels(self):
        rows = [seat['levels_db'] for seat in me.seat_levels(array())['seats']]
        self.assertAlmostEqual(me.evaluate_layout(array())['worst_seat_ripple_db'], max(max(row) - min(row) for row in rows),
                               places=2)

    def test_band_is_25_to_100_hz(self):
        self.assertEqual(me.seat_levels(array())['freqs_hz'], [float(freq) for freq in range(25, 101)])


# ---- search --------------------------------------------------------------------------------------
@expand
class SearchTests(Case):
    @each(PRESETS)
    def test_less_variance_and_no_more_ripple(self, name):
        metrics = plan(name)['metrics']
        self.assertLess(metrics['aligned']['seat_variance_db2'], 0.75 * metrics['before']['seat_variance_db2'])
        self.assertLessEqual(metrics['aligned']['ripple_db'], metrics['before']['ripple_db'])
        self.assertLessEqual(metrics['after']['ripple_db'], metrics['aligned']['ripple_db'])

    @each({**{name: name for name in PRESETS}, 'three': array(3), 'four': array(4), 'live_room': array(rt60_s=2.0)})
    def test_settings_are_within_the_limits(self, layout):
        settings = plan(layout)['settings']
        for item in settings:
            self.assertTrue(0 <= item['delay_ms'] <= 20)
            self.assertTrue(-12 <= item['trim_db'] <= 0)
            self.assertIn(item['polarity'], (1, -1))
            self.assertAlmostEqual(item['delay_ms'] * 10, round(item['delay_ms'] * 10))
            self.assertEqual(item['trim_db'] * 2, round(item['trim_db'] * 2))
        self.assertEqual(min(item['delay_ms'] for item in settings), 0)     # no delay or cut that all subs share
        self.assertEqual(max(item['trim_db'] for item in settings), 0)
        self.assertEqual(settings[0]['polarity'], 1)

    @each(PRESETS)
    def test_no_single_step_is_better(self, name):
        layout = me._parse(name)
        search = me._Search(layout, me.BAND_FREQS_HZ)
        state = tuple((round(item['delay_ms'] * 10), item['polarity'], round(-item['trim_db'] * 2))
                      for item in plan(name)['settings'])
        best = search.cost(search.total(state), state)
        for index, part in enumerate(state):
            for moved in me._fine_delay(*part) + me._fine_trim(*part):
                trial = (*state[:index], moved, *state[index + 1:])
                self.assertGreaterEqual(search.cost(search.total(trial), trial), best - 1e-3)

    @each(PRESETS)
    def test_better_than_polarity_alone(self, name):
        layout = me._parse(name)
        search = me._Search(layout, me.BAND_FREQS_HZ)
        state = tuple((round(item['delay_ms'] * 10), item['polarity'], round(-item['trim_db'] * 2))
                      for item in plan(name)['settings'])
        for start in me._starts(layout):
            self.assertLessEqual(search.cost(search.total(state), state), search.cost(search.total(start), start) + 1e-9)

    def test_search_and_report_use_the_same_model(self):
        """The search has its own fast sum; it has to agree with the public one."""
        layout = me._parse(array(3))
        search = me._Search(layout, me.BAND_FREQS_HZ)
        variance, ripple, mean = search.measure(search.total(((0, 1, 0), (57, -1, 5), (200, 1, 24))))
        metrics = me.evaluate_layout(array(3), [NEUTRAL, {'delay_ms': 5.7, 'polarity': -1, 'trim_db': -2.5},
                                                {'delay_ms': 20.0, 'polarity': 1, 'trim_db': -12.0}])
        for value, key in ((variance, 'seat_variance_db2'), (ripple, 'ripple_db'), (mean, 'mean_level_db')):
            self.assertAlmostEqual(value, metrics[key], places=3)

    def test_normal_form(self):
        """Taking away what all subs share changes the volume only."""
        self.assertEqual(me._normal(((30, -1, 4), (10, 1, 9))), ((20, 1, 0), (0, -1, 5)))

    def test_nothing_to_gain(self):
        """Subs at one place act as one: no setting changes the difference between the seats, so none is made."""
        place = {'position_m': [0.3, 0.4, 0.3], 'enclosure': 'sealed'}
        report = plan(array(subs=[place, dict(place)]))
        self.assertEqual([{key: item[key] for key in NEUTRAL} for item in report['settings']], [NEUTRAL] * 2)
        self.assertEqual([flag['code'] for flag in report['safety']['flags']], ['NO_BETTER_ALIGNMENT'])

    def test_a_loss_of_level_is_flagged(self):
        with mock.patch.object(me, '_best_settings', return_value=(me._Setting(0.0, 1, 0.0), me._Setting(0.0, -1, 0.0))):
            place = {'position_m': [0.3, 0.4, 0.3], 'enclosure': 'sealed'}
            report = me.optimize_layout(array(subs=[place, {**place, 'position_m': [0.4, 0.4, 0.3]}]))
        self.assertEqual([flag['code'] for flag in report['safety']['flags']], ['LEVEL_LOSS'])
        self.assertIn('Do not make up for it with a boost', report['safety']['flags'][0]['message'])

    def test_same_result_in_every_process(self):
        """Also with another order of sets and dicts, and without what this process has in its cache."""
        code = f'import json; from garage_audio import multi_sub_modal_engine as me; print(json.dumps(me.optimize_layout({PORTED!r})))'
        for seed in ('1', '2'):
            done = subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, env={'PYTHONHASHSEED': seed},
                                  capture_output=True, text=True, timeout=120, check=True)
            self.assertEqual(json.loads(done.stdout), plan(PORTED))

    def test_input_is_not_changed(self):
        layout = ported(32.0)
        before = copy.deepcopy(layout)
        me.optimize_layout(layout)
        self.assertEqual(layout, before)

    def test_lists_and_tuples_are_alike(self):
        layout = array()
        layout['subs'], layout['seats'] = tuple(layout['subs']), tuple(layout['seats'])
        self.assertEqual(me.optimize_layout(layout), plan(array()))


# ---- shared EQ -----------------------------------------------------------------------------------
@expand
class SharedEqTests(Case):
    @each({f'{name}_{count}': (name, count) for name in PRESETS for count in (0, 3, 5)})
    def test_only_cuts(self, case):
        report = plan(*case)
        self.assertLessEqual(len(report['shared_eq']), case[1])
        for band in report['shared_eq']:
            self.assertTrue(-12 <= band['gain_db'] < 0)
            self.assertTrue(0.5 <= band['q'] <= 4)
            self.assertTrue(25 <= band['freq_hz'] <= 100)

    @each(PRESETS)
    def test_no_seat_gets_louder_anywhere(self, name):
        report = plan(name, 5)
        for seat in range(len(report['seats'])):
            aligned, after = (level(name, report['settings'], eq, seat=seat) for eq in ((), report['shared_eq']))
            self.assertTrue(all(new <= old for old, new in zip(aligned, after)))

    @each(PRESETS)
    def test_it_never_changes_the_difference_between_seats(self, name):
        metrics = plan(name)['metrics']
        self.assertEqual(metrics['aligned']['seat_variance_db2'], metrics['after']['seat_variance_db2'])

    def test_it_lowers_a_peak_and_leaves_a_null_alone(self):
        """One peak of 9 dB at 40 Hz and one null of 20 dB at 80 Hz, the same at all seats."""
        layout = me._parse(array())
        row = [9 * math.exp(-((freq - 40) / 4) ** 2) - 20 * math.exp(-((freq - 80) / 3) ** 2) for freq in me.BAND_FREQS_HZ]

        def levels(_, __, bands, freqs):
            return [[value + sum(me._db(me._peaking(band, freq)) for band in bands) for value, freq in zip(row, freqs)]] * 3
        me._best_eq.cache_clear()
        self.addCleanup(me._best_eq.cache_clear)
        with mock.patch.object(me, '_levels', levels):
            bands = me._best_eq(layout, (me._Setting(),) * 2, 5)
        self.assertTrue(bands)
        self.assertTrue(all(abs(band.freq_hz - 40) < 12 and band.gain_db < 0 for band in bands), bands)

    def test_an_even_response_gets_none(self):
        me._best_eq.cache_clear()
        self.addCleanup(me._best_eq.cache_clear)
        with mock.patch.object(me, '_levels', lambda _, __, ___, freqs: [[3.0] * len(freqs)] * 3):
            self.assertEqual(me._best_eq(me._parse(array()), (me._Setting(),) * 2, 5), ())

    def test_smoothing(self):
        freqs = me.BAND_FREQS_HZ
        for value in me._smoothed([[4.0] * len(freqs)] * 2, freqs):
            self.assertAlmostEqual(value, 4.0)
        spike = [30.0 if freq == 60 else 0.0 for freq in freqs]
        wanted = 10 * math.log10((10 ** 3 + 6) / 7)     # 57 to 63 Hz are within 1/12 octave of 60 Hz
        self.assertAlmostEqual(me._smoothed([spike], freqs)[freqs.index(60.0)], wanted)

    @each({'one': 1.0, 'text': '3', 'true': True, 'minus': -1, 'six': 6, 'none': None, 'nan': NAN, 'huge': 10 ** 400})
    def test_band_count(self, value):
        self.assertIn('max_eq_bands', self.refused(me.optimize_layout, array(), value))


# ---- safety limits -------------------------------------------------------------------------------
SETTING_LIMITS = {'delay_low': ('delay_ms', -0.001), 'delay_high': ('delay_ms', 20.001), 'boost': ('trim_db', 0.001),
                  'trim_low': ('trim_db', -12.001), 'polarity_zero': ('polarity', 0), 'polarity_two': ('polarity', 2),
                  'polarity_half': ('polarity', 0.5), 'delay_none': ('delay_ms', None), 'trim_none': ('trim_db', None),
                  **{f'{field}_{label}': (field, value) for field in NEUTRAL for label, value in NOT_NUMBERS.items()}}
EQ_LIMITS = {'boost': ('gain_db', 0.001), 'too_deep': ('gain_db', -12.001), 'freq_low': ('freq_hz', 19.9),
             'freq_high': ('freq_hz', 120.1), 'q_low': ('q', 0.49), 'q_high': ('q', 8.1), 'q_zero': ('q', 0),
             **{f'{field}_{label}': (field, value) for field in CUT for label, value in NOT_NUMBERS.items()}}


@expand
class SettingLimitTests(Case):
    @each(SETTING_LIMITS)
    def test_setting(self, case):
        settings = [NEUTRAL, {**NEUTRAL, case[0]: case[1]}]
        for name in ('build_camilladsp_config', 'emit_camilladsp_yaml', 'evaluate_layout', 'seat_levels', 'modal_excitation'):
            self.assertIn(f'settings[1].{case[0]}', self.refused(getattr(me, name), array(), settings))

    @each(EQ_LIMITS)
    def test_eq(self, case):
        for name in ('build_camilladsp_config', 'emit_camilladsp_yaml', 'evaluate_layout', 'seat_levels'):
            self.assertIn(f'shared_eq[0].{case[0]}',
                          self.refused(getattr(me, name), array(), [NEUTRAL] * 2, [{**CUT, case[0]: case[1]}]))

    @each({'one_too_few': [NEUTRAL], 'one_too_many': [NEUTRAL] * 3, 'text': 'xx', 'object': NEUTRAL, 'none_inside': [None] * 2,
           'unknown': [NEUTRAL, {**NEUTRAL, 'gain_db': 3.0}], 'missing': [NEUTRAL, {'delay_ms': 0.0}],
           'swapped_names': [{**NEUTRAL, 'name': 'sub_2'}, {**NEUTRAL, 'name': 'sub_1'}]})
    def test_list_of_settings(self, settings):
        self.refused(me.build_camilladsp_config, array(), settings)

    def test_a_configuration_needs_stated_settings(self):
        self.refused(me.build_camilladsp_config, array(), None)

    @each({'six': [CUT] * 6, 'object': CUT, 'text': 'x', 'none': None, 'shelf': [{**CUT, 'type': 'Lowshelf'}]})
    def test_list_of_eq(self, bands):
        self.refused(me.build_camilladsp_config, array(), [NEUTRAL] * 2, bands)

    def test_both_ends_are_allowed(self):
        settings = [{'delay_ms': 0, 'polarity': -1, 'trim_db': -12}, {'delay_ms': 20, 'polarity': 1.0, 'trim_db': 0}]
        bands = [{'freq_hz': 20, 'gain_db': -12, 'q': 0.5}, {'freq_hz': 120, 'gain_db': 0, 'q': 8}]
        self.protected(array(), me.build_camilladsp_config(array(), settings, bands))

    @each({**{label: [value] for label, value in NOT_NUMBERS.items()}, 'low': [9.9], 'high': [200.1], 'none': [],
           'too_many': [50.0] * 513, 'a_text': '50'})
    def test_frequencies(self, freqs):
        self.assertIn('freqs_hz', self.refused(me.seat_levels, array(), None, (), freqs))


@expand
class LayoutLimitTests(Case):
    @each([0, 1, 5])
    def test_number_of_subs(self, count):
        self.assertIn('2 to 4', self.refused_everywhere(array(count)))

    @each([0, 1, 9])
    def test_number_of_seats(self, count):
        self.assertIn('2 to 8', self.refused_everywhere(array(seats=[{'position_m': [1, 1, 1]}] * count)))

    @each({'zero': 0, 'negative': -6.0, 'too_small': 1.79, 'too_large': 15.1, 'none': None, **NOT_NUMBERS})
    def test_dimension(self, value):
        for axis in range(3):
            dimensions = list(DIMENSIONS)
            dimensions[axis] = value
            self.assertIn(f"dimensions_m[{'xyz'[axis]}]", self.refused_everywhere(array(dimensions_m=dimensions)))
            self.refused(me.room_modes, dimensions)

    @each({'two': [6.0, 5.0], 'four': [6.0, 5.0, 2.5, 1.0], 'text': '652', 'none': None, 'object': {'x': 6}})
    def test_dimensions(self, value):
        self.refused_everywhere(array(dimensions_m=value))
        self.refused(me.room_modes, value)

    @each({'behind': (0, -0.01), 'beyond_length': (0, 6.01), 'beyond_width': (1, 5.01), 'above': (2, 2.51),
           'below': (2, -0.01), 'none': (0, None), **{label: (1, value) for label, value in NOT_NUMBERS.items()}})
    def test_position(self, case):
        axis, value = case
        for group in ('subs', 'seats'):
            layout = array()
            layout[group][1]['position_m'][axis] = value
            self.assertIn(f"{group}[1].position_m[{'xyz'[axis]}]", self.refused_everywhere(layout))

    def test_walls_are_inside(self):
        me.evaluate_layout(with_sub(position_m=[6.0, 5.0, 2.5]))
        me.evaluate_layout(with_sub(position_m=[0, 0, 0]))

    @each({f'{field}_{label}': (field, value) for field in ('rt60_s', 'limiter_dbfs', 'crossover_hz')
           for label, value in {**NOT_NUMBERS, 'zero': 0, 'far': 1e9}.items()})
    def test_number(self, case):
        self.assertIn(case[0], self.refused_everywhere(array(**{case[0]: case[1]})))

    @each({'zero': 0.0, 'above': -0.09, 'positive': 3.0, 'below': -12.01, 'none': None})
    def test_limiter(self, value):
        self.assertIn('-12 to -0.1 dBFS', self.refused_everywhere(array(limiter_dbfs=value)))

    @each({'none': None, 'list': [], 'number': 3, 'bool': True, 'empty': {}, 'unknown_field': array(boost_db=3),
           'number_as_field': {**array(), 1: 2}, 'no_seats': {key: value for key, value in array().items() if key != 'seats'}})
    def test_layout(self, value):
        self.refused_everywhere(value)

    def test_unknown_preset(self):
        self.refused_everywhere('garage', code='unknown_preset')
        for value in (None, 3, ['four_corner_bay'], ''):
            self.refused(me.preset_layout, value, code='unknown_preset')

    @each({'empty': '', 'line_break': 'a\nb: 1', 'escape': '\x1b[31m', 'colon': 'a: b', 'hash': 'a #b', 'quote': 'a"b',
           'long': 'a' * 65, 'number': 3, 'none': None, 'not_ascii': 'b\u00e4r', 'dash': '- a', 'trailing_break': 'a\n'})
    def test_name(self, value):
        """A name goes into the comments of the YAML and to the terminal."""
        for layout in (array(name=value), array()):
            if 'name' not in layout:
                layout['subs'][1]['name'] = value
            self.refused_everywhere(layout)

    def test_names_are_unique(self):
        self.assertIn('different', self.refused_everywhere(with_sub(name='sub_1')))
        layout = array()
        layout['seats'][0]['name'] = 'seat_2'
        self.refused_everywhere(layout)

    def test_unknown_field_of_a_sub_is_not_ignored(self):
        """A misspelled port tuning must not disappear."""
        self.assertIn('unknown field', self.refused_everywhere(with_sub(port_tuning_hz=30), code='unknown_field'))


@expand
class PortedTests(Case):
    @each({'at_least_18': (20.0, 18.0), 'where_both_meet': (24.0, 18.0), 'three_quarters': (32.0, 24.0),
           'high': (40.0, 30.0), 'highest': (80.0, 60.0), 'sealed': (None, 18.0)})
    def test_floor(self, case):
        self.assertEqual(me.subsonic_floor_hz(case[0]), case[1])

    @each({'zero': 0, 'negative': -30.0, 'too_low': 9.9, 'too_high': 80.1, **NOT_NUMBERS})
    def test_invalid_tuning(self, value):
        self.assertIn('fb_hz', self.refused_everywhere(ported(value)))
        self.refused(me.subsonic_floor_hz, value)

    def test_without_tuning(self):
        self.assertIn('port tuning', self.refused_everywhere(ported(None), code='missing_port_tuning'))
        layout = ported(30.0)
        layout['subs'][1]['fb_hz'] = None
        self.refused_everywhere(layout, code='missing_port_tuning')

    def test_enclosure_has_no_default(self):
        self.refused_everywhere(with_sub(enclosure=None), code='missing_field')

    @each({'unknown': 'horn', 'case': 'Ported', 'bool': True, 'list': ['ported'], 'number': 1})
    def test_enclosure(self, value):
        self.refused_everywhere(with_sub(enclosure=value))

    def test_a_sealed_sub_with_a_tuning_is_a_contradiction(self):
        self.refused_everywhere(with_sub(fb_hz=30.0))

    @each({'missing': (32.0, None, 24.0, 'SUBSONIC_HPF_ADDED'), 'too_low': (32.0, 20.0, 24.0, 'SUBSONIC_HPF_RAISED'),
           'below_18': (20.0, 10.0, 18.0, 'SUBSONIC_HPF_RAISED'), 'just_right': (32.0, 24.0, 24.0, None),
           'higher_is_kept': (32.0, 30.0, 30.0, None)})
    def test_highpass(self, case):
        """In the filters of the output, the report, the flags and the YAML alike."""
        tuning, stated, used, code = case
        layout = ported(tuning, stated)
        report = plan(layout)
        config = report['camilladsp']['config']
        self.protected(layout, config)
        self.assertEqual(config['filters']['sub_2_subsonic']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': used, 'order': 4})
        self.assertIn('sub_2_subsonic', config['pipeline'][2]['names'])
        self.assertEqual(report['subs'][1]['subsonic_hpf_hz'], used)
        flags = [(flag['code'], flag['sub']) for flag in report['safety']['flags'] if flag['code'].startswith('SUBSONIC')]
        self.assertEqual(flags, [(code, 'sub_2')] if code else [])
        self.assertEqual(re.findall(r'SUBSONIC_HPF_\w+', report['camilladsp']['yaml']), [code] if code else [])

    def test_a_sealed_sub_has_a_highpass_too(self):
        self.assertEqual(plan(array())['subs'][0]['subsonic_hpf_hz'], 18.0)
        report = plan(with_sub(subsonic_hpf_hz=8.0))
        self.assertEqual(report['camilladsp']['config']['filters']['sub_2_subsonic']['parameters']['freq'], 18.0)
        self.assertIn('SUBSONIC_HPF_RAISED', [flag['code'] for flag in report['safety']['flags']])

    @each({'low': 4.9, 'high': 80.1, 'zero': 0, **NOT_NUMBERS})
    def test_invalid_highpass(self, value):
        self.assertIn('subsonic_hpf_hz', self.refused_everywhere(ported(30.0, value)))

    @each([24.0000013, 30.0001, 33.333333, 35.7, 28.123456789])
    def test_rounding_never_lowers_the_corner(self, tuning):
        config = me.build_camilladsp_config(ported(tuning), [NEUTRAL] * 2)
        corner = config['filters']['sub_2_subsonic']['parameters']['freq']
        self.assertGreaterEqual(corner, 0.75 * tuning)
        self.assertLess(corner, 0.75 * tuning + 0.002)

    def test_two_tunings(self):
        layout = ported(40.0)
        layout['subs'][0].update(enclosure='ported', fb_hz=25.0)
        config = me.build_camilladsp_config(layout, [NEUTRAL] * 2)
        self.protected(layout, config)
        self.assertEqual([config['filters'][f'sub_{index}_subsonic']['parameters']['freq'] for index in (1, 2)], [18.75, 30.0])

    def test_crossover_below_the_highpass(self):
        self.assertIn('crossover_hz', self.refused_everywhere({**ported(80.0), 'crossover_hz': 60.0}))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def put(*path):
    """A change of a configuration: the last item is the value, those before it are the way there."""
    *path, key, value = path

    def change(config):
        functools.reduce(lambda part, step: part[step], path, config)[key] = value
    return change


def names(output, change):
    return lambda config: change(config['pipeline'][output + 1]['names'])


def sources(output=0, **values):
    """A change of every mixer source of one output."""
    def change(config):
        for source in config['mixers']['stereo_to_subs']['mapping'][output]['sources']:
            source.update(values)
    return change


def another_trim(config):
    config['filters']['more'] = {'type': 'Gain', 'parameters': {'gain': -11.9}}
    names(0, lambda chain: chain.__setitem__(slice(1, 1), ['more', 'more']))(config)


COMPRESSOR = {'type': 'Compressor', 'parameters': {'channels': 3, 'attack': 0.01, 'release': 0.1, 'threshold': -20.0,
                                                   'factor': 4.0, 'makeup_gain': 0.0}}


def compress(config):
    config['processors'] = {'loud': COMPRESSOR}
    config['pipeline'].append({'type': 'Processor', 'name': 'loud'})


TAMPERED = {
    'compressor': compress, 'unused_compressor': put('processors', {'loud': COMPRESSOR}),
    'trim_boost': put('filters', 'sub_1_trim', 'parameters', 'gain', 1.0),
    'small_linear_boost': put('filters', 'sub_1_trim', 'parameters', {'gain': -1.05, 'scale': 'linear', 'inverted': False,
                                                                      'mute': False}),
    'eq_boost': put('filters', 'shared_cut_1', 'parameters', 'gain', 0.5),
    'mixer_boost': put('mixers', 'stereo_to_subs', 'mapping', 0, 'sources', 0, 'gain', 6.0),
    'highpass_low': put('filters', 'sub_1_subsonic', 'parameters', 'freq', 23.9),
    'highpass_of_the_sealed_sub_low': put('filters', 'sub_3_subsonic', 'parameters', 'freq', 17.9),
    'highpass_of_second_order': put('filters', 'sub_1_subsonic', 'parameters', 'order', 2),
    'highpass_gone': names(0, lambda chain: chain.remove('sub_1_subsonic')),
    'highpass_of_the_sealed_sub_gone': names(2, lambda chain: chain.remove('sub_3_subsonic')),
    'step_bypassed': put('pipeline', 1, 'bypassed', True),
    'step_gone': lambda config: config['pipeline'].pop(),
    'limiter_gone': names(1, lambda chain: chain.remove('sub_limiter')),
    'limiter_not_last': names(0, lambda chain: chain.insert(0, chain.pop())),
    'limiter_at_0': put('filters', 'sub_limiter', 'parameters', 'clip_limit', 0.0),
    'limiter_high': put('filters', 'sub_limiter', 'parameters', 'clip_limit', -0.05),
    'limiter_low': put('filters', 'sub_limiter', 'parameters', 'clip_limit', -12.5),
    'limiter_nan': put('filters', 'sub_limiter', 'parameters', 'clip_limit', NAN),
    'delay_long': put('filters', 'sub_1_delay', 'parameters', 'delay', 20.5),
    'delay_negative': put('filters', 'sub_1_delay', 'parameters', 'delay', -1.0),
    'shelf': put('filters', 'shared_cut_1', {'type': 'Biquad', 'parameters': {'type': 'Lowshelf', 'freq': 50.0, 'q': 0.7,
                                                                               'gain': -3.0}}),
    'volume_can_boost': put('devices', 'volume_limit', 6.0), 'no_volume_limit': lambda config: config['devices'].pop('volume_limit'),
    'no_filters': lambda config: config.pop('filters'), 'no_pipeline': lambda config: config.pop('pipeline'),
    'no_devices': lambda config: config.pop('devices'), 'filters_as_text': put('filters', 'x'),
    'unused_mixer_boost': put('mixers', 'spare', {'channels': {'in': 2, 'out': 1}, 'mapping': [
        {'dest': 0, 'sources': [{'channel': 0, 'gain': 3.0}]}]}),
    'unused_mixer_unreadable': put('mixers', 'spare', 'x'),
}
# Levels outside the limits that the linter alone accepts, on a layout with trims of -12 and 0 dB: a boost in the mixer hides
# behind the trim after it.
OUTSIDE_LIMITS = {
    'mixer_boost_offset_by_the_trim': sources(gain=5.0), 'mixer_linear_boost': sources(gain=1.5, scale='linear'),
    'mixer_linear_cut': sources(gain=0.5, scale='linear'), 'mixer_legs_add_up_to_a_boost': sources(gain=0.0),
    'mixer_legs_without_a_gain': sources(gain=None), 'mixer_cut_too_deep': sources(1, gain=-40.0),
    'mixer_legs_of_opposite_polarity': put('mixers', 'stereo_to_subs', 'mapping', 0, 'sources', [
        {'channel': 0, 'gain': 0.0}, {'channel': 1, 'gain': 0.0, 'inverted': True}]),
    'trim_too_deep': put('filters', 'sub_1_trim', 'parameters', 'gain', -40.0),
    'trim_just_too_deep': put('filters', 'sub_1_trim', 'parameters', 'gain', -12.01),
    'trims_add_up_too_deep': another_trim, 'trim_muted': put('filters', 'sub_2_trim', 'parameters', 'mute', True),
    'cut_too_deep': put('filters', 'shared_cut_1', 'parameters', 'gain', -40.0),
    'cut_just_too_deep': put('filters', 'shared_cut_1', 'parameters', 'gain', -12.01),
    'cut_repeated': names(0, lambda chain: chain.__setitem__(slice(1, 1), ['shared_cut_1'] * 5)),
}


@expand
class CamillaTests(Case):
    @each({f'{name}_{count}': (name, count) for name in PRESETS for count in (0, 5)})
    def test_preset(self, case):
        part = plan(*case)['camilladsp']
        self.protected(case[0], part['config'])
        self.assertEqual(part['lint'], {'ok': True, 'violations': [], 'warnings': []})
        self.assertEqual(me.verify_config(case[0], part['config']), part['lint'])

    @each(PRESETS)
    def test_yaml_is_the_same_as_the_dict(self, name):
        part = plan(name)['camilladsp']
        self.assertEqual(read_yaml(part['yaml']), part['config'])
        self.protected(name, read_yaml(part['yaml']))

    @each({f'{count}_{kind}_{crossover}': (count, kind, crossover) for count in (2, 3, 4)
           for kind in ('sealed', 'ported', 'mixed') for crossover in (None, 80.0, 200.0)})
    def test_at_the_ends_of_the_limits(self, case):
        count, kind, crossover = case
        layout = array(count, limiter_dbfs=-0.1, crossover_hz=crossover)
        for index, sub in enumerate(layout['subs']):
            if kind == 'ported' or kind == 'mixed' and index == 1:
                sub.update(enclosure='ported', fb_hz=(22.0, 30.0000013, 35.7, 60.0)[index])
        settings = [{'delay_ms': delay, 'polarity': sign, 'trim_db': trim} for delay, sign, trim in (
            (0.0, 1, 0.0), (20.0, -1, -12.0), (1e-9, 1, -1e-9), (19.9999999, -1, -3.3))][:count]
        config = me.build_camilladsp_config(layout, settings, [CUT] * 5)
        self.protected(layout, config)
        self.assertEqual(read_yaml(me.emit_camilladsp_yaml(layout, settings, [CUT] * 5)), config)

    def test_the_emitted_filters_do_what_the_model_says(self):
        """Level and phase of each output from the linter's own evaluation, against the drive in the model."""
        report = plan(PORTED)
        layout, freqs = me._parse(PORTED), [25.0, 32.0, 47.0, 63.0, 100.0]
        config = copy.deepcopy(report['camilladsp']['config'])
        for step in config['pipeline'][1:]:
            step['names'].remove('sub_lowpass')     # the crossover is not in the model
        found = dsp_linter.analyze_chain_response(config, frequencies_hz=freqs)
        bands = me._parse_eq(report['shared_eq'])
        self.assertTrue(bands)
        for sub, setting, channel in zip(layout.subs, me._parse_settings(report['settings'], layout), found['channels']):
            for at, freq in enumerate(freqs):
                wanted = me._highpass(sub.hpf_hz, freq) * me._drive(setting, freq) * math.prod(
                    me._peaking(band, freq) for band in bands)
                self.assertAlmostEqual(channel['magnitude_db'][at], me._db(wanted), delta=0.02)
                turn = cmath.rect(1, math.radians(channel['phase_deg'][at])) / (wanted / abs(wanted))
                self.assertAlmostEqual(math.degrees(cmath.phase(turn)), 0, delta=0.5)

    def test_settings_are_in_the_filters(self):
        report = plan('four_corner_bay')
        for index, item in enumerate(report['settings'], 1):
            filters = report['camilladsp']['config']['filters']
            self.assertEqual(filters[f'sub_{index}_delay']['parameters'],
                             {'delay': item['delay_ms'], 'unit': 'ms', 'subsample': True})
            self.assertEqual(filters[f'sub_{index}_trim']['parameters'],
                             {'gain': item['trim_db'], 'inverted': item['polarity'] == -1, 'mute': False})

    @each([2, 3, 4])
    def test_routing(self, count):
        config = me.build_camilladsp_config(array(count), [NEUTRAL] * count)
        mixer = config['mixers']['stereo_to_subs']
        self.assertEqual((mixer['channels'], config['devices']['playback']['channels']), ({'in': 2, 'out': count}, count))
        for row in mixer['mapping']:
            self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in row['sources']), 1.0)
        self.assertEqual({name for step in config['pipeline'][1:] for name in step['names']}, set(config['filters']))

    @each([-12.0, -6.5, -0.1])
    def test_limiter(self, value):
        layout = array(limiter_dbfs=value)
        for channel in self.lint(layout, me.build_camilladsp_config(layout, [NEUTRAL] * 2)):
            self.assertEqual(channel['limiter_ceiling_db'], value)

    @each(PRESETS)
    def test_no_processor_and_no_shelf(self, name):
        config = plan(name, 5)['camilladsp']['config']
        self.assertNotIn('processors', config)
        self.assertEqual({step['type'] for step in config['pipeline']}, {'Mixer', 'Filter'})
        for spec in config['filters'].values():
            self.assertIn(spec['type'], ('Biquad', 'BiquadCombo', 'Gain', 'Delay', 'Limiter'))
            self.assertNotIn('shelf', str(spec['parameters'].get('type')).lower())
        self.assertEqual(config['devices']['volume_limit'], 0)

    @each(TAMPERED)
    def test_tampered(self, change):
        config = copy.deepcopy(plan(PORTED)['camilladsp']['config'])
        self.assertTrue(me.verify_config(PORTED, config)['ok'])
        change(config)
        found = me.verify_config(PORTED, config)
        self.assertFalse(found['ok'])
        self.assertTrue(found['violations'])

    @each(OUTSIDE_LIMITS)
    def test_level_outside_the_limits(self, change):
        name = 'dual_opposed_midwall'
        config = me.build_camilladsp_config(name, [{**NEUTRAL, 'trim_db': -12}, NEUTRAL], [{**CUT, 'gain_db': -12.0}])
        self.assertTrue(me.verify_config(name, config)['ok'])
        change(config)
        self.assertEqual(dsp_linter.lint_dsp_config(config)['violations'], [])     # so it is this module that refuses it
        found = me.verify_config(name, config)
        self.assertFalse(found['ok'])
        self.assertRegex(' '.join(found['violations']), 'add up to|gain|mutes|more than 5 cuts')

    @each({'one_leg': put('mixers', 'stereo_to_subs', 'mapping', 0, 'sources', [{'channel': 0, 'gain': 0.0}]),
           'trim_at_its_end': put('filters', 'sub_2_trim', 'parameters', 'gain', -12.0), 'scale_named': sources(scale='dB')})
    def test_level_inside_the_limits(self, change):
        name = 'dual_opposed_midwall'
        config = me.build_camilladsp_config(name, [{**NEUTRAL, 'trim_db': -12}, NEUTRAL])
        change(config)
        self.assertEqual(me.verify_config(name, config), {'ok': True, 'violations': [], 'warnings': []})

    def test_main_speakers_are_added_after_the_check(self):
        """The order in the guide: with mains, there are more outputs than subs, and this check no longer fits."""
        name = 'dual_opposed_midwall'
        config = me.build_camilladsp_config(name, [NEUTRAL] * 2)
        self.assertTrue(me.verify_config(name, config)['ok'])
        config['devices']['playback']['channels'] = config['mixers']['stereo_to_subs']['channels']['out'] = 4
        config['mixers']['stereo_to_subs']['mapping'] += [
            {'dest': 2 + side, 'sources': [{'channel': side, 'gain': 0.0}]} for side in (0, 1)]
        config['filters']['mains_highpass'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'LinkwitzRileyHighpass', 'freq': 100.0, 'order': 4}}
        config['pipeline'].append({'type': 'Filter', 'channels': [2, 3], 'names': ['mains_highpass', 'sub_limiter']})
        self.assertEqual(dsp_linter.lint_dsp_config(config)['violations'], [])
        self.assertIn('There must be exactly 2 outputs, one for each sub.', me.verify_config(name, config)['violations'])

    def test_the_metrics_leave_the_crossover_out(self):
        """As the guide says: the low-pass of all subs is the same at every seat, and is not in the levels."""
        self.assertEqual(me.evaluate_layout(array(crossover_hz=60.0)), me.evaluate_layout(array()))

    @each({'none': None, 'text': 'x', 'list': [], 'empty': {}, 'number': 3, 'nan': NAN})
    def test_verify_never_raises_for_a_configuration(self, config):
        self.assertFalse(me.verify_config(array(), config)['ok'])

    def test_verify_refuses_a_wrapped_configuration(self):
        """The linter would look inside, so the outer keys would go unnoticed."""
        config = plan(PORTED)['camilladsp']['config']
        self.assertFalse(me.verify_config(PORTED, {'config': config})['ok'])

    def test_an_unexpected_error_is_unsafe(self):
        with mock.patch.object(me, 'lint_dsp_config', side_effect=RuntimeError('x')):
            self.assertEqual(me.verify_config(array(), {})['violations'], ['The configuration could not be verified (RuntimeError).'])

    @each(['build_camilladsp_config', 'emit_camilladsp_yaml'])
    def test_nothing_is_given_out_with_a_violation(self, name):
        bad = {'violations': ['Something.'], 'warnings': [], 'channels': []}
        with mock.patch.object(me, 'lint_dsp_config', return_value=bad):
            self.assertIn('Something.', self.refused(getattr(me, name), array(), [NEUTRAL] * 2, code='unsafe_config'))

    def test_no_real_device(self):
        devices = plan(PORTED)['camilladsp']['config']['devices']
        for side in ('capture', 'playback'):
            self.assertRegex(devices[side]['device'], '^hw:[A-Z]+_PLACEHOLDER$')

    @each(['no', 'null', '12', '1.5', '1e5', '0x1F', '1_000', '2026-12-31', 'true', 'a - b', 'Rear (left)'])
    def test_a_name_that_yaml_would_misread(self, name):
        layout = with_sub(name=name)
        config = me.build_camilladsp_config(layout, [NEUTRAL] * 2)
        found = read_yaml(me.emit_camilladsp_yaml(layout, [NEUTRAL] * 2))
        self.assertEqual(found, config)
        self.assertEqual(found['mixers']['stereo_to_subs']['labels'], ['sub_1', name])

    def test_notes(self):
        without, given = (me.emit_camilladsp_yaml(array(**more), [NEUTRAL] * 2) for more in ({}, {'crossover_hz': 80.0}))
        self.assertIn('# The subs have no low-pass here', without)
        self.assertNotIn('no low-pass', given)
        self.assertTrue(without.isascii() and without.endswith('\n'))


# ---- reports and command line --------------------------------------------------------------------
@expand
class ReportTests(Case):
    @each(PRESETS)
    def test_json(self, name):
        report = plan(name)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        self.assertEqual((report['applied'], report['live_sound_changed'], report['ok']), (False, False, True))
        self.assertEqual(report['name'], name)

    @each(PRESETS)
    def test_parts_can_be_used_again(self, name):
        report = plan(name)
        self.assertEqual(me.evaluate_layout(name, report['settings'], report['shared_eq']), report['metrics']['after'])
        self.assertEqual(me.build_camilladsp_config(name, report['settings'], report['shared_eq']),
                         report['camilladsp']['config'])

    def test_presets_cover_the_arrangements(self):
        found = {item['name']: item['subs'] for item in me.list_presets()}
        self.assertEqual(found, {'dual_opposed_midwall': 2, 'front_corner_rear_diagonal': 2, 'four_corner_bay': 4, PORTED: 3})
        for name in PRESETS:
            seats = {seat['name'] for seat in me.preset_layout(name)['seats']}
            self.assertLessEqual({'workbench', 'center_bay', 'patio_doorway'}, seats)

    def test_a_preset_is_a_copy(self):
        me.preset_layout(PORTED)['subs'][0]['position_m'][0] = 99
        self.assertEqual(me.preset_layout(PORTED)['subs'][0]['position_m'][0], 0.4)

    def test_text(self):
        text = me.format_report(plan(PORTED))
        for part in ('Seat variance', 'inverted', '[SUBSONIC_HPF_ADDED] front_left', 'limiter at -3 dBFS', me.SAFETY_NOTE,
                     'devices:'):
            self.assertIn(part, text)
        self.assertTrue(text.isascii())


@expand
class CommandLineTests(Case):
    def run_main(self, *arguments, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                found = me.main(list(arguments))
            except SystemExit as stop:
                found = stop.code
        self.assertEqual(found, status, err.getvalue())
        self.assertEqual(bool(err.getvalue()), status != 0)
        return out.getvalue(), err.getvalue()

    def run_layout(self, content, *arguments, status=0):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'garage.json'
            path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
            return self.run_main('--layout', str(path), *arguments, status=status)

    @each(PRESETS)
    def test_preset_as_json(self, name):
        self.assertEqual(json.loads(self.run_main('--preset', name, '--json')[0]), plan(name))

    @each(PRESETS)
    def test_preset_as_text_and_yaml(self, name):
        self.assertEqual(self.run_main('--preset', name)[0], me.format_report(plan(name)) + '\n')
        out = self.run_main('--preset', name, '--yaml')[0]
        self.assertEqual(read_yaml(out), plan(name)['camilladsp']['config'])

    def test_as_a_module(self):
        done = subprocess.run([sys.executable, '-B', *COMMAND.split()[1:], '--preset', PORTED, '--json'], cwd=ROOT,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout), plan(PORTED))

    def test_list(self):
        self.assertEqual([line.split()[0] for line in self.run_main('--list-presets')[0].splitlines()], list(PRESETS))
        self.assertEqual(json.loads(self.run_main('--list-presets', '--json')[0])['presets'], me.list_presets())

    def test_own_layout(self):
        layout = ported(32.0, 15.0)
        self.assertEqual(json.loads(self.run_layout(layout, '--json')[0]), plan(layout))
        self.assertIn('[SUBSONIC_HPF_RAISED]', self.run_layout(layout)[0])

    def test_options(self):
        report = json.loads(self.run_main('--preset', PORTED, '--limiter-dbfs', '-6', '--max-eq-bands', '0', '--json')[0])
        self.assertEqual((report['safety']['limiter_dbfs'], report['shared_eq']), (-6, []))
        self.assertEqual(report['camilladsp']['config']['filters']['sub_limiter']['parameters']['clip_limit'], -6)

    @each({'nothing': (), 'unknown_preset': ('--preset', 'garage'), 'two_sources': ('--preset', PORTED, '--list-presets'),
           'limiter_0': ('--preset', PORTED, '--limiter-dbfs', '0'), 'limiter_nan': ('--preset', PORTED, '--limiter-dbfs', 'nan'),
           'limiter_inf': ('--preset', PORTED, '--limiter-dbfs=-inf'), 'limiter_text': ('--preset', PORTED, '--limiter-dbfs', 'x'),
           'bands_6': ('--preset', PORTED, '--max-eq-bands', '6'), 'bands_text': ('--preset', PORTED, '--max-eq-bands', '1.5'),
           'two_forms': ('--preset', PORTED, '--json', '--yaml'), 'unknown': ('--preset', PORTED, '--boost', '3'),
           'no_file': ('--layout', '/no/such/file.json')})
    def test_refused(self, arguments):
        out, err = self.run_main(*arguments, status=2)
        self.assertEqual(out, '')
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    @each({'one_sub': array(1), 'outside': with_sub(position_m=[7, 1, 1]), 'no_tuning': ported(None), 'negative_tuning': ported(-30),
           'bool': array(rt60_s=True), 'text': 'four_corner_bay', 'list': [], 'broken': b'{', 'not_utf8': b'\xff',
           'nan': b'{"dimensions_m": [NaN, 5, 3]}', 'overflow': json.dumps(array()).replace('6.0', '1e999').encode(),
           'huge': json.dumps(array()).replace('6.0', '1' + '0' * 400).encode(), 'deep': b'[' * 100000,
           'large': b'"' + b'a' * me.MAX_INPUT_BYTES + b'"'})
    def test_refused_file(self, content):
        out, err = self.run_layout(content, '--json', status=2)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        report = json.loads(out)
        self.assertEqual((report['ok'], set(report['error'])), (False, {'code', 'message'}))
        self.assertNotIn('camilladsp', report)

    @each({'tuning': ('"fb_hz": 40.0', '"fb_hz": 40.0, "fb_hz": 20.0'), 'top': ('"name": "test"', '"name": "test", "name": "x"')})
    def test_a_field_given_twice(self, case):
        text = json.dumps({**ported(40.0), 'name': 'test'})
        self.assertIn(case[0], text)
        self.run_layout(text.encode(), '--json')
        out, err = self.run_layout(text.replace(*case).encode(), '--json', status=2)
        self.assertIn('given twice', err)
        self.assertEqual(json.loads(out)['error']['code'], 'invalid_file')

    def test_not_a_regular_file(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in (folder, os.path.join(folder, 'pipe'), folder + '\0'):
                if path.endswith('pipe'):
                    os.mkfifo(path)
                self.assertRegex(self.run_main('--layout', path, status=2)[1], r'\Aerror: layout: [^\n]+\n\Z')

    def test_a_reader_that_stops(self):
        with subprocess.Popen([sys.executable, '-B', *COMMAND.split()[1:], '--preset', PORTED], cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            process.stdout.close()
            self.assertEqual(process.stderr.read(), b'')
        self.assertEqual(process.returncode, 0)


# ---- module, runner and guide --------------------------------------------------------------------
@expand
class ModuleTests(Case):
    def test_only_the_standard_library(self):
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                self.assertTrue(all(item.name.split('.')[0] in sys.stdlib_module_names for item in node.names))
            elif isinstance(node, ast.ImportFrom) and not node.level:
                self.assertIn(node.module.split('.')[0], sys.stdlib_module_names)

    @each(['random', 'time', 'datetime', 'socket', 'subprocess', 'secrets', 'urllib'])
    def test_not_imported(self, name):
        self.assertNotRegex(MODULE.read_text(encoding='utf-8'), rf'(?m)^\s*(import|from) {name}\b')

    def test_is_in_the_runner(self):
        TESTS = runpy.run_path(str(ROOT / 'scripts/run-synthetic-tests'), run_name='runner')['TESTS']
        self.assertIn("multi_sub_modal_engine.py", TESTS)


class GuideTests(Case):
    """Every command and every Python block of the guide runs, and prints what the guide shows."""

    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')
        cls.blocks = re.findall(r'^```(\w+)\n(.*?)^```$', cls.text, re.M | re.S)

    def run_all(self, folder):
        """(shown, printed) of every block that is followed by its output; writes the JSON blocks as garage.json."""
        for index, (kind, code) in enumerate(self.blocks):
            if kind == 'json':
                (folder / 'garage.json').write_text(code, encoding='utf-8')
            if kind not in ('sh', 'python'):
                continue
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.chdir(folder):
                if kind == 'python':
                    exec(compile(code, f'{GUIDE.name} block {index}', 'exec'), {'__name__': 'guide'})
                else:
                    for line in code.splitlines():
                        self.assertTrue(line.startswith(COMMAND + ' '), line)
                        arguments, _, target = line[len(COMMAND):].partition(' > ')
                        printed = out if not target else io.StringIO()
                        with contextlib.redirect_stdout(printed):
                            self.assertEqual(me.main(arguments.split()), 0, line)
                        if target:
                            (folder / target).write_text(printed.getvalue(), encoding='utf-8')
            following = self.blocks[index + 1] if index + 1 < len(self.blocks) else ('', '')
            if following[0] == 'text':
                yield following[1], out.getvalue()

    def test_examples(self):
        with tempfile.TemporaryDirectory() as folder:
            pairs = list(self.run_all(Path(folder)))
        self.assertGreaterEqual(len(pairs), 4)
        for shown, printed in pairs:
            if shown.endswith('...\n'):         # the start of a long output
                shown = shown[:-4]
                self.assertTrue(printed.startswith(shown), f'\n{shown}\n---\n{printed[:len(shown)]}')
            else:
                self.assertEqual(shown, printed)

    def test_every_preset_and_option_is_described(self):
        for word in (*PRESETS, '--preset', '--layout', '--list-presets', '--limiter-dbfs', '--max-eq-bands', '--json', '--yaml',
                     'SUBSONIC_HPF_ADDED', 'SUBSONIC_HPF_RAISED', 'NO_BETTER_ALIGNMENT', 'LEVEL_LOSS'):
            self.assertIn(f'`{word}', self.text)

    def test_no_link_to_the_discussions(self):
        self.assertNotRegex(self.text, r'(?i)github\.com/\S*/discussions')


if __name__ == '__main__':
    unittest.main()
