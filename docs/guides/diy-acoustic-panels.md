# Build your own acoustic panels, bass traps and diffuser

How to build three things for a garage: mineral-wool panels for the first reflections, corner bass traps, and a wooden 1D quadratic
residue diffuser (QRD). Then how to check with a measurement that they helped.

> **Status:** the acoustic numbers on this page are **calculated** by the repository's own code or taken from its documentation. Sizes of
> frames and the building steps are ordinary workshop practice. Nothing was built or measured in a real garage.

- **Treat the room first, then re-fit the EQ.** An equalizer changes how loud a sound is, not how long the room keeps it.
- **Nothing here plays or applies anything.** The commands print text, and one of them writes a small example file to `/tmp`.
- **Absorption is not sound insulation.** Panels do not keep the sound from the neighbours.

Run every command from the root of the checkout. For the theory and all options, see the [treatment planner](../treatment-planner.md),
[room decay](../room-decay.md) and the [diffuser advisor](../diffuser-advisor.md).

## Safety first

**Keep exits, vents, heaters and electrical panels clear, and use only materials with a fire certificate.**

| Risk | What to do |
|---|---|
| **Fibres and dust** | Wear gloves, eye protection, long sleeves and a dust mask or respirator (at least N95 or FFP2) when you cut mineral wool or fiberglass. Cut with a long knife, not a power saw, with the door open. Vacuum with a fine-dust filter; do not sweep |
| **Wood dust and noise** | Safety glasses, hearing protection and a dust mask at the saw, above all with MDF. Collect the dust. Use a stop block and a push stick for short pieces |
| **Fire and heat** | Ask for the fire certificate of the fabric, the wool and the frame material, and keep it. Never use polyurethane foam, packing foam, egg cartons or untreated cotton. Remember welding and grinding sparks. Keep the clearance that the maker of the heater, flue or lamp demands |
| **Exits and garage door** | Keep every door, the garage door and its emergency release, and escape windows free. Keep panels out of the path of the door, its tracks, springs and opener. Open and close it fully before you fix anything |
| **Ventilation** | Never cover a vent or an air intake. With a gas appliance or a running engine, that can kill by carbon monoxide |
| **Electrical** | Keep the electrical panel, outlets and junction boxes free and reachable. Look for cables and pipes before you drill |
| **Weight** | Weigh every finished piece. Fix it to studs, joists or sound masonry with rated hardware, never with glue alone. Overhead, add a safety cable |

