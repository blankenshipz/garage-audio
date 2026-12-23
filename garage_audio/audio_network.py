"""Narrow host-operator owned Docker namespace/DHCP bootstrap (not a web helper).

This implementation exposes management only, with all dynamic pairing ports closed.
Real receiver listener ownership qualification must precede production admission.
"""
import ipaddress
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid
import threading
import fcntl
import stat
from .host_config import carrier_network, validate_carrier_image, validate_interface, validate_mac


def docker(*args, timeout=4):
    return subprocess.check_output(['docker', *args], text=True, timeout=timeout)


# Independent guard liveness. The guard writes guard-heartbeat.json once per full
# ownership pass; the owner-side watcher revokes the generation when it is stale.
# A guard that has EXITED is revoked immediately. A guard that is alive but late
# (host memory/swap/CPU pressure) is tolerated for this many seconds, after which
# it is classified as a recoverable stall (see audio_recovery.recoverable).
HEARTBEAT_TOLERANCE_ENV = 'GARAGE_AUDIO_GUARD_HEARTBEAT_TOLERANCE'
HEARTBEAT_TOLERANCE_DEFAULT = 12.0
STALL_KIND = 'guard_heartbeat_stall'
# A bounded subprocess call made by the lifecycle driver itself timed out while the guard was
# alive and nothing was classified or revoked (host pressure). Recorded write-once by the driver
# BEFORE teardown; retried only by the bounded Supervisor (see audio_recovery.classify_failure).
DRIVER_TIMEOUT_KIND = 'driver_timeout'
# Guard-decided DHCP lease classifications (the carrier's own lease, before any revocation):
# the lease is gone (deconfig/leasefail/nak or expired) or was re-bound to another address.
# Retried only by the Supervisor after audio_recovery.verify_closed proves the guard's own stop.
DHCP_LEASE_LOST_KIND = 'dhcp_lease_lost'
DHCP_ADDRESS_CHANGED_KIND = 'dhcp_address_changed'
# Also write-once (see write_guard_failure): they never replace a stall, driver timeout or terminal.
LEASE_KINDS = (DHCP_LEASE_LOST_KIND, DHCP_ADDRESS_CHANGED_KIND)
# Owner-decided classifications: written complete-or-nothing and never over an existing one.
WRITE_ONCE_KINDS = (STALL_KIND, DRIVER_TIMEOUT_KIND)
# Kernel OOM-killer bias for every container this module creates (the compose overlays use the
# same value). Strongly protected, deliberately not -1000: a leaking container must remain
# killable. The owner unit's OOMScoreAdjust= does not reach containers (they run in Docker's
# own scopes) and the Docker daemon's own score is not inherited by them.
CONTAINER_OOM_SCORE_ADJ = -800
GUARD_INSPECT_TIMEOUT = 6  # seconds for the one batched `docker inspect` per guard pass
GUARD_NS_TIMEOUT = 2  # seconds for the guard's namespace address probe (nsenter) per pass
# The minimum may never be below one worst-case SUCCESSFUL pass (inspect + nsenter = 8 s)
# plus scheduling margin, or a healthy but slow pass would be classified as a stall.
HEARTBEAT_TOLERANCE_MIN = 10.0
HEARTBEAT_TOLERANCE_MAX = 300.0
GUARD_TERMINATE_WAIT = 2
GUARD_KILL_WAIT = 3
# How long the lifecycle driver waits for the watcher's final guard classification
# before it classifies failure itself (then terminal, fail-closed).
GUARD_VERDICT_MARGIN = 2
GUARD_VERDICT_WAIT = GUARD_TERMINATE_WAIT + GUARD_KILL_WAIT + GUARD_VERDICT_MARGIN
# How long the driver waits for a guard that classified a lease failure to finish its own
# revocation and exit, before teardown (which would otherwise signal it mid-revoke).
LEASE_GUARD_EXIT_WAIT = 30
# Carrier.close(): (docker stop, docker inspect) timeouts of each try to stop the generation. A
# retry starts, and its Docker calls run, only within the total budget, counted from the start of
# close(); that keeps the retries inside the unit's TimeoutStopSec. The first try is not cut
# short: every owned container always gets one bounded stop.
CLOSE_TIMEOUTS = ((5, 4), (10, 8), (15, 12))
CLOSE_BUDGET = 25
# Tries of the deliberate stop that left a container unproved (see revoke).
STOP_FAILURES_LOG = 'operator-stop-failures.jsonl'
# "Lease" of a static address: ten years, so that expiry never applies to it.
STATIC_LEASE_SECONDS = 315360000


class LeaseFailure(RuntimeError):
    """Guard-side lease failure; str() is the unchanged revocation reason."""
    def __init__(self, reason, kind):
        super().__init__(reason)
        self.kind = kind


class DhcpUnavailable(RuntimeError):
    """No DHCP lease could be obtained while starting the carrier (before any dependent)."""


def heartbeat_tolerance(environ=None):
    """Validated heartbeat tolerance in seconds. An invalid value never falls back."""
    raw = (os.environ if environ is None else environ).get(HEARTBEAT_TOLERANCE_ENV)
    if raw is None:
        return HEARTBEAT_TOLERANCE_DEFAULT
    try:
        value = float(raw.strip())
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or not HEARTBEAT_TOLERANCE_MIN <= value <= HEARTBEAT_TOLERANCE_MAX:
        raise ValueError(f'{HEARTBEAT_TOLERANCE_ENV} must be a number of seconds between '
                         f'{HEARTBEAT_TOLERANCE_MIN:g} and {HEARTBEAT_TOLERANCE_MAX:g}')
    return value


