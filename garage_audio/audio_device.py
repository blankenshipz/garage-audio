"""Playback device identity/descriptor/node admission without opening any sound device.

What is admitted comes from the root-owned device policy
(/etc/garage-audio/docker-device.json on the host, mounted at /device-policy.json in the
worker), never from discovery. Two versions exist:

* version 1: the UMC1820 model pinned below; only the per-install USB serial varies.
* version 2: the policy itself declares the USB/ALSA identity, PCM parameters and outputs
  (hardware_profile.validate_policy_v2), so any ordinary USB DAC can be described.
"""
import fcntl
import json
import os
from pathlib import Path
import re
import stat
from .hardware_profile import alsa_to_camilla_format, policy_layout, validate_policy_v2
from .host_config import identity_binding, strict_json, validate_device_identity, validate_serial

# Version 1 model pin: every key of the USB/ALSA identity except the per-install serial.
MODEL = {'vendor': '1397', 'product': '0514', 'alsa_card': 'UMC1820', 'pcm': 0}
CAPABILITIES = {'channels': 12, 'format': 'S24_3LE', 'samplerate': 48000}
STEREO_OUTPUTS = [3, 4]
# Operator-wired powered sub on OUT5, fed from the declarative 2.1 graph.
SUB_OUTPUTS = [3, 4, 5]
# Route shape of the 2.2 and bi-amp graphs when no policy is given (tests and offline compiles).
# An installed policy with four outputs is version 2 and declares its layout, because the bare
# list does not say which sockets drive tweeters.
QUAD_OUTPUTS = [3, 4, 5, 6]
DEVICE_UID, DEVICE_GID = 1002, 1003
HOST_POLICY = Path('/etc/garage-audio/docker-device.json')
POLICY_KEYS = ('version', 'identity', 'capabilities', 'device_uid', 'device_gid', 'outputs')
PIPELINE_RATE = 48000  # capture side of the graph; another device rate is resampled to


class DeviceUnavailable(RuntimeError):
    """The configured device is not attached or is powered off.

    Raised for absence only. A device that is present but has the wrong identity,
    descriptor, node or permissions is a ValueError or PermissionError, never this."""


def identity(serial):
    """Exact expected version 1 identity for one validated per-install serial (stable key order)."""
    return {'vendor': MODEL['vendor'], 'product': MODEL['product'], 'serial': validate_serial(serial),
            'alsa_card': MODEL['alsa_card'], 'pcm': MODEL['pcm']}


def _canonical(value):
    # Type-exact comparison: 1002.0, true/1 and "3" never equal the reviewed integers.
    return json.dumps(value, sort_keys=True, allow_nan=False)


def validate_policy(value):
    """Pure policy check (no filesystem). Version 1: everything except identity.serial must
    equal the reviewed model exactly. Version 2: hardware_profile.validate_policy_v2."""
    if isinstance(value, dict) and type(value.get('version')) is int and value['version'] == 2:
        return validate_policy_v2(value)
    if not isinstance(value, dict) or set(value) != set(POLICY_KEYS):
        raise ValueError('exact reviewed UMC policy required: keys ' + ', '.join(POLICY_KEYS))
    found = value['identity']
    if not isinstance(found, dict) or set(found) != {'vendor', 'product', 'serial', 'alsa_card', 'pcm'}:
        raise ValueError('exact reviewed UMC policy required: identity keys')
    expected = identity(found['serial'])
    base = {'version': 1, 'identity': expected, 'capabilities': CAPABILITIES,
            'device_uid': DEVICE_UID, 'device_gid': DEVICE_GID}
    if _canonical(value) not in (_canonical({**base, 'outputs': STEREO_OUTPUTS}),
                                 _canonical({**base, 'outputs': SUB_OUTPUTS})):
        raise ValueError('exact reviewed UMC policy required')
    return value


def load_policy(path):
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_size > 4096:
        raise PermissionError('immutable root-owned device policy required')
    return validate_policy(strict_json(path.read_text()))


