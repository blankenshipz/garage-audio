# First-hour commissioning guide

One hour, in order, for a Linux host, a USB DAC and speakers (and maybe a sub) in a garage: check the wiring, identify every
output quietly, measure the room once, start with cuts only, and save a way back.

> **Only stereo playback has been reported to work on real hardware, on one system.** The
> [install procedure](operations/install.md) has never been completed on a fresh host, and measuring and identification
> tones are tested in software only. The times below are targets, not promises. **If a step fails, stop there.** Stopping
> is a normal result: [open an issue](https://github.com/blankenshipz/garage-audio/issues) with what happened.

This guide is for the Docker stack with its device worker. **With a CamillaDSP setup of your own, the worker's limits,
the 4-hour cap and the identification tool do not protect you.** The longer version of each step is in the
[first-time setup checklist](guides/first-time-setup-checklist.md).

## Before the clock starts

None of this makes sound, and it takes more than an hour the first time.

* [ ] The host is installed up to, **but not including**, the [first start](operations/install.md#9-first-start):
      images built, `audio-boot.json` installed, the device policy written by the bootstrap script, units installed.
* [ ] You read [hardware wiring and pre-power-on safety](guides/hardware-wiring-and-safety.md), and you have the data
      sheets of your drivers and amplifiers. For a ported box you know its tuning frequency (`Fb`).
* [ ] You have a calibrated measurement microphone with its calibration file, a stand, and hearing protection.
* [ ] For measuring through an agent: the [Ops MCP server](ops-mcp.md) with its measurement extra is set up
      ([guided measurement](ops-mcp-measurement.md)).
* [ ] In the root of your checkout, the dry run of the [first-hour kit](../examples/first-hour-kit/README.md) passes for
      a plan with your own numbers. It plays nothing:

```sh
python3 examples/first-hour-kit/run_commissioning_dry_run.py --list-presets
python3 examples/first-hour-kit/run_commissioning_dry_run.py --plan my-plan.json
```

A pass means the numbers in your plan are inside the bounds. It does not check your host, wiring or speakers.

## Limits that hold all hour

| What | Bound |
|---|---|
| Identification tones | -20 dBFS at most (the default is -30) |
| Measurement sweeps | -12 dBFS at most (the default ceiling is -18) |
| Limiter | On every output, last, from -12.0 to -0.1 dBFS |
| EQ and shelves | Cut only: -12 to 0 dB. At most 6 filters per speaker. Shelf Q 0.7071 or less |
| Delays | 0.0 to 20.0 ms, never negative |
| Bi-amp tweeter high-pass | 800 Hz or more, and never below what the maker allows |
| Ported box, subsonic high-pass | At least the larger of 18 Hz and 0.75 × Fb |
| Playback | Stops after 240 minutes (4 hours) |

The worker does **not** know your port: its default protective high-pass for a sub is 20 Hz, and the linter's subsonic
check is looser than the table. You set the ported bound yourself, in minute 0-10.

**A ported driver gets less protection below tuning than the dry-run kit's configuration suggests.** The kit builds a
24 dB per octave (Linkwitz-Riley) high-pass. The worker's protective sub and mains high-pass is a single second-order
filter, 12 dB per octave: one octave below the corner it cuts about 12 dB, not about 24 dB. A kit pass does not show
that the woofer's travel is safe there. Keep the level low.

## Minutes 0-10: wiring, pins and safety contract

**Everything is off and unplugged while you touch a cable.** Amplifiers store energy, so wait a few minutes first.

* [ ] Every cable goes plus to plus and minus to minus, and is labelled at both ends with output, amplifier channel and
      driver.
* [ ] **Bi-amp:** the metal links between the tweeter and woofer terminals are removed, each tweeter has a series
      capacitor, and **the tweeters stay disconnected** until minute 10-20 says otherwise.
* [ ] The two pin files have the right owner and mode. Expect `600 root:root` for `audio-boot.json` (mode 0600) and
      `444 root:root` for `docker-device.json` (mode 0444):

```sh
stat -c '%a %U:%G %n' /etc/garage-audio/audio-boot.json /etc/garage-audio/docker-device.json
sudo python3 scripts/check-host-config --installed
```

* [ ] **The output map is right.** Read the outputs in `docker-device.json` against your cable labels: left, right, then
      sub; for bi-amp, tweeter left, tweeter right, woofer left, woofer right
      ([order of the outputs](hardware-profiles.md#3-write-the-policy)). The file holds your DAC's serial number: do not
      paste it anywhere.
* [ ] **The service does not restart by itself after a failure.** The base unit has `Restart=no`. The recovery drop-in
      keeps that and adds one exception, exit status 75, with bounded retries. Expect `Restart=no`:

```sh
systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus
```

* [ ] After a safety stop, you find the cause before you start the service again.
* [ ] **Ported box or bi-amp: set the protection before any sound**, in the root-owned
      [tuning policy](operations/install.md#10b-tuning-policy). `protection.sub_highpass_hz` (10 to 40) for a ported sub,
      `protection.mains_highpass_hz` (20 to 120) for ported mains, each at least max(18, 0.75 × Fb) Hz;
      `protection.tweeter_highpass_hz` at your tweeter maker's minimum. If the bound you need is outside the range, stop.
* [ ] **If that file exists, it must allow the next steps:** the shipped example has `"measurement": false`, which
      refuses identification tones and sweeps, and `"hardware_apply": false`, which refuses every DSP change. Set them to
      `true` for this session, then check the file:

```sh
sudo python3 scripts/check-host-config --tuning /etc/garage-audio/tuning/tuning.json
```

## Minutes 10-20: identify every output, before any music

> **Starting the service can make sound:** a Spotify session from earlier can
> [resume by itself](operations/install.md#9-first-start). Turn every amplifier off or to minimum first. Somebody can
> reach its power switch at any time. DAC first, then host, then service, **amplifiers last**.

* [ ] Start the service, and do not `systemctl enable` it yet:

```sh
sudo systemctl start garage-audio-network.service
systemctl status garage-audio-network.service --no-pager
```

* [ ] Connect one agent now, because the tones are agent tools. Either of these:

| | Garage Audio MCP | Ops MCP |
|---|---|---|
| Connect | `mcp-config` prints the client entry (below) | [Client entry](guides/first-time-setup-checklist.md#ops-mcp) |
| Tone tool | `speaker_identify` | `dsp_identify_speaker` |
| Needs | The running dashboard | `worker.url`, `allow_write` and `allow_measure` |

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }
garage-audio mcp-config --client claude-code --ssh-host '<user>@<audio-host>' --container garage-audio-next-dashboard
```

  The command prints an entry and changes no file. `<user>@<audio-host>` is a placeholder for your own.

* [ ] **Bi-amp only, first:** this step needs the **Garage Audio MCP** server, even if you use Ops MCP for the tones,
      because Ops MCP has no `audio_layout_apply`. Connect it, ask the agent for `audio_layout_apply` with your
      `tweeter_highpass_hz`, then read it back with `dsp_status`. Continue only if it shows your four outputs and that
      high-pass.
* [ ] Switch the amplifiers on at minimum. Stop if something hums loudly, smells or gets hot.
* [ ] No music is playing. Ask for one output at a time, at -30 dBFS, and **say which driver you heard**: the software
      cannot hear it. A tone is never above -20 dBFS. If it is too quiet, raise the amplifier a little, not the tone.

| Layout | Ask for, one at a time |
|---|---|
| Stereo | `main_left`, `main_right` |
| 2.1 | `main_left`, `main_right`, `sub_1` |
| Bi-amp | `low_left`, `low_right`, then `high_left`, `high_right` |

* [ ] **Bi-amp:** woofers first, then a cheap full-range speaker in place of each tweeter, and the real tweeters, with
      their capacitors, last, with the amplifiers off while you swap them:
      [the exact order](recipes/bi-amp.md#identify-each-output).
* [ ] **If the wrong driver plays, switch the amplifiers off, correct it and start again. Do not press Play.**

## Minutes 20-35: first measurement

The sweep is loud enough to matter. Warn everybody, wear hearing protection, and keep a hand near the power switch.
The measuring and `room_*` tools here and in minute 35-50 belong to the **Ops MCP** server, so connect it now if you
used Garage Audio MCP for the tones. Measuring needs `allow_measure`; a change needs `allow_write`.

* [ ] Check the microphone's calibration file, in the root of your checkout (this reads a file and plays nothing):

```sh
garage-audio mic-check calibration --file <file>
```

* [ ] Install that file on the server with `measure_import_calibration`: give the contents as `text`, or a file name in
      `measurement.calibration.import_dir` as `path`, with `orientation` (`0` or `90`) and the microphone's `serial`. A
      UMIK-style microphone has two files; import both. Until the file for the orientation in use is installed, a
      `usb_calibrated` microphone is refused with `calibration_required`.
* [ ] Tell the agent the room with `room_profile_update`, and read `room_modes`.
* [ ] `measure_session_start`, then put the microphone where it says and confirm with
      `measure_session_confirm_placement`. **The server does not check that confirmation**: tell the agent to wait for you.
* [ ] In this order: `measure_noise_check` (silent), `measure_level_check` (audible), `measure_sweep` per channel
      (audible). **The sweep is -12 dBFS or lower**; without a tuning policy file the worker already stops at -18 dBFS.
      If the microphone hears too little, raise its preamp gain, not the sweep.
* [ ] `measure_abort` stops a running measurement. Then `measure_session_advance` for the next position and
      `measure_session_finish` at the end. A lost connection loses nothing: `measure_session_status` says where to resume.

### Reading the room modes

A room mode is a standing wave between two walls. This prints the expected ones, without measuring:

```sh
garage-audio room-modes analyze --length 6 --width 4 --height 3
```

| What you see | What it usually is | What to do |
|---|---|---|
| A peak near a predicted mode | A room mode | A cut is a candidate |
| A dip near a predicted mode or wall distance | Cancellation | **Never boost it.** Move the speaker or the seat |
| Big changes between seats | Modes are loud in one place and silent in another | Average several positions, and cut with restraint |

The first length mode of a 6 m room is near 28.6 Hz. Details: [room modes and placement](room-acoustics.md).

## Minutes 35-50: cut-only starter configuration

Start small. Every value obeys the table above.

* [ ] **Save the way back first:** `dsp_snapshot_save` with a name such as `before-first-correction`.
* [ ] **Crossover and protection:** 2.1 starts at 80 Hz. A tweeter high-pass is 800 Hz at the very least, usually much
      more. A ported box keeps its subsonic high-pass of at least max(18, 0.75 × Fb) Hz. The protective high-passes
      come from the tuning policy (minute 0-10), not from the tools below.
* [ ] **Send crossover and delay values to the worker** with the agent. Each call stops playback:

| Value | Ops MCP | Garage Audio MCP |
|---|---|---|
| 2.1 crossover | `dsp_set_crossover` with `frequency_hz`, or `mains_highpass_hz` and `sub_lowpass_hz` | `audio_crossover_set`, same names |
| Bi-amp crossover | `dsp_set_crossover` with `tweeter_highpass_hz`, `woofer_lowpass_hz`, `crossover_type` | `audio_biamp_crossover_set`, same names |
| Delay | `dsp_set_channel_delay` with `channel` and `delay_ms` | `audio_speaker_align_set` with `{"speakers": {"left": {"delay_ms": 0.4}}}` |

* [ ] **Room cuts:** `room_compare_to_target`, then `room_propose_peq`. Read the proposal before you apply it: only cuts,
      shelf Q 0.7071 or less, nothing that fills a dip.
* [ ] **Delays:** only 0.0 to 20.0 ms. If the sub arrives late, delay the mains, never use a negative value.
* [ ] **Limiter:** it stays on every output between -12.0 and -0.1 dBFS. The policy's `protection.limiter_db` sets its
      level; it is a clipper and does not make a high volume safe.
* [ ] Put the values you intend into your plan file and run the dry run again. To check a CamillaDSP graph of your own,
      as JSON, use the linter. For stereo:

```sh
garage-audio lint-dsp check <graph.json> --speaker-mode stereo
```

  For bi-amp or a ported sub add the options in the [checklist](guides/first-time-setup-checklist.md#before-any-sound).
  The kit's configuration is for review only: **the device worker does not load it.**

* [ ] Apply the room cuts with `room_apply_correction`. It applies only a stored room proposal, not the values in your
      plan file. It stops playback; the change is heard at the next Play. `room_revert_correction` goes back.

## Minutes 50-60: play cap, rollback and hand-over

* [ ] **Play cap.** The Docker worker stops playback after 4 hours (240 minutes). There is no setting that lengthens it.
      In your checkout, this shows the value in the source you built from, not a running system:

```sh
grep -n '^MAX_PLAY = ' garage_audio/audio_container.py
```

* [ ] Press Play at a very low volume and raise it slowly.
* [ ] **Save the rollback snapshot** when it sounds right: `dsp_snapshot_save` with a name such as `first-hour`, then
      `dsp_snapshot_list` to see that it matches the active configuration. `dsp_snapshot_restore` brings it back.
* [ ] **Record the SHA-256** of the dry-run configuration next to the snapshot name in your notes:

```sh
python3 examples/first-hour-kit/run_commissioning_dry_run.py --plan my-plan.json --json
```

  `rollback_manifest.digest` identifies your plan's configuration. **It is not a backup and not a hash of the device**;
  only the snapshot can be restored.

* [ ] **Set what the agent may do from now on.** Without a tuning policy file, agents can change the DSP and play
      measurement signals directly. To forbid that, set `hardware_apply` and `measurement` to `false` and keep your
      protection values. That also refuses `dsp_snapshot_restore` and every other DSP change until you set it back.
* [ ] **Connect the agent for everyday use** ([MCP clients](guides/mcp.md)) and ask for a read-only audit:

> Call `system_capabilities`, then `diagnostics_analyze`, and tell me what you find. Do not apply, play or change
> anything.

* [ ] Leave: **amplifiers off first**. To stop the service: `sudo systemctl stop garage-audio-network.service`.
      Next time: DAC, host, service, then amplifiers.

## If something is wrong

Amplifiers off first. Then [troubleshooting](guides/troubleshooting.md) or
[sound troubleshooting](guides/sound-troubleshooting.md). Report problems in
[Issues](https://github.com/blankenshipz/garage-audio/issues), or fix them with a
[pull request](https://github.com/blankenshipz/garage-audio/pulls) ([CONTRIBUTING](../CONTRIBUTING.md)). Leave out serial
numbers, addresses, host names and tokens.
