#!/usr/bin/env python3
"""Narrow root udev/identity/permissions bootstrap; no playback or application services.

The per-install USB serial is operator input: pass --serial SERIAL, or --policy PATH to
read it from an existing root-owned device policy. It is validated by
garage_audio.host_config.validate_serial; there is no discovery fallback.
Default inspect-only. --apply is for the root-owned frozen-release cutover, not setup UI.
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
from garage_audio.audio_device import inventory, identity, load_policy, CAPABILITIES, STEREO_OUTPUTS, SUB_OUTPUTS

RULE_TEMPLATE = '''# Garage Docker candidate; exact UMC playback/control only, never capture/default DAC.
SUBSYSTEM=="sound", KERNEL=="pcmC*D0p", ATTRS{idVendor}=="%(vendor)s", ATTRS{idProduct}=="%(product)s", ATTRS{serial}=="%(serial)s", OWNER:="1002", GROUP:="1003", MODE:="0600", TAG-="uaccess"
SUBSYSTEM=="sound", KERNEL=="controlC*", ATTRS{idVendor}=="%(vendor)s", ATTRS{idProduct}=="%(product)s", ATTRS{serial}=="%(serial)s", OWNER:="1002", GROUP:="1003", MODE:="0600", TAG-="uaccess"
'''


def rule(expected):
    """udev rule text; expected comes from audio_device.identity(), so the serial is
    alphanumeric and cannot break out of the quoted ATTRS{serial}=="..." match."""
    return RULE_TEMPLATE % identity(expected['serial'])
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
    suffix = '", ATTRS{idVendor}=="%(vendor)s", ATTRS{idProduct}=="%(product)s", ATTRS{serial}=="%(serial)s", OWNER="garage-dsp", GROUP="garage-dac", MODE="0600", TAG-="uaccess"' % identity(expected['serial'])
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


def expected_identity(args):
    """Validated identity from --serial or from --policy; never from discovery."""
    if args.policy is not None:
        return load_policy(args.policy)['identity']
    return identity(args.serial)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--frozen-inventory')
    parser.add_argument('--candidate-sha256')
    parser.add_argument('--receipt')
    parser.add_argument('--sub-output', action='store_true',
                        help='admit the operator-wired powered sub on OUT5 (policy outputs 3,4,5)')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--serial', help='USB serial of THIS interface (1-32 letters/digits)')
    source.add_argument('--policy', type=Path, help='read the serial from an existing root-owned device policy')
    args = parser.parse_args()
    expected = expected_identity(args)
    value = inventory(proc=Path('/proc/asound'), nodes=Path('/dev/snd'))
    if value['identity'] != expected or value['capabilities'] != CAPABILITIES:
        raise RuntimeError('exact UMC descriptors required')
    nodes = [Path('/dev/snd')/name for name in value['nodes']]
    result = {'inspect_only': not args.apply, 'identity': expected, 'capabilities': CAPABILITIES,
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
    receipt = Path(args.receipt)
    receipt.mkdir(mode=0o700, parents=True, exist_ok=False)
    exclusive(nodes)
    paths = [Path('/etc/udev/rules.d/99-garage-audio-docker.rules'),
             Path('/etc/garage-audio/docker-device.json'),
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
    os.chown(lock, 1002, 1003)
    os.chmod(lock, 0o600)
    import fcntl
    lock_fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        exclusive(nodes)
        for node in nodes:
            os.chown(node, 1002, 1003)
            os.chmod(node, 0o600)
        try:
            exclusive(nodes)  # eliminate an old-UID open racing the initial admission scan
            after = inventory(proc=Path('/proc/asound'), nodes=Path('/dev/snd'))
            if after['connection'] != value['connection'] or any(
                    after['nodes'][name]['inode'] != meta['inode'] for name, meta in value['nodes'].items()):
                raise RuntimeError('USB/node generation changed during bootstrap')
            policy = {'version': 1, 'identity': expected, 'capabilities': CAPABILITIES,
                      'device_uid': 1002, 'device_gid': 1003,
                      'outputs': SUB_OUTPUTS if args.sub_output else STEREO_OUTPUTS}
            durable(SYSUSERS, SYSUSER.encode(), 0o644)
            subprocess.run(['systemd-sysusers', str(SYSUSERS)], check=True, timeout=10)
            if pwd.getpwuid(1002).pw_gid != 1002:
                raise RuntimeError('UID 1002 must resolve for the udev OWNER rule')
            durable(paths[0], rule(expected).encode(), 0o644)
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
