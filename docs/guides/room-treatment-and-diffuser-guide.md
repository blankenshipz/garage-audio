# Room treatment and diffusers for a garage

How to make a garage of bare concrete or drywall sound good: where the first reflections are, how many mineral-wool panels it takes, what
belongs in the corners and on the ceiling, and when a diffuser is the better choice. A small script plans all of it for the size of your
room, and two worked examples show real output.

> **Status:** every acoustic figure on this page is **calculated** by the code of this repository, for rooms with assumed surfaces. Nothing
> was built or measured in a real garage. The safety notes are general practice and replace neither the data sheets nor the local building and
> fire rules. The index in [docs/README.md](../README.md) does not list this page yet.

| File | What it is |
|---|---|
| [`plan_garage_treatment.py`](../../examples/room-treatment/plan_garage_treatment.py) | The script. Standard library only, uses no network, writes no file |
| [`test_treatment_plan.py`](../../examples/room-treatment/test_treatment_plan.py) | Its tests |
| [Treatment planner](../treatment-planner.md) | `garage_audio.treatment_planner`: absorption, bass traps, RT60 and the safety audit |
| [Diffuser advisor](../diffuser-advisor.md) | `garage_audio.diffuser_advisor`: QRD and skyline diffusers |
| [Room acoustics](../room-acoustics.md) | `garage_audio.room_acoustics`: room modes, Schroeder frequency and placement |

This page is about **what to put where**. For cutting, framing and mounting, see
[Build your own acoustic panels, bass traps and diffuser](diy-acoustic-panels.md).

## The short version

1. **Look at the walls first.** Mark exits, the path of the garage door, vents, outlets, the electrical panel and heaters. Nothing goes there.
2. **Place speakers and seat** before you place panels. The mirror points move with them.
3. **Treat the first reflections** on both side walls and the ceiling with 100 mm of mineral wool and an air gap.
4. **Fill the free corners** with thick absorbers. In a concrete garage this matters most.
5. **Add panels to bare walls** until the RT60 reaches the target.
6. **Then think about a diffuser** on the rear wall, if you sit far enough away.
7. **Measure**, and re-fit the EQ last.

**Absorption is not sound insulation.** Panels do not keep the sound from the neighbours: see
[neighbor noise and the open door](neighbor-noise-and-open-door.md).

## What is wrong with a bare garage

Two things, and they need different cures.

**Above the Schroeder frequency** the sound is dense enough to speak of a reverberation time, the RT60: the time in which it falls by 60 dB.
Hard parallel walls make it long, and add flutter echoes. Panels cure that.

**Below it** single room modes decide. Some notes boom and others vanish, depending on where you sit. Thin panels do nothing there. Position,
deep corner absorbers and tuned traps help.

`analyze_room_modes` gives the border between the two:

```text
Schroeder frequency = 2000 * sqrt(RT60 / volume)       (RT60 in s, volume in m3)
```

It depends on the RT60, so **treatment lowers it**: more of the bass then behaves evenly. The three presets of the script:

| Preset | Size | Surfaces | RT60 before / after | Schroeder before / after | Lowest axial mode |
|---|---|---|---|---|---|
| `two-car-workshop` | 6.1 x 6.1 x 2.7 m | `garage_concrete` | 5.13 / 0.59 s | 452 / 153 Hz | 28.11 Hz |
| `one-car-bay` | 6.1 x 3.6 x 2.4 m | `drywall_workshop` | 1.91 / 0.44 s | 380 / 182 Hz | 28.11 Hz |
| `detached-studio` | 7 x 5 x 3 m | `drywall_workshop` | 2.40 / 0.36 s | 302 / 118 Hz | 24.5 Hz |

The RT60 is the mean at 500 and 1000 Hz. Real garages have doors, shelves and a car in them and are less live than this, so
[measure](../room-decay.md) if you can.

### Concrete and drywall are different problems

Estimated RT60 in seconds for the **same** 6.1 x 6.1 x 2.7 m room, before any treatment:

