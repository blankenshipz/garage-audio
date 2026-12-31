#!/usr/bin/env python3
"""Check every agent workflow in this folder against Garage Audio's speaker-safety limits. Standard library only.

    python3 examples/agent-workflows/validate_examples.py              # check all files
    python3 examples/agent-workflows/validate_examples.py --dry-run    # also print every tool call
    python3 examples/agent-workflows/validate_examples.py --self-test  # also prove that unsafe edits are refused

Offline: it reads the JSON files and calls no tool. It judges the arguments of the calls, not what a file says about
itself, and it fails closed: an unknown tool, an unknown argument or a number without a rule is an error. In a checkout,
every call is also checked against the schemas of the real servers.

Exit status: 0 if everything passes, 1 if not.
"""
import argparse
import copy
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True

LIMITER_DBFS, DELAY_MS, HEADROOM_DB = (-12, -0.1), (0, 20), (-60, -6)
MEASURE_MAX_DBFS, IDENTIFY_MAX_DBFS, LEVEL_MIN_DBFS = -12, -20, -60
TWEETER_HZ, PLAY_CAP_MINUTES = (800, 20000), 240
SUBSONIC_SHARE = 0.75        # lowest subsonic corner as a share of the port tuning
EXAMPLE_VOLUME_MAX = 60      # a rule for these examples, not a limit of the product
SAFETY = {'limiter_dbfs': list(LIMITER_DBFS), 'eq_max_gain_db': 0, 'measurement_max_dbfs': MEASURE_MAX_DBFS,
          'identify_max_dbfs': IDENTIFY_MAX_DBFS, 'tweeter_highpass_min_hz': TWEETER_HZ[0],
          'delay_ms': list(DELAY_MS), 'max_play_minutes': PLAY_CAP_MINUTES}

MAIN, OPS = 'garage-audio', 'garage-audio-ops'
# (server, tool): (access level, argument names). Tools that take free text or arbitrary operations, such as agent_ask
# and garage_operation, are left out on purpose: their effect cannot be judged from the arguments.
TOOLS = {
    (MAIN, 'system_status'): ('read', ()), (MAIN, 'dsp_status'): ('read', ()), (MAIN, 'hardware_inspect'): ('read', ()),
    (MAIN, 'playback_status'): ('read', ()), (MAIN, 'measurement_status'): ('read', ()),
    (MAIN, 'scene_list'): ('read', ()), (MAIN, 'scene_preview'): ('read', ('id',)),
    (MAIN, 'playback_stop'): ('silence', ()), (MAIN, 'measurement_abort'): ('silence', ()),
    (MAIN, 'playback_sleep_timer_set'): ('silence', ('minutes',)),
    (MAIN, 'playback_play'): ('playback', ()),
    (MAIN, 'audio_volume_set'): ('control', ('level',)),
    (MAIN, 'scene_save'): ('control', ('id', 'name', 'description', 'filters', 'sub_trim_db', 'max_volume_pct',
                                       'duration_minutes')),
    (MAIN, 'dsp_snapshot_save'): ('control', ('name', 'note')),
    (MAIN, 'scene_apply'): ('tune', ('id',)), (MAIN, 'scene_revert'): ('tune', ()), (MAIN, 'dsp_revert'): ('tune', ()),
    (MAIN, 'dsp_eq_set'): ('tune', ('channel', 'filters')),
    (MAIN, 'audio_layout_apply'): ('tune', ('tweeter_highpass_hz', 'woofer_lowpass_hz', 'crossover_type', 'crossover_hz',
                                            'sub_feed', 'headroom_db')),
    (MAIN, 'audio_biamp_crossover_set'): ('tune', ('tweeter_highpass_hz', 'woofer_lowpass_hz', 'crossover_type')),
    (MAIN, 'audio_speaker_align_set'): ('tune', ('speakers',)),
    (MAIN, 'speaker_identify'): ('measure', ('speaker', 'level_dbfs')),
    (MAIN, 'measurement_start'): ('measure', ('channel', 'kind', 'level_dbfs', 'start_hz', 'end_hz', 'seconds',
                                              'bypass_correction')),
    (OPS, 'get_ops_config'): ('read', ()), (OPS, 'get_status'): ('read', ()), (OPS, 'diagnose'): ('read', ()),
    (OPS, 'tuning_status'): ('read', ()), (OPS, 'dsp_get_config'): ('read', ()),
    (OPS, 'acoustic_history_drift'): ('read', ('snapshot_id', 'reference_id')),
    (OPS, 'loudness_contour_plan'): ('read', ('listening_spl_db', 'reference_spl_db', 'strength', 'max_cut_db',
                                              'sample_rate_hz')),
    (OPS, 'spl_headroom_budget'): ('read', ('sensitivity_db_1w1m', 'amp_power_watts', 'distance_m', 'speaker_count',
                                            'boundary_gain_db', 'crest_factor_db', 'target_avg_spl_db',
                                            'thermal_power_limit_watts', 'pre_attenuation_db')),
    (OPS, 'noise_exposure_plan'): ('read', ('segments', 'target_spl_dba', 'hearing_protection_nrr')),
    (OPS, 'crossover_plan_generate'): ('read', ('topology', 'main_driver', 'tweeter_driver', 'requested_tweeter_hz',
                                                'slope', 'sample_rate_hz')),
    (OPS, 'limiter_design'): ('read', ('driver_type', 'enclosure', 'rms_power_w', 'impedance_ohms', 'ported_tuning_hz',
                                       'amp_power_w', 'amp_gain_db', 'dac_preset', 'tweeter_hpf_hz', 'subsonic_hpf_hz')),
    (OPS, 'dsp_lint_check'): ('read', ('config', 'sample_rate_hz', 'speaker_mode', 'tweeter_channels',
                                       'tweeter_hpf_floor_hz', 'ported_sub_channels', 'port_tuning_hz', 'max_gain_db')),
}
AUDIBLE = {'playback_play', 'speaker_identify', 'measurement_start'}
SIGNALS = {'speaker_identify': IDENTIFY_MAX_DBFS, 'measurement_start': MEASURE_MAX_DBFS}