def routing(policy):
    """What a compiled graph depends on: which sockets exist and what is wired to them."""
    return policy['outputs'], policy_layout(policy), policy['capabilities']


def routing_changed(previous, policy):
    """Whether two validated policies differ in wiring or device."""
    return routing(previous) != routing(policy) or previous['identity'] != policy['identity']


def _replaced(path):
    """Whether a bind-mounted file was replaced on the host. Replacing by rename leaves the mount
    on the old inode, so its content never changes here; the inode has no name left instead.
    (A second hard link would hide that. The bootstrap's own refusal is the primary control.)"""
    try:
        return os.stat(path).st_nlink == 0
    except FileNotFoundError:
        return False  # callers load the policy first, which already refuses a missing file


def policy_stale(path, loaded, load=None):
    """Whether the policy file is no longer the policy a worker loaded. Unreadable counts as stale.
    ``load`` is the loader the worker read it with (default: load_policy)."""
    try:
        return routing_changed((load or load_policy)(path), loaded) or _replaced(path)
    except (OSError, ValueError):  # PermissionError is an OSError
        return True


# Every helper below takes a validated policy; None means the version 1 model.
def capabilities(policy=None):
    return dict(CAPABILITIES if policy is None else policy['capabilities'])


def alsa_device(policy=None):
    """Exact hw: name of the policy's device; there is no default or plug device."""
    device = MODEL if policy is None else policy['identity']
    return f"hw:CARD={device['alsa_card']},DEV={device['pcm']}"


def _owner(policy):
    return (DEVICE_UID, DEVICE_GID) if policy is None else (policy['device_uid'], policy['device_gid'])


def _read(path):
    try:
        return path.read_text(errors='replace').strip()
    except OSError:
        return None


def _card(path):
    """USB facts of one ALSA card; 'usb' is None for a card that is not a USB device."""
    facts = {'path': path, 'id': _read(path/'id'), 'usb': None}
    try:
        device = (path/'device').resolve(strict=True)
    except OSError:
        return facts
    # The root hub also has these descriptors. Bind the nearest USB device, never search past
    # one without a serial (or a mismatched one) for a convenient ancestor identity.
    usb = next((p for p in [device, *device.parents][:8]
                if all((p/k).is_file() for k in ('idVendor', 'idProduct', 'devnum', 'busnum'))), None)
    if usb is not None:
        facts.update(usb=usb, vendor=(_read(usb/'idVendor') or '').lower(),
                     product=(_read(usb/'idProduct') or '').lower(), serial=_read(usb/'serial') or None)
    return facts


def _cards(sound):
    return [_card(path) for path in sorted(sound.glob('card[0-9]*'))]


def _bound(card, expected):
    """Whether a card is the USB device an identity names, whatever its ALSA card id."""
    if card['usb'] is None or (card['vendor'], card['product']) != (expected['vendor'], expected['product']):
        return False
    kind, value = identity_binding(expected)
    return value == (card['serial'] if kind == 'serial' else card['usb'].name)


def _select(cards, expected):
    """The one card a policy identity names, else a specific refusal."""
    bound = [card for card in cards if _bound(card, expected)]
    named = [card for card in cards if card['id'] == expected['alsa_card']]
    kind = identity_binding(expected)[0]
    twins = [card for card in named if card['usb'] is not None
             and (card['vendor'], card['product']) == (expected['vendor'], expected['product'])]
    if len(bound) > 1 or (not bound and len(twins) > 1):
        raise ValueError('ambiguous audio device: several attached USB devices match the configured identity; '
                         'bind one by a unique serial or by USB port')
    if bound:
        if bound[0] not in named:
            raise ValueError('configured USB device has a different ALSA card id than the policy; no remap or fallback')
        return bound[0]
    if not named:
        raise DeviceUnavailable('configured audio device not present')
    if named[0]['usb'] is None:
        raise ValueError('USB ancestry required')
    if twins and kind == 'serial' and twins[0]['serial'] is None:
        raise ValueError('configured USB device reports no serial; a usb-port binding is required')
    if twins and kind == 'usb-port':
        raise ValueError('configured USB device is attached to a different USB port; no remap or fallback')
    raise ValueError('USB identity/capabilities changed; no remap or fallback')


