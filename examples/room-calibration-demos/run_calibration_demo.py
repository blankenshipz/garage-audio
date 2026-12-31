#!/usr/bin/env python3
"""Try Garage Audio without hardware: three synthetic rooms, planned and safety-checked by the real modules.

    python3 examples/room-calibration-demos/run_calibration_demo.py

Python 3.13 and a checkout are enough: standard library only. It plays nothing, opens no audio device, writes no file
and applies nothing. The rooms are SYNTHETIC. The EQ plans, the subwoofer alignment, the diagnosis and every safety
verdict come from garage_audio. Only the impulse response of the slap echo and the left/right difference are worked
out here (see "Supplemental simulation").

Exit status: 0 = every check passed, 1 = a check failed or a demo file cannot be used.
"""
import copy
import math
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.audio_config import DEFAULT_PROTECTION, LAYOUTS, compile_graph, validate_protection, validate_spec
from garage_audio.audio_measure import HARD_CAP_DBFS, IDENTIFY_MAX_DBFS
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.listening_scenes import create as create_scene
from garage_audio.measurement_stimulus import identify_program, validate_program
from garage_audio.multisub_optimizer import audit_multisub_plan, optimize_multisub
from garage_audio.room_acoustics import analyze_room_modes, analyze_sbir, classify_measurement_features
from garage_audio.room_decay import analyze_decay
from garage_audio.target_curves import load_measurement, read_json_file, synthesize_cut_only_peq

HERE = Path(__file__).resolve().parent
DEMOS = (('01-bare-two-car-garage-boom.json', 'single_seat', ('speaker', 'expected', 'impulse', 'freqs_hz', 'db')),
         ('02-woodshop-asymmetric-wall.json', 'stereo_pair', ('placement', 'channels')),
         ('03-home-gym-dual-sub-alignment.json', 'dual_sub', ('positions_m', 'fault', 'measurement')))
COMMON = ('schema', 'id', 'kind', 'synthetic', 'title', 'description', 'room')
MAX_BYTES = 1024 * 1024
EQ_RANGE_HZ = (30.0, 300.0)         # bass only: above it the seat, not the room, decides most of the curve
MAX_BANDS = 6                       # what the device worker accepts per speaker
HEADROOM_DB = -6
OUTPUT = '/dev/null'                # named in the compiled graph; nothing opens it


class DemoError(Exception):
    """A demo file is wrong or a safety check failed."""


def require(condition, message):
    if not condition:
        raise DemoError(message)


# ---- loading -------------------------------------------------------------------------------------
def load_demo(name, kind, fields):
    demo = read_json_file(HERE / name, name, MAX_BYTES)
    require(isinstance(demo, dict) and set(demo) == {*COMMON, *fields}, f'{name}: unexpected or missing fields')
    require(demo['schema'] == 1 and demo['kind'] == kind, f'{name}: wrong schema or kind')
    require(demo['synthetic'] is True and 'SYNTHETIC' in demo['description'], f'{name}: must be marked as synthetic')
    if kind == 'single_seat':
        load_measurement(demo)
    elif kind == 'stereo_pair':
        require(set(demo['channels']) == {'left', 'right'}, f'{name}: needs a left and a right channel')
        left, right = (load_measurement(demo['channels'][side]) for side in ('left', 'right'))
        require(left[0] == right[0], f'{name}: both channels need the same frequencies')
    return demo                     # optimize_multisub validates the responses of the third kind


# ---- helpers -------------------------------------------------------------------------------------
def at(freqs, levels, freq_hz):
    return levels[min(range(len(freqs)), key=lambda index: abs(freqs[index] - freq_hz))]


def show_bands(bands):
    for band in bands:
        print(f"    cut {band['freq_hz']:6.1f} Hz  {band['gain_db']:+6.2f} dB  Q {band['q']:.2f}")


def correction(bands):
    """The bands of a plan in the form of a device configuration."""
    return [{'freq': band['freq_hz'], 'q': band['q'], 'gain': band['gain_db']} for band in bands]


def plan_eq(freqs, levels, reference=None):
    plan = synthesize_cut_only_peq(freqs, levels, 'flat-reference', max_bands=MAX_BANDS, min_freq_hz=EQ_RANGE_HZ[0],
                                   max_freq_hz=EQ_RANGE_HZ[1], reference_level_db=reference)
    curve = plan['predicted_curve']
    require(plan['bands'] and all(band['gain_db'] <= 0 for band in plan['bands']), 'the EQ plan is not cut-only')
    require(all(after <= before + 0.01 for before, after in zip(curve['before_db'], curve['after_db'])),
            'the EQ plan raises a frequency')
    return plan


