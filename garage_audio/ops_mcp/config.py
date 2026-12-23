"""Operator configuration: JSON file plus GARAGE_OPS_MCP_* environment overrides.

Everything site-specific (Music Assistant URL and credential file, CamillaDSP
address, supervisor unit and command, state directory, recovery root, log sources)
comes from here. Unknown keys are rejected so a typo cannot silently drop a
safety setting. Credentials are referenced by file path; their bytes are never
stored in the Config object's public projection or logged.
"""
import copy
import ipaddress
import json
import math
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

from ..audio_container import MAX_PLAY as PLAY_CAP_SECONDS  # 4 hours, enforced by the device worker; readback only
from .errors import ConfigError
from .safety import build_measure_policy, build_policy, cut_only

ENV_PREFIX = 'GARAGE_OPS_MCP_'
UNIT_PATTERN = re.compile(r'^[A-Za-z0-9@._:-]{1,128}\.service$')
CONTAINER_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')
LABEL_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')
CHANNELS = ('left', 'right', 'sub')
MAX_CONFIG_BYTES = 1048576


def default_state_dir():
    base = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local' / 'state')
    return str(Path(base) / 'garage-audio-ops-mcp')


DEFAULT = {
    # Owner decision: the agent can just make changes. Set any allow_* to false, or require_approval to
    # true, to tighten this server; the speaker-safety limits apply either way.
    'allow_write': True,
    'allow_playback': True,
    # true: audible measurements and DSP changes also need a root-held approval record
    # (scripts/approve-audio-change), and a DSP change is a trial that reverts unless confirmed.
    'require_approval': False,
    'state_dir': None,
    # Root-written approval records, used only with require_approval. Read by this server in legacy
    # mode; in worker mode the device worker checks its own read-only mount of the same directory.
    'approvals_dir': '/var/lib/garage-audio/approvals',
    # Worker mode: every DSP write and measurement signal goes through the dashboard's
    # /api/operations to the device worker. Set url to switch it on (loopback only).
    'worker': {'url': None, 'token_file': None, 'timeout_seconds': 20},
    'server': {'host': '127.0.0.1', 'port': 8766, 'token_file': None, 'allowed_hosts': []},
    'limits': {},
    'supervisor': {'unit': 'garage-audio-network.service',
                   'status_root': '/var/lib/garage-audio-network',
                   'systemctl': ['systemctl'], 'timeout_seconds': 90,
                   'min_action_interval_seconds': 120},
    'containers': {'docker': ['docker'], 'label': 'garage.audio.generation', 'names': []},
    'logs': {'journalctl': ['journalctl'], 'units': ['garage-audio-network.service'],
             'containers': [], 'max_lines': 200},
    'music_assistant': {'url': 'http://127.0.0.1:8095', 'token_file': None,
                        'timeout_seconds': 8, 'players': []},
    'camilladsp': {'host': '127.0.0.1', 'port': 1234, 'timeout_seconds': 5,
                   'channels': {'left': None, 'right': None, 'sub': None},
                   'backup_retention': 50},
    'room_correction': {'max_boost_db': 0.0, 'max_filters': 6, 'freq_min_hz': 25.0,
                        'freq_max_hz': 300.0, 'smoothing_octaves': 1 / 6,
                        'tilt_db_per_octave': 0.0, 'bass_shelf_db': 0.0, 'bass_shelf_hz': 100.0,
                        'tolerance_db': 1.0, 'sample_rate': 48000, 'history_retention': 200},
    'allow_measure': True,
    'measurement': {
        'backend': 'builtin',          # builtin | rew
        'capture': 'process',          # process | phone (design stub, not implemented)
        'sample_rate': 48000,
        'play_argv': None,             # e.g. ["pw-play", "--target", "<sink>", "{file}"]
        'record_argv': None,           # e.g. ["pw-record", "--target", "<mic>", "--channels", "{channels}", "{file}"]
        'sink_check_argv': None,       # optional read-only probe that exits 0 when the sink exists
        'list_devices_argv': [['arecord', '-l'], ['pw-record', '--list-targets']],
        'output_channels': 2,
        'channel_map': {'left': [0], 'right': [1], 'sub': [0, 1], 'sum': [0, 1]},
        'capture_channels': 1,
        'mic_channel': 0,
        # The measurement microphone (see docs/ops-mcp-measurement.md):
        #   kind                 "interface_input" (an analogue mic on an audio-interface input) or
        #                        "usb_calibrated" (a USB mic shipped with per-serial calibration files)
        #   require_calibration  null = true for usb_calibrated, false otherwise
        #   dbfs_at_94db_spl     capture level (dBFS RMS, as this server reports tone_dbfs) of 94 dB SPL
        #                        for a mic whose sensitivity factor is 0 dB; null = no SPL estimate
        #   max_spl_db           the level check stops stepping once the SPL estimate reaches this
        'mic': {'kind': 'interface_input', 'require_calibration': None, 'dbfs_at_94db_spl': None,
                'max_spl_db': 85.0},
        'loopback': None,              # {"output_channel": N, "capture_channel": M}
        'timing_reference': 'left',
        'require_owner_ready': True,
        'sweep_seconds': 6.0,
        'sweep_min_hz': 20.0,
        'sweep_max_hz': 20000.0,
        'target_snr_db': 35.0,
        'min_snr_db': 20.0,
        'smoothing': '1/48',
        'retention': 100,
        'limits': {},
        'rew': {'url': None, 'timeout_seconds': 60, 'protocol': {}},
        'plan': {'radius_m': 0.3, 'positions': 6},
        # Microphone calibration files (see docs/ops-mcp-measurement.md "Microphone calibration").
        'calibration': {
            'default_orientation': '90',    # mic pointing straight up (the plan default)
            'retention': 20,
            'import_dir': None,              # absolute directory the operator copies files into
            'max_import_bytes': 1048576,
            'timeout_seconds': 15,
            'max_download_bytes': 1048576,
            'min_fetch_interval_seconds': 30,
            'providers': {
                'minidsp': {'enabled': True},
                'url': {'enabled': False, 'allowed_hosts': []},
            },
        },
    },
}
HOST_NAME = re.compile(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]')
MEASURE_CHANNELS = ('left', 'right', 'sub', 'sum')
SMOOTHING = {'none': 0.0, '1/1': 1.0, '1/3': 1 / 3, '1/6': 1 / 6, '1/12': 1 / 12, '1/24': 1 / 24, '1/48': 1 / 48}
PLACEHOLDERS = ('{file}', '{rate}', '{channels}', '{seconds}')
# Playback must go into the stack's sink (PipeWire -> CamillaDSP), never to a raw ALSA device.
DIRECT_DAC = re.compile(r'(?i)hw:|plug:|default:card=|dmix|dsnoop|sysdefault|iec958|front:|surround\d|/dev/snd/'
                        r'|alsa_output\.')
