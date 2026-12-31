# Speaker mounting and vibration safety in a garage

How to hang bookshelf and PA speakers from studs, block or joists so that they stay up, why hollow drywall is the wrong place for them, and
how to put a subwoofer on pads without tools, shelves and the garage door rattling along. A small script checks your numbers.

> **This is no structural approval.** The script calculates from typical values and from what you type in. It cannot see whether a
> screw hit the stud, or whether a joist is sound. If anything is in doubt, ask a qualified rigger or structural engineer.

| File | What it is |
|---|---|
| [`verify_speaker_mounts.py`](../../examples/mounting/verify_speaker_mounts.py) | The script. Standard library only, no network, plays, writes and applies nothing |
| [`test_speaker_mounts.py`](../../examples/mounting/test_speaker_mounts.py) | Its tests |

The rules and formulas are those of the [mounting advisor](../mounting-advisor.md) and the [vibration advisor](../vibration-advisor.md).

## Rules without exception

- **Never hang a speaker above people without a second, independent steel tether or cable** on its own structural anchor.
- **Fasten to structure:** a stud, solid blocking, a joist, concrete or block. Never rely on hollow drywall.
- **Keep people out from under the load** while you work, and lift with a helper.
- **Stay clear of the garage door.** Open it fully by hand and measure to its panels, tracks and opener rail before you run the opener.
- **Leave the door springs and their cables to a professional.** They are under high tension and can kill.
- **Follow the instructions of the makers** of the speaker, the bracket and the fasteners. They count more than this page.

## Choose the wall or ceiling

| You have | Do this | Watch out for |
|---|---|---|
| Wood studs | Lag screws with a pilot hole into the **centre** of the stud | A stud finder can be wrong: probe with a thin nail where the bracket will hide the hole |
| Concrete or block | Sleeve anchors, set as their maker says | Hollow cells, crumbling mortar, and holes near an edge |
| Metal studs | Metal toggles through the stud, or better, blocking or a backing board fixed to several studs | Thin steel tears. The planning values are far below those of wood |
| Ceiling joists | Rated hang points in the joists, or in solid blocking between them | Roof trusses may not be meant to carry a hung load: ask first |
| Only drywall where you want the speaker | Bridge two studs with a board and mount to the board, or use a stand | The toggle holds, and the drywall around it breaks |

If the bracket does not line up with the studs, move the speaker or add blocking. Do not put half of the screws into drywall.

## Anchors and safety factors

These are all the values that the advisor knows (`FASTENER_CAPACITY_N`). They are **ultimate (breaking) loads per fastener**, not
working loads:

| Substrate | Fastener | Pull-out | Shear |
|---|---|---|---|
| `wood_stud` | `lag_1/4` | 2500 N | 1800 N |
| `wood_stud` | `lag_5/16` | 3300 N | 2400 N |
| `wood_stud` | `lag_3/8` | 4000 N | 3000 N |
| `concrete_cmu` | `anchor_1/4_sleeve` | 1800 N | 2500 N |
| `concrete_cmu` | `anchor_3/8_sleeve` | 3000 N | 4500 N |
| `hollow_drywall` | `toggle_3/16` | 300 N | 400 N |
| `hollow_drywall` | `toggle_1/4` | 400 N | 500 N |
| `metal_stud` | `metal_toggle_1/4` | 800 N | 1000 N |

They are cautious planning estimates and not the rating of any product. They assume lag screws with a pilot hole and at least 38 mm of
thread in the centre of a sound softwood stud, sleeve anchors in hollow block, drywall of 12.7 mm (1/2 in), and a toggle through a thin
(25 gauge) steel stud. If your wall is worse, they are too high.

If you have the data of the maker, use `--fastener-pullout-n` and `--fastener-shear-n`. Enter the **ultimate** load. A "working" or "safe" load is
already divided by a safety factor, which would then count twice.

### What the safety factor means

The safety factor (SF) is the breaking load divided by the load that you put on it.

| SF | Above people | Nobody can be below (`--no-overhead-walkway`) |
|---|---|---|
| Below 5 | `FAIL` | `FAIL` |
| 5 to below 10 | `WARN` | `PASS`, with advice to aim for 10 |
| 10 or more | `PASS` | `PASS` |

