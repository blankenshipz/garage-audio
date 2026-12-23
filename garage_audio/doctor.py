"""Read-only host checks behind `garage-audio doctor` and `garage-audio status`.

Standard library only. Nothing here writes a file, changes a setting, takes a lock or opens
a sound device: ALSA is described from /proc/asound and /sys/class/sound, and /dev/snd nodes
are only stat'ed. Credential files are stat'ed, never read.

Every probe of the machine goes through a Host object, so tests supply a fake one. A check
that cannot run reports `skip` or `warn`, never `pass`, and every result other than `pass`
says what to do next. All text is passed through Host.redact before it leaves this module.
"""
import errno
import grp
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
from urllib.parse import urlsplit

from . import audio_boot, audio_device, audio_recovery, hardware_profile, host_config

PASS, WARN, FAIL, SKIP = 'pass', 'warn', 'fail', 'skip'
STATUSES = (PASS, WARN, FAIL, SKIP)
PHASES = ('preinstall', 'installed', 'running')
CONFIG_ENV = 'GARAGE_AUDIO_BOOT_CONFIG'
MCP_CLIENT_ENV = 'GARAGE_MCP_CLIENT_CONFIG'
OPS_PREFIX = 'GARAGE_OPS_MCP_'
PROBE_SECONDS = 3
MIN_PYTHON = (3, 13)
# The Compose files use the !reset and !override tags.
MIN_COMPOSE = (2, 24)
MAX_CONFIG_BYTES, MAX_POLICY_BYTES = 65536, 4096  # the limits of the runtime loaders
GIB = 1024 ** 3
# The packaging gate keeps 2 GiB in reserve and CI wants 4 GiB more for one image build.
WANTED_FREE = 6 * GIB
# requirements.txt distribution -> import name.
RUNTIME_MODULES = {'PyYAML': 'yaml', 'Pillow': 'PIL', 'mcp': 'mcp', 'PyJWT': 'jwt',
                   'jsonschema': 'jsonschema', 'cryptography': 'cryptography', 'websocket-client': 'websocket',
                   'music-assistant-client': 'music_assistant_client', 'camilladsp': 'camilladsp'}

INSTALL_DOC = 'docs/operations/install.md'
PORTING_DOC = 'docs/operations/porting.md'
PROFILES_DOC = 'docs/hardware-profiles.md'
TROUBLESHOOTING_DOC = 'docs/guides/troubleshooting.md'
OPS_DOC = 'docs/ops-mcp.md'
AS_ROOT = 'sudo "$(command -v garage-audio)" doctor'

REDACTIONS = (
    (re.compile(r'(?i)(?<![0-9a-f])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![0-9a-f])'), '<mac>'),
    (re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])'), '<ip>'),
    (re.compile(r'(?i)(?<![0-9a-z:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![0-9a-z:])'), '<ip>'),
    (re.compile(r'(?i)\b(bearer|serial|token|password|secret|api[_-]?key)(\s*[=:]\s*|\s+(?=\S*\d))[^\s,;]+'),
     r'\1\2<redacted>'),
    (re.compile(r'\bsk-[A-Za-z0-9_-]{8,}'), '<token>'),
    (re.compile(r'(?i)(?<![0-9a-z])[0-9a-f]{24,}(?![0-9a-z])'), '<hex>'),
    (re.compile(r'/home/[^/\s\'"]+'), '/home/<user>'),
)


class Host:
    """The machine as the checks see it. Tests point `root` at a directory and override methods."""

    def __init__(self, root='/', environ=None, owner_uid=0):
        self.root = Path(root)
        self.environ = dict(os.environ if environ is None else environ)
        self.owner_uid = owner_uid  # who must own installed configuration
        self.python = tuple(sys.version_info[:3])
        self.sensitive = set()      # device serials found on this host: never printed

    def path(self, name):
        return self.root / str(name).lstrip('/')

    def redact(self, value):
        if isinstance(value, dict):
            return {key: self.redact(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.redact(item) for item in value]
        if not isinstance(value, str):
            return value
        for secret in sorted(self.sensitive, key=len, reverse=True):
            value = value.replace(secret, '<redacted>')
        for pattern, replacement in REDACTIONS:
            value = pattern.sub(replacement, value)
        return value

    # --- files -----------------------------------------------------------------------
    def read(self, path, limit=MAX_CONFIG_BYTES):
        """(text, stat) of a bounded regular file. Refuses symlinks and never blocks on a FIFO."""
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, 'rb') as handle:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('regular file required')
            if info.st_size > limit:
                raise ValueError(f'file is larger than the {limit} byte limit')
            return handle.read(limit + 1).decode('utf-8'), info

    def text(self, name):
        """Small kernel text file, or None. /proc and /sys files report no useful size."""
        try:
            return self.path(name).read_text(errors='replace')
        except OSError:
            return None

    def free_bytes(self, path):
        return shutil.disk_usage(path).free

    # --- account ---------------------------------------------------------------------
    def euid(self):
        return os.geteuid()

    def group_ids(self):
        return {os.getegid(), *os.getgroups()}

    def group_id(self, name):
        try:
            return grp.getgrnam(name).gr_gid
        except KeyError:
            return None

    # --- programs, modules, network ----------------------------------------------------
    def has_module(self, name):
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False

    def which(self, name):
        return shutil.which(name, path=self.environ.get('PATH'))

    def run(self, argv, timeout=PROBE_SECONDS):
        """(exit status, stdout, stderr). Raises OSError or subprocess.TimeoutExpired."""
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                              env={**self.environ, 'LC_ALL': 'C'})
        return (done.returncode, done.stdout.decode('utf-8', 'replace').strip(),
                done.stderr.decode('utf-8', 'replace').strip())

    def http_status(self, url, path):
        """Status of one unauthenticated GET. No proxy and no redirects are followed."""
        parts = urlsplit(url)
        kind = http.client.HTTPSConnection if parts.scheme == 'https' else http.client.HTTPConnection

        def request():
            connection = kind(parts.hostname, parts.port, timeout=PROBE_SECONDS)
            try:
                connection.request('GET', path)
                return connection.getresponse().status
            finally:
                connection.close()
        return bounded(request)

    def tcp_open(self, address, port):
        def connect():
            socket.create_connection((address, port), timeout=PROBE_SECONDS).close()
            return True
        return bounded(connect)


