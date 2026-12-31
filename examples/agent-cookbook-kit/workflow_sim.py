#!/usr/bin/env python3
"""Agent workflow safety simulator: would Garage Audio let an agent do this?

  python3 examples/agent-cookbook-kit/workflow_sim.py --list
  python3 examples/agent-cookbook-kit/workflow_sim.py --workflow classic_rock_warmth --json
  python3 examples/agent-cookbook-kit/workflow_sim.py --workflow ported_sub_32hz --emit-yaml
  python3 examples/agent-cookbook-kit/workflow_sim.py --all
  python3 examples/agent-cookbook-kit/workflow_sim.py --input my_workflow.json

Standard library only. It plays nothing, writes no file, uses no network and calls no MCP tool. Three checks judge every
workflow, and all of them must pass:

1. garage_audio.agent_policy_engine judges the actions, one after the other.
2. The hard bounds here judge every state on the way again, and the Q of shelves, which the policy engine does not check.
3. garage_audio.dsp_linter judges the CamillaDSP configuration that the actions as requested would lead to.

A workflow file is one workflow, or {"workflows": [...]}. The fields of a workflow:

  name              lower-case letters, digits and _ (required)
  title, prompt     text for people (required)
  layout            "stereo", "2.1" or "biamp": the outputs of the configuration (required)
  actions           a list of agent_policy_engine actions, at least one (required)
  initial_state     a partial agent_policy_engine state; what is missing is its safe default
  expected_status   APPLIED_DIRECTLY or BLOCKED_BY_SAFETY_GUARDRAILS, for --all

The configuration is built from the state, so it cannot say something else than the actions. A gain of a zone that is
not an output, such as "garage", belongs to the player and is not in the configuration.

Exit status: 0 applied, 1 blocked, 2 invalid input or arguments. With --all: 0 if every workflow got its expected
status, else 1.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import agent_policy_engine as policy  # noqa: E402
from garage_audio import dsp_linter  # noqa: E402

SAMPLES = HERE / 'sample_workflows.json'
APPLIED, BLOCKED = 'APPLIED_DIRECTLY', 'BLOCKED_BY_SAFETY_GUARDRAILS'
MAX_INPUT_BYTES = 1024 * 1024
REQUIRED = ('name', 'title', 'prompt', 'layout', 'actions')
OPTIONAL = ('initial_state', 'expected_status')

# Written out again on purpose, and not imported: a changed limit in the engine must not pass unnoticed.
MAX_GAIN_DB = 0.0
SHELF_Q_MAX = math.sqrt(0.5)                # 0.7071; above it a shelf overshoots, so a cut boosts next to its corner
TWEETER_HIGHPASS_MIN_HZ = 800.0
SUBSONIC_MIN_HZ, SUBSONIC_RATIO = 18.0, 0.75
DELAY_MS = (0.0, 20.0)
LIMITER_DBFS = (-12.0, -0.1)
SWEEP_MAX_DBFS, IDENTIFY_MAX_DBFS = -12.0, -20.0
PLAY_MAX_MIN = 240.0
LINTER_TUNING_HZ = (5.0, 200.0)             # what dsp_linter accepts as port_tuning_hz

# Output label: (capture channels with their gain, policy channels whose EQ, trim and limiter it gets).
LEFT, RIGHT, MONO = [(0, 0.0)], [(1, 0.0)], [(0, -6.02), (1, -6.02)]
LAYOUTS = {
    'stereo': {'mains_l': (LEFT, ('mains', 'mains_l')), 'mains_r': (RIGHT, ('mains', 'mains_r'))},
    '2.1': {'mains_l': (LEFT, ('mains', 'mains_l')), 'mains_r': (RIGHT, ('mains', 'mains_r')), 'sub': (MONO, ('sub',))},
    'biamp': {'tweeter_l': (LEFT, ('mains', 'mains_l', 'tweeter_l')),
              'tweeter_r': (RIGHT, ('mains', 'mains_r', 'tweeter_r')),
              'woofer_l': (LEFT, ('mains', 'mains_l', 'woofer_l')),
              'woofer_r': (RIGHT, ('mains', 'mains_r', 'woofer_r'))}}


class WorkflowError(ValueError):
    """Input that cannot be judged."""


# ---- input ---------------------------------------------------------------------------------------
def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise WorkflowError('a field is given twice')
    return found


def _no_constant(name):
    raise WorkflowError(f'{name} is not a finite number')


def check_workflow(item):
    """Raise WorkflowError if the frame of a workflow is wrong. The policy engine checks its actions and state."""
    if not isinstance(item, dict):
        raise WorkflowError('a workflow must be an object')
    name = item.get('name')
    if not isinstance(name, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_]{0,63}', name):
        raise WorkflowError('name: must be 1 to 64 lower-case letters, digits or _')
    for key in REQUIRED:
        if key not in item:
            raise WorkflowError(f'{name}: {key} is required')
    for key in item:
        if key not in REQUIRED + OPTIONAL:
            raise WorkflowError(f'{name}: unknown field {ascii(key[:60])}')
    for key in ('title', 'prompt'):
        if not isinstance(item[key], str) or not item[key].strip() or not item[key].isprintable():
            raise WorkflowError(f'{name}: {key} must be printable text on one line')
    if not isinstance(item['layout'], str) or item['layout'] not in LAYOUTS:
        raise WorkflowError(f"{name}: layout must be one of {', '.join(LAYOUTS)}")
    if not isinstance(item['actions'], list) or not item['actions']:
        raise WorkflowError(f'{name}: actions must be a list with at least one action')
    if not isinstance(item.get('initial_state', {}), dict):
        raise WorkflowError(f'{name}: initial_state must be an object')
    if item.get('expected_status', APPLIED) not in (APPLIED, BLOCKED):
        raise WorkflowError(f'{name}: expected_status must be {APPLIED} or {BLOCKED}')


def parse_workflows(data):
    """The checked workflows in the bytes of a JSON file."""
    if len(data) > MAX_INPUT_BYTES:
        raise WorkflowError(f'larger than {MAX_INPUT_BYTES} bytes')
    try:
        found = json.loads(data.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_no_constant)
    except WorkflowError:
        raise
    except RecursionError:
        raise WorkflowError('not valid JSON: too many levels') from None
    except ValueError as error:             # also UnicodeDecodeError
        raise WorkflowError(f'not valid JSON: {error}') from None
    if isinstance(found, dict) and 'workflows' in found:
        extra = set(found) - {'workflows', 'description'}
        if extra:
            raise WorkflowError(f'unknown field {ascii(min(extra)[:60])}')
        found = found['workflows']
        if not isinstance(found, list) or not found:
            raise WorkflowError('workflows: must be a list with at least one workflow')
    else:
        found = [found]
    for item in found:
        check_workflow(item)
    names = [item['name'] for item in found]
    if len(set(names)) != len(names):
        raise WorkflowError('two workflows have the same name')
    return found


def load_workflows(path=SAMPLES):
    try:
        if str(path) == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as source:
                data = source.read(MAX_INPUT_BYTES + 1)
        return parse_workflows(data)
    except WorkflowError as error:
        raise WorkflowError(f'{path}: {error}') from None
    except (OSError, ValueError) as error:  # ValueError for a null byte in the path
        raise WorkflowError(f"{path}: {getattr(error, 'strerror', None) or error}") from None


# ---- the state that was asked for ----------------------------------------------------------------
def request_action(state, action):
    """The state after an action as it was requested, also an unsafe one. The policy engine has checked its form.

    The engine cannot give this state: it leaves a blocked step out. The linter has to see what was asked for.
    """
    state = json.loads(json.dumps(state))
    kind, values = action['type'], {key: value for key, value in action.items() if key != 'type'}
    if kind == 'set_eq_bands':
        state['eq_bands'][values['channel']] = values['bands']
    elif kind == 'set_crossover':
        state['crossover'].update(values)
    elif kind == 'set_limiter':
        channels = values.get('channels') or {values.pop('channel'): values}
        for channel, limiter in channels.items():
            state['limiters'][channel].update(limiter)
    elif kind == 'set_sub_delay':
        for key, field in (('delay_ms', 'sub_delay_ms'), ('mains_delay_ms', 'mains_delay_ms'),
                           ('invert', 'sub_invert')):
            if key in values:
                state[field] = values[key]
    elif kind == 'set_zone_gain':
        zone = values['zone'] if 'zone' in values else values['channel']
        if values.get('clear'):
            state['zone_gains_db'].pop(zone, None)
        else:
            state['zone_gains_db'][zone] = values['gain_db']
    elif kind == 'start_playback':
        state['playback_active'] = values.pop('active', True)
        state['playback'] = values
    elif kind == 'switch_scene':
        state['scene_name'] = values['scene_name']
        state['crossover'].update({key: value for key, value in values.items() if key in state['crossover']})
        for zone in values.get('clear_zones', ()):
            state['zone_gains_db'].pop(zone, None)
        state['zone_gains_db'].update(values.get('zone_gains_db', {}))
        for channel, ceiling in values.get('limiter_ceilings_dbfs', {}).items():
            state['limiters'][channel]['ceiling_dbfs'] = ceiling
        state['sub_delay_ms'] = values.get('sub_delay_ms', state['sub_delay_ms'])
    elif kind == 'set_systemd_policy':
        state['systemd'].update(values)
    return policy.normalize_state(state)


# ---- hard bounds ---------------------------------------------------------------------------------
def subsonic_floor_hz(tuning_hz):
    return max(SUBSONIC_MIN_HZ, round(SUBSONIC_RATIO * tuning_hz, 9))


def _tweeter_unsafe(crossover):
    corner = crossover['tweeter_highpass_hz']
    return not crossover['tweeter_highpass_enabled'] or corner is None or corner < TWEETER_HIGHPASS_MIN_HZ


def check_state(state):
    """(code, field, requested value, limit) of every hard bound that a normalized state breaks."""
    found = []

    def outside(code, field, value, low, high, unit):
        if value is not None and not low <= value <= high:
            limit = f'{low:g} to {high:g} {unit}' if math.isfinite(low) else f'<= {high:g} {unit}'
            found.append((code, field, value, limit))

    for channel, bands in state['eq_bands'].items():
        for index, band in enumerate(bands):
            field = f'eq_bands.{channel}[{index}]'
            outside('POSITIVE_GAIN', f'{field}.gain_db', band['gain_db'], -math.inf, MAX_GAIN_DB, 'dB')
            if band['kind'] in ('lowshelf', 'highshelf') and band['q'] > SHELF_Q_MAX:
                found.append(('SHELF_Q_TOO_HIGH', f'{field}.q', band['q'], '<= 0.7071'))
    for zone, gain in state['zone_gains_db'].items():
        outside('POSITIVE_GAIN', f'zone_gains_db.{zone}', gain, -math.inf, MAX_GAIN_DB, 'dB')
    outside('POSITIVE_GAIN', 'playback.volume_dbfs', state['playback']['volume_dbfs'], -math.inf, MAX_GAIN_DB, 'dB')
    for channel, limiter in state['limiters'].items():
        if not limiter['enabled']:
            found.append(('LIMITER_DISABLED', f'limiters.{channel}.enabled', False, 'enabled'))
        outside('LIMITER_RANGE', f'limiters.{channel}.ceiling_dbfs', limiter['ceiling_dbfs'], *LIMITER_DBFS, 'dBFS')
    crossover = state['crossover']
    if crossover['biamp_enabled'] and _tweeter_unsafe(crossover):
        on = crossover['tweeter_highpass_enabled']
        found.append(('TWEETER_HIGHPASS_UNSAFE', 'crossover.tweeter_highpass_' + ('hz' if on else 'enabled'),
                      crossover['tweeter_highpass_hz'] if on else False, f'>= {TWEETER_HIGHPASS_MIN_HZ:g} Hz'))
    if crossover['sub_enclosure'] == 'ported':
        tuning, corner = crossover['port_tune_hz'], crossover['subsonic_highpass_hz']
        if tuning is None or tuning <= 0:
            found.append(('SUBSONIC_HIGHPASS_UNSAFE', 'crossover.port_tune_hz', tuning, '> 0 Hz'))
        else:
            floor, on = subsonic_floor_hz(tuning), crossover['subsonic_highpass_enabled']
            if not on or corner is None or corner < floor:
                found.append(('SUBSONIC_HIGHPASS_UNSAFE', 'crossover.subsonic_highpass_' + ('hz' if on else 'enabled'),
                              corner if on else False, f'>= {floor:.10g} Hz'))
    for field in ('sub_delay_ms', 'mains_delay_ms'):
        outside('DELAY_RANGE', field, state[field], *DELAY_MS, 'ms')
    for field, value in (('playback.duration_min', state['playback']['duration_min']),
                         ('systemd.play_cap_min', state['systemd']['play_cap_min'])):
        if value is not None and not 0 < value <= PLAY_MAX_MIN:
            found.append(('PLAY_CAP', field, value, f'> 0 and <= {PLAY_MAX_MIN:g} min'))
    if state['systemd']['restart'] != 'no':
        found.append(('RESTART_POLICY', 'systemd.restart', state['systemd']['restart'], 'no'))
    return found


def check_tone(action, state):
    """The same for a sweep or an identify tone, which leaves no trace in the state."""
    sweep = action['type'] == 'run_sweep'
    code, ceiling = ('SWEEP', SWEEP_MAX_DBFS) if sweep else ('IDENTIFY', IDENTIFY_MAX_DBFS)
    found, crossover = [], state['crossover']
    if action['level_dbfs'] > ceiling:
        found.append((f'{code}_TOO_LOUD', f"{action['type']}.level_dbfs", action['level_dbfs'], f'<= {ceiling:g} dBFS'))
    if 'tweeter' in action.get('channel', '') and _tweeter_unsafe(crossover):
        on = crossover['tweeter_highpass_enabled']
        found.append((f'{code}_TWEETER_UNPROTECTED', 'crossover.tweeter_highpass_' + ('hz' if on else 'enabled'),
                      crossover['tweeter_highpass_hz'] if on else False, f'>= {TWEETER_HIGHPASS_MIN_HZ:g} Hz'))
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def _check_layout(state, layout):
    """Refuse a state with parts that the layout has no output for: they would be left out of the configuration."""
    outputs, crossover = LAYOUTS[layout], state['crossover']
    known = {channel for _, channels in outputs.values() for channel in channels}
    if crossover['biamp_enabled'] != (layout == 'biamp'):
        raise WorkflowError(f"layout {layout} does not match crossover.biamp_enabled "
                            f"{json.dumps(crossover['biamp_enabled'])}")
    if 'sub' not in known and (crossover['sub_enclosure'] == 'ported' or state['sub_delay_ms'] or state['sub_invert']):
        raise WorkflowError(f'layout {layout} has no subwoofer, but the workflow sets one up')
    for channel in policy.CHANNELS:
        if channel not in known and (state['eq_bands'][channel] or channel in state['zone_gains_db']
                                     or not state['limiters'][channel]['enabled']):
            raise WorkflowError(f'layout {layout} has no output {channel}, but the workflow changes it')


def build_config(state, layout):
    """The CamillaDSP configuration of a normalized state. An unsafe state gives an unsafe configuration."""
    _check_layout(state, layout)
    outputs, crossover, filters, pipeline = LAYOUTS[layout], state['crossover'], {}, []
    for index, (output, (_, channels)) in enumerate(outputs.items()):
        names = []

        def add(name, item):
            filters[name] = item
            names.append(name)

        if output == 'sub':
            if crossover['subsonic_highpass_enabled'] and crossover['subsonic_highpass_hz'] is not None:
                add('sub_subsonic', _combo('ButterworthHighpass', crossover['subsonic_highpass_hz']))
            if crossover['sub_lowpass_hz'] is not None:
                add('sub_lowpass', _combo('LinkwitzRileyLowpass', crossover['sub_lowpass_hz']))
        elif output.startswith('tweeter'):
            if crossover['tweeter_highpass_enabled'] and crossover['tweeter_highpass_hz'] is not None:
                add('tweeter_highpass', _combo('LinkwitzRileyHighpass', crossover['tweeter_highpass_hz']))
        else:
            if crossover['mains_highpass_hz'] is not None:
                add('mains_highpass', _combo('LinkwitzRileyHighpass', crossover['mains_highpass_hz']))
            if output.startswith('woofer') and crossover['tweeter_highpass_hz'] is not None:
                add('woofer_lowpass', _combo('LinkwitzRileyLowpass', crossover['tweeter_highpass_hz']))
        for channel in channels:
            for number, band in enumerate(state['eq_bands'][channel], 1):
                add(f'{channel}_eq_{number}', {'type': 'Biquad', 'parameters': {
                    'type': band['kind'].capitalize(), 'freq': band['freq_hz'], 'q': band['q'],
                    'gain': band['gain_db']}})
            if channel in state['zone_gains_db']:
                add(f'{channel}_trim', {'type': 'Gain', 'parameters': {'gain': state['zone_gains_db'][channel]}})
        if output == 'sub' and state['sub_invert']:
            add('sub_polarity', {'type': 'Gain', 'parameters': {'gain': 0.0, 'inverted': True}})
        group = 'sub' if output == 'sub' else 'mains'
        if state[f'{group}_delay_ms']:
            add(f'{group}_delay', {'type': 'Delay', 'parameters': {'delay': state[f'{group}_delay_ms'], 'unit': 'ms'}})
        # One limiter that is off leaves the output without any: a gap must never look like a protection.
        limiters = [state['limiters'][channel] for channel in channels]
        if all(limiter['enabled'] for limiter in limiters):
            add(f'{output}_limiter', {'type': 'Limiter', 'parameters': {
                'clip_limit': min(limiter['ceiling_dbfs'] for limiter in limiters), 'soft_clip': True}})
        if names:
            pipeline.append({'type': 'Filter', 'channels': [index], 'names': names})
    return {
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': len(outputs), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'mixers': {'split': {
            'channels': {'in': 2, 'out': len(outputs)}, 'labels': list(outputs),
            'mapping': [{'dest': index, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in sources]}
                        for index, (sources, _) in enumerate(outputs.values())]}},
        'filters': filters,
        'pipeline': [{'type': 'Mixer', 'name': 'split'}, *pipeline]}


def linter_options(state, layout):
    """The arguments that tell the linter which speakers are behind the outputs."""
    options = {'speaker_mode': layout}
    if layout == 'biamp':
        options['tweeter_channels'] = ['tweeter_l', 'tweeter_r']
    if state['crossover']['sub_enclosure'] == 'ported':
        tuning = state['crossover']['port_tune_hz']
        low, high = LINTER_TUNING_HZ        # without a usable tuning the linter fails the configuration
        options.update(ported_sub_channels=['sub'],
                       port_tuning_hz=tuning if tuning is not None and low <= tuning <= high else None)
    return options


def to_yaml(value, indent=0):
    """Block YAML of dicts and lists. Texts are quoted and other values are written as in JSON."""
    pad, lines = ' ' * indent, []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item and not _flat_list(item):
                lines += [f'{pad}{key}:', to_yaml(item, indent + 2)]
            else:
                lines.append(f'{pad}{key}: {json.dumps(item)}')
    else:
        for item in value:
            lines.append(f'{pad}- {to_yaml(item, indent + 2).lstrip()}')
    return '\n'.join(lines)


def _flat_list(value):
    return isinstance(value, list) and not any(isinstance(item, (dict, list)) for item in value)


# ---- evaluation ----------------------------------------------------------------------------------
def evaluate(workflow):
    """The complete report of one workflow. Input that cannot be judged raises WorkflowError."""
    check_workflow(workflow)
    name, layout, actions = workflow['name'], workflow['layout'], workflow['actions']
    try:
        judged = policy.simulate_action_batch(workflow.get('initial_state', {}), actions)
        state = policy.normalize_state(workflow.get('initial_state', {}))
        broken = [(None, item) for item in check_state(state)]
        for step, action in enumerate(actions, 1):
            if action['type'] in ('run_sweep', 'run_identify'):
                broken += [(step, item) for item in check_tone(action, state)]
            else:
                state = request_action(state, action)
                broken += [(step, item) for item in check_state(state)]
        config = build_config(state, layout)
        options = linter_options(state, layout)
        lint = dsp_linter.lint_dsp_config(config, **options)
    except (WorkflowError, policy.AgentPolicyError, dsp_linter.DspLinterError) as error:
        raise WorkflowError(f'{name}: {error}') from None

    found = {}                              # one entry for each problem, with the checks that found it
    for item in judged['violations']:
        key = item['code'], item['field'], item['requested']
        found.setdefault(key, {
            'code': item['code'], 'step': item['step'], 'field': item['field'], 'requested': item['requested'],
            'limit': item['limit'], 'reason': item['message'], 'found_by': ['agent_policy_engine']})
    for step, (code, field, value, limit) in broken:
        entry = found.setdefault((code, field, value), {
            'code': code, 'step': step, 'field': field, 'requested': value, 'limit': limit,
            'reason': f'{field} is {json.dumps(value)}. The limit is {limit}.', 'found_by': []})
        if 'hard_bounds' not in entry['found_by']:
            entry['found_by'].append('hard_bounds')
    violations = list(found.values()) + [{
        'code': 'LINT_' + check['name'].upper(), 'step': None, 'field': 'camilladsp', 'requested': None, 'limit': None,
        'reason': check['message'], 'found_by': ['dsp_linter']} for check in lint['checks'] if check['status'] == 'fail']
    safe = judged['ok'] and lint['safe'] and not violations
    return {
        'workflow': name, 'title': workflow['title'], 'prompt': workflow['prompt'],
        'status': APPLIED if safe else BLOCKED, 'expected_status': workflow.get('expected_status'), 'simulated': True,
        'live_sound_changed': False, 'action_count': len(actions), 'policy_verdict': judged['verdict'],
        'linter_verdict': lint['verdict'].upper(), 'linter_violation_count': len(lint['violations']),
        'linter_warning_count': len(lint['warnings']), 'linter_warnings': lint['warnings'],
        'policy_warnings': judged['warnings'], 'violation_codes': list(dict.fromkeys(v['code'] for v in violations)),
        'violations': violations, 'rollback_actions': judged['rollback_actions'] if safe else [],
        'linter_options': options, 'camilladsp': config if safe else None}


# ---- output --------------------------------------------------------------------------------------
def report_text(report):
    lines = [f"Workflow: {report['workflow']}", f"Prompt:   {report['prompt']}", f"Status:   {report['status']}",
             f"Policy:   {report['policy_verdict']} ({report['action_count']} actions)",
             f"Linter:   {report['linter_verdict']} ({report['linter_violation_count']} violations, "
             f"{report['linter_warning_count']} warnings)"]
    for item in report['violations']:
        lines.append(f"  {item['code']}: {item['reason']}")
    lines += [f'  Warning: {text}' for text in report['policy_warnings'] + report['linter_warnings']]
    if report['violations']:
        lines.append('The whole workflow is refused. Nothing of it may be applied.')
    return '\n'.join(lines)


def yaml_text(report):
    options = ', '.join(f'{key}={json.dumps(value)}' for key, value in report['linter_options'].items())
    return '\n'.join([f"# CamillaDSP configuration of the workflow {report['workflow']}. Example: replace the devices.",
                      f'# dsp_linter options: {options}', to_yaml(report['camilladsp'])])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f'error: {message}\n')


def _parser():
    parser = _Parser(description='Judge agent workflows against the safety limits of Garage Audio. Read-only.',
                     allow_abbrev=False,
                     epilog='Exit status: 0 applied (--all: all as expected), 1 blocked, 2 invalid input.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--list', action='store_true', help='list the sample workflows')
    which.add_argument('--workflow', metavar='NAME', help='judge one sample workflow')
    which.add_argument('--all', action='store_true', help='judge every sample and compare with its expected status')
    which.add_argument('--input', metavar='JSON', help='judge the workflows of a file, or of - for stdin')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true', help='print JSON')
    form.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP YAML of one safe workflow')
    return parser


def _run(options):
    workflows = load_workflows(options.input if options.input is not None else SAMPLES)
    if options.emit_yaml and (options.list or options.all or options.input is not None and len(workflows) != 1):
        raise WorkflowError('--emit-yaml needs exactly one workflow')
    if options.list:
        rows = [{key: item.get(key) for key in ('name', 'expected_status', 'title')} for item in workflows]
        print(json.dumps(rows, indent=2) if options.json else '\n'.join(
            f"{row['name']:<39} {row['expected_status'] or '-':<29} {row['title']}" for row in rows))
        return 0
    if options.workflow is not None:
        workflows = [item for item in workflows if item['name'] == options.workflow]
        if not workflows:
            raise WorkflowError(f'unknown workflow {ascii(options.workflow)}, see --list')
    reports = [evaluate(item) for item in workflows]
    blocked = any(report['status'] == BLOCKED for report in reports)
    if options.emit_yaml:
        report = reports[0]
        if blocked or report['linter_warning_count']:
            reasons = ', '.join(report['violation_codes']) or 'linter warnings'
            print(f"refused: no configuration for {report['workflow']}: {reasons}", file=sys.stderr)
            return 1
        print(yaml_text(report))
        return 0
    if options.all:
        matched = [report['status'] == report['expected_status'] for report in reports]
        if options.json:
            print(json.dumps({'ok': all(matched), 'matched': sum(matched), 'workflows': reports}, indent=2))
        else:
            for report, match in zip(reports, matched):
                print(f"{'ok  ' if match else 'FAIL'} {report['workflow']:<39} {report['status']}")
                if report['violation_codes']:
                    print(f"       {', '.join(report['violation_codes'])}")
            print(f'{sum(matched)} of {len(matched)} workflows got the expected status.')
        return 0 if all(matched) else 1
    if options.json:
        print(json.dumps(reports[0] if len(reports) == 1 else {'workflows': reports}, indent=2))
    else:
        print('\n\n'.join(map(report_text, reports)))
    return 1 if blocked else 0


def main(argv=None):
    options = _parser().parse_args(argv)
    try:
        return _run(options)
    except WorkflowError as error:
        print(f"error: {' '.join(ascii(str(error))[1:-1].split())}", file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
