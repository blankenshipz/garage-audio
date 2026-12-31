# Multi-mic spatial averaging and modal-variance EQ engine

This engine takes the measured curves of 2 to 12 microphone positions, averages them, and sorts every room anomaly into "safe to cut", "leave alone"
or "never boost". It then designs **cuts only** for the peaks that all positions share, predicts the result, and writes a CamillaDSP
configuration that the [DSP linter](dsp-linter.md) has checked. The code is `garage_audio/multi_mic_spatial_averaging_engine.py`, standard library and
this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Why one microphone spot is not enough

Concrete floors and block walls reflect nearly all the bass, and a steel door or a car reflects the rest of the range. So the sound at one spot is the
direct sound plus many strong reflections, and two different things look the same in a single curve:

- **A room mode** is a resonance of the whole garage. Near its frequency most positions are too loud. A cut helps all of them.
- **Local interference** is two paths that add or cancel at one spot. Half a metre further the peak can be a dip. An EQ made for the first spot
  makes the second one worse.

Several positions tell them apart: a mode has a low spread between the positions, interference a high one. A dip in the average is a third case.
There the sound cancels, and a boost raises the direct sound and its reflection alike, so the hole stays while the amplifier and the cone work harder.

For the physics, see [room modes and standing waves](guides/room-modes-and-standing-waves-guide.md) and
[SBIR and workbench reflections](guides/sbir-and-workbench-reflection-guide.md).

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_mic_spatial_averaging_engine --preset two_car_garage_6pos_modal_peaks
```

```text
two_car_garage_6pos_modal_peaks: pass, 6 positions
  Target level 80.01 dB (median_200_to_2000_hz)
  Range Hz          center  deviation  sigma  spread  class
    37.75 - 53.39      44.9       +8.3    0.7     2.8  GLOBAL_MODE_CUT_SAFE
       80 - 100.79     89.8       +6.4    0.8     2.7  GLOBAL_MODE_CUT_SAFE
  Cuts:
       44.9 Hz  Q 4      -8.3 dB
       89.8 Hz  Q 5.6    -6.0 dB
      95.14 Hz  Q 10     -1.0 dB
  RMS error of the average  1.81 -> 0.34 dB
  Highest cut-safe excess   8.34 -> 0.93 dB
    workbench            RMS 1.97 -> 0.54 dB
    car_bay_left         RMS 1.92 -> 0.52 dB
    car_bay_right        RMS 1.73 -> 0.45 dB
    center_floor         RMS 1.46 -> 0.48 dB
    lounge_chair         RMS 1.71 -> 0.40 dB
    garage_door          RMS 2.09 -> 0.55 dB
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The six positions agree within 3 dB at both modes, so both are cut. The other presets show the cases that must not be equalized:

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_mic_spatial_averaging_engine --preset workbench_vs_bay_high_variance
```

```text
workbench_vs_bay_high_variance: warn, 4 positions
  Target level 80.02 dB (median_200_to_2000_hz)
  Range Hz          center  deviation  sigma  spread  class
     44.9 - 56.57      50.4       +6.0    0.5     1.6  GLOBAL_MODE_CUT_SAFE
   151.02 - 179.59      160       +4.0    5.5    16.9  LOCAL_INTERFERENCE_DO_NOT_EQ
   403.17 - 427.15   427.15       +2.4    5.4    13.2  LOCAL_INTERFERENCE_DO_NOT_EQ
  Cuts:
       50.4 Hz  Q 4      -6.0 dB
  RMS error of the average  1.19 -> 0.65 dB
  Highest cut-safe excess   6.04 -> 0.70 dB
    workbench            RMS 2.06 -> 1.78 dB
    car_bay              RMS 1.58 -> 1.38 dB
    center_floor         RMS 1.42 -> 0.89 dB
    lounge_chair         RMS 1.76 -> 1.44 dB
  WARN: 151.02 to 179.59 Hz: LOCAL_INTERFERENCE_DO_NOT_EQ. Do not use a narrow PEQ here: the positions disagree, so fixing one seat degrades the other garage zones. Treat the reflection, or move the speaker or the seat.
  WARN: 403.17 to 427.15 Hz: LOCAL_INTERFERENCE_DO_NOT_EQ. Do not use a narrow PEQ here: the positions disagree, so fixing one seat degrades the other garage zones. Treat the reflection, or move the speaker or the seat.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_mic_spatial_averaging_engine --preset deep_sub_null_never_boost
