# Troubleshooting and diagnostics runbook

Find the symptom, run one check, fix the cause. The [diagnostics kit](../examples/diagnostics-kit/README.md) works on any computer with
Python 3.13 and a checkout of this repository: no audio hardware, no installation, no sound.

**What was tested:** the kit and its output below. The commands for a live host come from the source and the other guides; they were not run on
audio hardware for this page. For fault codes and recovery states, see [troubleshooting](guides/troubleshooting.md).

## Before you start

- **Turn the amplifier down.** Starting `garage-audio-network.service` can make sound, because Spotify may resume by itself
  ([startup sound risk](audio-recovery.md#startup-sound-risk-important-activation-prerequisite)).
- **Never widen a limit to make an error go away.** A refusal means that the protection worked.
- **Never defeat the mains safety ground**, not even for a test.
- Run the commands from the root of the checkout. Replace `<host>`, `<dac-card>` and every other `<...>` by your own value, and do not post
  your values in public.

## Quick symptom triage

| Symptom | Likely cause | First check | Details |
|---|---|---|---|
| No sound, or Spotify Connect plays silently | The capture did not connect, or the DAC is missing | `reason` in `audio.status` | [1](#1-no-sound-or-silent-spotify-connect) |
| ALSA device busy, or a sample-rate mismatch | Another program holds the DAC, or the rates differ | `sudo fuser -v /dev/snd/*` | [2](#2-alsa-device-busy-or-sample-rate-mismatch) |
| The linter rejects a CamillaDSP configuration | A boost, no limiter, or a missing high-pass | `doctor.py --config <config.yml>` | [3](#3-camilladsp-configuration-rejected) |
| Boomy bass, or a sub that bottoms out | A room mode, or no subsonic high-pass | `garage-audio room-modes analyze` | [4](#4-boomy-bass-or-a-sub-that-bottoms-out) |
| Harsh highs, or a speaker-safety refusal | Clipping, or a tweeter high-pass below 800 Hz | `doctor.py` with `--tweeter-channel` | [5](#5-harsh-highs-or-a-speaker-safety-refusal) |
| High latency or lip-sync drift | Buffers, a wireless link, or two clocks | `check_av_chain.py` | [6](#6-high-latency-or-lip-sync-drift) |
| The microphone calibration does not fit | The file is for another microphone or orientation | `mic_calibration_engine validate-cal` | [7](#7-measurement-microphone-calibration-mismatch) |
| `actual public receiver binary pin differs` | An update replaced the receiver binary | `sudo sha256sum <receiver-binary>` | [8](#8-receiver-sha-256-pin-mismatch-after-an-update) |
| Music stops after 4 hours | The play cap. Nothing is broken | `playback_cap_reached` | [9](#9-music-stops-after-4-hours) |

## Step-by-step checks

### 1. No sound or silent Spotify Connect

On the audio host. These only read:

```sh
ssh <user>@<host>
garage-audio doctor
systemctl status garage-audio-network.service --no-pager
journalctl -u garage-audio-network.service -n 200 --no-pager
sudo python3 -B -m garage_audio.audio_recovery status --root /var/lib/garage-audio-network
```

1. Work on the `[FAIL]` lines of `garage-audio doctor` first.
2. Read `reason` in `audio.status`, and look it up in the [playback fault codes](guides/troubleshooting.md#playback-fault-codes).
   `capture_connect_failed` is the [PipeWire socket race](guides/troubleshooting.md#the-pipewire-socket-permission-race).
3. No reason, and the status is `playing`? Check the amplifier, its input and the cables
   ([silent in the room](guides/troubleshooting.md#playing-according-to-software-silent-in-the-room)).
4. After a fault the worker never resumes by itself. Press Play again.

### 2. ALSA device busy or sample-rate mismatch

```sh
aplay -l                                            # is the DAC there, and what is its card name?
sudo fuser -v /dev/snd/*                            # who holds it?
cat /proc/asound/<dac-card>/pcm*p/sub*/hw_params    # the rate in use; "closed" means that nobody plays
```

- **Busy:** only CamillaDSP may hold the DAC. Stop any other player: it also bypasses the limiter.
- **Wrong rate:** `rate:` must match `devices.samplerate` of the configuration. Describe the chain, and the
  [sample rate advisor](sample-rate-advisor.md) names the conflict:

```sh
echo '{"source_rate_hz": 44100, "dac_rate_hz": 48000, "capture_type": "streamer", "source_format": "S16_LE", "playback_format": "S24_3_LE"}' | python3 -m garage_audio.sample_rate_advisor -
```

### 3. CamillaDSP configuration rejected

Audit the file. The outputs count from 0, and the tool cannot know what is connected to them, so **say what they feed**:

```sh
python3 examples/diagnostics-kit/doctor.py --config <config.yml>
python3 examples/diagnostics-kit/doctor.py --config <config.yml> --tweeter-channel 2 --tweeter-channel 3
python3 examples/diagnostics-kit/doctor.py --config <config.yml> --ported-sub-channel 2 --port-tuning-hz 32
```

Every violation has a `Why` and a `Fix`. `Not checked` means exactly that, not passed. The [DSP linter](dsp-linter.md)
(`garage-audio lint-dsp check`) does the same audit for JSON files. The kit adds the YAML reader, the explanations and the `[bounds]` findings.

### 4. Boomy bass or a sub that bottoms out

```sh
garage-audio room-modes analyze --length 6 --width 4 --height 3 --front-wall 0.6 --side-wall 1.0
```

- **Boomy:** move the sub or the seat first. Then cut the peak. Never fill the dip beside it: scenario `01` shows why.
- **Bottoms out:** turn it down now. A ported sub needs a subsonic high-pass at max(18 Hz, 0.7 x port tuning) or higher.
  The live worker does not know your port: its default for a sub is only 20 Hz, so set `sub_highpass_hz` in the owner's policy.

### 5. Harsh highs or a speaker-safety refusal

1. Turn it down. `output_clipped` in `audio.status` means digital clipping. An amplifier can also clip without it:
   use the [gain staging planner](gain-staging.md).
2. A bi-amp tweeter always needs a high-pass at 800 Hz or higher. Many need 2000 Hz or more: read the data sheet.
3. `safety_limit`, `out_of_range` or `tweeter protection missing` is a refusal, and nothing was applied. Correct the value; do not retry it.

### 6. High latency or lip-sync drift

```sh
python3 examples/latency-codec/check_av_chain.py --list-presets
python3 examples/latency-codec/check_av_chain.py --preset garage-tv-wired
```

- **A constant offset** comes from buffers, the codec or the link: see the [latency advisor](latency-codec-advisor.md).
- **An offset that grows** comes from two clocks: see [clock domains](sample-rate-advisor.md#clock-domains).
- Delays are never negative. If the picture is late, delay the sound. If the sound is late, shorten its chain or delay the picture.

### 7. Measurement microphone calibration mismatch

```sh
python3 -m garage_audio.mic_calibration_engine validate-cal --help
python3 -m garage_audio.mic_calibration_engine presets --preset umik1_90deg_room_sweep > my-chain.json
python3 -m garage_audio.mic_calibration_engine check-chain --input my-chain.json
```

Use the file for **your serial number** and orientation: `0deg` points at the speaker, `90deg` at the ceiling. Do not repair a broken file by
hand; download it again. Replace the preset values by yours ([check your own chain](mic-calibration-engine.md#check-your-own-chain)). The serial
number is often in the name and the first lines of the file: remove it before you post anything.

### 8. Receiver SHA-256 pin mismatch after an update

The stack compares the running Spotify receiver with `receiver_binary_sha256` in `/etc/garage-audio/audio-boot.json`. An update of Music
Assistant can replace that binary, and the pin then refuses it. That is on purpose.

```sh
sudo sha256sum <install-root>/state/ma/soloist/soloist
sudo grep receiver_binary_sha256 /etc/garage-audio/audio-boot.json
```

1. Find out **why** it changed. If you did not update anything, treat it as a security problem and do not change the pin.
2. If it was your update, put the new hash in the boot configuration ([its format](audio-boot.md)).
3. Turn the amplifier down, then start the owner once: `sudo systemctl restart garage-audio-network.service`.

`authorized actual receiver binary digest required` is another error: the pin is not 64 lowercase hex characters.

### 9. Music stops after 4 hours

`playback_cap_reached` is the fixed limit of 240 minutes. A pause does not extend it, and no timer, scene or tool can. Press Play to
start again.

## The hard speaker-protection bounds

Not every tool checks every bound, so do not take a pass of one for a pass of all:

| Bound | Why | Live system | `dsp_linter` | Diagnostics kit |
|---|---|---|---|---|
| **Limiter at -12 to -0.1 dBFS**, last on every output | Caps the peaks. It does not stop sustained power | Enforced | At most 0 dBFS | The full range |
| **EQ only cuts**, at most 0 dB | +6 dB takes four times the power | Enforced, each filter | The whole chain; a covered boost is a warning | Both |
| **Shelf Q at most 0.7071** | A steeper shelf overshoots beside its corner | Enforced | Only an overshoot above 0 dB | Enforced |
| **Bi-amp tweeter high-pass at 800 Hz or higher** | Bass destroys a tweeter in seconds | Enforced | On outputs you name | On outputs you name |
| **Delay of 0 to 20 ms** | Nothing can play before it arrives | Enforced | Negative fails; no maximum | The full range |
| **Ported sub high-pass at max(18.0, 0.7 x Fb) Hz** or higher | Below its tuning (Fb) the cone unloads | **Not checked**; 20 Hz by default | At 0.65 x Fb, on outputs you name | The full rule, on outputs you name |
| **Play cap of 240 minutes** | A forgotten system stops | Enforced | - | - |
| **`Restart=no`, terminal stops exit with 1** | A security or device fault needs a person, not a loop | Enforced | - | - |

The rule max(18.0, 0.7 x Fb) comes from `garage_audio/multisub_optimizer_engine.py`. Check the restart policy with
`systemctl show garage-audio-network.service -p Restart`, which should print `Restart=no`. Only exit 75, a temporary failure at the start,
is retried, and only with the [recovery drop-in](audio-recovery.md#why-systemd-restart-is-not-the-safety-net). Never add `Restart=always`.

Where each limit is enforced: [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

## Example transcripts

These are complete outputs. The three broken scenarios exit with 1, the others with 0.

```sh
python3 examples/diagnostics-kit/doctor.py --verify
```

```text
Garage Audio diagnostics kit: verify
  [OK] 01-boosted-eq-broken: FAIL, 3 violations, 2 warnings
  [OK] 01-boosted-eq-fixed: PASS, 0 violations, 0 warnings
  [OK] 02-unsafe-limiter-broken: FAIL, 3 violations, 0 warnings
  [OK] 02-unsafe-limiter-fixed: PASS, 0 violations, 0 warnings
  [OK] 03-biamp-tweeter-broken: FAIL, 5 violations, 2 warnings
  [OK] 03-biamp-tweeter-fixed: PASS, 0 violations, 0 warnings
All 3 broken fixtures were caught, and all 3 fixed fixtures passed.
```

### A boost in the EQ

```sh
python3 examples/diagnostics-kit/doctor.py --scenario 01-boosted-eq-broken
```

```text
Garage Audio diagnostics kit: 01-boosted-eq-broken
Verdict: FAIL (3 violations, 2 warnings)

1. [linter] Output 0: the chain reaches +6.00 dB at 45 Hz; the limit is 0 dB.
   [linter] Output 1: the chain reaches +6.00 dB at 45 Hz; the limit is 0 dB.
   Why: Gain, EQ, a mixer sum or a resonant filter lifts this output above 0 dB, or its level is unknown.
   Fix: Cut the peaks instead of boosting the dips, keep a shelf Q at 0.7071 or lower, and lower mixer sums.

2. [bounds] Filter bass_eq has a gain of +6 dB; the limit is 0 dB.
   Why: A filter has a positive gain. Garage Audio only cuts.
   Fix: Set its gain to 0 dB or lower. Do not fill a dip with EQ: move the speaker or the seat.

Warnings:
  - Output 0: Filter bass_eq boosts by 6.00 dB on its own.
  - Output 1: Filter bass_eq boosts by 6.00 dB on its own.

Not checked:
  - tweeter_highpass: No output was said to feed a tweeter alone.
  - subsonic_highpass: No output was said to feed a ported subwoofer.

Outputs:
  0: peak +6.00 dB, limiter -1 dBFS, no high-pass
  1: peak +6.00 dB, limiter -1 dBFS, no high-pass

Read-only: nothing was changed and no sound was played.
```

```sh
python3 examples/diagnostics-kit/doctor.py --scenario 01-boosted-eq-fixed
```

```text
Garage Audio diagnostics kit: 01-boosted-eq-fixed
Verdict: PASS (0 violations, 0 warnings)

Not checked:
  - tweeter_highpass: No output was said to feed a tweeter alone.
  - subsonic_highpass: No output was said to feed a ported subwoofer.

Outputs:
  0: peak +0.00 dB, limiter -1 dBFS, no high-pass
  1: peak +0.00 dB, limiter -1 dBFS, no high-pass

Read-only: nothing was changed and no sound was played.
```

### An unsafe limiter

```sh
python3 examples/diagnostics-kit/doctor.py --scenario 02-unsafe-limiter-broken
```

```text
Garage Audio diagnostics kit: 02-unsafe-limiter-broken
Verdict: FAIL (3 violations, 0 warnings)

1. [linter] Output 0: the limiter allows +3 dBFS.
   [linter] Output 1: the limiter allows +3 dBFS.
   [linter] Output 2 has no limiter.
   Why: Peaks can reach the amplifier without a safe ceiling.
   Fix: End every routed output with a Limiter; set clip_limit from -12 to -0.1 dBFS (default -1).

Not checked:
  - tweeter_highpass: No output was said to feed a tweeter alone.

Outputs:
  0: peak +0.00 dB, limiter 3 dBFS, high-pass 80 Hz
  1: peak +0.00 dB, limiter 3 dBFS, high-pass 80 Hz
  2 (ported_sub): peak -0.65 dB, no limiter, high-pass 25 Hz

Read-only: nothing was changed and no sound was played.
```

```sh
python3 examples/diagnostics-kit/doctor.py --scenario 02-unsafe-limiter-fixed
```

```text
Garage Audio diagnostics kit: 02-unsafe-limiter-fixed
Verdict: PASS (0 violations, 0 warnings)

Not checked:
  - tweeter_highpass: No output was said to feed a tweeter alone.

Outputs:
  0: peak +0.00 dB, limiter -1 dBFS, high-pass 80 Hz
  1: peak +0.00 dB, limiter -1 dBFS, high-pass 80 Hz
  2 (ported_sub): peak -0.65 dB, limiter -1 dBFS, high-pass 25 Hz

Read-only: nothing was changed and no sound was played.
```

### A tweeter without a high-pass

```sh
python3 examples/diagnostics-kit/doctor.py --scenario 03-biamp-tweeter-broken
```

```text
Garage Audio diagnostics kit: 03-biamp-tweeter-broken
Verdict: FAIL (5 violations, 2 warnings)

1. [linter] Output 0: the chain reaches +0.91 dB at 204.5 Hz; the limit is 0 dB.
   [linter] Output 1: the chain reaches +0.91 dB at 204.5 Hz; the limit is 0 dB.
   Why: Gain, EQ, a mixer sum or a resonant filter lifts this output above 0 dB, or its level is unknown.
   Fix: Cut the peaks instead of boosting the dips, keep a shelf Q at 0.7071 or lower, and lower mixer sums.

2. [linter] Output 2 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
   [linter] Output 3 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
   Why: Bass can reach a tweeter that hangs directly on an amplifier, and destroy it in seconds.
   Fix: Add a high-pass of 800 Hz or more after the mixer. Use the data sheet: many need 2000 Hz.

3. [bounds] Filter bass_shelf is a shelf with a Q of 1.2; the limit is 0.7071.
   Why: Above a Q of 0.7071 a shelf overshoots: even a cut gets a small boost beside its corner.
   Fix: Set the q of the shelf to 0.7071 or lower.

Warnings:
  - Output 0: Filter bass_shelf boosts by 0.91 dB on its own.
  - Output 1: Filter bass_shelf boosts by 0.91 dB on its own.

Not checked:
  - subsonic_highpass: No output was said to feed a ported subwoofer.

Outputs:
  0: peak +0.91 dB, limiter -1 dBFS, no high-pass
  1: peak +0.91 dB, limiter -1 dBFS, no high-pass
  2 (tweeter): peak -3.00 dB, limiter -1 dBFS, no high-pass
  3 (tweeter): peak -3.00 dB, limiter -1 dBFS, no high-pass

Read-only: nothing was changed and no sound was played.
```

```sh
python3 examples/diagnostics-kit/doctor.py --scenario 03-biamp-tweeter-fixed
```

```text
Garage Audio diagnostics kit: 03-biamp-tweeter-fixed
Verdict: PASS (0 violations, 0 warnings)

Not checked:
  - subsonic_highpass: No output was said to feed a ported subwoofer.

Outputs:
  0: peak -0.04 dB, limiter -1 dBFS, no high-pass
  1: peak -0.04 dB, limiter -1 dBFS, no high-pass
  2 (tweeter): peak -3.00 dB, limiter -1 dBFS, high-pass 2500 Hz
  3 (tweeter): peak -3.00 dB, limiter -1 dBFS, high-pass 2500 Hz

Read-only: nothing was changed and no sound was played.
```

### The JSON report

```sh
python3 examples/diagnostics-kit/doctor.py --scenario 02-unsafe-limiter-fixed --json
```

```json
{
  "schema": "garage-audio/diagnostics-kit-report",
  "schema_version": 1,
  "config": "02-unsafe-limiter-fixed",
  "verdict": "pass",
  "linter_verdict": "pass",
  "applied": false,
  "live_sound_changed": false,
  "roles": {
    "ported_sub_channels": [
      2
    ],
    "port_tuning_hz": 32.0
  },
  "violations": [],
  "warnings": [],
  "not_checked": [
    {
      "check": "tweeter_highpass",
      "message": "No output was said to feed a tweeter alone."
    }
  ],
  "outputs": [
    {
      "channel": 0,
      "role": null,
      "peak_gain_db": 0.0,
      "limiter_ceiling_db": -1.0,
      "highpass_hz": 80.0,
      "lowpass_hz": null,
      "delay_ms": 0.0
    },
    {
      "channel": 1,
      "role": null,
      "peak_gain_db": 0.0,
      "limiter_ceiling_db": -1.0,
      "highpass_hz": 80.0,
      "lowpass_hz": null,
      "delay_ms": 0.0
    },
    {
      "channel": 2,
      "role": "ported_sub",
      "peak_gain_db": -0.6525,
      "limiter_ceiling_db": -1.0,
      "highpass_hz": 25.0,
      "lowpass_hz": 80.0,
      "delay_ms": 0.0
    }
  ]
}
```

## Get help, and help others

1. **Run the kit.** `python3 examples/diagnostics-kit/doctor.py --verify` takes no hardware. If a line says `MISMATCH`, that is a bug worth
   reporting.
2. **Open an issue with the report.** Write it, read it, and attach it to a
   [new GitHub issue](https://github.com/blankenshipz/garage-audio/issues/new/choose):

   ```sh
   python3 examples/diagnostics-kit/doctor.py --config <config.yml> --json > report.json
   ```

   The report has no path, host name or user name of its own, and calls your file `custom config`. **It does quote the names of your
   filters and mixers**, so check those before you post. Do not attach the configuration unread: its device names can hold a serial number.
3. **Contribute a fixture.** Did you hit a failure that the kit does not have? Add a broken and a fixed file, as described in the
   [kit's README](../examples/diagnostics-kit/README.md#contribute-a-fixture), and open a
   [pull request](https://github.com/blankenshipz/garage-audio/pulls).

GitHub Discussions is disabled: questions go to issues too. For a security problem, do **not** open an issue; follow
[SECURITY.md](../SECURITY.md#reporting-a-vulnerability).
