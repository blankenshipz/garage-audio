# Loudness contour engine

At low volume the ear loses bass first, and some of the top. This engine calculates how much, from the equal-loudness contours of ISO 226:2003,
and restores the balance by cutting the midrange and treble. It never boosts the bass. The result is a CamillaDSP configuration with a limiter,
checked by the [DSP linter](dsp-linter.md). The code is
[garage_audio/loudness_contour_engine.py](../garage_audio/loudness_contour_engine.py), standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing. The levels are the ones you enter, not measured ones.

For the 2023 edition of the standard and a ladder of volume steps, see the [equal-loudness contour engine](equal-loudness-contour-engine.md).

## How it works

```mermaid
flowchart LR
    R["ISO 226 contour at the reference SPL"] --> D["Differential curve"]
    Q["ISO 226 contour at the quiet SPL"] --> D
    D --> N["Subtract the peak: strictly 0 dB or less"]
    N --> S["Scale down to the deepest allowed cut"]
    S --> F["Cut-only Highshelf and Peaking"]
    F --> L["Limiter, always last"]
```

### The equation

ISO 226:2003 gives the sound pressure level `L_p` at which a tone of frequency `f` is as loud as a 1 kHz tone of `L_N` dB:

```text
A_f = 4.47e-3 * (10^(0.025 * L_N) - 1.15) + (0.4 * 10^((T_f + L_U) / 10 - 9))^alpha_f
L_p = (10 / alpha_f) * log10(A_f) - L_U + 94
```

`alpha_f`, `L_U` and `T_f` come from table 1 of the standard, for 29 third-octave frequencies from 20 Hz to 12.5 kHz. Between them the engine
interpolates over the logarithm of the frequency. It accepts 20 to 90 phon and refuses everything else. The standard itself stops at 80 phon from
5 kHz up; the engine uses the same formula there up to 90 phon. At 1 kHz the rounded table gives `L_N` within 0.02 dB.

### From the contours to a cut

```text
delta(f)  = (L_p(f, listening) - listening) - (L_p(f, reference) - reference)
target(f) = delta(f) - max(delta)
```

`delta` is what a frequency needs more than 1 kHz. Its peak is at 20 Hz. With the peak subtracted, 20 Hz is at exactly 0 dB and everything else is
below it. If you listen at or above the reference level, the result is a flat bypass with the limiter. With `--require-compensation`, a listening
level above the reference is refused instead.

If the deepest cut is more than `--max-compensation-cut-db`, the whole curve is **scaled down in proportion**. It is not clamped: clamping would
flatten the midrange and leave the bass slope as steep as before.

### The filters

A Highshelf and a wide Peaking cut are fitted to the target with a deterministic search, so the same input always gives the same filters. The report
has the error of that fit at the 29 frequencies. The subsonic high-pass is not part of the fit. The shelf Q is at most 0.7071, because a shelf with
a higher Q overshoots and rises above 0 dB next to its slope.

## Why cut instead of boost

A receiver with a loudness button leaves the midrange alone and raises the bass. Music is often mastered close to full scale, so a bass boost of
10 dB runs out of digital headroom and clips. Here no frequency is ever louder than without the compensation, so the filters cannot cause clipping.

`headroom_preserved_db` is the highest minus the lowest value of the applied target. A receiver needs this much boost for the same tonal balance
if it leaves its most sensitive band, near 4 kHz, at 0 dB. In the evening preset that is 9.57 dB, or 9 times the power at 20 Hz.

Two limits of this:

- The cut also makes the system quieter. If you turn the volume up to get the midrange back, the bass rises with it, and the woofer and the amplifier
  work as hard as they would with a boost. What you keep is the ceiling: at full volume the bass is no louder than without compensation.
- The limiter caps the digital level. It does not know the excursion or the temperature of your woofer.

## Run it

Without a preset, the engine uses `evening_workbench_65db_cut_only`.

```console
$ python3 -m garage_audio.loudness_contour_engine --preset evening_workbench_65db_cut_only
evening_workbench_65db_cut_only: pass, cut_only, 65 dB against a reference of 82 dB
  Target     peak 0.0 dB, deepest cut -9.57 dB, -8.96 dB at 1 kHz
  Shelf      -6.71 dB at 88.8 Hz, Q 0.5
  Presence   -2.87 dB at 2355.4 Hz, Q 0.3
  Fit error  0.37 dB rms, 1.09 dB at most
  Headroom   9.57 dB preserved against a loudness boost
  Protection subsonic none, limiter -1 dBFS, at most 240 minutes
  DSP linter pass
Calculated from entered levels, not measured. Nothing was played or changed.
```

