# Room RT60 and treatment engine

Clap once in an empty concrete garage. The rattle that hangs in the air afterwards sits on everything you play in there: it smears voices,
hardens cymbals and lets the bass boom on. Concrete reflects 93 to 99 % of the sound that hits it and a steel door not much less, so
each sound bounces hundreds of times before it is gone.

**An equalizer cannot fix that.** It changes how loud a note is, not how long the room keeps it. Turn down 2 kHz and the echo gets quieter, but
so does the music, by the same amount. Above the Schroeder frequency `f_s` (130 to 390 Hz in the untreated presets below), only something that
absorbs the sound helps. Below it, a few single resonances dominate, and there a careful *cut* is useful.

So use both, each where it works: **put absorption where the echo is, then let the cut-only DSP of Garage Audio tame the bass peaks that are
left.** This engine does the first half and hands over to the second. It estimates the reverberation of your garage, names the walls that
flutter, and turns a budget into a shopping list.

**Start now:** pick the preset closest to your garage and run the [first command](#quickstart). Then clap in the real one and compare.

The code is in `garage_audio/room_rt60_treatment_engine.py` (standard library only). It is read-only: it plays nothing, changes no setting and
uses no network, and every report is marked `"applied": false` and `"live_sound_changed": false`.

> **Status:** every figure on this page is **calculated**, for rooms with assumed surfaces. Nothing was measured in a real garage. Measure
> before you spend money, and again afterwards: [room decay](room-decay.md) reads RT60, C50 and C80 from a real impulse response.

## Quickstart

Run these from the root of the checkout. Nothing needs to be installed.

Judge a room as it is:

```sh
python3 -m garage_audio.room_rt60_treatment_engine analyze --preset two_car_bare_concrete_garage
```

Plan its treatment for at most 600 USD of material:

```sh
python3 -m garage_audio.room_rt60_treatment_engine plan --preset two_car_bare_concrete_garage --max-budget-usd 600 --cost-tier diy
```

See which materials there are and what they absorb (`presets` instead of `materials` lists the rooms and targets):

```sh
python3 -m garage_audio.room_rt60_treatment_engine materials
```

### Your own garage

Measure length (front to back, the speakers are at the front), width and height in meters, and name what each surface is made of:

```sh
python3 -m garage_audio.room_rt60_treatment_engine plan --length-m 6.4 --width-m 5.8 --height-m 2.6 --listening-distance-m 2.8 --floor poured_concrete_slab --ceiling gypsum_drywall_studs --front-wall gypsum_drywall_studs --back-wall painted_cmu_block --left-wall gypsum_drywall_studs --right-wall gypsum_drywall_studs --override back_wall:insulated_steel_garage_door:10.4 --max-budget-usd 1500
```

- `--override SURFACE:MATERIAL:M2` puts a door, a window or a mat on a part of a surface. It can be repeated.
- With `--preset`, the other options replace single values of the preset. One `--override` replaces all of its doors and windows.
- `--spec-json` and `--spec-file` take the same values as a JSON object, and `--json` prints the whole report as JSON.
- `--target` picks another [target](#targets). The default is that of the preset, or `garage_workshop_balanced`.

## Worked examples

The outputs are copied from the commands above them. `[...]` stands for lines left out, more may follow after the last line shown, and the
exit status is added at the end. `tests/room_rt60_treatment_engine.py` runs the commands again and compares.

### A bare concrete two-car garage on 600 USD

```sh
python3 -m garage_audio.room_rt60_treatment_engine analyze --preset two_car_bare_concrete_garage
```

```text
Room reverberation: FAIL
  Room    6.1 x 6.1 x 2.7 m, 100.5 m3, listener at 3 m
  Target  garage_workshop_balanced: RT60 0.45 to 0.65 s, not met
  Band Hz   Sabine   Eyring  Fitzroy     Arau      Eff.      EDT     C50     C80   Model
      125     4.23     4.17     5.72     5.02     5.02     4.99    -7.9    -5.8   arau_puchades
      250     3.75     3.69     4.26     3.99     4.26     4.23    -7.1    -5.0   fitzroy
      500     3.74     3.69     3.93     3.81     3.93     3.89    -6.7    -4.6   fitzroy
     1000     3.61     3.57     3.64     3.60     3.57     3.53    -6.2    -4.1   eyring
     2000     2.80     2.76     2.80     2.78     2.76     2.72    -5.0    -2.7   eyring
     4000     1.56     1.52     1.56     1.54     1.56     1.53    -2.0     0.5   fitzroy
      mid     3.68     3.63     3.78     3.71     3.75     3.71    -6.5    -4.3   fitzroy+eyring
  Schroeder frequency  386 Hz
  Critical distance    0.42 m, direct to reverberant -17.1 dB
  Flutter echo         critical: X critical (5.2 s), Y critical (5.3 s), Z critical (3.2 s)
Checks:
  [FAIL] RT60_FAR_TOO_LONG: The mid-band RT60 is 3.75 s for a target of 0.45 to 0.65 s: more than 25 % too long.
  [WARN] C50_LOW: C50 at the listening position is -6.5 dB for a target of 2 to 12 dB: sit closer or absorb more.
  [WARN] C80_LOW: C80 at the listening position is -4.3 dB for a target of 5 to 18 dB: sit closer or absorb more.
  [WARN] FLUTTER_ECHO: The flutter echo risk is critical (axis X, Y, Z).
[exit status 1]
```

A decay of 3.75 s is that of a church, not of a workshop. All three pairs of facing surfaces flutter. The critical distance says the rest: from
0.42 m on, you hear more room than speaker, and the listener sits at 3 m.

Now with 600 USD for material and your own work:

```sh
python3 -m garage_audio.room_rt60_treatment_engine plan --preset two_car_bare_concrete_garage --max-budget-usd 600 --cost-tier diy
```

```text
Room treatment plan: FAIL
  Room    6.1 x 6.1 x 2.7 m, 100.5 m3, listener at 3 m
  Target  garage_workshop_balanced: RT60 0.45 to 0.65 s, not met
[...]
After:
  Band Hz   Sabine   Eyring  Fitzroy     Arau      Eff.      EDT     C50     C80   Model
      125     1.76     1.70     2.09     1.89     1.89     1.86    -3.0    -0.6   arau_puchades
      250     1.54     1.48     1.72     1.59     1.72     1.69    -2.5    -0.1   fitzroy
      500     1.53     1.48     1.65     1.56     1.65     1.62    -2.3     0.2   fitzroy
     1000     1.51     1.46     1.59     1.52     1.59     1.56    -2.1     0.4   fitzroy
     2000     1.35     1.30     1.40     1.35     1.40     1.37    -1.4     1.2   fitzroy
     4000     1.00     0.96     1.01     0.98     1.01     0.98     0.5     3.4   fitzroy
      mid     1.52     1.47     1.62     1.54     1.62     1.59    -2.2     0.3   fitzroy
  Schroeder frequency  254 Hz
  Critical distance    0.63 m, direct to reverberant -13.5 dB
  Flutter echo         high: X high (2.1 s), Y high (2.2 s), Z high (1.7 s)
Bill of materials:
     6 x 4 inch mineral wool broadband wall panel, 4.3 m2: front_wall 1, back_wall 2, left_wall 2, right_wall 1
         Start at the mirror points between speakers and listener, then stagger the panels so that bare wall never faces bare wall. Keep an air gap of 5 to 10 cm.
     3 x 4 inch mineral wool ceiling cloud, 2.2 m2: ceiling 3
         Hang the first clouds between speakers and listener. Fix them to the structure with rated hardware, clear of the door track, lights, heaters and sprinklers.
  Coverage  walls 6.6 %, ceiling 5.8 %
  DIY       345 to 600 USD
  Bought    1080 to 2160 USD
Checks:
  [FAIL] RT60_FAR_TOO_LONG: The mid-band RT60 is 1.62 s for a target of 0.45 to 0.65 s: more than 25 % too long.
  [WARN] C50_LOW: C50 at the listening position is -2.2 dB for a target of 2 to 12 dB: sit closer or absorb more.
  [WARN] C80_LOW: C80 at the listening position is 0.3 dB for a target of 5 to 18 dB: sit closer or absorb more.
  [WARN] FLUTTER_ECHO: The flutter echo risk is high (axis X, Y, Z).
Limited by:
  - The budget has no room for the next piece at the high end of its price.
[exit status 1]
```

What the money buys, in the mid band (the changes are from the unrounded values):

| | Untreated | 600 USD, DIY | Change |
|---|---|---|---|
| RT60 | 3.75 s | 1.62 s | -2.13 s |
| C50 | -6.5 dB | -2.2 dB | +4.2 dB |
| C80 | -4.3 dB | 0.3 dB | +4.6 dB |
| Critical distance | 0.42 m | 0.63 m | +0.22 m |
| Flutter echo, longest axis | 5.3 s, critical | 2.2 s, high | -3.1 s |

Nine panels more than halve the decay, and yet **the verdict is still FAIL**: 600 USD is a good first stage for this room and not the
whole job. It contains no bass trap either, because the planner drops its preference for corners when that would cost too much of the
decay. Without the limit it shows what the target takes:

```sh
python3 -m garage_audio.room_rt60_treatment_engine plan --preset two_car_bare_concrete_garage
```

```text
Room treatment plan: PASS
  Room    6.1 x 6.1 x 2.7 m, 100.5 m3, listener at 3 m
  Target  garage_workshop_balanced: RT60 0.45 to 0.65 s, met
[...]
After:
[...]
      mid     0.59     0.54     0.60     0.56     0.60     0.57     4.1     7.9   fitzroy
  Schroeder frequency  154 Hz
  Critical distance    1.05 m, direct to reverberant -9.2 dB
  Flutter echo         moderate: X moderate (0.8 s), Y moderate (0.8 s), Z low (0.7 s)
Bill of materials:
    10 x Superchunk corner bass trap, 0.6 m module, 3.6 m2: front_left 4, front_right 4, back_left 2
         Stack the modules from the floor up in the vertical corners, without a gap to the walls.
    16 x 4 inch mineral wool broadband wall panel, 11.5 m2: front_wall 3, back_wall 5, left_wall 4, right_wall 4
         Start at the mirror points between speakers and listener, then stagger the panels so that bare wall never faces bare wall. Keep an air gap of 5 to 10 cm.
    12 x 4 inch mineral wool ceiling cloud, 8.6 m2: ceiling 12
         Hang the first clouds between speakers and listener. Fix them to the structure with rated hardware, clear of the door track, lights, heaters and sprinklers.
  Coverage  walls 25.3 %, ceiling 23.2 %
  DIY       1500 to 2620 USD
  Bought    4740 to 9480 USD
[exit status 0]
```

The planner starts from the bare room each time, so the first plan is not simply the beginning of the second. To build in stages, make the
large plan first and put up its panels and clouds before its traps.

### A home gym with a rubber floor

Rubber mats are quiet underfoot, so it is easy to think that they treat the room. They do not:

```sh
python3 -m garage_audio.room_rt60_treatment_engine analyze --preset home_gym_rubber_floor
```

```text
Room reverberation: FAIL
  Room    6 x 5.5 x 2.6 m, 85.8 m3, listener at 3 m
  Target  home_gym_energetic: RT60 0.55 to 0.75 s, not met
  Band Hz   Sabine   Eyring  Fitzroy     Arau      Eff.      EDT     C50     C80   Model
      125     3.25     3.20     3.63     3.42     3.63     3.61    -6.4    -4.2   fitzroy
      250     2.71     2.66     2.74     2.70     2.74     2.71    -5.0    -2.7   fitzroy
      500     2.32     2.27     2.41     2.33     2.41     2.38    -4.4    -2.0   fitzroy
     1000     1.90     1.85     2.17     1.99     2.17     2.14    -3.8    -1.5   fitzroy
     2000     1.77     1.73     1.84     1.78     1.84     1.81    -3.0    -0.5   fitzroy
     4000     1.16     1.12     1.14     1.13     1.12     1.10    -0.2     2.6   eyring
      mid     2.11     2.06     2.29     2.16     2.29     2.26    -4.1    -1.8   fitzroy
  Schroeder frequency  326 Hz
  Critical distance    0.49 m, direct to reverberant -15.7 dB
  Flutter echo         critical: X critical (4.6 s), Y critical (5.2 s), Z high (1.3 s)
[exit status 1]
```

Look at the row for 1000 Hz. **Sabine** spreads the absorption of the rubber evenly over all surfaces and gives 1.90 s. But the rubber
lies only on the floor, and sound that runs level between the concrete walls hardly meets it. **Arau-Puchades** (1.99 s) and **Fitzroy**
(2.17 s) treat the three axes separately and see that. The effective value is 14 % above Sabine here, and the stronger the contrast of a room,
the larger this error gets.

The flutter echo line shows where the sound stays: floor to ceiling (Z) is down to 1.3 s, while the walls (X and Y) ring for 4.6 and 5.2 s.
More rubber does not change that. Panels on the walls do:

```sh
python3 -m garage_audio.room_rt60_treatment_engine plan --preset home_gym_rubber_floor
```

```text
Room treatment plan: PASS
  Room    6 x 5.5 x 2.6 m, 85.8 m3, listener at 3 m
  Target  home_gym_energetic: RT60 0.55 to 0.75 s, met
[...]
After:
[...]
      mid     0.70     0.65     0.67     0.66     0.66     0.64     3.2     6.8   fitzroy+eyring
  Schroeder frequency  176 Hz
  Critical distance    0.92 m, direct to reverberant -10.3 dB
  Flutter echo         moderate: X moderate (1.1 s), Y moderate (1.1 s), Z moderate (0.7 s)
Bill of materials:
    10 x Superchunk corner bass trap, 0.6 m module, 3.6 m2: front_left 4, front_right 4, back_left 2
         Stack the modules from the floor up in the vertical corners, without a gap to the walls.
     8 x 4 inch mineral wool broadband wall panel, 5.8 m2: front_wall 1, back_wall 3, left_wall 2, right_wall 2
         Start at the mirror points between speakers and listener, then stagger the panels so that bare wall never faces bare wall. Keep an air gap of 5 to 10 cm.
     6 x 4 inch mineral wool ceiling cloud, 4.3 m2: ceiling 6
         Hang the first clouds between speakers and listener. Fix them to the structure with rated hardware, clear of the door track, lights, heaters and sprinklers.
  Coverage  walls 18.3 %, ceiling 13.1 %
  DIY       950 to 1660 USD
  Bought    3020 to 6040 USD
[exit status 0]
```

The target is livelier than that of a workshop on purpose, so that music keeps its energy and a coach is still understood.

### A drywall woodshop with little free wall

Drywall takes some bass, but hardly any voice or saw noise:

```sh
python3 -m garage_audio.room_rt60_treatment_engine analyze --preset drywall_woodshop_garage
```

```text
Room reverberation: FAIL
  Room    7 x 6 x 2.7 m, 113.4 m3, listener at 2.5 m
  Target  garage_workshop_balanced: RT60 0.45 to 0.65 s, not met
  Band Hz   Sabine   Eyring  Fitzroy     Arau      Eff.      EDT     C50     C80   Model
      125     0.58     0.52     0.57     0.54     0.57     0.52     4.8     8.7   fitzroy
      250     1.31     1.25     1.52     1.39     1.39     1.34    -1.0     1.5   arau_puchades
      500     2.07     2.01     2.55     2.29     2.29     2.24    -3.8    -1.5   arau_puchades
     1000     2.67     2.62     2.88     2.76     2.88     2.83    -4.9    -2.8   fitzroy
     2000     1.84     1.80     1.88     1.84     1.88     1.83    -2.7    -0.4   fitzroy
     4000     1.32     1.29     1.33     1.31     1.33     1.28    -0.8     1.8   fitzroy
      mid     2.37     2.32     2.71     2.52     2.59     2.54    -4.4    -2.2   arau_puchades+fitzroy
  Schroeder frequency  302 Hz
  Critical distance    0.53 m, direct to reverberant -13.4 dB
  Flutter echo         critical: X critical (3.5 s), Y critical (3.6 s), Z high (2.4 s)
[exit status 1]
```

In a woodshop the walls belong to tools and lumber, so give the planner little of them:

```sh
python3 -m garage_audio.room_rt60_treatment_engine plan --preset drywall_woodshop_garage --max-wall-coverage-pct 10
```

```text
Room treatment plan: WARN
  Room    7 x 6 x 2.7 m, 113.4 m3, listener at 2.5 m
  Target  garage_workshop_balanced: RT60 0.45 to 0.65 s, met
[...]
After:
[...]
      mid     0.66     0.60     0.61     0.60     0.60     0.55     4.5     8.2   eyring
  Schroeder frequency  145 Hz
  Critical distance    1.11 m, direct to reverberant -7.0 dB
  Flutter echo         high: X high (1.2 s), Y high (1.9 s), Z low (0.4 s)
Bill of materials:
     1 x Superchunk corner bass trap, 0.6 m module, 0.4 m2: front_left 1
         Stack the modules from the floor up in the vertical corners, without a gap to the walls.
     9 x 4 inch mineral wool broadband wall panel, 6.5 m2: front_wall 1, back_wall 2, left_wall 3, right_wall 3
         Start at the mirror points between speakers and listener, then stagger the panels so that bare wall never faces bare wall. Keep an air gap of 5 to 10 cm.
    20 x 4 inch mineral wool ceiling cloud, 14.4 m2: ceiling 20
         Hang the first clouds between speakers and listener. Fix them to the structure with rated hardware, clear of the door track, lights, heaters and sprinklers.
  Coverage  walls 10.0 %, ceiling 34.3 %
  DIY       1255 to 2210 USD
  Bought    3920 to 7840 USD
Checks:
  [PASS] RT60_OK: The mid-band RT60 is 0.60 s for a target of 0.45 to 0.65 s.
  [PASS] C50_OK: C50 at the listening position is 4.5 dB for a target of 2 to 12 dB.
  [PASS] C80_OK: C80 at the listening position is 8.2 dB for a target of 5 to 18 dB.
  [WARN] FLUTTER_ECHO: The flutter echo risk is high (axis X, Y).
Limited by:
  - The largest wall coverage is reached.
[exit status 0]
```

With 10 % of the walls the planner moves to the ceiling. RT60 and clarity meet the target, and speech and music are both comfortable. But facing
walls that stay bare still flutter, and a cloud does nothing about that. A little more wall solves it:

```sh
python3 -m garage_audio.room_rt60_treatment_engine plan --preset drywall_woodshop_garage --max-wall-coverage-pct 15
```

```text
Room treatment plan: PASS
  Room    7 x 6 x 2.7 m, 113.4 m3, listener at 2.5 m
  Target  garage_workshop_balanced: RT60 0.45 to 0.65 s, met
[...]
After:
[...]
      mid     0.64     0.58     0.59     0.58     0.58     0.54     4.7     8.4   fitzroy+eyring
  Schroeder frequency  144 Hz
  Critical distance    1.12 m, direct to reverberant -6.9 dB
  Flutter echo         moderate: X moderate (1.2 s), Y moderate (1.2 s), Z low (0.5 s)
Bill of materials:
    14 x 4 inch mineral wool broadband wall panel, 10.1 m2: front_wall 3, back_wall 4, left_wall 3, right_wall 4
         Start at the mirror points between speakers and listener, then stagger the panels so that bare wall never faces bare wall. Keep an air gap of 5 to 10 cm.
    17 x 4 inch mineral wool ceiling cloud, 12.2 m2: ceiling 17
         Hang the first clouds between speakers and listener. Fix them to the structure with rated hardware, clear of the door track, lights, heaters and sprinklers.
  Coverage  walls 14.4 %, ceiling 29.1 %
  DIY       1255 to 2200 USD
  Bought    3920 to 7840 USD
Checks:
  [PASS] RT60_OK: The mid-band RT60 is 0.58 s for a target of 0.45 to 0.65 s.
  [PASS] C50_OK: C50 at the listening position is 4.7 dB for a target of 2 to 12 dB.
  [PASS] C80_OK: C80 at the listening position is 8.4 dB for a target of 5 to 18 dB.
  [PASS] FLUTTER_OK: The flutter echo risk is moderate (axis X, Y).
[exit status 0]
```

At nearly the same cost, 15 % of the walls and three clouds fewer bring the flutter echo down to moderate. That is the general lesson: **when wall space
is short, use the ceiling for the decay and spend the wall on panels that face bare wall.** The planner knows the area of a door or window, but
not its position, and it knows nothing about shelves. Check that each panel has a place.

Wood dust settles in open wool. Cover the panels with a fabric that you can vacuum, and keep them clear of heaters and hot work.

## Physical treatment or DSP

The Schroeder frequency is the border, and every report prints it with the handoff.

| | Above `f_s` | Below `f_s` |
|---|---|---|
| What you hear | Harshness, echo, smeared speech | Single notes that boom, others that vanish |
| Why | Thousands of overlapping reflections | A few standing waves (modes) |
| What helps | Panels, clouds, carpet, sitting closer | Placement and bass traps first, then narrow cuts |
| Role of the EQ | None against decay or flutter echo | Cut-only PEQ on **measured** peaks |
| A dip in the response | Leave it alone | Move the speaker, sub or seat. **Never boost a null** |

In a null the reflected sound cancels the direct sound. A boost raises both, so the null stays, and the amplifier loses its headroom.

The border moves with the treatment: in the concrete garage from 386 Hz down to 254 Hz with the small plan and 154 Hz with the full one. So build
first, measure then, and set the EQ last.

Give measured cuts with `--peq HZ:DB:Q`. Those below `f_s` go into a CamillaDSP snippet that ends with the limiter. Those above it are
listed as withheld and left out:

```sh
python3 -m garage_audio.room_rt60_treatment_engine analyze --preset two_car_bare_concrete_garage --peq 56:-5:6 --peq 3000:-3:2
```

Without `--peq`, the snippet has filters of 0.0 dB at the calculated axial modes. They do nothing until a measurement shows a peak there. The
engine never applies the snippet: check the channels, then follow the [guided room tuning](guided-room-tuning.md) and the
[DSP linter](dsp-linter.md).

## What the figures mean

All figures are calculated for six octave bands: 125, 250, 500, 1000, 2000 and 4000 Hz. The mid band is the mean of 500 and 1000 Hz for the
decay, and the verdict uses it. Air absorption follows ISO 9613-1.

| Figure | Meaning | Rule of thumb |
|---|---|---|
| RT60 | Time until a sound is 60 dB quieter | About 0.5 s suits a workshop |
| EDT | The same from the first 10 dB, with the direct sound: closer to what you notice | Shorter than RT60 near the speaker |
| C50 | Energy of the first 50 ms against the rest: clarity of speech | Above 2 dB is good for a workshop |
| C80 | The same for 80 ms: clarity of music | Above 5 dB is good for a workshop |
| Schroeder frequency `f_s` | `2000 sqrt(RT60 / V)`: single modes below, a dense field above | The border between EQ and treatment |
| Critical distance `D_c` | `0.057 sqrt(Q V / RT60)`: direct and reverberant sound are equally loud | Sit as close to it as you can |
| D/R ratio | `20 log10(D_c / distance)`, direct to reverberant sound | Rises by 6 dB for half the distance |
| Flutter echo | Time for 60 dB between two facing surfaces, from 1 to 4 kHz | Below 0.7 s low, 1.2 s moderate, 2.5 s high, then critical |

`Q` is the directivity of the speaker, 2 by default. A horn or a line array has more and reaches further.

### Four formulas for one decay

| Formula | Idea | Weak point |
|---|---|---|
| Sabine | Mean absorption over the whole surface | Too long in dry rooms, often too short in uneven ones |
| Eyring | The same, corrected for strong absorption | Still assumes that all surfaces are alike |
| Fitzroy | One time for each axis, arithmetic mean | Exaggerates when the axes differ a lot |
| Arau-Puchades | One time for each axis, geometric mean | Less cautious than Fitzroy |

The engine shows all four and selects one for each band as the effective RT60. The contrast is that of the absorption exponents,
`-ln(1 - alpha)`, of the axes, the largest over the smallest:

1. Contrast below 1.5: the room is even enough, **Eyring**.
2. Otherwise, if Fitzroy is at most 10 % above Arau-Puchades: **Fitzroy**, the more cautious one.
3. Otherwise **Arau-Puchades**.

A band can change its formula between before and after, which moves its RT60 by a few percent on its own. In a single band the effective RT60
can therefore rise a little. The planner never returns a plan with a longer mid-band RT60 than the untreated room.

## How the planner chooses

It adds one piece after the other, always the one with the largest benefit for its price, until the decay is in the upper part of the target and
no axis has a high flutter echo, or until a limit stops it. The same input always gives the same plan. It prefers bass traps in the
corners, unless the target is then missed.

- **Budget** (`--max-budget-usd`): the *high* end of the price range has to fit. Zero adds nothing.
- **Wall coverage** (`--max-wall-coverage-pct`, default 35): new panels and traps against all four walls, doors included.
- **Ceiling**: at most 60 %, so that lights, the door track and sprinklers keep their place.
- **Space**: nothing goes on doors, windows or existing absorbers, and nothing goes where the area is used up.
- **Not too dry**: no piece is added that brings the decay below the target.

`Limited by:` in the report names what stopped it.

| Product | Counted area, each | DIY | Bought |
|---|---|---|---|
| Superchunk corner bass trap, 0.6 m module | 0.36 m² | 40 to 70 USD | 130 to 260 USD |
| 4 inch mineral wool broadband wall panel | 0.72 m² | 35 to 60 USD | 110 to 220 USD |
| 4 inch mineral wool ceiling cloud | 0.72 m² | 45 to 80 USD | 140 to 280 USD |

**These costs are rough planning ranges** for material only, without tools, freight or tax. They are not quotes. Building instructions are in
[Build your own acoustic panels](guides/diy-acoustic-panels.md).

## Materials, targets and presets

### Materials

The absorption coefficient `alpha` is the part of the sound that a surface does not reflect: 0 is a mirror, 1 an open window.

**These are typical planning estimates from architectural acoustics, not laboratory-certified data of a product.** Real products and walls can
differ by a third. The values of the garage doors and the joists are estimates from similar panels. If you have a data sheet, compare it with the
row that you use.

| Material | 125 | 250 | 500 | 1000 | 2000 | 4000 Hz | NRC |
|---|---|---|---|---|---|---|---|
| `poured_concrete_slab` | 0.01 | 0.01 | 0.015 | 0.02 | 0.02 | 0.02 | 0.00 |
| `bare_concrete_wall` | 0.02 | 0.03 | 0.03 | 0.03 | 0.04 | 0.07 | 0.05 |
| `painted_cmu_block` | 0.1 | 0.05 | 0.06 | 0.07 | 0.09 | 0.08 | 0.05 |
| `gypsum_drywall_studs` | 0.29 | 0.1 | 0.05 | 0.04 | 0.07 | 0.09 | 0.05 |
| `insulated_steel_garage_door` | 0.15 | 0.1 | 0.07 | 0.05 | 0.04 | 0.04 | 0.05 |
| `uninsulated_metal_garage_door` | 0.22 | 0.14 | 0.09 | 0.06 | 0.05 | 0.05 | 0.10 |
| `plywood_osb_sheathing` | 0.28 | 0.22 | 0.17 | 0.09 | 0.1 | 0.11 | 0.15 |
| `exposed_wood_joists` | 0.2 | 0.16 | 0.14 | 0.12 | 0.11 | 0.1 | 0.15 |
| `glass_window` | 0.35 | 0.25 | 0.18 | 0.12 | 0.07 | 0.04 | 0.15 |
| `rubber_gym_matting` | 0.04 | 0.05 | 0.08 | 0.12 | 0.1 | 0.1 | 0.10 |
| `carpet_on_pad` | 0.08 | 0.24 | 0.57 | 0.69 | 0.71 | 0.73 | 0.55 |
| `mineral_wool_2in_panel` | 0.2 | 0.8 | 0.99 | 0.99 | 0.99 | 0.98 | 0.95 |
| `mineral_wool_4in_panel` | 0.85 | 0.99 | 0.99 | 0.99 | 0.99 | 0.97 | 1.00 |
| `superchunk_corner_bass_trap` | 0.95 | 0.99 | 0.99 | 0.99 | 0.97 | 0.95 | 1.00 |
| `perforated_slat_panel` | 0.35 | 0.75 | 0.85 | 0.6 | 0.4 | 0.3 | 0.65 |

### Targets

| Target | RT60, mid band | C50 | C80 | For |
|---|---|---|---|---|
| `garage_workshop_balanced` | 0.45 to 0.65 s | 2 to 12 dB | 5 to 18 dB | Workshop that is easy to talk in and still pleasant for music |
| `music_listening_room` | 0.35 to 0.50 s | 4 to 14 dB | 8 to 22 dB | Stereo listening at a distance |
| `home_gym_energetic` | 0.55 to 0.75 s | 1 to 11 dB | 4 to 16 dB | Lively gym in which a coach is still understood |
| `studio_nearfield` | 0.25 to 0.35 s | 7 to 22 dB | 12 to 34 dB | Dry room for mixing on near-field monitors |

### Presets

| Preset | Length x width x height | Target | Room |
|---|---|---|---|
| `two_car_bare_concrete_garage` | 6.1 x 6.1 x 2.7 m | `garage_workshop_balanced` | Two-car garage with concrete all around |
| `drywall_woodshop_garage` | 7 x 6 x 2.7 m | `garage_workshop_balanced` | Finished garage as a woodshop, with a plywood tool wall |
| `home_gym_rubber_floor` | 6 x 5.5 x 2.6 m | `home_gym_energetic` | Gym with rubber mats between concrete walls |
| `basement_listening_room` | 6.5 x 4.5 x 2.4 m | `music_listening_room` | Basement with carpet, drywall and one block wall |
| `metal_barn_workshop` | 12 x 9 x 4.2 m | `garage_workshop_balanced` | High barn with sheathed walls, open joists and metal doors |
| `treated_garage_studio` | 5.5 x 4 x 2.6 m | `studio_nearfield` | Garage studio with carpet and some panels already up |
| `single_car_project_bay` | 6 x 3.4 x 2.5 m | `garage_workshop_balanced` | Narrow bay with block walls and open joists |
| `three_car_open_shop` | 9.5 x 7 x 3 m | `garage_workshop_balanced` | Three-car shop with drywall, two doors and rubber mats at the bench |
| `cinder_block_band_room` | 5.5 x 5 x 2.7 m | `music_listening_room` | Rehearsal room of painted block with a drywall ceiling |

## Hard safety bounds

Values outside of these are **refused** with exit status 2. They are never clipped to fit, and no option widens them.

| What | Bound | Default |
|---|---|---|
| EQ gain | Cut-only: at most 0.0 dB, at least -24.0 dB | 0.0 dB |
| Limiter ceiling (`--limiter-dbfs`) | -12.0 to -0.1 dBFS | -1.0 dBFS |
| Measurement sweep (`--sweep-dbfs`) | At most -12.0 dBFS | -12.0 dBFS |
| Speaker identification (`--identify-dbfs`) | At most -20.0 dBFS | -20.0 dBFS |
| Play cap (`--play-cap-min`) | Above 0, at most 240 min | 240 min |
| Delay (`--delay-ms`) | 0.0 to 20.0 ms | 0.0 ms |

The engine itself plays nothing: it only checks these values and passes them on. The limits of the whole project are in the
[safety invariants](guides/safety-invariants.md).

And in the room:

- Use fire-rated mineral wool and fabric. Never use packing foam or bedding foam.
- Fix clouds to the structure with rated hardware, not to drywall alone.
- Keep exits, vents, heaters, electrical panels, sprinklers and the path of the door clear.
- Wear gloves, eye protection and a mask while you cut mineral wool.

### Exit status

| Status | Meaning |
|---|---|
| 0 | PASS or WARN. Also `materials` and `presets` |
| 1 | FAIL: the mid-band RT60 is more than 25 % above the target. For `plan` this is about the **treated** room |
| 2 | Invalid values, JSON or arguments |

WARN stands for a room that is a little too long, too dry, not clear enough or has a high flutter echo. Errors are one line on stderr. With
`--json`, invalid values and JSON give an object with `code` and `message` on stdout instead. Arguments that cannot be parsed, like an
unknown option, always give the line on stderr. A reader that stops early, like `| head`, does not change the status of the engine.

JSON input may have 256 KiB and 16 levels. `NaN`, `Infinity`, `true` in place of a number, and a key that is there twice are refused.

## From Python

```python
from garage_audio.room_rt60_treatment_engine import load_room, plan_room_treatment

room = load_room({'listening_distance_m': 2.5}, preset='two_car_bare_concrete_garage')
plan = plan_room_treatment(room, 'garage_workshop_balanced', max_budget_usd=600)
before, after = (plan[part]['mid_band']['effective_rt60_s'] for part in ('before', 'after'))
print(f"{plan['verdict']}: {before:.2f} s to {after:.2f} s with {plan['treatment']['total_count']} pieces")
```

It prints `FAIL: 3.75 s to 1.62 s with 9 pieces`.

`analyze_room(room, target, safety)` judges a room as it is. Both take a preset name, a dict or a `RoomSpec`, and return values that are ready
for JSON. Everything invalid raises `RoomRT60TreatmentError`, a `ValueError` with a stable `code`.

## Limits of the model

- The room is a box. Cars, shelves, lumber and people are not counted. They usually shorten the decay, so a full garage is better than its figure.
- The formulas assume that sound arrives from everywhere. Below `f_s` that is not so, and the 125 Hz row is only a rough guide there.
- An open door is not in the material list. See the [open door advisor](open-door-advisor.md).

## Next steps

1. Measure the room with the [measurement workflow](measurement-workflow.md), and compare it with the calculation in [room decay](room-decay.md).
2. Find the first reflections with the [room treatment guide](guides/room-treatment-and-diffuser-guide.md), and put the first panels there.
3. For the bass, read [room modes and standing waves](guides/room-modes-and-standing-waves-guide.md).
4. For one bass trap tuned to one frequency, use the [treatment planner](treatment-planner.md).
5. Measure again. Keep what helped.
