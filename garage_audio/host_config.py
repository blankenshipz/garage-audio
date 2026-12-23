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
  (``disabled``, the default, or ``enabled``), ``carrier_network`` (DHCP with a stable client
  hostname, the default, or a static private address) and ``notify_hook`` (``disabled``, the default, or a pinned file).
* ``/etc/garage-audio/docker-device.json`` (root-owned device policy):
  ``identity`` (validated by :func:`validate_device_identity`): the USB serial, or an
  explicit opt-in USB port for devices that have no usable serial.

A version 1 device policy admits only the hardware MODEL pinned in
``garage_audio/audio_device.py`` (UMC1820); a version 2 policy declares the model itself.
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
OPTIONAL_BOOT_KEYS = frozenset({'ma_enrollment', 'carrier_network', 'notify_hook'})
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
# At least one letter or digit. No whitespace, quotes, backslashes, globs or control characters.
SERIAL = re.compile(r'(?=.*[A-Za-z0-9])[A-Za-z0-9._:-]{1,64}')
USB_ID = re.compile(r'[0-9a-f]{4}')
CARD_ID = re.compile(r'[A-Za-z0-9_-]{1,32}')
USB_PORT = re.compile(r'[0-9]+-[0-9]+(\.[0-9]+)*')  # sysfs name of a USB device: bus-port[.port...]
MAX_USB_PORT_LENGTH = 32
MAX_PCM = 31
MAC = re.compile(r'[0-9a-f]{2}(?::[0-9a-f]{2}){5}')
INTERFACE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,14}')
IMAGE_ID = re.compile(r'sha256:([0-9a-f]{64})')
# [registry[:port]/]name[/name...]@sha256:<digest>; a tag is never accepted, even with a digest.
IMAGE_DIGEST = re.compile(r'((?:[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?/)?'
                          r'[a-z0-9]+(?:(?:\.|__?|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:\.|__?|-+)[a-z0-9]+)*)*)'
                          r'@sha256:([0-9a-f]{64})')
MAX_IMAGE_LENGTH = 255 + len('@sha256:') + 64
MA_ENROLLMENT_MODES = ('disabled', 'enabled')
DEFAULT_CARRIER_HOSTNAME = 'garage-audio'
STATIC_PREFIX_MIN, STATIC_PREFIX_MAX = 16, 30
HOSTNAME_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')  # one RFC 1123 label, lower case
SHA256 = re.compile(r'[0-9a-f]{64}')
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
    """USB serial of THIS installation's interface: 1-64 ASCII letters, digits, '-', '_', '.', ':'.

    Bounded on purpose: the value is quoted into udev rules (ATTRS{serial}=="...") where
    quotes, backslashes and the glob characters * ? [ | would change the match.
    """
    if type(value) is not str:
        raise ValueError(f'{key}: string required (see {MIGRATION_DOC})')
    if not SERIAL.fullmatch(value):
        raise ValueError(f'{key}: 1-64 ASCII letters, digits or - _ . : required; no fallback to discovery')
    if _placeholder(value) or _placeholder(re.sub('[-.:]', '_', value)):
        raise ValueError(f'{key}: placeholder value; set the real USB serial of this interface')
    return value


def escape_udev_value(value):
    """Text for a double-quoted udev match value that matches ``value`` literally.

    udev treats * ? [ as globs (escaped here as one-character classes) and | as "or", and has
    no portable escape for the latter, quotes or backslashes: those, and anything that is not
    printable ASCII, are refused. Defence in depth: validated identities need no escaping.
    """
    if type(value) is not str or not value or not value.isascii() or not value.isprintable() \
            or any(character in value for character in '"\\|'):
        raise ValueError('udev value: printable ASCII without quotes, backslashes or | required')
    return re.sub(r'[*?\[]', lambda match: f'[{match.group()}]', value)


def validate_usb_port(path, key='identity.binding.path'):
    """USB port path as sysfs names it, e.g. ``1-2.3`` (bus 1, port 2, then hub port 3)."""
    if type(path) is not str:
        raise ValueError(f'{key}: string required')
    if len(path) > MAX_USB_PORT_LENGTH or not USB_PORT.fullmatch(path):
        raise ValueError(f'{key}: USB port path such as 1-2.3 required')
    return path


def validate_device_identity(identity):
    """USB/ALSA identity of one playback device, returned unchanged.

    vendor, product, alsa_card and pcm, plus exactly one of ``serial`` (the version 1 form,
    also valid in version 2) or ``binding``: ``{"kind": "serial", "value": ...}`` or
    ``{"kind": "usb-port", "path": ...}``.
    """
    common = {'vendor', 'product', 'alsa_card', 'pcm'}
    if not isinstance(identity, dict) or set(identity) not in (common | {'serial'}, common | {'binding'}):
        raise ValueError('identity: vendor, product, alsa_card, pcm and exactly one of serial or binding required')
    for key in ('vendor', 'product'):
        if type(identity[key]) is not str or not USB_ID.fullmatch(identity[key]):
            raise ValueError(f'identity.{key}: four lower-case hex digits required')
    if type(identity['alsa_card']) is not str or not CARD_ID.fullmatch(identity['alsa_card']):
        raise ValueError('identity.alsa_card: ALSA card id of 1-32 characters [A-Za-z0-9_-] required')
    if type(identity['pcm']) is not int or not 0 <= identity['pcm'] <= MAX_PCM:
        raise ValueError(f'identity.pcm: integer from 0 to {MAX_PCM} required')
    if 'serial' in identity:
        validate_serial(identity['serial'])
        return identity
    binding = identity['binding']
    kind = binding.get('kind') if isinstance(binding, dict) else None
    if kind == 'serial' and set(binding) == {'kind', 'value'}:
        validate_serial(binding['value'], 'identity.binding.value')
    elif kind == 'usb-port' and set(binding) == {'kind', 'path'}:
        validate_usb_port(binding['path'])
    else:
        raise ValueError('identity.binding: {"kind": "serial", "value": ...} or '
                         '{"kind": "usb-port", "path": ...} required')
    return identity