def bounded(function, seconds=PROBE_SECONDS + 1):
    """Run in a daemon thread: name resolution ignores socket timeouts."""
    outcome = {}

    def work():
        try:
            outcome['value'] = function()
        except Exception as error:  # noqa: BLE001 - handed to the caller below
            outcome['error'] = error
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(seconds)
    if 'error' in outcome:
        raise outcome['error']
    if 'value' not in outcome:
        raise TimeoutError('no answer in time')
    return outcome['value']


def result(identifier, status, summary, reason=None, fix=None, docs=INSTALL_DOC, **evidence):
    if status not in STATUSES or (status != PASS and not (reason and fix)):
        raise ValueError(f'{identifier}: a result other than pass needs a reason and a fix')
    return {'id': identifier, 'status': status, 'summary': summary, 'evidence': evidence,
            'reason': reason, 'fix': fix, 'docs': docs}


def describe(error):
    """Validator messages name keys, not values. Other errors: the type and the system message."""
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    if isinstance(error, (ValueError, PermissionError)):
        return str(error)
    return type(error).__name__


# --- Python -------------------------------------------------------------------------
def check_python(host, options):
    found = '.'.join(map(str, host.python))
    if tuple(host.python[:2]) < MIN_PYTHON:
        return result('python', FAIL, f'Python {found}', 'Garage Audio needs Python 3.13 or newer.',
                      'Install Python 3.13 and create the virtual environment with it: python3.13 -m venv .venv',
                      'docs/guides/quickstart.md', version=found)
    return result('python', PASS, f'Python {found}', docs='docs/guides/quickstart.md', version=found)


def check_python_deps(host, options):
    missing = [name for name, module in RUNTIME_MODULES.items() if not host.has_module(module)]
    if missing:
        return result('python-deps', WARN, f'{len(missing)} of {len(RUNTIME_MODULES)} runtime packages not found',
                      'The dashboard and MCP servers need them when run outside the containers. '
                      'This command and the host tools do not.',
                      'In a virtual environment, from the checkout: python3 -m pip install -r requirements.lock',
                      'docs/guides/quickstart.md', missing=missing)
    return result('python-deps', PASS, 'runtime packages found', docs='docs/guides/quickstart.md', missing=[])


def check_numpy(host, options):
    if host.has_module('numpy'):
        return result('numpy', PASS, 'numpy found', docs='docs/ops-mcp-measurement.md')
    return result('numpy', SKIP, 'numpy not installed', 'Optional: only the built-in room measurement engine uses it.',
                  "To measure from this machine: python3 -m pip install '.[measurement]'",
                  'docs/ops-mcp-measurement.md')


# --- Docker -------------------------------------------------------------------------
def check_docker(host, options):
    if not host.which('docker'):
        return result('docker', FAIL, 'docker command not found', 'The audio stack runs in Docker containers.',
                      'Install Docker Engine (https://docs.docker.com/engine/install/), then run this again.')
    endpoint = host.environ.get('DOCKER_HOST', '')
    if endpoint and not endpoint.startswith('unix://'):
        return result('docker', WARN, 'DOCKER_HOST points at another machine',
                      'The audio stack needs the Docker daemon of the machine the DAC is attached to; '
                      'the remote daemon was not contacted.',
                      'Run this on the audio host, or unset DOCKER_HOST.')
    try:
        code, version, problem = host.run(['docker', 'version', '--format', '{{.Server.Version}}'])
    except subprocess.TimeoutExpired:
        return result('docker', FAIL, 'the Docker daemon did not answer in time', 'The daemon may be hung or starting.',
                      'Look at it with: systemctl status docker')
    except OSError as error:
        return result('docker', FAIL, 'the docker command cannot be run', describe(error),
                      'Reinstall the Docker CLI package.')
    if code == 0 and version:
        return result('docker', PASS, f'Docker daemon {version}', version=version)
    if 'permission denied' in problem.lower():
        return result('docker', SKIP, 'this account may not talk to the Docker daemon',
                      'The daemon could not be checked without that permission.',
                      f'Run as root: {AS_ROOT} (membership of the docker group is equivalent to root)')
    return result('docker', FAIL, 'the Docker daemon is not reachable', 'The CLI is installed but no daemon answered.',
                  'Start it: sudo systemctl enable --now docker')


