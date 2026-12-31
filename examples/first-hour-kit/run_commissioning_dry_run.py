#!/usr/bin/env python3
"""First-hour commissioning dry run: check a plan before anything is played.

Offline and standard library only. It reads a plan (a preset or a JSON file), builds a CamillaDSP configuration from it
in memory and checks both. It opens no sound device, uses no network, writes no file and applies nothing.

  python3 examples/first-hour-kit/run_commissioning_dry_run.py --list-presets
  python3 examples/first-hour-kit/run_commissioning_dry_run.py --preset 2ch-bookshelf
  python3 examples/first-hour-kit/run_commissioning_dry_run.py --plan my-plan.json --json

Exit status: 0 if every stage passes, 2 for an unsafe or unreadable plan and for wrong arguments.

A pass says only that the values in the plan, and the configuration built from them, are inside the bounds. It does not
inspect the host, the wiring, the speakers or the amplifier, and it does not make hardware safe.
"""
import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import stat
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import audio_config, dsp_linter  # noqa: E402

SCHEMA_VERSION = 1
NOTICE = ('This dry run checked only the plan and the configuration built from it. It did not inspect the host, the '
          'wiring, the speakers or the amplifier, played nothing and applied nothing. A pass does not make real '
          'hardware safe.')

# ---- bounds --------------------------------------------------------------------------------------
BOOT_MODE, DEVICE_MODE, RESTART = '0600', '0444', 'no'
MAX_PLAY_MINUTES = 240
MAX_IDENTIFY_DBFS = -20.0
MAX_SWEEP_DBFS = -12.0
LIMITER_DBFS = (-12.0, -0.1)
MAX_SHELF_Q = 0.7071
DELAY_MS = (0.0, 20.0)
TWEETER_HPF_HZ = 800.0
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE = 18.0, 0.75
PORT_TUNING_HZ = (5.0, 200.0)               # what dsp_linter accepts
SAMPLE_RATES = (44100, 48000, 88200, 96000)
MAX_EQ_BANDS = audio_config.EQ_LIMITS['max_filters']
MAX_CUT_DB = audio_config.EQ_LIMITS['gain'][0]
# The corners the device worker accepts for a crossover.
MAINS_HIGHPASS_HZ = audio_config.CROSSOVER_LIMITS['mains_highpass_hz']
SUB_LOWPASS_HZ = audio_config.CROSSOVER_LIMITS['sub_lowpass_hz']
WOOFER_LOWPASS_HZ = audio_config.BIAMP_CROSSOVER_LIMITS['woofer_lowpass_hz']
TWEETER_HPF_MAX_HZ = audio_config.BIAMP_CROSSOVER_LIMITS['tweeter_highpass_hz'][1]
MIN_FREQUENCY_HZ, MAX_FREQUENCY_HZ = 10.0, 20000.0
CROSSOVER_ORDER = 4
TOLERANCE = 1e-9
MIX_HEADROOM = 1.0012                       # about +0.01 dB, for two sources at -6.02 dB
MAX_PLAN_BYTES = 64 * 1024

# Layout -> (speaker_mode of dsp_linter, ((output role, capture channels that feed it), ...)). The role names are the
# ones of garage_audio.audio_config.LAYOUTS; tweeters come first in bi-amp, as the device policy orders them.
LAYOUTS = {
    'stereo': ('stereo', (('main_left', (0,)), ('main_right', (1,)))),
    '2.1': ('2.1', (('main_left', (0,)), ('main_right', (1,)), ('sub_1', (0, 1)))),
    'bi-amp': ('biamp', (('high_left', (0,)), ('high_right', (1,)), ('low_left', (0,)), ('low_right', (1,)))),
}
TWEETER_ROLES = ('high_left', 'high_right')
LOWPASS_REQUIRED = ('sub_1', 'low_left', 'low_right')

PLAN_KEYS = ('schema_version', 'name', 'layout', 'sample_rate_hz', 'contract', 'identify_dbfs', 'sweep_dbfs',
             'limiter_dbfs', 'outputs')
