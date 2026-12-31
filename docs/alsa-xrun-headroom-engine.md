# ALSA XRUN headroom engine

Clicks, gaps, or music that drops out once an hour usually come from one of two things: the DSP missed a deadline, or two clocks
drifted apart until a buffer ran empty. This engine estimates both from your buffer settings, recommends `chunksize`, `queuelimit`
and `target_level`, and prints a CamillaDSP configuration that only cuts. The code is in
`garage_audio/alsa_xrun_headroom_engine.py` (standard library only).

It is read-only: it opens no audio device, plays nothing and applies nothing. The results are estimates from the numbers you type
in, not measurements of your host.

## What an XRUN is

| Kind | What happened | What you hear |
|---|---|---|
| **Underrun** (playback) | The DAC needed samples and the buffer was empty | A click, a gap or a short dropout |
| **Overrun** (capture) | New samples arrived and nobody had fetched the old ones | Lost audio, heard as a skip |

CamillaDSP 4.1 logs both as warnings and tries to recover. Look for these texts in its log:

```text
PB: Prepare playback after buffer underrun
PB: write underrun, trying to recover
Capture: read overrun, trying to recover
```

For a player that runs as a systemd service:

```sh
journalctl -u <player>.service --since today | grep -iE 'underrun|overrun|xrun'
```

The pattern over time tells you where to look:

| Pattern | Likely cause | First step |
|---|---|---|
| After a similar playing time in each session | Clock drift | [Rate adjust](#why-rate-adjust-prevents-late-dropouts) |
| Often, from the start, or when the host is busy | Missed deadlines | [Larger chunks](#choose-the-buffers), [real-time priority](#real-time-priority), fewer FIR taps |
| At random, with USB errors in `dmesg` | Cable, hub or power | Fix the USB connection; no buffer setting helps |

## Why rate adjust prevents late dropouts

A USB DAC in asynchronous mode runs from its own crystal. The capture side, such as an ALSA loopback or PipeWire, runs from another.
Both say 48000 Hz, but they differ by some parts per million (ppm).

Worked example, 50 ppm at 48 kHz:

```text
drift          = 48000 * 50 / 1000000 = 2.4 samples per second
margin         = max(chunksize 1024, target_level 2048) = 2048 frames
time to XRUN   = 2048 / 2.4 / 60 = 14.2 minutes
in 4 hours     = 2.4 * 240 * 60 = 34560 samples
```

The time depends on the difference between your two clocks. With the same 2048 frames, about 16 ppm gives the familiar dropout
**45 minutes** into a session: 2048 / (48000 * 15.8 / 1000000) / 60 = 45 minutes. A larger buffer only delays it.

`enable_rate_adjust: true` makes CamillaDSP watch the playback buffer and correct the capture rate slightly, so that the level stays
near `target_level`. The engine then reports no clock XRUN.

**The setting alone may not be enough.** CamillaDSP needs a way to apply the correction:

* The capture device has a tunable clock: ALSA Loopback or the USB Audio Gadget. Nothing else is needed.
* Any other capture device needs an asynchronous resampler (`AsyncSinc` or `AsyncPoly`) in the configuration. Without it, rate adjust
  has no effect and the drift remains. The engine cannot see your capture device, and its configuration has no resampler.

## Choose the buffers

| Host | `--host-cpu-tier` | Minimum chunksize, real-time priority | Without | `target_level` |
|---|---|---|---|---|
| Raspberry Pi and similar | `sbc_arm` | 1024 | 1024 | 2 x chunksize |
| N100 mini-PC | `mini_pc_n100` | 512 | 1024 | 2 x chunksize |
| Desktop | `desktop_x86` | 256 | 1024 | 2 x chunksize |

* **chunksize** is the deadline: 1024 frames at 48 kHz are 21.3 ms. If the estimated load is above 35 % of that, the engine doubles
  the minimum until the estimate fits. Long FIR filters are much cheaper with large chunks.
* **queuelimit** is recommended to be at least 4, the default of CamillaDSP.
* **target_level** is how much CamillaDSP tries to keep in the playback buffer. More is safer and adds delay. CamillaDSP 4.1 rejects
  more than `(4 + queuelimit) * chunksize` for ALSA playback.

The recommendation is the smallest sensible setting, not a goal. If a larger chunksize already works and the delay does not
bother you, keep it. For video, check the delay with the [latency and codec advisor](latency-codec-advisor.md).

## Real-time priority

With real-time priority (`SCHED_FIFO`) the audio thread runs before ordinary programs. Without it, the engine flags a period shorter
than 5 ms, and warns below 512 frames. How to allow it depends on how the player is started; a PAM limit does nothing for a system
service. See [real-time scheduling](LINUX_HOST_HARDENING_AND_AUDIO_TUNING.md#real-time-scheduling), including what not to change
for the Garage Audio containers. Real-time priority does not fix clock drift, or a load that is too high.

## Command line

Run every command from the root of the checkout. Without options you get the first preset:

```text
$ python3 -m garage_audio.alsa_xrun_headroom_engine
ALSA XRUN headroom: PASS
  Host            mini_pc_n100, real-time priority on
  Period          21.33 ms (1024 frames at 48000 Hz)
  Queue           85.33 ms, target level 42.67 ms
  Clock drift     2.40 samples/s, 17280 in 120 minutes
  Clock XRUN      none, rate adjust absorbs the drift
  CPU (estimate)  0.229 ms, 1.1 % of the period
  Recommended     chunksize 512, queuelimit 4, target_level 1024, enable_rate_adjust true
  DSP linter      pass
Flags:
  ALSA_BUFFER_HEADROOM_SAFE
  PLAY_CAP_4HR_COMPLIANT
```

Rate adjust off, in a 4-hour session:

```text
$ python3 -m garage_audio.alsa_xrun_headroom_engine --preset no_rate_adjust_50ppm_4hr_clock_xrun_warn
ALSA XRUN headroom: WARN
  Host            mini_pc_n100, real-time priority on
  Period          21.33 ms (1024 frames at 48000 Hz)
  Queue           85.33 ms, target level 42.67 ms
  Clock drift     2.40 samples/s, 34560 in 240 minutes
  Clock XRUN      in 14.2 minutes
  CPU (estimate)  0.229 ms, 1.1 % of the period
  Recommended     chunksize 512, queuelimit 4, target_level 1024, enable_rate_adjust true
  DSP linter      pass
Flags:
  CLOCK_DRIFT_XRUN_RISK
  PLAY_CAP_4HR_COMPLIANT
Note: Recommended buffer settings are used because of CLOCK_DRIFT_XRUN_RISK.
```

A small chunk and a long FIR filter on an ARM board:

```text
$ python3 -m garage_audio.alsa_xrun_headroom_engine --preset sbc_arm_tiny_128_chunk_65k_fir_cpu_xrun_warn
ALSA XRUN headroom: WARN
  Host            sbc_arm, real-time priority on
  Period          2.67 ms (128 frames at 48000 Hz)
  Queue           10.67 ms, target level 5.33 ms
  Clock drift     2.40 samples/s, 17280 in 120 minutes
  Clock XRUN      none, rate adjust absorbs the drift
  CPU (estimate)  1.171 ms, 43.9 % of the period
  Recommended     chunksize 2048, queuelimit 4, target_level 4096, enable_rate_adjust true
  DSP linter      pass
Flags:
  XRUN_CPU_BUDGET_RISK
  PLAY_CAP_4HR_COMPLIANT
Note: Recommended buffer settings are used because of XRUN_CPU_BUDGET_RISK.
```

Your own values override the preset. A refusal goes to stderr, with exit status 2:

```text
$ python3 -m garage_audio.alsa_xrun_headroom_engine --host-cpu-tier sbc_arm --chunksize 256 --no-rt-prio-enabled
ALSA XRUN headroom: WARN
  Host            sbc_arm, real-time priority off
  Period          5.33 ms (256 frames at 48000 Hz)
  Queue           21.33 ms, target level 42.67 ms
  Clock drift     2.40 samples/s, 17280 in 120 minutes
  Clock XRUN      none, rate adjust absorbs the drift
  CPU (estimate)  0.164 ms, 3.1 % of the period
  Recommended     chunksize 1024, queuelimit 4, target_level 2048, enable_rate_adjust true
  DSP linter      pass
Flags:
  ALSA_BUFFER_HEADROOM_SAFE
  NON_RT_TINY_CHUNK_WARN
  PLAY_CAP_4HR_COMPLIANT
Note: Recommended buffer settings are used because of NON_RT_TINY_CHUNK_WARN.
$ python3 -m garage_audio.alsa_xrun_headroom_engine --session-minutes 360
error: refused: session_minutes: is above the 4-hour play cap of 240 minutes
```

A configuration for a ported enclosure tuned to 32 Hz:

```text
$ python3 -m garage_audio.alsa_xrun_headroom_engine --preset desktop_x86_rt_512_low_latency_ported_safe --channel-count 2 --emit-yaml
# Offline proposal: replace both device placeholders, and check the channel order with the amplifiers off.
# Every output is full-range above the subsonic high-pass: there is no crossover for a bare tweeter.
# Rate adjust needs a capture device with a tunable clock (ALSA Loopback, USB gadget) or an async resampler.
title: "ALSA buffer headroom, cut-only"
devices:
  samplerate: 48000
  chunksize: 512
  queuelimit: 4
  target_level: 1024
  enable_rate_adjust: true
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  subsonic_highpass:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 24.0
      order: 4
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["subsonic_highpass", "output_limiter"]
```

`--json` prints everything, with the linter verdict, the configuration and its YAML text. `--help` lists all options.

### Presets

| Preset | Result |
|---|---|
| `mini_pc_48k_1024_rate_adjust_rock_solid` | `ALSA_BUFFER_HEADROOM_SAFE` |
| `no_rate_adjust_50ppm_4hr_clock_xrun_warn` | `CLOCK_DRIFT_XRUN_RISK` |
| `sbc_arm_tiny_128_chunk_65k_fir_cpu_xrun_warn` | `XRUN_CPU_BUDGET_RISK` |
| `desktop_x86_rt_512_low_latency_ported_safe` | `ALSA_BUFFER_HEADROOM_SAFE` |
| `unsafe_6hr_session_exceeds_play_cap` | Refused, exit status 2 |
| `unsafe_chunksize_16_too_small` | Refused, exit status 2 |

### Flags

| Flag | Meaning |
|---|---|
| `ALSA_BUFFER_HEADROOM_SAFE` | Neither of the two risks below |
| `CLOCK_DRIFT_XRUN_RISK` | Rate adjust is off and the margin is used up before the session ends |
| `XRUN_CPU_BUDGET_RISK` | More than 35 % of the period, or a period under 5 ms without real-time priority |
| `NON_RT_TINY_CHUNK_WARN` | Fewer than 512 frames without real-time priority |
| `PLAY_CAP_4HR_COMPLIANT` | The session is at most 240 minutes, true for every accepted input |

A warning still has exit status 0.

## The configuration

* It has your buffer settings. With a risk flag or `NON_RT_TINY_CHUNK_WARN` it has the recommended ones instead. A `target_level`
  that CamillaDSP rejects, or one below a chunk with rate adjust on, becomes 2 x chunksize. A `NOTE` names each change.
* Every output gets a subsonic high-pass and then the limiter, which is always last. No gain is above 0 dB.
* It must pass the [DSP linter](dsp-linter.md) without a violation or a warning, or it is not printed.
* Both devices are placeholders. Left and right alternate over the outputs.
* **It has no crossover**, so do not connect a bare tweeter to it. The filters counted by `--biquad-count` and `--fir-taps` are used
  for the CPU estimate only and are not in it.

## Safety bounds

Values outside these are refused:

| Value | Accepted |
|---|---|
| Session | Above 0 and up to 240 minutes, the 4-hour play cap |
| Sample rate | 44100, 48000, 88200, 96000 or 192000 Hz |
| `chunksize`, `queuelimit`, `target_level` | 64 to 16384, 1 to 16, 0 to 32768 |
| Clock drift | 0 to 500 ppm |
| Channels, biquads per channel, FIR taps per channel | 1 to 32, 0 to 256, 0 to 131072 |
| Limiter | -12 to -0.1 dBFS |
| Subsonic high-pass, ported | At least the higher of 18 Hz and 0.75 x the port tuning, which is required |
| Subsonic high-pass, sealed | 10 to 200 Hz, default 20 Hz |
| `--allow-xrun-unsafe-buffer` | Never |

The play cap is a check of the number you type in. The engine does not stop playback.

## Limits of the model

* The CPU costs are rough constants for one core, in the ratio 1 : 0.35 : 0.15 for the three hosts. They leave out resampling, wake-up
  time and other programs. The [DSP pipeline budget engine](dsp-pipeline-budget-engine.md) uses another model and gives other numbers.
* The clock margin is a simple rule. Whether the buffer runs empty or the delay grows depends on which clock is faster.
* The drift is a number you give. Crystals differ, and drift changes with temperature.

Confirm the result on the host: play for as long as a normal session, up to 4 hours, and check the log for XRUNs.
