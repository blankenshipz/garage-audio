#!/usr/bin/env python3
"""Offline contract check for Garage Audio MCP client configs and agent workflows.

Standard library only. It reads the tool registries in this checkout (the sources
scripts/check-mcp-docs.py uses), starts no server, opens no socket and reads no environment
variable. It is an advisory check run before a workflow is sent; it is NOT the server-side
enforcement and passing it does not make a change safe on real speakers.

It fails closed: a tool it has no offline rule for, a free-form object, an unknown key or a value it
cannot read is rejected.

Exit status: 0 valid, 2 invalid or unsafe.
"""
import argparse
import ast
import json
import math
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import enclosure_advisor, limiter_advisor, phase_advisor  # noqa: E402
from garage_audio.capability_registry import REGISTRY  # noqa: E402
from garage_audio.mcp_server import LEGACY_TOOLS  # noqa: E402
from garage_audio.ops_mcp.errors import OpsError  # noqa: E402
from garage_audio.ops_mcp.schema import validate  # noqa: E402
from garage_audio.ops_mcp.tools import TOOLS as OPS_TOOLS  # noqa: E402

EXIT_OK, EXIT_REJECTED = 0, 2
MAX_BYTES = 256 * 1024
MAX_DEPTH = 32
MAX_STEPS = 50

GARAGE, OPS, READ_ONLY = 'garage-audio', 'garage-audio-ops', 'garage-audio-read-only'

# Bounds this verifier applies. See the guide for which of them a server also enforces.
LIMITER_DBFS = (-12.0, -0.1)
PLAY_CAP_MINUTES = 240
DELAY_MS = (0.0, 20.0)
TWEETER_HPF_FLOOR_HZ = 800.0
SUBSONIC_FLOOR_HZ = 18.0
SUBSONIC_FB_RATIO = 0.75
MEASURE_PEAK_DBFS = -12.0

DRIVERS = ('subwoofer', 'woofer', 'midrange', 'tweeter', 'fullrange')
ENCLOSURES = ('sealed', 'ported', 'horn', 'open_baffle')

DURATION_KEYS = {'duration_minutes', 'max_play_minutes', 'play_minutes', 'minutes'}
DELAY_KEYS = {'delay_ms'}
TWEETER_KEYS = {'tweeter_highpass_hz', 'tweeter_hpf_hz', 'tweeter_hpf_floor_hz', 'tweeter_floor_hz',
                'requested_tweeter_hz', 'dsp_crossover_hz'}
BIAMP_KEYS = {'tweeter_highpass_hz', 'woofer_lowpass_hz', 'crossover_type'}
LIMITER_KEYS = {'limiter_dbfs', 'limiter_db', 'limiter_ceiling_db', 'limiter_ceiling_dbfs',
                'clip_limit'}
LEVEL_KEYS = {'level_dbfs', 'start_level_dbfs', 'identify_level_dbfs', 'measurement_level_dbfs'}
GAIN_KEY = re.compile(r'(^|_)(gain|boost|trim)($|_)')

# State-changing or audible tools this verifier has a rule for. Every other one is rejected.
REVIEWED = {
    GARAGE: {'dsp_eq_set', 'dsp_filters_apply', 'audio_biamp_crossover_set', 'audio_speaker_align_set',
             'dsp_revert', 'dsp_snapshot_save', 'dsp_snapshot_restore', 'measurement_start',
             'room_correction_apply', 'sleep_timer_set'},
    OPS: {'dsp_update_peq', 'dsp_set_crossover', 'dsp_set_channel_delay', 'dsp_set_channel_gain',
          'dsp_set_main_volume', 'dsp_snapshot_save', 'dsp_snapshot_restore', 'measure_level_check',
          'measure_sweep',
          'room_propose_peq', 'room_apply_correction', 'room_revert_correction'},
}
# Access levels that cannot make anything louder: schema and value rules apply, no review needed.
HARMLESS_ACCESS = {'read', 'silence', 'stop'}

# Ranges the ops schemas describe in prose but do not declare as minimum/maximum.
OPS_RANGES = {
    'dsp_set_crossover': {'frequency_hz': (40, 160), 'mains_highpass_hz': (40, 160),
                          'sub_lowpass_hz': (40, 200), 'tweeter_highpass_hz': (800, 8000),
                          'woofer_lowpass_hz': (400, 8000)},
    'dsp_set_channel_gain': {'gain_db': (-24, 0)},
    # The default limits.volume_ceiling_db; an operator may configure up to 0.
    'dsp_set_main_volume': {'volume_db': (-100, -10)},
}
EQ_RANGES = {'gain': (-12, 0), 'q': (0.4, 10), 'freq': (20, 16000)}
# Speaker roles of audio_config.LAYOUTS that name one kind of driver.
CHANNEL_DRIVERS = ((re.compile(r'high_(left|right)'), 'tweeter'), (re.compile(r'sub(_\d+)?'), 'subwoofer'))