# Raw ALSA PCM names written without a colon (``hw``, ``hw,0``, ``plughw``, ``front``, ``surround51`` ...).
# A -D/--device value that STARTS with one of these is refused; any other argv item (or option value after
# '=') that is exactly such a name, optionally followed by ':' or ',' and parameters, is refused too.
RAW_ALSA_PREFIXES = ('hw', 'plughw', 'plug', 'front', 'surround', 'iec958', 'dmix', 'dsnoop', 'sysdefault')
RAW_ALSA_NAME = re.compile(r'(?i)(?:plughw|hw|plug|front|surround\d*|iec958|dmix|dsnoop|sysdefault)(?:[:,].*)?')
# ALSA players that fall back to the ALSA default device (possibly the DAC) without an explicit -D/--device.
ALSA_PLAYERS = frozenset({'aplay', 'speaker-test'})
# measurement.list_devices_argv: read-only listing programs only, so the "local" tool can never play.
LISTERS = {
    'arecord': lambda a: a in (['-l'], ['-L'], ['--list-devices'], ['--list-pcms']),
    'pw-record': lambda a: a == ['--list-targets'],
    'pw-cli': lambda a: (1 <= len(a) <= 2 and a[0] in ('ls', 'list-objects', 'info', 'dump')
                         and all(not x.startswith('-') for x in a[1:])),
    'pw-dump': lambda a: len(a) <= 2 and all(x in ('-N', '--no-colors') or not x.startswith('-') for x in a),
    'pactl': lambda a: 1 <= len(a) <= 3 and a[0] in ('list', 'info'),
    'wpctl': lambda a: 1 <= len(a) <= 2 and a[0] in ('status', 'inspect'),
}
# A lister's argv[0] is either the bare program name (resolved on the server's PATH) or exactly
# <dir>/<name> for one of these system bin directories; any other path (/opt/x/arecord, ./arecord,
# /usr/bin/../tmp/arecord) is refused even when its basename is allowlisted.
LISTER_DIRS = ('/usr/bin', '/bin', '/usr/local/bin')


def _lister_name(program):
    """The allowlisted lister that ``program`` (argv[0]) names, or None."""
    if '/' not in program:
        return program if program in LISTERS else None
    directory, _sep, name = program.rpartition('/')
    return name if directory in LISTER_DIRS and name in LISTERS else None


def _raw_alsa_device(argv):
    """The first argv item naming a raw ALSA device without a colon (see RAW_ALSA_NAME), or None."""
    device = _alsa_device(argv[1:])
    if device and device.startswith(RAW_ALSA_PREFIXES):
        return device
    for item in argv[1:]:
        value = item.split('=', 1)[1] if item.startswith('-') and '=' in item else item
        if item.startswith('-D') and len(item) > 2 and not item.startswith('--'):
            value = item[2:]
        if RAW_ALSA_NAME.fullmatch(value.strip()):
            return value
    return None
SAMPLE_RATES = (44100, 48000, 88200, 96000)
_PLACEHOLDER = re.compile(r'\{[^{}]*\}')
SHELLS = frozenset({'sh', 'bash', 'dash', 'zsh', 'ksh', 'fish', 'csh', 'tcsh', 'busybox', 'env', 'sudo', 'doas',
                    'su', 'xargs', 'nohup', 'setsid', 'ssh'})


