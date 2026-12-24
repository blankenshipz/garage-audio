# Room modes, boundary nulls and placement

`garage-audio room-modes` predicts what a room does to the bass, suggests where to put speakers, sub and listener, and
says what the peaks and dips of a measurement probably are. The code is in `garage_audio/room_acoustics.py` (standard
library only).

**The safety rule: nulls are never boosted, and peaks are corrected with cuts only.** In a null, the reflected sound
cancels the direct sound. A boost raises both, so the null stays, while the amplifier works harder, the driver moves
further and other places in the room get louder. Only moving something helps.

It applies nothing, plays nothing and writes nothing. It does not measure either: you supply the measurement as a file.

## Quick start

```sh
garage-audio room-modes analyze --length 6 --width 4 --height 3
garage-audio room-modes analyze --units ft --length 20 --width 13 --height 9 --front-wall 2 --side-wall 3 --subs 2
garage-audio room-modes sbir --front-wall 0.6 --side-wall 1.0 --floor 0.9
garage-audio room-modes classify --measurement ./measurement.json --length 6 --width 4 --height 3 \
  --front-wall 0.6 --side-wall 1.0
```

## The physics

### Room modes

Between hard walls, sound forms standing waves. For a rectangular room the Rayleigh equation gives their frequencies:

```text
f = (c / 2) * sqrt((nx / length)^2 + (ny / width)^2 + (nz / height)^2)
```

`c` is the speed of sound (343 m/s) and `nx`, `ny`, `nz` are 0, 1, 2 and so on. One index above zero is an **axial**
mode, usually the strongest; two make a **tangential** and three an **oblique** one. In a room of 6 x 4 x 3 m the first
length mode, (1,0,0), is at 343 / (2 x 6) = 28.6 Hz.

A mode has places where it is loud (the walls) and places where it is silent. The same mode can therefore be a peak at
one seat and a dip at another.

### How well the modes are spread

| Check | What it says |
|---|---|
| Whole-number ratios | Two dimensions that are equal, or two, three or more times each other (within 5%), put axial modes on the same frequencies |
| `axial_clusters` | Axial modes of different axes within 5% of each other. They add up |
| `degenerate_modes` | Modes of any kind at the same frequency, to 0.01 Hz |
| Bolt area | Whether the proportions, with the smallest dimension as 1, lie in the region that R. H. Bolt described in 1946 as giving evenly spread low modes |
| Walker criterion | `1.1 W/H <= L/H <= 4.5 W/H - 4`, with both ratios below 3, where H is the smallest and L the largest dimension |
| Bonello check | The number of modes per 1/3-octave band should not fall from one band to the next |

The Bolt area here is an **approximation**: a polygon drawn around well-known good ratios such as 1 : 1.4 : 1.9 and
1 : 1.6 : 2.33, not a copy of the published figure. Its corners, as middle/smallest and largest/smallest, are
(1.10, 1.20), (1.30, 1.45), (1.55, 1.85), (1.70, 2.25), (1.65, 2.60), (1.45, 2.60), (1.25, 2.05) and (1.10, 1.50).
Near the edge, "inside" and "outside" mean little.

The Bonello check starts at the band with the lowest mode and uses only bands that end below `--max-freq`. Bonello's
second condition, about coinciding modes in sparse bands, is not checked; see `degenerate_modes`.

### Schroeder frequency

Above about `2000 * sqrt(RT60 / volume)` (seconds, cubic metres) the modes overlap so much that single ones no longer
matter. Without `--rt60`, **0.5 s** is assumed, a guess for a sparsely furnished garage, and the result says
`"rt60_source": "default_estimate"`.

### Boundary interference (SBIR)

Sound that a wall behind or beside the speaker reflects arrives later than the direct sound. At distance `d` from the
driver's acoustic centre to the boundary:

- the first null is at `c / (4 d)`, where the reflection is half a wavelength late;
- the first reinforcement is at `c / (2 d)`.

