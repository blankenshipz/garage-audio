# Diffuser advisor

A bare garage wall throws one strong echo back at the listener. An absorber removes it, and a diffuser spreads it in time and
direction instead, so that the room stays lively. The diffuser advisor works out the two usual homemade types: a 1D quadratic
residue diffuser (QRD), which is a row of wells of different depths, and a 2D skyline, which is a board with wooden blocks of
different heights. It gives the cut list, the estimated weight, the distance that the listener needs, and says how the panel has to
be fastened. It also checks a finished result. The code is in `garage_audio/diffuser_advisor.py` (standard library only) and
is used [from Python](#examples). There is no command.

It is read-only: it reads no sensor, plays nothing, opens no file or device, writes nothing and applies nothing. Every result is
marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

To find out what the room needs first, see [room decay](room-decay.md) and the [treatment planner](treatment-planner.md); for
reflections next to the speakers, the [imaging advisor](imaging-advisor.md). To write an advisor of your own, see
[Contribute an advisor](guides/contributing-advisors.md).

## Safety rules

- **Weigh the finished panel before you mount it.** The estimate leaves out the frame, glue, screws, paint and the floors of
  the shallow wells, so the real panel is heavier. Choose fasteners that are rated for several times the weight you measured.
- **On a wall, screw into the studs.** Use a French cleat or a rail that is screwed into at least two studs. Drywall alone
  carries only light panels.
- **On a ceiling, use lag bolts into the joists and a safety cable.** The cable goes from the panel to a joist on its own
  fastener, whatever the panel weighs. If you cannot find the joists, use a wall.
- **Never rely on drywall anchors or glue alone overhead.** Heat, moisture, vibration from a subwoofer and a garage door that
  slams all loosen them, and the panel falls on people or cars.
- **Glue and screw heavy blocks.** A block that comes off a ceiling panel is a falling object too.
- **Protect your ears, eyes and lungs when cutting.** A panel needs dozens of cuts. Wear hearing protection and safety glasses,
  collect the dust at the saw, and wear a dust mask, above all with MDF. Use a stop block and a push stick for short pieces.
- **Keep panels away from heaters, lamps, the opener and the path of the garage door.** Wood burns.
- **`suitable` does not mean safe.** It judges only the values you gave, not the strength of the wall, ceiling or fasteners.

## Functions

| Function | What it does |
|---|---|
| `design_qrd_diffuser(payload)` | A 1D quadratic residue diffuser: wells, fins, cut list, weight and mounting |
| `design_skyline_diffuser(payload)` | A 2D skyline diffuser: blocks, backing, cut list, weight and mounting |
| `audit_diffuser_plan(payload)` | Checks a result of the other two against its inputs. Never raises |

Each takes one dict and returns a dict that is ready for JSON. The same input always gives the same result. All lengths are in
metres.

A QRD spreads sound in one plane only, across its wells: with upright wells, to the left and right. A skyline spreads it up and
down too, and sends less to each direction.

## Formulas

`N` is the prime number `order_n`, `f0` the design frequency and `c` the speed of sound:

```text
c              = speed_of_sound_m_s    or 331.3 * sqrt(1 + temperature_c / 273.15)
step           = c / (2 * N * f0)
upper limit    = c / (2 * width)       with the width of one well or block
min distance   = 3 * c / f0            three wavelengths of f0
weight         = volume * density
```

A larger prime gives a finer pattern, a lower `f0` a deeper panel, and a narrower well or block a higher upper limit.

### QRD formulas

`N` is 7, 11, 13, 17, 19 or 23. The well `n` = 0 to `N` - 1 has the residue `s`:

```text
s              = n^2 mod N
well depth     = s * step
wells          = N * periods
fins           = wells + 1
panel width    = wells * well width + fins * fin thickness
panel depth    = deepest well + back thickness
band           = 0.5 * f0 to the upper limit
volume         = width * height * back + fins * fin thickness * deepest well * height
                 + 2 * width * depth * end cap thickness
```

| `order_n` | Residues of one period |
|---|---|
| 7 | 0 1 4 2 2 4 1 |
| 11 | 0 1 4 9 5 3 3 5 9 4 1 |
| 13 | 0 1 4 9 3 12 10 10 12 3 9 4 1 |
| 17 | 0 1 4 9 16 8 2 15 13 13 15 2 8 16 9 4 1 |
| 19 | 0 1 4 9 16 6 17 11 7 5 5 7 11 17 6 16 9 4 1 |
| 23 | 0 1 4 9 16 2 13 3 18 12 8 6 6 8 12 18 3 13 2 16 9 4 1 |

For one period with wells of 0.05 m, everything else at its default:

| `order_n` | `design_frequency_hz` | `max_well_depth_m` | `panel_width_m` | `min_listening_distance_m` | `estimated_weight_kg` |
|---|---|---|---|---|---|
| 7 | 500 | 0.196 | 0.398 | 2.06 | 11.4 |
| 7 | 800 | 0.122 | 0.398 | 1.29 | 8.4 |
| 7 | 1000 | 0.098 | 0.398 | 1.03 | 7.5 |
| 11 | 800 | 0.175 | 0.622 | 1.29 | 16.1 |
| 13 | 800 | 0.198 | 0.734 | 1.29 | 20.5 |
| 17 | 800 | 0.202 | 0.958 | 1.29 | 26.9 |
| 19 | 800 | 0.192 | 1.070 | 1.29 | 29.0 |
| 23 | 800 | 0.168 | 1.294 | 1.29 | 31.9 |

### Skyline formulas

`N` is 5, 7, 11 or 13. The block in row `i` and column `j`, both from 0 to `N` - 1, has the residue `s`:

```text
s              = (i^2 + j^2) mod N
block height   = s * step
side           = N * block width
panel depth    = highest block + backing thickness
band           = f0 to the upper limit
block volume   = block width^2 * sum of all heights
backing volume = side^2 * backing thickness
```

A residue of 0 needs no block: the backing stays bare there. For `N` = 7:

```text
0 1 4 2 2 4 1
1 2 5 3 3 5 2
4 5 1 6 6 1 5
2 3 6 4 4 6 3
2 3 6 4 4 6 3
4 5 1 6 6 1 5
1 2 5 3 3 5 2
```

For pine blocks of 0.05 m and a design frequency of 1000 Hz, everything else at its default:

| `order_n` | `blocks_present` | `max_block_height_m` | `panel_width_m` | `total_lumber_length_m` | `estimated_weight_kg` |
|---|---|---|---|---|---|
| 5 | 16 | 0.137 | 0.25 | 1.37 | 2.0 |
| 7 | 48 | 0.147 | 0.35 | 4.12 | 5.6 |
| 11 | 120 | 0.156 | 0.55 | 10.29 | 14.0 |
| 13 | 144 | 0.158 | 0.65 | 12.35 | 17.3 |

## Input fields

Both functions require these two:

| Field | Values |
|---|---|
| `order_n` | A prime number: 7, 11, 13, 17, 19 or 23 for a QRD, and 5, 7, 11 or 13 for a skyline |
| `design_frequency_hz` | `f0`, 50 to 10000 Hz |

Only `design_qrd_diffuser`:

| Field | Values |
|---|---|
| `well_width_m` | Clear width of one well, 0.005 to 0.5 m, required |
| `fin_thickness_m` | 0 to 0.05 m, default 0.006 |
| `periods` | How often the sequence is repeated, a whole number from 1 to 10, default 1 |
| `panel_height_m` | Length of the wells, 0.1 to 4 m, default 1.2 |
| `back_thickness_m` | 0.003 to 0.05 m, default 0.012 |
| `end_cap_thickness_m` | Boards that close the wells at both ends, 0 to 0.05 m, default 0.012. 0 means none |

Only `design_skyline_diffuser`:

| Field | Values |
|---|---|
| `block_width_m` | Side of the square blocks, 0.005 to 0.5 m, required |
| `backing_thickness_m` | 0.003 to 0.05 m, default 0.018 |
| `backing_density_kg_m3` | 100 to 2000 kg/m3, default that of the blocks |

Both, all of them optional:

| Field | Values |
|---|---|
| `speed_of_sound_m_s` | 300 to 380 m/s, default 343 |
| `temperature_c` | Temperature of the air, -20 to 60 degrees C. Give only one of the two |
| `material` | See the table below, default `plywood` |
| `material_density_kg_m3` | 100 to 2000 kg/m3, instead of `material` |
| `listener_distance_m` | From the panel to the nearest listener, 0.1 to 50 m |
| `mounting` | `wall` (default) or `ceiling` |
| `joist_lag_bolts` | `true` if the panel is bolted to studs or joists, default `false` |
| `drywall_anchor_limit_kg` | The most that may hang on a wall without that, 0.5 to 100 kg, default 10 |
| `ceiling_unsupported_limit_kg` | The most that may hang from a ceiling without that, 0.5 to 100 kg, default 5 |

Raise the two limits only if the data sheet of the fastener and the wall allow it.

| `material` | Density in kg/m3 |
|---|---|
| `plywood` | 600 |
| `mdf` | 750 |
| `pine` | 450 |
| `oak` | 700 |
| `birch_plywood` | 680 |

Real wood varies by 10 percent and more, and moist wood is heavier.

## Result fields

Both designs have these:

| Field | Meaning |
|---|---|
| `order_n`, `design_frequency_hz` | The values that were used |
| `speed_of_sound_m_s` | The speed of sound that was used |
| `upper_frequency_hz` | Upper limit from the width of a well or block |
| `diffusion_band_low_hz`, `diffusion_band_high_hz` | The band in which the panel works |
| `min_listening_distance_m` | Three wavelengths of the design frequency |
| `panel_width_m`, `panel_depth_m` | Outer size. The width leaves out a frame, and the depth includes the back or backing |
| `cut_list` | The parts, see below |
| `material_density_kg_m3` | Density that was used |
| `estimated_weight_kg` | Weight of the material that is counted |
| `stud_mounting_required` | `true` if the panel is too heavy for drywall anchors on a wall |
| `ceiling_mounting_unsafe` | `true` if it is too heavy for a ceiling without bolts into the joists |

Only the QRD:

| Field | Meaning |
|---|---|
| `periods`, `panel_height_m` | The values that were used |
| `sequence` | The residue of every well, with all periods |
| `sequence_length`, `well_count` | Number of wells, twice the same number |
| `fin_count` | Number of fins, one more than wells |
| `depth_step_m` | Depth of one step |
| `well_depths_m` | The depth of every well, in the order of `sequence` |
| `max_well_depth_m` | The deepest one |
| `material_volume_m3` | Back, fins and end caps |

Only the skyline:

| Field | Meaning |
|---|---|
| `residue_matrix`, `height_matrix_m` | Residue and height of every place, row by row |
| `height_step_m` | Height of one step |
| `block_count` | Number of places, `N` * `N` |
| `blocks_present` | Number of blocks to cut, without the residue 0 |
| `max_block_height_m` | The highest one |
| `panel_length_m`, `footprint_m2` | The other side, equal to the width, and the area |
| `total_lumber_length_m` | Sum of all block heights, **without the saw kerf** |
| `stock_cross_section_m` | Side of the square stock to buy |
| `block_volume_m3`, `backing_volume_m3` | Volume of blocks and backing |
| `backing_density_kg_m3` | Density that was used for the backing |
| `blocks_weight_kg`, `backing_weight_kg` | The two parts of the weight |

| In `cut_list` | Fields |
|---|---|
| `wells` (QRD) | For each residue: `residue`, `depth_m` and `count` |
| `divider_fins` (QRD) | `count`, `depth_m`, `height_m`, `thickness_m`. With a fin thickness of 0 there is nothing to cut |
| `back_panel` (QRD) | `width_m`, `height_m`, `thickness_m` |
| `end_caps` (QRD) | `count`, `width_m`, `depth_m`, `thickness_m` |
| `blocks` (skyline) | For each residue except 0: `residue`, `height_m` and `count` |
| `backing` (skyline) | `width_m`, `length_m`, `thickness_m` |

The fins reach from the front to the back panel. The floors of the wells are not in the cut list: how they are held depends on how
you build it. Add the kerf of your saw, about 3 mm for each cut, to `total_lumber_length_m`.

## Flags

| Flag | Meaning | `ok` |
|---|---|---|
| `band_inverted` | The wells or blocks are so wide that no band is left | `false` |
| `ceiling_mounting_unsafe` | On a ceiling without `joist_lag_bolts`, and heavier than `ceiling_unsupported_limit_kg` | `false` |
| `upper_limit_below_design` | QRD only: the upper limit is below the design frequency | Stays `true` |
| `near_field_lobing_risk` | The listener is closer than `min_listening_distance_m`. Exactly that distance is enough | Stays `true` |
| `stud_mounting_required` | On a wall without `joist_lag_bolts`, and heavier than `drywall_anchor_limit_kg` | Stays `true` |
| `heavy_overhead_panel` | More than 50 kg on a ceiling, even if bolts or a higher limit allow it | Stays `true` |

The figures are worked out in any case, also if `ok` is `false`. The checks are `diffusion_band`, `listening_distance` and
`mounting`. Without `listener_distance_m` the second one is `skipped`, which does not change the verdict.

## Verdicts

| `verdict` | `severity` | `status` | `ok` |
|---|---|---|---|
| `suitable` | `ok` | `pass` | `true` |
| `improve` | `warn` | `warn` | `true` |
| `do_not_use_as_is` | `action_required` | `fail` | `false` |

The severity is the worst of the checks.

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `qrd_diffuser`, `skyline_diffuser` or `audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | As in the table above |
| `severity`, `verdict`, `flags` | As described above. Not in an audit |
| `checks` | Each with `name`, `status` and `message`. A `skipped` check did not pass |
| `warnings`, `violations` | The messages of the checks that warn or fail |
| `recommendations` | What to do |
| `safety_note` | What the result does not cover |
| `inputs` | The values used, with `null` for what was not given. Not in an audit |

## Examples

Run them from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output.

### QRD for the rear wall

One period with 7 wells for 800 Hz, 2.5 m behind the listener:

```python
from garage_audio.diffuser_advisor import design_qrd_diffuser

panel = {'order_n': 7, 'design_frequency_hz': 800, 'well_width_m': 0.05, 'listener_distance_m': 2.5}
report = design_qrd_diffuser(panel)
print(report['verdict'], report['flags'], report['applied'], report['live_sound_changed'])
print(report['sequence'])
print(report['well_depths_m'])
print(report['diffusion_band_low_hz'], report['diffusion_band_high_hz'], report['min_listening_distance_m'])
print(report['panel_width_m'], report['panel_height_m'], report['panel_depth_m'], report['estimated_weight_kg'])
```

```text
suitable [] False False
[0, 1, 4, 2, 2, 4, 1]
[0.0, 0.030625, 0.1225, 0.06125, 0.06125, 0.1225, 0.030625]
400.0 3430.0 1.28625
0.398 1.2 0.1345 8.443166
```

The panel works from about 400 Hz to 3430 Hz, and 2.5 m is more than enough.

### Two periods, with the cut list

The same with two periods of birch plywood in a cold garage. It is now too heavy for drywall anchors:

```python
from garage_audio.diffuser_advisor import design_qrd_diffuser

panel = {'order_n': 7, 'design_frequency_hz': 800, 'well_width_m': 0.05, 'periods': 2, 'material': 'birch_plywood',
         'temperature_c': 5}
report = design_qrd_diffuser(panel)
print(report['verdict'], report['flags'], report['speed_of_sound_m_s'], report['estimated_weight_kg'])
for well in report['cut_list']['wells']:
    print(well['count'], 'wells with a depth of', well['depth_m'])
for part in ('divider_fins', 'back_panel', 'end_caps'):
    print(part, report['cut_list'][part])
print(report['warnings'])

report = design_qrd_diffuser({**panel, 'joist_lag_bolts': True})
print(report['verdict'], report['flags'])
```

```text
improve ['stud_mounting_required'] 334.318466 18.198483
2 wells with a depth of 0.0
4 wells with a depth of 0.02985
4 wells with a depth of 0.0597
4 wells with a depth of 0.119399
divider_fins {'count': 15, 'depth_m': 0.119399, 'height_m': 1.2, 'thickness_m': 0.006}
back_panel {'width_m': 0.79, 'height_m': 1.2, 'thickness_m': 0.012}
end_caps {'count': 2, 'width_m': 0.79, 'depth_m': 0.131399, 'thickness_m': 0.012}
['The panel weighs about 18.2 kg, more than the 10 kg that drywall anchors may carry.']
suitable []
```

`joist_lag_bolts` says that the panel will be bolted to the framing. Set it only if that is true.

### Skyline with the lumber to buy

Pine blocks on a plywood backing:

```python
from garage_audio.diffuser_advisor import design_skyline_diffuser

panel = {'order_n': 7, 'design_frequency_hz': 1000, 'block_width_m': 0.05, 'material': 'pine',
         'backing_density_kg_m3': 600, 'listener_distance_m': 2}
report = design_skyline_diffuser(panel)
print(report['verdict'], report['flags'], report['diffusion_band_low_hz'], report['diffusion_band_high_hz'])
for row in report['residue_matrix']:
    print(*row)
for block in report['cut_list']['blocks']:
    print(block['count'], 'blocks with a height of', block['height_m'])
print(report['blocks_present'], 'of', report['block_count'], 'places,', report['total_lumber_length_m'], 'm of stock')
print(report['blocks_weight_kg'], '+', report['backing_weight_kg'], '=', report['estimated_weight_kg'], 'kg')
```

```text
suitable [] 1000.0 3430.0
0 1 4 2 2 4 1
1 2 5 3 3 5 2
4 5 1 6 6 1 5
2 3 6 4 4 6 3
2 3 6 4 4 6 3
4 5 1 6 6 1 5
1 2 5 3 3 5 2
8 blocks with a height of 0.0245
8 blocks with a height of 0.049
8 blocks with a height of 0.0735
8 blocks with a height of 0.098
8 blocks with a height of 0.1225
8 blocks with a height of 0.147
48 of 49 places, 4.116 m of stock
4.6305 + 1.323 = 5.9535 kg
```

With 48 cuts of 3 mm, buy about 4.3 m of stock and some spare.

### Refused: a heavy panel on the ceiling

```python
from garage_audio.diffuser_advisor import design_skyline_diffuser

panel = {'order_n': 11, 'design_frequency_hz': 1000, 'block_width_m': 0.05, 'material': 'pine', 'mounting': 'ceiling'}
report = design_skyline_diffuser(panel)
print(report['ok'], report['verdict'], report['flags'], report['ceiling_mounting_unsafe'])
print('*', report['violations'][0])
for advice in report['recommendations']:
    print('-', advice)

report = design_skyline_diffuser({**panel, 'joist_lag_bolts': True})
print(report['ok'], report['verdict'], report['flags'], report['ceiling_mounting_unsafe'])
```

```text
False do_not_use_as_is ['ceiling_mounting_unsafe'] True
* The panel weighs about 14.0 kg, and without bolts into the joists no more than 5 kg may hang from the ceiling: it could fall on people.
- Give listener_distance_m to check whether the listener is far enough away.
- Fasten the panel to the ceiling joists with lag bolts and add a safety cable, or put it on a wall.
- Add a safety cable from the panel to a joist, whatever its weight is.
- Weigh the finished panel before mounting it: the estimate leaves out frame, glue, screws and the floors of shallow wells.
True suitable [] False
```

The safety cable stays in the advice with bolts too.

### Too wide, and too close

```python
from garage_audio.diffuser_advisor import design_qrd_diffuser, design_skyline_diffuser

wide = {'order_n': 7, 'design_frequency_hz': 1000}
for report in (design_qrd_diffuser({**wide, 'well_width_m': 0.2, 'panel_height_m': 0.4}),
               design_qrd_diffuser({**wide, 'well_width_m': 0.4, 'panel_height_m': 0.2}),
               design_skyline_diffuser({**wide, 'block_width_m': 0.05, 'listener_distance_m': 0.8})):
    print(report['ok'], report['verdict'], report['flags'])
    for text in report['violations'] + report['warnings']:
        print('*', text)
```

```text
True improve ['upper_limit_below_design']
* The upper limit of 857.5 Hz is below the design frequency of 1000 Hz.
False do_not_use_as_is ['band_inverted', 'upper_limit_below_design']
* The wells are too wide for this design frequency: they work up to 428.8 Hz only, and the band would start at 500.0 Hz.
* The upper limit of 428.8 Hz is below the design frequency of 1000 Hz.
True improve ['near_field_lobing_risk']
* The listener is 0.8 m away; at least 1.03 m are needed for an even sound field.
```

## Audit

`audit_diffuser_plan(payload)` checks a result that comes from somewhere else, for example from a file or an agent. The payload
is `{"inputs": ..., "result": ...}`: `inputs` is the payload of the other function, and `result` is the whole result. The name
of that function may be added as `function`, and nothing else. The advisor works everything out again from `inputs` and compares.

| Check | Fails if |
|---|---|
| `structure` | The result is not readable, has an unknown field, or does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false`, anywhere in the payload. 0 is not `false` |
| `figures` | A residue, depth, weight, part of the cut list, mounting field or other figure differs |
| `verdict` | A severity, verdict, flag, message or piece of advice differs |

**`ok` means that the result is genuine, not that the panel is safe.** An honest refusal is `ok` with `Stated risk` warnings. The
state of the design is in `recomputed_severity` and `recomputed_verdict`, and `audited_kind` says which function the result
came from. All three are `null` if they could not be worked out.

Here somebody makes a panel that is too heavy for the ceiling look fine:

```python
import json
from garage_audio.diffuser_advisor import audit_diffuser_plan, design_skyline_diffuser

inputs = {'order_n': 11, 'design_frequency_hz': 1000, 'block_width_m': 0.05, 'material': 'pine', 'mounting': 'ceiling'}
result = json.loads(json.dumps(design_skyline_diffuser(inputs)))
audit = audit_diffuser_plan({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['recomputed_verdict'])
print(audit['warnings'])

result.update(estimated_weight_kg=4.5, ceiling_mounting_unsafe=False, flags=[])
audit = audit_diffuser_plan({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['recomputed_verdict'])
for text in audit['violations']:
    print('*', text)
```

```text
True warn do_not_use_as_is
['Stated risk: The panel weighs about 14.0 kg, and without bolts into the joists no more than 5 kg may hang from the ceiling: it could fall on people.']
False fail do_not_use_as_is
* estimated_weight_kg: does not match the recomputed 14.0265.
* ceiling_mounting_unsafe: does not match what the inputs give.
* flags: is not a list of 1 entries.
```

The audit never raises. What it cannot read is a violation, and the checks that it could not make are `skipped`. Numbers may
differ by rounding only (one part in a billion), and 7 is the same as 7.0. It lists at most five differences for each check, and
the number of the others.

## Errors

A design that is understood but dangerous is a result with `ok` false. Input that cannot be understood raises
`DiffuserAdvisorError`, a `ValueError` with a `message` and a `code`; `error_payload(error)` returns both as a dict:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above, because it may be a misspelled one |
| `missing_field` | A required field is missing |
| `conflicting_fields` | Both `speed_of_sound_m_s` and `temperature_c`, or both `material` and `material_density_kg_m3` |
| `too_large` | More than 1000 values, more than 12 levels, a text of more than 8192 characters, an integer of more than 64 bits, or more than 1 MiB |

`true` and `"7"` are not numbers, and `order_n` has to be 7, not 7.0. `None` counts as not given. An audit may have up to 4000
values.

```python
from garage_audio import diffuser_advisor

panel = {'order_n': 7, 'design_frequency_hz': 800, 'well_width_m': 0.05}
for change in ({'order_n': 9}, {'well_width_m': None}, {'well_depth_m': 0.1}, {'temperature_c': 20, 'speed_of_sound_m_s': 343}):
    try:
        diffuser_advisor.design_qrd_diffuser({**panel, **change})
    except diffuser_advisor.DiffuserAdvisorError as error:
        answer = diffuser_advisor.error_payload(error)
        print(answer['code'], '|', answer['message'][:90])
```

```text
invalid_argument | payload.order_n: must be a whole prime number, one of 7, 11, 13, 17, 19, 23
missing_field | payload.well_width_m: is required
unknown_field | payload.well_depth_m: unknown field; allowed: order_n, design_frequency_hz, well_width_m, 
conflicting_fields | payload: only one of speed_of_sound_m_s and temperature_c may be given
```

## Limitations

- **The values are taken as stated**, and the result is a plan. It does not replace a measurement of the finished panel in the
  room.
- The formulas are ideal theory: hard and tight surfaces, thin fins, narrow wells and plane waves. The ends of the band are
  gradual, not sharp.
- Not judged: absorption in narrow wells, which grows below a width of about 0.025 m, and the lobes that repeated periods make.
- At `N` * `f0` and its multiples all depths are whole half wavelengths, and the panel reflects like a flat one. A small prime can
  have that frequency within its band: it is 5600 Hz for `N` = 7 and `f0` = 800 Hz.
- The minimum distance is a rule of thumb. It does not guarantee an even sound field.
- The weight leaves out frame, glue, screws, paint and the floors of the wells. The strength of fasteners, drywall, studs and
  joists is not judged, nor are building and fire rules.
- A diffuser does nothing against room modes and little against bass. Treat those first.
