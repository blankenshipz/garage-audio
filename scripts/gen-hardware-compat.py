#!/usr/bin/env python3
"""Generate the profile table in docs/hardware-compatibility.md from the hardware profiles.

Standard library only; reads the profile files, opens no device and contacts nothing. Only the
block between the BEGIN and END markers is generated; the text around it is written by hand.

The layouts column follows from the channel count: a layout is listed when the profile's default
channel count is at least the number of outputs that layout needs (POLICY_LAYOUTS), because a
device policy may name any distinct outputs of the device. It says nothing about sockets or tests.

Exit status: 0 if the block is current (--check) or was written (--write), 1 if it is stale, or
if the page, its markers or a profile cannot be used, 2 on a usage error.
"""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio.hardware_profile import POLICY_CHANNELS, POLICY_LAYOUTS, list_profiles  # noqa: E402

PAGE = ROOT / 'docs/hardware-compatibility.md'
BEGIN = '<!-- BEGIN GENERATED: profiles -->'
END = '<!-- END GENERATED: profiles -->'
HEADER = ('Name', 'Profile id', 'Status', 'USB id', 'Channels', 'Format', 'Rate (Hz)', 'Default outputs',
          'With subwoofer', 'Layouts the channel count allows', 'Notes')


def possible_layouts(channels):
    """Layouts whose number of outputs fits in ``channels``, smallest first."""
    if not POLICY_CHANNELS[0] <= channels <= POLICY_CHANNELS[1]:
        return ()  # no device policy can describe this channel count
    return tuple(layout for count, layouts in sorted(POLICY_LAYOUTS.items()) if count <= channels
                 for layout in layouts)


def usb_id(match):
    """vendor:product as stored, with * for a product id the profile leaves open."""
    return f'`{match.vendor}:{match.product or "*"}`' if match.vendor else 'any'


def cell(value):
    """Free text as one table cell."""
    text = ' '.join(str(value).split())
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('|', '\\|')


def numbers(values):
    return ', '.join(map(str, values)) if values else 'none'


def row(profile):
    playback = profile.playback
    others = [count for count in playback.supported_channels if count != playback.channels]
    channels = f'{playback.channels} (or {numbers(others)})' if others else playback.channels
    return (cell(profile.name), f'`{profile.id}`', profile.status, usb_id(profile.match), channels,
            f'`{playback.format}`', playback.rate, numbers(profile.outputs), numbers(profile.sub_outputs),
            ', '.join(possible_layouts(playback.channels)) or 'none', cell(profile.notes))


def render(profiles):
    """The generated block, markers included, without a final newline."""
    rows = [HEADER, ('---',) * len(HEADER), *map(row, profiles)]
    return '\n'.join([BEGIN, *('| ' + ' | '.join(map(str, cells)) + ' |' for cells in rows), END])


def replace_block(text, block):
    """``text`` with its generated block replaced; ValueError unless there is exactly one."""
    if text.count(BEGIN) != 1 or text.count(END) != 1 or text.index(BEGIN) > text.index(END):
        raise ValueError(f'exactly one "{BEGIN}" followed by one "{END}" required')
    return text[:text.index(BEGIN)] + block + text[text.index(END) + len(END):]


def main(argv=None, page=PAGE, extra_dirs=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='fail if the table is stale; change nothing')
    mode.add_argument('--write', action='store_true', help='update the table in place')
    args = parser.parse_args(argv)
    try:
        current = page.read_text(encoding='utf-8')
        wanted = replace_block(current, render(list_profiles(extra_dirs)))
    except (OSError, ValueError) as error:
        print(f'{page.name}: {error}', file=sys.stderr)
        return 1
    if current == wanted:
        print(f'{page.name}: profile table is current')
        return 0
    if args.check:
        print(f'{page.name}: profile table is stale; run python3 scripts/gen-hardware-compat.py --write',
              file=sys.stderr)
        return 1
    page.write_text(wanted, encoding='utf-8')
    print(f'{page.name}: profile table updated')
    return 0


if __name__ == '__main__':
    sys.exit(main())
