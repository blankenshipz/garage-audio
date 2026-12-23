"""Configuration candidates behind `garage-audio init`.

Standard library only. Reads the tracked examples of a checkout and writes filled-in copies
into one directory for a person to review. Needs no root, runs no program, opens no device
and refuses to write below /etc: installing the reviewed files is a separate step by hand.

File contents depend only on the examples and the answers, so the same answers give
byte-identical files. The one random value, a carrier MAC nobody supplied, is recorded in
answers.json; a later run into the same directory reuses it.
"""
import difflib
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import stat
import tempfile

from . import audio_boot, host_config

DEFAULT_OUTPUT = 'garage-audio-setup'
BOOT_EXAMPLE = 'config/audio-boot.example.json'
POLICY_EXAMPLE = 'config/audio-device-policy.example.json'
TUNING_EXAMPLE = 'config/audio-tuning.example.json'
ENV_EXAMPLE = '.env.example'
DASHBOARD_COMPOSE = 'compose.dashboard.yaml'
SOURCES = (BOOT_EXAMPLE, POLICY_EXAMPLE, TUNING_EXAMPLE, ENV_EXAMPLE, DASHBOARD_COMPOSE)
MANIFEST = '.garage-audio-init.json'
ANSWERS = 'answers.json'
DASHBOARD_ENV = 'dashboard.env'
MAX_FILE = 262144

INTERFACE_PLACEHOLDER = '<PARENT_INTERFACE>'
# The accepted addresses are those the dashboard accepts (webserver.validate_authority), plus
# the documentation range of the example, which always ends up in the review list.
TAILSCALE = ipaddress.IPv4Network('100.64.0.0/10')
DOCUMENTATION = ipaddress.IPv4Network('192.0.2.0/24')
# Commented out in .env.example, needed by the full stack, and unknown to this command.
UNSET_VARIABLES = ('DASHBOARD_IMAGE', 'AUDIO_IMAGE', 'MA_PATCHED_IMAGE', 'GARAGE_CONNECT_PROVIDER',
                   'GARAGE_MA_TOKEN_FILE')


# A refusal shows a diff of the existing file, which may be one a person put credentials in.
# Every key of a `key = value` or `key: value` pair, wherever it starts. The lookbehind keeps the scan linear.
KEY = re.compile(r"""(?<![\w.-])([\w.-]+)["']?\s*[=:]\s*(?=\S)""")
SECRET_KEY = re.compile(r'(?i)token|secret|password|passwd|passphrase|credential|api[_.-]?key|private[_.-]?key'
                        r'|(?:^|[_.-])(?:auth|authorization|bearer|cookie|key|pass|pwd)(?:$|[_.-])')
PLAIN_KEY = re.compile(r'(?i)(?:_(?:file|dir|path|sha256)|tokens_per_day)$')
# Also a user part that `redact` already cut at a key inside it.
URL_USERINFO = re.compile(r'(://)[^/\s]*(?:(?=@)|<redacted>$)')
AUTH_SCHEME = re.compile(r'(?i)\b((?:bearer|basic)\s+)[\w.~+/=-]{8,}')
ONE_LINE_BLOCK = re.compile(r'(-----BEGIN [^-]*-----).+')


class SetupError(ValueError):
    """Bad input or an unusable directory. The message is meant for the user."""


# --- answers --------------------------------------------------------------------------
def validate_lan_ip(value, key='lan_ip'):
    try:
        address = ipaddress.IPv4Address(value if type(value) is str else '')
    except ValueError:
        raise ValueError(f'{key}: dotted-quad IPv4 address required') from None
    if not any(address in network for network in (*host_config.PRIVATE_NETWORKS, TAILSCALE, DOCUMENTATION)):
        raise ValueError(f'{key}: private address of this host required (10/8, 172.16/12, 192.168/16 or 100.64/10)')
    return value


VALIDATORS = {'install_root': host_config.validate_install_root, 'parent_interface': host_config.validate_interface,
              'lan_ip': validate_lan_ip, 'carrier_mac': host_config.validate_mac}
QUESTIONS = {'install_root': 'Install root on the audio host',
             'parent_interface': 'Wired network interface (empty: decide later)',
             'lan_ip': 'LAN IP address of the audio host'}


