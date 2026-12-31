# Symptom-First Garage Audio Troubleshooting Decision Tree

Start from what you hear or see. Pick one of ten symptoms, run the read-only checks, and apply the first fix that fits.
Each section says what to check, what to change and **what not to do**.

```mermaid
flowchart TD
  START["Something is wrong"] --> DANGER{"Smoke, a hot smell,<br/>a shock, or bass<br/>from a tweeter?"}
  DANGER -- "yes" --> OFF["Amplifiers off now.<br/>Do not test again"]
  DANGER -- "no" --> KIND{"What kind<br/>of problem?"}

  KIND -- "No sound, or it stopped" --> SILENT{"What do you see?"}
  KIND -- "It sounds wrong" --> SOUND{"What do you hear?"}
  KIND -- "Something shuts down<br/>or refuses" --> REFUSE{"What says no?"}

  SILENT -- "App says playing" --> S1["Section 1:<br/>Playing, but silent"]
  SILENT -- "DAC is gone" --> S2["Section 2:<br/>DAC gone after<br/>a reboot or outage"]
  SILENT -- "Stopped after 4 hours" --> S7["Section 7:<br/>The play cap"]

  SOUND -- "Pop or thump at<br/>power on or off" --> S3["Section 3:<br/>Switching order"]
  SOUND -- "One boomy note" --> S4["Section 4:<br/>Room modes"]
  SOUND -- "Hiss at idle" --> S5["Section 5:<br/>Gain staging"]
  SOUND -- "Sub chuffs, rattles<br/>or bottoms out" --> S6["Section 6:<br/>Subsonic filter<br/>and port"]

  REFUSE -- "The agent sees no tools" --> S8["Section 8:<br/>MCP connection"]
  REFUSE -- "Sweep or tone refused" --> S9["Section 9:<br/>Measurement limits"]
  REFUSE -- "Amplifier trips<br/>in the heat" --> S10["Section 10:<br/>Rack heat"]
```