A ceiling mount is always judged as above people. **5 is the minimum and 10 is the target above people.** The reserve covers what the model leaves
out, such as uneven load, vibration and age. It is not there for a heavier speaker.

### Wall: pull-out and shear

The weight tries to tip the bracket off the wall. The bracket pivots on its bottom row, so the top row alone holds it against pull-out, while all
fasteners share the shear:

```text
W           = (speaker + bracket) * 9.80665                  weight in N, masses in kg
Ft          = W * arm / (bolt spacing * top fasteners)       pull-out of each top fastener
Fv          = W / all fasteners                              shear of each fastener
combined SF = 1 / (Ft / pull-out capacity + Fv / shear capacity)
```

`arm` is the distance from the wall to the centre of gravity, and `bolt spacing` the height from the top row to the bottom row. **The combined SF
governs.** A top fastener carries both loads at once, so their shares add up (linear interaction). With 10 for tension alone and 10
for shear alone, only 5 is left.

So a short arm and a tall bracket help as much as stronger screws. An arm that swings the speaker far out does the opposite: check it fully extended.

The preset `drywall-toggle-unsafe` puts a 12 kg speaker on four fasteners. With a tether, only the fastener makes the difference: `lag_1/4` in a
wood stud gives an SF of 19.42 (`PASS`), `metal_toggle_1/4` in a metal stud 7.32 (`WARN`), and `toggle_1/4` in drywall 3.66 (`FAIL`).

### Hollow drywall: 3 kg and no more

**A speaker above 3 kg on hollow drywall is a `FAIL`, whatever the safety factor is.** Stronger toggles do not change that: the gypsum gives way,
not the bolt, and vibration works on it for years. At 3 kg or less the safety factor still has to be good enough, and a stud is still the better place.

### Tether limits

A wall mount above people without a tether is a `WARN` if the speaker alone is above 5 kg, and a `FAIL` above 15 kg. Up to 5 kg it passes, with advice to
fit one anyway. **A hung speaker without a secondary cable is always a `FAIL`**, at any mass.

### Ceiling: slings pull harder at an angle

```text
W  = (speaker + hardware) * 9.80665
T  = W / (points * cos(angle))         tension of each point; angle from the vertical
SF = ultimate load of one point / T
```

Compared with a vertical sling, the tension is 1.155 times as high at 30 degrees, 1.414 times at 45 and 1.743 times at 55. At 60 degrees it is twice
as high, and the script refuses 60 or more.

`--point-ultimate-load-n` is the **weakest part** of one point: the fastener in the joist, the eye, the shackle, the sling or the insert in the
speaker. The table of anchors above is not used here, so you have to know this value. The 2000 N of the preset is only an example. The formula
assumes that all points share the load equally, which they rarely do.

The ceiling check also looks at the room:

- **Open garage door:** 0.05 m of clearance or less is a `FAIL`, and up to 0.15 m a `WARN`.
- **Headroom:** a speaker whose bottom is below 2.1 m is a `WARN`.

## Safety cable checklist

- [ ] It is steel and rated for the job, with rated shackles or links that close. No chain from the junk drawer, cord or cable ties.
- [ ] It has **its own anchor in the structure**, not a screw of the bracket and not the same hang point.
- [ ] On the speaker it holds a point that is meant for it, not the carrying handle, the grille or the bracket.
- [ ] It holds the speaker if the bracket, its arm or any single hang point fails.
- [ ] It has **little slack**. A falling speaker loads the cable with much more than its weight.
- [ ] It has no kinks, broken strands or rust, and does not rub on a sharp edge.
- [ ] It is clear of the garage door, its tracks and the opener.
- [ ] The speaker wire carries no load, and is long enough not to become the tether.
- [ ] You check it and all bolts after the first days of music, then at regular intervals, and after any work on the door.

## Run the script

