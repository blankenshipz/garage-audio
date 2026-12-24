# Environment advisor

A garage is not a living room: it freezes, it bakes, and it collects dust. The environment advisor answers three questions
about that: how does this climate change the sound, may the equipment be switched on, and what changes between winter and
summer. The code is in `garage_audio/environment_advisor.py` (standard library only). There are four ways to use it, all read-only:

- **Command:** `garage-audio environment air`, `evaluate`, `seasons` and `audit`; see [command line](#command-line).
- **Agent harness:** `environment.compute_air_acoustics`, `environment.evaluate`, `environment.compare_seasons` and
  `environment.audit_plan`. MCP clients call them through `garage_operation` on the Garage Audio MCP server, with the name as
  `operation` and the arguments as `args`. They need an operator session
  ([API contract](../API_CONTRACT.md#environment-operations)).
- **Ops MCP tools:** `environment_drift_analyze`, `environment_endurance_assess` and `environment_plan_audit`
  ([arguments](guides/mcp.md#blind-listening-tests-garage-climate-and-shop-noise)).
- **Python:** see the [examples](#examples).

It is read-only: it plays nothing, opens no file or device and applies nothing. Every result is marked `"applied": false`
and `"live_sound_changed": false`. It calculates from the values you give it and measures nothing.

## Safety rules

- **Trims are cuts only.** Every trim is 0 dB or below. Never boost EQ to make up for cold surrounds, for dull treble or for
  a mode that moved.
- **Never defeat a limiter or a thermal protection.** The trims come on top of them, not instead of them. See the
  [limiter advisor](limiter-advisor.md) and [gain staging](gain-staging.md).
- **Condensation is a lockout.** If the coldest surface is at or below the dew point, or below freezing the frost point,
  `power_on_allowed` is `false`. Leave the equipment off and unplugged until it is warm and dry, inside and outside.
- **Unknown is not safe.** An unknown IP rating counts as an unsealed device.
- **The data sheet comes first** wherever it is stricter.

## Functions

| Function | Answers |
|---|---|
| `compute_air_acoustics` | How far the speed of sound, room modes, port tuning and treble absorption are from a baseline |
| `evaluate_environment` | Whether the equipment may be switched on, and how far to hold it back |
| `compare_seasons` | What changes between two climates, and which presets are worth having |
| `audit_environment_plan` | Whether a result of the other three is genuine and unchanged |

Each takes one dict. The first three refuse bad input with an `EnvironmentAdvisorError`; the [audit](#audit) never raises.

## Input

`None` (`null`) stands for a value that is not known. A text, `true`, NaN, an infinity or a number outside the limits is
refused, and so is an unknown field.

### Air

For `compute_air_acoustics` and `evaluate_environment`:

| Field | Limits | Default |
|---|---|---|
| `ambient_temp_c` | -60 to 80 degrees C | Required |
| `relative_humidity_pct` | 0 to 100 %; above 0 for `evaluate_environment` | Required |
| `baseline_temp_c` | -60 to 80 degrees C | 20 |
| `baseline_humidity_pct` | 0 to 100 % | 50 |
| `pressure_kpa`, the real pressure at your altitude | 30 to 110 kPa | 101.325 |
| `distance_m`, from the speaker to the ears | 0 to 1000 m | 3 |

The baseline is the climate in which you measured and tuned the system.

Only for `compute_air_acoustics` and `compare_seasons`:

| Field | Limits |
|---|---|
| `room_modes_hz` | A list of 1 to 32 frequencies, 1 to 20000 Hz |
| `port_tuning_hz` | 1 to 20000 Hz |

These are frequencies at the baseline, or in the first season.

### Equipment

Only for `evaluate_environment` and `compare_seasons`, all optional:

| Field | Values | If not given |
|---|---|---|
| `equipment_surface_temp_c` | -60 to 80 degrees C | As warm as the air |
| `amp_max_ambient_c` | 25 to 80 degrees C | 40 |
| `amp_min_operating_c` | -60 to 60 degrees C, below `amp_max_ambient_c` | -10 |
| `amp_topology` | `class_ab`, `class_d`, `class_a`, `class_h` | Unknown |
| `enclosure_type` | `sealed`, `ported`, `passive_radiator`, `open_baffle` | Unknown |
| `surround_material` | `rubber`, `butyl`, `santoprene`, `cloth`, `foam` | Counts as rubber |
| `dust_class` | `clean`, `woodshop`, `metalshop`, `auto_bay` | `clean` |
| `equipment_ip_rating` | Like `"IP20"`, `"IP5X"` or `54` | Counts as unsealed |
| `has_fan_or_filter` | `true` or `false` | Unknown |
| `ventilation_clearance_cm` | 0 to 1000 cm | A reminder to check it, if it is hot |
| `duty_hours`, per day | 0 to 24 | Unknown |

For a seasonal comparison, put each climate into `winter` and `summer`, or `baseline` and `current`. Equipment fields,
`baseline_temp_c`, `baseline_humidity_pct`, `pressure_kpa` and `distance_m` may stand beside them and then count for both; a
value inside a season wins. `ambient_temp_c`, `relative_humidity_pct` and `equipment_surface_temp_c` belong inside a season.
`distance_m` must be the same in both.

## Formulas

`T` is in degrees C, `T_K = T + 273.15` in kelvin, `RH` in % and `p` in kPa.

**Water vapour**, the molar concentration in %, from ISO 9613-1:

```text
h = RH * 10^(-6.8346 * (273.16 / T_K)^1.261 + 4.6151) / (p / 101.325)
```

**Speed of sound**, and with it room modes and port tuning:

```text
c = 331.3 * sqrt(1 + T / 273.15) * (1 + 0.0016 * h)
shift % = (c / c_baseline - 1) * 100
shifted frequency = frequency * c / c_baseline
```

An axial mode is at `c / (2 * L)`, and the tuning of a port also follows `c`. The tuning of a sealed cabinet or a passive
radiator does not. Roughly, 10 degrees C move a mode by 1.8 %.

**Density and impedance**, for an ideal gas of dry air and water vapour:

```text
M = 0.0289652 + (0.01801528 - 0.0289652) * h / 100      (kg/mol)
density = 1000 * p * M / (8.314462618 * T_K)            (kg/m3)
impedance = density * c                                 (rayl)
```

**Absorption**, the pure-tone coefficient of ISO 9613-1, at 1, 2, 4, 8 and 16 kHz:

```text
t = T_K / 293.15,  q = p / 101.325
frO = q * (24 + 40400 * h * (0.02 + h) / (0.391 + h))
frN = q * t^-0.5 * (9 + 280 * h * exp(-4.170 * (t^(-1/3) - 1)))
alpha = 8.686 * f^2 * (1.84e-11 / q * t^0.5
        + t^-2.5 * (0.01275 * exp(-2239.1 / T_K) / (frO + f^2 / frO)
                    + 0.1068 * exp(-3352 / T_K) / (frN + f^2 / frN)))      (dB/m)
total = alpha * distance_m                                                  (dB)
```

**Dew point and frost point**, Magnus-Tetens over water and over ice:

```text
g = ln(RH / 100) + 17.62 * T / (243.12 + T)
dew point = 243.12 * g / (17.62 - g)
frost point = 272.62 * g / (22.46 - g)                  (only if the dew point is below 0)
margin = min(air, equipment surface) - the higher of the two
```

Below 0 degrees C frost forms on a surface that is still a little above the dew point, because ice holds less vapour over it
than water does. So `dew_point_margin_c` is then counted from the frost point. `dew_point_c` stays the value over water, and
`frost_point_c` is `null` if the dew point is 0 degrees C or above. `RH` is always over water, also below 0 degrees C, as
weather services and most sensors state it. In very humid freezing air the frost point is above the air temperature itself,
at -10 degrees C from about 91 %. Then the equipment stays off.

## Thresholds

| Check | Warning | Fail: do not switch on |
|---|---|---|
| `air_acoustics` | None; drift is no danger | None |
| `condensation` | Margin below 3 degrees C | Margin 0 or below |
| `cold_surround` | Air or surface below 10 degrees C | Below `amp_min_operating_c`, or below -20 degrees C in any case |
| `thermal_derating` | Above 30 degrees C, or less than 5 below the limit; less than 10 cm clearance above 30 degrees C | Above `amp_max_ambient_c`; less than 5 cm clearance above 30 degrees C |
| `dust_ingress` | Woodshop or auto bay, unsealed; metalshop with IP5X | Metalshop with an unknown rating or one below IP5X |
| `humidity` | Above 80 %, or below 20 % | None |

The `status` is that of the worst check. `ok` is `false` and `power_on_allowed` is `false` if any check fails.

### Cold surrounds

Below 10 degrees C the surrounds are stiff. The trim is a cut that grows per degree, at most 12 dB:

| Surround | Cut per degree below 10 degrees C |
|---|---|
| `rubber`, `butyl`, `santoprene`, unknown | 0.5 dB |
| `cloth` | 0.35 dB |
| `foam` | 0.25 dB |

`warm_up_minutes` is 10 plus 4 per dB of cut, at most 60. Count them from when the garage is above 10 degrees C.

### Heat

The derating factor falls in a straight line from 1 at 30 degrees C to 0 at `amp_max_ambient_c`. For an amplifier rated for
30 degrees C or less it starts to fall 5 degrees below its limit.

```text
factor = (amp_max_ambient_c - T) / (amp_max_ambient_c - 30), from 0 to 1
thermal trim = 10 * log10(factor), not below -20 dB
```

`recommended_trim_db` is the deeper of the cold and the heat trim. They are not added.

### Dust

A device counts as sealed from the first IP digit 5; an `X` was not tested and does not count.

| Place | Unsealed | Sealed (IP5X or better) |
|---|---|---|
| `clean` | Inspect every 90 days | Every 90 days |
| `woodshop`, `auto_bay` | Every 14 days | Every 30 days |
| `metalshop` | Every 7 days, and keep it off | Every 30 days |

Metal dust conducts and can short out a circuit board, so unsealed electronics there are a failure, not a warning.

## Command line

```sh
garage-audio environment air air.json
garage-audio environment evaluate climate.json
garage-audio environment seasons --input seasons.json --json
garage-audio environment audit - < result.json
```

Each command reads one JSON object from a file, named directly or with `--input`, or from standard input with `-`. It
prints a summary, or with `--json` the whole result.

| Action | Needs | Optional |
|---|---|---|
| `air` | `ambient_temp_c`, `relative_humidity_pct` | The other fields of [air](#air) |
| `evaluate` | `ambient_temp_c`, `relative_humidity_pct` | `baseline_temp_c`, `baseline_humidity_pct`, `pressure_kpa`, `distance_m` and the fields of [equipment](#equipment) |
| `seasons` | `winter` and `summer`, or `baseline` and `current`, each an input of `evaluate` | `room_modes_hz`, `port_tuning_hz` and what [both seasons share](#equipment) |
| `audit` | The whole JSON result of any of them, or only `plan` with that result in it | |

For example, `air.json`, `climate.json` and `seasons.json`:

```json
{"ambient_temp_c": 35, "relative_humidity_pct": 60, "room_modes_hz": [28.6, 42.9], "port_tuning_hz": 30}
```

```json
{"ambient_temp_c": 2, "relative_humidity_pct": 85, "equipment_surface_temp_c": -3, "amp_topology": "class_d"}
```

```json
{"winter": {"ambient_temp_c": 2, "relative_humidity_pct": 60},
 "summer": {"ambient_temp_c": 35, "relative_humidity_pct": 50}, "room_modes_hz": [28.6]}
```

The audit takes a result as it is:

```sh
garage-audio environment evaluate climate.json --json | garage-audio environment audit -
```

| Exit status | Meaning |
|---|---|
| 0 | The status is `pass` or `warn` |
| 1 | The status is `fail`, or the file cannot be read or is not JSON |
| 2 | A usage error or a refused value |

The climate in `climate.json` gives 1: the equipment is below the frost point and must stay off. **An audit exits with 0 for any
genuine result**, also for one with the status `fail`; look at `recomputed_status` and `power_on_allowed`.

## Examples

Each example has the input and the parts of the result that matter. Decimals are rounded.

### Drift on a hot day

`compute_air_acoustics`, tuned at 20 degrees C:

<!-- example: compute_air_acoustics -->
```json
{
  "ambient_temp_c": 35,
  "relative_humidity_pct": 40,
  "distance_m": 5,
  "room_modes_hz": [28.6, 57.2],
  "port_tuning_hz": 32
}
```

```json
{
  "applied": false,
  "live_sound_changed": false,
  "status": "pass",
  "current": {"speed_of_sound_mps": 353.14, "air_density_kg_m3": 1.136},
  "baseline": {"speed_of_sound_mps": 343.85, "air_density_kg_m3": 1.199},
  "speed_of_sound_shift_pct": 2.70,
  "room_modes": [
    {"reference_hz": 28.6, "shifted_hz": 29.37},
    {"reference_hz": 57.2, "shifted_hz": 58.75}
  ],
  "port_tuning": {"reference_hz": 32, "shifted_hz": 32.86}
}
```

A narrow cut at 57.2 Hz now sits 1.5 Hz beside its mode. Measure again before you rely on it.

### Cold winter garage

`evaluate_environment`:

<!-- example: evaluate_environment -->
```json
{"ambient_temp_c": 2, "relative_humidity_pct": 60, "surround_material": "rubber"}
```

```json
{
  "status": "warn",
  "power_on_allowed": true,
  "dew_point_c": -4.96,
  "frost_point_c": -4.38,
  "dew_point_margin_c": 6.38,
  "cold_trim_db": -4.0,
  "warm_up_minutes": 26,
  "recommended_trim_db": -4.0,
  "warnings": ["At 2 degrees C the surrounds are stiff."]
}
```

The equipment may run, at least 4 dB below its usual ceiling and without heavy bass until it has warmed up.

### Humid winter morning with cold equipment

The garage was heated to 12 degrees C, but the amplifier is still at 3:

<!-- example: evaluate_environment -->
```json
{"ambient_temp_c": 12, "relative_humidity_pct": 85, "equipment_surface_temp_c": 3}
```

```json
{
  "ok": false,
  "status": "fail",
  "power_on_allowed": false,
  "dew_point_c": 9.55,
  "dew_point_margin_c": -6.55,
  "recommended_trim_db": -3.5,
  "violations": [
    "Condensation: the coldest surface, at 3.0 degrees C, is not above the dew point of 9.6 degrees C. Do not switch the equipment on."
  ]
}
```

This is the condensation lockout. The trim does not make it safe: it is for later, when the equipment is warm and dry.

### Hot summer afternoon

<!-- example: evaluate_environment -->
```json
{
  "ambient_temp_c": 36,
  "relative_humidity_pct": 45,
  "amp_topology": "class_ab",
  "ventilation_clearance_cm": 8,
  "duty_hours": 10
}
```

```json
{
  "status": "warn",
  "power_on_allowed": true,
  "thermal_derating_factor": 0.4,
  "thermal_trim_db": -3.98,
  "recommended_trim_db": -3.98,
  "warnings": [
    "At 36 degrees C the heatsink has 40 % of its thermal headroom.",
    "8 cm of clearance is too little in a hot garage."
  ]
}
```

With less than 5 cm of clearance, or above 40 degrees C, this would be a failure.

### Woodshop

<!-- example: evaluate_environment -->
```json
{
  "ambient_temp_c": 20,
  "relative_humidity_pct": 45,
  "dust_class": "woodshop",
  "equipment_ip_rating": "IP20",
  "has_fan_or_filter": true
}
```

```json
{
  "status": "warn",
  "power_on_allowed": true,
  "electronics_sealed": false,
  "inspection_interval_days": 14,
  "recommended_trim_db": 0,
  "warnings": ["Fine sawdust clogs heatsinks, fans and filters of equipment with IP20."]
}
```

A dust cover is for equipment that is off and cold. Take it off before you switch on.

### Metalshop with unsealed electronics

<!-- example: evaluate_environment -->
```json
{
  "ambient_temp_c": 20,
  "relative_humidity_pct": 45,
  "dust_class": "metalshop",
  "equipment_ip_rating": "IP20"
}
```

```json
{
  "ok": false,
  "status": "fail",
  "power_on_allowed": false,
  "electronics_sealed": false,
  "inspection_interval_days": 7,
  "violations": ["Conductive metal dust can short out equipment with IP20."]
}
```

### Winter against summer

`compare_seasons`. Drift is summer minus winter:

<!-- example: compare_seasons -->
```json
{
  "winter": {"ambient_temp_c": 0, "relative_humidity_pct": 70},
  "summer": {"ambient_temp_c": 34, "relative_humidity_pct": 50},
  "distance_m": 5,
  "room_modes_hz": [28],
  "port_tuning_hz": 32
}
```

```json
{
  "status": "warn",
  "compared": ["winter", "summer"],
  "seasons": {
    "winter": {"status": "warn", "speed_of_sound_mps": 331.52, "recommended_trim_db": -5, "warm_up_minutes": 30},
    "summer": {"status": "warn", "speed_of_sound_mps": 352.79, "recommended_trim_db": -2.22, "warm_up_minutes": 0}
  },
  "speed_of_sound_shift_pct": 6.41,
  "room_modes": [{"reference_hz": 28, "shifted_hz": 29.80}],
  "port_tuning": {"reference_hz": 32, "shifted_hz": 34.05},
  "seasonal_profile": {
    "cut_only_dsp_profile_warranted": true,
    "warm_up_preset_warranted": true,
    "derating_preset_warranted": true,
    "brighter_season": "summer"
  }
}
```

A profile per season is suggested from a drift of 2 %, or if the absorption at any band changes by 0.5 dB over
`distance_m`. `brighter_season` compares the absorption at 8 kHz and is `null` below 0.1 dB. The advice is a cut in the
brighter season, never a boost in the other one. The [measurement workflow](measurement-workflow.md) shows how to measure.

## Audit

`audit_environment_plan` works everything out again from the `inputs` in a result, also after the result went through JSON:

```python
from garage_audio import environment_advisor

report = environment_advisor.evaluate_environment({'ambient_temp_c': 2, 'relative_humidity_pct': 60})
audit = environment_advisor.audit_environment_plan(report)
```

| Check | Fails if |
|---|---|
| `structure` | The result is unreadable, too large, nested too deeply, has NaN or an infinity, or a field is missing or unknown |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false` at any depth |
| `cut_only` | A trim, gain, boost or cut in dB is above 0 |
| `physics` | A figure is not what the inputs give |
| `safety_verdict` | The status or the advice differs, or a risk is hidden |

A failed check makes `ok` `false`. What could not be checked is `skipped`. The audit never raises.

**`ok` means that the result is genuine, not that the garage is safe.** An honest result with the status `fail` passes the
audit with warnings. Look at `recomputed_status` for the climate itself. `power_on_allowed` is `true` only for a genuine
result of `evaluate_environment` without a failed check.

## Errors

`EnvironmentAdvisorError` is a `ValueError` with a `code`: `missing_field`, `unknown_field` or `invalid_argument`.
`error_payload` turns it into a dict with `code` and `message`.

## Limitations

- **Garbage in, garbage out.** Nothing is measured, and the audit cannot tell whether the inputs are what was really there.
- **One moment, not a forecast.** Warm, humid air that comes in through an open door can wet cold equipment minutes later.
- **The trims, the warm-up time and the inspection intervals are cautious rules of thumb,** not data of a manufacturer.
  They do not know your amplifier, your drivers or your level.
- **The inside of a device can be colder than its surface.** Leave more time than a surface thermometer suggests.
- **An IP rating covers dust and water, not solvent vapours,** and a closed rack still has to be cooled.
- **The absorption is that of pure tones in still air.** ISO 9613-1 is stated for -20 to 50 degrees C; outside of that,
  `within_iso_9613_range` is `false`. The change of the drivers themselves with temperature is not in it.
- **Room modes are only scaled.** For where they are, see [room acoustics](room-acoustics.md).
