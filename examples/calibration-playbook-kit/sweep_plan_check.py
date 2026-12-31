#!/usr/bin/env python3
"""Check a garage's sweep plan, and generate its 5 microphone positions and a safe measurement configuration.

    python3 examples/calibration-playbook-kit/sweep_plan_check.py --list
    python3 examples/calibration-playbook-kit/sweep_plan_check.py --garage standard_2car_workbench_2_1
    python3 examples/calibration-playbook-kit/sweep_plan_check.py --garage compact_1car_shop_stereo --json
    python3 examples/calibration-playbook-kit/sweep_plan_check.py --input my_garage.json --emit-yaml

Standard library and this repository only. It plays and records nothing, opens no device, uses no network, writes no
file and applies nothing.

Input: ``{"garages": {NAME: PROFILE, ...}}`` as in sample_garages.json (--garage chooses one; with a single profile it
can be left out), or one PROFILE as the whole file. A NAME has letters, digits, ``_`` and ``-``. Fields of a PROFILE:

  room                  required: {width_m, length_m, height_m}
  speaker_mode          required: "stereo", "2.1" or "biamp"
  sweep_dbfs            required: peak level of the measurement sweep
  identify_dbfs         required: peak level of the channel identify tone
  limiter_dbfs          ceiling of the output limiters; null or missing is a failed check
  tweeter_hpf_hz        tweeter high-pass; null or missing is a failed check with "biamp"
  sub                   required: {enclosure: "sealed" | "ported" | "none", port_tune_hz, subsonic_hpf_hz}. It describes
                        what plays the lowest octaves: the subwoofer of a 2.1 system, otherwise the main speakers or
                        woofers. "ported" needs port_tune_hz; "none" (nothing below 80 Hz) is not possible with "2.1"
  mic_orientation_deg   required: 90 (points at the ceiling, room sweep) or 0 (points at the speaker)
  mic_calibration_file  required: "90deg" or "0deg", the direction the calibration file was made for
  biamp                 optional: must agree with speaker_mode
  sub_delay_ms          optional: delay of the sub, used in the configuration of a "2.1" system
  play_cap_min          optional: longest playback in minutes
  dac_channels          optional: the roles in the order of the DAC channels, from channel 0
  description, mic, door_state ("open" | "closed"), car_parked (true | false)      optional, for the report

Hard limits, as in garage_audio/agent_policy_engine.py: sweep <= -12 dBFS, identify <= -20 dBFS, bi-amp tweeter
high-pass >= 800 Hz, ported subsonic high-pass >= max(18, 0.75 * port tuning) Hz, limiter -12.0 to -0.1 dBFS, delay 0 to
20 ms, playback <= 240 minutes. The DSP linter itself asks for only 0.65 of the port tuning; this kit applies the
stricter 0.75.

Positions: x runs along the width from the left wall as seen from the garage door, y along the length from the door
(0) to the back wall, z is the height above the floor. Every position keeps 0.5 m from walls, floor and ceiling.

--emit-yaml prints only the CamillaDSP measurement configuration. It is always the corrected, safe one, also for a
blocked garage; the exit status and the comments still say that the plan is blocked.

Exit status: 0 = ready to measure, 1 = blocked, 2 = unusable input, unknown garage or usage error.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))  # so that it also runs from another directory

from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

DEFAULT_DATA = HERE / 'sample_garages.json'
SCHEMA_VERSION = 1

SWEEP_CEILING_DBFS = -12.0
IDENTIFY_CEILING_DBFS = -20.0
TWEETER_HPF_FLOOR_HZ = 800.0
SUBSONIC_FLOOR_HZ = 18.0
SUBSONIC_RATIO = 0.75
LIMITER_DBFS = (-12.0, -0.1)
DELAY_MS = (0.0, 20.0)
PLAY_CAP_MIN = 240.0

SPEED_OF_SOUND_MPS = 343.0
CLEARANCE_M = 0.5
CROSSOVER_HZ = 80.0                 # sub to mains
SAFE_TWEETER_HPF_HZ = 2000.0        # used if the plan has no usable one: the driver is unknown, so well above the floor
SAFE_LIMITER_DBFS = -1.0
SUM_TRIM_DB = -6.1                  # left plus right into one subwoofer stays below 0 dB

ROLES = {'stereo': ('left', 'right'),
         '2.1': ('left', 'right', 'sub'),
         'biamp': ('left_woofer', 'left_tweeter', 'right_woofer', 'right_tweeter')}
# Name, share of the width, share of the length, height in m.
POSITIONS = (('Workbench Center', 0.50, 0.85, 1.2),
             ('Left Tool Chest', 0.15, 0.55, 1.2),
             ('Right Bench', 0.85, 0.60, 1.2),
             ('Standing Rear Bay', 0.35, 0.70, 1.6),
             ('Driveway Threshold', 0.60, 0.00, 1.6))
FIELDS = {'description', 'room', 'mic', 'mic_orientation_deg', 'mic_calibration_file', 'speaker_mode', 'biamp',
          'tweeter_hpf_hz', 'sub', 'sweep_dbfs', 'identify_dbfs', 'limiter_dbfs', 'sub_delay_ms', 'door_state',
          'car_parked', 'dac_channels', 'play_cap_min'}
AXES = ('length_m', 'width_m', 'height_m')


class PlanError(ValueError):
    """The input cannot be judged at all."""


# ---- input ---------------------------------------------------------------------------------------
def number(value, field, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PlanError(f'{field}: a number is required')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise PlanError(f'{field}: must be a finite number')
    if low is not None and not low <= value <= high:
        raise PlanError(f'{field}: must be from {low:g} to {high:g}, not {value:g}')
    return value


def optional(value, field, low=None, high=None):
    return None if value is None else number(value, field, low, high)


def choice(value, field, allowed):
    if isinstance(value, bool) or not isinstance(value, (str, int)) or value not in allowed:
        raise PlanError(f'{field}: must be one of {", ".join(map(str, allowed))}')
    return value


def mapping(value, field, allowed):
    if not isinstance(value, dict):
        raise PlanError(f'{field}: an object is required')
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise PlanError(f'{field}: unknown field {json.dumps(unknown[0])}')
    return value


def text(value, field):
    if value is not None and (not isinstance(value, str) or len(value) > 200 or not value.isprintable()):
        raise PlanError(f'{field}: must be one line of text, at most 200 characters')
    return value


def normalize(profile):
    """The profile with every field present and every number a finite float. Raises PlanError."""
    mapping(profile, 'garage', FIELDS)
    room = mapping(profile.get('room'), 'room', AXES)
    mode = choice(profile.get('speaker_mode'), 'speaker_mode', tuple(ROLES))
    biamp = profile.get('biamp')
    if biamp is not None and (not isinstance(biamp, bool) or biamp != (mode == 'biamp')):
        raise PlanError(f'biamp: must be true or false and agree with speaker_mode {mode}')
    sub = mapping(profile.get('sub'), 'sub', ('enclosure', 'port_tune_hz', 'subsonic_hpf_hz'))
    enclosure = choice(sub.get('enclosure'), 'sub.enclosure', ('sealed', 'ported', 'none'))
    if enclosure == 'none' and mode == '2.1':
        raise PlanError('sub.enclosure: a 2.1 system has a subwoofer, so it must be sealed or ported')
    tuning = optional(sub.get('port_tune_hz'), 'sub.port_tune_hz', 10.0, 80.0)
    if enclosure == 'ported' and tuning is None:
        raise PlanError('sub.port_tune_hz: a ported enclosure needs its port tuning')
    door, parked = profile.get('door_state'), profile.get('car_parked')
    if door is not None:
        choice(door, 'door_state', ('open', 'closed'))
    if parked is not None and not isinstance(parked, bool):
        raise PlanError('car_parked: must be true or false')
    channels = profile.get('dac_channels')
    if channels is None:
        channels = list(ROLES[mode])
    if (not isinstance(channels, list) or not all(isinstance(role, str) for role in channels)
            or sorted(channels) != sorted(ROLES[mode])):
        raise PlanError(f'dac_channels: must name each of {", ".join(ROLES[mode])} exactly once')
    return {
        'description': text(profile.get('description'), 'description'),
        'mic': text(profile.get('mic'), 'mic'),
        'room': {axis: number(room.get(axis), f'room.{axis}') for axis in AXES},
        'mic_orientation_deg': int(choice(profile.get('mic_orientation_deg'), 'mic_orientation_deg', (90, 0))),
        'mic_calibration_file': choice(profile.get('mic_calibration_file'), 'mic_calibration_file',
                                       ('90deg', '0deg')),
        'speaker_mode': mode,
        'tweeter_hpf_hz': optional(profile.get('tweeter_hpf_hz'), 'tweeter_hpf_hz', 1.0, 20000.0),
        'sub': {'enclosure': enclosure, 'port_tune_hz': tuning,
                'subsonic_hpf_hz': optional(sub.get('subsonic_hpf_hz'), 'sub.subsonic_hpf_hz', 1.0, 70.0)},
        'sweep_dbfs': number(profile.get('sweep_dbfs'), 'sweep_dbfs'),
        'identify_dbfs': number(profile.get('identify_dbfs'), 'identify_dbfs'),
        'limiter_dbfs': optional(profile.get('limiter_dbfs'), 'limiter_dbfs'),
        'sub_delay_ms': optional(profile.get('sub_delay_ms'), 'sub_delay_ms'),
        'play_cap_min': optional(profile.get('play_cap_min'), 'play_cap_min'),
        'door_state': door, 'car_parked': parked, 'dac_channels': list(channels)}


def _not_finite(token):
    raise PlanError(f'{token} is not a finite number')


def load(path):
    """Garage profiles of a JSON file by name. Raises PlanError."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'), parse_constant=_not_finite)
    except OSError as error:
        raise PlanError(f'{path}: {error.strerror or "cannot be read"}') from None
    except PlanError as error:
        raise PlanError(f'{path}: {error}') from None
    except (ValueError, RecursionError) as error:
        raise PlanError(f'{path}: not valid JSON: {error}') from None
    if not isinstance(data, dict):
        raise PlanError(f'{path}: a JSON object is required')
    garages = mapping(data, 'file', ('garages',))['garages'] if 'garages' in data else {'my_garage': data}
    if not isinstance(garages, dict) or not garages:
        raise PlanError(f'{path}: garages must be an object with at least one garage')
    for name in garages:
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
            raise PlanError(f'{path}: garage name {json.dumps(name)}: use 1 to 64 letters, digits, _ and -')
    return garages