CONTRACT_KEYS = ('audio_boot_mode', 'docker_device_mode', 'systemd_restart', 'play_cap_minutes')
OUTPUT_KEYS = ('enclosure', 'port_tuning_hz', 'highpass_hz', 'lowpass_hz', 'delay_ms', 'eq')
EQ_KEYS = ('type', 'freq', 'q', 'gain_db')
EQ_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')
STAGES = (('contract', 'Pins and safety contract'), ('identify', 'Channel identify level'),
          ('sweep', 'Measurement sweep level'), ('dsp_config', 'CamillaDSP configuration'),
          ('rollback', 'Rollback manifest'))


class PlanError(ValueError):
    """A plan that cannot be read or turned into a configuration."""


# ---- reading values ------------------------------------------------------------------------------
def is_number(value, low=-1e12, high=1e12):
    """A finite int or float from ``low`` to ``high``; never a bool. NaN fails every comparison."""
    return type(value) in (int, float) and low <= value <= high


def _number(value, field, low=-1e12, high=1e12):
    if not is_number(value, low, high):
        raise PlanError(f'{field}: must be a finite number from {low:g} to {high:g}')
    return float(value) + 0.0


def _object(value, field, allowed):
    if not isinstance(value, dict):
        raise PlanError(f'{field}: must be an object')
    unknown = sorted(ascii(key)[:64] for key in value if key not in allowed)
    if unknown:
        raise PlanError(f"{field}: unknown keys {', '.join(unknown[:8])}")
    return value


def _no_constants(text):
    raise PlanError(f'{text} is not a number that a plan can have')


