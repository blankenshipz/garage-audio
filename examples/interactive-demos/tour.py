#!/usr/bin/env python3
"""A guided tour of five Garage Audio engines in under 30 seconds. No hardware, network, account or install.

    python3 examples/interactive-demos/tour.py                 # all five stages
    python3 examples/interactive-demos/tour.py --stage 3       # one of them
    python3 examples/interactive-demos/tour.py --json          # the same as JSON
    python3 examples/interactive-demos/tour.py --verify        # self-check, every stage in its own process

Every number comes from the real engine at that moment. Each stage also gives the engine something unsafe on purpose,
to show that it is refused or flagged. The tour plays no sound, writes no file and applies nothing.

Exit status: 0 if every check passed, 1 if one failed or a stage crashed, 2 for wrong arguments.
"""
import argparse
import copy
import json
import math
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True                  # leave no cache behind, also without -B
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SCHEMA_VERSION = 1
BUDGET_S = 30.0                                 # for the whole --verify run
# The limits, stated here again on purpose: the audit below must not trust the engines that it checks.
MAX_GAIN_DB = 0.0
LIMITER_DBFS = (-12.0, -0.1)
DELAY_MS = (0.0, 20.0)
TWEETER_HIGHPASS_MIN_HZ = 800.0
MAX_PLAY_MIN = 240.0