# ---- geometry ------------------------------------------------------------------------------------
def room_usable(room):
    return all(math.isfinite(room[axis]) and room[axis] >= 2 * CLEARANCE_M for axis in AXES)


def _inside(value, size):
    """Rounded to 1 cm, at least the clearance from both ends of an axis."""
    highest = math.floor((size - CLEARANCE_M) * 100) / 100
    return max(CLEARANCE_M, min(round(value, 2), highest))


def mic_grid(room):
    """The five positions, scaled to the room."""
    if not room_usable(room):
        raise PlanError(f'room: every dimension must be at least {2 * CLEARANCE_M} m')
    width, length, height = room['width_m'], room['length_m'], room['height_m']
    return [{'number': index, 'name': name, 'x_m': _inside(across * width, width),
             'y_m': _inside(along * length, length), 'z_m': _inside(ear, height)}
            for index, (name, across, along, ear) in enumerate(POSITIONS, 1)]


def axial_modes(room):
    """The first axial mode c / (2 * d) of each dimension in Hz."""
    return {axis[:-2]: round(SPEED_OF_SOUND_MPS / (2 * room[axis]), 1) for axis in AXES}


# ---- checks --------------------------------------------------------------------------------------
def subsonic_floor(tuning):
    """max(18, 0.75 * Fb), rounded up to 0.01 Hz so that the printed value always passes."""
    return max(SUBSONIC_FLOOR_HZ, math.ceil(round(SUBSONIC_RATIO * tuning * 100, 6)) / 100)