def check_compose(host, options):
    install = 'Install the current Compose v2 plugin (https://docs.docker.com/compose/install/linux/).'
    if not host.which('docker'):
        return result('docker-compose', SKIP, 'not checked', 'The docker command is missing.',
                      'Install Docker Engine first; it brings the Compose plugin.')
    try:
        code, text, _ = host.run(['docker', 'compose', 'version', '--short'])
    except (OSError, subprocess.TimeoutExpired):
        return result('docker-compose', WARN, 'docker compose did not answer', 'The version is unknown.',
                      'Run it by hand: docker compose version')
    if code != 0:
        return result('docker-compose', FAIL, 'Docker Compose v2 not found',
                      'The stack is started with "docker compose"; docker-compose v1 does not work.', install)
    match = re.match(r'v?(\d+)\.(\d+)(?:\.(\d+))?', text)
    if not match:
        return result('docker-compose', WARN, 'Compose version not recognized',
                      'The !reset and !override tags need Compose 2.24 or newer.',
                      'Compare by hand: docker compose version')
    version = '.'.join(part for part in match.groups() if part is not None)
    if (int(match[1]), int(match[2])) < MIN_COMPOSE:
        return result('docker-compose', FAIL, f'Compose {version} is too old',
                      'The Compose files use the !reset and !override tags, which need 2.24 or newer.', install,
                      version=version)
    return result('docker-compose', PASS, f'Compose {version} (supports !reset and !override)', version=version)


# --- audio devices --------------------------------------------------------------------
def _usb_device(host, number):
    """USB device directory of a card in sysfs, or None for PCI and platform cards."""
    try:
        device = (host.path(f'/sys/class/sound/card{number}') / 'device').resolve(strict=True)
    except OSError:
        return None
    # The interface or its device. Never higher: every ancestor chain ends at a root hub.
    return next((path for path in (device, device.parent) if (path / 'idVendor').is_file()), None)


def sound_cards(host):
    """ALSA cards from kernel text files, or None when the kernel shows no sound support.

    Serial numbers are read only so that redaction can remove them from everything printed."""
    listing = host.text('/proc/asound/cards')
    sysfs = host.path('/sys/class/sound')
    if listing is None and not sysfs.is_dir():
        return None
    names = {int(m[1]): (m[2].strip(), m[3] == 'USB-Audio') for m in
             re.finditer(r'^\s*(\d+) \[([^\]]*)\]: (\S+)', listing or '', re.M)}
    for path in sysfs.glob('card[0-9]*'):
        if path.name[4:].isdigit():
            names.setdefault(int(path.name[4:]), ((host.text(f'/sys/class/sound/{path.name}/id') or '').strip(), False))
    cards = []
    for number, (name, usb) in sorted(names.items()):
        device = _usb_device(host, number)
        usb_id = (host.text(f'/proc/asound/card{number}/usbid') or '').strip()
        if device is not None:
            try:
                usb_id = usb_id or ':'.join((device / key).read_text(errors='replace').strip() for key in ('idVendor', 'idProduct'))
                serial = (device / 'serial').read_text(errors='replace').strip()
                if len(serial) >= 4:
                    host.sensitive.add(serial)
            except OSError:
                pass  # no serial descriptor
        playback = (any(host.path(f'/proc/asound/card{number}').glob('pcm*p'))
                    or any(sysfs.glob(f'pcmC{number}D*p')))
        cards.append({'card': number, 'id': name, 'usb': bool(usb or usb_id or device), 'usb_id': usb_id.lower() or None,
                      'playback': playback})
    return cards


def usb_dacs(cards):
    return [card for card in cards or () if card['usb'] and card['playback']]


def _hide_serial(host, policy):
    """Keep the serial a validated policy names out of all output. A USB port path is not private,
    and masking a value that short would damage unrelated text."""
    kind, value = host_config.identity_binding(policy['identity'])
    if kind == 'serial' and len(value) >= 4:
        host.sensitive.add(value)


def installed_policy(host):
    """The installed device policy, or None when it is missing, unreadable or invalid. Never raises:
    check_device_policy reports what is wrong with it."""
    try:
        text, _ = host.read(host.path(audio_device.HOST_POLICY), MAX_POLICY_BYTES)
        policy = audio_device.validate_policy(host_config.strict_json(text))
        _hide_serial(host, policy)
        return policy
    except Exception:  # noqa: BLE001 - see above
        return None


def shipped_profile(card):
    """The shipped profile for this model of interface, or None. Generic fallbacks do not count."""
    vendor, _, product = (card['usb_id'] or '').partition(':')
    try:
        profile = hardware_profile.match_profile(vendor=vendor, product=product, alsa_card=card['id'])
    except Exception:  # noqa: BLE001 - unusable profile files mean that none matches
        return None
    return None if profile.status == 'generic' else profile