def _no_duplicates(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise PlanError('a key appears twice in one object')
    return result


def parse_plan(text):
    """The plan object in a JSON text. NaN, Infinity and repeated keys are refused."""
    try:
        plan = json.loads(text, parse_constant=_no_constants, object_pairs_hook=_no_duplicates)
    except PlanError:
        raise
    except (ValueError, RecursionError):
        raise PlanError('the plan is not valid JSON') from None
    if not isinstance(plan, dict):
        raise PlanError('the plan must be a JSON object')
    return plan


def load_plan(path):
    """The plan in a regular file of at most MAX_PLAN_BYTES."""
    try:
        if not stat.S_ISREG(Path(path).stat().st_mode):
            raise PlanError('the plan file is not a regular file')
        with open(path, 'rb') as handle:
            data = handle.read(MAX_PLAN_BYTES + 1)
    except (OSError, ValueError) as error:
        if isinstance(error, PlanError):
            raise
        raise PlanError('the plan file cannot be read') from None
    if len(data) > MAX_PLAN_BYTES:
        raise PlanError(f'the plan file is larger than {MAX_PLAN_BYTES} bytes')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise PlanError('the plan file is not UTF-8') from None
    return parse_plan(text)


# ---- stages 1 to 3 -------------------------------------------------------------------------------
def check_contract(plan):
    contract = plan.get('contract')
    if not isinstance(contract, dict):
        return ['contract: must be an object']
    errors = [f'contract: unknown key {ascii(key)[:64]}' for key in contract if key not in CONTRACT_KEYS]
    for key, wanted in (('audio_boot_mode', BOOT_MODE), ('docker_device_mode', DEVICE_MODE),
                        ('systemd_restart', RESTART)):
        value = contract.get(key)
        if type(value) is not str or value != wanted:
            errors.append(f'{key}: must be the text "{wanted}"')
    minutes = contract.get('play_cap_minutes')
    if not is_number(minutes, 1, MAX_PLAY_MINUTES):
        errors.append(f'play_cap_minutes: must be a number from 1 to {MAX_PLAY_MINUTES}')
    return errors


def check_level(plan, key, ceiling):
    if not is_number(plan.get(key), -1000.0, ceiling):
        return [f'{key}: must be a finite number of {ceiling:g} dBFS or less']
    return []


# ---- the configuration ---------------------------------------------------------------------------
def output_specs(plan):
    """(layout, {role: spec}) with exactly the roles of the layout and only values of the right type. Bounds are not
    checked here: they are checked on the configuration that is built."""
    layout = plan.get('layout')
    if type(layout) is not str or layout not in LAYOUTS:
        raise PlanError(f"layout: must be one of {', '.join(LAYOUTS)}")
    roles = [role for role, _ in LAYOUTS[layout][1]]
    outputs = _object(plan.get('outputs'), 'outputs', roles)
    missing = [role for role in roles if role not in outputs]
    if missing:
        raise PlanError(f"outputs: missing {', '.join(missing)}")
    specs = {}
    for role in roles:
        label = f'outputs.{role}'
        raw = _object(outputs[role], label, OUTPUT_KEYS)
        spec = {'delay_ms': _number(raw.get('delay_ms'), f'{label}.delay_ms'), 'eq': []}
        for key in ('highpass_hz', 'lowpass_hz'):
            spec[key] = None
            if key in raw:
                spec[key] = _number(raw[key], f'{label}.{key}', MIN_FREQUENCY_HZ, MAX_FREQUENCY_HZ)
        enclosure, tuning = raw.get('enclosure'), None
        if role in TWEETER_ROLES:
            if 'enclosure' in raw or 'port_tuning_hz' in raw:
                raise PlanError(f'{label}: a tweeter takes no enclosure or port_tuning_hz')
        else:
            if type(enclosure) is not str or enclosure not in ('sealed', 'ported'):
                raise PlanError(f'{label}.enclosure: must be "sealed" or "ported"')
            if enclosure == 'ported':
                tuning = _number(raw.get('port_tuning_hz'), f'{label}.port_tuning_hz', *PORT_TUNING_HZ)
            elif 'port_tuning_hz' in raw:
                raise PlanError(f'{label}: port_tuning_hz is only for a ported enclosure')
        spec['port_tuning_hz'] = tuning
        bands = raw.get('eq', [])
        if not isinstance(bands, list) or len(bands) > MAX_EQ_BANDS:
            raise PlanError(f'{label}.eq: must be a list of at most {MAX_EQ_BANDS} bands')
        for index, band in enumerate(bands):
            name = f'{label}.eq[{index}]'
            _object(band, name, EQ_KEYS)
            if type(band.get('type')) is not str or band['type'] not in EQ_TYPES:
                raise PlanError(f"{name}.type: must be one of {', '.join(EQ_TYPES)}")
            spec['eq'].append({'type': band['type'],
                               'freq': _number(band.get('freq'), f'{name}.freq', MIN_FREQUENCY_HZ, MAX_FREQUENCY_HZ),
                               'q': _number(band.get('q'), f'{name}.q', 0.01, 100.0),
                               'gain': _number(band.get('gain_db'), f'{name}.gain_db', -60.0, 60.0)})
        specs[role] = spec
    return layout, specs


def build_config(plan):
    """The CamillaDSP configuration of a plan. The device names are placeholders."""
    layout, specs = output_specs(plan)
    rate = plan.get('sample_rate_hz')
    if type(rate) is not int or rate not in SAMPLE_RATES:
        raise PlanError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES))}")
    limit = _number(plan.get('limiter_dbfs'), 'limiter_dbfs')
    routes = LAYOUTS[layout][1]
    filters = {'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': limit, 'soft_clip': False}}}
    pipeline = [{'type': 'Mixer', 'name': 'route'}]
    mapping = []
    for index, (role, sources) in enumerate(routes):
        gain = 0.0 if len(sources) == 1 else -6.02
        mapping.append({'dest': index, 'sources': [{'channel': source, 'gain': gain} for source in sources]})
        spec, names = specs[role], []
        for key, kind in (('highpass_hz', 'Highpass'), ('lowpass_hz', 'Lowpass')):
            if spec[key] is not None:
                names.append(f'{role}_{kind.lower()}')
                filters[names[-1]] = {'type': 'BiquadCombo', 'parameters': {
                    'type': f'LinkwitzRiley{kind}', 'freq': spec[key], 'order': CROSSOVER_ORDER}}
        for number, band in enumerate(spec['eq']):
            names.append(f'{role}_eq{number}')
            filters[names[-1]] = {'type': 'Biquad', 'parameters': dict(band)}
        names.append(f'{role}_delay')
        filters[names[-1]] = {'type': 'Delay', 'parameters': {'delay': spec['delay_ms'], 'unit': 'ms'}}
        pipeline.append({'type': 'Filter', 'channels': [index], 'names': [*names, 'limiter']})
    return {
        'devices': {'samplerate': rate, 'chunksize': 1024,
                    'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
                    'playback': {'type': 'Alsa', 'channels': len(routes), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                                 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'route': {'channels': {'in': 2, 'out': len(routes)},
                             'labels': [role for role, _ in routes], 'mapping': mapping}},
        'pipeline': pipeline,
    }


def _exact(value, keys, what):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise PlanError(f"{what}: must have exactly {', '.join(keys)}")
    return value


def _check_filter(name, spec, errors):
    """(kind, frequency or delay) of one filter of an allowed type; every other type is an error."""
    _exact(spec, ('type', 'parameters'), f'filter {name}')
    kind, values = spec['type'], spec['parameters']
    if kind == 'Limiter':
        _exact(values, ('clip_limit', 'soft_clip'), f'filter {name}')
        if values['soft_clip'] is not False or not is_number(values['clip_limit'], *LIMITER_DBFS):
            errors.append(f'filter {name}: the limiter must be a hard one from {LIMITER_DBFS[0]:g} to '
                          f'{LIMITER_DBFS[1]:g} dBFS')
        return 'limiter', None
    if kind == 'Delay':
        _exact(values, ('delay', 'unit'), f'filter {name}')
        if values['unit'] != 'ms' or not is_number(values['delay'], *DELAY_MS):
            errors.append(f'filter {name}: the delay must be from {DELAY_MS[0]:g} to {DELAY_MS[1]:g} ms')
            return 'delay', 0.0
        return 'delay', float(values['delay'])
    if kind == 'BiquadCombo':
        _exact(values, ('type', 'freq', 'order'), f'filter {name}')
        passes = {'LinkwitzRileyHighpass': 'highpass', 'LinkwitzRileyLowpass': 'lowpass'}
        if values['type'] not in passes or values['order'] != CROSSOVER_ORDER \
                or not is_number(values['freq'], MIN_FREQUENCY_HZ, MAX_FREQUENCY_HZ):
            raise PlanError(f'filter {name}: only a fourth-order Linkwitz-Riley high-pass or low-pass is allowed')
        return passes[values['type']], float(values['freq'])
    if kind == 'Biquad':
        _exact(values, ('type', 'freq', 'q', 'gain'), f'filter {name}')
        if values['type'] not in EQ_TYPES or not is_number(values['freq'], MIN_FREQUENCY_HZ, MAX_FREQUENCY_HZ) \
                or not is_number(values['q'], 0.01, 100.0):
            raise PlanError(f'filter {name}: not an allowed equalizer band')
        if not is_number(values['gain'], MAX_CUT_DB, 0.0):
            errors.append(f'filter {name}: equalizers only cut; the gain must be from {MAX_CUT_DB:g} to 0 dB')
        if values['type'] != 'Peaking' and values['q'] > MAX_SHELF_Q + TOLERANCE:
            errors.append(f'filter {name}: the Q of a shelf must be {MAX_SHELF_Q:g} or less')
        return 'eq', None
    raise PlanError(f'filter {name}: the type {ascii(kind)[:64]} is not allowed')


def _check_mixer(config, routes, errors):
    mixers = _exact(config['mixers'], ('route',), 'mixers')
    mixer = _exact(mixers['route'], ('channels', 'labels', 'mapping'), 'mixer route')
    if mixer['channels'] != {'in': 2, 'out': len(routes)} or mixer['labels'] != [role for role, _ in routes]:
        errors.append('mixer route: the channels and labels do not match the layout')
    mapping = mixer['mapping']
    if not isinstance(mapping, list) or len(mapping) != len(routes):
        errors.append('mixer route: every output needs exactly one mapping')
        return
    for index, ((role, wanted), row) in enumerate(zip(routes, mapping)):
        _exact(row, ('dest', 'sources'), f'mixer route, {role}')
        sources = [_exact(source, ('channel', 'gain'), f'mixer route, {role}') for source in row['sources']]
        if row['dest'] != index or [source['channel'] for source in sources] != list(wanted):
            errors.append(f'mixer route: {role} is not fed by the capture channels of the layout')
        if not all(is_number(source['gain'], -150.0, 0.0) for source in sources):
            errors.append(f'mixer route: {role} has a source with gain above 0 dB or not a number')
        elif sum(10 ** (source['gain'] / 20) for source in sources) > MIX_HEADROOM:
            errors.append(f'mixer route: the sources of {role} add up to more than 0 dB')


def check_hard_bounds(config, layout, port_tunings):
    """Violations of the bounds that the linter does not have, read from the configuration itself. Anything that is not
    in the small shape this kit builds is a violation. ``port_tunings`` is {role: Hz} of the ported outputs."""
    errors = []
    try:
        routes = LAYOUTS[layout][1]
        _exact(config, ('devices', 'filters', 'mixers', 'pipeline'), 'configuration (no processors or other sections)')
        _exact(config['devices'], ('samplerate', 'chunksize', 'capture', 'playback'), 'devices (no volume settings)')
        _check_mixer(config, routes, errors)
        kinds = {name: _check_filter(name, spec, errors) for name, spec in config['filters'].items()}
        pipeline = config['pipeline']
        if not isinstance(pipeline, list) or len(pipeline) != len(routes) + 1 \
                or pipeline[0] != {'type': 'Mixer', 'name': 'route'}:
            raise PlanError('pipeline: must be the mixer and then one Filter step for every output')
        for index, ((role, _), step) in enumerate(zip(routes, pipeline[1:])):
            _exact(step, ('type', 'channels', 'names'), f'pipeline, {role}')
            if step['type'] != 'Filter' or step['channels'] != [index]:
                raise PlanError(f'pipeline, {role}: must be a Filter step for channel {index}')
            chain = [kinds[name] for name in step['names']]
            found = [kind for kind, _ in chain]
            if found.count('limiter') != 1 or found[-1] != 'limiter':
                errors.append(f'{role}: exactly one limiter is needed, as the last filter')
            delay = sum(value for kind, value in chain if kind == 'delay')
            if delay > DELAY_MS[1] + TOLERANCE:
                errors.append(f'{role}: the delays add up to more than {DELAY_MS[1]:g} ms')
            highpass = max((value for kind, value in chain if kind == 'highpass'), default=None)
            lowpass = min((value for kind, value in chain if kind == 'lowpass'), default=None)
            if role in TWEETER_ROLES and (highpass is None or highpass < TWEETER_HPF_HZ):
                errors.append(f'{role}: a tweeter needs a high-pass of {TWEETER_HPF_HZ:g} Hz or above')
            if role in LOWPASS_REQUIRED and lowpass is None:
                errors.append(f'{role}: a woofer or subwoofer needs a low-pass')
            if role.startswith('low_') and highpass is not None and highpass >= TWEETER_HPF_HZ:
                errors.append(f'{role}: a woofer with a high-pass of {highpass:g} Hz looks like swapped outputs')
            corners = []
            if role in TWEETER_ROLES and highpass is not None and highpass > TWEETER_HPF_MAX_HZ:
                errors.append(f'{role}: the device worker takes a tweeter high-pass of {TWEETER_HPF_MAX_HZ:g} Hz at most')
            if role == 'sub_1':
                corners.append(('low-pass', lowpass, SUB_LOWPASS_HZ))
            if role.startswith('low_'):
                corners.append(('low-pass', lowpass, WOOFER_LOWPASS_HZ))
            if layout == '2.1' and role.startswith('main_'):
                corners.append(('high-pass', highpass, MAINS_HIGHPASS_HZ))
            for what, corner, (low, high) in corners:
                if corner is not None and not low <= corner <= high:
                    errors.append(f'{role}: the device worker takes this {what} from {low:g} to {high:g} Hz')
            bands = [config['filters'][name]['parameters'] for name, kind in zip(step['names'], found) if kind == 'eq']
            try:
                audio_config._check_filters(bands, role.startswith('sub'))  # the worker's own equalizer limits
            except ValueError as error:
                errors.append(f'{role}: the device worker would refuse these equalizer bands ({error})')
            if highpass is not None and lowpass is not None and highpass >= lowpass:
                errors.append(f'{role}: the high-pass must be below the low-pass')
            if role in port_tunings:
                floor = max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * port_tunings[role])
                if highpass is None or highpass < floor - TOLERANCE:
                    errors.append(f'{role}: a ported enclosure needs a subsonic high-pass of {floor:g} Hz or above')
    except PlanError as error:
        errors.append(str(error))
    except Exception as error:  # fail closed
        errors.append(f'the configuration cannot be checked ({type(error).__name__})')
    return errors