def _template(name, value, required=('{file}',)):
    """A measurement argv template: no shell, only known placeholders, required ones present."""
    if (not isinstance(value, list) or not 1 <= len(value) <= 16
            or not all(isinstance(v, str) and v and '\x00' not in v and len(v) <= 256 for v in value)):
        raise ConfigError(f'{name} must be a non-empty argv list of strings (no shell)')
    if os.path.basename(value[0]) in SHELLS:
        raise ConfigError(f'{name} must run the player/recorder directly, not through a shell, env or sudo')
    joined = '\n'.join(value)
    unknown = sorted(set(_PLACEHOLDER.findall(joined)) - set(PLACEHOLDERS))
    if unknown:
        raise ConfigError(f'{name} uses unknown placeholder(s) {unknown}; allowed: {list(PLACEHOLDERS)}')
    for item in required:
        if item not in joined:
            raise ConfigError(f'{name} must contain {item}')
    return list(value)


def _alsa_device(args):
    """The -D/--device value of an ALSA player argv (None when absent)."""
    for i, a in enumerate(args):
        if a in ('-D', '--device'):
            return args[i + 1].strip().lower() if i + 1 < len(args) else ''
        if a.startswith('--device='):
            return a[len('--device='):].strip().lower()
        if a.startswith('-D'):
            return a[2:].strip().lower()
    return None


def _int(name, value, low, high):
    return _number(name, value, low, high, integer=True)


MAX_CAPTURE_CHANNELS = 32
MIC_KINDS = ('usb_calibrated', 'interface_input')
WORKER_OUTPUT_CHANNELS = 3   # the worker's stimulus inputs: logical left, right, sub
WORKER_CHANNEL_MAP = {'left': [0], 'right': [1], 'sub': [2], 'sum': [0, 1, 2]}