def check_audio_devices(host, options):
    cards = sound_cards(host)
    if cards is None:
        return result('audio-devices', WARN, 'no ALSA support visible',
                      'Neither /proc/asound nor /sys/class/sound exists: a container, a virtual machine or a kernel '
                      'without sound modules.',
                      'Run this on the audio host itself. There, load the USB audio driver: sudo modprobe snd-usb-audio',
                      cards=[])
    dacs = usb_dacs(cards)
    if not dacs:
        return result('audio-devices', WARN, f'{len(cards)} sound card(s), no USB DAC attached',
                      'Setup can start without a DAC, but nothing can play until one is attached. USB microphones '
                      'and other capture-only devices do not count.',
                      'Connect and power on the USB audio interface, then check that it appears in: '
                      'cat /proc/asound/cards', cards=cards)
    names = ', '.join(card['id'] or f"card {card['card']}" for card in dacs)
    policy = installed_policy(host)
    if policy is not None:
        wanted = policy['identity']
        model = f"{wanted['vendor']}:{wanted['product']}"
        if any(card['usb_id'] == model and card['id'] == wanted['alsa_card'] for card in dacs):
            return result('audio-devices', PASS, f'USB DAC attached ({names}), as the device policy names it',
                          cards=cards, policy_match=True, profile=policy.get('profile_id'))
        return result('audio-devices', WARN,
                      f'the attached interface is not the one the device policy names (attached: {names})',
                      'The audio service only opens the interface in the device policy, so nothing can play.',
                      'Attach the interface the device policy names, or repeat the device bootstrap (step 5 of the '
                      'install guide) for this one.', cards=cards, policy_match=False, profile=None)
    profile = next(filter(None, map(shipped_profile, dacs)), None)
    if profile is not None:
        return result('audio-devices', PASS, f'USB DAC attached ({names}), profile {profile.id} ({profile.status})',
                      cards=cards, policy_match=None, profile=profile.id)
    return result('audio-devices', WARN, f'USB DAC attached ({names}), but no shipped profile matches',
                  'Its format, channels and outputs are not known in advance. It can still be used through a generic '
                  'profile and a version 2 device policy.',
                  'Follow docs/hardware-profiles.md to choose a generic profile, then do the device bootstrap (step 5 '
                  'of the install guide).', PROFILES_DOC, cards=cards, policy_match=None, profile=None)


def check_pipewire(host, options):
    found = [name for name in ('pipewire', 'pw-cli') if host.which(name)]
    if found:
        return result('pipewire', PASS, 'host PipeWire tools: ' + ', '.join(found), docs='docs/container-audio.md',
                      found=found)
    return result('pipewire', SKIP, 'no PipeWire on the host', 'Optional: the stack runs its own PipeWire in a container.',
                  'Nothing to do for the Docker stack. For host-side measurement tools, install your '
                  "distribution's pipewire package.", 'docs/container-audio.md', found=[])


# --- configuration ----------------------------------------------------------------------
def config_path(host, explicit=None):
    """(path, explicitly chosen?) in order: --config, the environment, the installed location."""
    chosen = explicit or host.environ.get(CONFIG_ENV)
    return (Path(chosen), True) if chosen else (host.path(host_config.BOOT_CONFIG), False)


def _ownership_problem(host, info, forbidden):
    return info.st_uid != host.owner_uid or bool(info.st_mode & forbidden)


def load_boot(host, options):
    """(state, config or None, detail); state: missing, unreadable, invalid, ownership or valid."""
    path, explicit = config_path(host, options.get('config'))
    try:
        text, info = host.read(path)
    except FileNotFoundError:
        return 'missing', None, None
    except PermissionError:
        return 'unreadable', None, None
    except (OSError, ValueError) as error:
        linked = isinstance(error, OSError) and error.errno == errno.ELOOP
        return 'invalid', None, 'regular file required, not a symlink' if linked else describe(error)
    try:
        config = audio_boot.validate_config(host_config.strict_json(text))
    except Exception as error:  # noqa: BLE001 - report every refusal the runtime would make
        return 'invalid', None, describe(error)
    if not explicit and _ownership_problem(host, info, 0o077):
        return 'ownership', config, None
    return 'valid', config, None


def check_boot_config(host, options):
    path, explicit = config_path(host, options.get('config'))
    state, config, detail = load_boot(host, options)
    docs = 'docs/operations/host-config-migration.md'
    if state == 'missing':
        if explicit:
            return result('boot-config', FAIL, 'the given boot configuration does not exist',
                          f'Chosen with --config or {CONFIG_ENV}.', 'Correct the path, or drop it to use '
                          f'{host_config.BOOT_CONFIG}.', docs, state=state)
        installed = options.get('phase') in ('installed', 'running')
        return result('boot-config', FAIL if installed else WARN, 'setup required: no boot configuration',
                      f'{host_config.BOOT_CONFIG} does not exist, so the audio service cannot start.',
                      'Run: garage-audio init', INSTALL_DOC, state=state)
    if state == 'unreadable':
        return result('boot-config', SKIP, 'not readable by this account',
                      'The installed file is private to root, as it should be, so its contents were not checked.',
                      f'Run as root: {AS_ROOT}', docs, state=state)
    if state == 'invalid':
        return result('boot-config', FAIL, 'the boot configuration is invalid', detail,
                      'Correct the named key, then run this again.', docs, state=state)
    if state == 'ownership':
        return result('boot-config', FAIL, 'valid contents, wrong owner or mode',
                      'The service refuses a file that is not private to root.',
                      f'sudo chown root:root {host_config.BOOT_CONFIG} && sudo chmod 600 {host_config.BOOT_CONFIG}',
                      docs, state=state)
    form = 'local image ID' if config['carrier_image'].startswith('sha256:') else 'registry digest'
    note = '; owner and mode not checked for a file outside the installed location' if explicit else ''
    return result('boot-config', PASS, f'valid, carrier_image pinned by {form}{note}', docs=docs, state=state)