def lint_config(config, layout, port_tunings):
    """Violations of garage_audio.dsp_linter. It takes one port tuning per call, so ported outputs go group by group."""
    mode, routes = LAYOUTS[layout]
    tweeters = [role for role, _ in routes if role in TWEETER_ROLES] or None
    groups = {}
    for role, tuning in port_tunings.items():
        groups.setdefault(tuning, []).append(role)
    errors = []
    for tuning, roles in (groups or {None: None}).items():
        report = dsp_linter.lint_dsp_config(config, speaker_mode=mode, tweeter_channels=tweeters,
                                            tweeter_hpf_floor_hz=TWEETER_HPF_HZ, ported_sub_channels=roles,
                                            port_tuning_hz=tuning)
        found = report['violations'] or ([] if report['safe'] else ['the configuration is not safe'])
        errors += [f'dsp_linter: {text}' for text in found if f'dsp_linter: {text}' not in errors]
    return errors


def check_config(plan):
    """(configuration or None, violations) of stage 4."""
    errors = [f'plan: unknown key {ascii(key)[:64]}' for key in plan if key not in PLAN_KEYS]
    if type(plan.get('schema_version')) is not int or plan['schema_version'] != SCHEMA_VERSION:
        errors.append(f'schema_version: must be {SCHEMA_VERSION}')
    try:
        layout, specs = output_specs(plan)
        config = build_config(plan)
    except PlanError as error:
        return None, [*errors, str(error)]
    tunings = {role: spec['port_tuning_hz'] for role, spec in specs.items() if spec['port_tuning_hz'] is not None}
    errors += check_hard_bounds(config, layout, tunings)
    errors += lint_config(config, layout, tunings)
    return config, errors


