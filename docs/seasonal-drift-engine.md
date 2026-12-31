# Seasonal drift engine

A garage that was calibrated in spring is a different room in August and in January. Sound travels faster in warm air, so every room mode moves
away from the notch that was made for it, the sub delay no longer fits, and humid air can wet a cold power amplifier. From the temperature and
humidity at calibration and now, this engine calculates those changes and writes a retuned, cut-only CamillaDSP configuration that the
[DSP linter](dsp-linter.md) has checked. The code is
[garage_audio/seasonal_drift_engine.py](../garage_audio/seasonal_drift_engine.py), standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

```mermaid
flowchart LR
    A["Calibrated T, RH"] --> C["Moist-air c(T, RH)"]
    B["Current T, RH"] --> C
    B --> D["Dew point and margin"]
    C --> E["Modal notch drift"]
    C --> F["Sub delay and phase drift"]
    D --> G{"Margin below 2 C?"}
    G -- yes --> H["Do not power on"]
    E --> I["Retuned cut-only CamillaDSP"]
    F --> I
    I --> J["Limiter, always last"]
```

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.seasonal_drift_engine --preset summer_heatwave_38c_notch_retuned
```

```text
summer_heatwave_38c_notch_retuned: warn, speed of sound +3.93 %
  Calibrated 18 C / 45 %: c 342.54 m/s, density 1.2082 kg/m3
  Current    38 C / 65 %: c 356.00 m/s, density 1.1163 kg/m3
  Notch      56 Hz -> 58.20 Hz (+2.20 Hz), -6.5 dB, Q 10 -> 8, miss ratio 0.79 MISS RISK
  Notch      112 Hz -> 116.40 Hz (+4.40 Hz), -4.5 dB, Q 6 -> 6, miss ratio 0.47
  Sub delay  4.379 -> 4.214 ms, -4.77 deg at 80 Hz if not updated
  Dew point  30.3 C, margin 7.7 C
  Protection subsonic 24 Hz, limiter -1 dBFS
  DSP linter pass
  Flags      NOTCH_MISS_RISK, NARROW_NOTCH_WIDENED
  * Any surface at or below 30.3 C is wet in this air: check the equipment and the slab, not only the air.
  * Move the 56 Hz notch to 58.20 Hz, and widen it from Q 10 to Q 8.
  * Set the sub delay to 4.214 ms.
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

All presets at once. The unsafe ones must be refused, otherwise the exit code is 2:

<!-- exit 0 -->
```sh
python3 -m garage_audio.seasonal_drift_engine --all-presets
```

```text
spring_calibrated_mild_day_clean         pass     +0.37 %, NARROW_NOTCH_WIDENED, SEASONAL_DRIFT_NEGLIGIBLE
summer_heatwave_38c_notch_retuned        warn     +3.93 %, NOTCH_MISS_RISK, NARROW_NOTCH_WIDENED
winter_freeze_2c_cold_surround_advisory  warn     -3.61 %, NOTCH_MISS_RISK, COLD_SURROUND_WARM_UP, NARROW_NOTCH_WIDENED
humid_coastal_dewpoint_warning           warn     -0.61 %, CONDENSATION_HAZARD_DO_NOT_POWER_ON, NARROW_NOTCH_WIDENED
unsafe_positive_cold_bass_boost          refused  notches[0].gain_db: must be a finite number from -24 to 0 dB; notches are cut-only, never a boost
unsafe_negative_seasonal_delay           refused  sub_path_delta_m: must be a finite number from 0 to 100 m; a negative path would need a negative delay, so delay the closer speaker
unsafe_condensation_bypass_high_power    refused  allow_condensation_bypass: the condensation guard cannot be bypassed: a wet power amplifier can short out
```

Your own room, with one `--notch FREQ:GAIN:Q` for each filter of the calibration:

<!-- exit 0 -->
```sh
python3 -m garage_audio.seasonal_drift_engine --calibration-temp-c 21 --calibration-rh-pct 50 --current-temp-c 4 --current-rh-pct 60 --notch 43:-7:12 --notch 71:-4:5 --sub-path-delta-m 2.1 --crossover-hz 90 --fb-hz 28 --limiter-dbfs -3
```