def check_device_policy(host, options):
    name = audio_device.HOST_POLICY
    try:
        text, info = host.read(host.path(name), MAX_POLICY_BYTES)
    except FileNotFoundError:
        return result('device-policy', WARN, 'no device policy', f'{name} does not exist, so the stack cannot use a DAC.',
                      'With the DAC attached, follow step 5 (device bootstrap) of the install guide.', state='missing')
    except PermissionError:
        return result('device-policy', SKIP, 'not readable by this account', 'Its contents were not checked.',
                      f'Run as root: {AS_ROOT}')
    except (OSError, ValueError) as error:
        return result('device-policy', FAIL, 'the device policy cannot be used', describe(error),
                      f'Replace {name} with a regular file as in step 5 of the install guide.')
    try:
        policy = audio_device.validate_policy(host_config.strict_json(text))
    except Exception as error:  # noqa: BLE001 - report every refusal the runtime would make
        return result('device-policy', FAIL, 'the device policy is invalid', describe(error),
                      'Compare it with config/audio-device-policy.example.json, or repeat the device bootstrap '
                      '(step 5 of the install guide).')
    _hide_serial(host, policy)
    if _ownership_problem(host, info, 0o022):
        return result('device-policy', FAIL, 'valid contents, wrong owner or mode',
                      'The service refuses a policy that anyone but root can change.',
                      f'sudo chown root:root {name} && sudo chmod 644 {name}')
    return result('device-policy', PASS, 'valid device policy', outputs=policy['outputs'],
                  layout=hardware_profile.policy_layout(policy))


# --- services ---------------------------------------------------------------------------
def _ops_config(host):
    """The ops MCP server's effective settings, or None when nothing configures it here."""
    if not any(name.startswith(OPS_PREFIX) for name in host.environ):
        return None
    from .ops_mcp.config import load_config
    return load_config(environ=host.environ)


def _preinstall_skip(identifier, docs):
    return result(identifier, SKIP, 'not checked before installation', 'Nothing should be running yet.',
                  'After installing: garage-audio doctor --phase running', docs)


def _unreachable(options):
    return FAIL if options.get('phase') == 'running' else WARN


def check_music_assistant(host, options):
    identifier, docs = 'music-assistant', 'docs/ma-enrollment.md'
    if options.get('phase') == 'preinstall':
        return _preinstall_skip(identifier, docs)
    url, source = host.environ.get('MA_URL'), 'MA_URL'
    if not url:
        try:
            ops = _ops_config(host)
        except Exception:  # noqa: BLE001 - mcp-endpoint reports the ops configuration itself
            ops = None
        if ops is not None:
            url, source = ops.ma_url, 'the ops MCP configuration'
    if not url:
        return result(identifier, SKIP, 'not configured here', 'No MA_URL and no ops MCP configuration in this environment.',
                      'To check it: MA_URL=http://<address>:8095 garage-audio doctor', docs)
    try:
        parts = urlsplit(url)
        usable = parts.scheme in ('http', 'https') and parts.hostname and not parts.username and parts.port != 0
    except ValueError:
        usable = False
    if not usable:
        return result(identifier, FAIL, f'{source} is not a usable address', 'Expected http://<address>:<port> without '
                      'credentials.', f'Correct {source}.', docs)
    # The address itself is never put in a result.
    try:
        status = host.http_status(url, '/info')
    except (OSError, http.client.HTTPException, ValueError) as error:
        return result(identifier, _unreachable(options), 'Music Assistant is not reachable',
                      f'The address in {source} did not answer ({type(error).__name__}). A Compose service name only '
                      'resolves inside the containers.',
                      f'Check that Music Assistant is running and that {source} is right for this machine.', docs)
    if status != 200:
        return result(identifier, WARN, f'something answered with HTTP {status}, not as Music Assistant',
                      f'GET /info on the address in {source} should return 200.',
                      f'Check the port in {source}; Music Assistant normally uses 8095.', docs, http_status=status)
    return result(identifier, PASS, f'Music Assistant answers (from {source})', docs=docs, http_status=status)


