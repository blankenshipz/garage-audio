#!/usr/bin/env python3
"""Ops preflight: audit a deployment bundle before anything is installed on the audio host.

Read-only and standard library only: no network, Docker, systemd, root or audio device. Nothing is installed.

  python3 examples/ops-runbook-kit/ops_preflight.py --bundle <dir>
  python3 examples/ops-runbook-kit/ops_preflight.py --bundle <dir> --json
  python3 examples/ops-runbook-kit/ops_preflight.py --verify

The five checks:

1. unit-restart   garage-audio-network.service, with the *.conf files of garage-audio-network.service.d if the bundle has
                  that directory: Restart=no, and at most exit status 75 is retried.
2. play-cap       policy.json: play_cap_minutes is a whole number from 1 to 240.
3. pins-and-modes audio-boot.json passes the validator of the runtime, its frozen files have a sha256 and come from one
                  release, and the installed modes that policy.json declares are not broader than allowed.
4. device-outputs docker-device.json passes the validator of the runtime, and camilladsp.yml feeds exactly its outputs.
5. dsp-safety     camilladsp.yml passes garage_audio.dsp_linter and the tighter limits of the live system.

Git does not keep file modes, so policy.json declares the modes you intend to install. This script cannot see the host:
run scripts/check-host-config --installed there. It also cannot see whether a hash is the right one, only its form.

Exit status: 0 without violations (warnings are possible), 1 with violations or a failed --verify, 2 for a usage error.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter  # noqa: E402
from garage_audio.audio_boot import validate_config  # noqa: E402
from garage_audio.audio_config import ALIGNMENT_LIMITS, SHELF_LIMITS  # noqa: E402
from garage_audio.audio_device import LIMITER_DB, validate_policy  # noqa: E402
from garage_audio.host_config import strict_json  # noqa: E402

UNIT, BOOT, DEVICE = 'garage-audio-network.service', 'audio-boot.json', 'docker-device.json'
POLICY, DSP = 'policy.json', 'camilladsp.yml'
MAX_BYTES = 1024 * 1024
PLAY_CAP_MINUTES = 240                      # audio_container.MAX_PLAY, in minutes
RETRIED_STATUS = {'75'}                     # EX_TEMPFAIL, see garage-audio-network.service.d-recovery.conf
MODES = {BOOT: 0o600, DEVICE: 0o444, UNIT: 0o644}
SHA256 = re.compile(r'[0-9a-f]{64}')
RELEASE = re.compile(r'(/opt/garage-audio/releases/[A-Za-z0-9._-]+)/[^/]+')
PORT_SHARE, PORT_FLOOR_HZ = 0.7, 18.0       # stricter than the 0.65 of the linter
SPEAKER_KEYS = ('speaker_mode', 'tweeter_channels', 'tweeter_hpf_floor_hz', 'ported_sub_channels', 'port_tuning_hz')
DELAY_MS = {'ms': 1.0, 'us': 0.001}

# What --verify expects of the shipped bundles: check -> the codes of its violations.
EXPECTED = {
    'healthy-release': {},
    'misconfigured-release': {
        'unit-restart': ['restart_policy'],
        'play-cap': ['play_cap'],
        'pins-and-modes': ['mode_too_broad', 'mode_too_broad'],
        'dsp-safety': ['linter_cut_only', 'linter_limiter', 'limiter_range', 'eq_boost', 'shelf_q'],
    },
}


class BundleError(ValueError):
    """A file that cannot be used. The message never has an absolute path."""


class Check:
    def __init__(self, name):
        self.name, self.violations, self.warnings, self.summary = name, [], [], ''

    def violation(self, code, message):
        self.violations.append({'code': code, 'message': message})

    def warning(self, code, message):
        self.warnings.append({'code': code, 'message': message})

    @property
    def status(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'

    def report(self):
        return {'check': self.name, 'status': self.status, 'summary': self.summary,
                'violations': self.violations, 'warnings': self.warnings}


# ---- files ---------------------------------------------------------------------------------------
def read_text(bundle, name):
    path = bundle / name
    try:
        if not path.is_file():
            raise BundleError(f'{name}: missing, or not a regular file')
        with path.open('rb') as file:
            data = file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise BundleError(f'{name}: larger than {MAX_BYTES} bytes')
        return data.decode('utf-8')
    except OSError as error:
        raise BundleError(f'{name}: cannot be read ({error.strerror})') from None
    except UnicodeDecodeError:
        raise BundleError(f'{name}: is not UTF-8') from None


def read_object(bundle, name):
    text = read_text(bundle, name)
    try:
        value = strict_json(text)
    except (ValueError, RecursionError) as error:
        raise BundleError(f'{name}: not valid JSON ({error})') from None
    if not isinstance(value, dict):
        raise BundleError(f'{name}: must be a JSON object')
    return value


def yaml_tool():
    """The YAML reader of the dsp-linter example; the standard library has none."""
    spec = importlib.util.spec_from_file_location('lint_dsp_config', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_dsp(bundle):
    text, tool = read_text(bundle, DSP), yaml_tool()
    try:
        value = tool.parse_yaml(text)
    except (ValueError, RecursionError) as error:
        raise BundleError(f'{DSP}: not valid YAML ({error})') from None
    if not isinstance(value, dict):
        raise BundleError(f'{DSP}: must be a mapping')
    return value


# ---- 1. unit -------------------------------------------------------------------------------------
def service_settings(texts):
    """{key: values} of [Service]. As in systemd, later files add to a key and an empty value clears it."""
    settings = {}
    for text in texts:
        section = None
        for line in re.sub(r'\\\r?\n', ' ', text).splitlines():
            line = line.strip()
            if not line or line[0] in '#;':
                continue
            if line[0] == '[':
                section = line
            elif section == '[Service]' and '=' in line:
                key, value = (part.strip() for part in line.split('=', 1))
                settings[key] = [*settings.get(key, []), value] if value else []
    return settings


def check_unit(check, bundle):
    dropins = sorted(path.name for path in (bundle / f'{UNIT}.d').glob('*.conf'))
    settings = service_settings([read_text(bundle, UNIT), *(read_text(bundle, f'{UNIT}.d/{name}') for name in dropins)])
    restart = (settings.get('Restart') or [None])[-1]
    if restart is None:
        check.warning('restart_implicit', 'Restart= is not set. The default of systemd is no; write it down.')
    elif restart != 'no':
        check.violation('restart_policy', f'Restart={restart} restarts after a security, DAC or policy stop. '
                                          'Required: Restart=no.')
    retried = {word for value in settings.get('RestartForceExitStatus', []) for word in value.split()}
    if retried - RETRIED_STATUS:
        check.violation('restart_status', 'RestartForceExitStatus= retries '
                        + ', '.join(sorted(retried - RETRIED_STATUS)) + '. Only 75 is a temporary start failure.')
    check.summary = f'Restart={restart or "(default)"}, {len(dropins)} drop-in(s)'


# ---- 2. play cap ---------------------------------------------------------------------------------
def check_play_cap(check, bundle):
    value = read_object(bundle, POLICY).get('play_cap_minutes')
    if type(value) is not int or not 1 <= value <= PLAY_CAP_MINUTES:
        check.violation('play_cap', f'play_cap_minutes is {json.dumps(value)}. Required: a whole number from 1 to '
                                    f'{PLAY_CAP_MINUTES}.')
    check.summary = f'play_cap_minutes={json.dumps(value)}, limit {PLAY_CAP_MINUTES}'


# ---- 3. pins and modes ---------------------------------------------------------------------------
def check_frozen_files(check, config):
    compose = config['compose']
    if not isinstance(compose, list) or not compose:
        check.violation('pin_schema', 'compose must be a list of frozen files.')
        compose = []
    items = [*((f'compose[{index}]', item) for index, item in enumerate(compose)),
             ('environment', config['environment']), ('hook', config['hook'])]
    releases = set()
    for name, item in items:
        if (not isinstance(item, dict) or set(item) != {'path', 'sha256'}
                or not isinstance(item['path'], str) or not item['path'].startswith('/')
                or not isinstance(item['sha256'], str) or not SHA256.fullmatch(item['sha256'])):
            check.violation('pin_schema', f'{name} needs an absolute path and a sha256 of 64 lower-case hex digits.')
        elif name != 'hook':
            found = RELEASE.fullmatch(item['path'])
            releases.add(found[1] if found else None)
    if None in releases:
        check.violation('release_path', 'A frozen file is not directly in /opt/garage-audio/releases/<sha>/.')
    elif len(releases) > 1:
        check.violation('release_path', 'The frozen files come from more than one release directory.')
    return len(items)


def check_modes(check, policy):
    declared = policy.get('installed_files')
    declared = declared if isinstance(declared, dict) else {}
    for name, allowed in MODES.items():
        item = declared.get(name)
        item = item if isinstance(item, dict) else {}
        mode = item.get('mode')
        if not isinstance(mode, str) or not re.fullmatch(r'0[0-7]{3}', mode):
            check.violation('mode_missing', f'{name}: policy.json must declare a mode such as "{allowed:04o}".')
        elif int(mode, 8) & ~allowed:
            check.violation('mode_too_broad', f'{name}: mode {mode} is broader than {allowed:04o}.')
        elif int(mode, 8) != allowed:
            check.warning('mode_differs', f'{name}: mode {mode} is not the usual {allowed:04o}.')
        if item.get('owner') != 'root:root':
            check.violation('owner', f'{name}: the declared owner must be root:root.')


def check_pins(check, bundle):
    count = 0
    try:
        config = read_object(bundle, BOOT)
        validate_config(config)
        count = check_frozen_files(check, config)
    except BundleError as error:
        check.violation('unusable_file', str(error))
    except (ValueError, PermissionError) as error:      # these name keys, never values
        check.violation('pin_schema', f'{BOOT}: {error}')
    except (TypeError, KeyError, AttributeError):
        check.violation('pin_schema', f'{BOOT}: a value has the wrong type')
    check_modes(check, read_object(bundle, POLICY))
    check.summary = f'{count} frozen files pinned, {len(MODES)} installed modes declared'


# ---- 4. device outputs ---------------------------------------------------------------------------
def check_device(check, bundle):
    policy = read_object(bundle, DEVICE)
    try:
        validate_policy(policy)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        check.violation('device_policy', f'{DEVICE}: {error}')
        return
    outputs, wanted = policy['outputs'], policy['capabilities']
    check.summary = f'outputs {outputs} of {wanted["channels"]} channels'
    config = read_dsp(bundle)
    devices = config.get('devices')
    devices = devices if isinstance(devices, dict) else {}
    playback = devices.get('playback')
    channels = playback.get('channels') if isinstance(playback, dict) else None
    if channels != wanted['channels']:
        check.violation('dsp_channels', f'{DSP} plays {json.dumps(channels)} channels, the device policy says '
                                        f'{wanted["channels"]}.')
    if devices.get('samplerate') != wanted['samplerate']:
        check.violation('dsp_samplerate', f'{DSP} and the device policy have different sample rates.')
    # The policy counts sockets from 1, CamillaDSP counts channels from 0.
    fed = sorted(row['channel'] + 1 for row in dsp_linter.lint_dsp_config(config)['channels'])
    if fed != sorted(outputs):
        check.violation('dsp_outputs', f'{DSP} feeds outputs {fed}, the device policy allows {sorted(outputs)}.')


# ---- 5. DSP --------------------------------------------------------------------------------------
def number(value):
    return value if type(value) in (int, float) else None


def check_live_limits(check, config):
    """The limits of the live system that are tighter than those of the linter."""
    low, high = LIMITER_DB
    filters = config.get('filters')
    for name, item in sorted(filters.items() if isinstance(filters, dict) else ()):
        kind = item.get('type') if isinstance(item, dict) else None
        values = item.get('parameters') if isinstance(item, dict) else None
        if not isinstance(values, dict):
            continue                        # the linter refuses it
        gain = number(values.get('gain'))
        if kind == 'Limiter':
            limit = number(values.get('clip_limit'))
            if limit is None or not low <= limit <= high:
                check.violation('limiter_range', f'{name}: clip_limit {json.dumps(limit)} dBFS is outside {low} to '
                                                 f'{high} dBFS.')
        elif kind in ('Biquad', 'Gain') and gain is not None and gain > 0:
            check.violation('eq_boost', f'{name}: gain {gain:+g} dB. EQ and trims only cut (0 dB or less).')
        elif kind == 'Delay':
            delay, unit = number(values.get('delay')), values.get('unit', 'ms')
            top = ALIGNMENT_LIMITS['delay_ms'][1]
            if unit not in DELAY_MS:
                check.violation('delay_range', f'{name}: give the delay in ms or us, so that it can be checked.')
            elif delay is not None and delay * DELAY_MS[unit] > top:
                check.violation('delay_range', f'{name}: {delay:g} {unit} is above {top} ms.')
        if kind == 'Biquad' and values.get('type') in ('Lowshelf', 'Highshelf'):
            q, slope, top = number(values.get('q')), number(values.get('slope')), SHELF_LIMITS['q'][1]
            if q is not None and q > top or slope is not None and slope > 12:
                shown = f'Q {q:g}' if q is not None else f'slope {slope:g} dB/octave'
                check.violation('shelf_q', f'{name}: {shown} overshoots. A shelf needs a Q of {top} or less '
                                           '(slope 12 dB/octave).')


def check_dsp(check, bundle):
    config, speakers = read_dsp(bundle), read_object(bundle, POLICY).get('speakers')
    speakers = speakers if isinstance(speakers, dict) else {}
    if set(speakers) - set(SPEAKER_KEYS):
        check.violation('speakers', 'policy.json: speakers has an unknown key. Known: ' + ', '.join(SPEAKER_KEYS) + '.')
    for key in ('speaker_mode', 'tweeter_channels', 'ported_sub_channels'):
        if key not in speakers:
            check.warning('speakers_undeclared', f'policy.json: speakers.{key} is missing, so a high-pass check may be '
                                                 'skipped. Skipped is not passed. An empty list means none.')
    options = {key: speakers[key] for key in SPEAKER_KEYS if speakers.get(key) not in (None, [])}
    if options.get('speaker_mode') == 'biamp' and 'tweeter_channels' not in options:
        check.violation('tweeters_unnamed', 'policy.json: a biamp system must name its tweeter_channels.')
    try:
        report = dsp_linter.lint_dsp_config(config, **options)
        tuning = number(options.get('port_tuning_hz'))
        if options.get('ported_sub_channels') and tuning is not None:
            # The linter asks for 0.65 times the tuning it is given, so a scaled tuning makes it ask for this floor.
            floor = max(PORT_FLOOR_HZ, PORT_SHARE * tuning)
            scaled = dsp_linter.lint_dsp_config(config, **{**options, 'port_tuning_hz': floor / dsp_linter.SUBSONIC_SHARE})
            if (row_status(scaled, 'subsonic_highpass') == 'fail' and row_status(report, 'subsonic_highpass') != 'fail'):
                check.violation('subsonic_floor', f'The ported subwoofer needs a high-pass at {floor:.1f} Hz or higher.')
    except dsp_linter.DspLinterError as error:
        check.violation('speakers', f'policy.json: speakers: {error}')
        return
    for row in report['checks']:
        if row['status'] in ('fail', 'warn'):
            add = check.violation if row['status'] == 'fail' else check.warning
            add(f'linter_{row["name"]}', row['message'])
    check_live_limits(check, config)
    check.summary = f'linter verdict {report["verdict"]}, {len(report["channels"])} outputs'


def row_status(report, name):
    return next(row['status'] for row in report['checks'] if row['name'] == name)


# ---- report --------------------------------------------------------------------------------------
CHECKS = (('unit-restart', check_unit), ('play-cap', check_play_cap), ('pins-and-modes', check_pins),
          ('device-outputs', check_device), ('dsp-safety', check_dsp))


def audit(bundle):
    checks = []
    for name, function in CHECKS:
        check = Check(name)
        try:
            function(check, bundle)
        except BundleError as error:
            check.violation('unusable_file', str(error))
        check.summary = check.summary or 'not completed'
        checks.append(check.report())
    violations, warnings = (sum(len(item[key]) for item in checks) for key in ('violations', 'warnings'))
    return {'schema_version': 1, 'bundle': bundle.resolve().name, 'ok': not violations, 'violations': violations,
            'warnings': warnings, 'checks': checks}


def show(report):
    print(f'Bundle: {report["bundle"]}')
    for item in report['checks']:
        print(f'[{item["status"].upper()}] {item["check"]}: {item["summary"]}')
        for key in ('violations', 'warnings'):
            for found in item[key]:
                print(f'  {key[:-1]} {found["code"]}: {found["message"]}')
    print(f'Result: {"PASS" if report["ok"] else "FAIL"} ({report["violations"]} violations, '
          f'{report["warnings"]} warnings)')


def verify():
    results = []
    for name, wanted in EXPECTED.items():
        report = audit(HERE / 'bundles' / name)
        found = {item['check']: [entry['code'] for entry in item['violations']]
                 for item in report['checks'] if item['violations']}
        results.append({'bundle': name, 'ok': found == wanted and not report['warnings'],
                        'violations': report['violations'], 'warnings': report['warnings'],
                        'expected_violations': sum(map(len, wanted.values())), 'expected': wanted, 'found': found})
    return {'schema_version': 1, 'ok': all(item['ok'] for item in results), 'bundles': results}


def show_verify(result):
    for item in result['bundles']:
        print(f'[{"OK" if item["ok"] else "MISMATCH"}] {item["bundle"]}: {item["violations"]} violations '
              f'(expected {item["expected_violations"]}), {item["warnings"]} warnings (expected 0)')
        for check, codes in item['found'].items():
            print(f'  {check}: {", ".join(codes)}')
        if not item['ok']:
            print(f'  expected: {json.dumps(item["expected"])}')
    print(f'Verify: {"PASS" if result["ok"] else "FAIL"}')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Audit a Garage Audio deployment bundle (offline, read-only).')
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument('--bundle', type=Path, metavar='DIR', help='directory with the five files of a bundle')
    what.add_argument('--verify', action='store_true', help='check that the shipped bundles give the expected result')
    parser.add_argument('--json', action='store_true', help='print JSON')
    args = parser.parse_args(argv)
    if args.bundle and not args.bundle.is_dir():
        parser.error('--bundle must be a directory')
    result = verify() if args.verify else audit(args.bundle)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        (show_verify if args.verify else show)(result)
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