| Symptom | Go to |
|---|---|
| Spotify or Music Assistant shows playing, the room is silent | [1](#1-shows-playing-but-no-sound) |
| The USB DAC is gone after a reboot or power outage | [2](#2-usb-dac-gone-after-a-reboot-or-power-outage) |
| A loud pop or thump at power-on or power-off | [3](#3-pop-or-thump-at-power-on-or-power-off) |
| Boomy, one-note bass at the workbench | [4](#4-boomy-one-note-bass-at-the-workbench) |
| The tweeters hiss with nothing playing | [5](#5-tweeter-hiss-at-idle) |
| The subwoofer chuffs, rattles or bottoms out | [6](#6-subwoofer-chuffs-rattles-or-bottoms-out) |
| The music stopped by itself after 4 hours | [7](#7-music-stopped-after-4-hours) |
| The AI agent does not see the Garage Audio tools | [8](#8-the-ai-agent-does-not-see-the-tools) |
| A sweep or an identify tone was refused | [9](#9-sweep-or-identify-tone-refused) |
| The amplifier shuts down in summer heat | [10](#10-amplifier-shuts-down-in-summer-heat) |

## Before you start

**How this page differs.** It is a quick router. The longer guides have the background, more symptoms and every error code:

- [Sound troubleshooting](guides/sound-troubleshooting.md): step-by-step checks for the person in front of the speakers.
- [Troubleshooting and diagnostics runbook](guides/troubleshooting-and-diagnostics.md): hum, echo, rattles, hot racks and seasonal drift.
- [Troubleshooting](guides/troubleshooting.md): containers, network, state names and error codes, for the operator.

**What is live and what is a calculation.**

| You run | What it touches |
|---|---|
| MCP tools such as `diagnostics_analyze` or `dsp_status` | The running stack, through the [Garage Audio MCP server](guides/mcp.md#garage-audio-mcp). It needs a running dashboard |
| `garage-audio doctor` and `garage-audio status` | This host. They read and change nothing |
| Planners such as `garage-audio room-modes`, `gain-staging`, `enclosure`, `limiter` and `rack-thermal`, and the scripts in `examples/` | **Nothing.** They calculate from the numbers you type in. They play, write to the DSP and apply nothing |

Only Spotify stereo playback on the reference host is reported to work on real hardware. Measurement sweeps, DSP changes on hardware, the
protection limiter and subwoofer outputs are implemented but [not verified on real hardware](../README.md#status).

**Commands.** Run the examples from the root of a checkout. If `garage-audio` is not installed, write
`PYTHONPATH=. python3 -B -m garage_audio.cli` in its place ([getting the command](guides/cli.md#getting-the-command)). Script presets are
example values, not your system.

**Five rules for every section:**

1. Turn the amplifiers down before you press Play or start the audio service. A start [can make sound](audio-recovery.md#startup-sound-risk-important-activation-prerequisite).
2. Never add `Restart=always`, and never start or restart the stack's containers by hand ([rule zero](guides/troubleshooting.md#rule-zero)).
3. Never boost EQ. Correction EQ is cut-only, -12 to 0 dB.
4. Never bypass the limiter (-12.0 to -0.1 dBFS), a tweeter high-pass or a subsonic filter.
5. Never lift a safety earth, bypass a GFCI or fit a larger breaker.

## 1. Shows playing, but no sound

**Likely causes, in order**

1. The amplifier is off, on the wrong input, muted or turned down.
2. The player is muted, or its volume is 0 or very low.
3. Spotify or Music Assistant plays, but the audio worker never got a fresh Play.
4. The capture could not connect to PipeWire, or an audio process stopped.
5. The DAC is missing, or the cables are not in the routed outputs.
6. The Music Assistant player or the stack's own network (the "carrier") is not available.

**Check first (read-only)**

Look at the amplifier: power, input, mute, speaker switch. Then ask your agent for these tools, in this order:

| Tool | What to look for |
|---|---|
| `diagnostics_analyze` | `root_cause` and `recommended_actions`. Often this is all you need |
| `playback_status` | The state and a `reason` code |
| `audio_volume_get` | Muted, or a volume near 0 |
| `dsp_status` | The active layout, trims and protection |
| `alsa_status`, `hardware_inspect` | Is the DAC present, does the worker hold it, which output feeds which speaker |
| `pipewire_status` | The PipeWire receiver as the worker sees it |
| `recovery_status` | Whether the stack is ready, or waits for the network or the DAC |

Without an agent, run `garage-audio doctor --phase running` on the audio host.

**Fix**

| Finding | Do this |
|---|---|
| `muted_or_zero_volume` | Unmute with `audio_mute_set`, or raise the volume a little in the app |
| `stream_not_reaching_worker`, or readiness `waiting_for_play` | Press Pause, then Play, in Spotify ([why](guides/troubleshooting.md#spotify-device-visible-but-will-not-play)) |
| `capture_connect_failed` | [The PipeWire socket race](guides/troubleshooting.md#the-pipewire-socket-permission-race): update the audio image |
| `owned_child_exited` after every Play | [Sound stops as soon as playback starts](guides/troubleshooting.md#sound-stops-as-soon-as-playback-starts) |
| `dac_missing` | [Section 2](#2-usb-dac-gone-after-a-reboot-or-power-outage) |
| `network_unavailable`, state `waiting_for_dhcp` | Check the router and the cable. The stack retries by itself ([DHCP](guides/troubleshooting.md#the-address-changed-dhcp)) |
| `music_assistant_unavailable` | Read `health_check` and follow its next step |
| `playing`, with no fault | The fault is after the software. Reference stereo uses DAC outputs 3 and 4, not 1 and 2 ([details](guides/troubleshooting.md#playing-according-to-software-silent-in-the-room)) |

A very low trim (-24 to 0 dB) or limiter ceiling makes the sound quieter, not silent. The DSP also keeps at least 6 dB of headroom, and
the Spotify volume comes on top.

`diagnostics_remediate` applies a [short list of safe fixes](smart-diagnostics.md#safe-fixes). Call it with `dry_run: true` first, because
unmuting a running stream makes sound.

**Do not**

- Turn the amplifier up to "find" the signal. When the sound returns, it returns at that level.
- Raise the limiter ceiling or remove a filter. Neither causes silence.
- Take `playing` as proof of sound. It describes the software, not the room.

## 2. USB DAC gone after a reboot or power outage

**Likely causes, in order**

1. The DAC has no power, or is slower to start than the host.
2. The DAC was switched off while the service ran. Playback stops and does not resume by itself.
3. The DAC is pinned by USB port, and it is now in another port or behind another hub.
4. The device nodes have the wrong owner after a replug.
5. It is a different unit, or two attached DACs match the policy.

**Check first (read-only)**

Ask for `hardware_inspect`, `alsa_status` and `recovery_status`. On the audio host:

```sh
garage-audio doctor
cat /proc/asound/cards
systemctl status garage-audio-network.service --no-pager
systemctl show garage-audio-network.service -p Restart     # should print Restart=no
```

| State | Meaning |
|---|---|
| `waiting_for_device` | The DAC is off or unplugged. The service looks again after 5, 30, 60 and 120 s, then every 300 s |
| `backoff` | A temporary fault. The service retries by itself, so wait |
| `terminal` | Identity, permission or ownership is wrong. A person has to look |
| `exhausted` | The retries are used up. Fix the cause, then start once |

**Fix**

1. Switch the DAC on. In `waiting_for_device`, the service then continues within 5 minutes.
2. If the DAC went away while the service was running, or the state is `exhausted`, turn the amplifier down and restart the owner **once**:

   ```sh
   sudo systemctl restart garage-audio-network.service
   ```

   Then press Play.
3. For `terminal` with a permission error, follow
   [device node ownership](guides/troubleshooting.md#device-node-ownership-after-reboot-or-replug). Fix the cause before you start the service again.
4. For an identity message, compare it with the [identity table](guides/troubleshooting.md#device-identity-failures).
5. Pin the DAC by its **serial** if it has a usable one. A pin by USB port breaks when you move the plug or a hub
   ([serial or port](hardware-profiles.md#serial-number-or-usb-port)).

**Why does it not just restart?** The base unit has `Restart=no` on purpose. The service retries harmless faults itself, a limited number of
times. A final stop can mean the wrong device, a permission problem or an ownership conflict. A blind restart would repeat that fault, and
perhaps a sound at startup. The recovery drop-in lets systemd retry exit status 75 only
([the full reasoning](audio-recovery.md#why-systemd-restart-is-not-the-safety-net)).

**Do not**

- Add `Restart=always` or `Restart=on-failure`, or wrap the service in a restart loop.
- `chown` or `chmod` the nodes in `/dev/snd` by hand. It does not survive the next replug.
- Loosen the device policy to "any DAC". It could send full-level sound to the wrong device.

## 3. Pop or thump at power-on or power-off

**Likely causes, in order**

1. The amplifiers go on before the host and DAC are ready.
2. The DAC or host goes off while an amplifier is still on.
3. After an outage, smart plugs switch everything on in the same second.
4. The DSP does not start muted. This concerns a CamillaDSP of your own; the Garage Audio stack starts muted.

**Check first (offline)**

Watch one power cycle and write down the order. Then compare it with the verifier:

```sh
python3 examples/amp-sequencing/verify_power_sequence.py                                      # a good order
python3 examples/amp-sequencing/verify_power_sequence.py --preset manual-early-dac-off-thump  # a deliberate FAIL
python3 examples/amp-sequencing/verify_power_sequence.py --restore-policy on                  # plugs that return to "on"
```

No MCP tool sees your power switches, so this check is up to you.

**Fix**

- **On:** host, DAC, mixer. Wait until CamillaDSP runs, then 3 s or more. Then the subwoofer and the amplifiers, **last**, 2 to 3 s apart.
- **Off:** the amplifiers **first**, in reverse order. Wait 2 s or more. Then mixer, DAC, host.
- **After an outage:** set the amplifier plugs to stay off.

The [amplifier sequencing guide](guides/amp-sequencing-and-thump-prevention-guide.md#the-order-and-the-delays) covers strips, sequencers,
12 V triggers and smart plugs.

**Do not**

- Rely on the limiter or a DSP mute. The thump is made behind the DSP, in the analog output of the DAC.
- Test the order with an active bi-amp tweeter connected. Tweeters are the first to die.
- Fit a larger breaker if everything trips at once. Stagger the amplifiers.

## 4. Boomy one-note bass at the workbench

**Likely causes, in order**

1. A room mode: the garage stores one low note and rings.
2. The subwoofer is in a corner, which excites every mode.
3. The bench is where one mode is strong, or in the middle of the room where other notes vanish.
4. The subwoofer is simply too loud, or a panel or door resonates.

**Check first (offline)**

Enter your own room, in meters. `--listener` is the distance from the wall behind the speakers:

```sh
garage-audio room-modes analyze --length 6 --width 5.5 --height 2.6 --listener 3
python3 examples/room-modes/plan_room_modes.py --length-m 6 --width-m 5.5 --height-m 2.6 --listener-x-frac 0.5
```

If you have a measurement, see which peaks fit a mode:

```sh
garage-audio room-modes classify --measurement <measurement.json> --length 6 --width 5.5 --height 2.6
```

`dsp_status` shows the correction that is active now.

**Fix, in this order**

1. **Move things.** Try the subwoofer out of the corner. Put the seat at about 38% of the room length.
2. **Turn the subwoofer down.** `audio_sub_trim_set` only cuts.
3. **Measure at the bench**, and at one more place.
4. **Cut the peak that is really there.** Use one narrow filter, and start with a few dB. `room_correction_propose` suggests cuts from a
   measurement, and `dsp_eq_set` sets them by hand: gain -12 to 0 dB, Q 0.5 to 10, and nothing above 300 Hz on a sub.
5. **Press Play and compare.** A DSP change stops playback. `dsp_revert` undoes the last one.

More: [room modes guide](guides/room-modes-and-standing-waves-guide.md#peaks-are-cut-nulls-are-moved) and
[measure, improve, verify](guides/measure-improve-verify.md).

**Do not**

- Boost a null. The hole stays, and the amplifier and woofer take the extra power. The stack refuses positive gain anyway.
- Cut a frequency only because the calculator lists it. The model predicts; the measurement decides.

## 5. Tweeter hiss at idle

**Likely causes, in order**

1. The amplifier has more gain than you need, and its input knobs are fully open.
2. The level is held down digitally, for example with a -30 dB cut. That lowers the music, not the hiss of the DAC.
3. A hot DAC feeds a sensitive amplifier input or a horn tweeter.
4. The amplifier itself is noisy.

Hum or buzz is a different fault: go to [hum](guides/sound-troubleshooting.md#hum).

**Check first**

With nothing playing, listen at the seat. Hiss only with your ear at the tweeter is normal. If you hear it at the seat, turn the amplifier
to minimum, switch it off, unplug its input, switch it on again and listen:

| Without the input cable | The noise comes from |
|---|---|
| Hiss is gone | The DAC, or what is before it |
| Hiss stays | The amplifier. A pad before it does not help |

Read the digital side with `dsp_status` and `audio_volume_get`. Then calculate with your data sheets (offline):

```sh
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 0.775 --amp-gain-db 32 --speaker-sensitivity 92
python3 examples/gain-staging/audit_gain_chain.py --list-presets
```

**Fix**

1. Turn the amplifiers down to minimum.
2. **Take back the large digital cut**, with nothing playing.
3. **Raise the amplifier input knobs** only until your loudest normal level is reached. Mark the position.
4. Knobs already low, and still hiss? Fit an analog pad between DAC and amplifier. Add `--analog-pad-db -12` to the command above to see
   the effect.
5. Set the limiter again for the new gain: [gain staging and limiter guide](guides/gain-staging-and-limiter-guide.md#5-set-the-limiter).

Why this order works: the DAC adds its noise **after** the digital trim. A knob or pad behind the DAC lowers music and hiss together. See
[the digital volume trap](guides/noise-floor-and-gain-structure-guide.md#the-digital-volume-trap) and [gain staging](gain-staging.md#hiss).

**Do not**

- Remove the digital cut while the amplifier knobs are still open. The next song would be 30 dB louder.
- Cut the treble with EQ to hide the hiss. The filter sits before the DAC, so the hiss stays.
- Remove a small trim that is there for headroom.

## 6. Subwoofer chuffs, rattles or bottoms out

**Turn it down now.** A hard knock is the voice coil hitting its limit, and it can destroy the driver.

**Likely causes, in order**

1. A ported subwoofer plays below its port tuning (Fb) without a subsonic high-pass, or with one that is too low.
2. It is too loud for the cone or the amplifier.
3. The port is too small: the air in it is too fast and chuffs.
4. Something else rattles: a grille, a screw, a door track.

**Check first**

Ask for `dsp_status` and read the subwoofer high-pass. Then calculate (offline):

```sh
python3 examples/subwoofer-box/verify_sub_enclosure.py --preset ported-15in-protected
python3 examples/subwoofer-box/verify_sub_enclosure.py --preset ported-15in-unprotected          # a deliberate FAIL
python3 examples/driver-excursion/verify_driver_limits.py --preset undersized-port-chuff-fail    # a deliberate FAIL
```

For your own driver, replace the preset's values, for example `--fb`, `--port-diameter`, `--sd-cm2`, `--xmax`, `--spl` and `--frequency` of
`verify_driver_limits.py`.

| Check | Good | Bad |
|---|---|---|
| Subsonic high-pass, ported | 0.75 to 0.85 x Fb. For Fb = 28 Hz: 21 to 23.8 Hz | None, or below 0.75 x Fb |
| Peak air speed in the port | Below 17 m/s | From 17 m/s it can be heard. The checks fail it at 25 or 34 m/s, depending on the tool |
| Cone travel | Within Xmax | Beyond Xmax |

**Fix**

1. **Set the subsonic high-pass** to at least 0.75 x Fb; 0.8 x Fb is a good start. On the Docker stack the owner sets
   `protection.sub_highpass_hz` (10 to 40 Hz) in the root-owned [tuning policy](operations/install.md#10b-tuning-policy).
2. **Play quieter**, with `audio_sub_trim_set` or at the amplifier.
3. **Chuffing remains?** Use a larger port. It has to be longer for the same tuning, so design the box again with
   `garage-audio enclosure design`.
4. **It rattles at low level too?** Tighten the cabinet, then follow the
   [rattle steps](guides/troubleshooting-and-diagnostics.md#rattling-door-track-tool-chest-or-upstairs-floor).

> **The live stack does not know that your box has a port.** Its default high-pass is 20 Hz, which is too low for many ported subs. It also has
> 12 dB per octave, while the planners calculate with 24, so it protects less than the plan shows
> ([details](guides/troubleshooting.md#limiter-trips-excursion-warnings-or-no-headroom)).

More: [subwoofer enclosures](guides/subwoofer-enclosure-and-subsonic-protection.md) and
[excursion and port chuffing](guides/driver-excursion-and-port-chuffing-guide.md).

**Do not**

- Bypass the subsonic filter to get more bass. Below the tuning there is more cone travel, not more bass.
- Boost the lowest octave.
- Trust the limiter alone. It limits the signal level and knows nothing about cone travel.

## 7. Music stopped after 4 hours

**This is intentional.** The audio worker ends playback after 4 hours (240 minutes), so a forgotten system does not play all night. The reason
code is `playback_cap_reached`. The time counts from the first Play after the last stop, **pauses included**.

**Check first (read-only)**

Ask for `playback_status` and read `reason`:

| Reason or tool | Meaning |
|---|---|
| `playback_cap_reached` | The 4-hour cap. Nothing is broken |
| `pause_expired` | It was paused for more than 10 minutes |
| `playback_sleep_timer_get` shows a finished timer | A sleep timer ended the music |
| `schedule_list` shows a `stop_playback` rule | Quiet hours, if something calls `schedule_evaluate` |
| Anything else | Look it up in the [playback fault codes](guides/troubleshooting.md#playback-fault-codes) |

**Fix**

1. Turn the volume down, then press Play in Spotify. If nothing happens, press Pause, then Play.
2. That starts a new 4 hours. Nothing needs a restart.
3. Before a long party, press Stop and then Play at a moment that suits you.

After 4 hours, also check that the amplifiers are not hot, and give your ears a break.

**Do not**

- Look for a setting that extends the cap. There is none: no timer, scene, rule or measurement changes it.
- Script an automatic Play to get around it. The cap is there for the time when nobody is listening.
- Restart the service. It is not a fault.

More: [the play cap and quiet hours](guides/troubleshooting.md#loudness-quiet-hours-or-the-play-cap-surprise-you).

## 8. The AI agent does not see the tools

**Likely causes, in order**

1. The entry is in the wrong file, still has `<placeholders>`, or the client was not restarted.
2. SSH asks for a password or for a host key. The connection cannot answer.
3. The container name is wrong, or the dashboard is not running.
4. HTTP: the server is not started, the tunnel is missing, or the bearer token is wrong.
5. You connected the other server. There are two, with different tool names.

| Server | Start | HTTP endpoint |
|---|---|---|
| `garage-audio`: controls the running system | `sh scripts/dashboard-mcp` (stdio over SSH) | `http://127.0.0.1:8770/mcp` |
| `garage-audio-ops`: host details and planners | `python -m garage_audio.ops_mcp` (stdio) | `http://127.0.0.1:8766/mcp` |

**Check first (read-only)**

```sh
garage-audio mcp-config --client claude-code      # or claude-desktop, or cursor; prints an entry, writes no file
garage-audio mcp-config --client claude-code --transport http
ssh -T -o BatchMode=yes <user>@<audio-host> true  # must print nothing and exit with 0
```

**Fix**

1. **stdio (the default).** Merge the printed entry into your client's file. Set `GARAGE_HOST` to `<user>@<audio-host>`. For the full stack, add
   `--container garage-audio-next-dashboard` to the command. Restart the client.
2. **HTTP.** The server does not start without a bearer token, and a wrong token gets `401`. It listens on loopback, so use an SSH tunnel from
   another computer ([over HTTP](guides/mcp.md#over-http)).
3. **Ops server.** Copy a template from [`examples/mcp-clients/`](guides/mcp-client-setup.md#quickstart-by-client). They all use this server, with
   its own configuration.
4. **Verify.** Ask the agent to call `health_check`, or `get_ops_config` on the ops server. Look for the **tool call** in the client. An answer
   without a call proves nothing.

| You see | Meaning |
|---|---|
| `set GARAGE_HOST=<user>@<audio-host>` | The variable is missing in the entry |
| `application_unavailable` | MCP works, but the dashboard application or its token file does not |
| `host_service_required` | `logs_read` and `recovery_run` need the host's service manager, which the container cannot reach |
| `write_disabled` (ops server) | The switch is off. That is the read-only configuration at work |

More: [MCP client setup](guides/mcp-client-setup.md#troubleshooting) and
[dashboard MCP will not connect](guides/troubleshooting.md#dashboard-mcp-will-not-connect).

**Do not**

- Put a token in a prompt, an issue or a committed `.mcp.json`.
- Open the MCP port to the internet, or remove `BatchMode=yes`.
- Copy the dashboard's own token into a client.

## 9. Sweep or identify tone refused

**Likely causes, in order**

1. Music is playing or **paused**. A measurement never interrupts it.
2. The level is above the ceiling. No setting raises these:

   | Signal | Highest level |
   |---|---|
   | Measurement sweep or tone (`measurement_start`) | -12 dBFS |
   | Identify tone (`speaker_identify`) | -20 dBFS (default -30) |

3. The owner's policy switches measurements off, sets a lower ceiling, or cannot be read.
4. A bi-amp system has no accepted configuration, or its tweeter high-pass is missing or below the protection floor. The stack accepts 800 to
   8000 Hz. Your tweeter may need much more than 800 Hz.
5. The calibration file for this microphone orientation is missing.

**Check first (read-only)**

Read the error code of the refused call. Then ask for `measurement_status`, `playback_status`, `calibration_status` and `dsp_status`.

| Code | Do this |
|---|---|
| `stack_busy`, `playback_active`, `playback_paused` | Press **Stop**. Pause is not enough |
| `level_above_cap`, `safety_limit` | Use a lower level |
| `measurement_disabled`, `tuning_policy_invalid` | The owner checks the [tuning policy](operations/install.md#10b-tuning-policy) |
| `measurement_running`, `measurement_interval` | Wait, or stop the run with `measurement_abort` |
| `calibration_required` | Install the [calibration file](ops-mcp-measurement.md#umik-style-workflow-usb-calibrated-mic) |
| `speaker_layout_unconfigured` | Set up the crossover first: [bi-amp recipe](recipes/bi-amp.md) |
| `measurement_preempted_by_play` | Somebody pressed Play, which always wins. Stop, then repeat |

All codes are in [measurement refusals](guides/troubleshooting.md#tuning-approval-trial-and-measurement-refusals).

**The sweep ran, but its quality check failed?** That is not a refusal. Check your own numbers (offline):

```sh
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

**Fix a noisy sweep with time, not with level:** a quieter garage, a longer sweep, more averages, or the microphone closer. The
[sweep advisor](sweep-advisor.md#safety-rules) calculates this from Python. There is no command for it.

**No microphone path yet?** The [offline workflow](measurement-workflow.md) works with imported REW files. For live measurement, see
[Ops MCP measurement](ops-mcp-measurement.md#normal-journey).

**Do not**

- Play the sweep from another program to get past the ceiling. The stack's checks do not apply there.
- Lower the tweeter high-pass to get a sweep accepted.
- Turn the amplifier up instead. dBFS is not loudness, and the amplifier decides what reaches the tweeter.

## 10. Amplifier shuts down in summer heat

**Likely causes, in order**

1. The cabinet is closed, or the fans, vents or dust filter are blocked.
2. The garage is much hotter than the rack was planned for.
3. Amplifiers are stacked without space, or a class AB amplifier runs hot even at idle.
4. The system is played too loud for too long, or the speaker load is too low for the amplifier.

**Check first**

Switch the amplifier off and let it cool. Read a thermometer near the top of the rack, and look at the filter and fans. No MCP tool reads the
temperature of your amplifier. Then calculate (offline), with the hottest hour of the year:

```sh
python3 examples/rack-thermal/plan_garage_rack.py --list-presets
python3 examples/rack-thermal/plan_garage_rack.py --preset class-ab-summer --ambient-c 40
python3 -m garage_audio.thermal_compression_advisor --preset summer_garage_40c_sub_edm
```

The first two judge the **rack**. The third judges the **voice coil**: does the music get quieter because the driver is hot?

For your own devices, `garage-audio rack-thermal ventilation` takes a JSON object:

```sh
echo '{"devices": [{"kind": "amp_class_ab", "rated_output_w": 300}], "ambient_c": 38,
       "cabinet_width_mm": 600, "cabinet_height_mm": 900, "cabinet_depth_mm": 500,
       "intake_exhaust_layout": "active_exhaust", "fan_cfm": 60, "fan_count": 2,
       "dust_filter_class": "coarse_mesh"}' | garage-audio rack-thermal ventilation -
```

**Fix, in this order**

1. **Turn it down**, and take breaks.
2. **Clean the filter and free the vents**, with the rack unplugged.
3. **Move the air:** intake low, exhaust high, and a free rack unit above each class AB amplifier.
4. **Plan for 45 °C or less inside.** 50 °C is the hard ceiling of the advisor. If the data sheet says less, that counts.
5. **Derate for the heat.** If the thermal compression advisor recommends a trim and a lower limiter, use both. The trim cools; a limiter only
   cuts peaks.
6. **Still tripping when cool and quiet?** Check the speaker load: [amplifier matching](guides/amp-matching-and-speaker-load.md).

More: [amp rack guide](guides/amp-rack-thermal-and-power-guide.md), [rack thermal advisor](rack-thermal-advisor.md) and
[thermal compression advisor](thermal-compression-advisor.md).

**Do not**

- Defeat the thermal protection, or keep resetting it. An amplifier that shuts down needs air.
- Turn up when the music fades in the heat. That heats the coil further.
- Leave sawdust on warm gear. Heat and dust are a fire risk together.

## Still stuck: open an issue safely

1. Write the redacted diagnostics on the audio host. The command sends nothing:

   ```sh
   garage-audio support-bundle          # setup checks, status and the last recorded state
   garage-audio support-bundle --logs   # also the last 300 journal lines of the audio service
   ```

2. **Read the file before you attach it.** It masks a lot, but [not every name](guides/cli.md#support-bundle).
3. Remove what is left, also from screenshots and pasted logs:
   - [ ] tokens, passwords and keys
   - [ ] USB serial numbers
   - [ ] MAC addresses
   - [ ] IP addresses, on the LAN and public
   - [ ] host names and network names
   - [ ] user names, home directory paths and account names
4. Add the symptom number from this page, what you expected, what happened, and
   [the rest of the report](guides/troubleshooting.md#what-to-put-in-a-bug-report).

**Found a security problem?** Do not open an issue. Report it privately, as described in [SECURITY.md](../SECURITY.md#reporting-a-vulnerability).