```

```text
deep_sub_null_never_boost: warn, 4 positions
  Target level 80.00 dB (median_200_to_2000_hz)
  Range Hz          center  deviation  sigma  spread  class
    31.75 - 40        35.64       +5.3    0.5     1.3  GLOBAL_MODE_CUT_SAFE
     50.4 - 50.4       50.4       -3.2    0.7     1.7  NEUTRAL_NO_ACTION
    53.39 - 75.51      63.5      -11.2    1.8     6.3  SPATIAL_NULL_NEVER_BOOST
  Cuts:
      35.64 Hz  Q 8      -5.3 dB
  RMS error of the average  2.30 -> 2.17 dB
  Highest cut-safe excess   5.35 -> 2.28 dB
    workbench            RMS 2.62 -> 2.53 dB
    car_bay              RMS 2.19 -> 2.02 dB
    center_floor         RMS 3.00 -> 2.89 dB
    lounge_chair         RMS 1.86 -> 1.72 dB
  WARN: 53.39 to 75.51 Hz: SPATIAL_NULL_NEVER_BOOST. Never boost (0.0 dB allowed): the sound cancels here, and more power only costs headroom and excursion. Move the speaker or the sub, or use more than one sub.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The last one asks for a boost, and is refused:

<!-- exit 2 -->
```sh
python3 -m garage_audio.multi_mic_spatial_averaging_engine --preset unsafe_allow_boost_null
```

```text
error: allow_boost: boosting is never allowed. A null is a cancellation: more power adds excursion and heat, not level. Move the speaker or the sub instead.
```

| Option | What it does |
|---|---|
| `--preset NAME` | Analyse a built-in garage |
| `--input PATH` | Analyse a JSON file of at most 2 MB |
| `--list-presets` | List the presets |
| `--json` | Print the whole report, with every curve, the lint result and the YAML |
| `--emit-yaml` | Print only the CamillaDSP configuration; not together with `--json` |

Exit status: **0** for a finished analysis, also one with warnings; **2** for unsafe or unusable input, an unknown preset or a wrong option. A refusal
never prints a configuration.

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_mic_spatial_averaging_engine --preset two_car_garage_6pos_modal_peaks --emit-yaml
```

```text
# Cut-only spatial-average EQ: two_car_garage_6pos_modal_peaks
# Outputs: 0 left, 1 right
# Replace both device names, and set the format and channel counts of your interface.
# Never boost, and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  mode_cut_1: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 44.9, "q": 4.0, "gain": -8.3}}
  mode_cut_2: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 89.8, "q": 5.6, "gain": -6.0}}
  mode_cut_3: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 95.14, "q": 10.0, "gain": -1.0}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["mode_cut_1", "mode_cut_2", "mode_cut_3", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["mode_cut_1", "mode_cut_2", "mode_cut_3", "limiter"]}
