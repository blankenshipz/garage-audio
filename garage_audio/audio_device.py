"""UMC identity/descriptor/node admission without opening any sound device.

The hardware MODEL is pinned here. The per-install USB serial is NOT: it comes from the
root-owned device policy (/etc/garage-audio/docker-device.json on the host, mounted at
/device-policy.json in the worker) and is shape-validated by host_config.validate_serial.
"""
import fcntl
import json
import os
from pathlib import Path
import stat
from .host_config import strict_json, validate_serial

# Model pin: every key of the USB/ALSA identity except the per-install serial.
MODEL = {'vendor': '1397', 'product': '0514', 'alsa_card': 'UMC1820', 'pcm': 0}
CAPABILITIES = {'channels': 12, 'format': 'S24_3LE', 'samplerate': 48000}
STEREO_OUTPUTS = [3, 4]
# Operator-wired powered sub on OUT5, fed from the declarative 2.1 graph.
SUB_OUTPUTS = [3, 4, 5]
# Route shape of the 2.2 and bi-amp graphs. validate_policy does not admit it (the list does not
# say which sockets drive tweeters), so no installed policy can reach it yet.
QUAD_OUTPUTS = [3, 4, 5, 6]
HOST_POLICY = Path('/etc/garage-audio/docker-device.json')
POLICY_KEYS = ('version', 'identity', 'capabilities', 'device_uid', 'device_gid', 'outputs')


def identity(serial):
    """Exact expected identity for one validated per-install serial (stable key order)."""
    return {'vendor': MODEL['vendor'], 'product': MODEL['product'], 'serial': validate_serial(serial),
            'alsa_card': MODEL['alsa_card'], 'pcm': MODEL['pcm']}


def _canonical(value):
    # Type-exact comparison: 1002.0, true/1 and "3" never equal the reviewed integers.
    return json.dumps(value, sort_keys=True, allow_nan=False)


def validate_policy(value):
    """Pure policy check (no filesystem). Everything except identity.serial must equal the
    reviewed model exactly; the serial must pass validate_serial."""
    if not isinstance(value, dict) or set(value) != set(POLICY_KEYS):
        raise ValueError('exact reviewed UMC policy required: keys ' + ', '.join(POLICY_KEYS))
    found = value['identity']
    if not isinstance(found, dict) or set(found) != {'vendor', 'product', 'serial', 'alsa_card', 'pcm'}:
        raise ValueError('exact reviewed UMC policy required: identity keys')
    expected = identity(found['serial'])
    base = {'version': 1, 'identity': expected, 'capabilities': CAPABILITIES,
            'device_uid': 1002, 'device_gid': 1003}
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


def inventory(sound=Path('/sys/class/sound'), proc=Path('/host-asound'), nodes=Path('/host-snd')):
    cards = [p for p in sound.glob('card[0-9]*') if (p/'id').is_file()
             and (p/'id').read_text().strip() == 'UMC1820']
    if len(cards) != 1:
        raise ValueError('UMC card missing or ambiguous; no fallback')
    card = cards[0]
    device = (card/'device').resolve(strict=True)
    matches = [p for p in [device, *device.parents][:8]
               if all((p/k).is_file() for k in ('idVendor', 'idProduct', 'serial', 'devnum', 'busnum'))]
    if not matches:
        raise ValueError('USB ancestry required')
    # The root hub also has these descriptors. Bind the nearest USB device,
    # never search past a mismatched device for a convenient ancestor identity.
    usb = matches[0]
    usb_info = usb.stat()
    stream = (proc/card.name/'stream0').read_text()
    import re
    sections = stream.split('Playback:')
    if len(sections) != 2 or 'Capture:' not in sections[1]:
        raise ValueError('unrecognized USB descriptor')
    playback = sections[1].split('Capture:', 1)[0]
    channels = re.findall(r'^\s*Channels: (\d+)\s*$', playback, re.M)
    formats = re.findall(r'^\s*Format: (\S+)\s*$', playback, re.M)
    rates = re.findall(r'^\s*Rates: ([^\n]+)$', playback, re.M)
    if len(channels) != 1 or len(formats) != 1 or len(rates) != 1:
        raise ValueError('ambiguous USB alternate setting')
    number = int(card.name[4:])
    names = [f'pcmC{number}D0p', f'controlC{number}']
    node_values = {}
    for name in names:
        info = (nodes/name).lstat()
        if not stat.S_ISCHR(info.st_mode):
            raise ValueError('exact character node required')
        node_values[name] = {'dev': info.st_dev, 'inode': info.st_ino, 'rdev': info.st_rdev,
            'uid': info.st_uid, 'gid': info.st_gid, 'mode': stat.S_IMODE(info.st_mode)}
    return {'identity': {'vendor': (usb/'idVendor').read_text().strip().lower(),
                         'product': (usb/'idProduct').read_text().strip().lower(),
                         'serial': (usb/'serial').read_text().strip(),
                         'alsa_card': MODEL['alsa_card'], 'pcm': MODEL['pcm']},
            'capabilities': {'channels': int(channels[0]), 'format': formats[0],
                             'samplerate': 48000 if '48000' in rates[0].split(', ') else None},
            'connection': {'path': str(usb), 'inode': usb_info.st_ino, 'dev': usb_info.st_dev,
                           'busnum': (usb/'busnum').read_text().strip(),
                           'devnum': (usb/'devnum').read_text().strip()},
            'card': number, 'nodes': node_values}


