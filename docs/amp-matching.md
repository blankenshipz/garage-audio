# Amplifier matching

Three agent harness operations answer whether one amplifier channel suits its speakers and its speaker cable: does the
load stay above the amplifier's minimum, is the power too much or too little, how loud does it get, and what does the
cable take away. The code is in `garage_audio/amp_matching.py` (standard library only).

**The safety rule: a load whose minimum impedance is below the amplifier's minimum always fails.** No option changes
that, and the resistance of the cable does not count as protection.

**Switch the amplifier off and disconnect it from the mains before you change any wiring.**

It is advice only: it plays nothing, reads no device, writes nothing and applies nothing. Every result is marked
`"applied": false`. All numbers are calculated from the data sheet values you give.

For the level alone, see the [loudness planner](loudness-planner.md). For the way from the DAC to the amplifier, see
[gain staging](gain-staging.md).

## Operations

| Operation | What it does |
|---|---|
| `amp_match.evaluate` | Load, power, level and cable of one amplifier channel |
| `amp_match.cable_loss` | The cable alone |
| `amp_match.audit` | Checks a proposed system, or a result of `amp_match.evaluate` |

MCP clients call them through `garage_operation`, with the name as `operation` and the arguments as `args`. They need an
operator session. There is no command for them. The [API contract](../API_CONTRACT.md) lists every argument and its range.

Everything is for **one channel** with one cable run that carries the whole load. For a stereo amplifier, use the ratings
per channel, and check each channel.

## Examples

### Evaluate

Two 8 ohm speakers in parallel, 10 m from the amplifier:

<!-- example: amp_match.evaluate -->
```json
{
  "amplifier": {"min_rated_impedance_ohm": 2, "rated_power_8ohm_w": 100, "rated_power_4ohm_w": 180, "damping_factor": 200},
  "speakers": [{"nominal_impedance_ohm": 8, "rms_power_w": 80, "sensitivity_db_1w1m": 88, "count": 2}],
  "wiring": "parallel",
  "cable": {"awg": 16, "length": 10},
  "target_spl_db": 85
}
```

The result, shortened. The system works, but the cable is a little thin:

```json
{
  "applied": false,
  "ok": true,
  "verdict": "warn",
  "load": {"nominal_impedance_ohm": 4.0, "min_impedance_ohm": 3.2, "min_impedance_assumed": true, "overload_severity": "none"},
  "power": {"amp_power_w": 170.521992, "speaker_power_w": 159.984289, "required_peak_power_w": 49.645515},
  "spl": {"peak_spl_db": 102.081973, "max_average_spl_db": 90.081973, "headroom_db": 5.081973},
  "cable": {"resistance_ohm": 0.263468, "power_loss_db": 0.554061, "effective_damping_factor": 13.180943, "recommended_awg": 14},
  "violations": [],
  "warnings": [
    "The cable has 0.263 ohm, 6.6 % of the load, and loses 0.55 dB; the limits are 5 % and 0.5 dB.",
    "The cable resistance changes the frequency response by 0.55 dB."
  ],
  "recommendations": ["Use 14 AWG copper or thicker for this run."]
}
```

### Cable loss

50 feet of 18 AWG to a 4 ohm speaker:

<!-- example: amp_match.cable_loss -->
```json
{"awg": 18, "length": 50, "length_unit": "ft", "load_impedance_ohm": 4}
```

```json
{
  "applied": false,
  "verdict": "warn",
  "cable": {
    "length_m": 15.24,
    "resistance_ohm": 0.638451,
    "power_loss_db": 1.28626,
    "power_loss_pct": 25.634071,
    "effective_damping_factor": 5.567532,
    "response_tilt_db": 1.240263,
    "meets_target": false,
    "recommended_awg": 12,
    "max_length_m": 4.774054
  },
  "recommendations": ["Use 12 AWG copper or thicker for this run."]
}
```

### Audit

The same two speakers on an amplifier that takes no less than 4 ohm:

<!-- example: amp_match.audit -->
```json
{
  "plan": {
    "amplifier": {"min_rated_impedance_ohm": 4, "rated_power_8ohm_w": 100, "rated_power_4ohm_w": 180},
    "speakers": [{"nominal_impedance_ohm": 8, "rms_power_w": 80, "sensitivity_db_1w1m": 88, "count": 2}],
    "wiring": "parallel",
    "cable": {"awg": 12, "length": 10}
  }
}
```

```json
{
  "applied": false,
  "ok": false,
  "verdict": "fail",
  "violations": [
    "The load drops to 3.20 ohm, below the 4 ohm minimum of the amplifier. The amplifier can overheat or shut down."
  ],
  "recommendations": ["Wire the speakers series: that has a minimum of 12.80 ohm."]
}
```

