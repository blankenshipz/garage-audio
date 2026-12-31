# Speaker Mounting and Vibration Isolation Guide

The bookshelf speaker over the workbench has hung on four drywall toggles for a year. Nobody touched it, and one evening it is on the
floor. Next to it stands a subwoofer on rubber feet sold as "isolation", and the floor shakes more than it did before. Both have the same
cause: **somebody trusted a part without doing the sum.** This guide does the sums, for walls, ceilings, stands and pads, with a small
verifier that you can run on your own numbers.

> **This is a planning aid and no structural-engineering sign-off.** The verifier calculates from the values you type in. It has never seen
> your wall, your joists or your screws, and a `PASS` does not approve a mount. A falling speaker can kill. If anything is in doubt, or the
> load hangs above other people, ask a qualified rigger or structural engineer.

| You want to | Go to |
|---|---|
| Know why the drywall anchor let go | [Why hollow drywall anchors fail](#why-hollow-drywall-anchors-fail) |
| Understand 5:1 and 10:1 | [What the safety factor means](#what-the-safety-factor-means) |
| Hang a PA speaker from the joists | [Overhead: points, slings and the second cable](#overhead-points-slings-and-the-second-cable) |
| Find out why pads made the bass worse | [How isolation pads really work](#how-isolation-pads-really-work) |
| Stop a stand from tipping over | [Floor stands: the bump test](#floor-stands-the-bump-test) |
| Silence the tool chest | [Garage rattle](#garage-rattle) |
| Check your own numbers | [Use the verifier](#use-the-verifier) |
| Turn a `FAIL` into a plan | [Walkthrough: fix a FAIL](#walkthrough-fix-a-fail) |
| Know how far to trust the result | [What the verifier does not check](#what-the-verifier-does-not-check) |

| File | What it is |
|---|---|
| [`verify_speaker_mount.py`](../../examples/mounting-vibration/verify_speaker_mount.py) | The verifier used here. Read-only, standard library only, no network; it plays, writes and applies nothing |
| [`test_speaker_mount.py`](../../examples/mounting-vibration/test_speaker_mount.py) | Its tests |
| [Mounting advisor](../mounting-advisor.md) | The reference for `garage_audio.mounting_advisor`: walls, ceilings and stands |
| [Vibration advisor](../vibration-advisor.md) | The reference for `garage_audio.vibration_advisor`: pads and rattle |
| [Speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md) | An older, related guide with another script, `verify_speaker_mounts.py`. The options of the two scripts differ |

## Safety first

- **Never hang a speaker above people without a second, independent steel cable** on its own anchor in the structure.
- **Fasten to structure:** a stud, solid blocking, a joist, concrete or block. Drywall is a wall covering.
- **Keep people out from under the load** while you work, and lift with a helper.
- **Look for pipes and cables before you drill**, and switch off the circuit if one may be near.
- **Open the garage door fully by hand and measure** before you run the opener under a new speaker. Leave the door springs and their
  cables to a professional: they are under high tension.
- **The instructions of the makers count more than this page**, and so does the building code.

## Why hollow drywall anchors fail

Three things work against the anchor at the same time.

**1. The bracket is a lever.** The speaker hangs in front of the wall, so the bracket tries to rotate about its bottom edge and pulls the
top fasteners straight out. With the weight `W`, the arm `a` from the wall to the centre of gravity, the vertical spacing `s` of the
fasteners and `n_top` fasteners in the top row:

```text
pull-out per top fastener = W * a / (s * n_top)
shear per fastener        = W / (all fasteners)
```

If the arm is longer than the spacing, the top row is pulled with **more than the weight of the speaker**. The label on the packet of
anchors often names a load that hangs flat against the wall, which is a different and much kinder case.

**2. Gypsum is weak.** A toggle bolt is steel and hardly ever breaks. The drywall around it does: it crushes, and the toggle comes out
through the hole.

**3. A speaker is never at rest.** Bass, a slamming garage door and the compressor load the anchor again and again. Gypsum does not spring
back. The hole can grow a little each time, the bracket sags, the arm gets longer, and the pull rises. That is why "it has held for a year"
proves little. The verifier does **not** calculate this wear. It is a reason to stay far away from the limit.

Here is the 12 kg speaker on four toggles:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset drywall-anchors
```

```text
Speaker Mount Verifier: drywall-anchors
UNSAFE example: 12 kg speaker on toggle anchors in hollow drywall, without a tether
Status: FAIL

Wall mount: FAIL
  Load:                 13.5 kg, 132.4 N
  Per fastener:         110.3 N pull-out in the top row, 33.1 N shear
  Capacity:             400 N pull-out (lookup), 500 N shear (lookup)
  [fail] substrate: Hollow drywall must not carry a speaker of 12 kg; the limit is 3 kg, whatever the safety factor is.
  [fail] safety_factor: The governing safety factor is 2.92 (tension 3.62, shear 15.10, combined by linear interaction), below the minimum of 5.
  [warn] safety_tether: A speaker of 12 kg hangs above people without a safety tether.
  - Fasten the bracket to a wood stud, to solid blocking between studs, or to concrete or block.
  - Use larger lags or anchors in solid structure, more top fasteners, a taller bracket or a shorter arm, and check again.
  - Fit a rated steel safety tether to its own anchor in the structure, not to the bracket.
  - A capacity comes from a cautious table and not from the data of your fastener; check the maker's ultimate loads for this wall and the depth of the thread.
  Audit: ok, the result belongs to its inputs

Notes:
  - The presets are made-up examples, not products. Use the data sheets of your own speaker, bracket, fasteners and mounts.
  - The advisor cannot see whether a fastener really sits in sound structure. Capacities are ULTIMATE (breaking) loads, and the advisor applies the safety factor to them itself.

Safety note: Read-only: nothing was changed. This judges stated values only and is no structural approval. Follow the instructions of the mount and fastener makers, keep people out from under the load while you work, and ask a qualified rigger or structural engineer if anything is in doubt.
Result: FAIL
```

Read the three findings separately. The safety factor of 2.92 is below 5, but the line above it matters more: above 3 kg the advisor refuses
hollow drywall **whatever the safety factor is**, so more toggles do not help. And a tether alone does not rescue the plan either: the
missing tether is only the `[warn]`.

### What each wall can take

These are all the capacities that the advisor knows. They are **ultimate (breaking) loads per fastener** and not working loads:

| `--substrate` | `--fastener-size` | Pull-out | Shear | Assumes |
|---|---|---|---|---|
| `wood_stud` | `lag_1/4` | 2500 N | 1800 N | Pilot hole, at least 38 mm of thread in the centre of a sound softwood stud |
| `wood_stud` | `lag_5/16` | 3300 N | 2400 N | The same |
| `wood_stud` | `lag_3/8` | 4000 N | 3000 N | The same |
| `concrete_cmu` | `anchor_1/4_sleeve` | 1800 N | 2500 N | Hollow block, the weaker case |
| `concrete_cmu` | `anchor_3/8_sleeve` | 3000 N | 4500 N | The same |
| `metal_stud` | `metal_toggle_1/4` | 800 N | 1000 N | A thin (25 gauge) steel stud |
| `hollow_drywall` | `toggle_1/4` | 400 N | 500 N | Drywall of 12.7 mm (1/2 in). Speakers up to 3 kg only |
| `hollow_drywall` | `toggle_3/16` | 300 N | 400 N | The same |

They are cautious planning estimates and not the rating of any product. If your wall is worse than the last column says, they are too high.
One 5/16 in lag in a stud is worth about eight 1/4 in toggles in pull-out.

### Mount it properly

| Your wall | Do this | Watch out for |
|---|---|---|
| Wood studs | Lags with a pilot hole in the **centre** of the stud, one above the other | A stud is only about 38 mm wide. In a plate with four holes, usually just one vertical pair hits it. Count only that pair |
| Studs in the wrong place | Screw a board or plywood across two or more studs, and the bracket to that | The screws of the board carry the load now, so they need the same care |
| Block or concrete | Sleeve anchors, set as their maker says | Crumbling mortar, hollow cells, edges and cracks |
| Metal studs | Solid blocking or a backing board across several studs | Thin steel tears |
| Only drywall | A floor stand, or a shelf that is screwed to the studs | See above |

This is the first preset, a 6.5 kg bookshelf speaker on two lags in one stud (excerpt):

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset wood-stud-bookshelf
```

```text
...
Wall mount: PASS
  Load:                 8 kg, 78.5 N
  Per fastener:         95.9 N pull-out in the top row, 39.2 N shear
  Capacity:             3300 N pull-out (lookup), 2400 N shear (lookup)
  [pass] substrate: The substrate wood_stud is allowed for a speaker of 6.5 kg.
  [pass] safety_factor: The governing safety factor is 22.02 (tension 34.41, shear 61.18, combined by linear interaction).
  [pass] safety_tether: A safety tether is fitted.
...
```

## What the safety factor means

```text
safety factor = load at which the part breaks / load that the part carries
```

A factor of 5 means that the part would break at five times the load **on paper**. It does not mean "five times safer than needed". The
margin is there to be used up by everything that the paper leaves out: a knot in the stud, a pilot hole that is too wide, a load that hangs
on one screw instead of two, bass and bumps, ten years of damp winters.

| Factor | Verdict on a wall | Verdict on a ceiling |
|---|---|---|
| Below 5 | `FAIL` | `FAIL` |
| 5 to below 10 | `WARN` if people can be below, else a remark only | `WARN` |
| 10 or more | `PASS` for this check | `PASS` for this check |

So **5:1 is the minimum and 10:1 is recommended above people**. Both follow common practice in overhead rigging. A maker, an insurer or
the local code can demand more, and then that counts.

- **The factor of a wall is a combined one.** A top fastener is pulled out and sheared off at once, so the advisor adds both shares:
  `1 / (pull-out load / pull-out capacity + shear load / shear capacity)`. The result is never above the worse of the two.
- **Enter ultimate loads, not working loads.** A "WLL" or "safe working load" is already divided by a safety factor. If you enter it, the
  margin counts twice and the result looks worse than it is. Ask the maker for the breaking load and do not guess it.
- **The weakest part decides.** A shackle for a tonne on a hook for 20 kg is a hook for 20 kg.

### A long arm eats the margin

A 14 kg speaker on a swivel arm, on four 1/4 in sleeve anchors in a block wall (excerpt):

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset masonry-long-arm
```

```text
...
Wall mount: WARN
...
  Per fastener:         187.6 N pull-out in the top row, 41.7 N shear
...
  [pass] substrate: The substrate concrete_cmu is allowed for a speaker of 14 kg.
  [warn] safety_factor: The governing safety factor is 8.27 (tension 9.59, shear 59.98, combined by linear interaction); at least 10 is recommended above people.
  [pass] safety_tether: A safety tether is fitted.
  - Aim for a safety factor of 10 or more. Use larger lags or anchors in solid structure, more top fasteners, a taller bracket or a shorter arm, and check again.
...
```

It is above the minimum and below the recommendation, so it is a `WARN`. Moving the speaker 15 cm closer to the wall is enough, with the
same anchors:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset masonry-long-arm --arm 0.3
```

```text
...
Wall mount: PASS
...
  Per fastener:         125.0 N pull-out in the top row, 41.7 N shear
...
  [pass] safety_factor: The governing safety factor is 11.60 (tension 14.39, shear 59.98, combined by linear interaction).
...
```

The arm and the spacing of the fasteners are the cheapest things to improve. A taller wall plate does as much as a shorter arm.

## Overhead: points, slings and the second cable

A PA speaker below the joists keeps the floor free. It is also the one speaker in the garage that hangs above heads, so it gets the
strictest rules.

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset ceiling-pa-safety-cable
```

```text
Speaker Mount Verifier: ceiling-pa-safety-cable
PA speaker hung from two ceiling joist points, with a secondary safety cable
Status: PASS

Ceiling mount: PASS
  Load:                 16.5 kg, 161.8 N
  Per hang point:       86.1 N of 2200 N
  [pass] safety_factor: The safety factor of each hang point is 25.55.
  [pass] secondary_safety_cable: A secondary safety cable is fitted.
  [pass] garage_door_clearance: The clearance to the open garage door is 0.4 m.
  [pass] head_clearance: The bottom of the speaker is 2.3 m above the floor.
  Audit: ok, the result belongs to its inputs

Notes:
  - The presets are made-up examples, not products. Use the data sheets of your own speaker, bracket, fasteners and mounts.
  - The advisor cannot see whether a fastener really sits in sound structure. Capacities are ULTIMATE (breaking) loads, and the advisor applies the safety factor to them itself.

Safety note: Read-only: nothing was changed. This judges stated values only and is no structural approval. Follow the instructions of the mount and fastener makers, keep people out from under the load while you work, and ask a qualified rigger or structural engineer if anything is in doubt.
Result: PASS
```

### Joists and points

- **Use rated hang points, in the joist or in solid blocking between joists**, as the maker of the point says. A screw hook in the ceiling
  drywall is not a hang point.
- **Ask before you load a roof truss.** Many are designed for the roof and the ceiling only. Do not drill or notch them.
- **`--point-ultimate-load` is for the weakest part** of the whole chain: joist fastener, eye, shackle, sling, and the thread in the
  speaker. Many cabinets have no thread that is made for hanging; never hang a speaker by its handles.
- **The verifier shares the load equally between the points.** If one sling is a little short, it carries far more. To be careful, check
  the plan with one point too.

That careful check, with one straight sling and a weaker point of 1000 N (excerpt):

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset ceiling-pa-safety-cable \
  --hang-points 1 --bridle-angle 0 --point-ultimate-load 1000
```

```text
...
Ceiling mount: WARN
...
  Per hang point:       161.8 N of 1000 N
  [warn] safety_factor: The safety factor of each hang point is 6.18; at least 10 is recommended above people.
...
```

### Slings pull harder at an angle

Each sling must hold its share of the weight **and** pull against the other one. The tension is the straight one divided by `cos(angle)`,
with the angle measured from the vertical:

| Angle from the vertical | 0° | 20° | 45° | 55° | 60° |
|---|---|---|---|---|---|
| Tension compared with a straight sling | 1.00 x | 1.06 x | 1.41 x | 1.74 x | 2.00 x, refused by the verifier |

At a shallow angle the joist fastener is also pulled sideways, which many points are not rated for. The verifier does not judge the
direction of the pull.

### The secondary safety cable

The same speaker with the same safety factor, but without the cable (excerpt):

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset ceiling-pa-no-cable
```

```text
...
Ceiling mount: FAIL
...
  [pass] safety_factor: The safety factor of each hang point is 25.55.
  [fail] secondary_safety_cable: There is no secondary safety cable; a speaker must never hang overhead without one.
  [pass] garage_door_clearance: The clearance to the open garage door is 0.4 m.
  [pass] head_clearance: The bottom of the speaker is 2.3 m above the floor.
  - Fit a rated steel safety cable with little slack to a separate structural point.
...
Result: FAIL
```

**A factor of 25.55 does not replace the cable.** The factor is about parts that are strong enough. The cable is for everything else: the
forgotten split pin, the wrong thread, the cracked casting, the helper who opens the wrong shackle.

1. **Own anchor.** Fix it to another structural point. On the same hook it falls together with the speaker.
2. **Steel and rated**, with rated ends. No cable ties, rope, chain from the hardware bin or carabiner from a key ring.
3. **Through the frame or a rated point of the speaker**, not through a handle or the bracket that it is meant to back up.
4. **Hardly any slack.** This matters more than people think.

Why slack matters, as a calculation by hand that the verifier does not do: 16.5 kg weigh 161.8 N. If the cable stops the fall within 10 mm,
the average force is `weight * (slack + 10 mm) / 10 mm`. With 20 mm of slack that is about 485 N. With 300 mm of slack it is about 5000 N,
more than twice what the 2200 N point in this example can take. The 10 mm are an assumption, and the peak is higher than the average.

For the wall presets this cable is the option `--safety-tether`. If people can be below, a missing tether is a `WARN` above 5 kg and a `FAIL`
above 15 kg. On a ceiling a missing cable is always a `FAIL`.

### The garage door comes to the speaker

An open sectional door lies exactly where a ceiling speaker likes to hang. A clearance of 0.05 m or less is a `FAIL`, and up to and with 0.15 m it
is a `WARN`. Measure with the door open, to its panels, tracks and opener rail. A speaker whose lower edge is less than 2.1 m above the
floor gets a `WARN` as well.

**If you do not know the clearance, the check is skipped, and a skipped check does not change the status:**

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset ceiling-pa-safety-cable --door-clearance unknown
```

```text
...
Status: PASS
...
  [pass] safety_factor: The safety factor of each hang point is 25.55.
  [pass] secondary_safety_cable: A secondary safety cable is fitted.
  [skipped] garage_door_clearance: The clearance to the open garage door is not given.
  [pass] head_clearance: The bottom of the speaker is 2.3 m above the floor.
  - Open the garage door fully and measure the clearance to its panels, tracks and opener rail.
...
  - Not checked, ceiling mount, garage_door_clearance: The clearance to the open garage door is not given.
...
Result: PASS
```

This `PASS` says nothing about the door. Look for `[skipped]` and `Not checked` before you trust a result.

## How isolation pads really work

A subwoofer on pads is a weight on a spring. Push it down, let go, and it bounces at its **natural frequency** `fn`. Everything about pads
follows from this one number:

```text
fn              = sqrt(stiffness of one pad / mass on one pad) / (2 * pi)
                = about 15.76 / sqrt(static deflection in mm)
isolation above = sqrt(2) * fn = about 1.41 * fn
```

The second form is the handy one: **you can estimate `fn` with a ruler.** Measure how far the pads sink under the subwoofer.

**Transmissibility** is how much of the vibration arrives on the other side of the pad, compared with no pad at all:

| Frequency | What the pad does |
|---|---|
| Far below `fn` | Nothing. The subwoofer and the floor move together |
| Near `fn` | **Resonance: the pad amplifies**, and the more so the less damping it has |
| At `sqrt(2) * fn` | Exactly nothing, for every damping. Isolation starts here |
| Well above | It isolates, better and better with rising frequency |

A pad that isolates "bass" must therefore resonate **well below the lowest note that you play**.

### Why a stiff pad makes it worse

Thin, hard pads feel solid, and they are the usual mistake:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset thin-pad-sub
```

```text
Speaker Mount Verifier: thin-pad-sub
BROKEN example: subwoofer on thin, rigid pads that amplify its lowest octave
Status: FAIL

Isolation mounts: FAIL
  Natural frequency:    36.8 Hz, isolates above 52.0 Hz
  Per mount:            7.50 kg, 400000 N/m, 0.18 mm deflection
  For isolation:        at most 92527 N/m, at least 0.80 mm deflection
  [fail] isolation: The mounts resonate at 36.8 Hz and isolate above 52.0 Hz only; at the lowest operating frequency of 25 Hz the level changes by +5.3 dB.
  [pass] compression: The mounts are compressed by 0.18 mm, 3.1 % of their height; the limit is 20 %.
  [pass] stability: The enclosure is 1.14 times as high as its base is wide, on firm mounts.
  [warn] loading: Each mount carries 7.50 kg and deflects by 0.18 mm: it is practically rigid at subwoofer frequencies.
  [pass] damping: The damping ratio is 0.08; 0.02 to 0.25 is typical.
  - Use softer mounts, at most 92527.541 N/m each, that deflect at least 0.80 mm under this load; or raise the high-pass frequency, or place the enclosure elsewhere.
  - Use fewer or softer mounts that are sized for this load, or accept them as pads against scratches and creeping only.
  Audit: ok, the result belongs to its inputs

Notes:
  - The presets are made-up examples, not products. Use the data sheets of your own speaker, bracket, fasteners and mounts.
  - Elastomers are stiffer in motion than at rest, so the real natural frequency is higher than stated. Leave a margin.

Safety note: Read-only: nothing was changed and no sound was played. This judges stated values only. Check the load rating of the mounts, lift heavy enclosures with enough people, and tether any tall or stacked enclosure so that it cannot tip or walk off its mounts.
Result: FAIL
```

The pads sink by 0.18 mm only. So they resonate at 36.8 Hz, in the middle of the range of a subwoofer. These are the levels per band,
taken from the `--json` output of two presets with the same subwoofer (`bands` in the result; positive means amplified):

| Level in dB at | 20 Hz | 25 Hz | 31.5 Hz | 40 Hz | 50 Hz | 63 Hz | 80 Hz | 100 Hz |
|---|---|---|---|---|---|---|---|---|
| Stiff pads, `thin-pad-sub` | +3.0 | +5.3 | +10.6 | +12.0 | +1.3 | -5.5 | -11.0 | -15.4 |
| Soft pads, `isolated-floor-sub` | -7.3 | -12.1 | -16.5 | -20.7 | -24.2 | -27.6 | -30.7 | -33.4 |

The stiff pads amplify everything from 20 to 50 Hz, with 12 dB at 40 Hz, where kick drums and bass guitars live. The soft ones isolate
throughout. **No pad at all, 0 dB, is better than the wrong pad.**

You can print these numbers yourself:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset thin-pad-sub --json |
  python3 -c "import json, sys
for band in json.load(sys.stdin)['sections']['isolation']['result']['bands']:
    print(band['frequency_hz'], 'Hz', round(band['transmissibility_db'], 1), 'dB')"
```

```text
20.0 Hz 3.0 dB
25.0 Hz 5.3 dB
31.5 Hz 10.6 dB
40.0 Hz 12.0 dB
50.0 Hz 1.3 dB
63.0 Hz -5.5 dB
80.0 Hz -11.0 dB
100.0 Hz -15.4 dB
125.0 Hz -19.4 dB
```

### What to look for in a pad

- **Load each pad correctly.** Pads are made for a range of load. Too little weight on a pad is as bad as a pad that is too hard: it does
  not sink and is practically rigid. The verifier warns below 1 mm of deflection.
- **More pads are not better.** Twice as many pads carry half the load each, sink half as far and resonate 1.41 times higher. With 8 instead
  of 4 of the good pads (excerpt):

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset isolated-floor-sub --mounts 8
```

```text
...
Isolation mounts: PASS
  Natural frequency:    15.4 Hz, isolates above 21.7 Hz
  Per mount:            3.75 kg, 35000 N/m, 1.05 mm deflection
...
  [pass] isolation: The mounts resonate at 15.4 Hz and isolate above 21.7 Hz only; at the lowest operating frequency of 25 Hz the level changes by -4.1 dB.
...
```

- **Do not crush them.** A pad that is pressed too far gets hard. The limits here are 20 % of the height for `elastomer_pad` and
  `sorbothane`, 25 % for `neoprene_puck` and 50 % for `coil_spring`. Soft pads must therefore be **tall**.
- **Damping is a trade.** More of it tames the resonance and gives away some isolation. For the good pads, the peak at `fn` falls from +16.0
  to +8.6 dB with `--mount-type sorbothane`, and the isolation at 25 Hz from 12.1 to 10.2 dB.
- **Leave a margin.** Rubber is stiffer in motion than at rest, so the real `fn` is **higher** than a ruler or a static data sheet says. Ask
  the maker for the dynamic stiffness. If there is none, try a pessimistic value. Here is one and a half times the stiffness, which is an
  assumption and not a property of any pad (excerpt):

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset isolated-floor-sub --stiffness 52500
```

```text
...
Isolation mounts: PASS
  Natural frequency:    13.3 Hz, isolates above 18.8 Hz
...
  [pass] isolation: The mounts resonate at 13.3 Hz and isolate above 18.8 Hz only; at the lowest operating frequency of 25 Hz the level changes by -7.7 dB.
...
```

- **Keep tall enclosures from tipping.** Soft pads let a narrow tower rock. If it is more than 2.5 times as high as its base is wide and the
  pads are soft, the verifier warns. Use a wide plinth with the pads at its corners, and a strap to the wall.

The same sums work for the monitor on the workbench, which otherwise shakes the vice and the jars of screws (excerpt):

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset workbench-monitor
```

```text
...
Isolation mounts: PASS
  Natural frequency:    12.8 Hz, isolates above 18.1 Hz
  Per mount:            2.00 kg, 13000 N/m, 1.51 mm deflection
...
  [pass] isolation: The mounts resonate at 12.8 Hz and isolate above 18.1 Hz only; at the lowest operating frequency of 45 Hz the level changes by -19.9 dB.
...
```

### What pads cannot do

They act on vibration that travels **through the structure**. Bass in the air goes around them. On a concrete slab on the ground there is little
structural vibration to stop, and the verifier says so: `benefit of mounts: low`. On a framed floor, or in a room above the garage, pads help
most. For the neighbours, read [Neighbor noise and the open door](neighbor-noise-and-open-door.md).

## Floor stands: the bump test

A stand needs no holes, and is the best answer for a rented garage. But somebody will walk into it with a sheet of plywood.

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset tripod-tip-over
```

```text
...
Floor stand: FAIL
  Centre of gravity:    1.42 m above the floor
  Moments:              59.3 Nm resisting, 72.0 Nm overturning
  [fail] tip_over: The safety factor against tipping by a push of 45 N is 0.82, below the minimum of 1.5.
  [pass] static_tilt: The stand tips over by itself when tilted by 10.97 degrees.
  - Use a wider base, lower the speaker, or put ballast on the base. Keep people and cables clear of it.
...
```

(Excerpt.) The push of 45 N is about the weight of a 4.6 kg object, so no great force. The verifier compares two moments: the push at the height
of the speaker, and the weight on the lever arm of the base. A factor below 1.5 is a `FAIL`, and below 2.5 a `WARN`.

**A tripod is weaker than it looks.** It tips over the line between two feet, which is only **half** the distance from the centre to a foot.
The static tilt check passes here, and the stand still falls over. Lower speaker, ballast near the floor and a wider base fix it together:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset tripod-tip-over \
  --speaker-cg-height 1.2 --stand-mass 24 --stand-cg-height 0.2 --base-radius 0.7
```

```text
...
Floor stand: PASS
  Centre of gravity:    0.63 m above the floor
  Moments:              144.2 Nm resisting, 54.0 Nm overturning
  [pass] tip_over: The safety factor against tipping by a push of 45 N is 2.66.
  [pass] static_tilt: The stand tips over by itself when tilted by 29.10 degrees.
...
```

(Excerpt.) `--stand-mass` includes the ballast, here about 20 kg on the legs. Do not load a stand beyond the rating of its maker, and tape
the cables to the floor: a pulled cable is a push, too.

## Garage rattle

Rattle needs a loose part and something that shakes it, through the floor or through the air. The path decides what helps:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset loud-shop-rattle
```

```text
...
Garage rattle: WARN
  Floor:                wood_frame_shop_floor, benefit of mounts: high
  tool_chest:           warn, path: structure_borne
  metal_shelving:       warn, path: both
  [warn] rattle: A peak level of 104 dB acts on 2 known rattle sources.
  [pass] mount_tuning: The mounts isolate above 15.4 Hz; rattle is most likely from 35 to 80 Hz.
...
  - Line the drawers with felt or neoprene, and latch them.
  - Secure loose tools, handles and casters.
  - Put felt or neoprene liners on the shelves and under loose items.
  - Tighten the shelf bolts and anchor the shelving to the wall.
...
  - Do not expect isolation mounts to stop the airborne part of: metal_shelving. Fix the loose parts, move the subwoofer or lower its level.
...
```

(Excerpt, the pads of this preset pass.) Good pads do not make this garage quiet. The rest is felt in the drawers, tight shelf bolts and a
lower level. These are the steps of the rule table:

| Peak level | Severity of each loose part |
|---|---|
| Below 100 dB | ok |
| 100 to below 110 dB | `WARN` |
| 110 dB or more | `FAIL` |

It is one step worse for the door track if the subwoofer is near the door, and one step worse overall with three or more loose parts.
To find the path in your own garage, lift the subwoofer onto a thick blanket or foam and play the same quiet sweep. If the rattle stays the
same, it comes through the air, and pads will not cure it. For more on buzzes, see [Sound troubleshooting](sound-troubleshooting.md).

The levels here are about rattle. For your ears, read the
[hearing safety and noise dose guide](hearing-safety-and-noise-dose-guide.md).

## Use the verifier

It needs Python 3 and this repository, nothing else. Run it from the root of the repository:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py                       # the default preset
python3 examples/mounting-vibration/verify_speaker_mount.py --list-presets        # all presets
python3 examples/mounting-vibration/verify_speaker_mount.py --preset thin-pad-sub # one of them
python3 examples/mounting-vibration/verify_speaker_mount.py --help                # every option
```

### Presets

All presets are made-up examples and not products. Start from the one that is most like your plan, and replace its values.

| Preset | Status | Sections | What it shows |
|---|---|---|---|
| `wood-stud-bookshelf` (default) | `PASS` | wall | 6.5 kg on two lags in one stud, with a tether. Factor 22.02 |
| `isolated-floor-sub` | `PASS` | isolation, rattle | 30 kg subwoofer on soft pads on a slab. Isolates above 15.4 Hz |
| `workbench-monitor` | `PASS` | isolation | 8 kg monitor on small pads. Isolates above 18.1 Hz |
| `ceiling-pa-safety-cable` | `PASS` | ceiling | 14 kg PA speaker on two joist points, with the second cable. Factor 25.55 |
| `masonry-long-arm` | `WARN` | wall | 14 kg on a long arm on block. Factor 8.27, below 10 |
| `loud-shop-rattle` | `WARN` | isolation, rattle | Good pads, but 104 dB on a framed floor with loose tools |
| `ceiling-pa-no-cable` | `FAIL` | ceiling | The same PA speaker without the second cable |
| `drywall-anchors` | `FAIL` | wall | 12 kg on toggles in hollow drywall. Factor 2.92 |
| `thin-pad-sub` | `FAIL` | isolation | Pads that are too stiff and amplify from 20 to 50 Hz |
| `tripod-tip-over` | `FAIL` | stand | 18 kg high up on a light tripod. Tip-over factor 0.82 |

The worst section decides the status.

### Replace the values

Each option replaces one value of the preset. The rest stays as it is, so **check the `payload` in the `--json` output**: a value that you
forgot is that of the example, not that of your garage.

| Section | Options |
|---|---|
| wall, ceiling, stand | `--speaker-mass` |
| wall | `--bracket-mass`, `--arm`, `--bolt-spacing`, `--top-fasteners`, `--total-fasteners`, `--substrate`, `--fastener-size`, `--fastener-pullout`, `--fastener-shear`, `--[no-]safety-tether`, `--[no-]overhead-walkway` |
| ceiling | `--hardware-mass`, `--hang-points`, `--bridle-angle`, `--point-ultimate-load`, `--[no-]safety-cable`, `--ceiling-height`, `--speaker-bottom-height`, `--door-clearance` (a number or `unknown`) |
| stand | `--stand-mass`, `--speaker-cg-height`, `--stand-cg-height`, `--base-radius`, `--base-type`, `--bump-force` |
| isolation | `--enclosure-mass`, `--mounts`, `--mount-type`, `--stiffness`, `--deflection`, `--damping`, `--pad-height`, `--enclosure-height`, `--base-width`, `--min-frequency`, `--max-compression` |
| rattle | `--floor`, `--peak-spl`, `--rattle-source`, `--[no-]near-garage-door`, `--high-pass` (a number or `none`) |

Units are kg, m, N, N/m, Hz, dB and degrees, but **mm** for pads and enclosures. Some examples:

```sh
# Your bookshelf speaker, with the breaking loads from the data sheet of your own fastener (made-up numbers)
python3 examples/mounting-vibration/verify_speaker_mount.py --preset wood-stud-bookshelf \
  --speaker-mass 9 --arm 0.3 --fastener-pullout 2800 --fastener-shear 2000

# Your PA speaker near the garage door
python3 examples/mounting-vibration/verify_speaker_mount.py --preset ceiling-pa-safety-cable \
  --speaker-mass 11 --door-clearance 0.12

# Your subwoofer: the pads sink by 1.8 mm, measured with a ruler
python3 examples/mounting-vibration/verify_speaker_mount.py --preset isolated-floor-sub \
  --enclosure-mass 24 --deflection 1.8 --min-frequency 30

# Three loose things around it
python3 examples/mounting-vibration/verify_speaker_mount.py --preset loud-shop-rattle \
  --peak-spl 98 --rattle-source tool_chest --rattle-source metal_shelving --rattle-source drywall_studs
```

- `--substrate` drops the fastener of the preset, because it belongs to the old wall. Name the new one with `--fastener-size`, or give both
  `--fastener-pullout` and `--fastener-shear`.
- `--stiffness` and `--deflection` replace each other. If you give both, they must agree within 1 %.
- `--rattle-source` can be repeated and replaces the whole list. `none` empties it.
- `--base-radius` of a square plate is **half its side**.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | `PASS` **or `WARN`**; also `--help` and `--list-presets` |
| 1 | `FAIL` |
| 2 | An option is invalid, missing or does not fit the preset. One line on stderr, no report |

In a script, 0 alone is not enough: a speaker of 12 kg above people without a tether is a `WARN`, and exits with 0. Read `status` in the
JSON output if warnings matter to you. These are refused with code 2:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset thin-pad-sub --arm 0.3
```

```text
error: --arm: does not apply to the preset thin-pad-sub, which has only: isolation
```

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset drywall-anchors --substrate wood_stud
```

```text
error: without --fastener-size, both --fastener-pullout and --fastener-shear are required; a capacity is never assumed
```

### JSON for programs

`--json` prints one object with everything in the text report and more. The main fields:

| Field | Meaning |
|---|---|
| `status`, `exit_code` | The worst section, and the exit code that belongs to it |
| `overrides` | The options that you gave |
| `sections.<name>.payload` | All values that were judged, those of the preset too |
| `sections.<name>.result` | The full result of the advisor, with `checks`, `warnings`, `violations` and `recommendations` |
| `sections.<name>.audit`, `audits_ok` | Whether the result belongs to its inputs. It says nothing about the mount itself |
| `notes`, `safety_notes` | Limits, and every skipped check |
| `applied`, `live_sound_changed` | Always `false` |

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset ceiling-pa-no-cable --json |
  python3 -c "import json, sys
report = json.load(sys.stdin)
print(report['status'], report['exit_code'], report['audits_ok'])
for part in report['sections'].values():
    print(part['title'], part['result']['governing_safety_factor'], part['result']['violations'])"
```

```text
FAIL 1 True
Ceiling mount 25.552528 ['There is no secondary safety cable; a speaker must never hang overhead without one.']
```

The audit is `true` although the plan fails. That is correct: the calculation is sound, and the mount is not.

## Walkthrough: fix a FAIL

### The speaker on drywall

Start with the [12 kg speaker on toggles](#why-hollow-drywall-anchors-fail), a `FAIL` with a factor of 2.92.

**Step 1: change the structure, not the anchor.** There is a stud 20 cm to the left. Two 5/16 in lags fit into it, one above the other, so
there is **one** fastener in the top row now and two in total. Do not leave the counts of the old plate in place: four lags do not fit into
one stud, and the result would look better than the wall.

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset drywall-anchors \
  --substrate wood_stud --fastener-size lag_5/16 --top-fasteners 1 --total-fasteners 2
```

```text
...
Status: WARN
Given by options: --substrate, --fastener-size, --top-fasteners, --total-fasteners
...
  Per fastener:         220.6 N pull-out in the top row, 66.2 N shear
  Capacity:             3300 N pull-out (lookup), 2400 N shear (lookup)
  [pass] substrate: The substrate wood_stud is allowed for a speaker of 12 kg.
  [pass] safety_factor: The governing safety factor is 10.58 (tension 14.95, shear 36.25, combined by linear interaction).
  [warn] safety_tether: A speaker of 12 kg hangs above people without a safety tether.
  - Fit a rated steel safety tether to its own anchor in the structure, not to the bracket.
...
Result: WARN
```

The factor rises from 2.92 to 10.58 with half as many fasteners. The status is `WARN` and the exit code 0, but the job is not done.

**Step 2: add the tether**, to its own anchor in the structure.

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset drywall-anchors \
  --substrate wood_stud --fastener-size lag_5/16 --top-fasteners 1 --total-fasteners 2 --safety-tether
```

```text
...
Status: PASS
...
  [pass] substrate: The substrate wood_stud is allowed for a speaker of 12 kg.
  [pass] safety_factor: The governing safety factor is 10.58 (tension 14.95, shear 36.25, combined by linear interaction).
  [pass] safety_tether: A safety tether is fitted.
  - A capacity comes from a cautious table and not from the data of your fastener; check the maker's ultimate loads for this wall and the depth of the thread.
...
Result: PASS
```

**Step 3: do what the verifier cannot.** 10.58 is just above 10 and rests on a table. Look up the breaking load of your lag, probe that the stud
is there and sound, and drill the pilot hole in its centre. The `about` line of the report still describes the old preset; the
options do not change that text.

### The subwoofer on thin pads

Start with [`thin-pad-sub`](#why-a-stiff-pad-makes-it-worse). The report already names the goal: at most 92527 N/m per pad and at least
0.80 mm of deflection.

**Step 1: only just soft enough.** 80000 N/m meets that goal:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset thin-pad-sub --stiffness 80000
```

```text
...
Status: WARN
...
  Natural frequency:    16.4 Hz, isolates above 23.2 Hz
...
  [pass] isolation: The mounts resonate at 16.4 Hz and isolate above 23.2 Hz only; at the lowest operating frequency of 25 Hz the level changes by -2.3 dB.
  [pass] compression: The mounts are compressed by 0.92 mm, 15.3 % of their height; the limit is 20 %.
  [pass] stability: The enclosure is 1.14 times as high as its base is wide, on soft mounts.
  [warn] loading: Each mount carries 7.50 kg and deflects by 0.92 mm: it is practically rigid at subwoofer frequencies.
  [pass] damping: The damping ratio is 0.08; 0.02 to 0.25 is typical.
...
Result: WARN
```

No `FAIL`, but only 2.3 dB at 25 Hz, and isolation starts at 23.2 Hz. Rubber that is a little stiffer in motion uses that up. The bound in the
report is the edge of the cliff and not the place to stand.

**Step 2: much softer, but still thin.** 35000 N/m in the same 6 mm:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset thin-pad-sub --stiffness 35000
```

```text
...
Status: FAIL
...
  Natural frequency:    10.9 Hz, isolates above 15.4 Hz
...
  [pass] isolation: The mounts resonate at 10.9 Hz and isolate above 15.4 Hz only; at the lowest operating frequency of 25 Hz the level changes by -12.1 dB.
  [fail] compression: The mounts are compressed by 2.10 mm, 35.0 % of their height; the limit is 20 %.
  [pass] stability: The enclosure is 1.14 times as high as its base is wide, on soft mounts.
  [pass] loading: Each mount carries 7.50 kg and deflects by 2.10 mm.
  [pass] damping: The damping ratio is 0.08; 0.02 to 0.25 is typical.
  - Use taller, harder or more mounts: a crushed mount no longer isolates. Harder or more mounts also raise the natural frequency.
...
Result: FAIL
```

Now the isolation is good and the pad is crushed. In reality it would get hard, and the good figure would not come true.

**Step 3: soft and tall.** The same stiffness in a pad of 40 mm:

```sh
python3 examples/mounting-vibration/verify_speaker_mount.py --preset thin-pad-sub --stiffness 35000 --pad-height 40
```

```text
...
Status: PASS
...
  Natural frequency:    10.9 Hz, isolates above 15.4 Hz
...
  [pass] isolation: The mounts resonate at 10.9 Hz and isolate above 15.4 Hz only; at the lowest operating frequency of 25 Hz the level changes by -12.1 dB.
  [pass] compression: The mounts are compressed by 2.10 mm, 5.3 % of their height; the limit is 20 %.
  [pass] stability: The enclosure is 1.14 times as high as its base is wide, on firm mounts.
  [pass] loading: Each mount carries 7.50 kg and deflects by 2.10 mm.
  [pass] damping: The damping ratio is 0.08; 0.02 to 0.25 is typical.
...
Result: PASS
```

From +5.3 dB to -12.1 dB at 25 Hz. The way there is always the same: **soft enough to resonate low, tall enough not to be crushed.** If you
cannot find such a pad, a higher high-pass filter for the subwoofer (`--min-frequency`) or no pads at all are honest answers.

## What the verifier does not check

It judges **the values that you state**, and nothing else. It measures nothing.

**Walls, ceilings and stands** ([limitations of the mounting advisor](../mounting-advisor.md#limitations)):

- Whether a fastener **hit the stud**, the pilot hole, the depth of the thread, and the distance to edges.
- The **condition** of the wood, joist, block or mortar, and whether a joist or truss may carry the load at all.
- The **strength of the bracket**, its welds and joints, the threads in the speaker, and prying at the plate.
- **Vibration, fatigue, corrosion**, shock, earthquakes, and a child who hangs on the speaker. Even a loose screw is not seen.
- **Unequal sharing** between fasteners or points, and the direction of the pull on a point.
- The safety cable itself. "Fitted" is a yes or no from you. Its strength, its anchor and its slack are not judged.
- Capacities from the table are estimates. Your own are taken as they are, right or wrong.
- A bump on a stand is a steady push, on a level floor, with the speaker centred. Many garage floors slope towards the door.

**Pads and rattle** ([limitations of the vibration advisor](../vibration-advisor.md#limitations)):

- The model is **linear, with one degree of freedom, on a rigid floor**: the box moves straight up and down. Rocking, uneven load, creep and
  temperature are left out. On a floor that gives, pads isolate less than stated.
- **Elastomers are dynamically stiffer** than at rest. The notes say so, but the figures do not contain it.
- The transmissibility is about vibration in the structure. It is **not** the change of the sound level in the room.
- **Rattle is a table of rules and not a simulation.** It knows five kinds of loose parts and four floors. Your garage has more.

**The report:**

- **A skipped check does not change the status.** With an unknown door clearance the result can still be `PASS`.
- **Only the sections of the preset are judged.** A wall preset says nothing about pads, and a pad preset nothing about a shelf that the
  subwoofer stands on.
- The audit confirms that the result belongs to its inputs. It cannot confirm the inputs.

## Before you let go of the speaker

- [ ] Every value in the `payload` is yours, and none is left over from the preset.
- [ ] The status is `PASS`, or you know the reason for each `WARN`. Nothing is `[skipped]`.
- [ ] Capacities come from the makers and are ultimate loads.
- [ ] Every fastener that you counted is in sound structure.
- [ ] The safety cable has its own anchor and hardly any slack.
- [ ] The garage door opens fully by hand without touching anything.
- [ ] You pulled carefully on the bracket **before** the speaker went on, and nothing moved or creaked.
- [ ] A date for the next look is in the calendar: after a month, then once or twice a year. Look for sagging, cracks, rust and loose screws. The
  [seasonal maintenance guide](seasonal-maintenance-and-care.md) is a good place for it.

## Run the tests

```sh
python3 -B -m unittest examples/mounting-vibration/test_speaker_mount.py
```

## Related reading

- [Mounting advisor](../mounting-advisor.md) and [vibration advisor](../vibration-advisor.md): all formulas, limits and fields
- [Speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md): the older guide
- [Speaker placement and imaging](speaker-placement-and-imaging-guide.md): where the speaker should go before you drill
- [Subwoofer enclosure and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): the high-pass filter for the subwoofer
- [Outdoor patio and 70 V guide](outdoor-patio-and-70v-guide.md): speakers outside the garage