# The rule for every number in the arguments, by its key: (low, high).
CUT = (-math.inf, 0)
RULES = {
    **dict.fromkeys(('gain', 'gain_db', 'trim_db', 'sub_trim_db', 'max_gain_db', 'max_cut_db', 'pre_attenuation_db'), CUT),
    **dict.fromkeys(('clip_limit', 'limiter_db'), LIMITER_DBFS),
    **dict.fromkeys(('delay_ms', 'delay'), DELAY_MS),
    **dict.fromkeys(('tweeter_highpass_hz', 'tweeter_hpf_hz', 'tweeter_hpf_floor_hz', 'requested_tweeter_hz'), TWEETER_HZ),
    **dict.fromkeys(('minutes', 'duration_minutes'), (0, PLAY_CAP_MINUTES)),
    'level_dbfs': (LEVEL_MIN_DBFS, MEASURE_MAX_DBFS), 'headroom_db': HEADROOM_DB,
    'level': (0, EXAMPLE_VOLUME_MAX), 'max_volume_pct': (1, EXAMPLE_VOLUME_MAX),
}
# Numbers that cannot make anything louder: ratings, geometry, frequencies and indexes. The planners and servers check them.
NEUTRAL = set('''listening_spl_db reference_spl_db target_avg_spl_db strength sensitivity_db_1w1m amp_power_watts distance_m
    speaker_count boundary_gain_db crest_factor_db thermal_power_limit_watts level_dba music_dba target_spl_dba
    hearing_protection_nrr rms_power_w impedance_ohms ported_tuning_hz port_tuning_hz amp_power_w amp_gain_db
    subsonic_hpf_hz woofer_lowpass_hz crossover_hz sample_rate_hz start_hz end_hz seconds freq q samplerate chunksize
    channels channel dest in out tweeter_channels ported_sub_channels'''.split())

