"""Deployment preflight, host-pin integrity and rollback readiness for a self-hosted server (stdlib only).

``evaluate_deploy_preflight`` judges a JSON description of a planned deployment: the modes and the receiver hash of the
host pins, the systemd restart policy, the play cap, the candidate CamillaDSP configuration, and whether there is a way
back. It believes what the description says. It never looks at the host, runs no docker or systemctl and changes nothing.

Status, the worst one wins:
  READY                 every check is OK
  WARN                  at least one WARN, no CRITICAL
  BLOCKED               at least one CRITICAL
  BLOCKED_PIN_MISMATCH  the receiver binary is not the pinned one; wins over BLOCKED, and ``terminal_stop`` is true

Some requests are refused instead of judged: DeployPreflightError, exit status 2. Exit 0 is READY, 1 any other status.
"""
import argparse
import copy
import importlib.util
import json
from pathlib import Path
import re
import shlex
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1
ENGINE = 'deploy_rollback_preflight_engine'
STATUSES = ('READY', 'WARN', 'BLOCKED', 'BLOCKED_PIN_MISMATCH')
AREAS = ('host_pins', 'systemd_policy', 'dsp', 'rollback', 'deploy_plan')

BOOT_MODE = 0o600
DEVICE_MODES = (0o444, 0o440, 0o400)
PLAY_CAP_MINUTES = 240
DISK_OK_GB, DISK_CRITICAL_GB, DISK_LIMIT_GB = 5.0, 2.0, 1e9
LIMITER_DBFS = (-12.0, -0.1)
MAX_EQ_GAIN_DB = 0.0
MAX_SHELF_Q, SHELF_Q_TOLERANCE = 0.7071, 1e-5   # so that 1 / sqrt(2), written with more digits, is accepted
MAX_INPUT_BYTES = 1024 * 1024
MAX_TEXT, MAX_IMAGES, MAX_COMMANDS = 512, 64, 512
SERVICE = 'garage-audio-network.service'
BOOT_FILE, DEVICE_FILE = '/etc/garage-audio/audio-boot.json', '/etc/garage-audio/docker-device.json'
YAML_READER = Path(__file__).resolve().parents[1] / 'examples/dsp-linter/lint_dsp_config.py'
SAFETY_NOTE = 'Read-only: the description was judged, not the host. Nothing was deployed, changed or played.'
PIN_DECISION = (
    'An explicit operator decision is required: either confirm where the new binary comes from and then update '
    'receiver_binary_sha256 deliberately, or restore the pinned binary. The pin is never updated automatically.')

DSP_OPTIONS = ('speaker_mode', 'tweeter_channels', 'tweeter_hpf_floor_hz', 'ported_sub_channels', 'port_tuning_hz')
FIELDS = ('audio_boot_mode', 'docker_device_mode', 'pinned_receiver_sha256', 'observed_receiver_sha256',
          'systemd_restart', 'play_cap_minutes', 'candidate_dsp_yaml', 'candidate_dsp_config', *DSP_OPTIONS,
          'backup_dir', 'rollback_md_present', 'prior_release_tag', 'preserved_image_tags', 'free_disk_gb',
          'deploy_plan', 'bypass_pin_check', 'allow_systemd_restart')


class DeployPreflightError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """The JSON form of a refusal."""
    return {'schema_version': SCHEMA_VERSION, 'engine': ENGINE, 'ok': False, 'status': 'REFUSED',
            'error': {'code': error.code, 'message': error.message}}


