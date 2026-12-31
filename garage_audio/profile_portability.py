"""Portable speaker and room profile bundles: export without host data, import onto another DAC (stdlib only).

* ``export_portable_bundle(source_profile)`` returns a bundle: the DSP settings of a profile without anything that
  belongs to one host, plus ``manifest_sha256``.
* ``assert_bundle_sanitized(bundle)`` raises if host data is anywhere in a document.
* ``import_and_remap_bundle(bundle, target_dac, channel_map=None)`` verifies a bundle, moves its roles to the channels
  of another DAC and checks every speaker-safety limit again. It returns a report; ``remapped_bundle`` in it is None
  after any FAIL.
* ``audit_export(source_profile)`` returns the bundle with the same safety checks, ``audit_preset(name)`` a preset, and
  ``assert_cut_only(value)`` raises for any boost.

Input that cannot be judged (no JSON object, nested too deeply, an impossible target DAC) raises
``ProfilePortabilityError``, a ``ValueError`` with a stable ``code``. Whatever is wrong inside a bundle is a finding.

A profile has these fields; a bundle keeps all but the first group in the same place:

* ``name``, ``description``, ``notes``, ``layout``, ``source_dac`` (``model``, ``channels``, ``sample_rate_hz``): these
  go to ``metadata``. Any other field goes to ``metadata.extra``, is not applied, and is reported.
* ``sample_rate_hz``, ``play_cap_min``, ``systemd`` ({'Restart': 'no'}).
* ``channels``: {role: {index, limiter_dbfs, trim_db, delay_ms, highpass_hz, lowpass_hz, invert, label, notes}}.
* ``filters``: {role: [{type, freq_hz, q, gain_db}]} with Peaking, Lowshelf and Highshelf.
* ``crossover``: type, tweeter_highpass_hz, woofer_lowpass_hz, mains_highpass_hz, sub_lowpass_hz.
* ``protection``: limiter_dbfs, soft_clip and ``subwoofer`` (enclosure, port_tune_hz, subsonic_hpf_hz).
* ``scenes``: [{name, trim_db, trims_db: {role: dB}, duration_min, notes}].

Channel indices count from 0, as CamillaDSP does. The ``outputs`` of audio_config count from 1.

The manifest is a plain SHA-256 over everything else in the bundle. It finds damage and careless edits. It is no
signature: whoever changes a bundle on purpose can compute it again. That is why an import trusts no limit because the
digest matches, but checks them all.

Free text is searched for patterns (addresses, paths, tokens) and for the names, hosts and secrets that the profile
itself gives in host fields. A name that stands only in free text cannot be recognised, so read notes before sharing.

Nothing here plays sound, applies a configuration or contacts anything.
"""
import argparse
import contextlib
import copy
import hashlib
import itertools
import json
import math
import os
import re
import sys

FORMAT, SCHEMA_VERSION = 'garage-audio-portable-profile', 1
MAX_DEPTH, MAX_NODES, MAX_TEXT, MAX_BYTES = 64, 20000, 4000, 4 * 1024 * 1024
MAX_PROBLEMS = 50

# The limits of the runtime; the tests compare them with audio_config, audio_device and listening_scenes.
GAIN_MAX_DB = 0.0
LIMITER_DBFS = (-12.0, -0.1)
DELAY_MS = (0.0, 20.0)
TWEETER_HPF_MIN_HZ = 800.0
SUBSONIC_MIN_HZ, SUBSONIC_PORT_RATIO = 18.0, 0.75
PLAY_CAP_MIN = 240
RESTART_POLICY = 'no'
SAMPLE_RATE_HZ = (8000, 384000)
MAX_CHANNELS = 64
PEAKING_Q = (0.1, 20.0)
SHELF_Q = (0.1, 0.7072)     # above 0.7071 a shelf overshoots, which is a boost next to its corner

# In this order an automatic map fills the channels of the target.
ROLES = ('left_main', 'right_main', 'subwoofer', 'left_tweeter', 'right_tweeter', 'zone2_left', 'zone2_right')
TWEETERS = ('left_tweeter', 'right_tweeter')
_MAINS, _ZONE2 = ('left_main', 'right_main'), ('zone2_left', 'zone2_right')
LAYOUTS = {'2.0': _MAINS, '2.1': (*_MAINS, 'subwoofer'), 'bi-amp': (*_MAINS, *TWEETERS),
           'bi-amp-2.1': (*_MAINS, 'subwoofer', *TWEETERS), 'two-zone': (*_MAINS, *_ZONE2),
           'two-zone-2.1': (*_MAINS, 'subwoofer', *_ZONE2)}
FILTER_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')
CROSSOVER_TYPES = ('LR4', 'BW2', 'BW4')
PORTED, SEALED = ('ported', 'vented', 'passive_radiator'), ('sealed', 'closed')

DESCRIPTIVE = ('name', 'description', 'notes', 'layout', 'source_dac')
SETTINGS = ('sample_rate_hz', 'channels', 'filters', 'crossover', 'protection', 'scenes', 'play_cap_min', 'systemd')
_COMPUTED = ('format', 'schema_version', 'sanitization', 'manifest_sha256')
BUNDLE_FIELDS = ('format', 'schema_version', 'metadata', *SETTINGS, 'sanitization', 'manifest_sha256')
_CHANNEL_FIELDS = ('index', 'limiter_dbfs', 'trim_db', 'delay_ms', 'highpass_hz', 'lowpass_hz', 'invert', 'label',
                   'notes')
_FILTER_FIELDS = ('type', 'freq_hz', 'q', 'gain_db', 'label', 'notes')
_CROSSOVER_HZ = ('tweeter_highpass_hz', 'woofer_lowpass_hz', 'mains_highpass_hz', 'sub_lowpass_hz')
_PROTECTION_FIELDS = ('limiter_dbfs', 'soft_clip', 'subwoofer', 'notes')
_SUB_FIELDS = ('enclosure', 'port_tune_hz', 'subsonic_hpf_hz', 'notes')
_SCENE_FIELDS = ('name', 'description', 'notes', 'trim_db', 'trims_db', 'duration_min')
_KNOWN_KEYS = {*BUNDLE_FIELDS, *DESCRIPTIVE, *_CHANNEL_FIELDS, *_FILTER_FIELDS, *_CROSSOVER_HZ, *_PROTECTION_FIELDS,
               *_SUB_FIELDS, *_SCENE_FIELDS, *ROLES, 'extra', 'model', 'Restart', 'unit'}
# Words with a fixed meaning, which a user name that is spelled the same must not mask.
_KNOWN_VALUES = {FORMAT, RESTART_POLICY, *LAYOUTS, *FILTER_TYPES, *CROSSOVER_TYPES, *PORTED, *SEALED}

SAFETY_NOTE = ('Read-only: nothing was applied and no sound was played. Check the wiring of every output, tweeters '
               'first, at a low level with the amplifiers turned down before you use a remapped profile.')


