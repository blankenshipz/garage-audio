# Garage audio lifecycle and bounded recovery

## Everyday journey

Start the existing `garage-audio-network.service` owner; it creates a fresh private
generation and advertises Garage Speakers. A human selects it in Spotify and
chooses Play. The observer requires a fresh authenticated/active playback delta,
current source corroboration and a one-use worker ticket; a status snapshot alone
cannot open the DAC. Public Stop/Pause silences output. Owner stop shuts down the
whole generation. Reconnect creates a new observer epoch, not a restored ticket.
Discovery, authenticated receiver state, DAC state and physical listening are
separate evidence. Discovery is not a playback acceptance test.

## What recovers

`scripts/audio-lifecycle.py` preserves the inspected external-normal-r20 driver
startup: immutable Boot inputs/images and exact hardware mapping; start MA and
dashboard with transport stopped; admit supported retained-provider policy; prove
ordinary hardware worker OFF with no children, open device or qualification;
then start transport/observer and prove stable pinned receiver/listeners.

The guardian records the initiating failure **before** stopping siblings. Only
an exact registered same-generation dashboard, observer or transport container
exiting with an application code 1–125 qualifies. It first checks carrier,
lease, receiver and every other dependent's identity/birth/namespace. Receiver/MA
or device-worker loss, namespace/identity changes, permission denial, unknown
exceptions, OOM, signal exits, consent/recording expiry and `address_lost` are terminal.
A lost DHCP lease is not: see "DHCP lease loss recovery" below.
Neither a later exit 137 from guardian cleanup nor a generic failed systemd unit
is evidence of a recoverable crash. Startup absence gets a bounded 60-second
admission window; ambiguity/permission denial does not.

The owner holds a private nonblocking lifecycle flock across cleanup/backoff;
Carrier retains its existing independent generation flock. After complete
cleanup, every pinned prior container must be stopped and the hardware-worker
closure acknowledgement must be OFF/no children for that generation. Failure
of cleanup or its proof prevents replacement. Inputs are revalidated each time.
At most three retries per owner invocation: 5, 30, 120 seconds, at most three in
600 seconds. The count resets only when a generation that stayed ready for at least 6
hours (`HEALTHY_RESET_SECONDS`) ends; a shorter quiet period does not reset it. Exhaustion exits
nonzero and requires an explicit owner start (see the `Restart=` note below).
A lost DHCP lease is retried separately and does not use this cap; see "DHCP lease loss
recovery" below.
Pre-admission infrastructure failures (carrier namespace, macvlan, DHCP or Docker
not ready, before any dependent is registered and with no ownership/permission error
in the chain) use the same bounded retries; on exhaustion the owner exits 75
(EX_TEMPFAIL), which the unit retries via `RestartForceExitStatus=75` under a start
limit. Exit 1 is not restarted: the base unit
(`config/system/garage-audio-network.service`) has `Restart=no`, which the
drop-in keeps. The carrier waits (bounded) for a just-stopped prior generation's namespace to release the dedicated MAC instead of failing on
`RTNETLINK: Address already in use`; a foreign MAC holder still fails.
Transient resolver or connection-startup failures use the same three bounded retries and
the same exhaustion exit 75, even after dependents (Music Assistant itself) are registered;
teardown is proven closed before any retry. Recognised: `socket.gaierror`
(`EAI_AGAIN`, `EAI_NONAME`, `EAI_NODATA`; a degraded local resolver stub returns them
interchangeably, and a truly wrong hostname still ends after the 3 retries), connection
refused/reset, wrappers that carry them (`__cause__`/`__context__`, aiohttp `os_error`,
`URLError.reason`, exception groups), stringified forms ("Temporary failure in name
resolution", "Name or service not known", "No address associated with hostname",
"Connection refused", "Connection reset by peer"), and the exception class the policy
script reports across `docker exec` (`ClientConnectorDNSError`, `ClientConnectorError`,
`ServerDisconnectedError`, ...). Any permission error in the chain, other
`OSError`/`ValueError` and every unknown error stay terminal. A timeout is terminal too,
with the single exception in "Driver timeout recovery" below. A recorded
`guard-failure.json` with a non-recoverable kind is terminal regardless of any network-looking
error in the chain. After a hardware worker acknowledgement, closure is proven against the
guard failure's timestamp; with no `guard-failure.json` there is nothing to prove against, so
`verify_closed` fails (terminal) by design: fail-safe, never assume the worker closed. Transient
policy-admission failures happen before any worker acknowledgement, so they are unaffected.
`GARAGE_TRANSPORT_CONTROL_GID` (test-only override of group 1003) must be numeric or the
transport script exits 1. If the capture fails, `audio.status` keeps the specific reason
(`capture_connect_failed`/`owned_child_exited`) rather than the generic start-failure reason.