def generate_mac():
    """A random locally administered unicast address."""
    while True:
        octets = bytearray(secrets.token_bytes(6))
        octets[0] = octets[0] & 0xfc | 0x02
        try:
            return host_config.validate_mac(octets.hex(':'))
        except ValueError:
            continue


def validate_answers(answers):
    if not isinstance(answers, dict):
        raise SetupError('answers: JSON object required')
    unknown = sorted(set(answers) - set(VALIDATORS))
    if unknown:
        raise SetupError('answers: unknown key(s) ' + ', '.join(repr(key)[:40] for key in unknown)
                         + '; known keys: ' + ', '.join(VALIDATORS))
    for key, value in answers.items():
        try:
            VALIDATORS[key](value)
        except ValueError as error:
            raise SetupError(str(error)) from None
    return answers


def read_answers(path):
    try:
        with open(path, 'rb') as handle:
            data = handle.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise ValueError('file too large')
        answers = host_config.strict_json(data.decode('utf-8'))
    except OSError as error:
        raise SetupError(f'answers file {path}: {error.strerror}') from None
    except ValueError as error:
        raise SetupError(f'answers file {path}: {error}') from None
    except RecursionError:
        raise SetupError(f'answers file {path}: nested too deeply') from None
    return validate_answers(answers)


def ask(defaults, answers, read=input, show=print):
    """Prompt for every missing value; Enter keeps the default."""
    given = {}
    for key, question in QUESTIONS.items():
        if key in answers or key not in defaults:
            continue
        default = defaults[key]
        hint = '' if default == INTERFACE_PLACEHOLDER else f' [{default}]'
        while True:
            try:
                value = read(f'{question}{hint}: ').strip()
            except EOFError:
                raise SetupError('input ended before every question was answered; nothing was written') from None
            if not value:
                break
            try:
                given[key] = VALIDATORS[key](value)
                break
            except ValueError as error:
                show(f'  {error}')
    return given


# --- examples -------------------------------------------------------------------------
def find_source(explicit=None):
    """The checkout holding the examples: --source, the package's own tree, then the working directory."""
    candidates = [Path(explicit)] if explicit else [Path(__file__).resolve().parents[1], Path.cwd()]
    for path in candidates:
        if all((path / name).is_file() for name in SOURCES):
            return path.resolve()
    raise SetupError('the example files were not found; run this from a Garage Audio checkout or give --source DIR')


def env_values(text):
    """{name: value} of the active lines of an example environment file."""
    return dict(re.findall(r'^([A-Z][A-Z0-9_]*)=(.*)$', text, re.M))


EXAMPLES_MISMATCH = 'the example files in {source} do not match this version of garage-audio; use its own checkout'


def example_defaults(source):
    values = env_values((source / ENV_EXAMPLE).read_text())
    root = values['GARAGE_MA_STATE_DIR'].removesuffix('/state/ma')
    return validate_answers({'install_root': root, 'lan_ip': values['GARAGE_LAN_IP']})


def fill(text, replacements):
    """Replace every key in one pass, so that a value is never itself rewritten."""
    return re.sub('|'.join(map(re.escape, replacements)), lambda match: replacements[match[0]], text)


def fill_env(text, defaults, answers):
    text = fill(text, {defaults[key]: answers[key] for key in ('install_root', 'lan_ip')})
    if ipaddress.IPv4Address(answers['lan_ip']) in TAILSCALE:
        # Only an RFC 1918 address may open the dashboard without the token.
        text = re.sub(r'^GARAGE_TRUSTED_LAN_AUTHORITY=.*$', 'GARAGE_TRUSTED_LAN_AUTHORITY=', text, flags=re.M)
    return text


def compose_variables(source, optional=False):
    """Names compose.dashboard.yaml interpolates, in order: those it requires, or those with a default."""
    found = re.findall(r'\$\{([A-Z][A-Z0-9_]*)(:?-)?', (source / DASHBOARD_COMPOSE).read_text())
    return list(dict.fromkeys(name for name, default in found if bool(default) == optional))


