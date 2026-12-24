# Headphone and monitor advisor

In quiet hours you may switch from the garage speakers to headphones or in-ear monitors (IEMs) on the USB interface, or to two small
monitors on the workbench. Four things often go wrong then: the output impedance of the amplifier changes the sound of the headphones,
the amplifier runs out of level, the session is too loud for too long, or the desk reflects the sound and cancels part of it. The
headphone and monitor advisor estimates all four from values that you give it, and it audits a whole plan. The code is in
`garage_audio/headphone_monitor_advisor.py` (standard library only) and is used [from Python](#examples). There is no command.

It is read-only: it opens no file or device, does not use the network, records and plays nothing, writes nothing and applies nothing.
Every result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

**It is no measurement and no medical advice.** A `pass` says that the stated values fit together, not that your ears are safe. Read
the [limitations](#limitations) first. For the way from the DAC to the speaker amplifiers, see [Gain staging](gain-staging.md). For
speakers instead of headphones, see [Amplifier matching](amp-matching.md). To write an advisor of your own, see
[Contribute an advisor](guides/contributing-advisors.md).

## Safety

- **Turn the volume all the way down before you put headphones on or plug them in.** Then raise it slowly. An output that was set for
  speakers or for less sensitive headphones can be far too loud.
- **Listening too loud for too long is the main risk of quiet hours on headphones.** Nobody else hears how loud it is, and ears get used
  to it. Keep the level low and take breaks.
- **Do not turn the music up to cover shop noise.** Use more isolation, or wait until the shop is quiet.
- **Wear hearing protection in a loud shop.** Headphones for music are not rated hearing protection. With machines running you also need
  to hear warnings.
- If your ears ring or sound feels dull, stop and rest them. If it does not go away, see a doctor.

## Functions

| Function | What it does |
|---|---|
| `evaluate_headphone_drive(spec)` | Checks whether an amplifier fits the headphones and reaches the target peak level |
| `evaluate_hearing_dose(spec)` | Works out the noise dose of a day's listening and the shop noise that leaks in |
| `plan_nearfield_workbench(spec)` | Checks the desk reflection, tilt, distance and stereo triangle of two monitors |
| `audit_headphone_monitor_plan(spec)` | Runs these three on one whole plan. Never raises |
| `error_payload(error)` | Turns a refusal into `{"code", "message"}` |

Each `spec` is one dict, and each of the first four functions returns one. For headphones you need the first two, and for monitors on a
desk the third. The dose also needs a `headphone_style`, so it is made for headphones and not for monitors.

## Formulas

### Headphone drive

`Z` is the impedance of the headphones in ohm:

```text
dB/Vrms            = dB/mW + 10 log10(1000 / Z)
damping factor     = Z / output impedance
voltage at load    = amp_max_vrms * Z / (Z + output impedance)
level by voltage   = dB/Vrms + 20 log10(voltage at load)
level by power     = dB/mW + 10 log10(amp_max_power_mw)
maximum SPL        = the smaller of the two levels
headroom           = maximum SPL - target peak

needed at the load = 10^((target peak - dB/Vrms) / 20)           in Vrms
needed from the amplifier = needed at the load * (Z + output impedance) / Z
needed power       = 10^((target peak - dB/mW) / 10)             in mW
```

**The 1/8 rule:** the output impedance should be at most one eighth of the headphone impedance. That is a damping factor of 8 or more.
With a lower one, the frequency response can tilt where the impedance of the driver has peaks or dips. An output impedance below
0.001 ohm counts as 0, and the damping factor is then `null`, for "no limit".

| `driver_type` | Meaning | Damping factor below 8 |
|---|---|---|
| `dynamic` | A cone or dome with a voice coil | Warns |
| `balanced_armature` | The small drivers of many IEMs | Warns |
| `planar` | A flat diaphragm with a nearly flat impedance | Passes with a note |

Data sheets state the sensitivity in one of two ways. Take the wrong one and the result is off by `10 log10(1000 / Z)`, which is about
15 dB at 32 ohm:

| `sensitivity_unit` | Meaning |
|---|---|
| `db_per_mw` | dB SPL at 1 mW, often written as dB/mW |
| `db_per_vrms` | dB SPL at 1 Vrms, often written as dB/V |

### Hearing dose

```text
NIOSH allowed time = 480 min * 2^((85 - level) / 3)
OSHA allowed time  = 480 min * 2^((90 - level) / 5)
dose               = 100 * session / allowed time                in %

bleed              = shop noise - isolation
margin             = listening level - bleed
```

NIOSH allows 85 dBA for 8 hours, and half the time for every 3 dB more. OSHA allows 90 dBA for 8 hours, and half the time for every
5 dB more. **NIOSH is stricter and decides.** The OSHA dose is only reported.

| `headphone_style` | Meaning | Isolation if not stated |
|---|---|---|
| `open_back` | Open headphones | 2 dB |
| `closed_back` | Closed headphones | 14 dB |
| `iem_silicone` | IEMs with silicone tips | 20 dB |
| `iem_foam` | IEMs with foam tips | 28 dB |

The isolation values are typical ones, not the rating of any product.

### Nearfield workbench

Both heights are above the desk, and the distance is measured along the desk:

```text
direct path        = sqrt(distance^2 + (ear - tweeter)^2)
path over the desk = sqrt(distance^2 + (ear + tweeter)^2)
first notch        = speed of sound / (2 * difference of the paths)
first peak         = speed of sound / difference of the paths
reflection point   = distance * tweeter / (tweeter + ear)        from the monitor
tilt               = atan2(ear - tweeter, distance)              positive is up
closest distance   = 3 * driver spacing
stereo ratio       = monitor spacing / distance
```

The reflection arrives a little later than the direct sound. At the notch frequency the two cancel, at the peak frequency they add up,
and it repeats further up. That is comb filtering. If the difference of the paths rounds to 0, there is no notch and no peak.

## Drive input

| Field | Values |
|---|---|
| `headphone_impedance_ohm` | 1 to 2000 ohm, required |
| `sensitivity_db` | 60 to 150 dB, required, in the unit of the next field |
| `sensitivity_unit` | `db_per_mw` or `db_per_vrms`, default `db_per_mw` |
| `amp_output_impedance_ohm` | 0 to 1000 ohm, required |
| `amp_max_vrms` | 0.01 to 100 Vrms, required. The largest voltage **without a load** |
| `amp_max_power_mw` | 0.01 to 100000 mW. The largest power into **this** load, if the amplifier states one |
| `target_peak_spl_db` | 60 to 130 dB, default 105 |
| `driver_type` | `dynamic`, `planar` or `balanced_armature`, default `dynamic` |

Without `amp_max_power_mw` only the voltage limits the level.

## Drive result

| Field | Meaning |
|---|---|
| `sensitivity_db_per_mw`, `sensitivity_db_per_vrms` | The sensitivity in both units |
| `damping_factor` | The damping factor, or `null` without an output impedance |
| `divider_loss_db` | What the output impedance takes away |
| `required_load_vrms`, `required_amp_vrms` | The voltage for the target, at the load and before the output impedance |
| `required_power_mw` | The power into the load for the target |
| `max_load_vrms` | The largest voltage at the load |
| `voltage_limited_spl_db`, `power_limited_spl_db` | The level that each limit allows. The second is `null` without a stated power |
| `max_spl_db`, `limited_by` | The smaller of the two, and `voltage` or `power` |
| `headroom_db` | Maximum minus target. Negative if the target is not reached |

The required values have no headroom in them. The advice about headroom adds 3 dB.

## Dose input

| Field | Values |
|---|---|
| `listening_level_dba` | The average level of the music at the ear, 30 to 140 dBA, required |
| `session_minutes` | The total of one day, 0.1 to 1440 min, required |
| `headphone_style` | `open_back`, `closed_back`, `iem_silicone` or `iem_foam`, required |
| `ambient_shop_dba` | The noise in the shop, 20 to 120 dBA, default 55 |
| `passive_isolation_db` | 0 to 60 dB. Takes the place of the [typical value](#hearing-dose) |

## Dose result

| Field | Meaning |
|---|---|
| `niosh_allowed_minutes`, `niosh_dose_pct` | The allowed time at this level, and the dose that decides |
| `osha_allowed_minutes`, `osha_dose_pct` | The same for OSHA, only for information |
| `max_minutes_full_dose`, `max_minutes_half_dose` | The time to a NIOSH dose of 100 % and of 50 %, never rounded up |
| `bleed_dba` | The shop noise that reaches the ear |
| `snr_db` | How far the music is above it. Negative if the noise is louder |

**The two `max_minutes` fields come from the dose alone.** They can be longer than the play cap of 240 minutes, or even than a day. They
are no advice to listen that long.

## Workbench input

| Field | Values |
|---|---|
| `listening_distance_m` | From a monitor to the listener along the desk, 0.1 to 10 m, required |
| `desk_to_tweeter_m` | Height of the tweeter above the desk, 0 to 3 m, required |
| `desk_to_ear_m` | Height of the ear above the desk, 0 to 3 m, required |
| `driver_spacing_mm` | From the centre of the woofer to the centre of the tweeter, 10 to 1000 mm, default 130 |
| `monitor_spacing_m` | From one monitor to the other, 0.1 to 10 m, default the listening distance |
| `speed_of_sound_mps` | 300 to 370 m/s, default 343 |

One of the two heights may be 0, but not both. If `monitor_spacing_m` is not given, the stereo triangle always passes, so state it.

## Workbench result

| Field | Meaning |
|---|---|
| `direct_path_m`, `reflected_path_m`, `path_difference_m` | The two paths and their difference |
| `first_notch_hz`, `first_peak_hz` | The first cancellation and the first peak, or `null` |
| `reflection_point_m` | Where the desk reflects, measured from the monitor, or `null` |
| `tweeter_tilt_deg` | The angle from the tweeter to the ear. Positive if the monitor has to look up |
| `min_integration_distance_m` | The closest distance at which the two drivers sum well |
| `stereo_ratio` | Monitor spacing divided by the distance |
| `ideal_monitor_spacing_m` | The same as the listening distance |

## Status rules

| Function | Check | Fails | Warns |
|---|---|---|---|
| Drive | `damping_factor` | | Below 8, but not for `planar` |
| Drive | `headroom` | Below 0 dB | From 0 to below 3 dB |
| Drive | `noise_floor` | | A sensitivity of 110 dB/mW or more: the noise of the amplifier can be heard as hiss |
| Dose | `niosh_dose` | Above 100 % | Above 50 % and up to 100 % |
| Dose | `listening_level` | 100 dBA or more, however short the session is | |
| Dose | `session_length` | | More than 240 min, the play cap of Garage Audio |
| Dose | `shop_noise` | | The music is less than 10 dB above the noise that leaks in |
| Workbench | `desk_bounce` | | The first notch is from 200 to 5000 Hz |
| Workbench | `driver_integration` | | Closer than 3 times the driver spacing |
| Workbench | `stereo_triangle` | | A stereo ratio below 0.85 or above 1.15 |

**The workbench never fails.** A bad position spoils the sound, but it does not harm ears or equipment. Most desks warn about the notch.
The tilt is not judged. From 5 degrees up or down the result advises to tilt the monitors.

**Exactly at a limit:** a damping factor of 8 and a headroom of 3 dB pass, and a headroom of 0 dB warns. A dose of 50 % passes and one of
100 % warns. A session of 240 min and a margin of 10 dB pass. A notch at 200 or 5000 Hz warns. A listener at exactly 3 times the driver
spacing passes, and so does a stereo ratio of 0.85 or 1.15.

Calculated values are judged as reported, rounded to 6 decimals. Most values in the messages have 2 decimals and are never rounded to the
better side.

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `headphone_drive`, `hearing_dose`, `nearfield_workbench` or `headphone_monitor_audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | `ok` is `false` only if the status is `fail`. The others are `pass` and `warn` |
| `verdict` | The same as `status` |
| `checks` | Each with `name`, `status` and `message`. In an audit a check can also be `skipped` |
| `issues` | Everything that warns or fails, each with `check`, `severity`, `message` and `recommendation` |
| `warnings`, `violations` | The messages that warn or fail |
| `recommendations` | What to do |
| `safety_note` | What the result is not, and the rules for the volume |
| `inputs` | The values used, with the defaults. In an audit they are in each section |

## Examples

Run the Python examples from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output. All
values are made up.

### Headphones that fit

This one is a whole command for the shell, and it prints the whole result:

```sh
PYTHONPATH=. python3 -B -c '
import json
from garage_audio.headphone_monitor_advisor import evaluate_headphone_drive
print(json.dumps(evaluate_headphone_drive({
    "headphone_impedance_ohm": 80, "sensitivity_db": 96, "amp_output_impedance_ohm": 1, "amp_max_vrms": 3}), indent=2))'
```

```json
{
  "schema_version": 1,
  "kind": "headphone_drive",
  "applied": false,
  "live_sound_changed": false,
  "ok": true,
  "status": "pass",
  "verdict": "pass",
  "sensitivity_db_per_mw": 96.0,
  "sensitivity_db_per_vrms": 106.9691,
  "damping_factor": 80.0,
  "divider_loss_db": 0.107901,
  "required_load_vrms": 0.797159073,
  "required_amp_vrms": 0.807123561,
  "required_power_mw": 7.943282347243,
  "max_load_vrms": 2.962962963,
  "voltage_limited_spl_db": 116.403625,
  "power_limited_spl_db": null,
  "max_spl_db": 116.403625,
  "limited_by": "voltage",
  "headroom_db": 11.403625,
  "inputs": {
    "headphone_impedance_ohm": 80.0,
    "sensitivity_db": 96.0,
    "sensitivity_unit": "db_per_mw",
    "amp_output_impedance_ohm": 1.0,
    "amp_max_vrms": 3.0,
    "amp_max_power_mw": null,
    "target_peak_spl_db": 105.0,
    "driver_type": "dynamic"
  },
  "checks": [
    {
      "name": "damping_factor",
      "status": "pass",
      "message": "The damping factor is 80.00."
    },
    {
      "name": "headroom",
      "status": "pass",
      "message": "The voltage limit of the amplifier leaves 11.40 dB of headroom above the target peak."
    },
    {
      "name": "noise_floor",
      "status": "pass",
      "message": "The sensitivity is 96.00 dB/mW."
    }
  ],
  "issues": [],
  "recommendations": [],
  "warnings": [],
  "violations": [],
  "safety_note": "Read-only: nothing was changed. This judges stated values, is no measurement and is no medical advice. Turn the volume all the way down before you put headphones on or plug them in, and raise it slowly. If your ears ring or sound feels dull, stop and rest them."
}
```

The output impedance is far below one eighth of 80 ohm, and there are 11 dB to spare. That headroom is not a reason to use it: the
target of 105 dB is for short peaks and not for the average level.

### Low damping and a power limit

```python
from garage_audio.headphone_monitor_advisor import evaluate_headphone_drive

low_damping = {'headphone_impedance_ohm': 32, 'sensitivity_db': 100, 'amp_output_impedance_ohm': 10, 'amp_max_vrms': 3}
power_limited = {'headphone_impedance_ohm': 32, 'sensitivity_db': 90, 'amp_output_impedance_ohm': 0.5, 'amp_max_vrms': 4,
                 'amp_max_power_mw': 50, 'target_peak_spl_db': 108, 'driver_type': 'planar'}
for spec in (low_damping, {**low_damping, 'driver_type': 'planar'}, power_limited):
    report = evaluate_headphone_drive(spec)
    print(report['status'], report['damping_factor'], report['max_spl_db'], report['limited_by'], report['headroom_db'])
    for text in report['violations'] + report['warnings'] + report['recommendations']:
        print('*', text)
```

```text
warn 3.2 122.128939 voltage 17.128939
* The damping factor is 3.20; at least 8 is recommended. The frequency response can tilt where the impedance of the driver has peaks or dips.
* Use an amplifier with an output impedance of at most 4.00 ohm.
pass 3.2 122.128939 voltage 17.128939
fail 64.0 106.9897 power -1.0103
* The power limit of the amplifier leaves -1.02 dB of headroom above the target peak: the target is not reached and the amplifier clips.
* To reach the target with 3 dB to spare, the amplifier needs 2.04 Vrms before its output impedance and 125.90 mW into 32 ohm. More sensitive headphones or a lower target help as well.
```

The first pair is loud enough, but 10 ohm is more than one eighth of 32 ohm. The same numbers pass for a planar driver. The last
amplifier has enough voltage, but not enough power into 32 ohm.

### Three listening sessions

```python
from garage_audio.headphone_monitor_advisor import evaluate_hearing_dose

for level, minutes, style, shop in ((75, 120, 'closed_back', 55), (85, 300, 'closed_back', 55), (75, 90, 'open_back', 70)):
    report = evaluate_hearing_dose({'listening_level_dba': level, 'session_minutes': minutes, 'headphone_style': style,
                                    'ambient_shop_dba': shop})
    print(level, minutes, style, report['status'], report['niosh_dose_pct'], report['osha_dose_pct'], report['bleed_dba'],
          report['snr_db'])
    for text in report['violations'] + report['warnings'] + report['recommendations']:
        print('*', text)
```

```text
75 120 closed_back pass 2.480314 3.125 41.0 34.0
85 300 closed_back warn 62.5 31.25 41.0 44.0
* The session takes 62.50 % of the daily NIOSH dose; at most 50 % leaves room for the rest of the day.
* The session lasts 300 min, more than the play cap of 240 min.
* For 300 min, listen at no more than 84.03 dBA, or at this level for no more than 240.00 min a day.
* Keep the sessions of one day to 240 min in total, with breaks in between.
75 90 open_back warn 1.860236 2.34375 68.0 7.0
* The music is 7.00 dB above the shop noise that reaches the ear; at least 10 dB is recommended. You are fighting shop noise of 70 dBA with open-back headphones.
* Use closed-back headphones or in-ear monitors, or listen when the shop is quiet. Do not turn the music up to cover the noise.
```

The first session passes every check. The second one is over half of the daily dose and over the play cap. The third one has a small
dose, but the shop is too loud for open headphones. The danger there is that you turn the music up.

### Two monitors on a workbench

```python
from garage_audio.headphone_monitor_advisor import plan_nearfield_workbench

desk = {'listening_distance_m': 0.8, 'desk_to_tweeter_m': 0.2, 'desk_to_ear_m': 0.4, 'monitor_spacing_m': 0.9}
too_close = {'listening_distance_m': 0.45, 'desk_to_tweeter_m': 0.2, 'desk_to_ear_m': 0.45, 'monitor_spacing_m': 1.2,
             'driver_spacing_mm': 180}
for spec in (desk, too_close):
    report = plan_nearfield_workbench(spec)
    print(report['status'], [(check['name'], check['status']) for check in report['checks']])
    for name in ('path_difference_m', 'first_notch_hz', 'first_peak_hz', 'reflection_point_m', 'tweeter_tilt_deg',
                 'min_integration_distance_m', 'stereo_ratio'):
        print(' ', name, report[name])
    for text in report['recommendations']:
        print('*', text)
```

```text
warn [('desk_bounce', 'warn'), ('driver_integration', 'pass'), ('stereo_triangle', 'pass')]
  path_difference_m 0.175379
  first_notch_hz 977.882884
  first_peak_hz 1955.765768
  reflection_point_m 0.266667
  tweeter_tilt_deg 14.036243
  min_integration_distance_m 0.39
  stereo_ratio 1.125
* Weaken the reflection: put a desk mat or an absorber about 0.27 m in front of the monitors, and use stands or pads that angle them at your ears. A thin mat only works at high frequencies. Raising the monitors moves the notch down but does not remove it. Do not fill the notch with EQ.
* Tilt the monitors up by about 14 degrees, so that the tweeters point at your ears.
warn [('desk_bounce', 'warn'), ('driver_integration', 'warn'), ('stereo_triangle', 'warn')]
  path_difference_m 0.275788
  first_notch_hz 621.854675
  first_peak_hz 1243.709351
  reflection_point_m 0.138462
  tweeter_tilt_deg 29.054604
  min_integration_distance_m 0.54
  stereo_ratio 2.666667
* Weaken the reflection: put a desk mat or an absorber about 0.14 m in front of the monitors, and use stands or pads that angle them at your ears. A thin mat only works at high frequencies. Raising the monitors moves the notch down but does not remove it. Do not fill the notch with EQ.
* Sit at least 0.54 m away, or use small or coaxial monitors.
* Put the monitors about 0.45 m apart, as far as you sit from them.
* Tilt the monitors up by about 29 degrees, so that the tweeters point at your ears.
```

The first desk is a usual one: only the reflection warns. In the second one the listener is too close for the two drivers, and the
monitors are too far apart. For the reflections of the room, see [Imaging advisor](imaging-advisor.md). For the place of larger speakers,
see [Placement advisor](placement-advisor.md).

## Audit

`audit_headphone_monitor_plan(spec)` judges a whole plan. At least one of the three sections is required:

| Field | Values |
|---|---|
| `headphone_drive` | The [drive input](#drive-input) |
| `hearing_dose` | The [dose input](#dose-input) |
| `nearfield_workbench` | The [workbench input](#workbench-input) |

| Check | Fails if |
|---|---|
| `structure` | The plan is not an object, has no section or has an unknown field |
| `headphone_drive` | The headroom is below 0 dB, or the section is refused |
| `hearing_dose` | The NIOSH dose is above 100 %, the level is 100 dBA or more, or the section is refused |
| `nearfield_workbench` | The section is refused |

What warns in a section warns in the audit too. A section that is not given is `skipped`.

`sections` holds the whole reports under the three names, or `null` for a section that is not given or refused. The messages name their
section and check, for example `hearing_dose.niosh_dose`. The advice for failures comes first in `recommendations`.

**The audit never raises, and it fails closed.** Whatever it cannot read is a `fail` with a message, never a silent `pass`. The sections
that can be read are still judged. If the plan itself is not an object, all three sections are `skipped`.

```python
from garage_audio.headphone_monitor_advisor import audit_headphone_monitor_plan

plan = {
    'headphone_drive': {'headphone_impedance_ohm': 80, 'sensitivity_db': 96, 'amp_output_impedance_ohm': 1, 'amp_max_vrms': 3},
    'hearing_dose': {'listening_level_dba': 94, 'session_minutes': 90, 'headphone_style': 'closed_back'},
    'nearfield_workbench': {'listening_distance_m': 0.8, 'desk_to_tweeter_m': 0.2, 'desk_to_ear_m': 0.4,
                            'monitor_spacing_m': 0.9},
}


def show(audit):
    print(audit['ok'], audit['status'], [check['status'] for check in audit['checks']])
    for text in audit['violations'] + audit['warnings']:
        print('*', text)


audit = audit_headphone_monitor_plan(plan)
show(audit)
print('First:', audit['recommendations'][0])

plan['hearing_dose']['listening_level_dba'] = 75
del plan['nearfield_workbench']
show(audit_headphone_monitor_plan(plan))

plan['hearing_dose']['session_minutes'] = float('nan')
show(audit_headphone_monitor_plan(plan))
show(audit_headphone_monitor_plan('no plan'))
```

```text
False fail ['pass', 'pass', 'fail', 'warn']
* hearing_dose.niosh_dose: The session takes 150.00 % of the daily NIOSH dose, more than the maximum of 100 %.
* nearfield_workbench.desk_bounce: The reflection from the desk cancels the direct sound at about 977.88 Hz, within 200 to 5000 Hz, where it colours the sound most. Every desk between a monitor and a listener does this.
First: For 90 min, listen at no more than 89.24 dBA, or at this level for no more than 30.00 min a day.
True pass ['pass', 'pass', 'pass', 'skipped']
False fail ['pass', 'pass', 'fail', 'skipped']
* hearing_dose: the section is refused: spec.session_minutes: is a NaN or an infinity
False fail ['fail', 'skipped', 'skipped', 'skipped']
* The plan is refused: the plan: must be an object
```

The four states are those of `structure`, `headphone_drive`, `hearing_dose` and `nearfield_workbench`, in this order. In the third run
the time is not a number, so the dose is refused and the audit fails. The headphones are still judged.

## Errors

A plan that is understood but bad is a result with `ok` false. Input that cannot be understood raises `HeadphoneMonitorAdvisorError`, a
`ValueError` with a `message` and a `code`. The audit reports the message as a failed check instead.

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, a value outside the tables above, or both heights of the workbench are 0 |
| `unknown_field` | A field that is not in the tables above |
| `missing_field` | A required field is missing |
| `too_large` | More than 1000 values, 12 levels, 10000 characters in a text, 64 bits in an integer, or 1 MiB |

`true` and `"32"` are not numbers. `None` counts as not given.

```python
from garage_audio.headphone_monitor_advisor import HeadphoneMonitorAdvisorError, error_payload, evaluate_hearing_dose

session = {'listening_level_dba': 75, 'session_minutes': 60}
for spec in (session, {**session, 'headphone_style': 'earbuds'}, {**session, 'headphone_style': 'iem_foam', 'level': 80}):
    try:
        evaluate_hearing_dose(spec)
    except HeadphoneMonitorAdvisorError as error:
        print(error_payload(error))
```

```text
{'code': 'missing_field', 'message': 'spec.headphone_style: is required'}
{'code': 'invalid_argument', 'message': 'spec.headphone_style: must be one of open_back, closed_back, iem_silicone, iem_foam'}
{'code': 'unknown_field', 'message': 'spec.level: unknown field; allowed: listening_level_dba, session_minutes, headphone_style, ambient_shop_dba, passive_isolation_db'}
```

## Limitations

- **The values are taken as stated.** They are not measurements. The true level at your eardrum is not known, and guessing it by ear is
  unreliable. The advisor does not work it out from the volume setting either.
- **It is no medical advice.** The NIOSH and OSHA limits are for noise at work and do not protect everybody. Some ears are more sensitive
  than others. If you have hearing loss or tinnitus, ask a professional.
- **The dose counts the music only.** Shop noise that leaks in, and noise during the rest of the day, come on top. The real dose can be
  much higher in a loud shop.
- `amp_max_vrms` is taken as the open-circuit voltage, so without a load. If your data sheet states the voltage into a load like yours,
  the output impedance is already in it, and the calculated level is too low.
- The isolation defaults are typical values. A loose tip, glasses under the pads or a worn seal isolate less. The isolation is one number
  for all frequencies, but low frequencies leak in more.
- The impedance is one number too. The real one changes with the frequency, most of all for IEMs with several drivers. A damping factor
  is a rule of thumb and does not say how much the sound changes.
- The maximum level is the one of a steady tone at the stated voltage or power. How the peaks of real music relate to that is not judged.
- The noise of the amplifier is not calculated. The hiss warning looks only at the sensitivity.
- The desk is taken as a flat and hard reflector that reaches past the reflection point. Its edge, the things on it, the walls and the
  directivity of the monitors are left out. The depth of the notch is not estimated.
- The audit does not check that the sections fit together: the level in `hearing_dose` is not compared with the maximum of
  `headphone_drive`.
- Nothing here limits the volume. A limiter for speakers, as in the [Limiter advisor](limiter-advisor.md), protects drivers and not ears.
  For listening quietly on the speakers, see [Loudness planner](loudness-planner.md).
