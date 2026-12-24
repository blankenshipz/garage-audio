# BOM advisor

The BOM advisor looks at a parts list before you buy it. It answers two questions: do the DAC, amplifiers, speakers and
cables fit together, and does the whole list fit the budget without leaving out something you need. It also checks a
finished result. The code is in `garage_audio/bom_advisor.py` (standard library only). There are five ways to use it:

- **Command:** `garage-audio bom chain`, `budget` and `audit`; see [command line](#command-line).
- **Agent harness:** `bom.validate_signal_chain`, `bom.evaluate_budget` and `bom.audit_plan`. MCP clients call them through
  `garage_operation`, with the name as `operation` and the arguments as `args`. They need an operator session
  ([API contract](../API_CONTRACT.md#bom-operations)).
- **Ops MCP tools:** `bom_check_compatibility`, `bom_budget_plan` and `bom_audit`, all read-only
  ([tool list](ops-mcp.md#tools)). Their `safe` is stricter than `ok`: it is also `false` if the check of the tweeter
  protection or of the ground-fault protection only warns.
- **Dashboard:** the read-only [`#bom` panel](dashboard.md#hardware-bom-budget--signal-chain-compatibility).
- **Python:** see [below](#from-python).

It is read-only: it buys nothing, looks up no prices, plays nothing, opens no device, writes nothing and applies
nothing. Every result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the
numbers you type in, so it is as good as the data sheets they come from.

For what to look for in a DAC, see [hardware compatibility](hardware-compatibility.md#what-to-look-for-when-buying); for
the wiring itself, the [hardware wiring and safety guide](guides/hardware-wiring-and-safety.md).

## Safety rules

- **Install a capacitor in series with every directly driven tweeter before the first power-up.** The advisor warns until
  one is stated. It does not replace the high-pass in the DSP; see
  [protect the tweeters](guides/hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters).
- **Never connect a speaker below the minimum load of its amplifier.** This is a failure and not a warning.
- **Use a circuit with ground-fault protection, and never lift the safety earth.** See the
  [power and grounding advisor](power-grounding-advisor.md#safety-rules).
- **`compatible` does not mean safe to switch on.** Warnings do not change it, and neither does a missing capacitor. Read
  the `warnings` and go through the
  [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist).

## Signal chain

`validate_signal_chain(payload)` checks the way from the DAC to the ear.

| Field | Values |
|---|---|
| `topology` | `2.0`, `2.1`, `biamp` or `biamp_sub`. Required |
| `dac` | One object, required |
| `amps` | A list of 1 to 16 objects, required |
| `speakers` | A list of 1 to 32 objects, required. One entry for **each** speaker, not for each pair |
| `cables` | One object, optional |
| `bringup_accessories` | One object, optional |
| `distance_m` | From the speakers to the listener, 0.5 to 30 m, default 3 |
| `f_protect_hz` | Corner of the tweeter protection capacitor, 100 to 20000 Hz, default 1000 |

All fields of `dac`, `amps` and `speakers` are required:

| Object | Field | Values |
|---|---|---|
| `dac` | `channels` | Output channels, 1 to 64 |
| | `output_type` | `balanced` or `unbalanced` |
| | `max_output_vrms` | 0.01 to 50 V |
| | `sample_rate_hz` | 8000 to 768000 |
| `amps[]` | `name` | Text of 1 to 64 characters |
| | `channels` | 1 to 64 |
| | `rated_watts_8ohm`, `rated_watts_4ohm` | Per channel, 0.1 to 10000 W |
| | `min_load_ohm` | 0.5 to 100 ohm |
| | `input_sensitivity_vrms` | Input for full power, 0.01 to 50 V |
| | `input_type` | `balanced` or `unbalanced` |
| `speakers[]` | `name` | Text of 1 to 64 characters |
| | `role` | `main`, `sub`, `woofer` or `tweeter` |
| | `nominal_ohm` | 0.5 to 100 ohm |
| | `rms_watts` | 0.1 to 10000 W |
| | `sensitivity_db_1w1m` | At 1 W and 1 m, 50 to 130 dB |

The fields of the other two objects are optional:

| Object | Field | Values |
|---|---|---|
| `cables` | `interconnect_length_m` | 0 to 100 m, default 1 |
| | `interconnect_type` | `balanced` or `unbalanced`. Default: balanced if the DAC and all amplifiers are |
| | `speaker_run_m` | **One way**, 0 to 100 m, default 5 |
| | `speaker_awg` | Whole number from 4 to 24, default 16. A smaller number is a thicker cable |
| `bringup_accessories` | `tweeter_protection_cap_uf` | 0.1 to 1000 microfarads, in series with **each** tweeter |
| | `measurement_mic` | `true` or `false` |
| | `gfci_circuit` | `true` or `false`: whether the circuit has ground-fault protection |

If a sensitivity is stated at 2.83 V, subtract `10 * log10(8 / nominal impedance)` first: 3 dB for 4 ohm.

### Channels

| Topology | DAC and amplifier channels | Speakers |
|---|---|---|
| `2.0` | 2 | 2 `main` |
| `2.1` | 3 | 2 `main`, 1 `sub` |
| `biamp` | 4 | 2 `woofer`, 2 `tweeter` |
| `biamp_sub` | 5 | 2 `woofer`, 2 `tweeter`, 1 `sub` |

Every speaker gets an amplifier channel of its own. Speakers are grouped by role, in the order in which the roles first
appear, and the groups fill the channels of the amplifiers in the listed order. **List the amplifiers in the same order as
the roles**, and look at `amp_name` of each speaker in the result.

`biamp_sub` can be planned here, but the Docker stack
[does not support it](recipes/README.md#not-supported).

### Load and power

A `nominal_ohm` below `min_load_ohm` fails; an equal one passes. The power depends on the nominal impedance `R`:

| `R` | Power |
|---|---|
| 8 ohm or more | `rated_watts_8ohm * 8 / R` |
| 4 to 8 ohm | `rated_watts_8ohm + (rated_watts_4ohm - rated_watts_8ohm) * (8 / R - 1)` |
| 4 ohm or less | `rated_watts_4ohm`, never more |

`power_ratio` is this power over `rms_watts`. Above 2 the amplifier can overload the speaker and needs a limiter: see the
[limiter advisor](limiter-advisor.md). Below 0.5 it may clip.

The [amplifier matching](amp-matching.md#minimum-impedance) tool is stricter: it assumes that the impedance dips to 0.8
times the nominal value. Use it too if a speaker is close to the minimum, or if speakers share a channel.

### Line level and interconnects

`level_ratio` is `max_output_vrms / input_sensitivity_vrms`. At 0.8 or more it passes, below 0.8 it warns, and below 0.5 it
fails. A high ratio is no fault here; [gain staging](gain-staging.md) deals with the hiss that can come with it.

A balanced output on an unbalanced input, or the other way round, gives a warning with advice on the adapter. More than 3 m of
unbalanced interconnect gives a warning. A connection counts as balanced only if the DAC, all amplifiers and the cable are.

### Speaker cable

```text
d_mm = 0.127 * 92^((36 - AWG) / 39)
R_wire = 1.724e-8 * 2 * speaker_run_m / (pi * (d_mm / 1000)^2 / 4)
loss_db = 20 * log10(R / (R + R_wire))
damping_factor = R / (0.04 + R_wire)
```

The factor 2 is for the way there and back. The loss is 0 or negative. If a speaker loses 0.5 dB or more, the check warns and
`recommended_speaker_awg` is the thinnest of 18, 16, 14, 12, 10, 8 and 6 that stays below 0.5 dB. It is `null` if none does.

### Tweeter protection capacitor

```text
C_uF = 1000000 / (2 * pi * f_protect_hz * R)
```

| `f_protect_hz` | 4 ohm | 8 ohm |
|---|---|---|
| 1000 (default) | 39.79 microfarads | 19.89 microfarads |
| 600 | 66.31 microfarads | 33.16 microfarads |

**Set `f_protect_hz` about two octaves below your crossover**, for example 600 Hz for 2400 Hz, as
[sizing the capacitor](guides/hardware-wiring-and-safety.md#size-the-capacitor) explains. The default of 1000 Hz does not know
your crossover. An installed capacitor below half or above twice the recommended value gives a warning: too large lets bass
through, too small takes away treble.

### Level at the listener

```text
level = sensitivity + 10 * log10(min(amplifier watts, rms_watts)) - 20 * log10(distance_m)
```

Speakers of the same role add up as energy, so two equal ones are 3.01 dB louder than one. Different roles play different
bands, so the system reaches only what its weakest role reaches: `limiting_role`. `headroom_db` is counted above 85 and
95 dB, and less than 10 dB above 85 dB gives a warning. **This is a limit of the hardware, not a level to listen at.** For
the hearing side, see the [noise floor advisor](noise-floor-advisor.md).

### Checks

| Check | Warning | Failure |
|---|---|---|
| `dac_channels` | | Fewer than the topology needs |
| `amp_channels` | | Fewer than the topology needs, or a speaker without a channel |
| `speaker_roles` | Fewer speakers of a role than usual, or a role the topology does not have | A required role is missing |
| `load_impedance` | | A speaker is below the minimum load |
| `power_match` | More than 2 or less than 0.5 times the RMS rating | |
| `sample_rate` | Below 44100 Hz | |
| `input_level` | Ratio below 0.8 | Ratio below 0.5 |
| `connection_type` | An adapter is needed | |
| `interconnect_length` | More than 3 m, not balanced | |
| `speaker_cable` | A loss of 0.5 dB or more | |
| `tweeter_protection` | No capacitor stated, far from the recommended value, or no tweeter listed to check it against | |
| `spl_headroom` | Less than 10 dB above 85 dB | |
| `measurement_mic` | None stated | |
| `electrical_safety` | `gfci_circuit` is `false` | |

`tweeter_protection` is `skipped` if no tweeter is driven directly, and `electrical_safety` if `gfci_circuit` is not given.
Skipped does not mean passed.

## Budget

`evaluate_bom_budget(payload)` adds up the list.

| Field | Values |
|---|---|
| `items` | A list of 1 to 100 objects, required |
| `budget_usd` | 1 to 10000000. Required |
| `topology` | As above. Required |
| `measurement_mic` | `true` if you already have one. Optional |
| `tweeter_protection_cap` | `true` if you already have the capacitors, `false` if there are none. Leave it out to go by the list. Optional |

| Field of an item | Values |
|---|---|
| `category` | One of the categories below. Required |
| `name` | Text of 1 to 64 characters. Required |
| `qty` | Whole number from 1 to 1000. Required |
| `unit_price_usd` | 0 to 1000000. 0 is for something you already have. Required |
| `required` | `false` if you could do without it. Default `true` |

| Category | Essential | Usual share of the cost |
|---|---|---|
| `host_dac` | Yes | 5 to 30 % |
| `amplification` | Yes | 10 to 40 % |
| `speakers` | Yes | 25 to 60 % |
| `cables_wiring` | Yes | 3 to 15 % |
| `measurement_calibration` | No, but a missing microphone gives a warning | 3 to 20 % |
| `acoustic_treatment` | No | 0 to 25 % |

The amounts are only added up, so any currency works if you use the same one everywhere. Include tax and shipping yourself.

| Result | Meaning |
|---|---|
| `total_cost_usd`, `required_cost_usd`, `optional_cost_usd` | The sums |
| `budget_delta_usd`, `budget_delta_pct` | Cost minus budget: **positive is over the budget** |
| `categories` | Number of entries, cost and share for each category |
| `missing_categories` | Essential categories without an item |
| `bottlenecks` | Categories outside their usual share, as `overspend` or `underspend`. Only a hint |
| `drop_candidates` | Optional items to leave out until the list fits the budget |
| `cost_after_drops_usd` | What remains without them |
| `tweeter_protection_planned` | `null` for a topology without directly driven tweeters |

`drop_candidates` never empties an essential category and never contains the only measurement gear or, for a bi-amp
topology, the tweeter capacitors.

For `biamp` and `biamp_sub`, `tweeter_protection_cap` decides if it is given: with `false`, nothing in the list counts as
protection. Without it, a capacitor counts as planned if an item of `cables_wiring` has `capacitor`, `cap`, `caps` or
`tweeter protection` in its name. These do not count:

- other caps: end caps, dust caps, screw caps, and cap screws, bolts and nuts
- names that say that it is not there: `no`, `without` or `missing` before the word, or `missing` after it

**Only the name is looked at**, so another kind of cap can still slip through. Check that the capacitors really are on the
list.

| Check | Warning | Failure |
|---|---|---|
| `budget` | Over the budget, but fits without optional items | Over the budget even without them |
| `essential_categories` | | One is missing |
| `measurement` | No measurement gear | |
| `tweeter_protection` | Bi-amp without capacitors | |
| `allocation` | A category is outside its usual share | |

`allocation` is skipped while an essential category costs nothing.

## Verdicts

Both reports have `status`, the worst of their checks: `pass`, `warn` or `fail`. `ok` is `false` only for `fail`. The reasons
are in `checks`, `warnings` and `violations`, and what to do in `recommendations`.

- The signal chain has `compatible`: `true` if no check failed.
- The budget has `within_budget` and `verdict`, the first of these that applies:

| `verdict` | When |
|---|---|
| `incomplete` | An essential category is missing |
| `over_budget` | Too expensive even without the optional items |
| `over_budget_optional` | Fits without `drop_candidates` |
| `within_budget` | The cost is at or below the budget |

## Examples

Each result shows only some of the fields. The parts are generic classes with made-up prices.

### Budget 2.0

A stereo DAC, a small class-D amplifier and two bookshelf speakers:

<!-- example: validate_signal_chain -->

```json
{
  "topology": "2.0",
  "dac": {"channels": 2, "output_type": "unbalanced", "max_output_vrms": 2.0, "sample_rate_hz": 48000},
  "amps": [
    {"name": "Stereo amplifier", "channels": 2, "rated_watts_8ohm": 50, "rated_watts_4ohm": 80,
     "min_load_ohm": 4, "input_sensitivity_vrms": 1.0, "input_type": "unbalanced"}
  ],
  "speakers": [
    {"name": "Left", "role": "main", "nominal_ohm": 8, "rms_watts": 60, "sensitivity_db_1w1m": 87},
    {"name": "Right", "role": "main", "nominal_ohm": 8, "rms_watts": 60, "sensitivity_db_1w1m": 87}
  ],
  "cables": {"interconnect_length_m": 1.5, "speaker_run_m": 4, "speaker_awg": 16},
  "bringup_accessories": {"measurement_mic": true, "gfci_circuit": true},
  "distance_m": 2.5
}
```

```json
{
  "applied": false,
  "live_sound_changed": false,
  "status": "pass",
  "compatible": true,
  "speaker_cable": {"wire_resistance_ohm": 0.105387, "worst_loss_db": -0.113676, "recommended_speaker_awg": 16},
  "spl": {
    "distance_attenuation_db": 7.9588,
    "role_max_spl_db": {"main": 99.0412},
    "headroom_db": {"85": 14.0412, "95": 4.0412}
  },
  "warnings": [],
  "violations": []
}
```

One speaker reaches 87 + 16.99 - 7.96 = 96.03 dB, the pair 99.04 dB. The list costs less than the budget:

<!-- example: evaluate_bom_budget -->

```json
{
  "topology": "2.0",
  "budget_usd": 500,
  "items": [
    {"category": "host_dac", "name": "Small computer", "qty": 1, "unit_price_usd": 60},
    {"category": "host_dac", "name": "Stereo USB DAC", "qty": 1, "unit_price_usd": 40},
    {"category": "amplification", "name": "Stereo amplifier", "qty": 1, "unit_price_usd": 90},
    {"category": "speakers", "name": "Bookshelf speaker", "qty": 2, "unit_price_usd": 90},
    {"category": "cables_wiring", "name": "Speaker cable and interconnects", "qty": 1, "unit_price_usd": 30},
    {"category": "measurement_calibration", "name": "Measurement microphone", "qty": 1, "unit_price_usd": 75}
  ]
}
```

```json
{
  "status": "pass",
  "verdict": "within_budget",
  "total_cost_usd": 475.0,
  "budget_delta_usd": -25.0,
  "budget_delta_pct": -5.0,
  "largest_category": "speakers",
  "missing_categories": [],
  "bottlenecks": [],
  "drop_candidates": []
}
```

### Budget 2.1

A 4 ohm sub with its own amplifier is added. The rack is now farther away, with thin speaker cable:

<!-- example: validate_signal_chain -->

```json
{
  "topology": "2.1",
  "dac": {"channels": 4, "output_type": "unbalanced", "max_output_vrms": 2.0, "sample_rate_hz": 48000},
  "amps": [
    {"name": "Stereo amplifier", "channels": 2, "rated_watts_8ohm": 50, "rated_watts_4ohm": 80,
     "min_load_ohm": 4, "input_sensitivity_vrms": 1.0, "input_type": "unbalanced"},
    {"name": "Sub amplifier", "channels": 1, "rated_watts_8ohm": 120, "rated_watts_4ohm": 200,
     "min_load_ohm": 4, "input_sensitivity_vrms": 1.0, "input_type": "unbalanced"}
  ],
  "speakers": [
    {"name": "Left", "role": "main", "nominal_ohm": 8, "rms_watts": 60, "sensitivity_db_1w1m": 87},
    {"name": "Right", "role": "main", "nominal_ohm": 8, "rms_watts": 60, "sensitivity_db_1w1m": 87},
    {"name": "Subwoofer", "role": "sub", "nominal_ohm": 4, "rms_watts": 200, "sensitivity_db_1w1m": 86}
  ],
  "cables": {"interconnect_length_m": 4, "speaker_run_m": 10, "speaker_awg": 18},
  "bringup_accessories": {"measurement_mic": true, "gfci_circuit": true}
}
```

```json
{
  "status": "warn",
  "compatible": true,
  "speaker_cable": {"worst_loss_db": -0.865145, "recommended_speaker_awg": 14},
  "spl": {
    "role_max_spl_db": {"main": 97.457575, "sub": 99.467875},
    "limiting_role": "main",
    "system_max_spl_db": 97.457575
  },
  "warnings": [
    "4 m of unbalanced interconnect pick up interference from tools and motors in a garage.",
    "10 m of AWG 18 lose 0.87 dB at 4 ohm; the target is below 0.5 dB."
  ],
  "recommendations": [
    "Keep unbalanced interconnects to 3 m or less, or use balanced gear and cables from end to end.",
    "Use AWG 14 or thicker speaker cable."
  ]
}
```

The list is over the budget, but only because of the optional absorbers:

<!-- example: evaluate_bom_budget -->

```json
{
  "topology": "2.1",
  "budget_usd": 850,
  "items": [
    {"category": "host_dac", "name": "Small computer", "qty": 1, "unit_price_usd": 60},
    {"category": "host_dac", "name": "Four-channel USB DAC", "qty": 1, "unit_price_usd": 100},
    {"category": "amplification", "name": "Stereo amplifier", "qty": 1, "unit_price_usd": 90},
    {"category": "amplification", "name": "Sub amplifier", "qty": 1, "unit_price_usd": 110},
    {"category": "speakers", "name": "Bookshelf speaker", "qty": 2, "unit_price_usd": 90},
    {"category": "speakers", "name": "Passive subwoofer", "qty": 1, "unit_price_usd": 170},
    {"category": "cables_wiring", "name": "Speaker cable and interconnects", "qty": 1, "unit_price_usd": 45},
    {"category": "measurement_calibration", "name": "Measurement microphone", "qty": 1, "unit_price_usd": 75},
    {"category": "acoustic_treatment", "name": "Absorber panel", "qty": 4, "unit_price_usd": 25, "required": false}
  ]
}
```

```json
{
  "ok": true,
  "status": "warn",
  "verdict": "over_budget_optional",
  "total_cost_usd": 930.0,
  "required_cost_usd": 830.0,
  "within_budget": false,
  "budget_delta_usd": 80.0,
  "drop_candidates": [{"name": "Absorber panel", "cost_usd": 100.0}],
  "cost_after_drops_usd": 830.0,
  "recommendations": ["Drop or postpone: Absorber panel. That leaves 830.00 USD."]
}
```

With a budget of 800 the verdict would be `over_budget`, because the required items alone cost 830.

### 4-channel bi-amp garage build

Balanced gear, a crossover planned at 2400 Hz and therefore `f_protect_hz` 600. The capacitors have been forgotten:

<!-- example: validate_signal_chain -->

```json
{
  "topology": "biamp",
  "dac": {"channels": 4, "output_type": "balanced", "max_output_vrms": 4.0, "sample_rate_hz": 48000},
  "amps": [
    {"name": "Four-channel amplifier", "channels": 4, "rated_watts_8ohm": 75, "rated_watts_4ohm": 120,
     "min_load_ohm": 4, "input_sensitivity_vrms": 1.2, "input_type": "balanced"}
  ],
  "speakers": [
    {"name": "Left woofer", "role": "woofer", "nominal_ohm": 8, "rms_watts": 100, "sensitivity_db_1w1m": 92},
    {"name": "Right woofer", "role": "woofer", "nominal_ohm": 8, "rms_watts": 100, "sensitivity_db_1w1m": 92},
    {"name": "Left tweeter", "role": "tweeter", "nominal_ohm": 8, "rms_watts": 40, "sensitivity_db_1w1m": 104},
    {"name": "Right tweeter", "role": "tweeter", "nominal_ohm": 8, "rms_watts": 40, "sensitivity_db_1w1m": 104}
  ],
  "cables": {"interconnect_length_m": 5, "interconnect_type": "balanced", "speaker_run_m": 6, "speaker_awg": 14},
  "bringup_accessories": {"measurement_mic": true, "gfci_circuit": true},
  "f_protect_hz": 600
}
```

```json
{
  "status": "warn",
  "compatible": true,
  "interconnect_balanced": true,
  "tweeter_protection": {
    "required": true,
    "installed_cap_uf": null,
    "tweeters": [
      {"name": "Left tweeter", "recommended_cap_uf": 33.15728},
      {"name": "Right tweeter", "recommended_cap_uf": 33.15728}
    ]
  },
  "spl": {"limiting_role": "woofer", "system_max_spl_db": 104.218488},
  "warnings": [
    "A series tweeter protection capacitor must be installed before the first power-up; none is stated."
  ],
  "recommendations": [
    "Before the first power-up, install a non-polarised capacitor in series with every tweeter: about 33.2 uF at 8 ohm."
  ]
}
```

It is `compatible`, but **do not switch it on like this**. With `"tweeter_protection_cap_uf": 33` the status is `pass`. The
budget with the capacitors on the list:

<!-- example: evaluate_bom_budget -->

```json
{
  "topology": "biamp",
  "budget_usd": 1500,
  "items": [
    {"category": "host_dac", "name": "Small computer", "qty": 1, "unit_price_usd": 60},
    {"category": "host_dac", "name": "Four-channel balanced interface", "qty": 1, "unit_price_usd": 220},
    {"category": "amplification", "name": "Four-channel amplifier", "qty": 1, "unit_price_usd": 380},
    {"category": "speakers", "name": "Two-way cabinet", "qty": 2, "unit_price_usd": 240},
    {"category": "cables_wiring", "name": "Speaker cable and balanced interconnects", "qty": 1, "unit_price_usd": 90},
    {"category": "cables_wiring", "name": "Tweeter protection capacitor", "qty": 2, "unit_price_usd": 8},
    {"category": "measurement_calibration", "name": "Measurement microphone", "qty": 1, "unit_price_usd": 75},
    {"category": "acoustic_treatment", "name": "Absorber panel", "qty": 6, "unit_price_usd": 25, "required": false}
  ]
}
```

```json
{
  "status": "pass",
  "verdict": "within_budget",
  "total_cost_usd": 1471.0,
  "budget_delta_usd": -29.0,
  "tweeter_protection_planned": true,
  "categories": {
    "host_dac": {"cost_usd": 280.0},
    "amplification": {"cost_usd": 380.0},
    "speakers": {"cost_usd": 480.0},
    "cables_wiring": {"cost_usd": 106.0},
    "measurement_calibration": {"cost_usd": 75.0},
    "acoustic_treatment": {"cost_usd": 150.0}
  }
}
```

## Audit

`audit_bom_plan(payload)` calculates a result again from its inputs and does not trust what it says about itself. It never
raises: whatever cannot be read is a violation.

| Field | Values |
|---|---|
| `kind` | `signal_chain` or `bom_budget`. Required |
| `inputs` | The payload that was given to the function. Required |
| `result` | The **complete** report it returned. Required |

| Check | It fails for |
|---|---|
| `structure` | Missing or unknown fields, NaN, infinities, values that are not plain JSON, more than 12 levels or 10000 values |
| `read_only` | `applied` or `live_sound_changed` that is missing or not exactly `false`; `0` and `null` fail too |
| `inputs` | Inputs that the function itself would refuse |
| `figures` | A figure that is missing, unknown or different |
| `verdict` | A different status, verdict, check, warning, violation or recommendation |

Once a check cannot be made, the ones after it are `skipped`.

**`ok` means that the result is genuine, not that the plan is good.** An honest report about a bad plan is `ok`; its warnings
and violations are passed on as `warnings`, and `recomputed_status` is the status of the plan itself. The audit cannot know
whether the inputs describe your real hardware.

## Command line

```sh
garage-audio bom chain chain.json
garage-audio bom budget --input budget.json --json
garage-audio bom audit - < plan.json
```

Each command reads one JSON object from a file, named directly or with `--input`, or from standard input with `-`. It
prints a summary, or with `--json` the whole result.

| Action | Needs | Optional |
|---|---|---|
| `chain` | `topology`, `dac`, `amps`, `speakers` | `cables`, `bringup_accessories`, `distance_m`, `f_protect_hz` |
| `budget` | `items`, `budget_usd`, `topology` | `measurement_mic`, `tweeter_protection_cap` |
| `audit` | `kind` (`signal_chain` or `bom_budget`), `inputs` and `result`, or only `plan` with these three in it | |

| Exit status | Meaning |
|---|---|
| 0 | The status is `pass` or `warn` |
| 1 | The status is `fail`, or the file cannot be read or is not JSON |
| 2 | A usage error or a refused value |

**An exit status of 0 is not a permission to switch on.** A missing tweeter capacitor is only a warning, so read the
`warnings`. An audit also exits with 0 for a genuine result with the status `fail`; look at `recomputed_status`.

## From Python

Check a chain and audit the result:

```python
from garage_audio import bom_advisor

amplifier = {'name': 'Stereo amplifier', 'channels': 2, 'rated_watts_8ohm': 50, 'rated_watts_4ohm': 80,
             'min_load_ohm': 4, 'input_sensitivity_vrms': 1.0, 'input_type': 'unbalanced'}
speaker = {'role': 'main', 'nominal_ohm': 8, 'rms_watts': 60, 'sensitivity_db_1w1m': 87}
chain = {
    'topology': '2.0',
    'dac': {'channels': 2, 'output_type': 'unbalanced', 'max_output_vrms': 2.0, 'sample_rate_hz': 48000},
    'amps': [amplifier],
    'speakers': [{**speaker, 'name': 'Left'}, {**speaker, 'name': 'Right'}],
}
report = bom_advisor.validate_signal_chain(chain)
print(report['status'], report['compatible'])       # warn True
for line in report['warnings']:
    print('-', line)                                # - No measurement microphone is stated; ...

audit = bom_advisor.audit_bom_plan({'kind': 'signal_chain', 'inputs': chain, 'result': report})
assert audit['ok'] and audit['recomputed_status'] == 'warn'
```

Unlike the audit, the other two functions raise `BomAdvisorError` for bad input. It has a `code`: `invalid_argument`,
`missing_field` or `unknown_field`.

```python
from garage_audio import bom_advisor

try:
    bom_advisor.evaluate_bom_budget({'topology': '2.0', 'budget_usd': 500, 'itmes': []})
except bom_advisor.BomAdvisorError as error:
    print(bom_advisor.error_payload(error))         # {'code': 'unknown_field', 'message': ...}
```

An unknown field is refused, because it may be a misspelled safety value. So are NaN, infinities, texts and `true` where a
number belongs, and numbers outside the ranges above. `None` counts as not given.

## Limitations

- **Data sheets are taken as stated.** Peak power sold as RMS power, or a flattering sensitivity, makes the result too good.
- Impedance is treated as a plain resistance. Real speakers dip below the nominal value, and a real tweeter shifts the corner
  of its capacitor.
- Speakers in parallel or in series on one channel cannot be described; use [amplifier matching](amp-matching.md).
- The level ignores the room, cable loss, compression and the crest factor of music. The
  [loudness planner](loudness-planner.md) goes further.
- The cable is copper. Copper-clad aluminium has about 60 % more resistance, so take a thicker gauge.
- One cable length and gauge counts for all speakers, one line cable length for all amplifiers, and one capacitor for all
  tweeters.
- USB support, drivers, connectors, fuses, heat and mains load are not checked. The
  [power and grounding advisor](power-grounding-advisor.md) covers the mains side.
- The usual shares of the budget are rules of thumb. A list outside them can be right for you.
- `compatible` and `within_budget` are planning results. They replace neither the manuals nor an electrician.