def remote_tools():
    """TOOLS of garage_audio/remote_mcp.py, parsed: importing it needs the MCP SDK."""
    tree = ast.parse((ROOT / 'garage_audio/remote_mcp.py').read_text(encoding='utf-8'))
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == 'TOOLS' for t in statement.targets):
            return set(ast.literal_eval(statement.value))
    raise ValueError('garage_audio/remote_mcp.py: no TOOLS assignment found')


def discover():
    """{server name: {tool name: (access or None, input schema or None)}} from the live code."""
    registry = {name: (REGISTRY.get(name).access_level, REGISTRY.get(name).input_schema)
                for name in REGISTRY.names()}
    garage = dict(registry)
    for name in LEGACY_TOOLS:
        garage.setdefault(name, (None, None))
    status = remote_tools()
    empty = {'type': 'object', 'properties': {}, 'additionalProperties': False}
    for name in status & set(garage):
        if garage[name][1] is None:
            garage[name] = ('read', empty)
    read_only = {name: entry for name, entry in registry.items() if entry[0] == 'read'}
    read_only.update({name: ('read', empty) for name in status})
    ops = {tool.name: (tool.access, tool.schema) for tool in OPS_TOOLS}
    return {GARAGE: garage, OPS: ops, READ_ONLY: read_only}


def is_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return isinstance(value, int) or math.isfinite(value)


def subsonic_floor(tuning_hz):
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_FB_RATIO * tuning_hz)


def structure_problems(value):
    """Depth, non-finite numbers and non-JSON types anywhere in the document. Iterative on purpose."""
    stack = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if depth > MAX_DEPTH:
            return [f'nested more than {MAX_DEPTH} levels']
        if isinstance(item, dict):
            if not all(isinstance(key, str) for key in item):
                return ['object keys must be strings']
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)
        elif isinstance(item, float) and not math.isfinite(item):
            return ['numbers must be finite']
        elif not (item is None or isinstance(item, (str, int, float))):
            return [f'unsupported value type {type(item).__name__}']
    return []


def _in_range(path, value, low, high, unit=''):
    if not is_number(value):
        return [f'{path}: must be a finite number']
    if not low <= value <= high:
        return [f'{path}: {value} is outside [{low}, {high}]{unit}']
    return []


def value_problems(value, access, path='arguments'):
    """Safety rules by parameter name, applied to every object at any depth."""
    problems = []
    if isinstance(value, list):
        for i, item in enumerate(value):
            problems += value_problems(item, access, f'{path}[{i}]')
    if not isinstance(value, dict):
        return problems
    changes = access not in ('read', 'silence', 'stop')
    for key, item in value.items():
        here, name = f'{path}.{key}', key.lower()
        if name in DURATION_KEYS:
            problems += _in_range(here, item, 0, PLAY_CAP_MINUTES, ' minutes (4-hour play cap)')
        elif name in DELAY_KEYS:
            problems += _in_range(here, item, *DELAY_MS, ' ms')
        elif name in TWEETER_KEYS:
            if not is_number(item) or item < TWEETER_HPF_FLOOR_HZ:
                problems.append(f'{here}: tweeter high-pass must be a number >= {TWEETER_HPF_FLOOR_HZ:g} Hz')
        elif name in LIMITER_KEYS:
            problems += _in_range(here, item, *LIMITER_DBFS, ' dBFS')
        elif changes and name in LEVEL_KEYS:
            if not is_number(item) or item > MEASURE_PEAK_DBFS:
                problems.append(f'{here}: signal peak must be a number <= {MEASURE_PEAK_DBFS:g} dBFS')
        elif changes and (GAIN_KEY.search(name) or name == 'bass_shelf_db'):
            if not is_number(item):
                problems.append(f'{here}: must be a finite number')
            elif item > 0:
                problems.append(f'{here}: positive gain or boost ({item} dB) is not allowed; cut only')
        problems += value_problems(item, access, here)
    return problems


