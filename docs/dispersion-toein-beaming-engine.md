# Dispersion, beaming and toe-in engine

One pair of speakers, three places to work: the bench in the middle, the tool bay on the left, the car bay on the right. How far
should you turn the speakers in? This engine estimates it from the size of the drivers, the crossover and the positions, and offers a
CamillaDSP configuration that **only cuts**. The code is in `garage_audio/dispersion_toein_beaming_engine.py` (standard library only).

It is read-only: it plays nothing, applies nothing, writes no file and opens no audio device. The result is an estimate and not a
measurement. Read the [limits of the model](#limits-of-the-model) before you use a cut.

## Quick start

Run every command from the root of the checkout.

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine presets
python3 -m garage_audio.dispersion_toein_beaming_engine analyze --preset two_car_bookshelf_6p5_dome
python3 -m garage_audio.dispersion_toein_beaming_engine toe-in --preset workbench_nearfield_time_intensity_toein
python3 -m garage_audio.dispersion_toein_beaming_engine dsp-config --preset wide_shop_pa_horn_constant_directivity
python3 -m garage_audio.dispersion_toein_beaming_engine thresholds
```

Add `--json` to any of them for JSON. `optimize` is another name for `toe-in`. For your own garage, put the values in a file, for
example `my-garage.json`:

```json
{
  "woofer_diameter_m": 0.13, "tweeter_type": "dome", "tweeter_diameter_m": 0.028, "crossover_hz": 2200,
  "spacing_m": 2.4, "zones": {"bench": [0, 3.0], "tool_bay": [-2.0, 2.5], "car_bay": [2.2, 3.5]}
}
```

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine analyze --input my-garage.json
```

- **Diameters** are the moving part: the cone up to the middle of the surround, not the frame. A 6.5 inch woofer has about 0.13 m.
- **Zones** are `[x, y]` in metres seen from above. `x` is 0 in the middle between the speakers and negative on the left; `y` is the
  distance into the room from the line of the speakers.
- **A horn** needs `"tweeter_type": "horn"`, `nominal_coverage_deg` and `horn_mouth_width_m` instead of the tweeter diameter.
- With `--preset` and `--input` together, the fields of the file replace those of the preset.

| Exit status | Meaning |
|---|---|
| 0 | PASS or WARN |
| 1 | FAIL: even with the best toe-in the zones differ by more than 12 dB |
| 2 | Invalid or [unsafe](#safety-bounds) values, or wrong arguments: one line on stderr, and nothing is given out |

## Toe-in for several bays

Toe-in is the angle between the axis of a speaker and straight ahead. At 0 degrees both look straight into the garage. The more you
turn them in, the closer to the speakers their axes cross.

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine toe-in --preset two_car_bookshelf_6p5_dome; echo "exit $?"
```

```text
Toe-in: 22 degrees recommended, for 1000 to 8000 Hz
  Toe-in   Cost  Spread  Image  Worst loss  Axes cross
    0 deg  12.41    2.38   9.69        0.69       never
    5 deg  12.33    2.53   9.42        0.77     13.72 m
   10 deg  12.28    2.72   9.12        0.87      6.81 m
   15 deg  12.17    2.87   8.82        0.96      4.48 m
   20 deg  12.02    2.98   8.51        1.06      3.30 m
>  22 deg  11.95    3.01   8.39        1.10      2.97 m
   25 deg  12.03    3.04   8.22        1.15      2.57 m
   30 deg  12.57    3.07   7.94        1.24      2.08 m
   35 deg  13.23    3.04   7.69        1.33      1.71 m
   40 deg  13.91    2.99   7.48        1.41      1.43 m
   45 deg  14.56    2.91   7.31        1.49      1.20 m
Zones at 22 degrees (positive: the right speaker is louder or earlier):
  Zone           Left deg  Right deg  Level dB  Level diff  Time diff ms  Image
  center_bench        0.2        0.2     -7.18       +0.00         +0.00   +0.0
  left_tool_bay      39.7       30.0     -7.96       -3.33         -4.19  -13.3
  right_car_bay      22.2       37.9    -10.19       +1.85         +3.61  +11.8
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

How to read the table:

| Column | Meaning |
|---|---|
| Spread | Difference in level between the loudest and the quietest zone, in dB, with the distance included |
| Image | How far the stereo image is pulled to one side, in dB, as the mean over the zones |
| Worst loss | Level that the worst zone loses by being off the axes, in dB |
| Axes cross | Distance from the line of the speakers to the crossing point |
| Cost | `spread + image + 0.5 * worst loss + 10 * over^2`; the lowest wins |

`over` is how far in front of the center listener the axes cross, as a share of the distance of that listener. Without this term the
search would turn most pairs in as far as it can, past what suits the person in the middle.

Toe-in is a compromise. Here it steadies the image off the center from 9.7 to 8.4 dB, but the spread grows from 2.4 to 3.0 dB and the
worst loss from 0.7 to 1.1 dB. From 0 to 30 degrees the cost changes by only about 0.6 dB, so all of these are reasonable with these small
drivers: start at the recommended angle and use your ears.

To set 22 degrees without a protractor, mark the crossing point on the floor, 2.97 m in front of the middle, and aim both speakers at
it.

## Time-intensity trading

A listener who steps to the left is closer to the left speaker. It arrives **earlier** and **louder**, and the whole image jumps into
it. Toe-in works against that: the far speaker now points at this listener, and the near speaker points past them. The far one gets
louder relative to the near one and makes up for a part of its delay.

This works best with a horn, whose level falls quickly outside of its coverage:

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine analyze --preset wide_shop_pa_horn_constant_directivity; echo "exit $?"
```

```text
Dispersion and toe-in: WARN
  Woofer       beams from 420 Hz
  Crossover    1400 Hz: DI 10.3 dB woofer, 9.3 dB tweeter, step +1.0 dB (matched)
  Cut          Highshelf 8000 Hz, Q 0.7, -1.5 dB: glare on the axis
Toe-in: 35 degrees recommended, for 1000 to 8000 Hz
  Toe-in   Cost  Spread  Image  Worst loss  Axes cross
    0 deg  17.90    2.87  14.22        1.62       never
    5 deg  16.52    2.58  13.15        1.58     28.58 m
   10 deg  15.92    2.95  11.95        2.04     14.18 m
   15 deg  15.32    3.38  10.60        2.67      9.33 m
   20 deg  14.64    3.79   9.17        3.36      6.87 m
   25 deg  13.90    4.19   7.73        3.95      5.36 m
   30 deg  13.32    4.58   6.38        4.36      4.33 m
>  35 deg  13.19    4.90   5.16        4.62      3.57 m
   40 deg  13.21    5.08   4.09        4.82      2.98 m
   45 deg  13.20    5.06   3.14        5.00      2.50 m
Zones at 35 degrees (positive: the right speaker is louder or earlier):
  Zone           Left deg  Right deg  Level dB  Level diff  Time diff ms  Image
  center_bench        8.4        8.4    -12.02       +0.00         +0.00   +0.0
  left_tool_bay      49.0       21.3    -15.70       +1.53         -9.00   -8.5
  right_car_bay      10.0       44.5    -16.92       -2.98         +7.00   +7.0
Checks:
  [WARN] WOOFER_BEAMS_BELOW_CROSSOVER: The woofer starts to beam at 420 Hz, before the tweeter takes over at 1400 Hz.
         The tweeter is about as narrow there, so the change is gradual.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

In the left bay the right speaker arrives 9 ms late, but at 35 degrees it is 1.5 dB louder there. The mean image offset falls from 14.2
to 5.2 dB. The price is a level spread of 4.9 instead of 2.9 dB.

At a workbench the distances are short, and moving by half a metre is already a delay of 1.4 ms:

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine toe-in --preset workbench_nearfield_time_intensity_toein; echo "exit $?"
```

```text
Toe-in: 31 degrees recommended, for 1000 to 8000 Hz
  Toe-in   Cost  Spread  Image  Worst loss  Axes cross
    0 deg   9.80    0.15   9.34        0.62       never
    5 deg   9.55    0.08   9.25        0.45      8.00 m
   10 deg   9.29    0.01   9.13        0.30      3.97 m
   15 deg   9.20    0.10   8.99        0.22      2.61 m
   20 deg   9.10    0.17   8.83        0.20      1.92 m
   25 deg   9.03    0.25   8.67        0.22      1.50 m
   30 deg   8.94    0.31   8.50        0.26      1.21 m
>  31 deg   8.93    0.32   8.47        0.27      1.16 m
   35 deg   9.15    0.37   8.34        0.33      1.00 m
   40 deg   9.72    0.40   8.19        0.41      0.83 m
   45 deg  10.46    0.42   8.05        0.52      0.70 m
Zones at 31 degrees (positive: the right speaker is louder or earlier):
  Zone          Left deg  Right deg  Level dB  Level diff  Time diff ms  Image
  bench_center       0.7        0.7      0.15       +0.00         +0.00   +0.0
  bench_left        21.5       14.0     -0.17       -2.70         -1.40  -12.7
  bench_right       14.0       21.5     -0.17       +2.70         +1.40  +12.7
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

The axes cross at 1.16 m, just in front of the listener at 1.20 m. Small domes are wide, so the trade is only partial: the image
offset at the sides stays above 12 dB. For work at the ends of the bench, one speaker closer to each end or plain mono is better than
more toe-in.

## Why a large woofer with a high crossover sounds harsh

A driver radiates widely while it is small compared with the wavelength. From about `c / (pi * d)` it starts to beam:

| Woofer | Effective diameter | Beams from |
|---|---|---|
| 5 inch | 0.100 m | 1092 Hz |
| 6.5 inch | 0.130 m | 840 Hz |
| 8 inch | 0.165 m | 662 Hz |
| 12 inch | 0.260 m | 420 Hz |

Just below a high crossover a large woofer is a narrow beam. Just above, a small dome sprays the sound over the whole garage. On the
axis both are level, so a measurement there looks fine. But concrete, a steel door and a car reflect nearly everything, and you
mostly hear the reflections: in them the range above the crossover is suddenly too loud. That is the harshness.

The directivity index (DI) shows it. It is the level on the axis relative to the mean over all directions. A large step at the
crossover is a flare:

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine analyze --preset mismatched_8in_woofer_high_xo_flare; echo "exit $?"
```

```text
Dispersion and toe-in: WARN
  Woofer       beams from 662 Hz
  Crossover    3500 Hz: DI 14.4 dB woofer, 3.5 dB tweeter, step +10.9 dB (flare)
  Cut          Peaking 4375 Hz, Q 1, -3.96 dB: flare of the tweeter above the crossover
  Cut          Highshelf 8000 Hz, Q 0.7, -1.5 dB: glare on the axis
Toe-in: 25 degrees recommended, for 1000 to 8000 Hz
  Toe-in   Cost  Spread  Image  Worst loss  Axes cross
    0 deg  13.83    2.39  10.67        1.54       never
    5 deg  14.04    3.02  10.10        1.83     13.72 m
   10 deg  14.14    3.59   9.49        2.12      6.81 m
   15 deg  14.03    4.00   8.85        2.36      4.48 m
   20 deg  13.72    4.22   8.22        2.55      3.30 m
>  25 deg  13.39    4.25   7.60        2.68      2.57 m
   30 deg  13.45    4.11   7.03        2.74      2.08 m
   35 deg  13.56    3.82   6.52        2.76      1.71 m
   40 deg  13.70    3.48   6.10        2.76      1.43 m
   45 deg  13.90    3.13   5.79        2.76      1.20 m
Zones at 25 degrees (positive: the right speaker is louder or earlier):
  Zone           Left deg  Right deg  Level dB  Level diff  Time diff ms  Image
  center_bench        3.2        3.2     -7.21       +0.00         +0.00   +0.0
  left_tool_bay      42.7       27.0     -9.54       -2.31         -4.19  -12.3
  right_car_bay      19.2       40.9    -11.46       +0.49         +3.61  +10.5
Checks:
  [WARN] WOOFER_BEAMS_BELOW_CROSSOVER: The woofer starts to beam at 662 Hz, before the tweeter takes over at 3500 Hz.
         Prefer a lower crossover, if the tweeter is rated for it, or a waveguide.
  [WARN] DIRECTIVITY_FLARE: The directivity index falls by 10.9 dB from the woofer to the tweeter, so the sound off the axis flares above the crossover.
         Lower the crossover or use a waveguide. A dip only makes it milder, as it also cuts on the axis.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a cut, and start at a low volume.
exit 0
```

What helps, the best first:

1. **A lower crossover**, if the tweeter is rated for it. Never below 800 Hz for a bi-amped tweeter, and usually far higher for a dome.
2. **A waveguide or horn** about as narrow as the woofer at the crossover. In the horn preset above the step is only 1 dB, although
   the 12 inch woofer beams from 420 Hz.
3. **The dip**, which is a compromise: it makes the reflections milder but also cuts on the axis.

The warning that a woofer beams before the crossover is there for almost every two-way speaker. It matters when the step is large too.

## CamillaDSP configuration

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine dsp-config --preset wide_shop_pa_horn_constant_directivity; echo "exit $?"
```

```text
# Offline proposal: replace both device placeholders, and check the channel order with the amplifiers off.
title: "Dispersion compensation, cut-only"
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 4
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  treble_shelf:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 8000.0
      q: 0.7
      gain: -1.5
  mains_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
      subsample: false
  woofer_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 1400.0
      order: 4
  tweeter_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 1400.0
      order: 4
  tweeter_delay:
    type: Delay
    parameters:
      delay: 0.4
      unit: ms
      subsample: false
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -3.0
      soft_clip: false
mixers:
  outputs:
    channels:
      in: 2
      out: 4
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
      - dest: 2
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 3
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
pipeline:
  - type: Mixer
    name: outputs
  - type: Filter
    channels: [0, 1]
    names: [woofer_lowpass, mains_delay, output_limiter]
  - type: Filter
    channels: [2, 3]
    names: [tweeter_highpass, treble_shelf, tweeter_delay, output_limiter]
exit 0
```

Outputs 0 and 1 are the speakers, or the woofers if bi-amped; 2 and 3 are then the tweeters, and only they get the cuts. Replace both
device placeholders, and check the channel order with the amplifiers off. Every configuration has passed the
[DSP linter](dsp-linter.md) without a violation or a warning.

| Cut | When | Value |
|---|---|---|
| High shelf | a zone is within 10 degrees of the axis of a speaker | -1.5 dB at 8000 Hz, Q 0.7 |
| Dip | the DI falls by 6 dB or more at the crossover | half of the step above 3 dB, at most 4 dB, at 1.25 times the crossover, Q 1 |

Set `treble_shelf_gain_db` or `presence_dip_db` for another depth, or to 0 for none. They are starting values, not calculated from a
measurement.

## Safety bounds

**Treble off the axis is never boosted.** A boost at the listener on the side is the same boost on the axis and in every reflection,
and it goes into the tweeter as heat. Turn the speaker instead.

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine analyze --preset unsafe_boost_treble; echo "exit $?"
```

```text
error: treble_shelf_gain_db: 4 dB is refused; it must be from -12 to 0 dB. A boost is refused.
exit 2
```

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine dsp-config --preset unsafe_tweeter_hpf_600hz; echo "exit $?"
```

```text
error: tweeter_hpf_hz: 600 Hz is refused; it must be from 800 to 10000 Hz.
exit 2
```

Every bound is inclusive, and a value outside is refused with status 2:

```sh
python3 -m garage_audio.dispersion_toein_beaming_engine thresholds; echo "exit $?"
```

```text
Safety limits (inclusive; anything else is refused):
  limiter_dbfs          from -12 to -0.1 dBFS
  tweeter_hpf_hz        from 800 to 10000 Hz
  mains_delay_ms        from 0 to 20 ms
  tweeter_delay_ms      from 0 to 20 ms
  treble_shelf_gain_db  from -12 to 0 dB
  treble_shelf_q        from 0.1 to 0.7071
  presence_dip_db       from -12 to 0 dB
Step of the directivity index at the crossover: warning from 6 dB
Level spread of the zones: warning above 6 dB, fail above 12 dB
exit 0
```

The limiter is mandatory, and so is the high-pass of a bi-amped tweeter. NaN, an infinity, a bool, a text or a number out of range is
invalid. So is an input file that is larger than 64 KiB, not a regular file, or that gives a field twice.

## Limits of the model

- It is a view from above. The height of the speakers and the listeners, and the interference between woofer and tweeter above and
  below the axis, are not in it.
- Zone levels are the direct sound only. In a reflective garage the reflections make the real differences between the zones smaller.
- Drivers are ideal pistons in a large baffle. Real cones break up, real boxes have edges, and behind the baffle the level at 90 degrees
  is used, which is too high.
- The DI of a horn takes the horizontal coverage for all planes. Most horns are narrower vertically and have a higher DI.
- The weights in the cost and the trade of 10 dB for each ms, at most 10 dB, are rules of thumb. They were chosen so that the axes
  cross near the center listener, and are not from a listening test. Beyond about 1 ms the ear goes by the first arrival, so toe-in
  cannot fully repair the image.
- Measure before and after, one change at a time, and start at a low volume.

## Related pages

- [Imaging advisor](imaging-advisor.md): the stereo image at one seat
- [Coverage advisor](coverage-advisor.md) and [placement advisor](placement-advisor.md): where to put the speakers
- [Early reflection comb filter engine](early-reflection-comb-filter-engine.md): what the reflections do
- [Baffle step and boundary engine](baffle-step-boundary-engine.md): the same for the low end