All presets at once. The three unsafe ones are there to show the refusals, so the exit status is still 0:

```console
$ python3 -m garage_audio.loudness_contour_engine --all-presets
pass     reference_82db_flat_bypass           flat_bypass, deepest cut 0.00 dB, limiter -1 dBFS
pass     evening_workbench_65db_cut_only      cut_only, deepest cut -9.57 dB, limiter -1 dBFS
pass     late_night_quiet_55db_deep_contour   cut_only, deepest cut -15.21 dB, limiter -1 dBFS
pass     background_podcast_68db_mild_warmth  cut_only, deepest cut -5.00 dB, limiter -1 dBFS
refused  unsafe_positive_bass_loudness_boost  allow_positive_boost: loudness compensation is cut-only: a bass or treble boost clips the amplifier and over-drives the woofer
refused  unsafe_shelf_q_overshoot             shelf_q: 1.2 is outside 0.3 to 0.7071
refused  unsafe_play_cap_over_240min          max_play_minutes: 480 is outside 1 to 240 minutes
```

Your own levels, on top of the default preset:

```console
$ python3 -m garage_audio.loudness_contour_engine --reference-spl-db 80 --listening-spl-db 60 --max-compensation-cut-db 8 --limiter-dbfs -3 --max-play-minutes 90
evening_workbench_65db_cut_only (changed): pass, cut_only, 60 dB against a reference of 80 dB
  Target     peak 0.0 dB, deepest cut -8.00 dB, -7.47 dB at 1 kHz, scaled to 71% of the contour
  Shelf      -5.60 dB at 88.1 Hz, Q 0.5
  Presence   -2.40 dB at 2361.8 Hz, Q 0.3
  Fit error  0.30 dB rms, 0.90 dB at most
  Headroom   8.00 dB preserved against a loudness boost
  Protection subsonic none, limiter -3 dBFS, at most 90 minutes
  DSP linter pass
Calculated from entered levels, not measured. Nothing was played or changed.
```

The configuration alone. Read it before you load it: the `Stdin` and `Stdout` devices are placeholders for your own.

```console
$ python3 -m garage_audio.loudness_contour_engine --preset late_night_quiet_55db_deep_contour --emit-yaml
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Stdin
    channels: 2
    format: F32_LE
  playback:
    type: Stdout
    channels: 2
    format: F32_LE
filters:
  subsonic_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 21.0
      q: 0.7071
  loudness_shelf:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 87.8
      gain: -10.66
      q: 0.5
  loudness_presence:
    type: Biquad
    parameters:
      type: Peaking
      freq: 2361.8
      gain: -4.56
      q: 0.3
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, loudness_shelf, loudness_presence, limiter]
```

`--json` prints the report with the whole target curve. `--list-presets` prints the names.

## Presets

| Preset | Reference and listening | Result |
| --- | --- | --- |
| `reference_82db_flat_bypass` | 82 and 82 dB | No filter but the limiter |
| `evening_workbench_65db_cut_only` | 82 and 65 dB | Up to 9.57 dB of cut in the midrange and treble |
| `late_night_quiet_55db_deep_contour` | 82 and 55 dB | Up to 15.21 dB of cut, a 21 Hz high-pass for a port tuned to 28 Hz, 120 minutes |
| `background_podcast_68db_mild_warmth` | 80 and 68 dB | Scaled down to 5 dB of cut, which leaves speech clear |
| `unsafe_positive_bass_loudness_boost` | 82 and 65 dB | Refused: asks for a boost |
| `unsafe_shelf_q_overshoot` | 82 and 65 dB | Refused: shelf Q of 1.2 |
| `unsafe_play_cap_over_240min` | 82 and 65 dB | Refused: 480 minutes |

## Safety invariants

A refusal prints the reason to stderr and exits with status 2. With `--json` it is also on stdout.

- No positive gain. `--allow-positive-boost` is always refused.
- Shelf Q from 0.3 to 0.7071.
- The limiter is always the last filter, from -12 to -0.1 dBFS. `--bypass-limiter` is always refused.
- Play time from 1 to 240 minutes. `--allow-exceed-play-cap` is always refused. The engine only reports the time: you or your player must stop.
- With `--fb-hz`, a subsonic high-pass at `max(18, 0.75 x Fb)` Hz or higher. Without a stated corner, it is placed at that floor.
- Levels from 20 to 90 dB. NaN, infinities, booleans and text are refused.
- Every configuration has passed the DSP linter with no violation and no warning.

```console
$ python3 -m garage_audio.loudness_contour_engine --allow-positive-boost
refused: allow_positive_boost: loudness compensation is cut-only: a bass or treble boost clips the amplifier and over-drives the woofer
```
