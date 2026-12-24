# Phase advisor

The phase advisor answers three questions about two channels that play the same sound: do they add up or cancel, does the
filter chain delay some frequencies audibly more than others, and is a measured dip something EQ could touch at all. It
also checks a finished plan. The code is in `garage_audio/phase_advisor.py` (standard library only). There are four ways to
use it:

- **Command:** `garage-audio phase summation`, `group-delay` and `audit`. Each reads one JSON object from a file, or from
  standard input with `-`, and prints a summary, or with `--json` the whole result. The exit status is 1 if the result has `ok`
  `false`, which includes a refused value and a failed audit. A `cancellation` is a result and exits with 0.
- **Ops MCP tools:** `phase_crossover_align`, `phase_group_delay` and `phase_plan_audit`
  ([MCP guide](guides/mcp.md#speaker-coverage-stereo-imaging-and-phase)).
- **Dashboard:** the read-only [`#phase` panel](dashboard.md#phase-polarity--crossover-group-delay).
- **Python:** see [below](#from-python).

It is read-only: it plays nothing, records nothing, opens no file or device, writes nothing and applies nothing. Every
result is marked `"applied": false` and `"live_sound_changed": false`. It calculates from ideal filters and from the
numbers you give it, so a result is a starting point for a measurement, not a replacement for one.

To choose the crossover itself, see the [crossover advisor](crossover-advisor.md); for the measurement afterwards, the
[measurement workflow](measurement-workflow.md).

## Safety rules

- **A null is never boosted.** EQ only cuts: every gain and trim is 0 dB or less. A boost into a cancellation costs
  headroom and the null remains.
- **A delay is never negative.** Every delay is 0 ms or more. To make a channel earlier, the other one is delayed.
- **A bi-amped tweeter always has a high-pass of at least 800 Hz.** A lower corner is refused, not raised. Many tweeters
  need a higher one: see [tweeter protection](crossover-advisor.md#tweeter-protection).

## Summation

`evaluate_polarity_and_summation(payload)` adds channel `a` and channel `b` around a crossover and searches for the best
delay and polarity.

| Field | Values |
|---|---|
| `pair` | `stereo` (a left, b right), `sub_main` (a sub, b main) or `biamp` (a woofer, b tweeter) |
| `crossover_topology` | `LR2`, `LR4`, `BW2`, `BW4` or `none`. Channel a gets the low-pass and b the high-pass. Optional and without effect for `stereo` |
| `crossover_hz` | 20 to 20000 Hz. Needed with a crossover, otherwise an optional reference frequency |
| `delay_ms` | How much **later b arrives than a**, 0 to 200 ms, default 0 |
| `polarity_a`, `polarity_b` | `normal` (default) or `inverted` |
| `level_a_db`, `level_b_db` | Trims from -60 to 0 dB, default 0 |
| `tweeter_hpf_hz` | `biamp` only, 800 to 20000 Hz: the corner of the tweeter high-pass if it is not `crossover_hz` |
| `measured_phase_difference` | A list of 1 to 512 `{freq_hz, phase_deg}`, ascending: phase of b minus phase of a, with the filters, delay and polarity above in place |

If a arrives later than b, `delay_ms` cannot say so. For `stereo`, swap the channels. For the other pairs, give the
[measured phase difference](#the-sub-arrives-late). It replaces the modelled phase within its range; outside it, the
difference from the model at the nearest end is kept.

The levels are relative to two equally loud drivers. Leave out a trim that only matches the sensitivity of two drivers.

### How it is calculated

The sum is complex, so it includes the phase:

```text
sum(f) = gA * pA * LP(f) + gB * pB * HP(f) * exp(-j * 2 * pi * f * delay)
g = 10^(level / 20)        p = 1 for normal, -1 for inverted polarity
```

With `s = j * f / crossover_hz`, the filters are:

| Topology | Low-pass; the high-pass has `s^2` or `s^4` as its numerator |
|---|---|
| `BW2` | `1 / (s^2 + 1.4142 s + 1)` |
| `BW4` | `1 / ((s^2 + 0.7654 s + 1) (s^2 + 1.8478 s + 1))` |
| `LR2` | `1 / (s + 1)^2` |
| `LR4` | `1 / (s^2 + 1.4142 s + 1)^2`: BW2 twice |

High-pass over low-pass is `s^2` or `s^4`. The two bands of a second-order crossover are therefore 180 degrees apart at
**every** frequency, and those of a fourth-order one are in phase. That decides the polarity:

| Topology | Phase between the bands | Normal polarity | One band inverted |
|---|---|---|---|
| `LR2` | 180° | Null at the crossover | **0 dB, flat** |
| `LR4` | 0° (360°) | **0 dB, flat** | Null at the crossover |
| `BW2` | 180° | Null at the crossover | **+3.01 dB at the crossover** |
| `BW4` | 0° (360°) | **+3.01 dB at the crossover** | Null at the crossover |

Bold is the polarity to use, with equal arrival times. A stereo pair with the same signal in both channels sums to +6.02 dB
when aligned. It cancels with one channel inverted, and at the frequency whose half period is the delay.

### The result

The curve runs from two octaves below to two octaves above the crossover. Without `crossover_hz`, the reference is 1000 Hz
for `stereo`, 80 Hz for `sub_main` and 2000 Hz for `biamp`, with a warning.

| Field | Meaning |
|---|---|
| `verdict` | From `null_depth_db`: `aligned` up to 1 dB, `partial_loss` up to 6 dB, `cancellation` above |
| `sum_at_crossover_db` | Level of the sum, relative to one driver alone at full level |
| `null_depth_db` | How far that is below the in-phase sum of the same two channels, 0 or more |
| `summed_ripple_db`, `max_sum_db`, `min_sum_db` | The range of the sum over the curve |
| `phase_difference_deg` | Phase of b minus phase of a at the crossover |
| `recommended` | The best change found: `delay_channel`, `delay_adjust_ms`, `flip_channel`, both polarities and the sum to expect |

`delay_adjust_ms` comes **on top of** the delay that channel already has. The search covers one period of the crossover
frequency, at most 20 ms. It weighs the whole curve and not only the crossover, and a change must be worth at least 0.1 dB.
A total null is reported as -120 dB.

## Group delay

`analyze_group_delay(payload)` calculates the group delay of a filter chain and classifies measured dips. At least one of
`sections` and `measured` is needed.

| Field | Values |
|---|---|
| `sections` | Up to 32 filters, see below |
| `freq_min_hz`, `freq_max_hz`, `points` | The logarithmic grid, default 20, 20000 and 121 (8 to 512 points) |
| `measured` | 8 to 512 points `{freq_hz, magnitude_db, phase_deg}`, or `excess_phase_deg` instead of `phase_deg`, ascending |

Group delay is the negative slope of the phase, `tau_g = -dphi / domega`. It is calculated exactly from the filter
polynomials. In cycles it is `f * tau_g`. With `w = 2 * pi * corner`, its value at 0 Hz is:

| Section | Fields | Group delay at 0 Hz | At an 80 Hz corner |
|---|---|---|---|
| `highpass`, `lowpass` | `topology` `BW2`, `freq_hz` | `1.4142 / w` | 2.813 ms |
| | `LR2` | `2 / w` | 3.979 ms |
| | `BW4` | `2.6131 / w` | 5.199 ms |
| | `LR4` | `2.8284 / w` | 5.627 ms |
| `sealed` | `fc_hz`, `qtc` | `1 / (qtc * w)` | 2.814 ms with `qtc` 0.707 |
| `ported` | `fb_hz`, optional `ql` | `(2.6131 + 1 / ql) / w` | 5.199 ms without `ql` |
| `allpass` | `order` 1, `freq_hz` | `2 / w` | 3.979 ms |
| `allpass` | `order` 2, `freq_hz`, `q` | `2 / (q * w)` | 5.627 ms with `q` 0.7071 |

A high-pass and a low-pass with the same corner have the same group delay. Sections in series add up. The ported box is
Small's model of the lossless B4 alignment; `ql` adds leakage losses.

### Is it audible

```text
threshold = the larger of 1.6 ms and 1000 / f ms
```

That is one cycle in the bass and 1.6 ms from 625 Hz up. It is a simplification: the thresholds published by Blauert and
Laws are about 1 to 3 ms from 500 Hz to 8 kHz, and one to one and a half cycles is a rule of thumb for deep bass.

| `verdict` | Meaning |
|---|---|
| `below_threshold` | Nothing to change |
| `bass_overhang` | Above the threshold below 200 Hz |
| `transient_smear` | Above the threshold from 200 Hz up |
| `bass_overhang_and_transient_smear` | Both |
| `not_evaluated` | Only `measured` was given |

`group_delay` has the values at 0 Hz, the `peak`, the `worst` point against the threshold, the `audible_ranges` and the
`curve`.

### Measured dips

In a **minimum-phase** system the phase follows from the magnitude, through Bode's gain-phase relation:

```text
phase(f0) = (1 / pi) * integral of  d ln|H| / du * ln coth(|u| / 2) du        u = ln(f / f0)
```

What the measured phase has beyond that is excess phase. After a constant delay is removed, the advisor looks at how much
the excess phase turns within each dip of 3 dB or more:

| `classification` | When | What to do |
|---|---|---|
| `minimum_phase` | It turns by at most 45°: a resonance, or a reflection **weaker** than the direct sound | Cut the peaks around it if needed. Do not boost the dip |
| `non_minimum_phase` | It turns by 90° or more, or the phase flips in one step of a dip of at least 12 dB: a reflection **as strong as** the direct sound or stronger | Change placement, delay, polarity or treatment |
| `inconclusive` | In between, or too few points | Measure again with more points and without smoothing |

`minimum_phase` is **not** a permission to boost. The dip of a weak reflection still moves when the microphone does.

## Garage examples

Each result shows only some of the fields.

### Stereo: one speaker is farther away

The right speaker is about 10 cm farther from the workbench, so it arrives 0.3 ms later:

<!-- example: evaluate_polarity_and_summation -->

```json
{"pair": "stereo", "delay_ms": 0.3}
```

```json
{
  "applied": false,
  "live_sound_changed": false,
  "verdict": "partial_loss",
  "reference_hz": 1000.0,
  "sum_at_crossover_db": 1.405,
  "null_depth_db": 4.6156,
  "recommended": {
    "delay_channel": "a",
    "delay_adjust_ms": 0.3,
    "flip_channel": null,
    "sum_at_crossover_db": 6.0206
  }
}
```

Delay the left speaker, which is the earlier one. If two speakers have no bass and no clear centre, look for a swapped
cable first:

<!-- example: evaluate_polarity_and_summation -->

```json
{"pair": "stereo", "polarity_b": "inverted"}
```

```json
{
  "verdict": "cancellation",
  "sum_at_crossover_db": -120.0,
  "recommended": {"flip_channel": "b", "polarity_a": "normal", "polarity_b": "normal", "delay_adjust_ms": 0.0}
}
```

### 2.1: the mains arrive late

The sub stands near the seat and the mains arrive 5 ms later:

<!-- example: evaluate_polarity_and_summation -->

```json
{"pair": "sub_main", "crossover_topology": "LR4", "crossover_hz": 80, "delay_ms": 5}
```

```json
{
  "verdict": "cancellation",
  "sum_at_crossover_db": -10.2004,
  "null_depth_db": 10.2004,
  "phase_difference_deg": -144.0,
  "recommended": {
    "delay_channel": "a",
    "delay_adjust_ms": 5.0,
    "flip_channel": null,
    "sum_at_crossover_db": 0.0,
    "summed_ripple_db": 0.0
  },
  "recommendations": [
    "Add 5 ms of delay to the sub channel.",
    "Expected at 80 Hz: 0.0 dB instead of -10.2 dB. Measure again before keeping the change.",
    "Never fill a cancellation with an EQ boost: it costs headroom and the null remains."
  ]
}
```

### The sub arrives late

More often the sub is the late one, because of its own filters or its place. Then the phase of the main is ahead. This
measurement belongs to a sub that is 3 ms late:

<!-- example: evaluate_polarity_and_summation -->

```json
{
  "pair": "sub_main",
  "crossover_topology": "LR4",
  "crossover_hz": 80,
  "measured_phase_difference": [
    {"freq_hz": 40, "phase_deg": 43.2},
    {"freq_hz": 50, "phase_deg": 54},
    {"freq_hz": 63, "phase_deg": 68.04},
    {"freq_hz": 80, "phase_deg": 86.4},
    {"freq_hz": 100, "phase_deg": 108},
    {"freq_hz": 125, "phase_deg": 135},
    {"freq_hz": 160, "phase_deg": 172.8}
  ]
}
```

```json
{
  "verdict": "partial_loss",
  "null_depth_db": 2.7458,
  "phase_difference_deg": 86.4,
  "recommended": {"delay_channel": "b", "delay_adjust_ms": 2.974, "flip_channel": null, "null_depth_db": 0.0002}
}
```

The mains get the delay. It is not exactly 3 ms because the measurement does not cover the whole curve. For more than one
sub, see the [multi-subwoofer optimizer](multisub-optimizer.md).

### Bi-amp: LR2 with normal polarity

<!-- example: evaluate_polarity_and_summation -->

```json
{"pair": "biamp", "crossover_topology": "LR2", "crossover_hz": 2000}
```

```json
{
  "verdict": "cancellation",
  "null_depth_db": 120.0,
  "phase_difference_deg": 180.0,
  "recommended": {
    "delay_channel": null,
    "flip_channel": "b",
    "polarity_b": "inverted",
    "max_eq_gain_db": 0.0,
    "sum_at_crossover_db": 0.0,
    "summed_ripple_db": 0.0
  }
}
```

Invert the tweeter, or use LR4 with normal polarity. A corner below 800 Hz gives no result at all:

<!-- example: evaluate_polarity_and_summation -->

```json
{"pair": "biamp", "crossover_topology": "LR4", "crossover_hz": 500}
```

```json
{
  "ok": false,
  "applied": false,
  "errors": ["the tweeter high-pass (crossover_hz) must be at least 800 Hz"]
}
```

### A ported sub with a subsonic filter

<!-- example: analyze_group_delay -->

```json
{
  "sections": [
    {"type": "ported", "fb_hz": 30},
    {"type": "highpass", "topology": "BW4", "freq_hz": 25}
  ]
}
```

```json
{
  "verdict": "bass_overhang",
  "group_delay": {
    "dc_group_delay_ms": 30.49874,
    "section_dc_group_delay_ms": [13.863064, 16.635676],
    "audible_ranges": [{"from_hz": 23.77, "to_hz": 31.6979}]
  },
  "warnings": [
    "Group delay is 42.37 ms (1.13 cycles) at 26.6704 Hz, above the threshold of 37.49 ms.",
    "No ql given for a ported section: a lossless B4 alignment is assumed."
  ]
}
```

**Do not remove the subsonic filter to improve this.** It protects the cone below the port tuning. A lower corner has less
group delay near the tuning; the [enclosure advisor](enclosure-advisor.md) checks the excursion.

### A dip at 100 Hz

The reflection of a hard wall arrives 5 ms after the direct sound and is louder than it:

<!-- example: analyze_group_delay -->

```json
{
  "measured": [
    {"freq_hz": 50, "magnitude_db": 4.1, "phase_deg": -51.3},
    {"freq_hz": 58, "magnitude_db": 2.9, "phase_deg": -60.4},
    {"freq_hz": 66, "magnitude_db": 1.3, "phase_deg": -70.0},
    {"freq_hz": 74, "magnitude_db": -0.7, "phase_deg": -81.0},
    {"freq_hz": 82, "magnitude_db": -3.5, "phase_deg": -94.7},
    {"freq_hz": 90, "magnitude_db": -7.3, "phase_deg": -116.1},
    {"freq_hz": 98, "magnitude_db": -11.7, "phase_deg": -162.4},
    {"freq_hz": 106, "magnitude_db": -9.7, "phase_deg": 134.2},
    {"freq_hz": 114, "magnitude_db": -5.2, "phase_deg": 103.8},
    {"freq_hz": 122, "magnitude_db": -2.0, "phase_deg": 87.4},
    {"freq_hz": 130, "magnitude_db": 0.4, "phase_deg": 75.3},
    {"freq_hz": 138, "magnitude_db": 2.2, "phase_deg": 65.1},
    {"freq_hz": 146, "magnitude_db": 3.5, "phase_deg": 55.8},
    {"freq_hz": 154, "magnitude_db": 4.6, "phase_deg": 47.0}
  ]
}
```

```json
{
  "verdict": "not_evaluated",
  "measured_dips": [{"freq_hz": 98.0, "depth_db": 15.8, "classification": "non_minimum_phase"}],
  "recommendations": [
    "98 Hz: this is a cancellation. Change placement, delay, polarity or treatment; EQ cannot repair it."
  ]
}
```

The [placement advisor](placement-advisor.md) shows which wall is at the right distance for such a null.

## Audit

`audit_phase_plan(plan)` calculates everything again from the inputs and does not trust what the plan says about itself. It
never raises: whatever cannot be read is a violation. It accepts:

- a complete report of either function, in which every field must be there and match;
- `{"inputs": {...}}` with any of the report fields as claims, which must match;
- a plan with `summation`, `group_delay` or both, each in one of the shapes above, and optionally `eq`, `applied` and
  `live_sound_changed`.

| It fails for | Limit |
|---|---|
| `applied` or `live_sound_changed` that is not `false` | |
| A gain, trim or EQ band above 0 dB | -60 to 0 dB |
| A negative delay | 0 ms or more |
| A bi-amped tweeter with a high-pass that is missing or too low | 800 Hz or more |
| A cancellation at the crossover | More than 6 dB |
| A verdict, null depth, group delay or other claim that differs from the calculated one | 0.01, plus a millionth of the value |
| Unknown or missing fields, NaN, infinities, `true` as a number | |
| A plan that is too large or nested too deeply | 10 levels, 20000 values |

A cancellation is judged in the `recommended` configuration if the plan has one, otherwise in the inputs. So a complete
report about a bad setup can pass: it is honest, and what it recommends is sound. It does not mean that the present setup is
good; read its `verdict` and the `warnings`. Audible group delay is a warning, not a violation.

This hand-made plan tries to fill the null of the LR2 example with EQ:

<!-- example: audit_phase_plan -->

```json
{
  "applied": false,
  "live_sound_changed": false,
  "summation": {"inputs": {"pair": "biamp", "crossover_topology": "LR2", "crossover_hz": 2000}},
  "eq": [{"freq_hz": 2000, "gain_db": 6, "q": 2}]
}
```

```json
{
  "ok": false,
  "safe": false,
  "applied": false,
  "live_sound_changed": false,
  "violations": [
    "plan.eq[0].gain_db is a boost of 6 dB; only cuts are allowed",
    "plan.summation: cancellation of 120.0 dB at 2000 Hz in the planned configuration",
    "plan.eq[0].gain_db must be from -60 to 0"
  ]
}
```

With the tweeter inverted and a cut instead, it passes:

<!-- example: audit_phase_plan -->

```json
{
  "applied": false,
  "live_sound_changed": false,
  "summation": {
    "inputs": {"pair": "biamp", "crossover_topology": "LR2", "crossover_hz": 2000, "polarity_b": "inverted"},
    "null_depth_db": 0
  },
  "eq": [{"freq_hz": 3000, "gain_db": -3, "q": 2}]
}
```

```json
{"ok": true, "safe": true, "violations": [], "warnings": []}
```

## From Python

```python
from garage_audio import phase_advisor

report = phase_advisor.evaluate_polarity_and_summation(
    {'pair': 'sub_main', 'crossover_topology': 'LR4', 'crossover_hz': 80, 'delay_ms': 5})
if report['ok']:
    print(report['verdict'], report['recommended'])
else:
    print(report['errors'])

assert phase_advisor.audit_phase_plan(report)['safe']
```

No function raises for bad input. The two calculations return `"ok": false` with `errors`. An unknown field is an error,
because it may be a misspelled safety value.

## Limitations

- **The drivers are ideal.** Real ones add their own phase and roll-off. Use `measured_phase_difference` if you can.
- The sum holds for one position. Another seat has other arrival times.
- A delay that is a whole period off looks aligned at the crossover. Compare the arrival times as well.
- A single delay cannot align drivers whose phase differs by more than a delay; the result then has a warning.
- Dips near the ends of a measurement are uncertain, and noise, smoothing and few points blur the classification. Remove
  the time of flight first: the phase must not turn by more than 180 degrees between two points.
- The thresholds for group delay are rules of thumb, not limits of hearing in your garage.
- 800 Hz is the lowest corner accepted, not a safe one for every tweeter. Check the data sheet.