def placeholders(value):
    """Top-level keys of a JSON object that still hold a <placeholder>."""
    return [key for key, item in value.items() if re.search(r'<[^<>]+>', json.dumps(item))]


# --- generated files ------------------------------------------------------------------
def lan_review(name, answers):
    if ipaddress.IPv4Address(answers['lan_ip']) not in DOCUMENTATION:
        return []
    return [{'file': name, 'key': 'GARAGE_LAN_IP, GARAGE_APP_AUTHORITIES, GARAGE_TRUSTED_LAN_AUTHORITY',
             'why': 'still the documentation address, which the dashboard refuses; give --lan-ip'}]


def bullets(review):
    return ''.join(f"- `{item['file']}`: {item['key']}: {item['why']}\n" for item in review)


def full_plan(source, defaults, answers):
    boot = fill((source / BOOT_EXAMPLE).read_text(),
                {'<INSTALL_ROOT>': answers['install_root'], '<CARRIER_MAC>': answers['carrier_mac'],
                 INTERFACE_PLACEHOLDER: answers['parent_interface']})
    config = host_config.validate_boot_keys(host_config.strict_json(boot))
    policy = (source / POLICY_EXAMPLE).read_text()
    why = {'compose': 'choose `<release>`, then use the sha256 of each installed file',
           'environment': 'choose `<release>`, then use the sha256 of the installed file',
           'hook': 'sha256 of the installed file',
           'parent_interface': 'the wired LAN interface of the audio host; give --parent-interface',
           'carrier_image': 'image ID or registry digest of the carrier image',
           'receiver_binary_sha256': 'sha256 of the Spotify receiver binary',
           'images': 'IDs of the images you built'}
    review = [{'file': 'audio-boot.json', 'key': key, 'why': why.get(key, 'replace the placeholder')}
              for key in placeholders(config)]
    review += lan_review('deployment.env', answers)
    review.append({'file': 'deployment.env', 'key': ', '.join(UNSET_VARIABLES),
                   'why': 'commented out until you know them; the image IDs must equal those in audio-boot.json'})
    review.append({'file': 'docker-device.json', 'key': 'identity.serial',
                   'why': 'reference copy only; with the DAC attached, the device bootstrap writes the real file'})
    try:
        audio_boot.validate_config(config)
        verdict = 'The validators accept `audio-boot.json` as it is.'
    except (ValueError, PermissionError) as error:
        verdict = ('The validators do not accept `audio-boot.json` yet, because placeholders remain. '
                   f'The first refusal is:\n\n    {error}')
    recorded = {key: value for key, value in answers.items() if value != INTERFACE_PLACEHOLDER}
    files = {
        ANSWERS: json.dumps(recorded, indent=2, sort_keys=True) + '\n',
        'audio-boot.json': boot,
        'deployment.env': ('# Candidate written by "garage-audio init" from .env.example. Review it first.\n'
                           + fill_env((source / ENV_EXAMPLE).read_text(), defaults, answers)),
        'docker-device.json': policy,
        'tuning.json': (source / TUNING_EXAMPLE).read_text(),
        'NEXT-STEPS.md': NEXT_STEPS.format(review=bullets(review), verdict=verdict)}
    return files, review


def dashboard_plan(source, defaults, answers):
    example = fill_env((source / ENV_EXAMPLE).read_text(), defaults, answers)
    values, lines = env_values(example), []
    for name in compose_variables(source):
        # Left commented out, Compose stops and names the variable.
        lines.append(f'{name}={values[name]}' if name in values else f'# {name}=')
    lines += ['# Optional: Music Assistant control and the on-platform agent (docs/agent-sdk.md). Prefer the',
              '# key file agent-token over a key here; with a key, keep this file private (mode 600).']
    lines += [f'# {name}=' for name in compose_variables(source, optional=True)]
    review = lan_review(DASHBOARD_ENV, answers)
    review += [{'file': DASHBOARD_ENV, 'key': name, 'why': 'not set yet; the "image" commands below append it'
                if name == 'DASHBOARD_IMAGE' else 'not set yet'}
               for name in compose_variables(source) if name not in values]
    # Shell variables, not real paths: the file must not depend on where it was written.
    steps = dashboard_commands('"$CHECKOUT"', '"$SETUP"', answers['install_root'])
    commands = '\n\n'.join(f'# {step["step"]}\n{step["command"]}' for step in steps)
    files = {DASHBOARD_ENV: ('# Candidate for the dashboard alone, written by "garage-audio init --dashboard-only".\n'
                             '# Every variable compose.dashboard.yaml needs. No credentials here.\n'
                             + '\n'.join(lines) + '\n'),
             'DASHBOARD-NEXT-STEPS.md': DASHBOARD_STEPS.format(review=bullets(review), commands=commands)}
    return files, review