The transport container removes a stale PipeWire socket and lock left on the persistent
runtime volume before starting PipeWire, waits for this PipeWire's own socket, then sets
group 1003 / mode 0660 and verifies it (socket, group, mode); a mismatch or timeout exits
nonzero. PipeWire 0.3.65 has no verified config option for the native socket mode/group,
so the post-start chgrp/chmod plus verification is used. If a capture child (pw-record)
exits within the first 0.5 s of a segment, the worker halts with reason
`capture_connect_failed` (shown in `audio.status` and the observer decision trace as
`ipc_error`) instead of reporting `playing`.
needrestart must not restart the owner (`config/system/needrestart-garage-audio.conf`):
on 2026-11-13 a libc upgrade restarted it and the restart lost that race.
SIGTERM/SIGINT cancel backoff and do not restart. Use **systemctl stop on the owner**,
not direct Docker manipulation: Docker does not distinguish an application that
exits 1 itself from one whose custom signal handler deliberately exits 1.

No recovery operation renews a grant, starts a qualification/recorder, calls Play,
seeks, restores a track, or forces volume. No credential bytes enter receipts.

## Driver timeout recovery

The lifecycle driver makes bounded `docker`, `systemctl` and policy calls. On a host under
memory, swap or I/O pressure one of them can exceed its timeout although nothing is wrong
with ownership or identity. Such a timeout used to be terminal in every case. The rule now:

- **Recoverable** only when all of these hold: a `subprocess.TimeoutExpired` is the error or
  in its `__cause__`/`__context__` chain; it was raised by the driver **after dependents were
  registered**; the guard process is alive and no stall is pending; nothing has been
  classified (`guard-failure.json` absent) or revoked (`guard-revoked.json`,
  `authority/revoked.json` absent); and no `PermissionError`, `OSError` or `ValueError` is
  anywhere in the error graph.
- The driver then records `guard-failure.json` with kind `driver_timeout`, write-once
  (complete content or nothing, never over an existing classification), **before** teardown,
  and re-checks the conditions after the write. If the record cannot be written or anything
  changed meanwhile, the failure is terminal.
- It is retried only by the existing bounded Supervisor: 5, 30, 120 seconds, at most three in
  600 seconds and three in total until the 6-hour reset, then `exhausted`. No new delay, cap or restart path exists.
- **Never without the `verify_closed` proof.** Besides the usual proof (every pinned container
  stopped, worker closure acknowledged for that generation), the retry is refused unless the
  `driver_timeout` record is still the classification with its original time, the guard ended
  by the owner's own stop (its SIGTERM), and every revocation of the generation has reason
  `operator_stop`. A guard that classified or revoked anything during teardown, exited by
  itself or was killed therefore turns the failure terminal.