def playback_altsets(stream):
    """Playback alternate settings of a /proc/asound/cardN/streamM file, in file order.

    Each is {'interface', 'altset', 'channels', 'formats', 'rates'}; a continuous range is
    'rates': [] plus 'rate_range': [low, high]. Playback-only devices have no Capture section."""
    records, section, interface, current = [], None, None, None
    for line in stream.splitlines():
        if line.rstrip() in ('Playback:', 'Capture:'):
            if section == line.rstrip():
                raise ValueError('unrecognized USB descriptor')
            section, interface, current = line.rstrip(), None, None
            continue
        if section != 'Playback:':
            continue
        key, _, value = line.strip().partition(':')
        value = value.strip()
        header = re.fullmatch(r'(Interface|Altset) ([0-9]+)', line.strip())
        if header and header.group(1) == 'Interface':
            interface, current = int(header.group(2)), None
        elif header:
            current = {'interface': interface, 'altset': int(header.group(2)),
                       'channels': None, 'formats': [], 'rates': []}
            records.append(current)
        elif current is None:
            continue
        elif key == 'Format':
            current['formats'] = value.split()
        elif key == 'Channels' and re.fullmatch('[0-9]+', value):
            current['channels'] = int(value)
        elif key == 'Rates':
            span = re.fullmatch(r'([0-9]+) - ([0-9]+) \(continuous\)', value)
            if span:
                current['rate_range'] = [int(span.group(1)), int(span.group(2))]
            else:
                current['rates'] = [int(rate) for rate in value.split(', ') if re.fullmatch('[0-9]+', rate)]
    if not records:
        raise ValueError('unrecognized USB descriptor')
    return records


def _offers(record, wanted):
    low, high = record.get('rate_range', (1, 0))
    return (record['channels'] == wanted['channels'] and wanted['format'] in record['formats']
            and (wanted['samplerate'] in record['rates'] or low <= wanted['samplerate'] <= high))


def describe_altset(record):
    rates = ('{}-{}'.format(*record['rate_range']) if 'rate_range' in record
             else '/'.join(map(str, record['rates'])))
    return (f"interface {record['interface']} altset {record['altset']}: {record['channels']} ch "
            f"{'/'.join(record['formats'])} {rates} Hz")


def select_altset(records, wanted):
    """The first alternate setting that offers exactly the wanted PCM parameters. The kernel
    picks among equivalent ones itself; nothing here is negotiated or downmixed."""
    for record in records:
        if _offers(record, wanted):
            return record
    raise ValueError(f"no playback alternate setting offers {wanted['channels']} ch {wanted['format']} "
                     f"{wanted['samplerate']} Hz; available: " + '; '.join(map(describe_altset, records[:16])))


def usb_cards(sound=Path('/sys/class/sound'), proc=Path('/proc/asound')):
    """Read-only listing of attached USB sound cards for an operator. Never used for admission."""
    result = []
    for card in _cards(sound):
        if card['usb'] is None:
            continue
        playback = {}
        for path in sorted((proc/card['path'].name).glob('stream[0-9]*')):
            try:
                playback[int(path.name[6:])] = playback_altsets(path.read_text())
            except (OSError, ValueError):
                continue  # e.g. a capture-only stream
        result.append({'card': int(card['path'].name[4:]), 'alsa_card': card['id'], 'vendor': card['vendor'],
                       'product': card['product'], 'serial': card['serial'], 'usb_port': card['usb'].name,
                       'playback': playback})
    return result


