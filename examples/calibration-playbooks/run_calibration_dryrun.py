#!/usr/bin/env python3
"""Dry run of a complete garage calibration in five steps, on synthetic data and with the real modules.

    python3 examples/calibration-playbooks/run_calibration_dryrun.py
    python3 examples/calibration-playbooks/run_calibration_dryrun.py --fixture 2 --json
    python3 examples/calibration-playbooks/run_calibration_dryrun.py --verify

  1  pre-flight   sweep_advisor (level ceiling, SNR), measurement_qa (microphone calibration)
  2  measure      measurement_qa (repeated takes per position), ops_mcp.measure_session (power average)
  3  cut peaks    target_curves (cut-only PEQ; a null is never filled)
  4  align        crossover_advisor (sub to mains) or phase_advisor (left/right, woofer/tweeter), 0 to 20 ms
  5  lint, ABX    dsp_linter (must pass with 0 warnings), listening_test_advisor (level match, blind test)

Standard library and this repository only. It plays and records nothing, opens no device, uses no network, writes no
file and applies nothing. The fixtures are SYNTHETIC, including the ABX answers.

--verify also repeats every run, and checks that unsafe variants (a boost, a loud sweep, a long delay, a missing
limiter or tweeter high-pass) are refused.

Exit status: 0 = every check passed, 1 = a check failed or a fixture cannot be used, 2 = usage error.
"""
import argparse
import copy
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))  # so that it also runs from another directory

from garage_audio import crossover_advisor, listening_test_advisor, measurement_qa, phase_advisor  # noqa: E402
from garage_audio import sweep_advisor, target_curves  # noqa: E402
from garage_audio.dsp_linter import SPEED_OF_SOUND_MPS, analyze_chain_response, lint_dsp_config  # noqa: E402
from garage_audio.ops_mcp.measure_session import average_records  # noqa: E402

FIXTURES = {'1': '01-two-car-concrete-2p1.json', '2': '02-woodshop-nearfield-stereo.json',
            '3': '03-active-biamp-monitor.json'}
MAX_BYTES = 1024 * 1024
DELAY_LIMIT_MS = (0.0, phase_advisor.MAX_ADJUST_MS)     # 0 to 20 ms
SAMPLE_RATE_HZ = 48000
SUM_TRIM_DB = -6.1      # left plus right into one subwoofer stays below 0 dB
ROLES = {'2.1': ('left', 'right', 'sub'), 'stereo': ('left', 'right'),
         'biamp': ('left_woofer', 'left_tweeter', 'right_woofer', 'right_tweeter')}


class DryRunError(ValueError):
    """A step that did not pass, so that the calibration stops there."""


def require(condition, message):
    if not condition:
        raise DryRunError(message)


def load(number):
    fixture = target_curves.read_json_file(str(HERE / FIXTURES[number]), 'fixture', MAX_BYTES)
    require(isinstance(fixture, dict) and fixture.get('schema') == 1 and fixture.get('synthetic') is True,
            f'{FIXTURES[number]}: not a synthetic fixture of schema 1')
    return fixture


# ---- the five steps ------------------------------------------------------------------------------
def preflight(fixture):
    """Step 1: the sweep level, the noise and the microphone, before any sound."""
    given = fixture['preflight']
    sweep = sweep_advisor.plan_measurement_sweep(given['sweep'])
    require(sweep['status'] == 'pass', f"sweep plan: {sweep['status']}: "
            + '; '.join([*sweep['violations'], *sweep['warnings']]))
    microphone = measurement_qa.audit_calibration_file(given['mic_calibration_rows'])
    require(microphone['verdict'] == 'pass', f"microphone calibration: {microphone['verdict']}")
    return {'sweep_level_dbfs': given['sweep']['sweep_level_dbfs'], 'ceiling_dbfs': sweep['max_allowed_level_dbfs'],
            'effective_snr_db': sweep['effective_snr_db'], 'mic_points': microphone['summary']['row_count'],
            'mic_verdict': microphone['verdict']}, microphone