def lint(spec, name, **options):
    """Compile a configuration as the device worker does and pass the result to the DSP linter."""
    report = lint_dsp_config(compile_graph(spec, OUTPUT), **options)
    require(report['safe'], f"{name}: the linter found: {'; '.join(report['violations'])}")
    peak = max(channel['peak_gain_db'] for channel in report['channels'])
    print(f"  Compiled and linted: {report['verdict'].upper()}, highest output gain {peak:+.1f} dB, "
          f"limiter at {max(channel['limiter_ceiling_db'] for channel in report['channels']):.1f} dBFS")
    return report


def stereo_spec(left, right):
    return {'schema': 2, 'layout': '2.0', 'outputs': {'main_left': 1, 'main_right': 2}, 'headroom_db': HEADROOM_DB,
            'correction': {'main_left': correction(left), 'main_right': correction(right)}}


# ---- Supplemental simulation (not part of garage_audio) ------------------------------------------
def simulated_impulse(spec):
    """A direct sound, its reflections and a decaying noise tail. A drawing of an echo, not a room model."""
    rate, noise = spec['sample_rate_hz'], random.Random(7)
    tail = 10 ** (spec['tail_db'] / 20)
    out = [tail * noise.uniform(-1, 1) * 10 ** (-3 * index / rate / spec['rt60_s'])
           for index in range(int(rate * spec['rt60_s']))]
    out[0] = 1.0
    for reflection in spec['reflections']:
        out[round(reflection['delay_ms'] * rate / 1000)] += 10 ** (reflection['relative_db'] / 20)
    return out


def filtered(samples, bands, rate):
    """The samples after the peaking cuts (RBJ biquads), to show what EQ does to an echo."""
    for band in bands:
        size, omega = 10 ** (band['gain_db'] / 40), 2 * math.pi * band['freq_hz'] / rate
        alpha, middle = math.sin(omega) / (2 * band['q']), -2 * math.cos(omega)
        scale = 1 + alpha / size
        b0, b1, b2 = (1 + alpha * size) / scale, middle / scale, (1 - alpha * size) / scale
        a1, a2 = middle / scale, (1 - alpha / size) / scale
        x1 = x2 = y1 = y2 = 0.0
        out = []
        for x in samples:
            y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x1, x2, y1, y2 = x, x1, y, y1
            out.append(y)
        samples = out
    return samples


def channel_difference(left, right, freqs, low=40, high=200):
    values = [abs(a - b) for freq, a, b in zip(freqs, left, right) if low <= freq <= high]
    return sum(values) / len(values)


# ---- the three rooms -----------------------------------------------------------------------------
def heading(number, demo):
    room = demo['room']
    print(f"\n[{number}] {demo['title']}")
    print(f"  Room {room['length_m']:g} x {room['width_m']:g} x {room['height_m']:g} m, synthetic data")


def garage(demo):
    heading(1, demo)
    room, expected = demo['room'], demo['expected']
    freqs, levels = load_measurement(demo)
    found = classify_measurement_features(
        freqs, levels, room_analysis=analyze_room_modes(room['length_m'], room['width_m'], room['height_m']),
        sbir_analysis=analyze_sbir(demo['speaker']['front_wall_m']))['features']
    print('  Diagnosis:')
    for item in found:
        print(f"    {item['frequency_hz']:5.1f} Hz  {item['relative_db']:+5.1f} dB  {item['classification']}"
              f"{'  (do not boost)' if item['do_not_boost'] else ''}")
    kinds = {item['classification']: item for item in found}
    require({'room_mode_peak', 'sbir_null'} <= set(kinds), 'demo 1: the mode or the boundary null was not recognised')
    require(abs(kinds['room_mode_peak']['frequency_hz'] - expected['mode_hz']) < 2
            and abs(kinds['room_mode_peak']['relative_db'] - expected['mode_boost_db']) < 1
            and abs(kinds['sbir_null']['frequency_hz'] - expected['sbir_null_hz']) < 5
            and kinds['sbir_null']['do_not_boost'], 'demo 1: the diagnosis does not fit the description of the file')

    plan = plan_eq(freqs, levels)
    curve = plan['predicted_curve']
    print(f"  Cut-only EQ plan, {EQ_RANGE_HZ[0]:g} to {EQ_RANGE_HZ[1]:g} Hz:")
    show_bands(plan['bands'])

    impulse = demo['impulse']
    before = simulated_impulse(impulse)
    after = filtered(before, plan['bands'], impulse['sample_rate_hz'])
    slaps = [analyze_decay(samples, impulse['sample_rate_hz'])['echoes']['slap'] for samples in (before, after)]
    require(all(slaps), 'demo 1: the slap echo was not found')
    print('  Before -> after (predicted):')
    for label, freq in (('Boom at 48 Hz', expected['mode_hz']), ('Dip at 220 Hz', expected['sbir_null_hz'])):
        old, new = (round(at(curve['freqs_hz'], curve[key], freq), 1) + 0.0 for key in ('before_db', 'after_db'))
        print(f'    {label:<17} {old:+6.1f} -> {new:+6.1f} dB')
        require(freq != expected['mode_hz'] or abs(new) < 2, 'demo 1: the boom was not brought down')
    print(f"    {'Slap echo':<17} {slaps[0]['relative_db']:+6.1f} -> {slaps[1]['relative_db']:+6.1f} dB, "
          f"{slaps[0]['delay_ms']:.1f} ms after the direct sound")
    print('  EQ fixes the boom only. The dip is a cancellation: move the speaker away from its 0.39 m wall distance.')
    print('  The echo is late sound: put absorption or full shelves on the rear wall.')
    lint(stereo_spec(plan['bands'], plan['bands']), 'demo 1')


