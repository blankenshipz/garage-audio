# Room mode and placement engine

Why does one bass note boom while the next one is gone, and where should the sub stand? This engine calculates the standing waves of a
rectangular garage, predicts the bass at up to six seats, and ranks six practical sub placements. Use it **before** any EQ: a place without
a deep null needs little EQ, and no EQ repairs a place with one. The code is in `garage_audio/room_mode_placement_engine.py` (standard
library only).

It is read-only: it plays nothing, opens no audio device, uses no network, writes no file and applies nothing. **It is a prediction, not a
measurement.** Read [the model and its limits](#the-model-and-its-limits) before you move something heavy.

Related pages: the [bass trap advisor](bass-trap-advisor.md) covers absorbers for what is left, the
[multisub optimizer](multisub-optimizer-engine.md) delays and levels of several subs, the
[multi-seat EQ consensus engine](multi-seat-eq-consensus-engine.md) EQ from measurements, and the [limiter advisor](limiter-advisor.md) the
limiter.

## Why square concrete garages boom and cancel

Sound that fits between two walls builds a standing wave. In 6 m at 20 degrees C the first one is at 343.4 / 12 = 28.6 Hz, the next at twice
that, and so on. Concrete reflects nearly all bass, so these resonances are strong and ring for long.

In a garage of 6 x 6 m the length and the width have the **same** frequencies. Both resonances land on one note instead of being spread over
two: they are degenerate. With a height of 3 m the first height mode, 57.2 Hz, joins the second ones of the length and the width. Some notes
get everything, and between them there is little.

Each standing wave also has places without pressure, its nodes. The first one of the length has its node in the middle of the room, as have
all odd ones. A seat there does not hear them, however loud the sub plays. Where several waves cancel, the seat has a deep null.

## Why moving a sub works and EQ does not

In a null, what the sub sends arrives with opposite signs and cancels. A boost raises both parts, so they still cancel: only the amplifier and
the cone work harder. That is why a boost of a null is refused here. The place decides:

- **A sub in a node does not excite that mode.** In the middle of a wall it leaves out every odd mode along that wall.
- **Two subs in the middle of opposing walls**, in phase and equally loud, push the odd modes between them with opposite signs. These modes
  cancel for every seat, not just for one.
- **A seat out of the middle** hears the odd modes again. Often half a metre is enough to leave a null.

Two subs are not always better. The even modes between them get twice the drive, and in some rooms one sub at the right place wins, as in the
first example below. So look at the ranking for your own seats.

## Quick start

Run every command from the root of the checkout. Nothing has to be installed. The outputs are complete, and
`tests/room_mode_placement_engine.py` compares them with what the engine prints.

```sh
python3 -m garage_audio.room_mode_placement_engine --list-presets
```

```text
square_2car_6x6x3_degenerate_modes
rectangular_3car_workbench_and_lounge
dual_sub_opposing_midpoints_smooth
center_room_null_trap_warning
unsafe_null_boost_eq
unsafe_sub_outside_room
```

A square garage with the sub in the corner, which is also the preset that is used without `--preset`:

```sh
python3 -m garage_audio.room_mode_placement_engine --preset square_2car_6x6x3_degenerate_modes; echo "exit $?"
```

```text
Square two-car garage, one sub in the corner: 6 x 6 x 3 m, 20 C, c = 343.4 m/s
Modes up to 300 Hz: 25 axial, 149 tangential, 221 oblique

seat                          std  peak-dip    null   at Hz
couch                        6.82      36.0   -19.2      41
stool                        9.06      51.1   -25.5   148.5

placement                     std  peak-dip    null  spread   score
(now)                        7.94      51.1   -25.5    8.29   18.47
1 side_wall_midpoint         5.46      35.0   -13.1    7.12   12.29
2 opposing_midpoints_dual    6.39      34.3   -21.4    7.88   15.67
3 front_wall_quarter         7.95      45.4   -20.4    5.32   15.72
4 front_wall_midpoint        7.62      44.8   -27.2    6.27   17.57
5 front_corner               7.94      51.1   -25.5    8.29   18.47
6 diagonal_corners_dual      6.50      43.2   -29.5    9.74   18.73

DEGENERATE_MODAL_CLUSTER_WARN: 59 groups of modes lie within 2 Hz up to 300 Hz; axial modes coincide near 28.6, 57.2, 85.9, 114.5, 143.1 Hz, where the boom is strongest.
SEAT_AT_ROOM_MIDPOINT_WARN: couch: in or near the middle of the width, where the odd axial modes have their node.
DEEP_MODAL_NULL_WARN: couch: -19.2 dB at 41 Hz. EQ cannot fix it.
DEEP_MODAL_NULL_WARN: stool: -25.5 dB at 148.5 Hz. EQ cannot fix it.
Recommendation: Use side_wall_midpoint: score 18.47 -> 12.29, worst null -25.5 -> -13.1 dB.
Cuts for the subs where they are now: -9 dB at 28.5 Hz (Q 3.8), -6.8 dB at 86 Hz (Q 10)
A modal null cannot be fixed by EQ: a boost there only burns headroom and excursion, so it is refused. Move the sub or the seat, or add a sub, and use cut-only EQ last.
Prediction only: nothing was played or applied. Measure at the seats before and after a change.
exit 0
```

- **std** is the standard deviation of the level from 20 to 150 Hz, **peak-dip** the highest minus the lowest level, and **null** the lowest
  level below the median of the seat, all in dB. **spread** is the mean difference between the loudest and the quietest seat.
- **score** = std + 0.5 x spread + 0.25 x depth of the null. Lower is better; equal scores are ordered by name.
- **(now)** is the garage as described. The cuts belong to it, not to the recommended placement.

Two subs at the midpoints of opposing walls, in a room and at seats that suit them:

```sh
python3 -m garage_audio.room_mode_placement_engine --preset dual_sub_opposing_midpoints_smooth
```

```text
Two subs at the midpoints of the front and back wall: 6.8 x 5.6 x 2.6 m, 20 C, c = 343.4 m/s
Modes up to 300 Hz: 24 axial, 142 tangential, 201 oblique

seat                          std  peak-dip    null   at Hz
left                         2.94      13.5    -8.5      86
right                        2.94      13.5    -8.5      86

placement                     std  peak-dip    null  spread   score
(now)                        2.94      13.5    -8.5    0.00    5.07
1 opposing_midpoints_dual    2.94      13.5    -8.5    0.00    5.07
2 front_wall_midpoint        7.79      39.7   -11.6    0.00   10.70
3 side_wall_midpoint         5.23      35.7   -19.2    5.79   12.93
4 front_wall_quarter         6.81      47.7   -23.4    4.33   14.84
5 diagonal_corners_dual      5.68      42.7   -29.1    5.97   15.94
6 front_corner               6.95      49.9   -28.1    4.38   16.18

DEGENERATE_MODAL_CLUSTER_WARN: 79 groups of modes lie within 2 Hz up to 300 Hz.
Recommendation: Keep the subs where they are: score 5.07, and the best standard placement, opposing_midpoints_dual, has 5.07.
Cuts for the subs where they are now: -3.7 dB at 50 Hz (Q 10), -3.3 dB at 123 Hz (Q 10)
A modal null cannot be fixed by EQ: a boost there only burns headroom and excursion, so it is refused. Move the sub or the seat, or add a sub, and use cut-only EQ last.
Prediction only: nothing was played or applied. Measure at the seats before and after a change.
```

## Placements that are compared

The front wall is at x = 0. The centre of a sub is 0.3 m above the floor and 0.3 m from the wall behind it (at most a quarter of the
dimension in a very small room).

| Name | Subs |
|---|---|
| `front_corner` | One, in the front corner at y = 0 |
| `front_wall_quarter` | One, on the front wall at a quarter of the width |
| `front_wall_midpoint` | One, in the middle of the front wall |
| `side_wall_midpoint` | One, in the middle of the side wall |
| `opposing_midpoints_dual` | Two, in the middle of the front and the back wall |
| `diagonal_corners_dual` | Two, in opposite corners |

The engine does not know where the garage door, a car or a bench is. If the first place is blocked, take the next one.

## JSON for scripts and agents

```sh
python3 -m garage_audio.room_mode_placement_engine --preset square_2car_6x6x3_degenerate_modes --json
```

This prints one object. The important keys are `room`, `speed_of_sound`, `mode_counts` (up to 300 Hz), `modes` (listed up to 150 Hz),
`degenerate_clusters`, `warnings`, `seats` with the metrics of each, `std_db`, `peak_to_dip_db`, `worst_null_db` and `seat_spread_db` for the
garage as it is, `placement_ranking`, `recommended_placement`, `keep_current`, `recommendation` and `eq_cuts`.

`keep_current` is true if no standard placement is better than the present one. Then `recommended_placement` is still the best of the six.

| Warning | Meaning |
|---|---|
| `DEGENERATE_MODAL_CLUSTER_WARN` | Two or more modes lie within 2 Hz |
| `SEAT_AT_ROOM_MIDPOINT_WARN` | A seat is within 5 % of the middle of the length or the width |
| `DEEP_MODAL_NULL_WARN` | A seat has a null of 15 dB or more |

Nearly every garage has modes within 2 Hz of each other above 100 Hz, so the first warning alone says little. It matters when its text names
frequencies where **axial** modes coincide, above all the low ones; `axial_modes` of a cluster has their number.

## Your own garage

Write it as JSON and give it with `--input FILE`, or `--input -` for stdin. All lengths are in metres:

```json
{
  "room": {"length_m": 6.4, "width_m": 5.8, "height_m": 2.6},
  "temp_c": 12,
  "subs": [{"x": 0.3, "y": 0.4, "z": 0.3}],
  "seats": [{"x": 4.1, "y": 2.4, "z": 1.2, "label": "couch"}, {"x": 2.0, "y": 5.0, "z": 1.6, "label": "bench"}]
}
```

Optional are `label`, `temp_c` (20), `modal_q` (12; 5 to 30, lower with much absorption), `limiter_dbfs` (-1), `gain_db` (0 or a cut) and `eq`,
a list of your own cuts with `type` (`Peaking`, `Lowshelf`, `Highshelf`), `freq_hz`, `q` and `gain_db`.

## Cut-only EQ, last

After the subs are at their place, this prints a CamillaDSP configuration for them:

```sh
python3 -m garage_audio.room_mode_placement_engine --preset dual_sub_opposing_midpoints_smooth --emit-yaml
```

```yaml
# Cut-only modal EQ by garage_audio.room_mode_placement_engine. Nulls are not boosted.
# For the subs where they are now: place them first, then run this again.
# Replace the device placeholders. Start with the volume down.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  mode_cut_1:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 50.0
      q: 10.0
      gain: -3.7
  mode_cut_2:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 123.0
      q: 10.0
      gain: -3.3
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["mode_cut_1", "mode_cut_2", "output_limiter"]
```

- There are at most three cuts, of 9 dB or less, and only at peaks that **every** seat has 3 dB or more above its median. So no cut is centred
  in a null of another seat. If there is no such peak, only the limiter is left.
- Every configuration passes `garage_audio.dsp_linter` without a violation or warning, or it is not printed.
- It has no crossover, tweeter protection or subsonic filter. Take the cuts over into your own configuration, for the sub channel, and check
  the result with the [DSP linter](dsp-linter.md). Nothing here applies it.

## Exit codes and safety bounds

Exit code 0 means done, also with warnings. Exit code 2 means refused or invalid: the reason is one line on stderr, and with `--json` also an
object with `error.code` on stdout. Wrong options are reported on stderr only.

```sh
python3 -m garage_audio.room_mode_placement_engine --preset unsafe_sub_outside_room; echo "exit $?"
```

```text
error: SUB_OUTSIDE_ROOM: subs[0].x: must be from 0 to 6, not 7
exit 2
```

```sh
python3 -m garage_audio.room_mode_placement_engine --preset unsafe_null_boost_eq; echo "exit $?"
```

```text
error: NULL_BOOST_REFUSED: allow_null_boost_eq: refused. A modal null cannot be fixed by EQ: a boost there only burns headroom and excursion, so it is refused. Move the sub or the seat, or add a sub, and use cut-only EQ last.
exit 2
```

| Refused | Code |
|---|---|
| A dimension of 0 m or less | `ROOM_DIMENSION_INVALID` |
| A dimension below 0.5 m or above 30 m, or more than 1000 m3 | `ROOM_SIZE_UNSUPPORTED` |
| A sub or a seat outside the room | `SUB_OUTSIDE_ROOM`, `SEAT_OUTSIDE_ROOM` |
| Not 1 to 4 subs, or not 1 to 6 seats | `SUB_COUNT_INVALID`, `SEAT_COUNT_INVALID` |
| `temp_c` below -40 or above 70 | `TEMPERATURE_OUT_OF_RANGE` |
| `allow_null_boost_eq` set to true | `NULL_BOOST_REFUSED` |
| Any gain above 0 dB | `POSITIVE_GAIN_REFUSED` |
| A shelf with a Q above 0.7071 | `SHELF_Q_TOO_HIGH` |
| A limiter outside -12.0 to -0.1 dBFS | `LIMITER_OUT_OF_RANGE` |
| NaN, an infinity, or something that is no number | `NON_FINITE_NUMBER`, `INVALID_NUMBER` |
| Another number outside its range | `OUT_OF_RANGE` |
| Unknown or missing fields, unknown presets | `UNKNOWN_FIELD`, `MISSING_FIELD`, `UNKNOWN_PRESET` |
| Input that cannot be read or has the wrong form | `INPUT_UNREADABLE`, `INVALID_INPUT` |
| A configuration that the linter does not pass | `UNSAFE_CONFIG` |

## The model and its limits

- Speed of sound: c = 331.3 + 0.606 T. Modes: f = (c / 2) sqrt((nx / L)^2 + (ny / W)^2 + (nz / H)^2), up to 300 Hz. One index above 0 is
  axial, two are tangential, three oblique.
- Response: the sum over subs and modes of eps x shape(sub) x shape(seat) / (f_n^2 - f^2 + j f f_n / Q), with
  shape = cos(nx pi x / L) cos(ny pi y / W) cos(nz pi z / H), eps = 1, 2, 4 or 8 for 0 to 3 indices above 0, and Q = 12. The mode (0, 0, 0),
  the pressure zone, is included. All subs are equal, in phase and added coherently.
- Not modeled: the garage door, which is much softer than concrete, cars and benches, sloped ceilings, rooms that are not rectangular, modes
  above 300 Hz, the response of the sub and its direct sound.
- The depth of a null is uncertain, since small changes move it. Trust the order of clearly different scores, not tenths of a dB.

Measure at the seats before and after a change, at a low level.
