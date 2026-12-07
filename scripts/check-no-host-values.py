#!/usr/bin/env python3
"""Reject host-specific literals (author's user/home/LAN/hostname) in tracked files.

Stdlib only. Scans `git ls-files` output, excluding vendor/ and LICENSE, and exits 1
with file:line hits. Use neutral placeholders instead: 192.0.2.10 (docs) or an
RFC1918 fixture such as 192.168.1.10 (tests), <user>@<audio-host>, <install-root>
or /srv/garage-audio, "the audio host".

The ALLOWLIST below is deliberately line-scoped: an entry permits only lines in
that file containing the exact substring, so new literals in the same file still
fail. Every entry needs an owner decision before it can be removed.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERN = re.compile(r'zach|192\.168\.68\.|/Users/|/home/zach|garage-server', re.IGNORECASE)
EXCLUDED_PREFIXES = ('vendor/',)
EXCLUDED_FILES = {
    'LICENSE',                          # copyright holder: owner decision (REVIEW.md Q2)
    'scripts/check-no-host-values.py',  # defines the patterns themselves
}
ENROLLMENT_ROOT = '/home/zach/garage-audio/state/ma-enrollment'
MA_SETTINGS = '/home/zach/garage-audio/state/ma/settings.json'
# (path, exact substring on the line, reason)
ALLOWLIST = [
    ('garage_audio/audio_boot.py', MA_SETTINGS,
     'fail-closed equality check against root-owned /etc/garage-audio/audio-boot.json; '
     'file is hash-pinned in config/audio-boot-inputs.json (REVIEW.md Q4/Q5)'),
    ('docs/audio-boot.md', MA_SETTINGS,
     'documents the enforced audio_boot.py value; doc is hash-pinned in config/audio-boot-inputs.json'),
    ('garage_audio/speaker_controller.py', MA_SETTINGS,
     'generation-A settings projection; no neutral default without changing the existing deployment (owner decision)'),
    ('garage_audio/ma_enrollment_installer.py', ENROLLMENT_ROOT,
     'root installer fixed target ROOT (fail-closed; must match unit ReadWritePaths) (owner decision)'),
    ('scripts/install-ma-enrollment.py', ENROLLMENT_ROOT,
     'root bootstrap anchors that must equal ma_enrollment_installer.ROOT (owner decision)'),
    ('config/system/garage-ma-enrollment.service', ENROLLMENT_ROOT,
     'ProtectSystem=strict ReadWritePaths for ma_enrollment_installer.ROOT; installer only substitutes @BOOTSTRAP@'),
    ('garage_audio/ma_reference.py', "'directory':'/home/zach/garage-audio'",
     'fixed MA container identity check, explicitly never read from environment (owner decision)'),
    ('pyproject.toml', 'authors = [{name = "Zach"}]',
     'package author/copyright holder: owner decision (REVIEW.md Q2)'),
]


def tracked_files():
    output = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, check=True,
                            capture_output=True).stdout
    return [name for name in output.decode().split('\0') if name]


def allowed(path, line):
    return any(path == name and needle in line for name, needle, _ in ALLOWLIST)


def main():
    hits = []
    used = set()
    for path in tracked_files():
        if path in EXCLUDED_FILES or path.startswith(EXCLUDED_PREFIXES):
            continue
        file = ROOT / path
        if not file.is_file() or file.is_symlink():
            continue
        text = file.read_bytes().decode('utf-8', errors='replace')
        for number, line in enumerate(text.splitlines(), 1):
            if not PATTERN.search(line):
                continue
            if allowed(path, line):
                used.add(path)
                continue
            hits.append(f'{path}:{number}: {line.strip()[:200]}')
    stale = sorted({name for name, _, _ in ALLOWLIST} - used)
    for name in stale:
        print(f'note: allowlist entry no longer needed: {name}', file=sys.stderr)
    if hits:
        print('Host-specific literals found (use placeholders; see scripts/check-no-host-values.py):')
        print('\n'.join(hits))
        return 1
    print('No host-specific literals outside vendor/, LICENSE and the documented allowlist.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