The minimum here is an assumption. See [minimum impedance](#minimum-impedance).

## Load

| `wiring` | Impedance | Two of 8 ohm | Four of 8 ohm |
|---|---|---|---|
| `parallel` (default) | `1 / (1/Z1 + 1/Z2 + ...)` | 4 ohm | 2 ohm |
| `series` | `Z1 + Z2 + ...` | 16 ohm | 32 ohm |
| `series_parallel` | Strings in series, the strings in parallel | Not possible | 8 ohm, with 2 in each string |

`speakers_per_string` (default 2) is only for `series_parallel`. The strings are filled in the order of the list, and
there must be at least two full ones. Speakers of different impedance in one string give a warning, because each changes
the frequency response of the others.

### Minimum impedance

The impedance of a speaker changes with the frequency, and its lowest point decides whether the amplifier is safe. Give
it as `min_impedance_ohm` if the data sheet has it. Otherwise 0.8 times the nominal impedance is assumed, the lowest dip
that IEC 60268-5 allows, and `min_impedance_assumed` is `true`.

A minimum **above** the nominal impedance is refused, because it would hide an overload. So is a `max_impedance_ohm` below the
nominal impedance. The load check never counts more than the nominal impedance of a speaker.

All speakers are taken to have their minimum at the same frequency, which is the worst case. **A single 4 ohm speaker, or
two of 8 ohm in parallel, therefore fail on an amplifier with a minimum of 4 ohm**, unless you state a minimum that is
high enough. If the manufacturer means 4 ohm *nominal* speakers, that is stricter than necessary; ask or look it up, and
do not simply enter a lower minimum for the amplifier.

| `overload_severity` | Minimum of the load |
|---|---|
| `none` | At or above the amplifier's minimum |
| `overload` | Below it |
| `short_circuit` | Below half of it |

## Power

The amplifier needs `min_rated_impedance_ohm` and its power at 8 ohm, at 4 ohm or both. The nominal impedance of the load
and the resistance of the cable decide what it delivers:

| Load | `limited_by` | Power |
|---|---|---|
| Between the two ratings | `rated` | On a straight line between them, on logarithmic scales |
| Above the highest rating | `voltage` | The voltage stays the same: half the power at twice the impedance |
| Below the lowest rating | `current` | The current stays the same: half the power at half the impedance |

An amplifier is never assumed to deliver more current than at its lowest rating. With only an 8 ohm rating, a 4 ohm load
is therefore calculated with 0.5 times that power, not twice. That is the careful value for the level and the headroom.

**For the heat in the speakers, the careful value is the highest one.** Many amplifiers hold their voltage below the lowest
rating and then give more power, not less. Whether a speaker gets too much is therefore judged by the full voltage: twice the
power at half the impedance. An example: an amplifier with only a rating of 100 W at 8 ohm, and a minimum of 4 ohm, drives a 4 ohm
speaker rated for 40 W.

| Used for | Power into 4 ohm | Result |
|---|---|---|
| `available_power_w`, `power_ratio`, level and headroom | 50 W, from the current | 1.25 times the rating |
| The check `amplifier_power` | 200 W, from the voltage | 5 times the rating: **failure** |

So the check can fail although `power_ratio` looks harmless. If the amplifier has a rating for the lower impedance, add it.

In parallel, the speaker with the lower impedance gets more power; in series, the one with the higher. `power.speakers`
lists the power for **each** speaker of an entry. They all follow the same volume control, so the first one at its rating
limits `safe_continuous_power_w` for the whole system. Without `peak_power_w`, twice the continuous rating is assumed.

## Level

```text
level = sensitivity + 10 * log10(power) - 20 * log10(distance_m) + room_gain_db
```

- The sensitivity is that at 1 W and 1 m. One at 2.83 V is converted: `10 * log10(8 / nominal impedance)` is subtracted,
  which is 3 dB for 4 ohm.
- Speakers add up by power: two equal ones with the same power each are 3 dB louder than one.
- The level falls by 6 dB per doubling of the distance. Rooms usually give some of it back; only `room_gain_db` counts it.
- `target_spl_db` is the average level. The peaks are higher by `crest_factor_db` (default 12) and must fit into the
  available power. `headroom_db` is what remains, and is negative if they do not fit.

**Levels are not a hearing limit.** Long listening at 85 dB and above can damage hearing.

## Cable

| Value | Calculation |
|---|---|
| `resistance_ohm` | `resistivity * 2 * length / area`: the current goes there **and back**, `length` is one way |
| Diameter | `0.127 mm * 92^((36 - AWG) / 39)` |
| Resistivity at 20 °C | Copper `1.724e-8` ohm metres, `cca` (copper-clad aluminium) `2.76e-8`, which is 60 % more |
| `power_loss_db` | `20 * log10(1 + cable / load)`: how much quieter the speaker is than without a cable |
| `effective_damping_factor` | `load / (amplifier output impedance + cable)` |
| `response_tilt_db` | The difference in loss between the lowest and the highest impedance of the load |
| `recommended_awg` | The thinnest gauge from 10 to 22 AWG within both targets, or `null` if even 10 AWG is too thin |
| `max_length_m` | The longest run of the given gauge within both targets |

A smaller AWG number is a thicker cable. If the recommended gauge is not sold, take the next smaller number.

The output impedance of the amplifier is `output_impedance_ohm` (`amp_output_impedance_ohm` for `amp_match.cable_loss`),
or `damping_reference_ohm` (default 8) divided by the damping factor. Without either, a damping factor of 100 is assumed.
The highest impedance of a speaker is assumed to be 4 times the nominal one.

The targets are `target_loss_db` (default 0.5 dB) and `target_resistance_pct` (default 5 % of the load). With the
defaults, the 5 % are the stricter one.

## Verdicts

Every check is `pass`, `warn`, `fail` or `skipped`. The verdict is the worst check; `skipped` does not count and never
means passed. `ok` is `false` only for `fail`. A value exactly on a limit is still on the better side.

| Check | Warning | Failure |
|---|---|---|
| `load_impedance` | Different speakers in series | The minimum is below that of the amplifier |
| `amplifier_power`, with the [full voltage](#power) below the lowest rating | A speaker can get more than 1.5 times its continuous rating, or more than its peak rating | More than 4 times its continuous rating |
| | Without a target level: less than half the rating of every speaker, so the amplifier may clip | |
| | The load is below the lowest power rating, but the amplifier allows less | |
| `headroom` | The peaks clip the amplifier or exceed the peak rating of the speakers | The average alone is too much for the amplifier or the speakers |
| `cable` | Over a target, a tilt of more than 0.5 dB, or a damping factor below 10 | Over a target and a loss of more than 3 dB |
| `structure` (audit only) | No cable, no wiring for several speakers, or cable targets looser than the defaults | The plan cannot be read, is marked as applied, or does not match its own inputs |

Without `target_spl_db`, `headroom` is skipped; without `cable`, `cable` is.

## Audit

`amp_match.audit` takes the arguments of `amp_match.evaluate` as `plan`, or a whole result. It calculates everything
again: a verdict in the plan does not count, and a result whose `load`, `power`, `spl` or `cable` was changed fails. It
never raises. What cannot be read is a violation, and the other checks are then `skipped`.

## Errors

An unsafe system is a result with the verdict `fail`, not an error. These are refused:

| Code | Reason |
|---|---|
| `invalid_arguments` | The arguments do not fit the schema: an unknown name, a wrong type, or a number out of range |
| `invalid_request` | A value inside `amplifier`, a speaker or `cable` cannot be used, or values contradict each other |

`true`, NaN and infinite values are never accepted as numbers. A 4 ohm rating above 2.1 times the 8 ohm rating is refused
as a typing error, because no amplifier can do that.

## From Python

```python
from garage_audio import amp_matching

amplifier = {'min_rated_impedance_ohm': 4, 'rated_power_8ohm_w': 100, 'rated_power_4ohm_w': 180}
speaker = {'nominal_impedance_ohm': 8, 'rms_power_w': 100, 'sensitivity_db_1w1m': 88}
load = amp_matching.calculate_speaker_load([speaker, speaker], 'series', amp_min_impedance_ohm=4)
power = amp_matching.match_amplifier_power(amplifier, [speaker], target_spl_db=85)
cable = amp_matching.calculate_cable_loss(14, 5)
system = amp_matching.evaluate_amp_matching(amplifier, [speaker], cable={'awg': 14, 'length': 5}, target_spl_db=85)
report = amp_matching.audit_amp_matching_plan(system)
```

Refusals are `AmpMatchingError`, a `ValueError` with a `code`. The audit returns a report instead.

## Limitations

- **A `pass` means that the numbers fit, not that the wiring is right.** Check the polarity and look for loose strands,
  measure the load with the amplifier off, and start with the volume down. A multimeter shows the DC resistance, which is
  usually a little below the nominal impedance.
- **Whether a cable gets hot is not checked.** Its ampacity and the local rules for cables in walls are up to you.
- Impedance is treated as a plain resistance. Phase angles, which make some speakers harder to drive, passive crossovers
  and 70 V or 100 V lines are not covered.
- A bridged amplifier has its own ratings and usually a higher minimum impedance. Use those, never the ones per channel.
- Ratings on data sheets are often for short bursts or one channel driven. Use the continuous rating with all channels
  driven.
- Connectors and the rise of the resistance with temperature, about 0.4 % per degree, are not counted.
