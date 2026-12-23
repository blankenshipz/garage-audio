---
name: garage-audio
description: Control, inspect and diagnose a Garage Audio installation (playback, volume, EQ, crossover, speaker layout setup and identification, rooms, listening profiles, measurement, room correction, recovery) through its MCP server. Use when asked to play, stop or adjust the sound, why the speakers are silent or missing from Spotify, about audio status, rooms, profiles, measurements, calibration or tuning.
---

# Garage Audio (MCP)

There is one MCP server for the whole system. Over stdio: `sh <repo>/scripts/dashboard-mcp` runs
`ssh -T $GARAGE_HOST docker exec -i garage-audio-dashboard python -m garage_audio.mcp_server`.
Set `GARAGE_HOST=user@audio-host` for your server. Over HTTP it is `http://127.0.0.1:8770/mcp` with a
bearer token. Setup and every tool: `docs/guides/mcp.md`.
Never put the dashboard token in client config, prompts or evidence.

## Start every session the same way

1. Call `system_status` (or `health_check` when something is wrong). Use only listed tools with
   their exact `inputSchema`. List again after a reconnect or update.
2. Prefer the primary tools. Tools whose description starts with "Legacy" are for older clients;
   use the tool they name.
3. Responses are `{"ok", "result", "error"}`; `ok: false` is a failure even though the MCP call
   succeeded. Act on `error.requirements`. On `version_conflict`, reread and replan; never
   overwrite newer state.

## You can just make changes

Do what the user asked: play, stop, volume, EQ, crossover, presets, measurement, correction,
recovery. Changes apply directly, with no approval or confirmation step. Then report the readback.

- A DSP change stops playback and takes effect at the next Play. Tell the user. `dsp_revert`
  undoes it.
- Before a series of DSP changes, save the present one with `dsp_snapshot_save`; `dsp_snapshot_restore`
  returns to it, while `dsp_revert` goes back one step. `audio_speaker_align_set` moves single speakers.
- EQ (`dsp_eq_set`, `dsp_filters_apply`) is cut-only: gain -12 to 0 dB. A filter is `Peaking` unless `type` says
  `Lowshelf` or `Highshelf`. For less treble use a `Highshelf` (1000 to 16000 Hz, Q 0.4 to 0.7071); peaking filters end
  at 1000 Hz. At most one of each shelf per speaker; a sub takes only a `Lowshelf`.
- Other rooms: `playback_players_list`, then `playback_group_set` (an empty list ungroups). The garage leads.
- "Stop in 30 minutes" is `playback_sleep_timer_set`. "What was changed?" is `activity_list`.
- Measurement signals are audible. Say so before you start one.
- `agent_ask` hands a request in plain words to the on-platform agent, which has the same tools.
  It needs an AI provider (`docs/agent-sdk.md`); on `agent_not_configured` use the tools yourself.
- New speaker layout (2.2, bi-amp): `audio_layout_apply`, then `speaker_identify` for each driver, then the user
  presses Play. Layout and outputs come from the owner's device policy; no tool chooses them.
- Bi-amp needs `tweeter_highpass_hz`. Ask the user for it, from the tweeter's data sheet; never guess it.
  `audio_biamp_crossover_set` changes it later.
- `speaker_identify` is audible: say so first, then ask which speaker was heard. If it was the wrong one, no Play:
  the user switches the amplifier off and corrects the cables. If a woofer is hard to hear, the user raises the
  amplifier slightly; the worker picks the tone (800 Hz or higher on bi-amp), so do not work around it.
- `playback_stop` always works, also without Music Assistant.

## Hard boundaries (do not work around)

- Speaker-safety limits are fixed: cut-only EQ, the limiter always on, measurement at -12 dBFS or
  lower (speaker identification -20), the tweeter high-pass floor, playback stops after 4 hours. A value
  outside them is refused. Do not look for another way to reach it.
- If the owner's tuning policy switches changes or measurements off, say so and stop. Only the
  owner can change that file.
- Software state is not evidence about the room. Never claim that it is silent or audible;
  `physical_verified: false` means exactly that.
- Keep measured and synthetic data labelled; a predicted curve is not an improvement until
  re-measured.
- There is no shell tool through MCP by design. Do not ask for one.

## Tuning the speakers (measure, correct, verify)

Guided measurement with a microphone on the audio host uses the **ops MCP server**
(`python -m garage_audio.ops_mcp`, tools `measure_*`, `room_*`, `tuning_status`;
`docs/ops-mcp.md`). On the Docker stack it runs in worker mode: the device worker plays the
signal and changes the DSP graph.

Order of work:

1. `tuning_status` first. It reports the mode, whether changes and measurements are allowed, the
   active protection and any pending trial.
2. Microphone: `measure_status` shows `measurement.mic`. A `usb_calibrated` mic (UMIK style) needs
   the per-serial calibration file for the orientation in use; import **both** the 0-degree and
   the 90-degree file (`measure_import_calibration` or `measure_calibration_fetch`). Without it
   `measure_level_check` / `measure_sweep` refuse with `calibration_required`. SPL numbers are
   estimates (`spl_basis: nominal_unverified`), never a calibrated sound level.
3. Before `measure_level_check` and `measure_sweep`, tell the user what they will hear. Music must
   be stopped first; a human pressing Play always ends a measurement.
4. Fit only on sweeps taken with `bypass_correction=true` (the default). `room_propose_peq` is
   cut-only on the worker path: at most 6 filters per channel, gain -12 to 0 dB, no boost.
5. `room_apply_correction` applies the proposal and it stays. Playback was stopped, so the user
   presses Play again. Verify with `measure_sweep bypass_correction=false`. If it is worse, call
   `room_revert_correction`.
6. If a tool answers `approval_required` or `awaiting_human_approval`, the operator turned
   `require_approval` on. Show the user the exact command and wait. Never run
   `scripts/approve-audio-change` yourself, and never write to the approvals directory or the
   tuning policy.

The protection limiter is always the last stage on every routed output and is a clipper, not a
look-ahead limiter. The 4-hour play cap is unchanged by any of this. On a legacy native install
(no `worker.url`) the `dsp_*` websocket tools apply instead; `dsp_restore_backup` undoes a write.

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
- `waiting_for_dhcp`: the DHCP lease was lost or cannot be obtained. The owner retries after 5,
  30, 60, 120, then every 300 s, with no count limit, and recovers by itself. **Do not restart
  it**: `recovery_run` is refused, and a restart would fall back to the three bounded retries.
  Have the user check the router and the network link.
- `waiting_for_device`: the audio interface is unplugged or off. Same delays, also without a
  limit. Ask the user to switch it on; a restart only saves the wait after that.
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