def inventory(sound=Path('/sys/class/sound'), proc=Path('/host-asound'), nodes=Path('/host-snd'), policy=None):
    """Metadata of the policy's device as it is attached now.

    Without a policy: the single card with the version 1 card id, identity as found."""
    cards = _cards(sound)
    if policy is None:
        named = [card for card in cards if card['id'] == MODEL['alsa_card']]
        if len(named) > 1:
            raise ValueError('ambiguous audio device: several cards have the configured id; no fallback')
        if not named:
            raise DeviceUnavailable('configured audio device not present')
        card, pcm = named[0], MODEL['pcm']
        if card['usb'] is None or card['serial'] is None:
            raise ValueError('USB ancestry required')
        found = {'vendor': card['vendor'], 'product': card['product'], 'serial': card['serial'],
                 'alsa_card': card['id'], 'pcm': pcm}
    else:
        card = _select(cards, policy['identity'])
        found, pcm = dict(policy['identity']), policy['identity']['pcm']  # equal to the facts by _select
    usb, wanted = card['usb'], capabilities(policy)
    number = int(card['path'].name[4:])
    names = [f'pcmC{number}D{pcm}p', f'controlC{number}']
    try:
        usb_info = usb.stat()
        connection = {'path': str(usb), 'inode': usb_info.st_ino, 'dev': usb_info.st_dev,
                      'busnum': (usb/'busnum').read_text().strip(), 'devnum': (usb/'devnum').read_text().strip()}
        stream = (proc/card['path'].name/f'stream{pcm}').read_text()
        infos = {name: (nodes/name).lstat() for name in names}
        gone = False
    except FileNotFoundError:
        gone = _read(card['path']/'id') is None
        if not gone:
            raise
    if gone:  # unplugged while it was being read; raised here so no OSError is chained to it
        raise DeviceUnavailable('configured audio device not present')
    select_altset(playback_altsets(stream), wanted)
    node_values = {}
    for name, info in infos.items():
        if not stat.S_ISCHR(info.st_mode):
            raise ValueError('exact character node required')
        node_values[name] = {'dev': info.st_dev, 'inode': info.st_ino, 'rdev': info.st_rdev,
            'uid': info.st_uid, 'gid': info.st_gid, 'mode': stat.S_IMODE(info.st_mode)}
    return {'identity': found, 'capabilities': wanted, 'connection': connection,
            'card': number, 'nodes': node_values}


def validate_inventory(value, expected, container_nodes=Path('/dev/snd'), policy=None):
    """expected: the identity from the loaded root-owned policy (never discovered).
    Without a policy, only a version 1 identity is accepted."""
    if policy is None:
        required = identity(expected.get('serial') if isinstance(expected, dict) else None)
    else:
        required = validate_device_identity(policy['identity'])
    if _canonical(expected) != _canonical(required):
        raise ValueError('validated policy identity required; no discovery fallback')
    if _canonical(value['identity']) != _canonical(expected) or value['capabilities'] != capabilities(policy):
        raise ValueError('USB identity/capabilities changed; no remap or fallback')
    uid, gid = _owner(policy)
    for name, node in value['nodes'].items():
        if node['uid'] != uid or node['gid'] != gid or node['mode'] != 0o600:
            raise PermissionError(f'exclusive numeric UID{uid}/GID{gid} mode0600 required')
        try:
            mapped = (container_nodes/name).lstat()
        except FileNotFoundError:
            raise PermissionError('verified device node missing from container; recreate identity-bound mapping') from None
        if not stat.S_ISCHR(mapped.st_mode) or mapped.st_rdev != node['rdev'] \
                or mapped.st_uid != uid or mapped.st_gid != gid or stat.S_IMODE(mapped.st_mode) != 0o600:
            raise PermissionError('exact mapped node identity/permissions required')
    return value


def device_environment(policy=HOST_POLICY):
    """Root boot preflight: derive numeric paths from USB identity, never saved card index.

    The expected identity comes from the same root-owned policy file the worker mounts.
    Metadata only. Does not change permissions, acquire ownership, or open a PCM.
    Existing running leases still revoke on connection changes; no automatic resume.
    """
    loaded = load_policy(policy)
    value = inventory(proc=Path('/proc/asound'), nodes=Path('/dev/snd'), policy=loaded)
    validate_inventory(value, loaded['identity'], container_nodes=Path('/dev/snd'), policy=loaded)
    return {'GARAGE_AUDIO_PCM_NODE': f'/dev/snd/pcmC{value["card"]}D{loaded["identity"]["pcm"]}p',
            'GARAGE_AUDIO_CONTROL_NODE': f'/dev/snd/controlC{value["card"]}'}