class ProfilePortabilityError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a ProfilePortabilityError."""
    return {'code': error.code, 'message': error.message}


# ---- plain values --------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _within(value, limits):
    return _is_finite(value) and limits[0] <= value <= limits[1]


def _show(value):
    """A number for a message. Texts are only named, because they may hold what should stay private."""
    if value is None:
        return 'missing'
    if _is_finite(value):
        return repr(value)
    return 'no finite number' if type(value) in (int, float) else f'a {type(value).__name__}'


def _check_tree(value, name):
    """Refuse what is no JSON, too deep or too large, before anything walks through it."""
    stack, nodes = [(value, 1)], 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if nodes > MAX_NODES:
            raise ProfilePortabilityError(f'{name}: has more than {MAX_NODES} values', 'too_large')
        if isinstance(item, (dict, list, tuple)):
            if depth > MAX_DEPTH:
                raise ProfilePortabilityError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_deep')
            if isinstance(item, dict):
                if not all(type(key) is str and len(key) <= MAX_TEXT for key in item):
                    raise ProfilePortabilityError(f'{name}: every key must be a text of at most {MAX_TEXT} characters')
                item = item.values()
            stack.extend((child, depth + 1) for child in item)
        elif type(item) is str:
            if len(item) > MAX_TEXT:
                raise ProfilePortabilityError(f'{name}: a text is longer than {MAX_TEXT} characters', 'too_large')
        elif item is not None and type(item) not in (bool, int, float):
            raise ProfilePortabilityError(f'{name}: holds a {type(item).__name__}, which is no JSON value')


def _object(value, name):
    if not isinstance(value, dict):
        raise ProfilePortabilityError(f'{name}: must be a JSON object')
    _check_tree(value, name)
    return value


# ---- host data -----------------------------------------------------------------------------------
_TOKEN_WORDS = {'token', 'tokens', 'bearer', 'jwt', 'cookie', 'cookies', 'apikey', 'apikeys', 'oauth', 'authorization',
                'authentication', 'auth', 'authkey', 'authtoken'}
_SECRET_WORDS = {'secret', 'secrets', 'password', 'passwords', 'passwd', 'pwd', 'passphrase', 'passphrases',
                 'credential', 'credentials', 'creds', 'psk', 'ssh', 'sshkey', 'privatekey'}
_KEY_KINDS = {'private', 'access', 'encryption', 'signing', 'shared', 'client', 'secret'}
_KEY_WORDS = (
    ('ipv4', {'ipv4'}), ('ipv6', {'ipv6'}), ('mac_address', {'mac', 'macs', 'macaddr', 'macaddress'}),
    ('serial', {'serial', 'serials', 'serialnumber', 'serialno', 'sn', 'uuid', 'uuids'}),
    ('tailnet_host', {'tailnet', 'tailscale', 'tailnethost'}),
    ('ip_address', {'ip', 'ips', 'ipaddr', 'ipaddress', 'hostip', 'lan', 'subnet', 'gateway'}),
    ('username', {'username', 'usernames', 'login', 'email', 'author', 'owner', 'operator'}),
    ('home_path', {'homepath', 'homepaths', 'homedir', 'homedirectory'}),
    ('host_name', {'hostname', 'hostnames', 'host', 'hosts', 'fqdn', 'address', 'addresses', 'ssid', 'machineid'}),
    ('device', {'device', 'devices', 'alsa', 'udev'}))
# Fields whose value names a person, host or secret, so that it is masked in the rest of the profile as well.
_NAMING = {'serial', 'tailnet_host', 'ip_address', 'ipv4', 'ipv6', 'mac_address', 'username', 'home_path', 'host_name',
           'token', 'secret'}


def _key_category(key):
    """The kind of host data that a field with this name holds, or None."""
    words = set()
    for text in (key, re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1_\2', key)):      # ipv4 needs the first, macAddress both
        text = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', text).lower()
        found = [word for word in re.split(r'[^a-z0-9]+', text) if word]
        words |= {*found, *(word.rstrip('0123456789') for word in found)} - {''}
    if words & _TOKEN_WORDS or {'api', 'key'} <= words:
        return 'token'
    if words & _SECRET_WORDS or (words & {'key', 'keys'} and words & _KEY_KINDS):
        return 'secret'
    for category, names in _KEY_WORDS:
        if words & names:
            return category
    if {'machine', 'id'} <= words:
        return 'host_name'
    if words & {'user', 'users'} and (words <= {'user', 'users'} or words & {'name', 'names', 'id', 'account'}):
        return 'username'
    if 'home' in words and (words == {'home'} or words & {'path', 'paths', 'dir', 'dirs', 'directory', 'folder'}):
        return 'home_path'
    return None


_MARK = re.compile(r'(\[redacted-[a-z0-9-]+\])')
_VALUE = r'''(?!["']?\[redacted-[a-z0-9-]+\](?!\w))(?P<v>"[^"]*"|'[^']*'|[^\s,;]+)'''
_ASSIGN = r'''["']?(?:\s*[:=]\s*|\s+is\s+)'''
_SLASH = r'(?:[/\\]|%2F)'
_PATTERNS = tuple((category, re.compile(pattern, re.IGNORECASE)) for category, pattern in (
    ('secret', r'://(?P<v>[^\s/@"]+(?=@))'),
    ('secret', rf'pass[ _-]?phrase{_ASSIGN}(?!\s*\[redacted-)(?P<v>[^\n]+)'),
    ('secret', rf'(?:passw(?:or)?d|pwd|secret|credential|psk|(?:private|access)[ _-]?key)s?{_ASSIGN}{_VALUE}'),
    ('token', rf'(?:token|cookie|api[ _-]?key|authorization)s?{_ASSIGN}{_VALUE}'),
    ('token', r'\bbearer[\s:=]+(?P<v>[a-z0-9._~+/=-]+)'),
    ('token', r'(?<![a-z0-9])(?:eyJ[\w-]{8,}(?:\.[\w-]*)*|A[KS]IA[A-Z0-9]{12,}|github_pat_\w{8,}|gh[a-z]_\w{8,}'
              r'|tskey-[\w-]{4,}|xox[a-z]-[\w-]{8,}|sk-[\w-]{8,}|glpat-[\w-]{8,}|(?:hf|npm)_[a-z0-9]{20,}|AIza[\w-]{20,})'),
    ('token', r'(?<![a-z0-9])(?:tok|token|key|secret|pat|sk|pk|api|bearer)[_-](?=[\w-]*\d)[\w-]{6,}'),
    ('token', r'(?<![a-z0-9])[0-9a-f]{32,}(?![a-z0-9])'),
    ('token', r'(?<![\w+/-])(?=[\w+/-]*\d)(?=[\w+/-]*[a-z])[\w+-][\w+/-]{39,}={0,2}'),
    ('home_path', rf'''(?:[a-z]:)?{_SLASH}(?:home|Users){_SLASH}[^\s/\\'",;]+(?:(?: [^\s/\\]+){{1,3}}(?=[/\\]))?'''
                  r'''[^\s'",;]*'''),
    ('home_path', r'''(?<![\w./-])/root(?![\w-])[^\s'",;]*'''),
    ('home_path', r'''(?<![\w./-])(?:/run)?/media/[^\s'",;]+'''),      # desktops mount in /media/<user>
    ('device', r'''/dev/[^\s'",;]+|\b(?:plug)?hw:[^\s'",;]+'''),
    ('username', r'[\w.%+-]{1,64}@(?:[\w-]{1,63}\.){1,8}[a-z]{2,}'),
    ('username', r'(?<![\w.%+-])[a-z_][\w.-]{0,63}@[a-z][\w-]{1,62}(?![\w-])'),       # ssh login; not 3dB@142Hz
    ('username', rf'(?<![a-z0-9])(?:user(?:[ _-]?name)?|login){_ASSIGN}{_VALUE}'),
    ('tailnet_host', r'(?:[\w-]{1,63}\.){1,8}(?:ts|beta\.tailscale)\.net(?![\w-])'),
    ('host_name', r'(?<![\w.-])(?:[\w-]{1,63}\.){1,8}(?:local|localdomain|lan|internal|home\.arpa)(?![\w-])'),
    ('mac_address', r'(?<![0-9a-f])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![0-9a-f])'
                    r'|(?<![0-9a-z.])[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}(?![0-9a-z.])'),
    ('serial', r'(?<![0-9a-z])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![0-9a-z])'),
    ('serial', rf'serial(?:[ _-]?(?:number|num|no))?s?{_ASSIGN}{_VALUE}'),
    ('serial', r'serial(?:[ _-]?(?:number|num|no))?\.?[ #]+(?=[\w-]*\d)(?P<v>[\w-]{4,})'),
    ('serial', r'(?<![a-z0-9])s/?n[-_:# ]+(?=[\w-]*\d)[\w-]{4,}')))
_IPV4 = re.compile(r'(?<!\d)(?<!\d\.)\d{1,3}(?:\.\d{1,3}){3}(?!\d)(?!\.\d)')
_IPV6 = re.compile(r'[0-9a-f:.]{3,}(?:%[\w.-]+)?', re.IGNORECASE)


def _is_ipv6(text):
    """Deliberately wide: a time such as 12:30:45 is no address, but anything with ``::`` and a digit is one."""
    text = text.partition('%')[0]
    return ('::' in text and text.strip(':.') != '') or text.count(':') >= 7


def _find(text):
    """[(start, end, category)] of the host data in a text."""
    found = [(*match.span('v' if 'v' in pattern.groupindex else 0), category)
             for category, pattern in _PATTERNS for match in pattern.finditer(text)]
    found += [(*match.span(), 'ipv4') for match in _IPV4.finditer(text)
              if all(int(part) <= 255 for part in match.group().split('.'))]
    return found + [(*match.span(), 'ipv6') for match in _IPV6.finditer(text) if _is_ipv6(match.group())]


def _marker(category):
    return f"[redacted-{category.replace('_', '-')}]"


def _mask_patterns(text, categories):
    for _ in range(4):                      # what is left around a mark can match once more
        found = sorted(_find(text), key=lambda item: (item[0], -item[1]))
        if not found:
            return text
        end, parts = 0, []
        for start, stop, category in found:
            if start >= end:
                parts += [text[end:start], _marker(category)]
                categories.append(category)
            end = max(end, stop)            # an overlap goes without a second mark
        text = ''.join([*parts, text[end:]])
    if found := _find(text):
        categories.append(found[0][2])
        return _marker(found[0][2])
    return text


def _mask(text, literals, categories):
    """The text with marks in place of host data; the kinds go to ``categories``."""
    text = _mask_patterns(text, categories)
    if literals is None or text in _KNOWN_VALUES:
        return text

    def replace(match):
        categories.append('known_value')
        return _marker('known_value')
    text = ''.join(part if _MARK.fullmatch(part) else literals.sub(replace, part) for part in _MARK.split(text))
    return _mask_patterns(text, categories)


def _leaves(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _leaves(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _leaves(item)
    else:
        yield value


def _collect(value, names):
    """Names, hosts and secrets that the profile states itself, for masking them everywhere."""
    if isinstance(value, dict):
        for key, item in value.items():
            if _key_category(key) in _NAMING:
                names.update(str(leaf).strip() for leaf in _leaves(item)
                             if type(leaf) is str or (type(leaf) is int and 999 < abs(leaf) < 10 ** 40))
            _collect(item, names)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect(item, names)
    elif isinstance(value, str):
        names.update(re.findall(rf'''{_SLASH}(?:home|Users){_SLASH}([^\s/\\'",;]+)''', value, re.IGNORECASE))
        names.update(re.findall(r'(?<![\w.-])([\w-]{1,63})(?:\.[\w-]{1,63}){1,8}\.ts\.net', value, re.IGNORECASE))


def _literals(value):
    names = set()
    _collect(value, names)
    names = sorted((name for name in names if len(name) > 1), key=lambda name: (-len(name), name))
    return re.compile(rf"(?<![^\W_])(?:{'|'.join(map(re.escape, names))})(?![^\W_])", re.IGNORECASE) if names else None


def _strip(value, literals, categories):
    """A copy without host fields and with marks in the texts."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            category = _key_category(key)
            if not category and key not in _KNOWN_KEYS:
                found = _find(key)
                category = found[0][2] if found else 'known_value' if literals and literals.search(key) else None
            if category:
                categories.append(category)
            else:
                out[key] = _strip(item, literals, categories)
        return out
    if isinstance(value, (list, tuple)):
        return [_strip(item, literals, categories) for item in value]
    return _mask(value, literals, categories) if isinstance(value, str) else value


