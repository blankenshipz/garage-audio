# Vibration advisor

A subwoofer shakes a garage in two ways: through the floor it stands on, and through the air. Isolation mounts act on the first
way only. The vibration advisor works out whether a set of mounts really isolates, or makes things worse, and what helps against
the garage door, tool chest or shelf that rattles. It also checks a finished result. The code is in
`garage_audio/vibration_advisor.py` (standard library only) and is used [from Python](#examples). There is no command.

It is read-only: it reads no sensor, plays nothing, opens no file or device, writes nothing and applies nothing. Every result is
marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

To design the subwoofer itself, see the [enclosure advisor](enclosure-advisor.md). To write an advisor of your own, see
[Contribute an advisor](guides/contributing-advisors.md).

## Safety rules

- **Do not let the enclosure tip.** A tall or stacked enclosure on soft mounts rocks. Put the mounts at the corners of a wide
  outrigger plinth, and use anti-tip straps or a wall tether, above all where children or a car can bump into it.
- **Do not let it walk.** A subwoofer creeps on smooth concrete. Use mounts that grip, and keep it away from edges and stairs.
- **Stay within the load rating of the mounts.** This advisor does not know it. A crushed pad no longer isolates, and an
  overloaded one can fail.
- **Lift heavy enclosures with enough people**, and keep fingers out of the gap while the mounts go in.
- **Leave the springs and cables of the garage door to a professional.** They are under high tension and can kill.
- **Switch the power off before you touch a light fixture.** Fluorescent tubes contain mercury; do not break them.
- **Protect your ears.** Looking for rattle at high level is loud work. Use a slow sweep at the lowest level that still rattles.
- **`suitable` does not mean safe.** It judges only the values you gave, not the floor, the mounts or the straps.

## Functions

| Function | What it does |
|---|---|
| `design_isolation_mount(payload)` | A loudspeaker on elastic mounts: deflection, natural frequency, transmissibility, stability |
| `evaluate_structure_rattle(payload)` | What rattles, through which path, and what helps against it |
| `audit_vibration_plan(inputs, result)` | Checks a result of the other two against its inputs. Never raises |

The first two take one dict. Each returns a dict that is ready for JSON, and the same input always gives the same result.

## Formulas

`M` is the mass of the enclosure, `n` the number of mounts, `k` the stiffness of one mount, `z` its damping ratio and
`g` = 9.80665 m/s2:

```text
m              = M / n                          mass on one mount, shared equally
F              = m * g                          load of one mount
deflection     = F / k
compression    = deflection / unloaded height
fn             = sqrt(k / m) / (2 * pi)         natural frequency
               ~ 15.76 / sqrt(delta_mm)         with the deflection in millimetres
f_iso          = sqrt(2) * fn                   isolation starts here
r              = f / fn
T              = sqrt((1 + (2*z*r)^2) / ((1 - r^2)^2 + (2*z*r)^2))
T at resonance = sqrt(1 + (2*z)^2) / (2*z)
dB             = 20 * log10(T)
```

So the static deflection alone gives the natural frequency. Press a ruler against the mount, with and without the load:

| Deflection in mm | `natural_frequency_hz` | `isolation_start_hz` |
|---|---|---|
| 0.5 | 22.29 | 31.52 |
| 1 | 15.76 | 22.29 |
| 2 | 11.14 | 15.76 |
| 3 | 9.10 | 12.87 |
| 5 | 7.05 | 9.97 |
| 10 | 4.98 | 7.05 |
| 25 | 3.15 | 4.46 |

**Below `f_iso` the mount amplifies vibration.** Transmissibility for some damping ratios:

| `z` | r = 0.5 | r = 1 | r = 1.41 | r = 2 | r = 3 | r = 5 |
|---|---|---|---|---|---|---|
| 0.02 | 1.33 | 25.02 | 1.00 | 0.33 | 0.13 | 0.04 |
| 0.08 | 1.33 | 6.33 | 1.00 | 0.35 | 0.14 | 0.05 |
| 0.1 | 1.33 | 5.10 | 1.00 | 0.36 | 0.15 | 0.06 |
| 0.2 | 1.31 | 2.69 | 1.00 | 0.41 | 0.19 | 0.09 |

More damping tames the resonance and costs some isolation far above it. In practice, aim for `fn` at a third to a half of the
lowest frequency you play; `fn` = f / sqrt(2) is only the point where the mount stops doing harm. The least deflection for that:

| `min_operating_hz` | `min_deflection_for_isolation_mm` |
|---|---|
| 16 | 1.95 |
| 20 | 1.25 |
| 25 | 0.80 |
| 30 | 0.56 |
| 40 | 0.32 |

## Mount input

| Field | Values |
|---|---|
| `enclosure_mass_kg` | Whole mass on the mounts, 0.1 to 2000 kg, required |
| `mount_type` | See the table below, required |
| `stiffness_n_per_m` | Of one mount, 1 to 1e10 N/m |
| `static_deflection_mm` | Under this load, 0.001 to 1000 mm |
| `unloaded_height_mm` | Height of the mount without load, 1 to 1000 mm, required |
| `enclosure_height_mm` | 10 to 5000 mm, required |
| `base_width_mm` | The **narrowest** side of the base, 10 to 5000 mm, required |
| `min_operating_hz` | Lowest frequency that is played, 1 to 500 Hz, required |
| `num_mounts` | A whole number from 1 to 64, default 4 |
| `damping_ratio` | 0.0001 to 1, default by type |
| `max_compression_pct` | 0.1 to 99.9 %, default by type |

One of `stiffness_n_per_m` and `static_deflection_mm` is required. If both are given they must agree within 1 percent, and the
stiffness is used.

| `mount_type` | Damping ratio | Largest compression in % |
|---|---|---|
| `elastomer_pad` | 0.08 | 20 |
| `neoprene_puck` | 0.1 | 25 |
| `sorbothane` | 0.2 | 20 |
| `coil_spring` | 0.02 | 50 |

These are typical values. The data sheet of your mount is better.

## Mount result

| Field | Meaning |
|---|---|
| `mass_per_mount_kg`, `force_per_mount_n` | Load of one mount |
| `stiffness_n_per_m`, `total_stiffness_n_per_m` | Of one mount, and of all together |
| `static_deflection_mm`, `static_compression_pct` | How far the mount is pressed, and which part of its height that is |
| `natural_frequency_hz` | `fn` |
| `isolation_start_hz` | `f_iso`; below it the mount amplifies |
| `damping_ratio` | The value that was used |
| `peak_transmissibility`, `peak_transmissibility_db` | At resonance |
| `at_min_operating` | The band at the lowest frequency that is played |
| `bands` | 20, 25, 31.5, 40, 50, 63, 80, 100 and 125 Hz, and `min_operating_hz` if it is none of these |
| `max_stiffness_for_isolation_n_per_m`, `min_deflection_for_isolation_mm` | Bounds for isolation from `min_operating_hz` up |
| `min_stiffness_for_compression_n_per_m`, `max_deflection_for_compression_mm` | Bounds of the compression limit |
| `min_unloaded_height_for_isolation_mm` | The least height that satisfies both |
| `aspect_ratio` | Height / base width |

Each band has `frequency_hz`, `frequency_ratio` (`r`), `transmissibility`, `transmissibility_db` (positive is amplification),
`isolation_db` (the same with the opposite sign) and `amplifies`.

### Safety checks

| Check | Flag | Set if | `ok` |
|---|---|---|---|
| `isolation` | `resonance_amplification_in_passband` | `isolation_start_hz` is above `min_operating_hz` | `false` |
| `compression` | `pad_bottoming_out_risk` | Compressed by more than `max_compression_pct` | `false` |
| `stability` | `tip_over_stability_risk` | More than 2.5 times as high as wide, **and** soft: 3 mm or 10 % or more | Stays `true` |
| `loading` | `underloaded_mount_stiff` | Deflection below 1 mm: practically a rigid foot | Stays `true` |
| `damping` | `damping_outside_typical_range` | Damping ratio not within 0.02 to 0.25 | Stays `true` |

Exactly at a limit is still allowed. The bounds pull in opposite directions: softer mounts isolate lower but are pressed further
and rock more. If isolation and compression contradict each other, take a **taller** mount, not a harder one. Fewer mounts put
more load on each and lower `fn`; more mounts raise it.

A low, wide enclosure on soft mounts can also rock. The check covers the height only, so push the enclosure gently at the
top before you trust it.

## Rattle input

| Field | Values |
|---|---|
| `floor_structure` | See [Floors](#floors), required |
| `sub_peak_spl_db` | Peak level of the subwoofer, 60 to 140 dB, required |
| `rattle_sources` | A list without repeats, see [Rattle sources](#rattle-sources), required. It may be empty |
| `isolation_used` | `true` if the subwoofer is on isolation mounts, default `false` |
| `natural_frequency_hz` | That of the mounts, 0.1 to 500 Hz. Only with `isolation_used` |
| `near_garage_door` | `true` if the subwoofer is near the door, default `false` |
| `high_pass_hz` | High-pass filter of the subwoofer, 5 to 200 Hz |

### Floors

| `floor_structure` | `isolation_benefit` | What to expect |
|---|---|---|
| `concrete_slab_on_grade` | `low` | Heavy and damped by the ground. Mounts stop creeping and scratches, but little rattle |
| `suspended_concrete` | `moderate` | Can resonate, and carries bass to the rooms around it |
| `wood_joist_above_garage` | `high` | The subwoofer stands above the garage; the joists shake all that hangs below |
| `wood_frame_shop_floor` | `high` | Light and resonant; shakes the chest and shelves that stand on it |

- **Concrete slab:** spend the money on the door and shelves first. Simple rubber feet are enough against creeping.
- **Wooden or suspended floor:** use soft mounts with a low `fn`. Place the subwoofer near a wall or beam that carries the
  joists, not in the middle of the span. Such a floor gives way itself, so the mounts isolate less than calculated.

### Rattle sources

The dominant path per floor. `airborne` means that mounts do not help, `structure_borne` that they do, and `both` that they help
with a part:

| `rattle_sources` | `concrete_slab_on_grade` | `suspended_concrete` | `wood_joist_above_garage` | `wood_frame_shop_floor` |
|---|---|---|---|---|
| `garage_door_track` | `airborne` | `airborne` | `both` | `airborne` |
| `tool_chest` | `airborne` | `both` | `structure_borne` | `structure_borne` |
| `metal_shelving` | `airborne` | `both` | `both` | `both` |
| `fluorescent_fixtures` | `airborne` | `airborne` | `both` | `airborne` |
| `drywall_studs` | `airborne` | `both` | `both` | `both` |

**No mount stops airborne bass of about 35 to 80 Hz from rattling a door.** A quick test: lift the subwoofer onto a thick folded
blanket or foam and play the same quiet sweep. If the rattle stays the same, it is airborne.

### Mitigations

| Source | What helps |
|---|---|
| Garage door | Nylon rollers, tight bolts, new weatherstrip, and a track adjusted so that the closed door sits firmly |
| Tool chest | Felt or neoprene liners in the drawers, latched drawers, secured handles and casters |
| Metal shelving | Felt or neoprene liners under loose items, tight bolts, shelving anchored to the wall |
| Light fixtures | Seated tubes, fixed covers and lenses, padded mounting points or enclosed LED fixtures |
| Drywall | Screws into the studs at the loose spots; fixed outlet covers, pipes and trim |
| Placement | The subwoofer away from the door and shelves. Then check the response again, because it changes too |
| High-pass filter | Helps against airborne rattle only if set above 35 Hz, which costs deep bass. Lower level is the other way |

## Rattle result

| Field | Meaning |
|---|---|
| `floor_structure`, `sub_peak_spl_db` | The values that were used |
| `isolation_benefit`, `floor_note` | What mounts can do on this floor, and why |
| `source_count`, `sources` | Each source with `source`, `dominant_path`, `isolation_helps`, `severity` and `mitigations` |
| `airborne_sources`, `structure_borne_sources` | Names of the sources for each path. A source with the path `both` is in both |
| `rattle_band_hz` | 35 to 80 Hz |
| `mount_isolation_start_hz` | `sqrt(2) * natural_frequency_hz`, or `null` |

A source is `ok` below 100 dB, `warn` from 100 dB and `action_required` from 110 dB. The door track is one step worse if the
subwoofer is near the door. The whole is as bad as its worst source, and one step worse from 3 sources on. Without a source it is
`ok`, or `warn` from 110 dB. These steps are rules of thumb.

| Flag | Set if |
|---|---|
| `high_spl`, `very_high_spl` | 100 dB or more, 110 dB or more |
| `many_rattle_sources` | 3 sources or more |
| `airborne_path_present` | At least one source is excited through the air |
| `isolation_recommended` | A source is excited through the structure, and no mounts are in use |
| `garage_door_proximity_risk` | The subwoofer is near the door, and its track rattles |
| `mount_amplifies_rattle_band` | The mounts isolate above 35 Hz only, on any floor but the slab on grade. A warning |

The checks are `rattle` and `mount_tuning`. The second is `skipped` without `natural_frequency_hz`.

## Verdicts

| `verdict` | `severity` | `status` | `ok` |
|---|---|---|---|
| `suitable` | `ok` | `pass` | `true` |
| `improve` | `warn` | `warn` | `true` |
| `do_not_use_as_is` | `action_required` | `fail` | `false` |

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `isolation_mount`, `structure_rattle` or `audit` |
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

### JSON payloads

For `design_isolation_mount`:

```json
{"enclosure_mass_kg": 40, "num_mounts": 4, "mount_type": "sorbothane", "static_deflection_mm": 5,
 "unloaded_height_mm": 40, "enclosure_height_mm": 500, "base_width_mm": 450, "min_operating_hz": 25}
```

For `evaluate_structure_rattle`:

```json
{"floor_structure": "concrete_slab_on_grade", "sub_peak_spl_db": 105, "rattle_sources": ["garage_door_track", "tool_chest"],
 "near_garage_door": true, "high_pass_hz": 25}
```

### Mounts that work

```python
import json
from garage_audio.vibration_advisor import design_isolation_mount

mounts = json.loads('''{"enclosure_mass_kg": 40, "mount_type": "sorbothane", "static_deflection_mm": 5,
    "unloaded_height_mm": 40, "enclosure_height_mm": 500, "base_width_mm": 450, "min_operating_hz": 25}''')
report = design_isolation_mount(mounts)
print(report['verdict'], report['applied'], report['live_sound_changed'])
print(report['natural_frequency_hz'], report['isolation_start_hz'], report['static_compression_pct'])
for band in report['bands'][:4]:
    print(band['frequency_hz'], 'Hz', round(band['transmissibility_db'], 1), 'dB')
```

```text
suitable False False
7.04848 9.968056 12.5
20.0 Hz -13.5 dB
25.0 Hz -16.5 dB
31.5 Hz -19.4 dB
40.0 Hz -22.0 dB
```

### Mounts that make it worse

Hard pucks under a light, tall enclosure, and pads that are too soft:

```python
from garage_audio.vibration_advisor import design_isolation_mount

box = {'enclosure_mass_kg': 30, 'mount_type': 'neoprene_puck', 'unloaded_height_mm': 25, 'enclosure_height_mm': 1200,
       'base_width_mm': 400, 'min_operating_hz': 20}
for deflection in (0.8, 8):
    report = design_isolation_mount({**box, 'static_deflection_mm': deflection})
    print(report['ok'], report['verdict'], [name for name, found in report['flags'].items() if found])
    for text in report['violations'] + report['warnings']:
        print('*', text)
```

```text
False do_not_use_as_is ['resonance_amplification_in_passband', 'underloaded_mount_stiff']
* The mounts resonate at 17.6 Hz and isolate above 24.9 Hz only; at the lowest operating frequency of 20 Hz the level changes by +8.9 dB.
* Each mount carries 7.50 kg and deflects by 0.80 mm: it is practically rigid at subwoofer frequencies.
False do_not_use_as_is ['pad_bottoming_out_risk', 'tip_over_stability_risk']
* The mounts are compressed by 8.00 mm, 32.0 % of their height; the limit is 25 %.
* The enclosure is 3.00 times as high as its base is wide, on soft mounts.
```

### A rattling garage door

```python
from garage_audio.vibration_advisor import evaluate_structure_rattle

garage = {'sub_peak_spl_db': 105, 'rattle_sources': ['garage_door_track', 'tool_chest'], 'near_garage_door': True}
for floor in ('concrete_slab_on_grade', 'wood_frame_shop_floor'):
    report = evaluate_structure_rattle({**garage, 'floor_structure': floor})
    print(floor, report['verdict'], 'isolation benefit:', report['isolation_benefit'])
    for source in report['sources']:
        print('*', source['source'], source['dominant_path'], source['severity'])
    print('mounts recommended:', report['flags']['isolation_recommended'])
```

```text
concrete_slab_on_grade do_not_use_as_is isolation benefit: low
* garage_door_track airborne action_required
* tool_chest airborne warn
mounts recommended: False
wood_frame_shop_floor do_not_use_as_is isolation benefit: high
* garage_door_track airborne action_required
* tool_chest structure_borne warn
mounts recommended: True
```

## Audit

`audit_vibration_plan(inputs, result)` checks a result that comes from somewhere else, for example from a file or an agent.
`inputs` is the payload of the other function, and `result` is the whole result. The advisor works everything out again from
`inputs` and compares.

| Check | Fails if |
|---|---|
| `structure` | The result is not readable, has an unknown field, or does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false`, anywhere. 0 is not `false` |
| `figures` | A frequency, transmissibility, load, source or other figure differs |
| `verdict` | A severity, verdict, flag, message or piece of advice differs |

**`ok` means that the result is genuine, not that the design is safe.** An honest refusal is `ok` with `Stated risk` warnings. The
state of the design is in `recomputed_severity` and `recomputed_verdict`, and `audited_kind` says which function the result
came from. All three are `null` if they could not be worked out. `errors` has the same content as `violations`.

```python
import json
from garage_audio.vibration_advisor import audit_vibration_plan, design_isolation_mount

inputs = {'enclosure_mass_kg': 30, 'mount_type': 'neoprene_puck', 'static_deflection_mm': 0.8, 'unloaded_height_mm': 25,
          'enclosure_height_mm': 500, 'base_width_mm': 400, 'min_operating_hz': 20}
result = json.loads(json.dumps(design_isolation_mount(inputs)))
audit = audit_vibration_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_verdict'], len(audit['errors']))

result['natural_frequency_hz'] = 7.0
result['flags']['resonance_amplification_in_passband'] = False
audit = audit_vibration_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_verdict'])
for text in audit['errors']:
    print('*', text)
```

```text
True warn do_not_use_as_is 0
False fail do_not_use_as_is
* natural_frequency_hz: does not match the recomputed 17.6212.
* flags.resonance_amplification_in_passband: does not match what the inputs give.
```

The audit never raises. What it cannot read is an error, and the checks that it could not make are `skipped`. Numbers may
differ by rounding only (one part in a billion), and 7 is the same as 7.0. It lists at most five differences for each check, and
the number of the others.

## Errors

A design that is understood but bad is a result with `ok` false. Input that cannot be understood raises
`VibrationAdvisorError`, a `ValueError` with a `message` and a `code`; `error_payload(error)` returns both as a dict:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above, because it may be a misspelled one |
| `missing_field` | A required field is missing, or both stiffness and deflection are |
| `conflicting_fields` | Stiffness and deflection contradict each other, or `natural_frequency_hz` without `isolation_used` |
| `too_large` | More than 1000 values, more than 12 levels, a text of more than 8192 characters, an integer of more than 64 bits, or more than 1 MiB |

`true` and `"4"` are not numbers, and `num_mounts` has to be 4, not 4.0. `None` counts as not given. An audit may have up to 4000
values.

## Limitations

- **The values are taken as stated**, and the result is a plan. It does not replace the data sheet or a measurement.
- The model is linear, with one degree of freedom: the enclosure moves straight up and down on a rigid floor. Real mounts are not
  linear, and get harder the further they are pressed.
- Elastomers are stiffer in motion than at rest. The real natural frequency is then **higher** than the one given here, and
  isolation starts higher too. Leave a margin.
- Not judged: rocking and sideways motion, uneven load (the amplifier or driver is on one side), creep over months, temperature,
  and a floor that is itself resilient.
- Rattle is a table of rules, not a simulation. The real path depends on the building; the blanket test above tells more.
- Transmissibility is about vibration in the structure. It is not the change of the sound level in the room.
