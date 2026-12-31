# Winter, summer and the garage door: acoustic drift

A garage that was measured on a mild day with the door shut is a different room in January, in a heatwave or with the
door up. `garage_audio.environmental_acoustic_drift_engine` compares the conditions at calibration with those of now. It
reports what moved, and gives a cut-only CamillaDSP configuration for now. It is read-only, uses the standard library,
opens no device, file or network, plays nothing and applies nothing.

## What drifts, and why

| What | Why | How much |
|---|---|---|
| Speed of sound | warmer and more humid air is faster | about -5% at -10 °C and +4% at 42 °C, against 20 °C |
| Room modes | a mode is `n c / (2 L)`, so it moves with the speed | a 57 Hz mode falls to 54 Hz in a cold winter |
| Sub to mains alignment | the same path takes a different time | about 0.2 ms for 1.4 m of path difference |
| Treble | air absorbs differently at each temperature and humidity | up to about 1 dB at 20 kHz over 3 m |
| Modes along the length | an open door no longer reflects the bass | those modes get weaker, so their cuts are too deep |
| Hardware | cold stiffens the suspension; heat takes away thermal reserve | see [Cold and heat](#cold-and-heat) |

## The physics

- **Speed of sound**: `c = 331.3 * sqrt(1 + T / 273.15) * (1 + 0.0016 * h)` m/s, with `h` the molar concentration of
  water vapour in %. At 20 °C and 50% RH this gives 343.85 m/s; the familiar 343.2 m/s is for dry air.
- **Air absorption**: the pure-tone coefficient of ISO 9613-1, for 125 Hz to 20 kHz. The change is live minus
  calibration at `--listening-distance-m`, so a positive value means more loss now. A dull top end is never corrected
  with a boost.
- **Notches**: `f_new = f_cal * c_live / c_cal`. The bandwidth is that of the calibrated filter, `BW = f_cal / Q`. A
  notch is off its peak when the mode moved by more than `BW / 2`. Narrow filters fail first: at -5% that is every Q
  above about 10.
- **Alignment**: `delta = (sub path - main path) * (1 / c_live - 1 / c_cal) * 1000` ms. This is the change of the delay
  on the **mains**. If the subwoofer is the nearer one, it carries the delay instead and changes by `-delta`.
  `--delay-channel` overrides that choice. The result is kept within 0 to 20 ms, and the report says if that was needed.

The formulas for air are shared with the [environment advisor](environment-advisor.md), which covers condensation, dust
and warm-up in more detail.

## Examples

```console
$ python3 -m garage_audio.environmental_acoustic_drift_engine --list-presets
winter_cold_soak_closed    Unheated garage in winter, door closed
mild_baseline_closed       Same air as at calibration, door closed
summer_heatwave_closed     Heatwave, door closed
summer_door_open_workshop  Summer workshop, door open
unsafe_boost_eq            Refused: +4 dB of EQ
unsafe_negative_delay      Refused: a delay below 0 ms
unsafe_limiter             Refused: limiter above -0.1 dBFS
```

An unheated garage in winter. The narrow notch no longer covers its mode:

```console
$ python3 -m garage_audio.environmental_acoustic_drift_engine --preset winter_cold_soak_closed
Unheated garage in winter, door closed
Calibration: 20 C, 50% RH, door closed, c = 343.85 m/s
Live:        -8 C, 70% RH, door closed, c = 326.53 m/s
Speed of sound shift: -5.04%
Air absorption at 3 m (+ is more loss):
    125 Hz  0.00044 -> 0.00033 dB/m  change -0.000 dB
    250 Hz  0.00131 -> 0.00076 dB/m  change -0.002 dB
    500 Hz  0.00273 -> 0.00228 dB/m  change -0.001 dB
   1000 Hz  0.00466 -> 0.00795 dB/m  change +0.010 dB
   2000 Hz  0.00989 -> 0.02611 dB/m  change +0.049 dB
   4000 Hz  0.02967 -> 0.06383 dB/m  change +0.102 dB
   8000 Hz  0.10529 -> 0.10487 dB/m  change -0.001 dB
  16000 Hz  0.36454 -> 0.14924 dB/m  change -0.646 dB
  20000 Hz  0.52416 -> 0.17328 dB/m  change -1.053 dB
Room-mode notches:
  length  28.60 ->  27.16 Hz (-1.44, BW/2 2.38)  Q 6  -8 -> -8 dB
  length  57.30 ->  54.41 Hz (-2.88, BW/2 2.39)  Q 12  -6 -> -6 dB, OFF PEAK
  width   62.50 ->  59.35 Hz (-3.15, BW/2 6.25)  Q 5  -4 -> -4 dB
Alignment delay on the mains: 4.072 -> 4.288 ms (+0.216 ms)
Subsonic high-pass: 22.4 Hz
Limiter: -4 dBFS, last on every output (trim 1 dB)
Warning: -8 C is below 5 C: cold surrounds and spiders are stiff, so bass is weaker and the suspension is stressed.
Warning: The calibrated notch no longer covers its mode: 57.3 -> 54.41 Hz.
Advice: Warm up gently: play at a low level for 15 to 30 minutes before any loud bass, and do not turn the bass up to make up for the cold.
Advice: Use the retargeted notches, then confirm them with a measurement.
Cut-only: every gain is 0 dB or below and the limiter is last on every output. Nothing was applied; measure again before you rely on a retargeted notch.
```

The same system in summer with the door open:

```console
$ python3 -m garage_audio.environmental_acoustic_drift_engine --preset summer_door_open_workshop
Summer workshop, door open
Calibration: 20 C, 50% RH, door closed, c = 343.85 m/s
Live:        30 C, 60% RH, door open, c = 350.42 m/s
Speed of sound shift: +1.91%
Air absorption at 3 m (+ is more loss):
    125 Hz  0.00044 -> 0.00029 dB/m  change -0.000 dB
    250 Hz  0.00131 -> 0.00108 dB/m  change -0.001 dB
    500 Hz  0.00273 -> 0.00335 dB/m  change +0.002 dB
   1000 Hz  0.00466 -> 0.00729 dB/m  change +0.008 dB
   2000 Hz  0.00989 -> 0.01220 dB/m  change +0.007 dB
   4000 Hz  0.02967 -> 0.02353 dB/m  change -0.018 dB
   8000 Hz  0.10529 -> 0.06545 dB/m  change -0.119 dB
  16000 Hz  0.36454 -> 0.22820 dB/m  change -0.409 dB
  20000 Hz  0.52416 -> 0.34621 dB/m  change -0.534 dB
Room-mode notches:
  length  28.60 ->  29.15 Hz (+0.55, BW/2 2.38)  Q 6  -8 -> -4 dB, relaxed for the door
  length  57.30 ->  58.40 Hz (+1.10, BW/2 2.39)  Q 12  -6 -> -3 dB, relaxed for the door
  width   62.50 ->  63.69 Hz (+1.20, BW/2 6.25)  Q 5  -4 -> -4 dB
Shelf: Highshelf 8000 Hz, Q 0.6, -1.5 dB
Alignment delay on the mains: 4.072 -> 3.996 ms (-0.076 ms)
Subsonic high-pass: 22.83 Hz
Limiter: -3 dBFS, last on every output (trim 0 dB)
Warning: The door is open and was closed at calibration: the modes along the length differ.
Advice: Keep a separate measurement for each door position that you use often.
Cut-only: every gain is 0 dB or below and the limiter is last on every output. Nothing was applied; measure again before you rely on a retargeted notch.
```

Your own garage, with notches for the axial modes of a 6 x 5.5 x 2.6 m room and a subwoofer that is 2 m nearer than the
mains:

```console
$ python3 -m garage_audio.environmental_acoustic_drift_engine --live-temp-c 38 --live-rh-pct 40 --live-door half_open --room-m 6:5.5:2.6 --path-diff-m -2 --calibrated-delay-ms 5.8
custom
Calibration: 20 C, 50% RH, door closed, c = 343.85 m/s
Live:        38 C, 40% RH, door half_open, c = 355.07 m/s
Speed of sound shift: +3.27%
Air absorption at 3 m (+ is more loss):
    125 Hz  0.00044 -> 0.00034 dB/m  change -0.000 dB
    250 Hz  0.00131 -> 0.00128 dB/m  change -0.000 dB
    500 Hz  0.00273 -> 0.00404 dB/m  change +0.004 dB
   1000 Hz  0.00466 -> 0.00906 dB/m  change +0.013 dB
   2000 Hz  0.00989 -> 0.01509 dB/m  change +0.016 dB
   4000 Hz  0.02967 -> 0.02755 dB/m  change -0.006 dB
   8000 Hz  0.10529 -> 0.07252 dB/m  change -0.098 dB
  16000 Hz  0.36454 -> 0.24706 dB/m  change -0.352 dB
  20000 Hz  0.52416 -> 0.37391 dB/m  change -0.451 dB
Room-mode notches:
  length  28.65 ->  29.59 Hz (+0.94, BW/2 1.79)  Q 8  -6 -> -4.5 dB, relaxed for the door
  length  57.31 ->  59.18 Hz (+1.87, BW/2 3.58)  Q 8  -6 -> -4.5 dB, relaxed for the door
  width   31.26 ->  32.28 Hz (+1.02, BW/2 1.95)  Q 8  -6 -> -6 dB
  width   62.52 ->  64.56 Hz (+2.04, BW/2 3.91)  Q 8  -6 -> -6 dB
  height  66.12 ->  68.28 Hz (+2.16, BW/2 4.13)  Q 8  -6 -> -6 dB
  height 132.25 -> 136.57 Hz (+4.32, BW/2 8.27)  Q 8  -6 -> -6 dB
Alignment delay on the sub: 5.800 -> 5.616 ms (-0.184 ms)
Limiter: -4.6 dBFS, last on every output (trim 1.6 dB)
Warning: 38 C is above 35 C: the amplifier and the voice coils have less thermal reserve.
Warning: The door is half_open and was closed at calibration: the modes along the length differ.
Advice: Give the amplifier free air and pauses, and keep the lowered limiter while it is hot.
Advice: Keep a separate measurement for each door position that you use often.
Cut-only: every gain is 0 dB or below and the limiter is last on every output. Nothing was applied; measure again before you rely on a retargeted notch.
```

Unsafe input is refused with exit code 2, and with `--json` the error is JSON on stderr:

```console
$ python3 -m garage_audio.environmental_acoustic_drift_engine --preset unsafe_boost_eq
error: notches[0].gain_db: a boost is refused; use 0 dB or less
```

```console
$ python3 -m garage_audio.environmental_acoustic_drift_engine --preset unsafe_negative_delay --json
{"error": {"code": "out_of_range", "message": "calibrated_delay_ms: must be from 0 to 20"}}
```

The configuration alone:

```console
$ python3 -m garage_audio.environmental_acoustic_drift_engine --live-temp-c 0 --live-rh-pct 60 --notch 45:6:-6 --port-tuning-hz 30 --emit-yaml
# Made by garage_audio.environmental_acoustic_drift_engine. It was not applied.
# For 0 C, 60% RH, door closed. Replace both device names.
# Keep every gain at 0 dB or below and the limiter last. Start with the amplifiers turned down.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:PROGRAM_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 3
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  mode_1:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 43.38
      q: 6.0
      gain: -6.0
  main_highpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyHighpass"
      freq: 80.0
      order: 4
  sub_lowpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyLowpass"
      freq: 80.0
      order: 4
  subsonic:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 21.0
      order: 4
  alignment_delay:
    type: "Delay"
    parameters:
      delay: 0.0
      unit: "ms"
      subsample: true
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -4.0
      soft_clip: true
mixers:
  outputs:
    channels:
      in: 2
      out: 3
    labels: ["main_left", "main_right", "sub"]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: -6.03
          - channel: 1
            gain: -6.03
pipeline:
  - type: "Mixer"
    name: "outputs"
  - type: "Filter"
    channels: [0, 1]
    names: ["main_highpass", "mode_1", "alignment_delay", "output_limiter"]
  - type: "Filter"
    channels: [2]
    names: ["subsonic", "sub_lowpass", "mode_1", "output_limiter"]
```

`--json` prints the whole report. `--all` runs every preset and checks that the unsafe ones are refused.

## Inputs

- **Calibration**: `--cal-temp-c`, `--cal-rh-pct`, `--cal-pressure-kpa` and `--cal-door`. The defaults are 20 °C, 50%,
  101.325 kPa and `closed`. Use the values of the day you measured.
- **Now**: `--live-temp-c` and `--live-rh-pct` are required; `--live-pressure-kpa` and `--live-door` are optional.
- **Notches**: repeat `--notch HZ:Q:DB[:AXIS]` with the filters you calibrated. The axis is `length` (default, towards
  the door), `width` or `height`. Or give `--room-m L:W:H` for the first two axial modes of each axis from 20 Hz, with
  `--room-q` and `--room-gain-db`. These are calculated, not measured, so check them first.
- **Paths**: `--sub-distance-m` with `--main-distance-m`, or `--path-diff-m`. Give the delay in use as
  `--calibrated-delay-ms`: with the default of 0 the result holds only the change.
- **Subwoofer**: `--crossover-hz` (default 80) and, for a ported one, `--port-tuning-hz`.

Options go on top of a preset. The configuration has two mains and one subwoofer, with the same cuts on all three.

## Garage door

`half_open` multiplies the depth of a cut by 0.75 and `open` by 0.5. This applies only to cuts along the length with a Q
of 2 or more. Other cuts stay, because the side walls and the ceiling are still there. If the door was already
open at calibration, the cut was measured that way and is not relaxed again. Closing it never makes a cut deeper.

The factors are rules of thumb. If you often play with the door open, measure that state and keep it separately.

## Cold and heat

- **Below 5 °C** the surrounds and spiders are stiff. The limiter goes down by 1 dB. Warm up at a low level for 15 to 30
  minutes, and do not turn the bass up to make up for the cold.
- **Above 35 °C** the amplifier and voice coils have less thermal reserve. The limiter goes down by 1 dB just above
  35 °C, rising to 3 dB at 45 °C. A limiter does not replace ventilation, pauses or the data sheet.

## Safety bounds

| Item | Bound |
|---|---|
| EQ and shelf gain | -24 to 0 dB; a boost is refused |
| Shelf Q | 0.7071 or less |
| Delay | 0 to 20 ms; a calibrated delay outside is refused, a drifted one is clamped |
| Limiter | always present and last on every output, -12.0 to -0.1 dBFS (default -3), also after a trim |
| Subsonic high-pass | 4th-order Butterworth, at least max(18 Hz, 0.7 Fb); added with `--port-tuning-hz` or `--subsonic-hz` |
| Temperature, humidity, pressure | -10 to 45 °C, 15 to 95% RH, 60 to 110 kPa |

The tuning of a port follows the speed of sound too, so the subsonic filter is raised when the live tuning is higher.
A `--subsonic-hz` below the bound is refused. Every configuration must pass the [DSP linter](dsp-linter.md) without
violations or warnings, or it is not printed. Replace both device placeholders and start with the amplifiers turned down.

The model takes the air as uniform. Near an open door it is not, so measure again before you rely on a narrow notch.

Exit codes: 0 is success, 2 is refused or invalid input.
