"""Private lifecycle recovery: classified workload exits only, never authority renewal."""
import argparse,errno,fcntl,hashlib,json,math,os,re,shutil,signal,socket,stat,subprocess,sys,threading,time,uuid
from pathlib import Path
from .audio_device import DeviceUnavailable
from .audio_network import (DHCP_ADDRESS_CHANGED_KIND,DHCP_LEASE_LOST_KIND,DRIVER_TIMEOUT_KIND,HEARTBEAT_TOLERANCE_DEFAULT,
    HEARTBEAT_TOLERANCE_ENV,HEARTBEAT_TOLERANCE_MAX,HEARTBEAT_TOLERANCE_MIN,LEASE_KINDS,STALL_KIND,DhcpUnavailable,
    atomic,docker,heartbeat_tolerance)

class WorkloadCrash(RuntimeError):
    pass

# Classifications that may use the existing bounded Supervisor retry. Everything else
# (including a guard that actually exited) is terminal.
RECOVERABLE_KINDS=('owned_workload_crash',STALL_KIND,DRIVER_TIMEOUT_KIND)
# Guard lease kinds: the first revocation must be the guard's own lease reason ...
LEASE_REASONS={DHCP_LEASE_LOST_KIND:('lease_lost_or_address_changed','lease_expired'),
    DHCP_ADDRESS_CHANGED_KIND:('lease_lost_or_address_changed',)}
# ... and every later one only the teardown that follows it: the watcher seeing the guard exit,
# the owner's own close, or a dependent start racing the revocation (audio_network.Carrier).
LEASE_TEARDOWN_REASONS=frozenset(('independent_guard_lost','operator_stop','registered_start_failed',
    'dependent_start_revoked','worker_start_revoked','app_generation_revoked'))

def guard_classification(receipt):
    """Safe, message-free projection of guard-failure.json for diagnostics."""
    try:value=json.loads((Path(receipt)/'guard-failure.json').read_text())
    except (OSError,ValueError):return None
    if not isinstance(value,dict) or not isinstance(value.get('kind'),str):return None
    result={'kind':value['kind']}
    for key in ('staleness','tolerance'):
        if isinstance(value.get(key),(int,float)) and not isinstance(value.get(key),bool):result[key]=value[key]
    return result

def check_dependent(value,identity,expected,generation):
    """Called by the guardian before teardown; no post-stop exit-code inference."""
    if value['Id']!=identity or value['Config']['Labels'].get('garage.audio.generation')!=generation:
        raise PermissionError('dependent ownership mismatch')
    state=value['State']
    role=value['Config']['Labels'].get('com.docker.compose.service')
    # Receiver/MA, hardware worker and carrier loss remain security-terminal.
    # 0 and signal/kill exits are not classified as recoverable application crashes.
    if (not state['Running'] and state['Status']=='exited' and not state.get('OOMKilled')
            and role in ('dashboard','audio-observer','audio-transport')
            and 1<=state['ExitCode']<=125):
        raise WorkloadCrash('owned_workload_crash')

def revoked_error(error):
    """Exactly the driver's own 'generation revoked' failure, with no nested permission/OS/value error."""
    # Never let a nested native permission/ownership error be hidden by a wrapper.
    seen=set();current=error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current,(PermissionError,OSError,ValueError)):return False
        current=current.__cause__ or current.__context__
    return str(error)=='network generation permanently revoked'

def recoverable(error,receipt):
    if not revoked_error(error):return False
    try:value=json.loads((receipt/'guard-failure.json').read_text())
    except (OSError,ValueError):return False
    # A stalled-but-alive guard (host pressure) was stopped by the owner before the
    # classification was written; it is retried only by the bounded Supervisor.
    return value.get('kind') in RECOVERABLE_KINDS

EX_TEMPFAIL=75

# Transient resolver/connection failures while the network or Music Assistant is still starting.
# EAI_NONAME is included on purpose: with a degraded local resolver stub (e.g. systemd-resolved
# that cannot reach its upstream) lookups of the fixed internal MA hostname return EAI_AGAIN or
# EAI_NONAME interchangeably. A genuinely wrong hostname still ends terminal-by-exhaustion after
# the existing 3 bounded retries (5+30+120 s), so the cost of the wider net is bounded.
_TRANSIENT_GAI=tuple(getattr(socket,name) for name in ('EAI_AGAIN','EAI_NONAME','EAI_NODATA') if hasattr(socket,name))
_TRANSIENT_ERRNO=(errno.ECONNREFUSED,errno.ECONNRESET)
_TRANSIENT_TEXT=('temporary failure in name resolution','name or service not known',
    'no address associated with hostname','connection refused','connection reset by peer')
