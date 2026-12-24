# Placement advisor

The placement advisor answers three questions before you move anything: how good is this placement of two speakers and the
seat, where would they be better, and is a finished plan sound. The code is in `garage_audio/placement_advisor.py`
(standard library only). It is available from Python and as three [Ops MCP tools](#ops-mcp-tools).

**The safety rule: a null is never boosted.** It is fixed by moving a speaker, a subwoofer or the seat.

It is read-only: it plays nothing, records nothing, opens no file or device, writes nothing and applies nothing. Every
result is marked `"applied": false`. It calculates from the dimensions you give it and measures nothing.

For room modes and boundary nulls in more detail, see [room acoustics](room-acoustics.md); for the measurement afterwards,
the [measurement workflow](measurement-workflow.md).

## Coordinates

All positions are in metres, seen from the seat, facing the speakers:

| Field | From | Runs along |
|---|---|---|
| `x_m` | The left wall | The width |
| `y_m` | The front wall, which is the wall **behind the speakers** | The length |
| `z_m` | The floor | The height |

```text
              front wall (y = 0)
        +--------------------------+
        |    L                R    |
 left   |                          |
 wall   |                          |
 (x = 0)|           seat           |
        |                          |
        +--------------------------+
              rear wall (y = length_m)
```

A speaker position is its acoustic centre on the front baffle. The listener position is that of the ears. The left speaker
has the smaller `x_m`, and the seat has a larger `y_m` than both speakers.

## Input

| Field | Limits |
|---|---|
| `room.length_m`, `room.width_m` | 1.5 to 30 m |
| `room.height_m` | 1.8 to 12 m |
| `speakers.left`, `speakers.right`, `listener` | An object with `x_m`, `y_m` and `z_m`, at least 0.05 m from every surface |
| `speakers.toe_in_deg` | Optional, 0 to 60 degrees. Compared with the recommended toe-in |
| `speakers.speaker_depth_m` | Optional, 0.05 to 1.5 m. Checks that the cabinet fits in front of the wall |
| `speakers.subwoofer` or `speakers.subwoofers` | Optional: one position, or a list of at most 4. Not both |
| `rt60_s` | Optional, 0.05 to 10 s. Adds the [reverberation estimate](#reverberation) |
| `preferred_angle_deg` | Optional, 45 to 75 degrees, default 60 |

The speakers must be more than 0.3 m apart, and the seat more than 0.3 m from every speaker and subwoofer. A text, `true`,
NaN, an infinity, a missing or an unknown field is refused.

## What is evaluated

### Stereo triangle

- **Distances.** From each speaker to the ears, in three dimensions. The difference is given in metres and, at 343 m/s, in
  milliseconds. More than 0.1 ms gives a warning, because the centre image moves to the nearer speaker.
- **Stereo angle.** The angle between the speakers at the seat, seen from above. 60 degrees is ideal; below 45 it is too
  narrow and above 75 too wide, which gives a warning.
- **Side walls.** The distance of each speaker from its own side wall. A difference of more than 0.15 m gives a warning.
- **Toe-in.** `recommended_toe_in_deg` aims each speaker at the seat. It is a starting point. A given toe-in that is more
  than 10 degrees off gives a warning.

### Boundary nulls (SBIR)

Sound that is reflected by a surface behind or beside a speaker cancels part of the direct sound. The lowest cancellation is
near the frequency at which the distance is a quarter of a wavelength:

```text
null frequency = 343 / (4 * distance)
```

It is calculated for the front wall, the nearest side wall, the floor and the ceiling, for each speaker and subwoofer. A
speaker 0.8 m from the front wall has this null at 107 Hz.

**Stacked nulls** are the ones to avoid: if two distances differ by at most 15 %, both nulls reinforce into one deep dip. The
result lists each such pair in `stacked_nulls` and recommends a distance that pulls them apart. `stagger_score` is 100 if
all distances differ by at least 30 %; two equal ones cost 50 points.

For a subwoofer, a front or side wall null below 120 Hz is within its range and gives a warning. Moving it closer than
0.71 m to that wall raises the null above it.

### Room modes at the seat

| Finding | When | Effect |
|---|---|---|
| Centre null | Seat at 47 to 53 % of the length | In the null of the first length mode: weak bass. Warning |
| Wall buildup | Seat less than 0.5 m from the rear or a side wall | Bass builds up. Warning |
| 38 % rule | Seat within 4 % of the length of 38 %, counted from the front or the rear wall | A good place to start |

The middle of the **width** is also a null, of the odd width modes. A symmetric stereo setup needs it, so it is a note and
costs little. `axial_modes` lists the first two modes of each dimension with their relative pressure at the seat: 1 at a
wall, 0 in a null.

### Reverberation

With `rt60_s`, the result has the critical distance, at which direct and reverberant sound are equally loud, and the ratio
of the two at the farther speaker:

```text
critical distance = 0.057 * sqrt(volume / RT60)
direct to reverberant = 20 * log10(critical distance / listening distance)
```

Below -12 dB there is a warning. The estimate is for a source that radiates equally in all directions; real speakers do
better.

## Score

The score goes from 0 to 100. From 80 it is `good`, from 60 `fair`, below that `poor`.

| Part | Weight | Lowered by |
|---|---|---|
| `stereo_triangle` | 40 % | An angle other than the preferred one, unequal distances, uneven side walls, less than 1.5 m between the speakers |
| `sbir_stagger` | 30 % | Boundary distances that are alike; the mean of both speakers |
| `modal` | 30 % | The centre null, a seat close to a wall, distance from the 38 % points |
| `reverberation` | 10 %, only with `rt60_s` | A direct to reverberant ratio below -6 dB. The other three then share 90 % |

Subwoofers do not change the score. A poor placement is a normal result with `warnings` and `recommendations`, not an error.

## Search

`optimize_placement` compares symmetric placements on a fixed grid: the distance to the front wall, the distance to the side
walls and the stereo angle, up to 12 degrees either side of the preferred one. The angle sets the distance of the seat, which
is always in the middle of the width. The same input always gives the same result.

| Constraint | Default | Limits |
|---|---|---|
| `min_wall_clearance_m`, for the speakers and the seat | 0.4 | 0.2 to 3 m |
| `max_front_wall_m`, from the front wall to the speakers | 1.5 | 0.2 to 10 m, not below the clearance |
| `ear_height_m` | 1.1 | 0.2 m to 0.2 m below the ceiling |
| `speaker_height_m` | 1.1 | 0.2 m to 0.2 m below the ceiling |
| `preferred_angle_deg` | 60 | 45 to 75 degrees |
| `rt60_s` | None | 0.05 to 10 s |
| `max_candidates`, grid points to compare | 500 | 1 to 1000 |
| `top_n`, placements to return | 5 | 1 to 20 |

The candidates are sorted by score, best first. Each has its `rank`, the full evaluation and `setup_notes` for the tape
measure. The best ones are often close to each other in score: take the one that suits the room. If nothing fits, the search
is refused with the code `infeasible`.

## Audit

`audit_placement_plan` checks a result of the other two functions or tools, or a hand-made plan with `room`, `speakers`,
`listener` and `"applied": false`. Whatever is missing or cannot be confirmed is a violation. It does not raise for a bad
plan.

| Check | Fails if |
|---|---|
| `structure` | The plan is not an object, has no placement, is malformed, too large or nested too deeply |
| `applied_flag` | The plan is not marked `"applied": false`, or any part of it is marked otherwise |
| `finite_numbers` | Any number is NaN, infinite or far out of range |
| `room_dimensions` | A dimension is missing or outside the limits, or a candidate has another room than the plan |
| `coordinates` | A coordinate is not a finite number; `true` is not a number |
| `room_bounds` | A position is not inside the room |
| `clearances` | A speaker is less than 0.1 m, the seat less than 0.2 m or a subwoofer less than 0.05 m from a surface |
| `overlap` | A speaker or subwoofer is 0.3 m or less from the seat |
| `stereo_separation` | The speakers are 0.3 m or less apart |
| `dsp_boosts` | A gain, boost, trim, preamp or volume field is above 0, or is not a number |
| `live_audio_fields` | A field asks to play, apply, write, start or execute something, unless it is `false` or `null` |

The result has `ok` and `safe`, which are always the same, `applied`, `checks`, `violations` and `warnings`. A plan that is
sound but poor passes with warnings. What a plan says about itself, such as its own score or `"safe": true`, does not count.

## Ops MCP tools

| Tool | Arguments | Returns |
|---|---|---|
| `placement_evaluate` | `room`, `speakers`, `listener`; optional `rt60_s`, `preferred_angle_deg` | `evaluation` |
| `placement_optimize` | `room`; optional: the [constraints](#search) | `optimization` |
| `placement_audit` | `plan` | `safe` and `audit` |

All three are read-only and work without write access. Every result also has `applied`, `playback_started` and
`live_sound_changed`, all `false`. See the [MCP guide](guides/mcp.md#speaker-and-seat-placement).

### placement_evaluate

```json
{
  "room": {"length_m": 6, "width_m": 4, "height_m": 2.5},
  "speakers": {
    "left": {"x_m": 0.8, "y_m": 0.8, "z_m": 1.1},
    "right": {"x_m": 3.2, "y_m": 0.8, "z_m": 1.1}
  },
  "listener": {"x_m": 2, "y_m": 3, "z_m": 1.1},
  "rt60_s": 0.4
}
```

A good triangle, but the seat is in the centre null and each speaker is equally far from two walls. Parts of `evaluation`:

```json
{
  "applied": false,
  "score": 60.5,
  "rating": "fair",
  "score_components": {"stereo_triangle": 94.4, "sbir_stagger": 45.5, "modal": 25.0, "reverberation": 74.5},
  "warnings": [
    "The seat is at 50% of the room length, in the null of the first length mode",
    "Both speakers: front wall and side wall are almost equally far, so their nulls at 107 and 107 Hz reinforce into one deep dip"
  ],
  "recommendations": [
    "Move the seat to about 2.28 m from the front wall (now 3.00 m), off the 50% centre null",
    "Stagger the front wall and side wall distances: move both speakers to about 0.65 m from the front wall (now 0.80 m)"
  ]
}
```

Each recommendation looks at one problem. Evaluate again after a move, because it also changes the stereo angle.

### placement_optimize

```json
{"room": {"length_m": 6, "width_m": 4, "height_m": 2.5}, "top_n": 1}
```

Parts of `optimization`:

```json
{
  "applied": false,
  "search": {"grid_points": 448, "feasible": 448, "returned": 1},
  "candidates": [
    {
      "rank": 1,
      "speakers": {
        "left": {"x_m": 0.4, "y_m": 0.71, "z_m": 1.1},
        "right": {"x_m": 3.6, "y_m": 0.71, "z_m": 1.1}
      },
      "listener": {"x_m": 2.0, "y_m": 3.48, "z_m": 1.1},
      "score": 94.6,
      "rating": "good"
    }
  ]
}
```

### placement_audit

A hand-made plan with the seat behind the rear wall and a boost:

```json
{
  "plan": {
    "applied": false,
    "room": {"length_m": 6, "width_m": 4, "height_m": 2.5},
    "speakers": {
      "left": {"x_m": 0.8, "y_m": 0.8, "z_m": 1.1},
      "right": {"x_m": 3.2, "y_m": 0.8, "z_m": 1.1}
    },
    "listener": {"x_m": 2, "y_m": 6.4, "z_m": 1.1},
    "gain_db": 3
  }
}
```

The call succeeds, and the plan is unsafe. The result, without the list of checks:

```json
{
  "ok": true,
  "safe": false,
  "audit": {
    "ok": false,
    "safe": false,
    "applied": false,
    "violations": [
      "The plan has a gain, boost or volume above 0 dB",
      "listener: is not inside the room",
      "listener: has no clearance to a wall, the floor or the ceiling"
    ],
    "warnings": []
  },
  "applied": false,
  "playback_started": false,
  "live_sound_changed": false
}
```

## From Python

```python
from garage_audio import placement_advisor

room = {'length_m': 6, 'width_m': 4, 'height_m': 2.5}
best = placement_advisor.optimize_placement(room, top_n=3)['candidates'][0]
report = placement_advisor.evaluate_placement(room, best['speakers'], best['listener'], rt60_s=0.4)
audit = placement_advisor.audit_placement_plan(report)
```

Input that cannot be judged raises `PlacementAdvisorError`, a `ValueError` with a `code`: `invalid_argument`, or `infeasible`
if no placement fits.

## Limitations

- **The room is an empty rectangular box.** Furniture, doors, slopes, alcoves and a car in the garage are not considered.
- The null frequencies are estimates. Their depth depends on the surface and on the directivity of the speaker, which the
  advisor does not know.
- The score is a rule of thumb for comparing placements in one room, not a prediction of the sound.
- The search finds symmetric placements only and does not place subwoofers. See
  [multiple subwoofers](multisub-optimizer.md).
- The audit does not compare the subwoofers with the speakers or with each other, so two at the same place are not noticed.
- It cannot know whether a position is usable: check doors, cables and walkways yourself. Then measure.
