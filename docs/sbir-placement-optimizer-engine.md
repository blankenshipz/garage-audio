# SBIR and loudspeaker placement

`garage_audio.sbir_placement_optimizer_engine` calculates speaker-boundary interference (SBIR) in a garage: which nulls the
walls, floor, ceiling and workbench cause, where the loudspeaker should stand instead, and a cut-only CamillaDSP
configuration to go with it. It is read-only, uses the standard library, opens no file, device or network and applies
nothing.

## Why EQ cannot fill a wall null

Sound that reflects from a surface at the distance `d` travels `2 d` further than the direct sound. Where that is half a
wavelength, the two arrive in opposite phase and cancel:

- first null: `f = c / (4 d)`, repeated at 3, 5, 7... times that frequency
- `c = 331.3 * sqrt(1 + T / 273.15)` m/s, so a cold garage moves every null down a little

The null is a property of the sum of both paths. A boost raises the direct sound **and** its reflection by the same
amount, so they still cancel. All that remains is the cost: 6 dB of boost needs four times the amplifier power and
twice the cone excursion, which risks clipping and a damaged driver, and the boost is loud wherever the
cancellation is not. The engine therefore refuses every gain above 0 dB.

What helps is a different distance, or less reflection from the surface.

## Flush or stand-off

| Strategy | What it does | Watch out for |
|---|---|---|
| Flush, gap up to 0.1 m | moves the front wall null up, to where the cabinet radiates mostly forward | bass loading, which a low-shelf cut takes back; needs a shallow cabinet |
| Stand-off | moves the null down, below the subwoofer crossover if there is one | needs a lot of space: about 1.07 m of path for 80 Hz |
| Between | usually the worst: the null lands in 60 to 300 Hz | add absorption if the loudspeaker cannot move |

Also keep the distances to the front wall, side wall and floor different, so that their nulls do not fall together.

The cabinet counts as directional above `c / (pi * baffle width)`, a rule of thumb. Set the width with
`--baffle-width-m` (default 0.2 m).

## Measure these distances

| Option | From |
|---|---|
| `--front-wall-m` (required) | wall to the **back of the cabinet**; the path adds `--baffle-depth-m` (default 0) |
| `--side-wall-m`, `--floor-m`, `--ceiling-m`, `--rear-wall-m` | acoustic centre (about the front of the woofer) to the surface |
| `--bench-m` | acoustic centre down to the workbench or shelf under it |

`--reflection SURFACE=R` sets a reflection coefficient from 0 to 1. Concrete is about 0.95 to 0.99, drywall about 0.8,
and treated surfaces are lower. The defaults are 0.95 for the floor, 0.7 for the bench and 0.8 for the rest.

## Examples

```console
$ python3 -m garage_audio.sbir_placement_optimizer_engine --list-presets
corner_bookshelf          Bookshelf speakers near a drywall corner
workbench_nearfield       Nearfield monitors on a workbench
stand_mount_2_1_sub_80hz  Stand-mounted mains with a ported subwoofer, 80 Hz crossover
flush_wall_garage_mains   Shallow mains flat on a concrete wall
unsafe_boost              Refused: +6 dB into the front wall null
unsafe_limiter            Refused: limiter above -0.1 dBFS
unsafe_geometry           Refused: a loudspeaker behind its wall
```

A 2.1 system whose front wall, side wall and floor are almost equally far away, so the nulls pile up near 94 Hz:

```console
$ python3 -m garage_audio.sbir_placement_optimizer_engine --preset stand_mount_2_1_sub_80hz
Stand-mounted mains with a ported subwoofer, 80 Hz crossover
Speed of sound: 343.21 m/s
Quarter-wave nulls:
  front_wall path 0.88 m  R 0.80  null   97.50 Hz  alone -13.98 dB
  side_wall  path 0.90 m  R 0.80  null   95.34 Hz  alone -13.98 dB
  floor      path 0.95 m  R 0.95  null   90.32 Hz  alone -26.02 dB
  ceiling    path 1.65 m  R 0.80  null   52.00 Hz  alone -13.98 dB
  rear_wall  path 3.80 m  R 0.80  null   22.58 Hz  alone -13.98 dB
Worst notch 60-300 Hz: -14.49 dB at 93.7 Hz
Boundary loading: +0 dB (full-space; no surface near)
Placement for 80-300 Hz, min_notch:
  current: front_wall 0.60, side_wall 0.90, floor 0.95, ceiling 1.65, rear_wall 3.80 m (stand-off)
    worst notch -14.49 dB at 93.7 Hz, front null 97.5 Hz (in_band)
  recommended: front_wall 0.96, side_wall 0.92, floor 0.95, ceiling 1.65, rear_wall 3.44 m (stand-off)
    worst notch -1.13 dB at 116.0 Hz, front null 69.2 Hz (below_crossover)
  improvement: 13.36 dB
Cut-only compensation for the current placement:
  subsonic high-pass 22.4 Hz
  limiter -3 dBFS, last on every output
Levels are relative to the direct sound, with every reflection at full amplitude: use them to rank positions, not as a prediction.
Cut-only: an SBIR null is fixed by moving the loudspeaker or treating the surface, never by a boost. Nothing was applied; measure before and after a move.
```