# Exception class names that cross the docker-exec boundary as `safe_error_class` (the MA policy
# script prints only the class name on stdout). aiohttp wraps DNS/connect failures in these.
TRANSIENT_CLASS_NAMES=frozenset(('ClientConnectorDNSError','ClientConnectorError','ClientConnectionResetError',
    'ServerDisconnectedError','ConnectionRefusedError','ConnectionResetError','gaierror','CannotConnect','ConnectionFailed'))

class TransientNetworkError(RuntimeError):
    """Startup failure positively attributed to a transient resolver/connection problem."""

def _text_transient(value):
    return isinstance(value,str) and any(item in value[:4096].lower() for item in _TRANSIENT_TEXT)

def _direct_transient(error):
    if isinstance(error,TransientNetworkError):return True
    if isinstance(error,socket.gaierror):return error.errno in _TRANSIENT_GAI
    if isinstance(error,(ConnectionRefusedError,ConnectionResetError)):return True
    if isinstance(error,OSError) and (error.errno in _TRANSIENT_GAI or error.errno in _TRANSIENT_ERRNO):return True
    # Stringified across a boundary (RuntimeError(str), CalledProcessError output, URLError.reason text).
    if _text_transient(str(error)):return True
    for name in ('stderr','output','reason'):
        value=getattr(error,name,None)
        if isinstance(value,bytes):value=value[:4096].decode('utf-8','replace')
        if _text_transient(value):return True
    return False

def _inner(error):
    """Exceptions a wrapper carries besides __cause__/__context__ (aiohttp .os_error, URLError .reason)."""
    for name in ('os_error','reason'):
        value=getattr(error,name,None)
        if isinstance(value,BaseException):yield value
    for value in getattr(error,'exceptions',()) or ():
        if isinstance(value,BaseException):yield value

def _chain(error):
    seen=set();todo=[error]
    while todo:
        current=todo.pop(0)
        if current is None or id(current) in seen:continue
        seen.add(id(current));yield current
        todo.extend([current.__cause__,current.__context__,*_inner(current)])

def transient_network(error):
    """True if the error graph shows a transient resolver/connection failure and no permission denial."""
    nodes=list(_chain(error))
    if any(isinstance(node,PermissionError) for node in nodes):return False
    return any(_direct_transient(node) for node in nodes)

def policy_failure_transient(stdout_path):
    """Whether a policy-admission attempt's stdout names a transient connection failure class."""
    try:
        with open(stdout_path,'rb') as handle:value=json.loads(handle.read(2048))
    except (OSError,ValueError):return False
    return isinstance(value,dict) and value.get('safe_error_class') in TRANSIENT_CLASS_NAMES

def preadmission(error,carrier):
    """Infrastructure failure before any dependent was registered: no worker, DAC or receiver existed."""
    if carrier.dependents or carrier.worker_ack:return False
    transient=False
    for current in _chain(error):
        # Ownership, identity and consent failures stay terminal.
        if isinstance(current,PermissionError):return False
        if _direct_transient(current) or any(_direct_transient(x) for x in _inner(current)):transient=True
        elif isinstance(current,(OSError,ValueError)):return False
    return transient or isinstance(error,(subprocess.SubprocessError,RuntimeError))

def driver_timeout(error):
    """A subprocess.TimeoutExpired is the error or in its __cause__/__context__ chain, and no
    permission/OS/value error is anywhere in the error graph (those always stay terminal)."""
    if any(isinstance(node,(PermissionError,OSError,ValueError)) for node in _chain(error)):return False
    seen=set();todo=[error]
    while todo:
        current=todo.pop()
        if current is None or id(current) in seen:continue
        seen.add(id(current))
        if isinstance(current,subprocess.TimeoutExpired):return True
        todo.extend([current.__cause__,current.__context__])
    return False

def dhcp_unavailable(error):
    """The carrier could not obtain its DHCP lease (anywhere in the error graph)."""
    return any(isinstance(node,DhcpUnavailable) for node in _chain(error))

def device_unavailable(error):
    """The configured audio device is not attached or is powered off (anywhere in the error graph)."""
    return any(isinstance(node,DeviceUnavailable) for node in _chain(error))

def outage_kind(error):
    """The Supervisor's outage state for an error that waits without a retry limit, or None.
    The result must still be 'preadmission'; this never makes a terminal failure retryable."""
    if dhcp_unavailable(error):return 'waiting_for_dhcp'
    if device_unavailable(error):return 'waiting_for_device'
    return None