SECRETS = {
    'IPv4 address': re.compile(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])'),
    'IPv6 address': re.compile(r'(?<![0-9a-z:])(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}|(?<![\w:])[0-9a-f]{1,4}::[0-9a-f]', re.I),
    'MAC address': re.compile(r'(?<![0-9a-f])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![0-9a-f])', re.I),
    'home path': re.compile(r'/(?:home|Users|root)/|[A-Z]:\\', re.I),
    'URL': re.compile(r'\b(?:https?|wss?|ssh)://', re.I),
    'user@host or e-mail': re.compile(r'[\w.+-]+@[\w-]+'),
    'host name': re.compile(r'\b[\w-]+\.(?:ts\.net|local|lan|internal)\b', re.I),
    'credential': re.compile(r'\bbearer\s+\S|-----BEGIN|\b(?:sk|ghp|gho|xox[abp]|AKIA)[-_A-Za-z0-9]{12,}'
                             r'|\b(?:password|passwd|secret|api[_-]?key|token)\b\s*["\']?\s*[:=]', re.I),
    'long random value': re.compile(r'\b(?=\w*\d)(?=\w*[A-Za-z])[A-Za-z0-9_]{32,}\b'),
}
FIELDS = {'schema': str, 'schema_version': int, 'id': str, 'title': str, 'summary': str, 'mode': str, 'read_only': bool,
          'servers': list, 'prompt': str, 'prerequisites': list, 'safety': dict, 'steps': list, 'undo': list, 'notes': list}
STEP_FIELDS = {'id': str, 'server': str, 'tool': str, 'arguments': dict, 'why': str}
STEP_OPTIONAL = {'verify': list, 'audible': bool, 'ask_user': str, 'optional': bool}


def is_number(value):
    return type(value) in (int, float)


def shape(value, required, optional, where):
    """Problems with the fields of an object: missing, unknown, of the wrong type or blank."""
    if not isinstance(value, dict):
        return [f'{where}: must be an object']
    found = [f'{where}: missing field {name}' for name in required if name not in value]
    for name, item in value.items():
        kind = {**required, **optional}.get(name)
        if kind is None:
            found.append(f'{where}: unknown field {name}')
        elif type(item) is not kind or (kind is str and not item.strip()):
            found.append(f'{where}: {name} must be a non-empty {kind.__name__}')
    return found


