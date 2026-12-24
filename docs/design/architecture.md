# Architecture

This document describes Garage Audio v0.1.0 **as implemented in the source tree**. Every
statement cites the file it was checked against. It does not describe a running system:
nothing here was executed on audio hardware while writing it, and "the reference host"
means the author's single installation.

Words in *italics* on first use are defined in the [glossary](#glossary).

Contents:

1. [Two generations in one tree](#1-two-generations-in-one-tree)
2. [Component diagram](#2-component-diagram)
3. [Audio path](#3-audio-path)
4. [Control and admission path](#4-control-and-admission-path)
5. [Supervisor, guard and recovery](#5-supervisor-guard-and-recovery)
6. [Two failure modes worth knowing](#6-two-failure-modes-worth-knowing)
7. [Dashboard](#7-dashboard)
8. [MCP servers](#8-mcp-servers)
9. [Measurement, room correction and microphone calibration](#9-measurement-room-correction-and-microphone-calibration)
10. [What is compiled in](#10-what-is-compiled-in)
11. [Technology stack](#11-technology-stack)
12. [Glossary](#glossary)

## 1. Two generations in one tree

The repository contains two deployment designs. They are not interchangeable.

| | Generation A: native (**legacy, unsupported**) | Generation B: Docker "network owner" (**supported**) |
|---|---|---|
| Shape | systemd user units for PipeWire, WirePlumber, Squeezelite and the DSP; a root DSP service in a private network namespace; a custom Music Assistant provider plugin | One root host service creates a private network namespace with its own DHCP lease and starts five Compose roles inside or beside it |
| Units and config | `config/garage-pipewire.service`, `config/garage-wireplumber.service`, `config/garage-player.service`, `config/garage-dsp.service`, `config/system/garage-audio-dsp.service`, `config/system/garage-speakers.service` | `config/system/garage-audio-network.service` and its two drop-ins, `compose*.yaml`, `Dockerfile.audio`, `Dockerfile.dashboard`, `Dockerfile.ma` |
| Scripts | `scripts/provision.py`, `scripts/install-native`, `scripts/bootstrap-user`, `scripts/admin-prerequisites`, `scripts/rollback`, `scripts/stage` | `scripts/audio-lifecycle.py`, `scripts/audio-lifecycle-policy.py`, `scripts/container-transport`, `scripts/install-audio-network.py`, `scripts/bootstrap-audio-network.py`, `scripts/bootstrap-container-audio.py`, `scripts/network-entry.py` |
| Python | `garage_audio/broker.py`, `daemon.py`, `control.py`, `speaker_controller.py`, `human_playback.py`, `ma_bridge.py`, `connect_port.py`, `spotify_socket_guard.py`; plugin in `ma_provider/garage_speaker_control/` | `garage_audio/audio_network.py`, `audio_boot.py`, `audio_recovery.py`, `audio_container.py`, `audio_child.py`, `audio_device.py`, `audio_config.py`, `audio_observer.py`, `audio_receiver.py`, `audio_public.py` |

**Docker is the supported stack.** Generation B is the only supported deployment: the
supervisor, the bounded recovery, the ops MCP server, the agent skill
(`skills/garage-audio/SKILL.md`) and the [install procedure](../operations/install.md)
all describe it. It runs on one machine, the author's: installing the full stack on a second host is still
[a porting job](../operations/porting.md). Generation A is **legacy**: its files stay in the tree for reference, are
not on the adopter path, and get no support. Besides the files in the table, the native
helpers those units and `scripts/provision.py` invoke belong to it, for example
`scripts/run-dsp`, `scripts/dsp-daemon`, `scripts/human-playback`,
`scripts/speaker-entry.py`, `scripts/policy-entry.py`, `scripts/wait-pipewire.py`,
`scripts/check-native-versions`, `scripts/native-test-env`, `scripts/build-admin-bundle.py`
and `scripts/admin-dac-rollback`. The rest of this document describes generation B.

The assignment of individual Python modules to generation A in the table above follows
the project review and the modules' own docstrings; it was not verified by tracing every
import.

## 2. Component diagram

```mermaid
flowchart TB
  phone[Spotify app on a phone] -- "mDNS _spotify-connect._tcp, then Spotify Connect over the LAN" --> SOL

  subgraph host["Linux amd64 host (root)"]
    OWNER["garage-audio-network.service<br/>scripts/audio-lifecycle.py<br/>Supervisor: retries after 5, 30, 120 s"]
    GUARD["guard process<br/>garage_audio.audio_network guard_main<br/>one pass every 0.2 s"]
    RECEIPTS[("/var/lib/garage-audio-network/<br/>recovery-state.json<br/>generation-NNN/ receipts")]
    OPS["ops MCP server (optional)<br/>python -m garage_audio.ops_mcp<br/>stdio, or HTTP on 127.0.0.1:8766"]
    OWNER --> GUARD
    OWNER --> RECEIPTS
    OPS -. reads .-> RECEIPTS
    OPS -. "systemctl start/restart, only with allow_write" .-> OWNER
  end

  subgraph carrier["carrier network namespace<br/>macvlan ga-lan on a host NIC, own DHCP lease, nftables default drop"]
    MA["music-assistant (patched MA 2.10.5)<br/>8095 API, 8097 streams, 3483 slimproto"]
    SOL["Soloist: receiver of the MA Spotify Connect plugin"]
    TR["audio-transport (uid 1001)<br/>scripts/container-transport<br/>PipeWire + WirePlumber + squeezelite"]
    OBS["audio-observer (uid 1001)<br/>garage_audio.audio_observer"]
    MA --- SOL
    MA -- "slimproto + HTTP stream" --> TR
    OBS -- "state queries" --> SOL
    OBS -- "MA API readback" --> MA
  end

  subgraph dev["audio-device (uid 1002, gid 1003, network_mode none)<br/>garage_audio.audio_container"]
    CAP["pw-record --target garage_music<br/>f32, 48 kHz, 2 channels"]
    DSP["CamillaDSP 4.1.3<br/>websocket 127.0.0.1:1234, inside this namespace only"]
    CAP -- "stdin pipe" --> DSP
  end

  subgraph dash["dashboard (uid 1000)<br/>garage_audio.webserver, port 8098"]
    WEB[HTTP UI and API]
    DMCP["python -m garage_audio.mcp_server<br/>stdio by docker exec, or HTTP on loopback"]
  end

  TR -- "volume audio-pipewire: socket garage-pipewire, group 1003, mode 0660" --> CAP
  OBS -- "volume audio-events: event socket" --> dev
  dev -- "volume audio-public: control.sock, status, stop, DSP changes, measurement" --> dash
  dash -- "audio-management bridge network" --> MA
  DSP -- "ALSA hw device named in the device policy" --> UMC["USB DAC (reference: Behringer UMC1820)"]
  UMC -- "2 to 4 outputs (reference: OUT3/4, optional OUT5 sub)" --> AMP["amplifier or powered sub"] --> SPK[speakers]
  agent[MCP client] -- "ssh -T, docker exec -i (scripts/dashboard-mcp)" --> DMCP
  browser[browser on the trusted LAN] --> WEB
```

Roles and where they are defined:

| Role | Defined in | Runs as | Network |
|---|---|---|---|
| carrier | `garage_audio/audio_network.py` (`Carrier`) | container holding the namespace | macvlan `ga-lan` with a DHCP lease from `busybox udhcpc` |
| `music-assistant` | `compose.yaml`, image overridden by `compose.audio-boot.yaml` (`MA_PATCHED_IMAGE`) | `1000:1000` | carrier namespace (`compose.audio-network.yaml`) |
| `audio-transport` | `compose.audio.yaml` | `1001:1001`, extra group 1003 | carrier namespace |
| `audio-observer` | `compose.audio-boot.yaml` | `1001:1001`, extra group 1003 | carrier namespace |
| `audio-device` | `compose.audio.yaml`, `compose.audio-hardware.yaml` | `1002:1003`, extra group 1001 | `network_mode: none` |
| `dashboard` | `compose.dashboard.yaml` | `1000:1000`, extra group 1003 | `audio-management` bridge only (`compose.audio-network.yaml`) |
| `audio-volume-init` | `compose.audio.yaml` | root, one shot | none |

Shared named volumes (`compose.audio.yaml`): `audio-public` (the public control socket),
`audio-events` (observer to worker), `audio-pipewire` (the PipeWire socket) and
`audio-evidence` (worker diagnostics).

## 3. Audio path

1. **Phone to Soloist.** The Spotify app discovers and connects to Soloist, the receiver
   binary used by Music Assistant's Spotify Connect plugin, inside the MA container. MA
   joins the carrier's network namespace (`network_mode: container:${GARAGE_AUDIO_CARRIER_ID}`
   in `compose.audio-network.yaml`). The carrier has its own LAN address, obtained with
   `busybox udhcpc` on a macvlan interface named `ga-lan` (`audio_network.py`, `Carrier.start`).
2. **MA to Squeezelite.** MA plays to a Squeezelite player with the fixed, synthetic player
   id `02:00:00:00:21:01` over slimproto. In the container the player is started as
   `squeezelite -n "Garage Speakers FILE" -m 02:00:00:00:21:01 -s 127.0.0.1:3483 -o garage_music -r 48000-48000`
   (`scripts/container-transport`; `MA_SLIMPROTO_HOST: 127.0.0.1` in `compose.audio-network.yaml`).
3. **Squeezelite to PipeWire.** The ALSA PCM `garage_music` (`config/asound.conf`) feeds a
   PipeWire sink of the same name in a dedicated headless graph (`config/pipewire.conf`).
   WirePlumber runs without hardware monitors (`config/wireplumber-container.lua`). No sound
   card is visible to this container.
4. **PipeWire to the device worker.** The `audio-device` container has no network. It reaches
   that PipeWire only through the socket on the shared `audio-pipewire` volume
   (`PIPEWIRE_REMOTE: garage-pipewire` in `compose.audio.yaml`). The worker runs
   `pw-record --target garage_music ... --rate 48000 --channels 2 --format f32 -` and pipes it
   into `/opt/garage-audio/dsp/camilladsp` (`garage_audio/audio_child.py`,
   `garage_audio/audio_container.py`).
5. **DSP graph.** The CamillaDSP graph is compiled from a small declarative specification
   (`garage_audio/audio_config.py`): layout 2.0, 2.1, 2.2 or bi-amp on the outputs of the device
   policy, headroom between -60 and -6 dB (default -6), subwoofer crossover between
   40 and 160 Hz (default 80; a split crossover may put the sub's low-pass at up to 200 Hz), and
   at most six cut-only filters per channel: peaking, plus at most one low and one high shelf (a
   sub takes no high shelf), all with a gain of -12 to 0 dB (`EQ_LIMITS`, `SHELF_LIMITS`). Every graph ends in a protection limiter. With a sub,
   the mains get two cascaded high-pass biquads and the sub two
   cascaded low-pass biquads at Q = 0.707, which is a fourth-order Linkwitz-Riley crossover.
   In hardware mode the output device, channel count, format and rate are forced to those of the
   device policy (UMC1820: `hw:CARD=UMC1820,DEV=0`, 12 channels, `S24_3_LE`), with
   `volume_limit=0` (`garage_audio/audio_device.py`). See
   [audio configuration](../audio-configuration.md).
6. **Muted start.** In hardware mode CamillaDSP is started with `--gain=-90 --mute`; the
   worker reads that state back and only then unmutes (`audio_container.py`,
   `open_muted_device`).
7. **DAC to speakers.** The root-owned device policy lists the two to four outputs in use and, for
   four, the `layout`. On the reference host, UMC1820 outputs 3 and 4 feed the amplifier, and
   `[3, 4, 5]` adds a powered sub on output 5.

## 4. Control and admission path

**Play admission.** The device worker does not open the DAC because a player exists. The
observer (`garage_audio/audio_observer.py`) watches Soloist and MA from inside the carrier
namespace and sends the worker a one-use *ticket* over the private event socket. Its module
docstring is explicit about the limit: "Events do not identify command origin". Per
`docs/audio-recovery.md` ("Startup sound risk"), a ticket is created on an authenticated
`playback_changed: playing` *delta*, not on a state snapshot, and a provider-originated
resume after a reconnect also counts. The worker enforces a 3 s watchdog, a 4 h maximum
play time and a 10 min maximum pause (`audio_container.py`: `WATCHDOG`, `MAX_PLAY`,
`MAX_PAUSE`).

**Who starts the audio processes.** One thread, which lives as long as the worker, creates every
owned audio child: the capture and CamillaDSP, also for a measurement (`audio_container.py`:
`Spawner`). The children are set to die with their parent (`PR_SET_PDEATHSIG` in
`audio_child.py`), and Linux applies that to the parent *thread*. Before this, the thread that
answered the Play request started them, so they were killed as soon as it had answered: Spotify
showed "playing" without sound, and `audio.status` said `owned_child_exited`. They still die at once
if the worker process dies. The fix is newer than v0.1.0 and tested with synthetic children only
(`tests/audio_child_spawner.py`).

**Device identity.** `garage_audio/audio_device.py` admits exactly one device:

* The policy file (`/etc/garage-audio/docker-device.json`) must be a root-owned regular
  file, not group or world writable, and strict JSON. There are two versions:
  * **Version 2** describes any supported USB DAC: USB vendor and product, ALSA card id, a serial
    or an opt-in USB port, 2 to 32 channels, format, rate, two to four `outputs`, and a `layout`
    (`2.2` or `bi-amp`) with four (`hardware_profile.validate_policy_v2`).
  * **Version 1** is the UMC1820 only. It must equal, type for type, the compiled-in `MODEL` (USB
    vendor `1397`, product `0514`, ALSA card id `UMC1820`) plus your unit's serial, and
    `CAPABILITIES` (12 channels, `S24_3LE`, 48000 Hz) with `outputs` `[3, 4]` or `[3, 4, 5]`.

  The serial is operator configuration, checked by `host_config.validate_serial`: 1 to 64 ASCII
  letters, digits or `-` `_` `.` `:`, placeholders refused. Version 1 requires it as
  `identity.serial`. Version 2 takes exactly one of `identity.serial` or `identity.binding`; a
  binding names a serial or, for a device without a usable one, a USB port
  (`host_config.validate_device_identity`).
* The PCM and control device nodes must have mode 0600 and the owner the policy names in
  `device_uid` and `device_gid`: always 1002 and 1003 in version 1, and what the device bootstrap
  writes in version 2.
* An exclusive `flock` is held on a lock file owned by the same uid.

There is no device autodetection and no fallback: the device must match the policy exactly.
Another UMC1820 needs only its serial in the policy; a different interface model needs a version 2
policy, which the device bootstrap writes with defaults from a built-in profile. Only the UMC1820
has been used on real hardware ([hardware profiles](../hardware-profiles.md)).

**Public control socket.** The dashboard reaches the worker only through
`/run/garage-audio/public/control.sock`, mounted read-only. `garage_audio/audio_public.py`
accepts `audio.status`, `audio.stop` and `audio.pause`, plus the `audio.config.*`
operations defined in `audio_config.py` and the `audio.measure.*` operations in
`audio_measure.py`. It accepts no paths, commands or samples (`audio_container.py` docstring).
Levels and filter gains are plain numbers, checked by the worker against its fixed limits.

**Firewall inside the carrier namespace.** `Carrier.start` installs an nftables ruleset
with `policy drop` on input and forward. From the LAN interface it drops TCP 8095, 1234
and 1235 outright, accepts DHCP replies and mDNS, and accepts only the *pairing* ports that
the supervisor adds after it has verified Soloist's listener. Port 8095 (the MA API) is
accepted only from the management interface. A consequence worth knowing: in this topology
the Music Assistant web UI is **not** reachable from the LAN on the carrier's address.

## 5. Supervisor, guard and recovery

**The owner.** `scripts/audio-lifecycle.py` must run as root (`main`) and holds a
single-owner lock at `/run/garage-audio-lifecycle.lock` (`audio_recovery.owner_lock`). For
each *generation* it:

1. starts the carrier, DHCP client and firewall (`Carrier.start`);
2. validates the root-owned boot configuration and creates all roles with `docker compose`
   from *frozen inputs* (`garage_audio/audio_boot.py`: `load_config`, `Boot.create`);
3. runs `audio-volume-init`, then starts `audio-device`, `music-assistant` and `dashboard`;
4. runs the policy admission script (`scripts/audio-lifecycle-policy.py`) inside the
   dashboard container, retrying for up to 45 s. The script requires the MA Spotify Connect
   provider to advertise `volume_mode` `spotify_authoritative` and to be bound to exactly
   the player `02:00:00:00:21:01`;
5. requires the worker to report state `off` with no device open;
6. starts `audio-transport` and `audio-observer`;
7. waits for a stable Soloist listener (3 s unchanged), then opens only its advertised
   pairing ports and publishes the `ready` state.

**The boot configuration.** `/etc/garage-audio/audio-boot.json` must be root-owned with no
group or world permissions, be strict JSON and have exactly the eleven keys `project`,
`compose`, `environment`, `images`, `hook`, `receiver_binary_sha256`, `ma_settings`,
`install_root`, `parent_interface`, `carrier_mac`, `carrier_image` (`host_config.BOOT_KEYS`)
plus the optional `ma_enrollment`; a missing or unknown key is named in the error. `project` must equal `garage-audio-next`; the
per-install keys are validated by `host_config.boot_pins` and `ma_settings` must equal
`install_root` + `/state/ma/settings.json` (see [section 10](#10-what-is-compiled-in)). Every image in `images` must be a local `sha256:` image id that
`docker image inspect` resolves to itself; there is no pull fallback. Every compose file,
the environment file and the DHCP hook are checked against a recorded sha256 and must sit
in root-owned, non-writable directories (`audio_boot.py`: `frozen_file`, `load_config`).
The schema is documented in [audio-boot.md](../audio-boot.md).

**The guard.** A separate root process (`audio_network.guard_main`) makes one pass every
0.2 s. It checks the owner and DHCP client processes, the lease (event, address, expiry),
the carrier container's pid, start time and namespace inode, the address on `ga-lan`, and
every registered dependent container. Any mismatch *revokes* the generation. The revocation
reasons include `lease_lost_or_address_changed`, `lease_expired`, `address_lost`,
`namespace_generation_changed` and `dependent_generation_changed`. **A changed or lost DHCP
lease closes the generation by design, but the owner then retries with a new one.** The
guard records kind `dhcp_address_changed` (`recoverable`, bounded retries) or
`dhcp_lease_lost` (see `lease_outage` below) before it revokes.

**Classification.** `garage_audio/audio_recovery.py` sorts every generation failure into
one of four classes (`classify_failure`):

| Class | What qualifies | What happens |
|---|---|---|
| `recoverable` | A crash with exit code 1 to 125 of `dashboard`, `audio-observer` or `audio-transport` (`check_dependent`), a guard heartbeat stall (`guard_heartbeat_stall`), a driver timeout under strict conditions (`driver_timeout`), or a changed DHCP address (`dhcp_address_changed`) | Bounded retry |
| `preadmission` | An infrastructure failure before any dependent container was registered, or a positively identified transient resolver/connection error at any point | Bounded retry; if retries run out the owner exits with status 75. Two causes wait without a count limit instead: no DHCP lease could be obtained (`waiting_for_dhcp`), or the configured audio device is absent or powered off (`waiting_for_device`) (`outage_kind`) |
| `lease_outage` | A lost DHCP lease (guard kind `dhcp_lease_lost`: `deconfig`, `leasefail`, `nak` or `lease_expired`) | `waiting_for_dhcp`: retry after 5, 30, 60, 120, then every 300 s, no count limit, until `ready`, operator stop or another result |
| `terminal` | Everything else, including `address_lost`, including any `PermissionError` in the exception chain, identity or ownership failures, and a guard failure of a non-recoverable kind | No retry by the owner. A person must fix the cause and start the owner |

**Bounded retry.** `Supervisor` retries with delays of 5, 30 and 120 seconds. There are at
most three such retries per owner invocation (the two `waiting_for_*` states do not use them); the count resets only after a generation stayed
ready for 6 hours (`HEALTHY_RESET_SECONDS`, `Supervisor.delays`, `Supervisor.run`). The published states are `starting`, `ready`,
`backoff`, `waiting_for_dhcp`, `waiting_for_device`, `stopped`, `terminal` and `exhausted`
(`STATE_HELP`). The recovery drop-in makes systemd retry exit status 75 only: it
sets `RestartForceExitStatus=75`, `RestartSec=60`, `StartLimitBurst=4` and `StartLimitIntervalSec=1800`
(`config/system/garage-audio-network.service.d-recovery.conf`). The shipped base unit has
`Restart=no`, which the drop-in keeps, so exit 1 stays stopped for a person to look at.

**Reading the state.** The owner writes `/var/lib/garage-audio-network/recovery-state.json`
and one `generation-<nanoseconds>/` directory of *receipts* per generation. The read-only
command is:

```sh
python3 -B -m garage_audio.audio_recovery status [--root PATH] [--json]
```

**Heartbeat tolerance.** The owner treats a guard that stops publishing heartbeats as
stalled after a tolerance that defaults to 12 s and can be set between 10 and 300 s with
`GARAGE_AUDIO_GUARD_HEARTBEAT_TOLERANCE` (`audio_network.py`). An example drop-in that
protects the unit from host memory pressure is
`config/system/garage-audio-network.service.d-resource-protection.conf.example`.

**Failure classes.** A generation failure is classified `recoverable` (an owned workload
crash, a guard heartbeat stall, a driver subprocess timeout recorded as `driver_timeout`
under strict conditions, or a changed DHCP address), `preadmission` (infrastructure not
ready, or a transient network error), `lease_outage` (a lost DHCP lease) or `terminal`
(everything else: security, ownership, identity, `address_lost`, a lease failure without the
required guard record or stop proof, permission, device, policy, OOM kills, every other
timeout). The first two use the same bounded retries (5, 30, 120 s). `lease_outage`, and a
`preadmission` failure caused by a missing DHCP lease or an absent audio device, are
retried after 5, 30, 60, 120, then every 300 s without a count limit. Only exhausted
`preadmission` exits 75, the one status systemd is meant to restart.
Containers are created with `oom_score_adj` -800 so that host memory pressure reaches them
last; the unit's own `OOMScoreAdjust` cannot, because containers are not in its cgroup. See
[audio-recovery](../audio-recovery.md#driver-timeout-recovery).

**Two ways the unit is described as starting.** The base unit
(`config/system/garage-audio-network.service`) runs
`/usr/local/libexec/garage-audio-network/network-entry.py`, which calls
`garage_audio.audio_boot.main`. The recovery drop-in replaces `ExecStart` with
`audio-lifecycle.py` from a release directory. Which of the two the reference host runs,
and the layout of that release directory (including how `garage_audio` becomes importable
for the guard, which is started as `python -m garage_audio.audio_network`), were not
verified; see the open questions in the [docs index](../README.md#open-questions).

Operator-facing detail is in [audio-recovery.md](../audio-recovery.md).

## 6. Two failure modes worth knowing

### 6.1 "Visible in Spotify, shows playing, no sound": the PipeWire socket permission race

PipeWire creates its native socket with mode 0755. The device worker runs as a different
uid (1002) and needs group write access to connect. The socket lives on a **persistent**
volume, so after an unclean stop a stale socket file can remain.

`scripts/container-transport` handles this in order:

1. If `garage-pipewire.lock` is held by a live PipeWire (an exclusive `flock` cannot be
   taken), exit 1 with `...lock is held by a running pipewire; refusing to remove its socket`.
2. Otherwise remove the stale socket and lock **before** starting PipeWire.
3. Wait up to 10 s for the new socket; fail if PipeWire exits first.
4. `chgrp 1003` and `chmod 0660` the socket.
5. Verify the result is exactly `socket 1003 660`, otherwise exit 1 with
   `pipewire socket must be a socket, group 1003, mode 0660 (found: ...)`.

Without step 2, the readiness wait could accept the stale file and PipeWire would later
recreate the socket as 0755. `pw-record` then could not connect and CamillaDSP received
end-of-file, while Spotify still showed "playing". (This description of the old behaviour
comes from the comment in `scripts/container-transport` and the project review; the
pre-fix code was not re-run.)

The worker also detects the symptom directly. A capture child that exits within 0.5 s of
starting (`CAPTURE_STARTUP_WINDOW`) is reported as `capture_connect_failed`
(`audio_container.py`), and the observer trace carries the same reason
(`audio_observer.py`). The worker writes the capture process's stderr to
`<generation>-<segment>.capture.stderr` on the `audio-evidence` volume.

Tests: `tests/audio_transport_socket.py`, `tests/audio_capture_failure.py`.

The same symptom with the reason `owned_child_exited` had another cause, the thread that started the
processes: see "Who starts the audio processes" in [section 4](#4-control-and-admission-path).

`garage_audio/spotify_socket_guard.py` is unrelated to this. It is a cgroup connect gate
for Soloist's loopback control ports from generation A.

### 6.2 Name-resolution failure at boot: the transient-network retry

The policy admission script connects to `http://music-assistant:8095`. While Music
Assistant or the resolver is still starting, that can fail with a DNS or connection error.

`audio_recovery.py` recognises these as transient:

* `socket.gaierror` with `EAI_AGAIN`, `EAI_NONAME` or `EAI_NODATA`;
* `ECONNREFUSED` and `ECONNRESET`;
* the same conditions when wrapped in another exception or only available as text;
* aiohttp class names that arrive as text across `docker exec`, listed in
  `TRANSIENT_CLASS_NAMES` (the policy script prints only a `safe_error_class`, which
  `policy_failure_transient` reads from the attempt's `policy-*.stdout` receipt).

Such a failure is classified `preadmission` even after dependent containers exist, so it
uses the same three-retry budget and exits 75 when that budget is spent. Any
`PermissionError` in the chain still makes the failure terminal (`preadmission`,
`classify_failure`). Tests: `tests/audio_recovery.py`.

## 7. Dashboard

`garage_audio/webserver.py` is a standard-library HTTP server on port 8098 serving the
plain-JavaScript UI in `web/` and a typed JSON API (`API_CONTRACT.md`,
`API_CONTRACT_ROOM.md`).

* **Token.** `GARAGE_APP_TOKEN_FILE` must be a regular file, not a symlink, with no group
  or world permission bits, owned by the server's uid, holding 24 to 4096 ASCII characters
  (`application.private_token`). `scripts/dashboard-stage --deploy` creates it with
  `secrets.token_urlsafe(32)` if it does not exist. No standalone generator script was found.
* **Allowed authorities.** `GARAGE_APP_AUTHORITIES` is an exact comma-separated list of
  `host:port` values.
* **Trusted LAN.** `GARAGE_TRUSTED_LAN_AUTHORITY`, if non-empty, names one authority that
  gets a view-only session without the token: it can read and stop, not change. It must be an address in
  `10.0.0.0/8`,
  `172.16.0.0/12` or `192.168.0.0/16` (`webserver.PRIVATE_NETWORKS`). This traffic is
  plain HTTP. See [dashboard.md](../dashboard.md).
* **No device access.** The dashboard container has no Docker socket and no sound device.
  It has only the public control socket described above.
* **On-platform agent.** The Chat page runs an agent once a provider is configured. The
  dashboard then sends messages and tool results to that provider
  (`garage_audio/agent_runtime.py`). The agent has every registry tool except `agent_ask` and
  applies changes directly: there is no approval or confirmation step, only the fixed limits.
* **What a turn changed.** The last message of a turn that called a changing tool lists those
  calls in `changes_made`, with target, status and duration; `change_summary` sums them up
  (`garage_audio/agent_harness.py`). Chat shows them as a card. If the turn changed the DSP, the
  card offers one step of undo, `dsp_revert`, as long as nothing else has changed the DSP since.
  Volume, playback and room changes have no undo. See
  [agent-sdk.md](../agent-sdk.md#what-a-turn-changed).
* **Panels on stored records.** Listen has [scenes and source
  routing](../dashboard.md#listening-scenes-and-source-routing); Measure has [acoustic history and
  drift](../dashboard.md#acoustic-history-and-drift) and [target curves and the audit
  report](../dashboard.md#target-curves-cut-only-auto-peq-and-share-safe-audit-report). They use
  the operations in [section 8](#feature-layers).
* **Planner panels.** Measure also has the [room and crossover
  workbench](../dashboard.md#room-modes-sbir-placement-and-bi-amp-crossover-workbench) and [room decay and subwoofer
  alignment](../dashboard.md#rt60-room-decay-treatment-and-multi-subwoofer-alignment), and [loudness, headroom and
  quiet hours](../dashboard.md#cut-only-loudness-safe-spl-headroom-quiet-hours-and-sleep-timer). The decay panel can ask the
  server for `decay.analyze` and `decay.compare`. The loudness panel calculates the loudness curve
  and the headroom in the browser, and uses the `schedule.*` and `sleep_timer.*` operations for quiet
  hours and the sleep timer. The browser does the other calculations.

## 8. MCP servers

`garage_audio/mcp_server.py` is the canonical server. Its tools come from
`garage_audio/capability_registry.py`, and it applies changes directly. The other two are for
special cases ([connecting MCP clients](../guides/mcp.md)).

| | Garage Audio MCP | Ops MCP | Remote MCP |
|---|---|---|---|
| Code | `garage_audio/mcp_server.py` | `garage_audio/ops_mcp/` | `garage_audio/remote_mcp.py`, `garage_audio/remote_oauth.py` |
| Start | `sh scripts/dashboard-mcp` (runs `ssh -T -o BatchMode=yes $GARAGE_HOST docker exec -i <container> python -m garage_audio.mcp_server`), or `python -m garage_audio.mcp_server --transport http` | `python -m garage_audio.ops_mcp [--transport stdio\|http] [--config PATH] [--check-config]` | Configured only by `GARAGE_REMOTE_*` environment variables |
| Where it runs | Inside the dashboard container (stdio), or next to it on the audio host (HTTP, `127.0.0.1:8770/mcp`) | On the audio host, as an unprivileged account | Not deployed: its documentation is headed "source only, unactivated" |
| Authentication | stdio: your SSH identity. HTTP: bearer token. The dashboard token stays on the server | stdio: none beyond the process owner. HTTP: bearer token | OAuth 2.1 JWT validation against issuer and JWKS files |
| Surface | Every registry tool, then the legacy names; 5 resources, 1 prompt | Its own detailed tools and `agent_ask` | `garage_status`, `garage_capabilities`, `garage_diagnostics` and the registry tools the token allows |
| Default posture | Direct control inside the fixed limits | The same; `allow_write`, `allow_playback`, `allow_measure` and `require_approval` tighten it | `garage:read` reads; adding `garage:control` gives direct control |
| Documentation | [agents.md](../agents.md), `skills/garage-audio/SKILL.md` | [ops-mcp.md](../ops-mcp.md) | [remote-mcp.md](../remote-mcp.md), [remote-oauth.md](../remote-oauth.md) |

Two properties of the ops MCP server matter for the architecture:

* Its core (configuration, safety policy, tool handlers, room-correction math) uses only
  the standard library. Only `ops_mcp/transport.py` imports the MCP SDK
  ([ops-mcp.md](../ops-mcp.md), "Running it").
* On generation B it runs in **worker mode** (`worker.url` set). `room_apply_correction` and the
  measurement tools then go through the dashboard to the device worker, and so do the tools for EQ,
  delay, gain, crossover, snapshots, presets, A/B compare, speaker identification and scenes. The
  `dsp_get_*` tools answer `private_by_design`. Only `dsp_set_main_volume`, `dsp_set_mute`,
  `dsp_confirm_change` and `dsp_restore_backup` are refused with `not_available_worker_mode`
  ([tools by mode](../guides/mcp.md#tools-by-mode)). CamillaDSP's websocket exists only inside the network-less
  `audio-device` container. Only without `worker.url` do the `dsp_*` tools and
  `room_apply_correction` report `camilladsp_unreachable`. Do not publish the websocket to work
  around that ([two modes](../ops-mcp.md#two-modes-worker-docker-stack-and-legacy)).

### Feature layers

These features sit on top of the control path. Most are standard-library modules that calculate or
keep private records. "Registry" means a tool of the Garage Audio MCP server and the on-platform
agent; "operations" are dashboard operations, which an MCP client reaches with `garage_operation`
and the on-platform agent does not have.

| Feature | Changes the sound? | Where |
|---|---|---|
| [Listening scenes](../listening-scenes.md) | Yes, `scene_apply`; `scene_revert` goes back | Registry, ops MCP |
| [Smart diagnostics](../smart-diagnostics.md) | Only known-safe fixes, with `diagnostics_remediate` | Registry, ops MCP |
| [Quiet hours and sleep timers](../playback-schedules.md) | Rules and the stored timer only when `schedule_evaluate` is called with `apply`; `playback_sleep_timer_set` stops playback by itself | Registry, `schedule.*` and `sleep_timer.*` operations |
| [Source routing rules](../source-routing.md) | No. Nothing applies the rules yet | `routing.*` operations, ops MCP, `garage-audio routing` |
| [Guided room tuning](../guided-room-tuning.md) | No, unless a program supplies a live adapter; none is included | Ops MCP, `garage-audio tune` |
| [Target curves and cut-only auto-PEQ](../target-curves.md) | No, returns a plan | `target.*` operations, ops MCP, `garage-audio target` |
| [Crossover advisor and audit](../crossover-advisor.md) | No, returns a plan or a list of violations | `crossover.*` operations, ops MCP, Python |
| [Room modes, SBIR and placement](../room-acoustics.md) | No | `room.modes`, `room.sbir` and `room.classify` operations, ops MCP, `garage-audio room-modes` |
| [Room decay and treatment](../room-decay.md) | No | `decay.*` operations, ops MCP, `garage-audio decay` |
| [Multi-subwoofer optimizer](../multisub-optimizer.md) | No, returns a plan | `multisub.*` operations, ops MCP, `garage-audio multisub` |
| [Loudness and headroom planner](../loudness-planner.md) | No, returns a plan | `loudness.*` operations, ops MCP, `garage-audio loudness` |
| [Zone sync planner](../zone-sync.md) | No, returns a plan | `sync.*` operations, ops MCP, `garage-audio sync` |
| [Gain staging planner](../gain-staging.md) | No, returns a plan | `gain_staging.*` operations, ops MCP, `garage-audio gain-staging` |
| [Measurement QA](../measurement-qa.md) | No | `mic_check.*` operations, ops MCP, `garage-audio mic-check` |
| [Acoustic history and drift](../acoustic-history.md) | No | `acoustic.*` operations, ops MCP |
| [Profile bundles](../profile-bundles.md) | No, changes stored records | `bundle.*` operations, ops MCP, `garage-audio bundle` |
| [Fleet planner](../fleet-profiles.md) | No, and contacts no target | `fleet.*` operations, ops MCP |
| [Audit report](../audit-report.md) | No | `audit.*` operations, ops MCP, Python |

The ops MCP server keeps its own records in its `state_dir`, apart from those of the dashboard. The
exceptions, in worker mode, are scenes and snapshots, which are the dashboard's. All of this is
tested with fakes and synthetic data only.

**A safe plan is not a check by the device worker.** The planners audit their own plans. The worker does
not run those audits: it enforces its own limits, and it does not know your drivers or the port tuning
of a sub ([what the crossover audit checks](../crossover-advisor.md#checking-a-plan)).

**More than one room.** The stack in this document feeds one garage player. Other rooms are other Music
Assistant players, which `playback_group_set` joins to it. The [zone sync planner](../zone-sync.md) is
separate from that: it calculates how long each zone should wait for the slowest one, and it neither
groups players nor sets a delay.

## 9. Measurement, room correction and microphone calibration

There are two independent implementations. Neither has been verified acoustically. The offline
planners (guided tuning, target curves, crossover, room modes, decay, multiple subs, loudness, zone sync,
gain staging) and the acoustic history are separate from both: see [feature layers](#feature-layers).

**In the dashboard application** (reachable through the HTTP API and the dashboard MCP):

| Concern | Code | Note from the module itself |
|---|---|---|
| Room and listening-profile records | `garage_audio/room_profiles.py` | "No capture, policy mutation, inference, URL fetching, or correction generation" |
| Offline magnitude workflow | `garage_audio/measurement.py` | "There is deliberately no audio executor" |
| REW text import | `garage_audio/rew.py`, `garage_audio/calibration.py` | Cut-only peaking filters; "No acoustic claims" |
| Measurement jobs | `garage_audio/measurement_jobs.py`, `measurement_runner.py`, `measurement_hardware.py` | File/null jobs and an attended hardware adapter, untested on real hardware: [measurement-jobs.md](../measurement-jobs.md) |
| Correction rendering and verification | `garage_audio/measurement_correction.py`, `measurement_verification.py` | "fixtures never acoustic proof" |
| Profile and proposal conversion | `garage_audio/dsp_model.py` | Saved profiles and room proposals to worker configurations; pure, refuses instead of clamping |
| Declarative DSP configuration | `garage_audio/audio_config.py` | The agent tools use `audio.config.apply_direct`: no approval record and no confirmation. It checks everything else, and is also refused if the root-owned tuning policy says `hardware_apply: false` or is unusable. The older `audio.config.apply` needs that switch on, a root-written approval record for the exact proposal, and a confirmation inside the dead-man window |
| Listening presets | `garage_audio/listening_presets.py` | Four built-in cut-only presets. "They are matters of taste, not a measured correction" |
| DSP snapshots | `garage_audio/dsp_snapshots.py` | Named configurations; a restore passes the same checks as any other change |

**In the ops MCP server** (`garage_audio/ops_mcp/`):

| Concern | Code | Tools |
|---|---|---|
| Room model: dimensions, axial modes, placement advice, microphone plan | `room_model.py` | `room_profile_get`, `room_profile_update`, `room_modes`, `measure_plan` |
| Import, target comparison, PEQ and alignment proposals, preview, apply | `room.py` | `room_import_measurement`, `room_compare_to_target`, `room_propose_peq`, `room_propose_alignment`, `room_preview_yaml`, `room_apply_correction` |
| Built-in sweep engine | `measure.py`, `measure_math.py`, `measure_io.py` | `measure_noise_check`, `measure_level_check`, `measure_sweep`, `measure_abort`, `measure_get`, `measure_average` |
| Guided session | `measure_session.py` | `measure_session_start`, `..._confirm_placement`, `..._advance`, `..._finish`, `..._cancel`, `..._status` |
| Microphone calibration | `measure_cal.py` | `measure_mic_detect`, `measure_calibration_fetch`, `measure_import_calibration`, `measure_calibration_status`, `measure_list_calibrations` |
| Optional REW backend | `measure_rew.py` | Off by default; described in the example configuration as unverified against a live REW |
| Speaker-protection limits | `safety.py` | Hard limits are code constants; configuration may only tighten them |

Properties checked in the code:

* In worker mode proposals are cut-only: at most 6 filters per channel, -12 to 0 dB. In legacy mode
  they are cut-biased. The example configuration sets `room_correction.max_boost_db`
  to `0.0` (`config/ops-mcp.example.json`; `room.py` docstring).
* In worker mode the device worker renders and plays the sweep, and the ops server only records
  the microphone. Without `worker.url` the sweep engine plays through the stack's own sink, the
  one that feeds CamillaDSP, using an operator-configured command (`measure.py` docstring). It needs the optional `numpy`
  dependency (`pyproject.toml`, extra `measurement`).
* `measure_calibration_fetch` is the only tool that contacts the internet
  (`OPEN_WORLD` in `ops_mcp/tools.py`). It is gated by `allow_write`. The example
  configuration notes that the miniDSP download is "unverified against a real serial" and
  that the site's robots.txt disallows `/`.
* [ops-mcp.md](../ops-mcp.md) states the tools are "tested against fakes for CamillaDSP,
  Music Assistant, `systemctl`, `docker` and `journalctl`" and that measurement is
  "verified only against a simulated room".

`research/active_control.py` is separate synthetic numerical research with no audio or
device access ([active-control-research.md](../active-control-research.md)).

## 10. What is compiled in

These values are literals in the source, not configuration. Line numbers are omitted on
purpose; search for the named symbol.

| What | Where |
|---|---|
| The hardware model of a **version 1** device policy (UMC1820): USB vendor, product, ALSA card id, channel count, sample format. In a version 2 policy these are configuration | `garage_audio/audio_device.py`: `MODEL`, `CAPABILITIES` |
| Device worker account uid 1002, gid 1003. Also the required device node owner in a version 1 policy; a version 2 policy names the owner itself | `compose.audio.yaml`; users created in `Dockerfile.audio`; `garage_audio/audio_device.py`: `DEVICE_UID`, `DEVICE_GID` |
| Compose project name `garage-audio-next` | `garage_audio/host_config.py`: `PROJECT` |
| Player id `02:00:00:00:21:01` (overridable only for the observer, via `GARAGE_AUDIO_PLAYER`) | `scripts/container-transport`, `scripts/audio-lifecycle-policy.py`, `garage_audio/audio_observer.py` |
| Management address pool `10.203.0.0/16`, split into /29 networks | `garage_audio/audio_network.py`: `management_network` |
| amd64 only | `Dockerfile.dashboard` (`dpkg --print-architecture` test), `garage_audio/spotify_socket_guard.py` (legacy) |

**Per-install values are configuration**, read from root-owned files and validated by the
shared stdlib module `garage_audio/host_config.py`. The boot owner, the device worker, the
guard, the enrollment installer and `scripts/check-host-config` all import it, so the
pre-deploy check and the runtime apply the same rules. Nothing has a default; errors name
the key and never echo the value.

| Value | Where it is configured | Validator |
|---|---|---|
| USB serial of the interface, or in a version 2 policy a USB port instead | `identity.serial` or (version 2) `identity.binding` in `/etc/garage-audio/docker-device.json` | `validate_serial`, `validate_device_identity` |
| Any other USB DAC: model, format, outputs, layout | A version 2 `/etc/garage-audio/docker-device.json` ([hardware profiles](../hardware-profiles.md)) | `hardware_profile.validate_policy_v2` |
| Macvlan parent interface | `parent_interface` in `/etc/garage-audio/audio-boot.json` | `validate_interface` |
| Carrier MAC address | `carrier_mac` in `/etc/garage-audio/audio-boot.json` | `validate_mac` |
| Carrier image: a local image id, or a registry reference pinned by digest | `carrier_image` in `/etc/garage-audio/audio-boot.json` | `validate_carrier_image` |
| Install root; Music Assistant state, `settings.json` (`ma_settings`) and enrollment root are derived from it | `install_root` in `/etc/garage-audio/audio-boot.json` | `validate_install_root`, `derived_paths`, `validate_enrollment_root` |
| Music Assistant endpoint for enrollment | root-owned enrollment deployment input | `validate_ma_endpoint`: `http://music-assistant:8095` or an RFC1918 IPv4 literal on port 8095 |

Formats, failure messages and the porting procedure are in
[porting](../operations/porting.md); upgrading a host that ran the compiled-in version is
in [host configuration migration](../operations/host-config-migration.md).

## 11. Technology stack

This table was moved from the top-level README.

| Layer | Technology | Role |
|---|---|---|
| Application | Python 3.13+, standard-library HTTP server, JSON Schema | Shared typed operations, validation and persistent workflow state |
| Web interface | Plain JavaScript ES modules, HTML and CSS | Dependency-free dashboard, plots, setup and measurement controls |
| Agent interface | Official Python MCP SDK / FastMCP | The dashboard MCP server (stdio over SSH) and the ops MCP server (stdio or HTTP) |
| Music backend | Music Assistant, Soloist, Squeezelite | Spotify Connect, queues and decoded audio transport |
| Audio graph | PipeWire, WirePlumber, ALSA | Private stream routing and explicit Linux device access |
| DSP | CamillaDSP and its Python client | Channel routing, headroom, crossover/filter graphs and offline renders |
| Deployment | Docker Compose, Linux host device policy and service tooling | Separate application/audio roles and persistent private state |
| On-platform agent | Standard library HTTP | Anthropic, OpenAI or an OpenAI-compatible server; off until configured |

Versions are pinned in `requirements.txt` (Python packages), `compose.yaml` (Music Assistant
2.10.5), `Dockerfile.dashboard` (Python base image and CamillaDSP 4.1.3) and
`Dockerfile.audio` (distribution packages for PipeWire, WirePlumber and Squeezelite).

## Glossary

| Term | Meaning in this project |
|---|---|
| **Admission** | A check that must pass before the next step is allowed: policy admission (MA provider settings) before the transport starts, play admission (a ticket) before the DAC is opened. |
| **Attended** | Requiring a person physically present to approve or supervise. Used for anything that makes sound on purpose, such as test signals. |
| **Authority** | Two unrelated uses. (1) An HTTP `host:port` the dashboard accepts (`GARAGE_APP_AUTHORITIES`). (2) The per-generation `authority/` receipt directory whose files (`authority.json`, `revoked.json`) tell containers whether their generation is still valid. |
| **Carrier** | The container that only holds the private network namespace. Music Assistant, the transport and the observer join it. |
| **Commissioned** | Physically verified by a person: the right jack, the right speaker, a safe gain. Software cannot commission an output. |
| **Device worker** | The `audio-device` container process (`garage_audio.audio_container`). The only thing that opens the DAC. |
| **FILE mode** | The worker's default mode (`--mode file`), which renders to a file instead of opening hardware. The other modes are `hardware`, `scalar` and `standby`. |
| **Frozen inputs** | Compose files, the environment file and the DHCP hook copied to root-owned locations and pinned by sha256 in the boot configuration. `config/audio-boot-inputs.json` is a manifest of source files pinned the same way for the installer. |
| **Generation** | One lifetime of the carrier namespace and every container bound to it. Nothing survives a generation change; all roles are recreated. |
| **Guard** (also "guardian") | The root process that re-verifies a generation every 0.2 s and revokes it on any change. |
| **Intent revision** | A label in the older documents (for example "intent 16") that numbers the goal the work was done under at the time. The repository does not define the term; this reading is an interpretation. Treat it as a historical marker, not a version you can install. |
| **Lifecycle owner** (also "network owner", "owner") | `garage-audio-network.service`, running `scripts/audio-lifecycle.py` as root. The only component allowed to create or recover a generation. |
| **Pairing ports** | The TCP ports Soloist advertises for Spotify Connect. Opened in the carrier firewall only after the listener is verified. |
| **Preadmission** | A failure class: infrastructure was not ready, or a transient network error occurred. Retried within the bounded budget. |
| **Receipt** | A JSON or text file the owner or guard writes into the generation directory as evidence of a step (`lease.json`, `boot-ready.json`, `driver-failure.json`, `pairing-listeners.json`, ...). |
| **Revoke** | End a generation: record the reason in `authority/revoked.json` and stop its containers. |
| **Scalar** | A qualification mode that measures signal levels as numbers without playing through hardware ([audio-scalar-qualification.md](../audio-scalar-qualification.md)). |
| **Soloist** | The Spotify Connect receiver binary used by Music Assistant's Spotify Connect plugin. It is not included in this repository. |
| **Standby** | A worker mode with no device mappings at all, used for qualification. |
| **Ticket** | A short-lived, one-use permission from the observer to the worker to begin a playback segment. |
| **Transport** | The `audio-transport` container: PipeWire, WirePlumber and Squeezelite. It carries PCM but has no sound device. |