def classify_failure(error,receipt,carrier):
    """'recoverable' | 'preadmission' | 'lease_outage' | 'terminal' for a generation failure.

    A guard stall is classified by the owner-side watcher only after it has stopped the guard, so
    the driver (which sees the guard gone first) waits, bounded, for that final verdict. If the
    verdict is not final in time the failure is terminal: never guess recoverable."""
    if not carrier.await_guard_verdict():return 'terminal'
    if recoverable(error,receipt):return 'recoverable'
    guard=_read_json(Path(receipt)/'guard-failure.json')
    kind=guard.get('kind') if guard is not None else None
    # The guard classified the carrier's own DHCP lease loss before any revocation existed. Same
    # strict gate as recoverable(); the guard must finish its own revocation and exit before
    # teardown (record_lease_failure), and verify_closed proves that stop before any retry. A lost
    # lease is waited for by the Supervisor's persistent DHCP-outage mode; a changed address uses
    # the bounded retries.
    if kind in LEASE_KINDS:
        record=getattr(carrier,'record_lease_failure',None)
        if not revoked_error(error) or record is None or not record(kind):return 'terminal'
        return 'lease_outage' if kind==DHCP_LEASE_LOST_KIND else 'recoverable'
    # A recorded guard failure of any other non-recoverable kind is final: no network-looking
    # error in the chain may turn it into a retry.
    if guard is not None and kind not in RECOVERABLE_KINDS:return 'terminal'
    # A positively identified transient resolver/connection failure is retried (bounded) even after
    # dependents registered: Music Assistant itself is a dependent, so DNS trouble at startup always
    # happens after registration. Teardown is proven by verify_closed before any retry. It keeps the
    # 'preadmission' label so exhaustion exits EX_TEMPFAIL (the unit retries under its start limit).
    if transient_network(error):return 'preadmission'
    if preadmission(error,carrier):return 'preadmission'
    # A bounded driver call that timed out after dependents registered (host memory/IO pressure),
    # with the guard alive and nothing classified or revoked: the carrier records it write-once
    # now, before teardown, so verify_closed can prove the stop. Anything else stays terminal.
    record=getattr(carrier,'record_driver_timeout',None)
    if guard is None and record is not None and driver_timeout(error) and record():return 'recoverable'
    return 'terminal'

def _revocation_reasons(receipt):
    try:return [json.loads(line).get('reason') for line in (receipt/'revocations.jsonl').read_text().splitlines()]
    except (OSError,ValueError,AttributeError):return []

def verify_closed(carrier):
    """Cleanup must have completed before releasing a generation for replacement."""
    marker=getattr(carrier,'driver_timeout',None)
    lease=getattr(carrier,'lease_failure',None)
    receipt=Path(carrier.receipt) if getattr(carrier,'receipt',None) is not None else None
    failure=(_read_json(receipt/'guard-failure.json') if receipt is not None else None) or {}
    if marker is not None or lease is not None:reasons=_revocation_reasons(receipt)
    if lease is not None:
        # The guard classified a lost/changed lease and revoked by itself. The retry is allowed
        # only if that record is still the classification, the guard exited on its own, the first
        # log holds the guard's lease reason and every other entry is only the ensuing teardown (a
        # dependent start or the watcher can log before the slow guard revocation appends its line).
        kind=lease.get('kind') if isinstance(lease,dict) else None
        if (marker is not None or kind not in LEASE_KINDS or failure.get('kind')!=kind
                or failure.get('time')!=lease.get('time') or carrier.guard.returncode!=0
                or not reasons or any(not isinstance(reason,str) or 'stop-error' in reason for reason in reasons)
                or sum(reason in LEASE_REASONS[kind] for reason in reasons)!=1
                or any(reason not in LEASE_TEARDOWN_REASONS and reason not in LEASE_REASONS[kind]
                       for reason in reasons)):
            raise PermissionError('lease classification superseded')
    elif failure.get('kind') in LEASE_KINDS:
        raise PermissionError('lease classification not recorded by the driver')
    if marker is not None:
        # The guard was alive when the driver recorded its timeout. The retry is allowed only if
        # that record is still the classification, the guard ended by the owner's own stop and
        # every revocation of this generation was that deliberate stop.
        if (failure.get('kind')!=DRIVER_TIMEOUT_KIND or failure.get('time')!=marker
                or carrier.guard.returncode!=-signal.SIGTERM
                or not reasons or any(reason!='operator_stop' for reason in reasons)):
            raise PermissionError('driver timeout classification superseded')
    for identity in [*carrier.dependents,carrier.id]:
        if not identity:continue
        item=json.loads(docker('inspect',identity))[0]
        if (item['Id']!=identity or item['Config']['Labels'].get('garage.audio.generation')!=carrier.generation
                or item['State']['Running']):
            raise PermissionError('prior generation not conclusively stopped')
    if carrier.worker_ack:
        ack=json.loads(Path(carrier.worker_ack).read_text())
        initiating=json.loads((carrier.receipt/'guard-failure.json').read_text())['time']
        if (ack['generation']!=carrier.generation or ack['state']!='off' or ack['owned_children']
                or ack.get('observed',0)<initiating):
            raise PermissionError('prior hardware worker closure unproved')

def _read_json(path):
    try:value=json.loads(Path(path).read_text())
    except (OSError,ValueError):return None
    return value if isinstance(value,dict) else None