- **Everything else stays terminal**: every other timeout (a plain `TimeoutError`, a timeout
  with the guard gone, stalled or racing, or with anything classified or revoked), and every
  permission, identity, namespace, DAC/device, ownership and policy failure. Lease failures
  have their own rule: a lost lease is `lease_outage` and a changed address is `recoverable`.
  They are terminal only for `address_lost` or when the strict proof fails (see "DHCP lease
  loss recovery" below).
- **Pre-admission is unchanged.** A timeout before any dependent is registered keeps its
  `preadmission` classification, the same bounded retries and the exit 75 on exhaustion.

`driver-failure.json` then shows `class: TimeoutExpired` with `recovery: recoverable`, and the
status command shows `last guard failure: driver_timeout`. The same class with
`recovery: terminal` means one of the conditions above did not hold (or the host runs a
release older than this rule). The usual cause is host memory exhaustion; see
"Out of memory" in [troubleshooting](guides/troubleshooting.md#out-of-memory-all-containers-exited-137).

### Why systemd `Restart=` is not the safety net

It would be simple to let systemd restart the owner after any failure. The design
deliberately avoids that: the shipped base unit has `Restart=no`. The owner exits **1** for every terminal stop, and that one status covers the
security, ownership and identity stops: a foreign MAC holder, a changed namespace or
container identity, `address_lost`, a lease failure whose stop could not be proven, a
permission or device-policy failure, cleanup that could not be proven.
Restarting those blindly would repeatedly create generations (and, in
hardware mode, repeat the startup sound risk below) against a condition a human has to look
at. systemd cannot tell these apart from a harmless timeout; only the classification inside
the owner can, which is why the bounded retry lives there.

- Only exit **75** (`EX_TEMPFAIL`: pre-admission or transient-network failures, after the
  owner's own bounded retries) is restarted by the unit, through the drop-in's
  `RestartForceExitStatus=75` with `RestartSec=60` under `StartLimitBurst=4` /
  `StartLimitIntervalSec=1800`.
- A `driver_timeout` that exhausts its retries exits **1**, like every exhausted recoverable
  failure. Nothing restarts it. It needs an explicit owner start, once, after the
  cause is fixed.
- Do not add `Restart=always` or `Restart=on-failure` to the recovery drop-in, and do not wrap
  the owner in a restart loop. Earlier versions of the base unit had `Restart=on-failure`, which
  restarted exit 1 as well; a host that still has one installed needs the current file. Check
  with `systemctl show garage-audio-network.service -p Restart`, which should print `Restart=no`.

### Resource protection and its limits

Prevention is cheaper than recovery. Three independent layers exist, and none covers the
others:

| Layer | Where | Covers | Takes effect |
| --- | --- | --- | --- |
| Owner unit | `config/system/garage-audio-network.service.d-resource-protection.conf.example`: `MemoryMin`, `MemorySwapMax=0`, `OOMScoreAdjust=-900`, `ManagedOOMPreference=avoid`, `CPUWeight`, `IOWeight`, `Nice` | the owner, its guard and host helpers | copied by hand; cgroup settings after `daemon-reload`, `OOMScoreAdjust`/`Nice` at the next owner start |
| Containers | `oom_score_adj: -800` in `compose.audio-network.yaml` (Music Assistant, transport, device worker, dashboard) and `compose.audio-boot.yaml` (observer); `--oom-score-adj -800` on the carrier's `docker create` (`audio_network.CONTAINER_OOM_SCORE_ADJ`) | every long-running container of a generation | only for containers created by the **next owner start after the release containing it is deployed** (and its Compose digests are pinned in the boot configuration). Running containers are not changed; no Docker restart is needed or wanted |
| Other workloads | their own `MemoryMax=`/`MemoryHigh=` or container memory limits | whatever is actually consuming the memory | per workload |

- The unit's `OOMScoreAdjust` does **not** cover the containers. They are started by the
  container runtime and live in Docker's own scopes, outside the unit's cgroup and process
  tree.
- The Docker daemon's own OOM score is **not** inherited by containers. A container gets the
  runtime default (0) unless it is created with an explicit value, which is what the Compose
  key and the `docker create` flag do.
- Neither value is -1000. -1000 exempts a process from the OOM killer entirely; a leak in an
  exempt process can then only end with everything else killed or the host hung. -900 (owner)
  and -800 (containers) mean "almost everything else goes first".
- A negative `oom_score_adj` needs a rootful Docker daemon. The one-shot `audio-volume-init`
  container is not covered (it exits within seconds). No capability, user, network,
  privilege or device setting was changed for this.
- This is a bias, not a guarantee. If the protected stack itself outgrows the host, it is
  still killed; then the exits are terminal by design (an OOM kill of a container is never
  classified recoverable).

## DHCP lease loss recovery

The carrier holds its own DHCP lease. The guard classifies a lease change before it
revokes the generation, and the classification is write-once, like `driver_timeout`:

| Guard kind | Trigger | Class | Retry |
|---|---|---|---|
| `dhcp_lease_lost` | `deconfig`, `leasefail` or `nak`, or `lease_expired` | `lease_outage` | `waiting_for_dhcp`: 5, 30, 60, 120, then every 300 s, no count limit |
| `dhcp_address_changed` | `bound` or `renew` with a different IP | `recoverable` | the bounded 5/30/120 s retries |

- While waiting, a new generation that cannot obtain a lease (`DhcpUnavailable`, before any
  dependent) keeps the mode instead of ending it. It ends on `ready`, on operator stop, or
  on any other result, which then follows its own rule.
- `audio_recovery status` shows state `waiting_for_dhcp` and `dhcp outage attempts`.
- **Absent audio device.** `DeviceUnavailable` before any dependent (the configured device is
  unplugged or powered off when a generation starts) waits the same way, as state
  `waiting_for_device` with `device outage attempts`. Changing from one cause to the other
  restarts the delays. A device that is present but has the wrong identity, descriptor or
  permissions stays terminal, and so does unplugging it from a running generation.
- The strict proof: the driver's error is exactly the generation revocation, with no
  permission, OS or value error nested in it; the guard finishes its own revocation and exits
  with status 0 within 30 s; its record is unchanged; and the revocation log holds only the
  guard's lease reason and the teardown that follows it. Otherwise the failure is terminal.
- A retry happens only after `verify_closed` proves the stop. `address_lost` and every
  security, ownership, identity, DAC, policy or operator stop stay terminal.
- The unlimited retries do not change the exit rules: only exit 75 is restarted by
  systemd (see "Why systemd `Restart=` is not the safety net" above).

With a static carrier address (`carrier_network`, see
[porting](operations/porting.md#carrier-address-carrier_network)) there is no DHCP client and no
lease to lose, so neither kind occurs and the owner never waits for DHCP.

## Notification hook (optional)

The owner can run one program of yours when the recovery state changes, for example to send a
message to your phone. It is off unless you configure it. **This feature has been tested only
with synthetic tests. It has not yet been verified on real hardware or against a real
notification service.**

**What runs.** After `recovery-state.json` is written, and only if the state differs from the
last published one, the owner runs exactly:

```
<path> <state> <kind>
```

- `<state>` is one of `starting`, `ready`, `backoff`, `waiting_for_dhcp`, `waiting_for_device`,
  `stopped`, `terminal` or `exhausted` (see the table under "Heartbeat tolerance and stall recovery").
- `<kind>` is the guard's failure kind recorded with that state, for example `dhcp_lease_lost`,
  `guard_heartbeat_stall` or `driver_timeout`. It is `none` if there is none.
- Nothing else is passed: no message text, address or generation id. The environment holds only
  `PATH=/usr/sbin:/usr/bin:/sbin:/bin`. Input and output are `/dev/null`.
- The hook runs as **root**, in its own session. Keep it short.
- During a long outage each retry publishes `starting` and then the waiting state again, so the
  hook runs twice per retry (every 300 s in the end). Ignore the states you do not want in the hook.

**Install it.** [`config/system/garage-audio-notify.example`](../config/system/garage-audio-notify.example)
posts both words to a webhook. Its URL comes from a root-only file. Nothing installs it for you:

```sh
sudo install -o root -g root -m 0755 config/system/garage-audio-notify.example /usr/local/libexec/garage-audio-notify
sudo install -o root -g root -m 0600 /dev/null /etc/garage-audio/notify-webhook-url
sudoedit /etc/garage-audio/notify-webhook-url      # one line: the https:// URL
sudo /usr/local/libexec/garage-audio-notify ready none; echo $?    # sends one test message
sha256sum /usr/local/libexec/garage-audio-notify
```

Mode 0700 works too. Then pin the file in `/etc/garage-audio/audio-boot.json`, and start the
owner again when it suits you; it reads this key once, at its start:

```json
"notify_hook": {"path": "/usr/local/libexec/garage-audio-notify", "sha256": "<sha256-of-the-hook>"}
```

`"notify_hook": "disabled"`, or no key, means no hook. After you edit the hook, update its
`sha256`, or it no longer runs.

**Checks before every run.** The path is absolute; the hook is a regular file, not a symlink; the
file and every parent directory up to `/` belong to root and are not writable by group or others;
the sha256 matches. Otherwise the hook does not run.

**Limits.** A hook that runs longer than 10 s is killed with its process group. At most two run
at once; a further notification is dropped, not queued.

**It never affects recovery.** The hook runs in the background, and its result is ignored. Every
failure (refused file, dropped call, timeout, non-zero exit) is counted, logged as one fixed line
starting with `garage-audio notify hook:` in the owner's journal, and otherwise ignored. If the
`notify_hook` value is unusable the notifier stays off, but the boot configuration check refuses
the same value, so the generation does not start either.

**Delivery is best effort.** systemd kills a hook that is still running when the owner exits.
After a failure that nothing restarts (exit 1), the owner therefore releases its lock and then
waits up to 11 s for running hooks. It does not wait on a deliberate stop or before exit 75, so the
last message (`stopped`, or `exhausted` before a systemd retry) can be lost. A
host that is down sends nothing at all.

## Heartbeat tolerance and stall recovery

The independent guardian process publishes `guard-heartbeat.json` after each full
ownership pass; the owner's watcher compares its age against a tolerance.

- **Guardian exited** (the process is gone): immediate revocation, reason
  `independent_guard_lost`. Terminal, as before.
- **Guardian alive but heartbeat older than the tolerance**: the generation is still
  revoked and every owned container stopped (muted/fail-closed), but the failure
  is classified `guard_heartbeat_stall` in `guard-failure.json` with the measured
  staleness and the tolerance. This kind is **recoverable** through the existing
  bounded Supervisor (5/30/120 s, at most three in 600 s, three in total until the 6-hour reset, then
  `exhausted`); no new delays or caps exist. Before any new generation the usual
  `verify_closed()` proof must succeed, so a stop that cannot be proven fails closed
  and is terminal.
- The stalled guardian is terminated (bounded wait, then killed) so it cannot outlive
  the generation. If it cannot be proven gone the failure is terminal.
- The watcher stops the guardian before it writes the stall, and the lifecycle driver
  can see the guardian gone first. The driver therefore waits (bounded by the terminate
  and kill waits plus a margin) for the watcher's final verdict before classifying the
  failure, and classifies it terminal if no verdict arrives in time. A heartbeat that is
  missing, torn or malformed counts as missing (staleness runs from the last good value
  or the watcher start); any unexpected watcher error is a terminal revocation.
- The stall is written once. It is never written over an existing terminal
  classification, `guard-revoked.json` or `authority/revoked.json`, and a late write
  by the stalled guardian cannot replace it. Loss of the owner, DHCP client or
  receiver process, `address_lost`, namespace or generation change, ownership mismatch,
  permission/OS/value errors, a deliberate stop and an existing revocation remain
  terminal. A lost lease or changed address follows "DHCP lease loss recovery" above.

`GARAGE_AUDIO_GUARD_HEARTBEAT_TOLERANCE` sets the tolerance in seconds (a number
from 10 to 300, default **12**). It is read once when the carrier is constructed; an
unparsable, non-finite or out-of-range value stops startup with an error that does not
echo the value, rather than falling back to a weaker setting. The earlier fixed 2 s
was shorter than one guard pass can legitimately take: each pass makes one batched
`docker inspect` (own 6 s timeout) plus a namespace probe (2 s), and a pass that times
out publishes nothing. The minimum of 10 s is above that 8 s worst-case successful pass,
so a healthy but slow pass can never be classified as a stall. 12 s allows one such slow pass plus scheduling delay under
memory/swap pressure while a hung guardian is still detected within seconds. Do not raise it to hide a persistent fault;
prefer `config/system/garage-audio-network.service.d-resource-protection.conf.example`
(copy by hand; nothing installs it) to keep the unit resident and scheduled; see
"Resource protection and its limits" above for what it does not cover.

Inspect state without side effects:

```
python3 -B -m garage_audio.audio_recovery status [--root PATH] [--json]
```

It only reads: it takes no lock, writes nothing, never creates the root, and exits 2
if the root is missing or unreadable. It reports the generation, recovery state,
retry count, the effective heartbeat tolerance as read from the status process's own
environment (labelled as such; an invalid value is reported as invalid, never echoed; the
owner unit's `Environment=` may differ), the last guard failure (kind, staleness,
tolerance), last revocation
reason, driver failure and heartbeat age (`time.monotonic`, system-wide on Linux; an
age from another boot is shown as unknown), plus a plain explanation of each state:

| state | meaning | operator action |
| --- | --- | --- |
| unknown | no `recovery-state.json` under the root (never ran, or removed) | check the service manager first |
| starting / ready | a generation is being admitted / admitted (not playback proof) | none |
| backoff | a recoverable failure (owned workload crash, guard heartbeat stall, driver timeout, changed DHCP address); the Supervisor will retry on its own | wait; do not restart |
| waiting_for_dhcp | the DHCP lease was lost or cannot be obtained again; retried without a count limit | check the router and link; do not restart |
| waiting_for_device | the configured audio device is absent or powered off; retried without a count limit | switch the device on |
| stopped | deliberate stop | start the owner when wanted |
| terminal | a security or ownership failure or unrecoverable cleanup | find the cause first; then `systemctl start` the owner |
| exhausted | recoverable failures hit the retry cap | fix the underlying load/fault, then `systemctl start` the owner |

Restart only with `systemctl stop`/`start` on the owner, never by manipulating
containers directly. Terminal and exhausted exits with status 1 require an
explicit start; systemd restarts only exit 75.

## Startup sound risk: important activation prerequisite

This is ordinary **hardware** mode, not a silent qualification. Fresh worker OFF
and muted/-90 DSP startup are real safeguards but **not a persistent mute**:
`audio_container.open_muted_device` verifies initial mute then explicitly unmutes
to the fixed unity ceiling once a ticket qualifies. `audio_observer.ReceiverState.accept`
creates a fresh ticket on authenticated `playback_changed: playing`, including a
provider-originated delta after reconnect. It cannot distinguish human Play from
an autonomous provider resume delta. A snapshot does not suffice; an actual delta
plus active/auth/MA corroboration can. Thus there is no forced Play/record call,
but retained Spotify/provider state can produce audible resume after startup.
Public Stop is silence-only, not a durable startup inhibition; changing saved
volume can be superseded by Spotify-authoritative volume and is not a proof of
silence. Do not claim ordinary startup guarantees inaudibility.

Before activating while audible playback is forbidden, establish a physical
speaker/amplifier mute or disconnection that cannot be undone by this software,
or obtain explicit acceptance of this precise provider-resume risk. Do not weaken
ownership checks, change permissions, replace hardware mode or invent credentials
to get past this prerequisite. No recording is needed for discovery checks.

## Frozen deployment and rollback (host administrator only)

An existing safe alternative is `compose.audio-standby.yaml` applied LAST. It
removes hardware mappings/policy and denies prepare/delta/start, requires an
existing consumed terminal ledger (never issue a fresh attempt), and creates no
scalar readers, capture or DSP children. The lifecycle preserves the inspected
external-r18 no-device and terminal-standby status checks before transport/observer
start. This supports discovery even if the provider emits resume deltas; it does
not enable ordinary listening. Keep the normal retained transport/image inputs,
and supply only the existing consumed policy/store credential-free references in
a frozen environment file. Never use scalar mode as a discovery workaround.

Pause source writers. Freeze a committed SHA and SHA256 inventory of exactly:
`garage_audio/audio_receiver.py`, `garage_audio/audio_network.py`,
`garage_audio/audio_recovery.py`, `scripts/audio-lifecycle.py`,
`scripts/audio-lifecycle-policy.py`. Keep all receipts **outside** the candidate.
Retain copies/hashes of the current installed receiver/network modules and systemd
unit, and the existing external-normal-r20 driver. Reuse installed unaffected
modules, images, Compose inputs, device policy, retained provider state and secret
references. Do not rebuild or deploy unrelated calibration/UI sources.

On the audio host, require sufficient disk capacity, no competing lifecycle and
the sound-risk prerequisite above. Stop only `garage-audio-network.service` (and
its lifecycle-owned enrollment helpers); verify prior containers stopped. Stage
the three host modules into `/usr/local/libexec/garage-audio-network/garage_audio/`
atomically, root-owned 0644. Stage the two scripts into a root-owned immutable
release directory. A unit drop-in changes **only** ExecStart to:

```
/usr/bin/python3 -B /opt/garage-audio/releases/<committed-sha>/audio-lifecycle.py
```

Retain WorkingDirectory/PYTHONPATH, logs and the existing unit ownership. The base unit's
`Restart=no` stays in force; only exit 75 is retried, through the drop-in's
`RestartForceExitStatus=75`.
Allow enough graceful stop time for existing bounded guardian cleanup
and enrollment stop. Reload the unit and start only that owner. No blanket
container restart policy, Docker pull, host reboot or other workload change.
Verify installed hashes against the frozen inventory, unit state, new boot/input
and hardware-preadmission receipts, stable pinned receiver/listener and current
LAN `_spotify-connect._tcp` advertisement. Query private receiver authentication
using fixed nonsecret projections only; never dump its WS responses/credentials.
Verify current worker OFF/no children/no open device/no qualification and do not
issue Play or start recording. Phone visibility and physical silence remain
separate, unproven unless actually observed.

Rollback: stop the same owner; verify its generation closed; restore the retained
module bytes and unit/drop-in, reload systemd. Start the old owner only under the
same sound-risk prerequisite. A rollback can restore the original scanner fault;
do not repeatedly restart a terminal security failure. Preserve failed receipts.

## Validation

`python3 -B -m unittest discover -s tests -p audio_recovery.py -v` exercises real
supervisor/entrypoint code with synthetic Docker, systemd and policy responses:
cleanup ordering, policy-before-transport, OFF-before-observer, classified retry,
permission failure, intentional stop, cleanup failure, backoff/caps/exhaustion,
duplicate-owner lock and no Play/record calls. This is not live crash injection,
rendered UI, authentication, physical audio, or provider-resume proof.
`tests/audio_receiver_scan.py` uses isolated Linux UID1000 real sockets and
controlled proc errors, with no audio devices or network access. Retain the
expected old-source reproduction failure as well as the patched result.

## Reviewed follow-up (source only, not activated)

Cleanup now attempts every owned-helper stop, generation revocation, peer cleanup
and lock release even when an earlier helper times out. Timed-out owned children
receive a bounded kill/reap attempt; such a cleanup timeout remains terminal and
cannot authorize a replacement generation (the later `driver_timeout` rule above concerns
the initiating driver call, and still requires the complete `verify_closed` proof). An unsuccessful close can be retried.

The private `recovery-state.json` diagnostic has schema 1, a fresh owner invocation
ID, current admitted generation (null during startup), monotonic observation time,
retry count, and starting/ready/backoff/stopped/terminal/exhausted state. Ready means
the existing startup policy/OFF checks, stable receiver ownership admission and
nonempty verified pairing-listener admission completed; it does not prove Spotify
authentication, phone discovery or listening.
Terminal generation exceptions retain counts without including exception messages.
This receipt is never playback authority.

Public status/Stop/Pause now accepts a constrained standby readback: OFF, no device,
no children or scalar readers, consumed terminal ledger, and no physical success
claim. Qualification attempt identifiers remain private. Worker readiness is a
small enum derived from existing network validity and fresh observer metadata;
its separate metadata timestamp never renews playback authority or mints a ticket.
The dashboard distinguishes standby, missing observation/auth/active device,
waiting for fresh Play, waiting for source corroboration, and software playing or
paused. Phone visibility and audibility remain unverified. Fosi first-play volume
guidance is also shown in the Docker view.

A deterministic virtual-clock characterization confirmed that a successful Docker
inspection could exceed the earlier fixed two-second guardian-heartbeat budget.
That finding is addressed by "Heartbeat tolerance and stall recovery" below; the
guardian's authority expiry rules and complete ownership/lease checks are unchanged
and a healthy tick is still never published before those checks complete.

Focused tests: `python3 -B -m unittest discover -s tests -p audio_guard_heartbeat.py -v`
(heartbeat tolerance, stall and driver-timeout classification/recovery, batched inspect and status; fakes only),
`python3 -B -m unittest discover -s tests -p audio_review_fixes.py -v`,
`python3 -B -m unittest discover -s tests -p audio_recovery.py -v`,
`python3 -B -m unittest discover -s tests -p audio_readiness.py -v`, and
`node --test web/tests/speakers.test.js`. These use synthetic process/IPC/time seams
and UI fixtures, not live Docker, authentication, devices or audio.

### Canonical disposition (R1–R5)

- **R1 accepted with correction:** complete owned-helper cleanup despite timeouts.
  Revocation must prove all owned containers stopped and, when required, software
  children closed; merely writing a revocation receipt is not successful cleanup.
- **R2 accepted with correction:** private recovery transitions and diagnostics;
  publish ready only after receiver and pairing admission, never merely startup.
- **R3 accepted with correction:** constrained standby/public readiness projection.
  Rejected events never refresh readiness metadata; slow accepted events retain
  receipt time, not completion time. Metadata never renews playback authority.
- **R4 wording accepted, visual acceptance limited:** standby/readiness and Fosi
  guidance rendered in a local browser fixture at 1440×1000 and 390×844 for standby,
  waiting-for-Play and playing. Keyboard focus/Tab, native anchor and reload were
  exercised. Narrow sticky navigation overlaps upper content on focus-scroll;
  whether this predates the changed lines is not established. Full-app selected
  navigation, authentication/reconnect, phone and hardware remain unverified.
  This is not a clean narrow-screen visual pass or a live playback claim.
- **R5 deferred:** deterministic inspection-budget characterization only. No live
  timing fault is established and no guardian freshness/authority boundary changed.

Supported isolated Linux validation used Python 3.13.16 and Agents SDK 0.23.1:
52/52 application tests passed, zero skips. The subsequently corrected FILE/HTTP
IPC status/Stop/Pause journey passed separately. Frontend tests passed 84/84 with
zero skips. These are software/fixture results, not production or physical proof.
Private full logs, source inventories, failed attempts and browser screenshots
are retained outside the repository in the integration/check receipts. The stale
configuration-operation IPC expectation was corrected rather than weakening the
production schema. No inference, playback or recording was performed.

### Matching activation and rollback prerequisite

Source integration is separate from deployed `64440af`. This follow-up additionally
changes `audio_container.py`, `audio_public.py` and `web/speakers.js`; the earlier
five-file host-only procedure **cannot install the complete feature**. No live
activation is authorized by this review or its source tests.

Before a separately authorized activation, the existing owner must establish
actual playback state and the sound-risk safe point above. Pause writers and
freeze the committed source SHA, exact host module/script inventory, worker image
digest, dashboard image/assets digest and matching Compose/configuration inputs.
Retain known-good installed host bytes/unit and worker/dashboard image references
with their matching configuration for rollback; keep private state, credentials
and transient receipts outside shipped inputs. Preserve credential references,
device policy, ownership and consent boundaries, and unrelated workloads.

Install host, worker and dashboard as one compatible frozen release using the
existing lifecycle owner, not a host-only upgrade. Verify installed hashes/digests
and the actual public status/Stop/Pause boundary, standby versus hardware mode,
receiver/pairing admission and freshness/readiness projection. Rediscover supported
operations on reconnect; never replay old sound authority. Only user-originated
Spotify playback can establish the ordinary listening journey and audible result;
software playing/discovery alone cannot. No agent-forced Play is part of this work.

Rollback must stop the same owner and prove its generation closed before restoring
the retained matching host/unit, worker and dashboard inputs. Preserve failures
and private state; restart the old owner only under the same safe-point prerequisite.
Do not mix old worker/public schemas with new dashboard assets or erase retained
provider state. Activation, rollback execution and physical listening remain unrun.