def _label(key):
    """A key as part of a path in a message: never one that is host data itself, nor terminal codes."""
    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,40}', key):
        return '?'
    return '?' if _find(key) else key


def _leaks(value, path=''):
    """(path, category) of all host data. The manifest is a digest, so its 64 hex digits are no token."""
    if isinstance(value, dict):
        for key, item in value.items():
            where = f'{path}.{_label(key)}'.lstrip('.')
            if category := _key_category(key):
                yield where, category
            yield from ((where, category) for _, _, category in _find(key))
            if not (where == 'manifest_sha256' and _is_digest(item)):
                yield from _leaks(item, where)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _leaks(item, f'{path}[{index}]')
    elif isinstance(value, str):
        yield from ((path or 'text', category) for _, _, category in _find(value))


def assert_bundle_sanitized(bundle):
    """True if no host field, address, host name, home path, MAC address or token is anywhere in the document.

    Raises ProfilePortabilityError otherwise. The message gives the place and the kind, never the value.
    """
    _check_tree(bundle, 'bundle')
    for path, category in _leaks(bundle):
        raise ProfilePortabilityError(f"bundle: {path} holds host data ({category.replace('_', ' ')})",
                                      'not_sanitized')
    return True


# ---- manifest ------------------------------------------------------------------------------------
def _is_digest(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}', value) is not None


def canonical_json(value):
    """The text that the manifest is computed over: sorted keys and no spaces. NaN and infinities are refused."""
    _check_tree(value, 'bundle')
    try:
        return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)
    except ValueError:                      # also an int with too many digits
        raise ProfilePortabilityError('bundle: holds a number that is not finite or too large') from None


def compute_manifest_sha256(bundle):
    """SHA-256 as hex over everything in the bundle except ``manifest_sha256``."""
    covered = {key: item for key, item in _object(bundle, 'bundle').items() if key != 'manifest_sha256'}
    return hashlib.sha256(canonical_json(covered).encode('ascii')).hexdigest()


