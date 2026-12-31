# THD and clean SPL ceiling engine

How loud can a speaker play before it sounds bad? This engine answers that from a stepped measurement: total harmonic distortion (THD) per band and
power compression at rising levels. It finds the level at which the first limit is reached, names what limits, and calculates the CamillaDSP limiter
that keeps a full-scale signal below it. The code is in `garage_audio/thd_spl_ceiling_engine.py` (standard library only).

It is read-only: it plays nothing, opens no device, uses no network and applies nothing. The result is only as good as the measurement you enter.

## Why not guess the limiter

A limiter set by ear or from the watts on the box is usually wrong in one of two ways. Too high, and the woofer distorts long before it acts. Too
low, and you give away clean level. The knee is measurable: THD rises slowly with level and then quickly, and compression does the same as the voice
coil heats. The limiter belongs just below the first knee.

| Band | Range | Default limit | Bottleneck code |
|---|---|---|---|
| `sub_bass` | 20-80 Hz | 10 % THD | `LIMITING_BAND_SUB_THD` |
| `midbass` | 80-250 Hz | 3 % THD | `LIMITING_BAND_MIDBASS_THD` |
| `midrange` | 250-2000 Hz | 1.5 % THD | `LIMITING_BAND_MIDRANGE_THD` |
| `treble` | 2000-20000 Hz | 1 % THD | `LIMITING_BAND_TWEETER_THD` |
| compression | all | 2 dB | `POWER_COMPRESSION_KNEE` |

`HEADROOM_CLEAN` means that no limit was reached. The ceiling is then the highest step you measured, not the limit of the speaker.

## Quickstart

Run the commands from the root of the checkout. The outputs are complete and unchanged.

```sh
python3 -m garage_audio.thd_spl_ceiling_engine --list-presets
```

```text
Presets:
  bookshelf_6in_bass_thd_limited   6 inch bookshelf speaker, full range: the bass distorts first
  pa_12in_high_output_clean        12 inch PA speaker: clean up to the loudest step measured
  tweeter_harsh_compression_knee   small two-way with a harsh tweeter that also compresses early
  ported_15in_sub_30hz_thd_limit   ported 15 inch subwoofer: distortion below 30 Hz, near and under the port tuning
  unsafe_distortion_override       refused: asks to ignore the distortion limits
  unsafe_negative_thd              refused: a negative THD is no measurement
```

A small bookshelf speaker that plays the full range:

```sh
python3 -m garage_audio.thd_spl_ceiling_engine --preset bookshelf_6in_bass_thd_limited
```

```text
Clean SPL ceiling: bookshelf_6in_bass_thd_limited
  Clean SPL at 1 m   92.80 dB
  Clean SPL at seat  83.26 dB (3 m, room gain 0 dB)
  Bottleneck         LIMITING_BAND_SUB_THD
  Limiter            -11.21 dBFS (at most 92.79 dB SPL at 1 m)
  Limits:
    sub_bass        10 %   reached at 92.80 dB
    midbass          3 %   reached at 97.60 dB
    midrange       1.5 %   not reached
    treble           1 %   not reached
    compression      2 dB  reached at 99.60 dB
  High-pass at 80 Hz, with a subwoofer below it:
    Clean SPL at 1 m 97.60 dB, recovered +4.80 dB, then LIMITING_BAND_MIDBASS_THD
    Limiter -6.41 dBFS (at most 97.59 dB SPL at 1 m)
  CamillaDSP         as_measured, linter pass: 0 violations, 0 warnings
  Note: The gain of the high-pass is a prediction with sub_bass left out. Measure again with the high-pass to confirm it.
Read-only: nothing was played, opened or changed. Check the configuration before you load it.
```

At 92 dB the bass has 8.5 % THD and at 96 dB 16 %. The line between them reaches 10 % at 92 + 4 x 1.5 / 7.5 = 92.8 dB. Full scale would give 104 dB,
so the exact threshold is 92.8 - 104 = -11.2 dBFS. The recommendation is the next 0.01 dB strictly below it.

## Why a high-pass below 80 Hz adds clean level

For the same SPL, a cone has to move four times as far for every octave down. In a small speaker, the lowest octaves use up nearly all the excursion,
and that distortion also reaches the midbass. Send the range below 80 Hz to a subwoofer and the next limit counts instead: here the midbass at 97.6 dB,
**4.8 dB more clean level**.

This is a prediction: `sub_bass` is left out and the other bands stay as measured. Measure again with the high-pass in place, and enter the
new values as `offload_sub_bass_thd_pct`, one per step. If the tweeter or the coil limits, a high-pass recovers nothing, and the report says +0.00 dB.

The higher limiter is only safe together with the high-pass. So the configuration has both only if you ask for it with `--with-offload`:

```sh
python3 -m garage_audio.thd_spl_ceiling_engine --preset bookshelf_6in_bass_thd_limited --with-offload --emit-yaml
```

```yaml
# Clean SPL limiter from THD and compression measurements. Cut-only, not applied.
# Replace both device names, and set the format and the channels of your interface.
# Valid only for the amplifier gain of the measurement.
# Only with a subwoofer that plays below 80 Hz. Never remove the high-pass: the limiter relies on it.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  offload_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 80.0
      order: 4
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -6.41
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [offload_highpass, output_limiter]
```