def _measurement(data, policy, worker_mode=False):
    """Validated measurement section (see docs/ops-mcp-measurement.md)."""
    m = data
    if worker_mode:
        # The device worker plays the signal: its three logical inputs are the only outputs there are.
        if m['backend'] != 'builtin':
            raise ConfigError('measurement.backend must be "builtin" in worker mode (worker.url set): only the '
                              'device worker plays measurement signals')
        if m['loopback'] is not None:
            raise ConfigError('measurement.loopback is not available in worker mode (worker.url set): the worker '
                              'has no spare routed output; timing uses the acoustic reference')
        m = {**m, 'output_channels': WORKER_OUTPUT_CHANNELS, 'channel_map': copy.deepcopy(WORKER_CHANNEL_MAP)}
    out = {}
    if m['backend'] not in ('builtin', 'rew'):
        raise ConfigError('measurement.backend must be "builtin" or "rew"')
    if m['capture'] not in ('process', 'phone'):
        raise ConfigError('measurement.capture must be "process" or "phone"')
    out['backend'], out['capture'] = m['backend'], m['capture']
    if m['sample_rate'] not in SAMPLE_RATES or isinstance(m['sample_rate'], bool):
        raise ConfigError(f'measurement.sample_rate must be one of {list(SAMPLE_RATES)}')
    out['sample_rate'] = m['sample_rate']
    out['play_argv'] = None
    if m['play_argv'] is not None:
        argv = _template('measurement.play_argv', m['play_argv'])
        if any(DIRECT_DAC.search(item) for item in argv) or _raw_alsa_device(argv) is not None:
            raise ConfigError('measurement.play_argv must target the stack sink that feeds CamillaDSP, never a raw '
                              'ALSA/DAC device (hw, plughw, plug, front, surround*, iec958, dmix, dsnoop, sysdefault '
                              'with or without ":"/",", default:CARD=, /dev/snd, alsa_output.*): the supervisor owns '
                              'the DAC and the DSP limits must apply to measurement signals')
        if os.path.basename(argv[0]) in ALSA_PLAYERS and _alsa_device(argv[1:]) in (None, '', 'default'):
            raise ConfigError('measurement.play_argv runs an ALSA player without an explicit device (-D): it would '
                              'play to the ALSA default, which may be the DAC. Name the stack sink explicitly '
                              '(e.g. -D pipewire) or use pw-play --target <stack sink>.')
        out['play_argv'] = argv
    out['record_argv'] = None if m['record_argv'] is None else _template('measurement.record_argv', m['record_argv'])
    out['sink_check_argv'] = (None if m['sink_check_argv'] is None
                              else _template('measurement.sink_check_argv', m['sink_check_argv'], required=()))
    lists = m['list_devices_argv']
    if not isinstance(lists, list) or len(lists) > 4:
        raise ConfigError('measurement.list_devices_argv must be a list of at most 4 argv lists')
    out['list_devices_argv'] = [_argv('measurement.list_devices_argv[]', item) for item in lists]
    for item in out['list_devices_argv']:
        name = _lister_name(item[0])
        if name is None or not LISTERS[name](item[1:]):
            raise ConfigError('measurement.list_devices_argv entries must be read-only device listings (arecord '
                              '-l/-L, pw-record --list-targets, pw-cli ls/list-objects/info/dump, pw-dump, pactl '
                              'list/info, wpctl status/inspect), run by bare name or from /usr/bin, /bin or '
                              '/usr/local/bin', argv=item[:3])
    out['output_channels'] = _int('measurement.output_channels', m['output_channels'], 1, 8)
    # Up to 32, so the raw multi-channel capture of an audio interface can be recorded as it is and
    # mic_channel picks the input the microphone is on.
    out['capture_channels'] = _int('measurement.capture_channels', m['capture_channels'], 1, MAX_CAPTURE_CHANNELS)
    out['mic_channel'] = _int('measurement.mic_channel', m['mic_channel'], 0, out['capture_channels'] - 1)
    cmap = m['channel_map']
    if not isinstance(cmap, dict) or not cmap or set(cmap) - set(MEASURE_CHANNELS):
        raise ConfigError(f'measurement.channel_map keys must be among {list(MEASURE_CHANNELS)}')
    out['channel_map'] = {}
    for key, value in cmap.items():
        if (not isinstance(value, list) or not value
                or not all(type(v) is int and 0 <= v < out['output_channels'] for v in value)
                or len(set(value)) != len(value)):
            raise ConfigError(f'measurement.channel_map.{key} must be a non-empty list of distinct output '
                              f'channel indexes below {out["output_channels"]}')
        out['channel_map'][key] = list(value)
    loop = m['loopback']
    out['loopback'] = None
    if loop is not None:
        if not isinstance(loop, dict) or set(loop) != {'output_channel', 'capture_channel'}:
            raise ConfigError('measurement.loopback must be null or {"output_channel": N, "capture_channel": M}')
        lo = _int('measurement.loopback.output_channel', loop['output_channel'], 0, out['output_channels'] - 1)
        lc = _int('measurement.loopback.capture_channel', loop['capture_channel'], 0, out['capture_channels'] - 1)
        if lc == out['mic_channel']:
            raise ConfigError('measurement.loopback.capture_channel must differ from mic_channel')
        if any(lo in chans for chans in out['channel_map'].values()):
            raise ConfigError('measurement.loopback.output_channel must not be a speaker channel in channel_map')
        out['loopback'] = {'output_channel': lo, 'capture_channel': lc}
    cmap_out = out['channel_map']
    sub_only = set(cmap_out.get('sub', ())) - set(cmap_out.get('left', ())) - set(cmap_out.get('right', ()))
    ref = m['timing_reference']
    if not isinstance(ref, str) or ref not in cmap_out or ref == 'sub' or set(cmap_out[ref]) & sub_only:
        raise ConfigError('measurement.timing_reference must be a full-range channel present in channel_map '
                          '(not the sub, and not a channel that includes a sub-only output)')
    out['timing_reference'] = m['timing_reference']
    if type(m['require_owner_ready']) is not bool:
        raise ConfigError('measurement.require_owner_ready must be true or false')
    out['require_owner_ready'] = m['require_owner_ready']
    out['sweep_seconds'] = _number('measurement.sweep_seconds', m['sweep_seconds'], 0.5, policy.sweep_seconds_max)
    out['sweep_min_hz'] = _number('measurement.sweep_min_hz', m['sweep_min_hz'], policy.sweep_min_hz, 1000)
    out['sweep_max_hz'] = _number('measurement.sweep_max_hz', m['sweep_max_hz'], 1000,
                                  min(policy.sweep_max_hz, 0.48 * out['sample_rate']))
    if out['sweep_min_hz'] * 4 > out['sweep_max_hz']:
        raise ConfigError('measurement sweep range must span at least two octaves')
    out['target_snr_db'] = _number('measurement.target_snr_db', m['target_snr_db'], 10, 80)
    out['min_snr_db'] = _number('measurement.min_snr_db', m['min_snr_db'], 6, out['target_snr_db'])
    if not isinstance(m['smoothing'], str) or m['smoothing'] not in SMOOTHING:
        raise ConfigError(f'measurement.smoothing must be one of {list(SMOOTHING)}')
    out['smoothing'] = m['smoothing']
    out['retention'] = _int('measurement.retention', m['retention'], 1, 1000)
    rew = m['rew']
    url = rew['url']
    if url is not None:
        parts = _split_url(url)
        if (parts is None or parts.scheme not in ('http', 'https') or not parts.hostname or parts.username
                or parts.password or parts.query or parts.fragment or parts.path not in ('', '/')):
            raise ConfigError('measurement.rew.url must be http(s)://host[:port] without credentials, path or query')
        url = url.rstrip('/')
    if out['backend'] == 'rew' and url is None:
        raise ConfigError('measurement.backend "rew" needs measurement.rew.url')
    from .measure_rew import validate_protocol  # stdlib-only module
    try:
        protocol = validate_protocol(rew['protocol'])
    except ValueError as error:
        raise ConfigError(str(error)) from None
    out['rew'] = {'url': url, 'timeout_seconds': _number('measurement.rew.timeout_seconds',
                                                          rew['timeout_seconds'], 5, 300),
                  'protocol': protocol}
    plan = m['plan']
    out['plan'] = {'radius_m': _number('measurement.plan.radius_m', plan['radius_m'], 0.1, 1.0),
                   'positions': _int('measurement.plan.positions', plan['positions'], 4, 8)}
    out['calibration'] = _calibration(m['calibration'])
    out['mic'] = _mic(m['mic'])
    return out


def _mic(mic):
    name = 'measurement.mic'
    if mic['kind'] not in MIC_KINDS:
        raise ConfigError(f'{name}.kind must be one of {list(MIC_KINDS)}')
    require = mic['require_calibration']
    if require is None:
        require = mic['kind'] == 'usb_calibrated'
    reference = mic['dbfs_at_94db_spl']
    if reference is not None:
        reference = _number(f'{name}.dbfs_at_94db_spl', reference, -80, 0)
    return {'kind': mic['kind'], 'require_calibration': _bool(f'{name}.require_calibration', require),
            'dbfs_at_94db_spl': reference,
            'max_spl_db': _number(f'{name}.max_spl_db', mic['max_spl_db'], 60, 100)}


