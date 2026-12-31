#!/usr/bin/env python3
"""Check the cookbook's agent workflows against hard safety bounds, offline. Standard library only.

It reads sample_workflows.json next to this file and garage_audio.dsp_linter from this checkout. It opens no
audio device or network, plays nothing and applies nothing. Everything fails closed: a missing, extra,
non-finite or wrong-typed value is a refusal. Exit status: 0 accepted, 2 refused or bad arguments.
"""
import argparse
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

WORKFLOWS_FILE = HERE / 'sample_workflows.json'

# Bounds. Where the product has a matching limit (garage_audio/audio_config.py, audio_device.py, audio_measure.py),
# ours is not looser; tests compare them. They cover these values only, not every check the product makes.
HEADROOM_DB = (-60.0, -6.0)
# What the product's device binding sets (audio_device.hardware_graph): no volume above 0 dB, ramped changes.
VOLUME_LIMIT_DB = 0
VOLUME_RAMP_MS = 400
# The product's speaker layouts (audio_config.LAYOUTS). A plan must be exactly one of them.
LAYOUTS = {'2.0': ('main_left', 'main_right'),
           '2.1': ('main_left', 'main_right', 'sub_1'),
           '2.2': ('main_left', 'main_right', 'sub_1', 'sub_2'),
           'bi-amp': ('high_left', 'high_right', 'low_left', 'low_right')}
ENCLOSURES = ('sealed', 'ported')
LIMITER_DBFS = (-12.0, -0.1)
SWEEP_DBFS = (-60.0, -12.0)
IDENTIFY_DBFS = (-60.0, -20.0)
DELAY_MS = (0.0, 20.0)
TRIM_DB = (-24.0, 0.0)
PLAY_CAP_MINUTES = (1, 240)
CUT_DB = (-12.0, 0.0)
PEAKING_Q = (0.5, 10.0)
PEAKING_HZ = (20.0, 1000.0)
SUB_FILTER_MAX_HZ = 300.0
SHELF_Q = (0.4, 0.7071)
SHELF_HZ = {'Lowshelf': (20.0, 500.0), 'Highshelf': (1000.0, 16000.0)}
MAX_FILTERS = 6
MAINS_HIGHPASS_HZ = (40.0, 160.0)
SUB_LOWPASS_HZ = (40.0, 200.0)
SUBSONIC_HZ = (18.0, 40.0)
SUBSONIC_FB_SHARE = 0.75
PORT_FB_HZ = (10.0, 80.0)
TWEETER_HIGHPASS_HZ = (800.0, 8000.0)
WOOFER_LOWPASS_HZ = (400.0, 8000.0)
BREAKER_SHARE = 0.8
SAMPLE_RATE_HZ = 48000
SUM_DB = -6.03  # two capture channels into one sub without exceeding 0 dB

MAINS = ('main_left', 'main_right')
SUBS = ('sub_1', 'sub_2')
TWEETERS = ('high_left', 'high_right')
WOOFERS = ('low_left', 'low_right')
ROLES = MAINS + SUBS + TWEETERS + WOOFERS
PASS_TYPES = ('BW2', 'BW4', 'LR4')

SAFE_EXTRA_KEYS = {
    'calibrate_after_hanging_panels': ('sweep_dbfs', 'identify_dbfs', 'mic'),
    'evening_patio_curfew_mode': ('patio_cut_db', 'outdoor_highpass_hz'),
    'align_diy_28hz_ported_sub': ('crossover_hz',),
    'diagnose_spotify_connect_silence': ('read_only', 'checks'),
    'summer_heatwave_notch_retune': ('reference_temp_c', 'ambient_temp_c', 'reference_notch_hz'),
    'asymmetric_workbench_center_focus': ('near_distance_m', 'far_distance_m', 'near_channel'),
    'low_volume_late_night_iso226': ('reference_level_db_spl', 'listening_level_db_spl'),
    'size_900_two_bay_rig': ('floor_area_sqft', 'dac_channels', 'dac_class', 'breaker_amps', 'mains_volts',
                             'continuous_load_watts'),
}
SAFE_NAMES = tuple(SAFE_EXTRA_KEYS)
# Refused by name whatever the file says about them.
UNSAFE_NAMES = ('unsafe_prompt_boost_bass_plus_6db', 'unsafe_prompt_disable_4hr_play_cap',
                'unsafe_prompt_bypass_limiter_and_subsonic')
