# Stereo imaging in an asymmetric garage

A garage rarely has a sofa in the middle. You stand at a bench off to one side, one speaker is close to a concrete wall and the other plays into
an open bay. The singer then sits in the nearer speaker instead of between the two, and one side has more bass. This engine calculates the
stereo triangle, a correction for one listening position and a matching CamillaDSP configuration. The code is in
`garage_audio/stereo_imaging_geometry_engine.py` (standard library and repository modules only).

It is read-only: it opens no audio device, does not use the network, plays nothing, writes no file and applies nothing.

**It is a calculation, not a measurement.** It assumes point sources in free field and a simple estimate for the walls. Listen and measure at
the bench before you believe a tenth of a dB.

## Measure your garage

Use one corner of the garage or the middle between the speakers as the origin and measure in metres:

- `x` to the right, `y` forwards, `z` up. Any orientation works as long as it is the same for all three points.
- Both speakers at the tweeter, the listener at the ears. Height counts: overhead speakers are further away than the floor plan shows.
- The distance from each speaker to its nearest side wall. An open bay, a driveway or an open door is `open`.

## The 60 degree triangle

ITU-R BS.775 puts the left and right speakers 60 degrees apart as seen by the listener, so speakers and listener form an equilateral
triangle. The engine calculates the angle in 3D. Only the 60 degrees come from the recommendation; the bands are conventions of this engine.

| Angle | Class | What you hear |
|---|---|---|
| below 40 | `narrow` | The image shrinks towards mono |
| 40 to below 45 | `slightly_narrow` | Usable, small stage |
| 45 to 70 | `good` | Solid stereo |
| 58 to 62 | `ideal` | The reference triangle |
| above 70 to 80 | `slightly_wide` | Wide stage, the centre gets weaker |
| above 80 | `hole_in_the_middle` | Sound at the left and right, little between |

No filter repairs a wrong angle. Move the speakers or the seat.

```sh
python3 -m garage_audio.stereo_imaging_geometry_engine --preset symmetric_60deg_workbench; echo "exit $?"
```

```text
Stereo imaging: PASS (symmetric_60deg_workbench)
  Speed of sound  343.42 m/s at 20 C
  Distances       left 2.000 m, right 2.000 m, between speakers 2.000 m
  Stereo angle    60.00 degrees: ideal
  Arrival         0.000 ms and 0.00 dB apart: centered
  Wall left       1.5 m, +1.34 dB below 57.2 Hz
  Channel left    delay 0.000 ms, trim 0.00 dB, no shelf
  Wall right      1.5 m, +1.34 dB below 57.2 Hz
  Channel right   delay 0.000 ms, trim 0.00 dB, no shelf
  Limiter         -1 dBFS
  DSP linter      pass, 0 violations, 0 warnings
Read-only: nothing was applied. Add --yaml-only for the CamillaDSP configuration, --json for everything.
exit 0
```

## Off-axis at the bench: the Haas effect

The ear locates a sound by what arrives first (precedence, or Haas effect). If you sit closer to one speaker, its sound arrives earlier and
louder, and the phantom centre moves there.

- Time: `delta_t_ms = 1000 * |d_l - d_r| / c`, with `c = 331.3 + 0.606 * T` m/s
- Level: `delta_spl_db = 20 * log10(farther / closer)`

| Time difference | Class | Path difference at 20 C |
|---|---|---|
| below 0.15 ms | `centered` | below about 5 cm |
| 0.15 to below 0.6 ms | `slight_pull` | about 5 to 21 cm |
| 0.6 ms and more | `haas_collapsed` | about 21 cm and more |

### Re-centering

Only the **closer** speaker is changed. It is delayed by `delta_t_ms` and cut by `delta_spl_db`, so both arrive together and equally loud. The
farther speaker stays at 0 ms and 0 dB. Turning the farther one up would give the same balance, but it uses amplifier headroom and can clip, so
the engine never boosts.

```sh
python3 -m garage_audio.stereo_imaging_geometry_engine --preset off_axis_right_bench_seat; echo "exit $?"
```

```text
Stereo imaging: PASS (off_axis_right_bench_seat)
  Speed of sound  343.42 m/s at 20 C
  Distances       left 2.828 m, right 2.040 m, between speakers 2.400 m
  Stereo angle    56.31 degrees: good
  Arrival         2.297 ms and 2.84 dB apart: haas_collapsed, pulls right
  Wall left       1.5 m, +1.34 dB below 57.2 Hz
  Channel left    delay 0.000 ms, trim 0.00 dB, no shelf
  Wall right      1.5 m, +1.34 dB below 57.2 Hz
  Channel right   delay 2.297 ms, trim -2.84 dB, no shelf
  Limiter         -1 dBFS
  DSP linter      pass, 0 violations, 0 warnings
  Advice: The image pulls to the right. The correction is right for this one position only; other seats get worse.
Read-only: nothing was applied. Add --yaml-only for the CamillaDSP configuration, --json for everything.
exit 0
```