def _bool(name, value):
    if not isinstance(value, bool):
        raise ConfigError(f'{name} must be true or false')
    return value


def _calibration(c):
    name = 'measurement.calibration'
    if c['default_orientation'] not in ('0', '90'):
        raise ConfigError(f'{name}.default_orientation must be "0" or "90"')
    import_dir = _optional_path(f'{name}.import_dir', c['import_dir'])
    if import_dir is not None and not import_dir.startswith('/'):
        raise ConfigError(f'{name}.import_dir must be an absolute path')
    providers = c['providers']
    minidsp, url = providers['minidsp'], providers['url']
    hosts = url['allowed_hosts']
    if not isinstance(hosts, list) or len(hosts) > 16:
        raise ConfigError(f'{name}.providers.url.allowed_hosts must be a list of at most 16 host names')
    clean = []
    for host in hosts:
        if not isinstance(host, str) or not HOST_NAME.fullmatch(host.lower().rstrip('.')):
            raise ConfigError(f'{name}.providers.url.allowed_hosts entries must be DNS host names (no IP '
                              'addresses, ports, schemes or wildcards)')
        clean.append(host.lower().rstrip('.'))
    url_enabled = _bool(f'{name}.providers.url.enabled', url['enabled'])
    if url_enabled and not clean:
        raise ConfigError(f'{name}.providers.url.enabled needs a non-empty allowed_hosts list')
    return {'default_orientation': c['default_orientation'],
            'retention': _int(f'{name}.retention', c['retention'], 5, 200),
            'import_dir': import_dir,
            'max_import_bytes': _int(f'{name}.max_import_bytes', c['max_import_bytes'], 1024, 4 * 1048576),
            'timeout_seconds': _number(f'{name}.timeout_seconds', c['timeout_seconds'], 2, 60),
            'max_download_bytes': _int(f'{name}.max_download_bytes', c['max_download_bytes'], 1024, 4 * 1048576),
            'min_fetch_interval_seconds': _number(f'{name}.min_fetch_interval_seconds',
                                                  c['min_fetch_interval_seconds'], 5, 86400),
            'providers': {'minidsp': {'enabled': _bool(f'{name}.providers.minidsp.enabled', minidsp['enabled'])},
                          'url': {'enabled': url_enabled, 'allowed_hosts': clean}}}


ENV = {
    'ALLOW_WRITE': ('allow_write',), 'ALLOW_PLAYBACK': ('allow_playback',), 'ALLOW_MEASURE': ('allow_measure',),
    'REQUIRE_APPROVAL': ('require_approval',),
    'STATE_DIR': ('state_dir',), 'HOST': ('server', 'host'), 'PORT': ('server', 'port'),
    'TOKEN_FILE': ('server', 'token_file'),
    'WORKER_URL': ('worker', 'url'), 'WORKER_TOKEN_FILE': ('worker', 'token_file'),
    'APPROVALS_DIR': ('approvals_dir',),
    'MA_URL': ('music_assistant', 'url'), 'MA_TOKEN_FILE': ('music_assistant', 'token_file'),
    'CAMILLA_HOST': ('camilladsp', 'host'), 'CAMILLA_PORT': ('camilladsp', 'port'),
    'SUPERVISOR_UNIT': ('supervisor', 'unit'), 'RECOVERY_ROOT': ('supervisor', 'status_root'),
}
INT_FIELDS = {('server', 'port'), ('camilladsp', 'port')}
PORT_TEXT = re.compile(r'[0-9]{1,5}')
BOOL_FIELDS = {('allow_write',), ('allow_playback',), ('allow_measure',), ('require_approval',)}


def _merge(base, override, path=()):
    if not isinstance(override, dict):
        raise ConfigError(f"{'.'.join(path) or 'configuration'} must be an object")
    result = copy.deepcopy(base)
    for key, value in override.items():
        here = path + (key,)
        if key not in base:
            name = '.'.join(here)
            # A key with control characters is shown escaped and shortened, so the message stays one line.
            raise ConfigError(f'unknown configuration key {name if name.isprintable() else json.dumps(name[:128])}')
        if key in ('limits', 'channels', 'channel_map', 'protocol') or not isinstance(base[key], dict):
            result[key] = copy.deepcopy(value) if key != 'channels' else {**base[key], **(value if isinstance(value, dict) else {'_': value})}
        else:
            result[key] = _merge(base[key], value, here)
    return result


def _parse_bool(name, text):
    lowered = text.strip().lower()
    if lowered in ('1', 'true', 'yes', 'on'):
        return True
    if lowered in ('0', 'false', 'no', 'off', ''):
        return False
    raise ConfigError(f'{name} must be true or false')


def _apply_env(data, environ):
    for suffix, path in ENV.items():
        name = ENV_PREFIX + suffix
        if name not in environ:
            continue
        raw = environ[name]
        if path in BOOL_FIELDS:
            value = _parse_bool(name, raw)
        elif path in INT_FIELDS:
            text = raw.strip()
            if not PORT_TEXT.fullmatch(text):   # int() alone also takes "1_000", "+1" and non-ASCII digits
                raise ConfigError(f'{name} must be an integer of 1 to 5 ASCII digits')
            value = int(text)
        else:
            value = raw
        target = data
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    return data


