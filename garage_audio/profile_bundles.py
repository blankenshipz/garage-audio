"""Portable bundles of scenes, DSP snapshots, room profiles and guided-tuning profiles (stdlib only).

A bundle is one JSON document. ``export_bundle`` collects the stored records of a state directory
without what belongs to one host; ``validate_bundle`` checks a document; ``diff_bundle`` compares it
with a state directory; ``import_bundle`` stores it after saving the previous files;
``rollback_import`` puts those back.

Only stored records are read and written. Nothing here plays sound, sets a volume, applies a
configuration or contacts anything, and the active scene and its revert record stay as they are.

Every public function returns a JSON-ready dict with ``ok``. A refusal is ``{'ok': False, 'error':
{'code', 'message', 'requirements'}}`` and has changed nothing, unless its message says otherwise.

Limits are not defined here: filters, scenes, configurations, protection and guided-tuning records go
through the checks of the modules that own them. ``_hard_limits`` looks at every field again, wherever
it is, so that an unknown structure cannot carry a boost or a weakened protection either.
"""
import base64
import copy
import datetime
import errno
import fcntl
import functools
import hashlib
import ipaddress
import json
import os
import re
import secrets
import stat
import time
from contextlib import contextmanager

from . import audio_config, audio_device, dsp_snapshots, guided_tuning, listening_scenes, private_records
from . import support_bundle, target_curve
from .capability_registry import CapabilityError

FORMAT, SCHEMA_VERSION = 'garage-audio-profile-bundle', 1
BACKUP_FORMAT, BACKUP_SCHEMA = 'garage-audio-bundle-backup', 1
BACKUP_DIRECTORY = 'bundle-backups'
FIELDS = {'format', 'schema_version', 'created_at', 'bundle_name', 'sections', 'digest'}
SECTIONS = ('listening_scenes', 'dsp_snapshots', 'room_profiles', 'guided_tuning_profiles')
MODES = ('merge', 'replace')
MAX_BYTES = 16 * 1024 * 1024
MAX_BACKUP_BYTES = 64 * 1024 * 1024
MAX_NAME, MAX_ERRORS = 120, 50
MAX_REVISION = 2 ** 53 - 1  # a larger one is not exact in a browser, and a huge one does not fit any float
MAX_RECORD = 1024 * 1024  # as room_profiles.MAX_RECORD; that module needs jsonschema, so it is not imported
MAX_ITEMS = {'listening_scenes': listening_scenes.MAX_SCENES, 'dsp_snapshots': dsp_snapshots.MAX_SNAPSHOTS,
             'room_profiles': 128, 'guided_tuning_profiles': 128}
VOLUME_CEILING = listening_scenes.VOLUME_CEILING
DURATION_MINUTES = (1, listening_scenes.MAX_DURATION_MINUTES)

SCENES_FILE, SNAPSHOTS_FILE = 'listening-scenes.json', 'dsp-snapshots.json'
ROOMS, PROFILES, GUIDED = 'room-domain/rooms', 'room-domain/profiles', guided_tuning.PROFILE_DIRECTORY
# The only files an import or a rollback can touch, relative to the state directory.
WRITABLE = re.compile(rf'{re.escape(SCENES_FILE)}|{re.escape(SNAPSHOTS_FILE)}|room-domain/(?:rooms|profiles)/'
                      rf'[a-f0-9]{{32}}\.json|{GUIDED}/{guided_tuning.PROFILE_NAME.pattern}(?:\.snapshot)?\.json')
DIRECTORIES = ('room-domain', ROOMS, PROFILES, GUIDED)
HEX_ID = re.compile('[a-f0-9]{32}')
BACKUP_ID = re.compile(r'\d{8}T\d{6}Z-[a-f0-9]{8}')

PROFILE_FIELDS = ('id', 'room_id', 'name', 'kind', 'notes', 'fit_positions', 'verify_positions', 'channels',
                  'target', 'archived')
ROOM_FIELDS = ('id', 'name', 'notes', 'annotations')
GUIDED_FIELDS = {'schema', 'kind', 'name', 'session_id', 'committed_unix', 'snapshot_id', 'state', 'baseline',
                 'target_curve', 'applied_live', 'auditioned', 'measurement_source', 'acoustic_improvement_verified'}
GUIDED_SNAPSHOT_FIELDS = {'schema', 'kind', 'name', 'session_id', 'snapshot_id', 'captured_unix', 'source',
                          'state', 'sha256'}
BAD_CONTENT = (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, CapabilityError)


class BundleError(CapabilityError):
    """A refusal with a stable ``code``; see docs/profile-bundles.md for the list."""