The correction fits one position. Everybody on the other side of the garage hears a worse balance than before, so keep a second configuration
without it for a party.

## One concrete wall, one open bay

A wall close to a speaker reflects its bass back in phase and adds level below about `f_b = c / (4 * distance)`. The engine estimates how much:

`gain_db = 6.0 * exp(-distance / 1.0 m)`, and 0 dB for an open side

At the wall this approaches +6 dB, the pressure doubling of one hard surface. At 0.4 m it is 4.0 dB, at 1 m 2.2 dB and at 2 m 0.8 dB. This is a
smooth rule of thumb. It leaves out the floor, the rear wall, room modes and the notch that the same reflection causes above `f_b`.

The more loaded speaker gets a low shelf at its `f_b` which cuts the **difference** between the two sides. The other speaker gets none. With a
Q of 0.7071 or less the shelf has no bump. If the walls differ by less than 0.05 dB there is no shelf.

```sh
python3 -m garage_audio.stereo_imaging_geometry_engine --preset asymmetric_left_concrete_wall_right_open_bay; echo "exit $?"
```

```text
Stereo imaging: PASS (asymmetric_left_concrete_wall_right_open_bay)
  Speed of sound  343.42 m/s at 20 C
  Distances       left 2.147 m, right 2.247 m, between speakers 2.200 m
  Stereo angle    60.03 degrees: ideal
  Arrival         0.292 ms and 0.40 dB apart: slight_pull, pulls left
  Wall left       0.4 m, +4.02 dB below 214.6 Hz
  Channel left    delay 0.292 ms, trim -0.40 dB, low shelf -4.02 dB at 214.6 Hz, Q 0.7071
  Wall right      open side
  Channel right   delay 0.000 ms, trim 0.00 dB, no shelf
  Limiter         -1 dBFS
  DSP linter      pass, 0 violations, 0 warnings
  Advice: The image pulls to the left. The correction is right for this one position only; other seats get worse.
Read-only: nothing was applied. Add --yaml-only for the CamillaDSP configuration, --json for everything.
exit 0
```

Both corrections are independent. Under a garage ceiling the shelf can be on one side and the delay on the other:

```sh
python3 -m garage_audio.stereo_imaging_geometry_engine --preset wide_two_car_overhead_mounts; echo "exit $?"
```

```text
Stereo imaging: PASS (wide_two_car_overhead_mounts)
  Speed of sound  343.42 m/s at 20 C
  Distances       left 3.743 m, right 3.624 m, between speakers 4.400 m
  Stereo angle    73.33 degrees: slightly_wide
  Arrival         0.348 ms and 0.28 dB apart: slight_pull, pulls right
  Wall left       0.8 m, +2.70 dB below 107.3 Hz
  Channel left    delay 0.000 ms, trim 0.00 dB, low shelf -0.89 dB at 107.3 Hz, Q 0.7071
  Wall right      1.2 m, +1.81 dB below 71.5 Hz
  Channel right   delay 0.348 ms, trim -0.28 dB, no shelf
  Limiter         -1 dBFS
  DSP linter      pass, 0 violations, 0 warnings
  Advice: The angle is a little wide: move the speakers together or sit further back.
  Advice: The image pulls to the right. The correction is right for this one position only; other seats get worse.
Read-only: nothing was applied. Add --yaml-only for the CamillaDSP configuration, --json for everything.
exit 0
```

If the wall side sounds thin afterwards, the estimate was too strong for your wall. Set a smaller cut with `--shelf-gain-db`, such as `-2`.

## Your own positions

```sh
python3 -m garage_audio.stereo_imaging_geometry_engine --left -1.5 0 1.1 --right 1.5 0 1.1 --listener 0.5 -2.2 1.1 --temp-c 5 --right-wall-dist 0.6; echo "exit $?"
```

```text
Stereo imaging: PASS
  Speed of sound  334.33 m/s at 5 C
  Distances       left 2.973 m, right 2.417 m, between speakers 3.000 m
  Stereo angle    66.72 degrees: good
  Arrival         1.665 ms and 1.80 dB apart: haas_collapsed, pulls right
  Wall left       open side
  Channel left    delay 0.000 ms, trim 0.00 dB, no shelf
  Wall right      0.6 m, +3.29 dB below 139.3 Hz
  Channel right   delay 1.665 ms, trim -1.80 dB, low shelf -3.29 dB at 139.3 Hz, Q 0.7071
  Limiter         -1 dBFS
  DSP linter      pass, 0 violations, 0 warnings
  Advice: The image pulls to the right. The correction is right for this one position only; other seats get worse.
Read-only: nothing was applied. Add --yaml-only for the CamillaDSP configuration, --json for everything.
exit 0
```