def identity_binding(identity):
    """('serial', value) or ('usb-port', path) of a validated identity in either form."""
    if 'serial' in identity:
        return 'serial', identity['serial']
    binding = identity['binding']
    return binding['kind'], binding['value' if binding['kind'] == 'serial' else 'path']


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


def _canonical_ipv4(text):
    """The IPv4Address of a dotted quad without leading zeros or whitespace, else None."""
    octets = text.split('.')
    if len(octets) != 4 or not all(OCTET.fullmatch(o) and int(o) <= 255 for o in octets):
        return None
    return ipaddress.IPv4Address(text)


def _validate_static_network(value, key):
    if not {'mode', 'address'} <= set(value) <= {'mode', 'address', 'gateway'}:
        raise ValueError(f'{key}: static mode requires address and allows only gateway besides it')
    if type(value['address']) is not str:
        raise ValueError(f'{key}: address must be a string in the form a.b.c.d/nn')
    host, _, prefix = value['address'].partition('/')
    address = _canonical_ipv4(host)
    if address is None or not OCTET.fullmatch(prefix):
        raise ValueError(f'{key}: address must have the canonical form a.b.c.d/nn')
    if not STATIC_PREFIX_MIN <= int(prefix) <= STATIC_PREFIX_MAX:
        raise ValueError(f'{key}: address prefix length must be {STATIC_PREFIX_MIN} to {STATIC_PREFIX_MAX}')
    if not any(address in network for network in PRIVATE_NETWORKS):
        raise ValueError(f'{key}: address must be RFC1918 private (10/8, 172.16/12, 192.168/16)')
    subnet = ipaddress.IPv4Network((address, int(prefix)), strict=False)
    reserved = (subnet.network_address, subnet.broadcast_address)
    if address in reserved:
        raise ValueError(f'{key}: address must not be the network or broadcast address of its subnet')
    if 'gateway' in value:
        gateway = _canonical_ipv4(value['gateway']) if type(value['gateway']) is str else None
        if gateway is None:
            raise ValueError(f'{key}: gateway must be a canonical IPv4 address string (omit it for no router)')
        if gateway not in subnet or gateway in (address, *reserved):
            raise ValueError(f'{key}: gateway must be another host address in the subnet of address')
    return value


def validate_carrier_network(value, key='carrier_network'):
    """How the carrier gets its LAN address: ``{"mode": "dhcp"}`` with an optional ``hostname``,
    or ``{"mode": "static", "address": "a.b.c.d/nn"}`` with an optional ``gateway``."""
    if not isinstance(value, dict):
        raise ValueError(f'{key}: JSON object required (see {MIGRATION_DOC})')
    if value.get('mode') == 'static':
        return _validate_static_network(value, key)
    if value.get('mode') != 'dhcp':
        raise ValueError(f"{key}: mode 'dhcp' or 'static' required")
    if not set(value) <= {'mode', 'hostname'}:
        raise ValueError(f'{key}: only mode and hostname are allowed with DHCP')
    if 'hostname' in value and (type(value['hostname']) is not str
                                or not HOSTNAME_LABEL.fullmatch(value['hostname'])):
        raise ValueError(f'{key}: hostname must be one label of 1-63 characters a-z 0-9 -, '
                         "without a leading or trailing '-'")
    return value


def validate_notify_hook(value, key='notify_hook'):
    """Either 'disabled' or the pinned file ``{"path": <absolute path>, "sha256": <hex digest>}``."""
    if type(value) is str and value == 'disabled':
        return value
    if not isinstance(value, dict) or set(value) != {'path', 'sha256'}:
        raise ValueError(f"{key}: 'disabled' or an object with exactly path and sha256 required")
    validate_absolute_path(value['path'], f'{key}.path')
    if type(value['sha256']) is not str or not SHA256.fullmatch(value['sha256']):
        raise ValueError(f'{key}.sha256: 64 lowercase hex characters required')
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
    if 'carrier_network' in config:
        validate_carrier_network(config['carrier_network'])
    if 'notify_hook' in config:
        validate_notify_hook(config['notify_hook'])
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


def carrier_network(config):
    """Carrier network settings for audio_network.Carrier.start; an absent key means DHCP."""
    value = validate_carrier_network(config.get('carrier_network', {'mode': 'dhcp'}))
    return dict(value) if value['mode'] == 'static' else {'hostname': DEFAULT_CARRIER_HOSTNAME, **value}


def notify_hook(config):
    """The validated {'path', 'sha256'} of the notification hook, or None when disabled or absent."""
    value = validate_notify_hook(config.get('notify_hook', 'disabled'))
    return None if value == 'disabled' else value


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