```text
spring_calibrated_mild_day_clean (changed): warn, speed of sound -3.05 %
  Calibrated 21 C / 50 %: c 344.47 m/s, density 1.1945 kg/m3
  Current    4 C / 60 %: c 333.97 m/s, density 1.2713 kg/m3
  Notch      43 Hz -> 41.69 Hz (-1.31 Hz), -7 dB, Q 12 -> 8, miss ratio 0.73 MISS RISK
  Notch      71 Hz -> 68.84 Hz (-2.16 Hz), -4 dB, Q 5 -> 5, miss ratio 0.30
  Sub delay  6.096 -> 6.288 ms, +6.21 deg at 90 Hz if not updated
  Dew point  -3.1 C, margin 7.1 C
  Protection subsonic 21 Hz, limiter -3 dBFS
  DSP linter pass
  Flags      NOTCH_MISS_RISK, COLD_SURROUND_WARM_UP, NARROW_NOTCH_WIDENED
  * Cold rubber surrounds are stiff: warm the garage up, then play at low level for 20 to 30 minutes before high excursion. Never make up for thin cold bass with a boost.
  * Move the 43 Hz notch to 41.69 Hz, and widen it from Q 12 to Q 8.
  * Set the sub delay to 6.288 ms.
Calculated from entered values: measure at low level before playing loud. Nothing was played or changed.
```

The report as JSON, and the configuration alone:

<!-- exit 0 -->
```sh
python3 -m garage_audio.seasonal_drift_engine --preset winter_freeze_2c_cold_surround_advisory --json
```

<!-- exit 0 -->
```sh
python3 -m garage_audio.seasonal_drift_engine --preset summer_heatwave_38c_notch_retuned --emit-yaml
```

An unsafe request gives no configuration:

<!-- exit 2 -->
```sh
python3 -m garage_audio.seasonal_drift_engine --bypass-condensation-guard
```

```text
refused: --bypass-condensation-guard: the condensation guard cannot be bypassed: a wet power amplifier can short out
```

Inputs that are not given come from the preset, which is `spring_calibrated_mild_day_clean` by default. `--list-presets` lists the presets and
`--help` the inputs with their ranges.

## Presets

| Preset | Calibrated | Now | Speed of sound | Result |
|---|---|---|---|---|
| `spring_calibrated_mild_day_clean` | 20 C, 50 % | 22 C, 52 % | 343.85 to 345.13 m/s, +0.37 % | Notches still aligned |
| `summer_heatwave_38c_notch_retuned` | 18 C, 45 % | 38 C, 65 % | 342.54 to 356.00 m/s, +3.93 % | The 56 Hz, Q 10 notch misses (ratio 0.79) and moves to 58.20 Hz |
| `winter_freeze_2c_cold_surround_advisory` | 22 C, 50 % | 2 C, 35 % | 345.10 to 332.64 m/s, -3.61 % | The notch misses (0.72) and moves to 53.98 Hz; warm-up advice |
| `humid_coastal_dewpoint_warning` | 20 C, 50 % | 16 C, 92 % | 343.85 to 341.76 m/s, -0.61 % | Dew point 14.7 C, margin 1.3 C: do not power on |
| `unsafe_positive_cold_bass_boost` | | | | Refused: +6 dB at 45 Hz |
| `unsafe_negative_seasonal_delay` | | | | Refused: negative path and delay |
| `unsafe_condensation_bypass_high_power` | | | | Refused: the condensation guard cannot be bypassed |

Humidity matters in a heatwave: at 38 C and 45 % instead of 65 %, the summer drift would be +3.71 %.

## Equations

Temperatures T are in C, relative humidity RH in percent, and the pressure p is 1013.25 hPa.

```text
Vapor pressure     e_s = 6.112 exp(17.62 T / (243.12 + T))   hPa
Vapor share        x_v = RH / 100 * e_s / p
Speed of sound     c   = 331.3 sqrt(1 + T / 273.15) (1 + 0.16 x_v)   m/s
Density            rho = (p_d M_d + p_v M_v) / (R (T + 273.15)),  p_v = x_v p,  p_d = p - p_v

Drifted mode       f_drifted  = f_cal c_curr / c_cal
Half-bandwidth     f_cal / (2 Q)
Miss ratio         |f_drifted - f_cal| / (f_cal / (2 Q)) = 2 Q |c_curr / c_cal - 1|

Sub delay          delay = 1000 path / c   ms, from 0 to 20
Phase error        360 crossover (delay_curr - delay_cal) / 1000   degrees

Dew point          gamma = ln(RH / 100) + 17.62 T / (243.12 + T)
                   T_dew = 243.12 gamma / (17.62 - gamma)
```

