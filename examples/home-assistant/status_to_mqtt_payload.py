#!/usr/bin/env python3
"""Turn Garage Audio status JSON into MQTT payloads for Home Assistant.

Reads the reply of GET /api/status, or only its "result" object, from a file or stdin, and prints strict JSON.
Standard library only. It opens no network connection: fetching the status and publishing the output are your job.

  python3 examples/home-assistant/status_to_mqtt_payload.py --state status.json
  python3 examples/home-assistant/status_to_mqtt_payload.py --discovery < status.json

--state (the default) prints one object for one state topic. --discovery prints a list of
{"topic", "payload", "retain"} messages for Home Assistant's MQTT discovery.

NaN, Infinity and numbers too large for a float are read as null. A missing field, or one with the wrong type, is null
too. Only a fixed set of fields is printed. Keys that look like credentials are dropped before anything is read, and
"redacted" lists where they were.

Exit status: 0 for valid input, also when it is an error reply of the dashboard ("ok" is then false);
1 if the input cannot be read or is not a JSON object of the expected shape; 2 on a usage error.
Guide: docs/guides/home-assistant-and-webhooks.md
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

MAX_BYTES = 4 * 1024 * 1024
MAX_REDACTED = 50
EXPIRE_AFTER = 300              # seconds without a new state before Home Assistant shows "unavailable"
MAX_SECONDS = 86400             # the bound of audio_public.py for deadline_remaining
# Values of audio.readback.readiness (audio_container.py) in which the worker can play or is in use.
READY = frozenset(('awaiting_source', 'waiting_for_play', 'playing', 'paused', 'measuring'))
SECRET = re.compile(r'token|secret|passw|cookie|csrf|authorization|credential|api[_-]?key', re.IGNORECASE)
CAMEL = re.compile(r'(?<=[a-z0-9])(?=[A-Z])')


class InputError(ValueError):
    """Input that cannot be used; the text is for the user and never quotes the input."""


# ---- input ---------------------------------------------------------------------------------------
def _float(text):
    value = float(text)
    return value if math.isfinite(value) else None


def parse(text, name='input'):
    """The JSON object in ``text``, with non-finite numbers as None."""
    try:
        value = json.loads(text, parse_constant=lambda _: None, parse_float=_float)
    except (ValueError, RecursionError):
        raise InputError(f'{name} is empty or not valid JSON') from None
    if not isinstance(value, dict):
        raise InputError(f'{name} is not a JSON object')
    return value


def read(path):
    """The JSON object in a file, or on stdin for '-'."""
    name = 'stdin' if path == '-' else path
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            with Path(path).open('rb') as file:
                data = file.read(MAX_BYTES + 1)
        text = data.decode('utf-8-sig')
    except OSError as error:
        raise InputError(f'cannot read {name}: {error.strerror or "I/O error"}') from None
    except ValueError:              # not UTF-8, or a path with a NUL
        raise InputError(f'cannot read {name} as UTF-8 text') from None
    if len(data) > MAX_BYTES:
        raise InputError(f'{name} is larger than {MAX_BYTES} bytes')
    return parse(text, name)


def secret_like(key):
    words = re.split(r'[^a-z0-9]+', CAMEL.sub('_', key).lower())
    return bool(SECRET.search(key)) or 'key' in words or 'keys' in words


def redact(value):
    """(copy of ``value`` without credential-like keys, dotted paths of what was dropped)."""
    dropped = []

    def walk(item, path):
        if isinstance(item, list):
            return [walk(entry, (*path, str(index))) for index, entry in enumerate(item)]
        if not isinstance(item, dict):
            return item
        kept = {}
        for key, entry in item.items():
            place = (*path, key if re.fullmatch(r'[\w-]{1,40}', key) else '?')
            if secret_like(key):
                dropped.append('.'.join(place))
            else:
                kept[key] = walk(entry, place)
        return kept
    return walk(value, ()), sorted(dropped)[:MAX_REDACTED]


def unwrap(data, name='input'):
    """(result object, error code) of a dashboard envelope or of a bare result."""
    if not ('ok' in data or {'result', 'error'} <= set(data)):
        return data, None
    if data.get('ok') is True:
        if not isinstance(data.get('result'), dict):
            raise InputError(f'{name} says "ok" but has no "result" object')
        return data['result'], None
    return {}, _text(_dict(data.get('error')).get('code')) or 'unknown_error'


# ---- field access: the right type, or None -----------------------------------------------------------
def _dict(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return value if isinstance(value, str) and 0 < len(value) <= 120 else None


def _flag(value):
    return value if isinstance(value, bool) else None


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MAX_SECONDS:
        return None
    return round(value)


# ---- output --------------------------------------------------------------------------------------
def build_state(status, scenes=None):
    """The object for the state topic. ``scenes``: a scene_list reply, or None."""
    status, redacted = redact(status)
    result, error = unwrap(status, 'the status')
    audio = _dict(result.get('audio'))
    readback = _dict(audio.get('readback'))     # null in native mode and when the worker does not answer
    available = _flag(audio.get('available'))
    readiness = _text(readback.get('readiness'))
    state = {
        'ok': error is None,
        'error': error or _text(_dict(audio.get('error')).get('code')),
        'version': _text(result.get('version')),
        'deployment_mode': _text(result.get('deployment_mode')),
        'audio_available': available,
        'ready': error is None and available is True and readiness in READY and readback.get('standby') is not True,
        'readiness': readiness,
        'audio_state': _text(readback.get('state')),
        'reason': _text(readback.get('reason')),
        'device_open': _flag(readback.get('device_open')),
        'play_cap_remaining_seconds': _seconds(readback.get('deadline_remaining')),
    }
    if scenes is not None:
        scenes, dropped = redact(scenes)
        listing, error = unwrap(scenes, 'the scene list')
        if error:
            raise InputError(f'the scene list is an error reply: {error}')
        if 'active' not in listing:
            raise InputError('the scene list has no "active" field; expected the reply of scene_list')
        active = _dict(listing['active'])
        state.update(active_scene=_text(active.get('id')), active_scene_name=_text(active.get('name')),
                     active_scene_expired=_flag(active.get('expired')))
        redacted += ['scenes.' + path for path in dropped]
    state['redacted'] = redacted
    return state


def _binary(field):
    """A template that is ON, OFF, or None, which Home Assistant shows as unknown."""
    return f"{{{{ {{true: 'ON', false: 'OFF'}}.get(value_json.{field}, 'None') }}}}"


def build_discovery(state, node_id='garage_audio', topic_prefix='garage_audio', discovery_prefix='homeassistant'):
    """The discovery messages for the entities that ``state`` can feed."""
    device = {'identifiers': [node_id], 'name': 'Garage Audio', 'manufacturer': 'Garage Audio'}
    if state['version']:
        device['sw_version'] = state['version']
    entities = [
        ('binary_sensor', 'connectivity', {
            'name': 'Audio worker', 'device_class': 'connectivity', 'entity_category': 'diagnostic',
            'value_template': _binary('audio_available')}),
        ('binary_sensor', 'ready', {'name': 'Ready', 'icon': 'mdi:speaker', 'value_template': _binary('ready')}),
        ('binary_sensor', 'device_open', {'name': 'DAC open', 'icon': 'mdi:audio-input-stereo-minijack',
                                          'value_template': _binary('device_open')}),
        ('sensor', 'audio_state', {'name': 'Audio state', 'icon': 'mdi:play-pause',
                                   'value_template': '{{ value_json.audio_state }}'}),
        ('sensor', 'play_cap_remaining', {
            'name': 'Play time left', 'device_class': 'duration', 'unit_of_measurement': 's',
            'value_template': '{{ value_json.play_cap_remaining_seconds }}'}),
    ]
    if 'active_scene' in state:
        entities.append(('sensor', 'active_scene', {
            'name': 'Active scene', 'icon': 'mdi:tune-vertical',
            'value_template': "{{ value_json.active_scene or 'no scene' }}"}))
    return [{'topic': f'{discovery_prefix}/{component}/{node_id}/{key}/config',
             'payload': {**fields, 'unique_id': f'{node_id}_{key}',
                         'state_topic': f'{topic_prefix}/{node_id}/state', 'expire_after': EXPIRE_AFTER,
                         'device': device,
                         'origin': {'name': 'garage-audio status_to_mqtt_payload'}},
             'retain': True} for component, key, fields in entities]


def _node(text):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', text):
        raise argparse.ArgumentTypeError('use 1 to 64 letters, digits, "_" or "-"')
    return text


def _prefix(text):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}(?:/[A-Za-z0-9_-]{1,64}){0,7}', text):
        raise argparse.ArgumentTypeError('use topic levels of letters, digits, "_" or "-", separated by "/"')
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Turn Garage Audio status JSON into MQTT payloads for Home Assistant. No network access.',
        epilog='Exit status: 0 valid input (also an error reply of the dashboard), 1 unusable input, 2 usage error.')
    parser.add_argument('status', nargs='?', default='-', metavar='FILE',
                        help='reply of GET /api/status, or its result object; "-" or nothing reads stdin')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--state', action='store_true', help='print the state object (default)')
    mode.add_argument('--discovery', action='store_true', help='print the list of discovery messages')
    parser.add_argument('--scenes', metavar='FILE',
                        help='reply of the scene_list operation; adds the active scene, which /api/status does not have')
    parser.add_argument('--node-id', type=_node, default='garage_audio', metavar='ID',
                        help='id of this system in topics and unique ids (default: %(default)s)')
    parser.add_argument('--topic-prefix', type=_prefix, default='garage_audio', metavar='TOPIC',
                        help='the state topic is TOPIC/ID/state (default: %(default)s)')
    parser.add_argument('--discovery-prefix', type=_prefix, default='homeassistant', metavar='TOPIC',
                        help='discovery prefix of Home Assistant (default: %(default)s)')
    args = parser.parse_args(argv)
    if args.status == args.scenes == '-':
        parser.error('only one of the two inputs can be stdin')
    try:
        state = build_state(read(args.status), None if args.scenes is None else read(args.scenes))
        output = build_discovery(state, args.node_id, args.topic_prefix, args.discovery_prefix) if args.discovery else state
        text = json.dumps(output, allow_nan=False)
    except (InputError, RecursionError) as error:
        print(f'status_to_mqtt_payload: {error}', file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
