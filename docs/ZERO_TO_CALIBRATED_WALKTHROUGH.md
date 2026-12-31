# Zero to Calibrated in 45 Minutes: End-to-End First-Run Walkthrough

**Try the first 5 minutes right now. You need Python 3.13 and no audio hardware.** If you like what you see, follow
steps 1 to 7 to bring up a calibrated garage rig with speaker protection that no agent can switch off.

| Minutes | Step | Where it runs |
|---|---|---|
| 0-5 | [1. Clone and pre-flight](#step-1-minutes-0-5-clone-and-pre-flight) | **Any machine with Python 3.13, offline after the clone** |
| 5-12 | [2. DAC and device identity](#step-2-minutes-5-12-plug-in-the-dac-and-pin-its-identity) | The audio host, with the DAC |
| 12-20 | [3. Start the stack](#step-3-minutes-12-20-start-the-stack-and-check-the-limits) | The ported Docker stack on amd64 Linux |
| 20-26 | [4. Speakers and first sound](#step-4-minutes-20-26-identify-the-speakers-then-play) | The ported stack |
| 26-32 | [5. Connect an agent](#step-5-minutes-26-32-connect-an-agent-over-mcp) | Printing the entry: anywhere. Using it: the ported stack |
| 32-40 | [6. Sweep and correct](#step-6-minutes-32-40-sweep-find-the-room-modes-cut-the-peaks) | The analysis: anywhere. Sweep and apply: the ported stack |
| 40-45 | [7. Save, undo, quiet hours](#step-7-minutes-40-45-save-undo-and-quiet-hours) | The ported stack |

## Read this first: what is proven

Garage Audio is an early project, built around one installation.

- **The 45 minutes assume a host that is already ported.** No images are published and there is no one-command install.
  The full stack is [a porting job](../README.md#4-the-full-stack-is-a-porting-job) that the
  [quickstart](guides/quickstart.md) puts at days. It has not been run on a second system.
- **Works on the reference host, as reported by its author:** stereo Spotify Connect playback on a Behringer UMC1820.
- **Implemented but unverified on real hardware:** agent tuning, measurement sweeps played by the worker, applying DSP
  changes, the protection limiter, and room-correction results. Steps 4, 6 and 7 depend on these.
- **Not supported:** arm64 and non-Linux hosts.

The full table is in the [README status section](../README.md#status). No hardware yet? Do step 1, then the parts of
steps 5 and 6 marked **offline**.

Placeholders: `<user>@<audio-host>` is your SSH target, `192.0.2.10` the LAN address of the audio host, `<release>` the
name of your release directory, `<SERIAL>` the USB serial of your DAC, and `/srv/garage-audio` the install root.

## Step 1 (minutes 0-5): clone and pre-flight

**Offline.** Nothing here plays sound, needs root or installs anything.

```sh
git clone https://github.com/blankenshipz/garage-audio && cd garage-audio
PYTHONPATH=. python3 -B -m garage_audio.cli doctor
```

This is real output from a machine without Docker or a DAC, shortened. Yours will differ:

```text
[PASS] python: Python 3.13.5
[WARN] python-deps: 7 of 9 runtime packages not found
[FAIL] docker: docker command not found
    why: The audio stack runs in Docker containers.
    fix: Install Docker Engine (https://docs.docker.com/engine/install/), then run this again.
    docs: docs/operations/install.md
[WARN] audio-devices: no ALSA support visible
[WARN] boot-config: setup required: no boot configuration
[SKIP] sound-nodes: no sound device nodes
...
3 pass, 5 warn, 1 fail, 7 skip
setup: setup_required. This host is not set up yet.
```

- `[PASS]`: checked and fine.
- `[WARN]`: worth a look; may be fine for your setup.
- `[FAIL]`: must be fixed before the stack can run. Only this changes the exit status.
- `[SKIP]`: not checked, which is not the same as fine.

The exit status is 0 when nothing failed, 1 when a check failed (as here), and 2 for a usage error. Every line except
`[PASS]` comes with `why`, `fix` and `docs`.

Now ask what your room does to the bass. Put in your own size in metres, or add `--units ft`:

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli room-modes analyze --length 6 --width 5.5 --height 2.6
```

Real output, shortened:

```text
Room 6.00 m (19.7 ft) x 5.50 m (18.0 ft) x 2.60 m (8.5 ft), 85.8 m3
Schroeder frequency: 153 Hz (RT60 0.5 s, assumed)
...
     28.58 Hz  (1,0,0)   axial length
     31.18 Hz  (0,1,0)   axial width
...
```

`scripts/install.sh --dry-run` lists the configuration files a host would need, without writing any of them.

**What success looks like:** `doctor` ends with a summary line, and you have a list of the bass frequencies to expect in
your garage. A `[FAIL]` for Docker is fine if you only want to look around.

**Go deeper:** [quickstart](guides/quickstart.md#try-the-offline-planners), [the command](guides/cli.md#doctor),
[room modes](room-acoustics.md).

## Step 2 (minutes 5-12): plug in the DAC and pin its identity

**On the audio host. Keep the amplifier off.** Connect and power the USB DAC, then look for it:

```sh
cat /proc/asound/cards
PYTHONPATH=. python3 -B -m garage_audio.cli doctor
python3 scripts/bootstrap-container-audio.py --inspect
```

- `audio-devices` should be `[PASS]` with `USB DAC attached (...)`. A `[WARN]` that no shipped profile matches is not the
  end: a generic profile may fit.
- `sound-nodes` tells you whether this account can reach the device nodes.
- `pipewire` may stay `[SKIP]`. **The Docker stack runs its own PipeWire in a container.** A desktop sound server that
  holds the DAC blocks the setup.
- `--inspect` lists each USB sound card with its serial, modes and matching profile. It needs no root and changes
  nothing. `[]` means that Linux sees no USB sound card.

There are six built-in profiles: `behringer-umc1820`, `focusrite-scarlett-2i2`, `generic-usb-multichannel`,
`generic-usb-stereo`, `minidsp-flex` and `motu-ultralite-mk5`. **Only the UMC1820 has been used on real hardware.**

Two root-owned files pin the installation to this host and this DAC:

| File | Owner and mode | How it gets there |
|---|---|---|
| `/etc/garage-audio/audio-boot.json` | root, 0600 | You fill in the example: [install step 7](operations/install.md#7-frozen-inputs-and-boot-configuration) |
| `/etc/garage-audio/docker-device.json` | root, 0444 | `bootstrap-container-audio.py --apply` writes it: [install step 5](operations/install.md#5-device-bootstrap) |

Check your description of the DAC first: `python3 scripts/bootstrap-container-audio.py --serial <SERIAL>` for a UMC1820,
or with [more options](hardware-profiles.md#2-check-your-description) for another DAC. Without `--apply` it changes nothing,
and success prints JSON with `"inspect_only": true`. Then follow install step 5c for `--apply`, which needs root.

> **Four outputs?** The order matters. A wrong `--layout` or `--outputs` can send bass to a tweeter and destroy it. Read
> [write the policy](hardware-profiles.md#3-write-the-policy) before you apply anything.

When both files exist, check them. This is read-only, and prints key names and verdicts but never values:

```sh
sudo python3 scripts/check-host-config \
  --boot-config /etc/garage-audio/audio-boot.json \
  --device-policy /etc/garage-audio/docker-device.json \
  --env /opt/garage-audio/releases/<release>/deployment.env
```

Add `--installed` to check ownership and modes as well.

**What success looks like:** every line of `check-host-config` starts with `ok`, and the exit status is 0. A `FAIL` line
names the key to correct, and the exit status is 1.

**Go deeper:** [install procedure](operations/install.md), [porting guide](operations/porting.md),
[hardware profiles](hardware-profiles.md).

## Step 3 (minutes 12-20): start the stack and check the limits

**Needs the ported stack on amd64 Linux.** Finish [install steps 2 to 8](operations/install.md#overview) first: the images,
the Music Assistant state and the systemd unit. Music Assistant onboarding has
[no supported path on a fresh host](operations/install.md#4-music-assistant-spotify-connect-and-tokens) yet.

> **Starting the service can make sound.** An earlier Spotify session can resume by itself. Switch the amplifier off or
> disconnect the speakers first.

```sh
sudo systemctl start garage-audio-network.service
systemctl status garage-audio-network.service --no-pager
systemctl show -p Restart garage-audio-network.service
sudo PYTHONPATH=/opt/garage-audio/releases/<release> python3 -B -m garage_audio.audio_recovery status
```

Expect the state `ready`, `Restart=no`, and the dashboard on `http://192.0.2.10:8098`. `Restart=no` is deliberate: a
failure stays stopped until you look at it. With the recovery drop-in, systemd retries only exit status 75. **Never start or
remove the containers by hand, and never run `docker compose up` with these files.**

Once an agent is connected ([step 5](#step-5-minutes-26-32-connect-an-agent-over-mcp)), `health_check` says the same in
plain words. Look for `"healthy": true`; `findings` and `next_steps` explain anything else.

These limits are in the code. No agent tool can raise them:

| Limit | Value |
|---|---|
| Protection limiter | Always on, last on every routed output, -12 to -0.1 dBFS (default -1) |
| Correction EQ | Only cuts: -12 to 0 dB. A boost is refused, not clamped |
| Measurement signals | Peak at -12 dBFS or lower |
| Speaker-identify tones | -20 dBFS or lower |
| Bi-amp tweeter high-pass | Mandatory, at 800 Hz or higher |
| Music playback | Stops after 4 hours (240 minutes) |

They bound the digital signal. **They are not a loudness guarantee**, and they are tested in software, not yet on real
hardware. Your hand on the amplifier is still part of the protection.

**What success looks like:** the state is `ready` and the dashboard answers. A first attempt on a new host often fails
here; the [install guide](operations/install.md#9-first-start) expects that.

**Go deeper:** [hard speaker-safety guarantees](../README.md#hard-speaker-safety-guarantees),
[architecture and safety](guides/architecture-and-safety.md), [recovery](audio-recovery.md).

## Step 4 (minutes 20-26): identify the speakers, then play

**Needs the ported stack.** Check the wiring *before* the first music: bass on a wrongly wired tweeter can destroy it.

`speaker_identify` is an MCP tool, so do [step 5](#step-5-minutes-26-32-connect-an-agent-over-mcp) first if no agent is
connected yet. From here on, tool calls are shown as the tool name and its arguments. You can also just ask your agent in
plain words.

Set the amplifier to minimum and stop any music. Then test one speaker at a time:

```json
{"tool": "speaker_identify", "arguments": {"speaker": "main_left", "level_dbfs": -20}}
{"tool": "speaker_identify", "arguments": {"speaker": "main_right", "level_dbfs": -20}}
{"tool": "speaker_identify", "arguments": {"speaker": "sub_1", "level_dbfs": -20}}
```

- **-20 dBFS is the maximum.** Leave `level_dbfs` out for the quieter default of -30, which is the better start.
- You hear three short tones: 440 Hz on a main speaker, 60 Hz on a sub. The worker picks the frequency.
- The software cannot hear which speaker played. It asks you: `"asked": "Which speaker did you hear?"`
- Without a sub, skip `sub_1`; it is refused.
- **Bi-amp:** call `audio_layout_apply` with your tweeter high-pass first, then test `high_left`, `high_right`, `low_left`
  and `low_right`. Follow the [bi-amp walkthrough](guides/agent-workflows.md#set-up-bi-amped-speakers).
- **Wrong speaker? Switch the amplifier off and correct the cable. Do not press Play.**

If the tool answers that measurement is disabled, your tuning policy says `"measurement": false`, as the shipped example
does. [Step 6](#allow-a--15-dbfs-sweep) shows the setting.

Now the first music:

1. Turn the amplifier all the way down.
2. In the Spotify app, on the same network, choose **Garage Speakers** and press **Play**.
3. Raise the amplifier slowly.
4. Press Stop on the dashboard once, and hear that it stops.

If Spotify was already playing when the stack came up, press Pause and then Play: the stack ignores a stale "playing".

**What success looks like:** each tone comes from the speaker you named, and music plays on the right sides.

**Go deeper:** [everyday Spotify playback](spotify-only-quickstart.md),
[Now playing on the dashboard](normal-listening.md#now-playing-on-the-dashboard),
[first-time layout setup](agent-tools.md#first-time-layout-setup).

## Step 5 (minutes 26-32): connect an agent over MCP

**Offline:** run this in a checkout on the machine where your agent runs. It prints an entry and writes no file:

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli mcp-config --client claude-code \
  --ssh-host '<user>@<audio-host>' --container garage-audio-next-dashboard
```

Real output, with the script path replaced by a placeholder:

```json
{
  "mcpServers": {
    "garage-audio": {
      "type": "stdio",
      "command": "sh",
      "args": [
        "/absolute/path/to/garage-audio/scripts/dashboard-mcp"
      ],
      "env": {
        "GARAGE_HOST": "<user>@<audio-host>",
        "GARAGE_MCP_CONTAINER": "garage-audio-next-dashboard"
      }
    }
  }
}
```

`garage-audio-next-dashboard` is the container name in the full stack. Without `--container` you get
`garage-audio-dashboard`.

Merge the entry into the file your client reads:

- `--client claude-code` (default): `.mcp.json` in your project
- `--client claude-desktop`: `claude_desktop_config.json` (Settings, Developer, Edit Config)
- `--client cursor`: `~/.cursor/mcp.json`

The last two print the same entry without `type`. The entry holds no token: SSH authenticates you. So key-based SSH must work
without a prompt (test it with `ssh -o BatchMode=yes <user>@<audio-host> true`), and that account must be able to run
`docker exec` on the audio host, which is equivalent to root there.

Every tool on this page belongs to the **Garage Audio MCP server** (`garage_audio.mcp_server`), not to the separate
ops MCP server. Restart your client, then check the connection and save a way back:

```json
{"tool": "system_status", "arguments": {}}
{"tool": "dsp_snapshot_save", "arguments": {"name": "before-tuning", "note": "First run, no correction"}}
```

A snapshot changes no sound. Keep the `id` in its answer. A name that already exists is refused.

**A connected agent can change the sound without asking you**, inside the limits of step 3.

**What success looks like:** both answers have `"ok": true`, and the second has `"saved": true`.

**Go deeper:** [connecting MCP clients](guides/mcp.md#generating-a-client-entry),
[what an agent can do](guides/agent-workflows.md).

## Step 6 (minutes 32-40): sweep, find the room modes, cut the peaks

### Practise offline first

**Offline:** the repository has a *synthetic* measurement of a 2-car garage. Ask what its peaks and dips are:

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli room-modes classify --length 6 --width 5.5 --height 2.6 \
  --measurement examples/measurements/example-2car-garage-raw.json
```

Real output, shortened:

```text
5 clear peaks or dips found. Nothing was applied.
      55.0 Hz    +8.8 dB  room_mode_peak  -> cut_only_peq_candidate
      75.5 Hz   -11.7 dB  modal_null  -> reposition_only (do not boost)
     109.9 Hz    +6.8 dB  room_mode_peak  -> cut_only_peq_candidate
...
```

Then plan the cuts:

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli target synthesize --target harman-garage --max-bands 6 --max-freq 1000 \
  --measurement examples/measurements/example-2car-garage-raw.json
```

```text
Cut-only plan for harman-garage: 3 bands. Nothing was applied.
       55.0 Hz   -8.77 dB  Q 4.98
      109.9 Hz   -6.29 dB  Q 5.70
      169.5 Hz   -2.75 dB  Q 7.65
RMS error 3.45 -> 3.07 dB, highest peak +8.77 -> +0.66 dB (predicted).
```

Peaks are cut. **Nulls are never boosted**: move the speaker, sub or seat instead.

### Allow a -15 dBFS sweep

**From here on you need the ported stack.** The hard ceiling is -12 dBFS, but the default cap is lower: **-18 dBFS**, both
without a tuning policy and in the shipped example. A -15 dBFS sweep is refused until the owner raises the cap.

You may not need to. Raise the microphone gain first and sweep at -18 dBFS. If you do want -15, set these keys in
`/etc/garage-audio/tuning/tuning.json` ([install step 10b](operations/install.md#10b-tuning-policy)) and leave the
others as they are:

```json
{"hardware_apply": true, "measurement": true, "measurement_max_dbfs": -15.0}
```

This is an extract, not a complete file. Check the result, because a broken policy file also blocks playback:

```sh
sudo python3 scripts/check-host-config --tuning /etc/garage-audio/tuning/tuning.json
```

### Sweep

You need a measurement microphone at the listening position with its calibration file, and a way to record it. Stay in
the room, wear hearing protection, warn others, and stop the music. Pause is not enough.

Start a session. It plays nothing:

```json
{"tool": "calibration_start", "arguments": {"name": "First garage tuning", "positions": ["seat"], "channels": ["left", "right"]}}
```

Name the channels you really have. The default also plans `sub`, and a correction for a missing sub is refused. Now sweep each
channel. **This is audible:**

```json
{"tool": "measurement_start", "arguments": {"channel": "left", "kind": "sweep", "level_dbfs": -15}}
```

`measurement_abort` stops a sweep. **`measurement_start` only plays; it does not record.** Record with a microphone on the
host or in REW, export the response as text, and import one file per channel:

```json
{"tool": "measurement_import", "arguments": {
  "session_id": "<session id>", "filename": "left-seat.txt", "format": "rew-response", "text": "<contents of the export>",
  "metadata": {"source": "measured", "channel": "left", "position": "seat", "sample_rate": 48000, "orientation": "90",
               "calibration_applied": true, "calibration_sha256": "<sha256 of the calibration file>",
               "timing_reference": "none, magnitude only", "timing_quality": "unknown"}}}
```

All nine metadata fields shown are required, and they must match the session: 48000 Hz and a 90° microphone (pointing up)
are its defaults. Without an applied calibration the next step refuses the import; never claim one that you did not apply.
For capture and guided placement in one place, use the ops MCP server's
[guided measurement](ops-mcp-measurement.md#normal-journey) instead.

Before you trust a sweep, check its levels with the offline [`mic-check sweep`](measurement-qa.md#sweep). Do not make EQ from
one that says `FAIL`.

### Propose, then apply

```json
{"tool": "room_correction_propose", "arguments": {"id": "<session id>"}}
```

This changes nothing you can hear. Read the filters: every gain must be 0 dB or lower. "No useful cut" is a
valid result too. Then:

```json
{"tool": "room_correction_apply", "arguments": {"id": "<session id>"}}
```

Playback stops, and the correction is active at the next **Play**. The apply is refused if another correction EQ is already
active, for example from a scene or preset. Undo that first.

Finally, sweep again with `"bypass_correction": false`, so that the correction is included, and compare. Only that shows
whether the room improved.

**What success looks like:** the second sweep has lower peaks at the frequencies you cut and is not louder anywhere. This has
not been shown on real hardware yet, so if it sounds worse, trust your ears and undo it.

**Go deeper:** [measure, improve, verify](guides/measure-improve-verify.md), including the more careful
[commissioning order L1 to L7](guides/measure-improve-verify.md#commissioning-order-l1-to-l7);
[measurement walkthrough](guides/measurement-walkthrough.md); [measurement QA](measurement-qa.md).

## Step 7 (minutes 40-45): save, undo and quiet hours

**Needs the ported stack.**

### Save the tuning and test the undo

These two calls save the tuning and then undo it:

```json
{"tool": "dsp_snapshot_save", "arguments": {"name": "garage-tuned"}}
{"tool": "dsp_revert", "arguments": {}}
```

`dsp_revert` goes back **one** DSP change, here to the sound before the correction. Press Play and listen. Then return to
the tuning with the `id` that `dsp_snapshot_save` gave you:

```json
{"tool": "dsp_snapshot_restore", "arguments": {"id": "<32-character snapshot id>"}}
```

A snapshot brings back a saved state, however many changes ago it was saved. Both calls stop playback and take effect at
the next Play, so "instant undo" means one call and one press of Play. Volume changes are not undone.

### Save a garage scene

A scene is a sound for an occasion, with a volume ceiling. The filters below are an example; use your own:

```json
{"tool": "scene_save", "arguments": {
  "id": "garage-evening", "name": "Garage evening", "max_volume_pct": 60,
  "filters": {"mains": [{"freq": 55, "q": 5, "gain": -6}, {"freq": 110, "q": 5.7, "gain": -4}]}}}
```

> **A scene replaces the correction EQ, also a measured one.** A scene saved without `filters` has no EQ at all. It also has
> one filter list for both mains, so it cannot hold different cuts for left and right. Your snapshot is the real copy of the
> tuning.

Saving changes no sound. `scene_preview` with the same `id` shows what would change, `scene_apply` uses the scene, and
`scene_revert` goes back.

### Optional: quiet hours

```json
{"tool": "schedule_save", "arguments": {
  "id": "night", "name": "Night", "days": "all", "start_hhmm": "22:00", "end_hhmm": "07:00", "max_volume_pct": 30}}
{"tool": "schedule_evaluate", "arguments": {}}
{"tool": "schedule_evaluate", "arguments": {"apply": true}}
```

The first evaluation is a dry run, and the second carries it out. **Rules do nothing by themselves:** they act only when
something calls `schedule_evaluate` with `apply: true`, so have a job scheduler or an agent do that regularly. Nothing is
restored when the window ends. If the times look wrong, pass `timezone`: a container often runs in UTC.

**What success looks like:** you can switch between "before" and "tuned" at will, and the dry run lists the actions you
expect.

**Go deeper:** [snapshots](agent-tools.md#speaker-alignment-and-snapshots), [listening scenes](listening-scenes.md),
[quiet hours](playback-schedules.md).

## If a step trips you up

| Step | Problem | Start here |
|---|---|---|
| Any | Not sure what is wrong | [Start with `doctor`](guides/troubleshooting.md#start-with-garage-audio-doctor) |
| 2 | The DAC is not found, or has the wrong channel count | [DAC not detected](guides/troubleshooting.md#dac-not-detected-or-wrong-channel-count) |
| 3 | The service does not start | [First look](guides/troubleshooting.md#first-look-read-only), [boot configuration errors](guides/troubleshooting.md#boot-configuration-errors) |
| 4 | Spotify plays, but the room is silent | [Silent in the room](guides/troubleshooting.md#playing-according-to-software-silent-in-the-room) |
| 4 | The speakers are missing from Spotify | [Device missing](guides/troubleshooting.md#device-missing-from-spotify) |
| 5 | The agent does not connect | [MCP will not connect](guides/troubleshooting.md#dashboard-mcp-will-not-connect) |
| 6 | A sweep or a correction is refused | [Refusals](guides/troubleshooting.md#tuning-approval-trial-and-measurement-refusals), [rejected sweeps](guides/troubleshooting.md#measurement-sweep-rejected) |

For "no sound", an agent can also call `diagnostics_analyze`, which names the failing layer.

## You made it. Now help the next person

- **[Star the repository](https://github.com/blankenshipz/garage-audio)** if it was useful, even if you only did step 1.
- **Share your before and after.** Room-mode results from a real garage are what this project lacks most.
- **[Open an issue](https://github.com/blankenshipz/garage-audio/issues) if any step tripped you up.** Say which step, and
  paste the `doctor` output. It masks addresses, serials and home directory names, but read it before you post.

Did you get the stack running on a second host, or with another DAC? Nobody else has reported that yet.
[CONTRIBUTING](../CONTRIBUTING.md) explains how to send a fix or a hardware profile.