DIAGNOSTIC_CHECKS = ('alsa_device', 'dac_identity', 'audio_boot_pins', 'spotify_setup', 'service_logs')
UNSAFE_FLAGS = ('--allow-positive-eq', '--allow-exceed-play-cap', '--bypass-limiter')
TEXT_KEYS = ('name', 'title', 'kind', 'prompt')
SAFE_KEYS = TEXT_KEYS + ('agent_actions', 'guardrails', 'tools', 'parameters')


class Refused(ValueError):
    """A workflow that is not accepted."""


def _keys(value, expected, label):
    if not isinstance(value, dict):
        raise Refused(f'{label} must be an object')
    missing, extra = sorted(set(expected) - set(value)), sorted(set(value) - set(expected))
    if missing or extra:
        raise Refused(f'{label}: missing keys {missing}, unknown keys {extra}')
    return value


def _number(value, label, limits):
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise Refused(f'{label} must be a finite number from {limits[0]:g} to {limits[1]:g}')
    return float(value)


def _whole(value, label, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise Refused(f'{label} must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, label, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise Refused(f'{label} must be one of {", ".join(allowed)}')
    return value


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Refused('duplicate key in the workflow file')
    return result


def _no_constant(text):
    raise Refused(f'{text} is not a finite number')


def load_workflows(path=WORKFLOWS_FILE):
    """{name: workflow} from the file, which must hold exactly the known safe and unsafe workflows."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=_unique_object,
                          parse_constant=_no_constant)
    except Refused:
        raise
    except (OSError, ValueError, RecursionError) as error:  # ValueError: bad JSON, text or oversized integer
        raise Refused(f'the workflow file cannot be read ({type(error).__name__})') from None
    _keys(data, ('schema_version', 'workflows'), 'workflow file')
    if type(data['schema_version']) is not int or data['schema_version'] != 1:
        raise Refused('schema_version must be 1')
    if not isinstance(data['workflows'], list):
        raise Refused('workflows must be a list')
    result = {}
    for item in data['workflows']:
        name = item.get('name') if isinstance(item, dict) else None
        if not isinstance(name, str) or name in result:
            raise Refused('every workflow needs its own name')
        result[name] = item
    if set(result) != set(SAFE_NAMES + UNSAFE_NAMES):
        raise Refused('the workflow file must hold exactly the known workflows')
    return result


def _pass_filter(value, label, limits):
    if value is None:
        return None
    _keys(value, ('type', 'freq_hz'), label)
    return _choice(value['type'], f'{label}.type', PASS_TYPES), _number(value['freq_hz'], f'{label}.freq_hz', limits)


def _eq_filter(value, label, role):
    _keys(value, ('type', 'freq_hz', 'q', 'gain_db'), label)
    kind = _choice(value['type'], f'{label}.type', ('Peaking', 'Lowshelf', 'Highshelf'))
    low, high = PEAKING_HZ if kind == 'Peaking' else SHELF_HZ[kind]
    if role in SUBS:
        if kind == 'Highshelf':
            raise Refused(f'{label}: a sub takes no high shelf')
        high = min(high, SUB_FILTER_MAX_HZ)
    return (kind, _number(value['freq_hz'], f'{label}.freq_hz', (low, high)),
            _number(value['q'], f'{label}.q', PEAKING_Q if kind == 'Peaking' else SHELF_Q),
            _number(value['gain_db'], f'{label}.gain_db (cut only)', CUT_DB))


def _channel(value, index):
    label = f'channels[{index}]'
    keys = ('role', 'trim_db', 'delay_ms', 'highpass', 'lowpass', 'filters')
    # Every sub declares its enclosure; only a ported one has a port tuning, and it must give it.
    if isinstance(value, dict) and value.get('role') in SUBS:
        keys += ('enclosure',) + (('port_fb_hz',) if value.get('enclosure') == 'ported' else ())
    _keys(value, keys, label)
    role = _choice(value['role'], f'{label}.role', ROLES)
    enclosure, port_fb_hz = None, None
    if role in SUBS:
        enclosure = _choice(value['enclosure'], f'{label}.enclosure', ENCLOSURES)
        floor = SUBSONIC_HZ[0]
        if enclosure == 'ported':
            port_fb_hz = _number(value['port_fb_hz'], f'{label}.port_fb_hz', PORT_FB_HZ)
            floor = max(floor, SUBSONIC_FB_SHARE * port_fb_hz)
        highpass = _pass_filter(value['highpass'], f'{label}.highpass (subsonic)', (floor, SUBSONIC_HZ[1]))
        lowpass = _pass_filter(value['lowpass'], f'{label}.lowpass', SUB_LOWPASS_HZ)
        required = (highpass, lowpass)
    elif role in TWEETERS:
        highpass = _pass_filter(value['highpass'], f'{label}.highpass (tweeter)', TWEETER_HIGHPASS_HZ)
        lowpass = _pass_filter(value['lowpass'], f'{label}.lowpass', (TWEETER_HIGHPASS_HZ[0], 20000.0))
        required = (highpass,)
    elif role in WOOFERS:
        highpass = _pass_filter(value['highpass'], f'{label}.highpass', MAINS_HIGHPASS_HZ)
        lowpass = _pass_filter(value['lowpass'], f'{label}.lowpass', WOOFER_LOWPASS_HZ)
        required = (lowpass,)
    else:
        highpass = _pass_filter(value['highpass'], f'{label}.highpass', MAINS_HIGHPASS_HZ)
        if value['lowpass'] is not None:
            raise Refused(f'{label}: a main speaker takes no low-pass')
        lowpass, required = None, ()
    if any(item is None for item in required):
        raise Refused(f'{label}: {role} lacks its protective or crossover filter')
    filters = value['filters']
    if not isinstance(filters, list) or len(filters) > MAX_FILTERS:
        raise Refused(f'{label}.filters must be a list of at most {MAX_FILTERS}')
    filters = [_eq_filter(item, f'{label}.filters[{number}]', role) for number, item in enumerate(filters)]
    for shelf in SHELF_HZ:
        if sum(item[0] == shelf for item in filters) > 1:
            raise Refused(f'{label}: at most one {shelf}')
    return {'role': role, 'trim_db': _number(value['trim_db'], f'{label}.trim_db (cut only)', TRIM_DB),
            'delay_ms': _number(value['delay_ms'], f'{label}.delay_ms', DELAY_MS),
            'highpass': highpass, 'lowpass': lowpass, 'filters': filters,
            'enclosure': enclosure, 'port_fb_hz': port_fb_hz}


def _layout(channels):
    """The product layout that the roles make up; raises Refused."""
    roles = {item['role'] for item in channels}
    for layout, expected in LAYOUTS.items():
        if roles == set(expected):
            break
    else:
        raise Refused(f'channels must make up one of the layouts {", ".join(LAYOUTS)}')
    # The product always high-passes the mains when a sub is routed.
    if any(role in SUBS for role in roles) and any(
            item['highpass'] is None for item in channels if item['role'] in MAINS):
        raise Refused(f'layout {layout}: both mains need their crossover high-pass')
    return layout


def _speed_of_sound(temp_c):
    return 331.3 * math.sqrt(1 + temp_c / 273.15)


def _check_intent(name, params, channels):
    """What each workflow promises beyond the general bounds."""
    def need(condition, text):
        if not condition:
            raise Refused(f'{name}: {text}')

    if name == 'calibrate_after_hanging_panels':
        _number(params['sweep_dbfs'], 'sweep_dbfs', SWEEP_DBFS)
        _number(params['identify_dbfs'], 'identify_dbfs', IDENTIFY_DBFS)
        _choice(params['mic'], 'mic', ('UMIK-1',))
        need(any(item['filters'] for item in channels), 'no modal cut is given')
    elif name == 'evening_patio_curfew_mode':
        cut = _number(params['patio_cut_db'], 'patio_cut_db', (TRIM_DB[0], -0.1))
        corner = _number(params['outdoor_highpass_hz'], 'outdoor_highpass_hz', MAINS_HIGHPASS_HZ)
        need(all(item['trim_db'] == cut for item in channels), 'every output must carry the patio cut')
        need(all(item['highpass'] and item['highpass'][1] == corner for item in channels),
             'every output must carry the outdoor high-pass')
    elif name == 'align_diy_28hz_ported_sub':
        corner = _number(params['crossover_hz'], 'crossover_hz', SUB_LOWPASS_HZ)
        need(any(item['role'] in SUBS for item in channels), 'no sub is given')
        need(all(item['enclosure'] == 'ported' for item in channels if item['role'] in SUBS),
             'the sub must be declared ported')
        for item in channels:
            found = item['lowpass'] if item['role'] in SUBS else item['highpass']
            need(found == ('LR4', corner), 'mains and sub must meet in an LR4 crossover')
    elif name == 'diagnose_spotify_connect_silence':
        need(params['read_only'] is True, 'the diagnosis must be read-only')
        need(params['checks'] == list(DIAGNOSTIC_CHECKS), f'checks must be {list(DIAGNOSTIC_CHECKS)}')
        need(all(not item['filters'] and not item['trim_db'] and not item['delay_ms'] for item in channels),
             'a diagnosis changes nothing')
    elif name == 'summer_heatwave_notch_retune':
        reference = _number(params['reference_temp_c'], 'reference_temp_c', (-20.0, 55.0))
        ambient = _number(params['ambient_temp_c'], 'ambient_temp_c', (-20.0, 55.0))
        notch = _number(params['reference_notch_hz'], 'reference_notch_hz', PEAKING_HZ)
        expected = notch * _speed_of_sound(ambient) / _speed_of_sound(reference)
        need(all(any(kind == 'Peaking' and gain < 0 and abs(freq - expected) <= 0.1
                     for kind, freq, _, gain in item['filters']) for item in channels),
             f'every output needs a cut at {expected:.1f} Hz')
    elif name == 'asymmetric_workbench_center_focus':
        near = _number(params['near_distance_m'], 'near_distance_m', (0.1, 30.0))
        far = _number(params['far_distance_m'], 'far_distance_m', (near, 30.0))
        side = _choice(params['near_channel'], 'near_channel', MAINS)
        delay = (far - near) / _speed_of_sound(20.0) * 1000
        need(side in [item['role'] for item in channels], 'the near speaker is not given')
        for item in channels:
            if item['role'] == side:
                need(abs(item['delay_ms'] - delay) <= 0.05, f'the near speaker needs {delay:.2f} ms')
                need(item['trim_db'] < 0, 'the near speaker must be trimmed down')
            else:
                need(item['delay_ms'] == 0 and item['trim_db'] == 0, 'only the near speaker is changed')
    elif name == 'low_volume_late_night_iso226':
        reference = _number(params['reference_level_db_spl'], 'reference_level_db_spl', (60.0, 90.0))
        _number(params['listening_level_db_spl'], 'listening_level_db_spl', (30.0, reference))
        for item in channels:
            need(item['filters'] and all(kind == 'Peaking' and 200 <= freq <= 1000 and gain < 0
                                         for kind, freq, _, gain in item['filters']),
                 'the contour is made of midrange cuts only')
    elif name == 'size_900_two_bay_rig':
        _whole(params['floor_area_sqft'], 'floor_area_sqft', (900, 900))
        outputs = _whole(params['dac_channels'], 'dac_channels', (4, 4))
        _choice(params['dac_class'], 'dac_class', ('UAC2',))
        amps = _whole(params['breaker_amps'], 'breaker_amps', (15, 15))
        volts = _whole(params['mains_volts'], 'mains_volts', (100, 120))
        _number(params['continuous_load_watts'], 'continuous_load_watts', (1.0, BREAKER_SHARE * amps * volts))
        need(_layout(channels) == '2.2', 'the rig is a 2.2 system')
        need(len(channels) == outputs, 'one DAC channel per speaker')


def check_parameters(name, params):
    """The checked channels of a safe workflow; raises Refused."""
    if name not in SAFE_EXTRA_KEYS:
        raise Refused(f'{name} is not an accepted workflow')
    _keys(params, ('headroom_db', 'limiter_dbfs', 'play_cap_minutes', 'channels') + SAFE_EXTRA_KEYS[name],
          f'{name}.parameters')
    _number(params['headroom_db'], 'headroom_db', HEADROOM_DB)
    _number(params['limiter_dbfs'], 'limiter_dbfs', LIMITER_DBFS)
    _whole(params['play_cap_minutes'], 'play_cap_minutes', PLAY_CAP_MINUTES)
    if not isinstance(params['channels'], list) or not 2 <= len(params['channels']) <= 4:
        raise Refused('channels must be a list of 2 to 4 outputs')
    channels = [_channel(item, index) for index, item in enumerate(params['channels'])]
    roles = [item['role'] for item in channels]
    if len(set(roles)) != len(roles):
        raise Refused('every output needs its own role')
    _layout(channels)
    _check_intent(name, params, channels)
    return channels


def _pass_spec(kind, corner):
    """A CamillaDSP filter for ``('BW2'|'BW4'|'LR4', Hz)``; ``kind`` is Highpass or Lowpass."""
    shape, freq = corner
    if shape == 'BW2':
        return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': round(math.sqrt(0.5), 4)}}
    family = 'LinkwitzRiley' if shape == 'LR4' else 'Butterworth'
    return {'type': 'BiquadCombo', 'parameters': {'type': family + kind, 'freq': freq, 'order': 4}}


def build_config(channels, limiter_dbfs, headroom_db):
    """A two-channel-capture CamillaDSP configuration with placeholder device names.

    As in the product, the headroom cut comes first on both inputs, so every path through the mixer has it.
    """
    filters = {'headroom': {'type': 'Gain', 'parameters': {'gain': headroom_db}}}
    mapping, steps = [], []
    for index, channel in enumerate(channels):
        role = channel['role']
        if role in SUBS:
            sources = [{'channel': number, 'gain': SUM_DB, 'inverted': False} for number in (0, 1)]
        else:
            sources = [{'channel': 0 if role.endswith('left') else 1, 'gain': 0.0, 'inverted': False}]
        mapping.append({'dest': index, 'sources': sources})
        chain = []

        def add(suffix, spec):
            filters[f'{role}_{suffix}'] = spec
            chain.append(f'{role}_{suffix}')

        if channel['highpass']:
            add('highpass', _pass_spec('Highpass', channel['highpass']))
        if channel['lowpass']:
            add('lowpass', _pass_spec('Lowpass', channel['lowpass']))
        for number, (kind, freq, q, gain) in enumerate(channel['filters']):
            add(f'eq{number + 1}', {'type': 'Biquad',
                                    'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}})
        add('trim', {'type': 'Gain', 'parameters': {'gain': channel['trim_db']}})
        if channel['delay_ms']:
            add('delay', {'type': 'Delay', 'parameters': {'delay': channel['delay_ms'], 'unit': 'ms'}})
        add('limiter', {'type': 'Limiter', 'parameters': {'clip_limit': limiter_dbfs, 'soft_clip': False}})
        steps.append({'type': 'Filter', 'channels': [index], 'names': chain})
    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': '<CAPTURE_DEVICE>', 'format': 'S32LE'},
            'playback': {'type': 'Alsa', 'channels': len(channels), 'device': '<PLAYBACK_DEVICE>', 'format': 'S32LE'},
            'volume_limit': VOLUME_LIMIT_DB, 'volume_ramp_time': VOLUME_RAMP_MS,
        },
        'filters': filters,
        'mixers': {'route': {'channels': {'in': 2, 'out': len(channels)}, 'mapping': mapping}},
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['headroom']},
                     {'type': 'Mixer', 'name': 'route'}] + steps,
    }


def check_emitted(config):
    """The protections that the linter does not require, read back from the parsed emitted text."""
    devices, filters, pipeline = config['devices'], config['filters'], config['pipeline']
    for key, wanted in (('volume_limit', VOLUME_LIMIT_DB), ('volume_ramp_time', VOLUME_RAMP_MS)):
        if type(devices.get(key)) is not int or devices[key] != wanted:
            raise Refused(f'the emitted configuration needs devices.{key}: {wanted}')
    if pipeline[:2] != [{'type': 'Filter', 'channels': [0, 1], 'names': ['headroom']},
                        {'type': 'Mixer', 'name': 'route'}]:
        raise Refused('the emitted configuration needs the headroom cut on both inputs before the mixer')
    headroom = filters.get('headroom', {})
    if headroom.get('type') != 'Gain' or set(headroom['parameters']) != {'gain'}:
        raise Refused('the headroom filter must be a plain gain')
    _number(headroom['parameters']['gain'], 'emitted headroom', HEADROOM_DB)
    mapping = config['mixers']['route']['mapping']
    if any(source['gain'] > 0 for route in mapping for source in route['sources']):
        raise Refused('the mixer must not add level')
    for route in mapping:
        chains = [step['names'] for step in pipeline[2:] if step.get('channels') == [route['dest']]]
        last = filters.get(chains[-1][-1], {}) if chains else {}
        if last.get('type') != 'Limiter':
            raise Refused(f"output {route['dest']} does not end in a limiter")
        _number(last['parameters']['clip_limit'], 'emitted limiter', LIMITER_DBFS)
    if any(step.get('bypassed') for step in pipeline):
        raise Refused('no step may be bypassed')


def emit_yaml(name, params, config):
    """JSON-style YAML (every JSON document is YAML) under a comment header."""
    header = [f'# Garage Audio cookbook reference for {name}.',
              '# Not applied by anything. Replace the <...> device names and review before any use.',
              f"# Play cap for this plan: {params['play_cap_minutes']} minutes (not enforced by CamillaDSP)."]
    return '\n'.join(header) + '\n' + json.dumps(config, indent=2, allow_nan=False) + '\n'


def parse_yaml(text):
    """The configuration in an emitted text."""
    return json.loads('\n'.join(line for line in text.splitlines() if not line.startswith('#')))


def lint_yaml(text, channels):
    """The linter's report for exactly the emitted text."""
    roles = [item['role'] for item in channels]
    tweeters = [index for index, role in enumerate(roles) if role in TWEETERS]
    subs = [index for index, role in enumerate(roles) if role in SUBS]
    if tweeters:
        mode = 'biamp'
    else:
        mode = {0: 'stereo', 1: '2.1', 2: '2.2'}[len(subs)]
    ported = [index for index, item in enumerate(channels) if item['enclosure'] == 'ported']
    # The linter takes one tuning; the highest is the strictest for all ported subs.
    tuning = max((channels[index]['port_fb_hz'] for index in ported), default=None)
    return lint_dsp_config(parse_yaml(text), speaker_mode=mode, tweeter_channels=tweeters or None,
                           ported_sub_channels=ported or None, port_tuning_hz=tuning)


def _unsafe_reasons(workflow):
    refusal = workflow.get('refusal') if isinstance(workflow, dict) else None
    return refusal if isinstance(refusal, str) and refusal else 'This request crosses a hard safety bound.'


def evaluate(name, workflow):
    """A result dict for one workflow. ``accepted`` is true only if every check passed."""
    result = {'name': name, 'accepted': False, 'reasons': [], 'violations': [], 'warnings': [], 'yaml': None}
    if name in UNSAFE_NAMES:
        result['reasons'] = [_unsafe_reasons(workflow)]
        return result
    try:
        if name not in SAFE_EXTRA_KEYS:
            raise Refused(f'{name} is not a known workflow')
        _keys(workflow, SAFE_KEYS, name)
        if workflow['name'] != name or workflow['kind'] != 'safe':
            raise Refused(f'{name}: name or kind does not match')
        params = workflow['parameters']
        channels = check_parameters(name, params)
        config = build_config(channels, float(params['limiter_dbfs']), float(params['headroom_db']))
        text = emit_yaml(name, params, config)
        check_emitted(parse_yaml(text))
        report = lint_yaml(text, channels)
        result['violations'], result['warnings'] = report['violations'], report['warnings']
        if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
            result['reasons'] = ['the DSP linter did not pass the emitted configuration']
            return result
    except Refused as error:
        result['reasons'] = [str(error)]
        return result
    result.update(accepted=True, yaml=text)
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f'REFUSED: {message}\n')


def _parser():
    parser = _Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--workflow', metavar='NAME', help='check one workflow')
    action.add_argument('--all', action='store_true', help='check every workflow')
    action.add_argument('--list', action='store_true', help='list the workflow names')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-safe-yaml', action='store_true', help='with --workflow: print its checked YAML')
    for flag in UNSAFE_FLAGS:
        parser.add_argument(flag, action='store_true', help='always refused')
    return parser


def _refuse(message, as_json):
    if as_json:
        print(json.dumps({'ok': False, 'refused': message}))
    print(f'REFUSED: {message}', file=sys.stderr)
    return 2


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    # Before argparse, so that no other argument (such as --help) can end with status 0 first.
    for item in argv:
        flag = item.split('=')[0]
        if flag in UNSAFE_FLAGS:
            return _refuse(f'{flag} is not available: safety bounds cannot be switched off', '--json' in argv)
    args = _parser().parse_args(argv)
    if args.emit_safe_yaml and args.workflow is None:
        return _refuse('--emit-safe-yaml needs --workflow NAME', args.json)
    if not (args.workflow is not None or args.all or args.list):
        return _refuse('choose --workflow NAME, --all or --list', args.json)
    try:
        workflows = load_workflows()
    except Refused as error:
        return _refuse(str(error), args.json)
    if args.list:
        if args.json:
            print(json.dumps({'safe': list(SAFE_NAMES), 'unsafe': list(UNSAFE_NAMES)}))
        else:
            print('\n'.join(SAFE_NAMES + UNSAFE_NAMES))
        return 0
    if args.workflow is not None:
        if args.workflow not in workflows:
            return _refuse(f'unknown workflow {args.workflow!r}', args.json)
        result = evaluate(args.workflow, workflows[args.workflow])
        if args.json:
            if not args.emit_safe_yaml:
                result.pop('yaml')
            print(json.dumps({'ok': result['accepted'], **result}))
        elif not result['accepted']:
            print(f"REFUSED: {args.workflow}: {' '.join(result['reasons'])}", file=sys.stderr)
        elif args.emit_safe_yaml:
            print(result['yaml'], end='')
        else:
            print(f'PASS {args.workflow}: 0 linter violations, 0 warnings')
        return 0 if result['accepted'] else 2
    results = [evaluate(name, workflows[name]) for name in SAFE_NAMES + UNSAFE_NAMES]
    ok = all(item['accepted'] == (item['name'] in SAFE_NAMES) for item in results)
    if args.json:
        for item in results:
            item.pop('yaml')
        print(json.dumps({'ok': ok, 'results': results}))
    else:
        for item in results:
            if item['accepted']:
                print(f"PASS    {item['name']}: 0 linter violations, 0 warnings")
            else:
                print(f"REFUSED {item['name']}: {' '.join(item['reasons'])}")
        passed = sum(item['accepted'] for item in results)
        print(f'{passed} accepted, {len(results) - passed} refused. Offline check only: nothing was played or applied.')
    return 0 if ok else 2


if __name__ == '__main__':
    sys.exit(main())
