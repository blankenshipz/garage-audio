# Speaker-boundary (SBIR) and workbench reflection guide

The kick drum has no punch, whatever you do to the equalizer. Voices at the workbench sound as if they came through a tube. Both have the same
cause: sound that bounces off something hard, arrives a little late and cancels a part of the sound that came straight to you. This guide
shows how to find out which wall or bench does it, and how to repair it with a tape measure instead of a boost.

> **The one rule: move the speaker, never boost the null.** A null is a cancellation and not a lack of power. A boost feeds the reflection
> as well as the direct sound, and your amplifier pays for both.

> **Status:** the presets are **illustrative, made-up examples**, and everything else is **calculated** from stated distances. **Nothing on this
> page was measured or played on speakers.** The script plays nothing and changes no setting. Only a microphone at your seat has the last word.

| You want to | Go to |
|---|---|
| Move a speaker without an accident | [Safety first](#safety-first) |
| Get a first answer | [Quick start](#quick-start) |
| Understand why a wall eats bass | [Walls, floor and ceiling](#walls-floor-and-ceiling) |
| Get the punch back | [Use case: 2 to 3 feet off a concrete wall](#use-case-2-to-3-feet-off-a-concrete-wall) |
| Repair a corner | [Coincident nulls in a corner](#coincident-nulls-in-a-corner) |
| Know what winter does | [The cold garage](#the-cold-garage) |
| Get clear voices at the bench | [Use case: the workbench comb filter](#use-case-the-workbench-comb-filter) |
| Decide about foam | [What an absorber can and cannot do](#what-an-absorber-can-and-cannot-do) |
| Know why there is no boost | [Why you never boost a null](#why-you-never-boost-a-null) |
| Enter your own garage | [Plan your own garage](#plan-your-own-garage) |
| Look up a symptom | [Troubleshooting and FAQ](#troubleshooting-and-faq) |
| Know what the numbers leave out | [What this does not check](#what-this-does-not-check) |

| File | What it is |
|---|---|
| [`plan_speaker_boundaries.py`](../../examples/sbir-reflections/plan_speaker_boundaries.py) | The planner. Standard library only, no network, opens no audio device, writes nothing |
| [`test_speaker_boundaries.py`](../../examples/sbir-reflections/test_speaker_boundaries.py) | Its tests |

Every null, notch, level and verdict comes from [`garage_audio/sbir_reflection_advisor.py`](../../garage_audio/sbir_reflection_advisor.py).
Its formulas, fields and limits are in the [SBIR and reflection advisor reference](../sbir-reflection-advisor.md).

## The short version

1. **Put the woofer within 0.30 m of the front wall, or at least 1.44 m away from it** (at 20 °C, with an 80 Hz crossover or without a
   subwoofer). The space between is where the punch goes missing.
2. **Never use the same distance twice.** Front wall, side wall and floor should each differ by a factor of 1.3 or more.
3. **On a bench, get the reflection point off the bench**, or cover it with something thick. A riser alone does not do it.
4. **Thin foam does nothing for a bass null.** An absorber that works in full there is as deep as the distance to the wall.
5. **Repair in this order:** placement, crossover, absorption. Equalizer cuts come last and only against *too much* level.
6. **Measure before and after.** The model knows a distance, not your garage.

## Safety first

- **Turn the amplifiers off before you move a speaker** or touch a speaker cable. Follow the
  [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) before they go on again.
- **Secure stands and risers.** A monitor on a riser at the front edge of a bench is easy to push off. Use a wide base and a non-slip layer,
  strap or bolt it down, and keep the cable where no sleeve or tool catches it.
- **Secure wall mounts against falling**, with rated anchors and a safety cable. "Flush" often means a wall mount: see
  [speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md).
- **Ask for help with heavy cabinets**, and do not carry them over cables.
- **Keep speakers, stands and absorbers clear** of the garage door, its tracks and springs, of heaters, vents and the electrical panel.
- **Keep absorbers away from sparks.** Felt, wool and foam do not belong next to welding or grinding. Read
  [the safety rules for panels](diy-acoustic-panels.md#safety-first) first.
- **Start again at a low volume.** Closer to a wall, the same knob position can give more bass than before.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. Where a command ends in `sed` or `grep`, the output below it is an
excerpt; every line shown is as printed.

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --list-presets
```

```text
Presets (illustrative example values, not measurements):
  flush-wall-with-sub-pass [PASS]: speakers high on the front wall of a tall garage, with a
      subwoofer up to 80 Hz (default)
  mid-bass-wall-null-warn [WARN]: speakers on stands 0.85 m in front of the wall, with a null near
      100 Hz
  coincident-corner-null-fail [FAIL]: speakers equally far from front wall, side wall and floor
  bare-steel-workbench-comb-fail [FAIL]: monitors directly on a bare steel workbench
  angled-stands-front-edge-pass [PASS]: monitors on tilted stands at the front edge of the bench,
      with an angled absorber
  cold-garage-front-wall-warn [WARN]: a garage at 0 C, where the null moves from 102 Hz down into
      the 80 Hz crossover region
  plywood-workbench-comb-fail [FAIL]: monitors directly on a plywood workbench, which reflects
      almost as much as steel
  padded-felt-workbench-warn [WARN]: the same monitors with thick felt on the bench: better, but
      still a comb filter
```

The word in brackets is the verdict. The first six presets are those of the advisor; the plywood and the felt bench belong to the planner. This is
the whole output for one of them:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset mid-bass-wall-null-warn; echo "exit status: $?"
```

```text
Speaker boundary and bench reflection plan

Preset: mid-bass-wall-null-warn
  speakers on stands 0.85 m in front of the wall, with a null near 100 Hz
  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: WARN

  Speed of sound      343.2 m/s at 20 C
  Subwoofer           crossover at 80 Hz
  Critical band       80 to 300 Hz

Boundaries:
  Front wall          0.85 m, zone: mid bass
                      nulls at 100.9, 302.8, 504.7 Hz
                      first peak at 201.9 Hz
  Side wall           1.6 m, zone: pulled out
                      nulls at 53.6, 160.9, 268.1 Hz
                      first peak at 107.3 Hz

Workbench or desk:
  none given

Checks:
  [WARN] NULL_IN_MID_BASS: The front wall at 0.85 m has its first null at 101 Hz, in the critical
    band from 80 to 300 Hz.
  [PASS] NULL_BELOW_BAND: The side wall at 1.6 m has its first null at 54 Hz, below the critical
    band from 80 Hz. The next, narrower one is at 161 Hz. At a seat that is not straight away from
    the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.

Recommendations:
  - Move the speaker to 0.30 m or less from the front wall, or to 1.44 m or more. Absorption is not
    practical below 120 Hz: it would have to be 0.85 m deep, and thin foam does nothing. Never boost
    the null.

Equalizer (cut-only, never boost a null):
  - Possible cut for front wall: Peaking at 201.9 Hz, Q 2, -3 dB
  - No cut for side wall: the peak at 107 Hz is next to a null of the front wall, where a cut would
    make the dip deeper.
  - Limiter ceiling: -1 dBFS
  - Never boost a quarter-wave null with an equalizer. The reflection gets the same boost as the
    direct sound, so they still cancel.
  - A boost only wastes amplifier headroom and adds cone excursion and distortion. Move the speaker,
    change the crossover or absorb the reflection.
  - Use a suggested cut only where a measurement at the seat shows too much level, and leave the
    limiter in place.

Not judged:
  - floor: the distance is not given.
  - ceiling: the distance is not given.
  - workbench: no bench or desk is given.

Assumptions:
  - Every surface is large, flat and rigid, and the listener is straight away from it. For side
    walls, floor and ceiling the real null is higher, so one that is judged to be below the band can
    still be in it.
  - Distances are from the acoustic center of the woofer, which is near the front of the cabinet.
  - Only the first null of a surface is judged; the higher ones are narrower and weaker.
  - Room modes, the baffle step and the directivity of the speaker are not counted.
  - The surface losses are typical midrange values, not measurements.

Safety note:
  - Read-only: nothing was changed. This is an estimate from stated values and does not replace a
    measurement. Turn the amplifiers off before you move a speaker, secure stands and wall mounts
    against falling, and start again at a low volume.
exit status: 0
```

How to read it:

- **Critical band** is where a null hurts and the speaker itself plays: 60 to 300 Hz, or from the crossover upwards if there is a subwoofer.
- **Zone** is the judgement of the first null of a surface:

| Zone | Meaning | Status |
|---|---|---|
| `flush` | At most 0.30 m. The null is at the top of the mid-bass or higher | `PASS` |
| `mid bass` | The null is in the critical band | `WARN` |
| `crossover overlap` | The null is within 25 % of the crossover, where speaker and subwoofer both play | `WARN` |
| `pulled out` | The null is below all of that | `PASS` |
| `above mid bass` | Above 300 Hz although it is more than 0.30 m away. Only in hot air | `PASS` |

- **Possible cut** is an offer for a measured excess, not a to-do list.
- **Not judged** is what you did not enter. **It never counts as passed.**
- The status is the worst of the checks. **`WARN` also exits with 0**, only `FAIL` with 1, and invalid input with 2.

From here on, most outputs stop before the equalizer section. Its three warnings, the assumptions and the safety note are the same every time.

## Walls, floor and ceiling

Bass leaves a speaker in all directions. The part that goes backwards hits the wall and comes back:

```text
  wall |<------ d ------>( woofer )----------- direct ------------>  you
       |<~~~~~~~~~~~~~~~~
       |~~~~~~~~~~~~~~~~~~~~~~~~~~~~ 2 d longer ~~~~~~~~~~~~~~~~~~>
```

The bounce travels `2 d` further. What that does depends on the wavelength:

```text
nulls = (2 k + 1) * c / (4 d)       d is a quarter wavelength: half a period late, direct sound and bounce cancel
peaks = k * c / (2 d)               d is half a wavelength: a whole period late, they add up, by 6 dB at most
c     = 331.3 * sqrt(1 + T / 273.15) m/s, 343.2 m/s at 20 °C
```

This is **speaker-boundary interference**, SBIR. Every surface near the speaker makes a pattern of its own:

| Surface | What is typical in a garage | What you can change |
|---|---|---|
| **Front wall**, behind the speaker | The worst one: the bounce comes straight at you, and a concrete wall gives nearly all of it back | The distance, all the way to flush |
| **Side wall** | Often different left and right: a wall here, shelves or the open bay there | The distance, or swap shelf and speaker |
| **Floor** | Bare concrete, and always there | The height of the woofer |
| **Ceiling** | A low one meets the floor halfway | The height, or a cloud for the higher frequencies |

The default preset stands near the front wall and far from everything else. Each surface still has its nulls, only not where they hurt:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py | sed -n '/^OVERALL/,/^Workbench/p'
```

```text
OVERALL STATUS: PASS

  Speed of sound      343.2 m/s at 20 C
  Subwoofer           crossover at 80 Hz
  Critical band       80 to 300 Hz

Boundaries:
  Front wall          0.2 m, zone: flush
                      nulls at 429.0, 1287.1, 2145.1 Hz
                      first peak at 858.0 Hz
  Side wall           2.6 m, zone: pulled out
                      nulls at 33.0, 99.0, 165.0 Hz
                      first peak at 66.0 Hz
  Floor               1.5 m, zone: pulled out
                      nulls at 57.2, 171.6, 286.0 Hz
                      first peak at 114.4 Hz
  Ceiling             2 m, zone: pulled out
                      nulls at 42.9, 128.7, 214.5 Hz
                      first peak at 85.8 Hz

Workbench or desk:
```

The floor null of 57.2 Hz lies below the 80 Hz crossover. There the subwoofer plays, from another place.

### Side wall, floor and ceiling are not that simple

The formula is right for a listener **straight away from the surface**. That fits the wall behind the speaker. For the other surfaces you sit off to the
side, the detour is shorter than `2 d`, and **the real null is higher**. So a `pulled out` for them is a hint and no proof.

You can get the real path from the bench options, because a floor is only a big bench. Give both heights above the floor. For the 1.5 m of
the preset, ears at 1.2 m and 3 m between them:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --speaker-height-m 1.5 --ear-height-m 1.2 --horizontal-distance-m 3 --surface concrete | grep -E 'Path|delay|Comb notches'
```

```text
  Path                direct 3.015 m, reflected 4.036 m, 1.021 m longer
  Reflection delay    2.98 ms (very early)
  Comb notches        168.1, 504.2, 840.3, 1176.4, 1512.5 Hz
```

**168 Hz instead of 57 Hz**, right in the mid-bass. For a side wall, enter the distance of the speaker and of your ears *from that wall* as the two
heights, and the distance along the wall as the horizontal one. A speaker 1 m from the wall has its simple null at 85.8 Hz. With ears 2.5 m from the
wall and 2.5 m along it, the first one is higher:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --speaker-height-m 1.0 --ear-height-m 2.5 --horizontal-distance-m 2.5 --surface concrete | grep -E 'Path|delay|Comb notches'
```

```text
  Path                direct 2.915 m, reflected 4.301 m, 1.386 m longer
  Reflection delay    4.04 ms (very early)
  Comb notches        123.8, 371.5, 619.2, 866.9, 1114.6 Hz
```

**Read only the path and the notches here.** The verdict and the advice of the bench check are made for the midrange on a bench and not for a wall.

## Use case: 2 to 3 feet off a concrete wall

The usual garage setup: bookshelf speakers on stands or on a shelf, 2 to 3 feet in front of a concrete wall, because a tool chest or a bike stands
behind them. These are 0.61, 0.76 and 0.91 m:

```sh
for d in 0.61 0.76 0.91; do python3 examples/sbir-reflections/plan_speaker_boundaries.py --front-wall-m $d | grep -E 'Front wall  |nulls at|first peak'; done
```

```text
  Front wall          0.61 m, zone: mid bass
                      nulls at 140.7, 422.0, 703.3 Hz
                      first peak at 281.3 Hz
  Front wall          0.76 m, zone: mid bass
                      nulls at 112.9, 338.7, 564.5 Hz
                      first peak at 225.8 Hz
  Front wall          0.91 m, zone: mid bass
                      nulls at 94.3, 282.9, 471.4 Hz
                      first peak at 188.6 Hz
```

| Woofer to wall | First null | First peak | What is there (general knowledge, not from the advisor) |
|---|---|---|---|
| 2 ft, 0.61 m | **140.7 Hz** | 281.3 Hz | The knock of a kick drum, the body of a snare, upper notes of a bass guitar |
| 2.5 ft, 0.76 m | **112.9 Hz** | 225.8 Hz | The punch of a kick drum |
| 3 ft, 0.91 m | **94.3 Hz** | 188.6 Hz | Kick drum and bass guitar, close to the usual crossover |

So the hole sits between about 94 and 141 Hz: just where a small speaker without a subwoofer has to deliver its punch. An octave higher, the same
wall adds up to 6 dB. **A hole at 113 Hz and a hump at 226 Hz sound thin and boxy at once.**

**Mind what you measure.** The distance counts from the acoustic center of the woofer, near the front of the cabinet. Two feet of *free space* behind a
cabinet 0.25 m deep are 0.86 m, and three feet are 1.16 m:

```sh
for d in 0.86 1.16; do python3 examples/sbir-reflections/plan_speaker_boundaries.py --front-wall-m $d | grep -E 'Front wall  |nulls at'; done
```

```text
  Front wall          0.86 m, zone: mid bass
                      nulls at 99.8, 299.3, 498.9 Hz
  Front wall          1.16 m, zone: mid bass
                      nulls at 74.0, 221.9, 369.8 Hz
```

### Fix it

**First choice: go back to the wall.** It is free, and you gain floor space. A 0.25 m deep cabinet that touches the wall is at about 0.25 m:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset mid-bass-wall-null-warn --front-wall-m 0.25 | sed '/^Not judged/,$d'
```

```text
Speaker boundary and bench reflection plan

Preset: mid-bass-wall-null-warn
  speakers on stands 0.85 m in front of the wall, with a null near 100 Hz
  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.
Overrides:
  --front-wall-m 0.25

OVERALL STATUS: PASS

  Speed of sound      343.2 m/s at 20 C
  Subwoofer           crossover at 80 Hz
  Critical band       80 to 300 Hz

Boundaries:
  Front wall          0.25 m, zone: flush
                      nulls at 343.2, 1029.6, 1716.1 Hz
                      first peak at 686.4 Hz
  Side wall           1.6 m, zone: pulled out
                      nulls at 53.6, 160.9, 268.1 Hz
                      first peak at 107.3 Hz

Workbench or desk:
  none given

Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.25 m has its first null at 343 Hz. At 0.30 m or less
    that is at the top of the mid-bass or higher.
  [PASS] NULL_BELOW_BAND: The side wall at 1.6 m has its first null at 54 Hz, below the critical
    band from 80 Hz. The next, narrower one is at 161 Hz. At a seat that is not straight away from
    the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.

Recommendations:
  - none

Equalizer (cut-only, never boost a null):
  - Possible cut for front wall: Lowshelf at 171.6 Hz, Q 0.7, -3 dB
  - Possible cut for side wall: Peaking at 107.3 Hz, Q 2, -3 dB
  - Limiter ceiling: -1 dBFS
  - Never boost a quarter-wave null with an equalizer. The reflection gets the same boost as the
    direct sound, so they still cancel.
  - A boost only wastes amplifier headroom and adds cone excursion and distortion. Move the speaker,
    change the crossover or absorb the reflection.
  - Use a suggested cut only where a measurement at the seat shows too much level, and leave the
    limiter in place.
```

The null has moved from 101 Hz to 343 Hz, where the cabinet begins to aim the sound forward. The wall now lifts the bass, and *that* is something an
equalizer may repair: the low shelf is offered for it, and it only cuts. Leave a rear port the free space that its maker asks for. (The description of
the preset still says 0.85 m. It is a fixed text; the `Overrides` count.)

**Second choice: come out far enough.** At 1.44 m the null is at 59.6 Hz, and with an 80 Hz crossover the subwoofer covers it:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset mid-bass-wall-null-warn --front-wall-m 1.44 | sed -n '/^OVERALL/p; /^Checks:/,/^$/p'
```

```text
OVERALL STATUS: PASS
Checks:
  [PASS] NULL_BELOW_BAND: The front wall at 1.44 m has its first null at 60 Hz, below the critical
    band from 80 Hz. The next, narrower one is at 179 Hz.
  [PASS] NULL_BELOW_BAND: The side wall at 1.6 m has its first null at 54 Hz, below the critical
    band from 80 Hz. The next, narrower one is at 161 Hz. At a seat that is not straight away from
    the side wall the real null is higher, so measure it.
  [PASS] COINCIDENT_NULLS_BELOW_BAND: Front wall and side wall are within 10.0 % of the same
    distance, so 2 nulls stack up at 54 to 60 Hz, which the subwoofer plays. Their next, narrower
    nulls stack up too, at 161 to 179 Hz.
```

Read the last check. The side wall at 1.6 m is now almost as far away, so the nulls stack. It passes only because the subwoofer plays there.
**Without a subwoofer, a speaker at 1.44 m still has the hole at 60 Hz**, although the zone passes.

**Third choice: the crossover.** If a subwoofer plays the range of the null from another place, the null of the speaker no longer matters. For this
the null has to be below 0.75 times the crossover. Above 120 Hz you begin to hear where the subwoofer stands, so the advisor proposes no
higher one. That leaves nulls up to 90 Hz, or distances from about 0.96 m:

```sh
for d in 0.76 0.91 0.96; do python3 examples/sbir-reflections/plan_speaker_boundaries.py --front-wall-m $d --sub-crossover-hz 120 | grep -E 'OVERALL|Front wall  |nulls at'; done
```

```text
OVERALL STATUS: WARN
  Front wall          0.76 m, zone: crossover overlap
                      nulls at 112.9, 338.7, 564.5 Hz
OVERALL STATUS: WARN
  Front wall          0.91 m, zone: crossover overlap
                      nulls at 94.3, 282.9, 471.4 Hz
OVERALL STATUS: PASS
  Front wall          0.96 m, zone: pulled out
                      nulls at 89.4, 268.1, 446.9 Hz
```

**At 2 to 3 feet, even a 120 Hz crossover does not clear the null.** You have to move the speaker. See the [crossover advisor](../crossover-advisor.md)
before you change a crossover.

## Coincident nulls in a corner

One null is a dip. Two or three at the same frequency are a hole. The advisor calls distances coincident when they differ by at most 15 %, and two
critical nulls in such a group fail. The classic is a speaker as far from the front wall as from the side wall and the floor:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset coincident-corner-null-fail | sed '/^Equalizer/,$d'
```

```text
Speaker boundary and bench reflection plan

Preset: coincident-corner-null-fail
  speakers equally far from front wall, side wall and floor
  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: FAIL

  Speed of sound      343.2 m/s at 20 C
  Subwoofer           crossover at 80 Hz
  Critical band       80 to 300 Hz

Boundaries:
  Front wall          0.95 m, zone: crossover overlap
                      nulls at 90.3, 271.0, 451.6 Hz
                      first peak at 180.6 Hz
  Side wall           1 m, zone: crossover overlap
                      nulls at 85.8, 257.4, 429.0 Hz
                      first peak at 171.6 Hz
  Floor               0.98 m, zone: crossover overlap
                      nulls at 87.6, 262.7, 437.8 Hz
                      first peak at 175.1 Hz

Workbench or desk:
  none given

Checks:
  [WARN] NULL_AT_CROSSOVER: The front wall at 0.95 m has its first null at 90 Hz, within 25 % of the
    crossover at 80 Hz.
  [WARN] NULL_AT_CROSSOVER: The side wall at 1 m has its first null at 86 Hz, within 25 % of the
    crossover at 80 Hz.
  [WARN] NULL_AT_CROSSOVER: The floor at 0.98 m has its first null at 88 Hz, within 25 % of the
    crossover at 80 Hz.
  [FAIL] COINCIDENT_MID_BASS_NULLS: Front wall, floor and side wall are within 5.0 % of the same
    distance, so 3 nulls stack up at 86 to 90 Hz, in the band that matters most.

Recommendations:
  - Place the speaker asymmetrically: make each distance to front wall, floor and side wall at least
    1.3 times the next shorter one, and take at least one of them out of the mid-bass.
  - Move the speaker to 0.30 m or less from the front wall, or to 1.44 m or more. Absorption is not
    practical below 120 Hz: it would have to be 0.95 m deep, and thin foam does nothing. Never boost
    the null.
  - Move the speaker to 0.30 m or less from the side wall, or to 1.44 m or more. At a seat that is
    not straight away from the side wall the real null is higher, so measure it. Or raise the
    crossover to 115 Hz or more, then judge again. Absorption is not practical below 120 Hz: it
    would have to be 1.00 m deep, and thin foam does nothing. Never boost the null.
  - Change the height of the speaker to 0.30 m or less from the floor, or to 1.44 m or more. At a
    seat that is not straight away from the floor the real null is higher, so measure it. Or raise
    the crossover to 117 Hz or more, then judge again. Absorption is not practical below 120 Hz: it
    would have to be 0.98 m deep, and thin foam does nothing. Never boost the null.
```

Three nulls between 86 and 90 Hz, next to the crossover. Now repair it one step at a time. Pushing the speaker to the wall alone is not enough:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset coincident-corner-null-fail --front-wall-m 0.25 | sed -n '/^OVERALL/p; /^Checks:/,/^$/p'
```

```text
OVERALL STATUS: FAIL
Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.25 m has its first null at 343 Hz. At 0.30 m or less
    that is at the top of the mid-bass or higher.
  [WARN] NULL_AT_CROSSOVER: The side wall at 1 m has its first null at 86 Hz, within 25 % of the
    crossover at 80 Hz.
  [WARN] NULL_AT_CROSSOVER: The floor at 0.98 m has its first null at 88 Hz, within 25 % of the
    crossover at 80 Hz.
  [FAIL] COINCIDENT_MID_BASS_NULLS: Floor and side wall are within 2.0 % of the same distance, so 2
    nulls stack up at 86 to 88 Hz, in the band that matters most.
```

Side wall and floor still agree within 2 %. Move the side wall to 1.6 m too:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset coincident-corner-null-fail --front-wall-m 0.25 --side-wall-m 1.6 | sed -n '/^OVERALL/p; /^Checks:/,/^$/p'
```

```text
OVERALL STATUS: WARN
Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.25 m has its first null at 343 Hz. At 0.30 m or less
    that is at the top of the mid-bass or higher.
  [PASS] NULL_BELOW_BAND: The side wall at 1.6 m has its first null at 54 Hz, below the critical
    band from 80 Hz. The next, narrower one is at 161 Hz. At a seat that is not straight away from
    the side wall the real null is higher, so measure it.
  [WARN] NULL_AT_CROSSOVER: The floor at 0.98 m has its first null at 88 Hz, within 25 % of the
    crossover at 80 Hz.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
```

One null is left, from the floor. A speaker cannot leave the floor out, so a lone `WARN` like this can be a good result. If the side wall has to stay at
1 m, a crossover of 120 Hz with the front wall at 0.25 m passes as well, if your subwoofer plays that high cleanly:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset coincident-corner-null-fail --front-wall-m 0.25 --sub-crossover-hz 120 | sed -n '/^OVERALL/p; /^Checks:/,/^$/p'
```

```text
OVERALL STATUS: PASS
Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.25 m has its first null at 343 Hz. At 0.30 m or less
    that is at the top of the mid-bass or higher.
  [PASS] NULL_BELOW_BAND: The side wall at 1 m has its first null at 86 Hz, below the critical band
    from 120 Hz. The next, narrower one is at 257 Hz. At a seat that is not straight away from the
    side wall the real null is higher, so measure it.
  [PASS] NULL_BELOW_BAND: The floor at 0.98 m has its first null at 88 Hz, below the critical band
    from 120 Hz. The next, narrower one is at 263 Hz. At a seat that is not straight away from the
    floor the real null is higher, so measure it.
  [PASS] COINCIDENT_NULLS_BELOW_BAND: Floor and side wall are within 2.0 % of the same distance, so
    2 nulls stack up at 86 to 88 Hz, which the subwoofer plays. Their next, narrower nulls stack up
    too, at 257 to 263 Hz.
```

**Halfway up is a corner too.** Under a 2.4 m ceiling, a woofer at 1.2 m is equally far from floor and ceiling:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --floor-m 1.2 --ceiling-m 1.2 --sub-crossover-hz 80 | sed -n '/^OVERALL/p; /^Checks:/,/^$/p'
```

```text
OVERALL STATUS: FAIL
Checks:
  [WARN] NULL_AT_CROSSOVER: The floor at 1.2 m has its first null at 72 Hz, within 25 % of the
    crossover at 80 Hz.
  [WARN] NULL_AT_CROSSOVER: The ceiling at 1.2 m has its first null at 72 Hz, within 25 % of the
    crossover at 80 Hz.
  [FAIL] COINCIDENT_MID_BASS_NULLS: Floor and ceiling are within 0.0 % of the same distance, so 2
    nulls stack up at 72 to 72 Hz, in the band that matters most.
```

Raise or lower the speaker, and tilt it towards the ears.

## The cold garage

Sound is slower in cold air, so **every null moves down**. The cold preset has a speaker 0.84 m from the wall at 0 °C:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset cold-garage-front-wall-warn | sed -n '/^OVERALL/,/^Workbench/p'
```

```text
OVERALL STATUS: WARN

  Speed of sound      331.3 m/s at 0 C
  Subwoofer           crossover at 80 Hz
  Critical band       80 to 300 Hz

Boundaries:
  Front wall          0.84 m, zone: crossover overlap
                      nulls at 98.6, 295.8, 493.0 Hz (the first one is at 102.1 Hz at 20 C)
                      first peak at 197.2 Hz
  Side wall           1.6 m, zone: pulled out
                      nulls at 51.8, 155.3, 258.8 Hz (the first one is at 53.6 Hz at 20 C)
                      first peak at 103.5 Hz

Workbench or desk:
```

At 20 °C the null is at 102.1 Hz, in the mid-bass. At 0 °C it is at 98.6 Hz and enters the crossover region, which ends at 100 Hz. Both are
warnings, so this speaker should move in any season. Near a limit, the temperature alone can change the verdict:

```sh
for t in 0 20; do python3 examples/sbir-reflections/plan_speaker_boundaries.py --front-wall-m 1.40 --sub-crossover-hz 80 --temperature-c $t | grep -E 'OVERALL|Speed|Front wall  |nulls at'; done
```

```text
OVERALL STATUS: PASS
  Speed of sound      331.3 m/s at 0 C
  Front wall          1.4 m, zone: pulled out
                      nulls at 59.2, 177.5, 295.8 Hz (the first one is at 61.3 Hz at 20 C)
OVERALL STATUS: WARN
  Speed of sound      343.2 m/s at 20 C
  Front wall          1.4 m, zone: crossover overlap
                      nulls at 61.3, 183.9, 306.4 Hz
```

What passes in January warns in June. The distance that counts as pulled out grows with the temperature:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio import sbir_reflection_advisor as advisor

for air in (-10, 0, 20, 35):
    report = advisor.audit_reflections(front_wall_m=0.76, sub_crossover_hz=80, temperature_c=air)
    wall = report.boundaries[0]
    print(f'{air:4} C: {report.speed_of_sound_mps:.1f} m/s, null of 0.76 m at {wall.first_null_hz:.1f} Hz, '
          f'pulled out from {wall.pullout_distance_m:.2f} m')
EOF
```

```text
 -10 C: 325.2 m/s, null of 0.76 m at 107.0 Hz, pulled out from 1.36 m
   0 C: 331.3 m/s, null of 0.76 m at 109.0 Hz, pulled out from 1.39 m
  20 C: 343.2 m/s, null of 0.76 m at 112.9 Hz, pulled out from 1.44 m
  35 C: 351.9 m/s, null of 0.76 m at 115.8 Hz, pulled out from 1.47 m
```

- **Plan a pulled-out speaker for the hottest day**, with a few centimeters to spare.
- **Do not move speakers twice a year.** The shift is about 0.2 % per degree.
- **Do not chase the null with a narrow filter.** It fits only the temperature at which you measured.
- Cold does more to a speaker than this: see [zone sync and garage climate](zone-sync-and-garage-climate-guide.md#cold-mornings-and-condensation).

## Use case: the workbench comb filter

A steel bench top is a mirror for sound. Your ears get the direct sound, and a moment later a copy from the bench. The two cancel at a whole row
of frequencies, evenly spaced like the teeth of a comb:

```text
path difference = reflected path - direct path
delay           = path difference / c
notches         = (2 k + 1) * c / (2 * path difference)
```

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset bare-steel-workbench-comb-fail | sed -n '/^OVERALL/p; /^Workbench/,/^Equalizer/p'
```

```text
OVERALL STATUS: FAIL
Workbench or desk:
  Surface             bare_steel, -0.5 dB in the reflection
  Path                direct 0.854 m, reflected 0.965 m, 0.1108 m longer
  Reflection point    0.18 m in front of the speaker
  Reflection delay    0.32 ms (very early)
  Reflection level    -1.6 dB against the direct sound
  Comb notches        1548.9, 4646.7, 7744.4, 10842.2, 13940.0 Hz
                      one every 3097.8 Hz, each down to -15.7 dB

Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.25 m has its first null at 343 Hz. At 0.30 m or less
    that is at the top of the mid-bass or higher.
  [PASS] NULL_BELOW_BAND: The side wall at 1.6 m has its first null at 54 Hz, below the critical
    band from 80 Hz. The next, narrower one is at 161 Hz. At a seat that is not straight away from
    the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
  [FAIL] STRONG_BENCH_REFLECTION: The bench reflection (bare_steel) arrives 0.32 ms late at -1.6 dB,
    with comb notches from 1549 Hz, every 3098 Hz. This smears voices and the stereo image.

Recommendations:
  - Raise the speaker on an isolation stand and tilt it toward the ears. Pull it to the front edge
    of the bench: the reflection falls off if the bench ends less than 0.18 m in front of the
    speaker. Or cover the reflection point. Enough at this geometry: angled absorber. An equalizer
    cannot remove a comb filter.

Equalizer (cut-only, never boost a null):
```

The bounce is only 1.6 dB weaker than the direct sound. The first notch at 1549 Hz is in the middle of the voice, and at 4647 Hz the next one
takes a bite out of the consonants. You do not hear an echo, because the ear melts such a short delay into one sound. You hear a **hollow, smeared
voice that changes when you move your head**, because every movement shifts the notches.

### How long is the delay really?

A comb filter from a bounce is often said to need 1 to 3 ms. **Monitors that stand low on a bench are faster:** 0.32 ms here. You reach 1 ms and more
when speaker and ears are high above the surface, for example with a speaker on a shelf over the bench while you stand, and about 3 ms with a floor
bounce like [the one above](#side-wall-floor-and-ceiling-are-not-that-simple). All four on a hard surface:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio import sbir_reflection_advisor as advisor

for name, speaker, ear, across, surface in (
        ('low on the bench', 0.12, 0.42, 0.80, 'bare_steel'), ('on a riser', 0.35, 0.42, 0.80, 'bare_steel'),
        ('on a shelf, standing', 0.45, 0.75, 0.80, 'bare_steel'), ('floor bounce', 1.50, 1.20, 3.00, 'concrete')):
    bench = advisor.audit_reflections(speaker_height_m=speaker, ear_height_m=ear, horizontal_distance_m=across,
                                      surface=surface).bench
    print(f'{name:<21} {bench.delay_ms:.2f} ms, first notch {bench.first_notch_hz:4.0f} Hz, '
          f'one every {bench.notch_spacing_hz:4.0f} Hz, {bench.reflected_to_direct_db:.1f} dB')
EOF
```

```text
low on the bench      0.32 ms, first notch 1549 Hz, one every 3098 Hz, -1.6 dB
on a riser            0.90 ms, first notch  558 Hz, one every 1117 Hz, -3.3 dB
on a shelf, standing  1.71 ms, first notch  292 Hz, one every  584 Hz, -5.0 dB
floor bounce          2.98 ms, first notch  168 Hz, one every  336 Hz, -3.0 dB
```

A longer delay is not better. It moves the first notch **down** into the body of the voice and puts the notches closer together. The advisor judges
every bounce within 10 ms by its level: from -6 dB it fails, from -10 dB it warns.

### Plywood is no softer than steel

Not for sound, at least. It is soft for a chisel, but to a voice it is another mirror:

```sh
for p in bare-steel-workbench-comb-fail plywood-workbench-comb-fail padded-felt-workbench-warn; do python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset $p | grep -E 'OVERALL|Surface|Reflection level|every .* each'; done
```

```text
OVERALL STATUS: FAIL
  Surface             bare_steel, -0.5 dB in the reflection
  Reflection level    -1.6 dB against the direct sound
                      one every 3097.8 Hz, each down to -15.7 dB
OVERALL STATUS: FAIL
  Surface             plywood, -1.5 dB in the reflection
  Reflection level    -2.6 dB against the direct sound
                      one every 3097.8 Hz, each down to -11.9 dB
OVERALL STATUS: WARN
  Surface             padded_felt, -8 dB in the reflection
  Reflection level    -9.1 dB against the direct sound
                      one every 3097.8 Hz, each down to -3.8 dB
```

Same geometry, same notch frequencies; only the depth changes. Thick felt turns a failure into a warning. A thin rubber mat is not enough at this
geometry:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset bare-steel-workbench-comb-fail --surface rubber_mat | grep -E 'OVERALL|Surface|Reflection level|every .* each'
```

```text
OVERALL STATUS: FAIL
  Surface             rubber_mat, -4.5 dB in the reflection
  Reflection level    -5.6 dB against the direct sound
                      one every 3097.8 Hz, each down to -6.5 dB
```

### Risers and the front edge

The usual advice is an angled riser and a place at the front edge of the bench. It is good advice, but not for the reason most people give.
**A riser alone does not remove the bounce.** This is the steel bench with the speaker raised from 0.12 to 0.35 m:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset bare-steel-workbench-comb-fail --speaker-height-m 0.35 | sed -n '/^OVERALL/p; /^Workbench/,/^Checks/p'
```

```text
OVERALL STATUS: FAIL
Workbench or desk:
  Surface             bare_steel, -0.5 dB in the reflection
  Path                direct 0.803 m, reflected 1.110 m, 0.3073 m longer
  Reflection point    0.36 m in front of the speaker
  Reflection delay    0.90 ms (very early)
  Reflection level    -3.3 dB against the direct sound
  Comb notches        558.4, 1675.3, 2792.1, 3909.0, 5025.9 Hz
                      one every 1116.9 Hz, each down to -10.0 dB

Checks:
```

It still fails at -3.3 dB, and the first notch has moved down to 558 Hz. What helps is the **reflection point**: it moved from 0.18 to 0.36 m
in front of the speaker. Now combine the two:

1. **Raise the speaker**, so that the reflection point moves away from it.
2. **Pull it to the front edge**, so that the bench ends *before* that point. With less than 0.36 m of bench in front of the speaker, there is nothing
   left at the point to reflect.
3. **Tilt it to your ears.** Then less treble goes down to the bench, and more of it to you.
4. **Cover what is left** with an angled absorber or thick felt if the bench has to stay deeper than that.

The preset for this has all four, on a bench that still reaches the reflection point:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset angled-stands-front-edge-pass | sed '/^Equalizer/,$d'
```

```text
Speaker boundary and bench reflection plan

Preset: angled-stands-front-edge-pass
  monitors on tilted stands at the front edge of the bench, with an angled absorber
  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: PASS

  Speed of sound      343.2 m/s at 20 C
  Subwoofer           crossover at 80 Hz
  Critical band       80 to 300 Hz

Boundaries:
  Front wall          0.25 m, zone: flush
                      nulls at 343.2, 1029.6, 1716.1 Hz
                      first peak at 686.4 Hz
  Side wall           1.7 m, zone: pulled out
                      nulls at 50.5, 151.4, 252.4 Hz
                      first peak at 100.9 Hz

Workbench or desk:
  Surface             angled_absorber, -12 dB in the reflection
  Path                direct 0.906 m, reflected 1.204 m, 0.2986 m longer
  Reflection point    0.39 m in front of the speaker
  Reflection delay    0.87 ms (very early)
  Reflection level    -14.5 dB against the direct sound
  Comb notches        574.7, 1724.0, 2873.3, 4022.7, 5172.0 Hz
                      one every 1149.3 Hz, each down to -1.8 dB

Checks:
  [PASS] FLUSH_PLACEMENT: The front wall at 0.25 m has its first null at 343 Hz. At 0.30 m or less
    that is at the top of the mid-bass or higher.
  [PASS] NULL_BELOW_BAND: The side wall at 1.7 m has its first null at 50 Hz, below the critical
    band from 80 Hz. The next, narrower one is at 151 Hz. At a seat that is not straight away from
    the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
  [PASS] BENCH_REFLECTION_WEAK: The bench reflection (angled_absorber) arrives 0.87 ms late at -14.5
    dB, too weak for a clear comb filter.

Recommendations:
  - none
```

**Know what makes it pass: the absorber.** The planner has no input for the depth of the bench or the tilt of the speaker. The same riser on bare
steel fails, and on felt the higher speaker is just enough:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset angled-stands-front-edge-pass --surface bare_steel | grep -E 'OVERALL|Surface|Reflection level'
```

```text
OVERALL STATUS: FAIL
  Surface             bare_steel, -0.5 dB in the reflection
  Reflection level    -3.0 dB against the direct sound
```

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset padded-felt-workbench-warn --speaker-height-m 0.35 | grep -E 'OVERALL|Surface|Reflection level'
```

```text
OVERALL STATUS: PASS
  Surface             padded_felt, -8 dB in the reflection
  Reflection level    -10.8 dB against the direct sound
```

If your bench really ends before the reflection point, **leave the bench options out**. The report then says that the bench is not judged. To check, slide a
small mirror over the bench top while someone sits in your seat: if they see the tweeter in it nowhere, the bench does not reach the point.

### The front edge has a price

A bench usually stands against a wall, and pulling the speaker forward takes it out of the flush zone. At 0.50 m from the wall:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset angled-stands-front-edge-pass --front-wall-m 0.50 | sed -n '/^OVERALL/p; /^Checks:/,/^Equalizer/p'
```

```text
OVERALL STATUS: WARN
Checks:
  [WARN] NULL_IN_MID_BASS: The front wall at 0.5 m has its first null at 172 Hz, in the critical
    band from 80 to 300 Hz.
  [PASS] NULL_BELOW_BAND: The side wall at 1.7 m has its first null at 50 Hz, below the critical
    band from 80 Hz. The next, narrower one is at 151 Hz. At a seat that is not straight away from
    the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.
  [PASS] BENCH_REFLECTION_WEAK: The bench reflection (angled_absorber) arrives 0.87 ms late at -14.5
    dB, too weak for a clear comb filter.

Recommendations:
  - Move the speaker to 0.30 m or less from the front wall, or to 1.44 m or more. Or absorb the
    reflection with 0.50 m of porous material, or 0.25 m with an air gap of 0.25 m. Never boost the
    null.

Equalizer (cut-only, never boost a null):
```

You have traded a comb in the voice for a null at 172 Hz. On a shallow bench you get both right. On a deep one, choose:

- **Speaker near the wall, absorber on the reflection point.** Best if you need the bench less than the bass.
- **Speaker at the front edge**, and live with the null or absorb some of it. Best for voices, radio and podcasts.
- **Speakers off the bench**, on the wall above it and aimed at you. That often solves both: enter it as a new position.

## What an absorber can and cannot do

A porous absorber turns the movement of the air into heat. At a hard wall the air does not move; it moves most **a quarter wavelength in front of it**.
At the null, a quarter wavelength is the distance `d` of the speaker itself. So an absorber that works in full at the null fills **the whole space
between speaker and wall**:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio import sbir_reflection_advisor as advisor

for distance in (0.45, 0.61, 0.76, 0.91):
    null = advisor.quarter_wave_nulls_hz(distance)[0]
    need = advisor.absorber_for_null(null)
    print(f'{distance:.2f} m: null {null:5.1f} Hz, {need.quarter_wave_thickness_m:.2f} m flat on the wall, or '
          f'{need.spaced_panel_m:.2f} m with a gap of {need.spaced_air_gap_m:.2f} m, practical: {need.practical}')
EOF
```

```text
0.45 m: null 190.7 Hz, 0.45 m flat on the wall, or 0.23 m with a gap of 0.23 m, practical: True
0.61 m: null 140.7 Hz, 0.61 m flat on the wall, or 0.30 m with a gap of 0.30 m, practical: True
0.76 m: null 112.9 Hz, 0.76 m flat on the wall, or 0.38 m with a gap of 0.38 m, practical: False
0.91 m: null  94.3 Hz, 0.91 m flat on the wall, or 0.46 m with a gap of 0.46 m, practical: False
```

The other way round: at which frequency is a common thickness a quarter wavelength deep, flat on the wall and with an air gap of the same depth?

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio import sbir_reflection_advisor as advisor

for depth in (0.025, 0.05, 0.10, 0.20):
    flat, spaced = (advisor.quarter_wave_nulls_hz(reach)[0] for reach in (depth, 2 * depth))
    print(f'{1000 * depth:3.0f} mm: {flat:4.0f} Hz flat, {spaced:4.0f} Hz with a gap of {1000 * depth:.0f} mm')
EOF
```

```text
 25 mm: 3432 Hz flat, 1716 Hz with a gap of 25 mm
 50 mm: 1716 Hz flat,  858 Hz with a gap of 50 mm
100 mm:  858 Hz flat,  429 Hz with a gap of 100 mm
200 mm:  429 Hz flat,  215 Hz with a gap of 200 mm
```

| You have | Against an SBIR null | Good for |
|---|---|---|
| 25 to 50 mm foam, egg-crate or pyramid | **Nothing.** Its quarter wave is at 1700 Hz and more, over ten times higher | Slap echo, treble reflections |
| 100 mm of wool with a gap of 100 mm | Takes the edge off above some 200 Hz. No cure at 100 to 140 Hz | First reflections, voices |
| 0.2 to 0.3 m of wool with the same gap | Real help from about 140 to 210 Hz, if you can spare 0.4 to 0.6 m | A speaker that cannot move |
| Anything against a null below 120 Hz | Not practical, says the advisor. It needs more than 0.7 m | Move the speaker instead |

- **These depths are for full effect.** A thinner panel still absorbs a little below its quarter wave, only less and less. The first three rows of the table
  are rules of thumb from the quarter wave and not a calculation of the absorption. For that, use the [treatment planner](../treatment-planner.md).
- **An air gap is free depth.** Half the material with as much air behind it reaches as far as the full thickness.
- **"Practical" only means 120 Hz or higher.** For 0.61 m the advisor calls 0.61 m of material practical. It does not ask whether your cabinet still fits.
- **Foam glued to the wall behind a speaker mostly makes the room duller.** The hole in the bass stays, and now the treble is missing too.

How to build panels that do something: [DIY acoustic panels](diy-acoustic-panels.md#thickness-and-air-gap).

## Why you never boost a null

The measurement shows a dip of 10 dB at 113 Hz, and the equalizer has a slider at 113 Hz. It is tempting, and it is wrong:

- **The reflection gets the same boost.** Direct sound and bounce rise together and cancel by the same share. Where the cancellation is complete, nothing times
  four is still nothing.
- **What does come up is wrong everywhere else.** Real nulls are rarely complete, so a rest does rise at that one seat. The room, the next seat and the
  neighbor get the full boost without the null.
- **It eats the headroom.** The amplifier has to deliver the boost on every kick drum:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
for boost in (3, 6, 10, 12):
    print(f'+{boost:2} dB: {10 ** (boost / 10):4.1f} x the power, {10 ** (boost / 20):.1f} x the cone travel, '
          f'20 W become {20 * 10 ** (boost / 10):3.0f} W')
EOF
```

```text
+ 3 dB:  2.0 x the power, 1.4 x the cone travel, 20 W become  40 W
+ 6 dB:  4.0 x the power, 2.0 x the cone travel, 20 W become  80 W
+10 dB: 10.0 x the power, 3.2 x the cone travel, 20 W become 200 W
+12 dB: 15.8 x the power, 4.0 x the cone travel, 20 W become 317 W
```

- **It works against the limiter.** With a ceiling of -1 dBFS, music that is already close to full scale has no room for 6 dB more. The limiter clamps the
  peaks, you hear distortion, and the hole is still there. See [gain staging and the limiter](gain-staging-and-limiter-guide.md).
- **The cone moves further**, and a small woofer has no travel to spare. See
  [driver excursion](driver-excursion-and-port-chuffing-guide.md#how-excursion-works).

### The cut-only rule

**Garage Audio's equalizer only cuts.** This is not a matter of taste: the worker refuses a gain above 0 dB instead of clamping it. The
[safety invariants](safety-invariants.md#limiter-headroom-and-cuts) say where that is enforced, and name the one exception outside the supported stack.
The advisor holds itself to the same rule and checks each of its own proposals. Ask it to accept a boost at the null of 0.76 m:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio import sbir_reflection_advisor as advisor

for gain in (6.0, -3.0):
    try:
        advisor.assert_cut_only([{'type': 'Peaking', 'freq_hz': 112.9, 'q': 2.0, 'gain_db': gain}])
        print(f'{gain:+} dB: accepted')
    except advisor.SbirReflectionAdvisorError as error:
        print(f'{gain:+} dB: refused, {error.message}')
EOF
```

```text
+6.0 dB: refused, suggestions[0]: gain_db must be a finite number from -12 to 0
-3.0 dB: accepted
```

It accepts the -3 dB because it is a safe filter, not because it is a good idea: a cut on a null makes the hole deeper. The function looks at the
filter and does not know your walls.

### What the planner does offer

- **A low shelf** for surfaces at 0.30 m or less, because a close wall lifts the bass.
- **A peaking cut** at the first half-wave peak of the other surfaces. It is left out where it would hit a null of another surface. In the
  [quick start](#quick-start) that happens to the side wall: 107 Hz is next to the 101 Hz null of the front wall.

They are 3 dB for one surface, 4.5 dB for two and 6 dB for more: fixed steps and no measurement. **Use one only where a measurement at the seat shows too much
level.** In JSON you get them as CamillaDSP filters, together with the limiter:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset mid-bass-wall-null-warn --json | python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin)["report"]["eq"]["camilladsp_filters"], indent=2))'
```

```text
{
  "sbir_cut_1": {
    "type": "Biquad",
    "parameters": {
      "type": "Peaking",
      "freq": 201.9,
      "q": 2.0,
      "gain": -3.0
    }
  },
  "sbir_limiter": {
    "type": "Limiter",
    "parameters": {
      "clip_limit": -1.0,
      "soft_clip": false
    }
  }
}
```

**Nothing applies them.** What to do about a dip that you cannot move away is in [what to do instead of a boost](rew-and-autoeq-interop.md#what-to-do-instead-of-a-boost).

## Plan your own garage

**With a tape measure**, one speaker at a time, because left and right rarely have the same side wall:

1. **Woofer to the wall behind it**, from the front of the cabinet: `--front-wall-m`.
2. **Woofer to the nearer side wall, floor and ceiling:** `--side-wall-m`, `--floor-m`, `--ceiling-m`.
3. **The air temperature** and, if you have a subwoofer, **the crossover:** `--temperature-c`, `--sub-crossover-hz`.
4. **At a bench:** speaker and ears *above the bench top*, and the distance between them along the bench: `--speaker-height-m`, `--ear-height-m`,
   `--horizontal-distance-m`. Add `--surface`: `bare_steel`, `concrete`, `laminate`, `hardwood`, `plywood`, `rubber_mat`, `padded_felt` or
   `angled_absorber`.

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --front-wall-m 0.6 --side-wall-m 1.4 --temperature-c 5 | sed '/^Equalizer/,$d'
```

```text
Speaker boundary and bench reflection plan

Preset: none, only the values given by options

OVERALL STATUS: WARN

  Speed of sound      334.3 m/s at 5 C
  Subwoofer           none given
  Critical band       60 to 300 Hz

Boundaries:
  Front wall          0.6 m, zone: mid bass
                      nulls at 139.3, 417.9, 696.5 Hz (the first one is at 143.0 Hz at 20 C)
                      first peak at 278.6 Hz
  Side wall           1.4 m, zone: pulled out
                      nulls at 59.7, 179.1, 298.5 Hz (the first one is at 61.3 Hz at 20 C)
                      first peak at 119.4 Hz

Workbench or desk:
  none given

Checks:
  [WARN] NULL_IN_MID_BASS: The front wall at 0.6 m has its first null at 139 Hz (143 Hz at 20 C), in
    the critical band from 60 to 300 Hz.
  [PASS] NULL_BELOW_BAND: The side wall at 1.4 m has its first null at 60 Hz (61 Hz at 20 C), below
    the critical band from 60 Hz. The next, narrower one is at 179 Hz. At a seat that is not
    straight away from the side wall the real null is higher, so measure it.
  [PASS] BOUNDARIES_STAGGERED: No two boundaries are within 15 % of the same distance.

Recommendations:
  - Move the speaker to 0.30 m or less from the front wall, or to 1.40 m or more. Or absorb the
    reflection with 0.60 m of porous material, or 0.30 m with an air gap of 0.30 m. Never boost the
    null.
```

One foot is 0.305 m. All values are in meters, and the planner does not take feet.

### How the planner puts its inputs together

| You give | What is judged |
|---|---|
| Nothing | The preset `flush-wall-with-sub-pass` |
| `--preset` alone | That preset |
| `--preset` and values | The preset, with each value you give replaced |
| Only values | **Only these values.** The default preset is not used at all |
| `--all` | Every preset; the worst status decides |

Four things that surprise people:

**One option switches the default preset off.** So this does not show the default garage at 5 °C. It fails for want of a wall:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --temperature-c 5; echo "exit status: $?"
```

```text
error: --front-wall-m: is required, or another boundary or a bench
exit status: 2
```

Name the preset if you want to change one value of it: `--preset flush-wall-with-sub-pass --temperature-c 5`.

**`--all` and `--list-presets` refuse value options**, instead of ignoring them silently:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --all --front-wall-m 0.5; echo "exit status: $?"
```

```text
error: --front-wall-m: cannot be combined with --all
exit status: 2
```

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --list-presets --front-wall-m 0.5; echo "exit status: $?"
```

```text
error: --front-wall-m: cannot be combined with --list-presets
exit status: 2
```

**You can replace a value of a preset, but not take it away.** To drop a side wall or a bench, give your own values without a preset.

**`--path-diff-m` replaces the whole bench geometry of a preset.** Then no distance is known, so without `--direct-distance-m` the bounce loses no level on its
longer way. The verdict is stricter:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset bare-steel-workbench-comb-fail --path-diff-m 0.1108 | grep -E 'OVERALL|Path|delay|Reflection level|direct_distance'
```

```text
OVERALL STATUS: FAIL
  Path                reflected 0.1108 m longer than direct
  Reflection delay    0.32 ms (very early)
  Reflection level    -0.5 dB against the direct sound
  - direct_distance: not given, so no loss over the longer path is counted.
```

### All presets at once

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --all | tail -n 11
```

```text
All presets:
  [PASS] flush-wall-with-sub-pass
  [WARN] mid-bass-wall-null-warn
  [FAIL] coincident-corner-null-fail
  [FAIL] bare-steel-workbench-comb-fail
  [PASS] angled-stands-front-edge-pass
  [WARN] cold-garage-front-wall-warn
  [FAIL] plywood-workbench-comb-fail
  [WARN] padded-felt-workbench-warn

WORST STATUS: FAIL
```

`--all` itself exits with 1 here, because three presets are meant to fail.

### JSON for scripts

`--json` prints the plan with the whole report of the advisor in it:

```sh
python3 examples/sbir-reflections/plan_speaker_boundaries.py --preset mid-bass-wall-null-warn --front-wall-m 0.25 --json | python3 -c 'import json, sys; plan = json.load(sys.stdin); print(json.dumps({**{key: plan[key] for key in ("status", "exit_code", "preset", "overrides", "inputs", "applied")}, "report.preset": plan["report"]["preset"]}, indent=2))'
```

```text
{
  "status": "PASS",
  "exit_code": 0,
  "preset": "mid-bass-wall-null-warn",
  "overrides": {
    "front_wall_m": 0.25
  },
  "inputs": {
    "front_wall_m": 0.25,
    "side_wall_m": 1.6,
    "temperature_c": 20.0,
    "sub_crossover_hz": 80.0
  },
  "applied": false,
  "report.preset": null
}
```

- **`report.preset` is always `null`.** The planner merges the preset and your values itself and gives the advisor only the result. The name is in the
  `preset` of the plan.
- **`inputs`** are the values that were judged, after the merge.
- **A script that has to stop on warnings must look at `status`**, because `WARN` exits with 0.
- **Errors are not JSON.** They are one line on stderr with the exit status 2, also with `--json`.

## Troubleshooting and FAQ

| What you hear or see | Probable cause | Try this |
|---|---|---|
| No punch, although the bass goes deep | Null of the front wall at 90 to 140 Hz | [Go to 0.30 m or less](#fix-it) |
| Bass is fine next to the speaker and gone at the seat | A null at the seat: boundary or room mode | Move the speaker by 0.1 to 0.2 m and measure again |
| The dip did not move with the speaker | A room mode | [Room acoustics](../room-acoustics.md#room-modes) |
| Hollow voice that changes with your head | Comb filter of the bench | [Risers, front edge, absorber](#risers-and-the-front-edge) |
| Boomy after you moved to the wall | The wall lifts the bass | Measure, then use the low shelf as a cut |
| Left has punch, right does not | Different side walls | Plan both speakers on their own |
| Thin right at the crossover | Null in the overlap, or subwoofer phase | [Thin bass near the crossover](sound-troubleshooting.md#thin-bass-near-the-crossover) |
| It sounded better in summer | Partly the null, partly stiff surrounds | [The cold garage](#the-cold-garage) |

**The planner says `PASS`, but I measure a dip. Who is right?** The microphone. Look first at side wall, floor and ceiling: their real null is higher than the simple
formula says. After that come room modes and everything in [what this does not check](#what-this-does-not-check).

**Is `WARN` bad?** It means a null in a range that matters, or a bench bounce that is still audible. Often one is left whatever you do. `FAIL` means stacked nulls or a strong bench bounce:
repair that first.

**0.30 m passes, but its null is at 286 Hz. Is that not inside the critical band?** It is. Up to 0.30 m the advisor passes by rule, because there the speaker begins
to beam. A small cabinet beams later than a large one, so closer than 0.30 m is better.

**Can I fill the null with a second speaker?** A subwoofer in another place can take over the range. A second full-range speaker next to the first has the same null.

**Does an open garage door count as a wall?** Open, it reflects hardly anything. Closed, it is a thin panel that gives way in the bass, so its null is less deep and a
little elsewhere. Do not enter an open door as a wall.

**Will room correction repair it?** No. It can cut the peaks around the hole, so that the hole stands out less. It cannot fill it.

### Check it with a microphone

1. Measure at the seat, one speaker at a time and at a moderate level. The [measurement walkthrough](measurement-walkthrough.md) shows how.
2. Look for the dip near the calculated frequency.
3. Turn the amplifiers off, move the speaker by 0.1 to 0.2 m, and measure again. **A boundary null moves with the speaker. A room mode stays.**
4. For the bench, lay a thick blanket over it and compare. What changes comes from the bench.
5. Only then think about cuts: [measure, improve, verify](measure-improve-verify.md).

## What this does not check

`sbir_reflection_advisor.py` is a calculator with clear rules. It knows the distances you type in and nothing else:

- **It estimates and does not measure.** A wrong distance gives a wrong null with one neat decimal.
- **The listener is taken to be straight away from every surface.** For side wall, floor and ceiling the real null is higher, often by a factor of two or more. A
  `pulled out` there is not proven.
- **Only the first null of each surface is judged.** The 3rd and 5th multiple are printed and never change the verdict. A pulled-out speaker still has its next
  null in the mid-bass: 178.8 Hz at 1.44 m.
- **It does not say how deep a null is.** It gives the frequency. Depth depends on the wall, the angle and the speaker. Only for a bench does it calculate a level.
- **Every surface is large, flat and rigid.** Drywall, a metal door, shelves and a bench that ends somewhere all behave differently.
- **The surface losses are typical midrange values, not measurements.** Your felt is not its felt, and any mat does less at 500 Hz than at 5 kHz.
- **No room modes, no baffle step, no directivity.** A tilted, a wide or a cardioid speaker gets the same answer as any other.
- **It does not know the depth of your bench or the tilt of your speaker**, and there is no input for a panel on the wall.
- **Bounces later than 10 ms pass unjudged**, and each bounce counts once. Flutter echo and reverberation are a matter for [room decay](../room-decay.md).
- **One speaker at a time.** No stereo image, no second speaker, and the subwoofer has nulls of its own that nobody judges here.
- **The suggested cuts are fixed steps.** They do not know whether your room has the excess.
- **What you leave out is `Not judged`.** With only one wall given, a `PASS` speaks for this wall alone.
- **It is read-only.** It moves no speaker, sets no filter and cannot see whether your stand is secured.

## Run the tests

```sh
python3 -m unittest examples/sbir-reflections/test_speaker_boundaries.py
```

## See also

- [SBIR and reflection advisor](../sbir-reflection-advisor.md): all formulas, fields and limits, and the use from Python
- [Speaker placement and imaging](speaker-placement-and-imaging-guide.md#boundary-nulls-sbir): the whole room with coordinates, stereo triangle and toe-in
- [Placement advisor](../placement-advisor.md): searches for a position instead of judging one
- [Room acoustics](../room-acoustics.md): room modes, and what a measured dip probably is
- [Room treatment and diffusers](room-treatment-and-diffuser-guide.md) and [DIY acoustic panels](diy-acoustic-panels.md): what to build, and where
- [Headphone and workbench monitoring](headphone-and-workbench-monitoring.md#reduce-the-desk-bounce): the bench bounce in a nearfield setup
- [Speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md): anchors, tethers and isolation
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): where the headroom goes
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
