# Room modes and standing waves guide

One bass note booms through the whole garage, and the next one is hardly there. You walk from the workbench to the wall, and the missing note
comes back. Nothing is wrong with your subwoofer: the garage itself stores some notes and hides them in some places. This guide shows how to
predict which notes, where to put the seat and the subwoofer, and when a careful cut in CamillaDSP helps.

> **The one rule: cut a peak, move away from a null, never boost it.** An equalizer can take away what the room adds. It cannot bring sound to a
> place where a standing wave is silent.

> **Status:** the presets are **illustrative, made-up examples**, and everything else is **calculated** from stated dimensions. **Nothing on this
> page was measured or played on speakers.** The script plays nothing and changes no setting. Only a microphone at your seat has the last word.

| You want to | Go to |
|---|---|
| Move a subwoofer without an accident | [Safety first](#safety-first) |
| Get a first answer | [Quick start](#quick-start) |
| Know what a standing wave is | [What a room mode is](#what-a-room-mode-is) |
| Find the garage that is most like yours | [Three garages](#three-garages) |
| Understand why a square garage booms | [Use case: the square 2-car garage](#use-case-the-square-2-car-garage) |
| Get the bass back at the workbench | [Why bass disappears at the center workbench](#why-bass-disappears-at-the-center-workbench) |
| Know what winter does | [Winter and summer](#winter-and-summer) |
| Choose between cuts, moving and a second sub | [Peaks are cut, nulls are moved](#peaks-are-cut-nulls-are-moved) |
| Look up a formula | [The formulas and where they come from](#the-formulas-and-where-they-come-from) |
| Compare all presets | [All ten presets](#all-ten-presets) |
| Enter your own garage | [Plan your own garage](#plan-your-own-garage) |
| Know how far to trust the result | [Model and planner limits](#model--planner-limits) |

| File | What it is |
|---|---|
| [`plan_room_modes.py`](../../examples/room-modes/plan_room_modes.py) | The planner. Standard library only, no network, opens no audio device, writes nothing |
| [`test_room_modes.py`](../../examples/room-modes/test_room_modes.py) | Its tests |

## The short version

1. **Measure the garage** and let the planner list its modes.
2. **Do not sit in the middle of the length.** Start at about 38% of it, measured from the wall behind the speakers.
3. **Try the subwoofer in several places** before you touch the equalizer. A corner is the loudest place and excites every mode.
4. **In a square garage, plan for two subwoofers**, at the midpoints of opposite walls.
5. **Measure at the seat**, at the temperature at which you use the garage.
6. **Then cut the peaks that are really there.** Never boost a null.

## Safety first

- **Turn the amplifiers off before you move a speaker or a subwoofer**, or touch a speaker cable. Follow the
  [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) before they go on again.
- **Do not lift a subwoofer alone.** Get a second person or a dolly, clear the way first, and keep fingers and feet out from under the cabinet.
- **Secure what can fall.** Stands, shelves and wall mounts need the anchors and tethers from
  [speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md). Strong bass can make things walk off a shelf.
- **Keep subwoofers, bass traps and cables clear** of the garage door, its tracks and springs, vehicles, heaters, vents and the electrical panel.
- **Do not judge loudness while you stand in a null.** Somebody at the wall, or in a corner, gets far more. Test at a moderate level.
- **Protect your hearing.** Hunting for a boom with long, loud test tones adds up. See the
  [hearing safety and noise dose guide](hearing-safety-and-noise-dose-guide.md).
- **Start again at a low volume after every move.** A new place can be much louder at the same knob position.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. There is nothing to install.

```sh
python3 examples/room-modes/plan_room_modes.py --list-presets
```

```text
Presets (illustrative example values, not measurements):
  two-and-half-bay-insulated-pass [PASS]: well-proportioned, insulated 2.5-bay shop with the seat at
      38% of the length (default)
  tall-workshop-side-sub-pass [PASS]: slightly larger and taller workshop with the subwoofer at the
      side wall
  square-two-bay-concrete-fail [FAIL]: bare square 2-bay concrete garage: length, width and height
      modes all coincide
  double-length-bay-fail [FAIL]: bay twice as long as wide: every second length mode meets a width
      mode
  half-length-bench-null-fail [FAIL]: the good 2.5-bay shop with the workbench seat in the middle of
      the length
  cold-winter-shop-warn [WARN]: the good 2.5-bay shop in winter at -10 C: every mode is lower than
      in the measurement at 20 C
  hot-summer-shop-warn [WARN]: the good 2.5-bay shop on a hot day at 40 C: every mode is higher
  narrow-tandem-bay-warn [WARN]: narrow 1-car tandem bay: long and thin, with close axial modes
  three-car-garage-warn [WARN]: wide 3-car garage with a ceiling that is low for its size
  corner-sub-shop-warn [WARN]: the good 2.5-bay shop with the subwoofer in the front left corner
```

Without options, the planner judges the default preset: an insulated shop with good proportions and the seat at 38% of the length. This is what
good looks like, complete:

```sh
python3 examples/room-modes/plan_room_modes.py; echo "exit status: $?"
```

```text
Room mode and standing wave plan

Preset: two-and-half-bay-insulated-pass
  well-proportioned, insulated 2.5-bay shop with the seat at 38% of the length
  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: PASS

  Room                7.4 x 5.2 x 3.2 m, 123.1 m3
  Speed of sound      343.2 m/s at 20 C
  Schroeder frequency 98.7 Hz for an RT60 of 0.3 s
  Modes per 1/3 oct.  1, 1, 1, 2, 7, 7
  Listener            38% of the length, 42% of the width, 37% of the height
  Subwoofer           0% of the length, 25% of the width, 0% of the height

Axial modes up to 98.72 Hz, with the pressure from 0 (null) to 1 (at a wall):
  mode      dimension       Hz   listener   subwoofer
  (1,0,0)   length        23.2   0.37       1.00 loud
  (0,1,0)   width         33.0   0.25 null  0.71 loud
  (2,0,0)   length        46.4   0.73 loud  1.00 loud
  (0,0,1)   height        53.6   0.38       1.00 loud
  (0,2,0)   width         66.0   0.88 loud  0.00 null
  (3,0,0)   length        69.6   0.91 loud  1.00 loud
  (4,0,0)   length        92.8   0.06 null  1.00 loud

Tangential modes up to 98.72 Hz: 12
  (1,1,0) 40.3, (2,1,0) 56.9, (1,0,1) 58.4, (0,1,1) 63.0, (1,2,0) 70.0, (2,0,1) 70.9, (3,1,0) 77.0,
  (2,2,0) 80.7, (0,2,1) 85.0, (3,0,1) 87.8, (3,2,0) 95.9, (4,1,0) 98.5

Oblique modes up to 98.72 Hz: 5
  (1,1,1) 67.1, (2,1,1) 78.2, (1,2,1) 88.2, (3,1,1) 93.8, (2,2,1) 96.9

Checks:
  [PASS] AXIAL_SPREAD: No axial modes of different dimensions are within 5% of each other.
  [PASS] BONELLO: The mode count never falls from one 1/3-octave band to the next.
  [PASS] PROPORTIONS: 1 : 1.62 : 2.31 is inside the approximate Bolt area.
  [PASS] TEMPERATURE_SHIFT: The temperature moves the modes by 0.0% against 20 C.
  [PASS] LISTENER_POSITION: Along the length and the width the listener is outside the centre null
    and away from the walls.
  [PASS] SUB_POSITION: The subwoofer is not in a corner.

Recommendations:
  - none

Candidate CamillaDSP cuts (cut-only, not applied):
# CANDIDATE ONLY: advice, not applied and not measured. Strictly cut-only, never boost a null.
# Predicted for 20 C. Measure first, and keep only the cuts where there is a real peak.
filters:
  room_mode_cut_1:
    # (2,0,0): seat and subwoofer are both near an antinode
    type: Biquad
    parameters:
      type: Peaking
      freq: 46.4
      q: 6.3
      gain: -3.0
  room_mode_cut_2:
    # (3,0,0): seat and subwoofer are both near an antinode
    type: Biquad
    parameters:
      type: Peaking
      freq: 69.6
      q: 8.0
      gain: -3.0

Not judged:
  - none

Assumptions:
  - The room is a rigid, empty box. Open doors, vehicles, shelves and light walls shift and damp
    modes.

Safety note:
  - Advice only: nothing was applied, played or recorded. Never boost a null: move the seat or the
    subwoofer, or use more than one subwoofer. Measure before and after every change.
exit status: 0
```

How to read it:

| Line | Meaning |
|---|---|
| `(1,0,0)` | The mode: how many half waves fit along the length, the width and the height. This one is the first length mode |
| `listener`, `subwoofer` | Pressure of the mode at that place, from 0 to 1. `null` is below 0.3, `loud` from 0.7 up |
| `Schroeder frequency` | Up to here single modes matter, and only these are judged |
| `Modes per 1/3 oct.` | How many modes each 1/3-octave band has, starting with the band of the lowest mode |
| `Checks` | The verdicts. The worst one is the overall status |
| `Candidate CamillaDSP cuts` | Where a peak is probable. **Probable, not measured** |

**A good garage still has modes.** This one passes and gets two candidates for a cut all the same. `PASS` means that no rule of the planner is
broken, and not that the bass is flat.

The commands below that end in `echo "exit status: $?"` print the exit status as their last line. Where a command ends in `sed` or `grep`, its
output is an excerpt; every line shown is as printed.

## What a room mode is

Sound runs to a wall, comes back and meets itself. At certain frequencies the waves in both directions line up, and a **standing wave** builds up:
the pattern stays in place and rings on after the note has ended. That is a **room mode**.

- **At the walls every mode is loud.** That is an antinode. It is why bass is strongest along the walls and in the corners.
- **In between it has silent places**, the nulls or nodes. The first mode has one, in the middle. The second has two, at 25% and 75%.
- **It works in both directions.** A seat in a null does not hear the mode, and a subwoofer in a null does not excite it.

There are three kinds. **Axial** modes run between two opposite surfaces and are usually the strongest. **Tangential** modes involve four surfaces
and **oblique** ones all six. The planner lists all three, and judges coincidence and suggests cuts with the axial ones.

**The Schroeder frequency is where counting modes stops making sense.** Above it so many overlap that no single one stands out. It depends on the
volume and on the reverberation time, RT60. The same square garage with more and less absorption:

```sh
for rt60 in 0.3 0.6 1.2; do
  python3 examples/room-modes/plan_room_modes.py --preset square-two-bay-concrete-fail --rt60-s $rt60 | grep Schroeder
done
```

```text
  Schroeder frequency 105.4 Hz for an RT60 of 0.3 s
  Schroeder frequency 149.1 Hz for an RT60 of 0.6 s
  Schroeder frequency 210.8 Hz for an RT60 of 1.2 s
```

In a bare concrete garage, modes are therefore a problem far beyond the subwoofer range. Absorption lowers the limit and damps the peaks. It does
not move the modes: that takes other dimensions or another temperature.

## Three garages

| Garage | Preset | Size | Main problem | First thing to do |
|---|---|---|---|---|
| 1-car, tandem | `narrow-tandem-bay-warn` | 9.5 x 3.2 x 2.6 m | Long and thin, with pairs of close modes | Try other places for the subwoofer along the length |
| Square 2-car | `square-two-bay-concrete-fail` | 6 x 6 x 3 m | Length, width and height modes coincide | Two subwoofers, absorption |
| 3-car, concrete | `three-car-garage-warn` | 9 x 6.5 x 3 m | Low ceiling: height and length modes coincide | Subwoofer position and absorption |

### Use case: the 1-car garage

A long, narrow bay has many length modes, and they start low. Sooner or later they run into the few width and height modes:

```sh
python3 examples/room-modes/plan_room_modes.py --preset narrow-tandem-bay-warn | sed -n '/^OVERALL/p;/^Axial/,/^$/p;/^Checks/,/^$/p'
```

```text
OVERALL STATUS: WARN
Axial modes up to 174.25 Hz, with the pressure from 0 (null) to 1 (at a wall):
  mode      dimension       Hz   listener   subwoofer
  (1,0,0)   length        18.1   0.37       1.00 loud
  (2,0,0)   length        36.1   0.73 loud  1.00 loud
  (0,1,0)   width         53.6   0.25 null  0.71 loud
  (3,0,0)   length        54.2   0.91 loud  1.00 loud
  (0,0,1)   height        66.0   0.12 null  1.00 loud
  (4,0,0)   length        72.3   0.06 null  1.00 loud
  (5,0,0)   length        90.3   0.95 loud  1.00 loud
  (0,2,0)   width        107.2   0.88 loud  0.00 null
  (6,0,0)   length       108.4   0.64       1.00 loud
  (7,0,0)   length       126.5   0.48       1.00 loud
  (0,0,2)   height       132.0   0.97 loud  1.00 loud
  (8,0,0)   length       144.5   0.99 loud  1.00 loud
  (0,3,0)   width        160.9   0.69       0.71 loud
  (9,0,0)   length       162.6   0.25 null  1.00 loud

Checks:
  [WARN] CLOSE_AXIAL_MODES: Axial modes of different dimensions are within 5%: (0,1,0) and (3,0,0)
    at 53.6 and 54.2 Hz, (0,2,0) and (6,0,0) at 107.2 and 108.4 Hz, (7,0,0) and (0,0,2) at 126.5 and
    132.0 Hz and 1 more.
  [WARN] BONELLO: The mode count falls from one 1/3-octave band to the next at 24.8 Hz.
  [WARN] PROPORTIONS: 1 : 1.23 : 3.65 is outside the approximate Bolt area.
  [PASS] TEMPERATURE_SHIFT: The temperature moves the modes by 0.0% against 20 C.
  [PASS] LISTENER_POSITION: Along the length and the width the listener is outside the centre null
    and away from the walls.
  [PASS] SUB_POSITION: The subwoofer is not in a corner.
```

- **The third length mode and the first width mode are 0.6 Hz apart**, near 54 Hz. At this seat the width mode is in its null, so mostly the
  length mode is heard. Somebody at the side wall hears both.
- **The mode count falls.** There is one mode at 18 Hz, and the band at 24.8 Hz has none. Do not expect even bass down there.
- **You cannot sit far from a side wall** in a bay 3.2 m wide. Below 0.5 m the planner warns, because every width mode is loudest there.
- **With the speakers on a short wall, the seat has room to move along the length.** Use that before the equalizer.

### Use case: the square 2-car garage

This is the garage that booms. Six by six meters, three meters high, bare concrete, subwoofer in the corner. The complete plan:

```sh
python3 examples/room-modes/plan_room_modes.py --preset square-two-bay-concrete-fail; echo "exit status: $?"
```

```text
Room mode and standing wave plan

Preset: square-two-bay-concrete-fail
  bare square 2-bay concrete garage: length, width and height modes all coincide
  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: FAIL

  Room                6 x 6 x 3 m, 108.0 m3
  Speed of sound      343.2 m/s at 20 C
  Schroeder frequency 210.8 Hz for an RT60 of 1.2 s
  Modes per 1/3 oct.  2, 1, 0, 8, 7, 9, 25, 43
  Listener            38% of the length, 42% of the width, 40% of the height
  Subwoofer           0% of the length, 0% of the width, 0% of the height

Axial modes up to 210.82 Hz, with the pressure from 0 (null) to 1 (at a wall):
  mode      dimension       Hz   listener   subwoofer
  (0,1,0)   width         28.6   0.25 null  1.00 loud
  (1,0,0)   length        28.6   0.37       1.00 loud
  (0,0,1)   height        57.2   0.31       1.00 loud
  (0,2,0)   width         57.2   0.88 loud  1.00 loud
  (2,0,0)   length        57.2   0.73 loud  1.00 loud
  (0,3,0)   width         85.8   0.69       1.00 loud
  (3,0,0)   length        85.8   0.91 loud  1.00 loud
  (0,0,2)   height       114.4   0.81 loud  1.00 loud
  (0,4,0)   width        114.4   0.54       1.00 loud
  (4,0,0)   length       114.4   0.06 null  1.00 loud
  (0,5,0)   width        143.0   0.95 loud  1.00 loud
  (5,0,0)   length       143.0   0.95 loud  1.00 loud
  (0,0,3)   height       171.6   0.81 loud  1.00 loud
  (0,6,0)   width        171.6   0.06 null  1.00 loud
  (6,0,0)   length       171.6   0.64       1.00 loud
  (0,7,0)   width        200.2   0.98 loud  1.00 loud
  (7,0,0)   length       200.2   0.48       1.00 loud

Tangential modes up to 210.82 Hz: 71
  (1,1,0) 40.5, (0,1,1) 64.0, (1,0,1) 64.0, (1,2,0) 64.0, (2,1,0) 64.0, (0,2,1) 80.9, (2,0,1) 80.9,
  (2,2,0) 80.9, (1,3,0) 90.4, (3,1,0) 90.4, (0,3,1) 103.1, (2,3,0) 103.1, and 59 more with --json

Oblique modes up to 210.82 Hz: 68
  (1,1,1) 70.1, (1,2,1) 85.8, (2,1,1) 85.8, (2,2,1) 99.1, (1,3,1) 107.0, (3,1,1) 107.0, (2,3,1)
  117.9, (3,2,1) 117.9, (1,1,2) 121.3, (1,2,2) 131.1, (1,4,1) 131.1, (2,1,2) 131.1, and 56 more with
  --json

Checks:
  [FAIL] FLOOR_PLAN_COINCIDENCE: Low length and width modes coincide: (0,1,0) and (1,0,0) at 28.6
    Hz, (0,2,0) and (2,0,0) at 57.2 Hz. Expect one strong boom and deep nulls.
  [WARN] CLOSE_AXIAL_MODES: Axial modes of different dimensions are within 5%: (0,0,1) and (0,2,0)
    at 57.2 Hz, (0,0,1) and (2,0,0) at 57.2 Hz, (0,3,0) and (3,0,0) at 85.8 Hz and 8 more.
  [WARN] BONELLO: The mode count falls from one 1/3-octave band to the next at 39.4 Hz, 49.6 Hz,
    78.7 Hz.
  [WARN] PROPORTIONS: 1 : 2.00 : 2.00 is outside the approximate Bolt area.
  [PASS] TEMPERATURE_SHIFT: The temperature moves the modes by 0.0% against 20 C.
  [PASS] LISTENER_POSITION: Along the length and the width the listener is outside the centre null
    and away from the walls.
  [WARN] SUB_CORNER: The subwoofer is in a corner and excites every mode strongly. This is worse
    here, because close axial modes add up.

Recommendations:
  - Change the proportions with a partition or a deep bass trap wall, or use two subwoofers at the
    midpoints of opposite walls, and add bass absorption.
  - Expect peaks there. Try other subwoofer and seat positions, then bass absorption, and cut last.
  - The bass is uneven from note to note. Two or more subwoofers and bass absorption even it out.
  - The lowest modes are spread unevenly. Rely on placement and absorption more than on the
    equalizer.
  - Try it about a quarter along a wall, or use two at the midpoints of opposite walls. In a corner,
    cut the measured peaks.

Candidate CamillaDSP cuts (cut-only, not applied):
# CANDIDATE ONLY: advice, not applied and not measured. Strictly cut-only, never boost a null.
# Predicted for 20 C. Measure first, and keep only the cuts where there is a real peak.
filters:
  room_mode_cut_1:
    # (0,0,1), (0,2,0), (2,0,0): close axial modes of different dimensions
    type: Biquad
    parameters:
      type: Peaking
      freq: 57.2
      q: 8.0
      gain: -6.0
  room_mode_cut_2:
    # (0,3,0), (3,0,0): close axial modes of different dimensions
    type: Biquad
    parameters:
      type: Peaking
      freq: 85.8
      q: 8.0
      gain: -4.5
  room_mode_cut_3:
    # (0,0,2), (0,4,0): close axial modes of different dimensions
    type: Biquad
    parameters:
      type: Peaking
      freq: 114.4
      q: 8.0
      gain: -4.5
  room_mode_cut_4:
    # (0,5,0), (5,0,0): close axial modes of different dimensions
    type: Biquad
    parameters:
      type: Peaking
      freq: 143.0
      q: 8.0
      gain: -4.5
  room_mode_cut_5:
    # (0,0,3), (6,0,0): close axial modes of different dimensions
    type: Biquad
    parameters:
      type: Peaking
      freq: 171.6
      q: 8.0
      gain: -4.5

No cut for:
  - (0,1,0) and (1,0,0) near 28.6 Hz: too many of these modes are in a null of the seat or the
    subwoofer for a peak

Not judged:
  - none

Assumptions:
  - The room is a rigid, empty box. Open doors, vehicles, shelves and light walls shift and damp
    modes.

Safety note:
  - Advice only: nothing was applied, played or recorded. Never boost a null: move the seat or the
    subwoofer, or use more than one subwoofer. Measure before and after every change.
exit status: 1
```

**Why it booms.** In a room with different dimensions, the modes spread out and each note gets a little help. Here they pile up:

| Frequency at 20 °C | Modes that share it | Why |
|---|---|---|
| 28.6 Hz | (1,0,0) and (0,1,0) | Length = width |
| 57.2 Hz | (2,0,0), (0,2,0) and (0,0,1) | Length = width = twice the height |
| 85.8 Hz | (3,0,0) and (0,3,0) | Length = width |
| 114.4 Hz | (4,0,0), (0,4,0) and (0,0,2) | Length = width = twice the height |

Three axial modes ring together at 57.2 Hz, and between 44 and 56 Hz there is no mode at all: that is the `0` in `Modes per 1/3 oct.` So one
note is far too loud and its neighbors are thin. The corner makes it worse, because a subwoofer there excites all of them fully.

**Why there is no cut at 28.6 Hz.** At this seat the width mode is almost in its null and the length mode is not loud either. The planner expects no
peak **there**. At the wall there may well be one.

**What helps, in this order:**

1. **Get the subwoofer out of the corner.** In the middle of the front wall it sits in the null of every odd width mode. Look at the last column:

```sh
python3 examples/room-modes/plan_room_modes.py --preset square-two-bay-concrete-fail --sub-y-frac 0.5 | grep -E '^OVERALL|^  \(0,[0-9],0\)|SUB_'
```

```text
OVERALL STATUS: FAIL
  (0,1,0)   width         28.6   0.25 null  0.00 null
  (0,2,0)   width         57.2   0.88 loud  1.00 loud
  (0,3,0)   width         85.8   0.69       0.00 null
  (0,4,0)   width        114.4   0.54       1.00 loud
  (0,5,0)   width        143.0   0.95 loud  0.00 null
  (0,6,0)   width        171.6   0.06 null  1.00 loud
  (0,7,0)   width        200.2   0.98 loud  0.00 null
  [PASS] SUB_POSITION: The subwoofer is not in a corner.
```

2. **Add a second subwoofer in the middle of the opposite wall.** Two equal subwoofers in phase push the odd length modes in opposite directions, so
   these cancel too. Then neither 28.6 Hz mode is excited, in the ideal case. The even modes, and with them the 57.2 Hz, remain. If the middle of
   the garage door is in the way, use the two side walls. See [place the subs](multi-sub-walkthrough.md#1-place-the-subs).
3. **Add bass absorption**: [corners and bass](room-treatment-and-diffuser-guide.md#corners-and-bass).
4. **Cut what is left**, after a measurement.

It stays a `FAIL` whatever you move, because the status also judges the floor plan. The planner knows one subwoofer, so it cannot show the effect
of the second. The [multi-subwoofer optimizer](../multisub-optimizer.md) can.

A bay that is **twice as long as wide** has the same trouble: every second length mode meets a width mode. That is `double-length-bay-fail`.

### Use case: the 3-car concrete garage

More volume, more modes, and a ceiling that is low for the size:

```sh
python3 examples/room-modes/plan_room_modes.py --preset three-car-garage-warn | sed -n '/^OVERALL/p;/^Axial/,/^$/p;/^Checks/,/^$/p'
```

```text
OVERALL STATUS: WARN
Axial modes up to 143.22 Hz, with the pressure from 0 (null) to 1 (at a wall):
  mode      dimension       Hz   listener   subwoofer
  (1,0,0)   length        19.1   0.37       1.00 loud
  (0,1,0)   width         26.4   0.25 null  0.71 loud
  (2,0,0)   length        38.1   0.73 loud  1.00 loud
  (0,2,0)   width         52.8   0.88 loud  0.00 null
  (0,0,1)   height        57.2   0.31       1.00 loud
  (3,0,0)   length        57.2   0.91 loud  1.00 loud
  (4,0,0)   length        76.3   0.06 null  1.00 loud
  (0,3,0)   width         79.2   0.69       0.71 loud
  (5,0,0)   length        95.3   0.95 loud  1.00 loud
  (0,4,0)   width        105.6   0.54       1.00 loud
  (0,0,2)   height       114.4   0.81 loud  1.00 loud
  (6,0,0)   length       114.4   0.64       1.00 loud
  (0,5,0)   width        132.0   0.95 loud  0.71 loud
  (7,0,0)   length       133.5   0.48       1.00 loud

Checks:
  [WARN] CLOSE_AXIAL_MODES: Axial modes of different dimensions are within 5%: (0,0,1) and (3,0,0)
    at 57.2 Hz, (4,0,0) and (0,3,0) at 76.3 and 79.2 Hz, (0,0,2) and (6,0,0) at 114.4 Hz and 1 more.
  [PASS] BONELLO: The mode count never falls from one 1/3-octave band to the next.
  [WARN] PROPORTIONS: 1 : 2.17 : 3.00 is outside the approximate Bolt area.
  [PASS] TEMPERATURE_SHIFT: The temperature moves the modes by 0.0% against 20 C.
  [PASS] LISTENER_POSITION: Along the length and the width the listener is outside the centre null
    and away from the walls.
  [PASS] SUB_POSITION: The subwoofer is not in a corner.
```

- **The ceiling is a third of the length**, so the height mode and the third length mode meet at 57.2 Hz, and again at 114.4 Hz.
- **It only warns**, because length and width modes of low order stay apart: 19.1 and 26.4 Hz, 38.1 and 52.8 Hz.
- **A mode of the height does not care where you walk.** It changes when you sit down or stand up, and with a subwoofer that is not on the floor.
- **The seats are far apart**, so one equalizer setting cannot suit all of them. This is where several subwoofers pay off:
  [why two subs](multi-sub-walkthrough.md#why-two-subs).

"Concrete" appears here only as a long RT60 of 0.9 s. The planner has no input for the material of a wall.

## Why bass disappears at the center workbench

The bench in the middle of the garage is handy, and it is a bad place for bass. At 50% of the length you sit in the null of the first length
mode **and of every other odd one**. This is the good shop from the quick start, with only the seat moved:

```sh
python3 examples/room-modes/plan_room_modes.py --preset half-length-bench-null-fail | grep -E '^OVERALL|^  \([0-9],0,0\)|LISTENER_|Move the seat'
```

```text
OVERALL STATUS: FAIL
  (1,0,0)   length        23.2   0.00 null  1.00 loud
  (2,0,0)   length        46.4   1.00 loud  1.00 loud
  (3,0,0)   length        69.6   0.00 null  1.00 loud
  (4,0,0)   length        92.8   1.00 loud  1.00 loud
  [FAIL] LISTENER_LENGTH_NULL: The listener is at 50% of the length, in the null of the first length
  - Move the seat to about 2.81 m from the front wall (the 38% rule). Never boost this null.
```

At 23.2 and 69.6 Hz the listener has 0.00. The subwoofer has 1.00, so it works as hard as it can, for somebody else. At the same time the even modes
at 46.4 and 92.8 Hz are at full level. One note is gone, the next one booms, and the equalizer gets the blame.

You will notice the hole at 69.6 Hz sooner than the one at 23.2 Hz, because many subwoofers and most music have little to offer that low.

**Move the seat to 38% of the length**, here 2.81 m from the front wall:

```sh
python3 examples/room-modes/plan_room_modes.py --preset half-length-bench-null-fail --listener-x-frac 0.38 | grep -E '^OVERALL|^  \([0-9],0,0\)|LISTENER_'
```

```text
OVERALL STATUS: PASS
  (1,0,0)   length        23.2   0.37       1.00 loud
  (2,0,0)   length        46.4   0.73 loud  1.00 loud
  (3,0,0)   length        69.6   0.91 loud  1.00 loud
  (4,0,0)   length        92.8   0.06 null  1.00 loud
  [PASS] LISTENER_POSITION: Along the length and the width the listener is outside the centre null
```

The 69.6 Hz mode is back at 0.91. **It is a compromise and no magic spot:** now the fourth mode is in a null. No seat is free of all nulls, and
38% is a rule of thumb that keeps clear of the lowest ones.

- **Cannot move the bench?** Move your chair. The planner only fails from 47 to 53%, but just outside the null is still weak.
- **The same across the width.** The usual stereo seat is on the center line, in the null of the first width mode. That is only a `WARN`: symmetry
  is worth something, and you can accept the null or move a little to the side.
- **Moving the subwoofer does not repair this one.** As long as your ears are in the null of a mode, they do not hear it, wherever the subwoofer is.
- **A second subwoofer evens out the rest.** It helps by not driving the even modes so hard, and not by filling the null of an odd one.

Is it a wall reflection instead? Move the **speaker** by 0.1 to 0.2 m: a boundary null moves with it, a room mode keeps its frequency. See the
[SBIR and workbench reflection guide](sbir-and-workbench-reflection-guide.md).

## Winter and summer

Sound is slower in cold air, and every mode moves with it, all by the same percentage:

```text
c = 331.3 * sqrt(1 + T / 273.15)      in m/s, with T in °C
```

The first length mode of the 6 m garage, from deep winter to a hot summer day:

```sh
for t in -10 0 20 40; do
  echo "$t C: $(python3 examples/room-modes/plan_room_modes.py --preset square-two-bay-concrete-fail --temperature-c $t | grep -E '^  \(1,0,0\)')"
done
```

```text
-10 C:   (1,0,0)   length        27.1   0.37       1.00 loud
0 C:   (1,0,0)   length        27.6   0.37       1.00 loud
20 C:   (1,0,0)   length        28.6   0.37       1.00 loud
40 C:   (1,0,0)   length        29.6   0.37       1.00 loud
```

Two presets put the good shop into the cold and the heat:

```sh
python3 examples/room-modes/plan_room_modes.py --preset cold-winter-shop-warn | sed -n '/^OVERALL/p;/Speed of sound/p;/^Axial/,/^$/p;/^Checks/,/^$/p'
```

```text
OVERALL STATUS: WARN
  Speed of sound      325.2 m/s at -10 C
Axial modes up to 98.72 Hz, with the pressure from 0 (null) to 1 (at a wall):
  mode      dimension       Hz   listener   subwoofer
  (1,0,0)   length        22.0   0.37       1.00 loud
  (0,1,0)   width         31.3   0.25 null  0.71 loud
  (2,0,0)   length        43.9   0.73 loud  1.00 loud
  (0,0,1)   height        50.8   0.38       1.00 loud
  (0,2,0)   width         62.5   0.88 loud  0.00 null
  (3,0,0)   length        65.9   0.91 loud  1.00 loud
  (4,0,0)   length        87.9   0.06 null  1.00 loud
  (0,3,0)   width         93.8   0.69       0.71 loud

Checks:
  [PASS] AXIAL_SPREAD: No axial modes of different dimensions are within 5% of each other.
  [WARN] BONELLO: The mode count falls from one 1/3-octave band to the next at 24.8 Hz.
  [PASS] PROPORTIONS: 1 : 1.62 : 2.31 is inside the approximate Bolt area.
  [WARN] TEMPERATURE_SHIFT: At -10 C every mode is 5.3% lower than at 20 C.
  [PASS] LISTENER_POSITION: Along the length and the width the listener is outside the centre null
    and away from the walls.
  [PASS] SUB_POSITION: The subwoofer is not in a corner.
```

```sh
python3 examples/room-modes/plan_room_modes.py --preset hot-summer-shop-warn | sed -n '/^OVERALL/p;/Speed of sound/p;/^Axial/,/^$/p;/^Checks/,/^$/p'
```

```text
OVERALL STATUS: WARN
  Speed of sound      354.7 m/s at 40 C
Axial modes up to 98.72 Hz, with the pressure from 0 (null) to 1 (at a wall):
  mode      dimension       Hz   listener   subwoofer
  (1,0,0)   length        24.0   0.37       1.00 loud
  (0,1,0)   width         34.1   0.25 null  0.71 loud
  (2,0,0)   length        47.9   0.73 loud  1.00 loud
  (0,0,1)   height        55.4   0.38       1.00 loud
  (0,2,0)   width         68.2   0.88 loud  0.00 null
  (3,0,0)   length        71.9   0.91 loud  1.00 loud
  (4,0,0)   length        95.9   0.06 null  1.00 loud

Checks:
  [PASS] AXIAL_SPREAD: No axial modes of different dimensions are within 5% of each other.
  [PASS] BONELLO: The mode count never falls from one 1/3-octave band to the next.
  [PASS] PROPORTIONS: 1 : 1.62 : 2.31 is inside the approximate Bolt area.
  [WARN] TEMPERATURE_SHIFT: At 40 C every mode is 3.4% higher than at 20 C.
  [PASS] LISTENER_POSITION: Along the length and the width the listener is outside the centre null
    and away from the walls.
  [PASS] SUB_POSITION: The subwoofer is not in a corner.
```

| Third length mode of the shop, (3,0,0) | Frequency | Against 20 °C |
|---|---|---|
| Winter, -10 °C | 65.9 Hz | -5.3% |
| Mild, 20 °C | 69.6 Hz | |
| Summer, 40 °C | 71.9 Hz | +3.4% |

**That is enough to miss a narrow cut.** A filter at 69.6 Hz with Q 8 and -3 dB takes only about 1.7 dB off a peak that has moved to 65.9 Hz. The rest of
the cut lands on notes that did not need it.

- **Measure at the temperature at which you listen**, after the heater has run for a while.
- **Keep two sets of cuts** if you use the garage at both extremes, or fewer and wider cuts that fit both.
- **The nulls do not move.** Their place depends on the dimensions only. A bad seat is bad all year.
- **The planner warns from a shift of 3%**, which is below about 3 °C and above about 37 °C.

The extra Bonello warning in winter comes from the edges of the bands: a mode slipped from one 1/3-octave band into the next. The garage did not
get worse.

## Peaks are cut, nulls are moved

| | Peak | Null |
|---|---|---|
| What happens | The room stores energy and adds it to the note | At this place the mode has no pressure, or waves cancel |
| A cut | **Helps**, and saves headroom. The boom gets quieter | Makes the hole deeper |
| A boost | Makes the boom worse | **Does not fill it.** It costs headroom and is loud everywhere else |
| What repairs it | Placement, absorption, then a cut | Moving the seat or the subwoofer, or more than one subwoofer |

**Why a cut works on a peak.** At low frequencies a mode behaves much like a resonance filter, so a filter of the opposite shape takes off level and
ringing, at this seat. At another seat the same mode may be a null, and there the cut only takes something away. So cut little, and check a
second seat.

**Why a boost fails on a null.** In a perfect null, four times the power is four times nothing. The amplifier, the voice coil and the neighbor get
the whole boost: +6 dB takes 4 times the power, and +10 dB 10 times. More in
[why you never boost a null](sbir-and-workbench-reflection-guide.md#why-you-never-boost-a-null).

**Garage Audio's equalizer only cuts.** The [safety invariants](safety-invariants.md#limiter-headroom-and-cuts) say where that is enforced. The planner
has the same rule: it refuses to print a filter with a gain above 0 dB.

### The candidate cuts

The planner prints its cuts as CamillaDSP filters. From the 3-car garage, the whole block:

```sh
python3 examples/room-modes/plan_room_modes.py --preset three-car-garage-warn | sed -n '/^Candidate/,/^Not judged/{/^Not judged/!p;}'
```

```text
Candidate CamillaDSP cuts (cut-only, not applied):
# CANDIDATE ONLY: advice, not applied and not measured. Strictly cut-only, never boost a null.
# Predicted for 20 C. Measure first, and keep only the cuts where there is a real peak.
filters:
  room_mode_cut_1:
    # (2,0,0): seat and subwoofer are both near an antinode
    type: Biquad
    parameters:
      type: Peaking
      freq: 38.1
      q: 8.0
      gain: -3.0
  room_mode_cut_2:
    # (0,0,1), (3,0,0): close axial modes of different dimensions
    type: Biquad
    parameters:
      type: Peaking
      freq: 57.2
      q: 8.0
      gain: -4.5
  room_mode_cut_3:
    # (5,0,0): seat and subwoofer are both near an antinode
    type: Biquad
    parameters:
      type: Peaking
      freq: 95.3
      q: 8.0
      gain: -3.0
  room_mode_cut_4:
    # (0,0,2), (6,0,0): close axial modes of different dimensions
    type: Biquad
    parameters:
      type: Peaking
      freq: 114.4
      q: 8.0
      gain: -4.5
  room_mode_cut_5:
    # (0,5,0), (7,0,0): close axial modes of different dimensions
    type: Biquad
    parameters:
      type: Peaking
      freq: 132.7
      q: 8.0
      gain: -4.5

No cut for:
  - (4,0,0) and (0,3,0) near 76.3 Hz: too many of these modes are in a null of the seat or the
    subwoofer for a peak
```

- **When there is a cut:** at least two close modes of different dimensions that are not in a null, or one mode that is `loud` at the seat and at the
  subwoofer.
- **How deep:** -3 dB for one mode, -4.5 dB for two, -6 dB for three or more. Fixed steps, and no measurement.
- **How wide:** a mode is about 2.2 / RT60 wide, so Q is frequency x RT60 / 2.2, kept between 3 and 8.
- **At most five**, from 20 to 200 Hz.
- **`No cut for`** names the places where modes meet, but the seat or the subwoofer is in a null of too many of them.

**Nothing applies them, and you should not paste them blindly.** This is a `filters` section and no complete configuration: it has no pipeline,
crossover or limiter. The way to a real cut:

1. **Measure at the seat**, at a moderate level: [measurement walkthrough](measurement-walkthrough.md).
2. **Look for a peak within a few percent of the candidate.** No peak, no cut.
3. **Use the measured frequency**, width and height, not the predicted ones.
4. **Lint the configuration** with the [DSP linter](../dsp-linter.md) before it goes anywhere near an amplifier.
5. **Measure again, at two seats.** Keep the cut only if it helps: [measure, improve, verify](measure-improve-verify.md).

## The formulas and where they come from

The planner has no acoustics of its own where the repository already had them. The first group is standard textbook material:

| Formula | Origin | In the code |
|---|---|---|
| Mode: `f = c/2 * sqrt((nx/L)^2 + (ny/W)^2 + (nz/H)^2)` | **Textbook:** eigenfrequencies of a rectangular room with rigid walls, the Rayleigh equation | `room_acoustics.analyze_room_modes` |
| Axial mode: `f = n * c / (2 * dimension)` | The same formula with two of the three indices at 0 | The same function |
| Schroeder frequency: `f_s = 2000 * sqrt(RT60 / V)`, in s and m³ | **Textbook:** M. R. Schroeder | `room_acoustics`; the planner repeats it to set its limit |
| Bonello: the number of modes per 1/3 octave must not fall | **Textbook:** O. J. Bonello's density criterion. Only this first condition is checked | `room_acoustics` |
| Bolt area for the proportions | After R. H. Bolt. An **approximated** outline and not his figure | `room_acoustics` |

The second group is reused from other advisors of this project, or belongs to the planner:

| Rule | Where it comes from |
|---|---|
| Speed of sound: `c = 331.3 * sqrt(1 + T / 273.15)` | The usual approximation for dry air, from `sbir_reflection_advisor.speed_of_sound` |
| Center null from 47 to 53%, 0.5 m from a wall, seat at 38% | Constants of `placement_advisor`. Rules of thumb, not physical limits |
| "Close" means within 5% | `room_acoustics`. A rule of thumb |
| Pressure at a place: `abs(cos(n * pi * x))`, with x from 0 to 1 | **Textbook** shape of an axial mode, calculated in the planner |
| FAIL and WARN, the 3% for temperature, the corner | The planner |
| Width, depth and choice of the cuts | The planner. `2.2 / RT60` is the textbook bandwidth of a resonance; the depths are fixed steps |

The code is in [`room_acoustics.py`](../../garage_audio/room_acoustics.py),
[`sbir_reflection_advisor.py`](../../garage_audio/sbir_reflection_advisor.py) and
[`placement_advisor.py`](../../garage_audio/placement_advisor.py). More background: [room acoustics](../room-acoustics.md#the-physics).

**By hand,** for the 6 m garage at 20 °C: c = 331.3 x sqrt(1 + 20 / 273.15) = 343.2 m/s. The first length mode is 343.2 / (2 x 6) = 28.6 Hz, and the
first height mode 343.2 / (2 x 3) = 57.2 Hz. With 108 m³ and an RT60 of 1.2 s, the Schroeder frequency is 2000 x sqrt(1.2 / 108) = 210.8 Hz.

`garage-audio room-modes` calculates with a fixed 343 m/s unless you give it another speed, so its values can differ slightly from the planner's.

### PASS, WARN and FAIL

| Status | When |
|---|---|
| `FAIL` | A length and a width mode, both of the 1st or 2nd order, within 5% of each other |
| `FAIL` | The listener at 47 to 53% of the **length** |
| `WARN` | Any other two axial modes of different dimensions within 5% |
| `WARN` | The mode count falls from one 1/3-octave band to the next |
| `WARN` | Proportions outside the approximate Bolt area |
| `WARN` | Temperature shift of 3% or more against 20 °C |
| `WARN` | The listener at 47 to 53% of the **width**, or less than 0.5 m from a wall |
| `WARN` | The subwoofer in a corner |
| `PASS` | Everything else |

The worst finding decides. Only modes up to the Schroeder frequency are judged.

## All ten presets

Every status and exit code in this table is from a run of the preset on its own:

| Preset | Room (L x W x H) | Status | Exit code | What it shows |
|---|---|---|---|---|
| `two-and-half-bay-insulated-pass` | 7.4 x 5.2 x 3.2 m | PASS | 0 | Well-proportioned, insulated 2.5-bay shop with the seat at 38% of the length |
| `tall-workshop-side-sub-pass` | 7.6 x 5.4 x 3.4 m | PASS | 0 | Slightly larger and taller workshop with the subwoofer at the side wall |
| `square-two-bay-concrete-fail` | 6 x 6 x 3 m | FAIL | 1 | Bare square 2-bay concrete garage: length, width and height modes all coincide |
| `double-length-bay-fail` | 8 x 4 x 2.7 m | FAIL | 1 | Bay twice as long as wide: every second length mode meets a width mode |
| `half-length-bench-null-fail` | 7.4 x 5.2 x 3.2 m | FAIL | 1 | The good 2.5-bay shop with the workbench seat in the middle of the length |
| `cold-winter-shop-warn` | 7.4 x 5.2 x 3.2 m | WARN | 0 | The good 2.5-bay shop in winter at -10 C: every mode is lower than in the measurement at 20 C |
| `hot-summer-shop-warn` | 7.4 x 5.2 x 3.2 m | WARN | 0 | The good 2.5-bay shop on a hot day at 40 C: every mode is higher |
| `narrow-tandem-bay-warn` | 9.5 x 3.2 x 2.6 m | WARN | 0 | Narrow 1-car tandem bay: long and thin, with close axial modes |
| `three-car-garage-warn` | 9 x 6.5 x 3 m | WARN | 0 | Wide 3-car garage with a ceiling that is low for its size |
| `corner-sub-shop-warn` | 7.4 x 5.2 x 3.2 m | WARN | 0 | The good 2.5-bay shop with the subwoofer in the front left corner |

**`WARN` exits with 0.** A script that has to stop on warnings must read `status` in the JSON.

`--all` plans every preset and exits with the worst code. The end of its output:

```sh
python3 examples/room-modes/plan_room_modes.py --all | sed -n '/^All presets/,$p'
```

```text
All presets:
  [PASS] two-and-half-bay-insulated-pass
  [PASS] tall-workshop-side-sub-pass
  [FAIL] square-two-bay-concrete-fail
  [FAIL] double-length-bay-fail
  [FAIL] half-length-bench-null-fail
  [WARN] cold-winter-shop-warn
  [WARN] hot-summer-shop-warn
  [WARN] narrow-tandem-bay-warn
  [WARN] three-car-garage-warn
  [WARN] corner-sub-shop-warn

WORST STATUS: FAIL
```

`--all` itself exits with 1 here, because three presets are meant to fail.

## Plan your own garage

You need a tape measure and a thermometer:

1. **Length** from the wall behind the speakers to the opposite wall, then **width** and **height**: `--length-m`, `--width-m`, `--height-m`. One foot is
   0.3048 m.
2. **Seat:** distance of your ears from the wall behind the speakers, **divided by the length**: `--listener-x-frac`. From the left wall, divided by the
   width: `--listener-y-frac`. Ear height in meters: `--listener-z-m`.
3. **Subwoofer** in the same way: `--sub-x-frac` and `--sub-y-frac`.
4. **Air temperature:** `--temperature-c`.
5. **RT60:** `--rt60-s`. A guess is fine to start with; [room decay](../room-decay.md#estimate-from-the-room-dimensions) has an estimate.

```text
              front wall, behind the speakers: x = 0
             +------------------------------------+
             |                                    |
 left wall   |   x: fraction of the LENGTH, down  |   right wall
 y = 0       |   y: fraction of the WIDTH, across |   y = 1
             |                                    |
             +------------------------------------+
              rear wall: x = 1
```

> **Careful:** the [placement advisor](../placement-advisor.md#coordinates) names its axes the other way around, and in meters: there `x_m` runs along the
> width and `y_m` along the length.

A garage of 7 x 5 x 2.8 m at -5 °C, with nothing else known:

```sh
python3 examples/room-modes/plan_room_modes.py --length-m 7 --width-m 5 --height-m 2.8 --temperature-c -5 | sed -n '/^Preset/p;/^OVERALL/p;/^Checks/,/^$/p;/^Not judged/,/^Safety/{/^Safety/!p;}'
```

```text
Preset: none, only the values given by options
OVERALL STATUS: WARN
Checks:
  [WARN] CLOSE_AXIAL_MODES: Axial modes of different dimensions are within 5%: (4,0,0) and (0,3,0)
    at 93.8 and 98.5 Hz, (0,0,2) and (5,0,0) at 117.2 Hz.
  [PASS] BONELLO: The mode count never falls from one 1/3-octave band to the next.
  [WARN] PROPORTIONS: 1 : 1.79 : 2.50 is outside the approximate Bolt area.
  [WARN] TEMPERATURE_SHIFT: At -5 C every mode is 4.4% lower than at 20 C.

Not judged:
  - --listener-x-frac: listener along the length
  - --listener-y-frac: listener along the width
  - --sub-x-frac: subwoofer along the length
  - --sub-y-frac: subwoofer along the width

Assumptions:
  - The room is a rigid, empty box. Open doors, vehicles, shelves and light walls shift and damp
    modes.
  - --rt60-s was not given: 0.5 s
```

**What you leave out is `Not judged`**, and never counts as passed. Now with a seat 2.7 m from the front wall, which is 2.7 / 7 = 0.386, and a
subwoofer a quarter along the front wall:

```sh
python3 examples/room-modes/plan_room_modes.py --length-m 7 --width-m 5 --height-m 2.8 --temperature-c -5 --rt60-s 0.6 --listener-x-frac 0.386 --listener-y-frac 0.42 --sub-x-frac 0 --sub-y-frac 0.25 | sed -n '/^OVERALL/p;/^Axial/,/^$/p;/^Checks/,/^$/p'
```

```text
OVERALL STATUS: WARN
Axial modes up to 156.49 Hz, with the pressure from 0 (null) to 1 (at a wall):
  mode      dimension       Hz   listener   subwoofer
  (1,0,0)   length        23.4   0.35       1.00 loud
  (0,1,0)   width         32.8   0.25 null  0.71 loud
  (2,0,0)   length        46.9   0.75 loud  1.00 loud
  (0,0,1)   height        58.6   0.22 null  1.00 loud
  (0,2,0)   width         65.7   0.88 loud  0.00 null
  (3,0,0)   length        70.3   0.88 loud  1.00 loud
  (4,0,0)   length        93.8   0.14 null  1.00 loud
  (0,3,0)   width         98.5   0.69       0.71 loud
  (0,0,2)   height       117.2   0.90 loud  1.00 loud
  (5,0,0)   length       117.2   0.98 loud  1.00 loud
  (0,4,0)   width        131.3   0.54       1.00 loud
  (6,0,0)   length       140.7   0.55       1.00 loud

Checks:
  [WARN] CLOSE_AXIAL_MODES: Axial modes of different dimensions are within 5%: (4,0,0) and (0,3,0)
    at 93.8 and 98.5 Hz, (0,0,2) and (5,0,0) at 117.2 Hz.
  [PASS] BONELLO: The mode count never falls from one 1/3-octave band to the next.
  [WARN] PROPORTIONS: 1 : 1.79 : 2.50 is outside the approximate Bolt area.
  [WARN] TEMPERATURE_SHIFT: At -5 C every mode is 4.4% lower than at 20 C.
  [PASS] LISTENER_POSITION: Along the length and the width the listener is outside the centre null
    and away from the walls.
  [PASS] SUB_POSITION: The subwoofer is not in a corner.
```

### How the planner puts its inputs together

| You give | What is judged |
|---|---|
| Nothing | The preset `two-and-half-bay-insulated-pass` |
| `--preset` alone | That preset |
| `--preset` and values | The preset, with each value you give replaced |
| Only values | **Only these values.** Length, width and height are required |
| `--all` | Every preset; the worst status decides |

`--max-freq-hz` changes how many modes are listed, and never the verdict.

### Invalid input

A mistake gives one line on stderr that starts with `error:`, and exit status 2. The most common one is a percentage or meters instead of a
fraction:

```sh
python3 examples/room-modes/plan_room_modes.py --preset square-two-bay-concrete-fail --listener-x-frac 38; echo "exit status: $?"
```

```text
error: argument --listener-x-frac: '38' is not from 0 to 1 of the length
exit status: 2
```

One value without a preset switches the default preset off, so the room is missing:

```sh
python3 examples/room-modes/plan_room_modes.py --listener-x-frac 0.4; echo "exit status: $?"
```

```text
error: --length-m, --width-m, --height-m: required, unless a preset is given
exit status: 2
```

`--all` and `--list-presets` refuse values instead of ignoring them:

```sh
python3 examples/room-modes/plan_room_modes.py --all --length-m 7; echo "exit status: $?"
```

```text
error: --length-m: cannot be combined with --all
exit status: 2
```

### JSON for scripts

`--json` has everything the text has, and all modes. The first lines, as an excerpt:

```sh
python3 examples/room-modes/plan_room_modes.py --preset square-two-bay-concrete-fail --json | sed -n '1,28p'
```

```text
{
  "schema_version": 1,
  "kind": "room_mode_plan",
  "read_only": true,
  "applied": false,
  "live_sound_changed": false,
  "status": "FAIL",
  "exit_code": 1,
  "preset": "square-two-bay-concrete-fail",
  "preset_description": "bare square 2-bay concrete garage: length, width and height modes all coincide",
  "overrides": {},
  "inputs": {
    "length_m": 6.0,
    "width_m": 6.0,
    "height_m": 3.0,
    "rt60_s": 1.2,
    "temperature_c": 20.0,
    "listener_x_frac": 0.38,
    "listener_y_frac": 0.42,
    "listener_z_m": 1.2,
    "sub_x_frac": 0.0,
    "sub_y_frac": 0.0,
    "sub_z_frac": 0.0
  },
  "speed_of_sound_mps": 343.21,
  "mode_shift_vs_20c_pct": 0.0,
  "volume_m3": 108.0,
  "schroeder_hz": 210.82,
```

One finding, one cluster and one cut from the same plan:

```sh
python3 examples/room-modes/plan_room_modes.py --preset square-two-bay-concrete-fail --json | python3 -c 'import json, sys; plan = json.load(sys.stdin); print(json.dumps({key: plan[key][0] for key in ("findings", "axial_clusters", "cut_candidates")}, indent=2))'
```

```text
{
  "findings": {
    "severity": "FAIL",
    "code": "FLOOR_PLAN_COINCIDENCE",
    "message": "Low length and width modes coincide: (0,1,0) and (1,0,0) at 28.6 Hz, (0,2,0) and (2,0,0) at 57.2 Hz. Expect one strong boom and deep nulls.",
    "recommendation": "Change the proportions with a partition or a deep bass trap wall, or use two subwoofers at the midpoints of opposite walls, and add bass absorption."
  },
  "axial_clusters": {
    "modes": [
      "(0,1,0)",
      "(1,0,0)"
    ],
    "axes": [
      "width",
      "length"
    ],
    "frequencies_hz": [
      28.6,
      28.6
    ],
    "difference_pct": 0.0,
    "coincident": true
  },
  "cut_candidates": {
    "type": "Peaking",
    "freq_hz": 57.2,
    "q": 8.0,
    "gain_db": -6.0,
    "modes": [
      "(0,0,1)",
      "(0,2,0)",
      "(2,0,0)"
    ],
    "reason": "close axial modes of different dimensions"
  }
}
```

- **`applied` is always `false`.** The planner has no way to apply anything.
- **`camilladsp_yaml`** has the filters as text, the same as in the text output.
- **Errors are not JSON.** They are one line on stderr with exit status 2, also with `--json`.

## Troubleshooting and FAQ

| What you hear or see | Probable cause | Try this |
|---|---|---|
| One note booms everywhere | Coinciding modes | [The square garage](#use-case-the-square-2-car-garage) |
| Bass at the wall, none at the bench | Seat in a null | [Move the seat](#why-bass-disappears-at-the-center-workbench) |
| The cuts worked in summer and not now | Modes moved with the temperature | [Winter and summer](#winter-and-summer) |
| The dip moves with the speaker | A boundary null and no mode | [SBIR guide](sbir-and-workbench-reflection-guide.md) |
| A hole right at the crossover | Phase between subwoofer and speakers | [Phase and crossover alignment](phase-and-crossover-alignment-guide.md) |
| A rattle on one note | A door, a shelf or a tool that resonates | [Stop the garage door from rattling](multi-sub-walkthrough.md#7-stop-the-garage-door-from-rattling) |

**The planner says 57 Hz, and I measure 54. Is it wrong?** Its box is. A door, light walls and a real floor plan move modes by a few percent. The
microphone is right.

**Is `FAIL` the end of my garage?** No. It says that placement and absorption matter more than usual.

**Will foam help?** Thin foam does nothing at 57 Hz, where a quarter of a wave is 1.5 m long. Bass absorption is thick, or tuned:
[one stubborn mode](room-treatment-and-diffuser-guide.md#one-stubborn-mode-a-tuned-trap).

## Model & Planner Limits

The planner is a calculator with clear rules. It knows the values that you type in and nothing else:

- **Nothing was measured.** The presets are made up, and all frequencies are calculated.
- **The room is a rectangular, empty box with rigid walls.** An L-shape, a pitched roof, a loft or a bay open to the next room has other modes, and the
  formula does not know them.
- **A garage door is no rigid wall.** Open, it lets most of the bass out, and the length modes largely fall apart. A closed sectional door is a set of
  thin panels that give way and rattle, so its modes are weaker and a little elsewhere. Plan and measure with the door as you use it.
- **Light walls give way too.** Drywall on studs and sheet metal absorb bass and shift modes. Concrete and block come closest to the model.
- **Tool chests, shelves and vehicles break the symmetry.** They shift modes, split pairs that should coincide, and move nulls. Measure with the car
  in or out, whichever is normal for you.
- **RT60 is an estimate**, and one number for all frequencies. In the bass the real decay is often quite different. The Schroeder frequency and the
  Q of every cut depend on it. The Schroeder frequency is a gradual transition and no border.
- **Positions are fractions of the dimensions**, for one seat and one subwoofer. A seat measured carelessly gives a neat and wrong pressure. An
  ear or a cone is also not a point.
- **Seat pressures are for axial modes only.** Tangential and oblique modes are listed, but get no pressure and no cut.
- **The planner does not predict a level.** Not how many dB a peak has, and not how deep a null is. A real null is never exactly 0.00.
- **One temperature for the whole garage.** Warm air under the ceiling and a cold floor are not in the model, nor is humidity.
- **The cuts are candidates.** They say where to look with a microphone, and not what to set.
- **5%, 47 to 53%, 0.5 m and 38% are lines drawn by hand.** Nothing changes suddenly there. A seat at 46% passes and
  still hears little of the first length mode.
- **No boundary nulls and no crossover.** For these there are the [SBIR guide](sbir-and-workbench-reflection-guide.md) and the
  [phase guide](phase-and-crossover-alignment-guide.md).
- **It is read-only.** It moves nothing, sets no filter, and cannot see whether your cabinet stands safely.

## Run the tests

```sh
python3 -B -m unittest discover -s examples/room-modes -p 'test_*.py'
```

155 tests, standard library only, with no network and no audio.

## See also

- [Room modes, boundary nulls and placement](../room-acoustics.md): the reference, and `garage-audio room-modes classify` for your measurement
- [Placement advisor](../placement-advisor.md): searches for a position instead of judging one
- [Add a second subwoofer](multi-sub-walkthrough.md): where to put it, how to measure it, how to align it
- [Multi-subwoofer optimizer](../multisub-optimizer.md): the calculation behind it
- [SBIR and workbench reflections](sbir-and-workbench-reflection-guide.md): when the hole comes from a wall or the bench
- [Phase and crossover alignment](phase-and-crossover-alignment-guide.md): when it is at the crossover
- [Room treatment and diffusers](room-treatment-and-diffuser-guide.md) and [DIY acoustic panels](diy-acoustic-panels.md#3-corner-bass-traps): bass traps
- [Room decay](../room-decay.md): RT60 and ringing
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md): before the amplifiers go on again
- [Hearing safety and noise dose](hearing-safety-and-noise-dose-guide.md): how long at which level
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