## When 12 dB of limiter are not enough

The threshold never goes below -12 dBFS. If more is needed, a trim cuts the rest:

```sh
python3 -m garage_audio.thd_spl_ceiling_engine --preset tweeter_harsh_compression_knee --emit-yaml
```

```yaml
# Clean SPL limiter from THD and compression measurements. Cut-only, not applied.
# Replace both device names, and set the format and the channels of your interface.
# Valid only for the amplifier gain of the measurement.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  knee_limiter:
    type: Limiter
    parameters:
      clip_limit: -12.0
      soft_clip: false
  protective_trim:
    type: Gain
    parameters:
      gain: -2.13
      inverted: false
      mute: false
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -12.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [knee_limiter, protective_trim, output_limiter]
```

The order matters. A trim of -2.13 dB *before* a limiter at -12 dBFS would still let a loud signal out at -12 dBFS, above the knee. So the first
limiter holds the peaks at -12 dBFS, the trim takes them to -14.13 dBFS, and a second limiter stays last as a backstop. If you see such a trim, turning
down the gain of the amplifier and measuring again is the better cure.

## Your own measurement

1. Fix the gain of the amplifier, and do not touch it afterwards. Protect your ears. Start low, and stop when it sounds strained.
2. Measure THD per band at 1 m at five or more rising levels, close together near the knee.
3. Note the nominal level of each step: the SPL that the drive would give without compression. Note the loss against it as `compression_db`.
4. `spl_at_0dbfs_1m_db` is the nominal level of a full-scale sine. Calculate it from a quiet step and do not play it.

Save the values as JSON:

```json
{
  "spl_at_0dbfs_1m_db": 105,
  "listening_distance_m": 3,
  "room_gain_db": 2,
  "offload_highpass_hz": 80,
  "steps": [
    {"drive_dbfs": -25, "compression_db": 0.0, "thd_pct": {"sub_bass": 2.0, "midbass": 0.4, "midrange": 0.2, "treble": 0.1}},
    {"drive_dbfs": -15, "compression_db": 0.4, "thd_pct": {"sub_bass": 6.0, "midbass": 1.0, "midrange": 0.4, "treble": 0.3}},
    {"drive_dbfs": -8, "compression_db": 1.2, "thd_pct": {"sub_bass": 18.0, "midbass": 2.4, "midrange": 0.9, "treble": 0.6}}
  ]
}
```

Then run `python3 -m garage_audio.thd_spl_ceiling_engine --input my-speaker.json`. With `--preset` as well, your values replace those of the preset.

| Value | Meaning |
|---|---|
| `steps` | 2 to 64 steps, each with `spl_1m_db` or `drive_dbfs`, `thd_pct` and `compression_db`. The same bands in every step |
| `listening_distance_m`, `room_gain_db` | Clean SPL at the seat = clean SPL at 1 m - 20 log10(distance) + room gain. Default 1 m and 0 dB |
| `thd_limits_pct`, `compression_limit_db` | Stricter limits than the defaults |
| `offload_highpass_hz`, `offload_sub_bass_thd_pct`, `use_offload` | The high-pass, 80 to 100 Hz, THD measured with it, and whether the configuration has it |
| `protective_highpass_hz` | A subsonic high-pass, as for a ported box, 10 to 100 Hz. Replaced by the offload high-pass if that is used |
| `limiter_dbfs` | Your own limiter. It counts only if it is lower than the one needed |
| `trim_db`, `eq_filters` | Your cuts, added to the configuration but not counted as protection |
| `output_channels` | 1 to 8, default 2 |

`--json` prints the full report, with the configuration and the result of the [DSP linter](dsp-linter.md).

## Safety bounds

These are refused with exit status 2, and with `ThdSplCeilingError` from Python:

- `allow_distortion_override`, and limits looser than the defaults
- fewer than two steps, or levels that do not rise
- THD below 0 or above 100 %, negative compression, a distance of 0 or less
- any gain above 0 dB, a shelf with a Q above 0.7071, a limiter outside -12.0 to -0.1 dBFS
- NaN, infinities, texts as numbers, unknown bands, names or presets

```sh
python3 -m garage_audio.thd_spl_ceiling_engine --preset unsafe_distortion_override
```

```text
error: allow_distortion_override: is always refused, the limits protect the speaker
```

A limit reached is a result and no error: the exit status is 0. If a limit is exceeded at the lowest step already, the real ceiling is unknown. The
report says so and gives no limiter, and `--emit-yaml` is refused. Measure at lower levels.

Every configuration is checked by the linter and has to pass with no violation and no warning. The device names are placeholders.

## What it does not know

- The limiter clips, which distorts too. It is a backstop: set the volume so that music rarely reaches it.
- It holds peaks, not heat. For long sessions, see the [thermal compression advisor](thermal-compression-advisor.md).
- THD does not show port noise or the end of the excursion. See the [port velocity advisor](port-velocity-advisor.md) and the
  [driver excursion advisor](driver-excursion-advisor.md).
- The seat level is that of one speaker. The [speaker sensitivity and SPL planner](speaker-sensitivity-spl-planner.md) also covers the room and the
  amplifier power, and the [limiter advisor](limiter-advisor.md) limits from the ratings of amplifier and driver.