# ---- cut-only ------------------------------------------------------------------------------------
def _gain_key(key):
    """'one' for a field that holds one gain, 'many' for one that holds several, else None."""
    words = set(re.split('[^a-z0-9]+', re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', key).lower()))
    return 'many' if words & {'gains', 'trims'} else 'one' if words & {'gain', 'trim', 'boost', 'preamp', 'makeup'} else None


def _boosts(value, path, gain):
    """(path, value) of every gain that is no finite number at or below 0 dB."""
    if isinstance(value, dict):
        for key, item in value.items():
            where, kind = f'{path}.{_label(key)}', _gain_key(key)
            if kind == 'one' and isinstance(item, (dict, list, tuple)):
                yield where, item
            else:
                yield from _boosts(item, where, gain or kind is not None)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _boosts(item, f'{path}[{index}]', gain)
    elif gain and not (_is_finite(value) and value <= GAIN_MAX_DB):
        yield path, value


def assert_cut_only(value, name='gain_db'):
    """True if nothing boosts; raises ProfilePortabilityError otherwise.

    A number, or every number in a list, is a gain in dB. In an object, at any depth, the fields with gain, trim, boost,
    preamp or makeup in their name are gains. Only the plural ones, such as ``trims_db``, may hold several. Each gain must
    be a finite number at or below 0.0 dB; bools, NaN, infinities, texts and None are refused.
    """
    _check_tree(value, name)
    for path, found in _boosts(value, name, not isinstance(value, dict) and not _holds_objects(value)):
        raise ProfilePortabilityError(f'{path}: must be a finite number at or below 0.0 dB, is {_show(found)}',
                                      'not_cut_only')
    return True


def _holds_objects(value):
    return isinstance(value, (list, tuple)) and any(isinstance(item, dict) for item in value)


# ---- findings ------------------------------------------------------------------------------------
class _Findings(list):
    def add(self, status, code, subject, message):
        self.append({'code': code, 'subject': subject, 'status': status, 'message': message})

    def fail(self, code, subject, message):
        self.add('FAIL', code, subject, message)

    def warn(self, code, subject, message):
        self.add('WARN', code, subject, message)

    def passed(self, since, code, subject, message):
        """A PASS, if nothing was found since this length."""
        if len(self) == since:
            self.add('PASS', code, subject, message)

    def status(self):
        found = {item['status'] for item in self}
        return 'FAIL' if 'FAIL' in found else 'WARN' if 'WARN' in found else 'PASS'


def _known_fields(value, allowed, path, out):
    """Whether this is an object. What this version does not know it cannot verify, so an unknown field fails."""
    if not isinstance(value, dict):
        out.fail('INVALID_STRUCTURE', path, f'{path} must be an object.')
        return False
    for key in value:
        if key not in allowed:
            out.fail('UNKNOWN_FIELD', f'{path}.{_label(key)}', 'This field is unknown, so its safety cannot be checked.')
    return True


def _check_frequency(value, nyquist, path, out):
    if not (_is_finite(value) and 0 < value < nyquist):
        out.fail('FREQUENCY_INVALID', path, f'{path} must be above 0 and below {nyquist:g} Hz, half of the lowest '
                                            f'sample rate; is {_show(value)}.')


def _check_limiter(value, path, out):
    if not _within(value, LIMITER_DBFS):
        out.fail('LIMITER_MISSING' if value is None else 'LIMITER_OUT_OF_RANGE', path,
                 f'{path} must be from -12.0 to -0.1 dBFS; is {_show(value)}.')


def _check_minutes(value, path, out):
    if not (_is_finite(value) and 0 < value <= PLAY_CAP_MIN):
        out.fail('PLAY_CAP_INVALID', path, f'{path} must be above 0 and at most {PLAY_CAP_MIN} minutes; is '
                                           f'{_show(value)}.')


def _check_channels(bundle, nyquist, out):
    channels = bundle.get('channels')
    if not isinstance(channels, dict) or not channels:
        out.fail('CHANNELS_MISSING', 'channels', 'The bundle has no channels.')
        return
    metadata = bundle.get('metadata') if isinstance(bundle.get('metadata'), dict) else {}
    since = len(out)
    source, used = metadata.get('source_dac'), {}
    size = source.get('channels') if isinstance(source, dict) else None
    for role, channel in channels.items():
        path = f'channels.{_label(role)}'
        if role not in ROLES:
            out.fail('ROLE_UNKNOWN', path, f"This role is unknown; known are {', '.join(ROLES)}.")
        if not _known_fields(channel, _CHANNEL_FIELDS, path, out):
            continue
        index = channel.get('index')
        if type(index) is not int or not 0 <= index < MAX_CHANNELS or (type(size) is int and index >= size):
            out.fail('SOURCE_CHANNEL_INVALID', path, f'{path}.index must be a channel of the source DAC, counted from '
                                                     f'0; is {_show(index)}.')
        elif index in used:
            out.fail('SOURCE_CHANNEL_COLLISION', path, f'Source channel {index} is also used by {used[index]}.')
        else:
            used[index] = _label(role)
        for key in ('highpass_hz', 'lowpass_hz'):
            if channel.get(key) is not None:
                _check_frequency(channel[key], nyquist, f'{path}.{key}', out)
        if type(channel.get('invert', False)) is not bool:
            out.fail('INVALID_STRUCTURE', path, f'{path}.invert must be true or false.')
    out.passed(since, 'CHANNELS_OK', 'channels', f'{len(channels)} channels with known roles.')

    layout = metadata.get('layout')
    if layout is not None:
        roles = LAYOUTS.get(layout) if isinstance(layout, str) else None
        if roles is None:
            out.fail('LAYOUT_UNKNOWN', 'metadata.layout', f"The layout must be one of {', '.join(LAYOUTS)}.")
        elif set(roles) != set(channels):
            missing = [role for role in roles if role not in channels]
            out.fail('LAYOUT_ROLES_MISMATCH', 'metadata.layout', f"Layout {layout} needs exactly {', '.join(roles)}; "
                     f"missing: {', '.join(missing) or 'none'}.")

    since = len(out)
    for role, channel in channels.items():
        if isinstance(channel, dict):
            _check_limiter(channel.get('limiter_dbfs'), f'channels.{_label(role)}.limiter_dbfs', out)
    out.passed(since, 'LIMITERS_OK', 'channels', 'Every channel has a limiter from -12.0 to -0.1 dBFS.')
    since = len(out)
    for role, channel in channels.items():
        if isinstance(channel, dict) and not _within(channel.get('delay_ms', 0.0), DELAY_MS):
            path = f'channels.{_label(role)}.delay_ms'
            out.fail('DELAY_OUT_OF_RANGE', path, f"{path} must be from 0.0 to 20.0 ms; is {_show(channel['delay_ms'])}.")
    out.passed(since, 'DELAYS_OK', 'channels', 'All delays are from 0.0 to 20.0 ms.')


def _tweeter_highpasses(bundle, role):
    """Every high-pass that the bundle states for this tweeter."""
    channel, crossover = (bundle.get('channels') or {}).get(role), bundle.get('crossover')
    stated = [channel.get('highpass_hz') if isinstance(channel, dict) else None,
              crossover.get('tweeter_highpass_hz') if isinstance(crossover, dict) else None]
    return [value for value in stated if value is not None]


def _tweeter_is_safe(bundle, role):
    stated = _tweeter_highpasses(bundle, role)
    return bool(stated) and all(_is_finite(value) and value >= TWEETER_HPF_MIN_HZ for value in stated)


def _check_tweeters(bundle, out):
    channels = bundle.get('channels')
    since, tweeters = len(out), [role for role in TWEETERS if isinstance(channels, dict) and role in channels]
    for role in tweeters:
        if not _tweeter_is_safe(bundle, role):
            stated = _tweeter_highpasses(bundle, role)
            out.fail('TWEETER_HPF_LOW' if stated else 'TWEETER_HPF_MISSING', f'channels.{role}',
                     f"{role} needs a high-pass at or above 800.0 Hz; stated: "
                     f"{', '.join(map(_show, stated)) or 'none'}.")
    if tweeters:
        out.passed(since, 'TWEETER_HPF_OK', 'channels', 'Every tweeter has a high-pass at or above 800.0 Hz.')


def _check_filters(bundle, nyquist, out):
    since, filters, crossover = len(out), bundle.get('filters'), bundle.get('crossover')
    channels = bundle.get('channels') if isinstance(bundle.get('channels'), dict) else {}
    if filters is not None and _known_fields(filters, tuple(channels), 'filters', out):
        for role, items in filters.items():
            if not isinstance(items, (list, tuple)):
                out.fail('INVALID_STRUCTURE', f'filters.{_label(role)}', 'The filters of a role must be a list.')
                continue
            for index, item in enumerate(items):
                path = f'filters.{_label(role)}[{index}]'
                if not _known_fields(item, _FILTER_FIELDS, path, out):
                    continue
                kind = item.get('type')
                if kind not in FILTER_TYPES:
                    out.fail('FILTER_INVALID', path, f"{path}.type must be one of {', '.join(FILTER_TYPES)}.")
                if 'gain_db' not in item:
                    out.fail('FILTER_INVALID', path, f'{path}.gain_db is missing.')
                limits = PEAKING_Q if kind == 'Peaking' else SHELF_Q
                if not _within(item.get('q'), limits):
                    out.fail('FILTER_INVALID', path, f"{path}.q must be from {limits[0]:g} to {limits[1]:g}; is "
                                                     f"{_show(item.get('q'))}.")
                _check_frequency(item.get('freq_hz'), nyquist, f'{path}.freq_hz', out)
    if crossover is not None and _known_fields(crossover, ('type', 'notes', *_CROSSOVER_HZ), 'crossover', out):
        if crossover.get('type', 'LR4') not in CROSSOVER_TYPES:
            out.fail('CROSSOVER_INVALID', 'crossover.type', f"Must be one of {', '.join(CROSSOVER_TYPES)}.")
        for key in _CROSSOVER_HZ:
            if crossover.get(key) is not None:
                _check_frequency(crossover[key], nyquist, f'crossover.{key}', out)
    out.passed(since, 'FILTERS_OK', 'filters', 'All filters and crossover corners are valid at both sample rates.')


def _check_gains(bundle, out):
    since = len(out)
    try:
        assert_cut_only(bundle, 'bundle')
    except ProfilePortabilityError:
        for path, value in itertools.islice(_boosts(bundle, 'bundle', False), MAX_PROBLEMS):
            path = path.removeprefix('bundle.')
            out.fail('NOT_CUT_ONLY', path, f'{path} must be a finite number at or below 0.0 dB; is {_show(value)}.')
    out.passed(since, 'CUT_ONLY_OK', 'bundle', 'No EQ gain or trim is above 0.0 dB.')


def _check_subwoofer(protection, nyquist, out):
    sub = protection.get('subwoofer')
    if sub is None:
        out.warn('SUBSONIC_UNVERIFIED', 'protection.subwoofer',
                 'The enclosure of the subwoofer is not stated. A ported one needs a subsonic high-pass.')
        return
    if not _known_fields(sub, _SUB_FIELDS, 'protection.subwoofer', out):
        return
    enclosure, corner, tune = (sub.get(key) for key in ('enclosure', 'subsonic_hpf_hz', 'port_tune_hz'))
    path = 'protection.subwoofer.subsonic_hpf_hz'
    if enclosure is not None and enclosure not in PORTED + SEALED:
        out.fail('ENCLOSURE_INVALID', 'protection.subwoofer.enclosure',
                 f"Must be one of {', '.join(PORTED + SEALED)}.")
        return
    if tune is not None and not (_is_finite(tune) and tune > 0):
        out.fail('PORT_TUNE_INVALID', 'protection.subwoofer.port_tune_hz',
                 f'The port tuning must be above 0 Hz; is {_show(tune)}.')
        return
    if corner is not None and not (_is_finite(corner) and corner > 0):
        out.fail('SUBSONIC_HPF_LOW', path, f'{path} must be a finite number above 0 Hz; is {_show(corner)}.')
        return
    if corner is not None:
        _check_frequency(corner, nyquist, path, out)
    if enclosure in SEALED and tune is None:        # with a port tuning it is no sealed one, whatever it is called
        out.add('PASS', 'SUBSONIC_OK', path, 'A sealed subwoofer needs no subsonic high-pass.')
        return
    if enclosure is None and tune is None:
        out.warn('SUBSONIC_UNVERIFIED', path,
                 'The enclosure of the subwoofer is not stated. A ported one needs a subsonic high-pass.')
        return
    floor = max(SUBSONIC_MIN_HZ, SUBSONIC_PORT_RATIO * tune if tune is not None else 0.0)
    if corner is None:
        out.fail('SUBSONIC_HPF_MISSING', path, f'A ported subwoofer needs a subsonic high-pass at or above {floor:g} Hz.')
    elif corner < floor - 1e-9:             # 0.75 * tune is not exact for a decimal tuning
        out.fail('SUBSONIC_HPF_LOW', path, f'The subsonic high-pass must be at or above {floor:g} Hz (18 Hz and 0.75 of '
                                           f'the port tuning); is {_show(corner)}.')
    elif tune is None:
        out.warn('SUBSONIC_UNVERIFIED', path, 'The port tuning is not stated, so only the 18 Hz floor was checked. '
                                              'State port_tune_hz to verify 0.75 of the tuning.')
    else:
        out.add('PASS', 'SUBSONIC_OK', path, f'The subsonic high-pass is at or above {floor:g} Hz.')


def _check_protection(bundle, nyquist, out):
    protection, channels = bundle.get('protection'), bundle.get('channels')
    if protection is None:
        protection = {}
    elif not _known_fields(protection, _PROTECTION_FIELDS, 'protection', out):
        return
    if 'limiter_dbfs' in protection:
        _check_limiter(protection['limiter_dbfs'], 'protection.limiter_dbfs', out)
    if type(protection.get('soft_clip', False)) is not bool:
        out.fail('INVALID_STRUCTURE', 'protection.soft_clip', 'protection.soft_clip must be true or false.')
    if (isinstance(channels, dict) and 'subwoofer' in channels) or protection.get('subwoofer') is not None:
        _check_subwoofer(protection, nyquist, out)


def _check_scenes(bundle, out):
    scenes = bundle.get('scenes')
    if scenes is None:
        return
    if not isinstance(scenes, (list, tuple)):
        out.fail('INVALID_STRUCTURE', 'scenes', 'scenes must be a list.')
        return
    channels = bundle.get('channels') if isinstance(bundle.get('channels'), dict) else {}
    for index, scene in enumerate(scenes):
        path = f'scenes[{index}]'
        if not _known_fields(scene, _SCENE_FIELDS, path, out):
            continue
        if 'trims_db' in scene and _known_fields(scene['trims_db'], tuple(channels), f'{path}.trims_db', out):
            for role, trim in scene['trims_db'].items():
                if isinstance(trim, (dict, list, tuple)):       # _check_gains looks at the plain values
                    out.fail('NOT_CUT_ONLY', f'{path}.trims_db.{_label(role)}', 'A trim must be one number.')
        if 'duration_min' in scene:
            _check_minutes(scene['duration_min'], f'{path}.duration_min', out)


def _check_runtime(bundle, out):
    since = len(out)
    _check_minutes(bundle.get('play_cap_min'), 'play_cap_min', out)
    out.passed(since, 'PLAY_CAP_OK', 'play_cap_min', f'Playback ends within {PLAY_CAP_MIN} minutes.')
    since, systemd = len(out), bundle.get('systemd')
    if systemd is None:
        out.fail('RESTART_POLICY_UNSAFE', 'systemd', 'The systemd policy is missing; Restart=no is required.')
    elif _known_fields(systemd, ('Restart', 'unit', 'notes'), 'systemd', out) \
            and not (type(systemd.get('Restart')) is str and systemd['Restart'] == RESTART_POLICY):
        out.fail('RESTART_POLICY_UNSAFE', 'systemd.Restart', 'Restart must be the text "no", so that nothing starts '
                                                             'to play again after a fault.')
    out.passed(since, 'RESTART_POLICY_OK', 'systemd', 'Restart=no.')


def _is_rate(value):
    return type(value) is int and SAMPLE_RATE_HZ[0] <= value <= SAMPLE_RATE_HZ[1]


def _check_safety(bundle, target_rate, out):
    """Every limit of the bundle, also at the sample rate of the target."""
    for key in bundle:
        if key not in BUNDLE_FIELDS:
            out.fail('UNKNOWN_FIELD', _label(key), 'This field is unknown, so its safety cannot be checked.')
    rate, metadata = bundle.get('sample_rate_hz'), bundle.get('metadata')
    if not _is_rate(rate):
        out.fail('SAMPLE_RATE_INVALID', 'sample_rate_hz', f'sample_rate_hz must be a whole number from '
                 f'{SAMPLE_RATE_HZ[0]} to {SAMPLE_RATE_HZ[1]}; is {_show(rate)}.')
    if _known_fields(metadata, (*DESCRIPTIVE, 'extra'), 'metadata', out) and metadata.get('extra'):
        out.warn('FIELDS_NOT_APPLIED', 'metadata.extra', 'The source profile had fields that are not part of a portable '
                 'profile. They were kept for reading only and are not applied. Set them by hand if you need them.')
    nyquist = min([value for value in (rate, target_rate) if _is_rate(value)] or [SAMPLE_RATE_HZ[1]]) / 2
    _check_channels(bundle, nyquist, out)
    _check_gains(bundle, out)
    _check_tweeters(bundle, out)
    _check_filters(bundle, nyquist, out)
    _check_protection(bundle, nyquist, out)
    _check_scenes(bundle, out)
    _check_runtime(bundle, out)


# ---- export --------------------------------------------------------------------------------------
def export_portable_bundle(source_profile):
    """The portable bundle of a profile, without host data and with its manifest.

    Export removes private data; it does not repair settings. An unsafe profile is exported as it is, and
    ``audit_export`` and every import refuse it.
    """
    source = _object(source_profile, 'source_profile')
    source = {key: value for key, value in source.items() if key not in _COMPUTED}      # if it is a bundle already
    categories = []
    clean = _strip(source, _literals(source), categories)
    given = clean.pop('metadata', {})
    if not isinstance(given, dict):
        raise ProfilePortabilityError('source_profile: metadata must be an object')
    metadata, extra = {}, {}
    settings = {key: clean.pop(key) for key in SETTINGS if key in clean}
    for key, value in [*given.items(), *clean.items()]:
        if key == 'extra' and isinstance(value, dict):
            extra.update(value)
        elif key in DESCRIPTIVE:
            metadata[key] = value
        else:
            extra[key] = value
    if extra:
        metadata['extra'] = extra
    bundle = {'format': FORMAT, 'schema_version': SCHEMA_VERSION, 'metadata': metadata,
              **settings,
              'sanitization': {'redacted_fields': len(categories),
                               'categories': [{'category': name, 'count': categories.count(name)}
                                              for name in sorted(set(categories))]}}
    bundle['manifest_sha256'] = compute_manifest_sha256(bundle)
    assert_bundle_sanitized(bundle)
    return bundle


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': f'portable_profile_{kind}', 'applied': False,
            'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'preset': None, **parts,
            'findings': list(findings), 'safety_note': SAFETY_NOTE}


def audit_export(source_profile):
    """Export a profile and check it: a report with the bundle in ``bundle``."""
    bundle, out = export_portable_bundle(source_profile), _Findings()
    count = bundle['sanitization']['redacted_fields']
    out.add('PASS', 'SANITIZED', 'bundle', f'No host data is left; {count} fields or passages were removed.')
    _check_safety(bundle, None, out)
    return _report('export', out, sanitization=copy.deepcopy(bundle['sanitization']),
                   manifest_sha256=bundle['manifest_sha256'], bundle=bundle)


# ---- import --------------------------------------------------------------------------------------
def _check_target(target_dac):
    """{'model', 'channels', 'sample_rate_hz', 'available_channels'} of a valid target."""
    target = _object(target_dac, 'target_dac')
    count, rate, model = target.get('channels'), target.get('sample_rate_hz'), target.get('model')
    if type(count) is not int or not 1 <= count <= MAX_CHANNELS:
        raise ProfilePortabilityError(f'target_dac: channels must be a whole number from 1 to {MAX_CHANNELS}')
    if rate is not None and not _is_rate(rate):
        raise ProfilePortabilityError('target_dac: sample_rate_hz must be a whole number from '
                                      f'{SAMPLE_RATE_HZ[0]} to {SAMPLE_RATE_HZ[1]}')
    if model is not None and type(model) is not str:
        raise ProfilePortabilityError('target_dac: model must be a text')
    free = target.get('available_channels')
    if free is None:
        free = list(range(count))
    elif not isinstance(free, (list, tuple)) or not all(type(item) is int and 0 <= item < count for item in free) \
            or len(set(free)) != len(free):
        raise ProfilePortabilityError(f'target_dac: available_channels must be different channels from 0 to {count - 1}')
    return {'model': None if model is None else _mask(model, None, []), 'channels': count, 'sample_rate_hz': rate,
            'available_channels': sorted(free)}


def _map_channels(channels, target, channel_map, out):
    """(method, {role: target channel}); the map is empty if it cannot be made."""
    roles, free = [role for role in ROLES if role in channels], target['available_channels']
    if len(roles) > len(free):
        out.fail('INSUFFICIENT_CHANNELS', 'target_dac', f"{len(roles)} channels are needed ({', '.join(roles)}), but the "
                 f'target DAC has {len(free)} available.')
    if channel_map is None:
        if len(roles) > len(free):
            return 'none', {}
        stated = [channels[role].get('index') if isinstance(channels[role], dict) else None for role in roles]
        if all(type(index) is int and index in free for index in stated) and len(set(stated)) == len(stated):
            return 'preserved', dict(zip(roles, stated))
        return 'packed', dict(zip(roles, free))
    for role in channel_map:
        if role not in channels:
            out.fail('MAP_ROLE_UNKNOWN', f'channel_map.{_label(role)}', 'The bundle has no channel with this role.')
    mapped, used = {}, {}
    for role in roles:
        path, index = f'channel_map.{role}', channel_map.get(role)
        if role not in channel_map:
            out.fail('ROLE_UNMAPPED', path, f'The channel map has no channel for {role}.')
        elif type(index) is not int or not 0 <= index < target['channels']:
            out.fail('CHANNEL_OUT_OF_RANGE', path, f"{role} must go to a channel from 0 to {target['channels'] - 1}; is "
                                                   f'{_show(index)}.')
        else:
            if index not in free:
                out.fail('CHANNEL_UNAVAILABLE', path, f'Channel {index} of the target DAC is not available.')
            if index in used:
                out.fail('CHANNEL_COLLISION', path, f'{role} and {used[index]} would both go to channel {index}.')
            used.setdefault(index, role)
            mapped[role] = index
    return 'explicit', mapped


def _check_integrity(bundle, out):
    stated = bundle.get('manifest_sha256')
    try:
        computed = compute_manifest_sha256(bundle)
    except ProfilePortabilityError:
        computed = None
    if stated is None:
        out.fail('MANIFEST_MISSING', 'manifest_sha256', 'The bundle has no manifest digest, so it cannot be verified.')
    elif computed is None or not _is_digest(stated) or stated != computed:
        out.fail('MANIFEST_MISMATCH', 'manifest_sha256', 'The digest does not match. The bundle was changed or damaged '
                                                         'after its export; get it again from its source.')
    else:
        out.add('PASS', 'MANIFEST_OK', 'manifest_sha256', 'The SHA-256 digest matches.')
    return {'verified': computed is not None and stated == computed, 'computed_sha256': computed,
            'stated_sha256': stated if _is_digest(stated) else None}


def import_and_remap_bundle(bundle, target_dac, channel_map=None):
    """Verify a bundle, move its roles to the channels of another DAC and check all limits again.

    ``target_dac`` has ``channels`` and optionally ``sample_rate_hz`` (default: the rate of the bundle),
    ``available_channels`` and ``model``. ``channel_map`` is {role: channel} for every role of the bundle. Without it the
    source channels are kept if the target has them all, and otherwise the roles fill the available channels in the order
    of ``ROLES``. Returns a report. After any FAIL ``remapped_bundle`` is None.
    """
    bundle, target = _object(bundle, 'bundle'), _check_target(target_dac)
    if channel_map is not None:
        _object(channel_map, 'channel_map')
    out = _Findings()
    if bundle.get('format') != FORMAT or type(bundle.get('schema_version')) is not int \
            or bundle['schema_version'] != SCHEMA_VERSION:
        out.fail('FORMAT_UNSUPPORTED', 'format', f'This is no {FORMAT} of version {SCHEMA_VERSION}.')
    integrity = _check_integrity(bundle, out)
    since = len(out)
    for path, category in itertools.islice(_leaks(bundle), MAX_PROBLEMS):
        out.fail('HOST_DATA_LEAK', path, f"{path} holds host data ({category.replace('_', ' ')}).")
    sanitized = len(out) == since
    out.passed(since, 'SANITIZED', 'bundle', 'The bundle holds no host data.')

    source_rate = bundle.get('sample_rate_hz')
    target_rate = target['sample_rate_hz'] = target['sample_rate_hz'] or (source_rate if _is_rate(source_rate) else None)
    _check_safety(bundle, target_rate, out)

    channels = bundle.get('channels') if isinstance(bundle.get('channels'), dict) else {}
    since = len(out)
    method, mapped = _map_channels(channels, target, channel_map, out)
    for role in TWEETERS:
        if role in mapped and not _tweeter_is_safe(bundle, role):
            out.fail('TWEETER_CHANNEL_REFUSED', f'channel_map.{role}', f'{role} is not put on channel {mapped[role]}, '
                     'because no high-pass at or above 800.0 Hz is verified for it.')
    out.passed(since, 'REMAP_OK', 'channel_map', 'Every role has a channel of its own on the target DAC.')

    resample = {'required': False, 'source_rate_hz': source_rate if _is_rate(source_rate) else None,
                'target_rate_hz': target_rate, 'note': None}
    if _is_rate(source_rate) and source_rate != target_rate:
        note = (f'The bundle was made at {source_rate} Hz and the target runs at {target_rate} Hz. Recompute the biquad '
                f'coefficients at the rate of the pipeline from the frequencies, Q and gains; never copy coefficients. '
                f'If the pipeline stays at {source_rate} Hz, use an asynchronous resampler in CamillaDSP (AsyncSinc) to '
                'the target rate.')
        resample.update(required=True, note=note)
        out.warn('RESAMPLE_REQUIRED', 'sample_rate_hz', note)
    elif _is_rate(source_rate):
        out.add('PASS', 'SAMPLE_RATE_OK', 'sample_rate_hz', f'Both run at {source_rate} Hz.')

    remapped = None
    if out.status() != 'FAIL':
        remapped = json.loads(canonical_json(bundle))
        for role, index in mapped.items():
            remapped['channels'][role]['index'] = index
        remapped['sample_rate_hz'] = target_rate
        remapped['metadata']['source_dac'] = {key: target[key] for key in ('model', 'channels', 'sample_rate_hz')
                                              if target[key] is not None}
        remapped['manifest_sha256'] = compute_manifest_sha256(remapped)
        assert_cut_only(remapped, 'remapped_bundle')
        assert_bundle_sanitized(remapped)
    rows = [{'role': role, 'source_channel': _index(channels[role]), 'target_channel': mapped.get(role)}
            for role in ROLES if role in channels]
    return _report('import', out, integrity=integrity, sanitized=sanitized, target_dac=target, map_method=method,
                   channel_map=rows, resample=resample, remapped_bundle=remapped)


def _index(channel):
    index = channel.get('index') if isinstance(channel, dict) else None
    return index if type(index) is int and abs(index) < 10 ** 6 else None


# ---- presets -------------------------------------------------------------------------------------
def _channel(index, **values):
    return {'index': index, 'trim_db': 0.0, 'delay_ms': 0.0, 'limiter_dbfs': -1.0, **values}


def _garage_21():
    """A 2.1 system on channels 3, 4 and 5 of a DAC with 8."""
    return {
        'name': 'Garage 2.1', 'description': 'Two bookshelf speakers and one ported subwoofer.', 'layout': '2.1',
        'source_dac': {'model': '8-channel USB interface', 'channels': 8, 'sample_rate_hz': 48000},
        'sample_rate_hz': 48000,
        'channels': {'left_main': _channel(3, trim_db=-1.5, delay_ms=2.1, highpass_hz=80.0),
                     'right_main': _channel(4, trim_db=-1.0, delay_ms=1.8, highpass_hz=80.0),
                     'subwoofer': _channel(5, trim_db=-3.0, limiter_dbfs=-3.0, lowpass_hz=80.0)},
        'filters': {'left_main': [{'type': 'Peaking', 'freq_hz': 142.0, 'q': 3.2, 'gain_db': -4.5}],
                    'right_main': [{'type': 'Highshelf', 'freq_hz': 8000.0, 'q': 0.7, 'gain_db': -1.5}],
                    'subwoofer': [{'type': 'Peaking', 'freq_hz': 47.0, 'q': 5.0, 'gain_db': -6.0}]},
        'crossover': {'type': 'LR4', 'mains_highpass_hz': 80.0, 'sub_lowpass_hz': 80.0},
        'protection': {'limiter_dbfs': -1.0, 'soft_clip': False,
                       'subwoofer': {'enclosure': 'ported', 'port_tune_hz': 32.0, 'subsonic_hpf_hz': 25.0}},
        'scenes': [{'name': 'Workbench', 'trim_db': -6.0, 'duration_min': 120},
                   {'name': 'Late evening', 'trim_db': -12.0, 'trims_db': {'subwoofer': -6.0}, 'duration_min': 60}],
        'play_cap_min': 240, 'systemd': {'Restart': 'no'}}


def _garage_biamp():
    """An active two-way system on channels 0 to 3 of a DAC with 6."""
    return {
        'name': 'Active two-way', 'description': 'Bi-amplified mains with compression drivers.', 'layout': 'bi-amp',
        'source_dac': {'model': '6-channel USB DAC', 'channels': 6, 'sample_rate_hz': 48000}, 'sample_rate_hz': 48000,
        'channels': {'left_main': _channel(0, lowpass_hz=1800.0), 'right_main': _channel(1, lowpass_hz=1800.0),
                     'left_tweeter': _channel(2, trim_db=-7.5, delay_ms=0.3, limiter_dbfs=-6.0, highpass_hz=1800.0),
                     'right_tweeter': _channel(3, trim_db=-7.0, delay_ms=0.3, limiter_dbfs=-6.0, highpass_hz=1800.0)},
        'filters': {'left_main': [{'type': 'Peaking', 'freq_hz': 220.0, 'q': 2.0, 'gain_db': -3.0}],
                    'left_tweeter': [{'type': 'Peaking', 'freq_hz': 3400.0, 'q': 2.5, 'gain_db': -2.0}]},
        'crossover': {'type': 'LR4', 'tweeter_highpass_hz': 1800.0, 'woofer_lowpass_hz': 1800.0},
        'protection': {'limiter_dbfs': -1.0}, 'scenes': [{'name': 'Demo', 'trim_db': -3.0}],
        'play_cap_min': 180, 'systemd': {'Restart': 'no'}}


def _with_host_data():
    """The 2.1 profile with host data in fields and texts. All values are documentation examples."""
    return {**_garage_21(), 'host_ip': '192.0.2.10', 'ipv6': '2001:db8::10',
            'tailnet_host': 'audio-node.example.ts.net', 'username': 'audio_operator',
            'home_paths': ['/home/audio-operator/garage-audio'], 'alsa_serial': 'SN-DEMO-4821',
            'mac_address': 'aa:bb:cc:dd:ee:ff', 'tokens': {'dashboard': 'tok_demo_redacted_12345'},
            'notes': 'Tuned by audio_operator from 198.51.100.42. Files are in /home/audio-operator/garage-audio, '
                     'dashboard at audio-node.example.ts.net, interface SN-DEMO-4821.'}


def _tampered():
    bundle = export_portable_bundle(_garage_21())
    bundle['filters']['subwoofer'][0]['gain_db'] = -1.0
    return bundle


def _unsafe_biamp():
    source = _garage_biamp()
    source['filters']['left_main'][0]['gain_db'] = 4.0
    source['channels']['left_main']['limiter_dbfs'] = 0.0
    source['channels']['left_tweeter']['highpass_hz'] = None
    del source['crossover']['tweeter_highpass_hz']
    return source


def _import_preset(source, target, channel_map=None):
    return lambda: import_and_remap_bundle(export_portable_bundle(source()), target, channel_map)


def _dac(channels, rate=48000):
    return {'model': f'{channels}-channel USB DAC', 'channels': channels, 'sample_rate_hz': rate}


# name: (expected status, description, function)
PRESETS = {
    'remap_21_8ch_to_4ch': ('PASS', '2.1 profile from channels 3 to 5 of an 8-channel DAC onto a 4-channel DAC',
                            _import_preset(_garage_21, _dac(4))),
    'remap_biamp_6ch_to_6ch': ('PASS', 'Bi-amp profile onto other channels of a 6-channel DAC',
                               _import_preset(_garage_biamp, _dac(6), {'left_main': 2, 'right_main': 3,
                                                                       'left_tweeter': 4, 'right_tweeter': 5})),
    'export_sanitize_host_data': ('PASS', 'Export that removes addresses, paths, names, serials and tokens',
                                  lambda: audit_export(_with_host_data())),
    'resample_48k_to_96k': ('WARN', '48 kHz profile onto a DAC at 96 kHz', _import_preset(_garage_21, _dac(4, 96000))),
    'tampered_manifest': ('FAIL', 'A filter was changed after the export',
                          lambda: import_and_remap_bundle(_tampered(), _dac(4))),
    'biamp_onto_2ch_dac': ('FAIL', 'Four bi-amp channels onto a stereo DAC', _import_preset(_garage_biamp, _dac(2))),
    'channel_collision': ('FAIL', 'A channel map that puts two roles on one output',
                          _import_preset(_garage_21, _dac(4), {'left_main': 0, 'right_main': 1, 'subwoofer': 1})),
    'unsafe_boost_limiter_tweeter': ('FAIL', 'A boost, a limiter at 0 dBFS and a tweeter without its high-pass',
                                     _import_preset(_unsafe_biamp, _dac(6)))}


def list_presets():
    """[{'name', 'expected_status', 'description'}] of the presets."""
    return [{'name': name, 'expected_status': status, 'description': text}
            for name, (status, text, _) in PRESETS.items()]


def audit_preset(name):
    """The report of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise ProfilePortabilityError(f"preset: must be one of {', '.join(PRESETS)}")
    return {**PRESETS[name][2](), 'preset': name}


# ---- output --------------------------------------------------------------------------------------
def _clean(text):
    """One line without terminal codes."""
    return ''.join(char if char.isprintable() else '?' for char in str(text))


def _facts(report):
    """[(name, value)] for the head of a report."""
    if report['kind'] == 'portable_profile_export':
        found = ', '.join(f"{item['category']} {item['count']}" for item in report['sanitization']['categories'])
        return [('Manifest SHA-256', report['manifest_sha256']),
                ('Removed', f"{report['sanitization']['redacted_fields']}" + (f' ({found})' if found else ''))]
    target, resample = report['target_dac'], report['resample']
    return [('Target DAC', f"{target['model'] or 'not named'}, {target['channels']} channels, "
                           f"{target['sample_rate_hz'] or 'unknown'} Hz"),
            ('Manifest', 'verified' if report['integrity']['verified'] else 'NOT verified'),
            ('Channel map', report['map_method']),
            ('Resampling', f"{resample['source_rate_hz']} to {resample['target_rate_hz']} Hz" if resample['required']
             else 'not needed')]


def _report_text(report):
    title = 'Portable profile ' + report['kind'].rpartition('_')[2]
    lines = [f"{title}: {report['status']}" + (f" (preset {report['preset']})" if report['preset'] else '')]
    lines += [f'  {name:<17} {_clean(value)}' for name, value in _facts(report)]
    for row in report.get('channel_map', ()):
        lines.append(f"  {row['role']:<17} channel {_dash(row['source_channel'])} -> {_dash(row['target_channel'])}")
    lines += ['Checks:', *(f"  [{item['status']}] {item['code']}: {_clean(item['message'])}"
                           for item in report['findings'])]
    if report['ok']:
        lines.append('Use --json for the bundle itself.')
    return '\n'.join([*lines, report['safety_note']])


def _dash(value):
    return '-' if value is None else value


def _cell(text):
    return re.sub(r'([\\|`*_<>\[\]])', r'\\\1', _clean(text))


def render_markdown(report):
    """A report of this module as Markdown."""
    lines = [f"# Portable profile {report['kind'].rpartition('_')[2]}: {report['status']}", '']
    if report['preset']:
        lines += [f"Preset: `{report['preset']}`", '']
    lines += [f'- **{name}:** {_cell(value)}' for name, value in _facts(report)]
    if report.get('channel_map'):
        lines += ['', '| Role | Source channel | Target channel |', '| --- | --- | --- |']
        lines += [f"| `{row['role']}` | {_dash(row['source_channel'])} | {_dash(row['target_channel'])} |"
                  for row in report['channel_map']]
    lines += ['', '| Status | Check | Where | Result |', '| --- | --- | --- | --- |']
    lines += [f"| {item['status']} | `{item['code']}` | {_cell(item['subject'])} | {_cell(item['message'])} |"
              for item in report['findings']]
    return '\n'.join([*lines, '', f"> {report['safety_note']}"])


def _emit(text, error=False):
    """Print a text, to stderr if it is an error. If the reader, like head, has stopped, the verdict still counts."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:                              # closed before the start
        return
    try:
        print(text, file=stream, flush=True)
    except OSError as failure:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not error and not isinstance(failure, BrokenPipeError):      # a full disk: the report is not complete
            raise ProfilePortabilityError(f'output: cannot be written ({failure.strerror})', 'unwritable') from None


# ---- command line --------------------------------------------------------------------------------
def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ProfilePortabilityError('a key is there more than once', 'invalid_json')
    return found


def _constant(_):
    raise ProfilePortabilityError('NaN and Infinity are no JSON', 'invalid_json')


def _parse_json(text, name):
    try:
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_constant)
    except ProfilePortabilityError as error:
        raise ProfilePortabilityError(f'{name}: {error.message}', error.code) from None
    except RecursionError:
        raise ProfilePortabilityError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_deep') from None
    except json.JSONDecodeError as error:
        raise ProfilePortabilityError(f'{name}: is no valid JSON (line {error.lineno}, column {error.colno})',
                                      'invalid_json') from None
    except ValueError:                              # a number with too many digits
        raise ProfilePortabilityError(f'{name}: holds a number that is too long', 'invalid_json') from None
    return _object(value, name)