def validate_inventory(value, expected, container_nodes=Path('/dev/snd')):
    """expected: the identity from the loaded root-owned policy (never discovered)."""
    if _canonical(expected) != _canonical(identity(expected.get('serial') if isinstance(expected, dict) else None)):
        raise ValueError('validated policy identity required; no discovery fallback')
    if value['identity'] != expected or value['capabilities'] != CAPABILITIES:
        raise ValueError('USB identity/capabilities changed; no remap or fallback')
    for name, node in value['nodes'].items():
        if node['uid'] != 1002 or node['gid'] != 1003 or node['mode'] != 0o600:
            raise PermissionError('exclusive numeric UID1002/GID1003 mode0600 required')
        try:
            mapped = (container_nodes/name).lstat()
        except FileNotFoundError:
            raise PermissionError('verified UMC node missing from container; recreate identity-bound mapping') from None
        if not stat.S_ISCHR(mapped.st_mode) or mapped.st_rdev != node['rdev'] \
                or mapped.st_uid != 1002 or mapped.st_gid != 1003 or stat.S_IMODE(mapped.st_mode) != 0o600:
            raise PermissionError('exact mapped node identity/permissions required')
    return value


def device_environment(policy=HOST_POLICY):
    """Root boot preflight: derive numeric paths from USB identity, never saved card index.

    The expected identity comes from the same root-owned policy file the worker mounts.
    Metadata only. Does not change permissions, acquire ownership, or open a PCM.
    Existing running leases still revoke on connection changes; no automatic resume.
    """
    expected = load_policy(policy)['identity']
    value = inventory(proc=Path('/proc/asound'), nodes=Path('/dev/snd'))
    validate_inventory(value, expected, container_nodes=Path('/dev/snd'))
    return {'GARAGE_AUDIO_PCM_NODE': f'/dev/snd/pcmC{value["card"]}D0p',
            'GARAGE_AUDIO_CONTROL_NODE': f'/dev/snd/controlC{value["card"]}'}


class DeviceLease:
    def __init__(self, policy='/device-policy.json', lock='/device-lock/owner.lock'):
        self.policy = Path(policy)
        self.identity = load_policy(self.policy)['identity']
        self.binding = validate_inventory(inventory(), self.identity)
        self.fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        info = os.fstat(self.fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 1002 or stat.S_IMODE(info.st_mode) != 0o600:
            self.close()
            raise PermissionError('private device ownership lock required')
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.verify()
        except BaseException:
            self.close()
            raise

    def verify(self):
        if load_policy(self.policy)['identity'] != self.identity:
            raise ValueError('device policy identity changed; revoke current generation')
        if validate_inventory(inventory(), self.identity) != self.binding:
            raise ValueError('USB connection or node identity changed; revoke current generation')
        return f"hw:CARD=UMC1820,DEV=0"

    def close(self):
        if getattr(self, 'fd', None) is not None:
            os.close(self.fd)
            self.fd = None


LIMITER = 'protect_limiter'
LIMITER_DB = (-12.0, -0.1)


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


def hardware_graph(graph, alsa, outputs=STEREO_OUTPUTS):
    if alsa != 'hw:CARD=UMC1820,DEV=0':
        raise ValueError('no default DAC or alternate target')
    # Declarative state is not commissioning authority. The route must match the
    # immutable root-owned policy's outputs exactly (callers pass them from it).
    if outputs not in (STEREO_OUTPUTS, SUB_OUTPUTS, QUAD_OUTPUTS):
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
    graph['title'] = 'Garage identity-bound UMC declarative ' + label
    graph['devices']['playback'] = {'type': 'Alsa', 'channels': 12, 'device': alsa, 'format': 'S24_3_LE'}
    graph['devices'].update(enable_rate_adjust=True, capture_samplerate=48000,
        resampler={'type': 'AsyncSinc', 'profile': 'Balanced'}, target_level=2048,
        adjust_period=1, volume_limit=0, volume_ramp_time=400)
    return graph