def _reported(function):
    """Return a refusal instead of raising it."""
    @functools.wraps(function)
    def call(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except BundleError as error:
            return {'ok': False, 'error': error.payload()}
    return call


def _invalid(message, *requirements):
    return BundleError('invalid_arguments', message, requirements)


# ---- what belongs to one host ------------------------------------------------------------------
MASK = '***'  # never longer than what it replaces, so a masked name still fits its limit
HOST_WORDS = {'hostname', 'host', 'ip', 'ipv4', 'ipv6', 'address', 'addresses', 'device', 'devices', 'token', 'tokens',
              'secret', 'secrets', 'password', 'passwd', 'passphrase', 'credential', 'credentials', 'apikey',
              'tailnet', 'serial', 'mac', 'username'}
_SHARED = {'URL credentials', 'JSON web token', 'GitHub token', 'AWS access key', 'e-mail address', 'Tailscale key',
           'tailnet name', 'credential', 'macOS home path'}
HOST_VALUES = (
    *((label, pattern) for label, pattern, _ in support_bundle.EXTRA if label in _SHARED),
    ('bearer token', re.compile(r'(?i)\bbearer\s+[a-z0-9._~+/=-]+')),
    ('API key', re.compile(r'\bsk-[A-Za-z0-9_-]{8,}')),
    ('device path', re.compile(r'/dev/[^\s\'",;]*')),
    ('ALSA device', re.compile(r'(?i)\b(?:plug)?hw:[^\s\'";]+')),
    ('local host name', re.compile(r'(?i)\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:local|localdomain|lan|internal|home\.arpa)\b')),
    ('home path', re.compile(r'/home/[^\s\'",;]+')),
    ('absolute path', re.compile(r'(?<![\w./~<-])/[\w.@+~-]+/[^\s\'",;]*')),
    ('MAC address', re.compile(r'(?i)(?<![0-9a-f])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![0-9a-f])')),
)
IPV4 = re.compile(r'(?<!\d)(?<!\d\.)\d{1,3}(?:\.\d{1,3}){3}(?!\d)(?!\.\d)')
IPV6 = re.compile(r'(?i)[0-9a-f:.]{3,}')  # candidates, for _is_ipv6
MAX_TEXT = 2000  # the longest text any record may hold; longer ones are not searched but refused


def _host_key(key):
    words = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', key).lower()
    words = [word for word in re.split(r'[^a-z0-9]+', words) if word]
    return (any(word in HOST_WORDS or word.startswith(('auth', 'ssh')) for word in words)
            or {'api', 'key'} <= set(words))


def _is_ipv6(text):
    """Is this an address? A time (12:30:45) or a lone ``::`` is not."""
    if text.count(':') < 2: return False
    text = text.strip('.')
    text = text if text.startswith('::') else text.lstrip(':')
    text = text if text.endswith('::') else text.rstrip(':.')
    try:
        ipaddress.IPv6Address(text)
    except ValueError:
        return False
    return text != '::'


def _host_values(text):
    """(label, start, end) of everything in a text that belongs to one host."""
    if len(text) > MAX_TEXT: return [('text too long to check', 0, len(text))]
    found = [(label, *match.span()) for label, pattern in HOST_VALUES for match in pattern.finditer(text)]
    found += [('IPv4 address', *match.span()) for match in IPV4.finditer(text)
              if all(int(part) <= 255 for part in match.group().split('.'))]
    return found + [('IPv6 address', *match.span()) for match in IPV6.finditer(text) if _is_ipv6(match.group())]


def _mask(text):
    for _ in range(3):  # what remains around a mask can match once more
        found = _host_values(text)
        if not found: return text
        end, parts = 0, []
        for _, start, stop in sorted(found, key=lambda item: (item[1], -item[2])):
            if start >= end: parts += [text[end:start], MASK]
            end = max(end, stop)
        text = ''.join([*parts, text[end:]])
    return MASK if _host_values(text) else text


def _part(key):
    """A key as part of a reported path: never a value that should stay private, nor terminal codes."""
    return key if isinstance(key, str) and re.fullmatch(r'[\w-]{1,60}', key) and not _host_values(key) else '?'


def _strip(value, path, removed):
    """A copy without host-specific fields and with host-specific text masked. Paths go to ``removed``."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            where = f'{path}.{_part(key)}'
            if _host_key(key) or _host_values(key): removed.append(where)
            else: out[key] = _strip(item, where, removed)
        return out
    if isinstance(value, list):
        return [_strip(item, f'{path}[{index}]', removed) for index, item in enumerate(value)]
    if isinstance(value, str) and (masked := _mask(value)) != value:
        removed.append(path)
        return masked
    return value


# ---- validation ----------------------------------------------------------------------------------
def _number(value):
    return guided_tuning._number(value)


def _hard_limits(value, path, report):
    """Report every field below ``path`` that breaks a safety or privacy rule, whatever holds it."""
    if isinstance(value, list):
        for index, item in enumerate(value): _hard_limits(item, f'{path}[{index}]', report)
    elif isinstance(value, str):
        for label in sorted({label for label, _, _ in _host_values(value)}):
            report('host_specific', path, f'contains a host-specific value ({label})')
    elif isinstance(value, dict):
        for key, item in value.items():
            where = f'{path}.{_part(key)}'
            if _host_key(key) or _host_values(key):
                report('host_specific', where, 'a bundle does not carry host-specific fields')
            _hard_field(key.lower(), item, where, report)
            _hard_limits(item, where, report)


def _hard_field(key, value, path, report):
    if key in ('gain', 'gain_db') and not (_number(value) and value <= 0):
        report('eq_boost', path, 'a filter gain must be a number at or below 0 dB')
    elif key in ('trim_db', 'sub_trim_db', 'sub_trim') and value is not None and not (_number(value) and value <= 0):
        report('trim_boost', path, 'a trim must be a number at or below 0 dB')
    elif key == 'headroom_db' and not (_number(value) and value <= -6):
        report('headroom_weakened', path, 'the headroom gain must be at or below -6 dB')
    elif key in ('duration_minutes', 'timer_minutes', 'sleep_timer_minutes') and value is not None \
            and not (type(value) is int and DURATION_MINUTES[0] <= value <= DURATION_MINUTES[1]):
        report('duration_out_of_range', path, 'a duration is a whole number from %d to %d minutes' % DURATION_MINUTES)
    elif key in ('max_volume_pct', 'max_volume', 'volume_ceiling', 'volume_ceiling_pct') and value is not None \
            and not (type(value) is int and VOLUME_CEILING[0] <= value <= VOLUME_CEILING[1]):
        report('volume_ceiling_out_of_range', path, 'a volume ceiling is a whole number from %d to %d' % VOLUME_CEILING)
    elif key == 'tweeter_highpass_hz' and not (_number(value) and value >= audio_config.TWEETER_HIGHPASS_MIN_HZ):
        report('tweeter_highpass_low', path, 'the tweeter high-pass must be at or above the protection floor of '
               f'{audio_config.TWEETER_HIGHPASS_MIN_HZ} Hz')
    elif key == 'limiter_db' and not (_number(value)
                                      and audio_device.LIMITER_DB[0] <= value <= audio_device.LIMITER_DB[1]):
        report('limiter_weakened', path, 'the limiter must be at %g to %g dBFS' % audio_device.LIMITER_DB)
    elif key in ('limiter', 'limiter_enabled', 'protection', 'protection_enabled') \
            and value is not True and not (isinstance(value, dict) and value):
        report('limiter_weakened', path, 'the limiter and the protection cannot be switched off')
    elif 'bypass' in key and value is not False:
        report('limiter_weakened', path, 'a bundle cannot bypass anything')


def _text(value, low, high, allowed=''):
    return (isinstance(value, str) and low <= len(value.strip()) and len(value) <= high
            and dsp_snapshots._refused_character(value, allowed) is None)


def _is_id(value):
    return isinstance(value, str) and HEX_ID.fullmatch(value) is not None


def _between(value, low, high):
    return _number(value) and low <= value <= high


def _exact(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValueError('exactly these fields are required: ' + ', '.join(sorted(fields)))


def _need(condition, message):
    if not condition: raise ValueError(message)


def _check_scene(scene):
    if found := listening_scenes.problems(scene): raise ValueError('; '.join(found))
    _need(scene['id'] not in listening_scenes.BUILTIN_IDS, 'a built-in scene cannot be replaced')


def _check_dsp_snapshot(record):
    _need(dsp_snapshots._usable(record), 'not a complete snapshot record')
    _need(0 <= record['revision'] <= MAX_REVISION, f'revision must be from 0 to {MAX_REVISION}')
    dsp_snapshots._check_text(record['name'], record['note'])
    audio_config.validate_spec(record['configuration'], audio_config.MAX_CHANNELS)


def _check_room(room, identifier):
    _exact(room, ROOM_FIELDS)
    _need(room['id'] == identifier, 'room: not the room of this profile')
    _need(_text(room['name'], 1, 120) and _text(room['notes'], 0, 2000, '\n\r\t'), 'room: invalid name or notes')
    items = room['annotations']
    _need(isinstance(items, list) and len(items) <= 32, 'room: at most 32 annotations')
    placement = {'mic_height_m', 'orientation'}
    for item in items:
        _need(isinstance(item, dict) and {'id', 'kind', 'label', 'x', 'y'} <= set(item)
              and not set(item) - {'id', 'kind', 'label', 'x', 'y'} - placement, 'room: invalid annotation fields')
        _need(_is_id(item['id']) and item['kind'] in ('speaker', 'listening-area', 'fit', 'verify')
              and _text(item['label'], 1, 80) and _between(item['x'], 0, 1) and _between(item['y'], 0, 1)
              and _between(item.get('mic_height_m', 1), .1, 3) and item.get('orientation', '0') in ('0', '90')
              and (item['kind'] not in ('fit', 'verify') or placement <= set(item)), 'room: invalid annotation')
    _need(len({item['id'] for item in items}) == len(items), 'room: duplicate annotation id')


def _check_room_profile(item):
    """The rules of room_profiles (FIELDS and _validate_plan) for a plan without measurements."""
    _exact(item, (*PROFILE_FIELDS, 'room'))
    _need(_is_id(item['id']) and _is_id(item['room_id']), 'invalid id')
    _need(_text(item['name'], 1, 120) and _text(item['notes'], 0, 2000, '\n\r\t'), 'invalid name or notes')
    _need(item['kind'] in ('whole-room', 'seat', 'area', 'custom'), 'unknown kind')
    _need(type(item['archived']) is bool, 'archived must be true or false')
    fit, verify, channels = item['fit_positions'], item['verify_positions'], item['channels']
    _need(isinstance(fit, list) and 1 <= len(fit) <= 8 and isinstance(verify, list) and 1 <= len(verify) <= 8,
          '1 to 8 fit and verify positions are required')
    for entry in fit:
        _exact(entry, ('position_id', 'weight'))
        _need(_is_id(entry['position_id']) and _between(entry['weight'], 0, 100) and entry['weight'] > 0,
              'invalid fit position')
    _need(all(map(_is_id, verify)), 'invalid verify position')
    _need(len({entry['position_id'] for entry in fit} | set(verify)) == len(fit) + len(verify),
          'fit and verify positions must be different')
    _need(item['kind'] != 'seat' or len(fit) == 1, 'a seat has one fit position')
    _need(item['kind'] != 'whole-room' or len(fit) >= 2, 'a whole room has at least two fit positions')
    _need(channels in (['left', 'right'], ['left', 'right', 'sub']), 'channels: left, right and optionally sub')
    target_curve.validate(item['target'])
    if item['room'] is not None: _check_room(item['room'], item['room_id'])


def _check_guided(item):
    _exact(item, ('name', 'profile', 'snapshot'))
    name, profile, snapshot = item['name'], item['profile'], item['snapshot']
    _need(isinstance(name, str) and guided_tuning.PROFILE_NAME.fullmatch(name), 'invalid profile name')
    _exact(profile, GUIDED_FIELDS)
    records = [(profile, 'guided-tuning-profile')]
    baseline = profile['baseline']
    guided_tuning._check_snapshot(baseline)
    state = guided_tuning.check_dsp_state(profile['state'], baseline['state'])
    guided_tuning._check_target(profile['target_curve'])
    _need(_number(profile['committed_unix']) and _is_id(profile['snapshot_id']), 'invalid time or snapshot id')
    _need(type(profile['auditioned']) is bool and profile['applied_live'] is False
          and profile['acoustic_improvement_verified'] is False
          and profile['measurement_source'] in guided_tuning.SOURCES, 'invalid provenance')
    captured = [baseline]
    if snapshot is not None:
        _exact(snapshot, GUIDED_SNAPSHOT_FIELDS)
        records.append((snapshot, 'guided-tuning-snapshot'))
        captured.append({key: snapshot[key] for key in ('snapshot_id', 'captured_unix', 'source', 'state', 'sha256')})
        guided_tuning._check_snapshot(captured[1], baseline['state'])
        _need(snapshot['snapshot_id'] == profile['snapshot_id'], 'the snapshot is not the one of this profile')
        _need(guided_tuning.check_dsp_state(snapshot['state'], baseline['state']) == state,
              'the snapshot holds another configuration than the profile')
    for record in captured:
        _need(_is_id(record['snapshot_id']) and _number(record['captured_unix']) and _text(record['source'], 0, 60),
              'invalid snapshot provenance')
    for record, kind in records:
        _need(type(record['schema']) is int and record['schema'] == guided_tuning.SCHEMA and record['kind'] == kind
              and record['name'] == name and _is_id(record['session_id']), 'not a ' + kind.replace('-', ' '))


CHECKS = dict(zip(SECTIONS, (_check_scene, _check_dsp_snapshot, _check_room_profile, _check_guided)))


def _identity(section, item):
    return item['name' if section == 'guided_tuning_profiles' else 'id']


def _check_item(section, item, path, report):
    _hard_limits(item, path, report)
    try:
        CHECKS[section](item)
    except BAD_CONTENT as error:
        # KeyError and the like have no readable message; the messages of the checks hold no private value.
        reason = str(error) if isinstance(error, (ValueError, CapabilityError)) else 'not a valid record'
        report('invalid_item', path, reason[:300])


def _check_sections(sections, report):
    if not isinstance(sections, dict) or set(sections) != set(SECTIONS):
        return report('invalid_structure', 'sections', 'exactly these sections are required: ' + ', '.join(SECTIONS))
    rooms = {}
    for section in SECTIONS:
        items, seen = sections[section], set()
        if not isinstance(items, list) or len(items) > MAX_ITEMS[section]:
            report('invalid_structure', section, f'must be a list of at most {MAX_ITEMS[section]} records')
            continue
        for index, item in enumerate(items):
            path = f'{section}[{index}]'
            _check_item(section, item, path, report)
            identifier = item.get('name' if section == 'guided_tuning_profiles' else 'id') \
                if isinstance(item, dict) else None
            if not isinstance(identifier, str): continue  # reported above
            if identifier in seen: report('duplicate_item', path, 'the same id or name occurs twice')
            seen.add(identifier)
            if section == 'room_profiles' and isinstance(room := item.get('room'), dict) \
                    and rooms.setdefault(str(item.get('room_id')), room) != room:
                report('invalid_item', path + '.room', 'two profiles describe the same room differently')


def _refuse_constant(value):
    raise ValueError('not a finite number')


def _parse(data):
    return json.loads(data, parse_constant=_refuse_constant)


def _load(bundle):
    """The document as given or read from a file. BundleError if there is none."""
    if not isinstance(bundle, (str, os.PathLike)): return bundle
    try:
        with os.fdopen(os.open(bundle, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode): raise _invalid('The bundle is not a regular file')
            data = stream.read(MAX_BYTES + 1)
    except (OSError, ValueError) as error:
        reason = getattr(error, 'strerror', None) or 'invalid path'
        raise _invalid(f'The bundle cannot be read: {reason}') from None
    if len(data) > MAX_BYTES:
        raise BundleError('bundle_too_large', f'A bundle has at most {MAX_BYTES} bytes')
    try:
        return _parse(data)
    except (ValueError, RecursionError):
        raise BundleError('bundle_unreadable', 'The file is not valid JSON') from None


def _check_document(bundle, report, warn):
    if not isinstance(bundle, dict) or bundle.get('format') != FORMAT:
        return report('unknown_format', 'format', f'this is not a {FORMAT}')
    version = bundle.get('schema_version')
    if type(version) is not int or version != SCHEMA_VERSION:
        newer = type(version) is int and version > SCHEMA_VERSION
        return report('unsupported_schema_version', 'schema_version',
                      'the bundle is newer than this program; update Garage Audio' if newer else
                      f'only version {SCHEMA_VERSION} is supported')
    if set(bundle) != FIELDS:
        return report('invalid_structure', '', 'exactly these fields are required: ' + ', '.join(sorted(FIELDS)))
    if len(json.dumps(bundle, allow_nan=False)) > MAX_BYTES:
        return report('bundle_too_large', '', f'a bundle has at most {MAX_BYTES} bytes')
    if not _text(bundle['bundle_name'], 1, MAX_NAME) or _host_values(bundle['bundle_name']):
        report('invalid_structure', 'bundle_name', f'1 to {MAX_NAME} characters without host-specific values')
    try:
        datetime.datetime.strptime(bundle['created_at'], '%Y-%m-%dT%H:%M:%SZ')
    except (ValueError, TypeError):
        report('invalid_structure', 'created_at', 'must be a UTC time such as 2026-01-31T12:00:00Z')
    if not isinstance(bundle['digest'], str) or bundle['digest'] != audio_config.digest(bundle['sections']):
        report('digest_mismatch', 'digest', 'the content does not match its checksum: it was damaged or edited')
    _check_sections(bundle['sections'], report)
    if isinstance(bundle['sections'], dict) and not any(bundle['sections'].values()):
        warn('The bundle is empty')


def validate_bundle(bundle_or_path):
    """{'ok', 'errors', 'warnings', 'safety_summary', 'counts'}. Bad content is reported, never raised."""
    return _validate(bundle_or_path)[1]


def _validate(bundle_or_path):
    errors, warnings, codes, document = [], [], set(), None

    def report(code, path, message):
        codes.add(code)
        if len(errors) < MAX_ERRORS: errors.append({'code': code, 'path': path, 'message': message})
        elif len(errors) == MAX_ERRORS: errors.append({'code': 'more_errors', 'path': '', 'message': 'and more'})
    try:
        document = _load(bundle_or_path)
        _check_document(document, report, warnings.append)
    except BundleError as error:
        report(error.code, '', error.message)
    except BAD_CONTENT:
        report('invalid_structure', '', 'the content cannot be read as a bundle')
    sections = document.get('sections') if isinstance(document, dict) else None
    counts = {section: len(sections[section]) if isinstance(sections, dict)
              and isinstance(sections.get(section), list) else 0 for section in SECTIONS}
    summary = {'status': 'refused' if errors else 'passed', 'violations': sorted(codes),
               'eq_gain_max_db': 0.0, 'trim_max_db': 0.0, 'limiter_db': list(audio_device.LIMITER_DB),
               'tweeter_highpass_min_hz': audio_config.TWEETER_HIGHPASS_MIN_HZ,
               'duration_minutes': list(DURATION_MINUTES), 'volume_ceiling_pct': list(VOLUME_CEILING)}
    return document, {'ok': not errors, 'errors': errors, 'warnings': warnings, 'safety_summary': summary,
                      'counts': counts}


def _checked(bundle):
    document, report = _validate(bundle)
    if report['ok']: return document, report
    first = report['errors'][0]
    if first['code'] == 'invalid_arguments': raise _invalid(first['message'])
    raise BundleError('bundle_invalid', f"The bundle is refused: {first['path'] or 'bundle'}: {first['message']}",
                      ['Read the errors of validate; nothing was changed'], errors=report['errors'])


# ---- reading the state directory -----------------------------------------------------------------
def _unsafe(name):
    return BundleError('state_unreadable', f'{name} cannot be used; it was left as it is',
                       ['It must be valid, belong to this user, be private (files 600, directories 700) and not be '
                        'reached through a link'])


@contextmanager
def _root(state_dir, create=False):
    """The private state directory, or None when it does not exist."""
    fd = None
    try:
        fd = private_records.open_root(state_dir, create=create)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError):
        raise _unsafe('The state directory') from None
    try:
        yield fd
    finally:
        if fd is not None: os.close(fd)


@contextmanager
def _folder(root, path, create=False):
    """A private directory below the root, or None when it does not exist. '' is the root itself."""
    fd = os.dup(root)
    try:
        for part in path.split('/') if path else ():
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
            try:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                os.close(fd)
                fd = None
                break
            os.close(fd)
            fd = child
            private_records.check(os.fstat(fd), True)
        yield fd
    finally:
        if fd is not None: os.close(fd)


def _read_bytes(fd, name, limit):
    """The bytes of a private regular file, or None when it does not exist."""
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(handle, 'rb') as stream:
        private_records.check(os.fstat(stream.fileno()))
        data = stream.read(limit + 1)
    if len(data) > limit: raise ValueError('too large')
    return data


class _State:
    """Everything portable in a state directory, as stored. ``files`` holds the exact bytes."""

    def __init__(self, fd):
        self.fd, self.files, self.warnings = fd, {}, []
        self.scenes = self._document(SCENES_FILE, listening_scenes.MAX_BYTES, 'scenes', listening_scenes.EMPTY)
        self.snapshots = self._document(SNAPSHOTS_FILE, dsp_snapshots.MAX_BYTES, 'snapshots',
                                        {'schema': dsp_snapshots.SCHEMA, 'snapshots': []})
        self.rooms, self.profiles = (self._records(path, r'[a-f0-9]{32}', MAX_RECORD) for path in (ROOMS, PROFILES))
        guided = self._records(GUIDED, guided_tuning.PROFILE_NAME.pattern + r'(?:\.snapshot)?', guided_tuning.MAX_BYTES)
        self.guided = {name: {'name': name, 'profile': record, 'snapshot': guided.get(name + '.snapshot')}
                       for name, record in guided.items() if not name.endswith('.snapshot')}
        for name in guided:
            if name.endswith('.snapshot') and name.removesuffix('.snapshot') not in guided:
                self.warnings.append(f'{GUIDED}/{name}.json has no profile and is ignored')

    def _get(self, folder, name, limit):
        path = f'{folder}/{name}' if folder else name
        try:
            with _folder(self.fd, folder) as fd:
                data = None if fd is None else _read_bytes(fd, name, limit)
            if data is None: return None
            record = _parse(data)
            _need(isinstance(record, dict), 'not an object')
        except (OSError, ValueError, RecursionError):
            raise _unsafe(path) from None
        self.files[path] = data
        return record

    def _document(self, name, limit, key, empty):
        data = None if self.fd is None else self._get('', name, limit)
        if data is None: return copy.deepcopy(empty)
        items = data.get(key)
        if data.get('schema') != empty['schema'] or not isinstance(items, list) \
                or not all(isinstance(item, dict) and isinstance(item.get('id'), str) for item in items) \
                or len({item['id'] for item in items}) != len(items):
            raise _unsafe(name)
        return data

    def _records(self, folder, pattern, limit):
        if self.fd is None: return {}
        try:
            with _folder(self.fd, folder) as fd:
                names = [] if fd is None else sorted(os.listdir(fd))
        except (OSError, ValueError):
            raise _unsafe(folder) from None
        names = [name.removesuffix('.json') for name in names if re.fullmatch(pattern + r'\.json', name)]
        records = {name: self._get(folder, name + '.json', limit) for name in names}
        if folder in (ROOMS, PROFILES) and any(not r or r.get('id') != name for name, r in records.items()):
            raise _unsafe(folder)
        return records

    def portable(self, removed):
        """{section: {id or name: item as a bundle holds it}}. Items are not checked yet."""
        raw = {'listening_scenes': {s['id']: s for s in self.scenes['scenes']},
               'dsp_snapshots': {s['id']: s for s in self.snapshots['snapshots']},
               'room_profiles': {key: self._room_profile(p) for key, p in self.profiles.items()},
               'guided_tuning_profiles': self.guided}
        found = {section: {key: _strip(item, f'{section}[{index}]', removed)
                           for index, (key, item) in enumerate(raw[section].items())} for section in SECTIONS}
        for item in found['room_profiles'].values():
            room = item['room']
            for key in set(item) - {*PROFILE_FIELDS, 'room'}: del item[key]
            if isinstance(room, dict): item['room'] = {key: room[key] for key in ROOM_FIELDS if key in room}
        for item in found['guided_tuning_profiles'].values():
            if 'applied_live' in item['profile']: item['profile']['applied_live'] = False  # true of one host only
        return found

    def _room_profile(self, profile):
        chosen = profile.get('channels', ('left', 'right', 'sub'))  # as room_profiles._channels
        if isinstance(chosen, (list, tuple)):
            chosen = [name for name in ('left', 'right', 'sub') if name in chosen]
        return {**profile, 'channels': chosen, 'room': self.rooms.get(str(profile.get('room_id')))}


# ---- export --------------------------------------------------------------------------------------
@_reported
def export_bundle(state_dir, name=None, clock=time.time):
    """{'ok', 'bundle', 'counts', 'removed', 'omitted', 'warnings'}. Reads only.

    ``removed`` lists the paths of host-specific fields and values that were taken out, never the values.
    A record that would not pass validate_bundle is left out and listed in ``omitted``.
    """
    name = 'garage-audio-profile' if name is None else name
    if not _text(name, 1, MAX_NAME) or _host_values(name):
        raise _invalid(f'A bundle name has 1 to {MAX_NAME} characters and no host-specific value')
    removed, omitted = [], []
    with _root(state_dir) as fd:
        if fd is None:
            raise BundleError('state_dir_missing', 'The state directory does not exist', ['Check --state-dir'])
        state = _State(fd)
    sections = {}
    for section, items in state.portable(removed).items():
        sections[section] = []
        for index, item in enumerate(items.values()):
            problems = []
            _check_item(section, item, f'{section}[{index}]',
                        lambda code, path, message: problems.append({'code': code, 'path': path, 'message': message}))
            if problems: omitted.append(problems[0])
            else: sections[section].append(item)
    warnings = list(state.warnings)
    if removed: warnings.append(f'{len(removed)} host-specific fields or values were removed or masked')
    if omitted: warnings.append(f'{len(omitted)} stored records are not valid or not safe and were left out')
    if any(profile.get('bindings') for profile in state.profiles.values()):
        warnings.append('Measurements stay on this host: room profiles are exported as plans without them')
    if any(room.get('photo_id') for room in state.rooms.values()):
        warnings.append('Room photos are not exported')
    now = datetime.datetime.fromtimestamp(int(clock()), datetime.UTC)
    bundle = {'format': FORMAT, 'schema_version': SCHEMA_VERSION, 'created_at': f'{now:%Y-%m-%dT%H:%M:%SZ}',
              'bundle_name': name, 'sections': sections, 'digest': audio_config.digest(sections)}
    report = validate_bundle(bundle)
    if not report['ok']:
        raise BundleError('export_failed', 'The records do not form a valid bundle: ' + report['errors'][0]['message'],
                          ['Nothing was written'], errors=report['errors'])
    return {'ok': True, 'bundle': bundle, 'counts': report['counts'], 'removed': removed, 'omitted': omitted,
            'warnings': warnings + report['warnings']}


@_reported
def write_bundle(bundle, path):
    """Write a bundle to a new private file (mode 0600). An existing file is left alone."""
    data = (json.dumps(bundle, indent=2, allow_nan=False) + '\n').encode()
    if len(data) > MAX_BYTES:  # indentation counts too: validate reads the file
        data = json.dumps(bundle, allow_nan=False).encode()
    path = os.path.abspath(path)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        raise BundleError('output_exists', f'{path} already exists and was left alone',
                          ['Choose another file name']) from None
    except (OSError, ValueError) as error:
        raise _invalid(f'{path}: {getattr(error, "strerror", None) or "invalid path"}') from None
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException as error:
        os.unlink(path)
        if isinstance(error, OSError):
            raise BundleError('output_failed', f'{path}: {error.strerror}; nothing was written') from None
        raise
    return {'ok': True, 'file': path, 'bytes': len(data)}


# ---- comparing and planning ------------------------------------------------------------------------
def _same(section, ours, theirs):
    if section == 'room_profiles':  # an existing room is never changed, so a different one is no update
        ours, theirs = ({key: item.get(key) for key in PROFILE_FIELDS} for item in (ours, theirs))
    return ours == theirs


def _compare(state, sections):
    """({section: {'added', 'updated', 'unchanged', 'others'}}, skipped, warnings)"""
    current, changes, skipped, warnings = state.portable([]), {}, [], []
    for section in SECTIONS:
        change = changes[section] = {'added': [], 'updated': [], 'unchanged': [], 'others': []}
        ours, theirs = current[section], {_identity(section, item): item for item in sections[section]}
        for key, item in theirs.items():
            if key in ours and _same(section, ours[key], item):
                change['unchanged'].append(key)
            elif section == 'room_profiles' and item['room'] is None and item['room_id'] not in state.rooms:
                # The dashboard cannot list any profile while one of them has no room.
                skipped.append({'section': section, 'id': key, 'reason': 'room_missing'})
                warnings.append(f'Room profile {key} is skipped: its room is neither here nor in the bundle')
            else:
                change['updated' if key in ours else 'added'].append(key)
        change['others'] = [key for key in ours if key not in theirs]
    names = {dsp_snapshots._name_key(str(s.get('name'))): s['id'] for s in state.snapshots['snapshots']}
    for item in sections['dsp_snapshots']:
        if names.get(dsp_snapshots._name_key(item['name']), item['id']) != item['id']:
            warnings.append(f"DSP snapshot {item['id']} has the same name as another one that is stored here")
    return changes, skipped, warnings


def _merged(stored, section, sections, change, mode):
    """The new list of a one-file store. Unchanged records stay exactly as they are stored."""
    theirs = {item['id']: item for item in sections[section]}
    write = {*change['added'], *change['updated']}
    out = [theirs[item['id']] if item['id'] in write else item for item in stored
           if mode == 'merge' or item['id'] in theirs]
    return out + [theirs[key] for key in change['added']]


def _full(what, maximum):
    return BundleError('store_full', f'There is room for at most {maximum} {what}; nothing was changed',
                       ['Delete what is no longer needed, or use replace'])


def _plan(state, sections, mode):
    """({path: new bytes, or None to delete}, changes, skipped, warnings)"""
    changes, skipped, warnings = _compare(state, sections)
    writes = {}
    stores = ((SCENES_FILE, 'listening_scenes', state.scenes, 'scenes', listening_scenes.MAX_SCENES,
               listening_scenes.MAX_BYTES, listening_scenes._usable),
              (SNAPSHOTS_FILE, 'dsp_snapshots', state.snapshots, 'snapshots', dsp_snapshots.MAX_SNAPSHOTS,
               dsp_snapshots.MAX_BYTES, lambda data: set(data) == {'schema', 'snapshots'}
               and all(map(dsp_snapshots._usable, data['snapshots']))))
    for name, section, data, key, maximum, limit, usable in stores:
        new = {**data, key: _merged(data[key], section, sections, changes[section], mode)}
        if new == data: continue
        encoded = json.dumps(new, allow_nan=False).encode()
        if len(new[key]) > maximum or len(encoded) > limit: raise _full(key, maximum)
        if not usable(new): raise _unsafe(name)
        writes[name] = encoded
    _plan_rooms(state, sections['room_profiles'], changes['room_profiles'], mode, writes, warnings)
    change = changes['guided_tuning_profiles']
    for item in sections['guided_tuning_profiles']:
        name = item['name']
        if name in change['unchanged']: continue
        for suffix, record in (('.json', item['profile']), ('.snapshot.json', item['snapshot'])):
            path = f'{GUIDED}/{name}{suffix}'
            if record is not None: writes[path] = json.dumps(record, indent=1, allow_nan=False).encode()
            elif path in state.files: writes[path] = None
    if mode == 'replace':
        for name in change['others']:
            writes.update((path, None) for path in (f'{GUIDED}/{name}.json', f'{GUIDED}/{name}.snapshot.json')
                          if path in state.files)
    return writes, changes, skipped, warnings


def _plan_rooms(state, items, change, mode, writes, warnings):
    def encoded(value):
        return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    write, now, rooms = {*change['added'], *change['updated']}, time.time(), dict(state.rooms)
    for item in items:
        if item['id'] not in write: continue
        identifier = item['room_id']
        if identifier not in rooms:
            # Not confirmed: a person has to compare the map with the room before anything is measured.
            rooms[identifier] = {**item['room'], 'version': 1, 'created_at': now, 'updated_at': now, 'archived': False,
                                 'annotations_confirmed': False, 'photo_id': None, 'photos': []}
            writes[f'{ROOMS}/{identifier}.json'] = encoded(rooms[identifier])
            warnings.append(f'Room {identifier} is created from the bundle; confirm its map before measuring')
        room, old = rooms[identifier], state.profiles.get(item['id'], {})
        try:
            kinds = {position['id']: position['kind'] for position in room['annotations']}
            fits = (all(kinds.get(entry['position_id']) == 'fit' for entry in item['fit_positions'])
                    and all(kinds.get(position) == 'verify' for position in item['verify_positions']))
            # As room_profiles.room_hash. Any other value makes the dashboard ask for a new plan.
            known = audio_config.digest({key: room[key] for key in ('annotations', 'photo_id', 'archived')})
            version = old.get('version', 0) + 1
        except (KeyError, TypeError):
            raise _unsafe(ROOMS) from None
        if not fits: warnings.append(f"Room profile {item['id']} does not match the map of its room; plan it again")
        writes[f"{PROFILES}/{item['id']}.json"] = encoded({
            **{key: item[key] for key in PROFILE_FIELDS}, 'version': version, 'created_at': old.get('created_at', now),
            'updated_at': now, 'bindings': [], 'room_snapshot_hash': known if fits else '0' * 64,
            'binding_room_hash': None, 'provenance': {'kind': 'planning-only', 'reason': 'bundle-import'}})
        if old.get('bindings'):
            warnings.append(f"Room profile {item['id']} loses its link to the measurements; bind them again")
    if mode == 'replace': writes.update((f'{PROFILES}/{key}.json', None) for key in change['others'])
    total = len(state.profiles) + len(change['added']) - (len(change['others']) if mode == 'replace' else 0)
    if total > MAX_ITEMS['room_profiles'] or len(rooms) > 128: raise _full('room profiles or rooms', 128)


@_reported
def diff_bundle(state_dir, bundle):
    """What an import would do, per section: added, updated, unchanged, removed_if_replace. Writes nothing."""
    document, _ = _checked(bundle)
    with _root(state_dir) as fd:
        state = _State(fd)
        changes, skipped, warnings = _compare(state, document['sections'])
        for mode in MODES:
            try:
                warnings += [text for text in _plan(state, document['sections'], mode)[3] if text not in warnings]
            except BundleError as error:
                warnings.append(f'An import with {mode} would be refused: {error.message}')
    if fd is None: warnings.append('The state directory does not exist yet; an import creates it')
    for change in changes.values(): change['removed_if_replace'] = change.pop('others')
    return {'ok': True, 'bundle_name': document['bundle_name'], 'digest': document['digest'], 'sections': changes,
            'skipped': skipped, 'warnings': state.warnings + warnings}


# ---- writing -------------------------------------------------------------------------------------
@contextmanager
def _locked(root):
    """Keep other writers out: the dashboard application (application.lock) and guided tuning (the directory).

    Scenes and DSP snapshots have no lock between processes; see docs/profile-bundles.md."""
    held = []
    try:
        for attempt in range(20):
            try:
                if not held:
                    held.append(os.open('.', os.O_RDONLY | os.O_DIRECTORY, dir_fd=root))
                    try:
                        held.append(os.open('application.lock', os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root))
                        private_records.check(os.fstat(held[-1]))
                    except FileNotFoundError:
                        pass  # no application has used this directory
                for fd in held: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                for fd in held: fcntl.flock(fd, fcntl.LOCK_UN)
                if attempt == 19:
                    raise BundleError('state_busy', 'Another program is using the state directory; nothing was changed',
                                      ['Try again']) from None
                time.sleep(.1)
            except (OSError, ValueError):
                raise _unsafe('application.lock') from None
        yield
    finally:
        for fd in held: os.close(fd)  # also releases the lock


def _stage(fd, folder, data):
    """A complete, synced temporary file. room_profiles accepts and cleans up only its own name form."""
    token = secrets.token_hex(16)
    name = f'.write-{token}' if folder.startswith('room-domain/') else f'.profile-bundle-{token}.tmp'
    handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        os.unlink(name, dir_fd=fd)
        raise
    return name


def _remove(fd, name):
    try:
        os.unlink(name, dir_fd=fd)
    except FileNotFoundError:
        pass


def _apply(root, writes):
    """Write every new file next to its target, then rename them all, then delete."""
    staged = []
    try:
        for path, data in writes.items():
            if data is None: continue
            folder, _, name = path.rpartition('/')
            with _folder(root, folder, create=True) as fd: staged.append((folder, _stage(fd, folder, data), name))
        while staged:
            folder, temporary, name = staged[0]
            with _folder(root, folder) as fd:
                os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
                staged.pop(0)
                os.fsync(fd)
        for path, data in writes.items():
            folder, _, name = path.rpartition('/')
            if data is not None: continue
            with _folder(root, folder) as fd:
                if fd is None: continue
                _remove(fd, name)
                os.fsync(fd)
    finally:
        for folder, temporary, _ in staged:
            with _folder(root, folder) as fd: _remove(fd, temporary)


def _missing_directories(root):
    missing = []
    for path in DIRECTORIES:
        with _folder(root, path) as fd:
            if fd is None: missing.append(path)
    return missing


def _save_backup(root, state, writes, reason):
    """Record the exact bytes, or the absence, of every file in ``writes``. Returns the record."""
    now = datetime.datetime.now(datetime.UTC)
    files = []
    for path, new in writes.items():
        old = state.files.get(path)
        files.append({'path': path, 'existed': old is not None,
                      'data_base64': None if old is None else base64.b64encode(old).decode(),
                      'sha256': None if old is None else hashlib.sha256(old).hexdigest()})
    record = {'format': BACKUP_FORMAT, 'schema_version': BACKUP_SCHEMA,
              'backup_id': f'{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}', 'created_at': f'{now:%Y-%m-%dT%H:%M:%SZ}',
              'reason': reason, 'created_directories': _missing_directories(root), 'files': files}
    record['digest'] = audio_config.digest(record)
    data = json.dumps(record).encode()
    if len(data) > MAX_BACKUP_BYTES:
        raise BundleError('backup_failed', 'The previous files are too large to back up; nothing was changed')
    try:
        with _folder(root, BACKUP_DIRECTORY, create=True) as fd:
            name = _stage(fd, BACKUP_DIRECTORY, data)
            try:
                os.replace(name, record['backup_id'] + '.json', src_dir_fd=fd, dst_dir_fd=fd)
            except BaseException:
                _remove(fd, name)
                raise
            os.fsync(fd)
    except (OSError, ValueError):
        raise BundleError('backup_failed', 'The backup could not be written; nothing was changed',
                          ['Check the free space and permissions of the state directory']) from None
    return record


def _restore(root, record, contents=None):
    """Put the files of a backup back, and remove directories that the import created."""
    _apply(root, contents or {item['path']: base64.b64decode(item['data_base64']) if item['existed'] else None
                              for item in record['files']})
    for path in sorted(record['created_directories'], key=len, reverse=True):
        folder, _, name = path.rpartition('/')
        with _folder(root, folder) as fd:
            if fd is None: continue
            try:
                os.rmdir(name, dir_fd=fd)
            except OSError as error:  # in use by now, or never created
                if error.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT): raise


def _guarded(root, record, action):
    """Run a change; if it fails, put everything back."""
    try:
        action()
    except BaseException as error:
        try:
            _restore(root, record)
        except (OSError, ValueError):
            raise BundleError('restore_failed', 'The change failed and the previous files could not all be restored',
                              ['Check the free space and permissions of the state directory, then roll back with '
                               'this backup id'], backup_id=record['backup_id']) from None
        if not isinstance(error, (OSError, ValueError)): raise
        raise BundleError('write_failed', 'The change failed; the previous files were restored',
                          ['Check the free space and permissions of the state directory'],
                          backup_id=record['backup_id']) from None


@_reported
def import_bundle(state_dir, bundle, mode='merge'):
    """Store the records of a bundle. {'ok', 'backup_id', 'mode', 'changes', 'skipped', 'warnings'}.

    ``merge`` adds and updates; ``replace`` also deletes what the bundle does not have. Without a change
    nothing is written and ``backup_id`` is None.
    """
    if mode not in MODES: raise _invalid('The mode is merge or replace')
    document, _ = _checked(bundle)
    with _root(state_dir) as fd:  # every refusal comes before the directory is created
        _plan(_State(fd), document['sections'], mode)
    with _root(state_dir, create=True) as fd, _locked(fd):
        state = _State(fd)
        writes, changes, skipped, warnings = _plan(state, document['sections'], mode)
        record = None
        if writes:
            record = _save_backup(fd, state, writes, 'import-' + mode)
            _guarded(fd, record, lambda: _apply(fd, writes))
    for change in changes.values():
        others = change.pop('others')
        change['removed'] = others if mode == 'replace' else []
    return {'ok': True, 'backup_id': record and record['backup_id'], 'mode': mode, 'changed': bool(writes),
            'bundle_name': document['bundle_name'], 'digest': document['digest'], 'changes': changes,
            'skipped': skipped, 'files': sorted(writes), 'warnings': state.warnings + warnings,
            'playback_touched': False}


def _load_backup(root, backup_id):
    unknown = BundleError('backup_not_found', 'There is no such backup',
                          [f'Use the backup id an import returned, or a file name in {BACKUP_DIRECTORY}'])
    if not isinstance(backup_id, str) or not BACKUP_ID.fullmatch(backup_id) or root is None: raise unknown
    try:
        with _folder(root, BACKUP_DIRECTORY) as fd:
            data = None if fd is None else _read_bytes(fd, backup_id + '.json', MAX_BACKUP_BYTES)
        if data is None: raise unknown
        record = _parse(data)
        _need(record.pop('digest') == audio_config.digest(record) and record['format'] == BACKUP_FORMAT
              and record['schema_version'] == BACKUP_SCHEMA and record['backup_id'] == backup_id
              and set(record['created_directories']) <= set(DIRECTORIES), 'damaged')
        for item in record['files']:
            _need(WRITABLE.fullmatch(item['path']), 'foreign path')
            if item['existed']:
                content = base64.b64decode(item['data_base64'], validate=True)
                _need(hashlib.sha256(content).hexdigest() == item['sha256'], 'damaged')
        return record
    except BundleError:
        raise
    except (OSError, *BAD_CONTENT):
        raise BundleError('backup_invalid', 'The backup is damaged or not private; nothing was changed') from None


def _keep_active_scene(state, contents):
    """Restoring the scene file must not change which scene is active now, or what its revert restores."""
    if SCENES_FILE not in contents: return False
    old = listening_scenes.EMPTY if contents[SCENES_FILE] is None else _parse(contents[SCENES_FILE])
    now = {key: state.scenes[key] for key in ('active', 'revert')}
    if now == {key: old.get(key) for key in now}: return False
    contents[SCENES_FILE] = json.dumps({**old, **now}, allow_nan=False).encode()
    return True


@_reported
def rollback_import(state_dir, backup_id):
    """Put back every file an import changed, byte for byte; delete those it created.

    The files as they are now are saved first, so ``undo_backup_id`` takes the rollback back. The one
    exception to "byte for byte": a scene that was applied or reverted after the import stays as it is.
    """
    with _root(state_dir) as fd:
        _load_backup(fd, backup_id)
        with _locked(fd):
            record, state = _load_backup(fd, backup_id), _State(fd)
            contents = {item['path']: base64.b64decode(item['data_base64']) if item['existed'] else None
                        for item in record['files']}
            warnings = []
            if _keep_active_scene(state, contents):
                warnings.append('A scene was applied or reverted after the import: that state was kept')
            contents = {path: data for path, data in contents.items() if data != state.files.get(path)}
            undo = None
            if contents:
                undo = _save_backup(fd, state, contents, 'rollback')
                _guarded(fd, undo, lambda: _restore(fd, record, contents))
    return {'ok': True, 'backup_id': backup_id, 'undo_backup_id': undo and undo['backup_id'],
            'restored': sorted(path for path, data in contents.items() if data is not None),
            'deleted': sorted(path for path, data in contents.items() if data is None), 'warnings': warnings,
            'playback_touched': False}


# ---- text ----------------------------------------------------------------------------------------
def format_report(action, report):
    """The text the command line prints for a successful or invalid report."""
    lines = []
    if action == 'export':
        lines.append(f"Wrote {report['file']}")
        lines += [f'  {section}: {count}' for section, count in report['counts'].items()]
        lines += [f'  removed: {path}' for path in report['removed']]
        lines += [f"  left out: {item['path']}: {item['message']}" for item in report['omitted']]
        lines.append('Read the file before you share it: names and notes are included.')
    elif action == 'validate':
        lines.append('The bundle is valid.' if report['ok'] else 'The bundle is refused.')
        lines += [f"  {error['path'] or 'bundle'}: {error['message']} [{error['code']}]" for error in report['errors']]
        if report['ok']: lines += [f'  {section}: {count}' for section, count in report['counts'].items()]
    elif action == 'rollback':
        lines.append(f"Rolled back {report['backup_id']}.")
        lines += [f'  restored: {path}' for path in report['restored']]
        lines += [f'  deleted: {path}' for path in report['deleted']]
        if report['undo_backup_id']: lines.append(f"To undo this: garage-audio bundle rollback {report['undo_backup_id']}")
    else:
        done = action == 'import'
        lines.append((f"Imported with {report['mode']}." if report['changed'] else 'Nothing to change.') if done
                     else 'An import would change this. Nothing was written.')
        for section, change in report['changes' if done else 'sections'].items():
            lines.append(f'  {section}: ' + ', '.join(f"{len(keys)} {kind.replace('_', ' ')}"
                                                      for kind, keys in change.items()))
        if done and report['backup_id']:
            lines.append(f"To undo this: garage-audio bundle rollback {report['backup_id']}")
    return '\n'.join(lines + [f'Note: {text}' for text in report['warnings']])
