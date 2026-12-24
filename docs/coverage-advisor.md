# Coverage advisor

`garage-audio coverage` estimates where aimed speakers can be heard clearly in a garage or workshop: how much treble is
lost off the axis, how much of the sound is reverberation, and where two speakers disturb each other. It suggests what to
turn, tilt, move or delay, and checks a finished plan. The code is in `garage_audio/coverage_advisor.py` (standard library
only).

**The safety rule: aim, move or delay speakers, never boost.** Every gain in a plan is 0 dB or less, and every limiter
stays on. See [safety](#safety).

It is read-only: it plays nothing, reads no device, writes nothing and applies nothing. Every report is marked
`"applied": false` and `"live_sound_changed": false`.

**These are estimates to aim speakers by, not a measurement.** Listen and measure afterwards. See the
[limitations](#limitations).

For the distance to walls and the room modes, see the [placement advisor](placement-advisor.md) and
[room acoustics](room-acoustics.md); to measure the RT60, [room decay](room-decay.md); to shorten it, the
[treatment planner](treatment-planner.md); for delays between separate players, [zone sync](zone-sync.md).

## Quick start

```sh
garage-audio coverage evaluate garage.json
garage-audio coverage map workshop.json
garage-audio coverage audit plan.json
```

[Worked examples](#worked-examples) shows the three files.

## Coordinates

- Positions are metres from one floor corner: `x_m` along the length, `y_m` along the width, `z_m` up.
- `azimuth_deg` is 0 along x and 90 along y. `elevation_deg` is 0 for level; **a speaker tilted down has a negative one**.
- Levels are relative: 0 dB is what a speaker without a cut gives at 1 m on its axis. They are not sound pressure levels
  of your room and say nothing about how loud is safe.

## Worked examples

Every output ends with a line that repeats the safety rule. It is left out here.

### Two bookshelf speakers and one bench

Two speakers hang on the end wall of a two-car garage and look straight ahead. The bench is nearer to the left one.
Save this as `garage.json`:

<!-- file: garage.json -->
```json
{
  "room": {"length_m": 7, "width_m": 6, "height_m": 2.8, "surface_class": "drywall"},
  "speakers": [
    {
      "name": "Left", "type": "piston", "x_m": 0.3, "y_m": 1, "z_m": 2.2, "azimuth_deg": 0, "elevation_deg": 0,
      "woofer_diameter_mm": 165, "tweeter_diameter_mm": 25, "crossover_hz": 2500
    },
    {
      "name": "Right", "type": "piston", "x_m": 0.3, "y_m": 5, "z_m": 2.2, "azimuth_deg": 0, "elevation_deg": 0,
      "woofer_diameter_mm": 165, "tweeter_diameter_mm": 25, "crossover_hz": 2500
    }
  ],
  "zones": [
    {"name": "Workbench", "x_m": 2.5, "y_m": 2.6, "ear_height_m": 1.6, "primary": true}
  ]
}
```

<!-- output: exit 1 -->
```sh
garage-audio coverage evaluate garage.json
```

```text
Coverage of 2 speakers in 1 zones (levels in dB, relative)
  Workbench (primary): direct -7.9, 4 kHz -0.4 off axis, direct to reverberant -13.5, intelligibility reverberant
    Left: 2.79 m, 38 degrees off the axis, -10.1, after 8.1 ms
    Right: 3.31 m, 48 degrees off the axis, -12.0, after 9.7 ms
Adjustments:
  Left: turn 36 degrees counter-clockwise seen from above, tilt 12.4 degrees down, set the delay to 1.53 ms (aims at Workbench: at most 0 instead of 38 degrees off the axis; less comb filtering with the other speakers)
  Right: turn 47.5 degrees clockwise seen from above, tilt 10.4 degrees down (aims at Workbench: at most 0 instead of 48 degrees off the axis)
  Verdict with all of them: WARN
Verdict: FAIL
  pass     mounting: Every speaker has clearance to the floor, the ceiling and the zones.
  pass     room_acoustics: The reverberation of the room is stated.
  pass     hf_coverage: Every zone gets 4000 Hz within 6 dB of the axis.
  fail     interference
  warn     intelligibility
Violation: Workbench: Left and Right arrive 1.5 ms apart and 1.9 dB different, which causes severe comb filtering.
Warning: Workbench: speech is hard to follow (clarity C50 about -3.7 dB).
Recommended:
  - Fix a speaker above head height to the structure with a bracket rated for its weight and a separate safety cable.
  - Delay the nearer speaker, or serve the zone with only one speaker.
  - Move a speaker nearer to the zone or add absorption to the room; more level does not help.
  - Look at the adjustments, change one thing at a time by hand, and listen.
```

The sound of the right speaker comes 1.5 ms after that of the left one and is nearly as loud, so some frequencies cancel.
The adjustments belong together. With all of them the comb filtering is gone; the warning that stays is the bare room,
which no aiming and no level can fix.

### A bench and a car bay

Each area has its own speaker with a waveguide or a horn. Save this as `workshop.json`:

<!-- file: workshop.json -->
```json
{
  "room": {"length_m": 7, "width_m": 6, "height_m": 2.8, "surface_class": "treated"},
  "speakers": [
    {
      "name": "Bench", "type": "waveguide", "x_m": 0.3, "y_m": 1.5, "z_m": 2.2, "azimuth_deg": 0, "elevation_deg": -25,
      "horizontal_deg": 90, "vertical_deg": 60, "di_db": 8
    },
    {
      "name": "Car bay", "type": "horn", "x_m": 6.7, "y_m": 4.8, "z_m": 2.2, "azimuth_deg": 180, "elevation_deg": -25,
      "horizontal_deg": 90, "vertical_deg": 60, "di_db": 8, "level_db": -3
    }
  ],
  "zones": [
    {"name": "Workbench", "x_m": 1.8, "y_m": 1.5, "ear_height_m": 1.6, "primary": true},
    {"name": "Car hood", "x_m": 5, "y_m": 4.8, "ear_height_m": 1.6}
  ]
}
```

`evaluate` gives it the verdict `pass`. The map shows the rest of the floor:

<!-- output: exit 0 -->
```sh
garage-audio coverage map workshop.json
```

```text
Direct level in dB at 1.2 m, cells of 0.7 x 0.6 m; x to the right, y upwards; * dead spot, ! hot spot
 -19.0*  -17.8   -16.7   -15.5   -14.2   -12.9   -11.5   -10.6   -11.7   -15.7*
 -18.4   -17.1   -15.9   -14.7   -13.4   -11.9   -10.1    -8.4    -9.0   -14.4*
 -17.8   -16.3   -15.0   -13.9   -12.8   -11.5    -9.9    -8.3    -8.9   -14.2*
 -16.9*  -15.1   -13.7   -12.9   -12.3   -11.6   -10.7   -10.1   -11.3   -14.9*
 -15.8*  -13.3   -11.8   -11.4   -11.6   -11.7   -11.8   -12.1   -13.5   -15.7
 -14.2*  -10.6    -9.2    -9.6   -10.6   -11.6   -12.4   -13.4   -14.7   -16.3
 -12.7*   -7.4    -6.5!   -8.0    -9.7   -11.3   -12.6   -13.9   -15.2   -16.6
 -12.0*   -5.7!   -5.3!   -7.3    -9.5   -11.3   -12.8   -14.2   -15.5   -16.8
 -12.9*   -7.5    -6.6!   -8.1   -10.0   -11.7   -13.3   -14.6   -15.9   -17.1
 -14.6*  -10.9    -9.4   -10.0   -11.2   -12.6   -14.0   -15.2   -16.4   -17.4
Spread 4.4 dB with the reverberation, 13.7 dB direct; worst 4 kHz loss -21.7 dB; direct to reverberant -10.1 to 4.2 dB
Verdict: WARN
  pass     mounting: Every speaker has clearance to the floor, the ceiling and the zones.
  pass     room_acoustics: The reverberation of the room is stated.
  warn     uniformity
  warn     dead_spots
Warning: The direct sound differs by 13.7 dB over the floor.
Warning: 12 of 100 cells are dead spots.
Recommended:
  - Fix a speaker above head height to the structure with a bracket rated for its weight and a separate safety cable.
  - Turn down or aim away the speaker at the hot spots, or add one near the dead spots; do not boost.
  - Aim a speaker at the dead spots that matter, or add a delayed fill there.
```

The dead spots are beside and behind the speakers, where nobody works, so nothing has to change. The bottom row of the
map is the wall where y is 0.

### Audit of a plan

This plan turns a speaker towards the bench, which is right, and boosts the treble, which is not. Save it as `plan.json`:

<!-- file: plan.json -->
```json
{
  "room": {"length_m": 6, "width_m": 4, "height_m": 2.6, "rt60_s": 0.6},
  "speakers": [
    {
      "name": "Bench", "type": "waveguide", "x_m": 0.3, "y_m": 2, "z_m": 2.2, "azimuth_deg": 60, "elevation_deg": 0,
      "horizontal_deg": 90, "vertical_deg": 60, "q": 6
    }
  ],
  "zones": [
    {"name": "Workbench", "x_m": 2, "y_m": 2, "ear_height_m": 1.6, "primary": true}
  ],
  "adjustments": [
    {"speaker": "Bench", "toe_in_delta_deg": -60, "downward_tilt_delta_deg": 19}
  ],
  "eq": [
    {"speaker": "Bench", "freq_hz": 3150, "gain_db": -3, "q": 1.4},
    {"speaker": "Bench", "freq_hz": 8000, "gain_db": 4, "q": 1}
  ],
  "claimed": {"verdict": "pass"}
}
```

<!-- output: exit 1 -->
```sh
garage-audio coverage audit plan.json
```

```text
Verdict: FAIL
  pass     structure: The plan is complete.
  pass     claims: The claimed results are those of the plan.
  fail     eq_cut_only
  pass     mounting: Every speaker has clearance to the floor, the ceiling and the zones.
  pass     room_acoustics: The reverberation of the room is stated.
  pass     hf_coverage: Every zone gets 4000 Hz within 6 dB of the axis.
  pass     interference: No two speakers comb in a zone.
  pass     intelligibility: The direct sound is clear enough in every zone.
Violation: eq[1]: boosts 8000 Hz by 4 dB.
Recommended:
  - Remove every boost: aim or move the speaker instead. EQ stays at or below 0 dB.
  - Fix a speaker above head height to the structure with a bracket rated for its weight and a separate safety cable.
```

The aim alone brings the treble back. Without the second filter the plan passes. To let a script stop at such a plan:

```sh
garage-audio coverage audit plan.json || exit 1
```

## Commands

| Action | What it does |
|---|---|
| `evaluate` | Judges the speakers for every work zone and suggests adjustments |
| `map` | Level, treble and direct sound on a grid over the floor |
| `audit` | Checks a plan with its adjustments, filters and claimed results |

Each takes one JSON file, as `INPUT` or with `--input PATH`; `-` reads the standard input. A file can have up to 1 MiB.
`--json` prints JSON, also for a refusal (but not for a usage error).

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | The verdict is `pass` or `warn` |
| 1 | The verdict is `fail`, or the file cannot be read or is not JSON |
| 2 | A usage error, or a refused value for `evaluate` and `map` |

For `audit`, a refused value is a violation, so the status is 1. With `--json`, a refusal is
`{"ok": false, "error": {"code", "message"}}`. The codes are `invalid_argument` and `missing_parameter` with status 2, and
`file_unreadable` and `invalid_file` with status 1.

## Input

An unknown field is refused, so a typing error is not silently ignored. `true`, NaN and infinite values are never accepted
as numbers.

| Object | `evaluate` | `map` | `audit` |
|---|---|---|---|
| `room` | Required | Required | Required |
| `speakers`, 1 to 8 | Required | Required | Required |
| `zones`, 1 to 12 | Required | Optional, only located on the grid | Required |
| `grid_x`, `grid_y`, `listener_height_m` | | Optional | |
| `adjustments`, `eq`, `claimed` | | | Optional, see [audit](#audit) |

### Room

| Field | Range | Meaning |
|---|---|---|
| `length_m`, `width_m` | 1 to 50 | Required |
| `height_m` | 1.8 to 12 | Required |
| `rt60_s` | 0.1 to 15 | The measured reverberation time |
| `surface_class` | `concrete`, `drywall`, `furnished` or `treated` | What the room is made of, if there is no measurement |

Give `rt60_s` or `surface_class`, not both. Without either, bare concrete is assumed, with a warning. A measurement is
much better than a class. An RT60 that is too short to be possible in the room is refused.

### Speakers

| Field | For | Range | Meaning |
|---|---|---|---|
| `name` | All | Up to 64 characters | Required, different for each speaker |
| `type` | All | `piston`, `waveguide` or `horn` | Required |
| `x_m`, `y_m`, `z_m` | All | Inside the room | Required |
| `azimuth_deg` | All | -180 to 180 | Required |
| `elevation_deg` | All | -90 to 90 | Required |
| `level_db` | All | -40 to 0, default 0 | Turns the speaker down. **A boost is refused** |
| `delay_ms` | All | 0 to 50, default 0 | Delay that is already set |
| `woofer_diameter_mm` | `piston` | 50 to 500 | Required: the part that moves, not the frame |
| `tweeter_diameter_mm` | `piston` | 10 to 200 | Required, smaller than the woofer |
| `crossover_hz` | `piston` | 300 to 8000 | Required |
| `horizontal_deg`, `vertical_deg` | `waveguide`, `horn` | 10 to 180 | Required: the full nominal angles, such as 90 by 60 |
| `di_db` or `q` | `waveguide`, `horn` | 0 to 25, or 1 to 316 | Exactly one: `di_db = 10 * log10(q)` |
| `pattern_control_hz` | `waveguide`, `horn` | 250 to 8000, default 1000 | Below it the pattern gets wider |

Use `piston` for an ordinary speaker with a dome on a flat front. `waveguide` and `horn` are calculated the same way.

### Zones

| Field | Range | Meaning |
|---|---|---|
| `name` | Up to 64 characters | Required, different for each zone |
| `x_m`, `y_m` | Inside the room | Required |
| `ear_height_m` | 0.2 to 3 | Required: about 1.6 for standing, 1.2 for sitting |
| `primary` | `true` or `false` | Whether the zone is judged strictly. If no zone is primary, all are |

Two positions must be at least 0.1 m apart.

### Grid

| Field | Range | Meaning |
|---|---|---|
| `grid_x`, `grid_y` | 2 to 20, default 10 | Cells along the length and along the width |
| `listener_height_m` | 0.2 to 3, default 1.2 | Height of the ears, below the ceiling |

## The model

All values are for the octave bands from 250 to 8000 Hz. Single numbers are means over 500 to 4000 Hz, where speech is. The
speed of sound is 343 m/s.

### Direct sound

In the open, the level falls by 6 dB each time the distance doubles:

```text
direct_db = level_db - 20 * log10(distance) + off_axis_db
arrival_ms = 1000 * distance / 343 + delay_ms
```

### Pistons

A cone or dome sends its sound forward in a narrower beam when it is large compared with the wavelength:

```text
ka = 2 * pi * a / lambda                                  (a: radius, lambda = 343 / frequency)
off_axis_db = 20 * log10(|2 * J1(ka * sin(theta)) / (ka * sin(theta))|)
Q = ka^2 / (1 - J1(2 * ka) / ka)                          (on the axis)
```

`J1` is the Bessel function of the first kind. The woofer counts below `crossover_hz` and the tweeter from it up. Behind
the speaker, up to 20 dB more are taken off for the shadow of the box. Nothing is counted below -30 dB, since reflections
fill the gaps of a pattern.

### Waveguides and horns

A horn holds its angle where it is large enough, and loses 6 dB at half of its nominal angle:

```text
wider = max(pattern_control_hz / frequency, 1)
off_axis_db = -6 * ((2 * horizontal / (horizontal_deg * wider))^2 + (2 * vertical / (vertical_deg * wider))^2)
Q = max(q * min(frequency / pattern_control_hz, 1)^2, 1)
```

The loss in dB at 45 degrees off the axis shows the difference:

| Source | 1000 Hz | 2000 Hz | 4000 Hz | 8000 Hz |
|---|---|---|---|---|
| Piston of 25 mm | 0.0 | -0.1 | -0.5 | -1.9 |
| Piston of 100 mm | -0.5 | -1.9 | -8.7 | -17.6 |
| Piston of 165 mm | -1.3 | -5.5 | -22.3 | -23.9 |
| Piston of 300 mm | -4.5 | -30 (floor) | -25.9 | -30 (floor) |
| Horn of 90 degrees | -6.0 | -6.0 | -6.0 | -6.0 |

So a large cone needs a low crossover. For a bench off to the side, use a small dome or a wide horn, or turn the speaker.

### Room

```text
a = 0.161 * V / (S * RT60)                                (mean absorption, Sabine)
R = S * a / (1 - a)                                       (room constant in m2)
D_c = 0.141 * sqrt(Q * R)                                 (critical distance in m)
D/R = 10 * log10(Q_listener * R / (16 * pi * d^2))        (direct to reverberant in dB)
```

`V` is the volume, `S` the area of all surfaces and `d` the distance. `Q_listener` is `Q` less the loss off the axis. At the
critical distance on the axis, direct and reverberant sound are equally loud; further away, the room wins. For the garage
of 7 x 6 x 2.8 m at 1000 Hz:

| `surface_class` | RT60 | R | D_c with a Q of 2 | D_c with a DI of 8 dB |
|---|---|---|---|---|
| `concrete` | 6.0 s | 3.2 m2 | 0.36 m | 0.63 m |
| `drywall` | 2.9 s | 6.9 m2 | 0.52 m | 0.93 m |
| `furnished` | 0.5 s | 52.3 m2 | 1.44 m | 2.56 m |
| `treated` | 0.2 s | 148.6 m2 | 2.43 m | 4.32 m |

Turning a speaker up raises both kinds of sound and changes nothing here. Only a shorter distance, a better aim or more
absorption does.

### Clarity

The first 50 ms of the sound help to follow speech, the rest covers it. `clarity_c50_db` is the ratio of the two:

| `intelligibility` | C50 |
|---|---|
| `high` | 2 dB or more |
| `moderate` | -2 dB or more |
| `reverberant` | -7 dB or more |
| `poor` | Less |

### Two speakers in one zone

The same signal from two speakers cancels where one arrives half a period late:

```text
first_notch_hz = 1000 / (2 * arrival_difference_ms)
```

The notches repeat at 3, 5, 7 and more times that frequency, like the teeth of a comb. `interference` lists the pairs that
arrive 1 to 35 ms apart and within 10 dB:

| `status` | When |
|---|---|
| `aligned` | The nearer speaker is delayed, and arrives 5 to 20 ms **after** the other one |
| `severe` | Otherwise, within 3 dB |
| `comb` | Otherwise, 3 to 10 dB apart |

`aligned` uses the Haas or precedence effect: the ear takes the direction from the first arrival and fuses what follows
shortly after, so a delayed fill supports the main speaker without drawing attention. **It still combs a little**; it is
only the least disturbing way for two speakers to serve one place. Best is one speaker for each zone, more than 10 dB above
the others there.

### Map

Each cell stands for its centre, and is never counted as nearer than 0.3 m to a speaker. `cells` are ordered by row (y),
then by column (x). The same input always gives the same output.

| `spot` | Meaning |
|---|---|
| `dead` | The direct sound is more than 6 dB below the median, or more than 12 dB are lost at 4 kHz |
| `hot` | The direct sound is more than 6 dB above the median |

## Adjustments

`evaluate` suggests at most one entry for each speaker. A value that stays is `null`:

| Field | Meaning |
|---|---|
| `speaker` | Its name |
| `toe_in_delta_deg` | To add to `azimuth_deg`: positive turns counter-clockwise, seen from above |
| `downward_tilt_delta_deg` | Positive tilts further down, so it is subtracted from `elevation_deg` |
| `mounting_height_m` | The new `z_m` |
| `delay_fill_ms` | The new `delay_ms`. It replaces the old one |
| `reasons` | Why |

`projected` says what all of them together give. **No gain is ever suggested**: `max_recommended_gain_db` is always 0.
Nothing is applied: change one thing at a time by hand.

## Verdicts

Every check is `pass`, `warn`, `fail` or `skipped`. The verdict is the worst check; `skipped` does not count and never
means passed. `ok` is `false` only for `fail`. A value exactly on a limit is still on the better side, except that two
arrivals exactly on a limit of the window count as interference.

| Check | In | Warning | Failure |
|---|---|---|---|
| `mounting` | All | Less than 0.45 m above the floor | Less than 0.15 m above the floor, less than 0.1 m below the ceiling, or in the way of a person: below 2.1 m and less than 0.3 m to the side of a zone |
| `room_acoustics` | All | Neither `rt60_s` nor `surface_class` | |
| `hf_coverage` | `evaluate`, `audit` | More than 6 dB lost at 4 kHz | More than 12 dB in a primary zone |
| `interference` | `evaluate`, `audit` | `comb`, or `severe` in another zone | `severe` in a primary zone |
| `intelligibility` | `evaluate`, `audit` | `poor`, or `reverberant` in a primary zone | |
| `uniformity` | `map` | The direct sound differs by more than 12 dB over the floor | |
| `dead_spots` | `map` | There are dead spots | |
| `structure` | `audit` | | The plan cannot be read, has a refused value, or is marked as applied |
| `claims` | `audit` | | A claimed result is not what the plan gives |
| `eq_cut_only` | `audit` | | A filter above 0 dB |

## Audit

The audit takes a plan with `room`, `speakers` and `zones`, and optionally:

| Field | Meaning |
|---|---|
| `adjustments` | As above. They are made first, and the result is judged |
| `eq` | Up to 32 proposed filters with `freq_hz` (20 to 20000) and `gain_db`, optionally `speaker` and `q` (0.1 to 20) |
| `claimed` | Parts of a result of `evaluate` for the plan with its adjustments, such as `{"verdict": "pass"}` |
| `schema_version` | 1 |
| `applied`, `live_sound_changed` | Only `false` |

It also takes a whole result of `evaluate --json`; the adjustments in it are then only suggestions, and the layout as it
is gets judged:

```sh
garage-audio coverage evaluate workshop.json --json | garage-audio coverage audit -
```

**It fails closed.** Everything is calculated again, so a verdict in the plan does not count, and a changed one fails. The
audit never raises: what cannot be read is a violation, `evaluation_verdict` is then `null`, and the other checks are
`skipped`. The filters are only checked for boosts; their effect on the sound is not calculated.

## Safety

- **Only cut.** A gap in the coverage is a matter of aim. A boost sends the same dull sound to that place, more to all
  others, and can burn a tweeter: 6 dB are four times the power. The advisor refuses `level_db` above 0, fails any filter
  above 0 dB, and never suggests one.
- **Leave limiters and high-passes on.** Nothing here is a reason to change them. See the
  [limiter advisor](limiter-advisor.md) and the [DSP linter](dsp-linter.md).
- **Weight.** Fix a speaker overhead to the structure, with a bracket rated for its weight and a separate safety cable.
  The advisor knows neither the weight nor the wall.
- **Garage floor.** Keep electrical equipment at least 0.45 m up, away from water, fuel vapor and tires. This does not
  replace the local rules.
- **Room to work.** Only the zones that you list are checked for heads. Look yourself at the path of the garage door, the
  car doors, a lift and a ladder.
- **Volume.** Turn it down before you change a delay or a cable, and start quietly afterwards.

## Agent harness

| Operation | What it does |
|---|---|
| `coverage.evaluate` | The same as `evaluate` |
| `coverage.coverage_map` | The same as `map` |
| `coverage.audit_plan` | The same as `audit`, with the plan in `plan` |

MCP clients call them through `garage_operation`, with the name as `operation` and the arguments as `args`. They need an
operator session. All three are read-only and store nothing. The [API contract](../API_CONTRACT.md) lists every argument
and result.

### Evaluate operation

<!-- example: coverage.evaluate pass -->
```json
{
  "room": {"length_m": 6, "width_m": 4, "height_m": 2.6, "rt60_s": 0.6},
  "speakers": [
    {
      "name": "Bench", "type": "waveguide", "x_m": 0.3, "y_m": 2, "z_m": 2.2, "azimuth_deg": 0, "elevation_deg": -19,
      "horizontal_deg": 90, "vertical_deg": 60, "di_db": 8
    }
  ],
  "zones": [{"name": "Workbench", "x_m": 2, "y_m": 2, "ear_height_m": 1.6}]
}
```

The result, shortened:

```json
{
  "applied": false,
  "ok": true,
  "verdict": "pass",
  "zones": [{"name": "Workbench", "primary": true, "spl_db": 0.001, "hf_drop_4khz_db": -0.001, "direct_to_reverberant_db": -2.6, "clarity_c50_db": 6.094, "intelligibility": "high"}],
  "adjustments": [],
  "max_recommended_gain_db": 0.0
}
```

### Map operation

<!-- example: coverage.coverage_map warn -->
```json
{
  "room": {"length_m": 6, "width_m": 4, "height_m": 2.6, "rt60_s": 0.6},
  "speakers": [
    {
      "name": "Shelf", "type": "piston", "x_m": 0.3, "y_m": 2, "z_m": 2.2, "azimuth_deg": 0, "elevation_deg": -19,
      "woofer_diameter_mm": 165, "tweeter_diameter_mm": 25, "crossover_hz": 2500
    }
  ],
  "grid_x": 6,
  "grid_y": 4,
  "listener_height_m": 1.6
}
```

The result, shortened:

```json
{
  "applied": false,
  "ok": true,
  "verdict": "warn",
  "summary": {"direct_spread_db": 14.934, "median_direct_db": -10.092, "worst_hf_drop_4khz_db": -0.875, "dead_spot_count": 0, "hot_spot_count": 4},
  "max_recommended_gain_db": 0.0
}
```

### Audit operation

<!-- example: coverage.audit_plan fail -->
```json
{
  "plan": {
    "room": {"length_m": 6, "width_m": 4, "height_m": 2.6, "rt60_s": 0.6},
    "speakers": [
      {
        "name": "Bench", "type": "waveguide", "x_m": 0.3, "y_m": 2, "z_m": 2.55, "azimuth_deg": 0, "elevation_deg": -19,
        "horizontal_deg": 90, "vertical_deg": 60, "di_db": 8
      }
    ],
    "zones": [{"name": "Workbench", "x_m": 2, "y_m": 2, "ear_height_m": 1.6}]
  }
}
```

The result, shortened:

```json
{
  "applied": false,
  "ok": false,
  "verdict": "fail",
  "evaluation_verdict": "fail",
  "violations": ["Bench: is less than 0.1 m below the ceiling."]
}
```

### Errors

An unsafe or unsuitable layout is a result with the verdict `fail`, not an error. These are refused:

| Code | Reason |
|---|---|
| `invalid_arguments` | The arguments do not fit the schema: an unknown name, a wrong type, a wrong number of entries, or a grid out of range |
| `invalid_request` | A value inside `room`, a speaker or a zone cannot be used. In `plan` this is a violation instead |
| `safety_violation` | A result that is marked as applied or has a gain above 0 dB. None is returned |

## Ops MCP

| Tool | What it does |
|---|---|
| `coverage_evaluate` | The same as `evaluate` |
| `coverage_map` | The same as `map` |
| `coverage_plan_audit` | The same as `audit`, with the plan in `plan` |

All three are read-only and store nothing. They add `safe`, which is false if the verdict is `fail`. The
[MCP guide](guides/mcp.md#speaker-coverage-stereo-imaging-and-phase) lists the arguments and results.

## From Python

```python
import json
from garage_audio import coverage_advisor

with open('workshop.json') as file:
    layout = json.load(file)
report = coverage_advisor.evaluate_coverage(layout)
floor = coverage_advisor.build_coverage_map({**layout, 'grid_x': 7, 'grid_y': 6})
audit = coverage_advisor.audit_coverage_plan({**layout, 'claimed': {'verdict': report['verdict']}})
```

Refusals are `CoverageAdvisorError`, a `ValueError` with a `code`. The audit returns a report instead.

## Limitations

- **The formulas for the room assume an even sound field.** A small garage does not have one, above all in the bass.
  Nothing below 250 Hz is calculated; for that, see the [multi-sub optimizer](multisub-optimizer.md).
- **Single reflections are not calculated.** A bench top, a car or a bare wall next to a speaker makes its own comb
  filtering.
- **Nothing blocks the sound.** Shelves, vehicles, an open garage door and people are not counted.
- **All speakers are taken to play the same signal**, the worst case. With stereo there is less comb filtering.
- **Arrivals less than 1 ms apart are not listed**, so a pass does not mean that two speakers sum perfectly. A small step
  to the side changes the difference.
- A real speaker differs from a piston or a horn, most of all around the crossover. Its measured directivity is better.
- Noise, the absorption of the air, and how loud a speaker can play are not covered.