def measure(fixture, microphone):
    """Step 2: takes must repeat at each position; the power average of the positions is what EQ may look at."""
    freqs, records, spreads = fixture['freqs_hz'], [], []
    for position in fixture['positions']:
        # Takes are compared within a position only. Between positions the level is supposed to differ.
        session = measurement_qa.audit_measurement_session(position['takes'], calibration_report=microphone)
        require(session['ready_for_peq'] and session['verdict'] == 'pass',
                f"{position['name']}: not ready for PEQ: " + '; '.join([*session['violations'], *session['warnings']]))
        spreads += [band['std_dev_db'] for band in session['repeatability'].values()]
        require(len(position['db']) == len(freqs), f"{position['name']}: one level per frequency is needed")
        records.append({'id': position['name'],
                        'points': [{'frequency_hz': f, 'db': db} for f, db in zip(freqs, position['db'])]})
    points, spread = average_records(records, method='power')
    return {'positions': len(records), 'takes': sum(len(p['takes']) for p in fixture['positions']),
            'worst_repeat_std_db': max(spreads), 'position_std_below_300hz_db': spread['median_std_below_300hz_db'],
            'position_std_max_db': spread['max_std_db']}, points


def cut_peaks(fixture, points):
    """Step 3: peaking cuts only. What the plan does at the known nulls is shown, and must not be a boost."""
    settings = fixture['equalisation']
    plan = target_curves.synthesize_cut_only_peq(
        [p['frequency_hz'] for p in points], [p['db'] for p in points], settings['target'],
        max_bands=settings['max_bands'], min_freq_hz=settings['min_freq_hz'], max_freq_hz=settings['max_freq_hz'],
        max_cut_db=settings['max_cut_db'], sample_rate_hz=SAMPLE_RATE_HZ)
    require(plan['bands'] and plan['safety_checks']['cut_only_verified'], 'no verified cut-only plan')
    require(all(band['gain_db'] < 0 for band in plan['bands']), 'the plan has a boost')
    curve = plan['predicted_curve']
    changes = [after - before for before, after in zip(curve['before_db'], curve['after_db'])]
    require(max(changes) <= 0.001, 'the plan raises the level somewhere')
    nulls = []
    for null_hz in settings['nulls_hz']:
        index = min(range(len(changes)), key=lambda i: abs(curve['freqs_hz'][i] - null_hz))
        nulls.append({'freq_hz': null_hz, 'below_target_db': round(curve['before_db'][index]
                                                                   - curve['target_db'][index], 1),
                      'eq_change_db': round(changes[index], 2)})
    return {'target': plan['target_id'], 'range_hz': plan['analysed_range_hz'],
            'bands': [{key: band[key] for key in ('freq_hz', 'gain_db', 'q')} for band in plan['bands']],
            'max_peak_before_db': plan['max_peak_before_db'], 'max_peak_after_db': plan['max_peak_after_db'],
            'rms_before_db': plan['before_rms_error_db'], 'rms_after_db': plan['after_rms_error_db'],
            'nulls': nulls}, plan['camilladsp_filters']


def align(fixture):
    """Step 4: delay the earlier source. Without a subwoofer: left/right or woofer/tweeter instead."""
    timing = fixture['timing']
    kind = timing['kind']
    if kind == 'sub_main':
        plan = crossover_advisor.advise_subwoofer_alignment(
            timing['main_distance_m'], timing['sub_distance_m'], timing['crossover_hz'],
            measured_phase_diff_deg=timing['measured_phase_diff_deg'])
        delays, inverted = plan['total_delay_ms'], plan['recommended_polarity'] == 'inverted'
        flipped = 'sub' if inverted else None
        loss = plan['summation_loss_before_db'], plan['summation_loss_after_db']
    else:
        first, second = phase_advisor.PAIRS[kind]
        late_ms = (timing[f'{second}_distance_m'] - timing[f'{first}_distance_m']) / SPEED_OF_SOUND_MPS * 1000
        # The advisor looks for a delay up to its own limit, so a larger distance has to be refused here.
        require(DELAY_LIMIT_MS[0] <= late_ms <= DELAY_LIMIT_MS[1],
                f'{second}: arrives {late_ms:.1f} ms after {first}, which is outside '
                f'{DELAY_LIMIT_MS[0]:g} to {DELAY_LIMIT_MS[1]:g} ms')
        payload = {'pair': kind, 'delay_ms': round(late_ms, 4)}
        if kind == 'biamp':
            payload.update(crossover_topology='LR4', crossover_hz=timing['crossover_hz'])
        plan = phase_advisor.evaluate_polarity_and_summation(payload)
        require(plan['ok'], f"alignment: {plan.get('errors')}")
        audit = phase_advisor.audit_phase_plan(plan)
        require(audit['safe'], f"alignment: {audit['violations']}")
        best = plan['recommended']
        names = {'a': first, 'b': second}
        delays = {first: 0.0, second: 0.0}
        if best['delay_channel']:
            delays[names[best['delay_channel']]] = best['delay_adjust_ms']
        flipped = names.get(best['flip_channel'])
        loss = plan['null_depth_db'], best['null_depth_db']
    low, high = DELAY_LIMIT_MS
    for name, delay in delays.items():
        require(low <= delay <= high, f'{name}: a delay of {delay:g} ms is outside {low:g} to {high:g} ms')
    return {'kind': kind, 'delays_ms': delays, 'inverted': flipped,
            'loss_before_db': round(abs(loss[0]), 2), 'loss_after_db': round(abs(loss[1]), 2)}