```

## Measure your garage

1. Use one calibrated microphone, one sweep level and one speaker setup for all positions. See the
   [measurement guide](DIY_ACOUSTIC_MEASUREMENT_GUIDE.md) and [microphone calibration](mic-calibration-engine.md).
2. Measure 4 to 8 positions at ear height where people really are: workbench, car bay, center of the floor, lounge chair. Two positions are accepted,
   but say little about the variance.
3. Export every curve on the same frequency grid, with even steps over log frequency, such as 1/12 octave. The RMS error counts every point the same, so a linear
   grid would weigh the treble too much.
4. For the **Moving Mic Method (MMM)**, give each slow pass through a zone as its own position. One MMM average of the whole garage is a good
   average, but its variance is lost, so the engine cannot use it alone.

```json
{
  "name": "my garage",
  "positions": [
    {"name": "workbench",
     "frequencies_hz": [31.5, 40, 50, 63, 80, 100, 200, 500, 1000, 2000],
     "magnitude_db": [80, 83, 87, 82, 80, 79, 80, 80, 81, 80]},
    {"name": "car_bay",
     "frequencies_hz": [31.5, 40, 50, 63, 80, 100, 200, 500, 1000, 2000],
     "magnitude_db": [79, 82, 86, 82, 81, 80, 80, 81, 80, 79]}
  ],
  "max_filters": 4,
  "max_cut_db": -9.0,
  "limiter_dbfs": -1.0
}
```

This grid is short to be readable. Use a finer one, as a narrow peak between two points is not seen.

| Field | Default | Meaning |
|---|---|---|
| `positions` | required | 2 to 12 objects with `name`, `frequencies_hz` and `magnitude_db`, 8 to 1024 points each |
| `target_level_db` | median from 200 to 2000 Hz | The reference level. Without points in that range, the median of the whole grid |
| `target_curve` | flat | `frequencies_hz` and `magnitude_db` **relative** to the level; interpolated over log frequency, held at both ends |
| `max_filters` | 6 | 0 to 12 peaking cuts; the shelf is not counted |
| `max_cut_db` | -12.0 | The deepest cut, as a number from -24 to 0. It limits the sum of all peaking cuts at every measured frequency |
| `limiter_dbfs` | -1.0 | Ceiling of the limiter |
| `shelf` | none | One cut-only shelf: `type` (`lowshelf` or `highshelf`), `freq_hz`, `q`, `gain_db`. It is left out if its gain is 0, and with a warning if it raises an RMS error |
| `sample_rate_hz` | 48000 | Sample rate of the configuration |
| `allow_boost` | false | Only `false` is accepted |

## The formulas

At each frequency, for N positions with levels L_i in dB:

| Figure | Formula |
|---|---|
| Power average (RMS) | `10 log10(mean(10^(L_i / 10)))` |
| Magnitude average | `mean(L_i)` |
| Spatial deviation, sigma | `sqrt(mean((L_i - mean(L_i))^2))`, the population standard deviation |
| Peak-to-dip spread | `max(L_i) - min(L_i)` |
| Deviation | power average - target |
| RMS error | `sqrt(mean over frequency of deviation^2)` |

Example with 80 and 90 dB: the power average is 87.4 dB, the magnitude average 85 dB, sigma 5 dB and the spread 10 dB. The power average is never the lower one of
the two averages. It follows the energy in the room, and one deep dip at one microphone hardly moves it, so it is the average that the engine corrects.

## The classes

The first rule that fits a frequency decides:

| Class | Rule | What happens |
|---|---|---|
| `SPATIAL_NULL_NEVER_BOOST` | deviation of -4.0 dB or lower | 0.0 dB of boost. Move the speaker or the sub, or use more than one sub |
| `LOCAL_INTERFERENCE_DO_NOT_EQ` | sigma above 3.5 dB | No filter, and a warning, even where the average is on target |
| `GLOBAL_MODE_CUT_SAFE` | sigma of 2.5 dB or lower and deviation of +2.5 dB or higher | Cuts are allowed |
| `NEUTRAL_NO_ACTION` | any other deviation of 1.5 dB or more | No filter |

Neighbouring frequencies of one class form one anomaly, with its range, center, deviation, sigma, spread and advice. A neutral range below 2.5 dB
beside another anomaly is only its skirt, and is not listed.

The rules know nothing about the cause. A broad excess in the treble that all positions share is also "cut-safe", although it comes from the speaker and
not from a mode. State the sound you want in `target_curve`.

## The cuts and the prediction

Each round adds the peaking cut that lowers the RMS error of the average most, until no cut gains 0.02 dB or `max_filters` is reached. Every filter:

- has its center inside a `GLOBAL_MODE_CUT_SAFE` range, a gain below 0 dB and a Q from 0.5 to 10,
- leaves **no position** with a higher RMS error than before. One position that is far below the others can therefore make the cuts smaller.

The skirts of a cut reach a little past its range. The prediction uses the response of the same RBJ biquad that CamillaDSP runs, but it is a calculation:
measure again after any change. An EQ shifts all positions alike, so **sigma and the spread stay the same**. To make the positions more alike, treat the room
or [optimize several subs](multisub-optimizer-engine.md).

## Hard safety bounds

Any of these is refused with exit status 2, and with a `SpatialAveragingError` in Python:

- fewer than 2 or more than 12 positions, or two with the same name
- frequency lists that differ, do not rise, have values that are not finite, or leave 20 Hz to 20 kHz
- `allow_boost: true`
- `max_cut_db` above 0 or below -24, or `max_filters` outside 0 to 12
- a shelf with a Q above 0.7071 or a gain above 0 dB
- a limiter outside -12.0 to -0.1 dBFS
- a sample rate outside 44100 to 192000 Hz
- unknown fields

The configuration is stereo, and the limiter is the last filter of both outputs. The emitted text is read back and must pass the linter with 0
violations and 0 warnings, or nothing is returned. It has no crossover and no high-pass: do not use it as it is for bi-amped speakers or
a ported sub. Read [safety invariants](guides/safety-invariants.md) before you load any configuration.

## From Python

```python
from garage_audio.multi_mic_spatial_averaging_engine import analyze

report = analyze('two_car_garage_6pos_modal_peaks')     # or a dict like the JSON above
print(report['classification_counts'], report['filters'], report['lint'])
```

## Related pages

- [Multi-seat EQ consensus engine](multi-seat-eq-consensus-engine.md): weighted seats at 1/3-octave bands, also for 2.1 and bi-amp
- [Multi-sub optimizer engine](multisub-optimizer-engine.md) and [placement advisor](placement-advisor.md): what to do about a null
- [Bass trap advisor](bass-trap-advisor.md) and [garage acoustic treatment](DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md): lower the modes themselves
- [Early reflection engine](early-reflection-comb-filter-engine.md): where local interference comes from
- [Measure, improve, verify](guides/measure-improve-verify.md): the whole loop
