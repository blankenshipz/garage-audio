# Troubleshooting

This page covers the Docker "network owner" stack (generation B in the
[architecture](../design/architecture.md#1-two-generations-in-one-tree)). Every command,
path, message and number below was checked against the source. **None of it was exercised
on audio hardware while writing this page**, and nobody but the author has run this stack.
Where a statement is advice rather than something the code does, it says so.

Placeholders: `192.0.2.10` (the audio host's LAN address), `<user>@<audio-host>` (an SSH
target), `/srv/garage-audio` (an install root), `<state-root>` (the owner's state
directory, `/var/lib/garage-audio-network` unless you changed the code).

## Rule zero

The generation's containers are created with `restart: "no"` on purpose
(`compose.audio-network.yaml`, `compose.audio-boot.yaml`; `audio_boot.Boot.create` rejects
any role whose restart policy is not `no`).

* **Never `docker start`, `docker restart` or `docker rm -f` a generation container or the
  carrier.** A container started by hand is not registered with the guard, has no valid
  authority for its generation, and can leave the carrier's MAC address held.
* **Never add a restart policy** to these services.
* **Recover only through the owner unit:**

  ```sh
  sudo systemctl start garage-audio-network.service     # after it stopped or failed
  sudo systemctl restart garage-audio-network.service   # to replace a running generation
  ```

* **Starting the owner can make sound.** It runs the worker in hardware mode, and a retained
  Spotify session can resume by itself. Turn the amplifier down or disconnect the speakers
  first, unless you have accepted that risk. See "Startup sound risk" in
  [audio-recovery.md](../audio-recovery.md).
* Do not loop restarts on a `terminal` state. Find the cause first.

## First look (read-only)

On the audio host:

```sh
systemctl status garage-audio-network.service --no-pager
journalctl -u garage-audio-network.service -n 200 --no-pager
docker ps --all --filter label=garage.audio.generation
sudo python3 -B -m garage_audio.audio_recovery status --root <state-root>
```

About the last command (`garage_audio/audio_recovery.py`, `main`):

* The only subcommand is `status`. Its flags are `--root PATH` (default
  `/var/lib/garage-audio-network`) and `--json`.
* It takes no lock and writes nothing.
* It exits 2 with `status root not found: <path>` if the directory does not exist, and 2
  with `cannot read the status root; ...` if it is unreadable. The state directory is
  created with mode 0700 by root, hence `sudo`.
* It must run where the `garage_audio` package is importable: from a checkout, use
  `PYTHONPATH=<checkout>`. Where the package lives on an installed host depends on the
  release layout, which the repository does not document.
* It reads receipts. It does **not** prove that the owner or its containers are running;
  its own output says so. Confirm with `systemctl status`.

The states it reports (`STATE_HELP` in the same file):

| State | Meaning | What to do |
|---|---|---|
| `starting` | A generation is being created or admitted | Wait. Do not start a second owner |
| `ready` | Policy, worker-off, receiver and pairing checks passed. Not proof of Spotify login, discovery or sound | Nothing |
| `backoff` | A retryable failure (owned workload crash, guard heartbeat stall, driver timeout) closed the generation; the owner is waiting 5, 30 or 120 s | Wait. Do not restart it |
| `stopped` | Stopped deliberately | `systemctl start` when ready |
| `terminal` | A security, ownership, identity, lease, permission or unclassified failure. Never retried by the owner | Fix the cause, confirm no generation containers run, start once |
| `exhausted` | The three retries of this owner invocation are used up. The cap never resets | Fix the cause, then start once |
| `unknown` | No `recovery-state.json` under that root | Check that the root is right and that the owner has ever run |

Receipts of the newest generation:

```sh
sudo sh -c 'g=$(ls -td /var/lib/garage-audio-network/generation-* | head -1); echo "$g"; ls "$g" "$g/authority"'
```

Files you may find there, and who writes them:

| File | Content |
|---|---|
| `driver-failure.json` | Exception class name, errno, and the `recovery` classification (`recoverable`, `preadmission`, `terminal`). No message text (`scripts/audio-lifecycle.py`) |
| `guard-failure.json`, `guard-revoked.json`, `authority/revoked.json` | Why the guard ended the generation (`kind` or `reason`) |
| `guard-heartbeat.json` | Time of the guard's last full pass |
| `lease.json`, `lease-events.jsonl` | The DHCP lease and its history (`scripts/bootstrap-audio-network.py`) |
| `dhcp.stdout`, `dhcp.stderr`, `dhcp-packets.txt`, `capture.stderr` | Output of `busybox udhcpc` and of the `tcpdump` that records DHCP packets |
| `generation.env`, `boot-inputs.json`, `boot-ready.json` | The per-generation Compose variables, role container ids and image ids |
| `policy-<ns>.stdout`, `.stderr`, `.exit` | One set per policy-admission attempt. stdout holds `safe_error_class` on failure |
| `hardware-preadmission.json` | The worker's status when it was required to be off |
| `receiver-preadmission.json`, `receiver-listener.json`, `pairing-listeners.json` | Soloist listener ownership and the pairing ports that were opened |
| `retained-settings-before.json` | A private copy of Music Assistant's `settings.json` before the bind and publish addresses were rewritten |

The worker also writes `<generation>-<segment>.capture.stderr` and `network-closed.json`
to the `audio-evidence` volume (`garage_audio/audio_container.py`, `audio_boot.py`).

MCP equivalents, if an MCP server is still reachable:

* Ops MCP (read tools): `get_status`, `diagnose`, `get_supervisor_state`, `get_heartbeat`,
  `get_containers`, `get_recent_logs`, `plan_recovery`, `check_music_assistant`.
* Dashboard MCP: `garage_status`, `garage_capabilities`, and operation `audio.status`
  through `garage_operation`. The dashboard MCP server runs inside the dashboard container,
  so if the stack is down it cannot connect at all.

## Symptom table

| Symptom | Go to |
|---|---|
| Speakers visible in Spotify, shows playing, **no sound**, reason `capture_connect_failed` | [The PipeWire socket permission race](#the-pipewire-socket-permission-race) |
| Speakers visible, pressed Play, nothing; readiness `waiting_for_play` | [Visible but will not play](#spotify-device-visible-but-will-not-play) |
| Speakers visible, status `playing`, still silent | [Playing according to software, silent in the room](#playing-according-to-software-silent-in-the-room) |
| Speakers missing from Spotify | [Device missing from Spotify](#device-missing-from-spotify) |
| Owner fails at boot with a name-resolution or connection error | [DNS and transient network errors at startup](#dns-and-transient-network-errors-at-startup) |
| Everything stopped after the router handed out a different address | [The address changed (DHCP)](#the-address-changed-dhcp) |
| `Address already in use`, or `dedicated carrier MAC still owned after bounded wait` | [Carrier MAC still held](#carrier-mac-still-held) |
| `bounded DHCP admission timed out` or `DHCP helper exited` | [No DHCP lease](#no-dhcp-lease) |
| State `terminal` with a permission error after reboot or USB replug | [Device node ownership](#device-node-ownership-after-reboot-or-replug) |
| `USB identity/capabilities changed` or `UMC card missing or ambiguous` | [Device identity](#device-identity-failures) |
| `guard_heartbeat_stall` | [Guard heartbeat stall](#guard-heartbeat-stall) |
| Speakers vanished from Spotify, **all containers exited 137**, driver failure class `TimeoutExpired`, or guard failure `driver_timeout` | [Out of memory](#out-of-memory-all-containers-exited-137) |
| Other guard revocation reasons | [Guard failures](#other-guard-failures) |
| Boot configuration rejected | [Boot configuration errors](#boot-configuration-errors) |
| Owner restarted during a package upgrade | [needrestart](#the-owner-was-restarted-by-a-package-upgrade) |
| Ops MCP `dsp_*` tools return `camilladsp_unreachable` | [CamillaDSP websocket not reachable](#camilladsp-websocket-not-reachable-by-design) |
| Dashboard answers 403 | [Dashboard 403](#dashboard-403-host-and-origin-checks) |
| Dashboard MCP will not connect | [Dashboard MCP](#dashboard-mcp-will-not-connect) |
| Ops MCP refuses to start, or `--check-config` fails | [Ops MCP configuration errors](#ops-mcp-configuration-and-token-errors) |
| An ops tool returns `write_disabled` | [Ops MCP gates](#an-ops-mcp-tool-returns-write_disabled) |
| Music Assistant web UI unreachable on the carrier's address | [MA web UI](#music-assistant-web-ui-is-not-reachable-from-the-lan) |

## The PipeWire socket permission race

**Symptom.** The device appears in Spotify, the app shows the track playing, the room is
silent. `audio.status` reports reason `capture_connect_failed`.

**Cause.** PipeWire creates its native socket with mode 0755. The device worker runs as a
different uid (1002) and needs group write access through gid 1003. The socket lives on
the persistent `audio-pipewire` volume, so a stale socket file can survive an unclean stop.
Before the fix, the transport's readiness wait could accept the stale file; PipeWire then
recreated the socket as 0755, `pw-record` could not connect, CamillaDSP got end-of-file and
exited, and Spotify kept showing "playing". (The pre-fix behaviour is described from the
comment in `scripts/container-transport`; the old code was not re-run.)

**The fix, in `scripts/container-transport`** (shipped in v0.1.0):

1. If `garage-pipewire.lock` is held by a live PipeWire, exit 1 with
   `container-transport: <path>.lock is held by a running pipewire; refusing to remove its socket`.
2. Otherwise remove the stale socket and lock before starting PipeWire.
3. Wait up to 10 s (100 tries of 0.1 s) for the new socket. Exit 1 with
   `pipewire exited before creating <path>` or `timed out waiting for pipewire socket`.
4. `chgrp 1003` and `chmod 0660` the socket.
5. Verify exactly `socket 1003 660`, else exit 1 with
   `container-transport: pipewire socket must be a socket, group 1003, mode 0660 (found: ...)`.

Separately, the worker now treats a capture process that exits within 0.5 s of starting
(`CAPTURE_STARTUP_WINDOW` in `garage_audio/audio_container.py`) as `capture_connect_failed`
and halts, instead of reporting "playing".

**What to check.**

```sh
# The transport's own messages. Find the container by its Compose service label.
docker ps --all --filter label=garage.audio.generation \
  --filter label=com.docker.compose.service=audio-transport --format '{{.ID}} {{.Status}}'
docker logs <that-id> 2>&1 | grep container-transport
```

* `audio.status` through the dashboard (`garage_operation`) shows `reason`.
* The worker's capture stderr is on the `audio-evidence` volume as
  `<generation>-<segment>.capture.stderr`.
* An `audio-transport` exit with status 1 is a `recoverable` crash
  (`audio_recovery.check_dependent`), so the owner retries it by itself within its budget.

**Fix.** If you see this on v0.1.0 or later, the image in use probably predates the fix:
the script is copied into the audio image at build time (`Dockerfile.audio`), so rebuild
the audio image, pin the new image id in the boot configuration and restart the **owner**.
Do not `chmod` the socket by hand inside a running container and do not restart the
transport container directly.

Tests that cover this: `tests/audio_transport_socket.py`, `tests/audio_capture_failure.py`.

## Spotify device visible but will not play

**Symptom.** You press Play; nothing happens. `audio.status` shows readiness
`waiting_for_play` (the readiness values are `standby`, `network_unavailable`,
`observation_unavailable`, `receiver_unavailable`, `awaiting_source`, `waiting_for_play`,
`playing`, `paused`; `audio_container.py`, `status`).

**Cause.** The worker opens the DAC only for a fresh, authenticated "playing" *transition*
seen by the observer. A session that was already in the playing state when the observer
(re)connected is a snapshot, not a transition, and is ignored
([spotify-only-quickstart.md](../spotify-only-quickstart.md)).

**Fix.** Press Pause, then Play, in the Spotify app. Do not restart anything.

Other readiness values point elsewhere: `network_unavailable` means the generation's
authority is gone (look at the guard receipts); `observation_unavailable` means the worker
has had no observer event within its 3 s watchdog (is `audio-observer` running?);
`receiver_unavailable` means Soloist is not active and logged in.

## Playing according to software, silent in the room

If `audio.status` says `playing` with no failure reason, the software path believes it is
delivering audio. What remains is outside it:

* Only outputs 3 and 4 are routed (plus 5 for a sub, if the device policy lists
  `[3, 4, 5]`). Outputs 1 and 2 are never used (`STEREO_OUTPUTS`, `SUB_OUTPUTS` in
  `garage_audio/audio_device.py`).
* The DSP applies at least 6 dB of headroom, and Spotify's own volume applies on top.
* Amplifier power, input selection and gain.

Software state such as `dsp.mute` or readback is not evidence about the room
(`skills/garage-audio/SKILL.md`).

## Device missing from Spotify

Work through, in order:

1. **Is the owner `ready`?** `audio_recovery status`. The pairing ports are opened in the
   carrier's firewall only after Soloist's listener has been stable for 3 s and verified
   (`scripts/audio-lifecycle.py`). Before that the device cannot be reached even if it is
   advertised.
2. **Were pairing ports opened?** `pairing-listeners.json` in the generation directory
   lists `ports`. An empty list with `indeterminate_ingress_closed: true` means the
   listener could not be classified and ingress stayed closed.
3. **Is it advertised?** From another machine on the same network:

   ```sh
   avahi-browse -rt _spotify-connect._tcp          # Linux
   dns-sd -B _spotify-connect._tcp local.          # macOS
   ```

4. **Is the phone on the same layer-2 network?** Discovery is mDNS. A guest Wi-Fi network
   or a separate VLAN will not see it. On iOS the Spotify app also needs the Local Network
   permission ([spotify-only-quickstart.md](../spotify-only-quickstart.md)).
5. **Is the owner not running at all?** Follow the state table above. The agent skill has
   the same runbook over SSH (`skills/garage-audio/SKILL.md`).

## DNS and transient network errors at startup

**Symptom.** The owner fails shortly after boot. The journal or a `policy-*.stdout`
receipt names `ClientConnectorDNSError`, `ClientConnectorError`, `gaierror`, or the text
"Temporary failure in name resolution", "Name or service not known", "Connection refused".

**Cause.** The policy-admission script (`scripts/audio-lifecycle-policy.py`) runs inside
the dashboard container and connects to `http://music-assistant:8095`. While Music
Assistant or the resolver is still starting, that fails.

**What the code does** (`garage_audio/audio_recovery.py`, `scripts/audio-lifecycle.py`):

* Within one generation the policy script is retried every 2 s for up to 45 s.
* If it still fails and the last attempt's stdout names a class in
  `TRANSIENT_CLASS_NAMES`, the failure is raised as `TransientNetworkError` and classified
  `preadmission`. `gaierror` with `EAI_AGAIN`, `EAI_NONAME` or `EAI_NODATA`, `ECONNREFUSED`
  and `ECONNRESET` are treated the same way, also when wrapped or stringified.
* The supervisor then waits **5 s, 30 s and 120 s** before the first, second and third
  retry (`Supervisor.delays`). There are at most **three retries per owner invocation**,
  and the cap does not reset.
* When the budget is spent on a `preadmission` failure the owner exits with status **75**
  (`EX_TEMPFAIL`). Any other final failure exits 1.
* Any `PermissionError` anywhere in the exception chain makes the failure `terminal`
  regardless.

**What systemd does** depends on the installed unit files:

* The recovery drop-in (`config/system/garage-audio-network.service.d-recovery.conf`) sets
  `RestartForceExitStatus=75`, `RestartSec=60`, `StartLimitBurst=4` and
  `StartLimitIntervalSec=1800`. With it, an exit 75 is retried after 60 s, at most 4
  starts in 30 minutes.
* Without that drop-in, nothing in the repository tells systemd to treat 75 specially.
* **Discrepancy to be aware of:** the drop-in's comment says "`Restart=no` is retained for
  every application/security exit (status 1)", but the base unit in this repository
  (`config/system/garage-audio-network.service`) sets `Restart=on-failure` with
  `RestartSec=3`, and the drop-in does not override `Restart=`. Read literally, the two
  shipped files together would also restart the owner after a terminal exit 1 (limited by
  the start limit). [audio-recovery.md](../audio-recovery.md) speaks of retaining
  `Restart=no`, so the unit on the reference host probably differs from the shipped base
  unit. This was derived from reading the files, not from a running system. Check with
  `systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus -p StartLimitBurst`.

**What to do.**

* State `backoff`: wait.
* State `exhausted`, or the unit is in a start-limit failure: fix name resolution first
  (is the resolver up, is the Music Assistant container healthy?), then
  `sudo systemctl reset-failed garage-audio-network.service` if the start limit was hit,
  and `sudo systemctl start garage-audio-network.service` once.
* A genuinely wrong hostname ends the same way after the three retries. The widened
  classification costs at most 5 + 30 + 120 s.

Tests: `tests/audio_recovery.py`.

## The address changed (DHCP)

**Symptom.** Playback stops and the generation is revoked with reason
`lease_lost_or_address_changed`, `lease_expired` or `address_lost`
(`garage_audio/audio_network.py`, `guard_main`).

**Cause.** The carrier namespace takes its own DHCP lease with its own MAC address. The
guard treats a different address as the end of the generation, by design: Music
Assistant's stream and web-server publish address was written for that lease
(`audio_boot.Boot.network_settings`), and the dashboard's `music-assistant` host alias was
generated for it (`compose.audio-network.yaml`, `GARAGE_AUDIO_LAN_LEASE`). A renewal with
the **same** address does not end the generation.

**What happens next.** A new generation takes a new lease and regenerates all of that, if
the owner starts again. The path is now traced:

- **Lost lease** (`deconfig`, `leasefail` or `nak` from the DHCP client, or `lease_expired`):
  the guard records kind `dhcp_lease_lost` before it revokes. The failure is classified as
  `lease_outage`, and the Supervisor publishes `waiting_for_dhcp`. It retries with delays of
  5, 30, 60, 120, then every 300 s, **without a count limit**. This includes the time when a
  new generation cannot get a lease (`DhcpUnavailable`). The mode ends when the generation
  is `ready`, on operator stop, or on any other result (which is then handled by its own
  rule).
- **Changed address** (`bound` or `renew` with a different IP): kind `dhcp_address_changed`,
  retried by the existing bounded 5/30/120 s retries.
- **Still terminal:** `address_lost` and every security, ownership, identity, DAC, policy
  or operator stop.
- A retry happens only after `verify_closed` proves the stop of the previous generation.

Look at `driver-failure.json` `recovery` and at `audio_recovery status` (state
`waiting_for_dhcp`, with `dhcp outage attempts`).

**Advice (not tested on any installation):** give the carrier a fixed address with a DHCP
reservation on your router, so the address does not change. For that you need the
carrier's MAC address. This page does not print it, because it is the author's value:

```sh
# From the source: the constant named MAC, just below IMAGE.
grep -n '^MAC *=' garage_audio/audio_network.py

# Or from a running generation, as root (the carrier container is named gaudio-net-<id>-carrier):
pid=$(docker inspect --format '{{.State.Pid}}' "$(docker ps -q --filter name=-carrier)")
sudo nsenter -t "$pid" -n ip link show ga-lan
```

Note that this MAC is a fixed constant, the same for every installation of this source.
Two installations on one LAN would collide. If that applies to you, see
[porting](../operations/porting.md#network-parent-interface-carrier-mac-carrier-image).

**What not to bookmark.** The dashboard is published on the *host's* address
(`GARAGE_LAN_IP`, port 8098), not on the carrier's lease. Nothing you use day to day
should depend on the carrier's address.

## Carrier MAC still held

**Symptom.** `RuntimeError: dedicated carrier MAC still owned after bounded wait: ...`, or
`ip` reports "Address already in use" when bringing up `ga-lan`.

**Cause.** A previous carrier's namespace has not yet released the macvlan. The new
carrier waits up to 20 s (`MAC_RELEASE_WAIT`) and never deletes the old link itself.

**Fix.** Usually none: this happens before any dependent exists, so it is a
`preadmission` failure and the supervisor retries. If it persists, look for a leftover
container that still holds the address (`docker ps --all --filter label=garage.audio.generation`)
and for a second owner. Do not delete network links by hand. A host reboot clears a
namespace that is truly stuck.

## No DHCP lease

**Symptom.** `bounded DHCP admission timed out` or `DHCP helper exited`.

**Cause.** `busybox udhcpc` did not get a `bound` event within 16 s (80 polls of 0.2 s).
Typical reasons, as general networking advice rather than tested findings: the switch or
access point does not allow a second MAC address on that port, the parent interface is a
Wi-Fi client interface (macvlan generally does not work there), the DHCP pool is full, or
the `parent_interface` in `/etc/garage-audio/audio-boot.json` is not the interface on
your LAN (it is validated for shape only; a well-formed name of a missing interface fails
later, at `ip link add`).

**Check.** `dhcp.stderr`, `dhcp-packets.txt` and `capture.stderr` in the generation
directory; `ip link` for the parent interface.

## Device node ownership after reboot or replug

**Symptom.** State `terminal`; `driver-failure.json` shows `"class": "PermissionError"`;
the code's message is `exclusive numeric UID1002/GID1003 mode0600 required`.

**Cause.** The UMC1820's playback and control nodes must be owned by uid 1002, gid 1003,
mode 0600 (`audio_device.validate_inventory`). A udev rule sets that at every plug, but
udev skips an `OWNER:=` rule whose uid has no passwd entry, so the rule depends on the
`garage-dac` account from `/etc/sysusers.d/garage-audio.conf`.

**Check.**

```sh
ls -ln /dev/snd/
getent passwd 1002
cat /etc/udev/rules.d/99-garage-audio-docker.rules
```

**Fix.** Re-run the bootstrap that installs the rule, the account and the policy file,
`scripts/bootstrap-container-audio.py --policy /etc/garage-audio/docker-device.json` (or
`--serial <SERIAL>`). Without `--apply` it only inspects and prints what it found.
`--apply` needs root plus `--frozen-inventory`, `--candidate-sha256` and
`--receipt` (see [install](../operations/install.md#5-device-bootstrap)). Do not `chown`
the nodes by hand as a fix: it does not survive the next replug.

## Device identity failures

| Message (`garage_audio/audio_device.py`, `host_config.py`) | Meaning |
|---|---|
| `UMC card missing or ambiguous; no fallback` | No ALSA card, or more than one, has the id `UMC1820`. Check `cat /proc/asound/cards` |
| `USB identity/capabilities changed; no remap or fallback` | Vendor, product or **serial** of the connected interface differs from the identity in the device policy, or the playback descriptor is not 12 channels `S24_3LE` at 48 kHz. Check `cat /proc/asound/card*/stream0` and the serial (porting, [USB serial](../operations/porting.md#to-use-your-own-umc1820)) |
| `validated policy identity required; no discovery fallback` | The identity handed to the device check did not come from a validated policy |
| `device policy identity changed; revoke current generation` | `/etc/garage-audio/docker-device.json` changed while a generation held the device |
| `ambiguous USB alternate setting` | The playback section of `stream0` lists more than one channel count, format or rate line |
| `identity.serial: 1-32 ASCII letters/digits required; no fallback to discovery`, `identity.serial: placeholder value; set the real USB serial of this interface`, `identity.serial: string required (...)` | The serial in the device policy (or given to the bootstrap with `--serial`) is missing, malformed or a template value such as `<SERIAL>` |
| `exact reviewed UMC policy required` (optionally `: keys ...` or `: identity keys`) | Apart from the serial, `/etc/garage-audio/docker-device.json` does not equal the reviewed model (`MODEL`, `CAPABILITIES`, uid 1002, gid 1003, outputs `[3, 4]` or `[3, 4, 5]`), with exact types, or has duplicate keys |
| `immutable root-owned device policy required` | That file is not a root-owned regular file, is group or world writable, or is larger than 4096 bytes |
| `private device ownership lock required` | `/var/lib/garage-audio/device-lock/owner.lock` is not a regular file owned by uid 1002 with mode 0600 |

Another UMC1820 needs only its serial in the device policy, which the bootstrap writes. A
different interface model is a source edit. See
[porting](../operations/porting.md#usb-serial-and-the-hardware-model).

## Guard heartbeat stall

**Symptom.** Guard failure kind `guard_heartbeat_stall`; state `backoff` or `exhausted`.

**Cause.** The guard makes one pass every 0.2 s and writes a heartbeat. Under host memory,
swap, CPU or I/O pressure a pass (which includes a `docker inspect` with a 6 s timeout) can
take longer than the tolerance, default 12 s. The owner then stops the guard and classifies
the generation `recoverable`.

**Check.** `audio_recovery status` prints the staleness, the tolerance and the tolerance
effective in *its own* environment (the unit's `Environment=` may differ).

**Fix.** Relieve the pressure first. Then, if needed:

* `GARAGE_AUDIO_GUARD_HEARTBEAT_TOLERANCE`, a number of seconds from 10 to 300, in the
  unit's environment. An invalid value makes the owner refuse to start.
* The example drop-in
  `config/system/garage-audio-network.service.d-resource-protection.conf.example`
  (`MemoryMin`, `MemorySwapMax=0`, `OOMScoreAdjust=-900`, `ManagedOOMPreference=avoid`,
  `CPUWeight`, `IOWeight`, `Nice`). It is an example with placeholder values; no script
  installs it. It protects the owner and its guard, not the containers; see
  [Out of memory](#out-of-memory-all-containers-exited-137).

See "Heartbeat tolerance and stall recovery" in [audio-recovery.md](../audio-recovery.md).

## Out of memory: all containers exited 137

**Symptom.**

* The Spotify Connect device disappeared from every phone.
* `docker ps --all --filter label=garage.audio.generation` shows every container of the
  generation `Exited (137)`. That is how the owner's own teardown ends them (SIGKILL after
  the stop grace period), so 137 by itself does **not** say which process the kernel killed.
* The status command reports `terminal` or `exhausted` and a line such as
  `driver failure: class=TimeoutExpired, ...`. On a release with driver timeout recovery you
  may instead see `last guard failure: driver_timeout` with state `backoff` (it is retrying;
  leave it alone) or `exhausted` (three retries were not enough).
* The kernel log has OOM kills, or the host was thrashing swap, around the same time.

**Cause.** The host ran out of memory. A bounded `docker` or `systemctl` call made by the
lifecycle driver timed out while the machine was swapping, or the kernel killed a
container, the guard or the owner. Very often the stack is the victim and something else
on a shared host is the cause.

**Confirm** (all read-only):

```sh
systemctl status garage-audio-network.service --no-pager
sudo python3 -B -m garage_audio.audio_recovery status --root <state-root>
docker ps --all --filter label=garage.audio.generation
# Kernel OOM kills and their victims, with timestamps to compare with the journal above.
journalctl -k --since "-6 hours" --no-pager | grep -iE "oom-kill|out of memory|killed process"
# Memory and swap now.
free -m
# Who is using it: processes by resident memory, then units/containers by cgroup.
ps -eo pid,rss,comm --sort=-rss | head -15
systemd-cgtop --order=memory --iterations=1 --batch | head -20
docker stats --no-stream
# Per container: was it the kernel (OOMKilled=true) or the teardown?
docker inspect --format '{{.Name}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}}' \
  $(docker ps --all --quiet --filter label=garage.audio.generation)
```

Read the result this way:

| Finding | Meaning |
|---|---|
| `driver failure: class=TimeoutExpired, recovery=recoverable`, guard failure `driver_timeout`, state `backoff` | The owner is retrying by itself (5, 30, 120 s). Wait |
| The same, state `exhausted` | Pressure outlasted the three retries. Fix the cause, then recover as below |
| `class=TimeoutExpired, recovery=terminal` | The timeout did not meet the strict rule (guard gone or stalled, something already classified or revoked, a permission/OS/value error in the chain), or the host runs a release without the rule. Read `guard-failure.json` and `authority/revoked.json` before starting anything |
| A container with `oom=true` | The kernel killed that container. Always terminal by design |
| `systemctl status` shows the owner itself `signal=KILL` / `oom-kill` | The owner was the victim. Its receipts may be incomplete; check the containers as below |

The rule itself is in "Driver timeout recovery" in [audio-recovery.md](../audio-recovery.md).

**Safe recovery.**

1. Find and relieve the cause first (stop or cap the process that used the memory, confirm
   with `free -m` that memory and swap have recovered). Starting into the same pressure only
   spends retries.
2. Confirm that no generation container is running. This must print nothing:

   ```sh
   docker ps --quiet --filter label=garage.audio.generation --filter status=running
   ```

   If something is still running, run `sudo systemctl stop garage-audio-network.service`
   and check again. Do not `docker stop`, `docker rm` or `docker start` them by hand
   ([rule zero](#rule-zero)).
3. Mind the [startup sound risk](../audio-recovery.md#startup-sound-risk-important-activation-prerequisite).
4. Start the owner **once**:

   ```sh
   sudo systemctl start garage-audio-network.service
   ```

5. Watch it with the status command until `ready`. If it fails again, go back to step 1.

Do not:

* run `systemctl restart` in a loop, a `while` loop around `start`, or a timer or cron job
  that starts the owner. A terminal state means a human should look; the owner already made
  every retry that is safe.
* add `Restart=always`/`on-failure` to the unit. Exit 1 also covers security, ownership and
  identity stops, which must never be restarted automatically. Only exit 75 is.
* **restart Docker** (`systemctl restart docker`) or reboot "to clear it". A daemon restart
  kills every container on the host, tells you nothing, and is not needed for any of the
  settings below.
* change `oom_score_adj` of running containers by hand.

**Prevention.** Three layers; none of them covers the others.

* **The owner and its guard**: install the example drop-in
  `config/system/garage-audio-network.service.d-resource-protection.conf.example`
  (`OOMScoreAdjust=-900`, `ManagedOOMPreference=avoid`, `MemoryMin`, `MemorySwapMax=0`,
  weights). Copy it by hand, replace the placeholders, `systemctl daemon-reload`. The OOM
  score and `Nice` apply from the next owner start.
* **The containers**: the unit's `OOMScoreAdjust` does not reach them (they run in Docker's
  own scopes, outside the unit), and they do not inherit the Docker daemon's OOM score
  either. From the release that adds it, every long-running container of a generation is
  created with `oom_score_adj` -800 (`compose.audio-network.yaml`,
  `compose.audio-boot.yaml`, and `--oom-score-adj` for the carrier in
  `garage_audio/audio_network.py`). This takes effect **only at the next owner start after
  that release is deployed** (with the new Compose digests in the boot configuration);
  existing containers keep their old value until then. Verify on a running generation:

  ```sh
  docker inspect --format '{{.Name}} {{.HostConfig.OomScoreAdj}}' \
    $(docker ps --quiet --filter label=garage.audio.generation)
  ```

* **Everything else on a shared host**: protection only decides who is killed first. Give
  the workload that actually grows a limit of its own: `MemoryMax=`/`MemoryHigh=` on its
  systemd unit, or `mem_limit`/`--memory` on its container. Check that swap is sized
  sensibly; a host that thrashes for minutes before the OOM killer acts produces timeouts
  long before it produces kills.

Neither value is -1000 on purpose: a fully exempt process that leaks can only take the rest
of the host down with it.

## Other guard failures

The guard revokes the generation on any of these (`audio_network.guard_main`): the owner or
DHCP client process is gone, the lease is lost, expired or changed, the address on `ga-lan`
is gone, the carrier's pid, start time or namespace inode changed
(`namespace_generation_changed`), or a registered container changed
(`dependent_generation_changed`).

* A crash of `dashboard`, `audio-observer` or `audio-transport` with exit status 1 to 125,
  not OOM-killed, is recorded as `owned_workload_crash` and is `recoverable`.
* A stop of `music-assistant` or `audio-device`, an OOM kill, a signal exit, or an exit
  status 0 is **not** recoverable: the generation ends `terminal`. For OOM kills see
  [Out of memory](#out-of-memory-all-containers-exited-137).
* A guard that actually exited (as opposed to stalling) is terminal.

Read `guard-failure.json` (`kind`) and `authority/revoked.json` (`reason`), then the journal.

## Boot configuration errors

`audio_boot.load_config` reads `/etc/garage-audio/audio-boot.json` and fails closed. The
per-install checks are in `garage_audio/host_config.py`; their messages name the key and
never print the value. `scripts/check-host-config` reproduces all of them without starting
anything ([porting](../operations/porting.md#checking-the-configuration)).

| Message | Cause |
|---|---|
| `private root boot configuration required` | Not run as root, or the file is not a root-owned regular file with no group or world permission bits (use mode 0600) |
| `bounded root boot configuration required` | The file is larger than 64 KiB |
| `exact network-only boot schema required: missing key(s) <names> (see docs/operations/host-config-migration.md)` | One or more of the ten keys is absent. A boot configuration written for the earlier compiled-in version lacks `carrier_mac`, `install_root` and `parent_interface`; see [host configuration migration](../operations/host-config-migration.md) |
| `exact network-only boot schema required: unknown key(s) <names>` | A key that is not one of the ten |
| `exact network-only boot schema required` | `project` is not `garage-audio-next`, or the file is not a JSON object |
| `duplicate JSON key refused`, `non-finite JSON number refused` | Strict JSON parsing |
| `install_root: ...` | `install_root` is not an absolute, normalized, dedicated directory. The suffix says which rule failed ([porting](../operations/porting.md#install_root-validate_install_root)) |
| `parent_interface: ...` | Not a 1 to 15 character interface name, `lo` or `ga-*`, or a placeholder ([porting](../operations/porting.md#parent_interface-validate_interface)) |
| `carrier_mac: ...` | Not a lower-case, unicast, locally administered MAC, or a placeholder ([porting](../operations/porting.md#carrier_mac-validate_mac)) |
| `existing retained MA data only: ma_settings must equal install_root + /state/ma/settings.json` | `ma_settings` is not derived from `install_root` |
| `authorized actual receiver binary digest required` | `receiver_binary_sha256` is not 64 lowercase hex characters |
| `exact frozen role images required` | `images` does not have exactly the five roles |
| `immutable image ID required` | An image value is not `sha256:` plus 64 hex characters |
| `local exact image unavailable; no pull fallback` | `docker image inspect` does not resolve that id locally |
| `absolute frozen input path required`, `root immutable package input required` | A compose file, the environment file or the hook is relative, a symlink, not root-owned, or it or a parent directory is group or world writable |
| `frozen input changed` | The file's sha256 differs from the recorded one |

An annotated example is in [`config/audio-boot.example.json`](../../config/audio-boot.example.json).
Most of these raise `PermissionError` or `ValueError` and are therefore `terminal`.

## The owner was restarted by a package upgrade

`needrestart` can restart the owner after a library upgrade. An owner restart is an
operator start with the sound risk above. Install
`config/system/needrestart-garage-audio.conf` as
`/etc/needrestart/conf.d/90-garage-audio.conf` (root, mode 0644), as the file's own header
says.

## CamillaDSP websocket not reachable (by design)

**Symptom.** Ops MCP tools `dsp_*` and `room_apply_correction` return
`camilladsp_unreachable`; measurement tools return `stack_not_ready`.

**Cause.** In this topology CamillaDSP listens on `127.0.0.1:1234` inside the
`audio-device` container, which has `network_mode: none` (`compose.audio.yaml`), and it
only exists while a playback segment is running. The carrier's firewall also drops TCP
1234 and 1235 from the LAN.

**This is intended.** Do **not** publish, proxy or forward that websocket to make the
tools work. It is an unauthenticated control interface to the DAC's gain. The ops MCP DSP
tools are for deployments where a CamillaDSP websocket is already on the host's loopback.
Health, recovery, Music Assistant, measurement import, the room model and proposal tools
work either way ([ops-mcp.md](../ops-mcp.md#known-limits-and-open-risks)).

## Dashboard 403 (Host and Origin checks)

The dashboard (`garage_audio/webserver.py`) answers 403 with one of these codes:

| Code | Message | Cause and fix |
|---|---|---|
| `host_rejected` | `Exact configured authority required` | The request's `Host` header is not in `GARAGE_APP_AUTHORITIES`. That variable is an exact comma-separated list of `host:port`; each host must be `localhost` or an IPv4 address. Hostnames are not accepted, so browse to `http://192.0.2.10:8098`, not to a DNS name. Add the authority to `.env` (or the frozen environment file) |
| `origin_rejected` | `Same origin required` / `Cross-site requests rejected` | The `Origin` header does not match the `Host`. Typical with a reverse proxy that rewrites one but not the other, or a request from another site |
| `csrf_rejected` | `CSRF token required` | A state-changing request without the session's CSRF token. Reload the page |
| `confidential_origin_required` | (two variants) | Human-authority actions are refused over plain LAN HTTP; they need loopback through an SSH tunnel |

`GARAGE_TRUSTED_LAN_AUTHORITY`, if set, must be one of the accepted authorities, must be a
private address (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`) and must not be loopback;
otherwise the server refuses to start with
`trusted LAN mode requires one explicit accepted private LAN authority`.

Changing these values means recreating the dashboard container. In the owner-managed stack
that happens through the owner (a new generation), not with `docker compose up`.

A quick remote look, from a workstation (`scripts/dashboard-status`; needs `GARAGE_HOST`
and `GARAGE_REMOTE_ROOT`, and inspects a container named `garage-audio-dashboard`):

```sh
GARAGE_HOST='<user>@<audio-host>' GARAGE_REMOTE_ROOT=/srv/garage-audio sh scripts/dashboard-status
```

See [dashboard.md](../dashboard.md).

## Dashboard MCP will not connect

The wrapper `scripts/dashboard-mcp` runs exactly:

```sh
ssh -T -o BatchMode=yes "$GARAGE_HOST" docker exec -i "$container" python -m garage_audio.mcp_server
```

| Check | Detail |
|---|---|
| `GARAGE_HOST` unset | The script exits with `set GARAGE_HOST=<user>@<audio-host>` |
| SSH asks for a password | `BatchMode=yes` forbids prompts. Key-based login must already work: `ssh -o BatchMode=yes <user>@<audio-host> true` |
| Wrong container name | The default is `garage-audio-dashboard`. Under the boot overlay the container is `garage-audio-next-dashboard` (`compose.audio-boot.yaml`); set `GARAGE_MCP_CONTAINER`. Only letters, digits, `_`, `.` and `-` are accepted, otherwise `Invalid MCP container reference` |
| The SSH user cannot use Docker | `docker exec` needs Docker socket access on the audio host, which is root-equivalent |
| The stack is down | The MCP server lives in the dashboard container. Use the read-only first look above over SSH instead |

More in [connecting MCP clients](mcp.md).

## Ops MCP configuration and token errors

Validate without starting anything (works with the standard library alone):

```sh
PYTHONPATH=. python3 -B -m garage_audio.ops_mcp --config /absolute/path/to/config.json --check-config
PYTHONPATH=. python3 -B -m garage_audio.ops_mcp --transport http --config /absolute/path/to/config.json --check-config
```

Success prints the effective non-secret configuration and exits 0. A configuration error
prints one line starting `garage-audio-ops-mcp:` on stderr and exits 2. Messages observed
or read in `garage_audio/ops_mcp/config.py` and `__main__.py`:

| Message | Fix |
|---|---|
| `configuration file cannot be read` | Wrong path or permissions |
| `unknown configuration key <name>` | Typo, or a key from a different version. Keys starting with `_comment` are ignored |
| `<name> must be true or false`, `... must be between <low> and <high>` | Wrong type or out of range. Limits can only be tightened |
| `HTTP transport refuses to start without a bearer token: set server.token_file (chmod 600) or GARAGE_OPS_MCP_TOKEN` | HTTP needs a token |
| `server token file cannot be opened (missing, symlink or unreadable)` | The example configuration points at `/etc/garage-audio-ops-mcp/http-token`; create it or change the key |
| `server token file must be a regular file owned by this user with no group/other permissions (chmod 600)` | Fix owner and mode |
| `server token must be 32-4096 printable ASCII characters without whitespace` | Generate a new one (see [mcp.md](mcp.md#ops-mcp-over-http)) |
| `measurement.play_argv must target the stack sink ...` | Replace the `<placeholder>` values before enabling measurement |

At run time, an HTTP request with a missing or wrong token gets `401` with
`WWW-Authenticate: Bearer`. A `state_dir` that is not owned by the server user with mode
0700 makes state-writing tools fail with `state_dir_unsafe`; it is not repaired for you.
If the MCP SDK is not installed, serving fails with an "install the pinned requirements"
message while `--check-config` still works.

## An ops MCP tool returns `write_disabled`

That is the gate working (`garage_audio/ops_mcp/tools.py`). Call `get_ops_config` to see
the current flags.

| Tool tier | Needs |
|---|---|
| `[read-only]`, `[local state only]`, `[STOP]` | Nothing |
| `[WRITE]` | `allow_write` |
| `[PLAYBACK]` | `allow_write` and `allow_playback` |
| `[MEASURE]` | `allow_write` and `allow_measure`, and `user_confirmed=true` on audible steps |

Turn a flag on deliberately, in the configuration file or with
`GARAGE_OPS_MCP_ALLOW_WRITE` and friends, after reading the
[security model](../ops-mcp.md#security-model). `recover_audio_stack` additionally keeps a
minimum interval between actions (`supervisor.min_action_interval_seconds`, 120 in the
example) and needs permission to run `systemctl start|restart` on the owner unit.

## Music Assistant web UI is not reachable from the LAN

In this topology that is expected. The carrier's firewall (`Carrier.start` in
`audio_network.py`) drops TCP 8095 arriving on the LAN interface and accepts it only from
the private management interface that the dashboard uses. The repository
provides no other route to Music Assistant's own UI in this topology. The dashboard's
Music Assistant enrollment flow is described in [ma-enrollment.md](../ma-enrollment.md).

## What to put in a bug report

Use the issue template. Include:

1. **Version.** `git rev-parse --short HEAD`, or the release tag.
2. **Which part.** Tests only, ops MCP, dashboard, or the full stack (only the Docker stack is supported; the native generation A units are legacy).
3. **Host.** Distribution and kernel (`uname -sr`), `docker version --format '{{.Server.Version}}'`,
   `docker compose version`, `python3 --version`. Whether you changed any source file
   ([porting](../operations/porting.md)), and the output of `scripts/check-host-config`
   (it prints no values).
4. **Recovery status**, as JSON:

   ```sh
   sudo python3 -B -m garage_audio.audio_recovery status --root <state-root> --json
   ```

5. **Unit and containers.**

   ```sh
   systemctl status garage-audio-network.service --no-pager
   systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus -p StartLimitBurst -p ExecStart
   docker ps --all --filter label=garage.audio.generation --format '{{.Names}} {{.Status}}'
   journalctl -u garage-audio-network.service -n 200 --no-pager
   ```

6. **Receipts** of the failing generation: `driver-failure.json`, `guard-failure.json`,
   `authority/revoked.json`, the last `policy-*.stdout`, `pairing-listeners.json`.
7. For ops MCP problems: the output of `--check-config` (it contains no secrets by design).
8. What you expected, what happened, and whether sound was involved.

**Redact before posting:** LAN and public IP addresses, MAC addresses, host names, user
names and home paths, USB serial numbers, Spotify account names, and anything that looks
like a token. The recovery status JSON contains a state directory path and a generation
id but no credentials. `lease.json`, `dhcp-packets.txt`, `generation.env` and
`retained-settings-before.json` contain addresses or Music Assistant settings: do not
attach them unredacted, and never attach token files.

Report vulnerabilities privately, not as issues: see [SECURITY.md](../../SECURITY.md).
