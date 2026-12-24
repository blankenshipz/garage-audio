# Analog input advisor

A turntable, a tape deck, an FM shop tuner or the aux output of a phone has to go through a USB audio interface before CamillaDSP
can apply room correction, crossover and limiting. Three things often go wrong on the way: the phono stage does not fit the
cartridge, the level clips the analog-to-digital converter (ADC) or drowns in its noise, or the cable hums. The analog input advisor
estimates all three from values that you give it, and it audits a whole plan. The code is in
`garage_audio/analog_input_advisor.py` (standard library only) and is used [from Python](#examples). There is no command.

It is read-only: it opens no file or device, does not use the network, records and plays nothing, writes nothing and applies nothing.
Every result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

**It is no measurement.** A `pass` says that the stated values fit together, not that the input is free of clipping or hum. Read the
[limitations](#limitations) first. For the way from the DAC to the amplifiers, see [Gain staging](gain-staging.md). For cables, see
[Cabling advisor](cabling-advisor.md). To write an advisor of your own, see
[Contribute an advisor](guides/contributing-advisors.md).

## Safety

- **Turn the amplifiers off before you plug or unplug a cable or a phono ground wire.** An open phono input can hum or thump at full
  level. Start again at a low volume.
- **Never lift the safety ground of a power cord to cure hum.** It protects you from a fault in the equipment. A "ground lift" in the
  advice is the switch of a signal transformer or a DI box, and never a mains adapter. See
  [Power and grounding](power-grounding-advisor.md#safety-rules).
- Clipping in the ADC cannot be undone later. A limiter in CamillaDSP protects the speakers, but it does not repair the input.

## Functions

| Function | What it does |
|---|---|
| `plan_phono_stage(spec)` | Gain, loading, overload margin and rumble filter of a turntable |
| `evaluate_adc_headroom(spec)` | Checks the level of a source against the clip point and the noise floor of an ADC |
| `evaluate_ground_loop_and_hum(spec)` | Scores the hum risk of a cable run and lists what helps |
| `audit_analog_input_plan(spec)` | Runs these three on one whole plan. Never raises |
| `error_payload(error)` | Turns a refusal into `{"code", "message"}` |

A turntable needs the first three. A tape deck, a tuner or an aux source has line level already, so it needs only the ADC and the hum
check.

## Formulas

### Levels

```text
dBV = 20 log10(Vrms)
dBu = 20 log10(Vrms / 0.7745966692414834)
```

| Source level | Vrms | Typical for |
|---|---|---|
| `consumer_minus10dbv` | 0.3162 | -10 dBV: tape decks, tuners, most phono preamps |
| `pro_plus4dbu` | 1.228 | +4 dBu: mixers and studio equipment |
| `aux_1vrms` | 1.0 | Headphone and aux outputs |
| `aux_2vrms` | 2.0 | Loud line outputs, such as those of CD players |

The first two are also the possible targets of a phono stage.

### Phono stage

```text
ideal gain      = 20 log10(target_vrms / (output_mv / 1000))
nominal output  = output_mv / 1000 * 10^(gain / 20)              in Vrms
gain deviation  = gain - ideal gain
overload margin = 20 log10(overload_mv / output_mv)
capacitive load = tonearm cable + preamp input                   in pF, for MM
```

The output of a cartridge is the one at 1 kHz and 5 cm/s. The overload limit has to be the one of the input **and the gain setting**
in use: a moving-coil input overloads much earlier than a moving-magnet one.

| `cartridge_type` | Meaning | Resistive load | Capacitive load |
|---|---|---|---|
| `mm` | Moving magnet | 47000 ohm | Judged |
| `mc_high` | High-output moving coil | 47000 ohm | Not judged |
| `mc_low` | Low-output moving coil | The larger of 100 ohm and 10 times the coil impedance, rounded up to a multiple of 10 ohm | Not judged |

If the coil impedance of an `mc_low` is not known, the load is 100 ohm with a warning. A recommended capacitance of one number counts as
that number +-25 %.

A subsonic high-pass filter at 18 to 20 Hz is recommended for every turntable. It can be in the phono preamp or in the DSP before the
subwoofer. **With a ported subwoofer it is critical:** below its tuning the port no longer controls the cone, and a warped record can
drive the woofer past its excursion limit.

### ADC headroom

```text
effective input = source in dBu + preamp gain - pad
nominal dBFS    = effective input - adc_max_input_dbu
peak dBFS       = nominal dBFS + crest
headroom        = -peak dBFS
SNR             = the larger of 0 and (ADC dynamic range + nominal dBFS)

change to the target = target nominal dBFS - nominal dBFS
safe nominal         = the smaller of the target and (-3 - crest)
recommended change   = safe nominal - nominal dBFS               rounded down to 0.1 dB
```

The SNR is an estimate above the noise floor of the ADC alone. The noise of the source, the preamp and the record comes on top, so the
real one is lower.

**The recommended change keeps the peaks at or below -3 dBFS, even if that misses the target.** The default target is a nominal level
of -18 dBFS and the default crest is 18 dB. Together they give peaks of -18 + 18 = 0 dBFS, which is the clip point. So with the defaults
the advice stops at a nominal level of -21 dBFS, 3 dB below the target, and `target_limited_by_peaks` is `true`.
`change_to_target_db` is still the plain distance to the target; do not use it as a setting. With a crest of 15 dB or less the default
target is reached.

To get quieter, the preamp gain goes down to 0 dB before a pad is added. To get louder, the pad is taken out before gain is added.

### Hum risk

The score is the sum of these points:

| Factor | Points | When |
|---|---|---|
| `unbalanced` | 2 | The cable is `unbalanced_rca` |
| `long_cable` | 1 | More than 3 m and up to 7 m |
| `very_long_cable` | 2 | More than 7 m, in place of the point above |
| `separate_outlets` | 2 | The equipment is on separate outlets |
| `missing_phono_ground` | 2 | A phono run without a ground wire, or if that is not stated |
| `shop_emi` | 2 | Dimmers, fluorescent ballasts, compressors or motors nearby |

| Score | `verdict` | `status` |
|---|---|---|
| 0 to 2 | `low` | `pass` |
| 3 to 5 | `moderate` | `warn` |
| 6 or more | `high` | `fail` |

The points are a planning score and not a level in dB.

## Phono input

| Field | Values |
|---|---|
| `cartridge_type` | `mm`, `mc_low` or `mc_high`, required |
| `output_mv_at_5cms` | Output of the cartridge, 0.01 to 50 mV, required |
| `target_line_standard` | `consumer_minus10dbv` or `pro_plus4dbu`, default `consumer_minus10dbv` |
| `coil_impedance_ohm` | 0.1 to 5000 ohm. Used for `mc_low` |
| `recommended_load_pf` | 1 to 2000 pF, one number or `[min, max]`. Used for `mm` |
| `tonearm_cable_pf` | 0 to 2000 pF, default 100 |
| `preamp_input_pf` | 0 to 2000 pF, default 100 |
| `preamp_gain_db` | Gain of the phono preamp, 0 to 100 dB |
| `preamp_overload_mv_1khz` | Overload limit of the phono input at 1 kHz, 0.01 to 10000 mV |
| `has_ported_sub` | `true` if a ported subwoofer plays, default `false` |
| `has_subsonic_filter` | `true` if a subsonic filter is in place. Not stated counts as missing |

Without a gain, an overload limit or a recommended capacitance the check that needs it is `skipped`.

## Phono result

| Field | Meaning |
|---|---|
| `target_vrms`, `target_dbu`, `target_dbv` | The target level |
| `ideal_gain_db` | The gain that reaches it |
| `nominal_output_vrms`, `nominal_output_dbu`, `nominal_output_dbv` | The output with the stated gain, or `null` |
| `gain_deviation_db` | Stated gain minus ideal gain, or `null` |
| `overload_margin_db` | The margin, or `null` |
| `total_capacitance_pf` | The capacitive load for `mm`, otherwise `null` |
| `recommended_min_pf`, `recommended_max_pf` | The range it is compared with, or `null` |
| `recommended_load_ohm` | The resistive load |
| `subsonic_filter_hz` | `[18, 20]` |
| `subsonic_filter_priority` | `critical` with a ported subwoofer, otherwise `recommended` |

## ADC input

Give exactly one of `source_nominal_vrms` and `source_standard`.

| Field | Values |
|---|---|
| `source_nominal_vrms` | Nominal level of the source, 0.0001 to 100 Vrms |
| `source_standard` | One from the [level table](#levels) |
| `source_peak_crest_db` | How far the peaks are above the nominal level, 0 to 40 dB, default 18 |
| `adc_max_input_dbu` | The level of a sine at 0 dBFS, -20 to 40 dBu, default 18. It is in the data sheet of the interface |
| `adc_dynamic_range_db` | 40 to 150 dB, default 110 |
| `input_pad_db` | An attenuation, stated as a positive number, 0 to 120 dB, default 0 |
| `preamp_gain_db` | Gain of the interface input, -60 to 120 dB, default 0 |
| `target_nominal_dbfs` | -40 to -6 dBFS, default -18 |

For a turntable, use `nominal_output_vrms` of the phono result as `source_nominal_vrms`. The `preamp_gain_db` here is the gain of the
interface, not the one of the phono preamp.

## ADC result

| Field | Meaning |
|---|---|
| `source_vrms`, `source_dbu` | The level of the source |
| `effective_input_dbu` | The level after gain and pad |
| `nominal_dbfs`, `peak_dbfs`, `headroom_db` | As in the formulas. Headroom is negative if the peaks are above 0 dBFS |
| `estimated_snr_db` | The estimate above the noise floor of the ADC |
| `change_to_target_db` | The plain distance to the target |
| `recommended_change_db` | What to do. Negative is quieter |
| `target_limited_by_peaks` | `true` if the peaks do not allow the target |
| `adjustments` | The steps, each with `control` (`gain` or `pad`) and `change_db` |
| `recommended_preamp_gain_db`, `recommended_input_pad_db` | The settings after these steps |

## Hum input

| Field | Values |
|---|---|
| `connection_type` | `unbalanced_rca`, `balanced_trs` or `balanced_xlr`, required |
| `cable_length_m` | 0.01 to 200 m, required |
| `separate_ac_outlets` | `true` if the devices are on separate outlets, required |
| `is_phono_run` | `true` for the cable between turntable and phono preamp, default `false` |
| `has_phono_ground_wire` | `true` if the ground wire is connected. Only used for a phono run, where not stated counts as missing |
| `near_shop_emi` | `true` if dimmers, ballasts, compressors or motors are nearby, default `false` |
| `mains_hz` | 50 or 60, default 60 |

## Hum result

| Field | Meaning |
|---|---|
| `risk_score` | The sum of the points |
| `score_factors` | Each with `factor` and `points` |
| `hum_fundamental_hz`, `hum_harmonics_hz` | The mains frequency, and 2 and 3 times that |
| `mitigations` | What helps in this case |

Hum at the mains frequency often comes from a magnetic field or a missing phono ground. Buzz with many harmonics more often points to a
ground loop or a dimmer.

## Status rules

| Function | Check | Fails | Warns |
|---|---|---|---|
| Phono | `gain` | | More than 6 dB above or below the ideal gain |
| Phono | `overload_margin` | Below 12 dB | From 12 to below 18 dB |
| Phono | `capacitive_load` | | Outside of the recommended range |
| Phono | `resistive_load` | | An `mc_low` with an unknown coil impedance |
| Phono | `subsonic_filter` | Only in the [audit](#audit) | A ported subwoofer without a stated filter |
| ADC | `clip_risk` | Peak above -1 dBFS | Peak above -3 and up to -1 dBFS |
| ADC | `nominal_level` | | Below -30 dBFS |
| Hum | `hum_risk` | A score of 6 or more | A score of 3 to 5 |

**Exactly at a limit:** an overload margin of 18 dB passes and one of 12 dB warns. A peak of -3 dBFS passes and one of -1 dBFS warns. A
nominal level of -30 dBFS and a gain that is 6 dB off pass. A cable of 3 m gets no point, and one of 7 m gets one.

Calculated values are judged as reported, rounded to 6 decimals. The levels and margins in the messages about these limits have 2
decimals and are never rounded to the better side.

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `phono_stage`, `adc_headroom`, `ground_loop_and_hum` or `analog_input_audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | `ok` is `false` only if the status is `fail`. The others are `pass` and `warn` |
| `verdict` | The same as `status`, but `low`, `moderate` or `high` for hum |
| `checks` | Each with `name`, `status` and `message`. A check can also be `skipped` |
| `issues` | Everything that warns or fails, each with `check`, `severity`, `message` and `recommendation` |
| `warnings`, `violations` | The messages that warn or fail |
| `recommendations` | What to do |
| `safety_note` | What the result does not cover, and the rules for plugging |
| `inputs` | The values used, with the defaults. In an audit they are in each section |

## Examples

Run them from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output. All values are made
up.

### A moving magnet and a ported subwoofer

```python
from garage_audio.analog_input_advisor import plan_phono_stage

report = plan_phono_stage({'cartridge_type': 'mm', 'output_mv_at_5cms': 4, 'recommended_load_pf': [100, 200],
                           'tonearm_cable_pf': 150, 'preamp_input_pf': 100, 'preamp_gain_db': 40,
                           'preamp_overload_mv_1khz': 40, 'has_ported_sub': True})
print(report['status'], report['ideal_gain_db'], report['nominal_output_vrms'], report['overload_margin_db'],
      report['total_capacitance_pf'], report['subsonic_filter_priority'])
for check in report['checks']:
    print(check['name'], check['status'])
for text in report['violations'] + report['warnings']:
    print('*', text)
```

```text
warn 37.958037 0.4 20.0 250.0 critical
gain pass
overload_margin pass
capacitive_load warn
resistive_load pass
subsonic_filter warn
* The load of 250 pF is above the recommended 100 to 200 pF, which moves the treble resonance down and makes the upper treble uneven.
* A ported subwoofer does not control its cone below the tuning, and no subsonic filter is stated: a warped record can drive the woofer past its excursion limit.
```

The gain and the overload margin are fine. The cable has too much capacitance for this cartridge, and the filter is missing.

### The load of a low-output moving coil

```python
from garage_audio.analog_input_advisor import plan_phono_stage

cartridge = {'cartridge_type': 'mc_low', 'output_mv_at_5cms': 0.4, 'preamp_gain_db': 58, 'has_subsonic_filter': True}
for coil, overload in ((6, 5), (42, 2.5), (None, 1.5)):
    report = plan_phono_stage({**cartridge, 'coil_impedance_ohm': coil, 'preamp_overload_mv_1khz': overload})
    print(coil, report['status'], report['ideal_gain_db'], report['recommended_load_ohm'], report['overload_margin_db'])
    for text in report['violations'] + report['warnings']:
        print('*', text)
```

```text
6 pass 57.958037 100 21.9382
42 warn 57.958037 420 15.9176
* The phono input overloads 15.91 dB above the nominal output of the cartridge; at least 18 dB is recommended.
None fail 57.958037 100 11.480625
* The phono input overloads 11.48 dB above the nominal output of the cartridge, less than the minimum of 12 dB.
* The coil impedance of the low-output MC is not known, so 100 ohm is only a usual starting point.
```

### Line sources into the interface

```python
from garage_audio.analog_input_advisor import evaluate_adc_headroom

for source in ('consumer_minus10dbv', 'aux_1vrms', 'pro_plus4dbu', 'aux_2vrms'):
    report = evaluate_adc_headroom({'source_standard': source})
    print(source, report['status'], report['nominal_dbfs'], report['peak_dbfs'], report['estimated_snr_db'],
          report['recommended_change_db'], report['recommended_preamp_gain_db'], report['recommended_input_pad_db'])
print(report['recommendations'][0])
```

```text
consumer_minus10dbv pass -25.782275 -7.782275 84.217725 4.7 4.7 0.0
aux_1vrms fail -15.781513 2.218487 94.218487 -5.3 0.0 5.3
pro_plus4dbu fail -13.997545 4.002455 96.002455 -7.1 0.0 7.1
aux_2vrms fail -9.760913 8.239087 100.239087 -11.3 0.0 11.3
Raise the pad by 11.3 dB, to 0.0 dB of gain and 11.3 dB of pad. That gives a nominal level of about -21.1 dBFS and peaks of about -3.1 dBFS.
```

A tape deck or a tuner at consumer level fits as it is and may be raised a little. The other three clip an ADC with a maximum of 18 dBu
and need the pad in the last column. If the interface has only a fixed pad, take the next larger one.

### Why the advice stops below the target

```python
from garage_audio.analog_input_advisor import evaluate_adc_headroom

for crest in (18, 15):
    source = {'source_standard': 'pro_plus4dbu', 'source_peak_crest_db': crest}
    before = evaluate_adc_headroom(source)
    after = evaluate_adc_headroom({**source, 'input_pad_db': before['recommended_input_pad_db']})
    print(crest, before['change_to_target_db'], before['recommended_change_db'], before['target_limited_by_peaks'],
          after['status'], after['nominal_dbfs'], after['peak_dbfs'])
```

```text
18 -4.002455 -7.1 True pass -21.097545 -3.097545
15 -4.002455 -4.1 False pass -18.097545 -3.097545
```

With a crest of 18 dB, the change to the target alone would leave the peaks at 0 dBFS. The recommended one leaves them just below
-3 dBFS.

### Hum and a ground loop

```python
from garage_audio.analog_input_advisor import evaluate_ground_loop_and_hum

runs = (('unbalanced_rca', 9, True, True), ('unbalanced_rca', 5, False, False), ('balanced_xlr', 9, False, False))
for connection, length, separate, emi in runs:
    report = evaluate_ground_loop_and_hum({'connection_type': connection, 'cable_length_m': length,
                                           'separate_ac_outlets': separate, 'near_shop_emi': emi})
    print(connection, length, report['verdict'], report['status'], report['risk_score'],
          [item['factor'] for item in report['score_factors']])
    if not report['ok']:
        for text in report['mitigations']:
            print('*', text)
```

```text
unbalanced_rca 9 high fail 8 ['unbalanced', 'very_long_cable', 'separate_outlets', 'shop_emi']
* Feed the source, the preamp and the audio interface from one circuit and one outlet strip, so that all grounds meet at one point (star grounding). Check that the strip can carry the load.
* Use an isolation transformer with a ground lift or a balanced DI box for the long unbalanced run, at line level and not between the cartridge and the preamp.
* Keep the cable and the preamp away from dimmers, fluorescent ballasts, compressors and motors, and feed those from another circuit.
* Keep signal cables away from power cords, and cross them at 90 degrees where they have to meet.
unbalanced_rca 5 moderate warn 3 ['unbalanced', 'long_cable']
balanced_xlr 9 low pass 2 ['very_long_cable']
```

## Audit

`audit_analog_input_plan(spec)` judges a whole plan. At least one of the three sections is required:

| Field | Values |
|---|---|
| `phono` | The [phono input](#phono-input) |
| `adc` | The [ADC input](#adc-input) |
| `hum` | The [hum input](#hum-input) |
| `has_subsonic_filter` | `true` if a subsonic filter is in place. It can be stated here or in `phono` |
| `source_is_vinyl` | `true` if the source is a turntable. Default `true` with a `phono` section, otherwise `false` |

| Check | Fails if |
|---|---|
| `structure` | The plan is not an object, has no section, an unknown field, or a flag that is not `true` or `false` |
| `phono` | The overload margin is below 12 dB, or the section is refused |
| `adc` | The peak is above -1 dBFS, or the section is refused |
| `hum` | The section is refused. **A high hum risk only warns here**: it spoils the sound but does not damage a speaker |
| `subsonic_filter` | A turntable feeds a ported subwoofer and no filter is stated |

What warns in a section warns in the audit too. A section that is not given is `skipped`. A turntable without a `phono` section and
without a stated filter warns, because it is not known if a subwoofer is ported.

`sections` holds the whole reports under `phono`, `adc` and `hum`, or `null` for a section that is not given or refused. The messages
name their section and check, for example `adc.clip_risk`. The advice for failures comes first in `recommendations`.

**The audit never raises, and it fails closed.** Whatever it cannot read is a `fail` with a message, never a silent `pass`. The sections
that can be read are still judged. If the filter is stated in both places and the two disagree, it counts as missing.

```python
from garage_audio.analog_input_advisor import audit_analog_input_plan

plan = {
    'phono': {'cartridge_type': 'mm', 'output_mv_at_5cms': 4, 'recommended_load_pf': [150, 250], 'preamp_gain_db': 38,
              'preamp_overload_mv_1khz': 50, 'has_ported_sub': True},
    'adc': {'source_nominal_vrms': 0.3177, 'preamp_gain_db': 20},
    'hum': {'connection_type': 'unbalanced_rca', 'cable_length_m': 1, 'separate_ac_outlets': True, 'is_phono_run': True,
            'has_phono_ground_wire': False},
}


def show(audit):
    print(audit['ok'], audit['status'], [check['status'] for check in audit['checks']])
    for text in audit['violations'] + audit['warnings']:
        print('*', text)


audit = audit_analog_input_plan(plan)
show(audit)
print('First:', audit['recommendations'][0])

plan['adc']['preamp_gain_db'] = audit['sections']['adc']['recommended_preamp_gain_db']
plan['hum'].update(separate_ac_outlets=False, has_phono_ground_wire=True)
plan['has_subsonic_filter'] = True
show(audit_analog_input_plan(plan))

plan['adc']['input_pad_db'] = float('nan')
show(audit_analog_input_plan(plan))
```

```text
False fail ['pass', 'pass', 'fail', 'warn', 'fail']
* adc.clip_risk: The peaks reach 12.26 dBFS, above the maximum of -1 dBFS: the ADC can clip.
* A turntable feeds a ported subwoofer without a stated subsonic filter: a warped record can drive the woofer past its excursion limit.
* hum.hum_risk: The hum risk is high, with a score of 6 from unbalanced, separate_outlets, missing_phono_ground.
First: Lower the preamp gain by 15.3 dB, to 4.7 dB of gain and 0.0 dB of pad. That gives a nominal level of about -21.0 dBFS and peaks of about -3.0 dBFS.
True pass ['pass', 'pass', 'pass', 'pass', 'pass']
False fail ['pass', 'pass', 'fail', 'pass', 'pass']
* adc: the section is refused: spec.input_pad_db: is a NaN or an infinity
```

The five states are those of `structure`, `phono`, `adc`, `hum` and `subsonic_filter`, in this order.

## Errors

A plan that is understood but bad is a result with `ok` false. Input that cannot be understood raises `AnalogInputAdvisorError`, a
`ValueError` with a `message` and a `code`. The audit reports the message as a failed check instead.

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, a value outside the tables above, or both source fields of the ADC |
| `unknown_field` | A field that is not in the tables above |
| `missing_field` | A required field is missing, or both source fields of the ADC are |
| `too_large` | More than 1000 values, 12 levels, 10000 characters in a text, 64 bits in an integer, or 1 MiB |

`true` and `"4"` are not numbers, and 0 and 1 are not `false` and `true`. `None` counts as not given.

```python
from garage_audio.analog_input_advisor import AnalogInputAdvisorError, error_payload, evaluate_adc_headroom

for spec in ({}, {'source_standard': 'aux_1vrms', 'input_pad_db': -10}, {'source_standard': 'aux_1vrms', 'pad': 10}):
    try:
        evaluate_adc_headroom(spec)
    except AnalogInputAdvisorError as error:
        print(error_payload(error))
```

```text
{'code': 'missing_field', 'message': 'spec: source_nominal_vrms or source_standard is required'}
{'code': 'invalid_argument', 'message': 'spec.input_pad_db: must be a number from 0 to 120 dB'}
{'code': 'unknown_field', 'message': 'spec.pad: unknown field; allowed: source_nominal_vrms, source_standard, source_peak_crest_db, adc_max_input_dbu, adc_dynamic_range_db, input_pad_db, preamp_gain_db, target_nominal_dbfs'}
```

## Limitations

- **The values are taken as stated.** Play the loudest passage you have and watch the input meter of the interface. A measurement is
  better than any calculation here.
- How hot a record is cut is not known. Peaks can be far above the 5 cm/s of the data sheet, and clicks go higher still. That is why
  the overload margin should be 18 dB.
- The output of a cartridge has a tolerance, and so has the capacitance of a cable. Weigh them in if a value is close to a limit.
- The accuracy of the RIAA equalization, the noise of the phono preamp, and the tracking and alignment of the cartridge are not judged.
- A pad in software, or one after the input stage, does not help an input stage that is overloaded already. The advisor does not know
  where the pad is.
- The audit does not check that the sections fit together: the level in `adc` is not compared with the output of `phono`.
- The filter is taken as stated. Its slope and the tuning of the subwoofer are not judged.
- The hum score does not know the wiring of the building, and it cannot find a ground loop. For a diagnosis, see
  [Diagnosing hum](power-grounding-advisor.md#diagnosing-hum).
- The delay of the interface and of the DSP is left out. It matters if you monitor live.
