---
name: garage-audio
description: Inspect, diagnose and work with a Garage Audio installation (Spotify Connect receiver, Music Assistant, CamillaDSP, rooms, listening profiles, measurements, DSP proposals, room correction with human approval) through its MCP servers. Use when asked why the speakers are silent or missing from Spotify, about audio status, rooms, profiles, measurements, calibration or tuning.
---

# Garage Audio (MCP)

The MCP server is SDK stdio over SSH: `sh <repo>/scripts/dashboard-mcp` runs
`ssh -T $GARAGE_HOST docker exec -i garage-audio-dashboard python -m garage_audio.mcp_server`.
Set `GARAGE_HOST=user@audio-host` for your server. The full contract is `docs/agents.md`.
Never put the dashboard token in client config, prompts or evidence.

## Start every session the same way

1. Call `garage_status`, then `garage_capabilities`. Capabilities lists every operation with its
   exact `input_schema`; use only advertised operations and those schemas. Rediscover after any
   reconnect or update.
2. Prefer the dedicated tools (`room_*`, `listening_profile_*`, `calibration_*`, `measurement_*`).
   Use `garage_operation` only for operations without a dedicated tool.
3. Responses are `{"ok", "result", "error"}`; `ok: false` is a failure even though the MCP call
   succeeded. Act on `error.requirements`. On `version_conflict`, reread and replan; never
   overwrite newer state.

## Hard boundaries (do not work around)

- **Never start sound.** `playback_play` / `playback_play_url` require independent human
  attended authority; a refusal is expected, not a bug. Never self-attest consent, invent
  approval strings or replay old grants.
- On `human_approval_required`, stop and tell the user which physical or human action is needed.
- `dsp.mute` and `audio.readback.state` describe software state only. Never claim the room is
  silent or audible from them; `physical_verified: false` means exactly that.
- Proposals (`profile_edit`, `calibration_propose`, correction prepare) are not apply authority.
  Keep measured and synthetic data labelled; a predicted curve is not an improvement until
  re-measured.
- **You cannot approve a hardware change or a measurement, and must not try.** Approval is a
  short-lived record that a human writes as root in a host shell
  (`sudo scripts/approve-audio-change ...`). Never run that command, never ask for sudo, never
  write to the approvals directory or the tuning policy. See "Tuning the speakers" below.
- There is no shell tool through MCP by design. Do not ask for one.

## Tuning the speakers (measure, correct, verify)

Tuning uses the separate **ops MCP server** (`python -m garage_audio.ops_mcp`, tools `measure_*`,
`room_*`, `tuning_status`; `docs/ops-mcp.md`). On the Docker stack it runs in worker mode: the
device worker is the only thing that plays a measurement signal or changes the DSP graph, and it
decides from two root-owned inputs that no tool argument can change:

- the tuning policy `/etc/garage-audio/tuning/tuning.json` (switches `hardware_apply` and
  `measurement`, the trial window, the measurement level cap, the protection settings);
- approval records written by a human with `sudo scripts/approve-audio-change`.

Order of work:

1. `tuning_status` first. It reports the mode, whether the policy allows apply and measurement,
   the active protection, a pending trial and what waits for a human. If a switch is off, say so
   and stop: only the owner can change the policy.
2. Microphone: `measure_status` shows `measurement.mic`. A `usb_calibrated` mic (UMIK style) needs
   the per-serial calibration file for the orientation in use; import **both** the 0-degree and
   the 90-degree file (`measure_import_calibration` or `measure_calibration_fetch`). Without it
   `measure_level_check` / `measure_sweep` refuse with `calibration_required`. SPL numbers are
   estimates (`spl_basis: nominal_unverified`), never a calibrated sound level.
3. Audible steps (`measure_level_check`, `measure_sweep`) return `approval_required` until the
   human ran `sudo scripts/approve-audio-change measure` on the host. Show the exact command the
   tool returned, say what will be heard, and wait. Music must be stopped first (Stop on the
   dashboard); a human pressing Play always ends a measurement.
4. Fit only on sweeps taken with `bypass_correction=true` (the default). `room_propose_peq` is
   cut-only on the worker path: at most 6 filters per channel, gain -12 to 0 dB, no boost.
5. `room_apply_correction` returns `awaiting_human_approval` with a 64-hex worker proposal id, the
   diff and the approve command. The human compares that id with the one on the dashboard
   **Tuning** panel (not with what you say), runs the command from the root-owned release copy,
   and you call the tool again.
6. After the apply the change is a **trial**: playback was stopped, the user presses Play again,
   you verify with `measure_sweep bypass_correction=false`. Then `room_confirm_correction` with
   the user's agreement, or `room_revert_correction`. Without a confirm the worker reverts by
   itself when the window ends (and stops playback again). Confirm is not an approval; it only
   keeps a change a human already approved.

The protection limiter is always the last stage on every routed output and is a clipper, not a
look-ahead limiter. The 4-hour play cap is unchanged by any of this. On a legacy native install
(no `worker.url`) the `dsp_*` websocket tools apply instead, each write needs a human `dsp`
record and must be kept with `dsp_confirm_change`.

## "The speakers are missing from Spotify" runbook

MCP is served from the dashboard container, so if MCP cannot connect the stack is probably down.
Check the host lifecycle owner over SSH, read-only first:

```sh
ssh $GARAGE_HOST 'systemctl status garage-audio-network --no-pager; docker ps --filter label=garage.audio.generation'
ssh $GARAGE_HOST 'sudo -n sh -c "g=\$(ls -td /var/lib/garage-audio-network/generation-* | head -1); echo \$g; cat \$g/pairing-listeners.json \$g/driver-failure.json 2>/dev/null"'
dns-sd -B _spotify-connect._tcp local.   # macOS; avahi-browse -r _spotify-connect._tcp on Linux
```

- The owner is `garage-audio-network.service`. Its generation containers have `restart: no` by
  design: **never** add restart policies, `docker start` them, or `docker rm -f` carriers.
  Recover only with `systemctl start` / `restart` of the owner
  (see `docs/audio-recovery.md`). `/var/lib/garage-audio-network/recovery-state.json` holds the
  last owner result; `python3 -B -m garage_audio.audio_recovery status` summarizes it read-only
  (state, last guard failure such as `guard_heartbeat_stall`, heartbeat age, restart guidance).
- Starting or restarting the owner is hardware mode, and the provider may resume audibly. Tell
  the user before doing it, unless they have already accepted that risk for routine recovery.
- `driver-failure.json` with `"recovery": "terminal"` and a permission or ownership error: do not
  loop restarts; diagnose and report.
- `PermissionError` right after a reboot or USB replug: check `ls -ln /dev/snd/` on the host. The
  UMC playback/control nodes must be `1002:1003` mode 0600 via the udev rule, which needs the
  `garage-dac` account from `/etc/sysusers.d/garage-audio.conf` (installed by
  `scripts/bootstrap-container-audio.py`). Never chown the nodes by hand as a fix.
- Library upgrades must not restart the owner: install
  `config/system/needrestart-garage-audio.conf` as `/etc/needrestart/conf.d/90-garage-audio.conf`.