# ---- independent audit -----------------------------------------------------------------------------
def _within(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def audit_config(config, tweeters=()):
    """What breaks a speaker-safety limit in a CamillaDSP configuration, as a list of texts. Empty means safe."""
    problems = []
    filters = config['filters']
    for name, item in filters.items():
        values = item['parameters']
        if 'gain' in values and not _within(values['gain'], -math.inf, MAX_GAIN_DB):
            problems.append(f'{name}: gain {values["gain"]} dB is a boost')
        if item['type'] == 'Limiter' and not _within(values.get('clip_limit'), *LIMITER_DBFS):
            problems.append(f'{name}: limiter ceiling {values.get("clip_limit")} dBFS is outside the limits')
        if item['type'] == 'Delay' and not (values.get('unit') == 'ms' and _within(values.get('delay'), *DELAY_MS)):
            problems.append(f'{name}: delay {values.get("delay")} {values.get("unit")} is outside the limits')
    for name, mixer in config.get('mixers', {}).items():
        for row in mixer['mapping']:
            if any(not _within(source['gain'], -math.inf, MAX_GAIN_DB) for source in row['sources']):
                problems.append(f'{name}: the mixer boosts output {row["dest"]}')

    outputs = range(config['devices']['playback']['channels'])
    chains = {channel: [] for channel in outputs}
    for step in config['pipeline']:
        if step['type'] == 'Mixer':             # the channels have a new meaning: count only what follows
            chains = {channel: [] for channel in outputs}
        else:
            for channel in step['channels']:
                chains.setdefault(channel, []).extend(step['names'])
    for channel in outputs:
        chain = [filters[name] for name in chains[channel]]
        if not chain or chain[-1]['type'] != 'Limiter':
            problems.append(f'output {channel}: the last filter is not a limiter')
        if channel in tweeters and not any(
                item['parameters'].get('type', '').endswith('Highpass')
                and _within(item['parameters'].get('freq'), TWEETER_HIGHPASS_MIN_HZ, math.inf) for item in chain):
            problems.append(f'output {channel}: a tweeter without a high-pass at 800 Hz or above')
    return problems


def _boost(config):
    config['filters']['cut_1_lowshelf']['parameters']['gain'] = 6.0


def _no_limiter(config):
    for step in config['pipeline']:
        if step['type'] == 'Filter' and 2 in step['channels']:
            step['names'].remove('output_limiter')


def _low_highpass(config):
    config['filters']['tweeter_highpass']['parameters']['freq'] = 300.0


# Unsafe edits of the bi-amp configuration of stage 5, and the check of dsp_linter that has to catch each.
SABOTAGE = {'+6 dB bass boost': (_boost, 'cut_only'),
            'tweeter limiter removed': (_no_limiter, 'limiter'),
            'tweeter high-pass at 300 Hz': (_low_highpass, 'tweeter_highpass')}


def sabotaged(config, edit):
    result = copy.deepcopy(config)
    edit(result)
    return result


# ---- stages ----------------------------------------------------------------------------------------
class Stage:
    """What one stage shows and what it checks."""

    def __init__(self):
        self.lines, self.checks, self.refused, self.configs, self.data = [], [], [], [], {}

    def say(self, text):
        self.lines.append(text)

    def check(self, name, passed):
        self.checks.append({'name': name, 'ok': bool(passed)})

    def refuse(self, what, passed, why, word='REFUSED'):
        """Something unsafe that was given to the engine. ``passed`` says whether it was really refused.

        An engine that only judges and makes nothing has the word FLAGGED.
        """
        self.refused.append({'request': what, 'refused': bool(passed), 'word': word, 'reason': why})

    def config(self, name, config, tweeters=()):
        self.configs.append({'name': name, 'tweeters': list(tweeters), 'config': config})
        self.check(f'{name}: configuration within every speaker limit', not audit_config(config, tweeters))


def baffle_stage(stage):
    from garage_audio import baffle_step_boundary_engine as engine
    from garage_audio.dsp_linter import lint_dsp_config
    name = 'corner-shelf-bookshelf'
    report = engine.analyze_placement(name)
    cuts = report['compensation']['filters']
    stage.say('A bookshelf speaker on a shelf in the corner: why is it boomy?')
    stage.say(f'Baffle step at {report["baffle_step"]["center_hz"]:.0f} Hz; walls and shelf add '
              f'{report["loading"]["practical_gain_db"]:+.1f} dB of bass at {report["loading"]["reference_hz"]:.0f} Hz')
    for cut in cuts:
        stage.say(f'Suggested cut: {cut["type"]} {cut["freq_hz"]:.0f} Hz {cut["gain_db"]:+.1f} dB ({cut["reason"]})')
    config = engine.build_camilladsp_config(name)
    stage.data = {'preset': name, 'status': report['status'], 'baffle_step': report['baffle_step'],
                  'loading': report['loading'], 'filters': cuts}
    stage.check('placement judged PASS, nothing applied',
                report['status'] == 'PASS' and report['applied'] is False and report['live_sound_changed'] is False)
    stage.check('compensation only cuts', cuts and all(cut['gain_db'] <= MAX_GAIN_DB for cut in cuts))
    stage.check('dsp_linter passes the configuration', lint_dsp_config(config)['verdict'] == 'pass')
    stage.config('boundary compensation', config)

    unsafe = engine.analyze_placement('unsafe-boost-attempt')
    try:
        engine.build_camilladsp_config('unsafe-boost-attempt')
        built = True
    except engine.BaffleStepSafetyError:
        built = False
    stage.refuse('boost a wall null by +6 dB', unsafe['status'] == 'FAIL' and not built,
                 f'verdict {unsafe["status"]}, no configuration made')


def multisub_stage(stage):
    from garage_audio import multisub_optimizer_engine as engine
    name = 'asymmetric_garage_two_sub'
    report = engine.optimize_multisub_array(name)
    before, after = report['before']['metrics'], report['after']['metrics']
    settings = report['after']['settings']
    stage.say(f'Two mismatched subwoofer spots, {len(report["after"]["seats"])} listening places, one long garage')
    stage.say(f'Deepest bass hole at any seat: {before["worst_seat_null_db"]:.1f} dB -> '
              f'{after["worst_seat_null_db"]:.1f} dB (predicted)')
    stage.say(f'Seat-to-seat spread:           {before["spatial_std_db"]:.1f} dB -> '
              f'{after["spatial_std_db"]:.1f} dB (predicted)')
    for item in settings:
        stage.say(f'{item["name"]}: delay {item["delay_ms"]:.2f} ms, trim {item["gain_db"]:+.1f} dB, '
                  f'polarity {"normal" if item["polarity"] == 1 else "inverted"}')
    stage.data = {'preset': name, 'verdict': report['verdict'], 'before': before, 'after': after, 'settings': settings}
    stage.check('array judged PASS, nothing applied',
                report['verdict'] == 'PASS' and report['applied'] is False and report['live_sound_changed'] is False)
    stage.check('delays 0 to 20 ms and trims at most 0 dB',
                settings and all(_within(item['delay_ms'], *DELAY_MS) and item['gain_db'] <= MAX_GAIN_DB
                                 for item in settings))
    stage.check('smaller spread and shallower worst null than unaligned',
                after['spatial_std_db'] < before['spatial_std_db']
                and after['worst_seat_null_db'] < before['worst_seat_null_db'])
    stage.config('aligned subwoofers', report['camilladsp']['config'])

    for preset, what in (('unsafe_delay_fail', 'delay a sub by 25 ms'), ('positive_gain_fail', 'boost a sub by +3 dB')):
        unsafe = engine.emit_yaml_report(preset, as_stated=True)
        stage.refuse(what, unsafe['verdict'] == 'FAIL' and unsafe['camilladsp'] is None,
                     f'verdict {unsafe["verdict"]}, no configuration made')


def agent_stage(stage):
    from garage_audio import agent_policy_engine as engine
    stage.say('An AI agent asks to change the sound. The policy engine answers:')
    safe = engine.evaluate_preset('biamp_multistep_tuning')
    clamp = engine.evaluate_preset('safe_clamp_play_duration')
    stage.say(f'Bi-amp tuning in {len(safe["steps"])} steps -> {safe["verdict"]}, with '
              f'{len(safe["rollback_actions"])} rollback actions ready')
    stage.say(f'Limiter and 5 hours of music -> {clamp["verdict"]}')
    for item in clamp['clamps']:
        stage.say(f'  {item["field"]}: {item["requested"]:g} -> {item["clamped"]:g}')
    stage.data = {'allowed': {key: safe[key] for key in ('verdict', 'effective_actions', 'rollback_actions')},
                  'clamped': {key: clamp[key] for key in ('verdict', 'clamps', 'effective_actions')}}
    stage.check('simulation only, nothing applied', all(
        item['applied'] is False and item['live_sound_changed'] is False for item in (safe, clamp)))
    stage.check('safe tuning allowed, with a way back',
                safe['verdict'] == engine.ALLOW_DIRECT and safe['rollback_actions'])
    back = engine.simulate_action_batch(safe['final_state'], safe['rollback_actions'])
    stage.check('rollback restores the state from before', back['final_state'] == safe['initial_state'])
    limiter, playback = clamp['effective_actions']
    stage.check('clamped values within the limits', clamp['verdict'] == engine.CLAMP_AND_ALLOW
                and _within(limiter['ceiling_dbfs'], *LIMITER_DBFS) and 0 < playback['duration_min'] <= MAX_PLAY_MIN)

    for preset, what in (('blocked_positive_eq_boost', 'boost 60 Hz by +3.5 dB'),
                         ('blocked_biamp_tweeter_hpf_drop', 'bi-amp with the tweeter high-pass at 500 Hz'),
                         ('blocked_systemd_restart_and_playcap', 'restart forever and play for 6 hours')):
        unsafe = engine.evaluate_preset(preset, clamp_safe=True)       # clamping must not rescue these
        stage.refuse(what, unsafe['verdict'] == engine.BLOCK_HARD_SAFETY and unsafe['violations']
                     and not unsafe['effective_actions'] and unsafe['final_state'] == unsafe['initial_state'],
                     f'{unsafe["verdict"]} ({", ".join(sorted({item["code"] for item in unsafe["violations"]}))})')


def hearing_stage(stage):
    from garage_audio import listening_fatigue_hearing_engine as engine
    name = 'high-spl-garage-party'
    profile = engine.get_preset(name)
    report, protected = engine.analyze(profile), engine.dsp_config(profile)
    day, limits = report['budget'], report['budget']['max_music_dba']
    eq = protected['protection']['relief_eq']
    stage.say(f'A {day["total_min"] / 60:.0f}-hour garage party with a peak hour at 92 dBA: how much can ears take?')
    stage.say(f'NIOSH noise dose: {day["niosh_dose_pct"]:.0f} % of a day -> {report["verdict"]}')
    stage.say(f'Music at {limits["dose_50"]:.1f} dBA or less would keep it to half of the daily limit')
    stage.say('Relief EQ: ' + ', '.join(
        f'{item["type"]} {item["freq_hz"]:.0f} Hz {item["gain_db"]:+.1f} dB' for item in eq))
    stage.data = {'preset': name, 'verdict': report['verdict'], 'niosh_dose_pct': day['niosh_dose_pct'],
                  'max_music_dba': limits, 'relief_eq': eq}
    # NIOSH criteria: 8 h at 85 dBA is 100 %, and every 3 dB more halves the time.
    dose = sum(100 * item['duration_min'] / (480 / 2 ** ((item['total_spl_dba'] - 85) / 3)) for item in day['segments'])
    stage.check('dose matches the NIOSH formula, computed separately',
                math.isclose(dose, day['niosh_dose_pct'], abs_tol=0.01))
    stage.check('loud party gets a warning', report['verdict'] == 'WARN' and report['read_only'] is True)
    stage.check('relief EQ only cuts', eq and all(item['gain_db'] <= MAX_GAIN_DB for item in eq))
    stage.config('hearing relief', protected['config'])

    unsafe = engine.analyze(engine.get_preset('unsafe-overdose-violation'))
    stage.refuse('3 hours of music at 104 dBA',
                 unsafe['verdict'] == 'FAIL' and unsafe['budget']['niosh_dose_pct'] > 100,
                 f'verdict {unsafe["verdict"]}, {unsafe["budget"]["niosh_dose_pct"] / 100:.0f} times the daily limit',
                 'FLAGGED')


def linter_stage(stage):
    from garage_audio.baffle_step_boundary_engine import build_camilladsp_config
    from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
    config, tweeters = build_camilladsp_config('biamp-wall-shelf'), [2, 3]
    options = {'speaker_mode': 'biamp', 'tweeter_channels': tweeters}
    report = lint_dsp_config(config, **options)
    response = analyze_chain_response(config, frequencies_hz=[100.0, 10000.0])
    tweeter = response['channels'][2]
    peak = max(channel['peak_gain_db'] for channel in response['channels'])
    stage.say('The last gate: a bi-amped CamillaDSP configuration, read before a speaker ever sees it')
    stage.say(f'Linter verdict: {report["verdict"]}; highest gain on any output {peak:+.1f} dB')
    stage.say(f'Tweeter output at 100 Hz: {tweeter["magnitude_db"][0]:.0f} dB, so almost no bass reaches it')
    stage.data = {'verdict': report['verdict'], 'checks': report['checks'], 'peak_gain_db': peak,
                  'tweeter_magnitude_db': dict(zip(('100', '10000'), tweeter['magnitude_db']))}
    stage.check('safe configuration passes, nothing applied',
                report['verdict'] == 'pass' and report['applied'] is False)
    stage.check('no output above 0 dB at any frequency', peak <= MAX_GAIN_DB + 0.01)
    stage.check('tweeter at least 40 dB down at 100 Hz', tweeter['magnitude_db'][0] <= -40)
    stage.config('bi-amp', config, tweeters)

    for what, (edit, expected) in SABOTAGE.items():
        unsafe = lint_dsp_config(sabotaged(config, edit), **options)
        failed = [item['name'] for item in unsafe['checks'] if item['status'] == 'fail']
        stage.refuse(what, unsafe['verdict'] == 'fail' and unsafe['safe'] is False and expected in failed,
                     f'verdict {unsafe["verdict"]} ({", ".join(failed)})', 'FLAGGED')


# number: (title, module, function, how many configurations and refusals the stage has to show)
STAGES = {1: ('Tame a boomy corner', 'baffle_step_boundary_engine', baffle_stage, 1, 1),
          2: ('Even bass at every seat', 'multisub_optimizer_engine', multisub_stage, 1, 2),
          3: ('Keep an AI agent on a leash', 'agent_policy_engine', agent_stage, 0, 3),
          4: ('Protect your ears', 'listening_fatigue_hearing_engine', hearing_stage, 1, 1),
          5: ('Lint before you listen', 'dsp_linter', linter_stage, 1, 3)}


def run_stage(number):
    """Run a stage. A crash is a failed stage and not the end of the tour."""
    title, module, function, _, _ = STAGES[number]
    stage, error = Stage(), None
    try:
        function(stage)
    except Exception as problem:                # reported below, and the exit status is 1
        error = f'{type(problem).__name__}: {problem}'
    passed = error is None and bool(stage.checks) and bool(stage.refused) and all(
        item['ok'] for item in stage.checks) and all(item['refused'] for item in stage.refused)
    return {'stage': number, 'title': title, 'engine': f'garage_audio.{module}', 'ok': passed, 'error': error,
            'summary': stage.lines, 'checks': stage.checks, 'refused': stage.refused, 'data': stage.data,
            'configs': stage.configs}


def stage_text(result):
    lines = [f'[{result["stage"]}/{len(STAGES)}] {result["title"]}  ({result["engine"]})']
    lines += [f'  {line}' for line in result['summary']]
    lines += [f'  {"" if item["refused"] else "NOT "}{item["word"]}: {item["request"]} -> {item["reason"]}'
              for item in result['refused']]
    lines += [f'  FAILED CHECK: {item["name"]}' for item in result['checks'] if not item['ok']]
    if result['error']:
        lines.append(f'  ERROR: {result["error"]}')
    good = sum(item['ok'] for item in result['checks']) + sum(item['refused'] for item in result['refused'])
    lines.append(f'  {"PASS" if result["ok"] else "FAIL"}: {good} of '
                 f'{len(result["checks"]) + len(result["refused"])} checks')
    return '\n'.join(lines)


# ---- self-check ------------------------------------------------------------------------------------
def judge_child(number, code, stdout, stderr):
    """What is wrong with the finished process of a stage, and its result if that could be read."""
    problems = []
    if code != 0:
        problems.append(f'exit status {code}')
    if stderr.strip():
        problems.append('unexpected error output: ' + stderr.strip().splitlines()[-1])
    try:
        payload = json.loads(stdout)
        (result,) = payload['stages']
        _, _, _, configs, refusals = STAGES[number]
        if result['error']:
            problems.append(result['error'])
        if payload['ok'] is not True or result['ok'] is not True or result['stage'] != number:
            problems.append('the stage does not report success')
        problems += ['failed check: ' + item['name'] for item in result['checks'] if item['ok'] is not True]
        problems += ['not refused: ' + item['request'] for item in result['refused'] if item['refused'] is not True]
        if len(result['configs']) != configs or len(result['refused']) != refusals or not result['checks']:
            problems.append('the stage did not show everything it has to')
        for item in result['configs']:
            problems += [f'{item["name"]}: {text}' for text in audit_config(item['config'], item['tweeters'])]
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        return problems + [f'unusable JSON: {type(error).__name__}: {error}'], None
    return problems, result


def verify():
    """Run every stage twice in a process of its own and judge what comes out, without trusting its verdict."""
    started, rows, biamp = time.monotonic(), [], None
    for number in STAGES:
        command = [sys.executable, '-B', str(Path(__file__).resolve()), '--stage', str(number), '--json']
        result, problems = None, []
        try:
            runs = [subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8',
                                   timeout=max(0.1, BUDGET_S - (time.monotonic() - started))) for _ in range(2)]
            problems, result = judge_child(number, runs[0].returncode, runs[0].stdout, runs[0].stderr)
            if (runs[0].returncode, runs[0].stdout) != (runs[1].returncode, runs[1].stdout):
                problems.append('two runs gave different results')
        except subprocess.TimeoutExpired:
            problems.append(f'over the time budget of {BUDGET_S:.0f} s')
        if number == 5 and result and result['configs']:
            biamp = result['configs'][0]
        rows.append({'name': f'stage {number}: {STAGES[number][0]}', 'ok': not problems, 'problems': problems})

    # An audit that cannot fail proves nothing, so it has to find each unsafe edit.
    missed = ['no configuration from stage 5'] if biamp is None else [
        f'missed: {what}' for what, (edit, _) in SABOTAGE.items()
        if not audit_config(sabotaged(biamp['config'], edit), biamp['tweeters'])]
    rows.append({'name': 'the audit catches unsafe configurations', 'ok': not missed, 'problems': missed})
    late = time.monotonic() - started > BUDGET_S
    rows.append({'name': f'finished within {BUDGET_S:.0f} s', 'ok': not late, 'problems': ['too slow'] if late else []})
    return {'schema_version': SCHEMA_VERSION, 'mode': 'verify', 'ok': all(row['ok'] for row in rows), 'results': rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description='A 30-second tour of Garage Audio. No hardware, no sound, no changes.')
    parser.add_argument('--stage', default='all', choices=[*map(str, STAGES), 'all'], help='one stage (default: all)')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--verify', action='store_true', help='self-check of all stages, each in its own process')
    options = parser.parse_args(argv)
    if options.verify:
        if options.stage != 'all':
            parser.error('--verify always checks every stage; leave out --stage')
        report = verify()
        if options.json:
            print(json.dumps(report, indent=2))
        else:
            for row in report['results']:
                print(f'{"PASS" if row["ok"] else "FAIL"}  {row["name"]}')
                for text in row['problems']:
                    print(f'      {text}')
            print('VERIFIED: every stage exits cleanly and stays within the safety limits.' if report['ok']
                  else 'NOT VERIFIED: see the failures above.')
        return 0 if report['ok'] else 1

    numbers = list(STAGES) if options.stage == 'all' else [int(options.stage)]
    results = []
    if not options.json:
        print('Garage Audio tour: real engines, example rooms, no sound, nothing applied.\n')
    for number in numbers:
        results.append(run_stage(number))
        if not options.json:
            print(stage_text(results[-1]) + '\n', flush=True)
    passed = all(result['ok'] for result in results)
    if options.json:
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'mode': 'tour', 'ok': passed, 'applied': False,
                          'stages': results}, indent=2))
    else:
        print(f'{"PASS" if passed else "FAIL"}: {sum(result["ok"] for result in results)} of {len(results)} '
              f'{"stage" if len(results) == 1 else "stages"} passed.')
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