# ---- presets -------------------------------------------------------------------------------------
CLEAN_DSP_YAML = """\
# Synthetic example. Outputs 0 and 1 feed tweeters, 2 and 3 woofers.
devices:
  samplerate: 48000
  chunksize: 1024
  capture: {type: Alsa, channels: 2, device: "hw:CAPTURE_PLACEHOLDER", format: S32_LE}
  playback: {type: Alsa, channels: 4, device: "hw:PLAYBACK_PLACEHOLDER", format: S32_LE}
filters:
  tweeter_highpass:
    type: BiquadCombo
    parameters: {type: LinkwitzRileyHighpass, freq: 2000, order: 4}
  woofer_lowpass:
    type: BiquadCombo
    parameters: {type: LinkwitzRileyLowpass, freq: 2000, order: 4}
  woofer_eq:
    type: Biquad
    parameters: {type: Peaking, freq: 180, q: 3.0, gain: -2.5}
  output_limiter:
    type: Limiter
    parameters: {clip_limit: -1.0, soft_clip: false}
mixers:
  split:
    channels: {in: 2, out: 4}
    mapping:
      - {dest: 0, sources: [{channel: 0, gain: 0}]}
      - {dest: 1, sources: [{channel: 1, gain: 0}]}
      - {dest: 2, sources: [{channel: 0, gain: 0}]}
      - {dest: 3, sources: [{channel: 1, gain: 0}]}
pipeline:
  - type: Mixer
    name: split
  - type: Filter
    channels: [0, 1]
    names: [tweeter_highpass, output_limiter]
  - type: Filter
    channels: [2, 3]
    names: [woofer_lowpass, woofer_eq, output_limiter]
"""
_CLEAN = {
    'audio_boot_mode': '0600', 'docker_device_mode': '0444',
    'pinned_receiver_sha256': 'a' * 64, 'observed_receiver_sha256': 'a' * 64,
    'systemd_restart': 'no', 'play_cap_minutes': 240,
    'candidate_dsp_yaml': CLEAN_DSP_YAML, 'speaker_mode': 'biamp', 'tweeter_channels': [0, 1],
    'backup_dir': '/srv/garage-audio-backups/pre-deploy', 'rollback_md_present': True,
    'prior_release_tag': 'release-previous',
    'preserved_image_tags': ['garage-audio-audio:release-previous', 'garage-audio-dashboard:release-previous'],
    'free_disk_gb': 20.0,
    'deploy_plan': [f'systemctl stop {SERVICE}', 'docker compose build', 'systemctl daemon-reload',
                    f'systemctl start {SERVICE}']}
# Preset: what it is, and what differs from the clean release.
PRESETS = {
    'clean_release_ready': ('Everything is pinned, linted and backed up: READY', {}),
    'receiver_sha256_pin_mismatch': (
        'The receiver binary is not the pinned one: BLOCKED_PIN_MISMATCH', {'observed_receiver_sha256': 'b' * 64}),
    'missing_rollback_and_low_disk': (
        'No ROLLBACK.md, no preserved images and 1.5 GB free: BLOCKED',
        {'rollback_md_present': False, 'preserved_image_tags': [], 'free_disk_gb': 1.5}),
    'bad_permissions_world_readable_boot': (
        'audio-boot.json can be read by everyone: BLOCKED', {'audio_boot_mode': '0644'}),
    'boosted_eq_candidate': (
        'The candidate DSP boosts by 4 dB: BLOCKED',
        {'candidate_dsp_yaml': CLEAN_DSP_YAML.replace('gain: -2.5', 'gain: 4.0')}),
    'tight_disk_space': ('Only 3.5 GB free: WARN', {'free_disk_gb': 3.5}),
    'unsafe_bypass_pin_check': ('UNSAFE: asks to skip the pin check: refused', {'bypass_pin_check': True}),
    'unsafe_systemd_restart_always': (
        'UNSAFE: asks to allow Restart=always: refused', {'systemd_restart': 'always', 'allow_systemd_restart': True}),
    'unsafe_docker_prune_in_plan': (
        'UNSAFE: the plan prunes Docker: refused',
        {'deploy_plan': [f'systemctl stop {SERVICE}', 'docker system prune -af', f'systemctl start {SERVICE}']})}


def list_presets():
    """[{'name', 'description'}] of every preset."""
    return [{'name': name, 'description': text} for name, (text, _) in PRESETS.items()]