def check_agent_provider(host, options):
    """The configuration as agent_runtime resolves it. A key file is examined, never read; nothing is contacted."""
    from . import agent_runtime
    identifier, docs = 'agent-provider', 'docs/agent-sdk.md'
    environ, path = dict(host.environ), (host.environ.get('GARAGE_AGENT_TOKEN_FILE') or '').strip()
    unread = False
    environ.pop('GARAGE_AGENT_TOKEN_FILE', None)
    if path and not environ.get('GARAGE_AGENT_API_KEY', '').strip():
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            pass  # counts as unset; Compose always names the file
        except OSError:
            return result(identifier, SKIP, 'the agent key file cannot be examined', 'This account may not see it.',
                          'Run this as the account that owns the file.', docs, configured=True)
        else:
            if not (stat.S_ISREG(info.st_mode) and info.st_uid == host.euid() and not info.st_mode & 0o077
                    and 8 <= info.st_size <= 4097):
                return result(identifier, WARN, 'GARAGE_AGENT_TOKEN_FILE does not name a usable key file',
                              'It must be a private regular file owned by this account, 8 to 4097 bytes.',
                              'Unset the variable, or run chmod 600 on the right file.', docs, configured=True)
            unread, environ['GARAGE_AGENT_API_KEY'] = True, 'x' * 8  # stands in for the key that is not read
    wanted = any(environ.get(name, '').strip() for name in (
        'GARAGE_AGENT_PROVIDER', 'GARAGE_AGENT_BASE_URL', 'GARAGE_AGENT_API_KEY', *agent_runtime.VENDOR_KEYS.values()))
    if not wanted:
        return result(identifier, SKIP, 'no agent provider configured in this environment',
                      'The on-platform agent is optional and off until a provider is set.',
                      'To use it, see docs/agent-sdk.md. Your own agent can connect over MCP instead (docs/guides/mcp.md).',
                      docs, configured=False)
    try:
        settings = agent_runtime.resolve(environ)
    except agent_runtime.AgentFailure as error:
        return result(identifier, WARN, 'the agent provider configuration cannot be used', error.message + '.',
                      '; '.join(error.requirements) + '.', docs, configured=True)
    # Without an explicit provider the kind of key decides, and the file was not read.
    known = not unread or environ.get('GARAGE_AGENT_PROVIDER', '').strip() or environ.get('GARAGE_AGENT_BASE_URL', '').strip()
    provider = settings.provider if known else 'chosen by the key'
    return result(identifier, PASS, f'agent provider configured ({provider}); not contacted', docs=docs,
                  configured=True, provider=provider)