Your own garage, with the search for the front wall limited to 0.02 to 0.8 m:

```console
$ python3 -m garage_audio.sbir_placement_optimizer_engine --front-wall-m 0.4 --baffle-depth-m 0.25 --side-wall-m 0.7 --floor-m 1.1 --reflection floor=0.97 --front-bounds-m 0.02:0.8
custom
Speed of sound: 343.21 m/s
Quarter-wave nulls:
  front_wall path 0.65 m  R 0.80  null  132.01 Hz  alone -13.98 dB
  side_wall  path 0.70 m  R 0.80  null  122.58 Hz  alone -13.98 dB
  floor      path 1.10 m  R 0.97  null   78.00 Hz  alone -30.46 dB
Worst notch 60-300 Hz: -2.27 dB at 111.9 Hz
Boundary loading: +6 dB (quarter-space; front_wall, side_wall)
Placement for 60-300 Hz, min_notch:
  current: front_wall 0.40, side_wall 0.70, floor 1.10 m (stand-off)
    worst notch -2.27 dB at 111.9 Hz, front null 132.0 Hz (in_band)
  recommended: front_wall 0.58, side_wall 0.70, floor 1.10 m (stand-off)
    worst notch 0.85 dB at 101.2 Hz, front null 103.4 Hz (in_band)
  improvement: 3.12 dB
Cut-only compensation for the current placement:
  Lowshelf 63.6 Hz, Q 0.5, -6 dB
  limiter -3 dBFS, last on every output
Levels are relative to the direct sound, with every reflection at full amplitude: use them to rank positions, not as a prediction.
Cut-only: an SBIR null is fixed by moving the loudspeaker or treating the surface, never by a boost. Nothing was applied; measure before and after a move.
```

A boost is refused with exit code 2:

```console
$ python3 -m garage_audio.sbir_placement_optimizer_engine --preset unsafe_boost
error: eq[0].gain_db: a boost of +6 dB is refused; it cannot fill an SBIR null and only costs headroom. Use 0 dB or less.
```

The configuration alone:

```console
$ python3 -m garage_audio.sbir_placement_optimizer_engine --preset corner_bookshelf --emit-yaml
# Made by garage_audio.sbir_placement_optimizer_engine. It was not applied.
# Cuts are for the current placement. Replace both device names.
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
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  cut_1:
    type: "Biquad"
    parameters:
      type: "Lowshelf"
      freq: 102.55
      q: 0.5
      gain: -6.0
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -3.0
      soft_clip: true
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["cut_1", "output_limiter"]
```

`--json` prints the whole report, including the response from 20 Hz to 1 kHz. `--all` runs every preset and checks that
the unsafe ones are refused.

## How the placement is chosen

- The front wall gap is searched from 0.02 to 1.2 m in steps of 0.02 m; change that with `--front-bounds-m MIN:MAX`. The
  side wall and the floor are searched only with `--side-bounds-m` and `--floor-bounds-m`.
- One distance is changed at a time, for up to three rounds. That finds a good position, not always the best one.
- The rear wall and the ceiling stay where they are, so their distances change with the move, as does the bench's.
- `--objective min_notch` (default) makes the deepest dip as shallow as possible. `--objective null_out_of_band` prefers
  a front wall null above the directional frequency or below the crossover, and says so if the bounds do not allow it.
- With `--crossover-hz` the band starts there instead of at 60 Hz, because the subwoofer plays the rest.
- The recommended position is never worse than the current one in that band. A gain below 0.5 dB is not worth a move.

## Limits of the model

The response is `H(f) = 1 + sum R_i * exp(-j * 2 * pi * f * 2 * d_i / c)`. It leaves out spreading loss, the directivity
of the cabinet, the listening position, room modes and reflections of reflections. Every reflection is therefore too
strong: real nulls are shallower, and with four or more strong surfaces the sum can even show a gain where a dip would be
measured. Use the levels to rank positions, then measure before and after the move.

Boundary loading is a separate estimate: 3 dB for each room surface within 1/8 wavelength at 60 Hz (about 0.71 m) that
reflects at least 0.5, up to 9 dB for three. The low shelf that cuts it is a starting point; set your own with
`--shelf-gain-db`, where 0 switches it off.

## Safety bounds

| Item | Bound |
|---|---|
| EQ and shelf gain | -24 to 0 dB; a boost is refused |
| Low-shelf Q | 0.7071 or less |
| Limiter | always present and last on every output, -12.0 to -0.1 dBFS (default -3) |
| Subsonic high-pass | 4th-order Butterworth, at least max(18 Hz, 0.7 Fb); added with `--port-tuning-hz` or `--crossover-hz` |
| Reflection coefficients | 0 to 1 |
| Distances | finite and above zero; floor plus ceiling 1.8 to 15 m; bench nearer than the floor |

With `--crossover-hz` the port tuning is that of the subwoofer; otherwise it is that of the mains. The cuts are for the
mains only and for the current position; use `--compensate-for recommended` after the move. Every configuration must
pass the [DSP linter](../garage_audio/dsp_linter.py) without violations or warnings, or it is not printed. Replace both
device placeholders and start with the amplifiers turned down.

Exit codes: 0 is success, 2 is refused or invalid input.