You need Python 3.13 or newer and a checkout. Run every command from its root, and pick the preset that is closest to your mount. **The presets are examples and
not your mount:** replace their values with [the options](#all-options).

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. Read every warning |
| 1 | `FAIL`. Do not mount or use it like this |
| 2 | An option is invalid, missing or does not fit the preset |

The worst check decides. A check that was skipped counts as a `WARN`, because it did not pass. `audit` works the result out a second time; it
says that the result is genuine, not that the mount is safe.

### Bookshelf speaker on a wood stud

```sh
python3 examples/mounting/verify_speaker_mounts.py --preset stud-wall-bookshelf; echo "exit status $?"
```

```text
Mount & Vibration Safety Check: stud-wall-bookshelf
Bookshelf speaker on a bracket lagged into a wood stud, with a safety tether

Wall mount (evaluate_wall_mount): PASS
  Governing safety factor: 39.18 (minimum 5, target 10)
  Load:                    8.5 kg, 83.4 N
  Fasteners:               4 x lag_5/16 in wood_stud, 2 in the top row
  Per fastener:            pull-out 55.6 of 3300 N, shear 20.8 of 2400 N
  Safety tether:           fitted
  [PASS] substrate: The substrate wood_stud is allowed for a speaker of 7 kg.
  [PASS] safety_factor: The governing safety factor is 39.18 (tension 59.38, shear 115.16, combined by linear interaction).
  [PASS] safety_tether: A safety tether is fitted.
  [PASS] audit: The result agrees with its inputs.

Recommendations:
  - A capacity comes from a cautious table and not from the data of your fastener; check the maker's ultimate loads for this wall and the depth of the thread.

Overall: PASS
Safety note: Read-only: nothing was changed. This judges stated values only and is no structural approval. Follow the instructions of the mount and fastener makers, keep people out from under the load while you work, and ask a qualified rigger or structural engineer if anything is in doubt.
exit status 0
```

An SF of 39 looks generous, but it assumes that all four lags sit in sound wood. One that missed the stud holds next to nothing.

### PA speaker below ceiling joists

```sh
python3 examples/mounting/verify_speaker_mounts.py --preset ceiling-overhead-pa; echo "exit status $?"
```

```text
Mount & Vibration Safety Check: ceiling-overhead-pa
PA speaker hung from ceiling joists, with a secondary safety cable

Ceiling mount (evaluate_ceiling_mount): PASS
  Governing safety factor: 18.59 (minimum 5, target 10)
  Load:                    19 kg, 186.3 N
  Hang points:             2 at 30 degrees, 107.6 of 2000 N each
  Safety cable:            fitted
  Clearance to open door:  0.3 m
  [PASS] safety_factor: The safety factor of each hang point is 18.59.
  [PASS] secondary_safety_cable: A secondary safety cable is fitted.
  [PASS] garage_door_clearance: The clearance to the open garage door is 0.3 m.
  [PASS] head_clearance: The bottom of the speaker is 2.3 m above the floor.
  [PASS] audit: The result agrees with its inputs.

Overall: PASS
Safety note: Read-only: nothing was changed. This judges stated values only and is no structural approval. Follow the instructions of the mount and fastener makers, keep people out from under the load while you work, and ask a qualified rigger or structural engineer if anything is in doubt.
exit status 0
```

The same speaker without its safety cable, shortened by `grep`. `${PIPESTATUS[0]}` is the exit status of the script and not of `grep`:

```sh
python3 examples/mounting/verify_speaker_mounts.py --preset ceiling-overhead-pa --no-safety-cable | grep -E 'Governing|Safety cable|\[|Overall'; echo "exit status ${PIPESTATUS[0]}"
```

```text
  Governing safety factor: 18.59 (minimum 5, target 10)
  Safety cable:            NOT FITTED
  [PASS] safety_factor: The safety factor of each hang point is 18.59.
  [FAIL] secondary_safety_cable: There is no secondary safety cable; a speaker must never hang overhead without one.
  [PASS] garage_door_clearance: The clearance to the open garage door is 0.3 m.
  [PASS] head_clearance: The bottom of the speaker is 2.3 m above the floor.
  [PASS] audit: The result agrees with its inputs.
Overall: FAIL
exit status 1
```

**The hang points still have an SF of 18.59, and it is a `FAIL` all the same.** A safety factor does not help against a shackle that works itself
loose. The cable does.

### Toggle bolts in drywall: do not do this

```sh
python3 examples/mounting/verify_speaker_mounts.py --preset drywall-toggle-unsafe; echo "exit status $?"
```

```text
Mount & Vibration Safety Check: drywall-toggle-unsafe
UNSAFE example: speaker on toggle bolts in hollow drywall, without a tether

Wall mount (evaluate_wall_mount): FAIL
  Governing safety factor: 3.66 (minimum 5, target 10)
  Load:                    13.5 kg, 132.4 N
  Fasteners:               4 x toggle_1/4 in hollow_drywall, 2 in the top row
  Per fastener:            pull-out 82.7 of 400 N, shear 33.1 of 500 N
  Safety tether:           NOT FITTED
  [FAIL] substrate: Hollow drywall must not carry a speaker of 12 kg; the limit is 3 kg, whatever the safety factor is.
  [FAIL] safety_factor: The governing safety factor is 3.66 (tension 4.83, shear 15.10, combined by linear interaction), below the minimum of 5.
  [WARN] safety_tether: A speaker of 12 kg hangs above people without a safety tether.
  [PASS] audit: The result agrees with its inputs.

Violations:
  - Hollow drywall must not carry a speaker of 12 kg; the limit is 3 kg, whatever the safety factor is.
  - The governing safety factor is 3.66 (tension 4.83, shear 15.10, combined by linear interaction), below the minimum of 5.

Warnings:
  - A speaker of 12 kg hangs above people without a safety tether.

Recommendations:
  - Fasten the bracket to a wood stud, to solid blocking between studs, or to concrete or block.
  - Use larger lags or anchors in solid structure, more top fasteners, a taller bracket or a shorter arm, and check again.
  - Fit a rated steel safety tether to its own anchor in the structure, not to the bracket.
  - A capacity comes from a cautious table and not from the data of your fastener; check the maker's ultimate loads for this wall and the depth of the thread.

Overall: FAIL
Safety note: Read-only: nothing was changed. This judges stated values only and is no structural approval. Follow the instructions of the mount and fastener makers, keep people out from under the load while you work, and ask a qualified rigger or structural engineer if anything is in doubt.
exit status 1
```

Now move the same speaker to a wood stud and add a tether. The output is shortened by `grep`:

```sh
python3 examples/mounting/verify_speaker_mounts.py --preset drywall-toggle-unsafe --substrate wood_stud --fastener-size lag_5/16 --safety-cable | grep -E 'Governing|Fasteners|\[|Overall'
```

```text
  Governing safety factor: 25.73 (minimum 5, target 10)
  Fasteners:               4 x lag_5/16 in wood_stud, 2 in the top row
  [PASS] substrate: The substrate wood_stud is allowed for a speaker of 12 kg.
  [PASS] safety_factor: The governing safety factor is 25.73 (tension 39.88, shear 72.51, combined by linear interaction).
  [PASS] safety_tether: A safety tether is fitted.
  [PASS] audit: The result agrees with its inputs.
Overall: PASS
```

A new `--substrate` needs a `--fastener-size` that suits it, or both ultimate loads.

The mass matters too: `--preset stud-wall-bookshelf --speaker-mass-kg 40` has an SF of 8.02. That is a `WARN` with exit status 0, above the minimum
but below the target. The rating of the **bracket** is not checked at all: compare it yourself.

### Subwoofer on a concrete slab

```sh
python3 examples/mounting/verify_speaker_mounts.py --preset concrete-slab-sub; echo "exit status $?"
```

```text
Mount & Vibration Safety Check: concrete-slab-sub
Subwoofer on isolation pads on a slab on grade, with loose things around it

Isolation pads (design_isolation_mount): PASS
  Pads:                    4 x sorbothane, 8.75 kg each
  Static deflection:       5.05 mm, 12.6 % of the height (limit 20 %)
  Natural frequency:       7.02 Hz
  Isolation start:         9.92 Hz
  Transmissibility:        25 Hz 0.148 (-16.6 dB) at the lowest operating frequency
  Bands:                   20 Hz 0.210 (-13.6 dB), 25 Hz 0.148 (-16.6 dB), 31.5 Hz 0.107 (-19.4 dB), 40 Hz 0.079 (-22.1 dB), 50 Hz 0.061 (-24.4 dB), 63 Hz 0.047 (-26.6 dB), 80 Hz 0.036 (-28.8 dB), 100 Hz 0.029 (-30.9 dB), 125 Hz 0.023 (-32.9 dB)
  [PASS] isolation: The mounts resonate at 7.0 Hz and isolate above 9.9 Hz only; at the lowest operating frequency of 25 Hz the level changes by -16.6 dB.
  [PASS] compression: The mounts are compressed by 5.05 mm, 12.6 % of their height; the limit is 20 %.
  [PASS] stability: The enclosure is 1.11 times as high as its base is wide, on soft mounts.
  [PASS] loading: Each mount carries 8.75 kg and deflects by 5.05 mm.
  [PASS] damping: The damping ratio is 0.2; 0.02 to 0.25 is typical.
  [PASS] audit: The result agrees with its inputs.

Garage rattle (evaluate_structure_rattle): WARN
  Peak level:              104 dB on concrete_slab_on_grade
  Rattle sources:          garage_door_track (airborne), tool_chest (airborne)
  Benefit of pads here:    low
  [WARN] rattle: A peak level of 104 dB acts on 2 known rattle sources.
  [PASS] mount_tuning: The mounts isolate above 9.9 Hz; rattle is most likely from 35 to 80 Hz.
  [PASS] audit: The result agrees with its inputs.

Warnings:
  - A peak level of 104 dB acts on 2 known rattle sources.

Recommendations:
  - Lower the level of the subwoofer until the loose parts are fixed.
  - Fit nylon rollers and tighten the bolts of tracks, brackets and hinges.
  - Renew the weatherstrip and adjust the track so that the closed door sits firmly; leave the springs and their cables to a professional.
  - Move the subwoofer away from the door.
  (4 more with --format json)

Overall: WARN
Safety note: Read-only: nothing was changed and no sound was played. This judges stated values only. Check the load rating of the mounts, lift heavy enclosures with enough people, and tether any tall or stacked enclosure so that it cannot tip or walk off its mounts.
exit status 0
```

The pads are fine, and the door still rattles. The next section explains why.

### JSON for programs

`--format json` prints everything, with all recommendations. This excerpt is **shortened** to the first 11 lines by `sed`; the whole output is one JSON object:

```sh
python3 examples/mounting/verify_speaker_mounts.py --preset ceiling-overhead-pa --no-safety-cable --format json | sed -n '1,11p'
```

```text
{
  "schema_version": 1,
  "preset": "ceiling-overhead-pa",
  "description": "PA speaker hung from ceiling joists, with a secondary safety cable",
  "applied": false,
  "live_sound_changed": false,
  "overall_status": "FAIL",
  "exit_code": 1,
  "overrides": {
    "safety_cable": false
  },
```

`inputs` and `results` follow, with one entry per advisor function, and `safety_notes`. `exit_code` is also the exit status of the script,
unless a pipe hides it.

### If an option cannot be used

The script prints one line to standard error and no report:

```sh
python3 examples/mounting/verify_speaker_mounts.py --preset stud-wall-bookshelf --speaker-mass-kg nan; echo "exit status $?"
```

```text
error: argument --speaker-mass-kg: must be a finite number, not 'nan'
exit status 2
```

An option of another kind of mount is refused in the same way, for example `--hang-points` with `stud-wall-bookshelf`.

## Decouple the subwoofer

Bass reaches a loose tool in two ways: through the floor or bench, and through the air. **Pads act on the first way only.**

### Size the pads

A subwoofer on pads is a mass on springs. How far the pads sink under its weight, the static deflection, sets the natural frequency `fn`:

```text
fn              ~ 15.76 / sqrt(deflection in mm)      in Hz
isolation start = sqrt(2) * fn                        below this the pads make vibration WORSE
so you need     fn <= f / sqrt(2)                     f is the lowest frequency that you play
```

Measure the height of a pad with and without the load; the difference is the deflection. Meeting the limit only means that the pads do no harm at `f`. In
practice, aim for `fn` at a third to a half of `f`:

| Lowest frequency `f` | Highest `fn` | Least deflection for that | Deflection for `fn` = f / 2 |
|---|---|---|---|
| 16 Hz | 11.3 Hz | 1.94 mm | 3.88 mm |
| 20 Hz | 14.1 Hz | 1.24 mm | 2.48 mm |
| 25 Hz | 17.7 Hz | 0.80 mm | 1.59 mm |
| 30 Hz | 21.2 Hz | 0.55 mm | 1.10 mm |
| 40 Hz | 28.3 Hz | 0.31 mm | 0.62 mm |

Below 1 mm the script gives a warning in any case, because such a pad is practically rigid.

| `--pad-type` | Typical damping ratio | Largest compression |
|---|---|---|
| `elastomer_pad` | 0.08 | 20 % |
| `neoprene_puck` | 0.1 | 25 % |
| `sorbothane` | 0.2 | 20 % |
| `coil_spring` | 0.02 | 50 % |

Use the data sheet of your pads instead if you have it (`--pad-damping-ratio`, `--pad-max-compression-pct`). More damping tames the resonance
and costs some isolation far above it. Real elastomers are stiffer in motion than at rest, so leave a margin.

What goes wrong, tried on the `concrete-slab-sub` preset:

| Mistake | Try it with | What happens |
|---|---|---|
| **Pads too stiff** | `--pad-deflection-mm 0.3` | `FAIL`. They isolate only above 40.7 Hz and add 7.9 dB at 25 Hz |
| **Pads underloaded**, below 1 mm of deflection | `--pad-deflection-mm 0.9` | `WARN`. Practically a rigid foot: it stops scratches and creeping, little else |
| **Pads bottomed out** | `--pad-deflection-mm 10` | `FAIL`. Compressed by 25 %, and the limit is 20 %. A crushed pad no longer isolates |
| **Enclosure tips over** | `--enclosure-height-mm 1200` | `WARN`. 2.67 times as high as wide, on soft pads |

- **More pads are not better.** Each carries less and sinks less. With `--pad-count 8` instead of 4, `fn` rises from 7.02 to 9.92 Hz.
- **If soft enough means too much compression, take a taller pad**, not a harder one. Never exceed the load rating, which the script does not know.
- **Tipping** is a warning if the enclosure is more than 2.5 times as high as its base is wide **and** the pads are soft: 3 mm or 10 % or more. Put
  the pads at the corners of a wide plinth and add anti-tip straps or a wall tether.
- **On a bench**, pads help the tools on that bench, but the subwoofer can walk off the edge. The floor is the better place. If it has to stay
  there, use pads that grip and a tether.

### Know your floor

| `--floor` | Benefit of pads | Why |
|---|---|---|
| `concrete_slab_on_grade` | `low` | Heavy and damped, so little vibration travels in it. Pads mainly stop rocking, creeping and scratches |
| `suspended_concrete` | `moderate` | It can resonate and carries bass to the rooms around it |
| `wood_joist_above_garage` | `high` | The subwoofer stands above the garage, and light joists shake what stands on them and hangs below |
| `wood_frame_shop_floor` | `high` | Light and resonant. It shakes the tool chest and the shelves on it |

On every floor but the slab on grade, you also get a warning if the pads start to isolate above 35 Hz only: they then amplify part of the rattle band.

### Why pads do not stop the garage door

A garage door is a large, light panel with loose rollers and hinges. **Bass of about 35 to 80 Hz pushes it directly through the air.** What is under the
subwoofer makes no difference to that. On a slab on grade, the advisor counts all five sources as airborne: `garage_door_track`, `tool_chest`,
`metal_shelving`, `fluorescent_fixtures` and `drywall_studs`.

To find out which way it is, lift the subwoofer onto a thick folded blanket or foam and play the same quiet sweep. If the rattle stays the same, it
is airborne. Use the lowest level that still rattles, and protect your ears.

What helps instead ([full list](../vibration-advisor.md#mitigations)):

- **Garage door:** nylon rollers, tight bolts on tracks, brackets and hinges, new weatherstrip. **Not the springs, their cables, or the
  bottom brackets that the cables pull on.**
- **Tools and shelves:** felt or neoprene liners, latched drawers, tight bolts, and shelving anchored to the wall.
- **Lights and drywall:** power off, then fix tubes, covers and lenses. Screw loose drywall to the studs.
- **Everything at once:** move the subwoofer away from the door, or turn it down.

A high-pass filter helps against airborne rattle only if it is set above 35 Hz, and that costs deep bass.

The rattle status goes by the peak level (`--sub-peak-spl-db`): `WARN` from 100 dB and `FAIL` from 110 dB. It is one step worse for the door track if the
subwoofer is near the door, and one step worse from three sources on. So `--near-garage-door` alone turns the preset into a `FAIL`. Without any known
source it is a `PASS`, or a `WARN` from 110 dB. These steps are rules of thumb, not a simulation of your garage.

## All options

`--help` prints this list too. An option that does not belong to the preset is refused. Allowed ranges are in the input tables of the advisors:
[wall](../mounting-advisor.md#wall-input), [ceiling](../mounting-advisor.md#ceiling-input), [pads](../vibration-advisor.md#mount-input) and
[rattle](../vibration-advisor.md#rattle-input).

| Options | Meaning |
|---|---|
| `--preset`, `--format`, `--help` | The mount to start from (required); `table` (default) or `json`; the help (also `-h`) |
| `--speaker-mass-kg` | Every preset: mass of the speaker or subwoofer |
| `--safety-cable`, `--no-safety-cable` | Wall and ceiling: an independent steel tether or cable is fitted, or not |
| **Wall presets** | |
| `--bracket-mass-kg`, `--cantilever-arm-m`, `--bolt-spacing-m` | Mass of the bracket; from the wall to the centre of gravity; from the top row of fasteners to the bottom row |
| `--top-fasteners`, `--total-fasteners` | Fasteners in the top row, and all of them |
| `--substrate`, `--fastener-size` | What the fasteners sit in, and their size, from the [table](#anchors-and-safety-factors) |
| `--fastener-pullout-n`, `--fastener-shear-n` | Ultimate loads of one fastener, instead of the table |
| `--overhead-walkway`, `--no-overhead-walkway` | People can be below, or not |
| **Ceiling preset** | |
| `--hardware-mass-kg`, `--hang-points`, `--bridle-angle-deg` | Frame, slings and shackles; number of points; slings from the vertical, below 60 |
| `--point-ultimate-load-n` | Ultimate load of the weakest part of one point |
| `--ceiling-height-m`, `--speaker-bottom-height-m` | From the floor to the ceiling, and to the bottom of the speaker |
| `--garage-door-clearance-m` | To the open door, its tracks and opener rail. Negative is an overlap; `unknown` skips the check, which is a `WARN` |
| **Subwoofer preset** | |
| `--pad-type`, `--pad-count`, `--pad-height-mm` | Type and number of the pads, and their height without load |
| `--pad-stiffness-n-per-m`, `--pad-deflection-mm` | Stiffness of one pad, or instead its deflection under the load |
| `--pad-damping-ratio`, `--pad-max-compression-pct` | By default typical for the type |
| `--enclosure-height-mm`, `--base-width-mm` | Height of the subwoofer, and the narrowest side of its base |
| `--min-operating-hz`, `--high-pass-hz` | Lowest frequency that is played; high-pass filter, which does not change the first |
| `--floor`, `--sub-peak-spl-db` | See [Know your floor](#know-your-floor); peak level of the subwoofer |
| `--rattle-sources` | Loose things, separated by spaces. Replaces those of the preset; may be empty |
| `--near-garage-door`, `--no-near-garage-door` | The subwoofer is near the door, or not |

## Before you let go of the speaker

1. The script does not say `FAIL` for **your** values, and you have read every warning.
2. Every fastener sits in solid structure. You felt each one bite.
3. The bracket, the shackles and the inserts in the speaker are rated for the load.
4. The tether or safety cable is fitted, and you went through [its checklist](#safety-cable-checklist).
5. The garage door opens fully by hand without coming near the speaker or its cables.
6. Nobody stands below while you slowly transfer the weight.

Not judged by the script: the strength of the bracket, prying, edge distances, corrosion, fatigue, earthquakes, or a person who hangs on the
speaker. More under the limitations of the [mounting](../mounting-advisor.md#limitations) and the
[vibration advisor](../vibration-advisor.md#limitations). For a speaker on a floor stand, use the
[stand check](../mounting-advisor.md#stand) of the mounting advisor.

## Run the tests

```sh
python3 -m unittest examples/mounting/test_speaker_mounts.py
```
