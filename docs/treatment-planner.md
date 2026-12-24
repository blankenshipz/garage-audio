# Treatment planner

`garage-audio treatment` estimates what acoustic panels and bass traps do to a room before you buy or build them: how much
a porous panel absorbs, how to size a bass trap for one frequency, and how the reverberation time (RT60) changes. It also
checks a plan for safety. The code is in `garage_audio/treatment_planner.py` (standard library only).

**The safety rule: keep exits, vents, heaters and electrical panels clear, and use only materials with a fire
certificate.** A plan that states that something is blocked always fails. See [safety](#safety).

It is read-only: it plays nothing, reads no device, writes nothing and applies nothing. Every report is marked
`"applied": false`.

**These are estimates to choose between options, not a guarantee.** Measure the room afterwards. See the
[limitations](#limitations).

To find the room modes, see [room acoustics](room-acoustics.md); to measure the RT60, [room decay](room-decay.md). For
where the speakers and the seat go, see the [placement advisor](placement-advisor.md).

## Quick start

```sh
garage-audio treatment porous --list-presets
garage-audio treatment porous --preset mineral_wool_45kg --thickness-mm 100 --air-gap-mm 50
garage-audio treatment trap --target-hz 50 --depth-mm 150
garage-audio treatment plan --plan-json plan.json
garage-audio treatment audit --plan-json plan.json
```

[Plan format](#plan-format) shows a `plan.json`.

## Material presets

| Preset | Flow resistivity, Pa s/m2 | Usual thickness | Fire-rated | Fire | Moisture |
|---|---|---|---|---|---|
| `mineral_wool_45kg` | 14 000 | 50 to 200 mm | Yes | The wool does not burn; fabric and frame can | Repels water, dries slowly |
| `mineral_wool_60kg` | 22 000 | 50 to 150 mm | Yes | The wool does not burn; fabric and frame can | Repels water, dries slowly |
| `rigid_fiberglass_48kg` | 17 000 | 25 to 150 mm | Yes | Unfaced it hardly burns; a paper facing does | Only for a dry place |
| `rigid_fiberglass_96kg` | 36 000 | 25 to 100 mm | Yes | Unfaced it hardly burns; a paper facing does | Only for a dry place |
| `recycled_cotton_40kg` | 12 000 | 50 to 150 mm | **No** | Burns unless it is treated | Soaks up water, can grow mold |
| `melamine_foam_10kg` | 10 000 | 30 to 100 mm | Yes | Resists fire; polyurethane foam that looks the same burns fast | Soaks up water |

The number in the name is the density in kg/m3. These are typical values of a class of material, not of a product: the
flow resistivity of a real one can be a third lower or higher. If the data sheet has it, use `--flow-resistivity` instead
of a preset. The fire rating is an assumption too: check the certificate of what you buy.

## Porous panels

A porous panel turns the movement of the air into heat. At a wall the air does not move, so a panel works where it reaches
far enough from the wall. From `quarter_wave_hz` up, the panel with its gap is a quarter of a wavelength deep and works
best:

```text
quarter_wave_hz = 343 / (4 * (thickness + air gap))        (in metres)
```

For `mineral_wool_45kg`, sound from everywhere:

| Panel | NRC | 125 Hz | 250 Hz | 500 Hz | 1000 Hz |
|---|---|---|---|---|---|
| 50 mm on the wall | 0.70 | 0.14 | 0.34 | 0.63 | 0.87 |
| 50 mm, gap of 50 mm | 0.80 | 0.21 | 0.50 | 0.81 | 0.92 |
| 100 mm on the wall | 0.90 | 0.41 | 0.72 | 0.90 | 0.93 |
| 100 mm, gap of 100 mm | 0.90 | 0.59 | 0.83 | 0.90 | 0.93 |
| 200 mm on the wall | 0.90 | 0.73 | 0.84 | 0.89 | 0.93 |

An air gap needs no extra material and helps the bass. More depth helps more than a denser material.

### The model

| Value | Calculation |
|---|---|
| Material | The impedance and the wave number of Miki (1990), from the frequency and the flow resistivity |
| Panel, gap and wall | A transfer matrix for each layer in front of a perfectly hard wall |
| `alpha_normal` | Absorption of sound that arrives straight, 0 to 1 |
| `alpha_random` | Absorption of sound from everywhere: Paris' formula over 0 to 90 degrees |
| `nrc` | The mean of `alpha_random` at 250, 500, 1000 and 2000 Hz, rounded to 0.05 |

`in_delany_bazley_range` says whether the frequency divided by the flow resistivity is within 0.01 to 1, where such models
rest on measurements. Miki stays plausible down to about 0.001; outside 0.001 to 1 there is a warning.

A laboratory can report values above 1, because the edges of a sample absorb too. The model does not count edges.

## Bass traps

| `--trap-type` | What it is | Resonance |
|---|---|---|
| `membrane` (default) | A closed box behind a limp panel | `60 / sqrt(m * d)`: mass `m` in kg/m2, cavity depth `d` in metres |
| `helmholtz` | A closed box behind a panel with holes | `343 / (2 * pi) * sqrt(p / ((t + 1.6 * a) * d))`: open share `p` of 0 to 1, panel thickness `t`, hole radius `a` and depth `d` in metres |

Leave out one size and it is worked out for the target; `solved_for` names it. If more are missing, usual sizes stand in
for the rest, and `assumed` names them. With all sizes given, `tuning_error_pct` says how far off the trap is; more than
5 % gives a warning. A size that cannot be built is refused with `no_solution`.

`q_factor` and `bandwidth_hz` are estimates for a well damped cavity:

```text
q_factor = 343 / (4 * pi * resonance * depth)
bandwidth_hz = resonance / q_factor
```

A deeper cavity works over a wider range, and forgives more errors in building it. The placement goes from best to worst:
where two walls meet the ceiling or the floor, along the edge of a wall and the ceiling, in the corner of two walls.

## Commands

| Action | What it does |
|---|---|
| `porous` | Absorption of a porous panel in front of a hard wall |
| `trap` | Size of a membrane or Helmholtz bass trap for one frequency |
| `plan` | RT60 of a room before and after a treatment, and what speaks against it |
| `audit` | Checks a plan for safety and for its sound |

| Option | Action | Meaning |
|---|---|---|
| `--preset NAME` | `porous` | See [material presets](#material-presets) |
| `--flow-resistivity PA_S_M2` | `porous` | Instead of a preset, 1000 to 200000 |
| `--thickness-mm MM` | `porous` | 5 to 600. Required |
| `--air-gap-mm MM` | `porous` | 0 to 1000. Default: 0 |
| `--frequency-hz HZ` | `porous` | 20 to 20000; can be repeated. Default: 21 from 50 to 5000. Only shown with `--json` |
| `--list-presets` | `porous` | Only list the material presets |
| `--target-hz HZ` | `trap` | 20 to 300. Required |
| `--trap-type NAME` | `trap` | `membrane` (default) or `helmholtz` |
| `--depth-mm MM` | `trap` | Depth of the cavity, 10 to 1000 |
| `--panel-mass-kg-m2 KG_M2` | `trap` | Membrane only, 0.5 to 50 |
| `--perforation-pct PCT` | `trap` | Helmholtz only: open area, 0.05 to 30 |
| `--hole-diameter-mm MM` | `trap` | Helmholtz only, 1 to 50 |
| `--panel-thickness-mm MM` | `trap` | Helmholtz only, 1 to 50 |
| `--room LENGTH WIDTH HEIGHT` | `plan` | In metres, each 1 to 50. Required unless the plan has it |
| `--surface NAME` | `plan` | `garage_concrete` (default), `drywall_workshop` or `treated_studio` |
| `--baseline-rt60 S` | `plan` | Measured RT60 at 500 and 1000 Hz, 0.1 to 15 |
| `--target-rt60 S` | `plan` | RT60 wanted at 500 and 1000 Hz, 0.1 to 5 |
| `--target-mode-hz HZ` | `plan` | Room mode to absorb, 20 to 300 |
| `--panels-json JSON_OR_PATH` | `plan` | List of panels |
| `--traps-json JSON_OR_PATH` | `plan` | List of bass traps |
| `--plan-json JSON_OR_PATH` | `plan`, `audit` | The whole plan. For `plan`, the other options win over it. `audit` requires it, and also takes the output of `plan --json` |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) |

A `JSON_OR_PATH` that starts with `{` or `[` is read as JSON, anything else as a file.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | Success. Warnings do not change it |
| 1 | `plan` or `audit` has the verdict `fail`, or a file cannot be read or is not JSON |
| 2 | A usage error, a refused value, or invalid JSON on the command line |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`.

## Command examples

Every output ends with a line that repeats the safety rule. It is left out here.

### A panel

```sh
garage-audio treatment porous --preset mineral_wool_45kg --thickness-mm 100 --air-gap-mm 50
```

```text
Porous absorber: mineral_wool_45kg, 100 mm, air gap 50 mm, 14000 Pa s/m2
  NRC 0.90 (estimate), works best from 572 Hz up
       Hz  straight  from everywhere
       63      0.20             0.23
      125      0.49             0.51
      250      0.79             0.79
      500      0.88             0.91
     1000      0.91             0.92
     2000      0.95             0.94
     4000      0.98             0.95
Verdict: PASS
Recommended:
  - The wool itself does not burn; the fabric and the frame can.
  - Repels water but dries slowly: keep it off the floor and off damp walls.
```

### A bass trap

```sh
garage-audio treatment trap --target-hz 50 --depth-mm 150
```

```text
Bass trap, membrane, for 50 Hz
  Resonance         50.0 Hz, works from about 44 to 57 Hz (Q 3.6)
  Cavity depth      150 mm
  Panel mass        9.6 kg/m2 (worked out)
Placement:
  1. tri_corner: Two walls and the ceiling or floor meet: every room mode has its highest pressure here.
  2. wall_ceiling_junction: High pressure for the modes of the height and of one wall, and out of the way in a garage.
  3. wall_wall_corner: High pressure for the modes of the length and of the width.
Verdict: PASS
Recommended:
  - Fill part of the cavity with mineral wool that does not touch the panel, and seal every joint: a leak spoils the tuning.
  - Build one trap first and measure its resonance: panel stiffness and mounting shift it.
```

### A room

The plan from [below](#plan-format):

```sh
garage-audio treatment plan --plan-json plan.json
```

```text
Room of 81.0 m3: 20.2 m2 of treatment covers 22.6 % of the walls and the ceiling
       Hz  Sabine before  after  Eyring before  after  (RT60 in s)
       63           0.72   0.68           0.66   0.63
      125           0.58   0.49           0.52   0.43
      250           1.40   0.62           1.34   0.56
      500           2.12   0.63           2.07   0.57
     1000           2.42   0.64           2.37   0.58
     2000           1.75   0.58           1.70   0.53
     4000           1.21   0.51           1.17   0.46
  500 and 1000 Hz: 2.22 s before, 0.58 s after, target 0.5 s
Verdict: PASS
```

The checks follow, one per line. To try another room or target with the same plan, add for example `--room 7 5 2.7` or
`--target-rt60 0.4`.

### An audit

To let a script stop at an unsafe plan:

```sh
garage-audio treatment audit --plan-json plan.json || exit 1
```

## Plan format

```json
{
  "room_dimensions_m": [6, 5, 2.7],
  "surface_preset": "drywall_workshop",
  "target_rt60_s": 0.5,
  "target_mode_hz": 57,
  "panels": [
    {
      "name": "Side walls", "preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 50,
      "width_m": 0.6, "height_m": 1.2, "count": 24,
      "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false,
      "near_heat_source": false
    }
  ],
  "bass_traps": [
    {
      "name": "Corners", "trap_type": "membrane", "depth_mm": 150,
      "width_m": 0.6, "height_m": 1.2, "count": 4, "placement": "corner", "fire_rated": true,
      "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false,
      "near_heat_source": false
    }
  ]
}
```

Only `room_dimensions_m` is required, as `[length, width, height]` or as an object with `length_m`, `width_m` and
`height_m`. The other values are those of the options above. An unknown field is refused, so a typing error is not
silently ignored. At most 32 panels and 32 bass traps are allowed; use `count` for equal ones.

| Field | For | Meaning |
|---|---|---|
| `thickness_mm`, `air_gap_mm` | Panels | Thickness (required) and air gap (default 0) |
| `preset` or `flow_resistivity_pa_s_m2` | Panels | The material: exactly one of them |
| `trap_type`, `target_hz` | Traps | Default: `membrane` and the `target_mode_hz` of the plan |
| `depth_mm`, `panel_mass_kg_m2`, `perforation_pct`, `hole_diameter_mm`, `panel_thickness_mm` | Traps | The sizes, as for [`trap`](#bass-traps) |
| `area_m2`, or `width_m` and `height_m` | Both | Size of **one** piece. Required |
| `count` | Both | 1 to 500. Default: 1 |
| `name` | Both | Up to 64 characters, only for you |
| `placement` | Both | `wall` (default), `ceiling` or `corner`. Does not change the numbers |
| `fire_rated` | Both | `true` or `false`. Default: that of the preset, otherwise not known |
| `near_heat_source` | Both | `true` if it is near a heater, a flue or a hot lamp, `false` if you looked and it is not. Not stated is not a "no" |
| `blocks_egress`, `blocks_ventilation`, `blocks_electrical` | Both | `true` if it blocks an exit, a vent or air intake, or an electrical panel or outlet |

### How the RT60 is worked out

```text
Sabine = 0.161 * volume / (area * mean absorption + air)
Eyring = 0.161 * volume / (-area * ln(1 - mean absorption) + air)
```

- Both are reported for every octave band from 63 to 4000 Hz. **The Eyring values are judged**; those of Sabine are too
  long in a room that absorbs much.
- `surface_preset` gives the absorption of the bare room. With a measured `baseline_rt60_s`, it only gives the shape over
  the bands, and the measurement how much there is. A measurement is much better than a preset.
- A panel replaces the wall behind it: what it covers no longer absorbs.
- A bass trap counts with at most 0.7, because built ones seldom reach the ideal, averaged over each band.
- `coverage_pct` is the area of all panels and traps as a share of the walls and the ceiling.
- `target.needed_extra_absorption_m2` is the area times its absorption coefficient that is missing for the target. 10 m2
  of it are about 11 m2 of a panel with a coefficient of 0.9.

## Verdicts

Every check is `pass`, `warn`, `fail` or `skipped`. The verdict is the worst check; `skipped` does not count and never
means passed. `ok` is `false` only for `fail`. A value exactly on a limit is still on the better side.

| Check | Warning | Failure |
|---|---|---|
| `clearance` | | Something blocks an exit, a vent or electrical equipment |
| `fire_safety` | Not fire-rated, or not known, with a second warning if `near_heat_source` is not stated for it; or fire-rated material near a heat source | Near a heat source without a known fire rating |
| `coverage` | More than 60 % of the walls and the ceiling | More than 100 %, or an absorber deeper than half of the smallest room dimension |
| `construction` | An unusual thickness, a trap that misses its target by more than 5 %, with a Q above 8, too deep for the formula, or with a panel above 15 kg/m2 | |
| `over_damping` | An RT60 below 0.20 s in any band: the room sounds dead | |
| `tonal_balance` | Only panels that are too thin for bass, or an RT60 at 125 and 250 Hz of more than 1.5 times that at 500 to 2000 Hz | |
| `target_rt60` | More than 20 % from the target | |
| `target_mode` | Nothing absorbs the room mode | |
| `structure` (audit only) | The clearance or `near_heat_source` is not stated for everything, or neither the surfaces nor a measured RT60 are | The plan cannot be read, has neither panels nor traps, is marked as applied, or does not match its own inputs |

`clearance` is skipped if a panel or trap does not state all three `blocks_` fields and nothing is known to be blocked.
`near_heat_source` is never taken as `false` if you leave it out. The audit then warns for every material, and `plan` for material
without a known fire rating: near heat, that would be a failure.

`target_rt60` and `target_mode` are skipped without a target. `porous` has the checks `thickness` and `model_range`, and
`trap` has `tuning` and `geometry`; these only warn.

**Thin foam is the usual mistake.** It absorbs the treble and leaves the bass, so the room gets dull and boomy instead of
better. Start with thick panels and the corners.

## Audit

The audit takes a plan as above, or a whole result of `plan --json`. It calculates everything again: a verdict in the plan
does not count, and a result whose `room`, `rt60`, `treatment` or `target` was changed fails. It never raises. What cannot
be read is a violation, and the other checks are then `skipped`.

## Safety

The planner knows only what the plan states. It cannot see the room, so look at the place before you answer the
`blocks_` fields and `near_heat_source`.

- **Fire.** Large areas of material on walls and ceilings can spread a fire within minutes. Use only products with a fire
  certificate, for the fabric and the frame too, and keep the certificate. Never use polyurethane foam, packing foam, egg
  cartons or untreated cotton.
- **Heat.** Keep the clearance that the maker of the heater, the flue or the lamp demands. Remember welding and grinding
  sparks in a garage.
- **Exits.** Keep every door, the garage door and its emergency release, and escape windows free, and their signs visible.
- **Ventilation.** Never cover a vent or an air intake. With a gas appliance or a running engine, that can kill by carbon
  monoxide.
- **Electrical.** Keep the electrical panel, outlets and junction boxes free and reachable. Look for cables and pipes in
  the wall before you drill.
- **Weight.** Fix everything overhead with screws or wires into the structure, never with glue alone.
- **Dust and moisture.** Wear a mask, gloves and goggles when you cut mineral wool or fiberglass, and wrap it in fabric.
  Leave a gap at a damp wall.

This replaces neither the data sheet nor the local building and fire rules. Ask the fire authority or a professional if
the garage is rented, shared or used for a business.

## Agent harness

| Operation | What it does |
|---|---|
| `treatment.porous` | The same as `porous` |
| `treatment.plan` | The same as `plan` |
| `treatment.audit` | The same as `audit` |

MCP clients call them through `garage_operation`, with the name as `operation` and the arguments as `args`. They need an
operator session. There is no operation for `trap` alone; a trap in a plan is sized the same way. The
[API contract](../API_CONTRACT.md) lists every argument and its range.

The [ops MCP server](guides/mcp.md#room-treatment-and-acoustic-panels) has them as `treatment_porous`, `treatment_plan` and
`treatment_audit`. The dashboard has a read-only [panel](dashboard.md#room-treatment-planner) that calculates in the browser. **That
panel does not warn yet if `near_heat_source` is not stated**, so audit a finished plan with the command or an operation.

### Porous operation

<!-- example: treatment.porous -->
```json
{"preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 50, "frequencies_hz": [80]}
```

The result, shortened:

```json
{
  "applied": false,
  "verdict": "pass",
  "model": "miki_1990",
  "quarter_wave_hz": 571.67,
  "nrc": 0.9,
  "absorption": [
    {"frequency_hz": 80.0, "alpha_normal": 0.284, "alpha_random": 0.3117, "in_delany_bazley_range": false}
  ]
}
```

### Plan operation

<!-- example: treatment.plan -->
```json
{
  "room_dimensions_m": [6, 5, 2.7],
  "surface_preset": "drywall_workshop",
  "target_rt60_s": 0.5,
  "panels": [
    {
      "preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 50, "width_m": 0.6, "height_m": 1.2, "count": 12,
      "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false
    }
  ]
}
```

```json
{
  "applied": false,
  "ok": true,
  "verdict": "warn",
  "room": {"volume_m3": 81.0, "surface_area_m2": 119.4, "wall_ceiling_area_m2": 89.4},
  "rt60": {"baseline_source": "surface_preset", "baseline_mid_s": 2.219, "treated_mid_s": 0.9348, "baseline_bass_ratio": 0.4551, "treated_bass_ratio": 0.7049},
  "treatment": {"total_area_m2": 8.64, "coverage_pct": 9.664},
  "target": {"rt60_s": 0.5, "met": false, "needed_extra_absorption_m2": 10.286},
  "warnings": [
    "The RT60 at 500 and 1000 Hz is 0.93 s, above the target of 0.5 s."
  ],
  "recommendations": [
    "Add about 10.3 m2 of absorption (area times its absorption coefficient).",
    "mineral_wool_45kg: Repels water but dries slowly: keep it off the floor and off damp walls."
  ]
}
```

### Audit operation

<!-- example: treatment.audit -->
```json
{
  "plan": {
    "room_dimensions_m": [6, 5, 2.7],
    "surface_preset": "garage_concrete",
    "panels": [
      {
        "preset": "recycled_cotton_40kg", "thickness_mm": 50, "area_m2": 1.5, "count": 6,
        "blocks_egress": true, "blocks_ventilation": false, "blocks_electrical": false
      }
    ]
  }
}
```

```json
{
  "applied": false,
  "ok": false,
  "verdict": "fail",
  "violations": ["panels[0]: blocks an exit."],
  "warnings": [
    "The plan does not state for everything whether it is near a heat source.",
    "panels[0]: the material is not fire-rated.",
    "panels[0]: it is not stated whether this material without a known fire rating is near a heat source.",
    "All panels are too thin for bass: they absorb only treble, which leaves the room dull and boomy.",
    "The bass (125 and 250 Hz) lasts 3.3 times as long as the mid and high frequencies: the room sounds boomy."
  ]
}
```

### Errors

An unsafe treatment is a result with the verdict `fail`, not an error. These are refused:

| Code | Reason |
|---|---|
| `invalid_arguments` | The arguments do not fit the schema: an unknown name, a wrong type, or a number out of range |
| `invalid_request` | A value inside `room_dimensions_m`, a panel or a bass trap cannot be used, not exactly one of `preset` and `flow_resistivity_pa_s_m2` is given, or a trap cannot reach its target |

`true`, NaN and infinite values are never accepted as numbers.

## From Python

```python
from garage_audio import treatment_planner

panel = {'preset': 'mineral_wool_45kg', 'thickness_mm': 100, 'air_gap_mm': 50, 'area_m2': 0.72, 'count': 12}
slab = treatment_planner.calculate_porous_absorption(100, preset='mineral_wool_45kg', air_gap_mm=50)
trap = treatment_planner.design_bass_trap(50, 'membrane', depth_mm=150)
plan = treatment_planner.plan_room_treatment([6, 5, 2.7], target_rt60_s=0.5, panels=[panel])
report = treatment_planner.audit_treatment_plan(plan)
```

Refusals are `TreatmentPlannerError`, a `ValueError` with a `code`. The audit returns a report instead.

## Limitations

- **The RT60 formulas assume an even sound field.** A small room does not have one in the bass, where single modes
  dominate. Take the values at 63 and 125 Hz as a direction only, and measure.
- **The position is not calculated.** A panel at the first reflections or a trap in a corner does more than the same one
  elsewhere, but the numbers are the same.
- `target_mode` only says that the frequency is within reach of a trap or a deep panel, not that it is enough.
- Furniture, vehicles, people, open doors and the edges of panels are not counted. The presets for the surfaces are rough.
- The model is for porous material with an undivided air gap in front of a hard wall. A plastic film, a thick facing or
  paint changes it, and a light wall absorbs some bass itself.
- The trap formulas assume a limp panel and an airtight box. The stiffness of the panel and leaks shift the resonance.
- **Absorption is not sound insulation.** Panels do not keep the sound from the neighbours.
- Weight, fixings, cost and the cutting of the material are not worked out.
