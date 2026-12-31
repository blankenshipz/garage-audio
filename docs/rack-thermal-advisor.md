# Rack thermal advisor

Amplifiers in a garage often stand in a cabinet, because of the dust, and the cabinet keeps the heat in. The rack thermal
advisor answers two questions: how much heat do the devices give off, and does the cabinet get rid of it with its vents, fans
and dust filter. It also checks a finished result. The code is in `garage_audio/rack_thermal_advisor.py` (standard library
only) and is used [from Python](#examples). There is no command.

It is read-only: it reads no sensor, switches no fan, plays nothing, opens no file or device, writes nothing and applies
nothing. Every result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you
type in.

For the climate of the garage itself, see the [environment advisor](environment-advisor.md); for the outlets and the
mains load, the [power and grounding advisor](power-grounding-advisor.md); for the power that a speaker needs,
[amplifier matching](amp-matching.md); for the noise of the room, the [noise floor advisor](noise-floor-advisor.md). To write an
advisor of your own, see [Contribute an advisor](guides/contributing-advisors.md).

## Safety rules

- **50 degrees C (122 F) inside is the hard ceiling.** No target may be higher, and a room that is as warm as that is no place
  for a rack. If the data sheet of a device allows less, its limit counts.
- **Plan for 45 degrees C (113 F) or less.** That is the default target. It leaves some room for hot spots, for dust in the
  filter and for a day that is hotter than the forecast.
- **Do not run amplifiers in a sealed cabinet** unless the result says that its surface is enough, and a thermometer in the
  closed cabinet agrees. A sealed cabinet of unknown size counts as too hot.
- **Never defeat a thermal protection, and never cover the vents of a device.** An amplifier that shuts down needs air, not a
  reset.
- **Leave mains wiring to an electrician.** That includes a mains-powered fan. Switch off and unplug the rack before
  you drill, cut or mount anything, and keep the metal chips out of the devices.
- **`suitable` does not mean safe.** It judges only the values you gave. Check the temperature after some hours of music.

## Functions

| Function | What it does |
|---|---|
| `evaluate_rack_heat_load(payload)` | The heat of all devices, and whether the closed cabinet loses it through its surface |
| `plan_cabinet_ventilation(payload)` | The airflow needed, and the temperature inside with the planned vents, fans and filter |
| `audit_rack_thermal_plan(payload)` | Checks a result of the other two against its inputs. Never raises |

Each takes one dict and returns a dict that is ready for JSON. The same input always gives the same result.

## Devices

Both functions take `devices`, a list of 1 to 64 objects. `evaluate_rack_heat_load` requires it.

### Device input

| Field | Applies to | Values |
|---|---|---|
| `kind` | All, required | See [the kinds](#kinds-and-defaults) |
| `name` | All | A printable text of 1 to 80 characters |
| `count` | All | How many of these there are, a whole number from 1 to 32, default 1 |
| `rated_output_w` | Amplifiers, required | Rated output of all channels together, 0.001 to 100000 W |
| `sub_class` | `sub_plate_amp` | `class_ab` or `class_d` (default) |
| `load_w` | All but amplifiers | Power it draws, or for a `power_supply` the DC power it delivers. 0 to 100000 W |
| `idle_w` | All | Power it draws at idle, 0 to 100000 W |
| `duty_cycle` | All | Average as a fraction of `rated_output_w` or `load_w`, 0 to 1 |
| `efficiency` | Amplifiers, `power_supply` | At the average output, 0.01 to 0.99 |
| `heat_w` | All | Measured heat of **one** such device, 0 to 100000 W. Replaces the model |

What is not an amplifier needs `load_w` or `idle_w`; if only `idle_w` is given, it counts as the load too. With `heat_w` none of
these powers is required. A field that does not apply to the kind is refused.

### Kinds and defaults

| `kind` | For | `idle_w` | `duty_cycle` | `efficiency` |
|---|---|---|---|---|
| `amp_class_ab` | Class AB amplifier | 15 | 0.125 | `pi / 4 * sqrt(duty_cycle)`, at most 0.55: 0.278 at 0.125 |
| `amp_class_d` | Class D amplifier | 8 | 0.125 | 0.85 |
| `sub_plate_amp` | Plate amplifier of a subwoofer | 10 | 0.125 | That of class AB or 0.85, by `sub_class` |
| `dsp_dac` | Audio interface, DAC or DSP | 0 | 1 | None |
| `sbc_host` | Raspberry Pi or another small computer | 0 | 1 | None |
| `power_supply` | Power supply whose load is outside the rack or listed on its own | 0 | 1 | 0.85 |
| `custom` | Switch, radio, charger and anything else | 0 | 1 | None |

A duty cycle of 1/8 is usual for music, and 1/3 for loud, dense music.

**The default efficiency of class AB follows the output.** Such an amplifier is efficient only near full power. At the
fraction `d` of its rated power an ideal output stage reaches `pi / 4 * sqrt(d)`: 0.278 at 1/8 and 0.453 at 1/3. The default is
that limit, rounded down to six places, and never more than 0.55, which it reaches from about half of the rated power. 1/8 of
the rated power is also the level at which amplifier safety standards measure the heat. A fixed 0.55 would state only about a
third of that heat, and could call a cabinet `suitable` that overheats.

A stated `efficiency` is taken as it is. If it is above that limit, the result says so in `recommendations`, but it stays `ok`:
the full-power figure of a data sheet (0.5 to 0.65) is not the efficiency at music levels. A real amplifier is below the limit,
so for a decision measure: the average power drawn from the outlet, minus the average power that goes to the speakers, is the
`heat_w`. If you do not know the second, leave it out, which is on the safe side.

### Heat formulas

| `method` | Used for | Heat of one device |
|---|---|---|
| `amplifier_model` | Amplifiers | `idle_w + rated_output_w * duty_cycle * (1 / efficiency - 1)` |
| `supply_loss_model` | `power_supply` | `idle_w + load_w * duty_cycle * (1 / efficiency - 1)` |
| `load_model` | `dsp_dac`, `sbc_host`, `custom` | `idle_w + (load_w - idle_w) * duty_cycle` |
| `measured` | Any kind with `heat_w` | `heat_w` |

The power that reaches the speakers does not heat the rack. All else that a device draws ends up as heat.

## Room and cabinet

Both functions take these fields. All of them are optional.

| Field | Values |
|---|---|
| `ambient_c` | Temperature of the room, -20 to 60 degrees C, default 25 |
| `ambient_f` | The same in degrees F, -4 to 140. Give only one of the two |
| `cabinet_width_mm`, `cabinet_height_mm`, `cabinet_depth_mm` | 10 to 10000 mm each. They belong together |
| `cabinet_volume_l` | 0.1 to 1000000 l, instead of the three dimensions |
| `cabinet_surface_m2` | 0.001 to 1000 m2. Replaces the calculated surface |
| `cabinet_material` | `steel_sheet` (default), `wood` or `plastic` |

Give the ambient of the hottest hour of the year at the place of the cabinet, not that of the weather report. The default of 25
degrees C is no summer garage.

The surface is that of all six sides. If only the volume is known, it is that of a cube, which is the smallest a box can have.
**A side against a wall, a floor or another cabinet loses little heat**: give `cabinet_surface_m2` with the free sides only.

| `cabinet_material` | Heat lost per m2 and degree C, `h` |
|---|---|
| `steel_sheet` | 5 W |
| `wood` | 4 W |
| `plastic` | 3 W |

These are cautious values for still air, with natural convection and radiation together.

## Heat load

`evaluate_rack_heat_load` compares the heat with what the closed cabinet loses at 45 degrees C inside:
`surface * h * (45 - ambient)`.

| Field | Meaning |
|---|---|
| `total_heat_w` | Heat of all devices |
| `heat_by_kind_w` | The same for each kind in the rack |
| `devices` | Each entry with `kind`, `name`, `count`, `output_w_avg`, `heat_w`, `efficiency`, `duty_cycle` and `method` |
| `ambient_c`, `ambient_f` | The ambient in both units |
| `cabinet_volume_l`, `cabinet_surface_m2` | Volume and surface, `null` if unknown |
| `heat_density_w_per_l` | Heat per litre of the cabinet, `null` if unknown |
| `passive_capacity_w` | What the closed cabinet loses at 45 degrees C inside. `null` without a cabinet, or in a room as warm as that |
| `passive_sufficient` | Whether that is enough, `null` without a cabinet |
| `cooling_needed` | `passive`, `active` or `unknown`. Here `active` means vents or a fan |

In the breakdown, `output_w_avg` and `heat_w` are those of all `count` devices together, while the input `heat_w` is that of one.
`output_w_avg` is the average power delivered, and `null` where the model has none.

| Flag | Meaning | `ok` |
|---|---|---|
| `ambient_too_hot` | The room has 50 degrees C or more | `false` |
| `passive_insufficient` | The closed cabinet cannot lose the heat, or the room has 45 degrees C or more | `false` |
| `high_heat_density` | More than 1 W per litre, which makes hot spots likely | Stays `true` |

`passive_insufficient` is the answer to a closed cabinet. Go on with `plan_cabinet_ventilation`. The checks are `ambient`,
`passive_cooling` and `heat_density`. Without a cabinet the result is a warning.

## Ventilation

### Ventilation input

Give exactly one of `total_heat_w` and `devices`. Everything else is optional, and so are the fields of
[room and cabinet](#room-and-cabinet).

| Field | Values |
|---|---|
| `total_heat_w` | Heat in the cabinet, 0 to 1000000 W |
| `devices` | [As above](#devices), instead of the total |
| `target_max_internal_c` | Highest temperature allowed inside, 25 to 50 degrees C, default 45 |
| `intake_exhaust_layout` | See the table below, default `passive_vents` |
| `dust_filter_class` | See [dust filters](#dust-filters), default `none` |
| `vent_area_cm2` | Free area of intake and exhaust together, 0.1 to 100000 cm2. Only for `passive_vents` |
| `fan_cfm` | Free-air rating of **one** fan, 0.1 to 100000 CFM. Only for the layouts with fans |
| `fan_count` | 1 to 64, a whole number, default 1. With `push_pull` the fans of **one** side |
| `fan_dba_at_1m` | Noise of one fan at 1 m, 0 to 120 dBA |

| `intake_exhaust_layout` | Meaning | What carries the heat away |
|---|---|---|
| `sealed` | No opening | The surface alone |
| `passive_vents` | Vents low and high, no fan | Surface and rising warm air |
| `active_exhaust` | Fans blow out, vents let air in | The fans alone. The surface is left out, on the safe side |
| `push_pull` | Fans on both sides | As above. Fans in a row move the same air, so they do not add up |

The free area of a grille is what is open between the bars, often half of its size.

### Airflow

```text
CFM = 3.16 * W / rise in degrees F
    = 1.76 * W / rise in degrees C
m3/h = 1.699 * CFM
```

One CFM is 0.000472 m3/s. Air at sea level weighs about 1.2 kg/m3 and takes up 1005 J per kg and degree C, so one CFM carries away
0.569 W per degree C, and 1 / 0.569 = 1.76. A degree C is 1.8 degrees F, and 1.76 * 1.8 = 3.17; the usual 3.16 differs only by
rounding. The advisor uses 1.76. On a mountain the air is thinner: at 1500 m plan about 16 % more.

The airflow in CFM that has to pass, by the heat and by the rise allowed between room and cabinet:

| Heat | 5 C (9 F) | 7 C (12.6 F) | 10 C (18 F) | 15 C (27 F) | 20 C (36 F) |
|---|---|---|---|---|---|
| 25 W | 8.8 | 6.3 | 4.4 | 2.9 | 2.2 |
| 50 W | 17.6 | 12.6 | 8.8 | 5.9 | 4.4 |
| 100 W | 35.2 | 25.1 | 17.6 | 11.7 | 8.8 |
| 200 W | 70.4 | 50.3 | 35.2 | 23.5 | 17.6 |
| 400 W | 140.8 | 100.6 | 70.4 | 46.9 | 35.2 |

A garage of 38 degrees C and the target of 45 leave only 7 degrees. That takes almost three times the air of a 25 degree
room.

### Dust filters

A filter costs airflow. The advisor multiplies the free-air flow by a factor:

| `dust_filter_class` | Factor | Good for |
|---|---|---|
| `none` | 1.00 | A clean room |
| `coarse_mesh` | 0.90 | Lint, insects and chips |
| `merv8` | 0.75 | Common workshop dust. A good start for a garage |
| `merv11` | 0.60 | Fine dust. Warns of `filter_choke_risk` |
| `hepa` | 0.35 | Seldom sensible in front of a small fan. Warns of `filter_choke_risk` |

```text
effective CFM = fan_cfm * fan_count * factor
required free-air CFM = required CFM / factor
```

The fan rating in free air, in CFM, for a garage of 38 degrees C and 45 degrees C inside, rounded up:

| Filter | 50 W | 100 W | 200 W | 400 W |
|---|---|---|---|---|
| `none` | 13 | 26 | 51 | 101 |
| `coarse_mesh` | 14 | 28 | 56 | 112 |
| `merv8` | 17 | 34 | 68 | 135 |
| `merv11` | 21 | 42 | 84 | 168 |
| `hepa` | 36 | 72 | 144 | 288 |

Buy a larger fan than that and run it slower: the factors are rules of thumb for a clean filter, and a dirty one lets less through.
A larger filter area helps as much as a coarser filter. Put the filter at the intake, seal the gaps around it and write the
date of the last cleaning on it. Metal dust conducts; see [dust](environment-advisor.md#dust) in the environment advisor.

### Temperature inside

| Layout | Rise above the room |
|---|---|
| `sealed` | `W / (surface * h)` |
| `passive_vents` | `W / (surface * h + CFM / 1.76)` |
| `active_exhaust`, `push_pull` | `1.76 * W / effective CFM` |

The CFM of passive vents are those of the stack effect, times the factor of the filter:

```text
Q = 0.6 * A * sqrt(2 * 9.81 * H * dT / T)   in m3/s
```

`A` is half of `vent_area_cm2` in m2, for one half is the intake and the other the exhaust. `H` is 0.7 times the height of the
cabinet, or 0.5 m without the dimensions. `T` is the ambient in kelvin. `dT` is 5 degrees C, or the rise allowed if that is less,
so the flow is not overstated for a cabinet at its target. A surface or vents that are not known count as nothing.

### Fan noise

`N` equal fans are `10 * log10(N)` dB louder than one: 3 dB for two, 6 dB for four. With `push_pull` the fans opposite are not
counted and add up to 3 dB more. More than 35 dBA at 1 m gives a warning, also with a layout that does not use fans. For what the noise does to quiet music, see the
[noise floor advisor](noise-floor-advisor.md).

### Ventilation result

| Field | Meaning |
|---|---|
| `total_heat_w` | The heat that was used |
| `ambient_c`, `ambient_f`, `cabinet_volume_l`, `cabinet_surface_m2` | As for the heat load |
| `target_max_internal_c` | The target that was used |
| `delta_t_c` | Rise allowed: target minus ambient. Zero or negative in a room that is too warm |
| `required_cfm`, `required_m3_per_hr` | Air that has to pass if it takes all the heat |
| `required_free_air_cfm` | Rating that the fans need for that, behind the filter |
| `filter_derating` | Factor of the filter |
| `effective_cfm` | Air that passes with this plan, `null` if unknown |
| `surface_capacity_w` | Heat that the surface loses at the target, `null` without a cabinet |
| `internal_c` | Temperature inside that the cabinet settles at, `null` if it cannot be estimated |
| `thermal_headroom_c` | Target minus `internal_c`. Negative means too hot |
| `fan_noise_dba` | All counted fans at 1 m, `null` if unknown |

The required airflows and the surface capacity are `null` if the room is not cooler than the target.

| Flag | Meaning | `ok` |
|---|---|---|
| `ambient_exceeds_target` | The room is not cooler than the target. No fan helps, only a cooler place | `false` |
| `insufficient_airflow` | Less air than needed, unless surface and vents together keep the target | `false` |
| `sealed_enclosure_overheat` | A sealed cabinet over the target, or one of unknown size | `false` |
| `thermal_shutdown_risk` | `internal_c` is over the target | `false` |
| `filter_choke_risk` | MERV 11 or HEPA, or a filter that costs the airflow that was enough without it | Stays `true` by itself |
| `fan_noise_high` | More than 35 dBA at 1 m | Stays `true` |

The checks are `ambient`, `airflow`, `internal_temperature`, `dust_filter` and `fan_noise`. `unused_inputs` is there only if you gave
`vent_area_cm2` or `fan_cfm` for a layout that does not count them, and is a warning. So is an unknown airflow or temperature, except
in a sealed cabinet, where it fails.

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
| `kind` | `rack_heat_load`, `cabinet_ventilation` or `audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | As in the table above |
| `severity`, `verdict`, `flags` | As described above. Not in an audit |
| `checks` | Each with `name`, `status` and `message`. A `skipped` check did not pass |
| `warnings`, `violations` | The messages of the checks that warn or fail |
| `recommendations` | What to do |
| `safety_note` | What the result does not cover |
| `inputs` | The values used, with `null` for what was not given. Not in an audit |

## Examples

Run them from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output. The powers are
made up; read those of your devices from their nameplates, or measure them.

### Steel tool cabinet in a summer garage

A class AB amplifier of 2 x 200 W in a closed steel tool cabinet, at 38 degrees C. With the 0.55 of its data sheet, which holds
near full power only, the bare cabinet seems to be enough. With the default, which is realistic for music, it is not:

```python
from garage_audio.rack_thermal_advisor import evaluate_rack_heat_load, plan_cabinet_ventilation

cabinet = {'ambient_c': 38, 'cabinet_width_mm': 600, 'cabinet_height_mm': 900, 'cabinet_depth_mm': 450,
           'cabinet_material': 'steel_sheet'}
amp = {'kind': 'amp_class_ab', 'name': 'Main amplifier', 'rated_output_w': 400}
for device in ({**amp, 'efficiency': 0.55}, amp):
    report = evaluate_rack_heat_load({'devices': [device], **cabinet})
    print(report['verdict'], report['flags'], report['total_heat_w'], report['passive_capacity_w'])

plan = plan_cabinet_ventilation({
    'devices': [amp], **cabinet, 'intake_exhaust_layout': 'active_exhaust',
    'dust_filter_class': 'coarse_mesh', 'fan_cfm': 80, 'fan_dba_at_1m': 30,
})
print(plan['verdict'], plan['flags'], plan['applied'], plan['live_sound_changed'])
print(plan['required_cfm'], plan['required_free_air_cfm'], plan['effective_cfm'])
print(plan['internal_c'], plan['thermal_headroom_c'])
```

```text
suitable [] 55.909091 85.05
do_not_use_as_is ['passive_insufficient'] 145.063382 85.05
suitable [] False False
36.473079 40.525643 72.0
41.545994 3.454006
```

One quiet 80 CFM fan behind a mesh keeps the cabinet more than 3 degrees below the target.

### Dust-filtered wall rack

A class D amplifier, a UMC1820 and a Raspberry Pi in a small wall rack of a woodshop, at 35 degrees C. The fan is the same each time;
only the filter changes:

```python
from garage_audio.rack_thermal_advisor import plan_cabinet_ventilation

rack = {
    'devices': [
        {'kind': 'amp_class_d', 'name': 'Amplifier', 'rated_output_w': 500},
        {'kind': 'dsp_dac', 'name': 'UMC1820', 'load_w': 20},
        {'kind': 'sbc_host', 'name': 'Raspberry Pi', 'idle_w': 3, 'load_w': 8, 'duty_cycle': 0.5},
    ],
    'ambient_c': 35, 'cabinet_width_mm': 550, 'cabinet_height_mm': 450, 'cabinet_depth_mm': 400,
    'intake_exhaust_layout': 'active_exhaust', 'fan_cfm': 12, 'fan_dba_at_1m': 24,
}
for name in ('none', 'merv8', 'merv11', 'hepa'):
    plan = plan_cabinet_ventilation({**rack, 'dust_filter_class': name})
    print(name, plan['verdict'], plan['effective_cfm'], plan['internal_c'], plan['flags'])
print(plan['total_heat_w'], plan['required_cfm'])

plan = plan_cabinet_ventilation({**rack, 'dust_filter_class': 'merv8', 'fan_cfm': 40, 'fan_count': 2})
print(plan['verdict'], plan['effective_cfm'], plan['internal_c'], plan['fan_noise_dba'])
```

```text
none suitable 12.0 41.53098 []
merv8 suitable 9.0 43.707974 []
merv11 do_not_use_as_is 7.2 45.884967 ['insufficient_airflow', 'thermal_shutdown_risk', 'filter_choke_risk']
hepa do_not_use_as_is 4.2 53.659944 ['insufficient_airflow', 'thermal_shutdown_risk', 'filter_choke_risk']
44.529412 7.837177
suitable 60.0 36.306196 27.0103
```

### Sealed wooden cabinet

Two amplifiers behind a closed door, to keep the dust out. This one fails:

```python
from garage_audio.rack_thermal_advisor import plan_cabinet_ventilation

plan = plan_cabinet_ventilation({
    'devices': [
        {'kind': 'amp_class_ab', 'rated_output_w': 200, 'efficiency': 0.27},
        {'kind': 'sub_plate_amp', 'sub_class': 'class_d', 'rated_output_w': 300},
    ],
    'ambient_c': 35, 'cabinet_width_mm': 500, 'cabinet_height_mm': 600, 'cabinet_depth_mm': 400,
    'cabinet_material': 'wood', 'intake_exhaust_layout': 'sealed',
})
print(plan['ok'], plan['verdict'], plan['severity'])
print(plan['flags'])
print(plan['total_heat_w'], plan['surface_capacity_w'], plan['internal_c'], plan['thermal_headroom_c'])
for text in plan['recommendations']:
    print('*', text)
```

```text
False do_not_use_as_is action_required
['insufficient_airflow', 'sealed_enclosure_overheat', 'thermal_shutdown_risk']
99.21024 59.2 51.758486 -6.758486
* Use an exhaust fan high in the cabinet and an intake low in it, with a rating of at least 18 CFM in free air in total, and some reserve.
* Do not run amplifiers in this sealed cabinet: open it, add vents low and high, or move them out of it.
```

### Room hotter than the target

On a day of 113 F in the garage no fan is large enough for a target of 45 degrees C:

```python
from garage_audio.rack_thermal_advisor import plan_cabinet_ventilation

plan = plan_cabinet_ventilation({
    'total_heat_w': 60, 'ambient_f': 113, 'intake_exhaust_layout': 'push_pull', 'fan_cfm': 200, 'fan_count': 2,
})
print(plan['ok'], plan['ambient_c'], plan['delta_t_c'], plan['required_cfm'], plan['flags'])
print(plan['violations'][0])
print(plan['recommendations'][0])
```

```text
False 45.0 0.0 None ['ambient_exceeds_target', 'thermal_shutdown_risk']
The room has 45.0 C and is not cooler than the target of 45 C: outside air cannot cool the cabinet to it.
Move the rack to a cooler or air-conditioned place: air from this room cannot cool it enough, whatever fans it has.
```

## Audit

`audit_rack_thermal_plan(payload)` checks a result that comes from somewhere else, for example from a file or an agent. The
payload is `{"inputs": ..., "result": ...}` and nothing else: `inputs` is the payload of the other function, and `result` is the
whole result. The advisor works everything out again from `inputs` and compares.

| Check | Fails if |
|---|---|
| `structure` | The result is not readable, has an unknown field, or does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is anything but `false`, anywhere in the payload. 0 is not `false` |
| `figures` | A heat, airflow, temperature or other figure differs |
| `verdict` | A severity, verdict, flag, message or piece of advice differs |

**`ok` means that the result is genuine, not that the rack stays cool.** An honest result that requires action is `ok` with
`Stated risk` warnings. The state of the rack is in `recomputed_severity` and `recomputed_verdict`, and `audited_kind` says
which function the result came from. All three are `null` if they could not be worked out.

Here somebody makes a hot cabinet look cool:

```python
import json
from garage_audio.rack_thermal_advisor import audit_rack_thermal_plan, plan_cabinet_ventilation

inputs = {'total_heat_w': 150, 'ambient_c': 40, 'intake_exhaust_layout': 'active_exhaust', 'fan_cfm': 30}
result = json.loads(json.dumps(plan_cabinet_ventilation(inputs)))
audit = audit_rack_thermal_plan({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['recomputed_verdict'])

result['internal_c'] = 44.0
audit = audit_rack_thermal_plan({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['recomputed_verdict'])
print(audit['violations'])
```

```text
True warn do_not_use_as_is
False fail do_not_use_as_is
['internal_c: does not match the recomputed 48.8.']
```

The audit never raises. What it cannot read is a violation, and the checks that it could not make are `skipped`. Numbers may
differ by rounding only (one part in a billion), and 60 is the same as 60.0.

## Errors

The other two functions raise `RackThermalAdvisorError`, a `ValueError` with a `message` and a `code`:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, two values that exclude each other, a field of another kind of device, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above, because it may be a misspelled one |
| `missing_field` | A required field is missing, or one of the three cabinet dimensions |
| `too_large` | More than 1000 values, more than 12 levels, a text of more than 8192 characters, an integer of more than 64 bits, or more than 1 MiB |

`true` and `"12"` are not numbers, and 2.0 is not a count. `None` counts as not given. An audit may have up to 4000 values.

```python
from garage_audio import rack_thermal_advisor

try:
    rack_thermal_advisor.plan_cabinet_ventilation({'total_heat_w': 100, 'target_max_internal_c': 60})
except rack_thermal_advisor.RackThermalAdvisorError as error:
    print(rack_thermal_advisor.error_payload(error))
```

```text
{'code': 'invalid_argument', 'message': 'payload.target_max_internal_c: must be a number from 25 to 50 C'}
```

## Limitations

- **The values are taken as stated**, and the result is an estimate for planning. It does not replace a thermometer in the rack.
- It is the steady state with well mixed air. Hot spots, such as the space right above an amplifier, are warmer.
- Not judged: sunlight on the cabinet, altitude, a hot neighbour such as a compressor, and the temperature ratings of the devices.
- The fan rating is for free air. Narrow vents, cables in the way and long ducts cost airflow, as a filter does. The curve
  of the fan and the data sheet of the filter are better than the factors here.
- The filter factors are for a clean filter. How fast it clogs is not predicted.
- Cooling air brings moisture and dust along. Condensation is a matter for the
  [environment advisor](environment-advisor.md#safety-rules).