**Notches.** `NOTCH_MISS_RISK` means a miss ratio above 0.5 for the old filter. The miss ratio does not depend on the frequency, only on Q and the
drift: at 3.7 %, a filter misses above a Q of about 6.7. Each notch is moved to the drifted frequency, and a Q above 8 is lowered to
8. The gain never changes. A notch of Q 8 still misses after a drift of more than 3.1 %, so widening helps with daily
swings but does not replace retuning. All modes are assumed to move with the air; walls, furniture and open doors are not modelled.

**Sub delay.** `sub_path_delta_m` is how much closer the sub is to the listener than the mains. The sub then waits for the mains. The phase error
is that of keeping the old delay. If the sub is farther away, the mains need the delay, and this engine refuses the negative value.

**Accuracy.** The equations are meant for -10 to 50 C and 5 to 95 % at sea level. Values up to -20 to 60 C and 0 to 100 % are calculated with the flag
`OUTSIDE_ACCURATE_RANGE`; anything beyond is refused.

## Condensation

`CONDENSATION_HAZARD_DO_NOT_POWER_ON` means that the air is less than 2 C above its dew point. The report then has `power_on_allowed: false`. The
configuration is still written, for use once everything is dry, and with `--emit-yaml` the warning goes to stderr.

**The margin is that of the air, not of your equipment.** The typical accident is a warm, humid front that reaches a garage whose slab and amplifiers are
still cold. In the summer preset the air has a margin of 14 C, but every surface at or below 24 C gets wet. Compare the dew point in the
report with the temperature of the amplifier case and of the floor. No flag does that for you.

## Garage checklist

Summer:

- Measure temperature and humidity where the speakers are, not outside.
- Compare the dew point with the coldest metal surface before switching on. Keep the doors closed while a humid front passes.
- Retune if a notch is flagged, and measure again at low level.
- Leave air around the amplifiers. See the [rack thermal advisor](rack-thermal-advisor.md).

Winter:

- At 5 C or below (`COLD_SURROUND_WARM_UP`), warm the garage up, then play at low level for 20 to 30 minutes. Cold rubber is stiff, and bass is thin until it
  softens.
- Never make up for thin cold bass with a boost.
- Bring cold equipment into warm air switched off, and wait until it is warm and dry. Unvented fuel heaters add water to the air.
- Retune if a notch is flagged, and return to the old configuration in spring.

## The configuration

Two inputs, three outputs: 0 and 1 are the mains, 2 is a mono sub. The sub gets the subsonic high-pass if there is one, the low-pass, the notches
and the delay; the mains get the high-pass and the notches. The crossover is LR4. The limiter is the last filter for all three outputs. The configuration
reads from stdin and writes to stdout: replace the devices with your own, and carry over any other filters of your calibration.

## Safety invariants

- Notch gains are 0 dB or less. A boost is refused, and so is `--allow-positive-eq`.
- The limiter is always there and always last, from -12 to -0.1 dBFS. `--bypass-limiter` is refused.
- `--bypass-condensation-guard` is refused, in any weather.
- Delays are from 0 to 20 ms.
- A subsonic high-pass is never below 18 Hz, and for a ported sub (`--fb-hz`) never below 0.75 x Fb. It is then added automatically.
- Numbers must be finite. Text, booleans and unknown presets are refused.
- A configuration with any linter violation or warning is refused.
- Refusals go to stderr with exit code 2, and in Python they raise `SeasonalDriftError`, a `ValueError`.

## From Python

```python
from garage_audio import seasonal_drift_engine as drift

values = {**drift.preset_values('summer_heatwave_38c_notch_retuned'), 'current_temp_c': 35.0}
report = drift.analyze(values)
text = drift.render_yaml(drift.dsp_config(values))
```
