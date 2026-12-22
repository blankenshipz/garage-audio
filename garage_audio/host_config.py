"""Per-install host pins read from root-owned operator configuration, never compiled in.

Standard library only. This module is imported by the root boot owner, the device
worker, the enrollment installer and scripts/check-host-config, so every consumer
applies the SAME validation. Each validator fails closed: a missing, empty, wrongly
typed, placeholder or otherwise malformed value raises ValueError naming the key. The
offending value is never echoed (it may be a host identifier).

Where each value lives (see docs/operations/host-config-migration.md):

* ``/etc/garage-audio/audio-boot.json`` (root-owned, mode 0600, exact schema):
  ``install_root``, ``parent_interface``, ``carrier_mac``, ``carrier_image``; ``ma_settings``
  must equal ``install_root + '/state/ma/settings.json'``. Optional: ``ma_enrollment``
  (``disabled``, the default, or ``enabled``).
* ``/etc/garage-audio/docker-device.json`` (root-owned device policy):
  ``identity.serial`` (validated by :func:`validate_serial`).

The hardware MODEL (USB 1397:0514, ALSA card UMC1820, 12ch S24_3LE 48 kHz, outputs)
stays pinned in ``garage_audio/audio_device.py``; only per-install values live here.
"""
import ipaddress
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat

BOOT_CONFIG = Path('/etc/garage-audio/audio-boot.json')
MIGRATION_DOC = 'docs/operations/host-config-migration.md'
BOOT_KEYS = frozenset({'project', 'compose', 'environment', 'images', 'hook', 'ma_settings',
                       'receiver_binary_sha256', 'install_root', 'parent_interface', 'carrier_mac',
                       'carrier_image'})
OPTIONAL_BOOT_KEYS = frozenset({'ma_enrollment'})
PROJECT = 'garage-audio-next'

# Obvious template values. Comparison is case-insensitive. Anything containing <, >, a
# space or punctuation is already rejected by the shape patterns below.
PLACEHOLDERS = frozenset({
    'changeme', 'change_me', 'replaceme', 'replace_me', 'placeholder', 'example', 'serial',
    'yourserial', 'your_serial', 'todo', 'fixme', 'none', 'null', 'unknown', 'default',
    'undefined', 'unset', 'nic', 'iface', 'interface', 'parent', 'parentnic', 'parent_nic',
})
PATH_PLACEHOLDERS = frozenset({'changeme', 'change_me', 'replaceme', 'replace_me', 'placeholder',
                               'install_root', 'install-root', 'your-install-root'})
SERIAL = re.compile(r'[A-Za-z0-9]{1,32}')
MAC = re.compile(r'[0-9a-f]{2}(?::[0-9a-f]{2}){5}')
INTERFACE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,14}')
IMAGE_ID = re.compile(r'sha256:([0-9a-f]{64})')
# [registry[:port]/]name[/name...]@sha256:<digest>; a tag is never accepted, even with a digest.
IMAGE_DIGEST = re.compile(r'((?:[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?/)?'
                          r'[a-z0-9]+(?:(?:\.|__?|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:\.|__?|-+)[a-z0-9]+)*)*)'
                          r'@sha256:([0-9a-f]{64})')
MAX_IMAGE_LENGTH = 255 + len('@sha256:') + 64
MA_ENROLLMENT_MODES = ('disabled', 'enabled')
PATH_COMPONENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9._-]{0,63}')
# Carrier-internal names created inside the private namespace and loopback.
RESERVED_INTERFACES = frozenset({'lo'})
RESERVED_INTERFACE_PREFIXES = ('ga-',)
# An install root must be a dedicated directory, never a system tree itself.
RESERVED_ROOTS = frozenset({'/', '/bin', '/boot', '/dev', '/etc', '/home', '/lib', '/lib64', '/opt',
                            '/proc', '/root', '/run', '/sbin', '/srv', '/sys', '/tmp', '/usr',
                            '/var', '/mnt', '/media'})
