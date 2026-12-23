#!/usr/bin/env python3
"""Narrow root udev/identity/permissions bootstrap; no playback or application services.

  --inspect                     list the attached USB sound cards and what each one offers
  --serial SERIAL               check the UMC1820 with this serial (policy version 1)
  --profile/--vendor/... with --serial SERIAL or --usb-port PATH
                                check any described USB DAC (policy version 2)
  --policy PATH                 take the identity from an existing root-owned device policy

The identity is operator input, validated by garage_audio.host_config; --inspect only
prints, and nothing it finds is ever used as a fallback.
Without --apply nothing is changed. --apply is for the root-owned frozen-release cutover, not setup UI.
It must be run only after release gates and stopping old owners; never creates sound grants.
"""
import argparse
import hashlib
import json
import os
import pwd
from pathlib import Path
import re
import stat
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import hardware_profile
from garage_audio.audio_device import (CAPABILITIES, DEVICE_GID, DEVICE_UID, HOST_POLICY, MODEL, STEREO_OUTPUTS, SUB_OUTPUTS,
                                       identity, inventory, load_policy, routing_changed, usb_cards,
                                       validate_policy)
from garage_audio.host_config import (escape_udev_value, identity_binding, validate_device_identity,
                                      validate_serial)

RULE_TEMPLATE = '''# Garage Docker candidate; exact %(name)s playback/control only, never capture/default DAC.
SUBSYSTEM=="sound", KERNEL=="pcmC*D%(pcm)dp", %(match)s, OWNER:="%(uid)d", GROUP:="%(gid)d", MODE:="0600", TAG-="uaccess"
SUBSYSTEM=="sound", KERNEL=="controlC*", %(match)s, OWNER:="%(uid)d", GROUP:="%(gid)d", MODE:="0600", TAG-="uaccess"
'''


USB_PORT_WARNING = (
    'WARNING: --usb-port identifies the DAC by the USB port it is plugged into, not by the DAC itself. '
    'Moving it to another port or hub, or changing the hub, stops audio until this bootstrap is repeated, '
    'and another unit of the same model plugged into that port would be accepted. '
    'Use it only for a device without a usable serial, or for two devices that report the same one.')


def usb_match(expected):
    """udev match for one validated identity. All parent keys of a rule must match one device."""
    expected = validate_device_identity(expected)
    kind, value = identity_binding(expected)
    keys = [('ATTRS{idVendor}', expected['vendor']), ('ATTRS{idProduct}', expected['product']),
            ('ATTRS{serial}' if kind == 'serial' else 'KERNELS', value)]
    return ', '.join(f'{key}=="{escape_udev_value(item)}"' for key, item in keys)


def rule(expected, uid=DEVICE_UID, gid=DEVICE_GID):
    """udev rule text for a validated identity, whose values cannot break out of the quoted matches."""
    match = usb_match(expected)
    name = 'UMC' if expected['alsa_card'] == MODEL['alsa_card'] else expected['alsa_card']
    return RULE_TEMPLATE % {'name': name, 'match': match, 'pcm': expected['pcm'], 'uid': uid, 'gid': gid}


# udev only applies OWNER:= for a resolvable account: without a passwd entry for
# UID 1002 it logs "Failed to resolve user" and skips the rule at every boot. GID 1003
# (GROUP:=, the control sockets) gets a named group for the same reason.
SYSUSERS = Path('/etc/sysusers.d/garage-audio.conf')
SYSUSER = '''# Garage audio: resolvable owner/group for the UMC udev rule (container device worker UID/GID).
g garage-control 1003
u garage-dac 1002:1002 "Garage audio DAC worker" - /usr/sbin/nologin
'''