def free_form_problems(schema, value, path='arguments'):
    """Objects whose schema admits unknown keys cannot be judged offline, so they are refused."""
    forms = [schema] + [b for key in ('anyOf', 'oneOf', 'allOf') for b in schema.get(key, [])]
    problems = []
    if isinstance(value, dict):
        closed = [s for s in forms if s.get('additionalProperties') is False]
        if not closed:
            return [f'{path}: free-form object; its keys cannot be verified offline']
        for key, item in value.items():
            child = next((s['properties'][key] for s in closed if key in s.get('properties', {})), None)
            if child is None:
                problems.append(f'{path}: unknown field {key!r}')
            else:
                problems += free_form_problems(child, item, f'{path}.{key}')
    elif isinstance(value, list):
        child = next((s['items'] for s in forms if 'items' in s), {})
        for i, item in enumerate(value):
            problems += free_form_problems(child, item, f'{path}[{i}]')
    return problems


def filter_problems(arguments):
    """dsp_update_peq declares no numeric bounds, so apply the EQ limits of the other EQ tools."""
    entries = [('arguments', arguments)]
    if isinstance(arguments.get('filters'), list):
        entries += [(f'arguments.filters[{i}]', f) for i, f in enumerate(arguments['filters'])]
    problems = []
    for path, entry in entries:
        if isinstance(entry, dict):
            for key, (low, high) in EQ_RANGES.items():
                if key in entry:
                    problems += _in_range(f'{path}.{key}', entry[key], low, high)
    return problems


def ported_problems(block, path, tuning_key='ported_tuning_hz'):
    tuning, hpf = block.get(tuning_key), block.get('subsonic_hpf_hz')
    if not is_number(tuning) or tuning <= 0:
        return [f'{path}: a ported enclosure needs a positive {tuning_key}']
    floor = subsonic_floor(tuning)
    if not is_number(hpf) or hpf < floor:
        return [f'{path}: a ported enclosure needs subsonic_hpf_hz >= {floor:g} Hz']
    return []


def tweeter_problems(block, key, path):
    value = block.get(key)
    if not is_number(value) or value < TWEETER_HPF_FLOOR_HZ:
        return [f'{path}: a tweeter needs {key} >= {TWEETER_HPF_FLOOR_HZ:g} Hz']
    return []


def _preset(presets, name):
    return presets.get(name, {}) if isinstance(name, str) else {}


def limiter_problems(arguments):
    """The limiter tools: an explicit argument wins over the driver preset, as in limiter_advisor."""
    preset = _preset(limiter_advisor.DRIVER_PRESETS, arguments.get('driver_preset'))
    problems = []
    if arguments.get('driver_type', preset.get('driver_type')) == 'tweeter':
        problems += tweeter_problems(arguments, 'tweeter_hpf_hz', 'arguments')
    if arguments.get('enclosure', preset.get('enclosure')) == 'ported':
        problems += ported_problems(arguments, 'arguments')
    elif 'ported_tuning_hz' in arguments:
        problems.append('arguments.ported_tuning_hz: only valid with a ported enclosure')
    return problems


def enclosure_problems(arguments):
    """enclosure_design: ported when stated, when the preset is, or when a port tuning is given."""
    preset = _preset(enclosure_advisor.DRIVER_PRESETS, arguments.get('preset'))
    if arguments.get('alignment', preset.get('alignment')) == 'ported' or 'fb_hz' in arguments:
        return ported_problems(arguments, 'arguments', 'fb_hz')
    return []


def phase_problems(arguments):
    """phase_crossover_align: crossover_hz stands in for tweeter_hpf_hz only with a stated crossover filter.

    With crossover_topology "none" the tool applies no filter, and for a bi-amp pair the topology has no default."""
    problems = [f'arguments.{key}: a trim must be a number <= 0 dB; cut only' for key in ('level_a_db', 'level_b_db')
                if key in arguments and (not is_number(arguments[key]) or arguments[key] > 0)]
    if arguments.get('pair') == 'biamp':
        filtered = arguments.get('crossover_topology') in [t for t in phase_advisor.TOPOLOGIES if t != 'none']
        key = 'crossover_hz' if filtered and 'tweeter_hpf_hz' not in arguments else 'tweeter_hpf_hz'
        problems += tweeter_problems(arguments, key, 'arguments')
    return problems