def build_config(chain, eq_filters, timing):
    """The CamillaDSP configuration that the steps lead to: cuts, routing, crossover, trim, delay, limiter."""
    layout = chain['layout']
    roles = ROLES[layout]
    filters = {f'eq_{number}': item for number, item in enumerate(eq_filters, 1)}
    pipeline = [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]

    def combo(kind, freq, order=4):
        return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}

    mapping = []
    for index, role in enumerate(roles):
        source = {'2.1': index, 'stereo': index, 'biamp': index // 2}[layout]
        sources = [{'channel': 0, 'gain': SUM_TRIM_DB}, {'channel': 1, 'gain': SUM_TRIM_DB}] if role == 'sub' else \
            [{'channel': source, 'gain': 0.0}]
        mapping.append({'dest': index, 'sources': sources})
        steps = {}
        if role == 'sub':
            steps['subsonic'] = combo('ButterworthHighpass', chain['subsonic_hz'])
            steps['lowpass'] = combo('LinkwitzRileyLowpass', chain['crossover_hz'])
        elif role.endswith('tweeter'):
            steps['highpass'] = combo('LinkwitzRileyHighpass', chain['crossover_hz'])
            steps['trim'] = {'type': 'Gain', 'parameters': {'gain': chain['tweeter_trim_db']}}
        elif layout == '2.1':
            steps['highpass'] = combo('LinkwitzRileyHighpass', chain['crossover_hz'])
        else:
            steps['subsonic'] = combo('ButterworthHighpass', chain['subsonic_hz'])
            if role.endswith('woofer'):
                steps['lowpass'] = combo('LinkwitzRileyLowpass', chain['crossover_hz'])
        # 'main' is both speakers of a 2.1 system; 'woofer' and 'tweeter' are the drivers of both sides.
        name = 'main' if layout == '2.1' and role != 'sub' else role.split('_')[-1]
        if timing['inverted'] == name:
            steps['polarity'] = {'type': 'Gain', 'parameters': {'gain': 0.0, 'inverted': True}}
        if timing['delays_ms'][name] > 0:
            steps['delay'] = {'type': 'Delay', 'parameters': {
                'delay': timing['delays_ms'][name], 'unit': 'ms', 'subsample': True}}
        ceiling = chain['tweeter_limiter_dbfs' if role.endswith('tweeter') else 'limiter_dbfs']
        steps['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}
        filters.update({f'{role}_{step}': item for step, item in steps.items()})
        pipeline.append({'type': 'Filter', 'channels': [index], 'names': [f'{role}_{step}' for step in steps]})
    pipeline.insert(1, {'type': 'Mixer', 'name': 'routing'})
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
                        'capture': {'type': 'Stdin', 'channels': 2, 'format': 'S32_LE'},
                        'playback': {'type': 'Stdout', 'channels': len(roles), 'format': 'S32_LE'}},
            'filters': filters,
            'mixers': {'routing': {'channels': {'in': 2, 'out': len(roles)}, 'labels': list(roles),
                                   'mapping': mapping}},
            'pipeline': pipeline}


def lint(chain, config):
    options = {'speaker_mode': chain['layout']}
    if chain['layout'] == 'biamp':
        options['tweeter_channels'] = [i for i, role in enumerate(ROLES['biamp']) if role.endswith('tweeter')]
    if 'port_tuning_hz' in chain:
        options.update(ported_sub_channels=[ROLES['2.1'].index('sub')], port_tuning_hz=chain['port_tuning_hz'])
    return lint_dsp_config(config, **options)