# ...nor anywhere beneath a kernel, runtime, boot or OS tree (first path component).
RESERVED_FIRST_COMPONENTS = frozenset({'proc', 'sys', 'dev', 'run', 'tmp', 'boot', 'etc', 'bin', 'sbin',
                                       'lib', 'lib64', 'usr'})
MAX_ROOT_LENGTH = 200


def _placeholder(value):
    lowered = value.lower()
    return lowered in PLACEHOLDERS or len(set(lowered)) == 1


def validate_serial(value, key='identity.serial'):
    """USB serial of THIS installation's interface: 1-32 ASCII letters/digits.

    Alphanumeric only on purpose: the value is quoted into udev rules (ATTRS{serial}=="...")
    where quotes, backslashes and the glob characters * ? [ would change the match.
    """
    if type(value) is not str:
        raise ValueError(f'{key}: string required (see {MIGRATION_DOC})')
    if not SERIAL.fullmatch(value):
        raise ValueError(f'{key}: 1-32 ASCII letters/digits required; no fallback to discovery')
    if _placeholder(value):
        raise ValueError(f'{key}: placeholder value; set the real USB serial of this interface')
    return value


def validate_mac(value, key='carrier_mac'):
    """Carrier macvlan MAC: lower-case colon form, locally administered unicast."""
    if type(value) is not str:
        raise ValueError(f'{key}: string required (see {MIGRATION_DOC})')
    if not MAC.fullmatch(value):
        raise ValueError(f'{key}: lower-case aa:bb:cc:dd:ee:ff form required')
    first = int(value[:2], 16)
    if first & 0x01:
        raise ValueError(f'{key}: unicast address required (multicast/broadcast bit set)')
    if not first & 0x02:
        raise ValueError(f'{key}: locally administered address required (bit 0x02 of first octet)')
    if value[3:] == '00:00:00:00:00':
        raise ValueError(f'{key}: placeholder value; choose a unique address for this installation')
    return value


def validate_interface(value, key='parent_interface'):
    """Macvlan parent: an ordinary Linux interface name (<= 15 chars), not loopback."""
    if type(value) is not str:
        raise ValueError(f'{key}: string required (see {MIGRATION_DOC})')
    if not INTERFACE.fullmatch(value):
        raise ValueError(f'{key}: Linux interface name of 1-15 characters [A-Za-z0-9._-] required')
    if value in RESERVED_INTERFACES or value.startswith(RESERVED_INTERFACE_PREFIXES):
        raise ValueError(f'{key}: loopback or carrier-internal interface refused')
    if _placeholder(value):
        raise ValueError(f'{key}: placeholder value; set the wired LAN interface of this host')
    return value


def validate_carrier_image(value, key='carrier_image'):
    """Carrier container image: an exact local image ID or a registry reference pinned by digest."""
    if type(value) is not str:
        raise ValueError(f'{key}: string required (see {MIGRATION_DOC})')
    if len(value) > MAX_IMAGE_LENGTH:
        raise ValueError(f'{key}: bounded image reference required')
    local, pinned = IMAGE_ID.fullmatch(value), IMAGE_DIGEST.fullmatch(value)
    if not local and not pinned:
        raise ValueError(f'{key}: sha256:<64 lowercase hex> or <repository>@sha256:<64 lowercase hex> '
                         'required; a tag is not a pin')
    digest = local.group(1) if local else pinned.group(2)
    if digest == '0' * 64 or (pinned and any(part in PATH_PLACEHOLDERS for part in pinned.group(1).split('/'))):
        raise ValueError(f'{key}: placeholder value; set the real carrier image')
    return value


def validate_ma_enrollment(value, key='ma_enrollment'):
    """Whether the lifecycle owner drives the MA enrollment units: 'disabled' or 'enabled'."""
    if type(value) is not str:
        raise ValueError(f'{key}: string required (see {MIGRATION_DOC})')
    if value not in MA_ENROLLMENT_MODES:
        raise ValueError(f"{key}: 'disabled' or 'enabled' required")
    return value


