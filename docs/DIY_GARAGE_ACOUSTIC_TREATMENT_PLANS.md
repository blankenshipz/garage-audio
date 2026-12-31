# DIY garage acoustic treatment plans

Four weekend builds that make a garage or workshop sound less like a concrete box, using materials that survive sawdust,
damp slabs and a moving garage door. The build plans are JSON files in
[`examples/diy-acoustic-treatments`](../examples/diy-acoustic-treatments/README.md), with a script that estimates their
effect.

**Coefficients and costs here are approximate planning estimates, not lab measurements or quotes.** Measure your room
before and after.

## Which kit first?

| Your garage | Start with | Why |
|---|---|---|
| Hobby woodshop: music is a blur over the dust collector | [Kit 3](#kit-3-workbench-ceiling-cloud), then [kit 1](#kit-1-first-reflection-panels) | Absorbs next to your ears, takes no wall or floor space |
| Listening corner or home studio in half a garage | [Kit 1](#kit-1-first-reflection-panels), then [kit 2](#kit-2-corner-superchunk-bass-traps) | Early reflections first, then upper-bass ringing |
| Home gym or band practice: loud, boomy, harsh | [Kit 2](#kit-2-corner-superchunk-bass-traps) and [kit 3](#kit-3-workbench-ceiling-cloud) | The most absorption, away from weights and gear |
| The door buzzes on every bass note | [Kit 4](#kit-4-garage-door-rattle-damping) | A rattle is a mechanical fault; panels do not fix it |

## Why treatment and EQ work together

| Problem | Physical treatment | Garage Audio's cut-only PEQ |
|---|---|---|
| Long decay, slap echo | Shortens it by absorbing energy | Cannot shorten broadband decay |
| Wall and ceiling reflections | Makes them weaker | Cannot remove them |
| A modal peak in the bass | Helps where the absorber is deep enough | Cuts the peak at the listening position |
| A null | Moving the speaker or seat helps most; absorption can make it shallower | **Never boosts it** |
| Door rattle | Fix the loose part | A cut at the trigger frequency only hides it |

In a null, the reflection cancels the direct sound. A boost raises both, so the null stays and the amplifier and driver
work harder for nothing. That is why Garage Audio corrects peaks with cuts only: a
[guided tuning session](guided-room-tuning.md) recommends at most four cuts per channel, up to 6 dB each, and refuses any
filter gain above 0 dB. [Room acoustics](room-acoustics.md) explains modes and nulls.

The order that works:

1. Fix rattles, then find the best [speaker and seat positions](placement-advisor.md).
2. Measure the decay; see [room decay](room-decay.md).
3. Build and hang one kit. Measure again from the same position at the same level.
4. Run a new guided tuning session. Old filters were made for the old room.

## Safety first

- **Never touch garage-door springs, cables, drums or bottom brackets.** Torsion and extension springs store enough energy
  to kill. Fitting larger door springs is not a DIY adjustment: call a trained door technician.
- **Protect yourself from fibers.** Wear an N95 or FFP2 respirator (or better), sealed glasses, gloves and long sleeves when you
  cut or handle mineral wool or fiberglass. Work outdoors if you can, vacuum with a HEPA filter, and wash work clothes
  separately.
- **Use Class A finishes.** Buy fabric and scrim with an ASTM E84 Class A report or the local equivalent, and keep it. Never
  use polyurethane foam, packing foam, moving blankets or untreated fabric. Local building and fire rules come first.
- **Keep fire away.** Stay clear of heaters, flues, hot lamps, and welding and grinding sparks.
- **Keep the fire separation intact.** Do not cut into the drywall between the garage and the house; seal holes in it with a
  listed firestop product.
- **Mount to structure.** Check for cables and pipes before you drill. Overhead, use joists and rated hardware, never drywall
  anchors, glue or staples. With engineered roof trusses, ask the maker or an engineer first.
- **Work safely overhead.** Use two people and stable platforms, wear a hard hat, and never stand under a half-hung module.
- **Mind carbon monoxide.** A tighter door ventilates less. Never run an engine inside, keep a CO alarm, never cover a vent,
  and have the combustion air checked if a gas appliance is in the garage.

## Garage-proofing every kit

| Threat | What to do |
|---|---|
| Sawdust and fibers | Tight-weave fabric over a breathable nonwoven scrim. Vacuum with a soft brush; do not use compressed air |
| Damp slab | Keep wool at least 50 mm off concrete, on composite or plastic feet. Tape clear plastic to the slab for 24 hours to check for moisture |
| Condensation | Leave the back or top breathable. Never wrap in plastic film: it traps water and reflects treble |
| Moving door | Open the door fully and mark what moves. Stay at least 150 mm from tracks, springs, cables, opener rail and release cord |
| Knocks | Hang panels above bumper and handlebar height, or put a slatted guard in front |
| Pests and mold | Inspect twice a year and replace wool that was soaked |

## Kit 1: first-reflection panels

[Plan and cut list](../examples/diy-acoustic-treatments/01-four-panel-first-reflection-kit.json). Four 2x4 ft panels, 4 in
thick on a 2 in air gap. One day, about $440.

**Material.** Two layers of 2 in Owens Corning 703 or a comparable rigid mineral-wool board. ROCKWOOL Safe'n'Sound works
too, but it comes as a 3 in stud batt, narrower than the frame: use one layer, piece it to width and make the air gap 3 in.

**Placement.** Sit in the listening position while a helper slides a mirror along the side wall. Where you see a speaker, a
panel belongs. If one side is the garage door, do not hang panels on it: the weight upsets its balance. Treat the wall
behind the speakers or the seat instead.

1. Build 1x6 frames around the core and check that they are square.
2. Lay the core flush with the front and screw two strips behind it.
3. Wrap with scrim and fabric. Leave the back open.
4. Screw French cleats into two studs, with the panel centre at ear height.
5. Hang, pull-test, and add a locking screw.

The gap costs nothing and improves the range around 125 to 250 Hz.

## Kit 2: corner superchunk bass traps

[Plan and cut list](../examples/diy-acoustic-treatments/02-corner-superchunk-bass-traps.json). Two stacks of mineral-wool
triangles, from 50 mm above the slab to near the ceiling. A weekend, about $810.

**What to expect.** The target is 63 to 250 Hz, but the result is not even across it. The traps are useful from about 100 Hz
up and weak at 63 Hz, where a quarter wavelength is about 1.36 m. For a 63 Hz peak, move the speaker or seat and use a
narrow cut. A tuned membrane trap is another option; the [treatment planner](treatment-planner.md#bass-traps) sizes one.

**Placement.** Use the two corners furthest from the door. Skip corners with door tracks, a water heater or an electrical
panel.

1. Check the slab for moisture and solve that first.
2. Set a plywood base on 50 mm composite feet and bracket it to the studs. Keep the gap open.
3. Cut each 2x4 ft board into two squares, then four triangles.
4. Stack 25 layers, fit a mid shelf on ledgers so the wool does not sag, and stack 25 more.
5. Screw a fabric-covered face frame to the studs. It holds the stack in and comes off for inspection.

## Kit 3: workbench ceiling cloud

[Plan and cut list](../examples/diy-acoustic-treatments/03-workbench-ceiling-cloud.json). Four 2x4 ft modules, 2 in thick
with a 200 mm gap above. A weekend with a helper, about $390.

**Placement.** Centre it over the bench, or over the ceiling mirror points between the speakers and the seat. Stay clear of
the open door, opener, lights, sprinklers and alarms. Under a 2.7 m ceiling the underside is at about 2.45 m; check that
against tall stock and vehicles.

1. Find the joists and mark the full travel of the door.
2. Build 1x4 frames and through-bolt an eye bolt near each corner.
3. Fit the core, then cover the front with scrim and fabric and the open back with scrim against falling dust.
4. Weigh a module and test an anchor from the side with five times that weight.
5. Lift with two people, clip on four lines, and add a separate safety cable to another joist anchor.
6. Cycle the door by hand and then with the opener. Recheck the hardware after a week and twice a year.

## Kit 4: garage-door rattle damping

[Plan and cut list](../examples/diy-acoustic-treatments/04-garage-door-rattle-damping.json). Butyl pads, quiet hinges and
rollers, and new seals. An afternoon, about $210.

**What to expect.** Less buzz at 40 to 160 Hz and fewer leaks around the door. It adds no meaningful absorption, so the
estimator counts zero and shows N/A for its cost per Sabin. Seals help mostly with higher frequencies; bass still passes
through a light steel door. The pads and seals are combustible, so keep them small and away from heat.

1. Play a slow, quiet 40 to 160 Hz sweep and press on parts until the buzz stops. That is the part to fix.
2. Close and lock the door and unplug the opener. Look at the springs and cables without touching them. If something is
   frayed or bent, stop and call a technician.
3. Tighten loose hinge and track-bracket fasteners. Leave red-painted ones alone.
4. Replace hinges and the **upper** rollers one at a time. The bottom rollers sit in brackets under cable tension: leave them
   to a technician.
5. Stick on a few pads at a time and retest. Stop when the buzz does; 1 m2 of pads weighs about 3 kg.
6. Fit the jamb and header seals so they just touch the door. Leave the bottom seal to a technician if the door must be
   propped up to reach it.
7. Check the balance with the opener disconnected: the door should stay put at half height. If it does not, remove pads or
   call a technician. **Do not adjust the springs.** Then test the auto-reverse and the photo-eyes.

## Estimated effect

For an empty-ish 2-car garage of 6.5 x 6.5 x 2.7 m with a concrete floor, drywall and a steel door:

```sh
python3 examples/diy-acoustic-treatments/estimate_treatment_impact.py
```

```text
DIY garage acoustic treatment estimate (Sabine, approximate planning values)
Reference garage: 6.5 x 6.5 x 2.7 m, volume 114.1 m3
Validated: 4 plans; 7 files scanned, no host-specific details found

Net added absorption, metric Sabins (m2)
Octave band (Hz)                 63    125    250    500   1000   2000   4000
1 First-reflection panels      0.06   0.74   1.93   2.35   2.53   2.47   2.41
2 Corner superchunks           0.29   1.08   2.67   3.35   3.63   3.51   3.38
3 Ceiling cloud                0.00   0.59   1.93   2.35   2.38   2.47   2.41
4 Door rattle damping          0.00   0.00   0.00   0.00   0.00   0.00   0.00
All four kits                  0.35   2.42   6.53   8.05   8.54   8.44   8.20
Untreated garage              22.37  27.98  12.96   9.49   8.97  11.51  13.97

Estimated RT60 (seconds)
Octave band (Hz)                 63    125    250    500   1000   2000   4000
Before                         0.82   0.66   1.42   1.94   2.05   1.60   1.31
Kit 1 alone                    0.82   0.64   1.23   1.55   1.60   1.31   1.12
Kit 2 alone                    0.81   0.63   1.18   1.43   1.46   1.22   1.06
Kit 3 alone                    0.82   0.64   1.23   1.55   1.62   1.31   1.12
Kit 4 alone                    0.82   0.66   1.42   1.94   2.05   1.60   1.31
After, all four kits           0.81   0.60   0.94   1.05   1.05   0.92   0.83
Change, all four kits (%)        -2     -8    -34    -46    -49    -42    -37

Cost (approximate USD; Sabin = metric Sabin, m2)
Kit                            Cost  Budget  $/Sabin 125 Hz  $/Sabin 500 Hz
1 First-reflection panels       441     480             593             188
2 Corner superchunks            812     900             752             242
3 Ceiling cloud                 387     430             651             165
4 Door rattle damping           207     240             N/A             N/A
All four kits                  1847    2050             764             229

Notes
- Net means minus the drywall absorption that a treatment covers.
- 63 and 125 Hz are low confidence: single room modes dominate there, not a diffuse field.
- Kit 4 reduces rattle and leakage. It adds no absorption, so its cost per Sabin is N/A.
- Air absorption is ignored. Measure your own room before and after.
```

How to read it:

- **The middle and treble improve most.** With all four kits, the estimated RT60 at 500 Hz falls by nearly half.
- **The bass hardly changes on paper.** Drywall already absorbs some bass, and that is subtracted where a kit covers it.
- **Do not trust the 63 and 125 Hz columns.** `RT60 = 0.161 * V / A` assumes a diffuse field, with sound arriving evenly from
  everywhere. In a garage, single modes dominate the bass. A trap in a corner, where pressure is highest, may do more to
  one mode than Sabine says, or less. Only a measurement tells.
- **Real results are usually smaller** when all the absorption is in one place or behind shelves.
- Sabins here are metric (m2). One metric Sabin is about 10.8 imperial Sabins (ft2).

For your own dimensions, materials and a target RT60, use `garage-audio treatment plan`; see the
[treatment planner](treatment-planner.md). It also reports the Eyring formula, which suits a well-damped room better.

## Build one and tell us

These plans get better when people build them in real garages. You do not need to write code to help:

- **Woodshop:** did the fabric and scrim keep sawdust out after a season? Which fabric was it?
- **Listening room or studio:** share the decay before and after kit 1 or 2, with the room size and microphone position.
- **Home gym or band room:** what survived the knocks, and what did you use as a guard?
- **Noisy door:** which part buzzed, at which frequency, and what fixed it?
- **Outside the US:** which local materials, sizes and fire classes match these?

[Open an issue](https://github.com/blankenshipz/garage-audio/issues) with your results, a question or a mistake you found.
[Send a pull request](https://github.com/blankenshipz/garage-audio/pulls) with a better cut list, a metric version or a new
kit. Run the estimator first; it checks the plans. Leave out addresses, serial numbers and other private details, also in
photos.

If Garage Audio helps your garage, show it to someone whose garage still echoes.