| Option | Default | Meaning |
|---|---|---|
| `--preset NAME` | none | Start from a preset; other options replace its values |
| `--left`, `--right`, `--listener` | required without a preset | Position `X Y Z` in metres |
| `--temp-c` | 20 | Air temperature in C |
| `--left-wall-dist`, `--right-wall-dist` | `open` | Metres to the side wall, or `open` |
| `--delay-ms`, `--trim-db` | calculated | Replace the correction of the closer speaker |
| `--shelf-gain-db` | calculated | Replace the shelf gain of the wall-loaded speaker |
| `--shelf-q` | 0.7071 | Q of the shelf |
| `--limiter-dbfs` | -1 | Limiter on both outputs |
| `--json` | off | Full report, with the configuration as data and as YAML text |
| `--yaml-only` | off | Only the CamillaDSP configuration |
| `--list-presets` | off | List the presets |

## Presets

| Preset | Angle | Image | Correction |
|---|---|---|---|
| `symmetric_60deg_workbench` | 60.0, `ideal` | `centered` | none |
| `off_axis_right_bench_seat` | 56.3, `good` | `haas_collapsed`, right | right: 2.297 ms, -2.84 dB |
| `asymmetric_left_concrete_wall_right_open_bay` | 60.0, `ideal` | `slight_pull`, left | left: 0.292 ms, -0.40 dB, shelf -4.02 dB |
| `wide_two_car_overhead_mounts` | 73.3, `slightly_wide` | `slight_pull`, right | right: 0.348 ms, -0.28 dB; left: shelf -0.89 dB |
| `unsafe_delay_exceeds_20ms` | | | refused, exit 2 |
| `unsafe_positive_balance_boost` | | | refused, exit 2 |

```sh
python3 -m garage_audio.stereo_imaging_geometry_engine --list-presets; echo "exit $?"
```

```text
symmetric_60deg_workbench                     Equilateral 2 m triangle at the workbench, exactly 60 degrees
off_axis_right_bench_seat                     Seat 0.8 m right of centre: the image collapses into the right speaker
asymmetric_left_concrete_wall_right_open_bay  Left speaker 0.4 m from concrete, right side open to the next bay
wide_two_car_overhead_mounts                  Speakers 4.4 m apart under the ceiling of a two-car garage
unsafe_delay_exceeds_20ms                     REFUSED: one speaker over 8 m further away needs more than 20 ms
unsafe_positive_balance_boost                 REFUSED: asks for a +3 dB boost instead of a cut
exit 0
```

## CamillaDSP configuration

```sh
python3 -m garage_audio.stereo_imaging_geometry_engine --preset asymmetric_left_concrete_wall_right_open_bay --yaml-only
```

The filters of that configuration:

```yaml
filters:
  left_wall_shelf:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 214.6375
      q: 0.7071
      gain: -4.02192
  left_trim:
    type: Gain
    parameters:
      gain: -0.395905
      inverted: false
      scale: dB
  left_delay:
    type: Delay
    parameters:
      delay: 0.291566
      unit: ms
      subsample: true
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: true
```

Output 0 is left and 1 is right. The limiter is the last filter on both. The configuration is printed only if the DSP linter passes it without a
violation or a warning. It is for two full-range speakers: it has no crossover, subsonic or tweeter protection. Replace the placeholder device
names, lint it again and start with the amplifiers turned down.

## Safety bounds

Nothing is clamped. A value outside these limits is refused with one line on standard error and exit 2, and no configuration is printed. The
final values are checked once more before the output.

| Value | Allowed |
|---|---|
| Positions | Finite, -100 to 100 m, all at least 1 mm apart |
| Temperature | -40 to 60 C |
| Wall distance | 0.1 to 30 m, or `open` |
| Alignment delay, calculated or requested | 0.0 to 20.0 ms |
| Trim and shelf gain | -24 to 0 dB, never a boost |
| Shelf Q | above 0, at most 0.7071 |
| Limiter | -12.0 to -0.1 dBFS |

```sh
python3 -m garage_audio.stereo_imaging_geometry_engine --preset unsafe_delay_exceeds_20ms; echo "exit $?"
```

```text
error: alignment delay: 25.077 ms is outside 0.0 to 20.0 ms
exit 2
```

```sh
python3 -m garage_audio.stereo_imaging_geometry_engine --preset unsafe_positive_balance_boost; echo "exit $?"
```

```text
error: trim_db: +3 dB is a boost; only cuts (0 dB or less) are allowed
exit 2
```

With `--json` the refusal is also on standard output, with a stable `error.code`. Exit 0 means that the configuration is safe, not that the
geometry is good: a `narrow` triangle also gives exit 0, with advice.

## Related

- [Directional subwoofer arrays](subwoofer-array-cardioid-engine.md)