def validate_absolute_path(value, key):
    """Absolute, already-normalized path of conservative components (no '..', no '//',
    no trailing slash, no whitespace or shell/systemd metacharacters)."""
    if type(value) is not str:
        raise ValueError(f'{key}: string required (see {MIGRATION_DOC})')
    if not value.startswith('/') or value == '/' or value.endswith('/') or len(value) > MAX_ROOT_LENGTH + 64:
        raise ValueError(f'{key}: absolute path without trailing slash required')
    parts = value.split('/')[1:]
    if any(not PATH_COMPONENT.fullmatch(part) or part in ('.', '..') for part in parts) \
            or str(PurePosixPath(value)) != value:
        raise ValueError(f'{key}: normalized path of [A-Za-z0-9._-] components required')
    if any(part.lower() in PATH_PLACEHOLDERS for part in parts):
        raise ValueError(f'{key}: placeholder path component; set the real path')
    return value


def validate_install_root(value, key='install_root'):
    validate_absolute_path(value, key)
    if len(value) > MAX_ROOT_LENGTH or value in RESERVED_ROOTS \
            or value.split('/')[1] in RESERVED_FIRST_COMPONENTS:
        raise ValueError(f'{key}: dedicated install directory required, not a system directory')
    return value


def derived_paths(install_root):
    """Every path that is pinned relative to the install root."""
    root = validate_install_root(install_root)
    return {'install_root': root,
            'ma_state': root + '/state/ma',
            'ma_settings': root + '/state/ma/settings.json',
            'enrollment_root': root + '/state/ma-enrollment'}


def validate_enrollment_root(value, key='enrollment_root'):
    """The MA enrollment directory: exactly ``<install_root>/state/ma-enrollment``."""
    validate_absolute_path(value, key)
    suffix = '/state/ma-enrollment'
    if not value.endswith(suffix) or derived_paths(value[:-len(suffix)])['enrollment_root'] != value:
        raise ValueError(f'{key}: must be <install_root>{suffix}')
    return value


# Music Assistant endpoint for the enrollment installer/admission (root-owned deployment
# input). Either the compose service name or a literal RFC1918 IPv4 address, always plain
# http on port 8095 with no path, userinfo, query or fragment.
MA_ENDPOINT_HOST = 'music-assistant'
MA_ENDPOINT_PORT = 8095
MA_ENDPOINT = re.compile(r'http://([0-9a-z.-]{1,63}):8095')
OCTET = re.compile(r'0|[1-9][0-9]{0,2}')
PRIVATE_NETWORKS = tuple(ipaddress.IPv4Network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


def validate_ma_endpoint(value, key='ma_endpoint'):
    """``http://music-assistant:8095`` or ``http://<RFC1918 IPv4>:8095``, nothing else.

    The address must be dotted-quad without leading zeros and inside 10.0.0.0/8,
    172.16.0.0/12 or 192.168.0.0/16 (so loopback, link-local, public, CGNAT and other
    hostnames are refused)."""
    if type(value) is not str:
        raise ValueError(f'{key}: string required')
    match = MA_ENDPOINT.fullmatch(value)
    if not match:
        raise ValueError(f'{key}: http://music-assistant:8095 or http://<private IPv4>:8095 required')
    host = match.group(1)
    if host == MA_ENDPOINT_HOST:
        return value
    octets = host.split('.')
    if len(octets) != 4 or not all(OCTET.fullmatch(o) for o in octets):
        raise ValueError(f'{key}: music-assistant or a dotted-quad IPv4 address without leading zeros required')
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        raise ValueError(f'{key}: valid IPv4 address required') from None
    if not any(address in network for network in PRIVATE_NETWORKS):
        raise ValueError(f'{key}: RFC1918 private address required (10/8, 172.16/12, 192.168/16)')
    return value


MA_SETTINGS_ENV = 'GARAGE_MA_SETTINGS'


def ma_settings_from_env(environ=None):
    """Generation-A display read (speaker_controller): absolute path to MA settings.json from
    GARAGE_MA_SETTINGS. Unset or invalid raises ValueError (callers report 'unavailable')."""
    value = (os.environ if environ is None else environ).get(MA_SETTINGS_ENV)
    validate_absolute_path(value, MA_SETTINGS_ENV)
    if not value.endswith('/settings.json'):
        raise ValueError(f'{MA_SETTINGS_ENV}: path to Music Assistant settings.json required')
    return value


def strict_json(text):
    """json.loads that refuses duplicate keys and NaN/Infinity."""
    def pairs(items):
        result = {}
        for name, item in items:
            if name in result:
                raise ValueError('duplicate JSON key refused')
            result[name] = item
        return result

    def constant(name):
        raise ValueError('non-finite JSON number refused')

    def finite(literal):
        # Overflowing literals such as 1e999 parse to inf without reaching parse_constant.
        number = float(literal)
        if not math.isfinite(number):
            raise ValueError('non-finite JSON number refused')
        return number
    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant, parse_float=finite)