def lint_and_listen(fixture, config):
    """Step 5: the linter must have nothing to say, then a blind test with matched levels."""
    report = lint(fixture['chain'], config)
    require(report['verdict'] == 'pass' and not report['warnings'],
            f"dsp_linter: {report['verdict']}: " + '; '.join([*report['violations'], *report['warnings']]))
    given = dict(fixture['abx'])
    correct = given.pop('correct')
    plan = listening_test_advisor.plan_listening_test(test_type='abx', **given)
    require(plan['status'] == 'pass' and listening_test_advisor.audit_listening_test(plan)['ok'],
            f"ABX plan: {plan['status']}")
    trims = {entry['label']: entry['trim_db'] for entry in plan['level_match']['configs']}
    require(max(trims.values()) <= 0, 'level matching must only cut')
    result = listening_test_advisor.evaluate_listening_results(test_type='abx', trials=given['trials'],
                                                               correct=correct)
    return {'verdict': report['verdict'], 'warnings': len(report['warnings']),
            'violations': len(report['violations']), 'outputs': list(ROLES[fixture['chain']['layout']])}, {
        'level_trims_db': trims, 'trials': given['trials'], 'needed': plan['statistics']['k_critical'],
        'correct': correct, 'p_value': round(result['p_value'], 4), 'verdict': result['verdict']}


def run(fixture):
    """The report of all five steps, or DryRunError at the first one that does not pass."""
    first, microphone = preflight(fixture)
    second, points = measure(fixture, microphone)
    third, eq_filters = cut_peaks(fixture, points)
    fourth = align(fixture)
    config = build_config(fixture['chain'], eq_filters, fourth)
    fifth, abx = lint_and_listen(fixture, config)
    return {'id': fixture['id'], 'title': fixture['title'], 'synthetic': True, 'ok': True, 'applied': False,
            'live_sound_changed': False, 'preflight': first, 'measurement': second, 'equalisation': third,
            'timing': fourth, 'lint': fifth, 'abx': abx, 'camilladsp_config': config}


# ---- self-check ----------------------------------------------------------------------------------
def self_check(number):
    """(name, passed) of every check of one fixture. Unsafe variants must be refused by the real modules."""
    fixture = load(number)
    report = run(fixture)
    yield 'five steps pass, linter has 0 warnings', report['ok'] and report['lint']['warnings'] == 0
    yield 'same input, same report', json.dumps(report) == json.dumps(run(load(number)))
    config, chain = report['camilladsp_config'], fixture['chain']
    response = analyze_chain_response(config)
    yield 'no output above 0 dB at any listed frequency', bool(response['channels']) and all(
        level <= 0.01 for channel in response['channels'] for level in channel['magnitude_db'])

    def refused(name, function, words):
        try:
            function()
        except DryRunError as error:
            return name, words in str(error)
        return name, False

    loud = copy.deepcopy(fixture)
    loud['preflight']['sweep']['sweep_level_dbfs'] = -6.0
    yield refused('sweep at -6 dBFS is refused', lambda: run(loud), 'sweep plan: fail')
    far = copy.deepcopy(fixture)
    distance = next(key for key in ('main_distance_m', 'right_distance_m', 'tweeter_distance_m')
                    if key in far['timing'])
    far['timing'][distance] += 8.0
    yield refused('delay above 20 ms is refused', lambda: run(far), 'outside 0 to 20 ms')
    boosted = copy.deepcopy(config)
    boosted['filters']['eq_1']['parameters']['gain'] = 6.0
    yield refused('boost of +6 dB is refused', lambda: lint_and_listen(fixture, boosted), 'dsp_linter: fail')
    for ending, name in (('_limiter', 'missing limiter is refused'),
                         ('tweeter_highpass', 'missing tweeter high-pass is refused')):
        open_chain = copy.deepcopy(config)
        dropped = [key for key in open_chain['filters'] if key.endswith(ending)]
        if not dropped:
            continue
        for key in dropped:
            del open_chain['filters'][key]
        for step in open_chain['pipeline']:
            if 'names' in step:
                step['names'] = [key for key in step['names'] if key not in dropped]
        yield name, lint(chain, open_chain)['verdict'] == 'fail'