def run_checks(plan):
    checks = []

    def add(name, value, limit, code=None, fix=None, skipped=False):
        checks.append({'check': name, 'status': 'SKIP' if skipped else 'FAIL' if code else 'PASS',
                       'value': value, 'limit': limit, 'code': code, 'remediation': fix})

    room = plan['room']
    bad = [axis for axis in AXES if not room[axis] >= 2 * CLEARANCE_M]
    fixes = [f'correct {axis} from {room[axis]} to the measured size in meters, at least {2 * CLEARANCE_M} '
             f'(positions keep {CLEARANCE_M} m from both sides)' for axis in bad]
    add('room_dimensions', ' x '.join(str(room[axis]) for axis in ('width_m', 'length_m', 'height_m')) + ' m',
        f'each >= {2 * CLEARANCE_M} m', 'ROOM_DIMENSION_INVALID' if bad else None, '; '.join(fixes) or None)

    degrees, file = plan['mic_orientation_deg'], plan['mic_calibration_file']
    wrong = file != f'{degrees}deg'
    add('mic_orientation', f'{degrees} deg with the {file} file', 'microphone and file agree',
        'MIC_ORIENTATION_MISMATCH' if wrong else None,
        'point the microphone at the ceiling and load its 90deg calibration file' if wrong else None)

    for name, code, ceiling in (('sweep', 'SWEEP_TOO_LOUD', SWEEP_CEILING_DBFS),
                                ('identify', 'IDENTIFY_TOO_LOUD', IDENTIFY_CEILING_DBFS)):
        level = plan[f'{name}_dbfs']
        loud = level > ceiling
        add(f'{name}_level', f'{level} dBFS', f'<= {ceiling} dBFS', code if loud else None,
            f'lower the {name} level from {level} to {ceiling} dBFS or below' if loud else None)

    highpass, limit = plan['tweeter_hpf_hz'], f'>= {TWEETER_HPF_FLOOR_HZ:g} Hz'
    if plan['speaker_mode'] != 'biamp':
        add('tweeter_highpass', 'not bi-amped', limit, skipped=True)
    elif highpass is None:
        add('tweeter_highpass', 'missing', limit, 'TWEETER_HPF_MISSING',
            'set the tweeter high-pass to 800 Hz or higher, and not below the minimum of the tweeter\'s data sheet')
    else:
        low = highpass < TWEETER_HPF_FLOOR_HZ
        add('tweeter_highpass', f'{highpass} Hz', limit, 'TWEETER_HPF_TOO_LOW' if low else None,
            f'raise the tweeter high-pass from {highpass} Hz to 800 Hz or higher' if low else None)

    sub = plan['sub']
    if sub['enclosure'] != 'ported':
        add('subsonic_highpass', 'no ported enclosure', 'ported only', skipped=True)
    else:
        floor, highpass = subsonic_floor(sub['port_tune_hz']), sub['subsonic_hpf_hz']
        exact = max(SUBSONIC_FLOOR_HZ, SUBSONIC_RATIO * sub['port_tune_hz'])
        limit = f'>= {floor} Hz for a {sub["port_tune_hz"]} Hz port'
        if highpass is None:
            add('subsonic_highpass', 'missing', limit, 'SUBSONIC_HPF_MISSING',
                f'add a subsonic high-pass of at least {floor} Hz')
        else:
            low = highpass < exact - 1e-9
            add('subsonic_highpass', f'{highpass} Hz', limit, 'SUBSONIC_HPF_TOO_LOW' if low else None,
                f'raise the subsonic high-pass from {highpass} Hz to at least {floor} Hz' if low else None)

    ceiling, (low, high) = plan['limiter_dbfs'], LIMITER_DBFS
    if ceiling is None:
        add('limiter', 'missing', f'{low} to {high} dBFS', 'LIMITER_MISSING',
            f'end every output with a limiter from {low} to {high} dBFS, for example {SAFE_LIMITER_DBFS}')
    else:
        wrong = not low <= ceiling <= high
        add('limiter', f'{ceiling} dBFS', f'{low} to {high} dBFS', 'LIMITER_OUT_OF_RANGE' if wrong else None,
            f'set the limiter from {ceiling} dBFS to a value from {low} to {high} dBFS' if wrong else None)

    delay, (low, high) = plan['sub_delay_ms'], DELAY_MS
    if delay is None:
        add('sub_delay', 'not given', f'{low:g} to {high:g} ms', skipped=True)
    else:
        wrong = not low <= delay <= high
        add('sub_delay', f'{delay} ms', f'{low:g} to {high:g} ms', 'SUB_DELAY_OUT_OF_RANGE' if wrong else None,
            f'change the sub delay from {delay} ms to a value from {low:g} to {high:g} ms' if wrong else None)

    cap = plan['play_cap_min']
    if cap is None:
        add('play_cap', 'not given', f'<= {PLAY_CAP_MIN:g} min', skipped=True)
    else:
        wrong = not 0 < cap <= PLAY_CAP_MIN
        add('play_cap', f'{cap:g} min', f'<= {PLAY_CAP_MIN:g} min', 'PLAY_CAP_OUT_OF_RANGE' if wrong else None,
            f'change the play cap from {cap:g} to more than 0 and at most {PLAY_CAP_MIN:g} minutes' if wrong else None)
    return checks