def validate_boot_keys(config):
    """Exact boot schema (BOOT_KEYS required, OPTIONAL_BOOT_KEYS allowed): names every missing
    or unknown key (values never echoed)."""
    if not isinstance(config, dict):
        raise ValueError('exact network-only boot schema required: JSON object expected')
    missing = sorted(BOOT_KEYS - set(config))
    unknown = sorted(set(config) - BOOT_KEYS - OPTIONAL_BOOT_KEYS)
    if missing:
        raise ValueError('exact network-only boot schema required: missing key(s) '
                         + ', '.join(missing) + f' (see {MIGRATION_DOC})')
    if unknown:
        raise ValueError('exact network-only boot schema required: unknown key(s) '
                         + ', '.join(repr(k)[:40] for k in unknown))
    if config['project'] != PROJECT:
        raise ValueError('exact network-only boot schema required')
    return config


def boot_pins(config):
    """Validated per-install pins from a parsed boot configuration (pure; no I/O)."""
    validate_boot_keys(config)
    paths = derived_paths(config['install_root'])
    validate_interface(config['parent_interface'])
    validate_mac(config['carrier_mac'])
    validate_carrier_image(config['carrier_image'])
    if 'ma_enrollment' in config:
        validate_ma_enrollment(config['ma_enrollment'])
    if type(config['ma_settings']) is not str or config['ma_settings'] != paths['ma_settings']:
        raise PermissionError('existing retained MA data only: ma_settings must equal '
                              'install_root + /state/ma/settings.json')
    return {**paths, 'parent_interface': config['parent_interface'],
            'carrier_mac': config['carrier_mac'], 'carrier_image': config['carrier_image'],
            'ma_enrollment': config.get('ma_enrollment', 'disabled')}


def carrier_link(config):
    """(parent_interface, carrier_mac) for audio_network.Carrier.start."""
    return (validate_interface(config['parent_interface']), validate_mac(config['carrier_mac']))


def carrier_image(config):
    """Pinned carrier image reference for audio_network.Carrier.start."""
    return validate_carrier_image(config['carrier_image'])


def ma_enrollment_enabled(config):
    """True only when the boot configuration explicitly enables MA enrollment."""
    return validate_ma_enrollment(config.get('ma_enrollment', 'disabled')) == 'enabled'


def read_boot_config(path=BOOT_CONFIG):
    """Parse the private root boot configuration after ownership checks (root only)."""
    path = Path(path)
    info = path.lstat()
    if os.geteuid() != 0 or not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise PermissionError('private root boot configuration required')
    if info.st_size > 65536:
        raise PermissionError('bounded root boot configuration required')
    return strict_json(path.read_text())


def load_boot_pins(path=BOOT_CONFIG):
    """Root consumers that need only the per-install pins (enrollment installer, MA reference)."""
    return boot_pins(read_boot_config(path))
