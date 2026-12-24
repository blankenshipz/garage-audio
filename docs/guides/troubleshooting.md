# Troubleshooting

This page covers the Docker "network owner" stack (generation B in the
[architecture](../design/architecture.md#1-two-generations-in-one-tree)). Every command,
path, message and number below was checked against the source. **None of it was exercised
on audio hardware while writing this page**, and nobody but the author has run this stack.
Where a statement is advice rather than something the code does, it says so.

Placeholders: `192.0.2.10` (the audio host's LAN address), `<user>@<audio-host>` (an SSH
target), `/srv/garage-audio` (an install root), `<state-root>` (the owner's state
directory, `/var/lib/garage-audio-network` unless you changed the code).

For problems with a plan rather than with the running stack, such as a rejected sweep, boomy bass or an
echo between zones, go to [planning and tuning symptoms](#planning-and-tuning-symptoms-offline-tools).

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

## Start with `garage-audio doctor`

```sh
garage-audio doctor                                 # as yourself
sudo "$(command -v garage-audio)" doctor            # also reads the root-only files
garage-audio doctor --phase running                 # a configured service that does not answer is a failure
```

It is read-only: it starts nothing, opens no sound device and prints no secrets. Every line
that is not `[PASS]` says why, and has a `fix:` to try and a `docs:` page to read. Work on
the `[FAIL]` lines first. `[WARN]` may be fine for your setup, and `[SKIP]` means the check
did not run, not that it passed. The last line names the
[setup mode](cli.md#setup-modes).

`doctor` checks prerequisites and configuration. It does not show whether the owner or its
containers run, or whether you can hear anything; for that, continue below. If the command
is not installed, see [running it from a checkout](cli.md#getting-the-command).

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
| `backoff` | A retryable failure (owned workload crash, guard heartbeat stall, driver timeout, changed DHCP address) closed the generation; the owner is waiting 5, 30 or 120 s | Wait. Do not restart it |
| `waiting_for_dhcp` | The DHCP lease was lost, or cannot be obtained again. The owner retries after 5, 30, 60, 120, then every 300 s, without a count limit | Check the router and the network link. Do not restart it |
| `waiting_for_device` | The configured audio device is unplugged or powered off. Same delays as `waiting_for_dhcp`, without a count limit | Switch it on. The owner resumes within 300 s; restart it to resume at once |
| `stopped` | Stopped deliberately | `systemctl start` when ready |
| `terminal` | A security, ownership, identity, permission or unclassified failure, `address_lost`, or a lease failure whose guard record or stop could not be proved. Never retried by the owner | Fix the cause, confirm no generation containers run, start once |
| `exhausted` | The three retries of this owner invocation are used up. The count resets only after a generation stayed ready for 6 hours | Fix the cause, then start once |
| `unknown` | No `recovery-state.json` under that root | Check that the root is right and that the owner has ever run |

Receipts of the newest generation:

```sh
sudo sh -c 'g=$(ls -td /var/lib/garage-audio-network/generation-* | head -1); echo "$g"; ls "$g" "$g/authority"'
```

Files you may find there, and who writes them:

| File | Content |
|---|---|
| `driver-failure.json` | Exception class name, errno, and the `recovery` classification (`recoverable`, `preadmission`, `lease_outage`, `terminal`). No message text (`scripts/audio-lifecycle.py`) |
| `guard-failure.json`, `guard-revoked.json`, `authority/revoked.json` | Why the guard ended the generation (`kind` or `reason`) |
| `guard-heartbeat.json` | Time of the guard's last full pass |
| `lease.json`, `lease-events.jsonl` | The DHCP lease and its history (`scripts/bootstrap-audio-network.py`). With a static address only `lease.json`, with `"static": true` |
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
| Spotify shows playing, but the sound stops at once or never starts, reason `owned_child_exited` | [Sound stops as soon as playback starts](#sound-stops-as-soon-as-playback-starts) |
| Speakers visible, pressed Play, nothing; readiness `waiting_for_play` | [Visible but will not play](#spotify-device-visible-but-will-not-play) |
| Speakers visible, status `playing`, still silent | [Playing according to software, silent in the room](#playing-according-to-software-silent-in-the-room) |
| Playback stopped by itself and `audio.status` shows a `reason` | [Playback fault codes](#playback-fault-codes) |
| Speakers missing from Spotify | [Device missing from Spotify](#device-missing-from-spotify) |
| Owner fails at boot with a name-resolution or connection error | [DNS and transient network errors at startup](#dns-and-transient-network-errors-at-startup) |
| Playback paused for a while after the router handed out a different address, or state `waiting_for_dhcp` | [The address changed (DHCP)](#the-address-changed-dhcp) |
| `Address already in use`, or `dedicated carrier MAC still owned after bounded wait` | [Carrier MAC still held](#carrier-mac-still-held) |
| `bounded DHCP admission timed out` or `DHCP helper exited` | [No DHCP lease](#no-dhcp-lease) |
| State `terminal` with a permission error after reboot or USB replug | [Device node ownership](#device-node-ownership-after-reboot-or-replug) |
| `USB identity/capabilities changed`, `configured audio device not present` or `ambiguous audio device` | [Device identity](#device-identity-failures) |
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
| Play refused, reason `tuning_policy_invalid` | [Tuning refusals](#tuning-approval-trial-and-measurement-refusals) |
| The sound changed back by itself and playback stopped; reason `configuration_trial_expired` | [Tuning refusals](#tuning-approval-trial-and-measurement-refusals) |
| Playback stopped right after a correction was applied or reverted | [Tuning refusals](#tuning-approval-trial-and-measurement-refusals) |
| A measurement stopped; reason `measurement_preempted_by_play` | [Tuning refusals](#tuning-approval-trial-and-measurement-refusals) |
| An ops tool returns `approval_required`, `awaiting_human_approval`, `hardware_apply_disabled`, `measurement_disabled`, `calibration_required` or `not_available_worker_mode` | [Tuning refusals](#tuning-approval-trial-and-measurement-refusals) |
| Music Assistant web UI unreachable on the carrier's address | [MA web UI](#music-assistant-web-ui-is-not-reachable-from-the-lan) |
| Planning a system: the DAC is missing or has too few channels | [DAC and channel count](#dac-not-detected-or-wrong-channel-count) |
| Planning a system: the limiter works all the time, excursion risk, distortion | [Limiter and excursion](#limiter-trips-excursion-warnings-or-no-headroom) |
| `mic-check` says `FAIL`, or `Ready for PEQ: NO` | [Rejected sweeps](#measurement-sweep-rejected) |
| Boomy bass, or no bass at one seat, with two or more subs | [Several subs](#boomy-bass-or-deep-nulls-with-several-subs) |
| Echo between two zones, or zones that move apart | [Echo and drift](#echo-or-drift-between-garage-and-patio) |
| Loudness contour, quiet hours or the 4-hour stop not as expected | [Loudness and quiet hours](#loudness-quiet-hours-or-the-play-cap-surprise-you) |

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

## Sound stops as soon as playback starts

**Symptom.** You press Play, Spotify shows the track playing, and the room is silent.
`audio.status` reports reason `owned_child_exited` after every Play. Worker-run measurements stop
the same way.

**Cause, in builds without the fix.** The device worker started its capture and CamillaDSP
processes from the thread that answered the Play request. They are set to die with their parent, and
Linux applies that to the parent *thread*, so they were killed when the request was answered.

**Fix.** Update: one thread that lives as long as the worker now starts them (`Spawner` in
`garage_audio/audio_container.py`; "Unreleased" in the [changelog](../../CHANGELOG.md)). The worker is
copied into the audio image at build time, so rebuild the audio image, pin the new image id in the
boot configuration and restart the **owner**, with the amplifier down. The fix is tested with
synthetic child processes, not on real hardware.

**If your image has the fix**, or the reason appears only now and then, an audio process really did
stop. Press Play again. If it repeats, read the worker's private logs, and see
[out of memory](#out-of-memory-all-containers-exited-137).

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

## Playback fault codes

When the device worker stops playback, it stops the audio processes, closes the device and puts one
code in `reason` (`audio.status`, `playback_status`). It never resumes by itself: playing again
always needs a new Play in Spotify. Turn the amplifier down before you try again.

| Code | Meaning | Safe next step |
|---|---|---|
| `playback_cap_reached` | Playback reached the fixed 4-hour limit, counted from the first Play after the last stop and including pauses | Nothing is broken. Press Play |
| `pause_expired` | Playback stayed paused for more than 10 minutes | Press Play |
| `observation_watchdog` | The Spotify receiver did not report for more than 3 seconds | Press Play. If it repeats, check the `audio-observer` and `music-assistant` containers |
| `capture_connect_failed` | The capture process ended within 0.5 seconds of starting | See [the PipeWire socket permission race](#the-pipewire-socket-permission-race) |
| `owned_child_exited` | A capture or CamillaDSP process ended while it should have been running | See [sound stops as soon as playback starts](#sound-stops-as-soon-as-playback-starts) |
| `device_missing` | The audio interface is unplugged or switched off | Connect it, switch it on, restart the owner unit, then press Play |
| `device_changed` | The interface, its device nodes or the device policy are no longer the ones this playback started with | Check that the right interface is connected ([device identity](#device-identity-failures)), restart the owner unit, then press Play |
| `device_permission` | The device nodes, the device policy or the lock file have the wrong owner or mode, or a node is missing from the container | See [device node ownership](#device-node-ownership-after-reboot-or-replug) |
| `dsp_unreachable` | CamillaDSP stopped answering on its private socket | Press Play. If it repeats, read the worker's private logs |
| `output_clipped` | CamillaDSP counted clipped samples in the output | Lower the Spotify volume, the measurement level or `headroom_db`, then press Play. Do not raise a limit to get past it |
| `dsp_volume_violation` | CamillaDSP's main volume was above the fixed 0 dB ceiling. Nothing in this stack sets it that high | Restart the owner unit, and find out what else can reach the DSP before you play |
| `device_policy_changed` | The device policy file changed after the worker loaded it. Play and measurements are refused before the device is opened | Check the wiring, then follow [changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout) |
| `guardian_fault` | The thread that enforces these limits failed. The worker stops the audio and exits, which ends the generation | Read the journal and the worker's logs, then restart the owner unit |
| `child_unreaped` | An audio process was killed but has not exited, for example because it is stuck in the USB driver. It may still hold the device, so Play and measurements are refused until it exits | Keep the amplifier down and restart the owner unit. If the process stays, reboot the host |
| `device_monitor_lost` | The device check did not complete for more than 1 second | Check the load on the host, then press Play |
| `device_identity_or_dsp_guard_lost` | The device check failed in a way that none of the codes above describes | Check the interface, then press Play. If it repeats, read the worker's private logs |
| `watchdog_or_deadline` | Older workers only: any one of the first three codes | Press Play |

"Restart the owner unit" means `sudo systemctl restart garage-audio-network.service`; read
[rule zero](#rule-zero) first, because a start can make sound.

**Levels.** While playing or measuring, `audio.status` also has `signal`: the peak and RMS level
of each routed output in dBFS, and the samples clipped since Play. These are digital levels, not
loudness in the room (dB SPL). `signal` is `null` when there is no reading from the last
2 seconds. `null` does not mean silence. After `output_clipped` it shows the clip count for up to
2 seconds, without levels.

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
  and the count resets only after a generation has stayed ready for 6 hours.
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
* The base unit (`config/system/garage-audio-network.service`) has `Restart=no`, and the
  drop-in keeps it. A terminal exit 1 therefore stays stopped until you start the owner.
* Earlier versions of the base unit had `Restart=on-failure`, which also restarted exit 1. If
  yours is an older install, check with
  `systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus -p StartLimitBurst`.
  `Restart` should be `no`; otherwise install the current base unit. This was derived from
  reading the files, not from a running system.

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
guard closes the generation when the address changes, by design, and the owner then retries
with a new one. The old generation cannot simply continue at the new address: Music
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

**Keep the address stable (not yet verified on real hardware or with a real router).** There are
two ways:

1. A DHCP reservation on your router. The carrier always sends the hostname `garage-audio`
   (`carrier_network.hostname` changes it), so look for that name in the router's device list.
2. A static address, without DHCP: `carrier_network` with `"mode": "static"` in
   `/etc/garage-audio/audio-boot.json`. Choose an address outside the router's DHCP range. See
   [porting](../operations/porting.md#carrier-address-carrier_network).

A reservation needs the carrier's MAC address. It is `carrier_mac` in the root-only boot configuration:

```sh
# From the boot configuration, as root:
sudo python3 -c 'import json; print(json.load(open("/etc/garage-audio/audio-boot.json"))["carrier_mac"])'

# Or from a running generation, as root (the carrier container is named gaudio-net-<id>-carrier):
pid=$(docker inspect --format '{{.State.Pid}}' "$(docker ps -q --filter name=-carrier)")
sudo nsenter -t "$pid" -n ip link show ga-lan
```

Each installation sets its own `carrier_mac`, and it stays the same until you change it there.
Two installations on one LAN need different values, or they collide; a changed value gets a new
lease, so a reservation must follow it. The rules for the value are in
[porting](../operations/porting.md#carrier_mac-validate_mac).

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
directory; `ip link` for the parent interface. In the router's device list the carrier appears
under the hostname `garage-audio`, unless `carrier_network.hostname` sets another one.

**A lease without a router is accepted.** If the DHCP server offers no router, the
carrier starts without a default route: it works on its own subnet only, and Spotify has no
internet access. `gateway` in `lease.json` is then `null`. Fix the router option on the DHCP server.

**Without a DHCP server.** Set a static address with `carrier_network`
([porting](../operations/porting.md#carrier-address-carrier_network)). If the owner then reports
`static carrier address already in use on the LAN`, another device answered for that address:
choose a free one.

The stable hostname, the static address and the missing-router case have not yet been verified on
real hardware or with a real router.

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
| `configured audio device not present` | The device is unplugged or powered off. At start the owner waits for it (`waiting_for_device`). Check `cat /proc/asound/cards` |
| `ambiguous audio device: ...` | Several attached devices match the policy. Bind one by a unique serial or by USB port |
| `configured USB device ...` | It is attached with another card id or on another USB port, or reports no serial. `scripts/bootstrap-container-audio.py --inspect` shows the current values |
| `USB identity/capabilities changed; no remap or fallback` | Vendor, product or **serial** of the connected interface differs from the identity in the device policy. Check `cat /proc/asound/card*/stream0` and the serial (porting, [USB serial](../operations/porting.md#to-use-your-own-umc1820)) |
| `validated policy identity required; no discovery fallback` | The identity handed to the device check did not come from a validated policy |
| `device policy identity changed; revoke current generation` | `/etc/garage-audio/docker-device.json` changed while a generation held the device |
| `no playback alternate setting offers ...; available: ...` | The device does not offer the policy's channels, format and rate together. The message lists what it does offer |
| `identity.serial: 1-64 ASCII letters, digits or - _ . : required; no fallback to discovery`, `identity.serial: placeholder value; set the real USB serial of this interface`, `identity.serial: string required (...)` | The serial in the device policy (or given to the bootstrap with `--serial`) is missing, malformed or a template value such as `<SERIAL>` |
| `exact reviewed UMC policy required` (optionally `: keys ...` or `: identity keys`) | Apart from the serial, `/etc/garage-audio/docker-device.json` is version 1 and does not equal the reviewed model (`MODEL`, `CAPABILITIES`, uid 1002, gid 1003, outputs `[3, 4]` or `[3, 4, 5]`), with exact types, or has duplicate keys |
| `immutable root-owned device policy required` | That file is not a root-owned regular file, is group or world writable, or is larger than 4096 bytes |
| `private device ownership lock required` | `/var/lib/garage-audio/device-lock/owner.lock` is not a regular file owned by uid 1002 with mode 0600 |

Another UMC1820 needs only its serial in the device policy, which the bootstrap writes. A
different interface needs a version 2 policy. See
[porting](../operations/porting.md#to-use-a-different-interface).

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
  identity stops, which must never be restarted automatically. Only exit 75 is, by
  the recovery drop-in; the shipped base unit has `Restart=no`.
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
* A lost lease (`dhcp_lease_lost`) and a changed address (`dhcp_address_changed`) are retried
  too; `address_lost` is terminal. See [The address changed (DHCP)](#the-address-changed-dhcp).
* A stop of `music-assistant` or `audio-device`, an OOM kill, a signal exit, or an exit
  status 0 is **not** recoverable: the generation ends `terminal`. For OOM kills see
  [Out of memory](#out-of-memory-all-containers-exited-137).
* A guard that exited without recording one of these retryable kinds (as opposed to stalling)
  is terminal.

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
| `exact network-only boot schema required: missing key(s) <names> (see docs/operations/host-config-migration.md)` | One or more of the eleven required keys is absent. A boot configuration written for the earlier compiled-in version lacks `carrier_image`, `carrier_mac`, `install_root` and `parent_interface`; see [host configuration migration](../operations/host-config-migration.md) |
| `exact network-only boot schema required: unknown key(s) <names>` | A key that is neither one of the eleven nor `ma_enrollment`, `carrier_network` or `notify_hook` |
| `exact network-only boot schema required` | `project` is not `garage-audio-next`, or the file is not a JSON object |
| `duplicate JSON key refused`, `non-finite JSON number refused` | Strict JSON parsing |
| `install_root: ...` | `install_root` is not an absolute, normalized, dedicated directory. The suffix says which rule failed ([porting](../operations/porting.md#install_root-validate_install_root)) |
| `parent_interface: ...` | Not a 1 to 15 character interface name, `lo` or `ga-*`, or a placeholder ([porting](../operations/porting.md#parent_interface-validate_interface)) |
| `carrier_mac: ...` | Not a lower-case, unicast, locally administered MAC, or a placeholder ([porting](../operations/porting.md#carrier_mac-validate_mac)) |
| `carrier_image: ...` | Not a local `sha256:` image id or a reference pinned by digest (a tag is refused), or a placeholder ([porting](../operations/porting.md#carrier-image)) |
| `carrier_network: ...` | The optional address settings are wrong; the suffix says which rule failed ([porting](../operations/porting.md#carrier-address-carrier_network)) |
| `notify_hook: ...`, `notify_hook.path: ...`, `notify_hook.sha256: ...` | Not `"disabled"` and not an object with exactly an absolute `path` and a lowercase `sha256` ([notification hook](../audio-recovery.md#notification-hook-optional)) |
| `carrier image not present locally; build or load the configured carrier_image first` | The image named by `carrier_image` is not on this host. The owner never pulls it |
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
`camilladsp_unreachable`; measurement tools return `stack_not_ready`. This happens when
the ops server has no `worker.url` on the Docker stack.

**Cause.** In this topology CamillaDSP listens on `127.0.0.1:1234` inside the
`audio-device` container, which has `network_mode: none` (`compose.audio.yaml`), and it
only exists while a playback segment is running. The carrier's firewall also drops TCP
1234 and 1235 from the LAN.

**This is intended.** Do **not** publish, proxy or forward that websocket to make the
tools work. It is an unauthenticated control interface to the DAC's gain. The websocket
path is retired on the Docker stack.

**Fix.** Put the ops server in worker mode: set `worker.url` to the dashboard's loopback
URL (`http://127.0.0.1:<port>`) and `worker.token_file` to a file with the dashboard
automation token (owned by the ops user, mode 0600). Corrections and measurement then go
through the device worker. In worker mode the `dsp_get_*` tools answer with
`dsp_evidence: "private_by_design"`, `diagnose` no longer needs the websocket, and the tools for
EQ, delay, gain, crossover, snapshots and presets go through the worker too. Only
`dsp_set_main_volume`, `dsp_set_mute`, `dsp_confirm_change` and `dsp_restore_backup` return
`not_available_worker_mode`: they remain for legacy native installs where a CamillaDSP websocket is
already on the host's loopback ([tools by mode](mcp.md#tools-by-mode)).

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
| `[MEASURE]` | `allow_write` and `allow_measure`. With `require_approval`, audible steps also need a human `measure` approval record |

Turn a flag on deliberately, in the configuration file or with
`GARAGE_OPS_MCP_ALLOW_WRITE` and friends, after reading the
[security model](../ops-mcp.md#security-model). `recover_audio_stack` additionally keeps a
minimum interval between actions (`supervisor.min_action_interval_seconds`, 120 in the
example) and needs permission to run `systemctl start|restart` on the owner unit.

## Tuning: approval, trial and measurement refusals

Tuning (measurement signals and DSP corrections) is decided by the device worker from
two root-owned inputs: the tuning policy `/etc/garage-audio/tuning/tuning.json` and the
approval records in `/var/lib/garage-audio/approvals`. Read the state first, without
changing anything: the dashboard's **Tuning** panel, or the ops tool `tuning_status`.
Background: [human approval](../ops-mcp.md#human-approval).

**By default there is no approval and no trial**: changes apply directly, inside the fixed limits, and
stay until reverted. What this section says about approval records, confirming and trials applies only
with `require_approval: true` on the ops server, or to the older `audio.config.apply` and
`audio.measure.start` operations.

**Worker reason codes** (dashboard status `reason`):

| Reason | Meaning | What to do |
|---|---|---|
| `tuning_policy_invalid` | The tuning policy file exists but is unusable: not owned by root, writable by group or others, not valid JSON, an unknown key or a value out of range. Play is refused before the device is opened. An **absent** file is not an error: direct changes and measurements are then allowed, the older operations that need an approval record are refused, and the default protection applies | As root, fix the file (root:root, mode 0644, directory root:root 0755). Check a candidate with `scripts/check-host-config --tuning <file>`; start from `config/audio-tuning.example.json`. Press Play again |
| `configuration_trial_expired` | An applied configuration was not confirmed within the trial window (`confirm_seconds`, default 900). The worker stopped playback and returned to the previous configuration. A worker restart does not extend the window | Nothing is broken. Press Play. To try again, propose, get a new approval and apply again; the old approval was used up |
| `configuration_apply`, `configuration_reverted` | A configuration was applied or reverted. Both stop playback so the new graph loads on a clean start | Press Play again |
| `measurement_preempted_by_play` | Someone pressed Play while a measurement signal was running. Play always wins; the run is `aborted` and its recording discarded | Stop the music (Stop on the dashboard), then repeat the sweep |
| `measurement_complete`, `measurement_aborted` | A worker-run measurement ended normally or was stopped (`measure_abort`, Stop) | None |
| `measurement_deadline`, `measurement_child_exited`, `measurement_start_failed`, `measurement_state_lost` | A measurement run failed: it overran its deadline, the DSP process exited early, could not start, or the worker lost track of it. The recording is discarded | Read the worker's private logs. Do not raise levels to "get through"; repeat once, then investigate |
| `output_clipped` during a measurement | CamillaDSP's clipped-sample counter rose; the run is `failed` with `clipped: true` in the measurement status. Older workers report `device_identity_or_dsp_guard_lost` | Lower the level. Check the policy's `measurement_max_dbfs` and the amplifier gain |
| A device or DSP code such as `device_missing` during a measurement | The device guard ended the run | See [playback fault codes](#playback-fault-codes) |

**Refusals an ops MCP tool returns:**

| Error (or worker `reason`) | Meaning | What to do |
|---|---|---|
| `approval_required` | No valid root-written record for this action | A human runs the command the tool returned, on the audio host, from the root-owned release copy: `sudo scripts/approve-audio-change measure` or `... apply <proposal id>` (legacy mode: `... dsp`). The agent cannot and must not |
| `status: awaiting_human_approval` (not an error) | `room_apply_correction` proposed and validated; the worker waits for the approval of that proposal id | Compare the id with the dashboard Tuning panel, approve, then call the tool again. An `apply` record is valid for 10 minutes by default and for one apply |
| `hardware_apply_disabled`, `measurement_disabled` | The policy switch is off, or the policy is invalid (`tuning_policy_status` in `tuning_status`). An absent policy blocks only operations that need an approval record | Only the owner can set `"hardware_apply": true` / `"measurement": true` in the policy |
| `trial_pending` | A trial is still open; a second apply is refused | `room_confirm_correction` or `room_revert_correction` first |
| `no_trial_pending`, `trial_expired`, `nothing_to_revert` | Confirm arrived too late (the worker already reverted), or there is nothing to confirm or revert for that id | `tuning_status`; apply again if wanted |
| `stale_proposal`, `unknown_proposal`, `not_validated` | The accepted configuration changed after the proposal was made, the worker restarted (proposals are kept in memory only), or validation was skipped | Call `room_apply_correction` again; it proposes and validates afresh. A new proposal id needs a new approval |
| `outputs_differ_from_policy` | The proposal routes outputs other than the device policy's `outputs` (for example a sub without output 5 in the policy) | The owner changes the device policy first |
| `layout_differs_from_policy` | The proposal uses the four outputs as `2.2` while the device policy declares `bi-amp`, or the reverse | Propose the layout in `policy_layout` (`dsp_status`). If the declared layout is wrong, the owner fixes the policy |
| Play refused, reason `speaker_layout_unconfigured` | A `bi-amp` policy has no accepted configuration yet | Apply a `bi-amp` configuration with the right `crossover.tweeter_highpass_hz` for your tweeters |
| `verification_only_measurement` | The proposal was fitted on a sweep taken with the correction active, an imported file, or a measurement from before a routing change | Sweep again with `bypass_correction=true` (the default) and propose again |
| `safety_limit` on apply | A filter boosts, or is outside the worker limits (6 filters per channel, −12 to 0 dB, Q 0.5 to 10) | Propose again in worker mode; the fit then stays inside the limits |
| `calibration_required` | `measurement.mic.kind` is `usb_calibrated` and the calibration for the mic orientation in use is missing (or only the other orientation's file is installed) | Install both files (`measure_calibration_fetch` or `measure_import_calibration`). A session started before that must be restarted with `measure_session_start replace=true` |
| `stack_busy` (`playback_active`, `playback_paused`, `playback_starting`) | Music is playing or paused; a measurement never interrupts playback | Press Stop on the dashboard. Pause alone is not enough |
| `busy` (`measurement_running`, `measurement_interval`) | A run is active, or the minimum gap between runs has not passed | Wait, or `measure_abort` |
| `safety_limit` (`level_above_cap`) | The level is above the policy's `measurement_max_dbfs` or the approval's `--max-dbfs` | Use a lower level; do not ask for a higher cap to fix a noisy room |
| `not_available_worker_mode` | A tool that only works on CamillaDSP's websocket was called on the Docker stack: `dsp_set_main_volume`, `dsp_set_mute`, `dsp_confirm_change` or `dsp_restore_backup` | Use the tool named in the error ([tools by mode](mcp.md#tools-by-mode)) |
| `worker_not_configured`, `worker_credential_invalid`, `worker_unavailable` | `worker.url` / `worker.token_file` missing or wrong, token file not private (owner, mode 0600), or the dashboard is not reachable on loopback | Fix the ops configuration; check with `--check-config` |
| `invalid_argument` for a confirmation flag on `measure_level_check` / `measure_sweep` | The agent-supplied confirmation argument was removed | Drop it. No confirmation argument exists; with `require_approval`, consent is the approval record |

**`approve-audio-change` refuses to run.** It must run as root, and the script, the
library it imports and every directory above them must be root-owned and not writable by
group or others. Run it from the root-owned release copy, not from a working checkout.
The approvals directory must be a real directory, root:root 0755.

**Approved, but the worker still says approval required.** Check, in this order: the
record expired (`sudo scripts/approve-audio-change list`); the proposal id differs (a
re-proposal after any configuration change gives a new id); the record was already used
(an `apply` record is consumed just before the commit, even if a Stop then cancelled
it); the worker container does not see root-owned files as uid 0 (user-namespace
remapping), in which case every record and the policy read as invalid and everything
fails closed; host and container clocks disagree.

**Nothing here extends the 4-hour play cap.** A trial, a confirm or a measurement does
not reset it.

## Music Assistant web UI is not reachable from the LAN

In this topology that is expected. The carrier's firewall (`Carrier.start` in
`audio_network.py`) drops TCP 8095 arriving on the LAN interface and accepts it only from
the private management interface that the dashboard uses. The repository
provides no other route to Music Assistant's own UI in this topology. The dashboard's
Music Assistant enrollment flow is described in [ma-enrollment.md](../ma-enrollment.md).

## Planning and tuning symptoms (offline tools)

The sections above are about a running stack. This part is about the plan behind it: levels, channels, limiters,
measurements, bass, zones and quiet listening. It needs a checkout and Python 3.13 or newer, but no audio hardware and no
running stack.

* **The planners are read-only.** They play nothing, apply nothing and open no audio device. A file such as `plan.json`
  exists only because the shell saves the output there.
* **They are tested with synthetic data only.** A plan is a calculation from the numbers you enter. A passed audit means
  that the plan is within the limits, not that the wiring or the sound is right.
* **They only cut or delay, never boost.** No fix below raises a gain above 0 dB.

If `garage-audio` is [not installed](cli.md#getting-the-command), run the block in
[before you start](use-cases.md#before-you-start) once. It defines the command and moves to a practice directory. Every block
below works on its own there. The numbers are examples: replace them with those of your data sheets and measurements.

| Exit status | Meaning |
|---|---|
| 0 | Done. **Not always good news:** `analyze`, `simulate` and `budget` calculate and do not judge, and warnings do not change the status |
| 1 | An `audit`, a `mic-check` or a `loudness plan` failed, or an input file cannot be read or is not JSON |
| 2 | A usage error or a refused value. The message says which one |

### DAC not detected or wrong channel count

**Symptom.** The DAC is not found, only two of its outputs play, or a plan is refused with `needs 3 channels, not 2`.

**Likely causes.**

* Linux does not see the DAC: power, cable or hub.
* The device policy asks for channels, a format and a rate that the DAC does not offer *together*.
* The layout needs more outputs than the DAC has.
* A channel list was counted from 0 in one place and from 1 in another.

**Check the device.** From the root of the checkout, on the machine with the DAC. This needs no root, plays nothing and
changes nothing; `[]` means that Linux sees no USB sound card:

```sh
python3 scripts/bootstrap-container-audio.py --inspect
```

Its output contains the serial of your DAC. Remove it before you share the output.

**Check the channel plan.** `gain-staging` never looks at the hardware: `--dac-channels` is the number *you* read above or in
the data sheet. The first command **exits with 2 on purpose**:

```sh
garage-audio gain-staging matrix --topology 2.1 --dac-channels 2
garage-audio gain-staging matrix --topology 2.1 --dac-channels 12 --index-base 1 \
  --map-json '{"left": 3, "right": 4, "sub": 5}'
garage-audio gain-staging matrix --topology 2.1 --dac-channels 12 --index-base 1 \
  --map-json '{"left": 3, "right": 4, "sub": 5}' --json > matrix.json
garage-audio gain-staging audit --plan-json matrix.json
```

```text
garage-audio gain-staging matrix: dac_channels: 2.1 needs 3 channels, not 2 [insufficient_channels]
```

```text
  left   DAC channel 2 (output 3 counted from 1), from left 0.00 dB
  right  DAC channel 3 (output 4 counted from 1), from right 0.00 dB
  sub    DAC channel 4 (output 5 counted from 1), from left -6.02 dB + right -6.02 dB
```

**If the DAC is there but too loud, too quiet or noisy,** compare its level with the amplifier input:

```sh
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.4
```

`CLIPS from -3.10 dBFS up` means that the DAC delivers more than the amplifier input takes. The output names the pad or trim
that solves it. Prefer the pad, because it lowers the hiss too.

**How to read it.** The left number counts from 0, as CamillaDSP does. The number in brackets counts from 1, as the labels on
most devices and the `outputs` of the device policy do.

**What to change.** On the Docker stack, two root-owned files matter, and only one of them describes the DAC:

| File | What it holds | If it is wrong |
|---|---|---|
| `/etc/garage-audio/docker-device.json` | The DAC: identity, `capabilities` (`channels`, `format`, `samplerate`) and `outputs`. Four outputs also need a `layout` | [Device identity failures](#device-identity-failures), [device node ownership](#device-node-ownership-after-reboot-or-replug) |
| `/etc/garage-audio/audio-boot.json` | The boot transaction: frozen files, images, install root and network. **It has no key for the DAC or its channels** | [Boot configuration errors](#boot-configuration-errors), [schema](../audio-boot.md) |

* `channels`, `format` and `samplerate` must equal one playback mode of the DAC exactly. Do not write the policy by hand:
  follow [set up your DAC](../hardware-profiles.md#set-up-your-dac).
* A DAC with too few outputs needs a smaller layout, or another DAC. A policy takes two to four outputs.
* To move a speaker to another output, follow [changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout).

**Why this is strict.** A wrong channel can send bass to a tweeter and destroy it. That is why nothing falls back to "the
nearest" device or channel. Note the order too: `matrix --topology biamp_2way` lists the **woofers** first, the `bi-amp`
layout of the device policy the **tweeters**. Never copy one list to the other. The matrix contains no high-pass; it only says
where one is required. Check every output at a low level, with the tweeters disconnected first.

More: [gain staging](../gain-staging.md), [hardware profiles](../hardware-profiles.md), [`gain-staging`](cli.md#gain-staging).

### Limiter trips, excursion warnings or no headroom

**Symptom.** Loud passages distort. `limiter simulate` warns that the limiter takes off several dB, that a driver gets more
than its rating, or that the excursion risk is `moderate` or `high`. Or playback stopped with
[`output_clipped`](#playback-fault-codes).

**Likely causes.**

* The music is simply too loud for the driver. A protection limiter is for accidents, not a volume control.
* The amplifier has more gain than the plan assumes. 6 dB more gives the driver four times the power.
* A ported box plays below its port tuning, where the air no longer holds the cone back.
* A tweeter has no high-pass, or one that is too low.

**Check.**

```sh
garage-audio limiter design --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32
garage-audio limiter design --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32 --json > plan.json
garage-audio limiter simulate --plan-json plan.json --digital-drive-dbfs 0 --frequency-hz 30 --frequency-hz 100
garage-audio limiter simulate --plan-json plan.json --digital-drive-dbfs -12 --frequency-hz 30 --frequency-hz 100
garage-audio limiter audit --plan-json plan.json
```

From the simulation at full scale. It exits with 0, although the limiter clamps hard:

```text
  Limiter          ceiling -8.99 dBFS, takes off 8.99 dB, margin -8.99 dB
  Heat             169.44 W, 84.7 % of 200 W, headroom 0.72 dB
       30 Hz       57.01 W, excursion risk moderate: below the port tuning of 55 Hz, and the high-pass takes off only 11.4 dB
```

At -12 dBFS the limiter takes nothing off and the driver stays cool, but the excursion risk at 30 Hz remains:

```text
  Limiter          ceiling -8.99 dBFS, takes off 0.00 dB, margin 3.01 dB
  Heat             50.00 W, 25.0 % of 200 W, headroom 6.02 dB
       30 Hz       3.60 W, excursion risk moderate: below the port tuning of 55 Hz, and the high-pass takes off only 11.4 dB
```

The audit says `Safety audit: passed`.

**How to read it.**

| Output | Meaning |
|---|---|
| `takes off 8.99 dB` | The limiter works. The CamillaDSP limiter clamps, so you hear distortion. `takes off 0.00 dB` is what you want |
| `margin` | How far the drive is below the ceiling. Negative means above it |
| `Heat` | Clamped peaks heat more than a sine. The ceiling leaves room for that, so this driver stays within its rating even here. Above 100 % the ceiling is too high for the driver, as in a plan from an older version: `audit` fails it, so design it again |
| `excursion risk moderate` | Below the port tuning, and the high-pass takes off less than 12 dB there. `high` means that there is no sufficient high-pass |
| `set by the thermal limit` | What decided the ceiling. `peak` and `amplifier` are the other two |
| `gain 32.0 dB (assumed)` | You did not state the gain. **With a higher real gain, this ceiling does not protect the driver** |

**What to change,** in this order:

1. **Turn down** until the limiter takes off nothing at your usual level.
2. **State the real amplifier gain** with `--amp-gain-db`, and design again.
3. **Use less amplifier gain or an analog pad.** Both let the limiter work closer to full scale, and lower the hiss.
4. **Raise the subsonic high-pass** if the port is the problem. For this preset, 45 Hz instead of 41.3 Hz makes 30 Hz `low`;
   40 Hz is still `moderate`:

   ```sh
   garage-audio limiter simulate --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32 \
     --subsonic-hpf-hz 45 --digital-drive-dbfs -12 --frequency-hz 30 --frequency-hz 40
   ```

5. **Raise `--safety-margin-db`** only if you want more distance to the rating. Below the thermal limit the plan always keeps
   at least 3.01 dB, also with a smaller value, so by calculation the driver stays within its rating at any drive. Above 3 dB
   there is a warning that this is outside the usual 1.5 to 3 dB.

**Do not raise the ceiling to stop the distortion.** Above what the driver takes, it no longer protects
it, and `audit` fails the plan. A
tweeter without a high-pass of at least 800 Hz is refused; most need a higher one, which the data sheet states.

**A plan changes nothing on the stack.** The worker takes its limiter and protective high-passes from the root-owned
[tuning policy](../operations/install.md#10b-tuning-policy):

* `protection.limiter_db` is one value for all outputs, from -12 to -0.1 dBFS (default -1). The lowest ceiling of all your
  drivers counts.
* `protection.sub_highpass_hz` is 20 Hz by default. **That is too low for many ported subs:** the `ported_sub_15` preset,
  tuned to 35 Hz, needs 26.3 Hz.
* The protective high-passes of the stack have 12 dB per octave. The planner calculates with 24, so they protect less than the
  simulation shows.

**Limits of the tool.** Excursion is not calculated. A `low` for a sealed box does not mean that the cone cannot reach its
limit. See the [limitations](../limiter-advisor.md#limitations).

More: [limiter advisor](../limiter-advisor.md), and [protecting old or home-built speakers](use-cases.md#7-protect-vintage-or-diy-speakers)
step by step.

### Measurement sweep rejected

**Symptom.** `mic-check` ends with `FAIL` and exit status 1, or a session says `Ready for PEQ: NO`.

**Likely causes.**

* **Low signal-to-noise ratio:** a fan, a compressor, an open door, or a preamp gain that is too low.
* **Clipping:** a preamp gain that is too high.
* **Poor repeatability:** the microphone, a door or a level changed between the sweeps, or sweeps of different seats were
  mixed.
* **The wrong calibration file:** 0° instead of 90°, or one that is not complete.

**Check.** Enter the levels of your own sweep. The three commands show a noisy sweep, a clipped one and a session with an
outlier. **Each exits with 1 on purpose:**

```sh
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -40 --noise-floor-dbfs -52
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -0.3 --noise-floor-dbfs -58
garage-audio mic-check session --session-json '[
  {"label": "take-1", "playback_level_dbfs": -18, "peak_input_dbfs": -14.0, "noise_floor_dbfs": -58,
   "bands": {"bass": {"level_db": 74.0}}},
  {"label": "take-2", "playback_level_dbfs": -18, "peak_input_dbfs": -14.1, "noise_floor_dbfs": -58,
   "bands": {"bass": {"level_db": 74.2}}},
  {"label": "take-3", "playback_level_dbfs": -18, "peak_input_dbfs": -13.9, "noise_floor_dbfs": -58,
   "bands": {"bass": {"level_db": 77.9}}}
]'
```

If you have a calibration file, check it with
`garage-audio mic-check calibration --file <calibration-file> --expected-orientation 90deg`.

**How to read it, and what to change.**

| Output | Fails at | What to change |
|---|---|---|
| `[fail] Signal-to-noise ratio is 12 dB (broadband)` | Below 15 dB; below 25 dB is a warning | Make the room quieter, close the garage door, move the microphone closer |
| `[warn] Input peak is -40 dBFS: too quiet` | Below -45 dBFS; below -35 dBFS is a warning | Raise the **microphone preamp gain**, or move the microphone closer |
| `[fail] Input peak is -0.3 dBFS: clipped or about to clip` | -0.5 dBFS or above; -3 dBFS or above is a warning | Lower the microphone preamp gain |
| `Violation: Sweep 3 (take-3): +3.7 dB from the median of the session (bass)` | More than 3 dB; more than 1.5 dB is a warning | Repeat that sweep without moving anything. Take three or more: with two, nobody can say which one is wrong |
| `[fail] Orientation is 0deg, expected 90deg` | Any other orientation | Use the 90° file if the microphone points at the ceiling, the 0° file if it points at the speaker |
| `[fail] Playback level is -10.0 dBFS, the ceiling is -12 dBFS` | Above -12 dBFS | Lower the sweep |
| `[skipped]` | Never | The value was not given. That is not a pass |

More preamp gain also raises the noise of the room. If the ratio stays low, only less noise or a shorter distance helps.

**Do not play the sweep louder to get past a failure.** A sweep above -12 dBFS always fails, and no option raises that
ceiling: a long tone at a high level heats a tweeter quickly. The check judges the number you enter. It cannot stop a sweep
that another program plays too loud.

**Do not build an EQ on a rejected sweep.** A correction for noise or for a moved microphone corrects something that is not in
the room. Even `Ready for PEQ: yes` only says that nothing failed, so read the warnings.

If a measurement tool of the running stack refuses, see
[tuning refusals](#tuning-approval-trial-and-measurement-refusals) instead.

More: [measurement QA](../measurement-qa.md), and [checking a budget microphone](use-cases.md#8-check-a-budget-usb-microphone-before-auto-peq)
step by step.

### Boomy bass or deep nulls with several subs

**Symptom.** One seat booms and the next has no bass. Or the bass got weaker when you added a second sub.

**Likely causes.**

* One sub has the wrong polarity, or a delay that does not suit the other one, so that they cancel.
* Room modes. One sub or several, every seat gets them differently.
* The channels in the plan are not the outputs you wired.

**Check.** The first command shows the subs as they are, the second with one sub inverted, the others an alignment:

```sh
garage-audio multisub simulate --preset garage_dual_corners
echo '[{"polarity": "normal"}, {"polarity": "inverted"}]' > flipped.json
garage-audio multisub simulate --preset garage_dual_corners --plan flipped.json
garage-audio multisub optimize --preset garage_dual_corners --ported-tuning-hz 30
garage-audio multisub optimize --preset garage_dual_corners --ported-tuning-hz 30 --json > plan.json
garage-audio multisub audit --file plan.json --ported-tuning-hz 30
```

With one sub inverted, the seat in the middle gets nothing at all:

```text
  seat_2: -200.0 dB at 20 Hz to -200.0 dB at 20 Hz
```

This seat is equally far from two identical, calculated subs, so they cancel completely. In a real room the null is not that
deep, but the pattern is the same: **weak bass midway between two subs points to swapped polarity.**

From the output of `optimize`:

```text
  sub_1: delay 0.00 ms, normal polarity, trim -5.00 dB, subsonic high-pass 21 Hz
  sub_2: delay 12.95 ms, inverted polarity, trim 0.00 dB, subsonic high-pass 21 Hz
Between seats: 3.96 dB -> 3.02 dB
Highest to lowest: 28.27 dB -> 30.06 dB
```

**How to read it.** `Between seats` is the main goal: lower means that the seats are more alike. Another value can get worse,
as here; a note then says so. An inverted sub in a plan is not an error. It can be right together with a delay, but not
without it.

**What to change.**

1. **Check polarity and wiring first.** Play one sub at a time, at a low level, and note which output drives it. Then play both,
   and compare the bass midway between them with one sub normal and inverted.
2. **Measure every sub alone at every seat**, with phase and one timing reference. The presets are calculated, empty rooms:
   [do not copy their values](../multisub-optimizer.md#from-a-plan-to-your-system). Then use `--file` instead of `--preset`.
3. **Set delay, polarity and trim per sub.** EQ changes all seats alike, so it cannot remove a difference between them.
4. **For a boom that all seats share,** allow a few cuts with `--max-peq 2`. The bass gets quieter; lower the main speakers to
   match.
5. **For a null that all subs share,** move a sub or the seat. [Room modes](../room-acoustics.md) shows where the modes are.

**Do not boost a null.** Where sound cancels, more power cancels as well. The boost only takes headroom, moves the cone further
and makes other seats louder. No trim or EQ gain in a plan is above 0 dB.

**State the port tuning of every ported sub** with `--ported-tuning-hz`, also for `audit`. Without it there is no subsonic
high-pass, and the audit only warns. Below its tuning, a ported sub can be damaged.

More: [multi-subwoofer optimizer](../multisub-optimizer.md), [`multisub`](cli.md#multisub), and the
[recipe](use-cases.md#2-even-out-the-bass-with-several-subs) with a file of measurements.

### Echo or drift between garage and patio

**Symptom.** You hear an echo between two zones. Or they start in step and move apart.

**Likely causes.**

* The zones have different latencies: another transport, a longer buffer, or a long FIR filter in one of them.
* **Clock drift.** The players have separate clocks and no common sync.
* You stand at the door. Sound from the far zone travels further, even if both are in perfect sync.
* A delay was set twice, in CamillaDSP and in Snapcast.

**Check.** The command is `garage-audio sync`. First the estimate from the settings, then two sets of measured offsets, in
milliseconds **later** than the garage (earlier is negative):

```sh
garage-audio sync plan --mode open_doorway --zones-json '{
  "zones": [
    {"zone_id": "garage", "preset": "snapcast_local", "acoustic_distance_m": 3},
    {"zone_id": "patio", "preset": "bluetooth_sbc", "acoustic_distance_m": 4}
  ],
  "adjacent_pairs": [{"zone_a": "garage", "zone_b": "patio", "doorway_distance_m": 12}]
}'
garage-audio sync calibrate --measurements-json '{
  "reference_zone": "garage",
  "measurements": {"patio": [-30.2, -29.8, -30.0]}
}'
garage-audio sync calibrate --measurements-json '{
  "reference_zone": "garage",
  "measurements": {"patio": [2, 14, 25, 9, 31]}
}'
```

All three exit with 0. From the plan, the good set and the bad set:

```text
  patio   latency   223.00 ms, delay 217.08 ms (10420 samples at 48000 Hz)
Doorway garage - patio: 12 m, sound arrives 34.99 ms apart
```

```text
  patio   offset -30.00 ms (MAD 0.20 ms, 3 of 3 trials, high confidence), delay 30.00 ms (1440 samples at 48000 Hz)
```

```text
Warning: patio: the trials vary by 11.0 ms (MAD), more than 3 ms: clock drift or jitter. A fixed delay will not hold; fix that first.
```

**How to read it.** `MAD` is how much the trials differ. Up to 1 ms with at least 3 trials can give `high confidence`; above
3 ms the delay is not usable, although the safety audit passes. At a doorway, 1 to 30 ms apart colours the sound, and more than
30 ms is a separate echo.

**What to change.**

| Finding | Do this |
|---|---|
| The same offset in every trial | Set the calculated delay. It comes on top of the delays that were active during the measurement |
| Offsets that grow or jump | **A fixed delay does not correct clocks that drift apart.** Use a transport that keeps the players in sync, and a wired network if you can. Then measure again |
| Bluetooth in one zone | Calibrate after every new connection: its latency changes |
| An echo only at the door | No delay fixes this for both sides. Lower one zone, turn its speakers away, or close the door |
| Twice the expected delay | Use the CamillaDSP delay **or** the Snapcast latency for a zone, never both |

**Safety.** A plan only delays, from 0 to 1000 ms, and sets no gain. The slowest zone gets 0 ms and the others wait for it. Do
not try to cover an echo by turning one zone up. You set the delays yourself: `audio_speaker_align_set` stops at 20 ms, which is
often too little.

More: [zone sync planner](../zone-sync.md), [`sync`](cli.md#sync), and the
[garage and patio blueprint](hardware-setups.md#blueprint-4-garage-and-patio-in-step).

### Loudness, quiet hours or the play cap surprise you

**Symptom.** The loudness contour makes the music quieter, or changes nothing. The volume did not go down at 22:00, or stays
down in the morning. The music stops after 4 hours.

**Check the contour and the headroom.** The last command **exits with 1 on purpose:**

```sh
garage-audio loudness contour --listening-spl 55
garage-audio loudness contour --listening-spl 80
garage-audio loudness budget --sensitivity 88 --amp-watts 50 --distance-m 3 --target-spl 55 --crest-db 14
garage-audio loudness plan --preset late_night --amp-watts 50 --thermal-watts 40
garage-audio loudness plan --preset late_night --target-spl 95 --amp-watts 50 --thermal-watts 40
```

| You see | Why | What to do |
|---|---|---|
| The music gets quieter, not fuller | Intended. The contour keeps the lowest bass and cuts the rest: 9.8 dB at 1 kHz for 55 dB | Leave the volume down. Turning it up by 9.8 dB sends that much more bass to the amplifier and the woofers |
| `Flat: 0 dB at every frequency` | The listening level is not below the reference level (default 80 dB) | Nothing to compensate. Check `--listening-spl` with a sound level meter |
| `The full compensation is deeper than max_cut_db` | The cut stops at `--max-cut-db`, by default -12 dB | Lower `--strength` for a more even result |
| `Clipping risk: YES`, or `Safety audit: FAILED` | The peaks of the target need more than the amplifier has | Lower the target or sit closer. Do not add gain |
| The filters are not active | A plan is a preview. The stored configuration of the stack cannot hold these filters | [What you can do with them](use-cases.md#3-listen-late-at-night-without-losing-the-bass) |
| The `late_night` *scene* has less bass | It is not the `late_night` preset of the planner. The scene cuts the bass by 4 dB, for the neighbors | Use only a volume ceiling |

**Check a quiet-hours rule.** There is no command for this. The block asks what one rule wants at one moment, read in two time
zones. It stores nothing:

```sh
python3 -B - <<'EOF'
from datetime import datetime, timedelta, timezone
from garage_audio.playback_schedules import create_rule, evaluate

night = create_rule('night', 'Night', 'all', '22:00', '07:00', max_volume_pct=30)
moment = datetime(2026, 1, 6, 8, 0, tzinfo=timezone.utc)
for name, zone in (('local, UTC-5', timezone(timedelta(hours=-5))), ('container, UTC', timezone.utc)):
    local = moment.astimezone(zone)
    result = evaluate({'rules': [night], 'sleep_timer': None}, local)
    print(name, local.strftime('%H:%M'), 'ceiling', result['volume_ceiling_pct'])
EOF
```

```text
local, UTC-5 03:00 ceiling 30
container, UTC 08:00 ceiling None
```

It is the middle of the night, but a container that runs in UTC reads 08:00 and finds the window over. On the running system,
call `schedule_evaluate` without `apply`: it is a dry run, and `evaluated_at`, `timezone` and `active_rules` tell you the same.

| You see | Why | What to do |
|---|---|---|
| Nothing happens at 22:00 | **A rule does nothing by itself.** It acts only when `schedule_evaluate` is called with `apply: true` | Let an agent or a job scheduler call it regularly, for example every minute |
| It acts at the wrong hour | The rules are read in another time zone | Give `timezone` in the call |
| A Friday rule does not apply on Friday at 01:00 | A window belongs to the day on which it starts | Add `thu` to `days` |
| The volume stays low in the morning | Nothing is restored when a window ends | Raise the volume, and undo a scene with `scene_revert` |
| The sleep timer never fired | `sleep_timer_set` acts only through `schedule_evaluate`. `playback_sleep_timer_set` works by itself, but a dashboard restart drops it | Choose the one that suits you |
| The music stops after 4 hours, reason `playback_cap_reached` | The fixed play cap. It counts from the first Play after the last stop, and pauses count too | Nothing is broken. Press Play |

**Safety.** A volume ceiling only lowers, and no rule starts playback. The worker enforces the 4-hour cap by itself. No timer,
scene, rule or tuning step extends it. A passed audit protects the equipment, not your hearing: from 85 dB on, limit the time.

More: [loudness planner](../loudness-planner.md), [quiet hours and the stored sleep timer](../playback-schedules.md),
[other rooms and the sleep timer](../agent-tools.md#other-rooms-and-the-sleep-timer), [`loudness`](cli.md#loudness).

## What to put in a bug report

Use the bug report template. Start with a support bundle, on the audio host:

```sh
garage-audio support-bundle          # setup checks, status and the last recorded state
garage-audio support-bundle --logs   # also the last 300 journal lines of the audio service
```

It writes one private JSON file with addresses, serials, tokens and your user name masked, and sends
nothing. **Read the file before you attach it**: it does not recognise every name
([what it masks](cli.md#support-bundle)). It holds the version, the kernel, the `doctor` and `status`
results and the recovery state, but nothing from Docker, no systemd unit settings and no receipts.
Include:

1. **Version.** `git rev-parse --short HEAD`, or the release tag. `garage-audio version` alone does
   not tell two commits of the same version apart.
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