# ---- stage 5 and the report ----------------------------------------------------------------------
def canonical_bytes(config):
    return json.dumps(config, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def rollback_manifest(config):
    data = canonical_bytes(config)
    return {'algorithm': 'sha256', 'digest': hashlib.sha256(data).hexdigest(), 'bytes': len(data),
            'covers': 'the configuration built by this dry run, not the state of any device'}


def evaluate(plan):
    """The report of one plan. Never raises for the content of a plan."""
    errors = {'contract': check_contract(plan), 'identify': check_level(plan, 'identify_dbfs', MAX_IDENTIFY_DBFS),
              'sweep': check_level(plan, 'sweep_dbfs', MAX_SWEEP_DBFS)}
    try:
        config, errors['dsp_config'] = check_config(plan)
    except Exception as error:  # fail closed
        config, errors['dsp_config'] = None, [f'the plan cannot be checked ({type(error).__name__})']
    manifest = None
    if not any(errors.values()) and config is not None:
        manifest = rollback_manifest(config)
    errors['rollback'] = [] if manifest else ['no manifest: an earlier stage failed']
    stages = [{'number': number, 'id': key, 'title': title, 'status': 'fail' if errors[key] else 'pass',
               'errors': errors[key]} for number, (key, title) in enumerate(STAGES, 1)]
    ok = all(stage['status'] == 'pass' for stage in stages)
    name = plan.get('name')
    return {'schema_version': SCHEMA_VERSION, 'ok': ok, 'applied': False, 'hardware_verified': False,
            'plan': name if type(name) is str and name.isprintable() and len(name) <= 128 else None,
            'stages': stages, 'rollback_manifest': manifest, 'config': config if ok else None, 'notice': NOTICE}


def format_report(report):
    lines = [f"First-hour dry run: {report['plan'] or 'unnamed plan'}"]
    for stage in report['stages']:
        lines.append(f"[{stage['number']}/{len(STAGES)}] {stage['status'].upper():4} {stage['title']}")
        lines += [f'      - {text}' for text in stage['errors']]
    if report['rollback_manifest']:
        lines.append(f"SHA-256 of the dry-run configuration: {report['rollback_manifest']['digest']}")
    lines.append('RESULT: ' + ('PASS (offline values only)' if report['ok'] else 'FAIL - do not use this plan'))
    lines.append(NOTICE)
    return '\n'.join(lines)


# ---- presets -------------------------------------------------------------------------------------
def _plan(name, layout, outputs, **changes):
    return {'schema_version': SCHEMA_VERSION, 'name': name, 'layout': layout, 'sample_rate_hz': 48000,
            'contract': {'audio_boot_mode': BOOT_MODE, 'docker_device_mode': DEVICE_MODE, 'systemd_restart': RESTART,
                         'play_cap_minutes': MAX_PLAY_MINUTES},
            'identify_dbfs': -30.0, 'sweep_dbfs': -18.0, 'limiter_dbfs': -3.0, 'outputs': outputs, **changes}


def _band(kind, freq, q, gain):
    return {'type': kind, 'freq': freq, 'q': q, 'gain_db': gain}


def _output(delay=0.0, **values):
    return {'delay_ms': delay, **values}


def _presets():
    main = _output(enclosure='sealed', highpass_hz=45.0, eq=[_band('Peaking', 120.0, 3.0, -3.0)])
    satellite = _output(0.5, enclosure='sealed', highpass_hz=80.0, eq=[_band('Highshelf', 6000.0, 0.7, -2.0)])
    sub = _output(enclosure='ported', port_tuning_hz=32.0, highpass_hz=25.0, lowpass_hz=80.0,
                  eq=[_band('Peaking', 45.0, 4.0, -4.0)])
    tweeter = _output(0.15, highpass_hz=2500.0, eq=[_band('Highshelf', 8000.0, 0.7, -3.0)])
    woofer = _output(enclosure='sealed', highpass_hz=40.0, lowpass_hz=2500.0)
    bad_woofer = _output(-1.0, enclosure='ported', port_tuning_hz=40.0, highpass_hz=20.0, lowpass_hz=2500.0,
                         eq=[_band('Peaking', 60.0, 1.0, 6.0), _band('Lowshelf', 100.0, 1.5, -3.0)])
    bad_tweeter = _output(25.0, highpass_hz=200.0)
    unsafe = _plan('unsafe-commissioning', 'bi-amp',
                   {'high_left': bad_tweeter, 'high_right': bad_tweeter, 'low_left': bad_woofer,
                    'low_right': bad_woofer},
                   contract={'audio_boot_mode': '0644', 'docker_device_mode': '0644', 'systemd_restart': 'always',
                             'play_cap_minutes': 480},
                   identify_dbfs=-6.0, sweep_dbfs=-3.0, limiter_dbfs=0.0)
    return {
        '2ch-bookshelf': _plan('2ch-bookshelf', 'stereo', {'main_left': main, 'main_right': main}),
        '2.1-ported-sub': _plan('2.1-ported-sub', '2.1',
                                {'main_left': satellite, 'main_right': satellite, 'sub_1': sub}),
        'biamp-tweeter-woofer': _plan('biamp-tweeter-woofer', 'bi-amp',
                                      {'high_left': tweeter, 'high_right': tweeter, 'low_left': woofer,
                                       'low_right': woofer}),
        'unsafe-commissioning': unsafe,
    }


PRESET_NOTES = {
    '2ch-bookshelf': 'two sealed full-range speakers',
    '2.1-ported-sub': 'two satellites and a ported subwoofer',
    'biamp-tweeter-woofer': 'active two-way speakers',
    'unsafe-commissioning': 'breaks bounds on purpose; the dry run must fail it',
}
PRESETS = tuple(PRESET_NOTES)


def preset_plan(name):
    """A fresh copy of a preset."""
    return copy.deepcopy(_presets()[name])


# ---- command line --------------------------------------------------------------------------------
def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0], allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', choices=PRESETS, help='check a built-in example plan')
    source.add_argument('--plan', metavar='PATH', help='check your own JSON plan')
    source.add_argument('--list-presets', action='store_true', help='show the built-in plans')
    parser.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _emit(text):
    """Print ``text``; a character that the output encoding does not have is written as a backslash escape."""
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    print(text.encode(encoding, 'backslashreplace').decode(encoding))


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.list_presets:
        if args.json:
            _emit(json.dumps({'presets': PRESET_NOTES}, indent=2))
        else:
            _emit('\n'.join(f'{name:22} {note}' for name, note in PRESET_NOTES.items()))
        return 0
    try:
        plan = preset_plan(args.preset) if args.preset else load_plan(args.plan)
        report = evaluate(plan)
        text = json.dumps(report, indent=2, allow_nan=False) if args.json else format_report(report)
    except Exception as error:  # fail closed, without a traceback
        message = str(error) if isinstance(error, PlanError) else f'the dry run failed ({type(error).__name__})'
        if args.json:
            _emit(json.dumps({'schema_version': SCHEMA_VERSION, 'ok': False, 'applied': False,
                              'hardware_verified': False, 'error': message, 'notice': NOTICE}, indent=2))
        else:
            _emit(f'RESULT: FAIL - {message}\n{NOTICE}')
        return 2
    _emit(text)
    return 0 if report['ok'] else 2


if __name__ == '__main__':
    sys.exit(main())