def inspect_batch(identities, timeout=GUARD_INSPECT_TIMEOUT):
    """One `docker inspect` for several exact container IDs, mapped back by exact Id.

    Any nonzero exit (CalledProcessError), duplicate/missing/extra Id or malformed
    result fails closed; a timeout is raised as TimeoutExpired for the caller."""
    identities = list(identities)
    if not identities or len(set(identities)) != len(identities) \
            or any(not isinstance(x, str) or not x for x in identities):
        raise RuntimeError('inspect_request_invalid')
    values = json.loads(docker('inspect', *identities, timeout=timeout))
    if not isinstance(values, list) or len(values) != len(identities):
        raise RuntimeError('inspect_batch_mismatch')
    result = {}
    for value in values:
        identity = value.get('Id') if isinstance(value, dict) else None
        if identity not in identities or identity in result:
            raise RuntimeError('inspect_batch_mismatch')
        result[identity] = value
    return result


def write_guard_failure(receipt, kind, **fields):
    """Record the initiating classification; returns False when it was not written.

    A stall, driver timeout or DHCP lease kind is write-once (hard link: complete content or nothing)
    and can never replace an existing classification. A terminal/crash classification
    written by the guard never replaces a stall already decided by the owner (the guard
    was stopped first). It does replace a driver timeout, whose guard was still alive:
    audio_recovery.verify_closed then refuses the retry."""
    path = Path(receipt)/'guard-failure.json'
    value = {'kind': kind, 'time': time.monotonic(), **fields}
    if kind in WRITE_ONCE_KINDS or kind in LEASE_KINDS:
        temporary = path.with_name(path.name+'.next-'+uuid.uuid4().hex)
        temporary.write_text(json.dumps(value))
        temporary.chmod(0o600)
        try:
            os.link(temporary, path)
        except FileExistsError:
            return False
        finally:
            temporary.unlink(missing_ok=True)
        return True
    try:
        existing = json.loads(path.read_text()).get('kind')
    except (OSError, ValueError, AttributeError):
        existing = None
    if existing == STALL_KIND:
        return False
    atomic(path, value)
    return True


def birth(pid):
    text = Path(f'/proc/{pid}/stat').read_text()
    fields = text[text.rfind(')')+2:].split()
    if fields[0] == 'Z':
        raise ProcessLookupError('owned process exited')
    return fields[19]


def append_line(path, line):
    with path.open('a') as out:
        out.write(line+'\n')


def revoke(record, reason, stop_timeout=5, inspect_timeout=4, *, revoked_at=None, deadline=None):
    """Withdraw authority and stop every owned container, worker first; returns the receipt.

    A retry passes revoked_at, the time of the first try: a worker stopped by that try cannot
    acknowledge again, and its acknowledgement since then is still valid. It also passes the
    monotonic deadline that bounds this try as a whole."""
    revoked_at = time.monotonic() if revoked_at is None else revoked_at
    operator_stop = reason == 'operator_stop'

    def within(limit):
        if deadline is None:
            return limit
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired('docker', limit)
        return min(limit, remaining)
    root = Path(record['receipt'])
    atomic(root/'authority/revoked.json', {'generation': record['generation'], 'reason': reason}, mode=0o444)
    software_closed = None
    if record.get('worker_ack'):
        software_closed = False
        for _ in range(40):
            try:
                ack = json.loads(Path(record['worker_ack']).read_text())
                if ack['generation'] == record['generation'] and ack['state'] == 'off' and not ack['owned_children'] \
                        and ack.get('observed', 0) >= revoked_at:
                    software_closed = True
                    break
            except (OSError, ValueError, KeyError):
                pass
            if deadline is not None and time.monotonic()+.05 > deadline:
                break
            time.sleep(.05)
    stopped = {}
    for identity in record['dependents'] + [record['carrier']]:
        if identity == record['carrier']:
            for key, sig in [('dhcp', signal.SIGTERM), ('capture', signal.SIGINT)]:
                try:
                    if key in record and birth(record[key]['pid']) == record[key]['birth']:
                        os.kill(record[key]['pid'], sig)
                        if key == 'dhcp':
                            time.sleep(.2)
                except (ProcessLookupError, FileNotFoundError):
                    pass
        try:
            value = json.loads(docker('inspect', identity, timeout=within(inspect_timeout)))[0]
            if value['Id'] != identity or value['Config']['Labels'].get('garage.audio.generation') != record['generation']:
                raise RuntimeError('owned container identity mismatch')
            subprocess.run(['docker', 'stop', '-t', '0', identity], check=True, timeout=within(stop_timeout),
                           stdout=subprocess.DEVNULL)
            stopped[identity] = not json.loads(
                docker('inspect', identity, timeout=within(inspect_timeout)))[0]['State']['Running']
        except Exception as error:
            reason += '; stop-error:'+type(error).__name__
            stopped[identity] = False
    value = json.dumps({'reason': reason, 'time': time.monotonic(), 'generation': record['generation'],
                        'software_children_closed': software_closed, 'containers_stopped': stopped,
                        'physical_silence_verified': False})
    # Carrier.close() retries a deliberate stop that left a container unproved. Such a try is kept
    # in its own log: audio_recovery.verify_closed refuses any stop error in revocations.jsonl,
    # which would void the proof of the try that then succeeds. If none does, close() adds the
    # failure to revocations.jsonl. Every other caller's stop errors go there directly.
    unproved = operator_stop and not all(stopped.values())
    append_line(root/(STOP_FAILURES_LOG if unproved else 'revocations.jsonl'), value)
    (root/'guard-revoked.json').write_text(value)
    return json.loads(value)