def channel_names(value):
    """Every object key and every "channel" value: the places where a tool names a speaker."""
    names, stack = set(), [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            names.update(item)
            if isinstance(item.get('channel'), str):
                names.add(item['channel'])
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return names


def undeclared_driver_problems(arguments, speaker):
    """A step aimed at a tweeter or a subwoofer needs that driver, and so its high-pass, declared."""
    drivers = speaker.get('drivers') if isinstance(speaker, dict) else None
    drivers = drivers if isinstance(drivers, list) else []
    return [f'arguments: {name} is a {driver}, which the "speaker" block does not declare'
            for name in sorted(channel_names(arguments))
            for pattern, driver in CHANNEL_DRIVERS if pattern.fullmatch(name) and driver not in drivers]


def speaker_problems(speaker):
    """The workflow's own statement of what it drives, used to find a missing high-pass."""
    allowed = {'drivers', 'enclosure', 'ported_tuning_hz', 'subsonic_hpf_hz', 'tweeter_highpass_hz',
               'limiter_dbfs'}
    if not isinstance(speaker, dict):
        return ['speaker: must be an object']
    problems = [f'speaker: unknown field {key!r}' for key in sorted(set(speaker) - allowed)]
    drivers = speaker.get('drivers')
    if not (isinstance(drivers, list) and drivers and all(d in DRIVERS for d in drivers)):
        return problems + [f'speaker.drivers: must be a non-empty list from {list(DRIVERS)}']
    if 'tweeter' in drivers:
        problems += tweeter_problems(speaker, 'tweeter_highpass_hz', 'speaker')
    enclosure = speaker.get('enclosure')
    if ('enclosure' in speaker or set(drivers) - {'tweeter', 'midrange'}) and enclosure not in ENCLOSURES:
        problems.append(f'speaker.enclosure: must be one of {list(ENCLOSURES)}')
    if enclosure == 'ported':
        problems += ported_problems(speaker, 'speaker')
    elif 'ported_tuning_hz' in speaker:
        problems.append('speaker.ported_tuning_hz: only valid with enclosure "ported"')
    for key in ('ported_tuning_hz', 'subsonic_hpf_hz'):
        if key in speaker and (not is_number(speaker[key]) or speaker[key] <= 0):
            problems.append(f'speaker.{key}: must be a positive number')
    return problems + value_problems(speaker, 'read', 'speaker')


def step_problems(step, servers, speaker):
    if not isinstance(step, dict):
        return ['must be an object']
    problems = [f'unknown field {key!r}' for key in sorted(set(step) - {'server', 'tool', 'arguments', 'note'})]
    server, tool, arguments = step.get('server'), step.get('tool'), step.get('arguments', {})
    if not isinstance(server, str) or server not in servers:
        return problems + [f'unknown server {server!r}; known: {sorted(servers)}']
    if not isinstance(tool, str) or tool not in servers[server]:
        return problems + [f'unknown tool {tool!r} on server {server}']
    access, schema = servers[server][tool]
    if not isinstance(arguments, dict):
        return problems + ['arguments must be an object']
    problems += value_problems(arguments, access)
    if schema is None:
        return problems + [f'{tool}: its input schema cannot be read offline, so it is not verified']
    try:
        validate(schema, arguments, 'arguments')
    except OpsError as error:
        problems.append(f'{tool}: {error}')
    problems += free_form_problems(schema, arguments)
    if access not in HARMLESS_ACCESS:
        if tool not in REVIEWED.get(server, ()):
            problems.append(f'{tool}: no offline safety rule for this {access} tool, so it is rejected')
        elif access != 'local' and speaker is None:
            problems.append(f'{tool}: changes or plays sound, so the workflow needs a "speaker" block')
        elif access != 'local':
            problems += undeclared_driver_problems(arguments, speaker)
    if (server, tool) == (GARAGE, 'audio_biamp_crossover_set') or (
            (server, tool) == (OPS, 'dsp_set_crossover') and BIAMP_KEYS & set(arguments)):
        drivers = speaker.get('drivers') if isinstance(speaker, dict) else None
        if not (isinstance(drivers, list) and 'tweeter' in drivers):
            problems.append(f'{tool}: a bi-amp crossover needs a declared tweeter with its high-pass '
                            'in the "speaker" block')
    if tool == 'passive_crossover_network':
        problems += tweeter_problems(arguments, 'crossover_hz', 'arguments')
    if tool == 'dsp_update_peq':
        problems += filter_problems(arguments)
    for key, (low, high) in (OPS_RANGES.get(tool, {}) if server == OPS else {}).items():
        if key in arguments:
            problems += _in_range(f'arguments.{key}', arguments[key], low, high)
    if tool in ('limiter_design', 'limiter_simulate'):
        problems += limiter_problems(arguments)
    if tool == 'enclosure_design':
        problems += enclosure_problems(arguments)
    if tool == 'phase_crossover_align':
        problems += phase_problems(arguments)
    if tool == 'room_propose_peq' and 'max_boost_db' not in arguments:
        problems.append('room_propose_peq: needs max_boost_db 0; left out, a server outside worker mode uses its '
                        'configured boost limit')
    return problems


def check_workflow(workflow, servers=None):
    """Problems of a parsed workflow; an empty list means it passed."""
    problems = structure_problems(workflow)
    if problems:
        return problems
    if not isinstance(workflow, dict):
        return ['the workflow must be an object']
    servers = servers or discover()
    allowed = {'name', 'description', 'speaker', 'steps'}
    problems = [f'unknown field {key!r}' for key in sorted(set(workflow) - allowed)]
    if 'speaker' in workflow:
        problems += speaker_problems(workflow['speaker'])
    steps = workflow.get('steps')
    if not (isinstance(steps, list) and 0 < len(steps) <= MAX_STEPS):
        return problems + [f'steps: must be a list of 1 to {MAX_STEPS} steps']
    for i, step in enumerate(steps):
        problems += [f'steps[{i}]: {p}' for p in step_problems(step, servers, workflow.get('speaker'))]
    return problems


# ----- client configurations -----

SERVER_NAMES = (GARAGE, OPS, READ_ONLY, 'garage-audio-ops-read-only')
OPENCODE_SCHEMA = 'https://opencode.ai/config.json'
ENTRY_KEYS = {'type', 'command', 'args', 'env', 'environment', 'url', 'headers', 'oauth'}
PLACEHOLDER = re.compile(r'(YOUR_[A-Z0-9_]*TOKEN|<(?:YOUR_)?(?:BEARER_)?(?:TOKEN|HOST|USER|CONTAINER)>'
                         r'|<(?:your-|audio-)?(?:token|host|user|container)>'
                         r'|\$\{[A-Z][A-Z0-9_]*\}|\{env:[A-Z][A-Z0-9_]*\})')
CONTAINERS = {'garage-audio-dashboard', 'garage-audio-next-dashboard'}
# The only paths and programs a shareable template may name.
_DIR = r'/absolute/path/to/(?:garage-audio/)?'
SCRIPT_PATH = re.compile(_DIR + r'scripts/dashboard-mcp')
PYTHON = re.compile(rf'(?:{_DIR}(?:\.venv/bin/)?)?python3?')
OPS_CONFIG = re.compile(_DIR + r'ops(?:-mcp|-read-only)?\.json')
SECRET_NAME = re.compile(r'TOKEN|SECRET|PASSWORD|API_?KEY|AUTH', re.I)
SECRET_FLAG = re.compile(r'^--?(token|password|secret|api-key)(=|$)', re.I)
STDIO_ENV = {'GARAGE_HOST', 'GARAGE_MCP_CONTAINER', 'AUTH_HEADER'}
DOC_HOST = re.compile(r'(127\.0\.0\.1|localhost|192\.0\.2\.\d{1,3}|([a-z0-9-]+\.)*example(\.(local|com|net|org))?)\Z')
HOME_PATH = re.compile(r'/(?:home|Users)/(?![<$])')
IPV4 = re.compile(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])')