def _argv(name, value):
    if (not isinstance(value, list) or not 1 <= len(value) <= 8
            or not all(isinstance(v, str) and v and '\x00' not in v and len(v) <= 256 for v in value)):
        raise ConfigError(f'{name} must be a non-empty argv list of strings (no shell)')
    return list(value)


def _number(name, value, low, high, integer=False):
    if isinstance(value, bool) or (integer and type(value) is not int) or type(value) not in (int, float):
        raise ConfigError(f'{name} must be a {"integer" if integer else "number"}')
    if not low <= value <= high:
        raise ConfigError(f'{name} must be between {low} and {high}')
    return value


def _optional_path(name, value):
    if value is None or value == '':
        return None
    if not isinstance(value, str) or '\x00' in value:
        raise ConfigError(f'{name} must be a path string')
    return value


def _split_url(value):
    """urlsplit(value), or None when it is not a string, cannot be parsed or has an impossible port."""
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value)
        return None if parts.port == 0 else parts   # .port raises above 65535
    except ValueError:
        return None


def _worker_url(value):
    """None, or http://127.0.0.1:<port> / http://localhost:<port> (the rule of mcp_server.Adapter)."""
    if value is None or value == '':
        return None
    parts = _split_url(value)
    if (parts is None or parts.scheme != 'http' or parts.hostname not in ('127.0.0.1', 'localhost') or not parts.port
            or parts.path or parts.query or parts.fragment or parts.username or parts.password):
        raise ConfigError('worker.url must be http://127.0.0.1:<port> or http://localhost:<port> (the dashboard on '
                          'loopback), without path, query or credentials')
    return value


def _validate_url(value):
    if not isinstance(value, str):
        raise ConfigError('music_assistant.url must be a string')
    parts = _split_url(value)
    if (parts is None or parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment or parts.path not in ('', '/')):
        raise ConfigError('music_assistant.url must be http(s)://host[:port] without credentials, path or query')
    return value.rstrip('/')


