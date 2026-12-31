# Troubleshooting and first-run runbook

It is day 1, and something is wrong. Or nothing is, and you want to be sure before you turn the volume up. Start with the 60-second check,
then go to your symptom.

```sh
python3 examples/first-run-kit/first_run_check.py --scenario healthy_2_1_usb_dac
```

The kit needs Python 3.13 and a checkout of this repository. It needs no audio hardware, and it plays, writes and sends nothing. **It judges the
values in a JSON file and does not look at your host.** A `READY TO PLAY` is about those values, not about your cables.

**What was tested:** the kit, and its output on this page. The commands for a live host come from the source and the other guides. They were not
run on audio hardware for this page.

| Symptom | Go to |
|---|---|
| I see Spotify Connect, why is there no sound? | [1](#1-i-see-spotify-connect-why-is-there-no-sound) |
| My garage sounds harsh or boomy, or changes when the door opens | [2](#2-my-garage-sounds-harsh-boomy-or-changes-when-the-door-opens) |
| How do I run my first safe UMIK-1 sweep? | [3](#3-how-do-i-run-my-first-safe-umik-1-sweep-without-damaging-speakers) |
| How do I connect Claude Desktop, Cursor or another MCP client? | [4](#4-how-do-i-connect-claude-desktop-cursor-or-an-mcp-client-in-3-minutes) |
| Why did `dsp_linter` reject my CamillaDSP YAML? | [5](#5-why-did-dsp_linter-reject-my-camilladsp-yaml) |
| How do I recover after a bad configuration or upgrade? | [6](#6-how-do-i-recover-or-roll-back-after-a-bad-config-or-upgrade) |
| How do I handle late nights and loud tools? | [7](#7-how-do-i-handle-late-night-listening-and-loud-workshop-tools-safely) |
| Show me the kit | [Live walkthrough](#live-walkthrough) |

## Before you touch anything

- **Turn the amplifier down.** Starting the service can make sound, because Spotify may resume by itself.
- **Never widen a limit to make an error go away.** A refusal means that the protection worked.
- **Never add `Restart=always`** to the service, and do not start its containers by hand.
- Replace every `<...>` by your own value, and do not post your values in public.

## 1. "I see Spotify Connect, why is there no sound?"

Being visible in Spotify proves only that the receiver is on the network. On the audio host, these commands only read:

```sh
ssh <user>@<host>
garage-audio doctor
systemctl status garage-audio-network.service --no-pager
journalctl -u garage-audio-network.service -n 200 --no-pager
```

Work through the list in this order:

- [ ] **Did the 4-hour cap stop it?** `playback_cap_reached` is the fixed limit of 240 minutes. Nothing is broken: **press Play to start again.** A
      pause does not extend the cap, and no timer, scene or tool can. Kit code: `PLAY_CAP_EXCEEDED`.
- [ ] **Is the DAC there?** `aplay -l` lists the cards. The index can change when you move a USB cable, so compare the card *name* with
      `identity.alsa_card` in `/etc/garage-audio/docker-device.json`. Kit code: `DAC_CARD_INVALID`.
- [ ] **Do the output channels fit?** `capabilities.channels` in `docker-device.json` must be what the DAC has, and `outputs` must name jacks that are
      connected. **`outputs` counts from 1. CamillaDSP and this kit count from 0.** Kit codes: `DAC_CHANNEL_MISMATCH`,
      `DAC_CHANNEL_OUT_OF_RANGE`. See the [DAC routing guide](guides/dac-channel-mapping-and-routing-guide.md).
- [ ] **Does the receiver pin match?** An update can replace the receiver binary. The stack then refuses it (`actual public receiver binary pin
      differs`), and the service stops with exit status 1. Kit code: `RECEIVER_PIN_MISMATCH`.

  ```sh
  sudo sha256sum <install-root>/state/ma/soloist/soloist
  sudo grep receiver_binary_sha256 /etc/garage-audio/audio-boot.json
  ```

  Find out **why** it changed before you change the pin. If you did not update anything, treat it as a security problem. The
  [diagnostics runbook](TROUBLESHOOTING_AND_DIAGNOSTICS.md#8-receiver-sha-256-pin-mismatch-after-an-update) has the steps.
- [ ] **Is something muted or limited very low?** Check the mute and the volume of the player and the DAC. A limiter does not mute, but at -12 dBFS
      the peaks stay quiet. Correct the level elsewhere, and never remove the limiter. Kit codes: `LIMITER_MISSING`, `LIMITER_OUT_OF_RANGE`.
- [ ] **Does the software say `playing`?** Then check the amplifier, its input and the cables.

**Why does it stay stopped?** The base unit has `Restart=no`. A security, device or policy fault is terminal: the service exits with 1 and waits for a
person. Fix the cause, turn the amplifier down, and start it once. The reasons are in [audio recovery](audio-recovery.md).

Still silent? Follow the [decision tree](TROUBLESHOOTING_DECISION_TREE.md) or the
[diagnostics and recovery playbook](DIAGNOSTICS_AND_RECOVERY_PLAYBOOK.md).

## 2. "My garage sounds harsh, boomy, or changes when the door opens"

Bare concrete and a steel door reflect almost everything, so most of what you hear is the room. **Move first, treat second, equalize last.**

| You hear | Likely cause | Do this first | Then |
|---|---|---|---|
| Harsh, glassy, blurred voices | Early reflections from the floor, walls and door | Aim the speakers at the seat, and put a rug or absorber at the reflection points | [Early reflections](early-reflection-comb-filter-engine.md) |
| One bass note booms | A room mode | Move the sub or the seat | [Bass traps](bass-trap-advisor.md), then a narrow **cut** at the peak |
| One bass note is missing | A cancellation | Move the sub or the seat. **Never boost it:** that costs headroom and hardly helps | [Treatment guide](DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md) |
| Different with the door open | The door was a wall, and now it is a hole | Measure both states | [Open door advisor](open-door-advisor.md) |

- **Only cut.** Every EQ filter stays at 0 dB or less. Thin foam does nothing for bass.
- **Keep two profiles, door closed and door open.** The modes and the level change with the door, so a correction for one state is wrong for the
  other. With the door open the neighbors hear more bass too: see
  [neighbor noise and the open door](guides/neighbor-noise-and-open-door.md).
- Keep absorbers away from heaters, sparks and exhausts, and use fire-rated material.

## 3. "How do I run my first safe UMIK-1 sweep without damaging speakers?"

| Signal | Hard ceiling | A good start |
|---|---|---|
| Sweep or measuring tone | **-12 dBFS** | -18 dBFS or lower, then louder in small steps |
| Tone that identifies a speaker | **-20 dBFS** | -30 dBFS |

The policy of the owner can only lower the sweep ceiling. Without a policy file it is -18 dBFS. See the
[speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

1. **Check the protection first.** Run the kit on your values. In a bi-amp system no tweeter plays without its high-pass, and a ported sub needs its
   subsonic high-pass.
2. **Turn the amplifier down.** Wear hearing protection if you stay in the room.
3. **Point the UMIK-1 straight up at the ceiling (90 degrees)** for a whole-room measurement, and load its **90-degree** file. To measure one speaker on
   axis, point it at the speaker and load the 0-degree file. Use the files for your own serial number.
4. **Read the header of the calibration file.** The orientation in it must be the one you use. A wrong file bends the treble.
5. **Identify every speaker quietly**, one at a time. Stop if the wrong one plays.
6. **Sweep quietly**, look for clipping and for a clear distance to the noise, and only then go up. Stop at the first rattle or strain.
7. **Verify the headroom before you apply filters.** The whole chain must stay at 0 dB or less at every frequency. The [DSP linter](dsp-linter.md)
   calculates that.
8. **Measure again** at the same place with the filters on.

The full procedure: [microphone calibration and sweep guide](guides/measurement-mic-calibration-and-sweep-guide.md).

## 4. "How do I connect Claude Desktop, Cursor, or an MCP client in 3 minutes?"

Three minutes is realistic if the project and its dependencies are already installed. Otherwise do the
[installation](guides/mcp-client-setup.md#prerequisites) first.

| Server | Tools | Use it for |
|---|---|---|
| **Ops MCP** (`garage-audio-ops`) | 197 tools, 136 read-only | **Start here.** Planners, checks, measurement and DSP. It can run read-only |
| **Garage Audio MCP** (`garage-audio`) | 116 tools | Playing music and controlling the running system. It has no read-only mode |
| **Remote MCP** | 3 tools | A connector for hosted clients. [Source only, not activated](remote-mcp.md) |

1. Write a configuration with `allow_write`, `allow_playback` and `allow_measure` set to `false`. **All three default to `true`.**
   [Copy it from here](guides/mcp-client-setup.md#2-write-a-read-only-configuration).
2. Copy the [template for your client](../examples/mcp-client-configs/README.md) and replace the placeholders. Never commit a token.
3. Restart the client, and ask it:

   > Call `get_ops_config` on garage-audio-ops and tell me `allow_write`, `allow_playback` and `allow_measure`.

   Expect three times `false`, and look for the tool call. An answer without one proves nothing.

For a server on another computer, use the [agent and MCP quickstart](AI_AGENT_AND_MCP_QUICKSTART.md). All tools are listed in
[the ops MCP reference](ops-mcp.md). To check the totals against the code (the read-only number is not part of this check):

```sh
python3 scripts/check-mcp-docs.py
```

```text
Garage Audio MCP: 116 tools in the code, 116 documented
Ops MCP: 197 tools in the code, 197 documented
Remote MCP: 3 tools in the code, 3 documented
```

## 5. "Why did dsp_linter reject my CamillaDSP YAML?"

`garage-audio lint-dsp check` reads JSON. For a YAML file, use the [diagnostics kit](../examples/diagnostics-kit/README.md), which calls the same linter.
The outputs count from 0. **Say what they feed**, because no tool can know it:

```sh
python3 examples/diagnostics-kit/doctor.py --config <config.yml> --tweeter-channel 0 --tweeter-channel 1
python3 examples/diagnostics-kit/doctor.py --config <config.yml> --ported-sub-channel 2 --port-tuning-hz 32
```

This table decodes every hard limit. **The linter is wider than some of them, so a pass of the linter is not a pass of all.** The first-run kit applies
the full limit.

| Hard limit | Kit code | What `dsp_linter` does | Why | Fix |
|---|---|---|---|---|
| **Peaking EQ and shelves only cut**, at most 0 dB | `EQ_BOOST` | Fails if the whole chain goes above 0 dB. A boost that the headroom covers is a warning | +6 dB takes four times the power | Remove the boost, and cut the peak beside the dip |
| **Shelf Q at most 0.7071** | `SHELF_Q_TOO_HIGH` | Sees only an overshoot above 0 dB | A steeper shelf overshoots beside its corner | Lower the Q |
| **Bi-amp tweeter high-pass**, always, at 800 Hz or higher | `TWEETER_HPF_MISSING`, `TWEETER_HPF_TOO_LOW` | Fails, on the outputs that you name | Bass destroys a tweeter in seconds | Use the frequency in the data sheet, often 2000 Hz or more |
| **Sub delay of 0 to 20 ms** | `DELAY_NEGATIVE`, `DELAY_TOO_LONG` | Fails a negative delay. It has no 20 ms limit | Nothing can play before it arrives | Delay the other speakers instead |
| **Limiter from -12.0 to -0.1 dBFS**, last on every output | `LIMITER_MISSING`, `LIMITER_OUT_OF_RANGE` | Fails a missing one, or a ceiling above 0 dBFS | Caps the peaks. It does not stop sustained power | Start at -1.0 dBFS |
| **Ported sub high-pass at max(18.0, 0.75 x Fb) Hz** or higher | `SUBSONIC_HPF_TOO_LOW` | Fails below 0.65 x Fb, on the outputs that you name | Below the port tuning (Fb) nothing holds the cone back | For Fb = 32 Hz: 24 Hz or higher |

**About the subsonic limit:** the tools use different shares of Fb. The [agent policy engine](agent-policy-engine.md) and this kit use max(18.0, 0.75 x Fb),
the strictest one. The diagnostics kit uses max(18.0, 0.7 x Fb), and the linter 0.65 x Fb. A value that passes here passes there too.

The other kit codes are not about the DSP file: `RECEIVER_PIN_MISMATCH`, `PLAY_CAP_EXCEEDED`, `DAC_CARD_INVALID`, `DAC_CHANNEL_MISMATCH` and
`DAC_CHANNEL_OUT_OF_RANGE` belong to [symptom 1](#1-i-see-spotify-connect-why-is-there-no-sound).

## 6. "How do I recover or roll back after a bad config or upgrade?"

**A bad DSP setting:** turn it down, and go back to the last saved DSP backup or profile ([DSP backups](ops-mcp.md#dsp-backups-and-rollback)).

**A bad upgrade** is easy to undo only if you prepared it:

- [ ] **Before:** make a backup and verify it. The archive leaves out Music Assistant's accounts and queues, so
      [copy the other parts too](DEPLOYMENT_OPERATIONS_RUNBOOK.md#2-stop-then-make-a-timestamped-backup).

  ```sh
  garage-audio backup --state <install-root>/state/dashboard/data --output <BACKUP_DIR>
  garage-audio backup verify <BACKUP_DIR>/garage-audio-backup-<UTC>.tar.gz
  ```

- [ ] **Before:** copy [`ROLLBACK.example.md`](../examples/deploy/ROLLBACK.example.md) to `<BACKUP_DIR>/ROLLBACK.md` and fill it in: both releases,
      their images and their hashes.
- [ ] **Preserve the host pins**, with their contents, owner and mode:

  | File | Owner, mode | What it pins |
  |---|---|---|
  | `/etc/garage-audio/audio-boot.json` | root, **0600** | Release inputs, images and the receiver SHA-256. It changes with a release, so keep the old one |
  | `/etc/garage-audio/docker-device.json` | root, **0444** | The one DAC that may be opened, and which output feeds which speaker. An upgrade normally leaves it alone |

- [ ] **To roll back:** turn the amplifier down and follow *your* `ROLLBACK.md`: stop, put the old boot configuration, unit and helper back, check, and
      start **once**.
- [ ] **If the wiring or the output order changed, do not just copy the old `docker-device.json` back.** A wrong order can send bass to a tweeter.
- [ ] Do not prune images until the new release has survived a reboot and some days of use.

The steps in detail are in the [deployment and operations runbook](DEPLOYMENT_OPERATIONS_RUNBOOK.md#safe-upgrade-and-rollback). The
[Docker rollback contract](docker-rollback.md) says what a rollback has to prove.

## 7. "How do I handle late-night listening and loud workshop tools safely?"

**Late at night**

- **Compensate by cutting.** Quiet music sounds thin because the ear loses bass first. The
  [low-volume guide](guides/low-volume-loudness-compensation-guide.md) lowers the mids and leaves the bass alone. Turn the volume down
  *before* you remove those filters.
- **Skip that if a neighbor or a sleeping child is the problem.** Bass is what goes through a wall or a door. Lower the sub instead.
- **Set quiet hours** with a volume ceiling. The rules do nothing by themselves: something has to call `schedule_evaluate` with `apply: true`
  regularly. See [quiet hours](playback-schedules.md).

**With loud tools**

- **Never turn the music up over a power tool.** The levels add up in your ears, and the music stays loud when the tool stops.
- **Pause the music, wear hearing protection, and work.** You also have to hear the machine, and other people.
- The tool and the music are one daily dose. The [hearing safety advisor](hearing-safety-advisor.md) adds them up. It is an estimate, not a
  measurement.

## Live walkthrough

Run these from the root of the checkout. The outputs are complete unless a command cuts them.

### List the scenarios

```sh
python3 examples/first-run-kit/first_run_check.py --list
```

```text
healthy_2_1_usb_dac
    Healthy 2.1 system with a sealed sub on a 4-channel USB DAC.
broken_no_sound_pin_mismatch_and_4hr_cap
    Visible in Spotify, but silent: receiver pin, 4-hour cap and DAC channels.
broken_boosted_eq_and_missing_limiter
    A +4 dB boost, a shelf that is too steep, and no limiter.
broken_biamp_missing_tweeter_hpf_and_ported_subsonic
    Bi-amp with a ported sub: both high-passes too low, and a negative delay.
```

### A healthy system

```sh
python3 examples/first-run-kit/first_run_check.py --scenario healthy_2_1_usb_dac
```

```text
Garage Audio first-run check: healthy_2_1_usb_dac
Healthy 2.1 system with a sealed sub on a 4-channel USB DAC.

[PASS] Receiver binary matches its SHA-256 pin
[PASS] The DAC has an ALSA card index
[PASS] Configured channels and roles fit the DAC
[PASS] Every mapped channel exists on the DAC
[PASS] Play cap of 240 minutes not reached
[PASS] A limiter protects the outputs
[PASS] Limiter ceiling is -12.0 to -0.1 dBFS
[SKIP] Bi-amp tweeters have a high-pass
[SKIP] Tweeter high-pass is at 800 Hz or higher
[SKIP] Ported sub high-pass is at max(18.0, 0.75 x Fb) or higher
[PASS] EQ only cuts (0 dB or less)
[PASS] Shelf Q is 0.7071 or lower
[PASS] Sub delay is not negative
[PASS] Sub delay is 20 ms or less

READY TO PLAY
```

`SKIP` means that the check does not apply: this system has no bi-amped tweeter and no ported sub. It does not mean that something passed.

### A dangerous one

```sh
python3 examples/first-run-kit/first_run_check.py --scenario broken_biamp_missing_tweeter_hpf_and_ported_subsonic
```

```text
Garage Audio first-run check: broken_biamp_missing_tweeter_hpf_and_ported_subsonic
Bi-amp with a ported sub: both high-passes too low, and a negative delay.

[PASS] Receiver binary matches its SHA-256 pin
[PASS] The DAC has an ALSA card index
[PASS] Configured channels and roles fit the DAC
[PASS] Every mapped channel exists on the DAC
[PASS] Play cap of 240 minutes not reached
[PASS] A limiter protects the outputs
[PASS] Limiter ceiling is -12.0 to -0.1 dBFS
[PASS] Bi-amp tweeters have a high-pass
[FAIL] Tweeter high-pass is at 800 Hz or higher
       TWEETER_HPF_TOO_LOW (critical): The high-pass is at 500 Hz.
[FAIL] Ported sub high-pass is at max(18.0, 0.75 x Fb) or higher
       SUBSONIC_HPF_TOO_LOW (critical): The high-pass is at 12 Hz; a port tuned to 32 Hz needs 24 Hz.
[PASS] EQ only cuts (0 dB or less)
[PASS] Shelf Q is 0.7071 or lower
[FAIL] Sub delay is not negative
       DELAY_NEGATIVE (medium): The sub delay is -3 ms.
[PASS] Sub delay is 20 ms or less

Fix these, most dangerous first:
1. TWEETER_HPF_TOO_LOW
   1.1 Turn the tweeter amplifier off now.
   1.2 Raise the high-pass to the frequency in the data sheet. 800 Hz is the floor; many tweeters need 2000 Hz or more.
2. SUBSONIC_HPF_TOO_LOW
   2.1 Turn the sub down: below its port tuning (Fb) nothing holds the cone back.
   2.2 Set the subsonic high-pass to max(18.0, 0.75 x Fb) Hz or higher.
3. DELAY_NEGATIVE
   3.1 Set the sub delay to 0 ms: nothing can play before it arrives.
   3.2 If the sub is late, delay the other speakers by that amount instead, then measure again.

NOT READY: 3 problems
```

### A corrected starter configuration

`--emit-yaml` prints a CamillaDSP configuration with every problem corrected. The script has `dsp_linter` check it, and prints nothing unless there are
0 violations and 0 warnings. Here are the first lines:

```sh
python3 examples/first-run-kit/first_run_check.py --scenario broken_boosted_eq_and_missing_limiter --emit-yaml | head -n 14
```

```text
# Garage Audio first-run starter: broken_boosted_eq_and_missing_limiter
# Outputs from 0: 0 left, 1 right
# dsp_linter: 0 violations, 0 warnings
# Changed: bass_fill: boost of +4 dB removed
# Changed: treble_tame: shelf Q 1.1 lowered to 0.7071
# Changed: limiter set to -1.0 dBFS
# Replace both device placeholders. Start with the amplifier turned down.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
```

- It is for **a CamillaDSP of your own**. The Docker stack builds its configuration itself and does not load this file. It also has no layout with more
  than four outputs, so the five-output bi-amp example is not for it.
- Replace both device placeholders, and check `format` against your DAC.
- A missing or refused tweeter high-pass becomes 2000 Hz. **Your data sheet decides**, not this value.
- A limiter below -1 dBFS stays where it is. Every other one becomes -1.0 dBFS.
- **The linter cannot see your wiring.** Prove every jack before you connect a tweeter.

### Check your own values

Copy one object out of [`sample_scenarios.json`](../examples/first-run-kit/sample_scenarios.json), change its values, and pass the file. The fields are
explained at the top of [`first_run_check.py`](../examples/first-run-kit/first_run_check.py).

```sh
python3 examples/first-run-kit/first_run_check.py --input <my-setup.json>
python3 examples/first-run-kit/first_run_check.py --input <my-setup.json> --json
```

| Exit status | Meaning |
|---|---|
| 0 | Every check that applies passed |
| 1 | At least one check failed. This is about the setup, also with `--emit-yaml`, whose output is already corrected |
| 2 | Wrong argument, unknown scenario, invalid JSON or value, or no starter configuration is possible |

## Help the next garage

1. **Run the 60-second check** on your own values.
2. **Share your garage.** The room, the speakers, what went wrong and what fixed it: open a
   [GitHub issue](https://github.com/blankenshipz/garage-audio/issues).
3. **Send a troubleshooting recipe.** A new scenario with its symptom and fix makes a good first
   [pull request](https://github.com/blankenshipz/garage-audio/pulls). [CONTRIBUTING.md](../CONTRIBUTING.md) says how, and the
   [troubleshooting bundles](../examples/troubleshooting-bundles/README.md) are examples to start from.

Remove hostnames, addresses, serial numbers, hashes and tokens before you post anything.