def guard_main(registry):
    registry = Path(registry)
    if os.geteuid() != 0 or registry.lstat().st_mode & 0o077:
        raise PermissionError('private root-operated network registry required')
    record = json.loads(registry.read_text())
    while True:
        try:
            record = json.loads(registry.read_text())
            # Only an explicitly static record has no DHCP client. Any other record without one
            # fails here (KeyError) and is revoked as terminal.
            for item in ('owner',) if record.get('mode') == 'static' else ('owner', 'dhcp'):
                if birth(record[item]['pid']) != record[item]['birth']:
                    raise RuntimeError(item+'_lost')
            if record.get('receiver') and birth(record['receiver']['pid'])!=record['receiver']['birth']:
                raise RuntimeError('receiver_listener_owner_lost')
            lease = json.loads(Path(record['receipt'], 'lease.json').read_text())
            if lease['event'] not in ('bound', 'renew'):
                raise LeaseFailure('lease_lost_or_address_changed', DHCP_LEASE_LOST_KIND)
            if lease['ip'] != record['address']:
                raise LeaseFailure('lease_lost_or_address_changed', DHCP_ADDRESS_CHANGED_KIND)
            if time.monotonic() >= lease['received']+lease['seconds']:
                raise LeaseFailure('lease_expired', DHCP_LEASE_LOST_KIND)
            # One batched inspect (carrier first, then dependents in registry order)
            # shortens the pass and the window between observations. Results are mapped
            # by exact Id; every per-container check below is unchanged.
            dependent_ids = list(record.get('dependent_processes', {}))
            inspected = inspect_batch([record['carrier'], *dependent_ids])
            carrier = inspected[record['carrier']]
            pid = carrier['State']['Pid']
            if carrier['Config']['Labels'].get('garage.audio.generation') != record['generation'] \
                    or not carrier['State']['Running'] or pid != record['carrier_process']['pid'] \
                    or birth(pid) != record['carrier_process']['birth'] \
                    or os.stat(f'/proc/{pid}/ns/net').st_ino != record['inode']:
                raise RuntimeError('namespace_generation_changed')
            addresses = json.loads(subprocess.check_output(['nsenter', '-t', str(pid), '-n', 'ip', '-j',
                '-4', 'addr', 'show', 'dev', 'ga-lan'], text=True, timeout=GUARD_NS_TIMEOUT))
            if [a['local'] for x in addresses for a in x['addr_info']] != [record['address']]:
                raise RuntimeError('address_lost')
            workload_crash=None
            for identity, expected in record.get('dependent_processes', {}).items():
                dependent = inspected[identity]
                from .audio_recovery import check_dependent,WorkloadCrash
                try:check_dependent(dependent,identity,expected,record['generation'])
                except WorkloadCrash as error:
                    workload_crash=error
                    continue
                child = dependent['State']['Pid']
                if (not dependent['State']['Running'] or child != expected['pid']
                        or birth(child) != expected['birth']
                        or os.stat(f'/proc/{child}/ns/net').st_ino != expected['inode']):
                    raise RuntimeError('dependent_generation_changed')
            if workload_crash:raise workload_crash
        except subprocess.TimeoutExpired:
            # A bounded query that did not finish proves nothing either way. Do not
            # publish a heartbeat or renew authority for an unverified pass; the
            # owner-side watcher classifies a persistent stall after its tolerance.
            time.sleep(.2)
            continue
        except Exception as error:
            from .audio_recovery import WorkloadCrash
            # Preserve the initiating classification BEFORE revoke stops siblings.
            # Existing revocation (including deliberate stop) is never recoverable.
            revoked=(Path(record['receipt'])/'authority/revoked.json').exists()
            if isinstance(error,WorkloadCrash) and not revoked:kind='owned_workload_crash'
            elif isinstance(error,LeaseFailure) and not revoked:kind=error.kind  # write-once
            else:kind='terminal'
            write_guard_failure(record['receipt'], kind)
            revoke(record, str(error) if isinstance(error, RuntimeError) else type(error).__name__)
            return
        atomic(Path(record['receipt'])/'guard-heartbeat.json', {'time': time.monotonic()})
        if (Path(record['receipt'])/'authority/revoked.json').exists():
            revoke(record, 'generation_already_revoked')
            return
        atomic(Path(record['receipt'])/'authority/authority.json', {'generation': record['generation'],
               'healthy': True, 'tick': time.monotonic(), 'expires': lease['received']+lease['seconds']}, mode=0o444)
        time.sleep(.2)

# The macvlan parent interface, the carrier MAC and the carrier image are per-install values
# from the root boot configuration (host_config.carrier_link and carrier_image); nothing here
# defaults or discovers them.
MAC_RELEASE_WAIT = 20  # seconds for a stopped prior carrier's namespace to be released


def run(*args):
    return subprocess.check_output(args, text=True, timeout=8).strip()


def atomic(path, value, mode=0o600):
    temporary = path.with_name(path.name+'.next-'+uuid.uuid4().hex)
    temporary.write_text(json.dumps(value))
    temporary.chmod(mode)
    os.replace(temporary, path)


