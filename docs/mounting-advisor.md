# Mounting advisor

A loudspeaker that falls or tips over can injure or kill. The mounting advisor works out the load on the fasteners of a wall
bracket, on the points of a ceiling mount, and how easily a floor stand tips over, and compares them with safety factors. It
also checks a finished result. The code is in `garage_audio/mounting_advisor.py` (standard library only) and is used
[from Python](#examples). There is no command.

It is read-only: it reads no sensor, opens no file or device, writes nothing and applies nothing. Every result is marked
`"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

**It is no structural approval.** A `pass` says that the stated values are plausible, not that your mount is safe. Read the
[limitations](#limitations) first. To write an advisor of your own, see
[Contribute an advisor](guides/contributing-advisors.md).

## Safety rules

- **Never hang a speaker above people without a second, independent steel tether or cable** on its own structural anchor.
- **Fasten to structure:** a wood stud, solid blocking, a joist, concrete or block. Never rely on hollow drywall for a speaker.
- **Keep people out from under the load** while you work, and lift with a helper.
- **Keep clear of the garage door.** Open it fully by hand and measure before you run the opener.
- **Follow the maker's instructions** for the mount and the fasteners, and ask a qualified rigger or structural engineer if
  anything is in doubt.

## Functions

| Function | What it does |
|---|---|
| `evaluate_wall_mount(payload)` | Checks the pull-out and the shear of the fasteners of a wall bracket |
| `evaluate_ceiling_mount(payload)` | Checks the hang points, the safety cable and the clearances of a hung speaker |
| `evaluate_stand_stability(payload)` | Checks how easily a speaker on a floor stand or a tripod tips over |
| `audit_mounting_plan(inputs, result)` | Checks a result of the other three against its inputs. Never raises |
| `error_payload(error)` | The `code` and `message` of a `MountingAdvisorError` as a dict |

The first three take one dict. Each returns a dict that is ready for JSON, and the same input always gives the same result.

## Formulas

`g` is 9.80665 m/s2, and the weight `W` in N is the whole mass in kg times `g`.

### Wall

`a` is the lever arm, `s` the vertical bolt spacing, `n_top` the number of top fasteners, and `n` the number of all of them:

```text
W           = (speaker + bracket) * g
Ft          = W * a / (s * n_top)               pull-out of each top fastener
Fv          = W / n                             shear of each fastener
tension SF  = pull-out capacity / Ft
shear SF    = shear capacity / Fv
combined SF = 1 / (Ft / pull-out capacity + Fv / shear capacity)
```

The bracket pivots on its bottom row, so the top row alone resists the pull-out. A top fastener carries tension and shear at
once. The two shares are therefore added up (linear interaction), and **the combined safety factor (SF) governs**. It is never
above the smaller of the other two. With a tension SF and a shear SF of 10 each, it is only 5.

### Ceiling

`n` is the number of hang points, and `theta` the angle of the slings **from the vertical**:

```text
W  = (speaker + hardware) * g
T  = W / (n * cos(theta))                       tension of each point
SF = ultimate load of a point / T
```

All points are taken to share the load equally. The flatter the slings, the higher the tension:

| Angle in degrees | Tension, compared with a vertical sling |
|---|---|
| 0 | 1.000 |
| 15 | 1.035 |
| 30 | 1.155 |
| 45 | 1.414 |
| 55 | 1.743 |

At 60 degrees it is twice as high. An angle of 60 degrees or more is refused.

### Stand

`R` is `base_radius_m`, and `r` the lever arm, from the centre to the line over which the stand tips:

```text
h_cg       = (speaker mass * speaker height + stand mass * stand height) / (speaker mass + stand mass)
tilt angle = atan(r / h_cg)
resisting moment   = (speaker mass + stand mass) * g * r
overturning moment = bump force * speaker height
tip-over SF        = resisting moment / overturning moment
```

Both heights are those of the centre of gravity above the floor.

| `base_type` | What `base_radius_m` means | Lever arm `r` |
|---|---|---|
| `tripod` | From the centre to a foot | 0.5 * R, to the line between two feet |
| `round_plate` | The radius of the plate | R |
| `square_plate` | **Half the side** of the plate, from the centre to the middle of an edge, not to a corner | R |

For a square plate of 0.6 m by 0.6 m, `base_radius_m` is 0.3.

## Wall input

| Field | Values |
|---|---|
| `speaker_mass_kg` | 0.001 to 500 kg, required |
| `bracket_mass_kg` | 0 to 500 kg, default 1.5 |
| `cantilever_arm_m` | From the wall to the centre of gravity of speaker and bracket, 0.001 to 20 m, required |
| `bolt_vertical_spacing_m` | From the top row of fasteners to the bottom row or contact, 0.001 to 20 m, required |
| `top_fastener_count` | A whole number, 1 to 64, required |
| `total_fastener_count` | A whole number, 2 to 64, and at least `top_fastener_count`, required |
| `substrate` | `wood_stud`, `concrete_cmu`, `hollow_drywall` or `metal_stud`, required |
| `fastener_size` | A size from the [capacity table](#fastener-capacities) for this substrate |
| `fastener_ultimate_pullout_n` | Ultimate pull-out load of one fastener, 0.001 to 1000000 N |
| `fastener_ultimate_shear_n` | Ultimate shear load of one fastener, 0.001 to 1000000 N |
| `has_safety_tether` | `true` or `false`, required |
| `overhead_walkway` | `true` if people can be below, default `true` |

Give `fastener_size`, or both ultimate loads, or all three. A stated load takes the place of the one from the table. Without a
size both loads are required, because a capacity is never assumed. A size that is not in the table for the substrate is refused,
even if both loads are given: leave the size out then.

### Fastener capacities

These are **ultimate (breaking) loads** in N per fastener, not working loads. The advisor applies the safety factor itself, so
do not state a load that the maker has already divided by one, or it counts twice.

| `substrate` | `fastener_size` | Pull-out in N | Shear in N |
|---|---|---|---|
| `wood_stud` | `lag_1/4` | 2500 | 1800 |
| `wood_stud` | `lag_5/16` | 3300 | 2400 |
| `wood_stud` | `lag_3/8` | 4000 | 3000 |
| `concrete_cmu` | `anchor_1/4_sleeve` | 1800 | 2500 |
| `concrete_cmu` | `anchor_3/8_sleeve` | 3000 | 4500 |
| `hollow_drywall` | `toggle_3/16` | 300 | 400 |
| `hollow_drywall` | `toggle_1/4` | 400 | 500 |
| `metal_stud` | `metal_toggle_1/4` | 800 | 1000 |

They are cautious estimates for planning, not the rating of any product, and they assume:

- **Wood stud:** lag screws with a pilot hole and at least 38 mm of thread in the centre of a sound softwood stud.
- **Concrete or block:** sleeve anchors in hollow block, which is the weaker case.
- **Hollow drywall:** toggles in drywall of 12.7 mm (1/2 in).
- **Metal stud:** a toggle through a thin (25 gauge) steel stud.

If your wall is worse than that, the table is too high for it. Use the maker's data for your fastener where you have them.

## Wall result

| Field | Meaning |
|---|---|
| `total_mass_kg`, `total_weight_n` | Speaker and bracket |
| `overturning_moment_nm` | `W * a` |
| `tension_per_top_fastener_n`, `shear_per_fastener_n` | `Ft` and `Fv` |
| `pullout_capacity_n`, `shear_capacity_n` | The ultimate loads used |
| `pullout_capacity_source`, `shear_capacity_source` | `stated` or `lookup`, from the table |
| `tension_safety_factor`, `shear_safety_factor` | Each load alone |
| `combined_safety_factor`, `governing_safety_factor` | Both together; the two fields are the same |
| `minimum_safety_factor`, `target_safety_factor` | 5 and 10 |

## Ceiling input

| Field | Values |
|---|---|
| `speaker_mass_kg` | 0.001 to 500 kg, required |
| `hardware_mass_kg` | Frame, slings and shackles, 0 to 500 kg, required |
| `hang_point_count` | A whole number, 1 to 64, required |
| `bridle_angle_deg` | Angle of the slings from the vertical, 0 to below 60 degrees, required |
| `point_ultimate_load_n` | Ultimate load of the weakest part of one point, 0.001 to 1000000 N, required |
| `has_secondary_safety_cable` | `true` or `false`, required |
| `ceiling_height_m` | 0.001 to 20 m, required |
| `speaker_bottom_height_m` | From the floor to the bottom of the speaker, 0.001 to 20 m, and below the ceiling, required |
| `garage_door_open_clearance_m` | From the speaker or its hardware to the open door, its tracks or the opener rail, -20 to 20 m |

A clearance of zero or less is an overlap. Without a clearance, the check is `skipped`; that is not a pass.

## Ceiling result

| Field | Meaning |
|---|---|
| `total_mass_kg`, `total_weight_n` | Speaker and hardware |
| `tension_per_point_n` | `T` |
| `point_capacity_n` | The ultimate load as given |
| `governing_safety_factor` | The SF of each point |
| `minimum_safety_factor`, `target_safety_factor` | 5 and 10 |

## Stand input

| Field | Values |
|---|---|
| `speaker_mass_kg`, `stand_mass_kg` | 0.001 to 500 kg, required. Ballast on the base belongs to the stand |
| `speaker_cg_height_m` | 0.001 to 20 m above the floor, required |
| `stand_cg_height_m` | 0 to 20 m above the floor, required |
| `base_radius_m` | 0.001 to 20 m, as in the [table above](#stand), required |
| `base_type` | `tripod`, `round_plate` or `square_plate`, required |
| `lateral_bump_force_n` | Sideways push at the centre of gravity of the speaker, 0.001 to 1000000 N, default 45 |

## Stand result

| Field | Meaning |
|---|---|
| `total_mass_kg`, `total_weight_n` | Speaker and stand |
| `combined_cg_height_m` | `h_cg` |
| `effective_lever_arm_m` | `r` |
| `static_tilt_angle_deg` | The stand tips over by itself when tilted this far |
| `resisting_moment_nm`, `overturning_moment_nm` | As in the formulas |
| `tip_over_safety_factor` | The resisting moment divided by the overturning one |
| `minimum_safety_factor`, `target_safety_factor` | 1.5 and 2.5 |

## Status rules

| Function | Check | Fails | Warns |
|---|---|---|---|
| Wall | `substrate` | `hollow_drywall` with a speaker above 3 kg, whatever the SF is | |
| Wall | `safety_factor` | Below 5 | From 5 to below 10 with `overhead_walkway`. Without it, this passes with a note |
| Wall | `safety_tether` | Missing with `overhead_walkway`, speaker above 15 kg | The same, above 5 kg and up to 15 kg |
| Ceiling | `safety_factor` | Below 5 | From 5 to below 10 |
| Ceiling | `secondary_safety_cable` | Missing, always | |
| Ceiling | `garage_door_clearance` | 0.05 m or less | Above 0.05 m and up to 0.15 m |
| Ceiling | `head_clearance` | | Speaker bottom below 2.1 m |
| Stand | `tip_over` | Below 1.5 | From 1.5 to below 2.5 |
| Stand | `static_tilt` | | Below 10 degrees |

**Exactly at a limit:**

- An SF of exactly 5 does not fail, and one of exactly 10 does not warn. The same holds for 1.5 and 2.5, for a tilt of 10
  degrees and for a height of 2.1 m.
- A speaker of exactly 3 kg on hollow drywall is not refused outright. One of exactly 5 kg needs no tether, and one of exactly
  15 kg without a tether only warns.
- The door is the exception: exactly 0.05 m fails, and exactly 0.15 m warns.

The mass limits count the speaker alone, without its bracket. Safety factors and angles are judged as reported, rounded to 6
decimals. The messages cut them to 2 decimals and never round them up.

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `wall_mount`, `ceiling_mount`, `stand_stability` or `audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | `ok` is `false` only if the status is `fail`. The others are `pass` and `warn` |
| `checks` | Each with `name`, `status` and `message` |
| `warnings`, `violations` | The messages that warn or fail |
| `recommendations` | What to do |
| `safety_note` | What the result does not cover |
| `inputs` | The values used, with the defaults. Not in an audit |

## Examples

Run them from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output.

### A bracket on a wood stud

```python
from garage_audio.mounting_advisor import evaluate_wall_mount

wall = {'speaker_mass_kg': 12, 'cantilever_arm_m': 0.25, 'bolt_vertical_spacing_m': 0.2, 'top_fastener_count': 2,
        'total_fastener_count': 4, 'substrate': 'wood_stud', 'fastener_size': 'lag_5/16', 'has_safety_tether': True}
report = evaluate_wall_mount(wall)
print(report['status'], report['applied'], report['live_sound_changed'])
print(report['total_weight_n'], report['tension_per_top_fastener_n'], report['shear_per_fastener_n'])
print(report['tension_safety_factor'], report['shear_safety_factor'], report['governing_safety_factor'])
```

```text
pass False False
132.389775 82.743609 33.097444
39.882234 72.513153 25.730474
```

### The same speaker on hollow drywall

```python
from garage_audio.mounting_advisor import evaluate_wall_mount

wall = {'speaker_mass_kg': 12, 'cantilever_arm_m': 0.25, 'bolt_vertical_spacing_m': 0.2, 'top_fastener_count': 2,
        'total_fastener_count': 4, 'substrate': 'hollow_drywall', 'fastener_size': 'toggle_1/4', 'has_safety_tether': False}
report = evaluate_wall_mount(wall)
print(report['ok'], report['status'], report['governing_safety_factor'])
for text in report['violations'] + report['warnings']:
    print('*', text)
```

```text
False fail 3.66228
* Hollow drywall must not carry a speaker of 12 kg; the limit is 3 kg, whatever the safety factor is.
* The governing safety factor is 3.66 (tension 4.83, shear 15.10, combined by linear interaction), below the minimum of 5.
* A speaker of 12 kg hangs above people without a safety tether.
```

### A speaker near the garage door

```python
from garage_audio.mounting_advisor import evaluate_ceiling_mount

ceiling = {'speaker_mass_kg': 20, 'hardware_mass_kg': 3, 'hang_point_count': 2, 'bridle_angle_deg': 30,
           'point_ultimate_load_n': 2000, 'has_secondary_safety_cable': True, 'ceiling_height_m': 3,
           'speaker_bottom_height_m': 2.3}
for clearance in (0.3, 0.1, 0.05):
    report = evaluate_ceiling_mount({**ceiling, 'garage_door_open_clearance_m': clearance})
    print(report['status'], report['tension_per_point_n'], report['governing_safety_factor'])
    for text in report['violations'] + report['warnings']:
        print('*', text)
```

```text
pass 130.223056 15.358263
warn 130.223056 15.358263
* The clearance to the open garage door is 0.1 m; more than 0.15 m is recommended.
fail 130.223056 15.358263
* The clearance to the open garage door is 0.05 m; at 0.05 m or less the door can hit the speaker.
```

### A tripod and a plate

```python
from garage_audio.mounting_advisor import evaluate_stand_stability

stand = {'speaker_mass_kg': 15, 'stand_mass_kg': 20, 'speaker_cg_height_m': 1.2, 'stand_cg_height_m': 0.2,
         'base_radius_m': 0.4}
for base in ('tripod', 'round_plate'):
    report = evaluate_stand_stability({**stand, 'base_type': base})
    print(base, report['status'], report['tip_over_safety_factor'], report['static_tilt_angle_deg'])
    print(report['effective_lever_arm_m'], report['resisting_moment_nm'], report['overturning_moment_nm'])
```

```text
tripod fail 1.271232 17.650124
0.2 68.64655 54.0
round_plate pass 2.542465 32.471192
0.4 137.2931 54.0
```

## Audit

`audit_mounting_plan(inputs, result)` checks a result that comes from somewhere else, for example from a file or an agent.
`inputs` is `{"function": ..., "payload": ...}`: the name in `function` says which of the other three functions made the result,
and `payload` is what was given to it. `result` is the whole result. The advisor works everything out again and compares.

| Check | Fails if |
|---|---|
| `structure` | The result is not readable, has an unknown field, or does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false`, anywhere. 0 is not `false` |
| `figures` | A mass, load, capacity, moment, angle or safety factor differs |
| `verdict` | A status, check, message or piece of advice differs |

**`ok` means that the result is genuine, not that the mount is safe.** An honest report of a mount that fails is `ok` with
`Stated risk` warnings. The state of the mount is in `recomputed_ok` and `recomputed_status`, and `audited_function` says which
function was used. They are `null` if they could not be worked out. `errors` has the same content as `violations`.

```python
import json
from garage_audio.mounting_advisor import audit_mounting_plan, evaluate_wall_mount

payload = {'speaker_mass_kg': 18, 'cantilever_arm_m': 0.3, 'bolt_vertical_spacing_m': 0.15, 'top_fastener_count': 2,
           'total_fastener_count': 4, 'substrate': 'wood_stud', 'fastener_size': 'lag_3/8', 'has_safety_tether': False}
inputs = {'function': 'evaluate_wall_mount', 'payload': payload}
result = json.loads(json.dumps(evaluate_wall_mount(payload)))
audit = audit_mounting_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_ok'], audit['recomputed_status'], len(audit['errors']))

result['ok'], result['status'] = True, 'pass'
audit = audit_mounting_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_ok'], audit['recomputed_status'])
for text in audit['errors']:
    print('*', text)
```

```text
True warn False fail 0
False fail False fail
* ok: does not match what the inputs give.
* status: does not match what the inputs give.
```

The audit never raises. What it cannot read is an error, and the checks that it could not make are `skipped`. Figures must agree
exactly, but 30 is the same as 30.0. It lists at most five differences for each check, and the number of the others. NaN or an
infinity anywhere in `inputs` or `result` fails.

## Errors

A mount that is understood but bad is a result with `ok` false. Input that cannot be understood raises `MountingAdvisorError`, a
`ValueError` with a `message` and a `code`:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above, because it may be a misspelled one |
| `missing_field` | A required field is missing, or a capacity is and there is no `fastener_size` |
| `unknown_fastener` | A `fastener_size` that is not in the table for the substrate |
| `too_large` | More than 1000 values, 12 levels, 10000 characters in a text, 64 bits in an integer, or 1 MiB |

`true` and `"4"` are not numbers, 0 and 1 are not `false` and `true`, and a count has to be 4, not 4.0. `None` counts as not
given. A result that is audited may have up to 5000 values.

## Limitations

- **The values are taken as stated.** The advisor cannot know whether a fastener really hit the stud, whether there was a pilot
  hole, how deep the thread sits, how near an edge it is, or in what state the wood, the block or the joist is.
- The strength of the bracket itself, of the threads in the speaker, and prying at the bracket are not judged.
- Several points or fasteners rarely share a load equally. One loose sling moves its load to the others.
- Vibration, corrosion, fatigue, earthquakes, shock loads, and a person hanging on the speaker are left out.
- A bump is a steady push at the centre of gravity of the speaker. A child who climbs, a car, or a pulled cable can do more.
- The stand is taken to be level, with the speaker centred on it. A sloped garage floor or a speaker set off to one side makes it
  worse.
- The clearance to the garage door is only as good as your measurement. Doors flex, and belts and springs age: check again after
  work on the door.
- The minimum of 5:1 and the recommended 10:1 above people follow common practice in overhead rigging. They do not replace the
  building code, the instructions of the maker, or a structural engineer.
