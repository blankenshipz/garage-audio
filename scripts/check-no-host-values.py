#!/usr/bin/env python3
"""Reject host-specific literals (author's user/home/LAN/hostname/device pins) in tracked files.

Stdlib only. Scans `git ls-files` output (run `git add -N` first so new files are seen),
excluding vendor/, and exits 1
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
# Author host values: user/home/LAN/hostname, plus the per-install pins that moved into
# operator configuration (garage_audio/host_config.py): the author's USB DAC serial, the
# macvlan parent NIC name and the carrier MAC prefix. Placeholders such as <SERIAL>,
# <PARENT_INTERFACE> and <CARRIER_MAC> are used instead.
PATTERN = re.compile(r'zach|192\.168\.68\.|/Users/|/home/zach|garage-server'
                     r'|D72E24B7|\benp2s0\b|\b02[:-]ad[:-]ed\b', re.IGNORECASE)
EXCLUDED_PREFIXES = ('vendor/',)
EXCLUDED_FILES = {
    'scripts/check-no-host-values.py',  # defines the patterns themselves
}
AUTHOR = 'Zach Blankenship'
# (path, exact substring on the line, reason, required). The substring is removed from the
# line and the line re-checked, so any OTHER host literal on the same line still fails.
# required=False entries are not reported as stale when unused.
ALLOWLIST = [
    ('LICENSE', AUTHOR, 'copyright holder (owner decision, REVIEW.md Q2)', False),
    ('pyproject.toml', AUTHOR, 'package author (owner decision, REVIEW.md Q2)', False),
    ('CODE_OF_CONDUCT.md', AUTHOR, 'maintainer contact name (owner decision)', False),
    ('CHANGELOG.md', AUTHOR, 'maintainer name (owner decision)', False),
    # Transitional: the current short-form author lines, until they are updated to AUTHOR.
    ('LICENSE', 'Copyright (c) 2026 Zach', 'copyright holder, short form (owner decision Q2)', False),
    ('pyproject.toml', 'authors = [{name = "Zach"}]', 'package author, short form (owner decision Q2)', False),
]


def tracked_files():
    output = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, check=True,
                            capture_output=True).stdout
    return [name for name in output.decode().split('\0') if name]


def allowed(path, line):
    for name, needle, _, _ in ALLOWLIST:
        if path == name and needle in line and not PATTERN.search(line.replace(needle, '')):
            return name, needle
    return None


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
            entry = allowed(path, line)
            if entry:
                used.add(entry)
                continue
            hits.append(f'{path}:{number}: {line.strip()[:200]}')
    stale = sorted({(name, needle) for name, needle, _, required in ALLOWLIST if required} - used)
    for name, needle in stale:
        print(f'note: allowlist entry no longer needed: {name}: {needle}', file=sys.stderr)
    if hits:
        print('Host-specific literals found (use placeholders; see scripts/check-no-host-values.py):')
        print('\n'.join(hits))
        return 1
    print('No host-specific literals outside vendor/ and the documented allowlist.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