def dashboard_commands(checkout, setup, root):
    """What a person runs, in order. Arguments are already shell-quoted; root passed its validator."""
    state = f'{root}/state/dashboard'
    compose = f'docker compose --env-file {setup}/{DASHBOARD_ENV} -f {checkout}/{DASHBOARD_COMPOSE}'
    return [
        {'step': 'image: build it',
         'command': f'docker build --platform linux/amd64 -f {checkout}/Dockerfile.dashboard '
                    f'-t garage-audio-dashboard:local {checkout}'},
        {'step': 'image: record its ID',
         'command': "docker image inspect --format 'DASHBOARD_IMAGE={{.Id}}' garage-audio-dashboard:local "
                    f'>> {setup}/{DASHBOARD_ENV}'},
        {'step': 'state directories, owned by the uid the container runs as',
         'command': f'sudo install -d -o 1000 -g 1000 -m 0750 {state}/data\n'
                    f'sudo install -d -o 1000 -g 1000 -m 0700 {state}/auth'},
        {'step': 'access token (keeps an existing one)',
         'command': "sudo -u '#1000' sh -c 'umask 077; set -C; python3 -c "
                    '"import secrets; print(secrets.token_urlsafe(32))" '
                    f"> {state}/auth/dashboard-token'"},
        {'step': 'start: the dashboard service only',
         'command': f'{compose} up --detach --no-deps --pull never dashboard'},
        {'step': 'check', 'command': 'curl -fsS http://127.0.0.1:8098/healthz'},
        {'step': 'stop, before starting the full stack', 'command': f'{compose} down'},
    ]


NEXT_STEPS = """\
# Next steps

`garage-audio init` wrote these candidates. Nothing is installed or running, and no sound
device was opened. **No DAC is needed yet**: attach it for the device bootstrap (step 4).

| File | Becomes |
|---|---|
| `audio-boot.json` | `/etc/garage-audio/audio-boot.json` |
| `deployment.env` | the frozen environment file that `audio-boot.json` names |
| `docker-device.json` | nothing: the device bootstrap writes `/etc/garage-audio/docker-device.json`. In this example `outputs` includes 5, a powered sub |
| `tuning.json` | optional `/etc/garage-audio/tuning/tuning.json`; everything in it is off |
| `answers.json` | input for `garage-audio init --answers`, to write the same files again |

To see the dashboard before any of this: `garage-audio init --dashboard-only`.

## 1. Review

These values still need you:

{review}
{verdict}

Check the files again after editing, from the checkout, with `SETUP` set to this directory:

    python3 scripts/check-host-config --boot-config "$SETUP/audio-boot.json" \\
      --env "$SETUP/deployment.env" --tuning "$SETUP/tuning.json"

## 2. Prepare the host

Follow steps 2 to 4 of `docs/operations/install.md` in the checkout: images, state
directories, Music Assistant. That page also lists the known gaps of the procedure.

## 3. Install the reviewed files, as root

Choose a release name for `<release>`. The Compose files belong in the same directory
(step 7 of the install guide).

    sudo install -d -o root -g root -m 0755 /etc/garage-audio /opt/garage-audio/releases/<release>
    sudo install -o root -g root -m 0600 "$SETUP/deployment.env" /opt/garage-audio/releases/<release>/deployment.env
    sudo install -o root -g root -m 0600 "$SETUP/audio-boot.json" /etc/garage-audio/audio-boot.json

## 4. Attach the DAC

Connect the USB DAC and run the device bootstrap (step 5 of the install guide). Then check:

    sudo "$(command -v garage-audio)" doctor --phase installed

Before the first start, read step 9 of the install guide: it can make sound.
"""