def reconciled_legacy_rules(text, expected):
    """Retire only the two known old native-owner rules; reject unknown host inputs."""
    prefix = 'SUBSYSTEM=="sound", KERNEL=="'
    suffix = '", ' + usb_match(expected) + ', OWNER="garage-dsp", GROUP="garage-dac", MODE="0600", TAG-="uaccess"'
    known = {prefix + kernel + suffix for kernel in ('pcmC*D*p', 'controlC*')}
    actual = {line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')}
    retired = '# Native UMC ownership superseded by 99-garage-audio-docker.rules.\n'
    if text == retired:
        return retired
    if actual != known:
        raise RuntimeError('unrecognized legacy DAC rules; reconcile explicitly before cutover')
    return retired


def exclusive(nodes):
    result = subprocess.run(['fuser', *map(str, nodes)], capture_output=True, timeout=3)
    if result.returncode != 1 or result.stdout.strip():
        raise RuntimeError('DAC/control owner exists or owner scan unavailable; no cutover')


OWNER_UNIT = 'garage-audio-network.service'


def owner_active(run=subprocess.run):
    """Whether the audio service runs, or cannot be proven to be stopped."""
    try:
        result = run(['systemctl', 'is-active', OWNER_UNIT], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return True
    return result.stdout.strip() not in ('inactive', 'failed')


def refuse_live_routing_change(path, policy):
    """An idle worker keeps the policy it loaded and holds no device node, so exclusive() cannot
    see it. Changing the wiring under it could play a graph for the old layout, e.g. bass into
    outputs that now drive tweeters."""
    if not os.path.lexists(path):
        return  # first install
    try:
        changed = routing_changed(load_policy(path), policy)
    except (OSError, ValueError):
        changed = True  # unusable: cannot prove that the wiring stays the same
    if changed and owner_active():
        raise RuntimeError('speaker routing change requires the audio service to be stopped first: '
                           'systemctl stop ' + OWNER_UNIT)


def durable(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path)+'.candidate', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'wb') as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.chmod(str(path)+'.candidate', mode)
    os.replace(str(path)+'.candidate', path)
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def output_list(text):
    try:
        return [int(item) for item in text.split(',')]
    except ValueError:
        raise argparse.ArgumentTypeError('comma-separated output numbers required, e.g. 1,2') from None


DESCRIPTION = ('profile', 'vendor', 'product', 'card_id', 'channels', 'format', 'rate', 'outputs', 'layout')


def expected_policy(args):
    """Validated policy from the options or from --policy; never from discovery."""
    described = [name for name in DESCRIPTION if getattr(args, name) is not None]
    if args.policy is not None:
        if described:
            raise ValueError('--policy cannot be combined with --' + described[0].replace('_', '-'))
        policy = load_policy(args.policy)
        if policy['version'] == 2:
            if args.sub_output:
                raise ValueError('--sub-output: a version 2 policy already lists its outputs')
            return policy
    if args.policy is not None or (args.serial is not None and not described):
        # The UMC1820 needs no description: the original version 1 policy.
        return validate_policy({'version': 1,
                                'identity': identity(args.serial if args.policy is None else policy['identity']['serial']),
                                'capabilities': CAPABILITIES, 'device_uid': DEVICE_UID, 'device_gid': DEVICE_GID,
                                'outputs': SUB_OUTPUTS if args.sub_output else STEREO_OUTPUTS})
    found = {'vendor': args.vendor, 'product': args.product, 'alsa_card': args.card_id}
    if args.usb_port is not None:
        found['binding'] = {'kind': 'usb-port', 'path': args.usb_port}
    else:
        found['serial'] = validate_serial(args.serial)
    profile = hardware_profile.match_profile(args.vendor, args.product, args.card_id, channels=args.channels,
                                             override=args.profile)
    outputs = args.outputs
    if args.sub_output:
        if args.layout is not None:
            raise ValueError('--sub-output and --layout exclude each other; list four outputs with --outputs')
        if outputs is not None:
            raise ValueError('--sub-output and --outputs exclude each other')
        if profile.sub_outputs is None:
            raise ValueError(f'--sub-output: profile {profile.id} has no subwoofer outputs; use --outputs')
        outputs = list(profile.sub_outputs)
    overrides = {'channels': args.channels, 'format': args.format, 'samplerate': args.rate}
    policy = profile.to_policy_dict(found, DEVICE_UID, DEVICE_GID, outputs,
                                    {key: item for key, item in overrides.items() if item is not None},
                                    layout=args.layout)
    return validate_policy({**policy, 'profile_id': profile.id})


def inspection():
    """What an operator needs to describe a device: every USB sound card, nothing opened."""
    result = []
    for card in usb_cards():
        altsets = [record for records in card['playback'].values() for record in records]
        channels = max((record['channels'] or 0 for record in altsets), default=0) or None
        matched = hardware_profile.match_profile(card['vendor'], card['product'], card['alsa_card'], channels=channels)
        try:
            validate_serial(card['serial'])
            usable = True
        except ValueError:
            usable = False
        result.append({**card, 'serial_usable': usable, 'profile': matched.id, 'profile_status': matched.status})
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--frozen-inventory')
    parser.add_argument('--candidate-sha256')
    parser.add_argument('--receipt')
    parser.add_argument('--sub-output', action='store_true',
                        help='admit the operator-wired powered sub on the profile\'s sub output (UMC1820: OUT5)')
    parser.add_argument('--profile', help='hardware profile id; default: matched from the options below')
    parser.add_argument('--vendor', help='USB vendor id, four lower-case hex digits')
    parser.add_argument('--product', help='USB product id, four lower-case hex digits')
    parser.add_argument('--card-id', help='ALSA card id, as in /proc/asound/cards')
    parser.add_argument('--channels', type=int, help='playback channel count of the alternate setting to use')
    parser.add_argument('--format', help='ALSA sample format of that alternate setting, e.g. S32_LE')
    parser.add_argument('--rate', type=int, help='device sample rate in Hz')
    parser.add_argument('--outputs', type=output_list,
                        help='2 to 4 outputs, numbered from 1: left,right[,sub], or four in the --layout order')
    parser.add_argument('--layout', choices=hardware_profile.POLICY_LAYOUTS[4],
                        help='required with four outputs; 2.2: main left,main right,sub 1,sub 2; '
                             'bi-amp: TWEETER left,TWEETER right,woofer left,woofer right')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--inspect', action='store_true', help='print the attached USB sound cards and exit')
    source.add_argument('--serial', help='USB serial of THIS interface (1-64 letters, digits or - _ . :)')
    source.add_argument('--usb-port', help='opt-in: identify the DAC by its USB port, e.g. 1-2.3 (see the warning)')
    source.add_argument('--policy', type=Path, help='read the identity from an existing root-owned device policy')
    args = parser.parse_args()
    if args.inspect:
        if args.apply or args.sub_output or any(getattr(args, name) is not None for name in DESCRIPTION):
            parser.error('--inspect takes no other options')
        print(json.dumps(inspection(), indent=2))
        return
    policy = expected_policy(args)
    expected, uid, gid = policy['identity'], policy['device_uid'], policy['device_gid']
    if identity_binding(expected)[0] == 'usb-port':
        print(USB_PORT_WARNING, file=sys.stderr)
    value = inventory(proc=Path('/proc/asound'), nodes=Path('/dev/snd'), policy=policy)
    if value['identity'] != expected or value['capabilities'] != policy['capabilities']:
        raise RuntimeError('exact device descriptors required')
    nodes = [Path('/dev/snd')/name for name in value['nodes']]
    result = {'inspect_only': not args.apply, 'identity': expected, 'capabilities': policy['capabilities'],
              'pcm_node': str(nodes[0]), 'control_node': str(nodes[1]),
              'device_verified': False, 'physical_verified': False}
    if not args.apply:
        print(json.dumps(result))
        return
    if os.geteuid() != 0 or not args.receipt or not args.frozen_inventory \
            or not re.fullmatch('[a-f0-9]{64}', args.candidate_sha256 or ''):
        raise RuntimeError('root-owned frozen candidate and private receipt required')
    frozen = Path(args.frozen_inventory)
    if hashlib.sha256(frozen.read_bytes()).hexdigest() != args.candidate_sha256:
        raise RuntimeError('frozen inventory digest mismatch')
    refuse_live_routing_change(HOST_POLICY, policy)  # before anything is written
    receipt = Path(args.receipt)
    receipt.mkdir(mode=0o700, parents=True, exist_ok=False)
    exclusive(nodes)
    paths = [Path('/etc/udev/rules.d/99-garage-audio-docker.rules'),
             HOST_POLICY,
             Path('/etc/udev/rules.d/99-garage-audio-dac.rules')]
    # Retain previous host bytes/metadata for exact quiet rollback; no accounts/state access.
    previous = {}
    for index, path in enumerate(paths):
        if path.exists():
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise RuntimeError('existing bootstrap input is not root-owned immutable regular file')
            backup = receipt/f'previous-{index}'
            backup.write_bytes(path.read_bytes())
            os.chmod(backup, 0o600)
            previous[str(path)] = {'backup': str(backup), 'mode': stat.S_IMODE(info.st_mode)}
        else:
            previous[str(path)] = None
    legacy = reconciled_legacy_rules(paths[2].read_text(), expected) if paths[2].exists() else None
    (receipt/'before.json').write_text(json.dumps({'inventory': value, 'previous': previous,
        'candidate_sha256': args.candidate_sha256}, indent=2))
    lockdir = Path('/var/lib/garage-audio/device-lock')
    lockdir.mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chown(lockdir, 0, 0)
    os.chmod(lockdir, 0o755)
    lock = lockdir/'owner.lock'
    if not lock.exists():
        fd = os.open(lock, os.O_RDONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(fd)
    if not stat.S_ISREG(lock.lstat().st_mode):
        raise RuntimeError('ownership lock must be regular, never a symlink')
    os.chown(lock, uid, gid)
    os.chmod(lock, 0o600)
    import fcntl
    lock_fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        exclusive(nodes)
        for node in nodes:
            os.chown(node, uid, gid)
            os.chmod(node, 0o600)
        try:
            exclusive(nodes)  # eliminate an old-UID open racing the initial admission scan
            after = inventory(proc=Path('/proc/asound'), nodes=Path('/dev/snd'), policy=policy)
            if after['connection'] != value['connection'] or any(
                    after['nodes'][name]['inode'] != meta['inode'] for name, meta in value['nodes'].items()):
                raise RuntimeError('USB/node generation changed during bootstrap')
            refuse_live_routing_change(HOST_POLICY, policy)  # the service may have started meanwhile
            durable(SYSUSERS, SYSUSER.encode(), 0o644)
            subprocess.run(['systemd-sysusers', str(SYSUSERS)], check=True, timeout=10)
            if pwd.getpwuid(1002).pw_gid != 1002:
                raise RuntimeError('UID 1002 must resolve for the udev OWNER rule')
            durable(paths[0], rule(expected, uid, gid).encode(), 0o644)
            refuse_live_routing_change(HOST_POLICY, policy)  # again: the steps above can take seconds
            durable(paths[1], json.dumps(policy).encode(), 0o444)
            if legacy is not None:
                durable(paths[2], legacy.encode(), 0o644)
            subprocess.run(['udevadm', 'control', '--reload-rules'], check=True, timeout=3)
        except BaseException:
            for name, meta in value['nodes'].items():
                node = Path('/dev/snd')/name
                if node.lstat().st_ino == meta['inode']:
                    os.chown(node, meta['uid'], meta['gid'])
                    os.chmod(node, meta['mode'])
            (receipt/'failure.json').write_text(json.dumps({'restore_nodes_attempted': True,
                'host_files_may_require_exact_quiet_rollback': True}))
            raise
    finally:
        os.close(lock_fd)
    result.update(inspect_only=False, device_verified=True,
                  candidate_sha256=args.candidate_sha256, receipt=str(receipt))
    (receipt/'result.json').write_text(json.dumps(result))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
