# Speaker Placement, Stereo Imaging & Phase Alignment Guide

Where to put two speakers, a subwoofer and the seat in a real one-car or two-car garage: the listening triangle, the distances to the walls,
the tweeter height, uneven side walls, and the delay between subwoofer and mains. A small script checks all of it from tape-measure
distances, and every output on this page comes from it.

> **Status:** every figure on this page is **calculated**, for empty rectangular rooms with assumed surfaces. Nothing was built, played or
> measured in a real garage. The script and the advisors are advice only: they play nothing and change no setting.

> **The one rule: never boost a null.** It is a cancellation. A boost raises the direct sound and the reflection alike, so the null stays and
> only heat and excursion rise. Move the speaker, the subwoofer or the seat, or treat the surface.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Set spacing, distance and toe-in | [The listening triangle](#the-listening-triangle) |
| Choose the distances to the walls | [Boundary nulls (SBIR)](#boundary-nulls-sbir) |
| Set the height | [Tweeters at ear height](#tweeters-at-ear-height) |
| Deal with a garage door on one side | [Uneven side walls and a centred seat](#uneven-side-walls-and-a-centred-seat) |
| Set the sub delay and polarity | [Subwoofer and mains](#subwoofer-and-mains) |
| See worked examples | [The four presets](#the-four-presets) |
| See a FAIL and a refusal | [When it says no](#when-it-says-no) |

Files: [`plan_garage_layout.py`](../../examples/placement-imaging/plan_garage_layout.py), standard library only, and
[its tests](../../examples/placement-imaging/test_garage_layout.py). The script uses no network and writes no file.

## The short version

1. **Mark what cannot move**: the path of the garage door, exits, the electrical panel, the car.
2. **Centre the setup between the side walls**, with both speakers equally far from their own wall.
3. **Make a triangle with equal sides**: the ears are 0.87 times the speaker spacing away from the line between the speakers.
4. **Keep the distances to front wall, side wall, floor and ceiling different** from each other, by 30 % or more if you can.
5. **Bring the tweeters to ear height** and aim both speakers at the seat.
6. **Put the subwoofer less than 0.71 m from the front wall and a side wall.**
7. **Delay whichever arrives first**, mains or sub, by the path difference divided by 343 m/s. Never use a negative delay.
8. **Measure**, move again, and fit the EQ last, with cuts only.

## Coordinates

The script and the advisors use the same convention, in metres, seen **from the seat, facing the speakers**:

| Axis | Runs along | Counts from |
|---|---|---|
| `x_m` | The width | The left wall |
| `y_m` | The length | The front wall, which is the wall **behind the speakers** |
| `z_m` | The height | The floor |

```text
              front wall, y = 0
   x = 0  +-------------------------+  x = width
          | sub                     |
          |      L           R      |
  left    |       \         /       |  right
  wall    |        \       /        |  wall
          |         \     /         |
          |          seat           |
          |                         |
          +-------------------------+
              rear wall, y = length
```

- A speaker is its **acoustic centre on the front baffle**. The distance to the front wall therefore includes the depth of the cabinet.
- The seat is the position of the **ears**.
- The garage door may be in any wall. If it is behind the speakers, it is the front wall.

Across the room, `left clearance + spacing + right clearance = room width`. Give the script two of the three, or it derives them:

| You give | You get |
|---|---|
| Only clearances | The spacing follows from the width |
| Only `--speaker-spacing-m` | The speakers are centred in the width |
| The spacing and one clearance | The other clearance follows |
| The spacing and both clearances | Checked. If they do not add up to the width within 1 cm, the script refuses |

## Quick start

Run every command from the root of the checkout. `... (trimmed)` marks lines left out.

```sh
python3 examples/placement-imaging/plan_garage_layout.py --list-presets; echo "exit status: $?"
```

```text
two-car-sweet-spot: 6.1 x 6.1 x 2.7 m. Two-car garage, one seat in an equilateral triangle, subwoofer in the front left corner.
workbench-nearfield: 6.1 x 3.6 x 2.4 m. One-car garage, small speakers on the workbench at the front wall, ears on a stool close to them.
wide-party-coverage: 7.3 x 6.4 x 2.7 m. Large two-car garage, speakers far apart at standing height, toed in little to cover the floor.
asymmetric-corner-warn: 6.1 x 6.1 x 2.7 m. Left speaker in a corner, right one kept clear of a steel garage door in the right wall, subwoofer next to the seat. Shown because it warns.
exit status: 0
```

Take the nearest preset and replace its values by yours. Here is a one-car garage of 6.1 x 3.6 m, with a search for better positions:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --length-m 6.1 --width-m 3.6 --height-m 2.4 --side-wall-clearance-m 0.6 --listening-distance-m 2.08 --optimize; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: PASS
... (trimmed)
Stereo:
  Score                    81 of 100, good
  Angle at the seat        60.0 degrees
  Speakers to ears         2.40 m left, 2.40 m right
  Toe-in towards the seat  30.0 degrees left, 30.0 degrees right
  Symmetry                 symmetric, ITD 0.00 ms, ILD 0.0 dB

Boundary nulls, quarter wave c / (4 x distance), in Hz:
               front wall   side wall       floor     ceiling
  left              122.5       142.9        78.0        66.0
  right             122.5       142.9        78.0        66.0
... (trimmed)
Best symmetric placements for this room (advisor search, speakers and seat only):
  1. score 92: front wall 0.40 m, side walls 0.71 m, spacing 2.18 m, seat 1.89 m away
  2. score 91: front wall 0.55 m, side walls 0.71 m, spacing 2.18 m, seat 1.89 m away
  3. score 90: front wall 0.40 m, side walls 0.55 m, spacing 2.50 m, seat 2.17 m away
... (trimmed)
Advice:
  - Move the seat to about 2.32 m from the front wall (now 2.78 m), near the 38% rule, and the
    speakers with it to keep the stereo angle
... (trimmed)
exit status: 0
```

`--optimize` lists the three best **symmetric** placements that the advisor finds for the speakers and the seat. It does not place the
subwoofer, and it knows nothing about doors and benches. It is a list of ideas: try one by entering its distances.

## The listening triangle

The two speakers and your head form a triangle. Seen from the seat, 60 degrees between the speakers is the classic angle: all three sides are
equal.

```text
angle at the seat   = 2 * atan(spacing / (2 * listening distance))
listening distance  = 0.866 * spacing, for 60 degrees
toe-in to the seat  = atan(spacing / (2 * listening distance)), 30 degrees at 60
```

The **listening distance** here, and in `--listening-distance-m`, runs from the ears to the line between the speakers. The distance from an ear to
one speaker is longer.

| Spacing | Listening distance for 60 degrees | Each speaker to the ears | Suits |
|---|---|---|---|
| 1.2 m | 1.04 m | 1.20 m | Workbench, nearfield |
| 2.4 m | 2.08 m | 2.40 m | One-car garage |
| 3.0 m | 2.60 m | 3.00 m | Two-car garage, car outside |
| 3.5 m | 3.03 m | 3.50 m | Two-car garage, whole width |

### How far off is still good

Two advisors look at the angle, and the script passes only if both agree:

- `placement_advisor` warns below 45 and above 75 degrees.
- `imaging_advisor` warns below 55 and above 65 degrees. **This is the limit you will meet first.**

Too narrow, and the stage shrinks towards mono. Too wide, and the centre falls apart into two speakers. Below 1 m of spacing the script warns
about a small stage as well.

### Toe-in

Without `--toe-in-deg`, the script prints the angle that aims each speaker at the seat. With it, the script compares your angle and warns if it
is more than 10 degrees off.

- **Aimed at the seat** is the start for one listener: most treble, and less of it on the side walls.
- **A little less** makes the sweet spot wider, and usually softer in the treble. The 10 degrees leave room for that.
- Set **both speakers to the same angle**. A laser pointer or a string from the cabinet to the seat is more exact than the eye.

### One seat, or the whole workshop

An equilateral triangle is right for **one place**. Everybody else sits nearer to one speaker and hears the image there. For a party or for work
all over the floor, nothing fixes that. Then choose on purpose:

| | One seat | Whole workshop |
|---|---|---|
| Angle | 55 to 65 degrees | Wider is fine |
| Toe-in | At the seat | Less, to spread the treble over the floor |
| Height | Ears when seated, about 1.1 m | Ears when standing, about 1.6 m |
| Status | Aim for `PASS` | Expect `WARN` for angle and toe-in, and accept it |

`wide-party-coverage` shows the second case. Mono suits it better than wide stereo, because nobody then misses half of the music. For more speakers,
see the [coverage advisor](../coverage-advisor.md).

### Nearfield at a workbench

Close to the speakers, the direct sound is stronger compared with the room. That helps in a bare garage, but the bench itself becomes the nearest
reflector:

- Keep the triangle, only smaller. 1 m of spacing is the least the script accepts without a warning.
- **Raise the speakers to ear height** on stands or a shelf, and aim them at your head.
- Put an absorbing pad where the bench reflects. The script lists the spot if you give `--workbench-height-m`.
- Speakers on the bench **vibrate the tools on it**. Decouple them.

More, with the arithmetic of the desk bounce, in
[headphone and workbench monitoring](headphone-and-workbench-monitoring.md#nearfield-workbench).

## Boundary nulls (SBIR)

Bass leaves a speaker in all directions. The part that goes backwards bounces off the wall and comes back late. Where it is late by half a
wavelength, it cancels the direct sound. This is the *speaker boundary interference response*, SBIR. The way to the wall and back is twice the
distance, so the lowest null comes where the **distance is a quarter of the wavelength**:

```text
null frequency = c / (4 * distance)          c = 343 m/s
```

| Distance to the surface | Null | What it means |
|---|---|---|
| 0.10 m | 857.5 Hz | On or in the wall. Most speakers no longer send much backwards there |
| 0.20 m | 428.8 Hz | Close to the wall |
| 0.30 m | 285.8 Hz | |
| 0.40 m | 214.4 Hz | Shallow cabinet near the wall |
| 0.50 m | 171.5 Hz | |
| 0.60 m | 142.9 Hz | |
| 0.70 m | 122.5 Hz | About the limit for a subwoofer |
| 0.80 m | 107.2 Hz | Upper bass: kick drum, bass guitar |
| 1.00 m | 85.8 Hz | Next to a usual crossover |
| 1.20 m | 71.5 Hz | Half the height of a 2.4 m ceiling |
| 1.50 m | 57.2 Hz | |
| 2.00 m | 42.9 Hz | Needs a large garage |

The same formula holds for the **front wall, the side wall, the floor and the ceiling**. Every speaker has four such nulls, and the script prints
them for both. You cannot get rid of them, only put them where they hurt least.

### Two different numbers for one wall

The script prints a second figure for the side walls, in the line `early_reflections`. For the sweet spot preset the quarter wave gives 66 Hz, and
that line says 95 Hz. Both are right:

- **The quarter wave** is a rule for a wall straight behind the source. It needs only one distance, so it is good for comparing positions.
- **The comb filter null** uses the real detour from the speaker over the wall to the ears, `c / (2 * detour)`. At the seat the detour is shorter than
  twice the distance, so the null is higher.

When you measure at the seat, look for the dip near the second figure.

### Stacked nulls

One null is a dip. Two at the same frequency are a hole. The advisor calls two distances *stacked* if they differ by **15 % or less**, and its
score is best when all of them differ by at least 30 %.

- The classic mistake is a speaker **in the corner, equally far from front wall and side wall**.
- The second is a speaker at **half the height** of the room: floor and ceiling then coincide. Under a 2.4 m ceiling that is 1.2 m, just where ears are
  at a bench.

Changing one distance is enough. This is the sweet spot preset with the side walls at 0.75 m, close to the 0.7 m of its front wall:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --side-wall-clearance-m 0.75; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: WARN
... (trimmed)
Boundary nulls, quarter wave c / (4 x distance), in Hz:
               front wall   side wall       floor     ceiling
  left              122.5       114.3        78.0        53.6
  right             122.5       114.3        78.0        53.6
... (trimmed)
Checks:
... (trimmed)
  WARN  stereo_angle: 74 degrees (60 is ideal, 55 to 65 is good)
... (trimmed)
  WARN  boundary_nulls: Two surfaces are almost equally far from a speaker, so their nulls add up
... (trimmed)

Warnings:
  - Both speakers: front wall and side wall are almost equally far, so their nulls at 114 and 122 Hz
    reinforce into one deep dip
  - The stereo angle of 74 degrees is wide (55 to 65 is ideal)

Advice:
  - Stagger the front wall and side wall distances: move both speakers to about 0.60 m from the
    front wall (now 0.70 m)
  - For a stereo angle near 60 degrees, move the speakers together or the seat back
... (trimmed)
exit status: 0
```

The advice repairs one thing at a time. It names the nearest position that separates **that pair**, so change it, run the script again, and see what the
change did to the angle.

### Practical clearances

| What | Do | Why |
|---|---|---|
| Mains, near the wall | As close as cabinet, port and cables allow | The null rises to where the cabinet itself aims the sound forward. The wall lifts the bass; that is a peak, and a cut can tame it |
| Mains, well away | More than 1.07 m, with an 80 Hz crossover | The null falls below 80 Hz, where the subwoofer has taken over |
| Mains, in between | Accept it, but stagger | 0.5 to 1.0 m puts the null at 171.5 to 85.8 Hz, in the upper bass. In most garages you end up here |
| Front against side wall | Never equal. Factor 1.3 or more | Otherwise the nulls stack |
| Both speakers | The same distances left and right, within 0.15 m | Otherwise the two channels have different nulls |
| Subwoofer | Less than 0.71 m to front and side wall | Its nulls then lie above 120 Hz, outside its range |
| Seat | 0.5 m or more from every wall, not at 47 to 53 % of the length | Bass builds up at the wall, and the first length mode has its null in the middle. 38 % or 62 % is a good start |

Leave the space that the manual asks for behind a rear port or an amplifier. The advisor wants at least 0.1 m around a speaker, and the script refuses
less than 0.05 m.

**A subwoofer is the easy case.** It plays only up to about 120 Hz, so near the walls it has no wall null in its range. In the middle of a side wall it
does: in `asymmetric-corner-warn` the sub stands 3 m from the front wall, with a null at 29 Hz. The null of the ceiling stays in range for every
sub on the floor. The advisor does not warn about that one, because you cannot move the ceiling.

A null of the **room** is something else: it depends on the seat and not on one wall. See
[room acoustics](../room-acoustics.md) and, for two subs, the [multi-sub walkthrough](multi-sub-walkthrough.md).

## Tweeters at ear height

Treble leaves a speaker in a narrow beam. Above or below it, the highs drop, and around the crossover woofer and tweeter no longer add up as
designed. So bring the tweeters to the height of the ears.

| You are | Ears at about |
|---|---|
| On a sofa or chair | 1.1 m |
| On a stool at the bench | 1.25 m |
| Standing | 1.6 m |

These are the values in the presets. **Measure your own.** The script allows 10 degrees. That is not the same height everywhere:

```text
allowed height difference = tan(10 degrees) * distance = 0.18 * distance
```

At 3.5 m it is 0.6 m, and at a workbench at 1.2 m only 0.2 m. Speakers hung high in the sweet spot preset:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --speaker-height-m 2.0; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: WARN
... (trimmed)
Checks:
... (trimmed)
  WARN  boundary_nulls: Two surfaces are almost equally far from a speaker, so their nulls add up
... (trimmed)
  WARN  speaker_height: The speakers are 0.90 m above the ears, 14 degrees off their axis (at most
        10)
... (trimmed)

Warnings:
  - Both speakers: front wall and ceiling are almost equally far, so their nulls at 122 and 122 Hz
    reinforce into one deep dip
  - The speakers are 0.90 m above the ears, 14 degrees off their axis (at most 10)

Advice:
  - Stagger the front wall and ceiling distances: move both speakers to about 0.55 m from the front
    wall (now 0.70 m)
  - Bring the tweeters to ear height, or tilt the speakers towards the ears
... (trimmed)
exit status: 0
```

- **If they must hang high, tilt them down** to the seat. The script does not know a tilt and keeps the warning.
- A new height also moves the nulls of floor and ceiling, as here. Check both lines.
- Before you hang anything above people or a car, read [speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md).

## Uneven side walls and a centred seat

A phantom centre, the singer between the speakers, needs two channels that arrive alike. Two things break that in a garage.

### The seat is off centre

The nearer speaker arrives earlier and louder, and the image moves to it.

| | Formula | Negligible | Slight | Moderate | Severe |
|---|---|---|---|---|---|
| ITD, arrival time | `(left path - right path) / c` | Below 0.1 ms | From 0.1 ms | From 0.3 ms | From 0.7 ms |
| ILD, level | `20 * log10(right path / left path)` | Below 0.5 dB | From 0.5 dB | From 1.5 dB | From 3 dB |

The worse of the two counts. The advisor means the difference **between the two channels** at the middle of the head, not between your two ears. 0.1 ms
is only 3.4 cm of path. 30 cm to the right of the centre:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --seat-offset-m 0.3; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: WARN
... (trimmed)
Stereo:
  Score                    66 of 100, fair
  Angle at the seat        59.7 degrees
  Speakers to ears         3.66 m left, 3.36 m right
  Toe-in towards the seat  34.1 degrees left, 25.6 degrees right
  Symmetry                 asymmetric, ITD 0.87 ms, ILD -0.7 dB
... (trimmed)
Checks:
... (trimmed)
  WARN  centre_image: Arrival difference left to right 0.87 ms, level 0.7 dB: severe shift
  WARN  side_wall_symmetry: Side wall distances differ by 0.00 m; side reflections after 5.52 ms
        left and 4.95 ms right
... (trimmed)

Warnings:
  - The speakers are not equally far from the seat: 0.30 m, 0.87 ms apart, which pulls the centre
    image to the nearer one
  - The right speaker is nearer: it arrives 0.87 ms earlier and is 0.7 dB louder, which pulls the
    phantom centre to the right
  - The side wall reflections of the two channels arrive 0.56 ms apart, so the channels are coloured
    differently

Advice:
  - Restore left/right symmetry: move the seat to 3.05 m from the left wall (now 3.35 m)
  - Best: move the seat 30 cm to the left, to 3.05 m from the left wall, where both speakers are
    equally far
  - If nothing can be moved: delay the right speaker by 0.87 ms and turn it down by 0.7 dB. Leave
    the other speaker as it is
  - Do not combine the two: after moving something, evaluate again before using a delay or trim
  - Put both speakers equally far from their side walls, 1.30 m each, and the seat in the middle
    between them
... (trimmed)
exit status: 0
```

**Move the seat; that is free and works at all frequencies.** The delay and the trim are the second choice, for a bench that cannot move. They fix one
seat and make all others worse. The delay goes to the **nearer** speaker, and the trim is a cut.

Check with a tape measure: the distance from each tweeter to the headrest should agree within 3 cm.

### The walls are different

A steel door on one side, drywall with shelves on the other: the direct sound is centred, but the first reflections are not. The script warns if

- the side wall distances of the two speakers differ by more than 0.15 m,
- the two side reflections arrive more than 0.5 ms apart, or
- one of them is more than 3 dB louder than the other.

`--left-wall-absorption` and `--right-wall-absorption` set the share of the energy that a wall absorbs: 0.05 for drywall, about 0.1 for a steel door, 1
for an open door. With **one open door** the geometry is still perfect, and yet:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --right-wall-absorption 1; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: WARN
... (trimmed)
Checks:
... (trimmed)
  WARN  side_wall_symmetry: Side wall distances differ by 0.00 m; side reflections after 5.25 ms
        left and 5.25 ms right
... (trimmed)

Warnings:
  - One side wall reflects much more than the other

Advice:
  - Treat the mirror points on both side walls alike
... (trimmed)
exit status: 0
```

What to do, best first:

1. **Turn the setup by 90 degrees**, so that the door is in front of you or behind you. Both channels then meet the same walls.
2. **Treat the mirror points alike.** The script lists them with coordinates. If a panel goes on the drywall, the same goes to the same place in front of
   the door: a panel on a stand, never fixed to the door, its tracks or springs.
3. **Accept it with the door open.** Listen with the door closed when it matters.

A thin steel door also rattles. That is not a matter of placement: see
[why pads do not stop the garage door](speaker-mounting-and-vibration-safety.md#why-pads-do-not-stop-the-garage-door). Panels, sizes and fire
safety are in [room treatment and diffusers](room-treatment-and-diffuser-guide.md#first-reflections-and-the-mirror-method).

## Subwoofer and mains

Around the crossover the sub and the mains play the same notes. If one arrives late, they cancel in part, and the bass has a hole right there.

```text
path difference = |distance sub to ears - distance mains to ears|
delay           = path difference / 343 m/s         1 ms is 0.343 m
```

### Which one gets the delay

**Delay the one that arrives first, so that it waits for the later one.** A sound that is late cannot be made earlier, so Garage Audio
accepts no delay below 0 ms.

| At the seat | Which one waits | Setting in a [stored configuration](../audio-configuration.md) |
|---|---|---|
| The sub is **farther** than the mains, for example in the front corner | The mains | `mains_delay_ms`, 0 to 20 ms |
| The sub is **nearer** than the mains, for example next to the sofa | The sub | `sub_alignment.delay_ms`, 0 to 20 ms |

The script prints it in `Delay to set`. Both cases, from the presets:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset two-car-sweet-spot; echo "exit status: $?"
```

```text
... (trimmed)
Subwoofer and mains (LR4, 80 Hz):
  Distance to the ears     subwoofer 4.27 m, mains 3.50 m
  Arrival difference       2.25 ms
  Delay to set             delay the mains by 2.25 ms
  Without any delay        partial loss, 1.5 dB lost at 80 Hz
... (trimmed)
exit status: 0
```

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset asymmetric-corner-warn; echo "exit status: $?"
```

```text
... (trimmed)
Subwoofer and mains (LR4, 80 Hz):
  Distance to the ears     subwoofer 2.08 m, mains 3.71 m
  Arrival difference       4.75 ms
  Delay to set             delay the sub by 4.75 ms
  Without any delay        cancellation, 8.7 dB lost at 80 Hz
... (trimmed)
exit status: 0
```

- In the first case the mains are the ones to delay. **A few milliseconds on the sub would make it worse.** If your processor can only delay the sub, move
  the sub closer to the seat than the mains.
- In the second case the difference of 1.6 m costs 8.7 dB at 80 Hz.

`--sub-delay-ms` checks a delay that you have already set on the sub, with none on the mains:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset asymmetric-corner-warn --sub-delay-ms 2; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  sub_delay_ms = 2

OVERALL STATUS: WARN
... (trimmed)
Subwoofer and mains (LR4, 80 Hz):
  Distance to the ears     subwoofer 2.08 m, mains 3.71 m
  Arrival difference       4.75 ms
  Delay to set             delay the sub by 4.75 ms
  Without any delay        cancellation, 8.7 dB lost at 80 Hz
  With your sub delay      2 ms: partial loss, 2.3 dB lost

Checks:
... (trimmed)
  WARN  side_wall_symmetry: Side wall distances differ by 1.65 m; side reflections after 1.16 ms
        left and 8.69 ms right
... (trimmed)
  WARN  boundary_nulls: Two surfaces are almost equally far from a speaker, so their nulls add up
... (trimmed)
  WARN  subwoofer_position: Nulls of the front and side wall at 29 and 214 Hz (above 120 is good)
  WARN  sub_alignment: partial loss at 80 Hz with 2.00 ms on the sub and 0.00 ms on the mains, 2.3
        dB lost
... (trimmed)
exit status: 0
```

### Polarity

Delay moves the phase more at high frequencies than at low ones. Polarity turns all of them by 180 degrees at once. They do not replace each other.

- The script assumes a fourth-order Linkwitz-Riley crossover, **LR4**. Its bands are in phase, so both channels keep **normal** polarity.
- **LR2 and BW2** bands are 180 degrees apart. There, one of the two has to be inverted.
- A swapped speaker cable or a sub with its own phase switch adds another turn. Try both positions and keep the one with **more** level at the
  crossover.
- Set the **delay first, then the polarity**. A polarity that repairs a wrong delay does it at one frequency only.

### Verify by measurement

The calculated delay knows only the distance. The filters, a wireless link, the processor inside an active sub and its cabinet add more, sometimes far
more than the few milliseconds on this page. So treat the number as a start:

1. Turn the amplifiers down. Put the microphone at the ears and keep it there.
2. Measure the mains alone, the sub alone, and both together, at -12 dBFS or below, with the same timing reference.
3. Around the crossover, both together must be **higher** than either one alone.
4. **Turn the polarity of the sub around and measure again.** With a good alignment you now see a deep, symmetric dip at the crossover. Turn it back.
5. No clear dip? Leave the polarity inverted and change the delay around the calculated value in steps of 0.5 ms, never below 0 ms, until the
   dip is deepest. Then turn the polarity back.
6. Walk to the other seats. One delay suits one place.

How to do it with the project: [measurement workflow](../measurement-workflow.md) and
[measure, improve, verify](measure-improve-verify.md). The [phase advisor](../phase-advisor.md) takes a measured phase difference instead of the
modelled one.

**Before a ported subwoofer plays a sweep, it needs its subsonic filter**: see
[subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md).

## The four presets

The values are illustrative assumptions, not measured rooms.

| Preset | Room | Status | Score | What warns |
|---|---|---|---|---|
| `two-car-sweet-spot` (default) | 6.1 x 6.1 x 2.7 m | `PASS` | 89 | Nothing |
| `workbench-nearfield` | 6.1 x 3.6 x 2.4 m | `WARN` | 59 | `boundary_nulls` |
| `wide-party-coverage` | 7.3 x 6.4 x 2.7 m | `WARN` | 89 | `stereo_angle`, `toe_in` |
| `asymmetric-corner-warn` | 6.1 x 6.1 x 2.7 m | `WARN` | 84 | `side_wall_symmetry`, `boundary_nulls`, `subwoofer_position` |

All four end with exit status 0. **Read the checks, not only the score**: the score covers the triangle, the nulls of the speakers and the seat.
Uneven side walls cost it at most 8 points, and the subwoofer does not count at all. That is why the uneven corner still gets 84.

### Two-car sweet spot: PASS

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset two-car-sweet-spot; echo "exit status: $?"
```

```text
Garage speaker layout plan

Preset: two-car-sweet-spot
  Two-car garage, one seat in an equilateral triangle, subwoofer in the front left corner.
  ILLUSTRATIVE ASSUMPTIONS: The preset values are illustrative assumptions, not measurements.
  Replace them with your own.

OVERALL STATUS: PASS

Layout (x from left wall, y from front wall, z above floor):
  Room                     6.1 x 6.1 x 2.7 m (length x width x height)
  Left speaker             x 1.30  y 0.70  z 1.10 m
  Right speaker            x 4.80  y 0.70  z 1.10 m
  Ears                     x 3.05  y 3.73  z 1.10 m
  Subwoofer                x 0.50  y 0.40  z 0.30 m
  Speaker spacing          3.50 m
  Side wall clearances     1.30 m left, 1.30 m right

Stereo:
  Score                    89 of 100, good
  Angle at the seat        60.0 degrees
  Speakers to ears         3.50 m left, 3.50 m right
  Toe-in towards the seat  30.0 degrees left, 30.0 degrees right
  Symmetry                 symmetric, ITD 0.00 ms, ILD 0.0 dB

Boundary nulls, quarter wave c / (4 x distance), in Hz:
               front wall   side wall       floor     ceiling
  left              122.5        66.0        78.0        53.6
  right             122.5        66.0        78.0        53.6

Strongest early reflections, treat the spots of both speakers alike:
  left  floor         1.85 ms   -1.6 dB  at x 2.17  y 2.21  z 0.00 m
  right floor         1.85 ms   -1.6 dB  at x 3.92  y 2.21  z 0.00 m
  left  ceiling       3.62 ms   -2.9 dB  at x 2.17  y 2.21  z 2.70 m
  right ceiling       3.62 ms   -2.9 dB  at x 3.92  y 2.21  z 2.70 m

Subwoofer and mains (LR4, 80 Hz):
  Distance to the ears     subwoofer 4.27 m, mains 3.50 m
  Arrival difference       2.25 ms
  Delay to set             delay the mains by 2.25 ms
  Without any delay        partial loss, 1.5 dB lost at 80 Hz

Checks:
  PASS  inside_room: Everything is inside the room, at least 0.05 m from every surface
  PASS  no_overlap: Seat in front of the speakers, nothing in the same place
  PASS  clearances: Speakers at least 0.1 m and ears at least 0.2 m from every surface
  PASS  stereo_angle: 60 degrees (60 is ideal, 55 to 65 is good)
  PASS  speaker_spacing: 3.50 m apart (at least 1 m for a full stage)
  PASS  centre_image: Arrival difference left to right 0.00 ms, level 0.0 dB: negligible shift
  PASS  side_wall_symmetry: Side wall distances differ by 0.00 m; side reflections after 5.25 ms
        left and 5.25 ms right
  PASS  toe_in: Not set, use 30 left and 30 right aim at the seat
  PASS  boundary_nulls: The nulls of the front wall, side wall, floor and ceiling are staggered
  PASS  seat_position: Seat at 61 % of the length (38 or 62 is best, 47 to 53 is a null), 2.37 m
        from the rear wall
  PASS  speaker_height: The speakers are level with the ears, 0 degrees off their axis (at most 10)
  INFO  early_reflections: 12 strong reflections within 20 ms, first null of the side walls at 95 Hz
        left and 95 Hz right
  PASS  subwoofer_position: Nulls of the front and side wall at 214 and 172 Hz (above 120 is good)
  PASS  sub_alignment: aligned at 80 Hz with 0.00 ms on the sub and 2.25 ms on the mains, 0.0 dB
        lost

Warnings:
  - none

Advice:
  - none

Notes:
  - 6 strong reflections arrive within 5 ms and colour the sound by comb filtering. The strongest:
    left speaker, floor, 1.85 ms, -1.6 dB, first null near 270 Hz
  - All figures are estimates for an empty rectangular room. Place, listen and measure, then move
    things again before using an equalizer.
  - The delay covers the difference in distance only. Filters, a DSP or wireless link in one path
    and the subwoofer itself add more: measure before keeping it.
  - Advice only: nothing was applied, played or recorded. Never boost a null: move the speaker, the
    subwoofer or the seat.
exit status: 0
```

- The distances to front wall, side wall, floor and ceiling are 0.7, 1.3, 1.1 and 1.6 m. No two are within 15 %.
- The seat at 61 % of the length is near the 62 % point and away from the middle.
- `early_reflections` is only `INFO`: every room with a floor has comb filtering. A thick rug at the two floor points is the first treatment.

### Workbench nearfield: WARN

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset workbench-nearfield; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: WARN
... (trimmed)
Stereo:
  Score                    59 of 100, poor
  Angle at the seat        60.0 degrees
  Speakers to ears         1.20 m left, 1.20 m right
  Toe-in towards the seat  30.0 degrees left, 30.0 degrees right
  Symmetry                 symmetric, ITD 0.00 ms, ILD 0.0 dB

Boundary nulls, quarter wave c / (4 x distance), in Hz:
               front wall   side wall       floor     ceiling
  left              245.0        71.5        68.6        74.6
  right             245.0        71.5        68.6        74.6

Strongest early reflections, treat the spots of both speakers alike:
  left  workbench     0.55 ms   -1.7 dB  at x 1.50  y 0.87  z 0.90 m
  right workbench     0.55 ms   -1.7 dB  at x 2.10  y 0.87  z 0.90 m
  left  front wall    1.87 ms   -3.9 dB  at x 1.32  y 0.00  z 1.25 m
  right front wall    1.87 ms   -3.9 dB  at x 2.28  y 0.00  z 1.25 m
... (trimmed)
Checks:
... (trimmed)
  WARN  boundary_nulls: Two surfaces are almost equally far from a speaker, so their nulls add up
... (trimmed)

Warnings:
  - Both speakers: side wall and floor are almost equally far, so their nulls at 69 and 72 Hz
    reinforce into one deep dip
  - Both speakers: side wall and ceiling are almost equally far, so their nulls at 72 and 75 Hz
    reinforce into one deep dip
  - Both speakers: floor and ceiling are almost equally far, so their nulls at 69 and 75 Hz
    reinforce into one deep dip

Advice:
  - Move the seat to about 2.32 m from the front wall (now 1.39 m), near the 38% rule, and the
    speakers with it to keep the stereo angle
  - Stagger the side wall and floor distances: move both speakers to about 0.95 m from the side wall
    (now 1.20 m)
  - Stagger the side wall and ceiling distances: move both speakers to about 0.95 m from the side
    wall (now 1.20 m)
  - Stagger the floor and ceiling distances: move both speakers to about 1.45 m above the floor (now
    1.25 m)
... (trimmed)
exit status: 0
```

The speakers are 1.20 m from the side wall, 1.25 m above the floor and 1.15 m below the ceiling: three nulls between 69 and 75 Hz. The triangle is fine.
Two ways on:

- **With a subwoofer at 80 Hz, live with it.** The three nulls are below the crossover, where the subwoofer does most of the work.
- **Without one**, go higher and wider. Taking all the advice together, for standing work, passes:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset workbench-nearfield --side-wall-clearance-m 0.75 --speaker-height-m 1.45 --ear-height-m 1.45 --listening-distance-m 1.82; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  listening_distance_m = 1.82
  speaker_height_m = 1.45
  ear_height_m = 1.45
  side_wall_clearance_m = 0.75

OVERALL STATUS: PASS
... (trimmed)
Stereo:
  Score                    95 of 100, good
  Angle at the seat        60.0 degrees
  Speakers to ears         2.10 m left, 2.10 m right
  Toe-in towards the seat  30.0 degrees left, 30.0 degrees right
  Symmetry                 symmetric, ITD 0.00 ms, ILD 0.0 dB

Boundary nulls, quarter wave c / (4 x distance), in Hz:
               front wall   side wall       floor     ceiling
  left              245.0       114.3        59.1        90.3
  right             245.0       114.3        59.1        90.3
... (trimmed)
exit status: 0
```

At 1.82 m from the speakers, this is a small listening room rather than nearfield. That is the price.

### Wide party coverage: WARN

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset wide-party-coverage; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: WARN
... (trimmed)
Stereo:
  Score                    89 of 100, good
  Angle at the seat        67.4 degrees
  Speakers to ears         4.33 m left, 4.33 m right
  Toe-in towards the seat  33.7 degrees left, 33.7 degrees right
  Symmetry                 symmetric, ITD 0.00 ms, ILD 0.0 dB
... (trimmed)
Checks:
... (trimmed)
  WARN  stereo_angle: 67 degrees (60 is ideal, 55 to 65 is good)
... (trimmed)
  WARN  toe_in: 15 degrees set, 34 left and 34 right aim at the seat
... (trimmed)

Warnings:
  - The toe-in of 15 degrees does not aim the speakers at the seat
  - The stereo angle of 67 degrees is wide (55 to 65 is ideal)

Advice:
  - Start with about 34 degrees of toe-in and fine-tune by ear
  - For a stereo angle near 60 degrees, move the speakers together or the seat back
... (trimmed)
exit status: 0
```

Both warnings are the purpose of this layout: wide, and aimed over the floor instead of at one seat. For an evening of listening, turn the speakers in and sit
farther back:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset wide-party-coverage --toe-in-deg 30 --listening-distance-m 4; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  toe_in_deg = 30
  listening_distance_m = 4

OVERALL STATUS: PASS
... (trimmed)
Stereo:
  Score                    97 of 100, good
  Angle at the seat        61.9 degrees
  Speakers to ears         4.67 m left, 4.67 m right
  Toe-in towards the seat  31.0 degrees left, 31.0 degrees right
  Symmetry                 symmetric, ITD 0.00 ms, ILD 0.0 dB
... (trimmed)
exit status: 0
```

### Asymmetric corner: WARN

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset asymmetric-corner-warn; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: WARN

Layout (x from left wall, y from front wall, z above floor):
  Room                     6.1 x 6.1 x 2.7 m (length x width x height)
  Left speaker             x 0.35  y 0.40  z 1.10 m
  Right speaker            x 4.10  y 0.40  z 1.10 m
  Ears                     x 2.23  y 3.60  z 1.10 m
  Subwoofer                x 0.40  y 3.00  z 0.30 m
  Speaker spacing          3.75 m
  Side wall clearances     0.35 m left, 2.00 m right

Stereo:
  Score                    84 of 100, good
  Angle at the seat        60.7 degrees
  Speakers to ears         3.71 m left, 3.71 m right
  Toe-in towards the seat  30.4 degrees left, 30.4 degrees right
  Symmetry                 slightly asymmetric, ITD 0.00 ms, ILD 0.0 dB

Boundary nulls, quarter wave c / (4 x distance), in Hz:
               front wall   side wall       floor     ceiling
  left              214.4       245.0        78.0        53.6
  right             214.4        42.9        78.0        53.6
... (trimmed)
Checks:
... (trimmed)
  WARN  side_wall_symmetry: Side wall distances differ by 1.65 m; side reflections after 1.16 ms
        left and 8.69 ms right
... (trimmed)
  WARN  boundary_nulls: Two surfaces are almost equally far from a speaker, so their nulls add up
... (trimmed)
  WARN  subwoofer_position: Nulls of the front and side wall at 29 and 214 Hz (above 120 is good)
... (trimmed)

Warnings:
  - The side wall distances of the speakers differ by 1.65 m, so the first reflections and the bass
    of the two channels differ
  - The left speaker: front wall and side wall are almost equally far, so their nulls at 214 and 245
    Hz reinforce into one deep dip
  - Subwoofer 1: the null of the front wall at 29 Hz is within its range
  - The side wall reflections of the two channels arrive 7.53 ms apart, so the channels are coloured
    differently
  - One side wall reflects much more than the other

Advice:
  - Restore left/right symmetry: put both speakers equally far from their side walls, 1.17 m each
  - Stagger the front wall and side wall distances: move the left speaker to about 0.45 m from the
    front wall (now 0.40 m)
  - Move subwoofer 1 closer than 0.71 m to the front wall, so that this null lies above 120 Hz
  - Put both speakers equally far from their side walls, 1.17 m each, and the seat in the middle
    between them
  - Treat the mirror points on both side walls alike
... (trimmed)
exit status: 0
```

- The seat is centred **between the speakers**, so ITD and ILD are zero. The room is still lopsided: the left side reflection comes after 1.16 ms, the right one
  after 8.69 ms.
- The left speaker is 0.40 m from the front wall and 0.35 m from the side wall: stacked nulls at 214 and 245 Hz.
- The sub is next to the seat, with a null of the front wall at 29 Hz.

The repair: both speakers 0.90 m from their walls, the seat farther back to keep the angle, and the sub in the front corner.

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset asymmetric-corner-warn --side-wall-clearance-m 0.9 --sub-x-m 0.5 --sub-y-m 0.4 --listening-distance-m 3.72; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  listening_distance_m = 3.72
  sub_x_m = 0.5
  sub_y_m = 0.4
  side_wall_clearance_m = 0.9

OVERALL STATUS: PASS
... (trimmed)
Stereo:
  Score                    91 of 100, good
  Angle at the seat        60.1 degrees
  Speakers to ears         4.30 m left, 4.30 m right
  Toe-in towards the seat  30.0 degrees left, 30.0 degrees right
  Symmetry                 symmetric, ITD 0.00 ms, ILD 0.0 dB

Boundary nulls, quarter wave c / (4 x distance), in Hz:
               front wall   side wall       floor     ceiling
  left              214.4        95.3        78.0        53.6
  right             214.4        95.3        78.0        53.6
... (trimmed)
Subwoofer and mains (LR4, 80 Hz):
  Distance to the ears     subwoofer 4.58 m, mains 4.30 m
  Arrival difference       0.83 ms
  Delay to set             delay the mains by 0.83 ms
  Without any delay        aligned, 0.2 dB lost at 80 Hz
... (trimmed)
exit status: 0
```

The steel door stays in the right wall, but its level is now within 3 dB of the drywall. Now the mains wait for the sub instead of the other way round:
**work out the delay again after every move.**

## When it says no

### Impossible in this room: exit status 1

Six metres of listening distance do not fit into the one-car garage:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset workbench-nearfield --listening-distance-m 6; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: FAIL
... (trimmed)
Checks:
  FAIL  inside_room: The seat is outside the room, 0.25 m beyond the rear wall
  PASS  no_overlap: Seat in front of the speakers, nothing in the same place

Problems:
  - The seat is outside the room, 0.25 m beyond the rear wall
... (trimmed)
exit status: 1
```

A `FAIL` means that the layout is impossible: outside the room, less than 5 cm from a surface, or two things in the same place. The advisors are not asked
then, so there is no score.

### Invalid input: exit status 2

One line on standard error, and no plan. Spacing and clearances that contradict each other:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --speaker-spacing-m 3 --side-wall-clearance-m 1; echo "exit status: $?"
```

```text
error: --speaker-spacing-m conflicts with the side wall clearances: 1 + 3 + 1 m is not the room width of 6.1 m; leave one of them out
exit status: 2
```

A negative delay:

```sh
python3 examples/placement-imaging/plan_garage_layout.py --sub-delay-ms -2; echo "exit status: $?"
```

```text
error: argument --sub-delay-ms: '-2' is not from 0 to 20 ms
exit status: 2
```

## Options

| Option | Meaning |
|---|---|
| `--preset`, `--list-presets` | Starting values, and the list of them |
| `--length-m`, `--width-m`, `--height-m` | The room. The length runs from the wall behind the speakers |
| `--left-wall-absorption`, `--right-wall-absorption` | 0 to 1, as share of the energy |
| `--workbench-height-m` | Top of a bench between speakers and ears, 0.3 to 1.5 m |
| `--front-wall-clearance-m` | Front baffle to front wall |
| `--side-wall-clearance-m` | Both speakers to their side walls. Or one by one: `--left-wall-clearance-m`, `--right-wall-clearance-m` |
| `--speaker-spacing-m` | Between the speakers |
| `--listening-distance-m` | Ears to the line between the speakers |
| `--seat-offset-m` | Ears to the right (+) or left (-) of the middle between the speakers |
| `--speaker-height-m`, `--ear-height-m` | Above the floor |
| `--toe-in-deg` | Both speakers, 0 to 60 degrees |
| `--sub-x-m`, `--sub-y-m`, `--sub-z-m` | Position of the subwoofer |
| `--crossover-hz` | 40 to 200 Hz, LR4 |
| `--sub-delay-ms` | Check this delay on the sub, 0 to 20 ms |
| `--no-sub` | Plan without a subwoofer |
| `--optimize` | Add the three best symmetric placements |
| `--json` | Everything, with the full results of the advisors |

| Exit | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. **Read the status**: a `WARN` does not change the exit status |
| 1 | `FAIL`: this layout is not possible in this room |
| 2 | Invalid arguments. One `error:` line on standard error |

### JSON for scripts

```sh
python3 examples/placement-imaging/plan_garage_layout.py --preset two-car-sweet-spot --json; echo "exit status: $?"
```

```text
{
  "schema_version": 1,
  "kind": "garage_layout_plan",
  "applied": false,
  "live_sound_changed": false,
... (trimmed)
  "status": "PASS",
... (trimmed)
  "sub_alignment": {
    "subwoofer_distance_m": 4.27,
    "main_distance_m": 3.499,
    "path_difference_m": 0.771,
    "arrival_difference_ms": 2.247,
    "delay_channel": "mains",
    "delay_ms": 2.25,
    "delays_ms": {
      "sub": 0.0,
      "mains": 2.25
    },
    "given_sub_delay_ms": null,
    "evaluated_delays_ms": {
      "sub": 0.0,
      "mains": 2.25
    },
    "crossover_hz": 80.0,
    "crossover_topology": "LR4",
... (trimmed)
exit status: 0
```

`status` is `PASS`, `WARN` or `FAIL`. The complete results of the advisors are in `placement`, `placement_audit`, `early_reflections` and
`stereo_symmetry`; the delay is in `sub_alignment`. After a `FAIL` they are `null`.

## Use it from Python

The script only turns distances into coordinates and compares heights and paths. The judgement comes from three modules:

| Module | Function | What it contributes |
|---|---|---|
| [`placement_advisor`](../placement-advisor.md) | `evaluate_placement(room, speakers, listener, *, rt60_s=None, preferred_angle_deg=60.0)` | Triangle, toe-in, boundary nulls, room modes at the seat, score, and what to move |
| | `optimize_placement(room, *, min_wall_clearance_m=0.4, max_front_wall_m=1.5, ...)` | The best symmetric placements of a fixed grid. Behind `--optimize` |
| | `audit_placement_plan(plan)` | Checks a finished plan: coordinates, clearances, nothing marked as applied. Behind the check `clearances` |
| [`imaging_advisor`](../imaging-advisor.md) | `analyze_early_reflections(payload)` | First reflection at every surface: delay, level, comb filter null, mirror point, treatment |
| | `evaluate_stereo_symmetry(payload)` | ITD, ILD, side walls against each other, and the shift of the centre |
| | `audit_imaging_plan(payload)` | Computes such a report again from its inputs and refuses what does not match |
| [`phase_advisor`](../phase-advisor.md) | `evaluate_polarity_and_summation(payload)` | How sub and mains add up around the crossover, with the best delay and polarity |
| | `analyze_group_delay(payload)` | Whether the filters themselves delay the bass audibly, and whether a measured dip is a cancellation |
| | `audit_phase_plan(plan)` | Refuses negative delays, boosts and numbers that it cannot confirm |

The script does not call `audit_imaging_plan`, `analyze_group_delay` or `audit_phase_plan`. They are for your own plans and measurements.

**All of them are advice only.** They open no device, play nothing and apply nothing, every result says `applied: False`, and none of them ever
suggests to boost a null. Delays are 0 ms or more, and trims 0 dB or less.

The sweet spot by hand:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.imaging_advisor import analyze_early_reflections, audit_imaging_plan, evaluate_stereo_symmetry
from garage_audio.phase_advisor import analyze_group_delay, audit_phase_plan, evaluate_polarity_and_summation
from garage_audio.placement_advisor import audit_placement_plan, evaluate_placement, optimize_placement

room = {'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7}
speakers = {'left': {'x_m': 1.3, 'y_m': 0.7, 'z_m': 1.1}, 'right': {'x_m': 4.8, 'y_m': 0.7, 'z_m': 1.1}}
seat = {'x_m': 3.05, 'y_m': 3.73, 'z_m': 1.1}

placement = evaluate_placement(room, speakers, seat)
print(placement['score'], placement['stereo']['angle_deg'], audit_placement_plan(placement)['ok'])
print('best of the search:', optimize_placement(room, top_n=1)['candidates'][0]['score'])

setup = {'room': room, 'speakers': speakers, 'listener': seat}
symmetry = evaluate_stereo_symmetry(setup)
print(analyze_early_reflections(setup)['verdict'], symmetry['verdict'], audit_imaging_plan(symmetry)['ok'])

for polarity in ('normal', 'inverted'):      # of the sub, with the delay already right
    both = evaluate_polarity_and_summation({'pair': 'sub_main', 'crossover_topology': 'LR4', 'crossover_hz': 80,
                                            'delay_ms': 0, 'polarity_a': polarity})
    print(polarity, both['verdict'], both['null_depth_db'], audit_phase_plan(both)['ok'])

filters = analyze_group_delay({'sections': [{'type': 'lowpass', 'topology': 'LR4', 'freq_hz': 80}]})
print(filters['verdict'], filters['group_delay']['peak']['group_delay_ms'])
PY
```

```text
88.6 60.0 True
best of the search: 97.4
comb_filtering_risk symmetric True
normal aligned 0.0 True
inverted cancellation 120.0 True
below_threshold 6.790042
```

- The first two advisors raise `PlacementAdvisorError` or `ImagingAdvisorError`, both a `ValueError`, for invalid input. The phase advisor raises nothing and
  returns `ok: False` with `errors`. The audits never raise.
- In `evaluate_polarity_and_summation`, `delay_ms` says how much **later the mains arrive than the sub**, and it cannot be negative. If the sub is late, the script
  gives the same time and swaps the channels back. That works for LR4 because its bands are in phase.
- 120 dB is the limit of the report for a perfect null. A real room gives a much shallower one.

## Limitations

- **Estimates for an empty rectangular room.** Open rafters, a sloped ceiling, an L shape, shelves and a car are not in the model. A car between the speakers and
  the seat changes everything.
- **Speakers radiate equally in all directions** in the model. Real ones aim the treble, so the high reflections are weaker than calculated.
- **One absorption value per surface.** A steel door lets much of the bass out and reflects the treble.
- **Only first reflections.** No reverberation: a bare garage can sound bad with a `PASS`.
- **The delay is geometry only**, for one seat and an LR4 crossover.
- **The limits are rules of thumb**, for comparing layouts. A `PASS` promises no good sound, and a `WARN` forbids nothing.
- **Nothing here judges safety**: not the mount, the cables, the path of the door or the exits. Keep them free.

More under the limitations of the [placement](../placement-advisor.md#limitations), [imaging](../imaging-advisor.md#limitations) and
[phase advisor](../phase-advisor.md#limitations).

## Run the tests

```sh
python3 -m unittest examples/placement-imaging/test_garage_layout.py -v
```

They compare what the script prints with what the advisors return for the same values.

## Where next

- [Room treatment and diffusers](room-treatment-and-diffuser-guide.md): panels at the mirror points, once the speakers stand
- [Add a second subwoofer](multi-sub-walkthrough.md): even bass at more than one seat
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): the cabinet and its filter
- [Speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md): walls, ceilings and safety cables
- [Headphone and workbench monitoring](headphone-and-workbench-monitoring.md): more on the nearfield
- [Measure, improve, verify](measure-improve-verify.md): the whole loop, with cuts only