def latest_generation(root):
    """Newest generation-<ns> receipt directory under root, or None. Read-only."""
    best=None
    try:
        for item in Path(root).iterdir():
            name=item.name
            if name.startswith('generation-') and name[11:].isascii() and name[11:].isdigit() and item.is_dir():
                if best is None or int(name[11:])>int(best.name[11:]):best=item
    except OSError:return None
    return best

def latest_failure(root):
    """Name-only diagnostic of the newest generation's failure; never message text."""
    receipt=latest_generation(root)
    if receipt is None:return {}
    result={}
    guard=guard_classification(receipt)
    if guard:result['guard_failure']=guard
    driver=_read_json(receipt/'driver-failure.json') or {}
    for key in ('class','recovery','guard_exit'):
        if isinstance(driver.get(key),(str,int)) and not isinstance(driver.get(key),bool):result['driver_'+key]=driver[key]
    return result

# Receipt files that only a failed generation has. first-revocation.json and first-guard-exit.json
# are written by the driver's diagnostic thread, which is stopped before a deliberate close.
FAILURE_RECEIPTS=('driver-failure.json','guard-failure.json','first-revocation.json','first-guard-exit.json')
# Total time one prune may spend in Docker calls, so a large backlog never delays a start for
# long; the rest is removed by later generations.
PRUNE_DOCKER_SECONDS=20

def failed_receipt(receipt):
    """Whether a generation receipt records a failure. A deliberate stop also writes revocation
    files, so those count only with a reason other than 'operator_stop'."""
    receipt=Path(receipt)
    if any((receipt/name).exists() for name in FAILURE_RECEIPTS):return True
    revocations=[_read_json(receipt/name) for name in ('guard-revoked.json','authority/revoked.json')]
    return any(value is not None and value.get('reason')!='operator_stop' for value in revocations)

def _prune_receipts(root,keep,max_age,current,now):
    entries=[]
    for item in Path(root).iterdir():
        try:
            if item.name.startswith('generation-') and not item.is_symlink() and item.is_dir():
                entries.append((item.lstat().st_mtime,item.name,item))
        except OSError:continue
    entries.sort(key=lambda entry:entry[:2],reverse=True)
    protected={entry[1] for entry in entries[:1]}
    if current:protected.update((current,'generation-'+current))
    for _,name,item in entries:
        try:failed=failed_receipt(item)
        except OSError:continue
        if failed:protected.add(name);break
    removed=[]
    for index,(mtime,name,item) in enumerate(entries):
        if name in protected or (index<keep and now-mtime<=max_age):continue
        try:shutil.rmtree(item)
        except OSError:continue
        removed.append(name)
    return removed

def _prune_docker(docker_fn,current,listing,remove,deadline):
    """Remove every listed object labelled with another generation; never forced."""
    removed=[]
    output=docker_fn(*listing,'--no-trunc','--filter','label=garage.audio.generation',
        '--format','{{.ID}}\t{{.Label "garage.audio.generation"}}')
    for line in output.splitlines():
        identity,_,label=line.strip().partition('\t')
        if not identity or not label or label==current:continue
        if time.perf_counter()>=deadline:break
        try:docker_fn(*remove,identity)
        except Exception:continue  # e.g. a network still in use, or already removed
        removed.append(identity)
    return removed

def prune_artifacts(root,keep=20,max_age_days=30,current_generation=None,docker_fn=None,now=None):
    """Bounded retention of generation receipts, stopped containers and management networks.

    Call only while holding the owner lock. Best effort: never raises, so it cannot block a
    generation. Removes receipt directories beyond the newest `keep` or older than
    `max_age_days`, except the current one, the newest one and the newest failed one. With
    docker_fn, also removes exited/created containers and unused networks labelled with a
    generation other than current_generation; Docker itself refuses running containers and
    networks in use. `now` is wall-clock seconds, compared with directory mtimes.
    Returns the removed names/ids."""
    summary={'receipts':[],'containers':[],'networks':[]}
    try:
        summary['receipts']=_prune_receipts(root,keep,max_age_days*86400,current_generation,
            time.time() if now is None else now)
    except Exception:pass
    if docker_fn is None:return summary
    deadline=time.perf_counter()+PRUNE_DOCKER_SECONDS
    # Containers first: a stopped container can still reference its management network.
    for key,listing,remove in (
            ('containers',('ps','-a','--filter','status=exited','--filter','status=created'),('rm',)),
            ('networks',('network','ls'),('network','rm'))):
        try:summary[key]=_prune_docker(docker_fn,current_generation,listing,remove,deadline)
        except Exception:pass
    return summary