This replaces neither the data sheets nor the local building and fire rules: see [safety](../treatment-planner.md#safety).

## 1. Decide what to build

Start with an estimate for your own size and surfaces. For a 2-car garage of 6.1 x 6.1 x 2.7 m with bare concrete everywhere:

```sh
python3 -m garage_audio.cli decay treatment --length 6.1 --width 6.1 --height 2.7 --surface concrete
```

A part of the output:

```text
  1. Corner bass traps, 150 to 300 mm, about 9.2 m2
     Estimated RT60 (Eyring): low 11.07 -> 2.30 s, mid 5.13 -> 1.28 s, high 2.75 -> 0.99 s
  2. Broadband panels at the first reflection points, 100 to 150 mm, about 10.1 m2
     Estimated RT60 (Eyring): low 2.30 -> 1.55 s, mid 1.28 -> 0.68 s, high 0.99 -> 0.58 s
  3. Ceiling cloud, 100 to 150 mm, about 5.4 m2
  4. Scatter the rear wall, 100 to 200 mm, about 2.5 m2
All together, broadband: 5.13 s -> 0.53 s (Eyring), 0.59 s (Sabine)
Note: The estimate stays above the target at 63 Hz, 125 Hz: more or deeper treatment would be needed there.
```

The target for `garage` is an RT60 of **0.30 to 0.70 s**, and for `workshop` 0.40 to 0.90 s
([all targets](../room-decay.md#targets-per-room-type)). A real garage with doors, shelves and a car in it differs from this estimate, so
measure before you buy.

**State the surfaces.** Without `--surface`, a garage counts as `drywall`: a concrete floor, with drywall on the walls and ceiling. That
changes the advice, because drywall absorbs some bass itself and concrete does not:

| Absorption used by the code | 63 Hz | 125 Hz | 250 Hz | 500 Hz | 1 kHz | 4 kHz |
|---|---|---|---|---|---|---|
| Concrete | 0.01 | 0.01 | 0.01 | 0.02 | 0.02 | 0.03 |
| Drywall | 0.20 | 0.25 | 0.10 | 0.06 | 0.05 | 0.09 |

Bare concrete keeps about 99 % of the bass at every reflection. In such a garage, the corner traps come first.

## 2. First-reflection panels

### Choose the material

Pick the nearest [preset](../treatment-planner.md#material-presets) by density. The densities of the two products are the ones they are
usually sold with; check the data sheet of what you buy.

| Product | Usual density | Nearest preset | Flow resistivity | Suits | Moisture |
|---|---|---|---|---|---|
| Rockwool Safe'n'Sound | About 40 kg/m3 | `mineral_wool_45kg` | 14 000 Pa s/m2 | 50 to 200 mm | Repels water but dries slowly: keep it off the floor and off damp walls |
| Owens Corning 703 | About 48 kg/m3 | `rigid_fiberglass_48kg` | 17 000 Pa s/m2 | 25 to 150 mm | Sags and loses its effect when wet: only for a dry place |

- **The presets are typical values of a class of material, not product data.** The flow resistivity of a real product can be a third lower or
  higher. If the data sheet has it, use that number with `--flow-resistivity` instead of a preset.
- `recycled_cotton_40kg` has nearly the density of Safe'n'Sound but is another material. It is not fire-rated and not for a damp garage.
- **For most garages, mineral wool is the safer choice**, because of the moisture. Take 703 only for a dry one, and buy it unfaced: a paper
  facing burns.
- Safe'n'Sound comes as a soft batt, often 75 mm thick. Two layers make 150 mm, but they need a frame. 703 is a stiff board.

### Thickness and air gap

At a wall the air does not move, so a porous panel works where it reaches far enough from the wall. The code gives the frequency from which
the panel with its gap is a quarter of a wavelength deep and works best:

```text
quarter_wave_hz = 343 / (4 * (thickness + air gap))        (in metres)
```

Compare one 100 mm panel at three distances from the wall:

```sh
PYTHONPATH=. python3 -c "
from garage_audio.treatment_planner import calculate_porous_absorption
print('gap mm  quarter wave   125 Hz  250 Hz  500 Hz  1 kHz')
for gap in (0, 50, 100):
    panel = calculate_porous_absorption(100, preset='mineral_wool_45kg', air_gap_mm=gap)
    alpha = {row['frequency_hz']: row['alpha_random'] for row in panel['octave_bands']}
    print('%6d  %9.0f Hz  %7.2f %7.2f %7.2f %6.2f' % (gap, panel['quarter_wave_hz'], *(alpha[hz] for hz in (125, 250, 500, 1000))))
"
```

```text
gap mm  quarter wave   125 Hz  250 Hz  500 Hz  1 kHz
     0        858 Hz     0.41    0.72    0.90   0.93
    50        572 Hz     0.51    0.79    0.91   0.92
   100        429 Hz     0.59    0.83    0.90   0.93
```

The gap helps the bass and the low mids and costs no material. Above 500 Hz it changes almost nothing. A panel still absorbs below its
`quarter_wave_hz`, only less and less.

**Build 100 to 150 mm of wool with a gap of 50 to 100 mm.** Thin foam absorbs the treble and leaves the bass, so the room gets dull and boomy.

### Cut and build

For one panel from a slab of 600 x 1200 x 100 mm:

| Part | Count | Size |
|---|---|---|
| Mineral wool, `mineral_wool_45kg` | 1 | 600 x 1200 x 100 mm, about 3.2 kg |
| Frame sides, planed softwood or plywood, 18 mm | 2 | 1200 x 100 mm |
| Frame top and bottom, 18 mm | 2 | 636 x 100 mm |
| Spacer blocks, 50 to 100 mm deep | 4 | One behind each corner |
| Breathable fabric with a fire certificate | 1 front, 1 back | Front about 900 x 1500 mm |

1. **Measure the slab first**, then cut the frame to it. For a soft batt, make the inside 5 to 10 mm smaller so that it holds itself.
2. **Glue and screw the corners** and check that both diagonals are equal. Add corner braces, or a thin batten across the back of a soft batt.
3. **Test the fabric:** hold it to your mouth and blow through it. If the air goes through easily, it is acoustically transparent enough. If
   not, it reflects the treble. Coated, rubber-backed and vinyl fabrics are out.
4. **Cover the back first**, with the same fabric or another breathable one, so that no fibres get out through the open air gap.
5. **Lay in the wool without squeezing it.** Do not wrap it in plastic film, and do not paint the fabric: both change the absorption.
6. **Stretch the front over the frame and staple it on the back:** the middle of each side first, then towards the corners.
7. **Screw the spacer blocks to the back.** They set the air gap. Leave it open at the edges, so that air can move and moisture can dry.

### Find the place and mount it

- **Mirror test:** sit at the listening seat while somebody slides a mirror along the side wall at ear height. Where you see a speaker, the
  panel belongs. Repeat for both speakers and both side walls. The [imaging advisor](../imaging-advisor.md#early-reflections) calculates the
  same points.
- **For a flutter echo**, treat one of the two facing surfaces, so that no bare spot faces another. Several spread-out panels work better than
  one large one.
- **Ceiling cloud:** the same panel above the area between speakers and listener, 100 mm or more below the ceiling. Fix it to the structure
  and keep it clear of lamps, heaters and the garage door.
- **On studs**, screw a French cleat or a rail into at least two of them. **On concrete or block**, use masonry anchors rated for several times
  the weight that you measured. Make the cleat and the spacers equally deep, so that the panel hangs parallel to the wall.

### Make it last in a garage

- **Humidity:** find the reason for a damp wall before you cover it. Tape a piece of plastic film to the bare concrete for two days; drops
  behind it mean that moisture comes through the wall. Keep the air gap there, or leave that wall free.
- **Water:** keep every panel off the floor, above melting snow, hose water and the splash of the car.
- **Dust:** hang panels away from the saw and the grinder, or give them a removable front. Vacuum the fabric gently with a brush. Fine wood dust
  on fabric also burns, so do not let it build up.
- **Look behind the panels twice a year.** Wet, sagging or mouldy material has to go.

## 3. Corner bass traps

### What a superchunk is

A **superchunk** is a stack of triangles of mineral wool that fills a vertical corner from floor to ceiling, behind a frame with fabric. The
simpler version is a **straddling panel**: one thick panel across the corner with air behind it. In both cases:

- **Vertical corners, front corners first**, floor to ceiling. "Front" is the wall behind the speakers. Then come the wall-ceiling edges.
- **At least 150 mm deep, better 300 mm.**
- **Mineral wool for concrete walls**, as they can be damp.

For a tuned trap, the planner ranks `tri_corner` first (two walls and the ceiling or floor), then `wall_ceiling_junction`, then
`wall_wall_corner`. A stack over the full height includes both ends, so it covers two of the best places at once.

In a 2-car garage, the two rear corners often hold the tracks and springs of the door. If a trap does not clear them with the door moving, leave
those corners out and use the wall-ceiling edges elsewhere.

### Face, depth and the size in the code

`garage-audio decay treatment` counts "a 0.6 m trap across each of the four vertical corners" as 0.85 m2 per metre of height. That fits a
triangle with 0.6 m along each wall: its face is 0.6 x 1.414 = 0.85 m wide. For 2.7 m and four corners, this gives the 9.2 m2 above.

| Along each wall | Width of the face | Depth in the middle | Mean depth | From a 600 x 1200 mm slab |
|---|---|---|---|---|
| 600 mm | 849 mm | 424 mm | 212 mm | 4 triangles: two squares, each cut once diagonally |
| 424 mm | 600 mm | 300 mm | 150 mm | 8 triangles: two squares, each cut along both diagonals |

The first size is the one in the estimate. The second saves half of the wool and has 70 % of the face, so expect less from it.

### What it can and cannot do

```sh
PYTHONPATH=. python3 -c "
from garage_audio.treatment_planner import calculate_porous_absorption
print('depth mm  quarter wave   40 Hz  63 Hz  80 Hz  125 Hz  verdict')
for depth in (150, 200, 300):
    trap = calculate_porous_absorption(depth, preset='mineral_wool_45kg', frequencies_hz=[40, 63, 80, 125])
    print('%8d  %9.0f Hz  %6.2f %6.2f %6.2f %7.2f  %s' % (depth, trap['quarter_wave_hz'], *(row['alpha_random'] for row in trap['absorption']), trap['verdict']))
"
```

```text
depth mm  quarter wave   40 Hz  63 Hz  80 Hz  125 Hz  verdict
     150        572 Hz    0.19   0.35   0.45    0.64  pass
     200        429 Hz    0.32   0.49   0.58    0.73  pass
     300        286 Hz    0.48   0.61   0.66    0.74  warn
```

- **This is a flat layer on a wall**, not a corner. The code has no model for a triangle, so use it to compare depths, not to predict a trap.
- **The warning at 300 mm** says that this is outside the 50 to 200 mm that suit the preset. For a deep stack, more density does not help: take
  a material with a *lower* flow resistivity, or a thinner layer with an air gap.
- **Below about 80 Hz, only very deep or tuned (membrane) traps work.** A room of 6.1 x 6.1 m has its first length and width modes at 28 Hz and
  the next at 56 Hz. No superchunk stops the one at 28 Hz. Move the sub or the seat, and see [room modes](../room-acoustics.md#room-modes).

For one stubborn mode, size a [tuned trap](../treatment-planner.md#bass-traps) instead. Build one and measure its resonance before you build
four: panel stiffness and mounting shift it.

### Build a superchunk

For one corner with 600 mm along each wall and a stack 2.5 m high, from slabs 100 mm thick:

- **Wool:** 25 triangles from 7 slabs of 600 x 1200 x 100 mm, about 20 kg.
- **Wood:** a plinth 50 to 100 mm high, vertical battens of about 25 mm on both walls, a slatted shelf for half height, and a front frame
  cut to the opening, about 900 mm wide with the battens, better in two halves.

1. **Check the corner** for damp, cables, outlets, vents and the path of the door. Do not build over any of them.
2. **Stand the stack on the plinth**, so that it stays off a wet floor. "Floor to ceiling" means as close as that allows.
3. **Screw the battens to the walls** to keep the wool off the concrete. Leave the gap open at the top and bottom. If you see moisture, solve
   that first.
4. **Stack the triangles** with the right angle in the corner. Do not press them together. The shelf at half height carries the upper half, so
   that the lower one does not sag.
5. **Fix the front frame** to battens on both walls, not to the wool. Cover it with the same breathable fabric as the panels.

**The straddling panel** takes less wool: build a panel of section 2, 150 mm thick, and fix it across the corner on two angled battens. With a back
600 mm wide, the air behind it is up to 300 mm deep. It also dries better and comes off again for a look at the wall.

If the treble is already dull while the bass still rings, cover the front of the traps with kraft paper or thin foil, as the advisor recommends.
Check its fire certificate too, and keep it away from heat.

### Check the plan

The planner has bass traps only of the types `membrane` and `helmholtz`. Enter a superchunk as a **panel** with `placement` `corner` and its mean depth
as thickness, here 200 mm. This example has 10 wall panels, a cloud of 6 panels and 4 superchunks:

```sh
cat > /tmp/garage-treatment.json <<'JSON'
{
  "room_dimensions_m": [6.1, 6.1, 2.7],
  "surface_preset": "garage_concrete",
  "target_rt60_s": 0.6,
  "panels": [
    {"name": "First reflections", "preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 50,
     "width_m": 0.6, "height_m": 1.2, "count": 10, "placement": "wall",
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false, "near_heat_source": false},
    {"name": "Ceiling cloud", "preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 100,
     "width_m": 0.6, "height_m": 1.2, "count": 6, "placement": "ceiling",
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false, "near_heat_source": false},
    {"name": "Superchunks", "preset": "mineral_wool_45kg", "thickness_mm": 200,
     "width_m": 0.85, "height_m": 2.5, "count": 4, "placement": "corner",
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false, "near_heat_source": false}
  ]
}
JSON
python3 -m garage_audio.cli treatment plan --plan-json /tmp/garage-treatment.json
python3 -m garage_audio.cli treatment audit --plan-json /tmp/garage-treatment.json
```

The start of the output:

```text
Room of 100.5 m3: 20.0 m2 of treatment covers 19.4 % of the walls and the ceiling
       Hz  Sabine before  after  Eyring before  after  (RT60 in s)
       63          11.54   1.96          11.48   1.90
      125          11.22   1.19          11.16   1.13
      250          10.62   0.91          10.58   0.85
      500           5.31   0.79           5.26   0.73
     1000           5.05   0.76           5.00   0.70
     2000           4.53   0.73           4.50   0.68
     4000           2.48   0.65           2.45   0.60
  500 and 1000 Hz: 5.13 s before, 0.71 s after, target 0.6 s
Verdict: PASS
```

The bass still rings on for longer than the target allows, which is the usual limit of porous traps.
A measurement decides whether that needs a tuned one.

**Look at each place before you write `false`.** The planner knows only what the plan states. The position does not change its numbers either, and
its values at 63 and 125 Hz show only a direction.

## 4. A QRD for the rear or side wall

A diffuser spreads an echo in time and direction instead of removing it. The room stays lively, and the RT60 hardly gets shorter. It does nothing
against room modes, so build it **after** the panels and traps.

- **Place:** the rear wall at ear height, or the rear part of a side wall. The first reflection points of the side walls get panels.
- **Distance:** at least `min_listening_distance_m` from the nearest listener, and never less than 1 m. If you sit closer, absorb instead.
- **Wells upright:** a 1D QRD spreads the sound across its wells, so upright ones spread it to the left and right.

### The numbers

`N` is a prime number, `f0` the design frequency and `c` the speed of sound:

```text
residue      = n^2 mod N, for well n = 0 to N - 1
well depth   = residue * c / (2 * N * f0)
band         = 0.5 * f0 to c / (2 * well width)
min distance = 3 * c / f0
```

Calculate a panel with 7 wells for 800 Hz, 2.5 m from the listener:

```sh
PYTHONPATH=. python3 -c "
from garage_audio.diffuser_advisor import design_qrd_diffuser
r = design_qrd_diffuser({'order_n': 7, 'design_frequency_hz': 800, 'well_width_m': 0.05, 'fin_thickness_m': 0.006, 'listener_distance_m': 2.5})
print('verdict      ', r['verdict'], r['flags'])
print('sequence     ', r['sequence'])
print('well depths  ', [round(depth * 1000) for depth in r['well_depths_m']], 'mm')
print('panel        ', '%.0f mm wide, %.0f mm high, %.1f mm deep' % tuple(r[k] * 1000 for k in ('panel_width_m', 'panel_height_m', 'panel_depth_m')))
print('band         ', '%.0f to %.0f Hz' % (r['diffusion_band_low_hz'], r['diffusion_band_high_hz']))
print('min distance ', '%.2f m' % r['min_listening_distance_m'])
print('weight       ', '%.1f kg, without well floors, frame, glue and screws' % r['estimated_weight_kg'])
for part, sizes in r['cut_list'].items():
    print(part, sizes)
"
```

```text
verdict       suitable []
sequence      [0, 1, 4, 2, 2, 4, 1]
well depths   [0, 31, 122, 61, 61, 122, 31] mm
panel         398 mm wide, 1200 mm high, 134.5 mm deep
band          400 to 3430 Hz
min distance  1.29 m
weight        8.4 kg, without well floors, frame, glue and screws
wells [{'residue': 0, 'depth_m': 0.0, 'count': 1}, {'residue': 1, 'depth_m': 0.030625, 'count': 2}, {'residue': 2, 'depth_m': 0.06125, 'count': 2}, {'residue': 4, 'depth_m': 0.1225, 'count': 2}]
divider_fins {'count': 8, 'depth_m': 0.1225, 'height_m': 1.2, 'thickness_m': 0.006}
back_panel {'width_m': 0.398, 'height_m': 1.2, 'thickness_m': 0.012}
end_caps {'count': 2, 'width_m': 0.398, 'depth_m': 0.1345, 'thickness_m': 0.012}
```

Other designs, all with one period of 50 mm wells and 6 mm fins:

| `N` | `f0` | Well depths in mm | Width x depth | Band | Minimum distance | Estimated weight |
|---|---|---|---|---|---|---|
| 7 | 1000 Hz | 0 24 98 49 49 98 24 | 398 x 110 mm | 500 to 3430 Hz | 1.03 m | 7.5 kg |
| **7** | **800 Hz** | **0 31 122 61 61 122 31** | **398 x 134.5 mm** | **400 to 3430 Hz** | **1.29 m** | **8.4 kg** |
| 7 | 500 Hz | 0 49 196 98 98 196 49 | 398 x 208 mm | 250 to 3430 Hz | 2.06 m | 11.4 kg |
| 11 | 800 Hz | 0 19 78 175 97 58 58 97 175 78 19 | 622 x 187 mm | 400 to 3430 Hz | 1.29 m | 16.1 kg |
| 13 | 800 Hz | 0 16 66 148 49 198 165 165 198 49 148 66 16 | 734 x 210 mm | 400 to 3430 Hz | 1.29 m | 20.5 kg |

A lower `f0` makes the panel deeper and needs more distance. For a wider panel, set `periods` to 2: two periods of the 800 Hz design are 790 mm wide
and weigh about 16.3 kg. Every design above 10 kg gets the flag `stud_mounting_required`.

### Cut it

For the 800 Hz design in plywood. Everything in the first three rows comes from the cut list of the code:

| Part | Count | Size |
|---|---|---|
| Back panel, 12 mm | 1 | 398 x 1200 mm |
| Divider fins, 6 mm | 8 | 122.5 x 1200 mm |
| End caps, 12 mm | 2 | 398 x 134.5 mm |
| Well floors, 6 mm | 5 | 50 x 1200 mm |
| Support ribs under the floors | 3 or 4 per floor | 50 mm wide, height from the table below |

The code leaves the well floors and their supports out, because they depend on how you build. A depth is measured **from the front edge of the
fins**, so a shallow well has a high floor. The height of a rib is 122.5 mm less the well depth and the 6 mm of the floor:

| Residue | Wells, from the left | Well depth | Height of the ribs |
|---|---|---|---|
| 0 | 1 | 0 mm: the floor is flush with the front | 116.5 mm |
| 1 | 2 and 7 | 30.6 mm | 85.9 mm |
| 2 | 4 and 5 | 61.3 mm | 55.3 mm |
| 4 | 3 and 6 | 122.5 mm | None: the back panel is the floor |

### Build it

1. **Measure the plywood.** Sheets sold as 6 mm are often thinner. Put the real thickness into `fin_thickness_m` and the back into
   `back_thickness_m`, and run the command again before you cut.
2. **Rip all 8 fins at one setting of the fence**, then the 5 floors. Crosscut everything to the same length against a stop block. Plan about 3 mm
   for every saw cut.
3. **Mark the fins on the back panel:** 6 mm fin, 50 mm well, 6 mm fin, and so on. The marks must end at 398 mm.
4. **Glue the ribs** to the back panel, inside the marks of wells 1, 2, 4, 5 and 7.
5. **Set the fins** with glue, using two 50 mm blocks as a gauge, and pin or screw them through the back. If you prefer grooves, add their depth to
   the width of the fins.
6. **Glue the floors onto the ribs** and against the fins. Close every gap with a bead of glue: the theory assumes hard and tight surfaces, and a
   loose strip rattles.
7. **Screw on the end caps.** They cover the ends of the wells and the edge of the back, and also close the hollow spaces under the floors. The
   panel is now 1224 mm high.
8. **Seal the wood** with thin paint or varnish against humidity. Do not put fabric or wool into the wells.
9. **Weigh the panel and mount it.** The five floors alone add about 1.1 kg, and ribs, glue and screws more, so the finished panel is close to or
   above 10 kg. Use a French cleat in two studs or in rated masonry anchors, not drywall anchors. For a ceiling, read the
   [safety rules](../diffuser-advisor.md#safety-rules) first.

`suitable` judges only the values that you gave. It does not check the wall or the fasteners.

## 5. Measure before and after

Sweep at **-12 dBFS or below**. This is a hard ceiling and not a target: start much lower. If the microphone hears too little,
**raise its preamp gain**. Never raise the sweep above the ceiling.

### Before you build

1. Go through [Safety first](measurement-walkthrough.md#safety-first) of the measurement walkthrough: ear protection, others warned, amplifiers turned
   down.
2. Mark the place of the microphone and note its height, the levels and what stands in the garage. Same car, same doors, same speaker next time.
3. **Save the DSP configuration that works now**, and bypass any old correction for the sweeps.
4. Take at least three sweeps at each position and check them. With your own values:

   ```sh
   python3 -m garage_audio.cli mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
   ```

   Go on only if the [session](../measurement-qa.md#session-repeatability) is ready for PEQ. Bands that differ by more than 1.5 dB give a warning, by
   more than 3 dB a failure.
5. Keep the RT60 per octave band, or the impulse response. You need it for the comparison.

The device worker or your own program plays the sweep. On the ops server, audible measurements need `allow_write` and `allow_measure`. With
`require_approval: true`, a human also has to write a `measure` approval on the audio host; no chat reply or tool argument replaces it. See
[human approval](../ops-mcp.md#human-approval).

### What to compare

| Metric | Fitted from | Range needed above the noise | Use |
|---|---|---|---|
| `edt_s` | 0 to -10 dB | 20 dB | Closest to how reverberant the room sounds; varies most between positions |
| `t20_s` | -5 to -25 dB | 35 dB | If the range is too small for T30 |
| `t30_s` | -5 to -35 dB | 45 dB | The most reliable of the three |

`rt60_s` is T30, otherwise T20, otherwise EDT. Compare the same metric on both sides. Below about 100 Hz, a small room has a few separate modes instead of
an even decay, so the values can differ by 25 % or more between positions. Look at several positions there.

Compare the two files with [`garage-audio decay compare`](../room-decay.md#compare-before-and-after). A shorter RT60 is not always better: a band below its lower limit is a step back. Build in steps, traps and first reflections first, and measure after
each. For your own room, give the measured mean of 500 and 1000 Hz to `treatment plan` as `--baseline-rt60`.

### Re-fit the EQ, cuts only

The old correction belongs to the untreated room. Once the treatment stays:

1. **Measure again with the old correction bypassed**, at the same positions. On the ops server, `measure_sweep` does that by default.
2. **Fit new cuts.** The result can be fewer filters than before, or none. Correction is cut-only: at most 0 dB for every filter.
3. **Never boost to make up for decay, echo or a null.** For a dip that remains, move the speaker, the sub or the seat. A narrow ringing bass peak may
   be cut, but that makes it quieter and does not shorten the decay.
4. **Apply it on a supported path**, and keep the old configuration. On the Docker stack, applying stops playback; press Play again. With
   `require_approval: true`, a human approves exactly that proposal, and the change is a trial that reverts by itself unless it is confirmed. Confirming is
   not an approval.
5. **Verify with the correction in the path** (`bypass_correction=false`), at the same positions and level. If it is not better, go back:
   `room_revert_correction` on the Docker stack.

The whole path with its pass criteria: [measure, improve, verify](measure-improve-verify.md). To go through it step by step, use
[guided room tuning](../guided-room-tuning.md); it refuses an automatic proposal while an old correction is active.

## Ask an agent

The [ops MCP server](mcp.md#ops-mcp) has `treatment_porous`, `treatment_plan`, `treatment_audit`, `room_decay_treatment`, `room_decay_compare`
and `measure_get`, all read-only. [Connect your client](mcp-client-setup.md) first.

**The diffuser advisor is not available through MCP.** Only an agent with a shell in the checkout can run it, or you with the command in
[section 4](#4-a-qrd-for-the-rear-or-side-wall).

**Choose the panel:**

```text
Use only read-only tools. Apply nothing and play nothing.

Call treatment_porous with preset mineral_wool_45kg and frequencies_hz [80, 125, 250, 500, 1000],
and these pairs of thickness_mm and air_gap_mm: 50 and 0, 100 and 0, 100 and 50, 100 and 100, 150 and 50.
Show quarter_wave_hz, nrc and alpha_random in a table, with every warning.
Name the panel with the least material that reaches 0.75 at 250 Hz. Say that the preset is a typical value and not my product.
```

**Find out what the room needs:**

```text
Use only read-only tools. Apply nothing and play nothing.

Call room_decay_treatment with length_m 6.1, width_m 6.1, height_m 2.7, surface "concrete" and room_type "garage".
List the treatments in order of priority, with placement, thickness_mm, area_m2 and the Eyring RT60 before and after each step.
Name the bands that stay above the target, and list what EQ cannot fix.
Say clearly that this is an estimate from the dimensions and not a measurement. Never suggest a boost.
```

**Plan and audit the treatment:**

```text
Use only read-only tools. Apply nothing and play nothing.

First ask me for each place: does it block an exit, a vent or electrical equipment, and is it near a heat source? Do not assume "no".
Then call treatment_plan with room_dimensions_m [6.1, 6.1, 2.7], surface_preset "garage_concrete", target_rt60_s 0.6 and these panels,
each with preset mineral_wool_45kg and my answers as blocks_egress, blocks_ventilation, blocks_electrical and near_heat_source:
1. walls: thickness_mm 100, air_gap_mm 50, width_m 0.6, height_m 1.2, count 10, placement "wall"
2. cloud: thickness_mm 100, air_gap_mm 100, width_m 0.6, height_m 1.2, count 6, placement "ceiling"
3. superchunks: thickness_mm 200, width_m 0.85, height_m 2.5, count 4, placement "corner"
Give the plan from the result, and not the whole result, to treatment_audit.
If safe is false in either result, stop and show the violations. Otherwise show the Eyring RT60 per band before and after, and all warnings.
```

**Compare two measurements:**

```text
Use only read-only tools. Start no measurement, apply nothing and play nothing.

Read my two stored measurements with measure_get: <before id> and <after id>. Check that channel, position and level are the same.
If one has no "decay", stop and say so: averages and imported curves do not have it.
From "decay", take the bands from 63 to 8000 Hz with t30_s, t20_s and edt_s. Leave out bands that are null or filter_limited, and
use only bands that both have. Call room_decay_compare with before {"bands": ...}, after {"bands": ...} and room_type "garage".
Show the verdict, the change per band, and which bands are too live or too dead. Warn if the two sides use different metrics.
Treat bands below about 100 Hz as a rough guide. Do not suggest EQ against a long decay.
```

**Design the diffuser, for an agent with a shell in the checkout:**

```text
Read only. Change no file, apply nothing and play nothing. There is no MCP tool for diffusers, so use the Python module.

From the root of the checkout, call design_qrd_diffuser in garage_audio/diffuser_advisor.py with PYTHONPATH=. python3 -B -c.
Use order_n 7, well_width_m 0.05, fin_thickness_m 0.006 and listener_distance_m 2.5, and design_frequency_hz 500, 800 and 1000.
Compare the verdict, flags, panel size, band, min_listening_distance_m and estimated_weight_kg in a table.
For the 800 Hz design, show the well depths in mm and the whole cut list. Remind me that the weight leaves out the well floors,
frame, glue and screws, and that I have to weigh the finished panel before I mount it.
```

More prompts are in the [agent prompt library](agent-prompt-library.md).
