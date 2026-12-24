# Passive crossover advisor

A tweeter on its own amplifier channel is one wrong DSP preset away from full-range music, and a pop or DC from the amplifier
reaches it directly. A capacitor in series keeps the worst of that away. The passive crossover advisor sizes this capacitor,
and works out a complete passive two-way crossover with L-pad and Zobel network. It also checks a finished result. The code is in
`garage_audio/passive_crossover_advisor.py` (standard library only) and is used [from Python](#examples). There is no command.

It is read-only: it reads no sensor, plays nothing, opens no file or device, writes nothing and applies nothing. Every result is
marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

For the active crossover in the DSP, see the [crossover advisor](crossover-advisor.md); for the power that a speaker needs,
[amplifier matching](amp-matching.md); for the wire to it, the [cabling advisor](cabling-advisor.md). To write an advisor
of your own, see [Contribute an advisor](guides/contributing-advisors.md).

## Safety rules

- **Disconnect the power before you work on a speaker.** Switch the amplifier off, unplug it, and disconnect the speaker wires.
  Never wire a crossover while the amplifier is on.
- **Discharge the capacitors first.** Put a resistor of about 100 ohm, 5 W across the terminals of each capacitor for a few
  seconds, and check with a meter that no voltage is left. Do not use a screwdriver. The supply capacitors inside an amplifier
  stay dangerous after unplugging: leave the amplifier closed.
- **800 Hz is the hard floor for a tweeter.** A crossover below it is refused, and no field turns that off. 800 Hz is not a
  recommendation: most dome tweeters need 2000 Hz or more. The data sheet decides.
- **No polarized electrolytic capacitor in the signal path.** Audio is AC. A polarized capacitor can fail on it, vent, or
  become a short circuit, and then nothing protects the tweeter. Use polypropylene film.
- **An L-pad only cuts.** Passive parts cannot make a tweeter louder, so a boost is refused.
- **Keep the margins.** Capacitors need at least twice the peak voltage, and resistors at least twice their power. Power
  resistors get hot: mount them with some distance to wood, damping material and wires.
- **Keep the DSP high-pass on.** A capacitor is a second line of defence, not a replacement.
- **`suitable` does not mean safe.** It judges only the values you gave. Measure the finished circuit at a low level first.

## Functions

| Function | What it does |
|---|---|
| `size_tweeter_protection_cap(payload)` | The series capacitor for a tweeter behind an active DSP crossover |
| `design_passive_network(payload)` | The parts of a passive two-way crossover, with L-pad and Zobel network |
| `audit_passive_network(payload)` | Checks a result of the other two against its inputs. Never raises |

Each takes one dict and returns a dict that is ready for JSON. The same input always gives the same result.

## Protection capacitor

### Capacitor input

| Field | Values |
|---|---|
| `dsp_crossover_hz` | High-pass of the tweeter in the DSP, 0 to 20000 Hz, required. Below 800 Hz it is refused |
| `tweeter_impedance_ohm` | Impedance of the tweeter, 0.1 to 200 ohm. This or one of the next two is required |
| `tweeter_re_ohm` | The same, if all you have is the DC resistance |
| `tweeter_z_at_crossover_ohm` | The same, measured at the crossover. This is the best value |
| `cap_corner_ratio` | Corner of the capacitor as a fraction of the crossover, 0.001 to 0.999, default 0.5 |
| `target_corner_hz` | The corner itself, 1 to 20000 Hz and below the crossover. Give only one of the two |
| `amp_rated_w` | Power that the amplifier can deliver **into this tweeter**, 0.001 to 10000 W |
| `cap_type` | See the table below |
| `cap_voltage_rating_v` | Voltage rating of a capacitor that you have, 1 to 10000 V |
| `e_series` | 24 (default) or 12, the series of standard values |

The three impedance fields are three names for one value. If you give more than one, they must be equal.

| `cap_type` | Judgement |
|---|---|
| `polypropylene_film` | The best choice |
| `polyester_film` | Fine |
| `non_polarized_electrolytic` | Accepted, with the advice to measure it: the tolerance is wide and it ages |
| `polarized_electrolytic` | Refused with `polarized_cap_forbidden` |

### Capacitor formulas

```text
f_c    = cap_corner_ratio * dsp_crossover_hz    or target_corner_hz
C      = 1e6 / (2 * pi * R * f_c)               in uF
level  = 20 * log10(1 / sqrt(1 + (f_c / f)^2))  in dB at the frequency f
phase  = atan(f_c / f)                          the capacitor makes the tweeter lead
```

The advisor takes the standard value nearest to `C` by ratio, and works out the corner again from it. Level and phase are those
of the standard value at the crossover.

The corner is a compromise. A high one protects more, but changes the sound at the crossover:

| Corner / crossover | Level at the crossover | Phase at the crossover |
|---|---|---|
| 0.25 | -0.26 dB | 14.0 degrees |
| 0.35 | -0.50 dB | 19.3 degrees |
| 0.5 | -0.97 dB | 26.6 degrees |
| 0.7 | -1.73 dB | 35.0 degrees |

The standard capacitor in uF (E24) for the default ratio of 0.5:

| DSP crossover | 4 ohm | 6 ohm | 8 ohm |
|---|---|---|---|
| 1500 Hz | 51 | 36 | 27 |
| 2000 Hz | 39 | 27 | 20 |
| 2500 Hz | 33 | 22 | 16 |
| 3000 Hz | 27 | 18 | 13 |
| 4000 Hz | 20 | 13 | 10 |

### Voltage rating

```text
V_peak          = sqrt(2 * amp_rated_w * R)
minimum rating  = 2 * V_peak
```

The recommendation is the next one of 50, 63, 100, 160, 250, 400, 630 and 1000 V. For a tweeter of 8 ohm:

| Amplifier | `v_peak_v` | `min_cap_voltage_v` | `recommended_cap_voltage_v` |
|---|---|---|---|
| 25 W | 20.0 | 40.0 | 50 |
| 50 W | 28.3 | 56.6 | 63 |
| 100 W | 40.0 | 80.0 | 100 |
| 200 W | 56.6 | 113.1 | 160 |
| 400 W | 80.0 | 160.0 | 160 |

The ratings here are for DC, as they are printed on film capacitors. The AC rating of the same part is much lower.

### Capacitor result

| Field | Meaning |
|---|---|
| `tweeter_impedance_ohm`, `dsp_crossover_hz` | The values that were used |
| `target_corner_hz` | The corner asked for |
| `c_exact_uf` | Capacitor for exactly that corner |
| `standard_cap_uf` | Nearest standard value: the part to buy |
| `actual_corner_hz` | Corner with the standard value |
| `attenuation_db_at_crossover` | Level change at the crossover, 0 or negative |
| `phase_shift_deg_at_crossover` | Phase lead at the crossover |
| `v_peak_v` | Peak voltage of the amplifier, `null` without `amp_rated_w` |
| `min_cap_voltage_v` | Twice that |
| `recommended_cap_voltage_v` | Standard rating to buy, `null` if none is high enough |

| Flag | Meaning | `ok` |
|---|---|---|
| `below_tweeter_floor` | The crossover is below 800 Hz | `false` |
| `polarized_cap_forbidden` | A polarized electrolytic capacitor | `false` |
| `insufficient_voltage_rating` | `cap_voltage_rating_v` is below the minimum | `false` |
| `passband_droop_high` | More than 1 dB is lost at the crossover | Stays `true` |
| `corner_too_low` | The corner is below a quarter of the crossover, so almost only the DSP protects | Stays `true` |
| `no_standard_rating` | No standard voltage rating is high enough | Stays `true` |

With one of the first two flags nothing is worked out: all figures after the crossover are `null`, so that nobody builds a
refused design. The checks are `tweeter_floor`, `cap_type`, `cap_voltage`, `passband` and `corner`.

## Passive network

### Network input

| Field | Values |
|---|---|
| `crossover_hz` | 0 to 20000 Hz, required. Below 800 Hz it is refused |
| `topology` | `bw1_6db`, `bw2_12db` or `lr2_12db`, required |
| `woofer_impedance_ohm`, `tweeter_impedance_ohm` | 0.1 to 200 ohm at the crossover, both required |
| `tweeter_attenuation_db` | Level of the tweeter, -40 to 0 dB, default 0. -3 makes it 3 dB quieter |
| `attenuation_db` | The same as a cut, 0 to 40 dB. 3 makes it 3 dB quieter |
| `woofer_re_ohm`, `woofer_le_mh` | DC resistance, 0.1 to 200 ohm, and voice coil inductance, 0.001 to 100 mH, for a Zobel network. They belong together |
| `amp_rated_w` | Power of the amplifier, 0.001 to 10000 W |
| `inductor_dcr_ohm` | DC resistance of the woofer inductor, 0 to 100 ohm |

If you give both spellings of the attenuation, they must agree. A boost, which is `tweeter_attenuation_db` above 0 or
`attenuation_db` below 0, is refused with `boost_forbidden`. A cut below 0.01 dB needs no L-pad.

### Filter formulas

`R` is the impedance of the driver of the leg, and `f` the crossover. L is in henry and C in farad:

| `topology` | L | C | Level of each leg at `f` |
|---|---|---|---|
| `bw1_6db` | `R / (2 * pi * f)`, woofer only | `1 / (2 * pi * f * R)`, tweeter only | -3 dB |
| `bw2_12db` | `sqrt(2) * R / (2 * pi * f)` | `1 / (sqrt(2) * 2 * pi * f * R)` | -3 dB |
| `lr2_12db` | `R / (pi * f)` | `1 / (4 * pi * f * R)` | -6 dB |

The woofer gets L in series and C across it. The tweeter gets C in series and L across it. With a second-order filter the two legs
are 180 degrees apart, so the tweeter is connected with reversed polarity; confirm it with a measurement.

### L-pad

`k` is `10^(cut / 20)`. The pad sits between the filter and the tweeter, and the filter still sees `R`:

```text
R_series   = R * (k - 1) / k      takes P * (k - 1) / k
R_parallel = R / (k - 1)          takes P * (k - 1) / k^2
tweeter                           takes P / k^2
```

For a tweeter of 8 ohm:

| Cut | `r_series_ohm` | `r_parallel_ohm` | Power in series, parallel, tweeter |
|---|---|---|---|
| 1 dB | 0.87 | 65.56 | 11 %, 10 %, 79 % |
| 2 dB | 1.65 | 30.90 | 21 %, 16 %, 63 % |
| 3 dB | 2.34 | 19.39 | 29 %, 21 %, 50 % |
| 6 dB | 3.99 | 8.04 | 50 %, 25 %, 25 % |
| 10 dB | 5.47 | 3.70 | 68 %, 22 %, 10 % |

### Zobel network

The impedance of a woofer rises with frequency, and the low-pass then no longer works as calculated. A resistor and a capacitor
in series with each other, across the woofer, level it:

```text
R_z = 1.25 * Re
C_z = 1000 * Le / R_z^2           in uF, with Le in mH
```

`r_z_dissipation_w` is the power in the resistor for a full-level sine at the worst frequency, behind the low-pass. Music needs
less.

### Ratings and inductor loss

The peak voltage is `sqrt(2 * amp_rated_w * R)` with the larger of the two impedances, and the capacitors need twice that.
Resistors need twice their power; the standard ratings are 5, 10, 20, 25, 50, 100, 200 and 300 W. The calculation assumes that
each leg may get the whole power, which is on the safe side.

The DC resistance of the woofer inductor costs level: `20 * log10(R / (R + inductor_dcr_ohm))`. More than 0.5 dB gives a warning.

### Network result

| Field | Meaning |
|---|---|
| `crossover_hz`, `topology` | The values that were used |
| `woofer_low_pass`, `tweeter_high_pass` | The parts of each leg, see below |
| `l_pad` | The L-pad, `null` without a cut |
| `zobel` | The Zobel network, `null` without `woofer_re_ohm` and `woofer_le_mh` |
| `v_peak_v`, `min_cap_voltage_v`, `recommended_cap_voltage_v` | As for the protection capacitor, for all capacitors |
| `inductor_insertion_loss_db` | Level change by the woofer inductor, `null` without `inductor_dcr_ohm` |

| In | Fields |
|---|---|
| `woofer_low_pass`, `tweeter_high_pass` | `inductor_mh`, `inductor_standard_mh`, `capacitor_uf`, `capacitor_standard_uf`. What a first-order filter does not have is `null` |
| `l_pad` | `cut_db`, `voltage_ratio` (`k`), and the fields of its two resistors |
| `zobel` | `c_z_uf`, `c_z_standard_uf`, and the fields of its resistor |

| Resistor | Exact | Nearest E24 value | Power | Minimum rating | Rating to buy |
|---|---|---|---|---|---|
| L-pad, series | `r_series_ohm` | `r_series_standard_ohm` | `r_series_dissipation_w` | `r_series_min_wattage_w` | `r_series_recommended_wattage_w` |
| L-pad, parallel | `r_parallel_ohm` | `r_parallel_standard_ohm` | `r_parallel_dissipation_w` | `r_parallel_min_wattage_w` | `r_parallel_recommended_wattage_w` |
| Zobel | `r_z_ohm` | `r_z_standard_ohm` | `r_z_dissipation_w` | `r_z_min_wattage_w` | `r_z_recommended_wattage_w` |

The three power fields are `null` without `amp_rated_w`, and the rating to buy also if no standard one is enough.

| Flag | Meaning | `ok` |
|---|---|---|
| `below_tweeter_floor` | The crossover is below 800 Hz | `false` |
| `boost_forbidden` | The tweeter should become louder | `false` |
| `inductor_loss_high` | More than 0.5 dB is lost in the woofer inductor | Stays `true` |
| `no_standard_rating` | No standard voltage or wattage is high enough | Stays `true` |

With one of the first two nothing is worked out. The checks are `tweeter_floor`, `attenuation`, `ratings` and `inductor_loss`.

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
| `kind` | `tweeter_protection_cap`, `passive_network` or `audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | As in the table above |
| `severity`, `verdict`, `flags` | As described above. Not in an audit |
| `checks` | Each with `name`, `status` and `message`. A `skipped` check did not pass |
| `warnings`, `violations` | The messages of the checks that warn or fail |
| `recommendations` | What to do |
| `safety_note` | What the result does not cover |
| `inputs` | The values used, with `null` for what was not given. Not in an audit |

## Examples

Run them from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output. The drivers are
made up; read the values of yours from the data sheet, or measure them.

### Protection capacitor for a bi-amped tweeter

A tweeter of 8 ohm on its own channel of a 100 W amplifier, with the DSP crossover at 2500 Hz:

```python
from garage_audio.passive_crossover_advisor import size_tweeter_protection_cap

tweeter = {'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 2500, 'amp_rated_w': 100, 'cap_type': 'polypropylene_film'}
report = size_tweeter_protection_cap(tweeter)
print(report['verdict'], report['flags'], report['applied'], report['live_sound_changed'])
print(report['c_exact_uf'], report['standard_cap_uf'], report['actual_corner_hz'])
print(report['attenuation_db_at_crossover'], report['phase_shift_deg_at_crossover'])
print(report['v_peak_v'], report['min_cap_voltage_v'], report['recommended_cap_voltage_v'])

report = size_tweeter_protection_cap({**tweeter, 'cap_voltage_rating_v': 63})
print(report['ok'], report['flags'], report['violations'])
```

```text
suitable [] False False
15.915494 16.0 1243.397993
-0.95994 26.443878
40.0 80.0 100.0
False ['insufficient_voltage_rating'] ['The capacitor is rated for 63 V, but needs at least 80.0 V.']
```

Buy 16 uF, 100 V or more. The 63 V capacitor from the drawer is not enough for this amplifier.

### Refused: a crossover below 800 Hz, and a polarized capacitor

Neither refusal contains a capacitor value:

```python
from garage_audio.passive_crossover_advisor import size_tweeter_protection_cap

tweeter = {'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 2500, 'amp_rated_w': 100}
for change in ({'dsp_crossover_hz': 500}, {'cap_type': 'polarized_electrolytic'}):
    report = size_tweeter_protection_cap({**tweeter, **change})
    print(report['ok'], report['verdict'], report['flags'], report['standard_cap_uf'])
    print('*', report['violations'][0])
    print('*', report['recommendations'][0])
```

```text
False do_not_use_as_is ['below_tweeter_floor'] None
* The tweeter crossover is at 500 Hz; the floor for a tweeter is 800 Hz.
* Cross the tweeter over at 800 Hz or higher, and within the range that its data sheet permits.
False do_not_use_as_is ['polarized_cap_forbidden'] None
* A polarized electrolytic capacitor must not carry audio: it can fail, even as a short circuit, and leave the tweeter unprotected.
* Use a polypropylene film capacitor.
```

### Passive two-way speaker with L-pad and Zobel network

A workshop speaker with an 8 ohm woofer and an 8 ohm tweeter that is 3 dB too loud, on a 50 W amplifier:

```python
from garage_audio.passive_crossover_advisor import design_passive_network

speaker = {
    'crossover_hz': 2500, 'topology': 'lr2_12db', 'woofer_impedance_ohm': 8, 'tweeter_impedance_ohm': 8,
    'tweeter_attenuation_db': -3, 'woofer_re_ohm': 6, 'woofer_le_mh': 0.5, 'amp_rated_w': 50, 'inductor_dcr_ohm': 0.3,
}
report = design_passive_network(speaker)
print(report['verdict'], report['flags'])
for leg in ('woofer_low_pass', 'tweeter_high_pass'):
    print(leg, report[leg]['inductor_standard_mh'], 'mH', report[leg]['capacitor_standard_uf'], 'uF')
for part, name in (('l_pad', 'r_series'), ('l_pad', 'r_parallel'), ('zobel', 'r_z')):
    values = report[part]
    print(name, values[f'{name}_ohm'], values[f'{name}_standard_ohm'], 'ohm,', values[f'{name}_dissipation_w'], 'W, buy',
          values[f'{name}_recommended_wattage_w'], 'W')
print('c_z', report['zobel']['c_z_uf'], report['zobel']['c_z_standard_uf'], 'uF')
print(report['min_cap_voltage_v'], report['recommended_cap_voltage_v'], report['inductor_insertion_loss_db'])

report = design_passive_network({**speaker, 'tweeter_attenuation_db': 3})
print(report['ok'], report['flags'], report['tweeter_high_pass'])
```

```text
suitable []
woofer_low_pass 1.0 mH 3.9 uF
tweeter_high_pass 1.0 mH 3.9 uF
r_series 2.336434 2.4 ohm, 14.602711 W, buy 50.0 W
r_parallel 19.392174 20.0 ohm, 10.337928 W, buy 25.0 W
r_z 7.5 7.5 ohm, 8.396575 W, buy 20.0 W
c_z 8.888889 9.1 uF
56.568542 63.0 -0.319762
False ['boost_forbidden'] None
```

The last line is the attempt to raise the tweeter by 3 dB. It is refused, and there are no parts for it.

## Audit

`audit_passive_network(payload)` checks a result that comes from somewhere else, for example from a file or an agent. The payload
is `{"inputs": ..., "result": ...}`: `inputs` is the payload of the other function, and `result` is the whole result. The name
of that function may be added as `function`, and nothing else. The advisor works everything out again from `inputs` and compares.

| Check | Fails if |
|---|---|
| `structure` | The result is not readable, has an unknown field, or does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false`, anywhere in the payload. 0 is not `false` |
| `figures` | A part, rating, level or other figure differs |
| `verdict` | A severity, verdict, flag, message or piece of advice differs |

**`ok` means that the result is genuine, not that the circuit is safe.** An honest refusal is `ok` with `Stated risk` warnings. The
state of the design is in `recomputed_severity` and `recomputed_verdict`, and `audited_kind` says which function the result
came from. All three are `null` if they could not be worked out.

Here somebody makes a capacitor with too low a voltage rating look fine:

```python
import json
from garage_audio.passive_crossover_advisor import audit_passive_network, size_tweeter_protection_cap

inputs = {'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 2500, 'amp_rated_w': 100, 'cap_voltage_rating_v': 63}
result = json.loads(json.dumps(size_tweeter_protection_cap(inputs)))
audit = audit_passive_network({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['recomputed_verdict'])
print(audit['warnings'])

result.update(ok=True, min_cap_voltage_v=60.0)
audit = audit_passive_network({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['recomputed_verdict'])
for text in audit['violations']:
    print('*', text)
```

```text
True warn do_not_use_as_is
['Stated risk: The capacitor is rated for 63 V, but needs at least 80.0 V.']
False fail do_not_use_as_is
* min_cap_voltage_v: does not match the recomputed 80.
* ok: does not match what the inputs give.
```

The audit never raises. What it cannot read is a violation, and the checks that it could not make are `skipped`. Numbers may
differ by rounding only (one part in a billion), and 80 is the same as 80.0.

## Errors

A design that is understood but dangerous is a result with `ok` false. Input that cannot be understood raises
`PassiveCrossoverAdvisorError`, a `ValueError` with a `message` and a `code`; `error_payload(error)` returns both as a dict:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above, because it may be a misspelled one |
| `missing_field` | A required field is missing, or one of `woofer_re_ohm` and `woofer_le_mh` |
| `conflicting_fields` | Impedances that differ, both corner fields, or attenuations that contradict each other |
| `too_large` | More than 1000 values, more than 12 levels, a text of more than 8192 characters, an integer of more than 64 bits, or more than 1 MiB |

`true` and `"8"` are not numbers. `None` counts as not given. An audit may have up to 4000 values.

```python
from garage_audio import passive_crossover_advisor

try:
    passive_crossover_advisor.size_tweeter_protection_cap(
        {'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 2500, 'cap_corner_ratio': 0.5, 'target_corner_hz': 1250})
except passive_crossover_advisor.PassiveCrossoverAdvisorError as error:
    print(passive_crossover_advisor.error_payload(error))
```

```text
{'code': 'conflicting_fields', 'message': 'payload: only one of cap_corner_ratio and target_corner_hz may be given'}
```

## Limitations

- **The values are taken as stated**, and the result is a starting point. It does not replace a measurement of the finished
  speaker.
- A driver is treated as a resistor. The impedance of a real one changes with frequency and peaks at its resonance, which shifts
  the corner and can make a series capacitor less effective there. Use the impedance at the crossover, not the nominal one.
- A capacitor does not protect against too much power above its corner, nor against clipping. Set a limiter in the DSP too.
- `amp_rated_w` has to be the power into this impedance. An amplifier rated only for 4 ohm delivers about half of it into 8 ohm.
  A clipping or bridged amplifier can deliver more than its rating.
- Not judged: tolerances and aging of the parts, saturation of inductors, the coupling of inductors that sit close together, the
  sensitivity and the acoustic response of the drivers, and the effect of the box.
- The level and phase of the protection capacitor add to those of the DSP filter. Align the crossover with the capacitor in place.
- The figures use the exact values, except for the protection capacitor. Standard values shift the crossover by a few percent.