def _mcp_endpoints(host):
    """([(label, address, port)], [problems], anything configured?)"""
    endpoints, problems, configured = [], [], False

    def add(label, url):
        try:
            parts = urlsplit(url)
            port = parts.port or {'http': 80, 'https': 443}[parts.scheme]
            if not parts.hostname:
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            problems.append(f'{label} is not an http(s) address')
        else:
            endpoints.append((label, parts.hostname, port))

    if host.environ.get('GARAGE_APP_URL'):
        configured = True
        add('GARAGE_APP_URL', host.environ['GARAGE_APP_URL'])
    try:
        ops = _ops_config(host)
    except Exception as error:  # noqa: BLE001 - ConfigError names keys, but may carry values
        configured = True
        problems.append(f'the ops MCP configuration cannot be used ({type(error).__name__})')
    else:
        if ops is not None:
            configured = True
            address = {'0.0.0.0': '127.0.0.1', '::': '::1'}.get(ops.host, ops.host)
            endpoints.append(('ops MCP server', address, ops.port))
    client = host.environ.get(MCP_CLIENT_ENV)
    if client:
        configured = True
        try:
            servers = json.loads(host.read(client)[0])['mcpServers']
            # Entries with a command are started by the client itself; there is nothing to probe.
            for number, entry in enumerate(servers.values(), 1):
                if 'url' in entry:
                    add(f'MCP client entry {number}', entry['url'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            problems.append(f'{MCP_CLIENT_ENV} cannot be used ({type(error).__name__})')
    return endpoints, problems, configured


def check_mcp_endpoint(host, options):
    identifier = 'mcp-endpoint'
    if options.get('phase') == 'preinstall':
        return _preinstall_skip(identifier, OPS_DOC)
    endpoints, problems, configured = _mcp_endpoints(host)
    if not configured or not (endpoints or problems):
        return result(identifier, SKIP, 'no MCP address to check', 'None is configured in this environment. Servers a client '
                      'starts by command (stdio) have no address.',
                      f'To check one, set GARAGE_APP_URL, {OPS_PREFIX}CONFIG or {MCP_CLIENT_ENV} (a file like '
                      'config/mcp-client.example.json with "url" entries).', OPS_DOC)
    if problems:
        return result(identifier, FAIL, 'MCP configuration problem', '; '.join(problems) + '.',
                      'Correct it. For the ops server, see the details with: python3 -m garage_audio.ops_mcp '
                      '--config <file> --check-config', OPS_DOC)
    down = []
    for label, address, port in endpoints:
        try:
            host.tcp_open(address, port)
        except (OSError, ValueError):
            down.append(label)
    if down:
        return result(identifier, _unreachable(options), 'not accepting connections: ' + ', '.join(down),
                      'The server is stopped, listens elsewhere, or runs over stdio and has no address.',
                      'Start the server, or ignore this if your client starts it over stdio.', OPS_DOC, unreachable=down)
    return result(identifier, PASS, 'accepting TCP connections: ' + ', '.join(label for label, _, _ in endpoints),
                  docs=OPS_DOC, unreachable=[])


# --- permissions and space -----------------------------------------------------------------
def _check_group(host, name, purpose):
    identifier, gid = 'group-' + name, host.group_id(name)
    if gid is None:
        return result(identifier, SKIP, f'group {name} does not exist here', purpose,
                      'Nothing to do unless an install step asks for this group.', PORTING_DOC)
    if host.euid() == 0:
        return result(identifier, PASS, 'running as root; membership is not needed', docs=PORTING_DOC)
    if gid in host.group_ids():
        return result(identifier, PASS, f'this account is in group {name}', docs=PORTING_DOC)
    return result(identifier, WARN, f'this account is not in group {name}', purpose,
                  f'If this account needs it: sudo usermod -aG {name} "$USER", then log out and in again.', PORTING_DOC)


def check_group_audio(host, options):
    return _check_group(host, 'audio', 'It gives host programs direct access to sound devices. The containers do not use it.')


def check_group_control(host, options):
    return _check_group(host, 'garage-control', 'It gives an account access to the audio control socket.')


def check_sound_nodes(host, options):
    identifier, docs = 'sound-nodes', TROUBLESHOOTING_DOC
    try:
        nodes = [entry for entry in os.scandir(host.path('/dev/snd')) if re.match(r'(pcm|control)C\d+', entry.name)]
        infos = [entry.stat(follow_symlinks=False) for entry in nodes]
    except FileNotFoundError:
        infos = []
    except OSError as error:
        return result(identifier, SKIP, '/dev/snd cannot be examined', describe(error), f'Run as root: {AS_ROOT}', docs)
    if not infos:
        return result(identifier, SKIP, 'no sound device nodes', 'No sound card is attached or its driver is not loaded.',
                      'Attach the USB audio interface, then run this again.', docs)
    if host.euid() == 0:
        return result(identifier, PASS, f'{len(infos)} nodes; running as root', docs=docs, nodes=len(infos))
    groups, reserved, blocked = host.group_ids(), 0, 0
    for info in infos:
        # 1002 is the device worker's uid (audio_device.validate_inventory): 0600 is intended there.
        if info.st_uid == 1002 and stat.S_IMODE(info.st_mode) == 0o600:
            reserved += 1
        elif not (info.st_gid in groups and info.st_mode & 0o060 == 0o060):
            blocked += 1
    counts = {'nodes': len(infos), 'reserved_for_worker': reserved, 'not_accessible_by_group': blocked}
    if blocked:
        return result(identifier, WARN, f'{blocked} of {len(infos)} nodes not accessible through a group',
                      'Host programs run by this account may not see these devices. The containers are not affected.',
                      'For host audio tools: sudo usermod -aG audio "$USER", then log out and in again.', docs, **counts)
    note = f', {reserved} reserved for the device worker' if reserved else ''
    return result(identifier, PASS, f'{len(infos)} nodes checked{note}', docs=docs, **counts)


def check_disk_space(host, options):
    identifier = 'disk-space'
    _, config, _ = load_boot(host, options)
    if config is None:
        return result(identifier, SKIP, 'install root unknown', 'It is read from a valid, readable boot configuration.',
                      'Until then, check by hand that 6 GiB are free: df -h')
    try:
        free = host.free_bytes(host.path(config['install_root']))
    except FileNotFoundError:
        return result(identifier, WARN, 'the install root does not exist', 'The boot configuration names a directory that is '
                      'not there.', 'Create the state directories (step 3 of the install guide) or correct install_root.')
    except OSError as error:
        return result(identifier, SKIP, 'free space cannot be read', describe(error), f'Run as root: {AS_ROOT}')
    amount = f'{free / GIB:.1f} GiB free on the install root'
    if free < WANTED_FREE:
        return result(identifier, WARN, amount, 'Building and running the images needs about 6 GiB. Docker may store them '
                      'on another filesystem.', 'Free some space; see what Docker uses with: docker system df',
                      free_gib=round(free / GIB, 1))
    return result(identifier, PASS, amount, free_gib=round(free / GIB, 1))


CHECKS = (
    ('python', check_python), ('python-deps', check_python_deps), ('numpy', check_numpy),
    ('docker', check_docker), ('docker-compose', check_compose),
    ('audio-devices', check_audio_devices), ('pipewire', check_pipewire),
    ('boot-config', check_boot_config), ('device-policy', check_device_policy),
    ('music-assistant', check_music_assistant), ('agent-provider', check_agent_provider),
    ('mcp-endpoint', check_mcp_endpoint),
    ('group-audio', check_group_audio), ('group-garage-control', check_group_control),
    ('sound-nodes', check_sound_nodes), ('disk-space', check_disk_space),
)


def run_check(identifier, check, host, options):
    try:
        return check(host, options)
    except Exception as error:  # noqa: BLE001 - one broken probe must not hide the others
        return result(identifier, WARN, 'this check could not finish', f'Unexpected {type(error).__name__}.',
                      'Report it with the output of: garage-audio doctor --json', TROUBLESHOOTING_DOC)


def run_checks(host=None, config=None, phase=None):
    host = host or Host()
    options = {'config': config, 'phase': phase}
    found = [run_check(identifier, check, host, options) for identifier, check in CHECKS]
    # Redact last: a later check may learn a value that an earlier one printed.
    # id, status and docs are fixed strings that callers match on.
    found = [{key: item[key] if key in ('id', 'status', 'docs') else host.redact(item[key]) for key in item}
             for item in found]
    counts = {status: sum(item['status'] == status for item in found) for status in STATUSES}
    return {'ok': not counts[FAIL], 'mode': setup_mode({item['id']: item for item in found}),
            'checks': found, 'summary': counts}


def format_report(report):
    lines = []
    for item in report['checks']:
        lines.append(f"[{item['status'].upper()}] {item['id']}: {item['summary']}")
        if item['status'] != PASS:
            lines += [f"    why: {item['reason']}", f"    fix: {item['fix']}", f"    docs: {item['docs']}"]
    lines.append(', '.join(f'{count} {status}' for status, count in report['summary'].items()))
    lines.append(f"setup: {report['mode']}. {STATUS_HELP[report['mode']][0]}")
    return '\n'.join(lines)


# --- status -------------------------------------------------------------------------------
DASHBOARD_FIRST = 'To see the dashboard first, without a DAC: garage-audio init --dashboard-only'
STATUS_HELP = {
    'setup_required': ('This host is not set up yet.',
                       ['Check the host: garage-audio doctor --phase preinstall',
                        'Write configuration candidates to review: garage-audio init', DASHBOARD_FIRST]),
    'config_invalid': ('The boot configuration would be refused.', ['Run: garage-audio doctor']),
    'dac_missing': ('The host is configured, but no USB DAC is attached.', [DASHBOARD_FIRST]),
    'configured': ('The host is configured and a USB DAC is attached, but something is missing or could not be '
                   'checked.', []),
    'ready': ('The boot configuration, the device policy and the USB DAC are in place. This does not show that the '
              'audio service is running.', []),
    'unknown': ('The setup state could not be determined.', ['Run: garage-audio doctor']),
}
RECOVERY_KEYS = ('state', 'explanation', 'restart_guidance', 'retries', 'retries_remaining', 'state_age_seconds',
                 'backoff_delay_seconds')


def recovery_status(host):
    """The lifecycle owner's last recorded state, when this account can read it."""
    root = host.path(audio_recovery.DEFAULT_ROOT)
    try:
        host.read(root / 'recovery-state.json')
    except FileNotFoundError:
        return {'available': False, 'reason': 'The audio service has not recorded a state on this host.'}
    except (OSError, ValueError):
        return {'available': False, 'reason': 'The recorded state is not readable by this account; run as root to see it.'}
    report = audio_recovery.collect_status(root)
    return {'available': True, **{key: report[key] for key in RECOVERY_KEYS if key in report},
            'note': 'Last recorded state only; it does not prove the service is running.'}


def setup_mode(checks):
    """One of STATUS_HELP, from the boot-config, audio-devices and device-policy results."""
    boot = checks['boot-config']['evidence'].get('state')
    cards = checks['audio-devices']['evidence'].get('cards')
    if boot == 'missing':
        return 'setup_required'
    if boot in ('invalid', 'ownership'):
        return 'config_invalid'
    if boot is None or cards is None:
        return 'unknown'
    if not usb_dacs(cards):
        return 'dac_missing'
    complete = all(checks[name]['status'] == PASS for name in ('boot-config', 'audio-devices', 'device-policy'))
    return 'ready' if complete else 'configured'


def collect_status(host=None):
    host = host or Host()
    checks = {identifier: run_check(identifier, check, host, {}) for identifier, check in CHECKS
              if identifier in ('boot-config', 'audio-devices', 'device-policy')}
    mode = setup_mode(checks)
    state = checks['boot-config']['evidence'].get('state', 'unknown')
    dacs = usb_dacs(checks['audio-devices']['evidence'].get('cards'))
    explanation, steps = STATUS_HELP[mode]
    steps = list(steps)
    missing = [name for name, absent in (('boot_config', state == 'missing'), ('usb_dac', not dacs),
                                         ('device_policy', checks['device-policy']['evidence'].get('state') == 'missing')) if absent]
    if not dacs:
        steps.append('When you want sound, attach a USB DAC. ' + checks['audio-devices']['fix'])
    if mode == 'configured':
        steps += dict.fromkeys(item['fix'] for item in checks.values() if item['status'] != PASS)
    return {'mode': mode, 'explanation': explanation, 'next_steps': host.redact(steps),
            'setup': {'complete': mode == 'ready', 'missing': missing,
                      'dashboard_without_dac': 'garage-audio init --dashboard-only', 'docs': INSTALL_DOC},
            'boot_config': {'exists': state != 'missing', 'state': state},
            'usb_dac': {'present': bool(dacs), 'devices': host.redact([card['id'] for card in dacs])},
            'recovery': host.redact(recovery_status(host))}


def format_status(report):
    config, dac, recovery = report['boot_config'], report['usb_dac'], report['recovery']
    lines = [f"mode: {report['mode']}", f"  {report['explanation']}",
             f"boot configuration: {config['state']}",
             'USB DAC: ' + (', '.join(name or 'unnamed' for name in dac['devices']) if dac['present'] else 'not attached')]
    if recovery['available']:
        lines += [f"audio service (last recorded): {recovery['state']}", f"  {recovery['explanation']}",
                  f"  {recovery['restart_guidance']}"]
    else:
        lines.append(f"audio service: unknown. {recovery['reason']}")
    return '\n'.join(lines + ['next: ' + step for step in report['next_steps']])
