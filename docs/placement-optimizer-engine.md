# Placement optimizer engine

Tell it the size of the garage, where you stand and what is in the way. It tells you where to put two main speakers and a subwoofer, which
wall is eating your mid-bass, and which delay to start with. The code is in `garage_audio/placement_optimizer_engine.py` (standard library
only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it plays nothing, writes nothing, applies nothing and uses no network. Every report is marked `"applied": false` and
`"live_sound_changed": false`.

**It is an estimate from the dimensions you type in, not a measurement.** Read the [model limits](#model-limits) before you drill holes.

## Why placement beats EQ

A speaker in front of a wall also radiates towards that wall. The reflection travels the distance `d` twice, so at the frequency where `d` is a
quarter of the wavelength it comes back half a wave late and cancels the direct sound. This is speaker-boundary interference (SBIR):

```text
null          = c / (4 d)      0.70 m from the wall: 343 / 2.8 = 122.5 Hz
reinforcement = c / (2 d)      0.70 m from the wall: 343 / 1.4 = 245 Hz
```

**EQ cannot fill that hole.** A boost at 122 Hz raises the direct sound and the reflection by the same amount, and they still cancel. You pay
for it anyway:

| Boost | Amplifier power at that frequency | Cone excursion |
|---|---|---|
| +6 dB | 4 times | 2 times |
| +12 dB | 16 times | 4 times |

The amplifier clips earlier, the woofer moves further, places outside the null get boomy, and your seat hears little of it.

**Moving the speaker does fix it.** With the default crossover of 80 Hz, a wall 0.34 to 1.07 m away puts its first null between 250 and 80 Hz,
in the range of the mains. There are two ways out:

| Move | What happens to the null |
|---|---|
| Closer: flush, less than 0.25 m from the wall | It rises above 343 Hz, where the speaker is more directional and absorption works better |
| Further: more than 1.07 m from the wall | It falls below the crossover, where the subwoofer plays instead |

The distance counts from the acoustic centre, roughly the front of the woofer, not from the back of the cabinet. Flush mounting also lifts the
bass; cut that with EQ if you measure too much. Cutting is safe. Leave a rear port the free space its maker asks for.

If you can do neither, [treat the wall](#a-shelf-you-cannot-move). EQ comes last, and only to cut peaks that are left.

## Garage use cases

| Garage | Problem | What to do | Preset |
|---|---|---|---|
| Two-car garage, one car parked | The car takes the floor, and the overhead door needs its travel | Enter both as keep-outs, and compare with today's placement | `standard-2car-garage-21` |
| Narrow woodshop with table saw and workbench | Little free wall, and two working positions that should sound alike | Enter saw and bench as keep-outs and both positions as listeners | `single-car-woodshop` |
| Mains on stands 0.70 m from the wall | A hole at 122.5 Hz: kick drums without punch | Mount them flush | `flush-wall-mains-sbir-fix` |
| Mains on a fixed shelf | A hole at 131.9 Hz, and the shelf stays | Absorption on the wall, no boost | `trapped-sbir-midbass-null` |

### Keep-outs that work

- A keep-out is a box. The surface and everything within `speaker_margin_m` of it are blocked too.
- Speakers are points in the search. The default margin of 0.1 m does **not** cover a cabinet: set `speaker_margin_m` and `wall_clearance_m` to
  at least half the width of your cabinet. For flush mounting, keep the clearance small and set the depth with `main_region`.
- Enter what must stay clear as well as what stands there: the car **with** open doors, the path of the overhead door, walkways, the outfeed of
  the saw and exits. Rank 1 of the two-car preset puts the subwoofer at the rear wall. If that is your garage door, add a box for the doorway.
- Listeners get 0.5 m of free space on their own. The subwoofer stays 0.3 m from each main.

## Quickstart

Run every command from the root of the checkout. Outputs are unchanged; where only a part is shown, the text says so.

### List the presets

```sh
python3 -m garage_audio.placement_optimizer_engine --list-presets; echo "exit $?"
```

```text
Presets:
  standard-2car-garage-21      2.1 system in a 6.4 x 6.1 x 2.8 m two-car garage with one bay kept free
  single-car-woodshop          narrow 6.0 x 3.4 x 2.6 m woodshop with a workbench and a table saw
  flush-wall-mains-sbir-fix    mains moved from 0.70 m, with a null at 122.5 Hz, to less than 0.20 m from the front wall
  cube-garage-modal-cluster    nearly cubic 4.0 x 4.0 x 3.9 m garage with stacked modes
  trapped-sbir-midbass-null    mains tied to a shelf 0.65 m from the front wall, with a null at 131.9 Hz
  boost-to-fill-null-refused   a request for +6 dB of EQ in a null at 95 Hz
  impossible-keepout-zones     keep-outs that fill the whole room
  unsafe-limiter-and-playcap   a limiter at 0 dBFS and 300 minutes of playing
exit 0
```

### A two-car garage: PASS

```sh
python3 -m garage_audio.placement_optimizer_engine --preset standard-2car-garage-21; echo "exit $?"
```

```text
Placement: PASS (standard-2car-garage-21)
  Room       6.4 x 6.1 x 2.8 m (length, width, height), 109 m3, RT60 1.03 s, Schroeder 194 Hz
  Modes      242 from 20 to 250 Hz; per 1/3 octave 0 2 0 1 2 5 10 9 27 41 83 160
  Rank 1     mains (1.30, 1.50, 1.10) (4.80, 1.50, 1.10), sub (2.90, 6.10, 0.25): spread 3.49 dB, null -14.1 dB, delay 2.08 ms on the mains
  Rank 2     mains (1.30, 1.50, 1.10) (4.80, 1.50, 1.10), sub (2.90, 6.30, 0.25): spread 3.44 dB, null -14.4 dB, delay 2.61 ms on the mains
  Rank 3     mains (2.50, 0.10, 1.40) (3.60, 0.10, 1.40), sub (2.90, 6.10, 0.25): spread 3.50 dB, null -15.3 dB, delay 0.14 ms on the mains
  Current    mains (0.60, 0.60, 1.20) (5.50, 0.60, 1.20), sub (3.05, 1.50, 0.25): spread 4.47 dB, null -34.8 dB, delay 4.15 ms on the sub
  Change     spread +0.98 dB better, null +20.7 dB shallower
  Boundaries of the left main:
    front     1.50 m  null    57.2 Hz   -24.2 dB
    rear      4.90 m  null    17.5 Hz   -24.2 dB
    left      1.30 m  null    66.0 Hz   -24.2 dB
    right     4.80 m  null    17.9 Hz   -24.2 dB
    floor     1.10 m  null    78.0 Hz   -31.9 dB
    ceiling   1.70 m  null    50.4 Hz   -22.2 dB
Checks:
  [PASS] SAFETY_LIMITS_OK: All stated levels, gains, delays and times are inside the safety limits.
  [PASS] MODAL_SPACING_OK: No stacked modes and no marked gap in the 1/3-octave count.
  [PASS] PLACEMENT_FOUND: 7695 usable placements were compared.
  [PASS] SBIR_PASSBAND_CLEAR: No wall puts a deep null between 80 and 250 Hz.
  [PASS] BASELINE_SBIR_NULL_REMOVED: Gone after the move: left and right main, front wall at 0.60 m: null at 142.9 Hz, about -24 dB; left main, left wall at 0.60 m: null at 142.9 Hz, about -24 dB; right main, right wall at 0.60 m: null at 142.9 Hz, about -24 dB.
Recommendations:
  - Put the mains at (1.30, 1.50, 1.10) and (4.80, 1.50, 1.10) and the subwoofer at (2.90, 6.10, 0.25), in metres from the left wall, the front wall and the floor.
  - Start with 2.08 ms of delay on the mains and check it by measurement.
  - Measure first, then cut what is left of the peaks: 80 Hz -10.1 dB Q 10.0, 107 Hz -5.0 dB Q 10.0, 113 Hz -9.6 dB Q 10.0, 123 Hz -6.9 dB Q 10.0, 155 Hz -6.3 dB Q 10.0, 167 Hz -8.9 dB Q 10.0. Never boost a null.
Assumptions:
  - The room is an empty box with parallel walls. Vehicles, shelves, open doors and light panels change the modes.
  - Speakers are points at their acoustic centre and radiate evenly in the bass.
  - Only the first quarter-wave null of each boundary is listed; odd multiples of it follow above.
  - The delay covers the path difference only. Crossover, DSP and amplifier latency come on top; measure them.
Read-only: nothing was changed. This is an estimate from stated values; measure at the listening positions before you apply any filter or delay.
exit 0
```

How to read it:

- **Positions** are `(x, y, z)` in metres from the left wall, the front wall and the floor. The front wall is the one behind the speakers.
- **Spread** is how much the level differs between the listening positions, on average over 20 to 250 Hz. Lower is better.
- **Null** is the deepest hole: of the modal response at any position, or of a wall that cancels in the range of the mains.
- **Delay** goes on the source that is nearer, so that both arrive together at the first listening position.
- **Change** compares rank 1 with the placement you have now, if you gave one as `baseline`.
- **Peaks**: cuts up to the crossover belong on the subwoofer, those above it on the mains. Do not put all of them on both. They are predictions,
  so measure before you use any.

### Flush mounting removes the null at 122.5 Hz: PASS

```sh
python3 -m garage_audio.placement_optimizer_engine --preset flush-wall-mains-sbir-fix; echo "exit $?"
```

```text
Placement: PASS (flush-wall-mains-sbir-fix)
  Room       6.5 x 4.2 x 2.7 m (length, width, height), 74 m3, RT60 0.90 s, Schroeder 221 Hz
  Modes      168 from 20 to 250 Hz; per 1/3 octave 0 1 0 1 2 3 7 7 19 29 60 107
  Rank 1     mains (1.70, 0.18, 1.20) (2.50, 0.18, 1.20), sub (1.70, 0.50, 0.25): spread 3.00 dB, null -21.5 dB, delay 0.26 ms on the sub
  Rank 2     mains (1.70, 0.18, 1.20) (2.50, 0.18, 1.20), sub (1.70, 0.10, 0.25): spread 3.02 dB, null -21.5 dB, delay 0.82 ms on the mains
  Rank 3     mains (1.70, 0.18, 1.20) (2.50, 0.18, 1.20), sub (2.50, 0.50, 0.25): spread 3.08 dB, null -21.5 dB, delay 0.26 ms on the sub
  Current    mains (1.20, 0.70, 1.20) (3.00, 0.70, 1.20), sub (2.10, 0.40, 0.25): spread 3.71 dB, null -25.2 dB, delay 1.12 ms on the mains
  Change     spread +0.71 dB better, null +3.7 dB shallower
  Boundaries of the left main:
    front     0.18 m  null   476.4 Hz   -24.2 dB
    rear      6.32 m  null    13.6 Hz   -24.2 dB
    left      1.70 m  null    50.4 Hz   -24.2 dB
    right     2.50 m  null    34.3 Hz   -24.2 dB
    floor     1.20 m  null    71.5 Hz   -31.9 dB
    ceiling   1.50 m  null    57.2 Hz   -22.2 dB
Checks:
  [PASS] SAFETY_LIMITS_OK: All stated levels, gains, delays and times are inside the safety limits.
  [PASS] MODAL_SPACING_OK: No stacked modes and no marked gap in the 1/3-octave count.
  [PASS] PLACEMENT_FOUND: 960 usable placements were compared.
  [PASS] SBIR_PASSBAND_CLEAR: No wall puts a deep null between 80 and 250 Hz.
  [PASS] BASELINE_SBIR_NULL_REMOVED: Gone after the move: left and right main, front wall at 0.70 m: null at 122.5 Hz, about -24 dB.
Recommendations:
  - Put the mains at (1.70, 0.18, 1.20) and (2.50, 0.18, 1.20) and the subwoofer at (1.70, 0.50, 0.25), in metres from the left wall, the front wall and the floor.
  - Start with 0.26 ms of delay on the sub and check it by measurement.
  - Measure first, then cut what is left of the peaks: 26 Hz -7.2 dB Q 10.0, 79 Hz -8.2 dB Q 10.0, 82 Hz -9.6 dB Q 10.0, 151 Hz -10.1 dB Q 10.0, 165 Hz -7.1 dB Q 10.0, 184 Hz -9.8 dB Q 10.0. Never boost a null.
Assumptions:
  - The room is an empty box with parallel walls. Vehicles, shelves, open doors and light panels change the modes.
  - Speakers are points at their acoustic centre and radiate evenly in the bass.
  - Only the first quarter-wave null of each boundary is listed; odd multiples of it follow above.
  - The delay covers the path difference only. Crossover, DSP and amplifier latency come on top; measure them.
Read-only: nothing was changed. This is an estimate from stated values; measure at the listening positions before you apply any filter or delay.
exit 0
```

At 0.18 m the front wall cancels at 476.4 Hz instead of 122.5 Hz, and no EQ was needed for that. A null of -21.5 dB remains: it comes from the
room modes, not from a wall. The mains end up 0.8 m apart here, which is a narrow stereo image; limit `x_max` of the `main_region` to spread them.

### A boost into a null: FAIL

```sh
python3 -m garage_audio.placement_optimizer_engine --preset boost-to-fill-null-refused; echo "exit $?"
```

```text
Placement: FAIL (boost-to-fill-null-refused)
  Room       6.4 x 6.1 x 2.8 m (length, width, height), 109 m3, RT60 1.03 s, Schroeder 194 Hz
  Modes      242 from 20 to 250 Hz; per 1/3 octave 0 2 0 1 2 5 10 9 27 41 83 160
  Rank 1     mains (1.30, 1.50, 1.10) (4.80, 1.50, 1.10), sub (2.90, 6.10, 0.25): spread 3.49 dB, null -14.1 dB, delay 2.08 ms on the mains
  Rank 2     mains (1.30, 1.50, 1.10) (4.80, 1.50, 1.10), sub (2.90, 6.30, 0.25): spread 3.44 dB, null -14.4 dB, delay 2.61 ms on the mains
  Rank 3     mains (2.50, 0.10, 1.40) (3.60, 0.10, 1.40), sub (2.90, 6.10, 0.25): spread 3.50 dB, null -15.3 dB, delay 0.14 ms on the mains
  Boundaries of the left main:
    front     1.50 m  null    57.2 Hz   -24.2 dB
    rear      4.90 m  null    17.5 Hz   -24.2 dB
    left      1.30 m  null    66.0 Hz   -24.2 dB
    right     4.80 m  null    17.9 Hz   -24.2 dB
    floor     1.10 m  null    78.0 Hz   -31.9 dB
    ceiling   1.70 m  null    50.4 Hz   -22.2 dB
Checks:
  [FAIL] NULL_BOOST_FORBIDDEN: A boost of +6 dB at 95 Hz was requested. A null is a cancellation, so a boost only costs headroom and excursion. Move the source or treat the wall.
  [PASS] MODAL_SPACING_OK: No stacked modes and no marked gap in the 1/3-octave count.
  [PASS] PLACEMENT_FOUND: 7520 usable placements were compared.
  [PASS] SBIR_PASSBAND_CLEAR: No wall puts a deep null between 80 and 250 Hz.
Recommendations:
  - Put the mains at (1.30, 1.50, 1.10) and (4.80, 1.50, 1.10) and the subwoofer at (2.90, 6.10, 0.25), in metres from the left wall, the front wall and the floor.
  - Start with 2.08 ms of delay on the mains and check it by measurement.
  - Measure first, then cut what is left of the peaks: 80 Hz -10.1 dB Q 10.0, 107 Hz -5.0 dB Q 10.0, 113 Hz -9.6 dB Q 10.0, 123 Hz -6.9 dB Q 10.0, 155 Hz -6.3 dB Q 10.0, 167 Hz -8.9 dB Q 10.0. Never boost a null.
Assumptions:
  - The room is an empty box with parallel walls. Vehicles, shelves, open doors and light panels change the modes.
  - Speakers are points at their acoustic centre and radiate evenly in the bass.
  - Only the first quarter-wave null of each boundary is listed; odd multiples of it follow above.
  - The delay covers the path difference only. Crossover, DSP and amplifier latency come on top; measure them.
Read-only: nothing was changed. This is an estimate from stated values; measure at the listening positions before you apply any filter or delay.
exit 1
```

The placement itself is fine. The request for +6 dB is what fails the report.

### A shelf you cannot move

`trapped-sbir-midbass-null` ties the mains to a shelf 0.65 m from the wall. No position is free of the null, so the best one still gets a WARN.
These are the checks of its report:

```text
Checks:
  [PASS] SAFETY_LIMITS_OK: All stated levels, gains, delays and times are inside the safety limits.
  [PASS] MODAL_SPACING_OK: No stacked modes and no marked gap in the 1/3-octave count.
  [PASS] PLACEMENT_FOUND: 288 usable placements were compared.
  [WARN] SEVERE_SBIR_PASSBAND_NULL_WARN: left and right main, front wall at 0.65 m: null at 131.9 Hz, about -24 dB. Mount the speaker flush (< 0.25 m), pull it further out, or put a porous acoustic absorption panel on that wall. Do not boost the null with EQ.
```

Porous absorption has to be thick to work here. At 132 Hz a quarter wave is 0.65 m, so thin foam tiles do nothing; plan for deep mineral wool
panels, ideally with an air gap, and work them out with the [treatment planner](treatment-planner.md). The warning ends when the notch is
shallower than 10 dB, which takes a `wall_alpha` of about 0.54. That field covers all four walls, so raising it for one panel makes the rest of
the report too optimistic. Keep materials fire-rated and away from heaters, welding and grinding.

### Your own garage

Save this as `custom.json` and change the numbers:

```json
{
  "length_m": 7.0,
  "width_m": 5.5,
  "height_m": 2.7,
  "listening_positions": [
    {"name": "workbench", "x": 2.75, "y": 3.4, "z": 1.6},
    {"name": "doorway", "x": 2.0, "y": 5.0, "z": 1.6}
  ],
  "keep_outs": [
    {"name": "car", "x_min": 3.2, "x_max": 5.2, "y_min": 2.0, "y_max": 6.8, "z_min": 0.0, "z_max": 1.6},
    {"name": "garage_door", "x_min": 0.3, "x_max": 5.2, "y_min": 6.0, "y_max": 7.0, "z_min": 0.0, "z_max": 2.7}
  ],
  "baseline": {
    "left": {"x": 0.7, "y": 0.6, "z": 1.2},
    "right": {"x": 4.8, "y": 0.6, "z": 1.2},
    "sub": {"x": 2.75, "y": 0.4, "z": 0.25}
  },
  "crossover_hz": 80,
  "speaker_margin_m": 0.2,
  "requested_peq_gains_db": [-4.0, -2.5]
}
```

```sh
python3 -m garage_audio.placement_optimizer_engine --input custom.json
python3 -m garage_audio.placement_optimizer_engine --input custom.json --json
```

The first lines of the text report:

```text
Placement: PASS
  Room       7 x 5.5 x 2.7 m (length, width, height), 104 m3, RT60 1.00 s, Schroeder 196 Hz
  Modes      229 from 20 to 250 Hz; per 1/3 octave 0 1 1 1 1 6 7 10 25 42 82 149
  Rank 1     mains (1.30, 1.50, 1.10) (4.20, 1.50, 1.10), sub (3.30, 0.50, 0.25): spread 3.42 dB, null -14.9 dB, delay 2.34 ms on the mains
  Rank 2     mains (1.30, 1.50, 1.10) (4.20, 1.50, 1.10), sub (0.50, 5.70, 0.25): spread 3.46 dB, null -14.9 dB, delay 3.05 ms on the mains
  Rank 3     mains (1.30, 1.50, 1.10) (4.20, 1.50, 1.10), sub (4.50, 0.50, 0.25): spread 3.46 dB, null -14.9 dB, delay 3.51 ms on the mains
  Current    mains (0.70, 0.60, 1.20) (4.80, 0.60, 1.20), sub (2.75, 0.40, 0.25): spread 4.08 dB, null -24.6 dB, delay 0.59 ms on the sub
  Change     spread +0.66 dB better, null +9.6 dB shallower
```

The first lines of the JSON report:

```text
{
  "schema_version": 1,
  "kind": "placement_optimization",
  "applied": false,
  "live_sound_changed": false,
  "ok": true,
  "status": "PASS",
  "preset": null,
```

`--input -` reads from stdin. With `--json`, an invalid input also gives JSON, with `"status": "ERROR"` and an `error` object.

### All presets

```sh
python3 -m garage_audio.placement_optimizer_engine --all; echo "exit $?"
```

It prints all eight reports and this summary. The exit code is 1 because three presets are meant to fail:

```text
Summary:
  PASS  standard-2car-garage-21      ok
  PASS  single-car-woodshop          ok
  PASS  flush-wall-mains-sbir-fix    ok
  WARN  cube-garage-modal-cluster    MODAL_CLUSTER_WARN
  WARN  trapped-sbir-midbass-null    SEVERE_SBIR_PASSBAND_NULL_WARN
  FAIL  boost-to-fill-null-refused   NULL_BOOST_FORBIDDEN
  FAIL  impossible-keepout-zones     NO_VALID_PLACEMENT_FAIL
  FAIL  unsafe-limiter-and-playcap   UNSAFE_LIMITER_CEILING, PLAY_CAP_EXCEEDED
exit 1
```

## Presets

| Preset | Shows | Status |
|---|---|---|
| `standard-2car-garage-21` | 6.4 x 6.1 x 2.8 m, a parked car and the door travel as keep-outs | PASS |
| `single-car-woodshop` | 6.0 x 3.4 x 2.6 m, with a workbench and a table saw | PASS |
| `flush-wall-mains-sbir-fix` | From 0.70 m to less than 0.20 m from the wall | PASS |
| `cube-garage-modal-cluster` | 4.0 x 4.0 x 3.9 m: modes pile up at 42.9, 60.6 and 85.8 Hz | WARN |
| `trapped-sbir-midbass-null` | A fixed shelf 0.65 m from the wall | WARN |
| `boost-to-fill-null-refused` | +6 dB requested at 95 Hz | FAIL |
| `impossible-keepout-zones` | Keep-outs fill the room, so nothing is free | FAIL |
| `unsafe-limiter-and-playcap` | Limiter at 0 dBFS, 300 minutes of playing | FAIL |

## JSON input

One object, at most 256 KiB and 12 levels deep. Unknown fields, duplicate keys, `NaN` and `Infinity` are refused. Lengths are in metres.

| Field | Default | Allowed |
|---|---|---|
| `preset` | none | A preset name; the other fields replace its values |
| `length_m`, `width_m`, `height_m` | required without a preset | 1.5 to 20 each, at most 500 m³ together |
| `listening_positions` | required without a preset | 1 to 8 objects with `name`, `x`, `y`, `z`; the first is the primary position |
| `keep_outs` | none | Up to 32 objects with `name`, `x_min`, `x_max`, `y_min`, `y_max`, `z_min`, `z_max` |
| `baseline` | none | Today's placement: `left`, `right` and `sub`, each with `x`, `y`, `z` |
| `main_region`, `sub_region` | none | A box to search in; `name` is optional, and it may be flat. `main_region` is for the left speaker, the right one mirrors it |
| `wall_alpha`, `floor_alpha`, `ceiling_alpha` | 0.12, 0.05, 0.15 | Absorption, above 0 and up to 1 |
| `crossover_hz` | 80 | 40 to 200 |
| `speed_of_sound_mps` | 343 | 300 to 400 |
| `wall_clearance_m`, `speaker_margin_m` | 0.1, 0.1 | 0 to 2 |
| `grid_step_m` | 0.4 | 0.1 to 1; a fine grid in a big room takes much longer |
| `top_n` | 3 | 1 to 10 |
| `alignment_reference` | `primary` | `primary` or `average` of all positions |

These fields describe your settings and are only checked against the [limits](#safety-invariants): `limiter_dbfs` (-1), `sweep_ceiling_dbfs` (-12),
`identify_ceiling_dbfs` (-20), `play_cap_minutes` (240), `delay_ms`, `requested_peq_gains_db` (a list of up to 32),
`requested_null_boost_db` and `requested_null_boost_hz`.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | PASS or WARN |
| `1` | FAIL: a safety limit is broken or no placement is possible. With `--all`: at least one preset fails |
| `2` | Invalid input or wrong arguments |

The code stays the verdict when the reader of a pipe leaves early, as with `| head`. In a script, use `set -o pipefail` to see it.

## Safety invariants

Outside these limits the report is a FAIL. No option turns them off.

| Limit | Value | Why |
|---|---|---|
| EQ gain | At most 0.0 dB, cut-only | A boost costs headroom and excursion |
| Boost into a null | Never | A cancellation cannot be filled |
| Limiter ceiling | -12.0 to -0.1 dBFS | Keeps peaks below full scale |
| Delay | 0.0 to 20.0 ms | Never negative: the other source is delayed instead |
| Sweep level | At most -12.0 dBFS | Protects drivers and ears while measuring |
| Identify level | At most -20.0 dBFS | The same, for the tone that identifies a channel |
| Play cap | At most 240 minutes | Limits heat and exposure |

The engine checks the values you state. It does not set a limiter or stop playback, and a PASS says nothing about how loud it is: see the
[limiter advisor](limiter-advisor.md) and the [hearing safety advisor](hearing-safety-advisor.md).

## From Python

```python
from garage_audio.placement_optimizer_engine import optimize_placement

report = optimize_placement('standard-2car-garage-21', crossover_hz=100)
print(report.status, report.best.left, report.best.sub, report.best.delay_ms)
```

An invalid value raises `PlacementOptimizerError`, a `ValueError` that names the field. `report.to_dict()` is the JSON report.

## Model limits

- The room is an empty box with parallel walls. A car, shelves, an open door or light panels change the modes, so expect measured peaks and nulls
  to sit elsewhere. For an open door, see the [open door advisor](open-door-advisor.md).
- Only the first null of each wall is judged. The next one is at three times its frequency: at 1.50 m, 57.2 Hz is below the crossover, but
  171.5 Hz is not. It is usually weaker, because the reflection has a longer way to go. `SBIR_PASSBAND_CLEAR` does not cover it.
- The depth of a null is the worst case, with the listener straight in front of that wall. Side walls are often milder.
- Floor and ceiling are listed but not judged, because their null also depends on the height of your ears.
- The delay covers the distance only. Crossover, DSP and amplifier add their own.

## After the move

1. Move the speakers, secure them, and keep cables off walkways.
2. Measure at every listening position with the [measurement workflow](measurement-workflow.md), at a low level.
3. Set delay and polarity from that measurement.
4. Cut the peaks that are left. Leave the nulls alone.

Related pages: the [placement advisor](placement-advisor.md) also scores the stereo triangle, the
[SBIR and reflection advisor](sbir-reflection-advisor.md) looks at one speaker and its reflections in detail, the
[multi-subwoofer optimizer](multisub-optimizer.md) handles 2 to 4 subwoofers, and [room acoustics](room-acoustics.md) explains the basics.