At 0.6 m that is a null at 143 Hz. Two boundaries at nearly the same distance (within 5%) put their nulls on top of
each other. Use clearly different distances, by a factor of 1.25 or more.

## Commands

| Action | What it does |
|---|---|
| `analyze` | Modes, the checks above and placement suggestions. Needs `--length`, `--width` and `--height` |
| `sbir` | First null and reinforcement of each boundary. Needs `--front-wall` |
| `classify` | Finds the peaks and dips of a measurement and their probable cause. Needs `--measurement` |

| Option | Actions | Meaning |
|---|---|---|
| `--units m\|ft` | All | Unit of every length and distance given. Default: `m`. Results in JSON are always in metres |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) |
| `--speed-of-sound MPS` | All | 300 to 400, always in metres per second. Default: 343 |
| `--length`, `--width`, `--height` | `analyze`, `classify` | Room size, 1 to 50 m. The length runs from the wall behind the speakers to the rear wall |
| `--max-freq HZ` | `analyze`, `classify` | Highest mode, 20 to 1000. Default: 300 |
| `--rt60 SECONDS` | `analyze`, `classify` | Reverberation time, 0.05 to 10 |
| `--front-wall`, `--side-wall` | All | Driver to the wall behind the speakers and to the nearest side wall, 0.05 to 50 m |
| `--floor`, `--ceiling` | `sbir`, `classify` | Driver to the floor and to the ceiling |
| `--listener` | `analyze` | Listener to the wall behind the speakers |
| `--subs N` | `analyze` | Number of subwoofers, 1 to 4. Default: 1 |
| `--measurement PATH` | `classify` | JSON file of at most 4 MiB, in either form that [target curves](target-curves.md#measurement-files) accept |
| `--peak-threshold DB` | `classify` | Smallest peak, 0.5 to 40. Default: 3 |
| `--dip-threshold DB` | `classify` | Smallest dip, -60 to -0.5. Default: -4 |

For `classify`, the room and the distances are optional, but without them nothing can be explained. Give all three room
dimensions or none; the other distances need `--front-wall`.

### Exit status

| Exit status | Codes | Meaning |
|---|---|---|
| 0 | | Success, with or without warnings |
| 1 | `file_unreadable`, `invalid_file` | The measurement file cannot be opened, is too large or is not JSON |
| 2 | `invalid_argument`, `invalid_measurement` | A usage error, a refused value, or JSON that is not a measurement |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`.

## Peaks and dips

`classify` compares each point with a running median over one octave to each side, so that slopes and shelves are not
features. It looks from 10 Hz to 2 kHz. Close to either end of the measurement the window shrinks and features can be
missed, so measure from below the lowest mode.

| `classification` | `action` | `do_not_boost` | When |
|---|---|---|---|
| `room_mode_peak` | `cut_only_peq_candidate` | `false` | A peak near a predicted mode |
| `sbir_null` | `reposition_only` | `true` | A dip near a predicted SBIR null |
| `modal_null` | `reposition_only` | `true` | A dip near a predicted mode: the listener or speaker is where that mode is silent |
| `unexplained_peak` | `inspect` | `false` | Any other peak |
| `unexplained_dip` | `investigate_or_reposition` | `true` | Any other dip |

**Every dip has `do_not_boost`**, explained or not. `false` on a peak is not permission to boost either; a peak is only
ever cut. For the cuts, see [target curves](target-curves.md).

A feature matches a prediction within 6% for axial modes and SBIR, 4% for tangential and 2.5% for oblique modes. Of
several matches, the one with the best `score` wins: 1 for an exact axial or SBIR hit, 0.7 for tangential, 0.5 for
oblique, and half of that at the edge of the tolerance. In a draw the boundary wins. The others are in `other_matches`.
Modes count only up to the Schroeder frequency; above it there is one near every frequency, which explains nothing.
`confidence` is `high` from a score of 0.75, `medium` from 0.5, otherwise `low`, and `none` without an explanation.

Use 1/12 octave or finer. With 1/3-octave bands the frequency of a feature is too uncertain, and a note says so.

## Placement

`analyze` lists suggestions, those with a found `problem` first:

- **Listening position.** Start at 38% of the room length from the front wall, or 38% from the rear wall. Avoid 50%, a
  null of the first length mode, and 25% and 75%, nulls of the second.
- **Wall distances.** Make the front and side wall distances clearly different.
- **Subs.** One: a front corner, or near-field. Two: the midpoints of opposite walls, otherwise the front corners or
  diagonal corners.
- **Speakers.** An equilateral triangle with the listener, toed in to taste.

They are starting points from general rules. They do not know about doors, cars or workbenches.

## JSON output

`analyze` prints `{"ok": true, "room": {...}, "placement": {...}}`, `sbir` prints `{"ok": true, "sbir": {...}}` and
`classify` prints `{"ok": true, "classification": {...}}`. Every inner object has `safety_rule`.

| Object | Main fields |
|---|---|
| `room` | `dimensions_m`, `volume_m3`, `mode_count`, `mode_counts`, `modes`, `ratios`, `bonello`, `schroeder`, `axial_clusters`, `degenerate_modes`, `ratio_warnings`, `warnings` |
| `placement` | `suggestions` (`priority`, `topic`, `title`, `problem`, `detail`), `predicted_sbir`, `summary_markdown` |
| `sbir` | `boundaries` (`boundary`, `distance_m`, `null_hz`, `reinforcement_hz`), `coincidences`, `warnings` |
| `classification` | `features`, `counts`, `notes`, the thresholds and `analysed_range_hz` |

One mode and one feature, the second shortened:

```json
{"label": "(1,0,0)", "indices": [1, 0, 0], "frequency_hz": 28.58, "kind": "axial", "axis": "length"}
```

```json
{
  "frequency_hz": 142.54,
  "kind": "dip",
  "classification": "sbir_null",
  "action": "reposition_only",
  "do_not_boost": true,
  "relative_db": -9.9,
  "match": {"type": "sbir_null", "boundary": "front_wall", "distance_m": 0.6, "predicted_hz": 142.92}
}
```

At most 5000 modes are listed, the lowest ones; `modes_truncated` says so, and the counts include all. A room with
more than 500000 modes up to `--max-freq` is refused.

## From Python

```python
from garage_audio import room_acoustics

room = room_acoustics.analyze_room_modes(6, 4, 3, rt60_s=0.4)
sbir = room_acoustics.analyze_sbir(0.6, 1.0)
result = room_acoustics.classify_measurement_features(snapshot, room_analysis=room, sbir_analysis=sbir)
plan = room_acoustics.recommend_placement(6, 4, 3, front_wall_m=0.6, side_wall_m=1.0, sub_count=2)
```

Lengths are in metres; `feet_to_meters` and `meters_to_feet` convert. The measurement is one object, or two lists of
frequencies and levels. Refusals are `RoomAcousticsError`, a `ValueError` with a `code`.

The ops MCP server offers the same calculations to agents as `room_modes_analyze`, `room_sbir_analyze` and
`room_response_classify` ([details](guides/mcp.md#target-curves-crossover-plans-and-room-acoustics)).

## Limitations

- **Predictions are estimates. Confirm them by measurement**, and measure again after every move.
- The room is taken as rectangular, empty and rigid. Garage doors, sloped ceilings, openings, vehicles and shelves
  shift modes, often by several percent.
- The SBIR formula assumes that the reflection travels `2 d` further than the direct sound. That fits the wall behind
  the speaker. For side walls, floor and ceiling the extra path depends on the listener, and the real null is higher.
- Only the first null of each boundary is predicted, and reflections near the listener are not.
- A match in frequency is not proof of a cause. To tell a mode from a boundary, move the speaker: an SBIR null
  moves with it, while the frequency of a mode stays.