DASHBOARD_STEPS = """\
# Dashboard without a DAC

These steps start the dashboard and nothing else. `compose.dashboard.yaml` gives it no
sound device, so **no DAC is needed**. It cannot play anything, and it shows audio and
Music Assistant as unavailable until the full stack runs.

`garage-audio init --dashboard-only` only wrote these files; run the commands yourself.

## Still to review

{review}
## Commands

Set `CHECKOUT` to the Garage Audio checkout and `SETUP` to this directory, then:

```sh
{commands}
```

Open <http://127.0.0.1:8098> on the host and enter the token from
`state/dashboard/auth/dashboard-token` below the install root.

When you are ready for audio, run `garage-audio init`.
"""


# --- writing --------------------------------------------------------------------------
def output_directory(value):
    try:
        path = Path(value).expanduser().absolute()
    except RuntimeError:
        raise SetupError('--output: no home directory for that ~ path; give the full path') from None
    resolved = path.resolve()
    if resolved == Path('/') or resolved.parts[1] == 'etc':
        raise SetupError('--output: candidates are never written to / or below /etc; choose another directory')
    if path.exists() and not path.is_dir():
        raise SetupError(f'--output: {path} is not a directory')
    return path


def read_existing(path):
    """Bytes of an existing regular file, or None when nothing is there."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
        raise SetupError(f'{path}: not a small regular file; move it away or choose another --output')
    return path.read_bytes()


def read_manifest(output):
    """{file name: sha256} of what earlier runs wrote here."""
    data = read_existing(output / MANIFEST)
    if data is None:
        return {}
    try:
        files = host_config.strict_json(data.decode('utf-8'))['files']
        if not all(type(value) is str for value in files.values()):
            raise ValueError
        return files
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise SetupError(f'{output / MANIFEST}: not written by this command; choose another --output') from None


def recorded_mac(output):
    """The MAC an earlier run recorded, so that repeating a run does not invent another."""
    try:
        return host_config.validate_mac(host_config.strict_json((output / ANSWERS).read_text())['carrier_mac'])
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def redact(line):
    """The line without the credentials it shows. A value on a line after its key is not recognised."""
    for match in KEY.finditer(line):
        if SECRET_KEY.search(match[1]) and not PLAIN_KEY.search(match[1]):
            line = line[:match.end()] + '<redacted>'  # all of it: the rest may continue the value
            break
    for pattern in (URL_USERINFO, AUTH_SCHEME, ONE_LINE_BLOCK):
        line = pattern.sub(r'\1<redacted>', line)
    return line


def key_block_lines(lines):
    """The lines after each PEM BEGIN line, up to its END line or the end of the file."""
    found, inside = set(), False
    for line in lines:
        if '-----BEGIN ' in line:
            inside = '-----END ' not in line
        elif inside:
            found.add(line)
            inside = '-----END ' not in line
    return found


def compare(output, files, manifest):
    """One {name, action, ...} per file: create, unchanged, or replace with the diff."""
    found = []
    for name, text in files.items():
        old = read_existing(output / name)
        if old is None or old == text.encode():
            found.append({'name': name, 'action': 'create' if old is None else 'unchanged'})
            continue
        lines = old.decode('utf-8', 'replace').splitlines()
        # From the whole file: the few lines of context in a diff may start after the BEGIN line.
        block = key_block_lines(lines)
        diff = [line[0] + '<redacted>' if line[1:] in block else redact(line) for line in difflib.unified_diff(
            lines, text.splitlines(), f'{name} (existing)', f'{name} (new)', lineterm='')]
        found.append({'name': name, 'action': 'replace', 'generated': name in manifest,
                      'edited': name in manifest and manifest[name] != hashlib.sha256(old).hexdigest(),
                      'diff': '\n'.join(diff) or 'only line endings or undecodable bytes differ'})
    return found


def write_file(path, text):
    descriptor, temporary = tempfile.mkstemp(prefix='.garage-audio-init-', dir=path.parent)  # mode 0600
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(text.encode())
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def write_files(output, files, changes, manifest):
    pending = [item['name'] for item in changes if item['action'] != 'unchanged']
    hashes = {**manifest, **{name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()}}
    if not pending and hashes == manifest:
        return
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    # First, so that an interrupted run can be repeated with --force.
    write_file(output / MANIFEST, json.dumps({'written_by': 'garage-audio init', 'files': hashes},
                                             indent=2, sort_keys=True) + '\n')
    for name in pending:
        write_file(output / name, files[name])


def prepare(output=DEFAULT_OUTPUT, answers=None, source=None, dashboard_only=False, force=False, dry_run=False,
            prompt=None):
    """Plan and, unless refused or a dry run, write the candidates. Returns a printable report."""
    source, output = find_source(source), output_directory(output)
    answers = dict(validate_answers(answers or {}))
    try:
        defaults = example_defaults(source)
    except (KeyError, ValueError):
        raise SetupError(EXAMPLES_MISMATCH.format(source=source)) from None
    if not dashboard_only:
        defaults['parent_interface'] = INTERFACE_PLACEHOLDER
    if prompt:
        answers.update(prompt(defaults, answers))
    assumed = {key: value for key, value in defaults.items() if key not in answers}
    if not dashboard_only and 'carrier_mac' not in answers:
        assumed['carrier_mac'] = recorded_mac(output) or generate_mac()
    answers = {**assumed, **answers}
    try:
        files, review = (dashboard_plan if dashboard_only else full_plan)(source, defaults, answers)
    except (KeyError, ValueError):
        raise SetupError(EXAMPLES_MISMATCH.format(source=source)) from None
    manifest = read_manifest(output)
    changes = compare(output, files, manifest)
    refused = [item['name'] for item in changes
               if item['action'] == 'replace' and not (force and item['generated'])]
    if not refused and not dry_run:
        write_files(output, files, changes, manifest)
    commands = (dashboard_commands(shlex.quote(str(source)), shlex.quote(str(output)), answers['install_root'])
                if dashboard_only else [])
    return {'ok': not refused, 'mode': 'dashboard-only' if dashboard_only else 'full', 'output': str(output),
            'dry_run': dry_run, 'written': not refused and not dry_run, 'files': changes, 'refused': refused,
            'assumed': assumed, 'review': review, 'needs_dac': False, 'commands': commands}


def format_report(report):
    lines = []
    if report['refused']:
        for item in report['files']:
            if item['name'] in report['refused']:
                lines += [item['diff'], '']
        lines.append(f"Refused: files in {report['output']} differ from what would be written. Nothing was changed.")
        for item in report['files']:
            if item['name'] in report['refused']:
                lines.append(f"  {item['name']}: " + (
                    'not written by this command, so it is never replaced; move it away' if not item['generated']
                    else 'edited since it was generated; --force discards those edits' if item['edited']
                    else 'generated from other answers; --force replaces it'))
        return '\n'.join([*lines, 'Or choose another directory with --output.'])
    verbs = {'create': 'would write', 'replace': 'would replace'} if report['dry_run'] else \
            {'create': 'wrote', 'replace': 'replaced'}
    lines.append(f"Configuration candidates in {report['output']}" + (' (dry run)' if report['dry_run'] else ''))
    lines += [f"  {verbs.get(item['action'], item['action'])} {item['name']}" for item in report['files']]
    if report['assumed']:
        lines += ['', 'Assumed, because no value was given:']
        lines += [f"  {key} = {value}" for key, value in report['assumed'].items()]
    if report['review']:
        lines += ['', 'Still needs your review:']
        lines += [f"  {item['file']}: {item['key']}\n    {item['why']}" for item in report['review']]
    lines.append('')
    if report['commands']:
        lines.append('To start only the dashboard, review and run these yourself. None of them was run.')
        for item in report['commands']:
            lines += ['', f"# {item['step']}", item['command']]
        lines += ['', 'The dashboard uses no sound device, so no DAC is needed.']
    else:
        lines += ['Next: read NEXT-STEPS.md in that directory. No DAC is needed yet.',
                  'To see the dashboard first: garage-audio init --dashboard-only']
    if report['dry_run']:
        lines.append('Dry run: nothing was written.')
    return '\n'.join(lines)
