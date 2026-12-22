"""The `garage-audio` command. Standard library only; every subcommand here is read-only.

Exit status: 0 on success, 1 when `doctor` finds a failed check, 2 on a usage error.
"""
import argparse
import importlib.metadata
import json
import sys

VERSION = '0.1.0'  # pyproject.toml [project] version, for running from a checkout

INIT_GUIDE = """\
Setting up Garage Audio on this host. This command only shows the steps; it changes nothing.

  1. Check the host:                garage-audio doctor --phase preinstall
  2. Choose the per-install values: install root, wired network interface, carrier MAC, DAC
  3. Build the images and create the state directories
  4. Write /etc/garage-audio/audio-boot.json        (from config/audio-boot.example.json)
     and   /etc/garage-audio/docker-device.json     (written by the device bootstrap)
  5. Check the result as root:      garage-audio doctor --phase installed

No DAC is needed for steps 1 to 3. Every step is described in docs/operations/install.md.
"""


def version():
    try:
        return importlib.metadata.version('garage-audio')
    except importlib.metadata.PackageNotFoundError:
        return VERSION


def run_version(args, host):
    print(version())
    return 0


def run_doctor(args, host):
    from . import doctor
    report = doctor.run_checks(host, config=args.config, phase=args.phase)
    print(json.dumps(report, indent=2) if args.json else doctor.format_report(report))
    return 0 if report['ok'] else 1


def run_status(args, host):
    from . import doctor
    report = doctor.collect_status(host)
    print(json.dumps(report, indent=2) if args.json else doctor.format_status(report))
    return 0


def run_init(args, host):
    print(INIT_GUIDE, end='')
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog='garage-audio', description='Check and inspect a Garage Audio host.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')

    command = commands.add_parser('version', help='print the package version')
    command.set_defaults(run=run_version)

    command = commands.add_parser(
        'doctor', help='check this host and say how to fix what is missing',
        description='Read-only checks. Changes nothing, opens no sound device and prints no secrets.',
        epilog='Exit status: 0 if no check failed (warnings do not count), 1 if any did, 2 on a usage error.')
    command.add_argument('--json', action='store_true', help='print JSON')
    command.add_argument('--config', metavar='PATH', help='boot configuration to check (default: '
                         'GARAGE_AUDIO_BOOT_CONFIG, then /etc/garage-audio/audio-boot.json)')
    command.add_argument('--phase', choices=('preinstall', 'installed', 'running'),
                         help='how far along the host should be: preinstall skips service checks, installed requires '
                              'the boot configuration, running also requires configured services to answer')
    command.set_defaults(run=run_doctor)

    command = commands.add_parser('status', help='show whether this host is set up and its last recorded state')
    command.add_argument('--json', action='store_true', help='print JSON')
    command.set_defaults(run=run_status)

    command = commands.add_parser('init', help='show the setup steps for this host (changes nothing)')
    command.set_defaults(run=run_init)
    return parser


def main(argv=None, host=None):
    args = build_parser().parse_args(argv)
    return args.run(args, host)


if __name__ == '__main__':
    sys.exit(main())