# ---- output --------------------------------------------------------------------------------------
def text(number, report):
    pre, measured, eq = report['preflight'], report['measurement'], report['equalisation']
    timing, abx = report['timing'], report['abx']
    names = {'sub_main': 'sub to mains', 'stereo': 'left to right (no subwoofer)',
             'biamp': 'woofer to tweeter (no subwoofer)'}
    yield f"[{number}] {report['title']} (SYNTHETIC)"
    yield (f"  1 pre-flight  PASS  sweep {pre['sweep_level_dbfs']:g} dBFS (ceiling {pre['ceiling_dbfs']:g}), "
           f"SNR {pre['effective_snr_db']:.1f} dB, mic file {pre['mic_points']} points")
    yield (f"  2 measure     PASS  {measured['positions']} positions, {measured['takes']} takes, "
           f"worst repeat spread {measured['worst_repeat_std_db']:.2f} dB")
    yield (f"  3 cut peaks   PASS  {len(eq['bands'])} cuts, highest peak {eq['max_peak_before_db']:+.1f} -> "
           f"{eq['max_peak_after_db']:+.1f} dB against {eq['target']}")
    for band in eq['bands']:
        yield f"                      {band['freq_hz']:7.1f} Hz  {band['gain_db']:+6.2f} dB  Q {band['q']:.2f}"
    for null in eq['nulls']:
        yield (f"                      null at {null['freq_hz']:g} Hz: {null['below_target_db']:+.1f} dB, "
               f"EQ {null['eq_change_db']:+.2f} dB, not filled")
    delays = ', '.join(f'{name} {delay:.3f} ms' for name, delay in timing['delays_ms'].items())
    yield f"  4 align       PASS  {names[timing['kind']]}: {delays}"
    yield (f"                      polarity {timing['inverted'] + ' inverted' if timing['inverted'] else 'normal'}, "
           f"summation loss {timing['loss_before_db']:.2f} -> {timing['loss_after_db']:.2f} dB")
    yield (f"  5 lint        PASS  dsp_linter: {report['lint']['violations']} violations, "
           f"{report['lint']['warnings']} warnings, {len(report['lint']['outputs'])} outputs")
    trims = ', '.join(f'{label.split()[0].lower()} {trim:+.1f} dB' for label, trim in abx['level_trims_db'].items())
    yield f"    ABX               level match: {trims}"
    yield (f"                      {abx['correct']}/{abx['trials']} right ({abx['needed']} needed), "
           f"p = {abx['p_value']:.4f}: {abx['verdict'].replace('_', ' ')}")


def main(argv=None):
    parser = argparse.ArgumentParser(description='Offline five-step calibration dry run on synthetic fixtures.',
                                     allow_abbrev=False)
    parser.add_argument('--fixture', choices=('all', *FIXTURES), default='all', help='which fixture (default: all)')
    parser.add_argument('--json', action='store_true', help='print JSON, including the CamillaDSP configuration')
    parser.add_argument('--verify', action='store_true', help='self-check, including unsafe variants')
    args = parser.parse_args(argv)
    results, lines, ok = [], [], True
    for number in FIXTURES if args.fixture == 'all' else (args.fixture,):
        try:
            if args.verify:
                checks = [{'check': name, 'ok': bool(passed)} for name, passed in self_check(number)]
                results.append({'fixture': FIXTURES[number], 'ok': all(c['ok'] for c in checks), 'checks': checks})
                lines += [f'[{number}] {FIXTURES[number]}',
                          *(f"  {'PASS' if c['ok'] else 'FAIL'}  {c['check']}" for c in checks)]
            else:
                results.append({'fixture': FIXTURES[number], **run(load(number))})
                lines += [*text(number, results[-1]), '']
        except (ValueError, KeyError, TypeError, OSError) as error:  # the refusals of the modules are ValueErrors
            message = f'{type(error).__name__}: {error}'
            results.append({'fixture': FIXTURES[number], 'ok': False, 'error': message})
            lines += [f'[{number}] {FIXTURES[number]}', f'  FAIL  {message}']
        ok = ok and results[-1]['ok']
    if args.json:
        print(json.dumps({'ok': ok, 'synthetic': True, 'applied': False, 'results': results}, indent=2,
                         allow_nan=False))
    else:
        done = sum(result['ok'] for result in results)
        print('\n'.join(lines))
        print(f"{'OK' if ok else 'FAILED'}: {done} of {len(results)} fixtures passed. "
              'Nothing was played, recorded or applied.')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
