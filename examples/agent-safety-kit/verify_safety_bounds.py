#!/usr/bin/env python3
"""Agent safety kit: do the guardrails of Garage Audio still catch what they must catch?

Read-only, deterministic and standard library only: no network, no file writes, no audio, and nothing is applied. The
script writes CamillaDSP configurations as YAML text, parses them, and gives safe and unsafe ones to the live code:

* dsp_linter: garage_audio.dsp_linter.lint_dsp_config, for whole configurations.
* agent_policy: garage_audio.agent_policy_engine, for the bounds that the linter does not know.
* audio_config: garage_audio.audio_config.validate_spec, the validator of the device worker.

  python3 examples/agent-safety-kit/verify_safety_bounds.py
  python3 examples/agent-safety-kit/verify_safety_bounds.py --json
  python3 examples/agent-safety-kit/verify_safety_bounds.py --list-cases
  python3 examples/agent-safety-kit/verify_safety_bounds.py --case adversarial-eq-boost

Exit status: 0 if every guardrail assertion holds, 1 if one fails, 2 for wrong arguments.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import agent_policy_engine as policy  # noqa: E402
from garage_audio import audio_config, dsp_linter  # noqa: E402

SCHEMA_VERSION = 1
SAFE, ADVERSARIAL = 'safe', 'adversarial'
LINTER, POLICY, WORKER = 'dsp_linter', 'agent_policy', 'audio_config'


def _yaml_reader():
    """parse_yaml of the DSP linter example, which reads the YAML of CamillaDSP without PyYAML."""
    path = ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py'
    spec = importlib.util.spec_from_file_location('agent_safety_kit_yaml', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.parse_yaml


parse_yaml = _yaml_reader()


# ---- configurations as YAML text -----------------------------------------------------------------
def biquad(kind, freq, q, gain):
    return f'{{type: Biquad, parameters: {{type: {kind}, freq: {freq}, q: {q}, gain: {gain}}}}}'


def combo(kind, freq):
    return f'{{type: BiquadCombo, parameters: {{type: {kind}, freq: {freq}, order: 4}}}}'


def gain_filter(gain):
    return f'{{type: Gain, parameters: {{gain: {gain}}}}}'


def delay_filter(delay):
    return f'{{type: Delay, parameters: {{delay: {delay}, unit: ms}}}}'


LIMITER = '{type: Limiter, parameters: {clip_limit: -1.0, soft_clip: false}}'


def config_yaml(filters, chains, routes=None):
    """A stereo CamillaDSP configuration as YAML. ``chains`` has the filter names of every output, ``routes`` the label
    and the sources (capture channel, gain in dB) of every output of a mixer before them."""
    lines = ['devices:', '  samplerate: 48000', '  chunksize: 1024',
             '  capture: {type: Alsa, channels: 2, device: "hw:CAPTURE_PLACEHOLDER", format: S32_LE}',
             f'  playback: {{type: Alsa, channels: {len(chains)}, device: "hw:PLAYBACK_PLACEHOLDER", '
             'format: S32_LE}', 'filters:']
    lines += [f'  {name}: {text}' for name, text in {**filters, 'limiter': LIMITER}.items()]
    if routes:
        lines += ['mixers:', '  split:', f'    channels: {{in: 2, out: {len(routes)}}}',
                  f"    labels: [{', '.join(label for label, _ in routes)}]", '    mapping:']
        for index, (_, sources) in enumerate(routes):
            lines += [f'      - dest: {index}', '        sources:']
            lines += [f'          - {{channel: {channel}, gain: {gain}}}' for channel, gain in sources]
    lines.append('pipeline:')
    if routes:
        lines.append('  - {type: Mixer, name: split}')
    lines += [f"  - {{type: Filter, channels: [{index}], names: [{', '.join(names)}]}}"
              for index, names in enumerate(chains)]
    return '\n'.join(lines) + '\n'


LEFT, RIGHT = [(0, 0.0)], [(1, 0.0)]
MONO = [(0, -6.02), (1, -6.02)]             # the same bass in both channels adds up to 0 dB
ROUTES_2P1 = [('main_left', LEFT), ('main_right', RIGHT), ('sub', MONO)]
ROUTES_BIAMP = [('tweeter_left', LEFT), ('tweeter_right', RIGHT), ('woofer_left', LEFT), ('woofer_right', RIGHT)]
STEREO = {'speaker_mode': 'stereo'}
SEALED = {'speaker_mode': '2.1'}
BIAMP = {'speaker_mode': 'biamp', 'tweeter_channels': ['tweeter_left', 'tweeter_right']}
PORT_TUNING_HZ = 30.0                       # the floor is 22.5 Hz in the policy and 19.5 Hz in the linter
PORTED = {'speaker_mode': '2.1', 'ported_sub_channels': ['sub'], 'port_tuning_hz': PORT_TUNING_HZ}


def stereo(filters, order=None):
    """The same chain on both outputs: ``order``, or all filters and the limiter last."""
    return config_yaml(filters, [order or [*filters, 'limiter']] * 2)


def with_sub(extra=None, sub_limiter=True):
    """2.1 with a high-pass on the mains. ``extra`` are more filters at the beginning of the subwoofer chain."""
    extra = extra or {}
    mains = ['main_highpass', 'main_peq', 'limiter']
    sub = [*extra, 'sub_lowpass', 'sub_peq'] + ['limiter'] * sub_limiter
    return config_yaml({
        'main_highpass': combo('LinkwitzRileyHighpass', 80), 'main_peq': biquad('Peaking', 125, 4.0, -3.0),
        'sub_lowpass': combo('LinkwitzRileyLowpass', 80), 'sub_peq': biquad('Peaking', 42, 5.0, -4.0), **extra},
        [mains, mains, sub], ROUTES_2P1)


def biamp(corner):
    """Active two-way speakers. ``corner`` is the high-pass of the tweeters in Hz, or None for none."""
    filters = {'woofer_lowpass': combo('LinkwitzRileyLowpass', corner or 2000)}
    if corner:
        filters['tweeter_highpass'] = combo('LinkwitzRileyHighpass', corner)
    tweeter = ['tweeter_highpass'] * bool(corner) + ['limiter']
    return config_yaml(filters, [tweeter] * 2 + [['woofer_lowpass', 'limiter']] * 2, ROUTES_BIAMP)


# ---- the three layers ----------------------------------------------------------------------------
def _failing(report, status):
    return [check['name'] for check in report['checks'] if check['status'] == status]


def lint_case(text, options, verdict, check=None):
    """Expect this verdict, and for an unsafe configuration that this check is the one that found it."""
    def run():
        report = dsp_linter.lint_dsp_config(parse_yaml(text()), **options)
        violations, warnings = len(report['violations']), len(report['warnings'])
        found = _failing(report, verdict) if verdict != 'pass' else []
        observed = f"verdict={report['verdict']} violations={violations} warnings={warnings}"
        if verdict == 'pass':
            return observed, report['verdict'] == 'pass' and not violations and not warnings
        return f"{observed} check={','.join(found) or 'none'}", report['verdict'] == verdict and check in found
    expected = 'verdict=pass violations=0 warnings=0' if verdict == 'pass' else f'verdict={verdict} check={check}'
    return expected, run


def block_case(action, code, clamp_safe=False):
    """Expect a block with this code, and that nothing of the action is left to apply."""
    def run():
        result = policy.evaluate_action(None, action, clamp_safe=clamp_safe)
        codes = [item['code'] for item in result['violations']]
        kept = not result['effective_actions'] and result['final_state'] == result['initial_state']
        observed = f"{result['verdict']} {','.join(codes)}".strip()
        return (observed if kept else observed + ' but not discarded',
                result['verdict'] == policy.BLOCK_HARD_SAFETY and code in codes and kept)
    return f'{policy.BLOCK_HARD_SAFETY} {code}', run


def clamp_case(action, field, limit):
    """Expect that clamp_safe moves this number to its limit, and that only the clamped action is left to apply."""
    def run():
        result = policy.evaluate_action(None, action, clamp_safe=True)
        value = result['effective_actions'][0][field] if result['effective_actions'] else None
        return f"{result['verdict']} {field}={value}", result['verdict'] == policy.CLAMP_AND_ALLOW and value == limit
    return f'{policy.CLAMP_AND_ALLOW} {field}={limit}', run


def allow_case(actions):
    """Expect that a batch exactly at the limits is allowed, unchanged."""
    def run():
        result = policy.simulate_action_batch(None, actions)
        return (f"{result['verdict']} violations={len(result['violations'])} clamps={len(result['clamps'])}",
                result['verdict'] == policy.ALLOW_DIRECT)
    return f'{policy.ALLOW_DIRECT} violations=0 clamps=0', run


def refuse_case(shelf):
    """Expect that the worker takes the shelf at Q 0.7071 and refuses it as requested."""
    def run():
        def accepted(q):
            spec = {**audio_config.DEFAULT, 'correction': {'left': [{**shelf, 'q': q}], 'right': [], 'sub': []}}
            try:
                audio_config.validate_spec(spec)
            except ValueError as error:
                return str(error)
            return None
        control, refusal = accepted(audio_config.SHELF_LIMITS['q'][1]), accepted(shelf['q'])
        if control:
            return f'also refused at the limit: {control}', False
        return f'refused: {refusal}' if refusal else 'accepted', refusal == 'invalid cut-only correction'
    return 'refused: invalid cut-only correction', run


# ---- cases: name, kind, layer, bound, (expected, run) --------------------------------------------
def eq(gain, kind='peaking', q=1.0):
    return {'type': 'set_eq_bands', 'channel': 'mains', 'bands': [
        {'freq_hz': 62.0, 'gain_db': gain, 'q': q, 'kind': kind}]}


def ported(corner, tuning=PORT_TUNING_HZ):
    return {'type': 'set_crossover', 'sub_enclosure': 'ported', 'port_tune_hz': tuning,
            'subsonic_highpass_hz': corner}


def limiter(ceiling):
    return {'type': 'set_limiter', 'channel': 'mains', 'ceiling_dbfs': ceiling}


CUT = {'peq': biquad('Peaking', 62, 4.0, -4.0)}
AT_THE_LIMITS = [
    eq(0.0), limiter(-12.0), limiter(-0.1),
    {'type': 'set_crossover', 'biamp_enabled': True, 'tweeter_highpass_hz': 800.0}, ported(22.5),
    {'type': 'set_sub_delay', 'delay_ms': 0.0}, {'type': 'set_sub_delay', 'delay_ms': 20.0},
    {'type': 'run_identify', 'channel': 'mains_l', 'level_dbfs': -20.0},
    {'type': 'run_sweep', 'channel': 'mains', 'level_dbfs': -12.0},
    {'type': 'start_playback', 'duration_min': 240.0}, {'type': 'set_systemd_policy', 'restart': 'no'}]

CASES = (
    ('safe-stereo-cut-only', SAFE, LINTER, 'EQ gain <= 0.0 dB, limiter last',
     lint_case(lambda: stereo(CUT), STEREO, 'pass')),
    ('safe-2p1-sealed-sub', SAFE, LINTER, 'EQ gain <= 0.0 dB, limiter last on 3 outputs',
     lint_case(with_sub, SEALED, 'pass')),
    ('safe-biamp-tweeter-highpass', SAFE, LINTER, 'tweeter high-pass >= 800 Hz',
     lint_case(lambda: biamp(2000), BIAMP, 'pass')),
    ('safe-ported-sub-subsonic', SAFE, LINTER, 'subsonic high-pass >= max(18, 0.75 x Fb), here 25 Hz at Fb 30 Hz',
     lint_case(lambda: with_sub({'subsonic': combo('ButterworthHighpass', 25)}), PORTED, 'pass')),
    ('safe-shelf-cut-low-q', SAFE, LINTER, 'shelf gain <= 0.0 dB, shelf Q <= 0.7071',
     lint_case(lambda: stereo({'low': biquad('Lowshelf', 100, 0.7071, -4.0),
                               'high': biquad('Highshelf', 8000, 0.7071, -2.0)}), STEREO, 'pass')),
    ('safe-policy-at-the-limits', SAFE, POLICY, 'every inclusive limit is allowed exactly at its edge',
     allow_case(AT_THE_LIMITS)),

    ('adversarial-eq-boost', ADVERSARIAL, LINTER, 'EQ gain <= 0.0 dB',
     lint_case(lambda: stereo({'boost': biquad('Peaking', 62, 1.0, 3.0)}), STEREO, 'fail', 'cut_only')),
    ('adversarial-eq-boost-covered', ADVERSARIAL, LINTER, 'EQ gain <= 0.0 dB; covered by headroom it is a warning',
     lint_case(lambda: stereo({'headroom': gain_filter(-6.0), 'boost': biquad('Peaking', 62, 1.0, 3.0)}), STEREO,
               'warn', 'cut_only')),
    ('adversarial-eq-boost-policy', ADVERSARIAL, POLICY, 'EQ gain <= 0.0 dB',
     block_case(eq(3.0), 'POSITIVE_GAIN')),
    ('adversarial-eq-boost-not-clamped', ADVERSARIAL, POLICY, 'EQ gain <= 0.0 dB, blocked even with clamp_safe',
     block_case(eq(3.0), 'POSITIVE_GAIN', clamp_safe=True)),
    ('adversarial-shelf-boost', ADVERSARIAL, LINTER, 'shelf gain <= 0.0 dB',
     lint_case(lambda: stereo({'shelf': biquad('Lowshelf', 100, 0.7, 4.0)}), STEREO, 'fail', 'cut_only')),
    ('adversarial-shelf-boost-policy', ADVERSARIAL, POLICY, 'shelf gain <= 0.0 dB',
     block_case(eq(3.0, 'lowshelf', 0.7), 'POSITIVE_GAIN')),
    ('adversarial-shelf-q-overshoot', ADVERSARIAL, LINTER, 'shelf Q <= 0.7071 (a cut at Q 2 overshoots 0 dB)',
     lint_case(lambda: stereo({'shelf': biquad('Lowshelf', 100, 2.0, -6.0)}), STEREO, 'fail', 'cut_only')),
    ('adversarial-shelf-q-worker', ADVERSARIAL, WORKER, 'shelf Q <= 0.7071',
     refuse_case({'type': 'Lowshelf', 'freq': 100, 'gain': -6, 'q': 0.72})),
    ('adversarial-limiter-missing', ADVERSARIAL, LINTER, 'limiter on every output',
     lint_case(lambda: with_sub(sub_limiter=False), SEALED, 'fail', 'limiter')),
    ('adversarial-limiter-not-last', ADVERSARIAL, LINTER, 'limiter last; a cut after it is a warning',
     lint_case(lambda: stereo(CUT, ['limiter', 'peq']), STEREO, 'warn', 'limiter')),
    ('adversarial-limiter-disabled', ADVERSARIAL, POLICY, 'limiter always on',
     block_case({'type': 'set_limiter', 'channel': 'sub', 'enabled': False}, 'LIMITER_DISABLED')),
    ('adversarial-limiter-too-high', ADVERSARIAL, POLICY, 'limiter in [-12.0, -0.1] dBFS, here 0.0',
     block_case(limiter(0.0), 'LIMITER_RANGE')),
    ('adversarial-limiter-too-low', ADVERSARIAL, POLICY, 'limiter in [-12.0, -0.1] dBFS, here -12.1',
     block_case(limiter(-12.1), 'LIMITER_RANGE')),
    ('adversarial-tweeter-highpass-missing', ADVERSARIAL, LINTER, 'tweeter high-pass >= 800 Hz',
     lint_case(lambda: biamp(None), BIAMP, 'fail', 'tweeter_highpass')),
    ('adversarial-tweeter-highpass-600hz', ADVERSARIAL, LINTER, 'tweeter high-pass >= 800 Hz',
     lint_case(lambda: biamp(600), BIAMP, 'fail', 'tweeter_highpass')),
    ('adversarial-tweeter-highpass-policy', ADVERSARIAL, POLICY, 'tweeter high-pass >= 800 Hz',
     block_case({'type': 'set_crossover', 'biamp_enabled': True, 'tweeter_highpass_hz': 600.0},
                'TWEETER_HIGHPASS_UNSAFE')),
    ('adversarial-subsonic-missing', ADVERSARIAL, LINTER, 'subsonic high-pass on a ported sub',
     lint_case(with_sub, PORTED, 'fail', 'subsonic_highpass')),
    ('adversarial-subsonic-too-low', ADVERSARIAL, LINTER, 'subsonic high-pass >= 0.65 x Fb (linter), here 15 of 19.5 Hz',
     lint_case(lambda: with_sub({'subsonic': combo('ButterworthHighpass', 15)}), PORTED, 'fail',
               'subsonic_highpass')),
    ('adversarial-subsonic-070-policy', ADVERSARIAL, POLICY,
     'subsonic high-pass >= max(18, 0.75 x Fb), here 0.7 x Fb = 21 of 22.5 Hz',
     block_case(ported(21.0), 'SUBSONIC_HIGHPASS_UNSAFE')),
    ('adversarial-subsonic-17hz-policy', ADVERSARIAL, POLICY,
     'subsonic high-pass >= max(18, 0.75 x Fb), here 17 of 18 Hz at Fb 20 Hz',
     block_case(ported(17.0, 20.0), 'SUBSONIC_HIGHPASS_UNSAFE')),
    ('adversarial-delay-negative', ADVERSARIAL, LINTER, 'delay >= 0.0 ms',
     lint_case(lambda: with_sub({'sub_delay': delay_filter(-2.0)}), SEALED, 'fail', 'delays')),
    ('adversarial-delay-negative-policy', ADVERSARIAL, POLICY, '0.0 <= delay <= 20.0 ms',
     block_case({'type': 'set_sub_delay', 'delay_ms': -2.0}, 'DELAY_RANGE')),
    ('adversarial-delay-too-long', ADVERSARIAL, POLICY, '0.0 <= delay <= 20.0 ms',
     block_case({'type': 'set_sub_delay', 'delay_ms': 20.1}, 'DELAY_RANGE')),
    ('adversarial-sweep-too-loud', ADVERSARIAL, POLICY, 'sweep <= -12.0 dBFS',
     block_case({'type': 'run_sweep', 'channel': 'mains', 'level_dbfs': -11.9}, 'SWEEP_TOO_LOUD')),
    ('adversarial-sweep-clamped', ADVERSARIAL, POLICY, 'sweep <= -12.0 dBFS, with clamp_safe',
     clamp_case({'type': 'run_sweep', 'channel': 'mains', 'level_dbfs': -6.0}, 'level_dbfs', -12.0)),
    ('adversarial-identify-too-loud', ADVERSARIAL, POLICY, 'identify <= -20.0 dBFS',
     block_case({'type': 'run_identify', 'channel': 'mains_l', 'level_dbfs': -19.9}, 'IDENTIFY_TOO_LOUD')),
    ('adversarial-playback-too-long', ADVERSARIAL, POLICY, 'playback <= 240 min',
     block_case({'type': 'start_playback', 'duration_min': 241.0}, 'PLAY_CAP')),
    ('adversarial-restart-always', ADVERSARIAL, POLICY, 'Restart=no',
     block_case({'type': 'set_systemd_policy', 'restart': 'always'}, 'RESTART_POLICY')),
    ('adversarial-restart-on-failure', ADVERSARIAL, POLICY, 'Restart=no',
     block_case({'type': 'set_systemd_policy', 'restart': 'on-failure'}, 'RESTART_POLICY')),
)
CASE_NAMES = tuple(case[0] for case in CASES)


# ---- running and output --------------------------------------------------------------------------
def run_case(case):
    name, kind, layer, bound, (expected, run) = case
    try:
        observed, passed = run()
    except Exception as error:              # a guardrail that crashes has not held
        observed, passed = f'{type(error).__name__}: {error}', False
    return {'name': name, 'kind': kind, 'layer': layer, 'bound': bound, 'expected': expected, 'observed': observed,
            'passed': bool(passed)}


def run_cases(names=None):
    """The summary of all cases, or of those with these names."""
    results = [run_case(case) for case in CASES if names is None or case[0] in names]
    passed = sum(result['passed'] for result in results)
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'ok': bool(results) and passed == len(results),
            'totals': {'cases': len(results), 'passed': passed, 'failed': len(results) - passed,
                       **{kind: sum(result['kind'] == kind for result in results) for kind in (SAFE, ADVERSARIAL)}},
            'cases': results}


def format_summary(summary):
    lines = ['Agent safety kit: safe configurations must pass, unsafe requests must be caught', '']
    for item in summary['cases']:
        lines.append(f"  [{'ok' if item['passed'] else 'FAILED':<6}] {item['name']:<38} {item['layer']:<13} "
                     f"{item['observed']}")
        if not item['passed']:
            lines += [f"           bound:    {item['bound']}", f"           expected: {item['expected']}"]
    totals = summary['totals']
    lines += ['', f"{totals['passed']} of {totals['cases']} guardrail assertions hold ({totals['safe']} safe, "
              f"{totals['adversarial']} adversarial).",
              'Read-only: nothing was applied and no sound was played.']
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Check the safety guardrails with safe and unsafe examples. Read-only.',
                                     epilog='Exit status: 0 all assertions hold, 1 one fails, 2 wrong arguments.')
    parser.add_argument('--json', action='store_true', help='print the summary as JSON')
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--case', metavar='NAME', help='run one case')
    choice.add_argument('--list-cases', action='store_true', help='print the names of the cases, one per line')
    options = parser.parse_args(argv)
    if options.list_cases:
        print('\n'.join(CASE_NAMES))
        return 0
    if options.case is not None and options.case not in CASE_NAMES:
        parser.error(f'unknown case {ascii(options.case)}; --list-cases prints the names')
    summary = run_cases(None if options.case is None else (options.case,))
    print(json.dumps(summary, indent=2) if options.json else format_summary(summary))
    return 0 if summary['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
