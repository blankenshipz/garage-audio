# Bass trap advisor

A garage has hard, parallel walls and a concrete slab, so a few low notes boom and others vanish. Thin foam does nothing about
that: bass needs depth, or a trap that is tuned to one note. The bass trap advisor works out both kinds. A porous corner trap
is a `superchunk` or a `straddling_panel`; a tuned trap is a `membrane` or a `helmholtz_slat` absorber. It estimates how low
each one works, and checks it for fire, loose fibers, moisture and weight. It also checks a finished result. The code is in
`garage_audio/bass_trap_advisor.py` (standard library only) and is used [from Python](#examples). There is no command.

It is read-only: it reads no sensor, plays nothing, opens no file or device, writes nothing and applies nothing. Every result is
marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

To find out what the room needs first, see [room decay](room-decay.md) and the [treatment planner](treatment-planner.md). For
reflections at higher frequencies, see the [diffuser advisor](diffuser-advisor.md).

## Safety rules

- **Fire comes first.** Never use bare foam, bedding foam or packing foam: it can burn fast with toxic smoke. Use mineral wool or
  fiberglass behind a facing with an ASTM E84 Class A certificate, and keep that certificate.
- **Keep every trap away from grinding, welding, heaters and hot lamps.** Paper backing, binder and shop dust can catch fire even
  if the wool itself does not burn. Do not block an exit, the electrical panel, a vent or the clearance of a heater.
- **Enclose the fibers on all sides.** Wrap mineral wool and fiberglass in breathable fabric or a thin membrane, also at the back.
  Wear a respirator, gloves, long sleeves and eye protection when you cut it, and never cut it with a power saw.
- **Keep the trap off the slab.** Concrete wicks water, and cars bring in rain and snow. Leave at least 12 mm on plastic or metal
  feet, or put a moisture barrier underneath. More is better where water runs in.
- **Screw heavy traps into the studs.** A drywall anchor or glue is no mounting for a heavy membrane box. Weigh the finished trap,
  and secure a freestanding one against tipping over.
- **Keep traps out of the path of the garage door, its springs and the cars.**
- **`suitable` does not mean safe.** It judges only the values you gave. The local fire code decides, not this advisor.

## Functions

| Function | What it does |
|---|---|
| `design_corner_bass_trap(payload)` | A porous trap in a 90 degree corner: depth, cutoff, absorption, coverage and safety |
| `design_tuned_bass_trap(payload)` | A membrane or slat trap: resonance, bandwidth, weight and safety |
| `audit_bass_trap_plan(inputs, result)` | Checks a result of the other two against its inputs. Never raises |

The first two take one dict; the audit takes two. All return a dict that is ready for JSON, and the same input always gives the
same result. All lengths are in metres, except `slab_clearance_mm`.

## Which modes does a garage have

The axial modes of a room lie at `n * c / (2 * L)` for each length `L` between two parallel surfaces, with `n` = 1, 2, 3 and so
on. With `c` = 343 m/s, in Hz:

| Distance | `n` = 1 | `n` = 2 | `n` = 3 |
|---|---|---|---|
| 6.0 m | 28.6 | 57.2 | 85.8 |
| 5.5 m | 31.2 | 62.4 | 93.5 |
| 3.0 m | 57.2 | 114.3 | 171.5 |
| 2.7 m | 63.5 | 127.0 | 190.6 |
| 2.4 m | 71.5 | 142.9 | 214.4 |

In a square garage the modes of length and width fall on the same frequencies and add up, so 28.6, 57.2 and 85.8 Hz are the
usual trouble in a 6 m x 6 m one. These are calculated values: an open door, a car or a thin wall shifts them. Measure before you
build a tuned trap.

## Corner traps

`w` is `face_width_m`, the width of the front from wall to wall across the corner, `g` is `air_gap_m` and `t` is `thickness_m`:

```text
c                       = speed_of_sound_m_s    or 331.3 * sqrt(1 + temperature_c / 273.15)
leg along each wall     = w / sqrt(2)
layer depth             = w / 2 + g             superchunk
                        = w / 2 + g + t         straddling panel
effective depth         = 2 * layer depth       the way in to the walls and back out
porous depth            = leg / 2               superchunk, the average along a wall
                        = t                     straddling panel
quarter wave frequency  = c / (4 * layer depth)
uncorrected cutoff      = c / (4 * effective depth)
```

- A **superchunk** fills the triangle in the corner with porous material. Give `face_width_m` or `leg_depth_m`; both lead to the
  same result.
- A **straddling panel** is a flat panel across the corner with air behind it. It needs far less material for almost the same
  cutoff.
- The gap `g` moves either one away from the corner, square to its face.

The trap absorbs best from the quarter wave frequency on. The cutoff is one octave lower, where the layer is 1/8 of a wavelength
deep. It is the lower end of useful absorption, not a sharp edge.

### Flow resistance and the guard on the cutoff

A trap needs the right resistance to the moving air. The normalized flow resistance is

```text
R = flow resistivity * porous depth / 413
```

| `normalized_flow_resistance` | Flag | Meaning |
|---|---|---|
| Below 1 | `flow_resistance_low` | The sound passes through without losing much energy |
| 1 to 4 | None | Best |
| Above 4, up to 6 | None | Good enough |
| Above 6, up to 8 | `flow_resistance_high` | Some of the bass is reflected from the front |
| Above 8 | `flow_resistivity_too_high_for_depth` | Too dense for this depth: the front reflects deep bass |

Above 8 the cutoff is raised, at most to twice its value:

```text
cutoff = uncorrected cutoff * min(2, sqrt(max(1, R / 8)))
```

So a deep superchunk needs **light** material. Rigid board is made for thin panels.

| `material` | Flow resistivity in Pa*s/m2 | Kind |
|---|---|---|
| `mineral_wool` | 15000 | Mineral fiber |
| `rockwool_rockboard_60` | 25000 | Mineral fiber |
| `oc703` | 25000 | Mineral fiber |
| `oc705` | 50000 | Mineral fiber |
| `light_fiberglass` | 8000 | Mineral fiber |
| `fiberglass_r19` | 5000 | Mineral fiber |
| `polyester_fiber` | 5000 | Combustible fiber |
| `open_cell_foam` | 10000 | Foam |
| `melamine_foam` | 10000 | Foam |

These are typical values. Products and batches differ, so prefer `flow_resistivity_pa_s_m2` from the data sheet. Without a
`material`, though, the advisor cannot know whether it burns or sheds fibers, and says so.

For a superchunk, with `R` and the cutoff in Hz:

| `leg_depth_m` | `light_fiberglass` | `oc703` | `oc705` |
|---|---|---|---|
| 0.30 | 2.9 / 202 | 9.1 / 215 | 18.2 / 305 |
| 0.45 | 4.4 / 135 | 13.6 / 176 | 27.2 / 249 |
| 0.60 | 5.8 / 101 | 18.2 / 152 | 36.3 / 202 |
| 0.90 | 8.7 / 70 | 27.2 / 124 | 54.5 / 135 |

### Absorption estimate

```text
u           = f / cutoff
match M     = 4 * R / (1 + R)^2                  for R < 1
            = 1                                  for R from 1 to 4
            = 4 * (R / 4) / (1 + R / 4)^2        for R > 4
absorption  = 1.2 * M * u^2 / (u^2 + 0.5)
```

It lies between 0 and 1.2 and never falls with rising frequency. The factor 1.2 stands for the exposed edges, which let measured
coefficients exceed 1. `absorption_by_band` gives it for seven bands. It is an estimate, as `absorption_is_estimate` says, not
a test report. For a leg of 0.6 m and a panel of 0.6 m x 0.05 m:

| Trap | 63 Hz | 80 Hz | 100 Hz | 125 Hz | 160 Hz | 200 Hz | 250 Hz |
|---|---|---|---|---|---|---|---|
| Superchunk, `light_fiberglass` | 0.51 | 0.65 | 0.77 | 0.87 | 0.97 | 1.03 | 1.07 |
| Superchunk, `oc705` | 0.07 | 0.10 | 0.14 | 0.19 | 0.24 | 0.28 | 0.32 |
| Panel, `oc703` | 0.41 | 0.55 | 0.69 | 0.81 | 0.93 | 1.01 | 1.07 |

### Coverage

A rectangular room has 4 vertical corners (dihedral, where two walls meet) and 8 tri-corners, where two walls meet the floor or
ceiling:

```text
dihedral fraction       = dihedral_corners_treated / 4
tri-corner fraction     = tri_corners_treated / 8
treated length          = dihedral_corners_treated * treated height
corner length fraction  = treated length / (4 * room height)
face area               = treated length * w
```

`low_corner_coverage` warns if the better one of the two is below 0.25. The length fraction replaces the dihedral fraction where
the room height is known. One trap in one corner is rarely heard; two to four corners from floor to ceiling are.

## Tuned traps

`d` is `d_cavity_m`, the depth of the closed cavity.

### Membrane

A thin panel moves on the spring of the air behind it. `m` is its surface density, thickness times density: 6 mm plywood of
600 kg/m3 has 3.6 kg/m2.

```text
f0 = 60 / sqrt(m * d)
```

A heavier panel or a deeper cavity lowers `f0`. The 60 holds for air at room temperature, so the speed of sound changes nothing
here. The stiffness of the panel is left out; it raises the real `f0`.

### Slats

The air in the slots moves on the spring of the cavity. `slot` and `slat` are the two widths, and `t` is `t_slat_m`:

```text
open area p        = slot / (slot + slat)
end correction     = -(2 * slot / pi) * ln(sin(pi * p / 2))      both sides of the slot together
f0                 = c / (2 * pi) * sqrt(p / (d * (t + end correction)))
```

The end correction is the air just outside the slot that moves too. More open area raises `f0`; thicker slats and a deeper cavity
lower it. An open area of 0.5 to 30 percent is sensible.

### Q and bandwidth

A tuned trap works only near `f0`. `Q` is assumed from the type and the fill, not calculated:

| `trap_type` | `Q` with porous fill | `Q` without |
|---|---|---|
| `membrane` | 4 | 12 |
| `helmholtz_slat` | 3 | 15 |

```text
bandwidth   = f0 / Q
band edges  = f0 * (sqrt(1 + 1 / (4 * Q^2)) -+ 1 / (2 * Q))
detuning    = 100 * (f0 / target - 1) percent
```

Without fill the trap is narrow and can ring. Put 25 to 50 mm of porous material into the cavity, without touching a membrane.
With `target_mode_hz` the result also has `cavity_depth_for_target_m`, the depth that would hit the target.

The cavity has to be **airtight**, apart from the slots of a slat trap. A leak removes the resonance, so `sealed` set to `false`
is refused. Caulk every joint, and use a gasket under a back panel that you want to open again.

## Input fields

Only `design_corner_bass_trap`:

| Field | Values |
|---|---|
| `geometry` | `superchunk` or `straddling_panel`, required |
| `face_width_m` | 0.1 to 2.2 m, required for a panel |
| `leg_depth_m` | Superchunk only, instead of `face_width_m`: 0.1 to 1.5 m along each wall |
| `thickness_m` | Panel only, 0.01 to 0.5 m, required |
| `material` | A name from the table above |
| `flow_resistivity_pa_s_m2` | 500 to 200000 Pa*s/m2, instead of `material`. One of the two is required |
| `air_gap_m` | 0 to 0.5 m, default 0 |
| `room_height_m` | 1.5 to 10 m |
| `treated_height_m` | 0.1 to 10 m, not more than the room height, which is the default |
| `dihedral_corners_treated` | A whole number from 0 to 4 |
| `tri_corners_treated` | A whole number from 0 to 8 |
| `target_modes_hz` | A list of 1 to 32 frequencies from 15 to 400 Hz |

Only `design_tuned_bass_trap`:

| Field | Values |
|---|---|
| `trap_type` | `membrane` or `helmholtz_slat`, required |
| `d_cavity_m` | 0.01 to 1 m, required |
| `m_surface_kg_m2` | Membrane only, 0.2 to 60 kg/m2, required |
| `t_slat_m` | Slats only, thickness, 0.002 to 0.1 m, required |
| `slot_width_m` | Slats only, 0.0005 to 0.1 m, required |
| `slat_width_m` | Slats only, 0.01 to 0.5 m, required |
| `slat_density_kg_m3` | Slats only, 100 to 3000 kg/m3, default 500 |
| `slat_span_m` | Slats only, distance between supports, 0.1 to 4 m |
| `target_mode_hz` | 15 to 400 Hz |
| `sealed` | `true` if the cavity is airtight apart from the slots |
| `cavity_fill` | `none` or a name from the material table |
| `panel_width_m`, `panel_height_m` | Size of the front, 0.1 to 4 m, default 0.6 and 1.2 |
| `mounting` | `studs`, `drywall_anchors`, `adhesive` or `freestanding` |
| `wall_load_limit_kg` | The most that a wall may carry without studs, 0.5 to 100 kg, default 10 |

Both, all of them optional:

| Field | Values |
|---|---|
| `speed_of_sound_m_s` | 300 to 380 m/s, default 343 |
| `temperature_c` | Temperature of the air, -20 to 60 degrees C. Give only one of the two |
| `facing` | `none`, `fabric_class_a`, `fabric_untreated`, `plastic_film`, `kraft_paper` or `wood_slats` |
| `fire_rating_class_a` | `true` only if the **whole** trap, material and facing, has an ASTM E84 Class A rating |
| `near_sparks_or_heaters` | `true` if there is grinding, welding or a heater near it |
| `encapsulation` | `none`, `breathable_fabric` or `thin_membrane` |
| `frame_material` | `none`, `untreated_wood`, `treated_wood`, `metal` or `plastic` |
| `slab_clearance_mm` | Distance from the trap to the concrete, 0 to 3000 mm |
| `moisture_barrier` | `true` if there is one under the trap |
| `slab_damp` | `true` if the slab is damp or gets wet |

`null` counts as not given. State what you know: what is not given is warned about or `skipped`, never assumed to be safe.

## Safety checks

| Check | Fails | Warns | Shop advice |
|---|---|---|---|
| `fire_rating` | Foam without a rating, anywhere. Any other combustible or unrated part near sparks or heaters | The same parts elsewhere, and bare insulation near sparks | Mineral wool behind a Class A facing |
| `fiber_encapsulation` | Mineral wool or fiberglass with `encapsulation` `none` | The same with nothing stated, or an unnamed material | Wrap all sides; a `facing` covers only the front |
| `moisture` | Less than 12 mm above a slab that is stated to be damp, without a barrier | The same on a slab that is not, or a damp slab with no clearance stated | Plastic or metal feet, or a barrier |
| `airtight_seal` | `sealed` is `false` | It is not stated | Caulk or gasket at every joint |
| `mounting` | Heavier than `wall_load_limit_kg` with `drywall_anchors` or `adhesive` | The same with no `mounting` stated | A frame or French cleat, screwed into the studs |

A front that is not stated to be rated is flagged too, so a plywood membrane and wood slats get
`fire_rating_missing_or_unsafe` unless you state a rating. That is on purpose: ordinary plywood is not Class A. Use wood with a
fire retardant treatment and a certificate, or accept the warning well away from any heat.

A closed, sealed membrane box counts as enclosing its fill. A slat trap does not: its slots are open, so wrap the fill.

The other checks only warn: `flow_resistance`, `coverage` and `target_modes` for corner traps, and `cavity_damping`,
`cavity_depth`, `target_mode`, `open_area` and `slat_span` for tuned ones.

## Flags

| Flag | Meaning | `ok` |
|---|---|---|
| `fire_rating_missing_or_unsafe` | See the fire check | `false` if it fails |
| `fiber_encapsulation_required` | See the fiber check | `false` if it fails |
| `moisture_wicking_risk` | See the moisture check | `false` if it fails |
| `cavity_not_sealed` | The cavity leaks | `false` |
| `stud_mounting_required` | The front is too heavy for a wall without studs | `false` if another mounting is stated |
| `flow_resistivity_too_high_for_depth` | `R` is above 8 | Stays `true` |
| `flow_resistance_high`, `flow_resistance_low` | `R` is above 6, or below 1 | Stays `true` |
| `low_corner_coverage` | Less than a quarter of the corners | Stays `true` |
| `target_modes_below_cutoff` | The trap is too shallow for at least one target mode | Stays `true` |
| `cavity_seal_unknown` | `sealed` is not given | Stays `true` |
| `cavity_undamped` | No porous fill is stated | Stays `true` |
| `cavity_too_deep_for_model` | `2 * pi * f0 * d / c` is above 1, so the cavity is no simple spring | Stays `true` |
| `target_outside_bandwidth` | The trap misses its target | Stays `true` |
| `target_outside_typical_range` | The target is not within 35 to 160 Hz | Stays `true` |
| `open_area_out_of_range` | The open area is not within 0.5 to 30 percent | Stays `true` |
| `slat_span_too_long` | The span is more than 50 times the slat thickness | Stays `true` |

The figures are worked out in any case, also if `ok` is `false`.

| `verdict` | `severity` | `status` | `ok` |
|---|---|---|---|
| `suitable` | `ok` | `pass` | `true` |
| `improve` | `warn` | `warn` | `true` |
| `do_not_use_as_is` | `action_required` | `fail` | `false` |

The severity is the worst of the checks. A `skipped` check does not change it.

## Result fields

Every result:

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `corner_bass_trap`, `tuned_bass_trap` or `audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | As in the table above |
| `severity`, `verdict`, `flags` | As described above. Not in an audit |
| `checks` | Each with `name`, `status` and `message`. A `skipped` check did not pass |
| `warnings`, `violations` | The messages of the checks that warn or fail. An audit has `errors` instead of `violations` |
| `recommendations` | What to do |
| `safety_note` | What the result does not cover |
| `inputs` | The values used, with `null` for what was not given. Not in an audit |
| `speed_of_sound_m_s` | The speed of sound that was used. Not in an audit |

Corner traps:

| Field | Meaning |
|---|---|
| `geometry`, `face_width_m`, `leg_depth_m`, `air_gap_m` | The geometry that was used |
| `triangle` | `max_depth_m` and `average_depth_m` along a wall, and `depth_square_to_face_m` |
| `triangle_filled_with` | `porous` or `air` |
| `porous_depth_m`, `layer_depth_m`, `effective_depth_m` | The depths of the formulas |
| `quarter_wave_hz`, `uncorrected_cutoff_hz` | The frequencies of the formulas |
| `cutoff_correction`, `cutoff_hz` | The factor of the guard, from 1 to 2, and the cutoff that counts |
| `flow_resistivity_pa_s_m2`, `normalized_flow_resistance` | The material and `R` |
| `absorption_by_band`, `absorption_is_estimate` | Absorption at 63, 80, 100, 125, 160, 200 and 250 Hz |
| `coverage` | `vertical_corners_total`, `tri_corners_total`, `dihedral_corners_treated`, `tri_corners_treated`, `treated_height_m`, `dihedral_corner_fraction`, `tri_corner_fraction`, `corner_length_fraction`, `treated_corner_length_m` and `treated_face_area_m2` |
| `target_modes` | For each mode: `mode_hz`, `reached` and `absorption` |

Tuned traps:

| Field | Meaning |
|---|---|
| `trap_type`, `d_cavity_m` | The values that were used |
| `resonance_hz`, `resonance_usable` | `f0` of an airtight trap, and `false` if it leaks |
| `q_estimate`, `bandwidth_hz`, `band_low_hz`, `band_high_hz` | `Q` and the -3 dB band |
| `targeting` | `target_mode_hz`, `detuning_percent` and `within_bandwidth`, or `null` without a target |
| `cavity_depth_for_target_m` | The cavity depth that hits the target, or `null` |
| `open_area_ratio`, `end_correction_m`, `effective_slot_depth_m` | Slats only |
| `front_area_m2`, `surface_density_kg_m2`, `front_weight_kg` | The front **alone**, without frame, back, fill and fasteners |

## Examples

They are for a two-car garage of about 6 m x 6 m x 2.7 m. Run them from the root of the checkout with
`PYTHONPATH=. python3 -B`. The block after each example is its output.

### Superchunks in all four corners

Light fiberglass with 0.6 m along each wall, from floor to ceiling, wrapped, behind Class A fabric, on 20 mm feet:

```python
from garage_audio.bass_trap_advisor import design_corner_bass_trap

trap = {'geometry': 'superchunk', 'leg_depth_m': 0.6, 'material': 'light_fiberglass', 'room_height_m': 2.7,
        'dihedral_corners_treated': 4, 'target_modes_hz': [57.2, 63.5, 85.8, 114.3], 'facing': 'fabric_class_a',
        'fire_rating_class_a': True, 'encapsulation': 'breathable_fabric', 'slab_clearance_mm': 20}
report = design_corner_bass_trap(trap)
print(report['verdict'], report['flags'], report['applied'], report['live_sound_changed'])
print(report['face_width_m'], report['effective_depth_m'], report['normalized_flow_resistance'])
print(report['quarter_wave_hz'], report['cutoff_hz'])
print(report['coverage']['treated_corner_length_m'], 'm,', report['coverage']['treated_face_area_m2'], 'm2')
for mode in report['target_modes']:
    print(mode)
```

```text
improve ['target_modes_below_cutoff'] False False
0.848528 0.848528 5.811138
202.114688 101.057344
10.8 m, 9.164104 m2
{'mode_hz': 57.2, 'reached': False, 'absorption': 0.453}
{'mode_hz': 63.5, 'reached': False, 'absorption': 0.511}
{'mode_hz': 85.8, 'reached': False, 'absorption': 0.684}
{'mode_hz': 114.3, 'reached': True, 'absorption': 0.833}
```

It still absorbs something at 85.8 Hz, but not much at 57.2 Hz. That is a job for a tuned trap, or for another position of the
subwoofer.

### Straddling panel, with and without a gap

```python
from garage_audio.bass_trap_advisor import design_corner_bass_trap

panel = {'geometry': 'straddling_panel', 'face_width_m': 0.6, 'thickness_m': 0.05, 'material': 'oc703',
         'fire_rating_class_a': True, 'encapsulation': 'breathable_fabric', 'slab_clearance_mm': 20}
for gap in (0, 0.1):
    report = design_corner_bass_trap({**panel, 'air_gap_m': gap})
    print(report['verdict'], report['layer_depth_m'], report['cutoff_hz'], report['normalized_flow_resistance'])
    print(report['absorption_by_band'])
```

```text
suitable 0.35 122.5 3.026634
{'63': 0.415, '80': 0.552, '100': 0.686, '125': 0.811, '160': 0.928, '200': 1.01, '250': 1.071}
suitable 0.45 95.277778 3.026634
{'63': 0.56, '80': 0.702, '100': 0.825, '125': 0.93, '160': 1.019, '200': 1.078, '250': 1.119}
```

A gap costs nothing but space.

### Too dense for its depth

```python
from garage_audio.bass_trap_advisor import design_corner_bass_trap

trap = {'geometry': 'superchunk', 'leg_depth_m': 0.6, 'fire_rating_class_a': True, 'encapsulation': 'breathable_fabric',
        'slab_clearance_mm': 20}
for material in ('light_fiberglass', 'oc705'):
    report = design_corner_bass_trap({**trap, 'material': material})
    print(material, report['verdict'], report['flags'])
    print(report['uncorrected_cutoff_hz'], '*', report['cutoff_correction'], '=', report['cutoff_hz'])
```

```text
light_fiberglass suitable []
101.057344 * 1.0 = 101.057344
oc705 improve ['flow_resistivity_too_high_for_depth']
101.057344 * 2.0 = 202.114688
```

The expensive board makes the worse superchunk.

### Membrane for the 57 Hz mode

12 mm plywood has about 7.2 kg/m2. This plywood is stated to have a fire retardant treatment with a certificate:

```python
from garage_audio.bass_trap_advisor import design_tuned_bass_trap

trap = {'trap_type': 'membrane', 'm_surface_kg_m2': 7.2, 'd_cavity_m': 0.15, 'target_mode_hz': 57.2, 'sealed': True,
        'cavity_fill': 'mineral_wool', 'panel_width_m': 1.2, 'panel_height_m': 1.8, 'mounting': 'studs',
        'fire_rating_class_a': True, 'slab_clearance_mm': 50}
report = design_tuned_bass_trap(trap)
print(report['verdict'], report['flags'], report['resonance_hz'], report['cavity_depth_for_target_m'])
print(report['q_estimate'], report['bandwidth_hz'], report['band_low_hz'], report['band_high_hz'])
print(report['targeting'], report['front_weight_kg'])

report = design_tuned_bass_trap({**trap, 'sealed': False, 'mounting': 'drywall_anchors'})
print(report['verdict'], report['flags'], report['resonance_usable'])
for text in report['violations']:
    print('*', text)
```

```text
suitable [] 57.735027 0.152819
4.0 14.433757 50.967455 65.401212
{'target_mode_hz': 57.2, 'detuning_percent': 0.935, 'within_bandwidth': True} 15.552
do_not_use_as_is ['cavity_not_sealed', 'stud_mounting_required', 'fiber_encapsulation_required'] False
* The cavity is not airtight: the air spring leaks, and the trap has no useful resonance.
* The front alone weighs about 15.6 kg, more than the 10 kg that a wall may carry without studs, and it is mounted with drywall_anchors.
```

The lowest mode, 28.6 Hz, would need twice the depth and twice the weight. It lies below the usual range of a tuned trap.

### Slats for the 114 Hz mode

Ordinary wood, 19 mm thick, with slots of 3 mm:

```python
from garage_audio.bass_trap_advisor import design_tuned_bass_trap

trap = {'trap_type': 'helmholtz_slat', 't_slat_m': 0.019, 'slot_width_m': 0.003, 'slat_width_m': 0.145,
        'd_cavity_m': 0.18, 'slat_span_m': 0.6, 'target_mode_hz': 114.3, 'sealed': True, 'cavity_fill': 'mineral_wool',
        'encapsulation': 'breathable_fabric', 'mounting': 'studs', 'slab_clearance_mm': 50}
report = design_tuned_bass_trap(trap)
print(report['open_area_ratio'], report['end_correction_m'], report['resonance_hz'], report['front_weight_kg'])
print(report['band_low_hz'], report['band_high_hz'], report['targeting']['within_bandwidth'])
print(report['verdict'], report['flags'])
print(report['warnings'])
```

```text
0.02027 0.006583641 114.531934 6.701351
97.023104 135.200415 True
improve ['fire_rating_missing_or_unsafe']
['The slat front has no stated ASTM E84 Class A rating.']
```

### Refused: what often stands in a garage

```python
from garage_audio.bass_trap_advisor import design_corner_bass_trap

foam = {'geometry': 'superchunk', 'leg_depth_m': 0.3, 'material': 'open_cell_foam', 'near_sparks_or_heaters': True}
wool = {'geometry': 'superchunk', 'leg_depth_m': 0.3, 'material': 'mineral_wool', 'encapsulation': 'none',
        'frame_material': 'untreated_wood', 'slab_clearance_mm': 0, 'slab_damp': True}
for trap in (foam, wool):
    report = design_corner_bass_trap(trap)
    print(report['ok'], report['verdict'], report['flags'])
    for text in report['violations']:
        print('*', text)
```

```text
False do_not_use_as_is ['fire_rating_missing_or_unsafe']
* The foam (open_cell_foam) has no stated ASTM E84 Class A rating near sparks or heaters: it can burn fast with toxic smoke.
False do_not_use_as_is ['fiber_encapsulation_required', 'moisture_wicking_risk']
* The mineral_wool sheds fibers and collects shop dust, and it is not encapsulated.
* The trap is only 0 mm above damp concrete without a moisture barrier. Its untreated wood can rot.
```

### From JSON to JSON

```python
import json
from garage_audio.bass_trap_advisor import design_tuned_bass_trap

payload = json.loads('''{"trap_type": "membrane", "m_surface_kg_m2": 5, "d_cavity_m": 0.1, "sealed": true,
                         "cavity_fill": "mineral_wool", "fire_rating_class_a": true, "slab_clearance_mm": 20}''')
report = design_tuned_bass_trap(payload)
names = ('kind', 'applied', 'live_sound_changed', 'ok', 'severity', 'resonance_hz', 'bandwidth_hz', 'front_weight_kg',
         'targeting')
print(json.dumps({name: report[name] for name in names}, indent=2))
```

```text
{
  "kind": "tuned_bass_trap",
  "applied": false,
  "live_sound_changed": false,
  "ok": true,
  "severity": "ok",
  "resonance_hz": 84.852814,
  "bandwidth_hz": 21.213203,
  "front_weight_kg": 3.6,
  "targeting": null
}
```

## Audit

`audit_bass_trap_plan(inputs, result)` checks a result that comes from somewhere else, for example from a file or an agent.
`inputs` is the payload of the design function **as it is**: there is no wrapper and no `kind`. `geometry` in it stands for a
corner trap and `trap_type` for a tuned one, and it must have exactly one of the two. `result` is the whole result. The
`inputs` field of a result works as `inputs` too, but then you check only that the result agrees with itself: pass the values that
you asked for. The advisor works everything out again and compares.

| Check | Fails if |
|---|---|
| `structure` | The inputs or result are not readable, a field is unknown, or the result does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false`, anywhere in the result. 0 is not `false` |
| `figures` | A depth, frequency, absorption, weight, coverage or other figure differs |
| `verdict` | An `ok`, status, severity, verdict, flag, message or piece of advice differs |

**`ok` means that the result is genuine, not that the trap is safe.** An honest refusal is `ok` with `Stated risk` warnings. The
state of the design is in `recomputed_severity` and `recomputed_verdict`, and `audited_kind` says which function the result
came from. They are `null` if they could not be worked out.

Here somebody makes bare foam look fine:

```python
import json
from garage_audio.bass_trap_advisor import audit_bass_trap_plan, design_corner_bass_trap

inputs = {'geometry': 'superchunk', 'leg_depth_m': 0.3, 'material': 'melamine_foam'}
result = json.loads(json.dumps(design_corner_bass_trap(inputs)))
audit = audit_bass_trap_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_verdict'])
print(audit['warnings'][0])

result.update(ok=True, flags=[], cutoff_hz=60.0)
audit = audit_bass_trap_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_verdict'])
for text in audit['errors']:
    print('*', text)
```

```text
True warn do_not_use_as_is
Stated risk: The foam (melamine_foam) has no stated ASTM E84 Class A rating: it can burn fast with toxic smoke.
False fail do_not_use_as_is
* cutoff_hz: does not match the recomputed 202.115.
* ok: does not match what the inputs give.
* flags: is not a list of 1 entries.
```

The audit never raises. What it cannot read is an error, and the checks that it could not make are `skipped`. Numbers may differ
by rounding only (one part in a billion), and 7 is the same as 7.0. It lists at most five differences for each check, and the
number of the others.

## Errors

A design that is understood but dangerous is a result with `ok` false. Input that cannot be understood raises
`BassTrapAdvisorError`, a `ValueError` with a `message` and a `code`; `error_payload(error)` returns both as a dict:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above, or belongs to the other geometry or type |
| `missing_field` | A required field is missing |
| `conflicting_fields` | Two fields of which only one may be given, such as `face_width_m` and `leg_depth_m` |
| `too_large` | More than 1000 values, more than 12 levels, a text of more than 8192 characters, an integer of more than 64 bits, or more than 1 MiB |

`true` and `"7"` are not numbers. A result in an audit may have up to 4000 values.

```python
from garage_audio import bass_trap_advisor

trap = {'geometry': 'superchunk', 'leg_depth_m': 0.6, 'material': 'oc703'}
for change in ({'leg_depth_m': True}, {'leg_depth_m': None}, {'thickness_m': 0.1}, {'face_width_m': 0.8}):
    try:
        bass_trap_advisor.design_corner_bass_trap({**trap, **change})
    except bass_trap_advisor.BassTrapAdvisorError as error:
        answer = bass_trap_advisor.error_payload(error)
        print(answer['code'], '|', answer['message'][:80])
```

```text
invalid_argument | payload.leg_depth_m: must be a number from 0.1 to 1.5 m
missing_field | payload: face_width_m or leg_depth_m is required
unknown_field | payload.thickness_m: unknown field; allowed: geometry, face_width_m, air_gap_m, 
conflicting_fields | payload: only one of face_width_m and leg_depth_m may be given
```

## Limitations

- **The values are taken as stated**, and the result is a plan. It replaces neither a measurement in the room, nor a fire test
  certificate, nor the local fire code.
- The formulas are simple models. The corner is a rigid right angle, the wave meets the face squarely, and the ends of the band are
  gradual.
- The absorption is a smooth estimate. A real straddling panel has dips where the depth is a multiple of half a wavelength.
- The advisor does not predict how much a mode gets quieter or shorter. Compare measurements from before and after.
- `Q` is a typical value. The stiffness and fastening of a membrane shift the real resonance, so build one, measure it and adjust
  the cavity before you build more.
- The weight is that of the front alone. The strength of fasteners, drywall and studs is not judged.
- `frame_material` changes only the moisture message. A combustible frame is not judged for fire.
- No bass trap fills a deep null at the listening position. Move the subwoofer or the seat first.
