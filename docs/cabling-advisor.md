# Cabling advisor

The cabling advisor judges the cables of a garage system, where runs are long and motors are near. It answers two questions:
is the speaker wire thick enough and allowed where it runs, and does a signal cable lose treble or pick up hum. It also
checks a finished result. The code is in `garage_audio/cabling_advisor.py` (standard library only). There are two ways to use it:

- **Ops MCP tools:** `cabling_speaker_run`, `cabling_interconnect_run` and `cabling_audit`, all read-only
  ([arguments](guides/mcp.md#maintenance-cables-and-profile-comparison)). Their `safe` is `false` if action is required. For an
  audit it is `true` only if the result is genuine and the cable in it is safe too.
- **Python:** see the [examples](#examples).

There is no command and no agent harness operation for it.

It is read-only: it measures nothing, plays nothing, opens no file or device, writes nothing and applies nothing. Every
result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

For the load and power of an amplifier, see [amplifier matching](amp-matching.md); for the outlets and for hum that is already
there, the [power and grounding advisor](power-grounding-advisor.md); for a whole shopping list, the
[BOM advisor](bom-advisor.md).

## Safety rules

- **Turn the system off, unplug it and wait a few minutes before you touch any wiring.** A short circuit at a binding post
  can destroy an amplifier.
- **Never put unrated lamp cord or zip cord in a wall or ceiling.** Its jacket can carry a fire through the building.
- **Use CL2 or CL3 rated cable for every concealed run.** That is the usual rule in the US (NEC Articles 725 and 640). Your
  local code prevails, whatever a result says.
- **Never lift a safety ground to cure hum**, not even for a test. Use a balanced line or an isolation transformer; see the
  [power and grounding advisor](power-grounding-advisor.md#safety-rules).
- **Leave mains wiring to an electrician**, and never run speaker or signal cable in one conduit or box with it.
- **`suitable` does not mean safe.** It judges only the values you gave.

## Functions

| Function | What it does |
|---|---|
| `evaluate_speaker_run(payload)` | Loss, damping, heat, gauge and jacket of a run of speaker cable |
| `evaluate_interconnect_run(payload)` | Treble loss and hum risk of a signal cable |
| `audit_cabling_plan(payload)` | Checks a result of the other two against its inputs. Never raises |

Each takes one dict and returns a dict that is ready for JSON. The same input always gives the same result.

## Speaker run

### Speaker input

| Field | Required | Values |
|---|---|---|
| `awg` | Yes | Gauge, a whole number from 10 to 22. A higher number is a thinner wire |
| `length_m` | One of the two | Length **one way**, 0.01 to 1000 m |
| `length_ft` | One of the two | The same in feet, 0.04 to 3280 ft |
| `nominal_impedance_ohm` | Yes | 2 to 16 ohm |
| `min_impedance_ohm` | No | Lowest impedance of the speaker, 0.1 to 16 ohm, not above the nominal one |
| `conductor` | No | `copper` (default) or `cca`, which is copper-clad aluminum |
| `amp_damping_factor` | No | From the data sheet of the amplifier, 0.1 to 1000000, default 200 |
| `continuous_power_w` | No | Power of the amplifier, 0.001 to 100000 W. Only for `cable_loss_w` |
| `routing` | No | `exposed` (default), `in_wall`, `conduit` or `overhead_garage` |
| `jacket_rating` | No | `none` (default), `cl2`, `cl3`, `cmr` or `plenum` |

Give exactly one of the two lengths. Measure along the path of the cable, and not through the air. Give the minimum impedance
if you know it: many "8 ohm" speakers fall below 6 ohm.

### Speaker formulas

| Quantity | Formula |
|---|---|
| Diameter of the wire | `d = 0.127 mm * 92 ^ ((36 - AWG) / 39)` |
| Area | `A = pi * d^2 / 4` |
| Resistance, there and back | `R_cable = 2 * rho * length / A` |
| Loss | `20 * log10((Z + R_cable) / Z)` dB, a positive number |
| Damping factor at the speaker | `Z_nominal / (Z_nominal / amp_damping_factor + R_cable)` |
| Power lost in the cable | `R_cable / (R_cable + Z_nominal)`, as a part of the amplifier power |

The resistivity `rho` is 1.724e-8 ohm m for copper at 20 degrees C, and 1.58 times that for CCA. So CCA behaves like copper
that is about 2 AWG thinner. One conductor of 12 AWG copper has 5.21 ohm per km.

### Speaker thresholds

The minimum impedance decides, or the nominal one if no minimum is given. The result calls it `governing_impedance_ohm`.

| Check | `warn` | `action_required` |
|---|---|---|
| `conductor` | CCA | Never |
| `wire_gauge` | Loss over 0.5 dB, or `R_cable` over 5 % of the impedance | Loss over 1 dB |
| `jacket_rating` | `in_wall` or `overhead_garage` with the rating `none` | Never |

- The 5 % are the stricter limit: they are reached at 0.42 dB.
- **An unrated concealed cable is only a `warn` here, so `ok` stays `true`.** Treat it as a reason to stop all the same: do
  not close the wall over it.
- `exposed` and `conduit` need no rating here. Your local code may ask for one in a conduit too.

### Speaker result

| Field | Meaning |
|---|---|
| `length_m`, `length_ft` | The length in both units, one way |
| `governing_impedance_ohm` | The impedance that decides |
| `round_trip_resistance_ohm` | `R_cable` |
| `loss_db_nominal` | Loss at the nominal impedance |
| `loss_db_min` | Loss at the minimum impedance, `null` without one |
| `damping_factor_amp` | The damping factor that was used for the amplifier |
| `damping_factor_speaker` | What is left of it at the speaker |
| `cable_loss_pct` | Part of the amplifier power that heats the cable, in % |
| `cable_loss_w` | The same in watts, `null` without a power |
| `recommended_copper_awg` | The thinnest copper gauge from 22 to 10 AWG within the limits, or 10 if none is |
| `recommended_awg_meets_limits` | `false` if not even 10 AWG copper is enough |

The recommended gauge may be an odd number that shops do not stock. Then take the next thicker one, such as 12 for 13.

| Flag | Meaning |
|---|---|
| `cca_conductor` | The conductor is copper-clad aluminum |
| `undersized_gauge` | The wire is over one of the limits |
| `excessive_loss` | The loss is over 1 dB |
| `unrated_concealed_cable` | A concealed run without a rated jacket |

## Interconnect run

### Interconnect input

| Field | Required | Values |
|---|---|---|
| `topology` | Yes | `balanced_xlr`, `balanced_trs`, `unbalanced_rca` or `unbalanced_ts` |
| `length_m` | One of the two | Length of the cable, 0.01 to 1000 m |
| `length_ft` | One of the two | The same in feet, 0.04 to 3280 ft |
| `source_impedance_ohm` | Yes | Output impedance of the source, 0.01 to 1000000 ohm |
| `load_impedance_ohm` | No | Input impedance, 1 to 100000000 ohm, default 10000 |
| `capacitance_pf_per_m` | Yes | From the data sheet of the cable, 0.1 to 100000 pF/m |
| `parallel_ac_exposure` | Yes | `none`, `near_120v_branch`, `near_240v_compressor_or_welder` or `fluorescent_ballast` |

A capacitance per foot times 3.281 is the value per metre. The exposure is required, because nobody may assume that there is no
AC wiring alongside. A line is balanced only if both devices are: an XLR adapter on an RCA output stays unbalanced.

### Interconnect formulas

| Quantity | Formula |
|---|---|
| Capacitance | `C = capacitance_pf_per_m * length` |
| Resistance | `R = source * load / (source + load)` |
| Corner (-3 dB) | `f = 1 / (2 * pi * R * C)` |
| Loss at 20 kHz | `10 * log10(1 + (20000 / f)^2)` dB, a positive number |

The hum risk is a rule of thumb in points, and not a level that you could measure:

| Condition | Points |
|---|---|
| `near_240v_compressor_or_welder` | 2 |
| `near_120v_branch` or `fluorescent_ballast` | 1 |
| Longer than 5 m unbalanced, or longer than 30 m balanced | 1 |
| Balanced line | -1, but never below 0 in total |

### Interconnect thresholds

| Check | `ok` | `warn` | `action_required` |
|---|---|---|---|
| `treble_loss` | Up to 0.5 dB at 20 kHz | Over 0.5 dB | 3 dB or more |
| `hum_risk` | 0 points, `low` | 1 point, `moderate` | 2 points or more, `high` |

### Interconnect result

| Field | Meaning |
|---|---|
| `length_m`, `length_ft` | The length in both units |
| `balanced` | Whether the topology is balanced |
| `total_capacitance_pf` | `C` |
| `effective_resistance_ohm` | `R` |
| `corner_hz` | `f` |
| `attenuation_20khz_db` | Loss at 20 kHz |
| `hum_risk` | `low`, `moderate` or `high` |

| Flag | Meaning |
|---|---|
| `treble_loss` | More than 0.5 dB are lost at 20 kHz |
| `long_unbalanced_run` | Unbalanced and longer than 5 m |
| `parallel_ac` | There is AC wiring or a ballast alongside. Alone it is no trouble |
| `hum_risk` | The hum risk is `moderate` or `high` |

The advice against hum: a balanced line first, otherwise a line-level isolation transformer, at least 30 cm (1 ft) of distance
from AC wiring, and crossings at 90 degrees.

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
| `kind` | `speaker_run`, `interconnect_run` or `audit` |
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

### Overhead CCA to the rear speakers

40 ft of cheap 16 AWG CCA over the garage ceiling, to speakers that go down to 4 ohm:

```python
from garage_audio.cabling_advisor import evaluate_speaker_run

report = evaluate_speaker_run({
    'awg': 16, 'conductor': 'cca', 'length_ft': 40, 'nominal_impedance_ohm': 8, 'min_impedance_ohm': 4,
    'routing': 'overhead_garage',
})
print(report['verdict'], report['severity'], report['ok'], report['applied'], report['live_sound_changed'])
print(report['flags'])
print(report['round_trip_resistance_ohm'], report['loss_db_nominal'], report['loss_db_min'])
print(report['damping_factor_amp'], report['damping_factor_speaker'])
for text in report['recommendations']:
    print('*', text)
```

```text
do_not_use_as_is action_required False False False
['cca_conductor', 'undersized_gauge', 'excessive_loss', 'unrated_concealed_cable']
0.507529 0.534269 1.03757
200.0 14.611106
* Use pure copper cable (OFC) instead of copper-clad aluminum.
* Use 13 AWG copper or thicker for this run.
* Use CL2 or CL3 rated speaker cable for the concealed run (NEC Articles 725 and 640), and never unrated lamp cord or zip cord in a wall.
```

### In-wall run to a 4 ohm subwoofer

60 ft of 12 AWG copper is thick enough, but this cable has no CL2 or CL3 rating:

```python
from garage_audio.cabling_advisor import evaluate_speaker_run

run = {'awg': 12, 'length_ft': 60, 'nominal_impedance_ohm': 4, 'continuous_power_w': 300, 'routing': 'in_wall'}
report = evaluate_speaker_run(run)
print(report['verdict'], report['flags'], report['recommended_copper_awg'])
print(report['loss_db_nominal'], report['cable_loss_pct'], report['cable_loss_w'])
print(report['recommendations'][0])

report = evaluate_speaker_run({**run, 'jacket_rating': 'cl3'})
print(report['verdict'], report['flags'])
```

```text
improve ['unrated_concealed_cable'] 12
0.404273 4.547711 13.643133
Use CL2 or CL3 rated speaker cable for the concealed run (NEC Articles 725 and 640), and never unrated lamp cord or zip cord in a wall.
suitable []
```

### Short run to bookshelf speakers

```python
from garage_audio.cabling_advisor import evaluate_speaker_run

report = evaluate_speaker_run({'awg': 14, 'length_ft': 25, 'nominal_impedance_ohm': 8, 'continuous_power_w': 50})
print(report['verdict'], report['flags'], report['recommended_copper_awg'])
print(report['length_m'], report['round_trip_resistance_ohm'], report['loss_db_nominal'], report['cable_loss_w'])
for check in report['checks']:
    print(check['name'], check['status'], check['message'])
```

```text
suitable [] 18
7.62 0.126261 0.136016 0.776871
conductor pass The conductor is copper.
wire_gauge pass 14 AWG copper has 0.126 ohm there and back, 1.6 % of 8 ohm, and loses 0.14 dB, which is fine.
jacket_rating pass The routing exposed needs no in-wall rating.
```

### RCA along the compressor circuit

30 ft of RCA cable from a DAC, next to the 240 V circuit of a compressor. The treble is fine, the hum is not:

```python
from garage_audio.cabling_advisor import evaluate_interconnect_run

report = evaluate_interconnect_run({
    'topology': 'unbalanced_rca', 'length_ft': 30, 'source_impedance_ohm': 200, 'load_impedance_ohm': 10000,
    'capacitance_pf_per_m': 100, 'parallel_ac_exposure': 'near_240v_compressor_or_welder',
})
print(report['verdict'], report['hum_risk'], report['flags'])
print(report['total_capacitance_pf'], report['corner_hz'], report['attenuation_20khz_db'])
for text in report['recommendations']:
    print('*', text)
```

```text
do_not_use_as_is high ['long_unbalanced_run', 'parallel_ac', 'hum_risk']
914.4 887675.207534 0.002204
* Convert the run to a balanced line, with a balanced driver or a DI box at the source.
* If it has to stay unbalanced, put a line-level isolation transformer in it against ground loops, and never lift a safety ground.
* Keep the signal cable at least 30 cm (1 ft) away from AC wiring, ballasts and motors, and never in one conduit with AC.
* Where the signal cable has to cross AC wiring, cross it at 90 degrees.
```

### Balanced XLR across the garage

50 ft of balanced cable stand a 120 V circuit alongside:

```python
from garage_audio.cabling_advisor import evaluate_interconnect_run

report = evaluate_interconnect_run({
    'topology': 'balanced_xlr', 'length_ft': 50, 'source_impedance_ohm': 150, 'capacitance_pf_per_m': 100,
    'parallel_ac_exposure': 'near_120v_branch',
})
print(report['verdict'], report['hum_risk'], report['flags'])
print(report['total_capacitance_pf'], report['attenuation_20khz_db'])
```

```text
suitable low ['parallel_ac']
1524.0 0.003477
```

## Audit

`audit_cabling_plan(payload)` checks a result that comes from somewhere else, for example from a file or an agent. The payload
is `{"inputs": ..., "result": ...}` and nothing else: `inputs` is the payload of the other function, and `result` is the
whole result. The advisor works everything out again from `inputs` and compares.

| Check | Fails if |
|---|---|
| `structure` | The result is not readable, has an unknown field, or does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is anything but `false`, anywhere in the payload. 0 is not `false` |
| `figures` | A length, resistance, loss, recommended gauge or other figure differs |
| `verdict` | A severity, verdict, flag, message or piece of advice differs |

**`ok` means that the result is genuine, not that the cable is good.** An honest result that requires action is `ok` with
`Stated risk` warnings. The state of the run is in `recomputed_severity` and `recomputed_verdict`, and `audited_kind` says
which function the result came from. All three are `null` if they could not be worked out.

Here somebody makes a bad run look good:

```python
import json
from garage_audio.cabling_advisor import audit_cabling_plan, evaluate_speaker_run

inputs = {'awg': 18, 'length_ft': 50, 'nominal_impedance_ohm': 4}
result = json.loads(json.dumps(evaluate_speaker_run(inputs)))
audit = audit_cabling_plan({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['recomputed_verdict'])

result['verdict'] = 'suitable'
audit = audit_cabling_plan({'inputs': inputs, 'result': result})
print(audit['ok'], audit['status'], audit['recomputed_verdict'])
print(audit['violations'])
```

```text
True warn do_not_use_as_is
False fail do_not_use_as_is
['verdict: does not match what the inputs give.']
```

The audit never raises. What it cannot read is a violation, and the checks that it could not make are `skipped`. Numbers may
differ by rounding only (one part in a billion), and 60 is the same as 60.0.

## Errors

The other two functions raise `CablingAdvisorError`, a `ValueError` with a `message` and a `code`:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, both lengths, a minimum impedance above the nominal one, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above, because it may be a misspelled one |
| `missing_field` | A required field or the length is missing |
| `too_large` | More than 100 values, more than 12 levels, a text of more than 8192 characters, an integer of more than 64 bits, or more than 1 MiB |

`true` and `"12"` are not numbers, and 12.0 is not a gauge. `None` counts as not given. An audit may have up to 2000 values.

```python
from garage_audio import cabling_advisor

try:
    cabling_advisor.evaluate_speaker_run({'awg': 8, 'length_ft': 40, 'nominal_impedance_ohm': 8})
except cabling_advisor.CablingAdvisorError as error:
    print(cabling_advisor.error_payload(error))
```

```text
{'code': 'invalid_argument', 'message': 'payload.awg: must be a whole number from 10 to 22'}
```

## Limitations

- **The values are taken as stated.** Cheap cable is often thinner than printed, or CCA without saying so.
- Resistance is for 20 degrees C. In a hot attic or garage it is some percent higher.
- Not judged: ampacity, stranding, contact resistance, cable inductance and the skin effect.
- The hum risk is an estimate from the routing. It does not find a ground loop.
- The jacket rules are a summary for the US. They replace neither the code nor an inspector.
