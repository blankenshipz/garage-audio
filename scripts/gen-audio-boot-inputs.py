#!/usr/bin/env python3
"""Regenerate or check config/audio-boot-inputs.json, the hash-pinned NETWORK input manifest.

Standard library only; no network, no root. scripts/install-audio-network.py refuses a
release unless the sha256 of this manifest matches the operator-supplied digest AND every
listed file matches its sha256. This script keeps the manifest in step with the tree.

  --check   exit 1 (listing the differing paths) if the committed manifest is not exactly
            what --write would produce; exit 0 otherwise. Used by CI.
  --write   rewrite the manifest in place.

The file list below is the source of truth for WHICH files are pinned; the header fields
(schema, kind, base images) are carried over unchanged from the existing manifest. Output
is deterministic: 2-space indented JSON in FILES order with a trailing newline.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = 'config/audio-boot-inputs.json'
HEADER = ('schema', 'kind', 'base_audio_image', 'base_ma_image')
FILES = (
    'Dockerfile.audio',
    'Dockerfile.audio.cached',
    'Dockerfile.ma',
    'compose.audio-boot.yaml',
    'compose.audio-hardware.yaml',
    'compose.audio-network.yaml',
    'compose.audio-scalar.yaml',
    'compose.audio-standby.yaml',
    'compose.audio.yaml',
    'config/asound.conf',
    'config/audio-device-policy.json',
    'config/audio-runtime.lock.json',
    'config/pipewire.conf',
    'config/system/garage-audio-network.service',
    'config/wireplumber-container-bluetooth.lua',
    'config/wireplumber-container.lua',
    'docs/audio-boot.md',
    'docs/audio-scalar-qualification.md',
    'docs/container-audio.md',
    'garage_audio/audio_boot.py',
    'garage_audio/audio_boot_wait.py',
    'garage_audio/audio_child.py',
    'garage_audio/audio_config.py',
    'garage_audio/audio_container.py',
    'garage_audio/audio_device.py',
    'garage_audio/audio_measure.py',
    'garage_audio/audio_network.py',
    'garage_audio/audio_observer.py',
    'garage_audio/audio_receiver.py',
    'garage_audio/audio_recovery.py',
    'garage_audio/audio_scalar.py',
    'garage_audio/audio_tuning.py',
    'garage_audio/audio_qualification.py',
    'garage_audio/audio_zero_check.py',
    'garage_audio/hardware_profile.py',
    'garage_audio/host_config.py',
    'garage_audio/measurement_stimulus.py',
    'scripts/apply-ma-volume-patch.py',
    'scripts/audio-runtime-inventory.py',
    'scripts/bootstrap-audio-network.py',
    'scripts/container-transport',
    'scripts/install-audio-network.py',
    'scripts/network-entry.py',
    'tests/audio_scalar.py',
    'tests/audio_scalar_races.py',
    'tests/audio_qualification.py',
    'tests/audio_source_readback.py',
    'tests/audio_observer_trace.py',
    'vendor/ma-volume/manifest.json',
    'vendor/ma-volume/spotify-authoritative.patch',
)


def render(root=ROOT, files=FILES):
    """Exact bytes --write would produce for the tree at root."""
    current = json.loads((root/MANIFEST).read_text())
    if set(current) != set(HEADER) | {'files'}:
        raise SystemExit(f'{MANIFEST}: unexpected top-level keys; refusing to guess')
    pinned = {}
    for name in files:
        path = root/name
        if path.is_symlink() or not path.is_file():
            raise SystemExit(f'pinned input missing or not a regular file: {name}')
        pinned[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    value = {key: current[key] for key in HEADER}
    value['files'] = pinned
    return (json.dumps(value, indent=2) + '\n').encode()


def differences(root=ROOT, files=FILES):
    """Paths whose pinned hash (or presence) differs between the committed and rendered manifest."""
    committed = json.loads((root/MANIFEST).read_text())
    rendered = json.loads(render(root, files))
    old, new = committed.get('files', {}), rendered['files']
    changed = sorted(name for name in set(old) | set(new) if old.get(name) != new.get(name))
    if not changed and (root/MANIFEST).read_bytes() != render(root, files):
        changed = ['(formatting or key order)']
    return changed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='fail if the manifest is stale')
    mode.add_argument('--write', action='store_true', help='rewrite the manifest in place')
    args = parser.parse_args(argv)
    if args.write:
        data = render()
        (ROOT/MANIFEST).write_bytes(data)
        print(f'wrote {MANIFEST} ({len(FILES)} files) sha256 {hashlib.sha256(data).hexdigest()}')
        return 0
    changed = differences()
    if changed:
        print(f'{MANIFEST} is stale; run: python3 scripts/gen-audio-boot-inputs.py --write')
        print('\n'.join('  ' + name for name in changed))
        return 1
    print(f'{MANIFEST} matches the tree ({len(FILES)} files)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