class DeviceLease:
    def __init__(self, policy='/device-policy.json', lock='/device-lock/owner.lock'):
        self.policy = Path(policy)
        loaded = load_policy(self.policy)
        self.identity = loaded['identity']
        self.routing = routing(loaded)
        self.binding = self._inspect(loaded)
        self.fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        info = os.fstat(self.fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != _owner(loaded)[0] or stat.S_IMODE(info.st_mode) != 0o600:
            self.close()
            raise PermissionError('private device ownership lock required')
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.verify()
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _inspect(loaded):
        return validate_inventory(inventory(policy=loaded), loaded['identity'], Path('/dev/snd'), loaded)

    def verify(self):
        loaded = load_policy(self.policy)
        if loaded['identity'] != self.identity:
            raise ValueError('device policy identity changed; revoke current generation')
        if self._inspect(loaded) != self.binding:
            raise ValueError('USB connection or node identity changed; revoke current generation')
        if routing(loaded) != self.routing or _replaced(self.policy):
            raise ValueError('device policy routing changed; revoke current generation')
        return alsa_device(loaded)

    def close(self):
        if getattr(self, 'fd', None) is not None:
            os.close(self.fd)
            self.fd = None


LIMITER = 'protect_limiter'
LIMITER_DB = (-12.0, -0.1)
# Lowest tweeter high-pass any bi-amp graph may carry; audio_config.TWEETER_HIGHPASS_MIN_HZ is equal.
TWEETER_FLOOR_HZ = 800


def with_limiter(graph, limiter_db=-1.0, soft_clip=False):
    """Append the speaker-protection limiter as the final step on every routed output.

    CamillaDSP's Limiter is a memoryless clamp at clip_limit dBFS (it distorts on overs;
    it is not a look-ahead limiter). It has no "off": the level must be inside LIMITER_DB.
    """
    if type(limiter_db) not in (int, float) or not LIMITER_DB[0] <= limiter_db <= LIMITER_DB[1] \
            or type(soft_clip) is not bool:
        raise ValueError('limiter level from -12 to -0.1 dBFS required; it cannot be disabled')
    graph['filters'][LIMITER] = {'type': 'Limiter', 'parameters': {
        'clip_limit': float(limiter_db), 'soft_clip': soft_clip}}
    graph['pipeline'].append({'type': 'Filter', 'names': [LIMITER],
                              'channels': [row['dest'] for row in graph['mixers']['route']['mapping']]})
    return graph


def _protected(graph, destinations):
    """True only when the limiter is the final, unbypassed pipeline step on every routed output."""
    limiter = graph['filters'].get(LIMITER)
    if not isinstance(limiter, dict) or limiter.get('type') != 'Limiter':
        return False
    parameters = limiter.get('parameters')
    if not isinstance(parameters, dict) or set(parameters) != {'clip_limit', 'soft_clip'} \
            or type(parameters['soft_clip']) is not bool:
        return False
    level = parameters['clip_limit']
    if type(level) not in (int, float) or not LIMITER_DB[0] <= level <= LIMITER_DB[1]:
        return False
    pipeline = graph['pipeline']
    if any(isinstance(step, dict) and step.get('bypassed') for step in pipeline):
        return False
    last = pipeline[-1] if pipeline else None
    # Nothing (filter, mixer or processor) may follow the limiter, so nothing can add
    # level behind it. Exactly one reference keeps "which filter is last" unambiguous.
    return (isinstance(last, dict) and set(last) == {'type', 'names', 'channels'}
            and last['type'] == 'Filter' and last['names'] == [LIMITER]
            and isinstance(last['channels'], list) and sorted(last['channels']) == sorted(destinations)
            and sum(step.get('names', []).count(LIMITER) for step in pipeline if isinstance(step, dict)) == 1)


def _tweeters_protected(graph, tweeters):
    """True only when a high-pass at or above TWEETER_FLOOR_HZ is the first thing after the route
    mixer on every tweeter output, and no later mixer can bring another signal in behind it."""
    pipeline = graph['pipeline']
    mixers = [index for index, step in enumerate(pipeline) if step.get('type') == 'Mixer']
    if len(mixers) != 1 or pipeline[mixers[0]].get('name') != 'route':
        return False

    def is_highpass(name):
        item = graph['filters'].get(name)
        parameters = item.get('parameters') if isinstance(item, dict) and item.get('type') == 'Biquad' else None
        return (isinstance(parameters, dict) and parameters.get('type') == 'Highpass'
                and type(parameters.get('freq')) in (int, float) and parameters['freq'] >= TWEETER_FLOOR_HZ)

    for tweeter in tweeters:
        # CamillaDSP applies a step without channels to all of them.
        first = next((step for step in pipeline[mixers[0] + 1:] if step.get('type') == 'Filter'
                      and (step.get('channels') is None or tweeter in step['channels'])), None)
        if first is None or not first.get('names') or not all(map(is_highpass, first['names'])):
            return False
    return True


def hardware_graph(graph, alsa, outputs=STEREO_OUTPUTS, policy=None):
    """Bind a compiled graph to the policy's device (None: the version 1 model)."""
    if alsa != alsa_device(policy):
        raise ValueError('no default DAC or alternate target')
    # Declarative state is not commissioning authority. The route must match the
    # immutable root-owned policy's outputs exactly (callers pass them from it).
    reviewed = (STEREO_OUTPUTS, SUB_OUTPUTS, QUAD_OUTPUTS) if policy is None else (policy['outputs'],)
    if outputs not in reviewed:
        raise PermissionError('outputs are not a reviewed policy layout')
    label = 'OUT' + '/'.join(map(str, outputs))
    mapping = graph['mixers']['route']['mapping']
    if [row['dest'] for row in mapping] != [o - 1 for o in outputs]:
        raise PermissionError(f'output map differs from reviewed {label} policy; sub wiring authority required')
    gain = graph['filters']['headroom']['parameters']['gain']
    if type(gain) not in (int, float) or not -60 <= gain <= -6:
        raise ValueError('hardware headroom must remain at least 6dB')
    if not _protected(graph, [o - 1 for o in outputs]):
        raise PermissionError('speaker protection missing')
    # Second line behind audio_config.compile_graph: root declared that the first two outputs
    # drive tweeters, so whatever built this graph must have protected them.
    if policy is not None and policy.get('layout') == 'bi-amp' \
            and not _tweeters_protected(graph, [o - 1 for o in outputs[:2]]):
        raise PermissionError('tweeter protection missing')
    device, wanted = MODEL if policy is None else policy['identity'], capabilities(policy)
    name = 'UMC' if device['alsa_card'] == MODEL['alsa_card'] else device['alsa_card']
    graph['title'] = f'Garage identity-bound {name} declarative ' + label
    graph['mixers']['route']['channels']['out'] = wanted['channels']
    graph['devices']['playback'] = {'type': 'Alsa', 'channels': wanted['channels'], 'device': alsa,
                                    'format': alsa_to_camilla_format(wanted['format'])}
    # Everything upstream runs at PIPELINE_RATE; a device at another rate is reached through
    # the resampler that already absorbs clock drift. Buffers scale to keep their duration.
    graph['devices']['samplerate'] = wanted['samplerate']
    scale = 1 if wanted['samplerate'] <= 48000 else 2 if wanted['samplerate'] <= 96000 else 4
    graph['devices']['chunksize'] *= scale
    graph['devices'].update(enable_rate_adjust=True, capture_samplerate=PIPELINE_RATE,
        resampler={'type': 'AsyncSinc', 'profile': 'Balanced'}, target_level=2048 * scale,
        adjust_period=1, volume_limit=0, volume_ramp_time=400)
    return graph
