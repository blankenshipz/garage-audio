# Outdoor zone advisor

A zone on the patio, the deck or the driveway brings the music from the garage to the people outside. It needs weatherproof speakers, and
often a long cable, for which 70 V or 100 V distributed audio is made. Four things often go wrong: the far edge is too quiet while the
seats near the speakers are too loud, the line overloads the amplifier or loses power in the cable, bass saturates the transformers of
the speakers, or water and sun get into the equipment. The outdoor zone advisor estimates all four from values that you give it, and it
audits a whole plan. The code is in `garage_audio/outdoor_zone_advisor.py` (standard library only) and is used
[from Python](#examples). There is no command.

It is read-only: it opens no file or device, does not use the network, records and plays nothing, writes nothing and applies nothing.
Every result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

**It is no measurement, no electrical approval and no legal advice.** A `pass` says that the stated values fit together, not that your
wiring is safe or that the neighbors hear nothing. Read the [limitations](#limitations) first. For speakers that stay inside and play
through the open bay door, see the [open door advisor](open-door-advisor.md). For ordinary 4 and 8 ohm speaker cable, see the
[cabling advisor](cabling-advisor.md). To write an advisor of your own, see
[Contribute an advisor](guides/contributing-advisors.md).

## Safety

- **Outdoors, use only mains outlets with GFCI (RCD) protection** and a weatherproof cover. Never bypass a GFCI that trips; find out
  why. See [Power and grounding](power-grounding-advisor.md#safety-rules).
- **A 70 V or 100 V line can give a shock.** It is not the harmless low voltage of a normal speaker cable. Switch the amplifier off and
  **unplug it before you touch the wiring**, and cover every terminal.
- **Leave fixed mains wiring to a licensed electrician**, and follow the local electrical code for the speaker line too.
- **Secure every speaker overhead with a safety cable** on its own structural anchor. Wind and rust work on an outdoor mount for years.
  See the [mounting advisor](mounting-advisor.md#safety-rules).
- **Protect your ears.** It is louder close to the speakers than at the far edge. From 85 dBA, long exposure can harm hearing.
- **Think of the neighbors.** Outdoors no wall holds the sound back, and bass carries furthest. Know the local noise rules and quiet
  hours, and measure at the property line.

## Functions

| Function | What it does |
|---|---|
| `plan_outdoor_coverage(spec)` | Level at the far edge, drop from front to back, power needed, and how far the sound carries |
| `plan_70v_distributed_line(spec)` | Checks the amplifier load, the cable loss and the high-pass of a 70 V or 100 V line |
| `evaluate_weatherproofing(spec)` | Compares the IP rating, the wiring, the sun and the temperature with the place of a speaker |
| `audit_outdoor_zone_plan(spec)` | Runs these three on one whole plan. Never raises |
| `error_payload(error)` | Turns a refusal into `{"code", "message"}` |

Each `spec` is one dict, and each of the first four functions returns one. Speakers of 4 or 8 ohm on normal speaker cable need only the
first and the third.

## Formulas

### Coverage

Outdoors there is no room that adds level, so the advisor uses the inverse square law of the free field: every doubling of the distance
costs 6 dB. The speakers are taken to be at the front edge of the area, and `depth` runs away from them:

```text
height          = mount_height_m - ear_height_m
d_near          = sqrt(max(1, 0.2 * depth)^2 + height^2)         in m
d_far           = sqrt(depth^2 + height^2)                       in m
dropoff         = 20 log10(d_far / d_near)

peak at 1 m     = sensitivity + 10 log10(speaker_max_watts)      one speaker
peak at d_far   = peak at 1 m - 20 log10(d_far)
average         = peak - crest factor
headroom        = peak at d_far - (target + crest factor)
                = average at d_far - target
required power  = 10^((target + crest factor - sensitivity + 20 log10(d_far)) / 10)     in W per speaker

all speakers    = average of one speaker at 1 m + 10 log10(speaker_count)
d_quiet         = 10^((all speakers - neighbor limit) / 20)      in m
```

**The target is an average level, and one speaker has to reach it alone at the far edge.** What the other speakers add is left out, which
is on the safe side.

**Too little headroom and a missed target are the same thing here.** The peak headroom equals the average level minus the target. So the
two questions "do the peaks fit?" and "is the target reached?" have one answer, and there is one check for both, `target_level`. It fails
below 0 dB, and there is no separate warning for the headroom.

**`d_quiet` is how far away the sound still reaches the limit of the neighbors**, with all speakers at **full power**. The signals are
added as incoherent, so twice the speakers give 3 dB more and 1.41 times the distance. If you play only as loud as the target, divide it
by `10^(headroom / 20)`. It is an estimate and is not judged.

A higher mount makes the near and the far distance more alike, so the level gets more even. With the default heights, an area deeper than
about 3.5 m already warns about the drop.

### Distributed line

On a 70 V or 100 V line, each speaker has a step-down transformer with taps. The tap sets the power that the speaker takes, so the
wattages simply add up:

```text
total           = sum of the taps                                in W
utilization     = 100 * total / amp_rated_watts                  in %
recommended amp = total / 0.8                                    in W

Z_line          = line_voltage^2 / total                         in ohm
R_loop          = 2 * cable_length_m * ohm per km / 1000         there and back
loss_db         = 10 log10((Z_line + R_loop) / Z_line)
loss_pct        = 100 * R_loop / (Z_line + R_loop)
level_drop_db   = 20 log10((Z_line + R_loop) / Z_line)
```

**Keep 20 % of the amplifier in reserve.** Above 80 % utilization warns, and above 100 % fails.

**The loss is worked out as if all speakers were at the far end.** That is the worst case for a line with speakers along the way.

**`loss_db` and `level_drop_db` are not the same.** `loss_db` is the part of the amplifier power that heats the cable, and it is judged.
`level_drop_db` is how much quieter the speakers get than with a perfect cable. It is always twice as many dB, because the resistance of
the cable also lowers the power that the line draws. It is reported but **not judged**. So a line that just passes with a loss of 1 dB
plays 2 dB quieter, and one at the maximum of 2.5 dB plays 5 dB quieter.

The resistance is that of solid copper at 20 C:

| AWG | Ohm per km | AWG | Ohm per km |
|---|---|---|---|
| 10 | 3.277 | 17 | 16.61 |
| 11 | 4.132 | 18 | 20.95 |
| 12 | 5.211 | 19 | 26.42 |
| 13 | 6.571 | 20 | 33.31 |
| 14 | 8.286 | 21 | 42.00 |
| 15 | 10.45 | 22 | 52.96 |
| 16 | 13.17 | | |

**A high-pass filter is mandatory.** The core of a small transformer can carry only so much magnetic flux, and at the same voltage the
flux doubles when the frequency halves. Bass therefore saturates it. A saturated transformer is nearly a short circuit: the sound
distorts and the amplifier can trip or be damaged. Set the filter to 50 to 70 Hz, in the amplifier or in the DSP before this line. A line
without a stated `hpf_hz` fails.

### Weatherproofing

An IP rating has two digits, the first for dust and the second for water. They are compared one by one with the smallest rating for the
place:

| `exposure_tier` | Meaning | Smallest rating | Missing drip loop |
|---|---|---|---|
| `covered_eave` | Under a roof or an eave | IP44 | Warns |
| `open_patio` | In the open, partly sheltered | IP55 | Warns |
| `full_rain_sun` | Fully in the rain and the sun | IP65 | Fails |
| `coastal_salt` | Near the sea, with salt in the air | IP66 | Fails |

- **Drip loop:** let the cable hang lower than the terminals and the hole in the wall, so that water drips off at the lowest point and
  does not run along the cable into them.
- **Sun:** UV light makes jackets and enclosures brittle if they are not rated for it. **`uv_direct_sun` defaults to `true`, so a spec
  that leaves it out warns.** State `false` if the speaker and its cable are in the shade.
- **Salt:** **`coastal_salt` always warns**, because an IP rating says nothing about corrosion. No input takes this warning away, so
  the best status of this tier is `warn`.
- **Temperature:** below -20 C, surrounds, seals and jackets turn stiff. Above 50 C, voice coils and amplifiers have less reserve.
- **IPx7 and higher:** a water digit of 7 to 9 is a test under water or with steam and does not include the one with water jets. It passes, but
  outside of `covered_eave` the result advises a double rating such as IP66/IP67.
- **Underground:** wire that is not for direct burial is only advised about, because it is not known if a run goes underground.

## Coverage input

| Field | Values |
|---|---|
| `area_depth_m` | Depth of the area away from the speakers, 1 to 100 m, required |
| `area_width_m` | Width of the area, 1 to 200 m, required |
| `speaker_count` | A whole number from 1 to 100, required |
| `mount_height_m` | 0.1 to 15 m, default 2.6 |
| `ear_height_m` | 0.1 to 10 m, default 1.5. Seated ears are at about 1.2 m |
| `speaker_sensitivity_db_1w_1m` | 60 to 120 dB at 1 W and 1 m, default 88 |
| `speaker_max_watts` | The most power one speaker gets, 0.1 to 5000 W, default 80. **On a 70 V or 100 V line, give the tap** |
| `target_spl_db` | The average level at the far edge, 40 to 120 dB, default 78 |
| `crest_factor_db` | How far the peaks are above the average, 0 to 30 dB, default 12 |
| `ambient_noise_dba` | 20 to 110 dBA, default 50 |
| `neighbor_limit_dba` | 20 to 100 dBA, default 55. Enter the limit of your local rules |

## Coverage result

| Field | Meaning |
|---|---|
| `d_near_m`, `d_far_m` | Distance to the nearest and the furthest listener |
| `dropoff_db` | How much quieter the far one is |
| `near_max_avg_spl_db` | The highest average level at the near distance |
| `max_peak_spl_db`, `max_avg_spl_db` | The highest peak and average level at the far distance |
| `headroom_db` | What is left above the target. Negative if the target is missed |
| `required_watts_per_speaker` | The power that reaches the target |
| `source_avg_spl_1m_db` | The average level of all speakers together at 1 m, at full power |
| `d_quiet_m` | Where that has dropped to `neighbor_limit_dba` |
| `above_ambient_db` | Target minus ambient noise |
| `width_per_speaker_m` | Width divided by the number of speakers |

All levels are for one speaker at `speaker_max_watts`, except for `source_avg_spl_1m_db` and `d_quiet_m`. If a speaker has to cover more
than twice the depth in width, the result advises more speakers. That is not judged.

## Line input

| Field | Values |
|---|---|
| `tap_watts_list` | The tap of every speaker on the line, a list of 1 to 100 numbers from 0.1 to 1000 W, required |
| `amp_rated_watts` | Rating of the amplifier channel at this line voltage, 1 to 20000 W, required |
| `cable_length_m` | One way, 0.1 to 2000 m, required |
| `line_voltage` | `70.7` or `100`, default 70.7. Write `70.7` for a "70 V" line; `70` is refused |
| `wire_awg` | A whole number from 10 to 22, default 14. A smaller number is a thicker wire |
| `hpf_hz` | Frequency of the high-pass, 1 to 1000 Hz. Not stated counts as missing |

Read each tap for the voltage of your line. A tap that is marked for 70 V takes twice the power on 100 V.

## Line result

| Field | Meaning |
|---|---|
| `speaker_count` | The number of taps |
| `total_tap_watts` | The load |
| `amp_utilization_pct` | The load as a share of the amplifier rating |
| `recommended_amp_watts` | The smallest amplifier that keeps 20 % in reserve |
| `line_impedance_ohm`, `loop_resistance_ohm` | `Z_line` and `R_loop` |
| `loss_db`, `loss_pct` | The power lost in the cable |
| `level_drop_db` | How much quieter the speakers get. Not judged |

## Weather input

| Field | Values |
|---|---|
| `ip_rating` | `IP` and two digits, such as `IP65`, required. Small letters are fine. The first digit is 0 to 6. Write 0 for an X, so IPX5 is `IP05` |
| `exposure_tier` | One from the [table above](#weatherproofing), required |
| `min_ambient_c` | -60 to 60 C, default -5. Not above `max_ambient_c` |
| `max_ambient_c` | -60 to 80 C, default 40 |
| `uv_direct_sun` | `true` if the sun reaches the speaker or the cable, default `true` |
| `has_drip_loop` | `true` if the cable has a drip loop, default `true` |
| `direct_burial_wire` | `true` if the wire is rated for direct burial, default `false` |

The drip loop counts as present if you do not state it. Look at the real cable before you rely on that.

## Weather result

| Field | Meaning |
|---|---|
| `required_ip` | The smallest rating of the tier |
| `dust_digit`, `water_digit` | The two digits of the stated rating |

## Status rules

| Function | Check | Fails | Warns |
|---|---|---|---|
| Coverage | `front_to_back` | | A drop of more than 8 dB |
| Coverage | `target_level` | Headroom below 0 dB, so the target is missed | |
| Coverage | `ambient_noise` | | The target is less than 10 dB above the ambient noise |
| Line | `amp_load` | Above 100 % | Above 80 % and up to 100 % |
| Line | `cable_loss` | Above 2.5 dB | Above 1 dB and up to 2.5 dB |
| Line | `high_pass` | Not stated, or below 40 Hz | From 40 to below 50 Hz |
| Weather | `dust_rating` | First digit below that of the tier | |
| Weather | `water_rating` | Second digit below that of the tier | |
| Weather | `corrosion` | | Always with `coastal_salt` |
| Weather | `drip_loop` | Missing in `full_rain_sun` or `coastal_salt` | Missing in the other two |
| Weather | `uv_exposure` | | `uv_direct_sun` is `true` or not stated |
| Weather | `temperature` | | Below -20 C or above 50 C |
| Weather | `underground_wire` | | Never, it only advises |

**Exactly at a limit:** a drop of 8 dB, a headroom of 0 dB and a target 10 dB above the noise pass. A load of 80 % passes and one of 100 %
warns. A loss of 1 dB passes and one of 2.5 dB warns. A high-pass at 50 Hz passes and one at 40 Hz warns. -20 C and 50 C pass.

A high-pass above 70 Hz passes as well. It is safe for the transformers, but the sound gets thinner.

Calculated values are judged as reported, rounded to 6 decimals. Most values in the messages have 2 decimals and are never rounded to the
better side.

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `outdoor_coverage`, `distributed_line`, `weatherproofing` or `outdoor_zone_audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | `ok` is `false` only if the status is `fail`. The others are `pass` and `warn` |
| `verdict` | The same as `status` |
| `checks` | Each with `name`, `status` and `message`. In an audit a check can also be `skipped` |
| `issues` | Everything that warns or fails, each with `check`, `severity`, `message` and `recommendation` |
| `warnings`, `violations` | The messages that warn or fail |
| `recommendations` | What to do. A `pass` can have some too |
| `safety_note` | What the result is not, and the rules for wiring and mounting |
| `inputs` | The values used, with the defaults. In an audit they are in each section |

## Examples

Run the Python examples from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output. All
values are made up.

### A patio and a driveway

```python
from garage_audio.outdoor_zone_advisor import plan_outdoor_coverage

areas = {
    'patio': {'area_depth_m': 5, 'area_width_m': 8, 'speaker_count': 2, 'mount_height_m': 3.5},
    'driveway': {'area_depth_m': 12, 'area_width_m': 6, 'speaker_count': 2, 'speaker_max_watts': 30},
}
for name, spec in areas.items():
    report = plan_outdoor_coverage(spec)
    print(name, report['status'], [check['status'] for check in report['checks']])
    for field in ('d_near_m', 'd_far_m', 'dropoff_db', 'max_avg_spl_db', 'headroom_db', 'required_watts_per_speaker',
                  'd_quiet_m'):
        print('  ', field, round(report[field], 2))
    for text in report['violations'] + report['warnings']:
        print('*', text)
    print('First:', report['recommendations'][0])
```

```text
patio pass ['pass', 'pass', 'pass']
   d_near_m 2.24
   d_far_m 5.39
   dropoff_db 7.63
   max_avg_spl_db 80.41
   headroom_db 2.41
   required_watts_per_speaker 45.96
   d_quiet_m 141.93
First: At full power the sound drops to 55 dBA only about 141.93 m away, by estimate. If a neighbour is closer, limit the level, aim the speakers away from the property line, and measure there.
driveway fail ['warn', 'fail', 'pass']
   d_near_m 2.64
   d_far_m 12.05
   dropoff_db 13.19
   max_avg_spl_db 69.15
   headroom_db -8.85
   required_watts_per_speaker 230.14
   d_quiet_m 86.91
* One speaker reaches an average of 69.15 dB at the far edge, less than the target of 78 dB: it is 8.85 dB short.
* The level drops by 13.19 dB from the front to the back of the area; at most 8 dB is recommended. It is too loud near the speakers or too quiet at the back.
First: Split the depth into two zones or rows of speakers, each playing at a lower level. Mounting the speakers higher evens the level out too: 6.01 m or more would do, if the structure allows that and the far edge still gets enough level.
```

The three states are those of `front_to_back`, `target_level` and `ambient_noise`. The patio passes, but its first recommendation is
about the neighbors: at full power the sound carries much further than the patio is deep. The driveway is too deep for one row of
speakers.

### A short line and a long, thin one

```python
from garage_audio.outdoor_zone_advisor import plan_70v_distributed_line

line = {'tap_watts_list': [30, 30, 30, 30], 'amp_rated_watts': 240}
runs = (
    ('short', {'cable_length_m': 40, 'wire_awg': 14, 'hpf_hz': 60}),
    ('no high-pass', {'cable_length_m': 40, 'wire_awg': 14}),
    ('long and thin', {'cable_length_m': 150, 'wire_awg': 18, 'hpf_hz': 45}),
    ('thicker', {'cable_length_m': 150, 'wire_awg': 12, 'hpf_hz': 60}),
    ('100 V', {'cable_length_m': 150, 'wire_awg': 12, 'hpf_hz': 60, 'line_voltage': 100}),
    ('small amplifier', {'cable_length_m': 40, 'hpf_hz': 60, 'amp_rated_watts': 130}),
)
for name, run in runs:
    report = plan_70v_distributed_line({**line, **run})
    print(name, report['status'], [check['status'] for check in report['checks']])
    print('  ', *(round(report[field], 2) for field in ('amp_utilization_pct', 'line_impedance_ohm', 'loop_resistance_ohm',
                                                       'loss_db', 'loss_pct', 'level_drop_db')))
    for text in report['violations'] + report['warnings']:
        print('*', text)
```

```text
short pass ['pass', 'pass', 'pass']
   50.0 41.65 0.66 0.07 1.57 0.14
no high-pass fail ['pass', 'pass', 'fail']
   50.0 41.65 0.66 0.07 1.57 0.14
* No high-pass is stated. Bass saturates the step-down transformers of the speakers, which can trip the amplifier.
long and thin warn ['pass', 'pass', 'warn']
   50.0 41.65 6.29 0.61 13.11 1.22
* The high-pass at 45.00 Hz is low; at least 50 Hz is recommended. Bass saturates the step-down transformers of the speakers, which can trip the amplifier.
thicker pass ['pass', 'pass', 'pass']
   50.0 41.65 1.56 0.16 3.62 0.32
100 V pass ['pass', 'pass', 'pass']
   50.0 83.33 1.56 0.08 1.84 0.16
small amplifier warn ['warn', 'pass', 'pass']
   92.31 41.65 0.66 0.07 1.57 0.14
* The taps add up to 120 W, 92.31 % of the 130 W amplifier; at most 80 % is recommended, to keep 20 % in reserve.
```

The three states are those of `amp_load`, `cable_loss` and `high_pass`. The line below them has the utilization in %, `Z_line`, `R_loop`,
`loss_db`, `loss_pct` and `level_drop_db`. The 100 V line has twice the impedance for the same wattages, so the same cable loses about
half as much.

### One speaker in four places

```python
from garage_audio.outdoor_zone_advisor import evaluate_weatherproofing

places = (
    {'ip_rating': 'IP55', 'exposure_tier': 'covered_eave', 'uv_direct_sun': False},
    {'ip_rating': 'IP55', 'exposure_tier': 'open_patio'},
    {'ip_rating': 'IP55', 'exposure_tier': 'full_rain_sun', 'has_drip_loop': False, 'min_ambient_c': -25},
    {'ip_rating': 'IP66', 'exposure_tier': 'coastal_salt', 'uv_direct_sun': False},
)
for spec in places:
    report = evaluate_weatherproofing(spec)
    print(spec['exposure_tier'], spec['ip_rating'], 'needs', report['required_ip'], report['status'])
    for text in report['violations'] + report['warnings']:
        print('*', text)
```

```text
covered_eave IP55 needs IP44 pass
open_patio IP55 needs IP55 warn
* Direct sun makes jackets and enclosures without a UV rating brittle.
full_rain_sun IP55 needs IP65 fail
* The dust digit 5 of the IP rating is below the 6 that full_rain_sun needs.
* The cable has no drip loop, so water runs along it into the speaker or the wall.
* Direct sun makes jackets and enclosures without a UV rating brittle.
* It gets as cold as -25.00 C, below -20 C, where surrounds, seals and cable jackets turn stiff and crack.
coastal_salt IP66 needs IP66 warn
* Salt air corrodes brackets, screws and terminals, whatever the IP rating is.
```

The patio warns only because `uv_direct_sun` is not stated. The last speaker has the right rating and still warns, because of the salt.

## Audit

`audit_outdoor_zone_plan(spec)` judges a whole plan. At least one of the three sections is required:

| Field | Values |
|---|---|
| `coverage` | The [coverage input](#coverage-input) |
| `distributed_line` | The [line input](#line-input) |
| `weatherproofing` | The [weather input](#weather-input) |

| Check | Fails if |
|---|---|
| `structure` | The plan is not an object, has no section or has an unknown field |
| `coverage` | The target is missed at the far edge, or the section is refused |
| `distributed_line` | The amplifier is overloaded, the loss is above 2.5 dB, the high-pass is missing or below 40 Hz, or the section is refused |
| `weatherproofing` | The IP rating is too low, an exposed place has no drip loop, or the section is refused |

What warns in a section warns in the audit too. A section that is not given is `skipped`.

`sections` holds the whole reports under the three names, or `null` for a section that is not given or refused. The messages name their
section and check, for example `distributed_line.high_pass`. The advice for failures comes first in `recommendations`.

**The audit never raises, and it fails closed.** Whatever it cannot read is a `fail` with a message, never a silent `pass`. The sections
that can be read are still judged.

```python
from garage_audio.outdoor_zone_advisor import audit_outdoor_zone_plan

plan = {
    'coverage': {'area_depth_m': 5, 'area_width_m': 12, 'speaker_count': 4, 'mount_height_m': 3.5,
                 'speaker_sensitivity_db_1w_1m': 90, 'speaker_max_watts': 30, 'target_spl_db': 75},
    'distributed_line': {'tap_watts_list': [30, 30, 30, 30], 'amp_rated_watts': 160, 'cable_length_m': 60, 'wire_awg': 18},
    'weatherproofing': {'ip_rating': 'IP54', 'exposure_tier': 'open_patio', 'uv_direct_sun': False},
}


def show(audit):
    print(audit['ok'], audit['status'], [check['status'] for check in audit['checks']])
    for text in audit['violations'] + audit['warnings']:
        print('*', text)


audit = audit_outdoor_zone_plan(plan)
show(audit)
for text in audit['recommendations'][:2]:
    print('Do:', text)

plan['distributed_line'].update(wire_awg=14, hpf_hz=60)
plan['weatherproofing']['ip_rating'] = 'IP65'
audit = audit_outdoor_zone_plan(plan)
show(audit)
print(round(audit['sections']['coverage']['headroom_db'], 2), round(audit['sections']['coverage']['d_quiet_m'], 1),
      round(audit['sections']['distributed_line']['loss_db'], 2))

plan['distributed_line']['wire_awg'] = 8
show(audit_outdoor_zone_plan(plan))
```

```text
False fail ['pass', 'pass', 'fail', 'fail']
* distributed_line.high_pass: No high-pass is stated. Bass saturates the step-down transformers of the speakers, which can trip the amplifier.
* weatherproofing.water_rating: The water digit 4 of the IP rating is below the 5 that open_patio needs.
Do: Set a high-pass of 50 to 70 Hz in the amplifier or the DSP before this line, so that bass does not saturate the transformers.
Do: Use a speaker rated IP55 or better, or move it to a more sheltered place.
True pass ['pass', 'pass', 'pass', 'pass']
3.15 154.7 0.1
False fail ['pass', 'pass', 'fail', 'pass']
* distributed_line: the section is refused: spec.wire_awg: must be a whole number from 10 to 22
```

The four states are those of `structure`, `coverage`, `distributed_line` and `weatherproofing`, in this order. The advisor knows no wire
thicker than AWG 10, so the last plan is refused and not guessed.

## Errors

A plan that is understood but bad is a result with `ok` false. Input that cannot be understood raises `OutdoorZoneAdvisorError`, a
`ValueError` with a `message` and a `code`. The audit reports the message as a failed check instead.

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, a value outside the tables above, or a `min_ambient_c` above `max_ambient_c` |
| `unknown_field` | A field that is not in the tables above |
| `missing_field` | A required field is missing |
| `too_large` | More than 1000 values, 12 levels, 10000 characters in a text, 64 bits in an integer, or 1 MiB |

`true` and `"4"` are not numbers, and 0 and 1 are not `false` and `true`. `speaker_count` and `wire_awg` have to be whole numbers, so `2.0`
is refused. `None` counts as not given.

```python
from garage_audio.outdoor_zone_advisor import OutdoorZoneAdvisorError, error_payload, plan_70v_distributed_line

line = {'tap_watts_list': [30, 30], 'amp_rated_watts': 120, 'cable_length_m': 40, 'hpf_hz': 60}
for change in ({'line_voltage': 70}, {'cable_length_m': None}, {'highpass': 60}):
    try:
        plan_70v_distributed_line({**line, **change})
    except OutdoorZoneAdvisorError as error:
        print(error_payload(error))
```

```text
{'code': 'invalid_argument', 'message': 'spec.line_voltage: must be 70.7 or 100 V'}
{'code': 'missing_field', 'message': 'spec.cable_length_m: is required'}
{'code': 'unknown_field', 'message': 'spec.highpass: unknown field; allowed: line_voltage, tap_watts_list, amp_rated_watts, cable_length_m, wire_awg, hpf_hz'}
```

## Limitations

- **The values are taken as stated.** The tap, the length of the run, the drip loop and the filter are not checked anywhere else. Look at
  the real wiring, and measure the level with a meter.
- **The coverage pattern of a speaker is not known.** The levels are those on its axis. Listeners off to the side get less, mostly in the
  treble, and the corners of the area are further away than `d_far`.
- Walls, the ground, fences, air and wind are left out. A house wall behind the speaker or beside the neighbor can add several dB.
- **`d_quiet_m` is an estimate, not a permit.** It compares a level in dB with a limit in dBA, which overstates bass, and it takes all
  speakers as one source at one point. That does not hold close to a wide row of speakers.
- Power compression, distortion, the largest peak voltage and the low-frequency limit of a speaker are not judged.
- The cable formula is for copper at 20 C. Hot cable and copper-clad aluminum (CCA) lose more. The reactance of the transformers
  and the loss inside them, often about 1 dB, are left out.
- The slope of the high-pass is not known. A gentle one lets more bass through than a steep one at the same frequency.
- An IP rating is tested on a new product with its covers closed. Age, a bad seal or an open cable entry make it worthless. Mount angle,
  ice, insects and lightning are not judged.
- **The audit does not check that the sections fit together.** It does not compare `speaker_count` with the number of taps, nor
  `speaker_max_watts` with the tap.
- The local electrical code, the noise ordinance and the strength of a mount are not judged.
- The delay between this zone and the garage is left out. See [Sound through a doorway](zone-sync.md#sound-through-a-doorway).