def woodshop(demo):
    heading(2, demo)
    freqs, left = load_measurement(demo['channels']['left'])
    right = load_measurement(demo['channels']['right'])[1]
    middle = sorted(level for side in (left, right) for freq, level in zip(freqs, side) if 200 <= freq <= 2000)
    reference = middle[len(middle) // 2]  # one reference for both, otherwise the difference between them is lost
    plans = {side: plan_eq(freqs, levels, reference) for side, levels in (('left', left), ('right', right))}
    for side, plan in plans.items():
        print(f"  {side.capitalize()}, {demo['placement'][side]}:")
        show_bands(plan['bands'])
    curves = [plan['predicted_curve'] for plan in plans.values()]
    old, new = (channel_difference(curves[0][key], curves[1][key], freqs) for key in ('before_db', 'after_db'))
    require(new < old, 'demo 2: the speakers did not get more alike')
    print('  Before -> after (predicted):')
    for side, plan in plans.items():
        print(f"    {side.capitalize() + ' highest peak':<30} {plan['max_peak_before_db']:+5.1f} -> "
              f"{plan['max_peak_after_db']:+5.1f} dB")
    print(f"    {'Left/right gap, 40 to 200 Hz':<30} {old:5.1f} -> {new:5.1f} dB")
    print('  Each speaker gets its own cuts. The corner bass is lowered; the open-bay side is never boosted to match.')
    lint(stereo_spec(plans['left']['bands'], plans['right']['bands']), 'demo 2')


def home_gym(demo):
    heading(3, demo)
    plan = optimize_multisub(demo['measurement'])
    audit = audit_multisub_plan(plan)
    require(audit['safe'], f"demo 3: the plan is not safe: {'; '.join(audit['violations'])}")
    print('  Alignment plan:')
    for sub in plan['subwoofers']:
        print(f"    {sub['name']:<15} delay {sub['delay_ms']:5.2f} ms  {sub['polarity']:<8}  trim {sub['trim_db']:+.2f} dB")
    before, after = plan['before'], plan['after']
    require(after['seat_std_db'] < before['seat_std_db'], 'demo 3: the seats did not get more alike')
    print('  Before -> after (predicted, 20 to 120 Hz):')
    for key, label in (('seat_std_db', 'Difference between seats'), ('flatness_std_db', 'Unevenness over frequency'),
                       ('spread_db', 'Highest minus lowest level')):
        print(f'    {label:<27} {before[key]:5.1f} -> {after[key]:5.1f} dB')
    print(f"  Average level changes by {after['headroom_delta_db']:+.1f} dB: the plan prefers even bass to loud bass.")
    print('  Delay and polarity repair the timing. They do not remove a room mode or fill every null.')
    alignment = {f'sub_{number}': {'trim_db': sub['trim_db'], 'delay_ms': sub['delay_ms'],
                                   'invert': sub['polarity'] == 'inverted'}
                 for number, sub in enumerate(plan['subwoofers'], 1)}
    lint({'schema': 2, 'layout': '2.2', 'outputs': dict(zip(LAYOUTS['2.2'], (1, 2, 3, 4))),
          'headroom_db': HEADROOM_DB, 'crossover_hz': 80, 'alignment': alignment}, 'demo 3', speaker_mode='2.2')


# ---- the safety limits ---------------------------------------------------------------------------
def eq_spec(gain):
    return stereo_spec([{'freq_hz': 48.0, 'q': 4.0, 'gain_db': gain}], [])


def biamp_spec(corner):
    return {'schema': 2, 'layout': 'bi-amp', 'outputs': dict(zip(LAYOUTS['bi-amp'], (1, 2, 3, 4))),
            'headroom_db': HEADROOM_DB, 'crossover': {'tweeter_highpass_hz': corner}}


def delay_spec(delay):
    return {'schema': 2, 'layout': '2.1', 'outputs': dict(zip(LAYOUTS['2.1'], (1, 2, 3))), 'headroom_db': HEADROOM_DB,
            'alignment': {'sub_1': {'trim_db': 0, 'delay_ms': delay, 'invert': False}}}


def sweep(level):
    return [{'kind': 'sweep', 'start_s': 0, 'f1': 20, 'f2': 20000, 'seconds': 5, 'level_dbfs': level,
             'channels': [0, 1]}]


# (name, the real check, values it must accept, values it must refuse). The accepted values include the exact limits.
LIMITS = (
    ('EQ gain, cut-only, dB', lambda value: validate_spec(eq_spec(value)), (-12.0, 0.0), (0.1, 3.0)),
    ('Limiter ceiling, dBFS', lambda value: validate_protection({**DEFAULT_PROTECTION, 'limiter_db': value}),
     (-12.0, -0.1), (-12.1, 0.0, None)),
    ('Measurement sweep, dBFS', lambda value: validate_program(sweep(value), HARD_CAP_DBFS), (-12.0,), (-11.9, 0.0)),
    ('Speaker-identify tone, dBFS',
     lambda value: validate_program(identify_program(440.0, value, 0), IDENTIFY_MAX_DBFS), (-20.0,), (-19.9, -12.0)),
    ('Bi-amp tweeter high-pass, Hz', lambda value: validate_spec(biamp_spec(value)), (800.0, 2200.0), (799.0, 100.0)),
    ('Subwoofer delay, ms', lambda value: validate_spec(delay_spec(value)), (0.0, 20.0), (-0.1, 20.1)),
    ('Play time of a scene, min', lambda value: create_scene('demo', 'Demo', duration_minutes=value), (240,), (241,)),
)


def show_values(values):
    return ', '.join('none' if value is None else f'{value:g}' for value in values)


def check_limits():
    print('\nSpeaker-safety limits, each tested with the code that enforces or validates it:')
    print(f"  {'':<30} {'accepted':<12} refused")
    for name, check, good, bad in LIMITS:
        for value in good:
            try:
                check(value)
            except Exception as error:
                raise DemoError(f'{name}: {value} should be accepted ({error})') from None
        for value in bad:
            try:
                check(value)
            except Exception as error:
                # ValueError or CapabilityError is a refusal; anything else is a bug, not a safety check.
                if not isinstance(error, ValueError) and getattr(error, 'code', None) != 'outside_safe_limits':
                    raise
            else:
                raise DemoError(f'{name}: the unsafe value {value} was accepted')
        print(f'  {name:<30} {show_values(good):<12} {show_values(bad)}')


def check_linter():
    print('\nA safe bi-amp configuration, then the same one damaged in three ways:')
    options = {'speaker_mode': 'biamp', 'tweeter_channels': [0, 1]}
    lint(biamp_spec(2200.0), 'bi-amp', **options)
    safe = compile_graph(biamp_spec(2200.0), OUTPUT)

    def damaged(change):
        graph = copy.deepcopy(safe)
        change(graph)
        return graph

    def drop(prefix):
        def change(graph):
            graph['pipeline'] = [step for step in graph['pipeline']
                                 if not any(name.startswith(prefix) for name in step.get('names', ()))]
        return change

    def boost(graph):
        graph['filters']['headroom']['parameters']['gain'] = 3.0

    for name, expected, change in (('+3 dB gain', 'cut_only', boost), ('no limiter', 'limiter', drop('protect_limiter')),
                                   ('no tweeter high-pass', 'tweeter_highpass', drop('tweeter_hp'))):
        report = lint_dsp_config(damaged(change), **options)
        failed = [check['name'] for check in report['checks'] if check['status'] == 'fail']
        require(not report['safe'] and expected in failed, f'the linter missed: {name}')
        print(f"  {name:<21} {report['verdict'].upper()}: {report['violations'][0]}")


def main():
    print('Garage Audio calibration demo: synthetic rooms, real planners and safety checks.')
    print('Nothing is played, written or applied.')
    try:
        for (name, kind, fields), run in zip(DEMOS, (garage, woodshop, home_gym)):
            run(load_demo(name, kind, fields))
        check_limits()
        check_linter()
    except Exception as error:
        print(f'\nFAILED: {type(error).__name__}: {error}', file=sys.stderr)
        return 1
    print('\nPASS: 3 demos and every speaker-safety check.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
