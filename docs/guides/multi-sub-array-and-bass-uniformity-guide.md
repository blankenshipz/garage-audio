# Multi-sub array and bass uniformity guide

The kick drum shakes the tool chest and is gone at the workbench. You turn the subwoofer up: the tool chest gets worse, and the bench still has
nothing. This guide shows where to put two or four subwoofers in a 2-car or 3-car garage so that the zones sound more alike, how to align
them, and which limits keep the cones and your ears safe.

> **The one rule: more places, not more boost.** A null is a cancellation and not a lack of power. Another subwoofer in the right place changes
> the pattern. An equalizer cannot.

> **Status:** the presets are **illustrative, made-up examples**, and every number is **calculated** for an empty rectangular room. **Nothing on
> this page was measured, played on speakers or loaded into CamillaDSP.** Only a microphone at every zone has the last word.

| You want to | Go to |
|---|---|
| Avoid an accident | [Safety first](#safety-first) |
| Pick the right one of two scripts | [Two tools, two jobs](#two-tools-two-jobs) |
| Get a first answer | [Quick start](#quick-start) |
| Know why EQ does not repair a null | [Why a second sub works and a boost does not](#why-a-second-sub-works-and-a-boost-does-not) |
| Choose between corners, midpoints and four subs | [The six topologies](#the-six-topologies) |
| Place subs in a 2-car garage | [Build: the 2-car garage](#build-the-2-car-garage) |
| Place subs in a 3-car garage | [Build: the 3-car garage](#build-the-3-car-garage) |
| Decide about delays | [The delay dilemma](#the-delay-dilemma) |
| Measure, align and cut | [Measure and align, step by step](#measure-and-align-step-by-step) |
| Look up a limit | [The hard safety bounds](#the-hard-safety-bounds) |
| Get filters for CamillaDSP | [The CamillaDSP snippet](#the-camilladsp-snippet) |
| See every preset | [All ten presets](#all-ten-presets) |
| Enter your own garage | [Plan your own garage](#plan-your-own-garage) |
| Look up a symptom | [Troubleshooting and FAQ](#troubleshooting-and-faq) |
| Know what the numbers leave out | [Planner Limits](#planner-limits) |

Files: [`plan_multi_sub.py`](../../examples/multi-sub/plan_multi_sub.py), standard library only, and
[its tests](../../examples/multi-sub/test_multi_sub.py). The script plays nothing, writes nothing, uses no network and changes no setting.

## The short version

1. **Start with two equal subs at the midpoints of the two side walls**, on the floor, with the same signal and normal polarity.
2. **No room for that?** Try diagonal corners. Two subs side by side are louder, and not more even.
3. **Four corners buy output more than evenness.** In this model they are no more even than two good places.
4. **Do not reach for delays first.** Different delays per sub can undo the very cancellation that you bought the second sub for.
5. **Every ported sub needs its subsonic high-pass before its first test tone.**
6. **Cut the peaks that are left, after a measurement. Never boost a null.** Move a sub or a seat.
7. **Measure every sub at every zone.** The planner says where to start and not what you will hear.

## Safety first

- **Turn the amplifiers off** before you move a sub or touch a speaker cable. Follow the
  [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) before they go on again.
- **Do not lift a subwoofer alone**, and do not carry one over cables.
- **Keep subs and cables clear** of the driving path, the lift and its arms, the garage door with its tracks and springs, heaters, vents and the
  electrical panel. A midpoint that blocks an exit is not a midpoint you can use.
- **Protect ported subs first.** Below its tuning a port no longer holds the cone. See
  [why a ported sub unloads](subwoofer-enclosure-and-subsonic-protection.md#why-a-ported-sub-unloads).
- **Start low after every change.** A corner or a second sub can be much louder at the same knob position. Several decibels more bass can also be
  too much for the hearing of the person who stands next to a sub: see the [hearing safety guide](hearing-safety-and-noise-dose-guide.md).
- **Stop music while somebody works under a lift or runs a loud machine.** They have to hear a warning.

## Two tools, two jobs

Two scripts live in `examples/multi-sub`, and they answer different questions:

| | `plan_multi_sub.py`, this guide | [`optimize_garage_subs.py`](../../examples/multi-sub/optimize_garage_subs.py) |
|---|---|---|
| Question | **Where** could the subs go? | **How** do I set the subs that stand there? |
| Input | Room size, zones, topology | A response with level and phase for every sub at every seat |
| Method | Axial modes and geometry | Search over delay, polarity and trim, then shared cuts |
| Delays | Arrival at one main zone, from distances | Whatever makes the measured seats most alike |
| Longest delay | Warns above 20 ms, the most that Garage Audio stores | 25 ms |
| Ported high-pass | Fails below 0.75 x the port tuning or below 18 Hz | Sets 0.7 x the port tuning |
| Use it | Before you carry anything | After you have measured |
| Guide | You are here | [Add a second subwoofer](multi-sub-walkthrough.md) |

**The two subsonic rules do not agree, so take the stricter one.** For a port tuned to 28 Hz the optimizer sets 19.6 Hz. This planner refuses that:

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset two-bay-four-corners-ported-pass --subsonic-hz 19.6 | sed -n '/^Findings/,$p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Findings:
  [FAIL] SUBSONIC_LOW: The subsonic high-pass at 19.6 Hz is below 21 Hz, the higher of 0.75 times the port
      tuning of 28 Hz and 18 Hz.
      -> Set it to 21 Hz or a little more before the subs get any power: below its tuning, a port no longer
         holds the cone.

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: FAIL
exit status: 1
```

The [walkthrough](multi-sub-walkthrough.md#6-protect-ported-subs) recommends 22.4 Hz for this port, which satisfies both.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root, in `bash`. There is nothing to install. Where a command ends in `sed` or `grep`, the
output below it is an excerpt; every line shown is as printed. `${PIPESTATUS[0]}` is the exit status of the planner and not of `sed`.

Without options, the planner judges its default preset, a 2-bay garage with a sealed sub at the middle of each side wall:

```sh
python3 examples/multi-sub/plan_multi_sub.py; echo "exit status: $?"
```

```text
Multi-subwoofer plan

Preset: two-bay-side-midpoints-pass
  A 2-bay garage with two sealed subs at the midpoints of the side walls.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.
Room: 24 x 22 x 9 ft (length x width x height)
Topology: opposing-midpoints, 2 subs
Protection: sealed, subsonic high-pass none, limiter -1 dBFS, play cap 180 min

Axial modes (drive for the same signal at every sub, and with the delays below):
  Mode            Hz   Drive  Delayed  Result
  length 1      23.4    0.00     0.00  cancelled
  length 2      46.9    1.00     1.00  driven
  length 3      70.3    0.00     0.00  cancelled
  width 1       25.6    0.00     0.00  cancelled
  width 2       51.1    1.00     1.00  driven
  width 3       76.7    0.00     0.00  cancelled
  height 1      62.5    1.00     1.00  driven
  height 2     125.0    1.00     1.00  driven (above 120 Hz, not in the index)
  height 3     187.6    1.00     1.00  driven (above 120 Hz, not in the index)
  Tangential mode (1,1,0), not in the index: drive 0.00

Zones (level index, an estimate and not SPL):
  Zone                       Length  Width  Index dB  To mean
  workbench *                  0.45   0.50      6.65    +1.47
  lift bay                     0.60   0.35      5.45    +0.28
  tool chest                   0.70   0.80      3.42    -1.75
  * main zone, the reference of the delays
  Seat to seat: 0.70 dB (modal standard deviation): good
  With the delays: 0.70 dB: good
  This figure ranks topologies. The real differences are several times as large.

Subs:
  Sub   Position               Distance ft  Delay ms  Polarity
  sub1  left wall midpoint            12.1      0.00  normal
  sub2  right wall midpoint           12.1      0.00  normal
  Polarity check: ok. Normal at every sub. With one of 2 inverted, only 0% of the even bass below the first
    mode is left, and the cancelled odd modes are driven again.
  DSP send: shared-mono. The arrivals at the main zone differ by 0.00 ms, at most 1 ms.
  Mains: With the delays, every sub arrives at workbench like one at 12.1 ft. Mains that are nearer need
    (that distance - theirs) / 1.125 ms of delay; if they are farther, delay every sub by the difference
    instead. No delay is negative.
  Array gain: about +3 dB over one sub, distributed. Side by side it would be +6 dB, with no cancellation.
  Walls: each sub is at 2 surfaces, floor included, for up to +12 dB over free space.

Candidate EQ (cuts only, measure first):
  46.9 Hz  -3.0 dB  Q 4  (length mode 2)
  51.1 Hz  -3.0 dB  Q 4  (width mode 2)

Findings:
  none

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: PASS
exit status: 0
```

How to read it:

| Part | Meaning |
|---|---|
| `Drive` | How strongly the subs excite the mode, from 0 to 1. At most 0.1 is `cancelled`, below 0.7 `reduced`, the rest `driven` |
| `Delayed` | The same, with the delays from the table `Subs` |
| `Length`, `Width` | The place of a zone as a share: 0 is the front or left wall, 1 the rear or right wall |
| `Index dB` | A level estimate for this zone. **Not SPL**, and not the figure to judge a topology by |
| `Seat to seat` | The figure that ranks: up to 0.75 dB is `good`, up to 1.25 dB `fair`, above that `poor` |
| `Candidate EQ` | Where to look for a peak with the microphone. Always a cut |

**Why not simply compare the `Index dB` column?** It adds up all modes, so a null of one mode can hide behind the peak of another. The seat-to-seat
figure looks at each mode alone.

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. A `WARN` still needs your attention |
| 1 | `FAIL`: a safety bound is broken |
| 2 | Invalid input: one line on standard error, nothing on standard output |

## Why a second sub works and a boost does not

Between two walls, bass at certain frequencies stands still instead of passing by. This is a
[room mode](room-modes-and-standing-waves-guide.md#what-a-room-mode-is): loud at the walls, silent in its nulls. The first mode of each dimension has its null
exactly in the middle, where many workbenches and lifts are.

**A boost fails, because a null is a cancellation.** Here are the first modes of the 2-bay garage with one sub in a corner:

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset single-corner-bench-null-warn | sed -n '/^Findings/,$p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Findings:
  [WARN] UNEVEN_ZONES: The seat-to-seat figure is 1.50 dB, above 1.25 dB.
      -> Compare other topologies with --compare, or move a zone.
  [WARN] ZONE_NULL: In the null of the first length mode at 23.4 Hz, which this topology drives: workbench.
      -> Do not boost it. Move the zone, or put subs at opposite walls so that the mode cancels.
  [WARN] ZONE_NULL: In the null of the first width mode at 25.6 Hz, which this topology drives: workbench.
      -> Do not boost it. Move the zone, or put subs at opposite walls so that the mode cancels.

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: WARN
exit status: 0
```

At 45 % of the length, the bench gets 0.156 of the pressure that this mode has at the wall. That is 16 dB down. Making up for it would take about **41
times** the power. At 50 % of the width the share is 0, and 41 times nothing is still nothing. What the boost really does:

- **It adds excursion and power.** +6 dB is 4 times the power and twice the cone travel, and at 23 Hz a cone has little travel to spare. The result is
  distortion and heat. See [driver excursion](driver-excursion-and-port-chuffing-guide.md#how-excursion-works).
- **It is loud everywhere else.** The tool chest, the walls and the neighbors get the full boost.
- **It uses up the headroom** below the limiter, which then clamps the peaks.
- **Garage Audio does not offer it.** [The equalizer only cuts](safety-invariants.md#limiter-headroom-and-cuts): the worker refuses a gain above 0 dB.

**A second sub changes the pattern itself.** Opposite walls push an odd mode with opposite signs. With the same signal in two equal subs, the two pushes
cancel, and the mode is hardly excited:

| Mode between two walls | Sub at one wall | Sub at the opposite wall | Both, same signal |
|---|---|---|---|
| 1st, 3rd (odd) | +1 | -1 | 0: **cancelled** |
| 2nd (even) | +1 | +1 | 1: still driven |
| Below the first mode | +1 | +1 | 1: the pressure adds up everywhere |

A sub in the middle of a wall does the same for the odd modes *along* that wall, because it stands in their null and cannot excite them. That is why two
midpoints remove the odd modes of both the length and the width.

**What it does not do.** The null of the first mode is not filled with that mode: the mode is taken away from *everybody*. What remains is shared more evenly, and
often there is less of it at the loud places. The even modes stay. They have nulls of their own, for example the second mode at 25 % and 75 % of a
dimension. Do not put a bench there and expect the second sub to repair it.

More on the choice between a cut, a move and a second sub: [peaks are cut, nulls are moved](room-modes-and-standing-waves-guide.md#peaks-are-cut-nulls-are-moved). A dip that moves when you
move the *speaker* is a [wall reflection](sbir-and-workbench-reflection-guide.md) and not a room mode.

## The six topologies

Seen from above, `S` is a sub. The front wall is at the top, and the length runs downwards:

```text
single-corner        front-corners        opposing-midpoints
S-----------+        S-----------S        +-----------+
|           |        |           |        |           |
|           |        |           |        S           S
|           |        |           |        |           |
+-----------+        +-----------+        +-----------+

diagonal-corners     four-corners         front-back-midpoints
S-----------+        S-----------S        +-----S-----+
|           |        |           |        |           |
|           |        |           |        |           |
|           |        |           |        |           |
+-----------S        S-----------S        +-----S-----+
```

| Topology | Subs | Leaves out | Good for | Watch out for |
|---|---|---|---|---|
| `single-corner` | 1 | Nothing: it drives every mode | The baseline. Most bass from one sub | The least even in this model |
| `front-corners` | 2 | Odd width modes | A garage with a free front wall | The length modes stay, so a bench or lift halfway along the length is still in a null |
| `opposing-midpoints` | 2 | Odd length and width modes | **The first choice**, because the garage door leaves the side walls alone | Side doors, shelves, and the lift posts |
| `diagonal-corners` | 2 | Odd length and width modes, but **not** the tangential mode (1,1,0) | A garage where the side walls are full | One sub is next to the garage door. Distances to the zones are unequal |
| `four-corners` | 4 | Odd length and width modes | Output, and a wish for symmetry | Four cabinets, four cable runs, two of them near the door |
| `front-back-midpoints` | 2 | Odd length and width modes | A side entrance or a solid rear wall | The rear midpoint is often the garage door |

Four subs in the corners, and subs at wall midpoints, are among the arrays that Todd Welti compared in his work on multiple subwoofers. It dealt with rectangular
rooms and a listening area in the middle. A garage with a bench at the wall is a different case, so treat it as a good idea to test and not as a guarantee.

**Subs in the same place are no array.** Side by side, two subs give up to +6 dB, and the pattern of one sub. Distributed, they give about +3 dB and a better
pattern. The planner prints both numbers.

## Build: the 2-car garage

A detached 2-car garage of 24 x 22 ft with a 9 ft ceiling. The front wall is opposite the garage door. The floor plan, measured from the front left
corner:

| Zone | Share of length, width | From the front wall | From the left wall | What happens there |
|---|---|---|---|---|
| Workbench (main zone) | 0.45, 0.50 | 10.8 ft | 11.0 ft | An island bench, close to the null of both first modes |
| Lift bay | 0.60, 0.35 | 14.4 ft | 7.7 ft | Between the posts of a 2-post lift |
| Tool chest | 0.70, 0.80 | 16.8 ft | 17.6 ft | A rolling chest towards the right wall |

All six topologies in this room, side by side:

```sh
python3 examples/multi-sub/plan_multi_sub.py --compare; echo "exit status: $?"
```

```text
Multi-subwoofer topologies side by side

Preset: two-bay-side-midpoints-pass
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.
Room: 24 x 22 x 9 ft (length x width x height)
Protection: sealed, subsonic high-pass none, limiter -1 dBFS, play cap 180 min
Zones: workbench (0.45, 0.5), lift bay (0.6, 0.35), tool chest (0.7, 0.8)

Drive of the axial modes, 0 cancelled to 1 driven. T11 is the tangential mode (1,1,0).
  Topology              Subs    L1    L2    L3    W1    W2    W3   T11  Std dB  Rating Delayed Max ms  Status
  single-corner            1  1.00  1.00  1.00  1.00  1.00  1.00  1.00    1.50  poor      1.50   0.00  WARN
  front-corners            2  1.00  1.00  1.00  0.00  1.00  0.00  0.00    0.92  fair      0.92   0.00  WARN
  opposing-midpoints       2  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.70  good      0.70   0.00  PASS
  diagonal-corners         2  0.00  1.00  0.00  0.00  1.00  0.00  1.00    0.70  good      0.77   1.50  PASS
  four-corners             4  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.70  good      0.70   1.50  PASS
  front-back-midpoints     2  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.70  good      0.70   1.97  PASS
  Std dB is for the same signal at every sub, Delayed the same with the delays. It ranks topologies; the
  real differences are several times as large. Every topology drives the height modes fully, because all
  subs are on the floor.

Most even in this model: opposing-midpoints, front-back-midpoints (equal)

Findings:
  single-corner: UNEVEN_ZONES, ZONE_NULL, ZONE_NULL
  front-corners: ZONE_NULL
  opposing-midpoints: -
  diagonal-corners: -
  four-corners: -
  front-back-midpoints: -

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: WARN (the worst one)
exit status: 0
```

`L1` to `L3` are the first three length modes, and `W1` to `W3` the width modes.

| Build | Where the subs go | What the planner says |
|---|---|---|
| **Baseline: one corner** | Front left corner | 1.50 dB, `poor`. The bench is in two nulls at once |
| **Dual opposing midpoints** | Left and right wall, each 12 ft from the front | 0.70 dB, `good`. Equal distances to the bench, so no delay and one shared send |
| **Diagonal corners** | Front left and rear right | 0.70 dB, 0.77 with the delays. Needs its own DSP output per sub |
| **Four corners** | Every corner | 0.70 dB as well. +6 dB of output over one sub, instead of +3 dB for two |
| **Front-back midpoints** | Middle of the front wall and of the door wall | 0.70 dB, but the garage door is in the way |

**Read the tie correctly.** Four topologies have the same 0.70 dB, because they cancel the same axial modes. The planner cannot tell them apart by that figure. As a
tie-breaker it takes the tangential mode, then the number of subs.

**What to build:** put the two subs at the side walls. If a lift post or a side door is in the way, do not move only one of them: move both along the wall by the same
amount, so that they still face each other and the odd *width* modes still cancel. If that fails too, take the diagonal.

To see only the candidates that fit your walls, name them:

```sh
python3 examples/multi-sub/plan_multi_sub.py --compare front-corners opposing-midpoints diagonal-corners; echo "exit status: $?"
```

```text
Multi-subwoofer topologies side by side

Preset: two-bay-side-midpoints-pass
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.
Room: 24 x 22 x 9 ft (length x width x height)
Protection: sealed, subsonic high-pass none, limiter -1 dBFS, play cap 180 min
Zones: workbench (0.45, 0.5), lift bay (0.6, 0.35), tool chest (0.7, 0.8)

Drive of the axial modes, 0 cancelled to 1 driven. T11 is the tangential mode (1,1,0).
  Topology              Subs    L1    L2    L3    W1    W2    W3   T11  Std dB  Rating Delayed Max ms  Status
  front-corners            2  1.00  1.00  1.00  0.00  1.00  0.00  0.00    0.92  fair      0.92   0.00  WARN
  opposing-midpoints       2  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.70  good      0.70   0.00  PASS
  diagonal-corners         2  0.00  1.00  0.00  0.00  1.00  0.00  1.00    0.70  good      0.77   1.50  PASS
  Std dB is for the same signal at every sub, Delayed the same with the delays. It ranks topologies; the
  real differences are several times as large. Every topology drives the height modes fully, because all
  subs are on the floor.

Most even in this model: opposing-midpoints

Findings:
  front-corners: ZONE_NULL
  opposing-midpoints: -
  diagonal-corners: -

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: WARN (the worst one)
exit status: 0
```

Two subs in the front corners look tidy. They leave all three length modes driven, and the bench stays in the null at 23.4 Hz.

## Build: the 3-car garage

A 3-car garage of 24 x 34 ft with a 10 ft ceiling and three bays next to each other. The zones have the same shares, so they are further apart:

| Zone | Share of length, width | From the front wall | From the left wall |
|---|---|---|---|
| Workbench (main zone) | 0.45, 0.50 | 10.8 ft | 17.0 ft |
| Lift bay | 0.60, 0.35 | 14.4 ft | 11.9 ft |
| Tool chest | 0.70, 0.80 | 16.8 ft | 27.2 ft |

The first width mode falls to 16.5 Hz, below most subs. The second is at 33.1 Hz, right in the music, and no topology here cancels it. This preset has ported subs:

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset three-bay-end-midpoints-pass --compare; echo "exit status: $?"
```

```text
Multi-subwoofer topologies side by side

Preset: three-bay-end-midpoints-pass
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.
Room: 24 x 34 x 10 ft (length x width x height)
Protection: ported tuned to 25 Hz, subsonic high-pass 20 Hz, limiter -1 dBFS, play cap 180 min
Zones: workbench (0.45, 0.5), lift bay (0.6, 0.35), tool chest (0.7, 0.8)

Drive of the axial modes, 0 cancelled to 1 driven. T11 is the tangential mode (1,1,0).
  Topology              Subs    L1    L2    L3    W1    W2    W3   T11  Std dB  Rating Delayed Max ms  Status
  single-corner            1  1.00  1.00  1.00  1.00  1.00  1.00  1.00    1.42  poor      1.42   0.00  WARN
  front-corners            2  1.00  1.00  1.00  0.00  1.00  0.00  0.00    0.87  fair      0.87   0.00  WARN
  opposing-midpoints       2  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.66  good      0.66   0.00  PASS
  diagonal-corners         2  0.00  1.00  0.00  0.00  1.00  0.00  1.00    0.66  good      0.69   1.19  PASS
  four-corners             4  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.66  good      0.67   1.19  PASS
  front-back-midpoints     2  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.66  good      0.67   1.97  PASS
  Std dB is for the same signal at every sub, Delayed the same with the delays. It ranks topologies; the
  real differences are several times as large. Every topology drives the height modes fully, because all
  subs are on the floor.

Most even in this model: opposing-midpoints, front-back-midpoints (equal)

Findings:
  single-corner: UNEVEN_ZONES, ZONE_NULL, ZONE_NULL
  front-corners: ZONE_NULL
  opposing-midpoints: -
  diagonal-corners: -
  four-corners: -
  front-back-midpoints: -

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: WARN (the worst one)
exit status: 0
```

| Build | Good to know in a wide garage |
|---|---|
| **One corner** | The far bay is more than 30 ft away. Use it to learn the room, not as the final setup |
| **Dual opposing midpoints** | The subs are 34 ft apart. The cable runs are long, but the drive-in side stays free |
| **Diagonal corners** | A good second try. Unequal distances to nearly every zone |
| **Four corners** | The way to more output for a large volume. Mind the tracks of the doors at the rear |
| **Front-back midpoints** | Only with a solid piece of wall in the middle of the rear wall. With three single doors, that is usually the middle door |

Now move the bench to the rear wall and add the middle bay as a fourth zone. The same signal still gives 0.54 dB for four topologies, but the delays are now
longer, and in three of them they do harm:

```sh
python3 examples/multi-sub/plan_multi_sub.py --length-ft 24 --width-ft 34 --height-ft 10 --zones "workbench=0.9,0.5" "lift bay=0.5,0.2" "middle bay=0.5,0.5" "tool chest=0.15,0.85" --compare | sed -n '/^Drive/,/^Most/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Drive of the axial modes, 0 cancelled to 1 driven. T11 is the tangential mode (1,1,0).
  Topology              Subs    L1    L2    L3    W1    W2    W3   T11  Std dB  Rating Delayed Max ms  Status
  single-corner            1  1.00  1.00  1.00  1.00  1.00  1.00  1.00    1.86  poor      1.86   0.00  WARN
  front-corners            2  1.00  1.00  1.00  0.00  1.00  0.00  0.00    1.42  poor      1.42   0.00  WARN
  opposing-midpoints       2  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.54  good      0.54   0.00  PASS
  diagonal-corners         2  0.00  1.00  0.00  0.00  1.00  0.00  1.00    0.54  good      1.20   8.94  WARN
  four-corners             4  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.54  good      1.00   8.94  WARN
  front-back-midpoints     2  0.00  1.00  0.00  0.00  1.00  0.00  0.00    0.54  good      1.16  14.77  WARN
  Std dB is for the same signal at every sub, Delayed the same with the delays. It ranks topologies; the
  real differences are several times as large. Every topology drives the height modes fully, because all
  subs are on the floor.

Most even in this model: opposing-midpoints, front-back-midpoints (equal)
exit status: 0
```

The side walls stay at 0.54 dB, because both subs are equally far from any zone on the center line. That is the subject of the next section.

## The delay dilemma

There are two good intentions, and they contradict each other:

- **Time alignment:** delay the nearer sub, so that all subs arrive *together at one zone*.
- **Mode cancellation:** send *the same signal at the same time* to all subs, so that the odd modes cancel *in the whole room*.

**As soon as the distances differ, you cannot have both in full.** A delay turns the phase, and two pushes that are no longer exactly opposite no longer cancel. The
planner does not hide this. It prints delays, shows what they destroy, and warns. The extreme case is a 60 ft pole barn with subs in diagonal corners:

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset long-pole-barn-delay-warn; echo "exit status: $?"
```

```text
Multi-subwoofer plan

Preset: long-pole-barn-delay-warn
  A 60 ft pole barn with subs in diagonal corners, so that the near one needs more than 20 ms.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.
Room: 60 x 30 x 12 ft (length x width x height)
Topology: diagonal-corners, 2 subs
Protection: sealed, subsonic high-pass 20 Hz, limiter -1 dBFS, play cap 180 min

Axial modes (drive for the same signal at every sub, and with the delays below):
  Mode            Hz   Drive  Delayed  Result
  length 1       9.4    0.00     0.96  cancelled
  length 2      18.8    1.00     0.85  driven
  length 3      28.1    0.00     0.68  cancelled
  width 1       18.8    0.00     0.52  cancelled
  width 2       37.5    1.00     0.45  driven
  width 3       56.3    0.00     1.00  cancelled
  height 1      46.9    1.00     0.98  driven
  height 2      93.8    1.00     0.93  driven
  height 3     140.7    1.00     0.84  driven (above 120 Hz, not in the index)
  Tangential mode (1,1,0), not in the index: drive 1.00

Zones (level index, an estimate and not SPL):
  Zone                       Length  Width  Index dB  To mean
  workbench *                  0.10   0.20      7.05    +0.16
  lift bay                     0.50   0.40      8.29    +1.40
  tool chest                   0.80   0.75      5.33    -1.56
  * main zone, the reference of the delays
  Seat to seat: 0.82 dB (modal standard deviation): fair
  With the delays: 1.36 dB: poor
  This figure ranks topologies. The real differences are several times as large.

Subs:
  Sub   Position               Distance ft  Delay ms  Polarity
  sub1  front left corner              9.8     43.95  normal
  sub2  rear right corner             59.3      0.00  normal
  Polarity check: ok. Normal at every sub. With one of 2 inverted, only 0% of the even bass below the first
    mode is left, and the cancelled odd modes are driven again.
  DSP send: per-sub. Diagonal corners are at different distances from nearly every zone. Use 2 DSP outputs,
    each with its own delay and polarity.
  Mains: With the delays, every sub arrives at workbench like one at 59.3 ft. Mains that are nearer need
    (that distance - theirs) / 1.125 ms of delay; if they are farther, delay every sub by the difference
    instead. No delay is negative.
  Array gain: about +3 dB over one sub, distributed. Side by side it would be +6 dB, with no cancellation.
  Walls: each sub is at 3 surfaces, floor included, for up to +18 dB over free space.

Candidate EQ (cuts only, measure first):
  93.8 Hz  -3.0 dB  Q 4  (height mode 2)

Findings:
  [WARN] UNEVEN_ZONES: The seat-to-seat figure is 1.36 dB with the delays, above 1.25 dB.
      -> Compare other topologies with --compare, or move a zone.
  [WARN] DELAY_LIMIT: A delay of 43.95 ms is above 20 ms, the most that Garage Audio stores.
      -> Choose places at more equal distances from the main zone.
  [WARN] DELAY_UNDOES_CANCEL: With these delays, less than 6 dB is left of the cancellation of: length 1,
      length 3, width 1, width 3.
      -> For even bass, send the same signal without these delays to every sub, and align the whole array to
         the mains.

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: WARN
exit status: 0
```

Compare `Drive` with `Delayed`: length mode 1 goes from 0.00 to 0.96. The delay has switched it on again almost completely. This also happens in a normal
2-bay garage, when the bench is near a corner:

```sh
python3 examples/multi-sub/plan_multi_sub.py --topology diagonal-corners --zones "workbench=0.15,0.25" "lift bay=0.5,0.6" "tool chest=0.85,0.8" | sed -n '/^Axial/,/Tangential/p;/Seat to seat/,/With the/p;/^Subs/,/sub2/p;/^Findings/,/mains\.$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Axial modes (drive for the same signal at every sub, and with the delays below):
  Mode            Hz   Drive  Delayed  Result
  length 1      23.4    0.00     0.93  cancelled
  length 2      46.9    1.00     0.75  driven
  length 3      70.3    0.00     0.46  cancelled
  width 1       25.6    0.00     0.97  cancelled
  width 2       51.1    1.00     0.87  driven
  width 3       76.7    0.00     0.73  cancelled
  height 1      62.5    1.00     1.00  driven
  height 2     125.0    1.00     0.99  driven (above 120 Hz, not in the index)
  height 3     187.6    1.00     0.97  driven (above 120 Hz, not in the index)
  Tangential mode (1,1,0), not in the index: drive 1.00
  Seat to seat: 0.76 dB (modal standard deviation): fair
  With the delays: 1.47 dB: poor
Subs:
  Sub   Position               Distance ft  Delay ms  Polarity
  sub1  front left corner              8.3     16.40  normal
  sub2  rear right corner             26.7      0.00  normal
Findings:
  [WARN] UNEVEN_ZONES: The seat-to-seat figure is 1.47 dB with the delays, above 1.25 dB.
      -> Compare other topologies with --compare, or move a zone.
  [WARN] DELAY_UNDOES_CANCEL: With these delays, less than 6 dB is left of the cancellation of: length 1,
      width 1, width 3.
      -> For even bass, send the same signal without these delays to every sub, and align the whole array to
         the mains.
exit status: 0
```

**How much delay is too much?** For two subs at opposite walls, a cancelled mode comes back with `|sin(pi x frequency x delay)|`. Half of it is back when the delay reaches a
sixth of the period, and at that point the planner warns:

| Mode | Half of the cancelled mode is back at |
|---|---|
| 25 Hz | 6.7 ms |
| 50 Hz | 3.3 ms |
| 75 Hz | 2.2 ms |

One millisecond is about 1.1 ft of difference in distance.

### A second opinion from a fuller model

The figure of the planner knows only axial modes. The repository also has a fuller synthetic room, the one that the optimizer uses for its examples. It adds the tangential and oblique
modes, the damping and the direct sound. This read-only check gives the average difference between the zones from 20 to 120 Hz, as a standard deviation, first with the
same signal and then with the delays of the planner:

```sh
python3 -B - <<'EOF'
import cmath, math, statistics, sys
sys.path[:0] = ['.', 'examples/multi-sub']
from garage_audio import multisub_optimizer as optimizer
import plan_multi_sub as planner

OFF_CENTER = {'workbench': (0.15, 0.25), 'lift bay': (0.5, 0.6), 'tool chest': (0.85, 0.8)}
CASES = (('2-car, default zones', (24, 22, 9), planner.DEFAULT_ZONES),
         ('3-car, default zones', (24, 34, 10), planner.DEFAULT_ZONES),
         ('2-car, bench near a corner', (24, 22, 9), OFF_CENTER))
for title, size, zones in CASES:
    print(f'{title}: same signal, with the delays')
    room = [side * 0.3048 for side in size]
    seats = [[x * room[0], y * room[1], 5 * 0.3048] for x, y in zones.values()]
    for name, places in planner.TOPOLOGIES.items():
        subs = [[x * room[0], y * room[1], 0.0] for x, y in places]
        delays = planner.alignment_delays_ms([math.dist(sub, seats[0]) / 0.3048 for sub in subs])
        if len(subs) == 1:                          # the model wants two subs; a twin in the same place changes no spread
            subs, delays = subs * 2, delays * 2
        curves = optimizer.generate_synthetic_room_responses(room, subs, seats)
        result = []
        for used in ([0.0] * len(subs), delays):
            spread = []
            for point, freq in enumerate(curves['freqs_hz']):
                turns = [cmath.exp(-2j * math.pi * freq * delay / 1000) for delay in used]
                spread.append(statistics.pstdev(
                    20 * math.log10(abs(sum(turn * complex(sub[seat]['re'][point], sub[seat]['im'][point])
                                            for turn, sub in zip(turns, curves['responses']))))
                    for seat in range(len(seats))))
            result.append(statistics.fmean(spread))
        print(f'  {name:<21}{result[0]:5.2f} dB{result[1]:8.2f} dB')
EOF
```

```text
2-car, default zones: same signal, with the delays
  single-corner         4.78 dB    4.78 dB
  front-corners         4.89 dB    4.89 dB
  opposing-midpoints    2.54 dB    2.54 dB
  diagonal-corners      3.17 dB    3.45 dB
  four-corners          4.11 dB    4.55 dB
  front-back-midpoints  3.10 dB    3.88 dB
3-car, default zones: same signal, with the delays
  single-corner         3.72 dB    3.72 dB
  front-corners         4.29 dB    4.29 dB
  opposing-midpoints    3.53 dB    3.53 dB
  diagonal-corners      3.31 dB    2.95 dB
  four-corners          4.39 dB    5.12 dB
  front-back-midpoints  4.64 dB    4.97 dB
2-car, bench near a corner: same signal, with the delays
  single-corner         5.45 dB    5.45 dB
  front-corners         3.89 dB    5.85 dB
  opposing-midpoints    3.37 dB    4.07 dB
  diagonal-corners      2.24 dB    3.71 dB
  four-corners          4.18 dB    4.37 dB
  front-back-midpoints  3.22 dB    5.68 dB
```

It is still a calculation for an empty room, and it teaches four things:

- **The delays make the bass less even in 10 of the 11 cases where they are not zero.** The exception is the diagonal in the 3-car garage. So the warning is a strong hint and not a law.
- **The planner can be too friendly.** For side midpoints with the bench near a corner, its own figure *improves* from 0.76 to 0.63 dB with the delays. The fuller
  model goes from 3.37 to 4.07 dB. There the finding `DELAY_UNDOES_CANCEL` is the better guide.
- **The tie is not a tie.** The topologies with equal axial figures differ by up to 2 dB here. Four corners and front-back midpoints come out *worse* than one corner in the
  3-car garage, even though the planner gives both a `PASS` there.
- **No topology wins everywhere.** Side midpoints lead in the first room, and the diagonal in the other two. The
  [placement table of the walkthrough](multi-sub-walkthrough.md#1-place-the-subs) shows the same with other seats.

### How to weigh it

| Your situation | What to do |
|---|---|
| Several zones matter, the usual garage | **Same signal, no difference between the delays.** Align the array as a whole to the mains |
| Distances differ by about 1 ft or less | Do not worry. Up to 1 ms the planner calls one shared send enough |
| Only one seat matters, for example a mix position | The delays are worth a try. Accept that the other zones may get worse |
| You have measurements with phase at every zone | Let the [optimizer](multi-sub-walkthrough.md#4-calculate-and-check) search. It judges all seats together |
| The planner warns with `DELAY_LIMIT` | Choose more equal distances. Garage Audio stores no more than 20 ms |

**Does the optimizer not use delays too?** It does. In [its example](multi-sub-walkthrough.md#try-it) one sub gets 17.5 ms, an inverted polarity and -8 dB. These values come
from the responses at all seats, and not from arrival times at one of them, and they cost level. Do not mix the two: take the settings of one method and
measure the result.

## Measure and align, step by step

You need a measurement microphone at ear height, a program that exports phase, and patience.

1. **Protect.** Set the subsonic high-pass of every ported sub, the crossover and the limiter. Turn the amplifiers low.
2. **Make the subs equal.** The cancellation assumes the same model, the same amplifier gain and the same polarity. Set 0 ms, no trim and no EQ on every
   sub.
3. **Check the polarity.** Two subs with opposite polarity lose the deep bass everywhere and drive the odd modes again. Stand equally far from both, on the
   line where the room is symmetrical, and play a quiet tone of 30 to 40 Hz on both. Then invert one sub in the DSP: the correct setting is clearly louder. Correct it in one
   place only, the cable (amplifier off) **or** the DSP.
4. **Measure every sub alone at every zone**, with one timing reference. Two subs and three zones make 6 sweeps, four subs 12. Keep the sweep at **-12 dBFS or below**, and
   start much lower. How to do it: [measure each sub alone](multi-sub-walkthrough.md#2-measure-each-sub-alone).
5. **Measure all subs together at every zone**, with the same signal. This is your reference.
6. **Compare the zones with each other**, not with a target curve. Are they still far apart? Then move a sub before you touch a setting.
7. **Try the delays, if you want them.** Load them, repeat step 5 and keep the version whose zones are closer together. For delay, polarity and trim from measured data
   use the [optimizer](multi-sub-walkthrough.md#3-write-your-file).
8. **Align the array to the mains** with a common delay, see below.
9. **Cut the peaks that are left**, see below.
10. **Measure everything again**, at the usual temperature and with the door and the car as you normally have them.

### Non-negative delays

Nothing can be played before it arrives, so a delay is never negative. The planner calculates it from the distance to the main zone, the first one of `--zones`:

```text
delay of a sub = (distance of the farthest sub - distance of this sub) / 1.125 ft per ms
```

The farthest sub gets 0 ms. For the mains there are two cases, and both stay at or above zero:

- **The mains are nearer than the subs.** Delay the mains. In the [quick start](#quick-start) the subs are 12.1 ft from the bench. Mains at 8 ft need (12.1 - 8) / 1.125 = 3.6 ms.
- **The mains are farther.** Add the *same* delay to **every** sub. A common delay does not disturb the cancellation, because the subs stay in step with each other.

This is a value from a tape measure. It does not know the delay of the crossover, of a cabinet or of a sub with its own DSP. Verify it around the crossover: see
[who arrives first](phase-and-crossover-alignment-guide.md#delay-who-arrives-first).

### Cut-only modal smoothing

After placement, the even modes are left. In the 2-car example the planner names two candidates, 46.9 and 51.1 Hz, -3 dB each with a Q of 4. It proposes a cut only if the mode is
driven, loud at the main zone and in no deep null at another zone.

- **Look for the peak first.** Move the frequency to the *measured* peak. No peak, no cut.
- **Check the neighbors.** These two cuts overlap, so between them they take away more than 3 dB. Often one is enough.
- **Use the same cuts on every sub.** Different filters turn the phase differently and disturb the cancellation.
- **A cut lowers this frequency in every zone.** It makes the bass smoother and not more alike.
- **Leave the dips alone.** Do not cut everything else down to the level of a null, either.

No cut at all is a perfectly good result. How to fit cuts to a measurement: [fit cuts to the room](measurement-walkthrough.md#step-3-fit-cuts-to-the-room).

## The hard safety bounds

| Bound | Rule | Outside it the planner says |
|---|---|---|
| **Bass EQ** | At most 0.0 dB: only cuts | `FAIL` `EQ_BOOST`. It offers no option for a boost, so this is a safeguard |
| **Ported sub: subsonic high-pass** | Enabled, at least 0.75 x the port tuning **and** at least 18 Hz | `FAIL` `SUBSONIC_MISSING` or `SUBSONIC_LOW` |
| **Limiter of every sub** | -12.0 to -0.1 dBFS, last in the chain | `FAIL` `LIMITER_HIGH` above, `WARN` `LIMITER_LOW` below |
| **Play time** | At most 240 minutes, that is 4 hours | `FAIL` `PLAY_CAP` |
| **Delay** | Never below 0 ms | It never calculates one. Above 20 ms: `WARN` `DELAY_LIMIT` |

- **18 Hz matters for low ports.** A port tuned to 20 Hz would allow 15 Hz by its share. The floor makes it 18 Hz.
- **A corner above the port tuning is safe**, but gives a `WARN` `SUBSONIC_HIGH`, because it removes the bass that the port is for.
- **A sealed sub needs no subsonic high-pass** by this rule. It can still run out of travel, so one near 20 Hz does no harm.
- **Every sub needs its own chain.** A limiter on three of four subs is no protection for the fourth.
- **The limiter is no volume control.** It clamps peaks. It does not stop sustained power. See [gain staging](gain-staging-and-limiter-guide.md).

**What is enforced live, and what only here?** On the supported stack, the worker enforces cuts, limiter, delays from 0 to 20 ms and the 4 hours. **It does not know that a sub has a
port**, so nobody but you compares its high-pass with the tuning. This planner only checks the numbers that you type in. Details: [safety invariants](safety-invariants.md#the-table).

### What a FAIL looks like

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset ported-missing-subsonic-fail; echo "exit status: $?"
```

```text
Multi-subwoofer plan

Preset: ported-missing-subsonic-fail
  UNSAFE example: ported subs at the side walls without a subsonic high-pass.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.
Room: 24 x 22 x 9 ft (length x width x height)
Topology: opposing-midpoints, 2 subs
Protection: ported tuned to 28 Hz, subsonic high-pass none, limiter -1 dBFS, play cap 180 min

Axial modes (drive for the same signal at every sub, and with the delays below):
  Mode            Hz   Drive  Delayed  Result
  length 1      23.4    0.00     0.00  cancelled
  length 2      46.9    1.00     1.00  driven
  length 3      70.3    0.00     0.00  cancelled
  width 1       25.6    0.00     0.00  cancelled
  width 2       51.1    1.00     1.00  driven
  width 3       76.7    0.00     0.00  cancelled
  height 1      62.5    1.00     1.00  driven
  height 2     125.0    1.00     1.00  driven (above 120 Hz, not in the index)
  height 3     187.6    1.00     1.00  driven (above 120 Hz, not in the index)
  Tangential mode (1,1,0), not in the index: drive 0.00

Zones (level index, an estimate and not SPL):
  Zone                       Length  Width  Index dB  To mean
  workbench *                  0.45   0.50      6.65    +1.47
  lift bay                     0.60   0.35      5.45    +0.28
  tool chest                   0.70   0.80      3.42    -1.75
  * main zone, the reference of the delays
  Seat to seat: 0.70 dB (modal standard deviation): good
  With the delays: 0.70 dB: good
  This figure ranks topologies. The real differences are several times as large.

Subs:
  Sub   Position               Distance ft  Delay ms  Polarity
  sub1  left wall midpoint            12.1      0.00  normal
  sub2  right wall midpoint           12.1      0.00  normal
  Polarity check: ok. Normal at every sub. With one of 2 inverted, only 0% of the even bass below the first
    mode is left, and the cancelled odd modes are driven again.
  DSP send: shared-mono. The arrivals at the main zone differ by 0.00 ms, at most 1 ms.
  Mains: With the delays, every sub arrives at workbench like one at 12.1 ft. Mains that are nearer need
    (that distance - theirs) / 1.125 ms of delay; if they are farther, delay every sub by the difference
    instead. No delay is negative.
  Array gain: about +3 dB over one sub, distributed. Side by side it would be +6 dB, with no cancellation.
  Walls: each sub is at 2 surfaces, floor included, for up to +12 dB over free space.

Candidate EQ (cuts only, measure first):
  46.9 Hz  -3.0 dB  Q 4  (length mode 2)
  51.1 Hz  -3.0 dB  Q 4  (width mode 2)

Findings:
  [FAIL] SUBSONIC_MISSING: The ported subs have no subsonic high-pass.
      -> Set it to 21 Hz or a little more before the subs get any power: below its tuning, a port no longer
         holds the cone.

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: FAIL
exit status: 1
```

**The acoustics are good, and the plan still fails.** An even bass is worth nothing with a torn cone. The repair is one value:

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset ported-missing-subsonic-fail --subsonic-hz 22.5 | sed -n '/^Overrides/p;/^Protection/p;/^Findings/,$p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Overrides: --subsonic-hz 22.5
Protection: ported tuned to 28 Hz, subsonic high-pass 22.5 Hz, limiter -1 dBFS, play cap 180 min
Findings:
  none

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: PASS
exit status: 0
```

The other three fail for these reasons:

```sh
for preset in ported-low-subsonic-fail limiter-at-zero-fail all-day-play-cap-fail; do python3 examples/multi-sub/plan_multi_sub.py --preset "$preset" | sed -n '/FAIL\]/,/^$/p'; done
```

```text
  [FAIL] SUBSONIC_LOW: The subsonic high-pass at 20 Hz is below 24 Hz, the higher of 0.75 times the port
      tuning of 32 Hz and 18 Hz.
      -> Set it to 24 Hz or a little more before the subs get any power: below its tuning, a port no longer
         holds the cone.

  [FAIL] LIMITER_HIGH: The limiter ceiling at 0 dBFS is above -0.1 dBFS.
      -> Set every sub limiter from -12 to -0.1 dBFS, for example to -1 dBFS.

  [FAIL] PLAY_CAP: The play cap of 480 minutes is above 240 minutes.
      -> Set it to 240 minutes or less.

```

## The CamillaDSP snippet

`--emit-yaml` prints the filters and the pipeline, one chain per sub: subsonic high-pass, cuts, trim, delay, and the limiter last. This is the complete output for the two
ported subs of the 3-car garage:

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset three-bay-end-midpoints-pass --emit-yaml; echo "exit status: $?"
```

```text
# CamillaDSP filters for front-back-midpoints, cut-only, not applied. Status: PASS
# Calculated from example values, not measured. Lower the volume before you try it.
# Keep your crossover: this has no low-pass. Channel 0 is sub1; change them to those of your DAC.
filters:
  sub1_subsonic:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 20.0
      order: 4
  sub1_cut_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 33.1
      q: 4.0
      gain: -3.0
  sub1_cut_2:
    type: Biquad
    parameters:
      type: Peaking
      freq: 46.9
      q: 4.0
      gain: -3.0
  sub1_cut_3:
    type: Biquad
    parameters:
      type: Peaking
      freq: 112.5
      q: 4.0
      gain: -3.0
  sub1_trim:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
      scale: dB
  sub1_delay:
    type: Delay
    parameters:
      delay: 1.97
      unit: ms
      subsample: true
  sub1_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: true
  sub2_subsonic:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 20.0
      order: 4
  sub2_cut_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 33.1
      q: 4.0
      gain: -3.0
  sub2_cut_2:
    type: Biquad
    parameters:
      type: Peaking
      freq: 46.9
      q: 4.0
      gain: -3.0
  sub2_cut_3:
    type: Biquad
    parameters:
      type: Peaking
      freq: 112.5
      q: 4.0
      gain: -3.0
  sub2_trim:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
      scale: dB
  sub2_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
      subsample: true
  sub2_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: true
pipeline:
  - type: Filter
    channels: [0]
    names: [sub1_subsonic, sub1_cut_1, sub1_cut_2, sub1_cut_3, sub1_trim, sub1_delay, sub1_limiter]
  - type: Filter
    channels: [1]
    names: [sub2_subsonic, sub2_cut_1, sub2_cut_2, sub2_cut_3, sub2_trim, sub2_delay, sub2_limiter]
exit status: 0
```

**It is a snippet and not a configuration.** Before you use it in a CamillaDSP of your own:

1. **Add the crossover.** The snippet has no low-pass. Without one, the subs play voices.
2. **Map the channels.** Channel 0 is `sub1`. On most systems, channels 0 and 1 are the *main speakers*. See the
   [DAC channel mapping guide](dac-channel-mapping-and-routing-guide.md#dual-sub-22-on-a-4-out-interface).
3. **Feed every sub the same mono sum**, with -6.02 dB per leg. Left and right bass to different subs is not the same signal, and then nothing cancels reliably.
4. **Decide about the delays.** They are in there: 1.97 ms for `sub1`. For the same signal at every sub, set them all to zero:

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset three-bay-end-midpoints-pass --emit-yaml | sed 's/ delay: [0-9.]*$/ delay: 0.0/' | grep -A 4 '_delay:'
```

```text
  sub1_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
--
  sub2_delay:
    type: Delay
    parameters:
      delay: 0.0
      unit: ms
```

5. **Check the cuts against a measurement**, or remove them, also from the `names` of the pipeline.
6. **Lint the result**, and name the ported subs and their tuning: [CamillaDSP safety linting](camilladsp-safety-linting-guide.md#lint-your-own-configuration).

**On the supported Garage Audio stack you do not load YAML at all.** The worker builds its own configuration. Its largest sub layout is `2.2`, with two subs, and with
`sub_feed: mono` both get the same signal. Which layouts your hardware may use is a matter of its [device policy](../audio-configuration.md#powered-sub-on-out5). Four subs with four DSP channels are for a
CamillaDSP that you run yourself. Four subs on *one* shared send need only one output, a suitable distribution and equal gains.

### A plan that failed: DO NOT LOAD

A failing plan still prints its YAML, so that you can see it, with a warning at the top and exit status 1:

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset ported-missing-subsonic-fail --emit-yaml | sed -n '1,19p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
# CamillaDSP filters for opposing-midpoints, cut-only, not applied. Status: FAIL
# DO NOT LOAD: this plan failed. Run it without --emit-yaml for the reasons.
# Calculated from example values, not measured. Lower the volume before you try it.
# Keep your crossover: this has no low-pass. Channel 0 is sub1; change them to those of your DAC.
filters:
  sub1_cut_1:
    type: Biquad
    parameters:
      type: Peaking
      freq: 46.9
      q: 4.0
      gain: -3.0
  sub1_cut_2:
    type: Biquad
    parameters:
      type: Peaking
      freq: 51.1
      q: 4.0
      gain: -3.0
exit status: 1
```

The excerpt ends after the first two filters. The `sub1_subsonic` that should come first is missing. In a script, check the exit status before you use the file:

```sh
python3 examples/multi-sub/plan_multi_sub.py --preset three-bay-end-midpoints-pass --emit-yaml > /tmp/subs.yml || rm /tmp/subs.yml
```

## All ten presets

```sh
python3 examples/multi-sub/plan_multi_sub.py --list-presets; echo "exit status: $?"
```

```text
The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.
  two-bay-side-midpoints-pass [PASS] (default): A 2-bay garage with two sealed subs at the midpoints of the
      side walls.
  two-bay-four-corners-ported-pass [PASS]: A 2-bay garage with a ported sub in every corner, each behind its
      subsonic high-pass.
  three-bay-end-midpoints-pass [PASS]: A wide 3-bay garage with ported subs at the midpoints of the front
      and rear wall.
  single-corner-bench-null-warn [WARN]: One sealed sub in a corner, with the workbench in the null of the
      first width mode.
  front-corners-lift-null-warn [WARN]: Two sealed subs in the front corners, with the lift bay halfway along
      the length.
  long-pole-barn-delay-warn [WARN]: A 60 ft pole barn with subs in diagonal corners, so that the near one
      needs more than 20 ms.
  ported-missing-subsonic-fail [FAIL]: UNSAFE example: ported subs at the side walls without a subsonic
      high-pass.
  ported-low-subsonic-fail [FAIL]: UNSAFE example: ported subs tuned to 32 Hz behind a high-pass at only 20
      Hz.
  limiter-at-zero-fail [FAIL]: UNSAFE example: a limiter ceiling at 0 dBFS, which leaves no room for peaks.
  all-day-play-cap-fail [FAIL]: UNSAFE example: a play cap of 480 minutes, twice the longest that is
      allowed.
exit status: 0
```

The word in brackets is the verdict. All of them at once, where the worst status decides:

```sh
python3 examples/multi-sub/plan_multi_sub.py --all; echo "exit status: $?"
```

```text
Multi-subwoofer plans of all presets
The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.

Status  Exit  Preset                            Topology              Findings
PASS    0     two-bay-side-midpoints-pass       opposing-midpoints    -
PASS    0     two-bay-four-corners-ported-pass  four-corners          -
PASS    0     three-bay-end-midpoints-pass      front-back-midpoints  -
WARN    0     single-corner-bench-null-warn     single-corner         UNEVEN_ZONES, ZONE_NULL, ZONE_NULL
WARN    0     front-corners-lift-null-warn      front-corners         UNEVEN_ZONES, ZONE_NULL
WARN    0     long-pole-barn-delay-warn         diagonal-corners      UNEVEN_ZONES, DELAY_LIMIT, DELAY_UNDOES_CANCEL
FAIL    1     ported-missing-subsonic-fail      opposing-midpoints    SUBSONIC_MISSING
FAIL    1     ported-low-subsonic-fail          opposing-midpoints    SUBSONIC_LOW
FAIL    1     limiter-at-zero-fail              four-corners          LIMITER_HIGH
FAIL    1     all-day-play-cap-fail             front-back-midpoints  PLAY_CAP

10 presets: 3 PASS, 3 WARN, 4 FAIL

Status: FAIL (the worst one)
exit status: 1
```

**Exit status 1 is correct here**: four presets are unsafe on purpose.

| Preset | Status | Exit | What it teaches |
|---|---|---|---|
| `two-bay-side-midpoints-pass` | PASS | 0 | The default. Two sealed subs that need no delay |
| `two-bay-four-corners-ported-pass` | PASS | 0 | Four ported subs, each behind its own 22.5 Hz high-pass |
| `three-bay-end-midpoints-pass` | PASS | 0 | Ported subs at the end walls, 1.97 ms apart |
| `single-corner-bench-null-warn` | WARN | 0 | The baseline: one corner drives everything, and the bench is in two nulls |
| `front-corners-lift-null-warn` | WARN | 0 | Two subs at one wall leave the length modes, and the lift is in the null |
| `long-pole-barn-delay-warn` | WARN | 0 | A delay of 43.95 ms, too long to store, which undoes the cancellation |
| `ported-missing-subsonic-fail` | FAIL | 1 | **Unsafe:** no subsonic high-pass |
| `ported-low-subsonic-fail` | FAIL | 1 | **Unsafe:** 20 Hz for a port that needs 24 Hz |
| `limiter-at-zero-fail` | FAIL | 1 | **Unsafe:** a ceiling at 0 dBFS |
| `all-day-play-cap-fail` | FAIL | 1 | **Unsafe:** 480 minutes |

## Plan your own garage

**With a tape measure:**

1. **Measure length, width and height in feet.** One meter is 3.28 ft. The length runs from the front wall to the rear wall.
2. **Write every zone as a share.** A bench 6 ft from the front wall in a 26 ft garage has 6 / 26 = 0.23. Measure where your *head* is and not the bench top.
3. **Put the most important zone first.** The delays and the candidate cuts refer to it.
4. **Compare the topologies that your walls allow**, then judge your favorite alone.

A 2.5-car garage with one ported sub in each front corner and names of its own, with every kind of value replaced:

```sh
python3 examples/multi-sub/plan_multi_sub.py --length-ft 26 --width-ft 28 --height-ft 9.5 --topology front-corners --subs 2 --enclosure ported --port-tune-hz 30 --subsonic-hz 23 --limiter-dbfs -3 --play-cap-min 120 --zones "bench=0.23,0.5" "lift=0.55,0.3" "chest=0.8,0.85"; echo "exit status: $?"
```

```text
Multi-subwoofer plan

Preset: two-bay-side-midpoints-pass
  A 2-bay garage with two sealed subs at the midpoints of the side walls.
  The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.
Overrides: --topology front-corners, --subs 2, --length-ft 26, --width-ft 28, --height-ft 9.5,
  --port-tune-hz 30, --subsonic-hz 23, --limiter-dbfs -3, --play-cap-min 120, --enclosure ported, --zones
  bench=0.23,0.5 lift=0.55,0.3 chest=0.8,0.85
Room: 26 x 28 x 9.5 ft (length x width x height)
Topology: front-corners, 2 subs
Protection: ported tuned to 30 Hz, subsonic high-pass 23 Hz, limiter -3 dBFS, play cap 120 min

Axial modes (drive for the same signal at every sub, and with the delays below):
  Mode            Hz   Drive  Delayed  Result
  length 1      21.6    1.00     1.00  driven
  length 2      43.3    1.00     1.00  driven
  length 3      64.9    1.00     1.00  driven
  width 1       20.1    0.00     0.00  cancelled
  width 2       40.2    1.00     1.00  driven
  width 3       60.3    0.00     0.00  cancelled
  height 1      59.2    1.00     1.00  driven
  height 2     118.5    1.00     1.00  driven
  height 3     177.7    1.00     1.00  driven (above 120 Hz, not in the index)
  Tangential mode (1,1,0), not in the index: drive 0.00

Zones (level index, an estimate and not SPL):
  Zone                       Length  Width  Index dB  To mean
  bench *                      0.23   0.50      9.76    +0.72
  lift                         0.55   0.30      8.01    -1.03
  chest                        0.80   0.85      9.36    +0.32
  * main zone, the reference of the delays
  Seat to seat: 1.11 dB (modal standard deviation): fair
  With the delays: 1.11 dB: fair
  This figure ranks topologies. The real differences are several times as large.

Subs:
  Sub   Position               Distance ft  Delay ms  Polarity
  sub1  front left corner             16.0      0.00  normal
  sub2  front right corner            16.0      0.00  normal
  Polarity check: ok. Normal at every sub. With one of 2 inverted, only 0% of the even bass below the first
    mode is left, and the cancelled odd modes are driven again.
  DSP send: shared-mono. The arrivals at the main zone differ by 0.00 ms, at most 1 ms.
  Mains: With the delays, every sub arrives at bench like one at 16.0 ft. Mains that are nearer need (that
    distance - theirs) / 1.125 ms of delay; if they are farther, delay every sub by the difference instead.
    No delay is negative.
  Array gain: about +3 dB over one sub, distributed. Side by side it would be +6 dB, with no cancellation.
  Walls: each sub is at 3 surfaces, floor included, for up to +18 dB over free space.

Candidate EQ (cuts only, measure first):
  40.2 Hz  -3.0 dB  Q 4  (width mode 2)
  118.5 Hz  -3.0 dB  Q 4  (height mode 2)

Findings:
  [WARN] ZONE_NULL: In the null of the first length mode at 21.6 Hz, which this topology drives: lift.
      -> Do not boost it. Move the zone, or put subs at opposite walls so that the mode cancels.

Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at every
zone before you rely on it. Never boost a null: move a sub or the zone.

Status: WARN
exit status: 0
```

The bench is in no null of a driven first mode, but the lift is. The next step would be `--compare` with the same values, without `--topology` and `--subs`.

How the inputs are put together:

- **Your values replace those of the preset**, one by one. Without `--preset` that is the default preset. What you do not give stays, so read the lines `Room` and `Protection`.
- **`--subs` only checks.** The number of subs follows from the topology.
- **`--enclosure ported` needs `--port-tune-hz`.** Take the tuning from an impedance measurement or the data sheet.
- **`--subsonic-hz none` removes the filter.** For a ported sub that is a `FAIL`.
- **`--zones` replaces all zones.** It takes 2 to 8 of them.
- **`--compare` replaces `--topology`**, and `--all` accepts no values.

### Invalid input

An impossible value ends with one line `error:` on standard error and exit status 2:

```sh
python3 examples/multi-sub/plan_multi_sub.py --topology four-corners --subs 2; echo "exit status: $?"
```

```text
error: --subs: four-corners has 4, not 2
exit status: 2
```

```sh
python3 examples/multi-sub/plan_multi_sub.py --port-tune-hz 28; echo "exit status: $?"
```

```text
error: --port-tune-hz: a sealed sub has no port; add --enclosure ported
exit status: 2
```

```sh
python3 examples/multi-sub/plan_multi_sub.py --zones "bench=1.2,0.5" "lift=0.5,0.5"; echo "exit status: $?"
```

```text
error: --zones: x of bench: must be a finite number from 0 to 1
exit status: 2
```

Nothing goes to standard output, so a script cannot mistake an error for a plan. This counts its bytes:

```sh
python3 examples/multi-sub/plan_multi_sub.py --length-ft 5 --json 2>/dev/null | wc -c
```

```text
0
```

### JSON for scripts

`--json` prints the same result as data. An excerpt with the head, and one with the evenness:

```sh
python3 examples/multi-sub/plan_multi_sub.py --json | sed -n '1,15p'
```

```text
{
  "schema_version": 1,
  "kind": "multi_sub_plan",
  "read_only": true,
  "applied": false,
  "live_sound_changed": false,
  "preset": "two-bay-side-midpoints-pass",
  "description": "A 2-bay garage with two sealed subs at the midpoints of the side walls.",
  "overrides": {},
  "status": "PASS",
  "ok": true,
  "exit_status": 0,
  "topology": "opposing-midpoints",
  "sub_count": 2,
  "speed_of_sound_ftps": 1125.33,
```

```sh
python3 examples/multi-sub/plan_multi_sub.py --json | sed -n '/"uniformity"/,/^  },/p'
```

```text
  "uniformity": {
    "zones": [
      {
        "name": "workbench",
        "x": 0.45,
        "y": 0.5,
        "level_index_db": 6.65,
        "relative_db": 1.47,
        "level_index_with_delays_db": 6.65
      },
      {
        "name": "lift bay",
        "x": 0.6,
        "y": 0.35,
        "level_index_db": 5.45,
        "relative_db": 0.28,
        "level_index_with_delays_db": 5.45
      },
      {
        "name": "tool chest",
        "x": 0.7,
        "y": 0.8,
        "level_index_db": 3.42,
        "relative_db": -1.75,
        "level_index_with_delays_db": 3.42
      }
    ],
    "modal_variance_db2": 0.485,
    "std_db": 0.696,
    "rating": "good",
    "std_with_delays_db": 0.696,
    "rating_with_delays": "good"
  },
```

`applied` and `live_sound_changed` are always `false`. A single number for a script:

```sh
python3 examples/multi-sub/plan_multi_sub.py --topology diagonal-corners --json | python3 -c 'import json, sys; plan = json.load(sys.stdin); print(plan["status"], plan["uniformity"]["std_db"], [sub["delay_ms"] for sub in plan["subs"]])'
```

```text
PASS 0.696 [1.5, 0.0]
```

## Troubleshooting and FAQ

| What you notice | Probable cause | What to do |
|---|---|---|
| Less deep bass with two subs than with one | One sub has inverted polarity | Step 3 of [measure and align](#measure-and-align-step-by-step) |
| The bench got better, the lift got worse | Different delays, tuned for the bench | Set equal delays and compare |
| One note still booms everywhere | An even mode, which no topology here cancels | One cut at the measured peak |
| A hole at a quarter of the room | The null of the second mode | Move the bench. Do not boost |
| The garage door rattles | A sub near the door | [Stop the garage door from rattling](multi-sub-walkthrough.md#7-stop-the-garage-door-from-rattling) |
| A ported sub flaps or clacks | The subsonic high-pass is missing or too low | Turn it down at once, then check the filter |
| The measurement disagrees with the planner | The room is not an empty box | Believe the measurement |

**Is a second sub always better?** No. It is one more chance to change the pattern. In the [fuller model](#a-second-opinion-from-a-fuller-model), two front corners are less even than one corner in both rooms with the
default zones.

**Can I use two different subs?** Then the cancellation is only partial, because level and phase differ, most of all between sealed and ported. Measure each one, and let the optimizer align them.
Give all of them the same subsonic corner, high enough for the port with the *higher* tuning, because different corners shift the phase: [protect ported subs](multi-sub-walkthrough.md#6-protect-ported-subs).

**Should I turn both subs down after adding the second?** Usually yes. Two distributed subs give about 3 dB more. Take the profit as headroom.

**Is `WARN` bad?** It means that a zone is in a null, that the zones differ, or that a value is unusual. Nothing is unsafe by these rules. `FAIL` means: do not power it on like this.

**Must the subs stand exactly in the middle of the wall?** No. A foot to one side leaves a little of the odd modes. Keep the two opposite each other.

## Planner Limits

The planner is a calculator with clear rules. It ranks places and does not predict your bass:

- **Nothing was measured.** The presets are made up, and all numbers are calculated from the values you type in.
- **The room is an empty rectangular box with rigid walls.** An L-shape, a loft, a pitched roof or an open bay has other modes.
- **The model is axial.** The seat-to-seat figure uses only the first three modes of length, width and height, up to 120 Hz. The tangential mode (1,1,0) is printed and breaks ties, but it is
  not in the figure. All other tangential and all oblique modes are ignored, and so are damping, direct sound and the phase between modes.
- **The evenness figure only ranks topologies.** It is no forecast in decibels. The differences in the [fuller model](#a-second-opinion-from-a-fuller-model) are roughly three to eight
  times as large, and even that is a calculation.
- **The ranking can be wrong.** The same fuller model puts the topologies in another order, and it changes with the zones.
- **Four topologies tie.** Side midpoints, front-back midpoints, diagonal corners and four corners cancel the same axial modes. The planner cannot say which of them suits your garage.
- **The ratings are choices, not standards.** 0.75 and 1.25 dB are lines that somebody drew for this figure. So are the limits for `cancelled`, `reduced` and a null.
- **`PASS` is not "sounds good".** It means that no safety bound is broken and no acoustic warning applies.
- **Subs are identical points at the walls, on the floor.** A real cone is a foot or two away from the wall, and two real subs are never quite equal. The height modes are always fully driven.
- **Zones are points at an ear height of 5 ft.** Somebody on a creeper under the car hears something else.
- **Vehicles, lifts, tool chests and shelves are missing.** They shift modes and break the symmetry that the cancellation lives on. Measure with the car in or out, whichever is normal for you.
- **A garage door is no rigid wall.** Closed, it gives way and rattles; open, it lets the bass out. The length modes change with it.
- **The temperature is fixed**, at a speed of sound of 343 m/s, about 20 °C. In a cold garage all modes move down: see [winter and summer](room-modes-and-standing-waves-guide.md#winter-and-summer).
- **The delays come from distances.** They ignore the crossover, the cabinets and the DSP inside a powered sub.
- **The cuts are candidates.** Their gain and Q are fixed steps and not fitted to anything.
- **It checks numbers and not hardware.** It cannot see whether the filter is loaded, the port is tuned as stated or the cabinet is stable.
- **It does not judge loudness, excursion or port noise.** For these there are the [enclosure guide](subwoofer-enclosure-and-subsonic-protection.md) and the
  [excursion guide](driver-excursion-and-port-chuffing-guide.md).

> **Measure every sub at every zone before you rely on any of this.** Where the microphone and the planner disagree, the microphone is right.

## Run the tests

```sh
python3 -m unittest discover -s examples/multi-sub -p 'test_*.py'
```

It runs 203 tests: 168 for this planner and 35 for the optimizer example next to it. Standard library only, with no network and no audio.

## See also

- [Add a second subwoofer](multi-sub-walkthrough.md): from measured responses to delay, polarity and trim
- [Multi-subwoofer optimizer](../multisub-optimizer.md): the module behind it, with all fields and limits
- [Room modes and standing waves](room-modes-and-standing-waves-guide.md): which modes your garage has, and where to sit
- [Speaker-boundary and workbench reflections](sbir-and-workbench-reflection-guide.md): dips that come from a wall and not from a mode
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): sealed or ported, and the filter
- [Phase and crossover alignment](phase-and-crossover-alignment-guide.md): the array and the mains
- [Room treatment and diffusers](room-treatment-and-diffuser-guide.md#corners-and-bass): what helps against the even modes
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
