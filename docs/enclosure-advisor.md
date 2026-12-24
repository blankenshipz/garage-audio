# Enclosure advisor

The enclosure advisor works out a speaker cabinet from the data sheet of its driver: how large it is, how it is tuned, how
long the port has to be, and how much power it takes before the cone or the air in the port moves too far. It designs one
cabinet, compares several, or checks a finished plan. The code is in `garage_audio/enclosure_advisor.py` (standard library
only). Use it through the [ops MCP tools](#tools), the [command](#command), the
[agent harness operations](#agent-harness-operations) or [from Python](#from-python).

**The safety rule: a ported cabinet always needs a subsonic high-pass filter.** Below its tuning nothing holds the cone,
and it can be destroyed at moderate power. A plan without the filter always fails.

It is advice only: it plays nothing, reads no device, writes nothing and applies nothing. Every result is marked
`"applied": false` and `"live_sound_changed": false`. All numbers are calculated from the values you give.

For the filter and the limiter in front of the driver, see the [limiter advisor](limiter-advisor.md); for the amplifier
and the cable, [amplifier matching](amp-matching.md); for the place of the finished speaker in the room, the
[placement advisor](placement-advisor.md).

## Tools

| Tool | What it does |
|---|---|
| `enclosure_design` | One sealed or ported cabinet |
| `enclosure_compare` | 2 to 6 cabinets side by side, ranked for a goal |
| `enclosure_audit` | Checks a proposed cabinet, or a result of `enclosure_design` |

They are on the [operator MCP server](ops-mcp.md) only, read-only, and work the same in both of its modes. The
[MCP guide](guides/mcp.md#speaker-enclosures-and-port-tuning) lists their arguments.

### Command

| Command | The same as |
|---|---|
| `garage-audio enclosure design` | `enclosure_design` |
| `garage-audio enclosure compare` | `enclosure_compare` |
| `garage-audio enclosure audit` | `enclosure_audit` |

Each reads one JSON object from a file, or from standard input with `-`, and prints a summary, or with `--json` the whole
result. `audit` takes the inputs of a design or its whole JSON result, or an object with only `plan` that holds one.

The exit status is 0 for the verdict `pass` or `warn`, or if `compare` finds a safe candidate; 1 for the verdict `fail`, if no
candidate is safe, or if a file cannot be read or is not JSON; and 2 for a usage error or a refused value. So an unsafe cabinet
exits with 1, unlike the analyses of `garage-audio imaging`, which exit with 0 whatever their verdict.

### Agent harness operations

`enclosure.design`, `enclosure.compare` and `enclosure.audit_plan` are read-only. MCP clients call them through
`garage_operation`, with the name as `operation` and the arguments as `args`. They need an operator session. The
[API contract](../API_CONTRACT.md#enclosure-operations) lists the arguments and results.

## Examples

The results are shortened.

### Design

A 15 inch subwoofer in a ported cabinet, at 100 W. Volume, tuning, port and filter are not stated, so they are worked out:

<!-- example: enclosure_design -->
```json
{"preset": "ported_sub_15in", "alignment": "ported", "input_power_watts": 100}
```

```json
{
  "ok": true,
  "safe": true,
  "applied": false,
  "live_sound_changed": false,
  "design": {
    "verdict": "pass",
    "vb_liters": 147.43,
    "fb_hz": 23.8,
    "f3_hz": 24.83,
    "port": {
      "port_diameter_mm": 125.0,
      "port_count": 1,
      "length_mm": 346.4,
      "end_correction_mm": 91.5,
      "peak_velocity_mps": 14.7697,
      "quiet_power_watts": 132.48
    },
    "subsonic_filter": {"frequency_hz": 19.0, "type": "butterworth_24", "recommended_range_hz": [17.85, 20.23]},
    "excursion": {"xmax_mm": 14.0, "peak_mm": 5.5916, "peak_without_hpf_mm": 24.3738},
    "power": {"max_safe_power_watts": 286.5, "limited_by": "port_velocity"},
    "max_spl_db": 113.57,
    "cabinet": {"width_mm": 538.0, "height_mm": 688.7, "depth_mm": 430.4, "gross_volume_liters": 159.5026},
    "violations": [],
    "warnings": []
  }
}
```

`inputs` in the design has every value that was used, and `defaults_used` names those that you did not state.

### Compare

<!-- example: enclosure_compare -->
```json
{
  "goal": "compact",
  "candidates": [
    {"name": "closed 12", "preset": "sealed_sub_12in"},
    {"name": "ported 15", "preset": "ported_sub_15in"},
    {"name": "overdriven 8", "preset": "garage_two_way_8in", "input_power_watts": 150}
  ]
}
```

The 8 inch cabinet is the smallest, but it is not safe at 150 W, so it comes last:

```json
{
  "ok": true,
  "safe": true,
  "applied": false,
  "live_sound_changed": false,
  "comparison": {
    "best": "closed 12",
    "ranking": ["closed 12", "ported 15", "overdriven 8"],
    "candidates": [
      {
        "name": "closed 12",
        "rank": 1,
        "verdict": "pass",
        "f3_hz": 44.0,
        "vb_liters": 40.86,
        "max_spl_db": 110.45
      },
      {
        "name": "ported 15",
        "rank": 2,
        "verdict": "pass",
        "f3_hz": 24.83,
        "vb_liters": 147.43,
        "max_spl_db": 113.57
      },
      {
        "name": "overdriven 8",
        "rank": 3,
        "verdict": "fail",
        "f3_hz": 39.5,
        "vb_liters": 33.17,
        "max_spl_db": 106.41
      }
    ],
    "recommendations": ["closed 12 is the best safe candidate for compact.", "Do not build as proposed: overdriven 8."]
  }
}
```

### Audit

A plan with a port that is too small, and without a filter:

<!-- example: enclosure_audit -->
```json
{
  "plan": {
    "preset": "ported_sub_15in",
    "alignment": "ported",
    "vb_liters": 150,
    "fb_hz": 24,
    "port": {"port_diameter_mm": 75},
    "input_power_watts": 200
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
      "At 200 W the cone moves 32.2 mm at 7 Hz, below its tuning, above the 14 mm of xmax.",
      "The ported cabinet has no subsonic high-pass filter, and below the tuning nothing holds the cone.",
      "At 200 W the air in the port reaches 66.5 m/s, above 25 m/s: it chuffs loudly and compresses the bass."
    ],
    "warnings": [],
    "recommendations": [
      "Limit the input power to 37.6 W, or use a driver with more excursion.",
      "Set a subsonic high-pass filter of 24 dB per octave at 19.2 Hz.",
      "Use at least 173 cm2 of port area, which needs a longer port, or at most 13.0 W."
    ]
  }
}
```

`ok` only says that the call worked. **`safe` is the answer.**

## Driver

Give a `preset`, a `driver` with the values of the data sheet, or both; a value in `driver` then wins.

| Preset | Usual cabinet | `fs_hz` | `qts` | `vas_liters` | `sd_cm2` | `xmax_mm` | `pe_watts` |
|---|---|---|---|---|---|---|---|
| `mini_workshop_5in` | ported | 70 | 0.4 | 5 | 85 | 4 | 40 |
| `compact_bookshelf_6in` | ported | 50 | 0.38 | 15 | 135 | 5 | 60 |
| `garage_two_way_8in` | ported | 35 | 0.35 | 45 | 215 | 6.5 | 100 |
| `pa_midbass_10in` | ported | 40 | 0.32 | 42 | 350 | 6 | 200 |
| `sealed_sub_12in` | sealed | 28 | 0.45 | 60 | 480 | 14 | 300 |
| `ported_sub_15in` | ported | 22 | 0.35 | 200 | 855 | 14 | 400 |

These are classes of drivers with plausible values, not products. **Use the values of the real driver before you cut wood.**

Without a preset, `driver` needs all six values of the table, `re_ohm` and `sensitivity_db_1w1m`. `xmax_mm` is one way.
`name`, `qes`, `qms` and `le_mh` (voice coil inductance) are optional; without `qes` and `qms`, a `qms` of 5 is assumed.
Values that contradict each other are refused, and a sensitivity that is more than 4 dB from the calculated one gives a
warning.

`qes` must be from 0.1 to 10 and `qms` from 0.2 to 50. **One that is worked out from the other Q values has the same limits.**
A `qms` just above `qts` would mean a motor with almost no force, whose cone and port hardly move at any power, so that an
unsafe cabinet would look safe. With a `qts` of 0.35, for example, a `qms` of 0.36 gives a `qes` of 12.6 and is refused.

`alignment` is `sealed` or `ported`. The default is that of the preset, otherwise `sealed`.

## Sealed cabinets

The air in the cabinet is a spring that adds to that of the driver. It raises the resonance and the Q by the same factor:

```text
alpha = Vas / Vb
fc    = fs  * sqrt(alpha + 1)
Qtc   = Qts * sqrt(alpha + 1)
f3    = fc * sqrt((a + sqrt(a^2 + 4)) / 2)    with a = 1 / Qtc^2 - 2
```

An example: a driver with `fs` 28 Hz, `Qts` 0.45 and `Vas` 60 liters in 20 liters has an `alpha` of 3. Both values double:
`fc` is 56 Hz and `Qtc` is 0.9.

Give `vb_liters`, the net volume, or `target_qtc` (0.5 to 1.2, default 0.707), and the volume follows from it. A `Qtc` at
or below the `Qts` of the driver cannot be reached.

| `alignment_label` | `qtc` | Sound |
|---|---|---|
| `critically_damped` | Below 0.6 | Tight, with the least bass |
| `bessel` | 0.6 to 0.68 | Tight, a little more bass |
| `butterworth` | 0.68 to 0.75 | Flat, and the lowest f3 without a peak |
| `underdamped` | Above 0.75 | Smaller cabinet with a peak in the bass. Above 1 there is a warning |

## Ported cabinets

The air in the port and the air in the cabinet resonate at the tuning `fb_hz`. There the port makes most of the sound and
the cone hardly moves. The bass goes deeper than in a sealed cabinet, but falls by 24 dB per octave below it.

What you do not state is estimated for a flat response:

```text
Vb = 15 * Vas * Qts^2.87
Fb = 0.42 * fs * Qts^-0.9
```

`f3_hz` is read from the calculated response, with cabinet leaks of Q = 7 and before the subsonic filter. A peak of more
than 3 dB gives a warning: the driver, usually one with a high `Qts`, suits a sealed cabinet better.

### Port length and end correction

```text
f = c / (2 * pi) * sqrt(S / (Vb * (L + dL)))    the tuning, with S the area of all ports
L = S * c^2 / ((2 * pi * Fb)^2 * Vb) - dL       the length to build, for each port
dL = 1.464 * r, or 1.70 * r if flared           both ends together
```

Here `c` is 343 m/s, and `r` is the radius of one port. The air just outside both ends moves too, so the port has to be
shorter than the plain formula says. A slot counts as a tube of the same area.

In the design above, 122.7 cm2 in 147.43 liters at 23.8 Hz need 437.9 mm. The end correction of a 125 mm tube is 91.5 mm,
so the port is 346.4 mm long.

| Field in `port` | Meaning |
|---|---|
| `port_diameter_mm` | A tube, 5 to 1000 |
| `port_width_mm`, `port_height_mm` | A slot instead of a tube; both are needed |
| `port_count` | 1 to 8 equal ports, default 1. The length is that of **each** |
| `flared` | Default `false` |
| `port_length_mm` | The length that is really built. Without `fb_hz`, it decides the tuning |

Without `port`, one or two tubes of 50 to 200 mm are chosen that stay quiet and fit.

A port that is longer than the cabinet is deep, shorter than 20 mm or impossible fails. Less free space behind it than its
radius gives a warning. A stated length that misses the stated tuning by more than 5 % gives a warning, and by more than
15 % it fails.

**The length that is built decides the tuning, not `fb_hz`.** With both, the response, the subsonic filter, the excursion and the
port velocity are worked out for the tuning that the length gives. `fb_hz` in the result is still the stated one;
`port.actual_tuning_hz` is the real one, and `port.required_length_mm` is the length for `fb_hz`.

An example: `garage_two_way_8in` in 40 liters, with `fb_hz` 40 and a 75 mm tube of 105.6 mm. The tube really tunes the cabinet to
45.28 Hz. A subsonic filter at 26.1 Hz would just do for 40 Hz, but fails here, because it must be at least 29.4 Hz. Without a
stated filter, a design still uses 0.8 times the **stated** tuning, here 32 Hz, and warns that this is low. Leave out `fb_hz` to
get the filter for the real tuning.

### Port air velocity

| `peak_velocity_mps` | Result |
|---|---|
| Up to 17 m/s | Quiet |
| Above 17 m/s | Warning: the port can chuff |
| Above 25 m/s | Failure: it chuffs loudly and compresses the bass |

The velocity follows from the volume of air that the port moves at `input_power_watts`, over its area. Twice the area
halves it, but needs a port of more than twice the length. A quarter of the power also halves it. `quiet_power_watts` is
the power at 17 m/s. Flaring makes a port quieter in practice, but the limits stay the same.

### Subsonic filter

The tuning is the real one, from `port_length_mm` if that is stated.

| Filter over tuning | Result |
|---|---|
| Missing, or below 0.65 | Failure |
| 0.65 to 0.75 | Warning: low |
| 0.75 to 0.85 | Good. **0.8 is recommended**, and is used if you state none in a design |
| Above 0.85 | Warning: it takes away bass that the cabinet can play |

The filter falls by 24 dB per octave. `subsonic_hpf_type` is `butterworth_24` (default) or `linkwitz_riley_24`. In the
design above, the cone moves 5.6 mm with the filter and 24.4 mm without it, more than its 14 mm of `xmax`.

**The design does not set the filter.** Set it in the DSP before the cabinet gets any power.

## Excursion and power

`input_power_watts` is the power for the excursion and the port, by default a quarter of `pe_watts`. It means the voltage
that gives this power in `re_ohm`.

| Check | Warning | Failure |
|---|---|---|
| `thermal_power` | | Above `pe_watts` |
| `cone_excursion` | | Above `xmax_mm` at any frequency, also below the tuning (ported) or f3 (sealed) |
| `port_velocity` | Above 17 m/s | Above 25 m/s |

**Too much excursion fails at any frequency**, because music has bass below the tuning and below f3 too. A subsonic filter that you
state is counted. An example: `garage_two_way_8in` in a sealed cabinet of 12 liters at 70 W moves 7.2 mm at 28 Hz, far below its f3
of 71 Hz, and fails, although it stays below its 6.5 mm of `xmax` from f3 up. `peak_in_usable_range_mm` has that part alone, and is
only for information.

The peak is searched from 10 to 500 Hz at least. The range goes further down, to 1 Hz at the lowest, for a low filter, tuning or
resonance, and further up for a high resonance. There are more points around sharp peaks.

`max_safe_power_watts` is the lowest of the thermal, excursion and port limits, rounded down, and `limited_by` names it. It
can still give a warning for the port, because the port limit is the one at 25 m/s. `max_spl_db` is the level at 1 m with
this power, far above the bass: `sensitivity + 10 * log10(power)`. `frequency_response` has the level, the excursion and the
largest power for each third-octave band from 20 to 500 Hz, with and without the filter.

## Cabinet

`cabinet` has inside dimensions in mm. They are not cubic, so that the resonances inside do not coincide. The gross volume
is the net one plus the driver and the port, both estimated. Add the volume of braces yourself.

The port is checked against the depth of **this** proposal, not against a cabinet you already have.

## Comparing

Each candidate has the arguments of `enclosure_design` and, optionally, a unique `name`.

| `goal` | First is |
|---|---|
| `deepest_bass` | The lowest `f3_hz` |
| `compact` | The smallest `vb_liters` |
| `max_spl` | The highest `max_spl_db` |
| `balanced` (default) | The highest `balance_score` |

```text
balance_score = max_spl_db / 6 - log2(f3_hz) - log2(vb_liters) / 2
```

One octave deeper therefore counts as much as 6 dB more level or a quarter of the volume. An unsafe candidate is always
ranked behind every safe one. If none is safe, `best` is `null` and `safe` is `false`.

## Auditing

`enclosure_audit` takes the whole result of `enclosure_design`, the `design` in it, its `inputs`, or an object with the same
arguments. Everything is worked out again from the inputs. A verdict in the plan does not count, and stated results that
differ from the calculated ones fail, as does a plan marked as applied.

Nothing is filled in. A plan needs `preset` or `driver`, `alignment`, `vb_liters` and `input_power_watts`, and a ported one
also `fb_hz`, `port` and `subsonic_hpf_hz`. What cannot be read is a violation, not an error, and the other checks are then
`skipped`, which never means passed.

## Verdicts and errors

Every check is `pass`, `warn`, `fail` or `skipped`, and the verdict is the worst one. `safe` is `false` only for `fail`, so
read the `warnings` too. An unsafe cabinet is a result, not an error. These are refused with `invalid_argument`:

| `reason` | Cause |
|---|---|
| None | A value of the wrong type or out of range, a missing driver value, or values that contradict each other |
| `unknown_field` | An unknown name inside `driver`, `port` or a candidate |
| `infeasible` | No cabinet gives this driver the wanted `Qtc`, or the usual volume is out of range |

`true`, NaN and infinite values are never accepted as numbers.

## From Python

```python
from garage_audio import enclosure_advisor

design = enclosure_advisor.design_enclosure('ported_sub_15in', input_power_watts=100)
ranking = enclosure_advisor.compare_enclosures([{'preset': 'sealed_sub_12in'}, {'preset': 'ported_sub_15in'}], 'compact')
report = enclosure_advisor.audit_enclosure_plan(design)
```

Refusals are `EnclosureAdvisorError`, a `ValueError` with a `code`. The audit returns a report instead.

## Limitations

- **A `pass` means that the numbers fit, not that the cabinet is safe at any volume.** Set the filter first, start quietly
  and listen for distress.
- **Measure the finished cabinet.** The impedance of a ported one has its minimum between two peaks at the tuning. Cut the
  port a little long, measure, and shorten it.
- It is a small-signal model. Port compression, the rise of `Re` with heat, the room, the baffle step and filling are not
  counted. At high power, the real excursion and air velocity are usually a little lower than stated.
- Data sheets differ from real drivers, often by 10 % or more, and the values change as a driver is broken in.
- Passive radiators, band-pass and horn cabinets, several drivers in one cabinet, crossovers, bracing and panel vibration
  are not covered.
- **Levels are not a hearing limit.** Long listening at 85 dB and above can damage hearing.