def is_loopback(host):
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Config:
    """Validated effective configuration."""

    def __init__(self, data, source=None):
        self.source = source
        self.allow_write = data['allow_write']
        self.allow_playback = data['allow_playback']
        self.allow_measure = data['allow_measure']
        self.require_approval = data['require_approval']
        for key in ('allow_write', 'allow_playback', 'allow_measure', 'require_approval'):
            if type(data[key]) is not bool:
                raise ConfigError(f'{key} must be true or false')
        self.state_dir = Path(_optional_path('state_dir', data['state_dir']) or default_state_dir())
        server = data['server']
        if not isinstance(server['host'], str) or not server['host']:
            raise ConfigError('server.host must be a host name or address')
        self.host = server['host']
        self.port = _number('server.port', server['port'], 1, 65535, integer=True)
        self.token_file = _optional_path('server.token_file', server['token_file'])
        hosts = server['allowed_hosts']
        if not isinstance(hosts, list) or not all(isinstance(h, str) and h and len(h) <= 255 for h in hosts):
            raise ConfigError('server.allowed_hosts must be a list of host[:port] strings')
        self.allowed_hosts = list(hosts)
        self.policy = build_policy(data['limits'])
        approvals = _optional_path('approvals_dir', data['approvals_dir'])
        if approvals is None or not approvals.startswith('/'):
            raise ConfigError('approvals_dir must be an absolute path')
        self.approvals_dir = Path(approvals)
        worker = data['worker']
        self.worker_url = _worker_url(worker['url'])
        self.worker_token_file = _optional_path('worker.token_file', worker['token_file'])
        self.worker_timeout = _number('worker.timeout_seconds', worker['timeout_seconds'], 1, 60)
        if self.worker_url and not self.worker_token_file:
            raise ConfigError('worker.url needs worker.token_file (the dashboard automation token, chmod 600)')
        # Worker mode: the device worker is the only DSP writer and the only measurement sound source.
        self.worker_mode = self.worker_url is not None

        sup = data['supervisor']
        if not isinstance(sup['unit'], str) or not UNIT_PATTERN.fullmatch(sup['unit']):
            raise ConfigError('supervisor.unit must be a systemd .service unit name')
        self.unit = sup['unit']
        self.status_root = Path(_optional_path('supervisor.status_root', sup['status_root']) or '/nonexistent')
        self.systemctl = _argv('supervisor.systemctl', sup['systemctl'])
        self.supervisor_timeout = _number('supervisor.timeout_seconds', sup['timeout_seconds'], 1, 600)
        self.min_action_interval = _number('supervisor.min_action_interval_seconds',
                                           sup['min_action_interval_seconds'], 0, 86400)

        cont = data['containers']
        self.docker = _argv('containers.docker', cont['docker'])
        if cont['label'] is not None and (not isinstance(cont['label'], str) or not LABEL_PATTERN.fullmatch(cont['label'])):
            raise ConfigError('containers.label must be a label key or null')
        self.container_label = cont['label']
        self.container_names = self._names('containers.names', cont['names'])

        logs = data['logs']
        self.journalctl = _argv('logs.journalctl', logs['journalctl'])
        units = logs['units']
        if not isinstance(units, list) or not all(isinstance(u, str) and UNIT_PATTERN.fullmatch(u) for u in units):
            raise ConfigError('logs.units must be a list of .service unit names')
        self.log_units = list(units)
        self.log_containers = self._names('logs.containers', logs['containers'])
        self.max_log_lines = _number('logs.max_lines', logs['max_lines'], 1, 2000, integer=True)

        ma = data['music_assistant']
        self.ma_url = _validate_url(ma['url'])
        self.ma_token_file = _optional_path('music_assistant.token_file', ma['token_file'])
        self.ma_timeout = _number('music_assistant.timeout_seconds', ma['timeout_seconds'], 1, 60)
        players = ma['players']
        if not isinstance(players, list) or not all(isinstance(p, str) and 0 < len(p) <= 256 for p in players):
            raise ConfigError('music_assistant.players must be a list of player ids')
        self.ma_players = list(players)

        dsp = data['camilladsp']
        if not isinstance(dsp['host'], str) or not dsp['host']:
            raise ConfigError('camilladsp.host must be a host name or address')
        self.camilla_host = dsp['host']
        self.camilla_port = _number('camilladsp.port', dsp['port'], 1, 65535, integer=True)
        self.camilla_timeout = _number('camilladsp.timeout_seconds', dsp['timeout_seconds'], 1, 60)
        channels = dsp['channels']
        if set(channels) - set(CHANNELS):
            raise ConfigError('camilladsp.channels accepts only left, right and sub')
        self.channels = {}
        for name in CHANNELS:
            value = channels.get(name)
            if value is not None:
                _number(f'camilladsp.channels.{name}', value, 0, 63, integer=True)
            self.channels[name] = value
        used = [v for v in self.channels.values() if v is not None]
        if len(set(used)) != len(used):
            raise ConfigError('camilladsp.channels must map to distinct pipeline channels')
        self.backup_retention = _number('camilladsp.backup_retention', dsp['backup_retention'], 5, 1000, integer=True)

        room = data['room_correction']
        self.room = {
            'max_boost_db': _number('room_correction.max_boost_db', room['max_boost_db'], 0, self.policy.max_boost_db),
            'max_filters': _number('room_correction.max_filters', room['max_filters'], 1,
                                   self.policy.max_filters_per_channel, integer=True),
            'freq_min_hz': _number('room_correction.freq_min_hz', room['freq_min_hz'],
                                   self.policy.freq_min_hz, self.policy.freq_max_hz),
            'freq_max_hz': _number('room_correction.freq_max_hz', room['freq_max_hz'],
                                   self.policy.freq_min_hz, self.policy.freq_max_hz),
            'smoothing_octaves': _number('room_correction.smoothing_octaves', room['smoothing_octaves'], 0, 1),
            'tilt_db_per_octave': _number('room_correction.tilt_db_per_octave', room['tilt_db_per_octave'], -3, 3),
            'bass_shelf_db': _number('room_correction.bass_shelf_db', room['bass_shelf_db'], -12, 12),
            'bass_shelf_hz': _number('room_correction.bass_shelf_hz', room['bass_shelf_hz'], 20, 500),
            'tolerance_db': _number('room_correction.tolerance_db', room['tolerance_db'], 0.1, 10),
            'sample_rate': _number('room_correction.sample_rate', room['sample_rate'], 8000, 384000, integer=True),
            'history_retention': _number('room_correction.history_retention', room['history_retention'], 1, 5000, integer=True),
        }
        if self.room['freq_min_hz'] >= self.room['freq_max_hz']:
            raise ConfigError('room_correction.freq_min_hz must be below freq_max_hz')
        # Without a human approval every DSP change is cut-only: a configured boost allowance counts
        # only together with require_approval. public() shows the limits that are really in force.
        if not self.require_approval:
            self.policy = cut_only(self.policy)
            self.room['max_boost_db'] = 0.0
        if not isinstance(data['measurement'], dict):
            raise ConfigError('measurement must be an object')
        self.measure_policy = build_measure_policy(data['measurement']['limits'])
        self.measurement = _measurement(data['measurement'], self.measure_policy, self.worker_mode)

    @staticmethod
    def _names(label, value):
        if not isinstance(value, list) or not all(isinstance(n, str) and CONTAINER_PATTERN.fullmatch(n) for n in value):
            raise ConfigError(f'{label} must be a list of container names')
        return list(value)

    def loopback_only(self):
        return is_loopback(self.host)

    def public(self):
        """Effective configuration for display: paths are shown, credential bytes never exist here."""
        return {
            'source': str(self.source) if self.source else None,
            'allow_write': self.allow_write, 'allow_playback': self.allow_playback,
            'require_approval': self.require_approval, 'play_cap_seconds': PLAY_CAP_SECONDS,
            'state_dir': str(self.state_dir),
            'mode': 'worker' if self.worker_mode else 'legacy',
            'approvals_dir': str(self.approvals_dir),
            'worker': {'url': self.worker_url, 'token_file_configured': bool(self.worker_token_file),
                       'timeout_seconds': self.worker_timeout},
            'server': {'host': self.host, 'port': self.port, 'token_file_configured': bool(self.token_file),
                       'allowed_hosts': self.allowed_hosts, 'loopback_only': self.loopback_only()},
            'limits': self.policy.as_dict(),
            'supervisor': {'unit': self.unit, 'status_root': str(self.status_root), 'systemctl': self.systemctl,
                           'timeout_seconds': self.supervisor_timeout,
                           'min_action_interval_seconds': self.min_action_interval},
            'containers': {'docker': self.docker, 'label': self.container_label, 'names': self.container_names},
            'logs': {'units': self.log_units, 'containers': self.log_containers, 'max_lines': self.max_log_lines},
            'music_assistant': {'url': self.ma_url, 'token_file_configured': bool(self.ma_token_file),
                                'players': self.ma_players},
            'camilladsp': {'host': self.camilla_host, 'port': self.camilla_port, 'channels': self.channels,
                           'backup_retention': self.backup_retention},
            'room_correction': dict(self.room),
            'allow_measure': self.allow_measure,
            'measurement': {**copy.deepcopy(self.measurement), 'limits': self.measure_policy.as_dict()},
        }