class Carrier:
    image = None  # set by __init__/start(); there is no built-in image
    mode = 'dhcp'  # carrier_network mode, set by start()
    dhcp_unavailable = False  # set when start() found no lease; close() then removes the carrier

    def __init__(self, receipt, image=None):
        if os.geteuid() != 0:
            raise PermissionError('trusted host administrator only')
        # Invalid operator tuning fails closed before any lock, receipt or container exists.
        self.heartbeat_tolerance = heartbeat_tolerance()
        self.lock = os.open('/run/garage-audio-carrier.lock', os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        info = os.fstat(self.lock)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600:
            os.close(self.lock)
            raise PermissionError('root-owned private carrier lock required')
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.receipt = Path(receipt).resolve()
        self.receipt.mkdir(mode=0o700, parents=True, exist_ok=False)
        (self.receipt/'authority').mkdir(mode=0o755)
        self.generation = uuid.uuid4().hex
        self.name = 'gaudio-net-'+self.generation[:10]
        self.dependents = []
        self.guard = self.client = self.capture = None
        self.id = self.peer = None
        self.parent = self.mac = None  # set and validated by start()
        self.image = image  # validated by start()
        self.registry = self.receipt/'registry.json'
        self.closed = False
        # Watcher -> driver hand-off (see watch_guard / await_guard_verdict).
        self.stall_pending = threading.Event()  # watcher decided to stop a stalled guard
        self.guard_verdict = threading.Event()  # guard classification is final (or watcher gone)
        self.watcher_failed = threading.Event()  # watcher died unexpectedly: fail closed
        self.worker_ack = None
        self.dependent_processes = {}

    def ns(self, *args):
        return run('nsenter', '-t', str(self.pid), '-n', *args)

    def mac_holders(self):
        """Namespaces other than this carrier's that still own the dedicated MAC: host links,
        running containers, and Docker sandboxes not yet released (stopped containers)."""
        holders = []
        if any(x.get('address') == self.mac for x in json.loads(run('ip', '-j', 'link'))):
            holders.append('host')
        # Parent links do not list interfaces inside other Docker namespaces.
        for identity in docker('ps', '-q').split():
            pid = int(docker('inspect', '--format', '{{.State.Pid}}', identity).strip())
            if not pid or os.stat(f'/proc/{pid}/ns/net').st_ino == self.inode:
                continue
            if any(x.get('address') == self.mac for x in json.loads(run('nsenter', '-t', str(pid), '-n', 'ip', '-j', 'link'))):
                holders.append(identity)
        netns = Path('/run/docker/netns')
        for entry in (sorted(netns.iterdir()) if netns.is_dir() else ()):
            try:
                if entry.name == 'default' or os.stat(entry).st_ino == self.inode:
                    continue
                links = json.loads(subprocess.check_output(['nsenter', '--net='+str(entry), 'ip', '-j', 'link'],
                                                           text=True, timeout=2, stderr=subprocess.DEVNULL))
            except (OSError, ValueError, subprocess.SubprocessError):
                continue  # sandbox released mid-scan
            if any(x.get('address') == self.mac for x in links):
                holders.append(entry.name)
        return holders

    def resolve_image(self, image=None):
        image = image or self.image
        if not image:
            raise ValueError('carrier image required')
        return image

    def require_local_image(self, image):
        """Refuse before any side effect: 'docker create' would otherwise try to pull."""
        message = 'carrier image not present locally; build or load the configured carrier_image first'
        try:
            identity = docker('image', 'inspect', '--format', '{{.Id}}', image).strip()
        except subprocess.CalledProcessError:
            raise PermissionError(message) from None
        # A timeout is host pressure, not an absent image: it propagates to the usual classification.
        if not identity or (image.startswith('sha256:') and identity != image):
            raise PermissionError(message)

    def own(self, suffix, entry, network='none', volumes=(), image=None, extra=()):
        image = self.resolve_image(image)
        identity = docker('create', '--name', self.name+'-'+suffix, '--label',
            'garage.audio.generation='+self.generation, '--network', network,
            '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--pids-limit', '96', '--oom-score-adj', str(CONTAINER_OOM_SCORE_ADJ),
            '--entrypoint', entry[0], *volumes, *extra, image, *entry[1:]).strip()
        return identity

    def start(self, hook, link, image=None, network=None):
        """link: (parent_interface, carrier_mac), image: carrier_image, network: carrier_network
        (None: DHCP with the default hostname); all from the root boot configuration."""
        # Validated before any container, namespace or link exists; no discovery, and no default
        # except for network.
        parent, mac = link
        self.parent, self.mac = validate_interface(parent), validate_mac(mac)
        self.image = validate_carrier_image(self.resolve_image(image))
        network = carrier_network({} if network is None else {'carrier_network': network})
        self.mode = network['mode']
        hook=Path(hook).resolve()
        if not hook.is_file() or not os.access(hook,os.X_OK):
            raise PermissionError('executable immutable DHCP hook required before namespace creation')
        self.require_local_image(self.image)
        self.id = self.own('carrier', ['sleep', 'infinity'])
        docker('start', self.id)
        value = json.loads(docker('inspect', self.id))[0]
        self.pid = value['State']['Pid']
        self.inode = os.stat(f'/proc/{self.pid}/ns/net').st_ino
        # A just-stopped prior carrier (e.g. an owner restart) releases its namespace and
        # macvlan asynchronously. Wait, bounded, for the MAC to be free; never delete it.
        deadline = time.monotonic() + MAC_RELEASE_WAIT
        while True:
            holders = self.mac_holders()
            if not holders:
                break
            if time.monotonic() > deadline:
                raise RuntimeError('dedicated carrier MAC still owned after bounded wait: '+','.join(holders))
            time.sleep(.25)
        run('ip', 'link', 'add', 'link', self.parent, 'name', 'ga-lan', 'netns', str(self.pid),
            'address', self.mac, 'type', 'macvlan', 'mode', 'bridge')
        self.ns('sysctl', '-q', '-w', 'net.ipv6.conf.all.disable_ipv6=1')
        self.ns('sysctl', '-q', '-w', 'net.ipv6.conf.default.disable_ipv6=1')
        # Atomic namespace-only firewall installed BEFORE DHCP or application start.
        rules = '''table inet garage_audio {
          set management { type ipv4_addr; }
          set local_address { type ipv4_addr; }
          set self_stream { type inet_service; elements = { 8097 }; }
          set pairing { type inet_service; }
          chain input { type filter hook input priority 0; policy drop;
            meta nfproto ipv6 drop
            iifname != "lo" ip saddr 127.0.0.0/8 counter drop
            iifname != "lo" ip daddr 127.0.0.0/8 counter drop
            iifname "lo" ip saddr 127.0.0.1 ip daddr 127.0.0.1 accept
            iifname "lo" ip saddr @local_address ip daddr @local_address tcp dport @self_stream accept
            iifname "lo" ip saddr @local_address ip daddr @local_address tcp sport @self_stream ct state established accept
            iifname "lo" counter drop
            iifname "ga-lan" tcp dport { 8095, 1234, 1235 } counter drop
            iifname "ga-lan" ip daddr @local_address tcp dport @pairing accept
            iifname "ga-mgmt" ip saddr @management ip daddr @local_address tcp dport 8095 accept
            iifname "ga-mgmt" counter drop
            iifname "ga-lan" ip saddr { 0.0.0.0, 224.0.0.0/4 } counter drop
            iifname "ga-lan" udp sport 67 udp dport 68 accept
            iifname "ga-lan" udp dport 5353 ip daddr 224.0.0.251 accept
            iifname "ga-lan" ip daddr @local_address ct state established,related accept
          }
          chain forward { type filter hook forward priority 0; policy drop; }
        }'''
        subprocess.run(['nsenter', '-t', str(self.pid), '-n', 'nft', '-f', '-'],
                       input=rules, text=True, check=True, timeout=3)
        self.ns('ip', 'link', 'set', 'lo', 'up')
        while True:
            # The kernel refuses (EADDRINUSE) while a dying namespace still holds the MAC,
            # even after Docker no longer lists it. Retry only while no holder is visible.
            try:
                self.ns('ip', 'link', 'set', 'ga-lan', 'up')
                break
            except subprocess.CalledProcessError:
                if time.monotonic() > deadline or self.mac_holders():
                    raise
                time.sleep(.5)
        self.capture = subprocess.Popen(['nsenter', '-t', str(self.pid), '-n', 'tcpdump',
            '-i', 'ga-lan', '-n', '-e', '-vvv', '-l',
            '(udp port 67 or udp port 68) and ether host '+self.mac],
            stdout=(self.receipt/'dhcp-packets.txt').open('w'),
            stderr=(self.receipt/'capture.stderr').open('w'))
        time.sleep(.2)
        lease = self.static_lease(network) if self.mode == 'static' else self.dhcp_lease(hook, network)
        self.address = str(ipaddress.IPv4Address(lease['ip']))
        subnet = ipaddress.IPv4Network('0.0.0.0/'+lease['mask']).prefixlen
        self.ns('ip', 'addr', 'add', self.address+'/'+str(subnet), 'dev', 'ga-lan')
        if lease['gateway'] is not None:  # a LAN without a router is served on its own subnet only
            self.ns('ip', 'route', 'add', 'default', 'via', str(ipaddress.IPv4Address(lease['gateway'])), 'dev', 'ga-lan')
        # MA's supported stream URL uses the sole LAN address even for its own transport.
        # Admit ONLY that fixed MA stream service on local input, not receiver WS aliases.
        self.ns('nft', 'add', 'element', 'inet', 'garage_audio', 'local_address', '{', self.address, '}')
        self.write_registry()
        self.guard = subprocess.Popen([sys.executable, '-m', 'garage_audio.audio_network', '--guard', str(self.registry)],
            stderr=(self.receipt/'guard.stderr').open('w'), pass_fds=(self.lock,))
        threading.Thread(target=self.watch_guard, daemon=True).start()
        return self

    def static_lease(self, network):
        """Probe the configured address for another owner, then record it as a lease that lasts."""
        self.client = None
        interface = ipaddress.IPv4Interface(network['address'])
        if 'arping' in run('busybox', '--list').split():
            try:
                self.ns('busybox', 'arping', '-D', '-q', '-c', '2', '-w', '3', '-I', 'ga-lan', str(interface.ip))
            except subprocess.CalledProcessError:
                raise RuntimeError('static carrier address already in use on the LAN') from None
        else:
            atomic(self.receipt/'arping-skipped.json',
                   {'reason': 'busybox has no arping applet', 'duplicate_address_checked': False})
        lease = {'event': 'bound', 'ip': str(interface.ip), 'mask': str(interface.netmask),
                 'gateway': network.get('gateway'), 'seconds': STATIC_LEASE_SECONDS,
                 'received': time.monotonic(), 'static': True}
        atomic(self.receipt/'lease.json', lease)
        return lease

    def dhcp_lease(self, hook, network):
        """Start the DHCP client and wait, bounded, for its first lease."""
        env = dict(os.environ, GARAGE_LEASE_RECEIPT=str(self.receipt))
        self.client = subprocess.Popen(['nsenter', '-t', str(self.pid), '-n', 'busybox',
            'udhcpc', '-f', '-n', '-R', '-a', '-i', 'ga-lan', '-t', '3', '-T', '4',
            '-s', str(Path(hook).resolve()), '-x', 'hostname:'+network['hostname']], env=env,
            stdout=(self.receipt/'dhcp.stdout').open('w'), stderr=(self.receipt/'dhcp.stderr').open('w'))
        for _ in range(80):
            if self.client.poll() is not None:
                self.dhcp_unavailable = True
                raise DhcpUnavailable('DHCP helper exited')
            path = self.receipt/'lease.json'
            if path.exists():
                lease = json.loads(path.read_text())
                if lease['event'] == 'bound':
                    return lease
            time.sleep(.2)
        self.dhcp_unavailable = True
        raise DhcpUnavailable('bounded DHCP admission timed out')

    def watch_guard(self):
        """Owner-side watcher: cheap poll of the guard process and its heartbeat.

        Exited guard: immediate terminal revocation. Alive but stale beyond the
        tolerance: classified stall (recoverable only through the bounded Supervisor)."""
        try:
            return self.guard_watch_loop()
        except Exception as error:
            # The watcher can never die silently: anything unexpected is a terminal,
            # fail-closed revocation (a stall classification is never written here, and one
            # already written stays as it was). healthy() also refuses once this is set.
            self.watcher_failed.set()
            self.guard_verdict.set()
            print('guard watcher failed: '+type(error).__name__, file=sys.stderr)
            if self.closed:
                return None  # deliberate stop owns revocation
            return revoke(json.loads(self.registry.read_text()), 'independent_guard_lost')
        finally:
            # Every exit path (return, deliberate stop, exception) releases the driver.
            self.guard_verdict.set()

    def guard_watch_loop(self):
        begun = time.monotonic()
        heartbeat = self.receipt/'guard-heartbeat.json'
        last = begun
        while not self.closed:
            if self.guard.poll() is not None:
                # Whatever the guard classified, it wrote before exiting: final.
                self.guard_verdict.set()
                return revoke(json.loads(self.registry.read_text()), 'independent_guard_lost')
            now = time.monotonic()
            try:
                value = json.loads(heartbeat.read_text())['time']
                if isinstance(value, bool) or not isinstance(value, (int, float)) \
                        or not math.isfinite(value) or value > now:
                    raise ValueError('malformed heartbeat')
                last = value
            except (ValueError, OSError, KeyError, TypeError, AttributeError):
                pass  # missing/torn/malformed: keep the last good value (initially the start); never refresh
            staleness = now-last
            if staleness > self.heartbeat_tolerance:
                return self.revoke_stalled_guard(staleness)
            time.sleep(.2)

    def await_guard_verdict(self, timeout=None):
        """Driver side: True when the guard classification is final and safe to read.

        A stall is decided by the watcher AFTER it has stopped the guard, so the driver, which
        sees the guard gone (or about to go) first, must not classify until the watcher has
        either written the stall or decided terminal. On timeout the caller must classify
        terminal (fail closed)."""
        if self.guard is None or (self.guard.poll() is None and not self.stall_pending.is_set()):
            return True
        return self.guard_verdict.wait(GUARD_VERDICT_WAIT if timeout is None else timeout)

    def record_driver_timeout(self):
        """Driver side: record a driver timeout as the initiating classification, write-once,
        BEFORE teardown. Returns False (the caller classifies terminal) unless the guard is
        alive, no stall is pending, and no classification or revocation exists before and
        after the write. The recorded monotonic time is kept for verify_closed."""
        def undisturbed():
            return not (self.closed or self.guard is None or self.guard.poll() is not None
                        or self.stall_pending.is_set() or self.watcher_failed.is_set()
                        or any((self.receipt/name).exists()
                               for name in ('authority/revoked.json', 'guard-revoked.json')))
        path = self.receipt/'guard-failure.json'
        try:
            if not undisturbed() or path.exists() or not write_guard_failure(self.receipt, DRIVER_TIMEOUT_KIND):
                return False
            value = json.loads(path.read_text())
            if not undisturbed() or value.get('kind') != DRIVER_TIMEOUT_KIND:
                return False
            self.driver_timeout = value['time']
        except (OSError, ValueError, KeyError, AttributeError):
            return False
        return True

    def record_lease_failure(self, kind):
        """Driver side, BEFORE teardown: the guard classified a DHCP lease failure and revokes
        by itself. Wait (bounded) for it to finish that revocation and exit on its own, so that
        teardown never signals it mid-revoke; then keep the classification for verify_closed.
        Returns False (the caller classifies terminal) on any mismatch or timeout."""
        if self.guard is None or self.watcher_failed.is_set():
            return False
        try:
            self.guard.wait(timeout=LEASE_GUARD_EXIT_WAIT)
        except subprocess.TimeoutExpired:
            return False
        try:
            value = json.loads((self.receipt/'guard-failure.json').read_text())
            if self.guard.returncode != 0 or value.get('kind') != kind:
                return False
            self.lease_failure = {'kind': kind, 'time': value['time']}
        except (OSError, ValueError, KeyError, AttributeError):
            return False
        return True

    def terminate_guard(self):
        """Stop the owned guard process. Returns 'exited' if it was already gone before we
        signalled (terminal), 'terminated' once our signal ended it, else 'alive'."""
        if self.guard.poll() is not None:
            return 'exited'
        self.guard.terminate()
        try:
            self.guard.wait(timeout=GUARD_TERMINATE_WAIT)
        except subprocess.TimeoutExpired:
            self.guard.kill()
            try:
                self.guard.wait(timeout=GUARD_KILL_WAIT)
            except subprocess.TimeoutExpired:
                return 'alive'
        return 'terminated' if self.guard.returncode in (-signal.SIGTERM, -signal.SIGKILL) else 'exited'

    def revoke_stalled_guard(self, staleness):
        """Guard alive but stale. The guard is stopped FIRST so it cannot later write a
        competing classification; the stall is then recorded write-once and only if no
        classification or revocation exists. Anything else is the terminal path."""
        def terminal():
            self.guard_verdict.set()  # no stall will be written: the classification is final
            return revoke(json.loads(self.registry.read_text()), 'independent_guard_lost')
        def classified():
            return any((self.receipt/name).exists()
                       for name in ('guard-failure.json', 'authority/revoked.json', 'guard-revoked.json'))
        if self.closed:
            return None  # deliberate stop owns revocation
        if classified():
            return terminal()  # guard (or an operator) is already classifying/revoking
        # From here the driver may observe the guard gone before the stall file exists; it
        # waits for guard_verdict (set below, or by watch_guard on any exit) before classifying.
        self.stall_pending.set()
        outcome = self.terminate_guard()
        if self.closed:
            return None
        if outcome != 'terminated' or classified():
            return terminal()
        if not write_guard_failure(self.receipt, STALL_KIND, staleness=round(staleness, 3),
                                   tolerance=self.heartbeat_tolerance):
            return terminal()
        self.guard_verdict.set()  # stall is on disk, write-once: final before the slower revoke
        return revoke(json.loads(self.registry.read_text()), STALL_KIND)

    def write_registry(self):
        self.record = {'generation': self.generation, 'carrier': self.id, 'dependents': self.dependents,
            'carrier_process': {'pid': self.pid, 'birth': birth(self.pid)},
            'inode': self.inode, 'address': self.address, 'receipt': str(self.receipt),
            'owner': {'pid': os.getpid(), 'birth': birth(os.getpid())},
            'capture': {'pid': self.capture.pid, 'birth': birth(self.capture.pid)},
            'mode': self.mode}
        if self.client is not None:
            self.record['dhcp'] = {'pid': self.client.pid, 'birth': birth(self.client.pid)}
        self.record['worker_ack'] = self.worker_ack
        self.record['dependent_processes'] = self.dependent_processes
        self.record['receiver'] = getattr(self,'receiver_process',None)
        atomic(self.registry, self.record)

    def register(self, identity, worker_ack=None):
        """Admit a CREATED, stopped frozen role before its first process exists."""
        self.healthy()
        value=json.loads(docker('inspect',identity))[0]
        if value['Id']!=identity or value['State']['Running'] or value['Config']['Labels'].get('garage.audio.generation')!=self.generation:
            raise PermissionError('stopped exact generation dependent required')
        if identity in self.dependents:raise ValueError('dependent already registered')
        if worker_ack is not None:
            if self.worker_ack is not None:raise ValueError('one worker acknowledgement owner')
            self.worker_ack=str(worker_ack);self.dependents.insert(0,identity)
        else:self.dependents.append(identity)
        self.write_registry()

    def healthy(self):
        if (self.closed or self.guard is None or self.guard.poll() is not None
                or self.watcher_failed.is_set()
                or (self.receipt/'authority/revoked.json').exists()
                or (self.receipt/'guard-revoked.json').exists()):
            raise RuntimeError('network generation permanently revoked')

    def start_registered(self, identity, shared_namespace=False):
        self.healthy()
        if identity not in self.dependents:raise PermissionError('register before start')
        docker('start',identity)
        try:
            self.healthy()
            value=json.loads(docker('inspect',identity))[0];pid=value['State']['Pid']
            inode=os.stat(f'/proc/{pid}/ns/net').st_ino
            if not value['State']['Running'] or (shared_namespace and inode!=self.inode):
                raise RuntimeError('dependent namespace/start mismatch')
            self.dependent_processes[identity]={'pid':pid,'birth':birth(pid),'inode':inode}
            self.write_registry();self.healthy()
        except BaseException:
            revoke(self.record,'registered_start_failed');raise
        return identity

    def add(self, suffix, command, volumes=(), image=None, extra=()):
        image = self.resolve_image(image)
        if self.guard.poll() is not None or (self.receipt/'guard-revoked.json').exists():
            raise RuntimeError('lease guardian unavailable; no dependent start')
        identity = self.own(suffix, command, network='container:'+self.id, volumes=volumes, image=image, extra=extra)
        self.dependents.append(identity)
        self.write_registry()  # register BEFORE start, so guardian owns even a racing start
        docker('start', identity)
        if self.guard.poll() is not None or (self.receipt/'guard-revoked.json').exists():
            revoke(json.loads(self.registry.read_text()), 'dependent_start_revoked')
            raise RuntimeError('dependent start revoked')
        value = json.loads(docker('inspect', identity))[0]
        if os.stat(f"/proc/{value['State']['Pid']}/ns/net").st_ino != self.inode:
            revoke(self.record, 'dependent_namespace_mismatch')
            raise RuntimeError('dependent joined wrong namespace')
        return identity

    def worker(self, volumes, evidence):
        if self.guard.poll() is not None or (self.receipt/'authority/revoked.json').exists():
            raise RuntimeError('no worker on revoked generation')
        identity = self.own('audio-device', ['python', '-m', 'garage_audio.audio_container'],
            volumes=(*volumes, '-v', str(self.receipt/'authority')+':/network:ro'),
            extra=('--user', '1002:1003', '--group-add', '1001', '--tmpfs', '/tmp:rw,size=16m',
                '-e', 'GARAGE_AUDIO_NETWORK_LEASE=/network/authority.json',
                '-e', 'GARAGE_AUDIO_NETWORK_GENERATION='+self.generation,
                '-e', 'PIPEWIRE_RUNTIME_DIR=/run/garage-audio/pipewire',
                '-e', 'PIPEWIRE_REMOTE=garage-pipewire'))
        self.dependents.insert(0, identity)
        self.worker_ack = str(Path(evidence)/'network-closed.json')
        self.write_registry()
        docker('start', identity)
        if self.guard.poll() is not None or (self.receipt/'authority/revoked.json').exists():
            revoke(self.record, 'worker_start_revoked')
            raise RuntimeError('worker start revoked')
        return identity

    def app(self, network, volumes=(), image=None, entry=('sleep', 'infinity')):
        image = self.resolve_image(image)
        # Immutable alias injected by trusted operator, never caller URL/IP or LAN fallback.
        if self.guard.poll() is not None or (self.receipt/'authority/revoked.json').exists():
            raise RuntimeError('no app on revoked generation')
        identity = self.own('dashboard', entry, network=network, volumes=volumes, image=image,
            extra=('--add-host', 'music-assistant:'+self.address,
                   '-e', 'MA_URL=http://music-assistant:8095'))
        self.dependents.append(identity);self.write_registry();docker('start', identity)
        self.management(network, identity)
        pid = json.loads(docker('inspect', identity))[0]['State']['Pid']
        run('nsenter', '-t', str(pid), '-n', 'ip', 'route', 'add', self.address+'/32', 'dev', 'eth0')
        if self.guard.poll() is not None or (self.receipt/'authority/revoked.json').exists():
            revoke(self.record, 'app_generation_revoked')
            raise RuntimeError('app generation revoked')
        return identity

    def management_network(self):
        # Retained receipts/stopped networks can exhaust Docker's default /16 pools.
        # Choose an unused tiny private subnet, checking host routes and Docker IPAM.
        occupied=[]
        for route in json.loads(run('ip','-j','route','show','table','all')):
            dst=route.get('dst')
            if dst and dst != 'default':
                try:occupied.append(ipaddress.ip_network(dst,strict=False))
                except ValueError:pass
        identities=docker('network','ls','-q').split()
        if identities:
            for network in json.loads(docker('network','inspect',*identities)):
                for config in network.get('IPAM',{}).get('Config') or []:
                    if config.get('Subnet'):occupied.append(ipaddress.ip_network(config['Subnet']))
        for subnet in ipaddress.ip_network('10.203.0.0/16').subnets(new_prefix=29):
            if not any(subnet.version==x.version and subnet.overlaps(x) for x in occupied):
                return docker('network','create','--internal','--subnet',str(subnet),'--label',
                              'garage.audio.generation='+self.generation,self.name+'-management').strip()
        raise RuntimeError('no unused owned management subnet')

    def management(self, network_identity, client_identity):
        # Resolve only exact same-generation owned resources, never a caller's arbitrary bridge.
        network = json.loads(docker('network', 'inspect', network_identity))[0]
        client = json.loads(docker('inspect', client_identity))[0]
        if network['Id'] != network_identity or network['Labels'].get('garage.audio.generation') != self.generation \
                or client['Id'] != client_identity or client['Config']['Labels'].get('garage.audio.generation') != self.generation:
            raise PermissionError('exact owned management resources required')
        bridge = network['Options'].get('com.docker.network.bridge.name', 'br-'+network_identity[:12])
        subnet = network['IPAM']['Config'][0]['Subnet']
        client_address = client['NetworkSettings']['Networks'][network['Name']]['IPAddress']
        self.peer = 'gam'+self.generation[:10]
        run('ip', 'link', 'add', self.peer, 'type', 'veth', 'peer', 'name', 'ga-mgmt', 'netns', str(self.pid))
        run('ip', 'link', 'set', self.peer, 'alias', self.generation)
        run('ip', 'link', 'set', self.peer, 'master', bridge)
        run('ip', 'link', 'set', self.peer, 'up')
        self.ns('ip', 'link', 'set', 'ga-mgmt', 'up')
        self.ns('ip', 'route', 'add', str(ipaddress.IPv4Network(subnet)), 'dev', 'ga-mgmt')
        self.ns('sysctl', '-q', '-w', 'net.ipv4.conf.ga-mgmt.arp_ignore=0')
        self.ns('nft', 'add', 'element', 'inet', 'garage_audio', 'management',
                '{', str(ipaddress.IPv4Address(client_address)), '}')

    def discard_failed_dhcp_carrier(self):
        """Best effort: remove the carrier of an attempt that never obtained a lease, so that the
        unbounded DHCP wait does not accumulate stopped containers.

        Called only by close(), after revoke() proved and recorded this exact container stopped:
        removing it any earlier would make that proof (and so the retry) impossible. The id is
        cleared only once the container is gone; otherwise verify_closed still inspects it."""
        try:
            docker('rm', '-f', self.id, timeout=15)
        except Exception:
            # The removal may still have happened (e.g. a client timeout): ask, never assume.
            try:
                if docker('ps', '-aq', '--no-trunc', '--filter', 'id='+self.id).strip():
                    return
            except Exception:
                return
        self.id = None

    def close(self):
        if getattr(self, '_cleanup_complete', False):
            return
        deadline = time.monotonic()+CLOSE_BUDGET
        # Stop the independent watchdog, but allow another close to retry failed
        # cleanup. No helper failure may skip revocation of the owned generation.
        self.closed = True
        errors = []
        def attempt(action):
            try:
                action()
            except Exception as error:
                errors.append(error)
        def stop_process(process, sig, timeout):
            if process and process.poll() is None:
                process.send_signal(sig)
                try:
                    process.wait(timeout=timeout)
                except subprocess.TimeoutExpired as error:
                    # Popen is an owned child, not a PID rediscovered by name.
                    try:
                        process.kill()
                        process.wait(timeout=timeout)
                    except Exception:
                        pass  # retain the initiating timeout; replacement stays forbidden
                    raise error
        attempt(lambda: stop_process(self.client, signal.SIGTERM, 4))
        attempt(lambda: stop_process(self.guard, signal.SIGTERM, 3))
        attempt(lambda: stop_process(self.capture, signal.SIGINT, 3))
        if self.id:
            record = getattr(self, 'record', {'generation': self.generation, 'carrier': self.id,
                'dependents': self.dependents, 'receipt': str(self.receipt)})
            def prove_stopped(result):
                stopped = result['containers_stopped']
                if (set(stopped) != set(record['dependents']+[record['carrier']])
                        or any(value is not True for value in stopped.values())
                        or (record.get('worker_ack') and result['software_children_closed'] is not True)):
                    raise RuntimeError('owned generation cleanup incomplete')
            def close_with_retries():
                begun = time.monotonic()
                result = failure = None
                # The first try uses the defaults of revoke(), which are CLOSE_TIMEOUTS[0].
                for options in ({}, *({'stop_timeout': stop, 'inspect_timeout': inspect, 'revoked_at': begun,
                                       'deadline': deadline} for stop, inspect in CLOSE_TIMEOUTS[1:])):
                    if options and time.monotonic() >= deadline:
                        break
                    retry = True
                    try:
                        result = revoke(record, 'operator_stop', **options)
                        # Longer Docker timeouts help only a container that is not proved stopped, not
                        # e.g. a stopped worker that never acknowledged.
                        retry = any(value is not True for value in result['containers_stopped'].values())
                        return prove_stopped(result)
                    except Exception as error:
                        failure = error
                    if not retry:
                        break
                errors.append(failure)
                if retry and result:  # see revoke(): the failure belongs in the main log after all
                    append_line(Path(record['receipt'])/'revocations.jsonl', json.dumps(result))
            attempt(close_with_retries)
        def close_peer():
            if self.peer:
                links = json.loads(run('ip', '-j', 'link'))
                if any(x['ifname'] == self.peer and x.get('ifalias') == self.generation for x in links):
                    run('ip', 'link', 'del', self.peer)
        attempt(close_peer)
        if self.dhcp_unavailable and self.id and not self.dependents and not errors:
            self.discard_failed_dhcp_carrier()
        if self.lock is not None:
            lock, self.lock = self.lock, None
            attempt(lambda: os.close(lock))
        if errors:
            raise errors[0]  # cleanup failure remains terminal to the supervisor
        self._cleanup_complete = True


if __name__ == '__main__':
    if sys.argv[1:2] != ['--guard'] or len(sys.argv) != 3:
        raise SystemExit('Only private host --guard registry mode; no public helper/API')
    guard_main(sys.argv[2])
