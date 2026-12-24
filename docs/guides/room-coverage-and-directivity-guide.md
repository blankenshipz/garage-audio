# Room coverage and speaker directivity guide

The radio sounds crisp at the car and dull at the workbench. Turning up the treble makes the bench a little better and the car painful. That is
rarely a job for the equalizer: the speaker is pointing somewhere else. This guide shows how to aim, tilt, raise and delay speakers so that a garage
gets even sound where people work, with a planner that checks a layout before you drill.

> **The one rule: aim, move or delay a speaker. Never boost to fill a gap.** A boost sends more of the same dull sound to the gap, too much treble
> to everybody else, and more heat into the tweeter.

> **Status:** the presets are **illustrative, made-up examples**, and every figure is **calculated**. **Nothing on this page was measured or played
> on speakers.** Levels are **relative**: they are not sound pressure levels and say nothing about how loud is safe.

| You want to | Go to |
|---|---|
| Hang and turn speakers without an accident | [Safety first](#safety-first) |
| Know which way is positive | [Coordinates and signs](#coordinates-and-signs) |
| Get a first answer | [Quick start](#quick-start) |
| Understand why one place is dull | [What shapes the sound at a place](#what-shapes-the-sound-at-a-place) |
| Know why it says `WARN` or `FAIL` | [The verdict rules](#the-verdict-rules) |
| Find a garage like yours | [One bay](#one-bay-garage), [two bays](#two-bay-garage-or-workshop), [three bays](#three-bay-shop) |
| Know why there is no boost | [Why EQ cannot fix a coverage gap](#why-eq-cannot-fix-a-coverage-gap) |
| Look up an option | [Command reference](#command-reference) |
| Enter your own garage | [Plan your own garage](#plan-your-own-garage) |
| Know what the numbers leave out | [Advisor and planner limits](#advisor-and-planner-limits) |

| File | What it is |
|---|---|
| [`plan_room_coverage.py`](../../examples/room-coverage/plan_room_coverage.py) | The planner. Standard library only, no network, opens no audio device, writes nothing |
| [`test_room_coverage.py`](../../examples/room-coverage/test_room_coverage.py) | Its tests |

Every level, angle, loss, suggestion and verdict comes from [`garage_audio/coverage_advisor.py`](../../garage_audio/coverage_advisor.py). Its
formulas, fields and limits are in the [coverage advisor reference](../coverage-advisor.md).

## The short version

1. **Point the speaker at the people**, not down the room. Off the axis the treble goes first.
2. **Mount it high and tilt it down.** Then the nearest and the farthest listener differ less in distance, and nobody bumps into it.
3. **Match the pattern to the place.** A narrow horn suits one bench far away. A small dome or a wide waveguide suits a whole bay.
4. **Get close.** Each doubling of the distance costs about 6 dB of direct sound, while the echo of the room stays.
5. **One speaker for each place is best.** Where two must overlap, delay the nearer one.
6. **Never boost to fill a gap.** Then listen, and measure.

## Safety first

- **Fix every overhead speaker to the structure**, with a bracket rated for its weight **and a separate safety cable** on its own anchor. The
  planner knows neither the weight nor the wall. Work through [speaker mounting and vibration
  safety](speaker-mounting-and-vibration-safety.md#rules-without-exception) first.
- **Aim, move or delay. Never boost**, and leave every limiter and high-pass on.
- **Turn the amplifiers off before you work on a speaker or its cable**, and start again at a low volume. Turn the volume down before you change a
  delay, too.
- **Keep people out from under a speaker** while you turn or tilt it, and get a helper for the ladder. Tighten the bracket again and check the cable
  afterwards.
- **Stay clear of the garage door**, its tracks and springs, of a lift at full height, of open car doors and of heaters.
- **Levels here are relative.** 0 dB is a speaker without a cut at 1 m on its axis. For your ears, read the [hearing safety
  guide](hearing-safety-and-noise-dose-guide.md).
- **The planner is read-only.** It plays nothing, writes nothing and applies nothing. You do the turning.

## Coordinates and signs

All positions are metres from one corner of the floor. Pick the corner, write it down, and keep it:

```text
  y  (width)
  ^
  |        azimuth 90
  |            ^
  |            |     positive toe-in: counter-clockwise
  |            |
  |        [speaker] ----> azimuth 0
  |
  +-----------------------------------> x  (length)
corner                                          z points up, out of the page
```

| Value | Meaning |
|---|---|
| `x`, `y`, `z` | Along the length, along the width, and up. For a zone, `ear` is the height of the ears |
| Azimuth | 0 looks along x, 90 along y, 180 or -180 back along x, -90 back along y |
| Elevation | 0 is level. **Tilted down is negative**, and -90 looks at the floor |
| `--toe-in SPEAKER=DEG` | **Added to the azimuth.** Positive turns counter-clockwise, seen from above |
| `--down-tilt SPEAKER=DEG` | **Subtracted from the elevation.** Positive tilts further down |

Two traps:

- **Toe-in is a direction and not "towards the middle".** In the preset `two-bay-bench-pair` both speakers hang on the wall where x is 0. The one
  with the small y needs a *positive* turn to look inwards (azimuth 20), and the other one a *negative* turn (azimuth -20).
- **The [speaker placement guide](speaker-placement-and-imaging-guide.md#coordinates) names the axes the other way round:** there x is the width and
  y the length. Do not copy positions from one to the other.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. Where a command ends in `sed` or `grep`, the output below it is an
excerpt; every line shown is as printed.

```sh
python3 examples/room-coverage/plan_room_coverage.py --list-presets
```

```text
Presets (illustrative, made-up example values, not measurements):
  two-bay-bench-pair             PASS  Two-bay workshop, pair high on the end wall, toed in and tilted at the bench: aim first, and nothing else is needed
  one-bay-single-speaker         PASS  One-bay garage, one speaker high in the middle of the long wall: a single speaker cannot comb with another and is enough
  three-bay-delayed-fill         PASS  Three-bay shop with a fill speaker delayed by 20 ms, so that bay 3 hears the main speaker first
  three-bay-undelayed-fill       WARN  The same shop without the delay: main and fill comb at the lift in bay 3; a fill needs a delay
  one-bay-bare-drywall           WARN  The one-bay garage with bare drywall: the aim is right, but the room blurs speech; only absorption or a shorter distance helps
  wide-spacing-center-gap        WARN  Two narrow horns 9 m apart on a long wall: both work zones are fine, but the floor between them is a dead zone
  narrow-horn-misses-bench       FAIL  A 60 x 40 degree horn looks down the garage while the bench is off to the side: turn the horn, do not boost the treble
  ceiling-wide-range-falloff     FAIL  Wide-range 200 mm cones in the ceiling facing straight down: the car gets treble, the bench at the wall almost none
  bookshelf-pair-straight-ahead  FAIL  Bookshelf pair looking straight ahead past an off-center bench in a bare room: two nearly equal arrivals comb severely
  head-height-over-bench         FAIL  Speaker at head height right where a person stands at the bench: mount it higher and tilt it down
```

This is the whole output for a layout that passes:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset one-bay-single-speaker; echo "exit status: $?"
```

```text
Room coverage plan. Read-only: nothing is changed and no sound is played.

Preset: one-bay-single-speaker (illustrative example values)
  One-bay garage, one speaker high in the middle of the long wall: a single speaker cannot comb with another
  and is enough

Room:
  5.5 x 3.5 x 2.6 m, 50.05 m3; surface class furnished
  At 1 kHz: RT60 0.38 s, room constant 28.4 m2

Speakers (m, degrees, dB, ms; DI at 4 kHz, Dc = critical distance at 1 kHz):
  speaker  type       x     y     z  azimuth  elevation  level  delay            dispersion   DI    Dc
  Shelf    piston  2.75  0.30  2.45     90.0      -25.0    0.0   0.00  130/25 mm at 2500 Hz  3.6  1.20

Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis   D/R  C50  intelligibility  strongest speaker
  Workbench*    -8.5  -1.0            -0.0  -6.1  8.9  high             Shelf
  Between the zones: direct 0.0 dB, SPL 0.0 dB (derived: highest minus lowest)

Paths (degrees off the axis: total, to the left, upwards):
  zone       speaker  distance  off axis  left   up  4 kHz loss  level   D/R  arrival
  Workbench  Shelf      2.64 m       6.2   0.0  6.2        -0.0   -8.5  -6.1   7.7 ms

Interference:
  - none

Floor map:
  Direct level in dB at 1.2 m, cells of 0.55 x 0.35 m; x to the right, y upwards; * dead spot, ! hot spot
   -13.0   -12.1   -11.3   -10.7   -10.3   -10.3   -10.7   -11.3   -12.1   -13.0
   -12.6   -11.6   -10.6    -9.9    -9.5    -9.5    -9.9   -10.6   -11.6   -12.6
   -12.1   -11.0    -9.9    -9.0    -8.5    -8.5    -9.0    -9.9   -11.0   -12.1
   -11.7   -10.5    -9.2    -8.2    -7.5    -7.5    -8.2    -9.2   -10.5   -11.7
   -11.4   -10.0    -8.6    -7.3    -6.5    -6.5    -7.3    -8.6   -10.0   -11.4
   -11.1    -9.6    -8.0    -6.4    -5.4    -5.4    -6.4    -8.0    -9.6   -11.1
   -10.8    -9.2    -7.5    -5.7    -4.5    -4.5    -5.7    -7.5    -9.2   -10.8
   -10.7    -9.0    -7.2    -5.3    -3.9    -3.9    -5.3    -7.2    -9.0   -10.7
   -10.6    -9.0    -7.1    -5.1    -3.6    -3.6    -5.1    -7.1    -9.0   -10.6
   -10.7    -9.0    -7.2    -5.3    -3.9    -3.9    -5.3    -7.2    -9.0   -10.7
  Spread 1.9 dB with the reverberation, 9.4 dB direct; worst 4 kHz loss -0.9 dB; direct to reverberant -10.8 to -1.6 dB
  Dead spots: 0 of 100 cells; hot spots: 0; median direct level -9.1 dB; mean 4 kHz loss -0.4 dB

Checks:
  [PASS] zones/mounting: Every speaker has clearance to the floor, the ceiling and the zones.
  [PASS] zones/room_acoustics: The reverberation of the room is stated.
  [PASS] zones/hf_coverage: Every zone gets 4000 Hz within 6 dB of the axis.
  [PASS] zones/interference: No two speakers comb in a zone.
  [PASS] zones/intelligibility: The direct sound is clear enough in every zone.
  [PASS] map/mounting: Every speaker has clearance to the floor, the ceiling and the zones.
  [PASS] map/room_acoustics: The reverberation of the room is stated.
  [PASS] map/uniformity: The direct sound differs by 9.4 dB over the floor.
  [PASS] map/dead_spots: There are no dead spots.
  [PASS] audit/evaluation: confirmed by the audit of the advisor
  [PASS] audit/map_layout: confirmed by the audit of the advisor

Violations:
  - none

Warnings:
  - none

Recommendations:
  - Fix a speaker above head height to the structure with a bracket rated for its weight and a separate safety
    cable.

Suggested adjustments (nothing is applied):
  none

Notes:
  - Levels are relative: 0 dB is a speaker without a cut at 1 m on its axis. They are not absolute sound
    pressure levels.
  - These are estimates to aim speakers by. Listen and measure afterwards.
  - The presets are illustrative, made-up example values, not measurements. Replace them with your own.

Safety: Read-only: nothing was changed and no sound was played. Aim, move or delay speakers; never boost to
  fill a gap, and leave every limiter on.

OVERALL STATUS: PASS (zones PASS, floor map PASS, audits PASS)
exit status: 0
```

How to read it:

- **Dispersion** is how the speaker spreads its sound: woofer and tweeter diameter with the crossover, or the nominal angles of a horn. **DI** is
  its directivity index on the axis: how much it concentrates the sound forward.
- **Zones** are the places where people work. `direct` comes straight from the speakers. `SPL` has the reverberation added. A star marks a primary
  zone, which is judged more strictly.
- **4 kHz off axis** is the treble that this place loses because nobody points a speaker at it. **This is the figure to aim by.**
- **D/R** is the direct sound against the reverberation, and **C50** tells how well speech can be followed.
- **Paths** has one line for each speaker and zone. `left` and `up` are seen from the speaker: a negative `left` means that the zone is to its
  right.
- **The floor map** shows direct levels at ear height. The bottom row is the wall where y is 0. A `*` is a dead spot, a `!` a hot spot.
- **Audits:** the planner lets the advisor work everything out again and compares.

### Change something

Options replace values of the preset, or turn its speakers. Here the speaker hangs lower and looks 30 degrees past the bench:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset one-bay-single-speaker --mount-height Shelf=2.1 --toe-in Shelf=30 | sed -n '/^Changed/,/^$/p;/^Zones/,/^$/p;/^OVERALL/p'
```

```text
Changed by options:
  --mount-height Shelf=2.1
  --toe-in Shelf=30

Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis   D/R  C50  intelligibility  strongest speaker
  Workbench*    -8.7  -1.0            -0.2  -6.4  8.8  high             Shelf
  Between the zones: direct 0.0 dB, SPL 0.0 dB (derived: highest minus lowest)

OVERALL STATUS: WARN (zones PASS, floor map WARN, audits PASS)
```

A 25 mm dome forgives the wrong angle: the bench loses only 0.2 dB at 4 kHz. The `WARN` comes from the floor map, because a lower speaker makes the
level [less even](#height-and-down-tilt).

### JSON for scripts

`--json` prints the plan with both reports of the advisor in it. This is the beginning:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench --json | sed -n '1,18p'
```

```text
{
  "schema_version": 1,
  "kind": "room_coverage_plan",
  "read_only": true,
  "applied": false,
  "live_sound_changed": false,
  "preset": "narrow-horn-misses-bench",
  "description": "A 60 x 40 degree horn looks down the garage while the bench is off to the side: turn the horn, do not boost the treble",
  "status": "FAIL",
  "exit_code": 1,
  "status_rule": "The worst wins: the verdict for the zones, the verdict for the floor map, and FAIL for a result that the audit does not confirm.",
  "status_parts": {
    "evaluation": "FAIL",
    "map": "WARN",
    "audits": "PASS"
  },
  "overrides": {},
  "inputs": {
```

And these are the parts that a script needs most:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench --json | python3 -c 'import json, sys; plan = json.load(sys.stdin); evaluation = plan["evaluation"]; print(json.dumps({"exit_code": plan["exit_code"], "hf_drop_4khz_db": evaluation["zones"][0]["hf_drop_4khz_db"], "dead_spot_count": plan["map"]["summary"]["dead_spot_count"], "adjustments": evaluation["adjustments"], "projected": evaluation["projected"]}, indent=2))'
```

```text
{
  "exit_code": 1,
  "hf_drop_4khz_db": -19.863,
  "dead_spot_count": 36,
  "adjustments": [
    {
      "speaker": "Horn",
      "toe_in_delta_deg": -54.9,
      "downward_tilt_delta_deg": 3.6,
      "mounting_height_m": null,
      "delay_fill_ms": null,
      "reasons": [
        "aims at Workbench: at most 0 instead of 54 degrees off the axis"
      ]
    }
  ],
  "projected": {
    "verdict": "pass",
    "interference_before": 0,
    "interference_after": 0,
    "worst_hf_drop_before_db": -19.863,
    "worst_hf_drop_after_db": 0.0
  }
}
```

- `inputs` has the exact layouts that were judged, after all options. `evaluation` and `map` are the reports of the advisor, unchanged.
- **`WARN` exits with 0.** A script that has to stop on warnings must look at `status`.
- **Errors are not JSON.** They are one line on stderr with the exit status 2, also with `--json`.

## What shapes the sound at a place

Four things decide what arrives at your ears: how far the speaker is, where it points, how wide it spreads, and how much the room adds.

### Distance: 6 dB for each doubling

In the open, direct sound falls by about 6 dB each time the distance doubles:

| Distance | 1 m | 2 m | 4 m | 8 m |
|---|---|---|---|---|
| Direct level | 0 dB | -6.0 dB | -12.0 dB | -18.1 dB |

What counts is the **ratio** of the distances. Between 0.5 m and 4 m from a low shelf there are 18 dB. That is why a speaker right above the bench
is loud there and gone two bays further.

### Dispersion: a cone, a dome or a horn

A driver that is large compared with the wavelength beams. At 4 kHz the wavelength is 86 mm: a 25 mm dome is small against it, a 200 mm cone is not.
A waveguide or a horn is made for a certain angle instead, and holds it down to a frequency that depends on its size. This asks the advisor about
five drivers, with listeners 2 m away:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
import math
from garage_audio import coverage_advisor as advisor

def cone(woofer):
    return {'type': 'piston', 'woofer_diameter_mm': woofer, 'tweeter_diameter_mm': 25, 'crossover_hz': 5000}

def horn(horizontal, vertical, di):
    return {'type': 'horn', 'horizontal_deg': horizontal, 'vertical_deg': vertical, 'di_db': di}

ANGLES = (0, 15, 30, 45, 60)
zones = [{'name': f'{angle} degrees', 'x_m': 5 + 2 * math.cos(math.radians(angle)),
          'y_m': 5 + 2 * math.sin(math.radians(angle)), 'ear_height_m': 1.6} for angle in ANGLES]
print('4 kHz loss in dB  ' + ''.join(f'{angle:6} deg' for angle in ANGLES))
for name, source in (('25 mm dome', {**cone(130), 'crossover_hz': 2500}), ('130 mm cone', cone(130)),
                     ('200 mm cone', cone(200)), ('90 x 60 deg horn', horn(90, 60, 8)),
                     ('60 x 40 deg horn', horn(60, 40, 12))):
    speaker = {'name': 'Test', 'x_m': 5, 'y_m': 5, 'z_m': 1.6, 'azimuth_deg': 0, 'elevation_deg': 0, **source}
    report = advisor.evaluate_coverage({'room': {'length_m': 10, 'width_m': 10, 'height_m': 3, 'rt60_s': 0.5},
                                        'speakers': [speaker], 'zones': zones})
    print(f'{name:<18}' + ''.join(f"{zone['hf_drop_4khz_db']:10.1f}" for zone in report['zones']))
EOF
```

```text
4 kHz loss in dB       0 deg    15 deg    30 deg    45 deg    60 deg
25 mm dome               0.0      -0.1      -0.2      -0.5      -0.7
130 mm cone              0.0      -1.7      -7.1     -18.8     -25.3
200 mm cone              0.0      -4.3     -28.5     -17.6     -24.2
90 x 60 deg horn         0.0      -0.7      -2.7      -6.0     -10.7
60 x 40 deg horn         0.0      -1.5      -6.0     -13.5     -24.0
```

- **The dome barely notices the angle** at 4 kHz. In a two-way speaker with a low crossover it is the tweeter that plays there, so such a speaker is
  easy to aim.
- **A large cone that plays up to 5 kHz is a flashlight.** 30 degrees off the axis its treble is gone. The value rises again at 45 degrees because a
  beam has side lobes; that is no useful sound.
- **A horn loses 6 dB at half of its nominal angle:** the 60 degree horn at 30 degrees, the 90 degree horn at 45. "60 x 40" are full angles.
- **Pattern control has a lower end.** Below `pattern` (1000 Hz if you do not say) the horn spreads wider and wider. A small horn that promises 60
  degrees does not do so at 500 Hz, and a plan that looks tidy at 4 kHz is much wider in the bass.

**Off the axis the sound does not get quieter first. It gets dull first**, because the lows still arrive. People then call the speaker muffled and
reach for the treble.

### Height and down-tilt

Raising a speaker helps twice: the nearest listener is no longer so near, and heads and car roofs are out of the way. The one-bay garage with its
speaker at 1.9, 2.1 and 2.45 m:

```sh
for z in 1.9 2.1 2.45; do python3 examples/room-coverage/plan_room_coverage.py --preset one-bay-single-speaker --mount-height Shelf=$z | grep -E '^  Shelf  |^  Spread|^OVERALL'; done
```

```text
  Shelf    piston  2.75  0.30  1.90     90.0      -25.0    0.0   0.00  130/25 mm at 2500 Hz  3.6  1.20
  Spread 4.3 dB with the reverberation, 13.7 dB direct; worst 4 kHz loss -0.9 dB; direct to reverberant -10.6 to 3.0 dB
OVERALL STATUS: WARN (zones PASS, floor map WARN, audits PASS)
  Shelf    piston  2.75  0.30  2.10     90.0      -25.0    0.0   0.00  130/25 mm at 2500 Hz  3.6  1.20
  Spread 3.1 dB with the reverberation, 11.9 dB direct; worst 4 kHz loss -0.9 dB; direct to reverberant -10.7 to 1.1 dB
OVERALL STATUS: PASS (zones PASS, floor map PASS, audits PASS)
  Shelf    piston  2.75  0.30  2.45     90.0      -25.0    0.0   0.00  130/25 mm at 2500 Hz  3.6  1.20
  Spread 1.9 dB with the reverberation, 9.4 dB direct; worst 4 kHz loss -0.9 dB; direct to reverberant -10.8 to -1.6 dB
OVERALL STATUS: PASS (zones PASS, floor map PASS, audits PASS)
```

**The direct sound over the floor varies by 13.7, 11.9 and 9.4 dB**: the same speaker and room, only higher.

- **Then tilt it down at the ears.** The angle is `atan((speaker height - ear height) / horizontal distance)`. From 2.45 m to ears at 1.6 m, 2.5 m
  away, that is about 19 degrees.
- **The tilt matters most for narrow patterns.** 20 degrees of error cost a dome next to nothing. For a horn with a vertical angle of 40 degrees,
  they are its edge.
- **Aim at the far part of an area**, and let the near part sit a little off the axis. The nearer people have level to spare, so the two effects
  even out.
- **Leave at least 0.1 m to the ceiling**, or the advisor fails the mounting.

### The room: direct against reverberant sound

The direct sound falls with the distance. The reverberation is about equally loud everywhere. At the **critical distance** they are the same, and
beyond it the room wins:

```text
Dc  = 0.141 * sqrt(Q * R)                      Q: directivity, R: room constant in m2
D/R = 10 * log10(Q_listener * R / (16 * pi * d^2))
```

A larger R (more absorption) or a larger Q (a speaker that concentrates its sound) pushes the critical distance out. In the same furnished two-bay
room at 1 kHz, the planner gives 1.62 m for the small two-way speaker of `head-height-over-bench` and 4.06 m for the horn of
`narrow-horn-misses-bench`. But Q only helps where the horn points.

**Do not be fooled by an even `SPL`.** In a live room the reverberation fills every dead spot with level, so a meter shows the same everywhere. It
is the wrong kind of sound: late, blurred and without direction. Louder does not help either, because it raises both. See [critical
distance](speech-clarity-and-workshop-pa-guide.md#critical-distance-and-drr-speaker-against-room).

### Two speakers: comb filtering

Two speakers with the same signal at different distances arrive at different times. Where one is half a period late, they cancel:

```text
first notch = 1000 / (2 * difference in ms)        then again at 3, 5, 7 ... times that
```

1.5 ms, which is half a metre, puts the first notch at about 330 Hz, in the middle of voices. A step to the side moves all the notches, so **no
equalizer setting is right for two places**. The advisor lists two arrivals that are 1 to 35 ms apart and within 10 dB of each other. Within 3 dB it
is `severe`. More in the [glossary](audio-dsp-glossary.md#comb-filtering).

### Delay a fill

A **fill** is a second speaker for a far area. It is nearer to the people there, so without a delay it arrives *before* the main speaker, and the
two comb. Delay it, and let it arrive **5 to 20 ms after** the main sound:

```text
delay of the fill = 1000 * (distance to main - distance to fill) / 343 + 5 to 20 ms
```

The ear takes the direction from the first arrival and adds what follows shortly after. This is the [Haas
effect](audio-dsp-glossary.md#haas-effect), and the advisor calls it `aligned`. It still combs a little. It is the least disturbing way for two
speakers to serve one place, not a perfect one.

## The verdict rules

These are the rules of the [coverage advisor](../coverage-advisor.md#verdicts):

| Check | `WARN` | `FAIL` |
|---|---|---|
| `hf_coverage`, for each zone | **More than 6 dB** lost at 4 kHz | **More than 12 dB** in a primary zone |
| `interference`, for each zone | Two speakers comb, or `severe` in a zone that is not primary | `severe` in a primary zone |
| `intelligibility`, for each zone | `poor`, or `reverberant` (C50 below -2 dB) in a primary zone | |
| `uniformity`, for the map | The **direct sound differs by more than 12 dB** over the floor | |
| `dead_spots`, for the map | At least one dead spot | |
| `mounting` | Less than 0.45 m above the floor | Less than 0.15 m above the floor, less than 0.1 m below the ceiling, or in the way of a person: below 2.1 m and less than 0.3 m to the side of a zone |
| `room_acoustics` | Neither an RT60 nor a surface class is given | |

- A **dead spot** has more than 6 dB less direct sound than the median cell, **or** loses more than 12 dB at 4 kHz. A **hot spot** has more than 6
  dB above the median, and gives no warning on its own.
- **If no zone is primary, all of them are**, so nothing is judged mildly by mistake.
- **The map never fails for its sound.** It has no idea which parts of the floor matter to you. **Dead spots behind the speaker or under the car are
  fine.** A map `WARN` is a question: does anybody stand there?

**The overall status is the worst of three parts**, which the last line of the output names:

1. the verdict for the zones,
2. the verdict for the floor map,
3. the audits: a result that the audit of the advisor does not confirm is a `FAIL`.

## The presets

All values are made up to show one thing each.

| Preset | Status | Lesson |
|---|---|---|
| `one-bay-single-speaker` | `PASS` | One speaker, high and well aimed, is enough, and it cannot comb |
| `one-bay-bare-drywall` | `WARN` | Perfect aim does not repair an echoing room |
| `two-bay-bench-pair` | `PASS` | A pair that is toed in and tilted works for places in the middle |
| `bookshelf-pair-straight-ahead` | `FAIL` | Two nearly equal arrivals 1.5 ms apart comb severely |
| `narrow-horn-misses-bench` | `FAIL` | A horn must point at the people. Turn it, do not boost it |
| `ceiling-wide-range-falloff` | `FAIL` | Large full-range cones in the ceiling serve only what is right below them |
| `head-height-over-bench` | `FAIL` | Good sound does not excuse a speaker that somebody walks into |
| `wide-spacing-center-gap` | `WARN` | Two good zones can have a dead zone between them |
| `three-bay-delayed-fill` | `PASS` | A delayed fill carries the sound into the third bay |
| `three-bay-undelayed-fill` | `WARN` | The same fill without a delay combs |

## One-bay garage

### One speaker is enough

`one-bay-single-speaker` is the [quick start](#quick-start): one small two-way speaker in the middle of the long wall, just below the ceiling and
tilted at the bench on the other side. **Start here.** Add a second speaker only for a place that the first one does not reach, or for stereo at one
seat. Where both are heard, they can comb.

### The same garage with bare drywall

Nothing about the speaker changes in `one-bay-bare-drywall`, only the walls:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset one-bay-bare-drywall | sed -n '/^Zones/,/^  Workbench/p;/WARN\]/p;/^Suggested/,/^$/p;/^OVERALL/p'
```

```text
Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct  SPL  4 kHz off axis    D/R   C50  intelligibility  strongest speaker
  Workbench*    -8.5  6.0            -0.0  -13.9  -2.4  reverberant      Shelf
  [WARN] zones/intelligibility: Workbench: speech is hard to follow (clarity C50 about -2.4 dB).
Suggested adjustments (nothing is applied):
  none

OVERALL STATUS: WARN (zones WARN, floor map PASS, audits PASS)
```

It is 7 dB louder than in the furnished garage and harder to follow. **The planner suggests nothing, because no turn and no tilt helps here.** What
does is absorption or a shorter distance. The surface classes one after the other:

```sh
for s in concrete drywall furnished treated; do echo "$s:"; python3 examples/room-coverage/plan_room_coverage.py --preset one-bay-bare-drywall --surface-class $s | grep -E '^  At 1 kHz|^  Workbench\*|^OVERALL'; done
```

```text
concrete:
  At 1 kHz: RT60 4.73 s, room constant 1.7 m2
  Workbench*    -8.5  10.0            -0.0  -18.1  -7.1  poor             Shelf
OVERALL STATUS: WARN (zones WARN, floor map PASS, audits PASS)
drywall:
  At 1 kHz: RT60 2.19 s, room constant 3.9 m2
  Workbench*    -8.5  6.0            -0.0  -13.9  -2.4  reverberant      Shelf
OVERALL STATUS: WARN (zones WARN, floor map PASS, audits PASS)
furnished:
  At 1 kHz: RT60 0.38 s, room constant 28.4 m2
  Workbench*    -8.5  -1.0            -0.0  -6.1  8.9  high             Shelf
OVERALL STATUS: PASS (zones PASS, floor map PASS, audits PASS)
treated:
  At 1 kHz: RT60 0.19 s, room constant 81.5 m2
  Workbench*    -8.5  -4.3            -0.0  -1.8  17.9  high             Shelf
OVERALL STATUS: PASS (zones PASS, floor map PASS, audits PASS)
```

How to get there: [room treatment and diffusers](room-treatment-and-diffuser-guide.md), and the [treatment planner](../treatment-planner.md) for the
numbers. Shelves full of stuff, a sofa and a rug count, too.

### A speaker at head height

In `head-height-over-bench`, a speaker on a low shelf hangs right where the head of the person at the bench is. The sound is fine, and the plan
fails anyway:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset head-height-over-bench | sed -n '/FAIL\]/p;/^Suggested/,/^$/p;/^OVERALL/p'
```

```text
  [FAIL] zones/mounting: Shelf: is in the way of a person at Workbench.
  [FAIL] map/mounting: Shelf: is in the way of a person at Workbench.
Suggested adjustments (nothing is applied):
  - Shelf: toe-in +0 deg, down-tilt +63.4 deg, mount at 2.1 m (clear of heads; aims at Workbench: at most 0
    instead of 63 degrees off the axis)
  Projected verdict of the zones with all of them: PASS; worst 4 kHz loss 0.0 instead of -0.5 dB, combing
    pairs 0 instead of 0

OVERALL STATUS: FAIL (zones FAIL, floor map FAIL, audits PASS)
```

Type the suggestion in as options:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset head-height-over-bench --mount-height Shelf=2.1 --down-tilt Shelf=63.4 | sed -n '/WARN\]/p;/^OVERALL/p'
```

```text
  [WARN] map/uniformity: The direct sound differs by 18.5 dB over the floor.
OVERALL STATUS: WARN (zones PASS, floor map WARN, audits PASS)
```

No collision any more. The warning that is left is the distance: a speaker 0.6 m from the ears is much louder there than in the rest of the garage.
For a nearfield speaker that is the point. For music everywhere, hang it higher or on the opposite wall. 2.1 m is only the limit of the check:
**more is better**, and tall people exist.

## Two-bay garage or workshop

### A pair for the bench and the car

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset two-bay-bench-pair | sed -n '/^Speakers/,/^Checks/{/^Checks/!p};/^OVERALL/p'
```

```text
Speakers (m, degrees, dB, ms; DI at 4 kHz, Dc = critical distance at 1 kHz):
  speaker  type       x     y     z  azimuth  elevation  level  delay            dispersion   DI    Dc
  Left     piston  0.30  1.50  2.60     20.0      -20.0    0.0   0.00  130/25 mm at 2500 Hz  3.6  1.58
  Right    piston  0.30  4.50  2.60    -20.0      -20.0    0.0   0.00  130/25 mm at 2500 Hz  3.6  1.58

Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis   D/R  C50  intelligibility  strongest speaker
  Workbench*    -6.2  -0.0            -0.0  -4.5  7.4  high             Left
  Car hood     -10.7  -0.7            -0.0  -9.0  6.3  high             Left
  Between the zones: direct 4.6 dB, SPL 0.7 dB (derived: highest minus lowest)

Paths (degrees off the axis: total, to the left, upwards):
  zone       speaker  distance  off axis   left    up  4 kHz loss  level   D/R  arrival
  Workbench  Left       2.84 m      13.4   13.4  -1.2        -0.0   -9.2  -4.5   8.3 ms
  Workbench  Right      2.84 m      13.4  -13.4  -1.2        -0.0   -9.2  -4.5   8.3 ms
  Car hood   Left       4.85 m       8.2   -1.5   8.1        -0.0  -13.8  -9.0  14.1 ms
  Car hood   Right      4.85 m       8.2    1.5   8.1        -0.0  -13.8  -9.0  14.1 ms

Interference:
  - none

Floor map:
  Direct level in dB at 1.2 m, cells of 0.65 x 0.6 m; x to the right, y upwards; * dead spot, ! hot spot
    -6.4    -6.7    -7.5    -8.5    -9.6   -10.5   -11.5   -12.3   -13.1   -13.9
    -4.8    -5.1    -6.2    -7.4    -8.7    -9.8   -10.9   -11.8   -12.7   -13.5
    -3.9    -4.1    -5.2    -6.7    -8.0    -9.3   -10.4   -11.4   -12.4   -13.2
    -4.0    -4.1    -5.0    -6.3    -7.7    -8.9   -10.1   -11.2   -12.1   -13.0
    -4.6    -4.6    -5.2    -6.3    -7.5    -8.8    -9.9   -11.0   -12.0   -12.9
    -4.6    -4.6    -5.2    -6.3    -7.5    -8.8    -9.9   -11.0   -12.0   -12.9
    -4.0    -4.1    -5.0    -6.3    -7.7    -8.9   -10.1   -11.2   -12.1   -13.0
    -3.9    -4.1    -5.2    -6.7    -8.0    -9.3   -10.4   -11.4   -12.4   -13.2
    -4.8    -5.1    -6.2    -7.4    -8.7    -9.8   -10.9   -11.8   -12.7   -13.5
    -6.4    -6.7    -7.5    -8.5    -9.6   -10.5   -11.5   -12.3   -13.1   -13.9
  Spread 1.7 dB with the reverberation, 10.0 dB direct; worst 4 kHz loss -0.9 dB; direct to reverberant -12.2 to -2.5 dB
  Dead spots: 0 of 100 cells; hot spots: 0; median direct level -8.8 dB; mean 4 kHz loss -0.3 dB

OVERALL STATUS: PASS (zones PASS, floor map PASS, audits PASS)
```

- **The bench is in the middle, so both speakers arrive together** and there is nothing to comb.
- **The hood is 4.6 dB quieter in direct sound**, because it is 4.85 m instead of 2.84 m away. With the reverberation it is only 0.7 dB.
- **No dead spot in the whole room**: small domes, mounted high, toed in by 20 degrees and tilted by 20.

**The `PASS` holds for the middle only.** With the bench half a metre to the side, the two arrive 1.5 ms apart:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset two-bay-bench-pair --zone name=Workbench,x=2.5,y=3.5,ear=1.6,primary=true | sed -n '/^Interference/,/^$/p;/^OVERALL/p'
```

```text
Interference:
  - Workbench: Left and Right [severe] arrive 1.52 ms and 1.8 dB apart, first notch at 329 Hz

OVERALL STATUS: FAIL (zones FAIL, floor map PASS, audits PASS)
```

So enter the place where you really stand. For a long bench, enter both ends. If you walk around a lot, one speaker for each area is the better
plan.

### The pair that looks straight ahead

`bookshelf-pair-straight-ahead` is a common first try: two speakers on the end wall, left as they are, and a bench that is not in the middle:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset bookshelf-pair-straight-ahead | sed -n '/^Zones/,/^Floor map/{/^Floor map/!p};/FAIL\]/,/severe/p;/^Suggested/,/^$/p;/^OVERALL/p'
```

```text
Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct  SPL  4 kHz off axis    D/R   C50  intelligibility  strongest speaker
  Workbench*    -7.9  6.0            -0.4  -13.5  -3.7  reverberant      Left
  Between the zones: direct 0.0 dB, SPL 0.0 dB (derived: highest minus lowest)

Paths (degrees off the axis: total, to the left, upwards):
  zone       speaker  distance  off axis   left     up  4 kHz loss  level    D/R  arrival
  Workbench  Left       2.79 m      37.8   36.0  -12.4        -0.3  -10.1  -12.5   8.1 ms
  Workbench  Right      3.31 m      48.4  -47.5  -10.4        -0.5  -12.0  -14.8   9.7 ms

Interference:
  - Workbench: Left and Right [severe] arrive 1.53 ms and 1.9 dB apart, first notch at 327 Hz

  [FAIL] zones/interference: Workbench: Left and Right arrive 1.5 ms apart and 1.9 dB different, which causes
      severe comb filtering.
Suggested adjustments (nothing is applied):
  - Left: toe-in +36 deg, down-tilt +12.4 deg, set the delay to 1.53 ms (aims at Workbench: at most 0 instead
    of 38 degrees off the axis; less comb filtering with the other speakers)
  - Right: toe-in -47.5 deg, down-tilt +10.4 deg (aims at Workbench: at most 0 instead of 48 degrees off the
    axis)
  Projected verdict of the zones with all of them: WARN; worst 4 kHz loss 0.0 instead of -0.4 dB, combing
    pairs 0 instead of 1

OVERALL STATUS: FAIL (zones FAIL, floor map WARN, audits PASS)
```

The bench loses hardly any treble. **What fails is the timing:** 1.53 ms and 1.9 dB apart, with the first notch at 327 Hz. The fix that counts is
the delay of the nearer speaker:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset bookshelf-pair-straight-ahead --delay Left=1.53 | sed -n '/^Interference/,/^$/p;/WARN\]/p;/^OVERALL/p'
```

```text
Interference:
  - none

  [WARN] zones/intelligibility: Workbench: speech is hard to follow (clarity C50 about -3.7 dB).
  [WARN] map/uniformity: The direct sound differs by 12.2 dB over the floor.
OVERALL STATUS: WARN (zones WARN, floor map WARN, audits PASS)
```

From `FAIL` to `WARN`. The rest is bare drywall. **The delay is right for this bench and wrong for the mirrored place** on the other side. If
several people work in different corners, give each corner one speaker instead.

### Worked fix: turn the narrow horn

A PA horn of 60 x 40 degrees looks down the garage, and the bench is off to the side. This is the whole output:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench; echo "exit status: $?"
```

```text
Room coverage plan. Read-only: nothing is changed and no sound is played.

Preset: narrow-horn-misses-bench (illustrative example values)
  A 60 x 40 degree horn looks down the garage while the bench is off to the side: turn the horn, do not boost
  the treble

Room:
  7 x 6 x 2.8 m, 117.6 m3; surface class furnished
  At 1 kHz: RT60 0.48 s, room constant 52.3 m2

Speakers (m, degrees, dB, ms; DI at 4 kHz, Dc = critical distance at 1 kHz):
  speaker  type     x     y     z  azimuth  elevation  level  delay   dispersion    DI    Dc
  Horn     horn  0.30  3.50  2.40      0.0      -10.0    0.0   0.00  60 x 40 deg  12.0  4.06

Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis    D/R  C50  intelligibility  strongest speaker
  Workbench*   -21.2  -9.0           -19.9  -15.8  5.7  high             Horn
  Between the zones: direct 0.0 dB, SPL 0.0 dB (derived: highest minus lowest)

Paths (degrees off the axis: total, to the left, upwards):
  zone       speaker  distance  off axis   left    up  4 kHz loss  level    D/R  arrival
  Workbench  Horn       3.40 m      53.7  -53.3  -7.7       -19.9  -21.2  -15.8   9.9 ms

Interference:
  - none

Floor map:
  Direct level in dB at 1.2 m, cells of 0.7 x 0.6 m; x to the right, y upwards; * dead spot, ! hot spot
   -28.1*  -23.8*  -21.1*  -19.5*  -18.4   -17.8   -17.7   -17.8   -18.1   -18.5
   -27.3*  -21.6*  -18.6*  -16.9   -15.9   -15.6   -15.8   -16.3   -16.9   -17.5
   -27.5*  -19.5*  -16.1*  -14.2   -13.6   -13.8   -14.4   -15.1   -15.9   -16.7
   -28.9*  -18.0*  -14.1*  -12.3   -12.1   -12.6   -13.5   -14.4   -15.4   -16.3
   -28.8*  -17.7*  -13.7*  -12.0   -11.8   -12.4   -13.3   -14.3   -15.3   -16.2
   -27.9*  -18.9*  -15.3*  -13.5   -13.0   -13.3   -14.0   -14.8   -15.7   -16.5
   -27.2*  -20.9*  -17.8*  -16.0   -15.1   -15.0   -15.3   -15.8   -16.5   -17.2
   -27.8*  -23.1*  -20.3*  -18.6*  -17.6   -17.1   -17.0   -17.3   -17.7   -18.2
   -28.9*  -25.1*  -22.7*  -21.1*  -20.0*  -19.3   -19.0   -18.9   -19.0   -19.3
   -30.1*  -26.9*  -24.7*  -23.2*  -22.1*  -21.4   -20.9   -20.6   -20.5   -20.6
  Spread 1.9 dB with the reverberation, 18.3 dB direct; worst 4 kHz loss -30.0 dB; direct to reverberant -25.6 to -0.9 dB
  Dead spots: 36 of 100 cells; hot spots: 0; median direct level -17.6 dB; mean 4 kHz loss -11.4 dB

Checks:
  [PASS] zones/mounting: Every speaker has clearance to the floor, the ceiling and the zones.
  [PASS] zones/room_acoustics: The reverberation of the room is stated.
  [FAIL] zones/hf_coverage: Workbench: loses 19.9 dB at 4000 Hz because it is off the axis of the speakers.
  [PASS] zones/interference: No two speakers comb in a zone.
  [PASS] zones/intelligibility: The direct sound is clear enough in every zone.
  [PASS] map/mounting: Every speaker has clearance to the floor, the ceiling and the zones.
  [PASS] map/room_acoustics: The reverberation of the room is stated.
  [WARN] map/uniformity: The direct sound differs by 18.3 dB over the floor.
  [WARN] map/dead_spots: 36 of 100 cells are dead spots.
  [PASS] audit/evaluation: confirmed by the audit of the advisor
  [PASS] audit/map_layout: confirmed by the audit of the advisor
  [PASS] audit/suggestions: confirmed by the audit of the advisor

Violations:
  - Workbench: loses 19.9 dB at 4000 Hz because it is off the axis of the speakers.

Warnings:
  - The direct sound differs by 18.3 dB over the floor.
  - 36 of 100 cells are dead spots.

Recommendations:
  - Fix a speaker above head height to the structure with a bracket rated for its weight and a separate safety
    cable.
  - Aim a speaker at the zone; do not boost the treble.
  - Look at the adjustments, change one thing at a time by hand, and listen.
  - Turn down or aim away the speaker at the hot spots, or add one near the dead spots; do not boost.
  - Aim a speaker at the dead spots that matter, or add a delayed fill there.

Suggested adjustments (nothing is applied):
  - Horn: toe-in -54.9 deg, down-tilt +3.6 deg (aims at Workbench: at most 0 instead of 54 degrees off the
    axis)
  Projected verdict of the zones with all of them: PASS; worst 4 kHz loss 0.0 instead of -19.9 dB, combing
    pairs 0 instead of 0

Notes:
  - Levels are relative: 0 dB is a speaker without a cut at 1 m on its axis. They are not absolute sound
    pressure levels.
  - These are estimates to aim speakers by. Listen and measure afterwards.
  - The projected verdict is about the zones only. Plan the changed layout to see its floor map.
  - The presets are illustrative, made-up example values, not measurements. Replace them with your own.

Safety: Read-only: nothing was changed and no sound was played. Aim, move or delay speakers; never boost to
  fill a gap, and leave every limiter on.

OVERALL STATUS: FAIL (zones FAIL, floor map WARN, audits PASS)
exit status: 1
```

The bench is 53.3 degrees to the right of the axis (`left` is -53.3), and the horn ends at 30. So 19.9 dB are missing at 4 kHz. **The planner prints
the cure:** toe-in -54.9 degrees, which is clockwise, and 3.6 degrees further down. One thing at a time, first the turn:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench --toe-in Horn=-54.9 | sed -n '/^Changed/,/^$/p;/^Zones/,/^  Workbench/p;/^OVERALL/p'
```

```text
Changed by options:
  --toe-in Horn=-54.9

Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis  D/R  C50  intelligibility  strongest speaker
  Workbench*   -10.8  -6.9            -0.2  0.2  9.5  high             Horn
OVERALL STATUS: WARN (zones PASS, floor map WARN, audits PASS)
```

Then the tilt as well:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench --toe-in Horn=-54.9 --down-tilt Horn=3.6 | sed -n '/^Changed/,/^$/p;/^Speakers/,/^  Workbench/p;/^Floor map/,/^OVERALL/{/^Floor map/,/^$/p;/WARN\]/p;/audit\/turned/p;/^OVERALL/p}'
```

```text
Changed by options:
  --toe-in Horn=-54.9
  --down-tilt Horn=3.6

Speakers (m, degrees, dB, ms; DI at 4 kHz, Dc = critical distance at 1 kHz):
  speaker  type     x     y     z  azimuth  elevation  level  delay   dispersion    DI    Dc
  Horn     horn  0.30  3.50  2.40    -54.9      -13.6    0.0   0.00  60 x 40 deg  12.0  4.06

Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis  D/R  C50  intelligibility  strongest speaker
  Workbench*   -10.6  -6.9             0.0  0.4  9.6  high             Horn
Floor map:
  Direct level in dB at 1.2 m, cells of 0.7 x 0.6 m; x to the right, y upwards; * dead spot, ! hot spot
   -38.0*  -37.8*  -35.2*  -32.8*  -31.5*  -30.9*  -30.7*  -30.8*  -31.1*  -31.4*
   -36.0*  -35.3*  -31.7*  -29.3*  -28.4*  -28.3*  -28.6*  -29.0*  -29.5*  -30.1*
   -33.9*  -31.8*  -27.1*  -25.5*  -25.4*  -25.9*  -26.5*  -27.3*  -28.0*  -28.7*
   -32.0*  -25.7*  -21.9*  -21.7*  -22.5*  -23.5*  -24.6*  -25.6*  -26.5*  -27.4*
   -24.1*  -18.4*  -17.4*  -18.3*  -19.8*  -21.3*  -22.7*  -24.0*  -25.1*  -26.2*
   -17.4*  -14.1*  -13.7!  -15.2!  -17.2   -19.1   -20.9*  -22.4*  -23.8*  -25.0*
   -15.2*  -11.9!  -11.2!  -12.8!  -15.0!  -17.2   -19.2   -21.0   -22.5   -23.8
   -14.9!  -11.5!  -10.6!  -11.6!  -13.6!  -15.8!  -17.8   -19.7   -21.3   -22.7
   -15.4!  -12.4!  -11.1!  -11.6!  -13.1!  -14.9!  -16.9   -18.7   -20.3   -21.8
   -16.4   -13.7!  -12.3!  -12.3!  -13.2!  -14.7!  -16.3   -18.0   -19.6   -21.0
  Spread 2.4 dB with the reverberation, 27.4 dB direct; worst 4 kHz loss -30.0 dB; direct to reverberant -30.4 to 0.4 dB
  Dead spots: 57 of 100 cells; hot spots: 23; median direct level -21.9 dB; mean 4 kHz loss -17.3 dB

  [WARN] map/uniformity: The direct sound differs by 27.4 dB over the floor.
  [WARN] map/dead_spots: 57 of 100 cells are dead spots.
  [PASS] audit/turned: confirmed by the audit of the advisor
OVERALL STATUS: WARN (zones PASS, floor map WARN, audits PASS)
```

| | Before | Turned | Turned and tilted |
|---|---|---|---|
| 4 kHz at the bench | -19.9 dB | -0.2 dB | 0.0 dB |
| Direct level at the bench | -21.2 dB | -10.8 dB | -10.6 dB |
| Verdict for the zones | `FAIL` | `PASS` | `PASS` |
| Dead spots on the map | 36 | 62 | 57 |
| Overall | `FAIL` | `WARN` | `WARN` |

**10.6 dB more direct sound at the bench, without one more watt.** But look at the last rows: the bench got its sound from the rest of the floor.
That is what a narrow pattern does, and it is why the *projected* verdict, which only knows the zones, promised a `PASS` and the whole plan is a
`WARN`. If only the bench matters, you are done. If the car matters too, add it as a zone and look for a wider horn or a second speaker.

**Mind the sign.** `--toe-in Horn=54.9` turns the horn away from the bench:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench --toe-in Horn=54.9 | grep -E '^  Workbench\*|^OVERALL'
```

```text
  Workbench*   -35.7  -9.2           -30.0  -27.2  5.5  high             Horn
OVERALL STATUS: FAIL (zones FAIL, floor map WARN, audits PASS)
```

### Full-range cones in the ceiling

`ceiling-wide-range-falloff` has two 200 mm cones that play up to 5 kHz and face straight down. The car right below one of them is happy, and 92 of
100 cells are dead spots. Here the aim is not the main problem but the speaker. The same places with small two-way speakers instead:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset ceiling-wide-range-falloff | sed -n '/^Zones/,/^  Car hood/p;/^  Dead spots/p;/^OVERALL/p'
```

```text
Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis    D/R   C50  intelligibility  strongest speaker
  Workbench*   -11.1  -2.8           -29.0  -12.3   6.1  high             Front
  Car hood      -0.3   1.4            -0.4    6.7  14.4  high             Rear
  Dead spots: 92 of 100 cells; hot spots: 4; median direct level -10.4 dB; mean 4 kHz loss -22.0 dB
OVERALL STATUS: FAIL (zones FAIL, floor map WARN, audits PASS)
```

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset ceiling-wide-range-falloff --speaker name=Front,type=piston,x=2,y=3,z=2.65,azimuth=0,elevation=-90,woofer=130,tweeter=25,crossover=2500 --speaker name=Rear,type=piston,x=5,y=3,z=2.65,azimuth=0,elevation=-90,woofer=130,tweeter=25,crossover=2500 | sed -n '/^Zones/,/^  Car hood/p;/^  Dead spots/p;/^OVERALL/p'
```

```text
Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis   D/R   C50  intelligibility  strongest speaker
  Workbench*    -7.9  -0.6            -0.8  -6.4   6.7  high             Front
  Car hood      -0.1   2.3            -0.1   1.9  10.3  high             Rear
  Dead spots: 0 of 100 cells; hot spots: 0; median direct level -7.5 dB; mean 4 kHz loss -0.6 dB
OVERALL STATUS: WARN (zones WARN, floor map PASS, audits PASS)
```

**From 29.0 to 0.8 dB of lost treble, and no dead spot left.** The remaining `WARN` is comb filtering between the two at the bench. If you must keep
the large cones, turn the front one at the bench, as the planner suggests, or hang more of them closer together with less level each.

## Three-bay shop

### The gap between two horns

In `wide-spacing-center-gap`, two horns hang 9 m apart, one for the bench and one for the lift. Both zones pass, and nobody asked about the middle:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset wide-spacing-center-gap | sed -n '/^Zones/,/^  Between/p;/^Floor map/,/^$/p;/^OVERALL/p'
```

```text
Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis  D/R  C50  intelligibility  strongest speaker
  Workbench*    -7.8  -4.0            -0.5  0.2  8.6  high             Left
  Lift          -7.8  -4.0            -0.5  0.2  8.6  high             Right
  Between the zones: direct 0.0 dB, SPL 0.0 dB (derived: highest minus lowest)
Floor map:
  Direct level in dB at 1.2 m, cells of 1.2 x 0.6 m; x to the right, y upwards; * dead spot, ! hot spot
   -15.6   -15.1   -16.4   -18.8   -20.6   -20.6   -18.8   -16.4   -15.1   -15.6
   -14.7   -14.1   -15.8   -18.6   -20.8   -20.8   -18.6   -15.8   -14.1   -14.7
   -13.8   -13.0   -15.1   -18.6   -21.1*  -21.1*  -18.6   -15.1   -13.0   -13.8
   -12.9   -11.8   -14.6   -18.7   -21.4*  -21.4*  -18.7   -14.6   -11.8   -12.9
   -12.1   -10.7!  -14.3   -19.1   -22.0*  -22.0*  -19.1   -14.3   -10.7!  -12.1
   -11.7    -9.9!  -14.5   -19.8*  -22.7*  -22.7*  -19.8*  -14.5    -9.9!  -11.7
   -12.2    -9.8!  -15.4   -20.7*  -23.6*  -23.6*  -20.7*  -15.4    -9.8!  -12.2
   -14.0*  -11.4   -17.1*  -22.2*  -24.8*  -24.8*  -22.2*  -17.1*  -11.4   -14.0*
   -17.2*  -14.9*  -19.8*  -24.1*  -26.4*  -26.4*  -24.1*  -19.8*  -14.9*  -17.2*
   -23.0*  -21.2*  -24.3*  -26.9*  -28.4*  -28.4*  -26.9*  -24.3*  -21.2*  -23.0*
  Spread 1.6 dB with the reverberation, 18.6 dB direct; worst 4 kHz loss -30.0 dB; direct to reverberant -27.8 to -1.9 dB
  Dead spots: 42 of 100 cells; hot spots: 6; median direct level -17.1 dB; mean 4 kHz loss -12.8 dB

OVERALL STATUS: WARN (zones PASS, floor map WARN, audits PASS)
```

The columns 5 and 6 are the middle bay. It gets up to 14 dB less direct sound than the columns 2 and 9 in front of the horns, and next to no treble.
**This is why the planner looks at the floor and not only at your list.** The other way to find it is to list the middle bay as a zone.

A wider pattern closes most of the gap. The same places with 120 x 50 degree horns:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset wide-spacing-center-gap --speaker name=Left,type=horn,x=1.5,y=0.3,z=2.6,azimuth=90,elevation=-20,horizontal=120,vertical=50,di=8 --speaker name=Right,type=horn,x=10.5,y=0.3,z=2.6,azimuth=90,elevation=-20,horizontal=120,vertical=50,di=8 | sed -n '/^Zones/,/^  Between/p;/^Floor map/,/^$/p;/^OVERALL/p'
```

```text
Zones (relative dB; * primary; D/R = direct to reverberant):
  zone        direct   SPL  4 kHz off axis   D/R  C50  intelligibility  strongest speaker
  Workbench*    -7.7  -2.7            -0.4  -1.7  7.5  high             Left
  Lift          -7.7  -2.7            -0.4  -1.7  7.5  high             Right
  Between the zones: direct 0.0 dB, SPL 0.0 dB (derived: highest minus lowest)
Floor map:
  Direct level in dB at 1.2 m, cells of 1.2 x 0.6 m; x to the right, y upwards; * dead spot, ! hot spot
   -15.0   -14.7   -15.0   -15.6   -16.1   -16.1   -15.6   -15.0   -14.7   -15.0
   -14.1   -13.7   -14.2   -15.1   -15.8   -15.8   -15.1   -14.2   -13.7   -14.1
   -13.1   -12.7   -13.4   -14.6   -15.5   -15.5   -14.6   -13.4   -12.7   -13.1
   -12.0   -11.6   -12.6   -14.2   -15.4   -15.4   -14.2   -12.6   -11.6   -12.0
   -11.1   -10.5   -11.9   -13.9   -15.4   -15.4   -13.9   -11.9   -10.5   -11.1
   -10.4    -9.7   -11.4   -14.0   -15.6   -15.6   -14.0   -11.4    -9.7   -10.4
   -10.4    -9.5   -11.6   -14.4   -16.1   -16.1   -14.4   -11.6    -9.5   -10.4
   -11.7   -11.0   -12.8   -15.3   -16.8   -16.8   -15.3   -12.8   -11.0   -11.7
   -14.5*  -14.3*  -14.9*  -16.6*  -17.8   -17.8   -16.6*  -14.9*  -14.3*  -14.5*
   -18.1*  -19.3*  -17.4*  -18.1*  -18.9*  -18.9*  -18.1*  -17.4*  -19.3*  -18.1*
  Spread 1.0 dB with the reverberation, 9.8 dB direct; worst 4 kHz loss -26.6 dB; direct to reverberant -20.1 to -3.6 dB
  Dead spots: 18 of 100 cells; hot spots: 0; median direct level -14.3 dB; mean 4 kHz loss -6.2 dB

OVERALL STATUS: WARN (zones PASS, floor map WARN, audits PASS)
```

42 dead spots become 18, all of them in the strip along the wall with the horns, and the middle bay gets about 4 to 10 dB more direct sound. **The
price** is in the D/R column: 0.2 dB became -1.7 dB, because a wide horn also feeds the room more. A third speaker in the middle is the other cure.
Then check the overlaps.

### Worked fix: delay the fill

In a shop 10 m long, the main speaker is 7.5 m away from the lift in bay 3. A fill hangs in the middle of the room. Without a delay:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset three-bay-undelayed-fill | sed -n '/^Paths/,/^Floor map/{/^Floor map/!p};/WARN\]/,/comb/p;/^Suggested/,/^$/p;/^OVERALL/p'
```

```text
Paths (degrees off the axis: total, to the left, upwards):
  zone        speaker  distance  off axis   left     up  4 kHz loss  level    D/R  arrival
  Workbench   Main       2.24 m      14.6    0.0  -14.6        -0.1   -7.1    3.6   6.5 ms
  Workbench   Fill       3.35 m     142.6  180.0  -37.4       -16.8  -19.5  -13.2   9.8 ms
  Bay 3 lift  Main       7.47 m       4.3    0.0    4.3        -0.0  -17.5   -6.8  21.8 ms
  Bay 3 lift  Fill       2.42 m       4.4    0.0   -4.4        -0.0   -7.7    3.0   7.0 ms

Interference:
  - Bay 3 lift: Main and Fill [comb] arrive 14.72 ms and 9.8 dB apart, first notch at 34 Hz

  [WARN] zones/interference: Bay 3 lift: Main and Fill arrive 14.7 ms apart and 9.8 dB different, which causes
      comb filtering.
Suggested adjustments (nothing is applied):
  - Fill: set the delay to 14.72 ms (less comb filtering with the other speakers)
  Projected verdict of the zones with all of them: PASS; worst 4 kHz loss -1.6 instead of -1.6 dB, combing
    pairs 0 instead of 1

OVERALL STATUS: WARN (zones WARN, floor map PASS, audits PASS)
```

At the lift, the fill arrives 14.72 ms before the main speaker. The sound seems to come from the fill alone, and the two comb. **The suggested 14.72
ms make both arrive at the same moment.** That clears the warning, for this one spot. A little more delay is more robust, because then the main
speaker is first over a whole area. Four delays, with bay 2 added as a zone:

```sh
for d in 0 14.72 20 24; do echo "Fill delayed by $d ms:"; python3 examples/room-coverage/plan_room_coverage.py --preset three-bay-undelayed-fill --delay Fill=$d --zone name=Workbench,x=2.3,y=3,ear=1.6,primary=true --zone 'name=Bay 2,x=5,y=3,ear=1.6' --zone 'name=Bay 3 lift,x=7.7,y=3,ear=1.6,primary=true' | sed -n '/^Interference/,/^$/{/^  /p};/^OVERALL/p'; done
```

```text
Fill delayed by 0 ms:
  - Bay 2: Main and Fill [comb] arrive 10.75 ms and 9.5 dB apart, first notch at 46 Hz
  - Bay 3 lift: Main and Fill [comb] arrive 14.72 ms and 9.8 dB apart, first notch at 34 Hz
OVERALL STATUS: WARN (zones WARN, floor map PASS, audits PASS)
Fill delayed by 14.72 ms:
  - Bay 2: Main and Fill [comb] arrive 3.97 ms and 9.5 dB apart, first notch at 126 Hz
OVERALL STATUS: WARN (zones WARN, floor map PASS, audits PASS)
Fill delayed by 20 ms:
  - Bay 2: Main and Fill [aligned] arrive 9.25 ms and 9.5 dB apart, first notch at 54 Hz
  - Bay 3 lift: Main and Fill [aligned] arrive 5.28 ms and 9.8 dB apart, first notch at 95 Hz
OVERALL STATUS: PASS (zones PASS, floor map PASS, audits PASS)
Fill delayed by 24 ms:
  - Bay 2: Main and Fill [aligned] arrive 13.25 ms and 9.5 dB apart, first notch at 38 Hz
  - Bay 3 lift: Main and Fill [aligned] arrive 9.28 ms and 9.8 dB apart, first notch at 54 Hz
OVERALL STATUS: PASS (zones PASS, floor map PASS, audits PASS)
```

| Delay | Lift | Bay 2 | |
|---|---|---|---|
| 0 ms | Combs | Combs | The fill is first in both |
| 14.72 ms | Exactly together | **Combs** | Right for one spot only |
| 20 ms | Main first by 5.28 ms | Main first by 9.25 ms | `aligned` in both, the value of the preset `three-bay-delayed-fill` |
| 24 ms | Main first by 9.28 ms | Main first by 13.25 ms | `aligned` in both, but only with an external processor |

- **Garage Audio itself delays a speaker by 20 ms at most** ([safety invariants](safety-invariants.md#delays)). So the preset takes 20 ms. Anything
  longer, such as the 24 ms here, needs an external processor, or a zone with its own player, see [zone sync](../zone-sync.md).
- **Do not turn the fill up.** The effect gets lost when the late sound is more than about 10 dB louder than the first. At the lift it is already
  9.8 dB louder. `--level Fill=-3` makes it 6.8 dB.
- **Check the bench as well.** With 24 ms the fill arrives there 27.3 ms after the main speaker. It is 12.4 dB quieter, because the bench is behind
  it, so the advisor does not count it.

## Why EQ cannot fix a coverage gap

The bench of the narrow horn misses 19.9 dB at 4 kHz, and there is a treble knob. Why not turn it?

- **EQ changes what the speaker sends, not where.** It lifts the response on the axis and off the axis by the same amount. Whatever the knob says,
  the bench still gets 19.9 dB less than the axis: the loss of the driver off its axis comes on top.
- **Everybody else pays.** If the bench were right, the places on the axis would have 19.9 dB too much treble. That is painful, and at some volume
  dangerous for the ears.
- **The tweeter gets hot.** 6 dB are four times the power, and 19.9 dB are 98 times the power. One watt of treble would become 98. Tweeters are
  small, and that heat is what kills them.
- **It eats the headroom.** The limiter clamps the peaks, you hear distortion, and the gap is still there. See [gain staging and the
  limiter](gain-staging-and-limiter-guide.md).
- **It does nothing about time.** Comb filtering comes from two arrivals. A boost lifts both alike, they cancel as before, and the notches are
  elsewhere one step further.
- **It does not clear up a room.** Direct sound and reverberation rise together.

**What does work, in this order:** aim, position and height, a wider or a narrower pattern, a delayed fill, and absorption where the room is the
problem.

The software holds itself to this. The planner refuses a level above 0 dB:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench --level Horn=6; echo "exit status: $?"
```

```text
error: speakers[0].level_db: must be a number from -40 to 0 dB; a boost is refused
exit status: 2
```

And the audit of the advisor fails every filter above 0 dB (`eq_cut_only`), here on the layout of the preset with a turned horn, which passes
without it:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench --toe-in Horn=-54.9 --down-tilt Horn=3.6 --json | PYTHONPATH=. python3 -B -c '
import json, sys
from garage_audio import coverage_advisor as advisor

layout = json.load(sys.stdin)["inputs"]["evaluate"]
for gain in (-3, 6):
    report = advisor.audit_coverage_plan({**layout, "eq": [{"speaker": "Horn", "freq_hz": 4000, "gain_db": gain}]})
    status = {check["name"]: check["status"] for check in report["checks"]}["eq_cut_only"]
    print(f"{gain:+} dB:", report["verdict"], "eq_cut_only", status, *report["violations"])
'
```

```text
-3 dB: pass eq_cut_only pass
+6 dB: fail eq_cut_only fail eq[0]: boosts 4000 Hz by 6 dB.
```

**Cuts are allowed**, for example to tame a hot spot, but they do not fill anything. The audit only looks at the sign: it does not calculate what a
filter does to the sound. More about the rule:

- [Coverage advisor: safety](../coverage-advisor.md#safety)
- [CamillaDSP safety linting: `cut_only`](camilladsp-safety-linting-guide.md#only-cut), which checks the whole chain of a finished configuration
- [What to do instead of a boost](rew-and-autoeq-interop.md#what-to-do-instead-of-a-boost)
- [Safety invariants](safety-invariants.md#limiter-headroom-and-cuts), and where they are enforced

## Command reference

`SPEAKER` and `ZONE` are the names in the layout. Options can come in any order.

| Option | What it does |
|---|---|
| `--list-presets` | Lists the presets with their status, and exits with 0 |
| `--preset NAME` | The layout to start from |
| `--all` | Plans every preset. The worst status decides |
| `--json`, `--format json` | JSON instead of text |
| `--format table` | Text, the default |
| `--length-m`, `--width-m`, `--height-m` | Size of the room |
| `--rt60-s S` | Measured reverberation time. Replaces the surface class of a preset |
| `--surface-class NAME` | `concrete`, `drywall`, `furnished` or `treated`. Replaces a measured RT60. Not both |
| `--speaker SPEC` | A speaker, repeatable. **Replaces all speakers of the preset** |
| `--zone SPEC` | A work zone, repeatable. **Replaces all zones of the preset** |
| `--mount-height SPEAKER=M` | New `z` |
| `--level SPEAKER=DB` | New level, -40 to 0. A boost is refused |
| `--delay SPEAKER=MS` | New delay, 0 to 50. It replaces the old one |
| `--toe-in SPEAKER=DEG` | Turns it: **added** to the azimuth, positive is counter-clockwise from above |
| `--down-tilt SPEAKER=DEG` | Tilts it: **subtracted** from the elevation, positive is further down |
| `--ear-height ZONE=M` | New height of the ears |
| `--grid-x N`, `--grid-y N` | Cells of the map, 2 to 20 each. Default: 10 |
| `--listener-height-m M` | Height of the ears on the map. Default: 1.2 |
| `-h`, `--help` | Help with examples |

A `SPEC` is `key=value` pairs separated by commas, or a JSON object:

| For | Keys |
|---|---|
| Every speaker | `name`, `type` (`piston`, `waveguide` or `horn`), `x`, `y`, `z`, `azimuth`, `elevation`, and if needed `level` and `delay` |
| `piston` | `woofer` and `tweeter`, the diameters in mm, and `crossover` in Hz |
| `waveguide`, `horn` | `horizontal` and `vertical`, the full angles, `di` in dB **or** `q`, and if needed `pattern` in Hz |
| A zone | `name`, `x`, `y`, `ear`, and if needed `primary` (`true` or `false`) |

The ranges are in the [input tables of the advisor](../coverage-advisor.md#input).

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | `PASS` **or `WARN`** |
| 1 | `FAIL` |
| 2 | Invalid input, with one line that starts with `error:` on stderr and nothing on stdout |

A misspelled name is an error and is not ignored silently:

```sh
python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench --toe-in Hron=-54.9; echo "exit status: $?"
```

```text
error: --toe-in: there is no speaker named 'Hron'
exit status: 2
```

`--all` and `--list-presets` do not take layout options:

```sh
python3 examples/room-coverage/plan_room_coverage.py --all --length-m 5; echo "exit status: $?"
```

```text
error: --length-m: cannot be combined with --all
exit status: 2
```

### All presets at once

`--all` prints every plan and then a summary, which is shown here:

```sh
python3 examples/room-coverage/plan_room_coverage.py --all | sed -n '/^All presets/,$p'
```

```text
All presets:
  [PASS] two-bay-bench-pair
  [PASS] one-bay-single-speaker
  [PASS] three-bay-delayed-fill
  [WARN] three-bay-undelayed-fill
  [WARN] one-bay-bare-drywall
  [WARN] wide-spacing-center-gap
  [FAIL] narrow-horn-misses-bench
  [FAIL] ceiling-wide-range-falloff
  [FAIL] bookshelf-pair-straight-ahead
  [FAIL] head-height-over-bench

WORST STATUS: FAIL
```

`--all` itself exits with 1, because four presets are meant to fail.

## Plan your own garage

1. **Measure the room**: length, width and height. Choose the corner for 0, 0. Best measure the RT60, too, see [room decay](../room-decay.md).
   Otherwise choose the surface class that comes closest, and `drywall` or `concrete` if in doubt.
2. **List the places where people are**: bench, hood, lift, chair. Ears are at about 1.6 m when you stand and 1.2 m when you sit. Mark what matters
   most as `primary`.
3. **Pick positions that can carry a speaker**: a stud, a joist or concrete, clear of the door, the lift and heads. The structure decides first, the
   sound second.
4. **Look up the speaker**: diameters and crossover, or nominal angles and DI. Use a measured directivity plot to check the angle at 4 kHz, if the
   maker has one.
5. **Start from the nearest preset** and change **one thing at a time**. Watch the 4 kHz column first, then the interference, then the map.
6. **Do it, then listen and measure.** Walk through the garage with pink noise or a familiar voice at a low level. The [measurement
   walkthrough](measurement-walkthrough.md) shows how to measure. If the result disagrees with the plan, the result is right.

A layout of your own needs no preset. This is a one-bay garage with a measured RT60:

```sh
python3 examples/room-coverage/plan_room_coverage.py --length-m 6 --width-m 4 --height-m 2.6 --rt60-s 0.5 --speaker name=Shelf,type=piston,x=3,y=0.3,z=2.4,azimuth=90,elevation=-25,woofer=130,tweeter=25,crossover=2500 --zone name=Bench,x=3,y=3,ear=1.6,primary=true | sed -n '/^Room:/,/^Interference/{/^Interference/!p};/^  Spread/,/^$/p;/^OVERALL/p'
```

```text
Room:
  6 x 4 x 2.6 m, 62.4 m3; measured RT60
  At 1 kHz: RT60 0.50 s, room constant 25.2 m2

Speakers (m, degrees, dB, ms; DI at 4 kHz, Dc = critical distance at 1 kHz):
  speaker  type       x     y     z  azimuth  elevation  level  delay            dispersion   DI    Dc
  Shelf    piston  3.00  0.30  2.40     90.0      -25.0    0.0   0.00  130/25 mm at 2500 Hz  3.6  1.13

Zones (relative dB; * primary; D/R = direct to reverberant):
  zone    direct   SPL  4 kHz off axis   D/R  C50  intelligibility  strongest speaker
  Bench*    -9.0  -0.6            -0.0  -7.6  5.7  high             Shelf
  Between the zones: direct 0.0 dB, SPL 0.0 dB (derived: highest minus lowest)

Paths (degrees off the axis: total, to the left, upwards):
  zone   speaker  distance  off axis  left   up  4 kHz loss  level   D/R  arrival
  Bench  Shelf      2.82 m       8.5   0.0  8.5        -0.0   -9.0  -7.6   8.2 ms

  Spread 1.9 dB with the reverberation, 10.6 dB direct; worst 4 kHz loss -0.9 dB; direct to reverberant -12.6 to -2.1 dB
  Dead spots: 0 of 100 cells; hot spots: 6; median direct level -9.9 dB; mean 4 kHz loss -0.4 dB

OVERALL STATUS: PASS (zones PASS, floor map PASS, audits PASS)
```

If something is missing, the planner says what:

```sh
python3 examples/room-coverage/plan_room_coverage.py --length-m 6 --rt60-s 0.5; echo "exit status: $?"
```

```text
error: the layout is not complete: give --preset NAME or --width-m, --height-m, --speaker, --zone
exit status: 2
```

### What you hear, and what to try

| What you hear | Probable cause | Try this |
|---|---|---|
| Dull at the bench, crisp elsewhere | The bench is off the axis | [Turn or tilt the speaker](#worked-fix-turn-the-narrow-horn) |
| Dull everywhere except right below the speaker | A large cone plays too high | [A smaller driver or a lower crossover](#full-range-cones-in-the-ceiling) |
| Hollow, and it changes with every step | Two speakers, or a reflection | [Delay the nearer speaker](#worked-fix-delay-the-fill), or turn one off to find out. If it stays: [bench reflections](sbir-and-workbench-reflection-guide.md#use-case-the-workbench-comb-filter) |
| Loud everywhere, but no word is clear | The room | [Absorption, or a shorter distance](#the-same-garage-with-bare-drywall) |
| Too loud below the speaker, too quiet far away | The ratio of the distances | [Mount it higher](#height-and-down-tilt), or use a delayed fill |
| The voice comes from the wrong speaker | The fill arrives first or is too loud | [Delay it more, or turn it down](#worked-fix-delay-the-fill) |

## Advisor and planner limits

**These are estimates to aim speakers by, and no measurement.** A `PASS` means that the numbers you typed in fit together.

- **Single reflections are not calculated.** A bare wall, a bench top or a car roof next to a speaker makes its own comb filtering.
- **Nothing blocks the sound.** Shelves, vehicles, a raised lift, an open door and people do not exist for the advisor.
- **Nothing below 250 Hz.** For the bass see [SBIR](sbir-and-workbench-reflection-guide.md), [room modes](../room-acoustics.md#room-modes) and the
  [multi-sub optimizer](../multisub-optimizer.md).
- **No noise and no absorption of the air.** A compressor covers more than any angle. See [speech clarity](speech-clarity-and-workshop-pa-guide.md).
- **The reverberation is taken to be even in the whole room.** In a small or a long, low garage it is not.
- **The drivers are models.** A real speaker differs from a piston or an ideal horn, most of all around the crossover. Calculated at single frequencies,
  notches and side lobes look sharper than music makes them.
- **All speakers are taken to play the same signal.** That is the worst case for comb filtering. With stereo there is less.
- **Arrivals less than 1 ms apart are not listed**, so "none" does not mean a perfect sum.
- **Every pair of speakers is compared on its own.** Two speakers that are both far quieter than a third one can still give a comb warning. Look at
  the levels under `Paths` before you act on it.
- **Levels are relative.** They tell nothing about loudness, about the power you need or about your ears.
- **The map uses the centres of its cells, at one height.** In a room of 12 m, a cell is 1.2 m long, so narrow gaps can hide between them. Try
  `--listener-height-m` and a finer grid.
- **The values on the map are not audited.** The advisor has no audit for them. `audit/map_layout` only confirms that the map used the same room,
  speakers and zones.
- **The projected verdict knows the zones only.** Type the suggestions in as options to see their map. For the [narrow
  horn](#worked-fix-turn-the-narrow-horn) that made the difference between `PASS` and `WARN`.
- **`--speaker` and `--zone` replace the whole list.** To change one of several, use the options with its name, or type all of them again.
- **The planner checks 0 to 50 ms of delay**, and not whether your player or processor can do it.
- **The presets are made up.** Do not copy a position because it says `PASS`.
- **Mounting is checked for heights and heads, and for nothing else.** Weight, bracket, anchor, safety cable and the path of the garage door are up
  to you. Start with the [mounting advisor](../mounting-advisor.md).

## Run the tests

```sh
python3 -m unittest discover -s examples/room-coverage -p 'test_*.py'
```

## See also

- [Coverage advisor](../coverage-advisor.md): all formulas, fields and limits, the `garage-audio coverage` command and the use from Python
- [Speaker placement and imaging](speaker-placement-and-imaging-guide.md): stereo for one seat, with toe-in and the distances to the walls
- [Placement advisor](../placement-advisor.md): searches for positions instead of judging them
- [SBIR and workbench reflections](sbir-and-workbench-reflection-guide.md): the bass next to a wall, and the bounce from the bench
- [Speech clarity and workshop PA](speech-clarity-and-workshop-pa-guide.md): understanding voices over machines
- [Room treatment and diffusers](room-treatment-and-diffuser-guide.md): when the room is the problem
- [Speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md): anchors, tethers and the garage door
- [Zone sync and garage climate](zone-sync-and-garage-climate-guide.md): several players, and the open door
- [CamillaDSP safety linting](camilladsp-safety-linting-guide.md): the last check before a configuration goes live
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