# ---- measurement configuration -------------------------------------------------------------------
def build_config(plan):
    """The corrected CamillaDSP configuration as a dict, and the options for the linter."""
    mode, roles, sub = plan['speaker_mode'], plan['dac_channels'], plan['sub']
    tweeter = plan['tweeter_hpf_hz']
    if tweeter is None or tweeter < TWEETER_HPF_FLOOR_HZ:
        tweeter = SAFE_TWEETER_HPF_HZ
    subsonic = sub['subsonic_hpf_hz']
    if sub['enclosure'] == 'ported':
        subsonic = max(subsonic or 0.0, subsonic_floor(sub['port_tune_hz']))
    # A stricter limiter of the plan is kept, and never loosened.
    limiter = SAFE_LIMITER_DBFS if plan['limiter_dbfs'] is None else \
        max(LIMITER_DBFS[0], min(SAFE_LIMITER_DBFS, plan['limiter_dbfs']))
    delay = min(DELAY_MS[1], max(DELAY_MS[0], plan['sub_delay_ms'] or 0.0))

    def combo(kind, freq):
        return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}

    filters, outputs, routes = {}, [], []
    for channel, role in enumerate(roles):
        sources = (0, 1) if role == 'sub' else (int(role.startswith('right')),)
        routes.append({'dest': channel, 'sources': [
            {'channel': source, 'gain': SUM_TRIM_DB if role == 'sub' else 0.0} for source in sources]})
        kind = role.split('_')[-1]
        steps = {}
        if kind == 'tweeter':
            steps['highpass'] = combo('LinkwitzRileyHighpass', tweeter)
        elif mode == '2.1' and kind != 'sub':
            steps['highpass'] = combo('LinkwitzRileyHighpass', CROSSOVER_HZ)
        elif subsonic is not None:
            steps['subsonic'] = combo('ButterworthHighpass', subsonic)
        if kind == 'sub':
            steps['lowpass'] = combo('LinkwitzRileyLowpass', CROSSOVER_HZ)
            if delay > 0:
                steps['delay'] = {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms', 'subsample': True}}
        elif kind == 'woofer':
            steps['lowpass'] = combo('LinkwitzRileyLowpass', tweeter)
        steps['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}
        filters.update({f'{role}_{step}': item for step, item in steps.items()})
        outputs.append({'type': 'Filter', 'channels': [channel], 'names': [f'{role}_{step}' for step in steps]})
    config = {
        'devices': {
            'samplerate': 48000, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': len(roles), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'mixers': {'routing': {'channels': {'in': 2, 'out': len(roles)}, 'labels': list(roles), 'mapping': routes}},
        'filters': filters,
        'pipeline': [{'type': 'Mixer', 'name': 'routing'}] + outputs}
    options = {'speaker_mode': mode}
    if mode == 'biamp':
        options['tweeter_channels'] = [index for index, role in enumerate(roles) if role.endswith('tweeter')]
    if sub['enclosure'] == 'ported':
        low = {'2.1': ('sub',), 'biamp': ('left_woofer', 'right_woofer')}.get(mode, roles)
        options['ported_sub_channels'] = [roles.index(role) for role in low]
        options['port_tuning_hz'] = sub['port_tune_hz']
    return config, options


def to_yaml(config):
    """YAML text: block style for the outer levels, JSON (which is valid YAML) for the small inner values."""
    def flow(value):
        return json.dumps(value, ensure_ascii=True, allow_nan=False)

    lines = ['---', 'devices:']
    lines += [f'  {key}: {flow(value)}' for key, value in config['devices'].items()]
    lines.append('mixers:')
    for name, mixer in config['mixers'].items():
        lines += [f'  {name}:', f'    channels: {flow(mixer["channels"])}', f'    labels: {flow(mixer["labels"])}',
                  '    mapping:']
        lines += [f'      - {flow(route)}' for route in mixer['mapping']]
    lines.append('filters:')
    lines += [f'  {name}: {flow(item)}' for name, item in config['filters'].items()]
    lines.append('pipeline:')
    lines += [f'  - {flow(step)}' for step in config['pipeline']]
    return '\n'.join(lines) + '\n'


# ---- report --------------------------------------------------------------------------------------
def evaluate(name, profile):
    """The whole report as a dict. Raises PlanError for a profile that cannot be judged."""
    plan = normalize(profile)
    checks = run_checks(plan)
    config, options = build_config(plan)
    result = lint_dsp_config(config, **options)
    lint = {'violations': len(result['violations']), 'warnings': len(result['warnings'])}
    clean = not any(lint.values())
    checks.append({'check': 'measurement_config', 'status': 'PASS' if clean else 'FAIL',
                   'value': f'{lint["violations"]} violations, {lint["warnings"]} warnings',
                   'limit': 'dsp_linter: 0 and 0', 'code': None if clean else 'MEASUREMENT_CONFIG_NOT_CLEAN',
                   'remediation': None if clean else 'do not load the generated configuration; report it as a bug'})

    usable = room_usable(plan['room'])
    grid = mic_grid(plan['room']) if usable else None
    notes = []
    if grid and min(math.dist([a['x_m'], a['y_m']], [b['x_m'], b['y_m']])
                    for a in grid for b in grid if a['number'] < b['number']) < 0.5:
        notes.append('Some positions are less than 0.5 m apart, so they say little about the variance of this room.')
    if plan['mic_orientation_deg'] == 0:
        notes.append('0 deg is for one speaker on its axis. For the 5 room positions use 90 deg and the 90deg file.')
    if plan['door_state'] == 'open':
        notes.append('The door is open: measure the closed door as a second plan, and do not average the two.')
    if plan['car_parked']:
        notes.append('A car is parked: move a position that it covers. Repeat the sweeps if the bay is usually empty.')
    problems = [check for check in checks if check['status'] == 'FAIL']
    return {'schema_version': SCHEMA_VERSION, 'kind': 'sweep_plan_check', 'garage': name,
            'description': plan['description'], 'status': 'blocked' if problems else 'ready',
            'problem_codes': [check['code'] for check in problems], 'plan': plan, 'checks': checks,
            'mic_grid': grid, 'axial_modes_hz': axial_modes(plan['room']) if usable else None,
            'lint': lint, 'notes': notes, 'applied': False, 'yaml': yaml_text(name, config, lint, problems)}


def yaml_text(name, config, lint, problems):
    lines = [f'# Measurement configuration: {name}',
             f'# dsp_linter: {lint["violations"]} violations, {lint["warnings"]} warnings']
    if problems:
        lines.append(f'# The plan is BLOCKED: {", ".join(check["code"] for check in problems)}')
        lines.append('# Filters, delay and limiter are corrected here. The sweep and identify levels are not in this file.')
    lines += ['# Replace both device names, and set the format and channel counts of your interface.',
              '# Never boost, and never remove a high-pass or the limiter.']
    return '\n'.join(lines) + '\n' + to_yaml(config)


def format_report(report):
    room, grid, modes = report['plan']['room'], report['mic_grid'], report['axial_modes_hz']
    lines = [f'Sweep plan: {report["garage"]}',
             f'Room: {room["width_m"]} m wide, {room["length_m"]} m long, {room["height_m"]} m high; '
             f'speakers: {report["plan"]["speaker_mode"]}', '', 'Checks']
    lines += [f'  {check["status"]}  {check["check"]:<18}  {check["value"]}  ({check["limit"]})'
              for check in report['checks']]
    problems = [check for check in report['checks'] if check['status'] == 'FAIL']
    if problems:
        lines += ['', 'Fix before you measure']
        lines += [f'  {index}. {check["code"]}: {check["remediation"]}' for index, check in enumerate(problems, 1)]
    if grid:
        lines += ['', 'Microphone positions in m (x from the left wall, y from the garage door, z from the floor)']
        lines += [f'  {spot["number"]}  {spot["name"]:<18}  x {spot["x_m"]:5.2f}  y {spot["y_m"]:5.2f}  '
                  f'z {spot["z_m"]:5.2f}' for spot in grid]
        lines += ['', 'First axial modes: ' + ', '.join(f'{axis} {freq} Hz' for axis, freq in modes.items())]
    lines += [f'Note: {note}' for note in report['notes']]
    count = len(problems)
    lines += ['', f'BLOCKED: {count} problem{"s" * (count != 1)}' if count else 'READY TO MEASURE']
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Check a garage sweep plan and generate its 5 microphone positions.')
    parser.add_argument('--list', action='store_true', help='list the garages and exit')
    parser.add_argument('--garage', metavar='NAME', help='garage to check')
    parser.add_argument('--input', metavar='JSON_FILE', help='your own file instead of sample_garages.json')
    parser.add_argument('--json', action='store_true',
                        help='print the report as JSON; with --emit-yaml it includes the configuration')
    parser.add_argument('--emit-yaml', action='store_true', help='print only the measurement configuration')
    args = parser.parse_args(argv)
    if not (args.list or args.garage is not None or args.input):
        parser.error('one of --list, --garage or --input is required')
    if args.list and (args.garage is not None or args.json or args.emit_yaml):
        parser.error('--list goes only with --input')
    try:
        garages = load(args.input or DEFAULT_DATA)
        if args.list:
            plans = {name: normalize(profile) for name, profile in garages.items()}
            for name, plan in plans.items():
                print(f'{name}: {plan["description"] or "no description"}')
            return 0
        name = args.garage
        if name is None:
            if len(garages) > 1:
                raise PlanError(f'choose one with --garage: {", ".join(garages)}')
            name = next(iter(garages))
        if name not in garages:
            raise PlanError(f'unknown garage {json.dumps(name)}; choose from {", ".join(garages)}')
        report = evaluate(name, garages[name])
    except PlanError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    if args.json:
        # Without --emit-yaml the JSON stays short.
        print(json.dumps({key: value for key, value in report.items() if key != 'yaml' or args.emit_yaml}, indent=2))
    elif args.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(format_report(report))
    return 0 if report['status'] == 'ready' else 1


if __name__ == '__main__':
    sys.exit(main())