| Surface preset | 63 Hz | 125 Hz | 250 Hz | 500 Hz | 1 kHz | 2 kHz | 4 kHz | Bass ratio |
|---|---|---|---|---|---|---|---|---|
| `garage_concrete` | 11.48 | 11.16 | 10.58 | 5.26 | 5.00 | 4.50 | 2.45 | 2.21 |
| `drywall_workshop` | 0.71 | 0.56 | 1.44 | 2.20 | 2.52 | 1.81 | 1.23 | 0.46 |

The bass ratio is the RT60 at 125 and 250 Hz divided by that at 500 to 2000 Hz; above 1.5 the planner warns that the room sounds boomy.

- **Drywall on studs** flexes and absorbs some bass by itself. Here the mids and highs are the problem.
- **Concrete** keeps the bass. Thin panels make it *worse in balance*: they take away the treble, and the boom stays. Corners and depth
  come first.

### Which RT60 to aim for

| Use | Target | From |
|---|---|---|
| Workshop with music | 0.40 to 0.90 s | `workshop` |
| Listening in a garage | 0.30 to 0.70 s | `garage` |
| Mixing, critical listening | 0.20 to 0.35 s | `studio_control` |

These are the [targets per room type](../room-decay.md#targets-per-room-type) of the room decay module. Do not aim lower: below 0.20 s in any band
the planner warns that the room is over-damped, and it sounds dead.

## Where everything goes

| Place | What | Size in the script | Why there | Not there if |
|---|---|---|---|---|
| Side walls, mirror points | Broadband absorber | 100 mm + 50 mm gap | Removes the early reflection that blurs the stereo image | An outlet, a switch or a door is behind it |
| Ceiling, between speakers and seat | Cloud | 100 mm + 100 mm gap | The ceiling is low and close, so its reflection is strong | The door or its opener passes there; no joist to fix it to |
| Vertical corners, front ones first | Deep porous absorber | 0.85 m wide face, 200 mm mean depth | All modes of length and width have high pressure there | Door tracks, a flue or a panel need the corner |
| Corner, for one stubborn mode | Tuned membrane trap | 0.6 x 1.2 m, 150 mm cavity | Reaches below what porous material can | You have not measured the mode yet |
| Rear wall, seat far away | QRD diffuser | 790 x 1200 x 134 mm | Breaks up the slap echo and keeps the room lively | The seat is closer than three wavelengths |
| Rear wall, seat close | Broadband absorber | 100 mm + 50 mm gap | A diffuser needs distance to work | |
| Bare facing walls | More absorbers, staggered | 100 mm + 50 mm gap | Stops flutter echoes and lowers the RT60 | The wall is damp, or it is the splash zone of the car |
| Floor | A rug between speakers and seat | Not calculated | Damps the treble of the floor reflection | Welding, grinding or a car leaves sparks or oil there |

## First reflections and the mirror method

Sit at the listening seat. Somebody slides a mirror flat along the side wall at ear height. **Where you see a speaker in the mirror, the
sound bounces to your ears**, and a panel belongs there. Each side wall has two such points, one for each speaker. Repeat it for the ceiling.

The script calculates the same points. The path hits the wall at equal angles, so with a speaker and a seat at the distances `s` and `e` from the
side wall:

```text
mirror point = speaker distance from the front wall + listening distance * s / (s + e)
```

That is plain geometry of the script. For exact delays and levels use `analyze_early_reflections(payload)` of the
[imaging advisor](../imaging-advisor.md#early-reflections), and for the distances of the speakers the
[placement suggestions](../room-acoustics.md#placement).

- Use **at least two panels side by side** on each wall, so that the point stays covered when you lean forward.
- Centre them on ear height, about 1.2 m when seated, and higher for a standing workbench.
- Treat left and right alike. A window on one side only pulls the image to it.

## Broadband panels

What one panel of `mineral_wool_45kg` absorbs of sound from all directions, 0 to 1:

| Panel | From here it works best | 63 Hz | 125 Hz | 250 Hz | 500 Hz | 1 kHz | Use |
|---|---|---|---|---|---|---|---|
| 50 mm on the wall | 1715 Hz | 0.05 | 0.14 | 0.34 | 0.63 | 0.87 | Too thin: only treble |
| 100 mm, gap 50 mm | 572 Hz | 0.23 | 0.51 | 0.79 | 0.91 | 0.92 | Walls |
| 100 mm, gap 100 mm | 429 Hz | 0.29 | 0.59 | 0.83 | 0.90 | 0.93 | Ceiling cloud |
| 200 mm, no gap | 429 Hz | 0.49 | 0.73 | 0.84 | 0.89 | 0.93 | Corners |

- **Depth decides, not density.** An air gap is free depth.
- **Mineral wool suits most garages.** It repels water. Rigid fiberglass works as well but sags when it gets wet, so keep it for a dry room.
- The names, densities and moisture notes are under [material presets](../treatment-planner.md#material-presets). They are typical values, not
  product data.

To compare your own thickness:

```sh
PYTHONPATH=. python3 -B -c "
from garage_audio.treatment_planner import calculate_porous_absorption
panel = calculate_porous_absorption(100, preset='mineral_wool_45kg', air_gap_mm=50)
print(panel['nrc'], panel['quarter_wave_hz'], panel['verdict'])
"
```

```text
0.9 571.67 pass
```

## Ceiling cloud

A garage ceiling is low, so its reflection arrives early and strong, and the bare floor below makes a flutter echo with it. Hang the
panels above the area between speakers and seat, 100 mm or more below the ceiling.

- **Fix every panel into the joists**, with rated hardware and a separate safety cable. Never use drywall anchors or glue alone overhead.
- 100 mm of wool and a gap of 100 mm take 200 mm of headroom. Under a 2.4 m ceiling, 2.2 m are left.
- Open the garage door fully before you mark the places. The door, its tracks, springs and opener need their space.
- Keep clear of lamps, heaters, sprinklers, smoke and heat detectors, and the attic hatch.
- The wool weighs about 3.2 kg for each panel, plus frame and fabric. Many garage trusses are not made to carry a load below them: ask a
  professional before you hang a large cloud.

## Corners and bass

A porous absorber works where the air moves, and that is not at the wall. In the corner a deep one gets the distance it needs. The script takes a
triangle with 0.6 m along each wall, 0.85 m wide at the face and 200 mm deep on average. It enters it as a panel with `placement`
`corner`, because the planner has no model for a triangle. So **use the figures to compare, not to predict**.

Two free corners or four, for the two-car workshop:

| Corner absorbers | 63 Hz | 125 Hz | Bass ratio | Panels in total |
|---|---|---|---|---|
| 2 | 1.89 s | 1.00 s | 1.47 | 30 |
| 4 | 1.67 s | 0.95 s | 1.42 | 26 |

### One stubborn mode: a tuned trap

Below about 80 Hz, porous material of a practical depth runs out. `design_bass_trap` sizes a closed box with a limp front panel for one frequency:

```sh
PYTHONPATH=. python3 -B -c "
from garage_audio.treatment_planner import design_bass_trap
trap = design_bass_trap(56.23, 'membrane', depth_mm=150)['trap']
print(trap['panel_mass_kg_m2'], trap['solved_for'], trap['effective_range_hz'])
"
```

```text
7.5906 panel_mass_kg_m2 [48.209, 65.585]
```

The script names the lowest axial mode from 40 Hz up. Below that, a cavity of 150 mm needs a front panel of more than 15 kg/m2, which the
planner calls heavy. **For the modes at 24 to 28 Hz, no trap of a sensible size helps: move the seat or the sub.** See
[placement](../room-acoustics.md#placement) and the [multi-sub walkthrough](multi-sub-walkthrough.md).

- `--tuned-traps 2` counts two of them in the plan. The front panel has no known fire rating, so the plan then warns about that.
- Build one and measure it. Stiffness and leaks shift the resonance.
- Never boost a null with EQ. It is a cancellation, and only heat and excursion rise.

## Diffusers

A diffuser spreads an echo in time and direction instead of removing it. It suits the rear wall of a room that already has enough absorption. It
does nothing against room modes, and the script does **not** count it in the RT60.

A QRD, also called a Schroeder diffuser, is a row of wells with depths from the squares modulo a prime number `N`:

```text
residue      = n^2 mod N, for well n = 0 to N - 1
well depth   = residue * 343 / (2 * N * f0)
band         = 0.5 * f0 to 343 / (2 * well width)
min distance = 3 * 343 / f0
```

`design_qrd_diffuser` accepts 7, 11, 13, 17, 19 or 23. With two periods, wells of 50 mm and a height of 1.2 m, as in the script:

| `N` | Design frequency | Deepest well | Width x depth | Band | Minimum seating distance | Estimated weight |
|---|---|---|---|---|---|---|
| 7 | 500 Hz | 196 mm | 790 x 208 mm | 250 to 3430 Hz | 2.06 m | 21.9 kg |
| **7** | **800 Hz** | **122 mm** | **790 x 134 mm** | **400 to 3430 Hz** | **1.29 m** | **16.3 kg** |
| 7 | 1000 Hz | 98 mm | 790 x 110 mm | 500 to 3430 Hz | 1.03 m | 14.4 kg |
| 13 | 800 Hz | 198 mm | 1462 x 210 mm | 400 to 3430 Hz | 1.29 m | 40.1 kg |
| 23 | 800 Hz | 168 mm | 2582 x 180 mm | 400 to 3430 Hz | 1.29 m | 63.1 kg |

- **The design frequency sets the distance, not the prime.** Closer than that, you hear single wells instead of an even field.
- The distance counts from the **front of the panel** to the nearest ears, also those of a guest on the sofa.
- **Upright wells** spread the sound to the left and right.
- Every one of these is too heavy for drywall anchors. Screw a French cleat into two studs, or use rated masonry anchors in concrete.
- `design_skyline_diffuser` makes a wooden block diffuser that also spreads up and down. The script does not plan it: see
  [skyline](../diffuser-advisor.md#skyline-with-the-lumber-to-buy).

## Run the planner

Run every command from the root of the checkout. `...` marks lines left out.

```sh
python3 examples/room-treatment/plan_garage_treatment.py --list-presets
python3 examples/room-treatment/plan_garage_treatment.py --preset detached-studio
python3 examples/room-treatment/plan_garage_treatment.py --length-m 7.2 --width-m 5.4 --height-m 2.6 --surface drywall_workshop
python3 examples/room-treatment/plan_garage_treatment.py --preset one-car-bay --diffuser-order 13 --diffuser-design-hz 1000
python3 examples/room-treatment/plan_garage_treatment.py --help
```

| Option | Meaning |
|---|---|
| `--preset` | Starting values: `two-car-workshop` (default), `one-car-bay` or `detached-studio` |
| `--length-m`, `--width-m`, `--height-m` | Each replaces one value of the preset. The length runs from the wall behind the speakers. 2.4 to 20 m, height 2 to 6 m |
| `--surface` | `garage_concrete`, `drywall_workshop` or `treated_studio` |
| `--target-rt60-s` | RT60 wanted at 500 and 1000 Hz |
| `--baseline-rt60-s` | Your **measured** RT60. Much better than the estimate from the surfaces |
| `--free-corners` | Vertical corners that can take an absorber, 0 to 4 |
| `--listening-distance-m` | From the seat to the line **between the speakers**. The distance to the diffuser follows from it. Default: the seat at 38 % of the length |
| `--material` | One of the [material presets](../treatment-planner.md#material-presets) |
| `--tuned-traps` | Membrane traps to count in the plan, 0 to 8 |
| `--clearance-checked` | You have looked at every place, and nothing blocks an exit, a vent or electrical equipment or is near a heat source |
| `--diffuser-order`, `--diffuser-design-hz` | Prime number and design frequency, 200 to 3000 Hz |
| `--json` | Everything, with the full results of the advisors |

**How it decides.** It adds panels in a fixed order: first reflections, the rear absorber if you sit too close for the diffuser, corners, then cloud
and wall panels in pairs. It stops when the RT60 reaches the target, or when the cloud and the wall panels each cover about a quarter of their
surface. Everything else comes from the advisors.

| Exit | Meaning |
|---|---|
| 0 | A plan was made. **Read its status**: it can be `WARN` |
| 2 | Invalid arguments: not a number, out of range, an unknown preset, or a seat outside the room |

A plan is never `PASS` before you have looked at the walls. Without `--clearance-checked` the audit warns that the clearance is not stated.

### JSON for scripts

```sh
python3 examples/room-treatment/plan_garage_treatment.py --preset one-car-bay --json
```

A part of the output:

```json
{
  "status": "warn",
  "rt60": {
    "target_s": 0.45,
    "baseline_mid_s": 1.9057,
    "treated_mid_s": 0.4384,
    "baseline_source": "surface_preset",
    "target_met": true,
    "baseline_bass_ratio": 0.4502,
    "treated_bass_ratio": 0.8812
  },
  "panel_count": 18
}
```

The summary is in `listening`, `panels`, `room_modes`, `diffuser`, `actions`, `warnings` and `advice`. The complete advisor results are under
`results` (`treatment_plan`, `tuned_trap`, `qrd_diffuser`, `placement`), and their checks under `audits`.

## Example 1: a two-car workshop

6.1 x 6.1 x 2.7 m with bare concrete everywhere. The door tracks take the two rear corners. The target is 0.6 s, because it stays a workshop.

```sh
python3 examples/room-treatment/plan_garage_treatment.py --preset two-car-workshop
```

```text
OVERALL STATUS: WARN
...
  RT60 before                5.13 s (estimated from the surfaces)
  RT60 after                 0.59 s (target met within 20 %)
  Bass ratio before / after  2.21 / 1.47 (at most 1.5)
  Treated area               24.4 m2, 23.7 % of walls and ceiling

RT60 per octave band (Eyring), in s:
  Hz         63    125    250    500   1000   2000   4000
  before  11.48  11.16  10.58   5.26   5.00   4.50   2.45
  after    1.89   1.00   0.71   0.60   0.58   0.56   0.51

Panels, mineral_wool_45kg, 30 pieces:
  First reflections     4 x 0.6 x 1.2 m, 100 mm + 50 mm gap, filling 3.2 kg each
  Corner bass traps     2 x 0.85 x 2.5 m, 200 mm + 0 mm gap, filling 19.1 kg each
  Ceiling cloud        12 x 0.6 x 1.2 m, 100 mm + 100 mm gap, filling 3.2 kg each
  More wall panels     12 x 0.6 x 1.2 m, 100 mm + 50 mm gap, filling 3.2 kg each

Bass and room modes:
  Schroeder frequency        452 Hz before, 153 Hz after
  Lowest axial modes         28.11, 28.11, 56.23, 56.23, 63.52, 84.34, 84.34, 112.46 Hz
...
Warnings:
  - Nothing in the plan absorbs the room mode at 56.23 Hz.
...
  - The length is the same as width: their axial modes pile up at the same frequencies.
```

What it means:

- **The mids are solved, the bass is not.** At 63 Hz the estimate still says 1.89 s, three times the target. The bass ratio of 1.47 is only just
  within the limit.
- **The square floor is the real handicap.** Length and width share their modes, so 28 and 56 Hz are doubled. Speakers and seat off the
  centre lines, and a second sub, do more than another ten panels.
- **30 pieces are a lot.** Start with the first reflections, the corners and half of the cloud, then measure. Tools, shelves and a car already
  absorb and scatter something that the estimate does not know.
- **In a working shop**, keep the panels away from the saw, the grinder and the welder. Fine dust in fabric burns, and sparks start it.

With four tuned traps, and after a look at every wall:

```sh
python3 examples/room-treatment/plan_garage_treatment.py --preset two-car-workshop --tuned-traps 4 --clearance-checked
```

```text
  RT60 after                 0.59 s (target met within 20 %)
  Bass ratio before / after  2.21 / 1.46 (at most 1.5)
...
  after    1.68   0.99   0.70   0.60   0.58   0.56   0.50
...
Warnings:
  - bass_traps[0]: the fire rating is not known.
```

The warning about 56.23 Hz is gone, but the RT60 at 63 Hz only falls from 1.89 to 1.68 s. That is honest: four small traps are little for 100 m3 of
concrete.

## Example 2: a one-car listening bay

6.1 x 3.6 x 2.4 m, drywall on a concrete floor. The target is 0.45 s for relaxed listening.

```sh
python3 examples/room-treatment/plan_garage_treatment.py --preset one-car-bay
```

```text
OVERALL STATUS: WARN
...
  RT60 before                1.91 s (estimated from the surfaces)
  RT60 after                 0.44 s (target met within 20 %)
  Bass ratio before / after  0.45 / 0.88 (at most 1.5)
  Treated area               15.3 m2, 22.3 % of walls and ceiling
...
  before   0.56   0.44   1.14   1.77   2.04   1.47   1.02
  after    0.50   0.33   0.42   0.44   0.44   0.40   0.36

Panels, mineral_wool_45kg, 18 pieces:
  First reflections     4 x 0.6 x 1.2 m, 100 mm + 50 mm gap, filling 3.2 kg each
  Corner bass traps     2 x 0.85 x 2.2 m, 200 mm + 0 mm gap, filling 16.8 kg each
  Ceiling cloud         6 x 0.6 x 1.2 m, 100 mm + 100 mm gap, filling 3.2 kg each
  More wall panels      6 x 0.6 x 1.2 m, 100 mm + 50 mm gap, filling 3.2 kg each
...
  Minimum seating distance   1.29 m; the seat is 3.65 m away
```

- The speakers stand 0.60 m from the front wall and 0.81 m from the side walls, and the seat 2.32 m from the front wall.
- The mirror points are 1.13 m and 1.65 m from the front wall. Two panels side by side on each wall, centred at 1.39 m, cover both.
- After the treatment, all bands lie between 0.33 and 0.50 s. **That evenness is worth more than the lowest number.**
- The seat is 3.65 m from the diffuser, so it works there.

### The same bay with the seat at the back

Many people put the sofa near the garage door. Try 4.2 m from the speakers:

```sh
python3 examples/room-treatment/plan_garage_treatment.py --preset one-car-bay --listening-distance-m 4.2
```

```text
Panels, mineral_wool_45kg, 18 pieces:
  First reflections     8 x 0.6 x 1.2 m, 100 mm + 50 mm gap, filling 3.2 kg each
  Rear wall absorber    2 x 0.6 x 1.2 m, 100 mm + 50 mm gap, filling 3.2 kg each
...
  Recommended                no, the seat is too close: absorb instead
...
  Minimum seating distance   1.29 m; the seat is 1.17 m away
...
  - The listener at 4.80 m (15.7 ft), 79% of the length, is near the three-quarter point, a modal
    null.
  - The speakers are too close together: 27 degrees.
```

- The rear wall gets an absorber instead of the diffuser.
- The two mirror points are now almost 1.3 m apart, so each wall needs two pairs.
- `--diffuser-design-hz 1000` lowers the distance to 1.03 m, and the diffuser is possible again. It then works only from 500 Hz up.
- **Moving the seat forward is the better cure**: it also solves the bass null and the narrow stereo image, and costs nothing.

## Safety and fire

The rules are those of the [treatment planner](../treatment-planner.md#safety) and of
[Build your own panels](diy-acoustic-panels.md#safety-first). A plan that states that something is blocked always fails.

### Fire rating

- **Ask for Class A to ASTM E84** (UL 723 is the same test) for everything on walls and ceilings: a flame spread index of 0 to 25 and a smoke
  developed index of at most 450. In Europe, look for a class to EN 13501-1; bare mineral wool is often A1 or A2.
- **The rating has to cover the whole panel**: fabric, wool, frame, glue and any facing. Class A wool behind untreated fabric is not a Class A
  panel. The paper on faced fiberglass burns.
- `fire_rated` in the planner is an **assumption about a class of material**, not a certificate. Keep the data sheet of what you buy.
- **ASTM E84 is not the whole story.** Codes can ask for a room corner test for fabrics and foam, or for a limit on the area. This applies above
  all to a garage that is attached to a house, rented or used for a business. Ask the local building or fire authority.
- **Never** use polyurethane foam, egg cartons, packing foam, moving blankets or untreated cotton.
- **Do not cut into the fire separation** between an attached garage and the house. Holes for fixings and cables need sealing with a suitable
  product.

### Clearance

| Keep free | How much |
|---|---|
| Exits, garage door, its emergency release and sensors, escape windows | Completely, through the whole movement of the door |
| Electrical panel | The working space the code demands. In the US that is usually 0.9 m (36 in) deep, 0.76 m (30 in) wide and 2 m (6.5 ft) high in front of it, and nothing is stored there |
| Outlets, switches, junction boxes | Never cover them. Leave them reachable |
| Heaters, flues, water heaters, hot lamps | The clearance to combustibles on the plate or in the manual. More for radiant heaters |
| Vents, combustion air, exhaust fans, detectors, sprinklers | Never cover or shield them. A blocked air supply of a gas appliance can kill by carbon monoxide |

Only when all of this is true, use `--clearance-checked`.

### Fixing

- **Overhead: into the joists**, with rated screws, lag bolts or eye bolts, and a second, independent cable.
- **On drywall: into the studs**, with a rail or a French cleat over at least two of them.
- **On concrete or block: rated masonry anchors.** Look for cables, pipes and post-tension tendons first. Never drill into a slab or wall with
  tendons without a professional.
- Weigh the finished piece. The script knows only the wool, and the diffuser advisor leaves out frame, glue and well floors.
- **Garage door springs store enough energy to kill.** Do not move, loosen or attach anything to springs, cables or tracks.
- Stand corner absorbers so that they cannot fall over, and fix the frame to the walls.

### Damp garages

- **Find the source first.** Tape plastic film to the bare concrete for two days. Drops behind it mean that moisture comes through, and that wall
  stays free.
- Use mineral wool, not cotton. Keep the air gap behind panels open at the top and the bottom.
- Frames that touch concrete: pressure-treated wood, metal studs, or a capillary break between the two. Use fasteners that
  suit treated wood, and do not use plain MDF.
- Start everything at least 100 mm above the floor, above melting snow and hose water.
- Do not wrap the wool in airtight film. It traps water and changes the absorption.
- Look behind the panels twice a year. Wet, sagging or mouldy pieces have to go.

Wear gloves, eye protection and at least an N95 or FFP2 mask when you cut mineral wool or fiberglass.

## Use it from Python

The functions behind the script, with their real signatures:

| Function | Returns |
|---|---|
| `treatment_planner.plan_room_treatment(room_dimensions_m, baseline_rt60_s=None, target_rt60_s=None, surface_preset='garage_concrete', panels=None, bass_traps=None, target_mode_hz=None)` | RT60 per band before and after, coverage, checks and a verdict |
| `treatment_planner.audit_treatment_plan(plan)` | The checks alone. Never raises |
| `treatment_planner.calculate_porous_absorption(thickness_mm, flow_resistivity_pa_s_m2=None, preset=None, air_gap_mm=0.0, frequencies_hz=None)` | Absorption of one panel |
| `treatment_planner.design_bass_trap(target_hz, trap_type='membrane', depth_mm=None, panel_mass_kg_m2=None, perforation_pct=None, hole_diameter_mm=None, panel_thickness_mm=None)` | Sizes of a tuned trap |
| `treatment_planner.material_presets()` | A copy of `MATERIAL_PRESETS` |
| `diffuser_advisor.design_qrd_diffuser(payload)`, `design_skyline_diffuser(payload)` | Cut list, band, distance and weight |
| `diffuser_advisor.audit_diffuser_plan(payload)` | Whether a result fits its inputs. Never raises |
| `room_acoustics.analyze_room_modes(length_m, width_m, height_m, *, max_freq_hz=300.0, speed_of_sound_mps=343.0, rt60_s=None)` | Modes, proportions and the Schroeder frequency |
| `room_acoustics.recommend_placement(length_m, width_m, height_m, *, front_wall_m=None, side_wall_m=None, listener_from_front_m=None, sub_count=1, speed_of_sound_mps=343.0)` | Where speakers, sub and seat go |

Invalid values raise `TreatmentPlannerError`, `DiffuserAdvisorError` or `RoomAcousticsError`, all of them a `ValueError` with a `code`. The three
steps by hand:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.diffuser_advisor import design_qrd_diffuser
from garage_audio.room_acoustics import analyze_room_modes
from garage_audio.treatment_planner import audit_treatment_plan, plan_room_treatment

panel = {'preset': 'mineral_wool_45kg', 'thickness_mm': 100, 'air_gap_mm': 50, 'width_m': 0.6, 'height_m': 1.2, 'count': 16}
plan = plan_room_treatment([6.1, 3.6, 2.4], target_rt60_s=0.45, surface_preset='drywall_workshop', panels=[panel])
rt60 = plan['rt60']['treated_mid_s']
print(plan['verdict'], rt60, plan['target']['needed_extra_absorption_m2'])
print(audit_treatment_plan(plan)['verdict'])
print(analyze_room_modes(6.1, 3.6, 2.4, rt60_s=rt60)['schroeder']['frequency_hz'])
qrd = design_qrd_diffuser({'order_n': 7, 'design_frequency_hz': 800, 'well_width_m': 0.05, 'listener_distance_m': 3.6})
print(qrd['verdict'], qrd['well_depths_m'], qrd['min_listening_distance_m'])
PY
```

```text
warn 0.5472 2.776
warn
203.79
suitable [0.0, 0.030625, 0.1225, 0.06125, 0.06125, 0.1225, 0.030625] 1.28625
```

## Measure, then change one thing

1. Measure the RT60 or save an impulse response **before** you hang anything: see
   [measure before and after](diy-acoustic-panels.md#5-measure-before-and-after).
2. Give the measured value to the script with `--baseline-rt60-s`.
3. Hang the first reflections and the corners. Measure again at the same positions.
4. Add the cloud and the wall panels in steps, and stop when it sounds and measures right. The plan is an estimate, not an order list.
5. Re-fit the EQ last, with cuts only.

## What the planner does not know

- **Position.** The RT60 formulas give the same result wherever a panel hangs. The mirror points and corners matter to the ear, not to the
  formula.
- **An uneven sound field.** A small room has one in the bass. Take 63 and 125 Hz as a direction only.
- **Your garage.** Doors, windows, shelves, a car, an open door and the edges of panels are not counted, and neither is the diffuser.
- **Whether it fits.** The script does not check whether the panels, corners and speakers get in the way of each other. Draw them on the wall
  with tape first.
- **Strength.** Nothing here judges fasteners, studs, joists or trusses.

More under [limitations of the treatment planner](../treatment-planner.md#limitations) and
[of the diffuser advisor](../diffuser-advisor.md#limitations).

## Run the tests

```sh
python3 -m unittest examples/room-treatment/test_treatment_plan.py -v
```

They compare what the script prints with what the advisors return for the same values.

## Where next

- [Build your own acoustic panels, bass traps and diffuser](diy-acoustic-panels.md): cut lists and building steps
- [Room decay, clarity and acoustic treatment](../room-decay.md): judge a measured RT60
- [Measure, improve, verify](measure-improve-verify.md): the whole loop
- [Power, grounding, climate and rack safety](power-and-rack-safety.md): circuits, humidity and dust
