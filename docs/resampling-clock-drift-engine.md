# Resampling and clock drift engine

Music that plays fine for ten minutes and then clicks once, again and again at the same interval, is usually not a bad cable. It is two clocks. The
source (Spotify, AirPlay, an ALSA loopback) and the USB DAC each count samples with their own crystal, and no two crystals agree. The buffer
between them slowly runs empty or full, and then it clicks.

This engine calculates how fast that happens, which buffer settings of CamillaDSP prevent it, and what the resampler costs on your computer. The
code is in `garage_audio/resampling_clock_drift_engine.py` (standard library only).

It is read-only: it opens no device, uses no network, plays nothing and applies nothing. **It calculates from the values you type in; it measures
nothing.** CPU load, aliasing rejection, resampler latency and scheduling jitter are [model estimates](#model-and-limits).

## The short version

1. Leave `enable_rate_adjust` **on** whenever source and DAC have different clocks. That includes a loopback at the same nominal rate.
2. Put `target_level` in the middle of the buffer: `chunksize * queuelimit / 2`.
3. Use a `queuelimit` of 4. With 2 there is no room for a safe `target_level`.
4. Use an `adjust_period` of 1 s, unless the engine reports a different safe range.
5. Start with the `Balanced` profile. Change it only for a [reason](#pick-an-asyncsinc-profile).

## Quickstart

Run every command from the root of the checkout. The outputs are complete copies of real runs.

```sh
python3 -m garage_audio.resampling_clock_drift_engine --list-presets; echo "exit $?"
```

```text
Presets:
  pi4_spotify_44k1_to_48k_dac       Spotify at 44.1 kHz on a Pi 4 into a 48 kHz USB DAC
  n100_hires_96k_balanced           96 kHz source and DAC on an N100 mini PC
  high_drift_100ppm_loopback_guard  ALSA loopback and a DAC 100 ppm apart, with a ported box tuned to 30 Hz
  low_latency_video_sync_48k        small buffers for lip sync at 48 kHz on an N100
  unsafe_limiter                    REFUSED: a limiter ceiling of 0 dBFS
  invalid_zero_chunksize            REFUSED: a chunksize of 0
exit 0
```

Spotify delivers 44.1 kHz. Here it plays on a Raspberry Pi 4 into a DAC that runs at 48 kHz:

```sh
python3 -m garage_audio.resampling_clock_drift_engine --preset pi4_spotify_44k1_to_48k_dac; echo "exit $?"
```

```text
Resampling and clock drift: OK
  Rates          44100 Hz to 48000 Hz, 2 channels, pi4
  Clock drift    50 ppm = 2.4 samples/s at the DAC, 2.205 at the source
  Rate adjust    on; without it: underrun after 14.2 min if the DAC is faster, overrun after 14.2 min if slower
  Buffer         chunksize 1024 x queuelimit 4 = 4096 frames
  target_level   2048 frames; safe: 1226 to 2870 frames
  adjust_period  1 s; safe: 0.5 to 30 s
  Latency        chunk 21.33 + target 42.67 + resampler 2.00 = 66.00 ms
  AsyncSinc      taps  latency ms  rejection dB  CPU % (estimates)
    VeryFast       64        0.67            90    3.0
    Fast          128        1.33           110    5.5
  * Balanced      192        2.00           130   11.6
    Accurate      256        2.67           150   20.2
  DSP linter     pass: 0 violations, 0 warnings
CPU, aliasing rejection, resampler latency and scheduling jitter are model estimates, not measurements on the hardware.
Read-only: no sound was played and no setting was applied.
exit 0
```

The drift of 50 ppm is only 2.4 samples per second, but without rate adjustment it empties or fills the buffer in 14 minutes. The direction is not
known in advance, so the engine always judges both ends.

## Find out why it clicks

| What you hear | Likely cause | What to do |
|---|---|---|
| A click at a regular interval of minutes | Clock drift without rate adjustment | Turn `enable_rate_adjust` on. Compare the interval with `first_dropout_s` |
| Clicks at random, more of them under load | Late wake-ups of the computer | Raise `chunksize`, keep `target_level` in the middle |
| Clicks all the time | The computer cannot keep up, or the rates are wrong | Check the CPU load and the rates of both devices |
| No clicks, but the picture is ahead of the sound | Too much buffer | See [video](#video-and-low-latency) |

### A loopback without rate adjustment

A loopback at 48 kHz and a DAC at 48 kHz look synchronous. They are not: the loopback follows the clock of the computer. With 100 ppm between them:

```sh
python3 -m garage_audio.resampling_clock_drift_engine --preset high_drift_100ppm_loopback_guard --no-enable-rate-adjust; echo "exit $?"
```

```text
Resampling and clock drift: WARNING
  Rates          48000 Hz to 48000 Hz, 2 channels, pi5
  Clock drift    100 ppm = 4.8 samples/s at the DAC, 4.8 at the source
  Rate adjust    OFF; without it: underrun after 7.1 min if the DAC is faster, overrun after 7.1 min if slower
  Buffer         chunksize 1024 x queuelimit 4 = 4096 frames
  target_level   2048 frames; safe: 1164 to 2932 frames
  adjust_period  1 s; safe: 0.5 to 30 s
  Latency        chunk 21.33 + target 42.67 + resampler 2.00 = 66.00 ms
  AsyncSinc      taps  latency ms  rejection dB  CPU % (estimates)
    VeryFast       64        0.67            90    1.4
    Fast          128        1.33           110    2.4
  * Balanced      192        2.00           130    4.8
    Accurate      256        2.67           150    8.3
  DSP linter     pass: 0 violations, 0 warnings
Warnings:
  RATE_ADJUST_DISABLED: enable_rate_adjust is off although capture and playback are asynchronous: the buffer drifts to an underrun or overrun, the first one after 7.1 min at 100 ppm. Turn it on.
CPU, aliasing rejection, resampler latency and scheduling jitter are model estimates, not measurements on the hardware.
Read-only: no sound was played and no setting was applied.
exit 1
```

The exit status is 1: the configuration is valid and safe for the speakers, but it will click. Remove `--no-enable-rate-adjust` and the warning is
gone. If both devices have the same rate and you state 0 ppm, the engine takes them for synchronous. Do that only if they really share one clock.

To estimate your own drift, time the interval between two clicks with rate adjustment off. After a restart at the target level, the drift in ppm is
about `target_level / (seconds * rate) * 1000000`, if the buffer ran empty.

### A buffer that is too small

```sh
python3 -m garage_audio.resampling_clock_drift_engine --queuelimit 2 --target-level 1024; echo "exit $?"
```

```text
Resampling and clock drift: WARNING
  Rates          44100 Hz to 48000 Hz, 2 channels, pi4
  Clock drift    50 ppm = 2.4 samples/s at the DAC, 2.205 at the source
  Rate adjust    on; without it: underrun after 7.1 min if the DAC is faster, overrun after 7.1 min if slower
  Buffer         chunksize 1024 x queuelimit 2 = 2048 frames
  target_level   1024 frames; safe: none
  adjust_period  1 s; safe: none
  Latency        chunk 21.33 + target 21.33 + resampler 2.00 = 44.67 ms
  AsyncSinc      taps  latency ms  rejection dB  CPU % (estimates)
    VeryFast       64        0.67            90    3.0
    Fast          128        1.33           110    5.5
  * Balanced      192        2.00           130   11.6
    Accurate      256        2.67           150   20.2
  DSP linter     pass: 0 violations, 0 warnings
Warnings:
  NO_SAFE_TARGET_LEVEL: target_level has no safe value: the buffer of 2048 frames is too small for a reserve of 1226 frames at both ends. Raise queuelimit or shorten adjust_period.
CPU, aliasing rejection, resampler latency and scheduling jitter are model estimates, not measurements on the hardware.
Read-only: no sound was played and no setting was applied.
exit 1
```

One chunk, the jitter and the drift reserve have to fit on **both** sides of `target_level`. With two chunks they cannot.

## Pick an AsyncSinc profile

| Profile | Taps | Latency at 48 kHz | Rejection (estimate) | Use it for |
|---|---|---|---|---|
| `VeryFast` | 64 | 0.67 ms | 90 dB | A computer that is busy with other work |
| `Fast` | 128 | 1.33 ms | 110 dB | Video, or many channels on a Pi 4 |
| `Balanced` | 192 | 2.00 ms | 130 dB | Everything else. This project uses it for its own hardware output |
| `Accurate` | 256 | 2.67 ms | 150 dB | An N100 or a desktop with load to spare |

- **Pi 4:** stay with `Balanced` for stereo at 48 kHz. For many channels or high rates, look at the CPU column first and go down to `Fast`.
- **N100:** `Balanced` is cheap even at 96 kHz, and `Accurate` is affordable. Do not expect to hear the difference.

Stereo at 96 kHz on an N100:

```sh
python3 -m garage_audio.resampling_clock_drift_engine --preset n100_hires_96k_balanced; echo "exit $?"
```

```text
Resampling and clock drift: OK
  Rates          96000 Hz to 96000 Hz, 2 channels, n100
  Clock drift    20 ppm = 1.92 samples/s at the DAC, 1.92 at the source
  Rate adjust    on; without it: underrun after 35.6 min if the DAC is faster, overrun after 35.6 min if slower
  Buffer         chunksize 2048 x queuelimit 4 = 8192 frames
  target_level   4096 frames; safe: 2248 to 5944 frames
  adjust_period  1 s; safe: 0.5 to 30 s
  Latency        chunk 21.33 + target 42.67 + resampler 1.00 = 65.00 ms
  AsyncSinc      taps  latency ms  rejection dB  CPU % (estimates)
    VeryFast       64        0.33            90    1.6
    Fast          128        0.67           110    2.8
  * Balanced      192        1.00           130    5.9
    Accurate      256        1.33           150   10.2
  DSP linter     pass: 0 violations, 0 warnings
CPU, aliasing rejection, resampler latency and scheduling jitter are model estimates, not measurements on the hardware.
Read-only: no sound was played and no setting was applied.
exit 0
```

Eight channels at 192 kHz on a Pi 4 are too much:

```sh
python3 -m garage_audio.resampling_clock_drift_engine --channels 8 --playback-rate-hz 192000 --chunksize 4096 --target-level 8192; echo "exit $?"
```

```text
Resampling and clock drift: WARNING
  Rates          44100 Hz to 192000 Hz, 8 channels, pi4
  Clock drift    50 ppm = 9.6 samples/s at the DAC, 2.205 at the source
  Rate adjust    on; without it: underrun after 14.2 min if the DAC is faster, overrun after 14.2 min if slower
  Buffer         chunksize 4096 x queuelimit 4 = 16384 frames
  target_level   8192 frames; safe: 4903 to 11481 frames
  adjust_period  1 s; safe: 0.5 to 30 s
  Latency        chunk 21.33 + target 42.67 + resampler 0.50 = 64.50 ms
  AsyncSinc      taps  latency ms  rejection dB  CPU % (estimates)
    VeryFast       64        0.17            90   43.9
    Fast          128        0.33           110   83.2
  * Balanced      192        0.50           130  181.5
    Accurate      256        0.67           150  319.2
  DSP linter     pass: 0 violations, 0 warnings
Warnings:
  CPU_HIGH: The estimated load is 181.5 % of one core, above 50 %. Take a faster profile, a lower playback rate or fewer channels.
CPU, aliasing rejection, resampler latency and scheduling jitter are model estimates, not measurements on the hardware.
Read-only: no sound was played and no setting was applied.
exit 1
```

The profile changes the latency by at most 2 ms at 48 kHz. The buffer is far larger, so change the buffer if you need less delay.

## Video and low latency

```sh
python3 -m garage_audio.resampling_clock_drift_engine --preset low_latency_video_sync_48k; echo "exit $?"
```

```text
Resampling and clock drift: OK
  Rates          48000 Hz to 48000 Hz, 2 channels, n100
  Clock drift    20 ppm = 0.96 samples/s at the DAC, 0.96 at the source
  Rate adjust    on; without it: underrun after 8.9 min if the DAC is faster, overrun after 8.9 min if slower
  Buffer         chunksize 256 x queuelimit 4 = 1024 frames
  target_level   512 frames; safe: 356 to 668 frames
  adjust_period  1 s; safe: 0.5 to 30 s
  Latency        chunk 5.33 + target 10.67 + resampler 1.33 = 17.33 ms
  AsyncSinc      taps  latency ms  rejection dB  CPU % (estimates)
    VeryFast       64        0.67            90    1.1
  * Fast          128        1.33           110    1.8
    Balanced      192        2.00           130    3.3
    Accurate      256        2.67           150    5.5
  DSP linter     pass: 0 violations, 0 warnings
CPU, aliasing rejection, resampler latency and scheduling jitter are model estimates, not measurements on the hardware.
Read-only: no sound was played and no setting was applied.
exit 0
```

Small chunks leave less time for a late wake-up. Try this on an N100 or a desktop first. If it clicks, go back to a `chunksize` of 512 or 1024. More
about lip sync is in [AV lip sync and codec latency](guides/av-lipsync-and-codec-latency.md).

## Get the configuration

`--yaml` prints only the CamillaDSP configuration, so that you can save it. Warnings go to stderr.

```sh
python3 -m garage_audio.resampling_clock_drift_engine --preset low_latency_video_sync_48k --yaml; echo "exit $?"
```

```text
devices:
  samplerate: 48000
  capture_samplerate: 48000
  chunksize: 256
  queuelimit: 4
  target_level: 512
  adjust_period: 1.0
  enable_rate_adjust: true
  volume_limit: 0.0
  resampler:
    type: "AsyncSinc"
    profile: "Fast"
  capture:
    type: "Alsa"
    channels: 2
    format: "S32_LE"
    device: "hw:CHANGE_ME_CAPTURE"
  playback:
    type: "Alsa"
    channels: 2
    format: "S32_LE"
    device: "hw:CHANGE_ME_PLAYBACK"
filters:
  headroom:
    type: "Gain"
    parameters:
      gain: -3.0
  delay_1:
    type: "Delay"
    parameters:
      delay: 0.5
      unit: "ms"
  limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["headroom"]}
  - {"type": "Filter", "channels": [1], "names": ["delay_1"]}
  - {"type": "Filter", "channels": [0, 1], "names": ["limiter"]}
exit 0
```

Replace both `CHANGE_ME` devices, and check the file with `camilladsp --check` before you load it. Start with the amplifiers turned down. The
configuration always contains a gain of -3 dB, as headroom for the overshoot of the resampler and the filters. It has as many outputs as inputs and
**no crossover: do not connect it directly to a bare tweeter.**

## Safety bounds

All bounds are inclusive. A value outside is refused with exit status 2 and never clamped.

| Parameter | Allowed |
|---|---|
| `limiter_dbfs` | -12.0 to -0.1 dBFS. The limiter is the last step of every output |
| `peq_gains_db`, `shelf_gain_db` | -24 to 0 dB: EQ only cuts |
| `shelf_q` | 0.1 to 0.7071 |
| `delays_ms` | 0 to 20 ms, at most one per channel |
| `port_tuning_hz` | 10 to 100 Hz. It adds a subsonic high-pass on every output |
| `subsonic_hpf_hz` | At least max(18, 0.7 x port tuning), at most 100 Hz |
| `capture_rate_hz`, `playback_rate_hz` | 44100, 48000, 88200, 96000, 176400 or 192000 |
| `clock_drift_ppm` | 0, or 0.001 to 1000. It is a size without a sign |
| `channels` | 2 to 8 |
| `chunksize`, `queuelimit` | 16 to 65536 frames, 1 to 64 chunks |
| `target_level` | 1 to `chunksize * queuelimit` - 1 |
| `adjust_period_s` | 0.1 to 600 s |

```sh
python3 -m garage_audio.resampling_clock_drift_engine --preset unsafe_limiter; echo "exit $?"
```

```text
error: limiter_dbfs: must be a number from -12 to -0.1 dBFS
exit 2
```

```sh
python3 -m garage_audio.resampling_clock_drift_engine --preset invalid_zero_chunksize; echo "exit $?"
```

```text
error: chunksize: must be a whole number from 16 to 65536
exit 2
```

The gains of `--peq-gains-db` belong to 63, 125, 250, 500, 1000, 2000, 4000 and 8000 Hz, in this order and with a Q of 1. Write them with `=`, because
they start with a minus: `--peq-gains-db=-3,-2`. The shelf is a low shelf at 80 Hz, and is left out at 0 dB.

Every configuration is checked with the [DSP linter](dsp-linter.md), and the result is in the report.

### Exit status

| Status | Meaning |
|---|---|
| 0 | OK |
| 1 | Warnings: rate adjustment off, `target_level` or `adjust_period` outside the safe range, or a high CPU estimate |
| 2 | Refused, with the parameter named on stderr. With `--json` there is also a JSON object on stdout |

## From Python

```python
from garage_audio import resampling_clock_drift_engine as engine

report = engine.analyze(capture_rate_hz=44100, playback_rate_hz=48000, clock_drift_ppm=50)
report['without_rate_adjust']['first_dropout_s']    # 853.333333
report['safe_bounds']['target_level_min']           # 1226
```

`engine.DEFAULTS` has every parameter. A refused value raises `ResamplingClockDriftError`, a `ValueError` whose message starts with the parameter.
A time or a limit that does not exist is `None`, and `null` in the JSON.

## Model and limits

| Result | Formula |
|---|---|
| Drift | `rate * ppm / 1000000` samples per second, for each side at its own rate |
| Time to underrun | `target_level / drift` |
| Time to overrun | `(chunksize * queuelimit - target_level) / drift` |
| Reserve at each end | `chunksize + jitter + 4 * drift * adjust_period` |
| Safe `target_level` | From the reserve to the capacity minus the reserve |
| Safe `adjust_period` | From 0.5 s or 20 chunks, whichever is longer, until the reserve no longer fits; at most 30 s |
| Resampler latency | `taps / 2 / playback rate` |
| Total latency | `(chunksize + target_level + taps / 2) / playback rate` |

- **Jitter allowance:** 4 ms on `pi4`, 2.5 ms on `pi5`, 2 ms on `n100` and 1 ms on `x86_desktop`. These are assumptions, not measurements.
- **CPU** is the load of one core, with the constants of the [DSP pipeline budget engine](dsp-pipeline-budget-engine.md). From above 50 % on
  there is a warning. That page counts the full queue (`chunksize * queuelimit`) as latency, and this one the level that the buffer is held at.
- **Rejection** is a planning value for each profile name, not a specification of CamillaDSP.
- **Not included:** the device buffers of ALSA, the converters, the USB transfer, and the buffers of Spotify or AirPlay, which are much larger.
- A network dropout is not clock drift. No setting on this page repairs one.