def _load(path, name):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_BYTES + 1)
    except (OSError, ValueError) as error:          # ValueError: a null byte in the path
        reason = getattr(error, 'strerror', None) or 'invalid path'
        raise ProfilePortabilityError(f'{name}: cannot read the file ({reason})', 'unreadable') from None
    if len(data) > MAX_BYTES:
        raise ProfilePortabilityError(f'{name}: the file is larger than {MAX_BYTES} bytes', 'too_large')
    try:
        return _parse_json(data.decode('utf-8-sig'), name)
    except UnicodeDecodeError:
        raise ProfilePortabilityError(f'{name}: the file is not UTF-8', 'invalid_json') from None


def _parse_map(text):
    """{role: channel} from left_main=0,right_main=1 or from a JSON object."""
    if text.lstrip().startswith('{'):
        return _parse_json(text, 'channel_map')
    found = {}
    for part in text.split(','):
        role, _, index = (item.strip() for item in part.partition('='))
        if not role or not re.fullmatch(r'[+-]?[0-9]{1,6}', index):
            raise ProfilePortabilityError('channel_map: must be role=channel,... or a JSON object')
        if role in found:
            raise ProfilePortabilityError('channel_map: a role is there more than once')
        found[role] = int(index)
    return found


def _import_file(path, options):
    bundle = _load(path, 'import')
    for key in ('bundle', 'remapped_bundle'):       # the --json output of --export or --import
        if 'format' not in bundle and isinstance(bundle.get(key), dict):
            bundle = bundle[key]
    metadata = bundle.get('metadata')
    source = metadata.get('source_dac') if isinstance(metadata, dict) else None
    count = options.target_channels
    if count is None:
        count = source.get('channels') if isinstance(source, dict) else None
        if type(count) is not int or not 1 <= count <= MAX_CHANNELS:
            raise ProfilePortabilityError('target_channels: is needed, because the bundle does not state its DAC')
    channel_map = None if options.channel_map is None else _parse_map(options.channel_map)
    return import_and_remap_bundle(bundle, {'channels': count, 'sample_rate_hz': options.target_rate}, channel_map)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {_clean(' '.join(message.split()))}", error=True)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.profile_portability', allow_abbrev=False,
        description='Export a speaker and room profile without host data, or check a bundle and move it to another DAC. '
                    'Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid input or wrong arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    which.add_argument('--all', action='store_true', help='audit every preset')
    which.add_argument('--export', metavar='JSON', help='profile file to export; --json prints the bundle too')
    which.add_argument('--import', dest='import_file', metavar='JSON',
                       help='bundle file, or the --json output of --export')
    parser.add_argument('--target-channels', type=int, metavar='N',
                        help='output channels of the target DAC (default: those of the source DAC)')
    parser.add_argument('--target-rate', type=int, metavar='HZ',
                        help='sample rate of the target DAC (default: that of the bundle)')
    parser.add_argument('--channel-map', metavar='MAP',
                        help='role=channel,... or a JSON object; channels count from 0 (default: automatic)')
    style = parser.add_mutually_exclusive_group()
    style.add_argument('--json', action='store_true', help='print JSON')
    style.add_argument('--emit-markdown', action='store_true', help='print Markdown')
    return parser