NOTIFY_KIND=re.compile(r'[a-z_]{1,40}')
NOTIFY_ENVIRONMENT={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin'}

def notify_log(reason):
    """One fixed stderr line; reason is always a literal from this repository, never data."""
    try:print('garage-audio notify hook: '+reason,file=sys.stderr,flush=True)
    except Exception:pass

def failure_kind(failure):
    """The guard's failure kind from a published last_failure (see latest_failure), else 'none'."""
    guard=failure.get('guard_failure') if isinstance(failure,dict) else None
    kind=guard.get('kind') if isinstance(guard,dict) else guard
    return kind if isinstance(kind,str) and NOTIFY_KIND.fullmatch(kind) else 'none'

class NotifyRefused(RuntimeError):
    """The hook file is not the pinned, privately owned one. The message is a fixed reason."""

class Notifier:
    """Runs the operator's pinned hook as `<path> <state> <kind>`, in the background.

    Calling it never blocks on the hook and never raises: every failure is counted in
    `failures`, logged as one fixed line and dropped. It has no influence on recovery."""
    def __init__(self,path,sha256,*,timeout=10,max_concurrent=2,owner_uid=0,check_ancestors=True):
        self.path=Path(path);self.sha256=sha256;self.timeout=timeout;self.max_concurrent=max_concurrent
        # Only tests change these two: an unprivileged test cannot create a root-owned file.
        self.owner_uid=owner_uid;self.check_ancestors=check_ancestors
        self.failures=0;self.running=0;self.changed=threading.Condition()
    def __call__(self,state,kind='none'):
        try:
            if not isinstance(state,str) or state not in STATE_HELP:return self._fail('unknown state refused')
            if not isinstance(kind,str) or not NOTIFY_KIND.fullmatch(kind):kind='none'
            with self.changed:
                admitted=self.running<self.max_concurrent
                if admitted:self.running+=1
            if not admitted:return self._fail('dropped, too many hooks still running')
            try:threading.Thread(target=self._work,args=(state,kind),daemon=True).start()
            except BaseException:
                self._release();raise
        except Exception:self._fail('could not be started')
    def wait(self,timeout=None):
        """Wait, bounded, for running hooks. Only for an owner that has already finished."""
        with self.changed:
            return self.changed.wait_for(lambda:not self.running,self.timeout+1 if timeout is None else timeout)
    def _fail(self,reason):
        with self.changed:self.failures+=1
        notify_log(reason)
    def _release(self):
        with self.changed:
            self.running-=1;self.changed.notify_all()
    def _work(self,state,kind):
        try:
            self.verify();self._run([str(self.path),state,kind])
        except NotifyRefused as error:self._fail(str(error))
        except Exception:self._fail('could not be run')
        finally:self._release()
    def _private(self,info):
        return info.st_uid==self.owner_uid and not info.st_mode&0o022
    def verify(self):
        """Raise unless the hook is the pinned file and nobody but its owner can replace it."""
        if not self.path.is_absolute() or '..' in self.path.parts:raise NotifyRefused('refused, absolute path required')
        if self.check_ancestors:
            for parent in self.path.parents:
                info=os.lstat(parent)  # a symlink is not a directory here
                if not stat.S_ISDIR(info.st_mode) or not self._private(info):
                    raise NotifyRefused('refused, a parent directory is not private to its owner')
        if not stat.S_ISREG(os.lstat(self.path).st_mode):raise NotifyRefused('refused, not a regular file')
        # The checks below use the opened file. Between them and the exec only the owner of the
        # file and of every parent directory could replace it.
        fd=os.open(self.path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as handle:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):raise NotifyRefused('refused, not a regular file')
            if not self._private(info):raise NotifyRefused('refused, the file is not private to its owner')
            if hashlib.sha256(handle.read()).hexdigest()!=self.sha256:raise NotifyRefused('refused, sha256 differs')
    def _run(self,argv):
        process=subprocess.Popen(argv,env=dict(NOTIFY_ENVIRONMENT),stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        try:status=process.wait(self.timeout)
        except subprocess.TimeoutExpired:
            # Not reaped yet, so the pid still names this hook's own process group.
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            process.wait();self._fail('killed after its timeout')
        else:
            if status:self._fail('exited with a failure status')

# A generation that stayed ready this long gives the retry budget back (see Supervisor.run).
HEALTHY_RESET_SECONDS=21600

class Supervisor:
    delays=(5,30,120)
    window=600
    # Persistent outage mode (no DHCP lease, or the audio device absent): unbounded, last delay
    # repeated, separate from the lifetime cap.
    outage_delays=(5,30,60,120,300)
    def __init__(self,root,stop,clock=time.monotonic,healthy_reset_sec=HEALTHY_RESET_SECONDS,notify=None):
        self.root=Path(root);self.stop=stop;self.clock=clock
        self.healthy_reset_sec=healthy_reset_sec
        self.notify=notify;self.published=None  # callable(state,kind), and the last published state
        self.ready_at=None  # clock() when the running generation reached ready, else None
        self.invocation=uuid.uuid4().hex;self.retries=0;self.generation=None;self.last=None
        self.outage_attempts=None  # None: not in an outage mode
        self.outage=None  # the published outage state while in that mode
        self.failure_outage=None  # outage_kind of the running generation's failure
    def publish(self,state,**fields):
        atomic(self.root/'recovery-state.json',{'schema':1,'invocation':self.invocation,
            'state':state,'retries':self.retries,'generation':self.generation,
            'observed':time.monotonic(),**fields})
        changed=state!=self.published;self.published=state
        if self.notify is None or not changed:return
        try:self.notify(state,failure_kind(fields.get('last_failure')))
        except Exception:notify_log('could not be started')
    def ready(self,generation):
        self.generation=generation;self.ready_at=self.clock()
        self.outage_attempts=None  # a generation that reached ready ends any outage mode
        self.publish('ready')  # diagnostic only; never consumed as sound authority
    def failed(self,error):
        """Driver callback with the classified generation error (never its message)."""
        self.failure_outage=outage_kind(error)
    def run(self,generation):
        attempts=[];total=0
        try:
            while not self.stop.is_set():
                self.generation=None;self.failure_outage=None;self.ready_at=None
                self.publish('starting',**({} if self.outage_attempts is None else {'outage_attempts':self.outage_attempts,'outage':self.outage}))
                result=generation();self.last=result
                if self.stop.is_set() or result=='stopped':
                    self.publish('stopped');return 'stopped'
                failure=latest_failure(self.root)  # classification only, for operators
                now=self.clock()
                # Only sustained ready operation gives the budget back; elapsed time alone never does.
                # Checked for every result: a healthy generation may also end by losing its lease.
                if self.ready_at is not None and now-self.ready_at>=self.healthy_reset_sec:
                    total=0;attempts=[];self.retries=0
                # A guard-classified lost lease enters the mode. Such a generation had obtained its
                # lease (which ends any earlier outage), so each one starts a new outage schedule.
                # A carrier that cannot obtain a lease (DhcpUnavailable before any dependent, e.g.
                # a cold boot before the router is up) enters the mode too, or keeps waiting in it.
                # An absent or powered-off audio device (DeviceUnavailable, likewise before any
                # dependent) waits the same way. A different cause starts a new outage schedule.
                # Any other result, including every other preadmission cause, leaves the mode and
                # follows the normal rules; a terminal result is never overridden.
                if result=='lease_outage':self.outage='waiting_for_dhcp';self.outage_attempts=0
                elif result=='preadmission' and self.failure_outage:
                    if self.outage_attempts is None or self.outage!=self.failure_outage:self.outage_attempts=0
                    self.outage=self.failure_outage
                else:self.outage_attempts=None
                if self.outage_attempts is not None:
                    delay=self.outage_delays[min(self.outage_attempts,len(self.outage_delays)-1)]
                    self.outage_attempts+=1
                    self.publish(self.outage,delay=delay,outage_attempts=self.outage_attempts,last_failure=failure)
                    if self.stop.wait(delay):
                        self.publish('stopped');return 'stopped'
                    continue
                if result not in ('recoverable','preadmission'):
                    self.publish('terminal',last_failure=failure);return 'terminal'
                attempts=[x for x in attempts if now-x<self.window]
                if total>=len(self.delays) or len(attempts)>=3:
                    self.publish('exhausted',last_failure=failure);return 'exhausted'
                delay=self.delays[total];total+=1;attempts.append(now)
                self.retries=total
                self.publish('backoff',delay=delay,last_failure=failure)
                if self.stop.wait(delay):
                    self.publish('stopped');return 'stopped'
            self.publish('stopped');return 'stopped'
        except Exception:
            # Do not leak exception messages or mask the original cleanup failure.
            try:self.publish('terminal',reason='generation_failed')
            except Exception:pass
            raise

def owner_lock(path=Path('/run/garage-audio-lifecycle.lock')):
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW,0o600)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o600:
            raise PermissionError('private lifecycle lock required')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BaseException:
        os.close(fd);raise
    return fd

# ---- read-only status ------------------------------------------------------------
DEFAULT_ROOT=Path('/var/lib/garage-audio-network')
SERVICE='garage-audio-network.service'

STATE_HELP={
 'starting':('A new generation is being created or admitted. No sound authority exists yet.',
  'Wait. If this persists, check the service log and the newest generation receipt; do not start a second owner.'),
 'ready':('The generation passed the startup policy/OFF checks, stable receiver and pairing admission. '
  'Diagnostic only: it does not prove Spotify authentication, phone discovery or audibility.',
  'No action needed.'),
 'backoff':('A recoverable failure (an owned workload crash, a guard heartbeat stall, a driver timeout or a changed DHCP address) closed the previous '
  'generation; the owner is waiting before the next bounded retry (5, 30, then 120 seconds).',
  'Wait; the owner retries by itself. Do not restart it. If it keeps recurring, investigate the cause (for a stall or driver timeout: host memory/CPU/IO pressure).'),
 'waiting_for_dhcp':('The carrier lost its DHCP lease (the guard revoked the generation and its stop was proved), '
  'or could not obtain one at startup or afterwards. The owner keeps retrying without a count limit, waiting 5, 30, 60, 120, then every 300 seconds; '
  'these retries do not use the 3-retry cap.',
  'Check the router/DHCP server and the carrier link. The owner resumes by itself once a lease is obtained; '
  f'do not restart it. To give up, stop it: systemctl stop {SERVICE}.'),
 'waiting_for_device':('The configured audio device is not attached or is powered off. No audio container was started. '
  'The owner keeps retrying without a count limit, waiting 5, 30, 60, 120, then every 300 seconds; '
  'these retries do not use the 3-retry cap.',
  'Switch the device on and check its USB cable. The owner resumes by itself, up to 300 seconds later; '
  f'to resume at once, or to give up, use the service manager: systemctl restart {SERVICE} or systemctl stop {SERVICE}.'),
 'stopped':('The owner was stopped deliberately (service stop / signal) and the generation closed.',
  f'Start the owner with the service manager when ready: systemctl start {SERVICE}.'),
 'terminal':('A security, ownership, identity, lease, permission or unclassified failure closed the generation. '
  'It is never retried automatically.',
  'Do not loop restarts. Inspect last guard failure/revocation reason and the service log, fix the cause, '
  f'confirm no generation containers are running, then start the owner once: systemctl start {SERVICE}.'),
 'exhausted':('Recoverable failures exceeded the bounded retry cap (3 retries per owner invocation; the count resets only '
  f'after a generation stayed ready for {HEALTHY_RESET_SECONDS//3600} hours). '
  'The owner exited and does not retry on its own.',
  'Fix the underlying cause first (for a stall or driver timeout: relieve host pressure or apply resource protection), '
  f'confirm no generation containers are running, then start the owner once: systemctl start {SERVICE}.'),
}

def _age(now,value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):return None
    return round(now-value,3)

def tolerance_report(environ=None):
    """Effective tolerance read exactly as the owner reads it, from THIS process's environment.
    An invalid value is reported as invalid and never echoed."""
    environment=os.environ if environ is None else environ
    report={'setting':HEARTBEAT_TOLERANCE_ENV,'default_seconds':HEARTBEAT_TOLERANCE_DEFAULT,
            'min_seconds':HEARTBEAT_TOLERANCE_MIN,'max_seconds':HEARTBEAT_TOLERANCE_MAX,
            'scope':'this process environment; the owner unit may set it differently (see its Environment=)'}
    try:value=heartbeat_tolerance(environment)
    except ValueError:
        return dict(report,effective_seconds=None,effective_source='invalid')
    return dict(report,effective_seconds=value,effective_source='environment' if HEARTBEAT_TOLERANCE_ENV in environment else 'default')

def collect_status(root=DEFAULT_ROOT,now=None):
    """Read-only snapshot. Takes no lock and writes nothing. Monotonic ages assume the same
    boot (CLOCK_MONOTONIC is system-wide on Linux); a negative age marks another boot."""
    root=Path(root);now=time.monotonic() if now is None else now;notes=[]
    state=_read_json(root/'recovery-state.json')
    report={'root':str(root),'state':'unknown','explanation':'No recovery-state.json: the owner has not run '
            'with this root, or the record was removed.','restart_guidance':'Check the service manager for the owner unit '
            f'({SERVICE}) before starting anything.','retries':None,'retries_remaining':None,'generation':None,
            'tolerance':tolerance_report(),
            'notes':notes}
    if state:
        name=state.get('state') if isinstance(state.get('state'),str) else 'unknown'
        explanation,guidance=STATE_HELP.get(name,('Unrecognized recovery state.','Inspect the owner log.'))
        retries=state.get('retries') if isinstance(state.get('retries'),int) else None
        report.update(state=name,explanation=explanation,restart_guidance=guidance,retries=retries,
            retries_remaining=None if retries is None else max(0,len(Supervisor.delays)-retries),
            generation=state.get('generation'),invocation=state.get('invocation'),
            state_age_seconds=_age(now,state.get('observed')))
        if 'delay' in state:report['backoff_delay_seconds']=state['delay']
        if isinstance(state.get('outage_attempts'),int):
            device='waiting_for_device' in (name,state.get('outage'))
            report['device_outage_attempts' if device else 'dhcp_outage_attempts']=state['outage_attempts']
        if isinstance(state.get('last_failure'),dict):report['recorded_failure']=state['last_failure']
    receipt=latest_generation(root)
    if receipt is not None:
        report['receipt']=receipt.name
        heartbeat=_read_json(receipt/'guard-heartbeat.json')
        report['heartbeat_age_seconds']=_age(now,heartbeat.get('time')) if heartbeat else None
        report['guard_failure']=None
        failure=_read_json(receipt/'guard-failure.json')
        if failure:
            report['guard_failure']={k:failure[k] for k in ('kind','staleness','tolerance') if k in failure}
            report['guard_failure']['age_seconds']=_age(now,failure.get('time'))
        revocation=_read_json(receipt/'guard-revoked.json') or _read_json(receipt/'authority/revoked.json')
        if revocation:
            stopped=revocation.get('containers_stopped')
            report['last_revocation']={'reason':revocation.get('reason'),'age_seconds':_age(now,revocation.get('time')),
                'containers_stopped':bool(stopped) and all(v is True for v in stopped.values()) if isinstance(stopped,dict) else None}
        else:report['last_revocation']=None
        driver=_read_json(receipt/'driver-failure.json')
        report['driver_failure']=None if not driver else {k:driver[k] for k in ('class','recovery','guard_exit','guard_failure') if k in driver}
    ages=[report.get(k) for k in ('state_age_seconds','heartbeat_age_seconds')]
    if any(isinstance(a,(int,float)) and a<0 for a in ages):
        notes.append('Monotonic timestamps are ahead of this boot (host restarted since they were written); ages are not meaningful.')
        for key in ('state_age_seconds','heartbeat_age_seconds'):
            if isinstance(report.get(key),(int,float)) and report[key]<0:report[key]=None
    if receipt is not None and report['state'] in ('terminal','exhausted','backoff','waiting_for_dhcp','waiting_for_device','stopped'):
        notes.append('The heartbeat stops when a generation closes; its age is only live while state is starting/ready.')
    notes.append('Diagnostic only: this reads receipts and never proves the owner or its containers are running. '
                 f'Confirm with the service manager (systemctl status {SERVICE}).')
    return report

def format_status(report):
    lines=[f"state: {report['state']}",f"  {report['explanation']}"]
    for label,key in (('generation','generation'),('receipt','receipt'),('retries','retries'),('retries remaining','retries_remaining'),
            ('dhcp outage attempts','dhcp_outage_attempts'),('device outage attempts','device_outage_attempts'),
            ('state age (s)','state_age_seconds'),('heartbeat age (s)','heartbeat_age_seconds')):
        if report.get(key) is not None:lines.append(f'{label}: {report[key]}')
    failure=report.get('guard_failure')
    if failure:
        extra=''.join(f', {k}={failure[k]}' for k in ('staleness','tolerance') if k in failure)
        lines.append(f"last guard failure: {failure.get('kind')}{extra} (age {failure.get('age_seconds')} s)")
    revocation=report.get('last_revocation')
    if revocation:lines.append(f"last revocation: {revocation.get('reason')} (containers stopped: {revocation.get('containers_stopped')})")
    driver=report.get('driver_failure')
    if driver:lines.append('driver failure: '+', '.join(f'{k}={v}' for k,v in driver.items()))
    tolerance=report['tolerance']
    if tolerance['effective_source']=='invalid':
        effective=f"INVALID in this environment (owner would refuse to start; must be {tolerance['min_seconds']:g}-{tolerance['max_seconds']:g} s)"
    else:effective=f"{tolerance['effective_seconds']:g} s ({tolerance['effective_source']})"
    lines.append(f"guard heartbeat tolerance, effective in this process's environment: {effective}; default "
                 f"{tolerance['default_seconds']:g} s, set with {tolerance['setting']} ({tolerance['min_seconds']:g}-{tolerance['max_seconds']:g}); "
                 "the owner unit's own Environment= may differ")
    lines.append('restart guidance: '+report['restart_guidance'])
    lines.extend('note: '+note for note in report['notes'])
    return '\n'.join(lines)

def main(argv=None):
    parser=argparse.ArgumentParser(prog='python -m garage_audio.audio_recovery',description='Read-only lifecycle recovery status.')
    commands=parser.add_subparsers(dest='command',required=True)
    status=commands.add_parser('status',help='show recovery state without taking locks or writing anything')
    status.add_argument('--root',type=Path,default=DEFAULT_ROOT)
    status.add_argument('--json',action='store_true')
    args=parser.parse_args(argv)
    try:
        if not args.root.is_dir():
            print(f'status root not found: {args.root}',file=sys.stderr);return 2
        if not os.access(args.root,os.R_OK|os.X_OK):raise PermissionError
        report=collect_status(args.root)
    except PermissionError:
        print('cannot read the status root; run as the account that owns it (read-only access suffices)',file=sys.stderr);return 2
    print(json.dumps(report,indent=2,sort_keys=True) if args.json else format_status(report))
    return 0

if __name__=='__main__':
    raise SystemExit(main())