def _unique_keys(pairs):
    """json object hook: a repeated key is refused, because the last one would silently win."""
    value = {}
    for key, item in pairs:
        if key in value and not key.startswith('_comment'):
            # Escaped and shortened: the message stays one printable line whatever the file holds.
            raise ConfigError(f'configuration file repeats the key {json.dumps(key[:64])}')
        value[key] = item
    return value


def _refuse_constant(_name):
    raise ConfigError('configuration file must not contain NaN or Infinity')


def _finite(kind):
    """json number hook: refuse a literal beyond the float range (1e999 would silently become Infinity)."""
    def parse(literal):
        value = kind(literal)
        try:
            finite = math.isfinite(value)
        except OverflowError:   # an integer too large for a float
            finite = False
        if not finite:
            raise ConfigError('configuration file contains a number that is too large')
        return value
    return parse


def _nonblocking(path, flags):
    """open() opener: a FIFO opens at once, so the regular-file check can refuse it instead of hanging."""
    return os.open(path, flags | os.O_NONBLOCK)


def _read_config_file(path):
    """The parsed JSON value of a configuration file. Messages never include file values."""
    try:
        with open(path, 'rb', opener=_nonblocking) as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ConfigError('configuration file must be a regular file', path=str(path))
            raw = handle.read(MAX_CONFIG_BYTES + 1)
    except (OSError, ValueError):  # ValueError: a NUL byte in the path
        raise ConfigError('configuration file cannot be read', path=str(path)) from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise ConfigError(f'configuration file is larger than {MAX_CONFIG_BYTES} bytes', path=str(path))
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise ConfigError('configuration file is not UTF-8 text', path=str(path)) from None
    try:
        return json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_refuse_constant,
                          parse_float=_finite(float), parse_int=_finite(int))
    except ConfigError as error:
        raise ConfigError(error.message, path=str(path)) from None
    except ValueError:
        raise ConfigError('configuration file is not valid JSON', path=str(path)) from None


def load_config(path=None, environ=None):
    """Load configuration from ``path`` (or GARAGE_OPS_MCP_CONFIG) and apply env overrides."""
    environ = os.environ if environ is None else environ
    path = path or environ.get(ENV_PREFIX + 'CONFIG')
    data = copy.deepcopy(DEFAULT)
    if path:
        try:
            value = _read_config_file(path)
            if isinstance(value, dict):
                value = {k: v for k, v in value.items() if not k.startswith('_comment')}
            data = _merge(data, value)
        except RecursionError:  # the parser allows deeper nesting than the copy in _merge does
            raise ConfigError('configuration file is nested too deeply', path=str(path)) from None
    data = _apply_env(data, environ)
    return Config(data, source=path)


def read_private_secret(path, label):
    """Read a credential from a private regular file owned by this user (mode 0600-style).

    Mirrors the repository's ``application.private_token`` convention. Errors never
    include the file contents.
    """
    try:
        # O_NONBLOCK: a FIFO opens at once and the regular-file check below refuses it.
        handle = open(path, encoding='utf-8', errors='strict',
                      opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK))
    except (OSError, ValueError):  # ValueError: a path that cannot be encoded
        raise ConfigError(f'{label} file cannot be opened (missing, symlink or unreadable)') from None
    with handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ConfigError(f'{label} file must be a regular file owned by this user with no group/other permissions (chmod 600)')
        if info.st_size > 8192:
            raise ConfigError(f'{label} file is too large')
        try:
            value = handle.read(8193).strip()
        except UnicodeError:
            raise ConfigError(f'{label} file is not text') from None
    return value


def _valid_token(value):
    return isinstance(value, str) and 32 <= len(value) <= 4096 and value.isascii() and value.isprintable() and not any(c.isspace() for c in value)


def bearer_token(path, literal=None):
    """An HTTP bearer token from a private file (preferred) or a literal value. None if neither is set."""
    if path:
        token = read_private_secret(path, 'server token')
    elif literal:
        token = literal.strip()
    else:
        return None
    if not _valid_token(token):
        raise ConfigError('server token must be 32-4096 printable ASCII characters without whitespace')
    return token


def load_bearer_token(config, environ=None):
    """HTTP bearer token: token file (preferred) or GARAGE_OPS_MCP_TOKEN. None if unset."""
    environ = os.environ if environ is None else environ
    return bearer_token(config.token_file, environ.get(ENV_PREFIX + 'TOKEN'))