def _presets(options):
    items = list_presets()
    if options.json:
        return json.dumps(items, indent=2, allow_nan=False)
    if options.emit_markdown:
        return '\n'.join(['| Preset | Expected | Description |', '| --- | --- | --- |',
                          *(f"| `{item['name']}` | {item['expected_status']} | {_cell(item['description'])} |"
                            for item in items)])
    return '\n'.join(f"{item['name']:<29} {item['expected_status']}  {item['description']}" for item in items)


def _render(reports, options):
    """The text for one report, or for a list of them with a summary."""
    one = not isinstance(reports, list)
    if options.json:
        if not one:
            ok = all(item['ok'] for item in reports)
            status = max((item['status'] for item in reports), key=('PASS', 'WARN', 'FAIL').index)
            reports = {'schema_version': SCHEMA_VERSION, 'kind': 'portable_profile_set', 'applied': False,
                       'live_sound_changed': False, 'ok': ok, 'status': status, 'reports': reports}
        return json.dumps(reports, indent=2, allow_nan=False)
    render = render_markdown if options.emit_markdown else _report_text
    if one:
        return render(reports)
    if options.emit_markdown:
        return '\n\n'.join(map(render, reports))
    return '\n\n'.join([*map(render, reports), '\n'.join(
        ['Summary:', *(f"  {item['status']}  {item['preset']}" for item in reports)])])


def _run(options):
    """The report, or the reports of all presets."""
    if options.all:
        return [audit_preset(name) for name in PRESETS]
    if options.preset is not None:
        return audit_preset(options.preset)
    if options.export is not None:
        return audit_export(_load(options.export, 'export'))
    return _import_file(options.import_file, options)


def main(argv=None):
    """Run the command line. 0 is pass or warn, 1 fail, 2 invalid input or an output that cannot be written."""
    parser, options = _parser(), None
    try:
        options = parser.parse_args(argv)
        if options.import_file is None and any(value is not None for value in (
                options.target_channels, options.target_rate, options.channel_map)):
            parser.error('--target-channels, --target-rate and --channel-map need --import')
        if options.list_presets:
            _emit(_presets(options))
            return 0
        reports = _run(options)
        _emit(_render(reports, options))
    except ProfilePortabilityError as error:
        if options is not None and options.json:
            with contextlib.suppress(ProfilePortabilityError):
                _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        _emit(f'error: {_clean(error.message)}', error=True)
        return 2
    return 0 if all(item['ok'] for item in (reports if isinstance(reports, list) else [reports])) else 1


if __name__ == '__main__':
    sys.exit(main())