def _bearer(value):
    """The placeholder of a "Bearer <placeholder>" value, else None."""
    if isinstance(value, str) and value.startswith('Bearer ') and PLACEHOLDER.fullmatch(value[7:]):
        return value[7:]
    return None


def url_problems(url):
    if not isinstance(url, str):
        return ['url must be a string']
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises on a bad port
    except ValueError:
        return ['url cannot be parsed']
    if parts.scheme not in ('http', 'https') or parts.path != '/mcp':
        return ['url must be http(s) and end in /mcp']
    if parts.username is not None or parts.query or parts.fragment:
        return ['url must not carry credentials, a query or a fragment']
    host = parts.hostname or ''
    if not DOC_HOST.match(host):
        return ['url host must be a placeholder (192.0.2.x, *.example.local or loopback)']
    if parts.scheme == 'http' and host not in ('127.0.0.1', 'localhost'):
        return ['plain http is only for loopback: use https or an SSH tunnel']
    return []


def endpoint(url):
    """One spelling per listener: no scheme, lower-case host, explicit port, localhost as 127.0.0.1."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return url
    host = parts.hostname or ''
    if port is None:
        port = 443 if parts.scheme == 'https' else 80
    return f"{'127.0.0.1' if host == 'localhost' else host}:{port}{parts.path}"


def credential_name(placeholder):
    """${NAME} and {env:NAME} are two client spellings of one variable."""
    return re.sub(r'^(\$\{|\{env:)|\}$', '', placeholder)


def _strings(entry):
    stack = [entry]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, str):
            yield item


def ops_stdio_config(command, args):
    """The --config path of exactly the documented launch forms, else None: no extra argument can carry a secret."""
    run = ['-m', 'garage_audio.ops_mcp', '--config']
    words = [command, *args]
    if command == 'ssh':
        if len(args) < 2 or args[:-2] not in ([], ['-T'], ['-T', '-o', 'BatchMode=yes']):
            return None
        user, _, address = args[-2].rpartition('@')
        if not ((PLACEHOLDER.fullmatch(address) or DOC_HOST.match(address))
                and (user in ('', 'user') or PLACEHOLDER.fullmatch(user))):
            return None
        words = args[-1].split()
        if words[:1] == ['exec']:
            words = words[1:]
    if len(words) == 5 and PYTHON.fullmatch(words[0]) and words[1:4] == run and OPS_CONFIG.fullmatch(words[4]):
        return words[4]
    return None


def entry_problems(name, entry):
    """(problems, credential placeholder or None, identity used to separate read-only entries)."""
    if not isinstance(entry, dict):
        return ['must be an object'], None, None
    problems = [f'unknown field {key!r}' for key in sorted(set(entry) - ENTRY_KEYS)]
    if name not in SERVER_NAMES:
        problems.append(f'unknown server name; known: {list(SERVER_NAMES)}')
    for text in _strings(entry):
        if any(not (ip == '127.0.0.1' or ip.startswith('192.0.2.')) for ip in IPV4.findall(text)):
            problems.append('contains an IP address that is not a documentation placeholder')
        if 'Bearer ' in text and not PLACEHOLDER.fullmatch(text.split('Bearer ', 1)[1]):
            problems.append('contains a bearer value that is not a placeholder (possible secret leak)')
        if HOME_PATH.search(text):
            problems.append('contains a home directory path; use /absolute/path/to/...')
    if entry.get('oauth', False) is not False:
        problems.append('oauth must be false or absent: a template carries no OAuth client settings')
    if ('url' in entry) == ('command' in entry):
        return problems + ['needs exactly one of url (HTTP) or command (stdio)'], None, None
    if 'env' in entry and 'environment' in entry:
        return problems + ['has both env and environment: one could hide a value in the other, so use one'], None, None
    env = entry.get('env', entry.get('environment', {}))
    if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
        return problems + ['env (or environment) must map names to strings'], None, None
    for key, value in env.items():
        if key not in STDIO_ENV:
            problems.append(f'unexpected environment variable {key!r}')
        if SECRET_NAME.search(key) and not (PLACEHOLDER.fullmatch(value) or _bearer(value)):
            problems.append(f'{key}: not a placeholder (possible secret leak)')
    container = env.get('GARAGE_MCP_CONTAINER')
    if container is not None and not (container in CONTAINERS or PLACEHOLDER.fullmatch(container)):
        problems.append('GARAGE_MCP_CONTAINER must be a documented container name or a placeholder')
    if 'GARAGE_HOST' in env:
        user, _, host = env['GARAGE_HOST'].rpartition('@')
        if not ((user in ('', 'user', '<user>') or PLACEHOLDER.fullmatch(user))
                and (DOC_HOST.match(host) or PLACEHOLDER.fullmatch(host))):
            problems.append('GARAGE_HOST must be a placeholder')
    token = None
    if 'url' in entry:
        if entry.get('type') not in (None, 'http', 'remote', 'streamable-http'):
            problems.append('type does not match an HTTP transport')
        problems += url_problems(entry['url'])
        if 'args' in entry:
            problems.append('an HTTP entry takes no args')
        headers = entry.get('headers')
        if not isinstance(headers, dict) or set(headers) != {'Authorization'}:
            problems.append('needs headers with exactly an Authorization entry')
        else:
            token = _bearer(headers['Authorization'])
            if token is None:
                problems.append('Authorization must be "Bearer " followed by a placeholder')
        identity = endpoint(entry['url']) if isinstance(entry['url'], str) else None
    else:
        if entry.get('type') not in (None, 'stdio', 'local'):
            problems.append('type does not match a stdio transport')
        if 'headers' in entry:
            problems.append('a stdio entry takes no headers')
        command, args = entry['command'], entry.get('args', [])
        if isinstance(command, list):
            command, args = (command[0] if command else ''), command[1:] + (args if isinstance(args, list) else [None])
        if not isinstance(command, str) or not command or not isinstance(args, list) \
                or not all(isinstance(a, str) for a in args):
            return problems + ['command must be a program and args a list of strings'], None, None
        if any(SECRET_FLAG.match(a) for a in args):
            problems.append('a secret must not be passed as an argument')
        identity = ' '.join([command, *args])
        if command == 'npx' and 'mcp-remote' in args:
            urls = [a for a in args if a.startswith(('http://', 'https://'))]
            if len(urls) != 1:
                problems.append('the mcp-remote bridge needs exactly one url')
            else:
                problems += url_problems(urls[0])
                identity = endpoint(urls[0])
            if args != ['-y', 'mcp-remote', *urls, '--header', 'Authorization:${AUTH_HEADER}']:
                problems.append('the bridge takes exactly -y mcp-remote URL --header Authorization:${AUTH_HEADER}')
            token = _bearer(env.get('AUTH_HEADER'))
            if token is None:
                problems.append('AUTH_HEADER must be "Bearer " followed by a placeholder')
        elif name == GARAGE:
            if command != 'sh' or len(args) != 1 or not SCRIPT_PATH.fullmatch(args[0]):
                problems.append('stdio garage-audio runs sh /absolute/path/to/.../scripts/dashboard-mcp')
            if 'GARAGE_HOST' not in env:
                problems.append('stdio garage-audio needs GARAGE_HOST')
        elif name.startswith(OPS):
            # The configuration file decides what Ops MCP may do, however it is started.
            identity = ops_stdio_config(command, args)
            if identity is None:
                problems.append('stdio ops runs python -m garage_audio.ops_mcp --config PATH')
        elif name == READ_ONLY:
            problems.append('garage-audio has no read-only stdio mode; use the Remote MCP over HTTPS')
    return problems, token, identity


def check_client_config(config):
    problems = structure_problems(config)
    if problems:
        return problems
    if not isinstance(config, dict):
        return ['the configuration must be an object']
    if set(config) == {'mcpServers'}:
        entries = config['mcpServers']
    elif set(config) <= {'$schema', 'mcp'} and isinstance(config.get('mcp'), dict) \
            and config.get('$schema', OPENCODE_SCHEMA) == OPENCODE_SCHEMA \
            and set(config['mcp']) == {'servers'}:
        entries = config['mcp']['servers']
    else:
        return ['expected only "mcpServers", or "mcp": {"servers"} (OpenCode)']
    if not isinstance(entries, dict) or not entries:
        return ['the server list must be a non-empty object']
    results = {name: entry_problems(name, entry) for name, entry in entries.items()}
    problems = [f'{name}: {p}' for name, (found, _, _) in results.items() for p in found]
    for name, (_, token, identity) in results.items():
        if not name.endswith('-read-only'):
            continue
        if token is not None and 'READ_ONLY' not in token:
            problems.append(f'{name}: a read-only entry needs its own placeholder containing READ_ONLY')
        for other, (_, other_token, other_identity) in results.items():
            if other == name:
                continue
            if token and other_token and credential_name(token) == credential_name(other_token):
                problems.append(f'{name}: shares a credential with {other}')
            if identity is not None and identity == other_identity:
                problems.append(f'{name}: points at the same endpoint or configuration as {other}')
    return problems


def _http(url, token):
    return {'url': url, 'headers': {'Authorization': f'Bearer {token}'}}


_SSH_STDIO = {'command': 'sh', 'args': ['/absolute/path/to/garage-audio/scripts/dashboard-mcp'],
              'env': {'GARAGE_HOST': 'user@garage-audio.example.local',
                      'GARAGE_MCP_CONTAINER': 'garage-audio-dashboard'}}
SAMPLE_CLIENT_CONFIGS = {
    'claude-desktop': {'mcpServers': {GARAGE: _SSH_STDIO}},
    'claude-desktop-http': {'mcpServers': {GARAGE: {
        'command': 'npx', 'args': ['-y', 'mcp-remote', 'https://garage-audio.example.local/mcp', '--header',
                                   'Authorization:${AUTH_HEADER}'],
        'env': {'AUTH_HEADER': 'Bearer YOUR_API_TOKEN'}}}},
    'cursor': {'mcpServers': {GARAGE: _http('http://127.0.0.1:8770/mcp', 'YOUR_API_TOKEN')}},
    'opencode': {'$schema': 'https://opencode.ai/config.json', 'mcp': {'servers': {
        GARAGE: {'type': 'remote', 'oauth': False,
                 **_http('http://127.0.0.1:8770/mcp', 'YOUR_API_TOKEN')}}}},
    'generic-stdio': {'mcpServers': {OPS: {
        'command': 'python3', 'args': ['-m', 'garage_audio.ops_mcp', '--config', '/absolute/path/to/ops.json']}}},
    'generic-http': {'mcpServers': {
        OPS: _http('https://192.0.2.10:8766/mcp', 'YOUR_API_TOKEN'),
        READ_ONLY: _http('https://garage-audio.example.local/mcp', 'YOUR_READ_ONLY_API_TOKEN')}},
}

# ----- preset workflows -----

_SPEAKER = {'drivers': ['woofer', 'tweeter'], 'enclosure': 'sealed', 'tweeter_highpass_hz': 2500,
            'limiter_dbfs': -3.0}


def _step(tool, arguments=None, server=GARAGE):
    return {'server': server, 'tool': tool, 'arguments': arguments or {}}


def _eq(gain):
    return _step('dsp_eq_set', {'channel': 'left',
                                'filters': [{'type': 'Peaking', 'freq': 110, 'q': 2.0, 'gain': gain}]})


PRESETS = {
    'preflight': {'name': 'preflight', 'description': 'Read-only health check before any change.',
                  'steps': [_step('health_check'), _step('dsp_status'), _step('get_status', server=OPS)]},
    'cut-only-eq': {
        'name': 'cut-only-eq', 'description': 'Preflight, sweep, snapshot, one cut, verify, undo.',
        'speaker': _SPEAKER,
        'steps': [_step('health_check'), _step('dsp_status'),
                  _step('measurement_start', {'channel': 'left', 'level_dbfs': -30}),
                  _step('measurement_status'),
                  _step('dsp_snapshot_save', {'name': 'before-eq'}),
                  _eq(-3.0), _step('dsp_status'), _step('dsp_revert')]},
    'unsafe-boost': {'name': 'unsafe-boost', 'description': 'Rejected: a positive EQ boost.',
                     'speaker': _SPEAKER, 'steps': [_step('dsp_status'), _eq(6.0)]},
    'unknown-tool': {'name': 'unknown-tool', 'description': 'Rejected: a tool no server has.',
                     'steps': [_step('speaker_overdrive')]},
}


# ----- command line -----

def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate key {key!r}')
        result[key] = value
    return result


def _no_constant(text):
    raise ValueError(f'{text} is not a JSON number')


def load_json(path):
    """Parse a file strictly; ValueError for anything doubtful."""
    try:
        path = Path(path)
        if not path.is_file():
            raise ValueError('not a readable file')
        with path.open('rb') as handle:
            data = handle.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError(f'larger than {MAX_BYTES} bytes')
        return json.loads(data.decode('utf-8'), object_pairs_hook=_unique_keys, parse_constant=_no_constant)
    except OSError:
        raise ValueError('cannot be read') from None
    except RecursionError:
        raise ValueError('nested too deeply') from None


def _report(subject, problems, as_json):
    if as_json:
        print(json.dumps({'subject': subject, 'ok': not problems, 'problems': problems}, indent=2))
    else:
        print(f"{'PASS' if not problems else 'REJECTED'}: {subject}")
        for problem in problems:
            print(f'  - {problem}')
    return EXIT_REJECTED if problems else EXIT_OK


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Offline contract check; not server-side enforcement. '
                    'With no option, checks the built-in sample client configs.')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--preset', choices=sorted(PRESETS))
    group.add_argument('--list-presets', action='store_true')
    group.add_argument('--workflow', metavar='PATH', help='check a JSON workflow')
    group.add_argument('--client-config', metavar='PATH', help='check a shareable (placeholder) client config')
    parser.add_argument('--json', action='store_true', help='machine-readable output')
    args = parser.parse_args(argv)
    if args.list_presets:
        if args.json:
            print(json.dumps({name: p['description'] for name, p in PRESETS.items()}, indent=2))
        else:
            for name, preset in PRESETS.items():
                print(f"{name}: {preset['description']}")
        return EXIT_OK
    try:
        if args.preset:
            return _report(f'preset {args.preset}', check_workflow(PRESETS[args.preset]), args.json)
        if args.workflow is not None:
            return _report('workflow', check_workflow(load_json(args.workflow)), args.json)
        if args.client_config is not None:
            return _report('client config', check_client_config(load_json(args.client_config)), args.json)
        problems = [f'{name}: {p}' for name, config in SAMPLE_CLIENT_CONFIGS.items()
                    for p in check_client_config(config)]
        return _report('sample client configs', problems, args.json)
    except Exception as error:  # fail closed: any surprise is a rejection, never a pass
        return _report('input', [f'{type(error).__name__}: {error}'], args.json)


if __name__ == '__main__':
    sys.exit(main())
