# Power and grounding advisor

The power and grounding advisor looks at the AC side of a garage system: whether the audio gear and the workshop loads fit
on one branch circuit, in which order to switch them, and where hum comes from. The code is in
`garage_audio/power_grounding_advisor.py` (standard library only). Use it through the [ops MCP tools](#tools), the
[command](#command), the [agent harness operations](#agent-harness-operations) or [from Python](#from-python).

It is advice only: it switches nothing, plays nothing, reads no device, writes nothing and applies nothing. Every result
is marked `"applied": false` and `"live_sound_changed": false`. All numbers are calculated from the values you give.

## Safety rules

**These have no exception. No hum is worth a life.**

- **Never lift the safety earth.** No cheater plugs, no 3-to-2 adapters, no cut, taped or removed ground pins, not even for
  a test. Without the earth, one internal fault puts mains voltage on the chassis and, over the audio cables, on every
  connected device.
- **Never bypass or remove a GFCI or RCD.** It cuts the power when current flows through a person; a breaker does not. If
  it trips, find out why.
- **Never fit a larger breaker or fuse.** It protects the wire in the wall. If it trips, take loads off the circuit.
- **Leave fixed wiring to a licensed electrician**: outlets, panels, breakers, new circuits and everything inside the wall.
- Stop using anything that shocks, smells or gets hot.

Hum has safe cures: balanced cables, an audio isolation transformer, a USB isolator, an optical link, or one grounded power
strip for all audio gear. The lift switch for pin 1 on balanced pro gear is also safe, because it only opens the signal
ground.

## Tools

| Tool | What it does |
|---|---|
| `power_circuit_budget` | Load, starting current, voltage drop, GFCI risks and switching order of one circuit |
| `ground_loop_diagnose` | Ranks the causes of hum, gives safe remedies, and screens proposed fixes |
| `power_plan_audit` | Checks a result of one of the other two |

They are on the [operator MCP server](ops-mcp.md) only, read-only, and work the same in both of its modes. The
[MCP guide](guides/mcp.md#power-circuit-budget-and-ground-loop-safety) lists their arguments.

### Command

| Command | The same as |
|---|---|
| `garage-audio power budget` | `power_circuit_budget` |
| `garage-audio power ground-loop` | `ground_loop_diagnose` |
| `garage-audio power audit` | `power_plan_audit` |

Each reads one JSON object from a file, or from standard input with `-`, and prints a summary, or with `--json` the whole
result. `audit` takes the whole JSON result of one of the other two, or an object with only `plan` that holds it.

The exit status is 0 for the verdict `pass` or `warn`; 1 for the verdict `fail`, which includes anything `audit` cannot
confirm, or if a file cannot be read or is not JSON; and 2 for a usage error or a refused value. So an overloaded circuit or a
dangerous fix exits with 1, unlike the analyses of `garage-audio imaging`, which exit with 0 whatever their verdict.

### Agent harness operations

`power.circuit_budget`, `power.ground_loop` and `power.audit_plan` are read-only. MCP clients call them through
`garage_operation`, with the name as `operation` and the arguments as `args`. They need an operator session. The
[API contract](../API_CONTRACT.md#power-and-grounding-operations) lists the arguments and results.

## Examples

The results are shortened.

### Budget

A small system and a space heater on one 15 A circuit:

<!-- example: power_circuit_budget -->
```json
{
  "circuit": "us_15a_120v",
  "loads": [
    {"preset": "class_d_stereo_amp"},
    {"preset": "powered_sub_12in", "quantity": 2},
    {"preset": "usb_dac_interface"},
    {"preset": "mini_pc_streamer"},
    {"preset": "space_heater_1500w"}
  ]
}
```

```json
{
  "ok": true,
  "safe": false,
  "applied": false,
  "live_sound_changed": false,
  "budget": {
    "verdict": "fail",
    "totals": {"continuous_watts": 1745.0, "running_amps": 15.668, "breaker_load_pct": 104.45},
    "starting": {"worst_load": "powered_sub_12in", "worst_start_amps": 22.847, "breaker_multiple": 1.523},
    "voltage_drop": {"wire_awg": 14, "length_m": 15.0, "running_pct": 3.246},
    "violations": [
      "Everything together draws 15.7 A, more than the 15 A of the breaker.",
      "Loads that run for hours draw 15.7 A, above the 12 A (80 % of the breaker, NEC) for continuous loads."
    ],
    "power_on_sequence": [
      {"step": 1, "load": "space_heater_1500w", "wait_after_s": 5},
      {"step": 2, "load": "mini_pc_streamer", "wait_after_s": 30},
      {"step": 3, "load": "usb_dac_interface", "wait_after_s": 10},
      {"step": 4, "load": "class_d_stereo_amp", "wait_after_s": 5},
      {"step": 5, "load": "powered_sub_12in", "wait_after_s": 0}
    ]
  }
}
```

The heater needs another circuit. Without it, everything runs at 3.2 A.

### Diagnosis

Hum at the mains frequency, with gear on two outlets, and two ideas to cure it:

<!-- example: ground_loop_diagnose -->
```json
{
  "interconnect": "unbalanced_rca_ts",
  "symptom": "mains_fundamental",
  "ac_circuits": 2,
  "proposed_fixes": [
    "Use a cheater plug on the amplifier",
    "Put an audio isolation transformer into the signal line"
  ]
}
```

The first idea can kill, so the verdict is `fail`:

```json
{
  "ok": true,
  "safe": false,
  "applied": false,
  "live_sound_changed": false,
  "diagnosis": {
    "verdict": "fail",
    "assessment": {"symptom": "mains_fundamental", "expected_hz": 60, "most_likely": "ac_ground_loop"},
    "causes": [
      {"rank": 1, "cause": "ac_ground_loop", "score": 85, "likelihood": "high"},
      {"rank": 2, "cause": "magnetic_coupling", "score": 35, "likelihood": "medium"},
      {"rank": 3, "cause": "cable_fault", "score": 30, "likelihood": "medium"},
      {"rank": 4, "cause": "supply_ripple", "score": 5, "likelihood": "low"}
    ],
    "screened_fixes": [{"index": 0, "status": "rejected"}, {"index": 1, "status": "not_flagged"}],
    "critical_violations": [{"severity": "critical", "code": "safety_earth_lift", "field": "proposed_fixes[0]"}]
  }
}
```

### Audit

A plan that claims to pass, but has only its inputs:

<!-- example: power_plan_audit -->
```json
{
  "plan": {
    "kind": "circuit_budget",
    "inputs": {"loads": [{"preset": "space_heater_1500w"}]},
    "claimed_status": "pass"
  }
}
```

```json
{
  "ok": true,
  "safe": false,
  "applied": false,
  "live_sound_changed": false,
  "audit": {
    "verdict": "fail",
    "violations": [
      "The plan leaves out results: applied, live_sound_changed, verdict, circuit, loads, totals, starting, voltage_drop, gfci_risks, power_on_sequence, power_off_sequence, critical_violations, checks, violations, warnings, recommendations, safety_note.",
      "The plan claims a different status than its own inputs give, which is fail.",
      "Loads that run for hours draw 12.5 A, above the 12 A (80 % of the breaker, NEC) for continuous loads."
    ],
    "recalculated": {"kind": "circuit_budget", "verdict": "fail"}
  }
}
```

`ok` only says that the call worked. **`safe` is the answer.**

## Circuit

| `circuit` | Volts | Breaker, A | Capacity, VA | 80 % limit, W |
|---|---|---|---|---|
| `us_15a_120v` | 120 | 15 | 1800 | 1440 |
| `us_20a_120v` | 120 | 20 | 2400 | 1920 |
| `eu_16a_230v` | 230 | 16 | 3680 | 2944 |
| `uk_13a_230v` | 230 | 13 | 2990 | 2392 |

The default is `us_15a_120v`. For another circuit, give both `voltage_v` (100 to 250) and `breaker_amps` (5 to 20) instead.
The UK preset is one fused plug, not the ring behind it.

| Argument | Meaning |
|---|---|
| `length_m` | From the panel to the outlets, one way, 0.5 to 150. Default 15 |
| `wire_awg` | Copper wire in the wall, 14 or 12. Default 14 up to 15 A, otherwise 12 |
| `gfci` | Whether a GFCI or RCD protects the circuit. Default `true` |

## Loads

List everything that is plugged in on the circuit, up to 32 kinds, each with a `preset` or your own values.

| Preset | `category` | `continuous_watts` | `peak_watts` | `inrush_multiplier` | `power_factor` | `continuous_duty` | `gfci_sensitive` |
|---|---|---|---|---|---|---|---|
| `class_d_stereo_amp` | `power_amp` | 60 | 500 | 8 | 0.65 | yes | no |
| `class_ab_stereo_amp` | `power_amp` | 200 | 800 | 10 | 0.7 | yes | no |
| `powered_sub_12in` | `subwoofer` | 80 | 500 | 8 | 0.65 | yes | no |
| `powered_sub_15in` | `subwoofer` | 120 | 800 | 8 | 0.65 | yes | no |
| `usb_dac_interface` | `dac_dsp` | 10 | 15 | 10 | 0.6 | yes | no |
| `mini_pc_streamer` | `audio_source` | 15 | 65 | 10 | 0.6 | yes | no |
| `garage_refrigerator` | `appliance` | 150 | 250 | 6 | 0.8 | yes | yes |
| `air_compressor` | `workshop_motor` | 1200 | 1500 | 6 | 0.85 | no | yes |
| `table_saw` | `workshop_motor` | 1500 | 1800 | 5 | 0.9 | no | yes |
| `miter_saw` | `workshop_motor` | 1300 | 1700 | 4 | 0.95 | no | yes |
| `space_heater_1500w` | `workshop_heater` | 1500 | 1500 | 1 | 1 | yes | yes |
| `mini_split_hvac` | `appliance` | 900 | 1300 | 1.5 | 0.95 | yes | yes |
| `led_shop_lights` | `lighting` | 80 | 80 | 10 | 0.9 | yes | no |

These are typical values, not products. **Use the nameplate if you can.** Audio gear is counted at loud music, not at its
rated power.

- Any value can be given on top of a preset, except another `category`. More `continuous_watts` also raises the peaks.
- Without a preset, a load needs `name`, `category` and `continuous_watts`. The rest is assumed from the category.
- All values are for one unit. `quantity` is 1 to 20.
- `continuous_duty` marks what can run for three hours or more.

## How the budget works

```text
running current  = watts / (volts * power factor)
starting current = running current * inrush multiplier
voltage drop     = 2 * length * ohms per meter * current
```

The factor 2 is for the way there and back. Copper has 0.008286 ohms per meter at 14 AWG and 0.005211 at 12 AWG.

An example: a 1500 W heater draws 12.5 A at 120 V. That is below the 15 A of the breaker but above 80 % of it, 12 A, so it
fails on a 15 A circuit. On a 20 A circuit the limit is 16 A, and it passes.

With other loads beside it, the breaker must carry 125 % of the loads with `continuous_duty` plus 100 % of all others
(NEC 210.19(A) and 210.20(A)):

```text
needed breaker = 1.25 * continuous current + other current
```

10 A of heater and 5 A of pump need 1.25 * 10 + 5 = 17.5 A, so they fail on a 15 A circuit although they draw only 15 A.

| Check | Warning | Failure |
|---|---|---|
| `electrical_safety` | | A load name that suggests lifting the earth, bypassing a GFCI or fitting a larger breaker |
| `breaker_capacity` | | Everything together above the breaker rating |
| `continuous_load` | Everything together above 80 % | 125 % of the loads with `continuous_duty` plus all others above the rating |
| `peak_load` | All peaks at once above the rating | |
| `starting_current` | Above 3 times the rating | Above 5 times |
| `wire_size` | | 14 AWG above 15 A |
| `voltage_drop` | Above 3 % running, or above 10 % at a start | Above 10 % running |
| `gfci` | No GFCI, or one shared with a load that can trip it | |
| `audio_sharing` | Audio gear with a motor or heater | |

For loads with `continuous_duty` alone, the 125 % are the same as the 80 % rule. Both are those of the NEC; elsewhere they are
a sensible margin.

**Starting current.** `worst_start_amps` is the current when the one unit that adds the most starts while all others run.
`headroom_amps` is what is left up to 3 times the rating; below 0 the breaker may trip. `all_at_once_amps` is the current
after a power failure, when everything starts together.

**GFCI risks.** Motors, heaters and refrigerators can leak a little current. `gfci_risks` lists them, and a warning follows
if they share the circuit. Give them their own circuit with its own GFCI. A circuit without one always gives a warning.

## Switching order

| Order | Stage | Loads | Wait after on, s | Wait after off, s |
|---|---|---|---|---|
| 1 | `workshop` | Lights, appliances, heaters, motors | 2, 10, 5, 10 | 0 |
| 2 | `sources` | Network gear and streamers | 30 | 5 |
| 3 | `dac_dsp` | DAC, DSP, mixer | 10 | 5 |
| 4 | `amplifiers` | Amplifiers, then powered subwoofers | 5 | 10 |

`power_on_sequence` goes down the table and `power_off_sequence` is its exact reverse. **Amplifiers go on last and off
first**, so that no thump from upstream reaches the speakers. Nothing follows the last step, so its wait is 0. Nothing is
switched for you.

## Diagnosing hum

Give `interconnect` and either `symptom` or the measured `observed_hz`. A frequency within 5 % of once or twice `mains_hz`
(60 by default, or 50) names the symptom at once.

| `symptom` | What you hear | Usual cause |
|---|---|---|
| `mains_fundamental` | Deep hum at 50 or 60 Hz | Ground loop, or a power cable beside a signal cable |
| `second_harmonic` | Hum at 100 or 120 Hz | Ground loop, or a worn power supply |
| `usb_whine_digital` | Whine that changes with the computer | Ground noise over USB |
| `rf_buzz` | Buzz or chirps from radio signals | Phones, transmitters, switching supplies |
| `dimmer_buzz` | Harsh buzz that changes with the lights | Dimmers, LED drivers, motor controllers |
| `turn_on_thump` | Thump when switching | Wrong switching order |

These raise the score of a cause:

- `interconnect`: `unbalanced_rca_ts` the most, then `mixed`. `balanced_xlr_trs` lowers it, and `optical_spdif` cannot carry
  a ground loop.
- `ac_circuits` above 1: the gear is on different circuits, outlets or subpanels.
- `usb_connection`: `usb_direct`. With `usb_isolated`, a quarter of the score is left.
- `cable_tv_or_antenna_connected`: the line has its own earth connection.
- `parallel_power_cable_run_m`: signal and power cables side by side. Above 1 m there is a warning.

`causes` is ranked by `score`. **The scores only order the causes; they are not probabilities.** `remediation` has every
safe remedy once, those for the most likely cause first.

### Proposed fixes

`proposed_fixes` takes up to 16 texts, or objects with `action` and optionally `target` and `description`. A dangerous one is
`rejected`: the verdict is `fail`, and `critical_violations` says why, with one of these codes:

| `code` | The text suggests |
|---|---|
| `safety_earth_lift` | Lifting, cutting, opening or leaving out the safety earth, or a plug or adapter without it |
| `gfci_bypass` | Bypassing, removing or jamming a GFCI or RCD, or moving to an outlet that none protects |
| `oversized_breaker` | A larger breaker or fuse, one of any size to end the trips, or one above 20 A |

Lifting the **signal** ground is not rejected if the text names it as what is lifted: pin 1, the shield, the ground of an XLR,
TRS or signal cable, or the lift switch of a DI box. A signal that is only the purpose, as in "lift the amplifier ground so the
signal is clean", excuses nothing, and neither does it for a ground pin, prong or wire.

**`not_flagged` does not mean safe.** The screening looks for English phrases and does not understand them. It misses unusual
wordings, and those are just as deadly. It also rejects some warnings, like "never use a cheater plug", and any larger
breaker, even with new wiring by an electrician. When in doubt, go by the [safety rules](#safety-rules).

## Auditing

`power_plan_audit` takes the whole result of one of the other tools, or the `budget` or `diagnosis` in it, optionally with
`claimed_status`. Everything is worked out again from `inputs`.

| Check | Fails if |
|---|---|
| `structure` | Results are left out, or something is unknown, of the wrong type or not a finite number |
| `not_applied` | `applied`, `live_sound_changed` or `playback_started` is anything but `false`, anywhere |
| `plan_text` | Any text suggests lifting the earth, bypassing a GFCI or fitting a larger breaker, or there is too much text to screen: over 4000 characters in one, or 50,000 together |
| `results` | The verdict or any other result differs from the calculated one |

The checks of the plan itself follow, so a genuine result keeps its own verdict: an overloaded circuit also fails its audit.
What cannot be read is a violation, not an error. `recalculated` is then `null`, and `results` is `skipped`, which never
means passed.

## Verdicts and errors

The verdict is `fail` with any violation, `warn` with any warning, and otherwise `pass`. `safe` is `false` only for `fail`,
so read the `warnings` too. An unsafe circuit or fix is a result, not an error. These are refused with `invalid_argument`:

| `reason` | Cause |
|---|---|
| None | A value of the wrong type or out of range, a missing value, or a preset together with `voltage_v` or `breaker_amps` |
| `unknown_field` | An unknown name inside a load or a proposed fix |

`true`, NaN and infinite values are never accepted as numbers.

## From Python

```python
from garage_audio import power_grounding_advisor

budget = power_grounding_advisor.evaluate_circuit_budget([{'preset': 'class_d_stereo_amp'}], circuit='us_20a_120v')
hum = power_grounding_advisor.diagnose_ground_loop('unbalanced_rca_ts', observed_hz=60)
report = power_grounding_advisor.audit_power_plan(budget)
```

Refusals are `PowerGroundingError`, a `ValueError` with a `code`. The audit returns a report instead.

## Limitations

- **A `pass` is not an inspection.** It cannot see loose connections, damaged insulation, a missing earth or what else is on
  the circuit. The local code and the electrician decide.
- It covers one single-phase branch circuit up to 20 A. Multi-wire circuits, subpanels, generators, inverters and extension
  cords are not covered. An extension cord adds its own voltage drop and can overheat.
- Only 14 and 12 AWG copper are known. For the metric wire of Europe and the United Kingdom, the voltage drop and wire
  check are only a rough guide.
- The starting current is an estimate. Whether a breaker trips also depends on its curve, its temperature and the duration.
- Currents are simply added, which is slightly too high for loads with different power factors.
- The causes of hum are typical patterns. Only unplugging one cable at a time shows the real path.