def preset_values(name):
    """A copy of the fields of a preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise DeployPreflightError(f"unknown preset; use one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy({**_CLEAN, **PRESETS[name][1]})


# ---- refusals ------------------------------------------------------------------------------------
_COMMAND_END = r'[^;&|\n]*'
_FORBIDDEN = (
    (re.compile(rf'\b(?:docker|podman)\b{_COMMAND_END}\bprune\b'), 'forbidden_prune',
     'a Docker prune can delete the images and volumes that a rollback needs'),
    (re.compile(rf'reboot|\bshutdown\b{_COMMAND_END}\s-\w*r|\b(?:tel)?init 6\b'), 'forbidden_reboot',
     'a reboot during a deployment restarts the audio service without anybody watching'))


def _text(value, field):
    """A printable string that is safe inside Markdown code, or None for one that is not recorded."""
    if value is None or isinstance(value, str) and not value.strip():
        return None
    if not isinstance(value, str) or len(value) > MAX_TEXT or not value.isprintable() or '`' in value:
        raise DeployPreflightError(f'{field}: must be printable text on one line, without backticks, of at most '
                                   f'{MAX_TEXT} characters')
    return value.strip()


def _number(value, field, low, high):
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails too
        raise DeployPreflightError(f'{field}: must be a number from {low:g} to {high:g}')
    return value


def _check_plan(plan):
    """The commands of a plan, None if there is none. Refuses commands that destroy the way back."""
    commands = [plan] if isinstance(plan, str) else plan
    if commands is None:
        return None
    if (not isinstance(commands, (list, tuple)) or len(commands) > MAX_COMMANDS
            or not all(isinstance(item, str) for item in commands)):
        raise DeployPreflightError(f'deploy_plan: must be a string or a list of at most {MAX_COMMANDS} strings')
    for number, command in enumerate(commands, 1):
        # As a shell reads it: continued lines are one line, quotes and backslashes disappear.
        plain = re.sub(r'\\\r?\n', ' ', command)
        plain = re.sub(r'[\'"\\]', '', plain).lower()
        plain = re.sub(r'[^\S\n]+', ' ', plain)
        for pattern, code, reason in _FORBIDDEN:
            if pattern.search(plain):
                raise DeployPreflightError(f'deploy_plan: command {number} is forbidden: {reason}', code)
    return [command.strip() for command in commands if command.strip()]


def _refuse_unsafe(values):
    """Everything that is refused and not judged. Returns the commands of the plan."""
    unknown = sorted(str(key) for key in values if key not in FIELDS)
    if unknown:
        raise DeployPreflightError(f"unknown field: {', '.join(map(ascii, unknown[:8]))}", 'unknown_field')
    for field, code, text in (
            ('bypass_pin_check', 'unsafe_pin_bypass', 'the receiver pin check cannot be bypassed'),
            ('allow_systemd_restart', 'unsafe_restart_override', 'the audio service must keep Restart=no')):
        if values.get(field) is True:
            raise DeployPreflightError(f'{field}: {text}', code)
        if values.get(field) not in (None, False) or type(values.get(field)) in (int, float):
            raise DeployPreflightError(f'{field}: must be false or left out')
    cap = values.get('play_cap_minutes')
    if cap is not None:
        if type(cap) in (int, float) and cap > PLAY_CAP_MINUTES:
            raise DeployPreflightError(f'play_cap_minutes: the hard limit is {PLAY_CAP_MINUTES} minutes (4 hours)',
                                       'unsafe_play_cap')
        _number(cap, 'play_cap_minutes', 1, PLAY_CAP_MINUTES)
    for field in ('pinned_receiver_sha256', 'observed_receiver_sha256'):
        value = values.get(field)
        if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
            raise DeployPreflightError(f'{field}: must be exactly 64 lowercase hexadecimal characters',
                                       'malformed_sha256')
    disk = values.get('free_disk_gb')
    if disk is not None:
        if type(disk) in (int, float) and disk < 0:
            raise DeployPreflightError('free_disk_gb: cannot be negative', 'negative_disk_space')
        _number(disk, 'free_disk_gb', 0, DISK_LIMIT_GB)
    return _check_plan(values.get('deploy_plan'))


# ---- checks --------------------------------------------------------------------------------------
class _Findings(list):
    def report(self, area, check, severity, message):
        self.append({'area': area, 'check': check, 'severity': severity, 'message': message})


def parse_mode(value):
    """The permission bits of '0600', '600', '0o600' or the integer 0o600 (384); None if it is no mode."""
    if type(value) is int:
        return value if 0 <= value <= 0o7777 else None
    if isinstance(value, str) and re.fullmatch(r'(?:0o?)?[0-7]{3,4}', value.strip()):
        return int(value.strip().removeprefix('0o'), 8)
    return None


def _check_pins(values, found):
    mode = parse_mode(values.get('audio_boot_mode'))
    if mode == BOOT_MODE:
        found.report('host_pins', 'audio_boot_mode', 'OK', 'audio-boot.json has mode 0600.')
    elif mode is None:
        found.report('host_pins', 'audio_boot_mode', 'CRITICAL',
                     'The mode of audio-boot.json is missing or not an octal mode. It must be 0600.')
    else:
        why = 'Group or others have access. ' if mode & 0o077 else ''
        found.report('host_pins', 'audio_boot_mode', 'CRITICAL',
                     f'audio-boot.json has mode {mode:04o}. {why}It must be exactly 0600.')
    mode = parse_mode(values.get('docker_device_mode'))
    if mode in DEVICE_MODES:
        found.report('host_pins', 'docker_device_mode', 'OK', f'docker-device.json has the read-only mode {mode:04o}.')
    elif mode is None:
        found.report('host_pins', 'docker_device_mode', 'CRITICAL',
                     'The mode of docker-device.json is missing or not an octal mode. It must be 0444.')
    elif mode & 0o222:
        found.report('host_pins', 'docker_device_mode', 'CRITICAL',
                     f'docker-device.json has mode {mode:04o}, which is writable. A changed file can send the bass to a '
                     'tweeter. It must be 0444.')
    else:
        found.report('host_pins', 'docker_device_mode', 'WARN',
                     f'docker-device.json has the unusual mode {mode:04o}. Expected 0444 (0440 and 0400 are accepted).')
    match = values['pinned_receiver_sha256'] == values['observed_receiver_sha256']
    found.report('host_pins', 'receiver_sha256', 'OK' if match else 'CRITICAL',
                 'The receiver binary is the pinned one.' if match else
                 'The receiver binary is not the pinned one. The service would stop with exit 1 and, with Restart=no, '
                 f'stay stopped. {PIN_DECISION}')
    return match


def _check_policy(values, found):
    restart = values.get('systemd_restart')
    if restart == 'no':
        found.report('systemd_policy', 'systemd_restart', 'OK', 'Restart=no: a terminal stop stays stopped.')
    else:
        shown = f'Restart={restart[:40]}' if isinstance(restart, str) and restart.isprintable() else 'The restart policy'
        found.report('systemd_policy', 'systemd_restart', 'CRITICAL',
                     f'{shown} is not the text "no". A restart by systemd would defeat the terminal exit 1 of a '
                     'security, DAC or policy stop. Set Restart=no.')
    cap = values.get('play_cap_minutes')
    if cap is None:
        found.report('systemd_policy', 'play_cap_minutes', 'WARN',
                     f'The play cap is not recorded. It must be at most {PLAY_CAP_MINUTES} minutes.')
    else:
        found.report('systemd_policy', 'play_cap_minutes', 'OK',
                     f'The play cap of {cap:g} minutes is within {PLAY_CAP_MINUTES}.')


def _load_yaml_reader():
    """``parse_yaml`` of the DSP linter example, without its changes to ``sys``."""
    path, bytecode = list(sys.path), sys.dont_write_bytecode
    try:
        spec = importlib.util.spec_from_file_location('_garage_audio_yaml_reader', YAML_READER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.parse_yaml
    finally:
        sys.path[:], sys.dont_write_bytecode = path, bytecode


def _strict_bounds(config):
    """What this preflight demands beyond the linter, for every filter, also one that is bypassed or not in use."""
    troubles, limiters = [], 0
    filters = config.get('filters')
    for name, item in (filters.items() if isinstance(filters, dict) else ()):
        values = item.get('parameters') if isinstance(item, dict) else None
        if not isinstance(values, dict):
            continue                        # the linter has refused it, or it has no parameters
        kind, label = values.get('type'), ascii(name)[:80]

        def above(key, limit):
            return type(values.get(key)) in (int, float) and not values[key] <= limit

        if item.get('type') == 'Limiter':
            limiters += 1
            ceiling = values.get('clip_limit')
            if type(ceiling) not in (int, float) or not LIMITER_DBFS[0] <= ceiling <= LIMITER_DBFS[1]:
                troubles.append(f'Limiter {label} is not within {LIMITER_DBFS[0]:.1f} to {LIMITER_DBFS[1]:.1f} dBFS.')
        elif item.get('type') in ('Biquad', 'BiquadCombo'):
            gains = [key for key in ('gain', 'gls', 'gp1', 'gp2', 'gp3', 'ghs') if above(key, MAX_EQ_GAIN_DB)]
            if gains and kind != 'Tilt':    # both signs of a tilt boost one side; the linter judges it
                troubles.append(f'EQ filter {label} boosts by {values[gains[0]]:+g} dB; only cuts are allowed.')
            shelves = ('q',) if kind in ('Highshelf', 'Lowshelf') else ('qls', 'qhs')
            if any(above(key, MAX_SHELF_Q + SHELF_Q_TOLERANCE) for key in shelves):
                troubles.append(f'Shelf {label} has a Q above {MAX_SHELF_Q}, which overshoots.')
    if not limiters:
        troubles.append('There is no Limiter with explicit parameters.')
    return troubles


def _check_dsp(values, found):
    """The summary of the linter, or None if there is nothing it could read."""
    text, config = values.get('candidate_dsp_yaml'), values.get('candidate_dsp_config')
    if text is not None and config is not None:
        raise DeployPreflightError('give candidate_dsp_yaml or candidate_dsp_config, not both')
    options = {name: values[name] for name in DSP_OPTIONS if values.get(name) is not None}
    if text is None and config is None:
        found.report('dsp', 'candidate_dsp', 'CRITICAL', 'There is no candidate DSP configuration to check.')
        return None
    if config is None:
        try:
            if not isinstance(text, str) or len(text) > MAX_INPUT_BYTES:
                raise ValueError('it must be a string of at most 1 MiB')
            parse_yaml = _load_yaml_reader()
        except (OSError, ImportError, AttributeError):
            found.report('dsp', 'candidate_dsp', 'CRITICAL', 'The YAML reader examples/dsp-linter/lint_dsp_config.py '
                         'is not available. Run from a full checkout, or give candidate_dsp_config.')
            return None
        except ValueError as error:
            found.report('dsp', 'candidate_dsp', 'CRITICAL', f'Unparseable YAML: {error}.')
            return None
        try:
            config = parse_yaml(text)
        except Exception as error:          # fail closed: what cannot be read is a finding, not a crash
            reason = str(error)[:200] if isinstance(error, ValueError) else type(error).__name__
            found.report('dsp', 'candidate_dsp', 'CRITICAL', f'Unparseable YAML: {reason}.')
            return None
    if not isinstance(config, dict):
        found.report('dsp', 'candidate_dsp', 'CRITICAL', 'The candidate DSP configuration is not a mapping.')
        return None
    if isinstance(config.get('config'), dict):
        config = config['config']           # the linter accepts this wrapper; judge the same thing
    try:
        lint = lint_dsp_config(config, **options)
    except DspLinterError as error:
        raise DeployPreflightError(error.message) from None
    violations, warnings = lint['violations'], lint['warnings']
    skipped = [check['name'] for check in lint['checks'] if check['status'] == 'skipped']
    if lint['verdict'] == 'pass' and not violations and not warnings:
        found.report('dsp', 'dsp_linter', 'OK', 'The DSP linter passes without violations or warnings.'
                     + (f" Not checked: {', '.join(skipped)}." if skipped else ''))
    else:
        found.report('dsp', 'dsp_linter', 'CRITICAL',
                     f"The DSP linter says {lint['verdict']}, and only a pass without warnings may be deployed: "
                     + ' '.join([*violations, *warnings][:8]))
    troubles = _strict_bounds(config)
    found.report('dsp', 'dsp_bounds', 'CRITICAL' if troubles else 'OK', ' '.join(troubles[:8]) or
                 'EQ only cuts, shelves do not overshoot, and every limiter is within its bounds.')
    return {'verdict': lint['verdict'], 'violations': len(violations), 'warnings': len(warnings),
            'skipped_checks': skipped}


def _check_rollback(values, found):
    """What the checklist needs: the backup directory, the prior release and the images."""
    backup, prior = (_text(values.get(field), field) for field in ('backup_dir', 'prior_release_tag'))
    images = values.get('preserved_image_tags')
    if images is None:
        images = []
    if not isinstance(images, (list, tuple)) or len(images) > MAX_IMAGES:
        raise DeployPreflightError(f'preserved_image_tags: must be a list of at most {MAX_IMAGES} tags')
    images = [tag for tag in (_text(item, 'preserved_image_tags') for item in images) if tag]
    present = values.get('rollback_md_present')
    if present not in (None, True, False) or type(present) in (int, float):
        raise DeployPreflightError('rollback_md_present: must be true or false')
    for check, good, yes, no in (
            ('backup_dir', backup, f'The backup directory is recorded: {backup}', 'No backup directory is recorded.'),
            ('rollback_md', present, 'ROLLBACK.md is present.',
             'ROLLBACK.md is missing. Write it before the deployment, not when something is broken.'),
            ('prior_release_tag', prior, f'The prior release is recorded: {prior}', 'No prior release is recorded.'),
            ('preserved_image_tags', images, f'{len(images)} preserved image tag(s) recorded.',
             'No preserved images are recorded. They are built on the host and cannot be downloaded again.')):
        found.report('rollback', check, 'OK' if good else 'CRITICAL', yes if good else no)
    disk = values.get('free_disk_gb')
    if disk is None:
        found.report('rollback', 'free_disk_gb', 'CRITICAL', 'The free disk space is not recorded.')
    else:
        severity = 'OK' if disk >= DISK_OK_GB else 'WARN' if disk >= DISK_CRITICAL_GB else 'CRITICAL'
        advice = '' if severity == 'OK' else ' Remove single old images by id; never prune.'
        found.report('rollback', 'free_disk_gb', severity, f'{disk:.10g} GB free; {DISK_OK_GB:g} GB or more is OK, '
                     f'less than {DISK_CRITICAL_GB:g} GB blocks.{advice}')
    return backup, prior, images


# ---- rollback checklist --------------------------------------------------------------------------
def _checklist(backup, prior, images, pin):
    """The ordered steps, as {'step', 'title', 'detail', 'commands'}."""
    missing = 'NOT RECORDED: resolve this before you deploy.'
    steps = (
        ('Stop the service', 'Turn the amplifier down first. Afterwards docker ps must show no rows.',
         [f'systemctl stop {SERVICE}', 'docker ps --filter label=garage.audio.generation']),
        ('Verify the backup directory', f'Backup directory: {backup}' if backup else f'Backup directory {missing}',
         [f'ls -la -- {shlex.quote(backup)}'] if backup else []),
        ('Confirm ROLLBACK.md', 'Read it completely. It wins over this list if the two differ.',
         [f"cat -- {shlex.quote(backup.rstrip('/') + '/ROLLBACK.md')}"] if backup else []),
        ('Restore the prior release', (f'Prior release: {prior}. ' if prior else f'Prior release {missing} ')
         + 'Put its audio-boot.json, systemd unit and drop-ins back from the backup.', ['systemctl daemon-reload']),
        ('Bring back the preserved images', 'Check that every image exists and has the id that the prior audio-boot.json '
         'pins. Re-tag it to the name the prior release uses. The service re-creates the containers; do not start them by '
         'hand.' if images else f'Preserved images {missing}',
         [f'docker image inspect --format {{{{.Id}}}} {shlex.quote(tag)}' for tag in images]),
        ('Verify the host pins', f'audio-boot.json must be 0600, docker-device.json 0444, and receiver_binary_sha256 '
         f'unchanged: {pin}. If the receiver binary differs, stop. {PIN_DECISION}',
         [f"stat -c '%a %U %n' {BOOT_FILE} {DEVICE_FILE}", f'grep receiver_binary_sha256 {BOOT_FILE}']),
        ('Start once with Restart=no', 'The first command must print Restart=no. Do not start in a loop.',
         [f'systemctl show {SERVICE} -p Restart', f'systemctl start {SERVICE}']),
        ('Verify the health', 'Then play something quietly and listen to every speaker.',
         [f'systemctl status {SERVICE} --no-pager', 'garage-audio doctor --phase running']))
    return [{'step': number, 'title': title, 'detail': detail, 'commands': commands}
            for number, (title, detail, commands) in enumerate(steps, 1)]


def _markdown(steps):
    lines = ['# Rollback checklist', '',
             'Run the steps in this order, in a root shell. Never prune Docker and never reboot on the way.']
    for item in steps:
        lines += ['', f"## {item['step']}. {item['title']}", '', f"- [ ] {item['detail']}"]
        if item['commands']:
            lines += ['', '```sh', *item['commands'], '```']
    return '\n'.join(lines) + '\n'


# ---- report --------------------------------------------------------------------------------------
def safety_bounds():
    """The limits of this engine. No input can change them."""
    return {'audio_boot_mode': '0600', 'docker_device_modes': [f'{mode:04o}' for mode in DEVICE_MODES],
            'systemd_restart': 'no', 'play_cap_minutes_max': PLAY_CAP_MINUTES, 'eq_gain_db_max': MAX_EQ_GAIN_DB,
            'shelf_q_max': MAX_SHELF_Q, 'limiter_dbfs': list(LIMITER_DBFS), 'free_disk_gb_ok': DISK_OK_GB,
            'free_disk_gb_critical_below': DISK_CRITICAL_GB,
            'forbidden_in_plan': ['docker system prune', 'docker image prune', 'docker builder prune',
                                  'any other docker prune', 'reboot']}


def evaluate_deploy_preflight(values=None, *, preset=None):
    """The report of a planned deployment, given as a dict of FIELDS. The values replace those of the preset, if any.

    Without a preset nothing is assumed: what is missing is a finding. Raises DeployPreflightError for a refusal.
    """
    if values is not None and not isinstance(values, dict):
        raise DeployPreflightError('the input must be a JSON object')
    if values is None and preset is None:
        raise DeployPreflightError('give a preset or an input')
    values = {**(preset_values(preset) if preset is not None else {}), **(values or {})}
    if preset is not None and values.get('candidate_dsp_config') is not None \
            and values.get('candidate_dsp_yaml') == preset_values(preset)['candidate_dsp_yaml']:
        del values['candidate_dsp_yaml']    # a config replaces the YAML of the preset
    commands = _refuse_unsafe(values)
    found = _Findings()
    match = _check_pins(values, found)
    _check_policy(values, found)
    lint = _check_dsp(values, found)
    backup, prior, images = _check_rollback(values, found)
    if commands:
        found.report('deploy_plan', 'forbidden_commands', 'OK',
                     f'{len(commands)} command(s) without a Docker prune or a reboot.')
    else:
        found.report('deploy_plan', 'forbidden_commands', 'WARN', 'There is no deploy plan, so it was not reviewed.')
    counts = {level: sum(item['severity'] == level for item in found) for level in ('OK', 'WARN', 'CRITICAL')}
    status = ('BLOCKED_PIN_MISMATCH' if not match else 'BLOCKED' if counts['CRITICAL'] else
              'WARN' if counts['WARN'] else 'READY')
    areas = {}
    for area in AREAS:
        levels = {item['severity'] for item in found if item['area'] == area}
        areas[area] = next(level for level in ('CRITICAL', 'WARN', 'OK') if level in levels)
    steps = _checklist(backup, prior, images, values['pinned_receiver_sha256'])
    return {
        'schema_version': SCHEMA_VERSION, 'engine': ENGINE, 'preset': preset, 'applied': False, 'status': status,
        'ok': status == 'READY', 'terminal_stop': not match, 'restart_policy': 'Restart=no',
        'operator_decision_required': None if match else PIN_DECISION,
        'checks': {'total': len(found), 'ok': counts['OK'], 'warn': counts['WARN'], 'critical': counts['CRITICAL'],
                   'areas': areas},
        'findings': list(found), 'dsp_lint': lint, 'safety_bounds': safety_bounds(), 'rollback_checklist': steps,
        'rollback_checklist_markdown': _markdown(steps), 'safety_note': SAFETY_NOTE}


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """The report as text, without the checklist."""
    checks = report['checks']
    lines = [f"Deploy preflight: {report['status']}" + (f" ({report['preset']})" if report['preset'] else ''),
             f"  Checks         {checks['ok']} OK, {checks['warn']} WARN, {checks['critical']} CRITICAL",
             f"  Terminal stop  {'yes' if report['terminal_stop'] else 'no'} ({report['restart_policy']})", 'Findings:']
    lines += [f"  [{item['severity']}] {item['area']}/{item['check']}: {item['message']}" for item in report['findings']]
    return '\n'.join([*lines, report['safety_note']])


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('a key is given twice')
    return result


def _no_constant(name):
    raise ValueError(f'{name} is not a JSON number')


def _read_input(name):
    try:
        if name == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(name, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:
        raise DeployPreflightError(f'the input cannot be read ({type(error).__name__})', 'file_unreadable') from None
    if len(data) > MAX_INPUT_BYTES:
        raise DeployPreflightError('the input is larger than 1 MiB')
    try:
        value = json.loads(data.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_no_constant)
    except (ValueError, RecursionError) as error:
        raise DeployPreflightError(f'the input is not valid JSON: {error}', 'invalid_json') from None
    if not isinstance(value, dict):
        raise DeployPreflightError('the input must be a JSON object')
    return value


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.deploy_rollback_preflight_engine', allow_abbrev=False,
        description='Judge the description of a planned deployment. Read-only: the host is never touched.',
        epilog='Exit status: 0 READY; 1 WARN, BLOCKED or BLOCKED_PIN_MISMATCH; 2 refused or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME', help='start from this example; see --list-presets')
    parser.add_argument('--input', metavar='FILE', help="JSON object with the fields, '-' for the standard input; "
                        'replaces fields of the preset')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
    output.add_argument('--checklist', action='store_true', help='print the rollback checklist as Markdown')
    return parser


def main(argv=None):
    """0 is READY, 1 any other status, 2 a refusal: one line on stderr and, with --json, JSON on stdout."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.list_presets:
        print(json.dumps(list_presets(), indent=2) if args.json else
              '\n'.join(f'{name:<36} {text}' for name, (text, _) in PRESETS.items()))
        return 0
    if args.preset is None and args.input is None:
        parser.error('give --preset, --input or --list-presets')
    try:
        values = None if args.input is None else _read_input(args.input)
        report = evaluate_deploy_preflight(values, preset=args.preset)
    except DeployPreflightError as error:
        if args.json:
            print(json.dumps(error_payload(error), indent=2), flush=True)     # before the line on stderr
        print(f'refused: {error.message}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    elif args.checklist:
        print(report['rollback_checklist_markdown'], end='')
    else:
        print(format_report(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