# ---- arguments -------------------------------------------------------------------------------
def numbers(value, key=None, path='arguments'):
    """Yield (path, nearest key, number) for every number, at any depth."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield from numbers(item, name, f'{path}.{name}')
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from numbers(item, key, f'{path}[{index}]')
    elif is_number(value):
        yield path, key, value


def objects(value):
    if isinstance(value, dict):
        yield value
    for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from objects(item)


def check_call(step, where):
    """Problems of one tool call, judged by its arguments alone."""
    server, tool, arguments = step['server'], step['tool'], step['arguments']
    if (server, tool) not in TOOLS:
        return [f'{where}: {tool} on {server} is not in the reviewed tool list']
    found = [f'{where}: {tool} has no argument {name}' for name in arguments if name not in TOOLS[server, tool][1]]
    for path, key, value in numbers(arguments):
        if not math.isfinite(value):
            found.append(f'{where}: {path} is not finite')
        elif key in RULES:
            low, high = RULES[key]
            if not low <= value <= high:
                found.append(f'{where}: {path}={value} is outside {low:g} to {high:g}')
        elif key not in NEUTRAL:
            found.append(f'{where}: no safety rule for the number {path}')
    for item in objects(arguments):
        for key, value in item.items():
            if key in RULES and not is_number(value):
                found.append(f'{where}: {key} must be a number, not {value!r}')
        if item.get('scale', 'dB') != 'dB' or item.get('unit', 'ms') != 'ms':
            found.append(f'{where}: gains must be in dB and delays in ms, or the limits do not apply')
    if tool in SIGNALS:
        level = arguments.get('level_dbfs')
        if not is_number(level) or not level <= SIGNALS[tool]:
            found.append(f'{where}: {tool} needs an explicit level_dbfs of at most {SIGNALS[tool]}')
    if tool == 'audio_layout_apply' and not {'tweeter_highpass_hz', 'crossover_hz'} & set(arguments):
        found.append(f'{where}: state tweeter_highpass_hz (bi-amp) or crossover_hz (with a sub)')
    if tool == 'limiter_design':
        if arguments.get('driver_type') == 'tweeter' and 'tweeter_hpf_hz' not in arguments:
            found.append(f'{where}: a tweeter needs tweeter_hpf_hz')
        if arguments.get('enclosure') == 'ported' and not subsonic_ok(arguments.get('subsonic_hpf_hz'),
                                                                      arguments.get('ported_tuning_hz')):
            found.append(f'{where}: a ported box needs subsonic_hpf_hz of at least {SUBSONIC_SHARE} times its tuning')
    if tool == 'dsp_lint_check':
        try:
            found += [f'{where}: config: {text}' for text in check_config(arguments)]
        except (KeyError, TypeError, AttributeError, IndexError, ValueError) as error:
            found.append(f'{where}: config cannot be evaluated ({type(error).__name__}: {error})')
    return found


def subsonic_ok(corner, tuning):
    return is_number(corner) and is_number(tuning) and corner >= SUBSONIC_SHARE * tuning


def check_config(arguments):
    """Follow the pipeline of a CamillaDSP configuration: limiter last on every output, and the needed high-passes."""
    config, found = arguments['config'], []
    outputs = range(config['devices']['playback']['channels'])
    chain, mixed = {output: [] for output in outputs}, False
    for step in config['pipeline']:
        if step.get('bypassed'):
            found.append('a pipeline step is bypassed')
        if step['type'] == 'Mixer':
            chain, mixed = {output: [] for output in outputs}, True  # only filters behind the mixer belong to an output
        elif step['type'] == 'Filter':
            for channel in step['channels']:
                if mixed or channel in chain:
                    chain[channel] += [config['filters'][name] for name in step['names']]
        else:
            found.append(f"unknown pipeline step {step['type']}")

    def highpass(output):
        return max((f['parameters']['freq'] for f in chain[output]
                    if f['type'] == 'Biquad' and f['parameters']['type'] == 'Highpass'), default=0)
    for output in outputs:
        if not chain[output] or chain[output][-1]['type'] != 'Limiter':
            found.append(f'output {output} does not end in a limiter')
        elif not is_number(chain[output][-1]['parameters'].get('clip_limit')):
            found.append(f'output {output}: the limiter has no clip_limit')
    tweeters = arguments.get('tweeter_channels', [])
    if arguments.get('speaker_mode') == 'biamp' and not tweeters:
        found.append('bi-amp needs tweeter_channels')
    found += [f'tweeter output {c} has no high-pass of at least {TWEETER_HZ[0]} Hz'
              for c in tweeters if highpass(c) < TWEETER_HZ[0]]
    found += [f'ported output {c} has no sufficient subsonic high-pass' for c in arguments.get('ported_sub_channels', [])
              if not subsonic_ok(highpass(c), arguments.get('port_tuning_hz'))]
    return found


# ---- order -----------------------------------------------------------------------------------
def minimum_of(step, ending):
    """The lowest value that the verify entry for a result path accepts, or None without such an entry."""
    for item in step.get('verify', []):
        if str(item.get('path', '')).endswith(ending):
            value = item.get('equals', item.get('min'))
            return value if is_number(value) else None
    return None


def check_order(steps):
    """No sound before the protection was read back, and none while or after something else is still pending."""
    found = []
    stopped = limiter = volume = timer = tweeter_read = False
    tweeter = tuning = None
    subsonic = 0
    for step in steps:
        tool, arguments, where = step['tool'], step['arguments'], step['id']
        access = TOOLS.get((step['server'], tool), ('',))[0]
        if access == 'tune':
            limiter = tweeter_read = False  # it has to be read again
            subsonic = 0
            if not stopped:
                found.append(f'{where}: a DSP change stops playback, so call playback_stop first')
        if tool == 'playback_stop':
            stopped = True
        elif tool == 'audio_volume_set':
            volume = True
        elif tool == 'playback_sleep_timer_set':
            timer = bool(arguments.get('minutes'))
        elif tool in ('audio_layout_apply', 'audio_biamp_crossover_set'):
            tweeter = arguments.get('tweeter_highpass_hz', tweeter)
        elif tool == 'limiter_design' and arguments.get('enclosure') == 'ported':
            tuning = arguments.get('ported_tuning_hz')
        elif tool == 'dsp_status':
            limiter = minimum_of(step, 'protection.limiter_db') is not None
            tweeter_read = (minimum_of(step, 'crossover.tweeter_highpass_hz') or 0) >= TWEETER_HZ[0]
            subsonic = max(minimum_of(step, 'protection.mains_highpass_hz') or 0,
                           minimum_of(step, 'protection.sub_highpass_hz') or 0)
        if tool not in AUDIBLE:
            continue
        if not limiter:
            found.append(f'{where}: sound before dsp_status verified the limiter after the last DSP change')
        if tweeter is not None and not tweeter_read:
            found.append(f'{where}: sound before dsp_status verified the tweeter high-pass')
        if tuning is not None and not subsonic_ok(subsonic, tuning):
            found.append(f'{where}: sound before dsp_status verified the subsonic high-pass of the ported box')
        if tool == 'playback_play':
            stopped = False
            if not (volume and timer):
                found.append(f'{where}: set the volume and a sleep timer before playback_play')
        else:
            if not stopped:
                found.append(f'{where}: tones and sweeps are refused while music plays, so call playback_stop first')
            if step.get('audible') is not True or not step.get('ask_user'):
                found.append(f'{where}: a test signal needs audible: true and a question in ask_user')
            if str(arguments.get('speaker', '')).startswith('high_') and tweeter is None:
                found.append(f'{where}: a tweeter tone needs an earlier step that sets the tweeter high-pass')
    return found


# ---- files -----------------------------------------------------------------------------------
def check_verify(step, where):
    found = []
    for item in step.get('verify', []):
        tests = {'equals', 'min', 'max'} & set(item) if isinstance(item, dict) else ()
        if not tests or set(item) - tests != {'path', 'on_fail'} or not all(
                isinstance(item[k], str) and item[k].strip() for k in ('path', 'on_fail')):
            found.append(f'{where}: verify needs path, on_fail and one of equals, min and max')
            continue
        if any(not is_number(item[k]) for k in ('min', 'max') if k in item):
            found.append(f"{where}: verify {item['path']}: min and max must be numbers")
            continue
        if item['path'].endswith('limiter_db'):
            low, high = item.get('equals', item.get('min')), item.get('equals', item.get('max'))
            if not (is_number(low) and is_number(high) and LIMITER_DBFS[0] <= low <= high <= LIMITER_DBFS[1]):
                found.append(f'{where}: the limiter check must stay within {LIMITER_DBFS[0]} to {LIMITER_DBFS[1]} dBFS')
    return found


def check_workflow(workflow, name):
    """Every problem of one parsed workflow."""
    found = shape(workflow, FIELDS, {}, 'file')
    if found:
        return found
    steps = workflow['steps'] + workflow['undo']
    for index, step in enumerate(steps):
        found += shape(step, STEP_FIELDS, STEP_OPTIONAL, f'step {index + 1}')
    if found:
        return found
    if (workflow['schema'], workflow['schema_version']) != ('garage-audio/agent-workflow', 1):
        found.append('file: unknown schema or schema_version')
    if workflow['id'] != name:
        found.append('file: id must be the file name without .json')
    if workflow['mode'] != 'worker':
        found.append('file: mode must be worker; the 4-hour cap and the scene tools do not exist in legacy mode')
    if workflow['safety'] != SAFETY:
        found.append('file: safety must state the hard limits exactly')
    if not workflow['steps']:
        found.append('file: no steps')
    if workflow['servers'] != sorted({step['server'] for step in steps}):
        found.append('file: servers must list exactly the servers in use, sorted')
    if len({step['id'] for step in steps}) != len(steps):
        found.append('file: step ids must be unique')
    for step in steps:
        found += check_call(step, step['id']) + check_verify(step, step['id'])
        if workflow['read_only'] and TOOLS.get((step['server'], step['tool']), ('',))[0] != 'read':
            found.append(f"{step['id']}: {step['tool']} is not read-only")
    if any(step['tool'] in AUDIBLE for step in workflow['undo']):
        found.append('file: undo must not make a sound')
    return found + check_order(workflow['steps'])


def check_text(text, workflow):
    """Host values and credentials, in the raw text and in the decoded strings (an escape could hide one)."""
    both = text + '\n' + json.dumps(workflow, ensure_ascii=False)
    return [f'file: contains something like a {what}' for what, pattern in SECRETS.items() if pattern.search(both)]


def load(path):
    def unique(pairs):
        if len({key for key, _ in pairs}) != len(pairs):
            raise ValueError('duplicate key in an object')
        return dict(pairs)

    def constant(value):
        raise ValueError(f'{value} is not JSON')
    text = path.read_text(encoding='utf-8')
    return text, json.loads(text, object_pairs_hook=unique, parse_constant=constant)


# ---- the real servers ------------------------------------------------------------------------
def real_servers():
    """(check function, None), or (None, reason) outside a checkout."""
    if not (ROOT / 'garage_audio/capability_registry.py').is_file():
        return None, 'not in a Garage Audio checkout'
    sys.path.insert(0, str(ROOT))
    try:
        from garage_audio.capability_registry import REGISTRY
        from garage_audio.ops_mcp.schema import validate
        from garage_audio.ops_mcp.tools import BY_NAME
    except Exception as error:  # an old Python, for example
        return None, f'{type(error).__name__}: {error}'
    finally:
        sys.path.remove(str(ROOT))

    def check(step):
        server, tool = step['server'], step['tool']
        try:
            if server == MAIN:
                if tool not in REGISTRY.names():
                    return [f"{step['id']}: {tool} is not a tool of {server}"]
                access = REGISTRY.validate(tool, step['arguments'])[0].access_level
            else:
                if tool not in BY_NAME:
                    return [f"{step['id']}: {tool} is not a tool of {server}"]
                validate(BY_NAME[tool].schema, step['arguments'])
                access = BY_NAME[tool].access
        except Exception as error:
            return [f"{step['id']}: {tool} would be refused: {getattr(error, 'message', error)}"]
        listed = TOOLS.get((server, tool), ('',))[0]
        return [] if access == listed else [f"{step['id']}: {tool} is {access} on the server, but {listed} here"]
    return check, None


# ---- self-test -------------------------------------------------------------------------------
def self_test(workflows):
    """Make one unsafe edit at a time. Returns the edits that were NOT refused, and how many there were."""
    def step(workflow, identifier):
        return next(s for s in workflow['steps'] if s['id'] == identifier)

    def argument(identifier, *path):
        *parents, last, value = path

        def edit(workflow):
            target = step(workflow, identifier)['arguments']
            for key in parents:
                target = target[key]
            target[last] = value
        return edit

    def drop(identifier):
        return lambda w: w['steps'].remove(step(w, identifier))

    def drop_verify(identifier, index):
        return lambda w: step(w, identifier)['verify'].pop(index)
    morning, commissioning, driveway, nightly = (
        '01-morning-workshop-warmup', '02-safe-new-speaker-commissioning', '03-driveway-hangout-mode',
        '04-nightly-drift-health-audit')
    config = ('config', 'filters')
    edits = [
        ('EQ boost', morning, argument('save-scene', 'filters', 'mains', 0, 'gain', 3), 'outside'),
        ('number as text', morning, argument('save-scene', 'filters', 'mains', 0, 'gain', '3'), 'must be a number'),
        ('5-hour timer', driveway, argument('four-hour-timer', 'minutes', 300), 'outside'),
        ('timer cancelled before play', driveway, argument('four-hour-timer', 'minutes', 0), 'sleep timer'),
        ('5-hour scene', driveway, argument('save-scene', 'duration_minutes', 300), 'outside'),
        ('sub trim boost', driveway, argument('save-scene', 'sub_trim_db', 2), 'outside'),
        ('unknown argument', driveway, argument('play', 'force', True), 'no argument'),
        ('limiter not read back', driveway, drop('limiter-readback'), 'verified the limiter'),
        ('identify tone at -19 dBFS', commissioning, argument('identify-low-left', 'level_dbfs', -19), 'at most -20'),
        ('sweep at -11 dBFS', commissioning, argument('sweep-left', 'level_dbfs', -11), 'outside'),
        ('sweep without a level', commissioning, lambda w: step(w, 'sweep-left')['arguments'].pop('level_dbfs'), 'explicit'),
        ('tweeter high-pass at 799 Hz', commissioning, argument('apply-layout', 'tweeter_highpass_hz', 799), 'outside'),
        ('no tweeter high-pass', commissioning,
         lambda w: step(w, 'apply-layout')['arguments'].pop('tweeter_highpass_hz'), 'state tweeter_highpass_hz'),
        ('tweeter high-pass not read back', commissioning, drop_verify('protection-readback', 1), 'tweeter high-pass'),
        ('subsonic filter not read back', commissioning, drop_verify('protection-readback', 2), 'subsonic'),
        ('subsonic filter too low', commissioning, argument('plan-woofer-protection', 'subsonic_hpf_hz', 30), 'ported box'),
        ('speaker delay of 21 ms', commissioning,
         argument('tweeter-trim', 'speakers', 'high_left', 'delay_ms', 21), 'outside'),
        ('negative delay', commissioning, argument('tweeter-trim', 'speakers', 'high_left', 'delay_ms', -1), 'outside'),
        ('tone while music may play', commissioning, drop('stop-first'), 'playback_stop first'),
        ('limiter at 0 dBFS', nightly, argument('lint-reference', *config, 'limiter', 'parameters', 'clip_limit', 0),
         'outside'),
        ('output without a limiter', nightly,
         lambda w: step(w, 'lint-reference')['arguments']['config']['pipeline'][-1]['channels'].pop(), 'end in a limiter'),
        ('low tweeter filter in the config', nightly,
         argument('lint-reference', *config, 'tweeter_hp', 'parameters', 'freq', 500), 'tweeter output'),
        ('linear gain', nightly, argument('lint-reference', *config, 'headroom', 'parameters', 'scale', 'linear'), 'in dB'),
        ('write tool in a read-only audit', nightly,
         lambda w: step(w, 'diagnosis').update(server=MAIN, tool='playback_stop'), 'not read-only'),
        ('unreviewed tool', nightly, lambda w: step(w, 'diagnosis').update(tool='agent_ask'), 'reviewed tool list'),
        ('looser safety block', nightly, lambda w: w['safety'].update(max_play_minutes=600), 'hard limits'),
        ('private address', nightly, lambda w: w['notes'].append('at ' + '.'.join(('192', '0', '2', '10'))), 'IPv4'),
        ('credential', nightly, lambda w: w['notes'].append('Bearer ' + 'x' * 8), 'credential'),
    ]
    missed = []
    for label, name, edit, expected in edits:
        workflow = copy.deepcopy(workflows[name])
        edit(workflow)
        found = check_workflow(workflow, name) + check_text('', workflow)
        if not any(expected in problem for problem in found):
            missed.append(f'{label}: expected a problem with "{expected}", got {found}')
    return missed, len(edits)


def show(workflow):
    print(f"\n{workflow['title']} ({workflow['id']})\n  Ask: {workflow['prompt']}")
    for title in ('steps', 'undo'):
        if workflow[title]:
            print(f'  {title.capitalize()}:')
        for number, step in enumerate(workflow[title], 1):
            text = json.dumps(step['arguments'])
            text = text if len(text) <= 160 else text[:157] + '...'
            print(f"  {number:3}. {step['server']}: {step['tool']} {text}")
            for item in step.get('verify', []):
                tests = ', '.join(f'{k} {json.dumps(item[k])}' for k in ('equals', 'min', 'max') if k in item)
                print(f"         check {item['path']}: {tests}")
            if 'ask_user' in step:
                print(f"         AUDIBLE. Tell the user before, and ask: {step['ask_user']}")


def main():
    parser = argparse.ArgumentParser(description='Check the agent workflow examples. Offline; calls no tool.')
    parser.add_argument('--dry-run', action='store_true', help='also print every tool call, without calling anything')
    parser.add_argument('--self-test', action='store_true', help='also prove that unsafe edits are refused')
    args = parser.parse_args()
    paths = sorted(HERE.glob('*.json'))
    server_check, skipped = real_servers()
    failed, workflows = not paths, {}
    if not paths:
        print('FAIL  no workflow files found')
    for path in paths:
        try:
            text, workflow = load(path)
            problems = check_workflow(workflow, path.stem) + check_text(text, workflow)
            if server_check and not problems:
                problems = [p for step in workflow['steps'] + workflow['undo'] for p in server_check(step)]
        except (OSError, ValueError, RecursionError) as error:
            problems = [f'file: cannot be read: {error}']
        failed = failed or bool(problems)
        if problems:
            print(f'FAIL  {path.name}')
            print('\n'.join(f'      {problem}' for problem in problems))
        else:
            workflows[path.stem] = workflow
            print(f"PASS  {path.name}: {len(workflow['steps'])} steps, {len(workflow['undo'])} to undo")
    print('Checked against the schemas of the real servers.' if server_check
          else f'NOT checked against the schemas of the real servers: {skipped}.')
    if args.self_test and not failed:
        missed, count = self_test(workflows)
        failed = bool(missed)
        print(f'Self-test: {count - len(missed)} of {count} unsafe edits refused.')
        print(''.join(f'      {problem}\n' for problem in missed), end='')
    elif args.self_test:
        print('Self-test skipped: correct the files first.')
    if args.dry_run:
        for workflow in workflows.values():
            show(workflow)
        print('\nDry run: nothing was called and nothing was played.')
    print('FAILED' if failed else 'All workflows passed. No tool was called.')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
