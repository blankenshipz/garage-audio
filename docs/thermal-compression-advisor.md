# Thermal compression advisor

A woofer turns most of its power into heat, and the heat stays in a few grams of wire. The hot wire has a higher resistance, so the same
amplifier voltage drives less current: the music gets quieter although nobody touched the volume. That is **thermal compression**. Whoever turns
up to get the level back heats the coil further, until its glue fails. This advisor calculates how hot the coil gets, what that costs in level,
how it shifts the Q of the driver, and which cut lets you play on safely. The code is in `garage_audio/thermal_compression_advisor.py` (standard
library only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it opens no file or device, does not use the network, plays nothing, writes nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**It is a calculation from the values you type in, not a measurement.** Read the [model and physics limits](#model--physics-limits) too.

## When to use it

| Where | What you hear or plan | What to look at |
|---|---|---|
| Summer, an unconditioned garage at +40 °C, a 12 inch subwoofer with EDM all afternoon | The bass is loud at first and tired after half an hour | The [WARN example](#a-subwoofer-at-40-c-warn) |
| Summer, small bookshelf speakers at +40 °C that have to fill the garage | They fade, and somebody turns them up | The [FAIL example](#a-bookshelf-speaker-pushed-at-40-c-fail) |
| Summer, +45 °C behind a closed metal door, a subwoofer driven far too hard | A smell of hot glue | [`unconditioned_45c_sub_runaway`](#presets) |
| Winter, a cold garage at -5 °C, bookshelf speakers with acoustic rock | Whether the cold is a problem or a reserve | The [PASS example](#a-bookshelf-speaker-at--5-c-pass) |
| Winter, -5 °C, the subwoofer of the summer party | Whether it may play louder now | [Summer and winter](#summer-and-winter) |

Other pages look at the same system from another side:

- The [driver excursion advisor](driver-excursion-advisor.md) covers what the cone can take. It also has a simple thermal check, with a fixed rise at
  the rated power. This page adds the feedback between heat and resistance, the time and the material of the former. The two can differ.
- The [limiter advisor](limiter-advisor.md) calculates limits from amplifier and driver, and [gain staging](gain-staging.md) sets the levels before it.
- The [rack thermal advisor](rack-thermal-advisor.md) covers the heat of the amplifiers, and the [environment advisor](environment-advisor.md) the
  climate of the garage.

## Quickstart

Run every command from the root of the checkout. The outputs on this page are complete and unchanged, except for the [JSON](#json), which is an excerpt.

### A bookshelf speaker at -5 °C: PASS

A small woofer with acoustic rock, 200 W peaks and a crest factor of 12 dB, for two hours in a cold garage:

```sh
python3 -m garage_audio.thermal_compression_advisor --preset winter_garage_bookshelf_rock; echo "exit $?"
```

```text
Thermal compression: PASS (winter_garage_bookshelf_rock)
  Driver             5.6 ohm copper, nomex_til former, 60 W rated
  Drive              200 W peak, 12 dB crest, trim 0 dB, 8.4 V RMS
  Session            120 min at -5 C
  Coil               19.1 C at the end, 19.1 C steady, limit 170 C
  Resistance         5.05 ohm at the start, 5.58 ohm hot (0.996 of 20 C)
  Power in the coil  12.6 W at 20 C, 12.7 W hot
  Compression        -0.02 dB of power, up to -0.03 dB of SPL (0.87 dB since the start)
  SPL at 1 m         average 97.0 -> 97.0 dB, peak 109.0 -> 109.0 dB
  Q                  Qes 0.450 -> 0.448, Qts 0.404 -> 0.403
  Safe drive         60.0 W average, 950.9 W peak, limited by rated_power; derating 0.00 dB
  Minutes    coil C   power W   loss dB
  0            -5.0      14.0     -0.45
  5             8.1      13.2     -0.21
  15           16.8      12.8     -0.06
  30           18.8      12.7     -0.02
  60           19.1      12.7     -0.02
  120          19.1      12.7     -0.02
Checks:
  [PASS] COIL_TEMPERATURE_OK: After 120 min the coil is at 19.1 C, 150.9 C below the 170 C of the nomex_til former; it ends at 19.1 C.
  [PASS] COMPRESSION_OK: The hot coil costs -0.02 dB of power and up to -0.03 dB of SPL.
  [PASS] POWER_OK: The coil takes 12.6 W at 20 C and 12.7 W hot, of 60 W rated.
  [PASS] Q_DRIFT: Qts moves from 0.404 to 0.403 (-0.3 %), and Qtc of a sealed box by the same factor: -0.03 dB at the resonance against the level above it. This is for information.
  [PASS] LIMITS_OK: Trim and EQ only cut, the limiter at -1 dBFS and the session of 120 min are within the safe bounds.
Assumptions:
  - Coil and magnet are one lump with one time constant. A real coil heats within seconds on top of a magnet that takes an hour, so short bursts can be hotter than calculated here.
  - The impedance is taken as the DC resistance, which is the worst case. Near the resonance it is higher and the coil takes less power.
  - The thermal resistance is constant. Cooling by the moving cone and a hot room are not calculated.
  - The force factor Bl is constant. A hot ferrite or neodymium magnet loses some of it, and the SPL with it.
  - The former classes are typical temperature limits. The data sheet of the driver comes first.
CamillaDSP snippet for playing without an end (cut-only, not applied):
  filters:
    thermal_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0]  # the outputs that play this driver
      names: [thermal_limiter]
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a speaker smells hot or fades, turn it down and let it cool. Check any snippet before you load it.
exit 0
```

- **Drive** is the peak power with the crest factor and trim. **V RMS** is the voltage that follows and stays the same for the whole session.
- **Coil** is the temperature at the end of the session, and **steady** where it would end without a time limit.
- **Compression** counts from 20 °C, where the data sheet applies. A coil below 20 °C has a small gain, so the loss is negative. What you hear during the
  session is the loss **since the start**.
- **Safe drive** holds for any length of session. **derating** is the cut that is still missing.
- **The snippet** has a trim only if one is needed.

### A subwoofer at +40 °C: WARN

A 12 inch subwoofer with compressed EDM for three hours in an unconditioned garage in summer:

```sh
python3 -m garage_audio.thermal_compression_advisor --preset summer_garage_40c_sub_edm; echo "exit $?"
```

```text
Thermal compression: WARN (summer_garage_40c_sub_edm)
  Driver             3.6 ohm copper, kapton_polyimide former, 500 W rated
  Drive              3500 W peak, 9 dB crest, trim 0 dB, 39.8 V RMS
  Session            180 min at 40 C
  Coil               186.5 C at the end, 186.5 C steady, limit 200 C
  Resistance         3.88 ohm at the start, 5.96 ohm hot (1.654 of 20 C)
  Power in the coil  440.6 W at 20 C, 266.3 W hot
  Compression        2.19 dB of power, up to 4.37 dB of SPL (3.72 dB since the start)
  SPL at 1 m         average 114.4 -> 110.1 dB, peak 123.4 -> 119.1 dB
  Q                  Qes 0.500 -> 0.827, Qts 0.462 -> 0.727
  Safe drive         414.2 W average, 3290.2 W peak, limited by former_temperature; derating -0.27 dB
  Minutes    coil C   power W   loss dB
  0            40.0     408.5      0.33
  5            85.6     350.3      1.00
  15          136.9     301.9      1.64
  30          168.8     278.0      2.00
  60          184.2     267.8      2.16
  120         186.5     266.4      2.19
  180         186.5     266.3      2.19
Checks:
  [WARN] COIL_NEAR_LIMIT: After 180 min the coil is at 186.5 C, 13.5 C below the 200 C of the kapton_polyimide former; it ends at 186.5 C.
  [PASS] COMPRESSION_OK: The hot coil costs 2.19 dB of power and up to 4.37 dB of SPL.
  [PASS] POWER_OK: The coil takes 440.6 W at 20 C and 266.3 W hot, of 500 W rated.
  [PASS] Q_DRIFT: Qts moves from 0.462 to 0.727 (+57.5 %), and Qtc of a sealed box by the same factor: +3.95 dB at the resonance against the level above it. This is for information.
  [PASS] LIMITS_OK: Trim and EQ only cut, the limiter at -1 dBFS and the session of 180 min are within the safe bounds.
Recommendations:
  - Set the trim to -0.3 dB (now 0 dB) and the limiter to -1.3 dBFS. That is at most 414.2 W average and 3290.2 W peak at 9 dB crest.
Assumptions:
  - Coil and magnet are one lump with one time constant. A real coil heats within seconds on top of a magnet that takes an hour, so short bursts can be hotter than calculated here.
  - The impedance is taken as the DC resistance, which is the worst case. Near the resonance it is higher and the coil takes less power.
  - The thermal resistance is constant. Cooling by the moving cone and a hot room are not calculated.
  - The force factor Bl is constant. A hot ferrite or neodymium magnet loses some of it, and the SPL with it.
  - The former classes are typical temperature limits. The data sheet of the driver comes first.
CamillaDSP snippet for playing without an end (cut-only, not applied):
  filters:
    thermal_trim:
      type: Gain
      parameters:
        gain: -0.3
        scale: dB
    thermal_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.3
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0]  # the outputs that play this driver
      names: [thermal_trim, thermal_limiter]
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a speaker smells hot or fades, turn it down and let it cool. Check any snippet before you load it.
exit 0
```

Two thirds of the heating is done within 15 minutes, and after an hour the subwoofer is 3.7 dB quieter than at the start. The average of 440.6 W at 20 °C is below the rated
500 W, and still the coil comes within 13.5 °C of the limit of its former. **The rating alone does not protect a driver in a hot garage.**

### A bookshelf speaker pushed at +40 °C: FAIL

A small woofer with a paper former, driven with 500 W peaks:

```sh
python3 -m garage_audio.thermal_compression_advisor --preset summer_40c_paper_bookshelf_pushed; echo "exit $?"
```

```text
Thermal compression: FAIL (summer_40c_paper_bookshelf_pushed)
  Driver             5.6 ohm ccaw, paper_kraft former, 50 W rated
  Drive              500 W peak, 9 dB crest, trim 0 dB, 18.8 V RMS
  Session            120 min at 40 C
  Coil               134.7 C at the end, 134.7 C steady, limit 130 C
  Resistance         6.05 ohm at the start, 8.19 ohm hot (1.462 of 20 C)
  Power in the coil  62.9 W at 20 C, 43.0 W hot
  Compression        1.65 dB of power, up to 3.30 dB of SPL (2.63 dB since the start)
  SPL at 1 m         average 104.0 -> 100.7 dB, peak 113.0 -> 109.7 dB
  Q                  Qes 0.500 -> 0.731, Qts 0.438 -> 0.605
  Safe drive         43.3 W average, 343.8 W peak, limited by former_temperature; derating -1.63 dB
  Minutes    coil C   power W   loss dB
  0            40.0      58.3      0.34
  5            97.7      47.9      1.18
  15          128.7      43.8      1.58
  30          134.3      43.1      1.65
  60          134.7      43.0      1.65
  120         134.7      43.0      1.65
Checks:
  [FAIL] COIL_OVER_LIMIT: After 120 min the coil is at 134.7 C, 4.7 C above the 130 C of the paper_kraft former; it ends at 134.7 C.
  [PASS] COMPRESSION_OK: The hot coil costs 1.65 dB of power and up to 3.30 dB of SPL.
  [WARN] POWER_OVER_RATING: The coil takes 62.9 W at 20 C and 43.0 W hot, of 50 W rated.
  [PASS] Q_DRIFT: Qts moves from 0.438 to 0.605 (+38.2 %), and Qtc of a sealed box by the same factor: +2.81 dB at the resonance against the level above it. This is for information.
  [PASS] LIMITS_OK: Trim and EQ only cut, the limiter at -1 dBFS and the session of 120 min are within the safe bounds.
Recommendations:
  - Set the trim to -1.7 dB (now 0 dB) and the limiter to -2.7 dBFS. That is at most 43.3 W average and 343.8 W peak at 9 dB crest.
Assumptions:
  - Coil and magnet are one lump with one time constant. A real coil heats within seconds on top of a magnet that takes an hour, so short bursts can be hotter than calculated here.
  - The impedance is taken as the DC resistance, which is the worst case. Near the resonance it is higher and the coil takes less power.
  - The thermal resistance is constant. Cooling by the moving cone and a hot room are not calculated.
  - The force factor Bl is constant. A hot ferrite or neodymium magnet loses some of it, and the SPL with it.
  - The former classes are typical temperature limits. The data sheet of the driver comes first.
CamillaDSP snippet for playing without an end (cut-only, not applied):
  filters:
    thermal_trim:
      type: Gain
      parameters:
        gain: -1.7
        scale: dB
    thermal_limiter:
      type: Limiter
      parameters:
        clip_limit: -2.7
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0]  # the outputs that play this driver
      names: [thermal_trim, thermal_limiter]
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a speaker smells hot or fades, turn it down and let it cool. Check any snippet before you load it.
exit 1
```

Hot, the coil takes only 43.0 W, less than its rated 50 W, and is still too hot for paper. A look at the power alone would have missed it.

### The same speaker with the recommended trim: PASS

Every other option replaces a value of the preset. This checks the trim from the report above:

```sh
python3 -m garage_audio.thermal_compression_advisor --preset summer_40c_paper_bookshelf_pushed --trim-db -1.7; echo "exit $?"
```

```text
Thermal compression: PASS (summer_40c_paper_bookshelf_pushed)
  Driver             5.6 ohm ccaw, paper_kraft former, 50 W rated
  Drive              500 W peak, 9 dB crest, trim -1.7 dB, 15.4 V RMS
  Session            120 min at 40 C
  Coil               108.9 C at the end, 108.9 C steady, limit 130 C
  Resistance         6.05 ohm at the start, 7.61 ohm hot (1.358 of 20 C)
  Power in the coil  42.6 W at 20 C, 31.3 W hot
  Compression        1.33 dB of power, up to 2.66 dB of SPL (1.99 dB since the start)
  SPL at 1 m         average 102.3 -> 99.6 dB, peak 111.3 -> 108.6 dB
  Q                  Qes 0.500 -> 0.679, Qts 0.438 -> 0.569
  Safe drive         43.3 W average, 343.8 W peak, limited by former_temperature; derating 0.00 dB
  Minutes    coil C   power W   loss dB
  0            40.0      39.4      0.34
  5            80.4      34.2      0.95
  15          103.9      31.8      1.26
  30          108.5      31.4      1.33
  60          108.9      31.3      1.33
  120         108.9      31.3      1.33
Checks:
  [PASS] COIL_TEMPERATURE_OK: After 120 min the coil is at 108.9 C, 21.1 C below the 130 C of the paper_kraft former; it ends at 108.9 C.
  [PASS] COMPRESSION_OK: The hot coil costs 1.33 dB of power and up to 2.66 dB of SPL.
  [PASS] POWER_OK: The coil takes 42.6 W at 20 C and 31.3 W hot, of 50 W rated.
  [PASS] Q_DRIFT: Qts moves from 0.438 to 0.569 (+30.0 %), and Qtc of a sealed box by the same factor: +2.28 dB at the resonance against the level above it. This is for information.
  [PASS] LIMITS_OK: Trim and EQ only cut, the limiter at -1 dBFS and the session of 120 min are within the safe bounds.
Assumptions:
  - Coil and magnet are one lump with one time constant. A real coil heats within seconds on top of a magnet that takes an hour, so short bursts can be hotter than calculated here.
  - The impedance is taken as the DC resistance, which is the worst case. Near the resonance it is higher and the coil takes less power.
  - The thermal resistance is constant. Cooling by the moving cone and a hot room are not calculated.
  - The force factor Bl is constant. A hot ferrite or neodymium magnet loses some of it, and the SPL with it.
  - The former classes are typical temperature limits. The data sheet of the driver comes first.
CamillaDSP snippet for playing without an end (cut-only, not applied):
  filters:
    thermal_trim:
      type: Gain
      parameters:
        gain: -1.7
        scale: dB
    thermal_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0]  # the outputs that play this driver
      names: [thermal_trim, thermal_limiter]
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a speaker smells hot or fades, turn it down and let it cool. Check any snippet before you load it.
exit 0
```

The cut costs 1.7 dB at the input, but the cooler coil gives part of it back: the hot average falls from 100.7 to 99.6 dB.

Check a recommendation with `--trim-db` only, and take the snippet from the first report, as only that one has the lower limiter. `--limiter-dbfs` does not change the calculated heat, because `--peak-drive-w` is by definition the power of
a signal that [just reaches the limiter](#the-limiter-does-not-cool-the-trim-does).

### Your own driver

Without a preset, all values of the driver and the drive are given as options. This is a 10 inch woofer with a CCAW coil at 30 °C:

```sh
python3 -m garage_audio.thermal_compression_advisor --re-cold-ohm 5.2 --aes-power-w 250 --peak-drive-w 1200 --sensitivity-db-1w1m 89 --thermal-resistance-c-per-w 0.9 --thermal-time-constant-s 900 --qes-cold 0.45 --qms 5 --wire-material ccaw --former-class kapton_polyimide --ambient-temp-c 30 --session-minutes 180; echo "exit $?"
```

```text
Thermal compression: PASS
  Driver             5.2 ohm ccaw, kapton_polyimide former, 250 W rated
  Drive              1200 W peak, 9 dB crest, trim 0 dB, 28.0 V RMS
  Session            180 min at 30 C
  Coil               125.4 C at the end, 125.4 C steady, limit 200 C
  Resistance         5.41 ohm at the start, 7.41 ohm hot (1.425 of 20 C)
  Power in the coil  151.1 W at 20 C, 106.0 W hot
  Compression        1.54 dB of power, up to 3.08 dB of SPL (2.73 dB since the start)
  SPL at 1 m         average 110.8 -> 107.7 dB, peak 119.8 -> 116.7 dB
  Q                  Qes 0.450 -> 0.641, Qts 0.413 -> 0.568
  Safe drive         250.0 W average, 1985.8 W peak, limited by rated_power; derating 0.00 dB
  Minutes    coil C   power W   loss dB
  0            30.0     145.2      0.17
  5            64.5     128.1      0.72
  15           99.9     114.3      1.21
  30          118.3     108.2      1.45
  60          124.9     106.2      1.53
  120         125.4     106.0      1.54
  180         125.4     106.0      1.54
Checks:
  [PASS] COIL_TEMPERATURE_OK: After 180 min the coil is at 125.4 C, 74.6 C below the 200 C of the kapton_polyimide former; it ends at 125.4 C.
  [PASS] COMPRESSION_OK: The hot coil costs 1.54 dB of power and up to 3.08 dB of SPL.
  [PASS] POWER_OK: The coil takes 151.1 W at 20 C and 106.0 W hot, of 250 W rated.
  [PASS] Q_DRIFT: Qts moves from 0.413 to 0.568 (+37.7 %), and Qtc of a sealed box by the same factor: +2.78 dB at the resonance against the level above it. This is for information.
  [PASS] LIMITS_OK: Trim and EQ only cut, the limiter at -1 dBFS and the session of 180 min are within the safe bounds.
Assumptions:
  - Coil and magnet are one lump with one time constant. A real coil heats within seconds on top of a magnet that takes an hour, so short bursts can be hotter than calculated here.
  - The impedance is taken as the DC resistance, which is the worst case. Near the resonance it is higher and the coil takes less power.
  - The thermal resistance is constant. Cooling by the moving cone and a hot room are not calculated.
  - The force factor Bl is constant. A hot ferrite or neodymium magnet loses some of it, and the SPL with it.
  - The former classes are typical temperature limits. The data sheet of the driver comes first.
CamillaDSP snippet for playing without an end (cut-only, not applied):
  filters:
    thermal_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0]  # the outputs that play this driver
      names: [thermal_limiter]
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a speaker smells hot or fades, turn it down and let it cool. Check any snippet before you load it.
exit 0
```

If the data sheet has no thermal resistance, see [where the values come from](#where-the-values-come-from).

### JSON

`--json` prints the whole [report](#report). This shows its key figures:

```sh
python3 -m garage_audio.thermal_compression_advisor --preset summer_40c_paper_bookshelf_pushed --json | python3 -c 'import json, sys; report = json.load(sys.stdin); pick = lambda part, *names: {name: report[part][name] for name in names}; print(json.dumps({**{key: report[key] for key in ("status", "applied", "live_sound_changed")}, "temperature": pick("temperature", "t_vc_c", "t_ss_c", "former_max_c", "margin_c"), "compression": report["compression"], "safe_drive": pick("safe_drive", "p_safe_avg_w", "limited_by", "derating_db", "recommended_trim_db", "recommended_limiter_dbfs"), "violations": report["violations"], "warnings": report["warnings"]}, indent=2))'
```

```json
{
  "status": "FAIL",
  "applied": false,
  "live_sound_changed": false,
  "temperature": {
    "t_vc_c": 134.704107,
    "t_ss_c": 134.704107,
    "former_max_c": 130.0,
    "margin_c": -4.704107
  },
  "compression": {
    "compression_db": 1.650239,
    "worst_case_spl_loss_db": 3.300477,
    "ambient_compression_db": 1.313589,
    "net_spl_loss_db": 2.627178,
    "steady_compression_db": 1.650239
  },
  "safe_drive": {
    "p_safe_avg_w": 43.283891,
    "limited_by": "former_temperature",
    "derating_db": -1.626437,
    "recommended_trim_db": -1.7,
    "recommended_limiter_dbfs": -2.7
  },
  "violations": [
    "After 120 min the coil is at 134.7 C, 4.7 C above the 130 C of the paper_kraft former; it ends at 134.7 C."
  ],
  "warnings": [
    "The coil takes 62.9 W at 20 C and 43.0 W hot, of 50 W rated."
  ]
}
```

### A refused value

```sh
python3 -m garage_audio.thermal_compression_advisor --preset mild_shop_20c_rock --trim-db 2; echo "exit $?"
```

```text
error: trim_db: must be a finite number from -60 to 0 dB
exit 2
```

With `--json`, the refusal is also printed as an object with `code` and `message` on stdout. A wrong option is not: it only prints the line on stderr.

### From Python

```python
from garage_audio.thermal_compression_advisor import audit_thermal_compression

report = audit_thermal_compression('hot_shop_pa_woofer_club_6db', ambient_temp_c=25, trim_db=-2)
print(report.status, round(report.temperature.t_vc_c, 1), 'C')
print(round(report.compression.net_spl_loss_db, 2), 'dB quieter than at the start')
```

```text
PASS 162.4 C
3.69 dB quieter than at the start
```

An invalid value raises `ThermalCompressionAdvisorError`, a `ValueError` with `code` and `message`. The parts can be used on their own:

| Function | Result |
|---|---|
| `audit_thermal_compression(preset=None, **values)` | The `ThermalCompressionReport`; `to_dict()` is the JSON report |
| `wire_alpha(wire_material)`, `hot_resistance(re_cold_ohm, coil_temp_c, wire_material)` | The temperature coefficient and the resistance of the hot coil |
| `average_power(peak_drive_w, crest_factor_db)`, `rms_voltage(average_power_w, re_cold_ohm)` | The drive at 20 °C |
| `dissipated_power(v_rms, re_cold_ohm, coil_temp_c, wire_material)` | The power in the hot coil |
| `steady_state_temperature(v_rms, re_cold_ohm, thermal_resistance_c_per_w, ambient_temp_c, wire_material)` | The final temperature |
| `equilibrium_residual(coil_temp_c, v_rms, ...)` | How far a temperature is from the balance; 0 in the steady state |
| `coil_temperature(time_s, v_rms, re_cold_ohm, thermal_resistance_c_per_w, thermal_time_constant_s, ...)` | The temperature after a time |
| `power_compression_db(coil_temp_c, wire_material, reference_c)`, `spl_loss_db(...)` | The loss of power and of SPL |
| `q_drift(qes_cold, qms, coil_temp_c, wire_material)` | Qes and Qts, cold and hot |
| `thermal_verdict(...)` | `PASS`, `WARN` or `FAIL` from the results alone |
| `safe_average_power(aes_power_w, thermal_resistance_c_per_w, former_class, ambient_temp_c, wire_material)` | The safe average power and what limits it |
| `recommend_limiter(limiter_dbfs, change_db)`, `render_camilladsp_yaml(trim_db, limiter_dbfs)` | A ceiling within the bounds, and the checked snippet |
| `assert_cut_only(trim_db, peq_gains_db, limiter_dbfs, camilladsp_yaml)` | True, or an error if something could boost |
| `list_presets()` | The values of all presets |

## Presets

| Preset | Garage | Peak, crest | Session | Coil at the end | Former limit | Power loss | SPL loss | Derating | Status |
|---|---|---|---|---|---|---|---|---|---|
| `winter_garage_bookshelf_rock` | -5 °C | 200 W, 12 dB | 120 min | 19.1 °C | 170 °C | -0.02 dB | -0.03 dB | 0.00 dB | `PASS` |
| `mild_shop_20c_rock` | 20 °C | 600 W, 12 dB | 180 min | 53.4 °C | 170 °C | 0.55 dB | 1.10 dB | 0.00 dB | `PASS` |
| `mild_shop_subwoofer_short_set` | 20 °C | 1000 W, 9 dB | 30 min | 67.3 °C | 200 °C | 0.74 dB | 1.48 dB | 0.00 dB | `PASS` |
| `summer_garage_40c_sub_edm` | 40 °C | 3500 W, 9 dB | 180 min | 186.5 °C | 200 °C | 2.19 dB | 4.37 dB | -0.27 dB | `WARN` |
| `hot_shop_pa_woofer_club_6db` | 35 °C | 2600 W, 6 dB | 120 min | 223.6 °C | 230 °C | 2.55 dB | 5.11 dB | -0.46 dB | `WARN` |
| `long_session_4h_pop_9db` | 30 °C | 1300 W, 9 dB | 240 min | 157.5 °C | 170 °C | 1.88 dB | 3.75 dB | -0.35 dB | `WARN` |
| `summer_40c_paper_bookshelf_pushed` | 40 °C | 500 W, 9 dB | 120 min | 134.7 °C | 130 °C | 1.65 dB | 3.30 dB | -1.63 dB | `FAIL` |
| `compressed_sine_3db_overload` | 22 °C | 800 W, 3 dB | 30 min | 235.7 °C | 185 °C | 2.67 dB | 5.33 dB | -4.27 dB | `FAIL` |
| `unconditioned_45c_sub_runaway` | 45 °C | 6000 W, 6 dB | 180 min | 423.7 °C | 200 °C | 4.13 dB | 8.25 dB | -6.49 dB | `FAIL` |

The figures are `t_vc_c` and `former_max_c` from `temperature`, `compression_db` and `worst_case_spl_loss_db` from `compression`, and `derating_db` from
`safe_drive` in the JSON report. Both losses count from 20 °C. The status comes from:

| Preset | Findings that did not pass |
|---|---|
| `summer_garage_40c_sub_edm` | `COIL_NEAR_LIMIT` (WARN) |
| `hot_shop_pa_woofer_club_6db` | `COIL_NEAR_LIMIT` (WARN), `COMPRESSION_HIGH` (WARN) |
| `long_session_4h_pop_9db` | `COIL_NEAR_LIMIT` (WARN) |
| `summer_40c_paper_bookshelf_pushed` | `COIL_OVER_LIMIT` (FAIL), `POWER_OVER_RATING` (WARN) |
| `compressed_sine_3db_overload` | `COIL_OVER_LIMIT` (FAIL), `COMPRESSION_HIGH` (WARN), `POWER_OVERLOAD` (FAIL) |
| `unconditioned_45c_sub_runaway` | `COIL_OVER_LIMIT` (FAIL), `COMPRESSION_SEVERE` (FAIL), `POWER_OVER_RATING` (WARN) |

A temperature above the limit of the former is not a forecast. `unconditioned_45c_sub_runaway` is calculated to end at 423.7 °C, but it is at 197.1 °C after five
minutes already, and a real coil fails soon after it passes its limit.

```sh
python3 -m garage_audio.thermal_compression_advisor --list-presets; echo "exit $?"
```

```text
Presets:
  winter_garage_bookshelf_rock       bookshelf woofer with acoustic rock in a garage at -5 C
  mild_shop_20c_rock                 10 inch woofer with an aluminum coil and rock in a shop at 20 C
  mild_shop_subwoofer_short_set      12 inch subwoofer for a set of 30 min at 20 C
  summer_garage_40c_sub_edm          12 inch subwoofer with compressed EDM in a garage at 40 C
  hot_shop_pa_woofer_club_6db        15 inch PA woofer with club music of 6 dB crest at 35 C, strongly compressed
  long_session_4h_pop_9db            woofer with modern pop for the whole play cap of 4 hours at 30 C
  summer_40c_paper_bookshelf_pushed  small bookshelf woofer with a paper former, pushed hard at 40 C
  compressed_sine_3db_overload       test tone of 3 dB crest, far above the rated power
  unconditioned_45c_sub_runaway      subwoofer at 45 C, overdriven with music of 6 dB crest until the coil burns
exit 0
```

With `--json`, `--list-presets` prints the values too. `--all` judges every preset and ends with a summary; its exit status is 1 if any of them fails.

## Options

Without a preset, the first nine options, up to `--former-class`, are required. The Python names are the same with underscores. Python also takes `peq_gains_db`, a list of up to 32
gains from -60 to 0 dB, and `rated_thermal_power_w` as another name for `aes_power_w`.

| Option | Range | Meaning |
|---|---|---|
| `--re-cold-ohm` | 0.1 to 100 ohm | DC resistance of the coil at 20 °C. Not the nominal impedance |
| `--aes-power-w` | 1 to 20000 W | Rated continuous power (AES or RMS), not program or peak power |
| `--peak-drive-w` | 0.01 to 20000 W | Peak power into the resistance at 20 °C, of a signal that just reaches the limiter, without the trim |
| `--sensitivity-db-1w1m` | 75 to 115 dB | Sensitivity at 1 W and 1 m |
| `--thermal-resistance-c-per-w` | 0.01 to 20 °C/W | Thermal resistance from the coil to the air |
| `--thermal-time-constant-s` | 1 to 36000 s | Thermal time constant |
| `--qes-cold`, `--qms` | 0.05 to 10, 0.1 to 100 | Electrical Q at 20 °C, and mechanical Q |
| `--former-class` | [see below](#former-classes) | Material of the former |
| `--wire-material` | `copper`, `aluminum`, `ccaw`, default `copper` | Wire of the coil |
| `--crest-factor-db` | 0 to 24 dB, default 9 | Peak against average of the music |
| `--ambient-temp-c` | -20 to 60 °C, default 20 | Temperature of the garage |
| `--session-minutes` | Above 0, up to 240 min, default 240 | Length of the session |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS, default -1 | Limiter ceiling |
| `--trim-db` | -60 to 0 dB, default 0 | Trim of the whole signal |
| `--preset` | [see above](#presets) | Start from these values |
| `--all` | | Judge every preset |
| `--list-presets` | | Print the presets and exit |
| `--json` | | Print JSON |

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`, with `--all` of any preset |
| 2 | Invalid value or wrong option, with one `error:` line on stderr |

The status is that of the verdict, also if the reader of the output leaves early, as with `head`.

### Where the values come from

Resistance, rated power, sensitivity, Qes and Qms are in the data sheet. The thermal values often are not. You can estimate them from the resistance of the hot coil:

1. Play the music you are interested in until the level no longer changes. Stay well below the rated power, and stop if anything smells hot.
2. Switch the amplifier off, **disconnect the speaker from it**, and measure the DC resistance at once. The coil cools within seconds, so the real value is a little higher. A passive
   crossover in between falsifies the measurement.
3. Coil temperature: `T = 20 + (R_hot / R_20 - 1) / alpha`, with the [coefficient](#wire) of the wire.
4. Thermal resistance: `R_th = (T - T_ambient) / (V_rms^2 / R_hot)`, with the voltage at the speaker while it played.

If you are not sure, take the higher thermal resistance.

## Why turning up burns woofers

Nobody burns a woofer on purpose. It happens in small steps, each of which sounds reasonable:

1. The coil gets hot, and its resistance `R_e` rises.
2. The amplifier holds its voltage, so the current falls.
3. The force on the cone falls with the current, and **the SPL compresses**.
4. It sounds tired, so **somebody turns up the volume**.
5. `V_rms` rises, and the power `V_rms^2 / R_e` jumps with its **square**.
6. The coil gets hotter still, and all starts again at step 1.

The physics alone does not run away: at a constant voltage a hot coil takes less power, and its temperature settles. **The runaway needs the hand on the volume control.** It
closes the loop from "quieter" to "more voltage" and takes away the only brake. This is `summer_garage_40c_sub_edm` at the end of its three hours, turned up in steps:

| Volume | V RMS | Power at 20 °C | Power hot | Coil | Average SPL | Gained | Qts | Status |
|---|---|---|---|---|---|---|---|---|
| As it was | 39.8 V | 441 W | 266 W | 186.5 °C | 110.1 dB |  | 0.727 | `WARN` |
| +1 dB | 44.7 V | 555 W | 315 W | 213.4 °C | 110.5 dB | +0.5 dB | 0.767 | `FAIL` |
| +2 dB | 50.1 V | 698 W | 371 W | 244.2 °C | 111.0 dB | +0.9 dB | 0.813 | `FAIL` |
| +3 dB | 56.3 V | 879 W | 435 W | 279.4 °C | 111.3 dB | +1.3 dB | 0.864 | `FAIL` |
| +4 dB | 63.1 V | 1107 W | 508 W | 319.6 °C | 111.7 dB | +1.6 dB | 0.921 | `FAIL` |
| +6 dB | 79.5 V | 1754 W | 685 W | 416.9 °C | 112.3 dB | +2.2 dB | 1.055 | `FAIL` |

**Turning up by 3 dB gains 1.3 dB and makes the coil 93 °C hotter.** Kapton stands 200 °C, so the first single dB is already too much. What gives way first is
mostly the adhesive: turns come loose and rub in the gap, or the coil comes off its former. Then it is over, also after it has cooled.

The table assumes that amplifier and limiter let the higher level through. If they do not, it gets no better: the peaks stay, the average rises, and the
[crest factor](#crest-factor) falls.

### The bass gets fat at the same time

The hot coil also brakes the cone less. The electrical Q rises with the resistance, and the total Q follows:

```text
Qes(T) = Qes * R(T) / R_20
Qts(T) = Qes(T) * Qms / (Qes(T) + Qms)
```

At the resonance the impedance is far above the resistance of the coil, so little level is lost there, while everything above it gets quieter. What is left is a hump: in the +40 °C example
Qts goes from 0.462 to 0.727, and the resonance of a sealed box stands out by 3.95 dB more than cold. The bass is boomy and the attack is
missing, although no filter has changed. That invites the next wrong move, to turn up once more for the missing punch.

**Do this instead:** turn down and let it cool. If it is still not loud enough, you need more cone area, a driver with more sensitivity or a second subwoofer, and not more
voltage. An EQ boost against the compression is the volume control again, only in one band.

## How it is calculated

### Heat and resistance

```text
P_cold     = P_peak * 10^(-crest / 10) * 10^(trim / 10)
V_rms      = sqrt(P_cold * R_20)                              constant for the session
R(T)       = R_20 * (1 + alpha * (T - 20))
P(T)       = V_rms^2 / R(T)
C_th dT/dt = P(T) - (T - T_ambient) / R_th                    C_th = tau / R_th
```

Resistance and temperature depend on each other. The steady state, where `T - T_ambient = P(T) * R_th`, is a quadratic equation and is solved exactly. The way there is
integrated with RK4 in steps that do not depend on the session, so the temperature only rises and never passes the steady state.

### Loss

```text
compression_db         = 10 * log10(R(T) / R_20)              loss of electrical power
worst_case_spl_loss_db = 20 * log10(R(T) / R_20)              loss of SPL above the resonance
```

**Do not add the two.** The second already contains the first: the coil takes less power and also turns less of it into sound. `net_spl_loss_db` is the same against the coil at
the start of the session.

### Wire

| Wire | `alpha` per °C | R at 100 °C | R at 150 °C | R at 200 °C | SPL loss at 200 °C |
|---|---|---|---|---|---|
| `copper` | 0.00393 | 1.314 | 1.511 | 1.707 | 4.65 dB |
| `aluminum` | 0.00403 | 1.322 | 1.524 | 1.725 | 4.74 dB |
| `ccaw` | 0.00403 | 1.322 | 1.524 | 1.725 | 4.74 dB |

R is given as a multiple of the resistance at 20 °C. CCAW, copper-clad aluminum wire, counts as aluminum. The difference is small: at the same voltage and cooling, an aluminum
coil ends a little cooler and still loses slightly more level. The former matters far more.

### Former classes

| `--former-class` | Material | Limit | `WARN` from | SPL loss at the limit, copper |
|---|---|---|---|---|
| `paper_kraft` | Kraft paper | 130 °C | 110 °C | 3.12 dB |
| `nomex_til` | Nomex or TIL | 170 °C | 150 °C | 4.03 dB |
| `aluminum` | Aluminum | 185 °C | 165 °C | 4.34 dB |
| `kapton_polyimide` | Kapton, polyimide | 200 °C | 180 °C | 4.65 dB |
| `fiberglass_high_temp` | Fiberglass with high-temperature resin | 230 °C | 210 °C | 5.23 dB |

These are typical limits. The adhesive and the enamel of the wire can fail earlier, so **the data sheet comes first**. An aluminum former also conducts heat away; that belongs into
the thermal resistance.

### Crest factor

At the same peaks, dense music heats much more. This is `summer_garage_40c_sub_edm` with other crest factors:

| Crest factor | Typical for | Average at 20 °C | Coil | Status |
|---|---|---|---|---|
| 12 dB | Rock with dynamics | 221 W | 125.8 °C | `PASS` |
| 9 dB | Modern pop, EDM | 441 W | 186.5 °C | `WARN` |
| 6 dB | Strongly compressed club music | 879 W | 279.4 °C | `FAIL` |
| 3 dB | A sine tone | 1754 W | 416.9 °C | `FAIL` |

An amplifier that clips lowers the crest factor as well.

### Summer and winter

The same subwoofer, the same music and the same three hours, in another garage:

| Garage | Coil | SPL loss since the start | Safe average power | Limited by | Status |
|---|---|---|---|---|---|
| -5 °C | 153.8 °C | 4.57 dB | 500.0 W | `rated_power` | `PASS` |
| 5 °C | 161.0 °C | 4.36 dB | 500.0 W | `rated_power` | `PASS` |
| 20 °C | 171.8 °C | 4.06 dB | 473.4 W | `former_temperature` | `PASS` |
| 30 °C | 179.1 °C | 3.88 dB | 443.8 W | `former_temperature` | `PASS` |
| 40 °C | 186.5 °C | 3.72 dB | 414.2 W | `former_temperature` | `WARN` |
| 45 °C | 190.2 °C | 3.63 dB | 399.4 W | `former_temperature` | `WARN` |

- **A hot garage takes away reserve.** From 20 to 40 °C the safe average power falls by 59 W. The coil gets only 15 °C hotter for these 20 °C, as its higher resistance takes
  less power.
- **In winter you hear more compression, not less.** The coil starts at a low resistance and is loud at first, so there is more level to lose.
- **Cold is no licence to turn up.** At -5 °C the coil still reaches 153.8 °C, and now the rated power is the limit. Cold also makes surround and
  spider stiff, which is not calculated. Start quietly and let the speaker warm up.

### Judgements

| Check | `WARN` | `FAIL` |
|---|---|---|
| Coil at the end of the session | 20 °C or less below the limit of the former | At the limit or above |
| Coil in the steady state | At the limit or above | |
| `compression_db` | From 2.5 dB | From 4.0 dB |
| Power | At 20 °C above the rated power | Hot above 1.25 times the rated power |

The worst one is the status of the report. The drift of Q is for information and is never judged. The temperature always speaks first or together with the compression: copper has 2.5 dB
at 218 °C, which all formers here reach only in their last 20 °C or not at all.

### The limiter does not cool, the trim does

Heat follows the average, and a limiter only cuts the peaks. So the report recommends both:

- **The trim** lowers the average to `p_safe_avg_w`, where the steady state stays more than 20 °C below the limit of the former, below 2.5 dB of compression and within the rated power. It is
  rounded down to 0.1 dB.
- **The limiter** comes down by the same amount, so that turning up does not bring the old peaks back. It never goes below -12 dBFS. If that is not enough, the
  report says that the trim has to stay or the amplifier has to be turned down.

A short session can pass and still show a derating. It is then listed under `Not judged` and only matters if you play on.

## Safety invariants

The advisor refuses what is outside of these limits, with exit status 2.

| Rule | Limit |
|---|---|
| **Cuts only** | Trim and every PEQ gain are 0 dB or less. `assert_cut_only()` refuses a boost, however small. In a CamillaDSP snippet it also refuses shelves, escaped or `?` keys, and a pipeline step whose `names` do not end with a `Limiter` |
| **The snippet is checked** | No boost, no linear gain, no unknown filter type, and a limiter has to be there |
| **Limiter** | -12.0 to -0.1 dBFS, also in recommendations |
| **4-hour play cap** | At most 240 min |

- **Nothing is applied.** The CamillaDSP snippet is only printed. Set its `channels` to the outputs of this driver, merge it into your own configuration with the limiter last, and
  check the result with the [DSP linter](dsp-linter.md).
- **Limiter and play cap are only checked as numbers.** The advisor sets no limiter and stops no music.
- **A cool coil is not a safe level for the ears.** See the [hearing safety advisor](hearing-safety-advisor.md).
- **If a speaker smells hot or fades, turn it down.** Do not wait for a calculation.

These are rules of the whole project: see [safety invariants](guides/safety-invariants.md).

## Report

| Field | Content |
|---|---|
| `status`, `ok` | The worst finding; `ok` is false only for `FAIL` |
| `preset`, `inputs` | The values used. Given again, `inputs` lead to the same judgement |
| `drive` | Voltage, resistance and power, cold and hot. `p_avg_cold_w` is without the trim, everything else with it |
| `temperature` | `t_vc_c` at the end of the session, `t_ss_c` in the steady state, the limit, both margins and the heat capacity |
| `compression` | The losses against 20 °C, against the start (`ambient_compression_db`, `net_spl_loss_db`) and in the steady state |
| `spl` | Average and peak at 1 m, cold and hot |
| `q_drift` | Qes and Qts, cold and hot, and `peaking_shift_db` |
| `safe_drive` | Safe power and voltage, `limited_by`, `derating_db`, the recommended trim and limiter, and `camilladsp_yaml` |
| `timeline` | Temperature, power and loss at 0, 5, 15, 30, 60, 120 and 240 min, as far as the session goes, and at its end |
| `findings` | `code`, `category`, `severity`, `message` and `recommendations` of each check |
| `recommendations`, `warnings`, `violations` | The same as lists of texts, the failures first in `recommendations` |
| `not_judged` | What has no effect here, such as the saving of PEQ cuts. **It never counts as passed** |
| `assumptions`, `safety_note` | What the model takes for granted |

## Model & Physics Limits

**One lump of heat.** The model has one thermal resistance and one time constant. A real driver has at least two stages: the light coil heats against the pole piece within seconds, and
the heavy magnet against the air within an hour or so. With a slow time constant the first minutes are **too optimistic**, and a loud burst on a warm magnet can be much hotter than
calculated here. If in doubt, judge by the steady state and not by the end of a short session.

**The magnet does not change.** A hot ferrite or neodymium magnet loses some of its field, and beyond a certain temperature it does not get it back. Bl then falls, which costs
more level and raises Q again. Neither this demagnetization nor ferrofluid, whose viscosity changes with heat and which dries out with age, is modeled.

**The cooling is constant.** A vented pole piece and a cone that moves far pump air past the coil. All of that is approximated by one constant `R_th`. Real cooling is better at large
excursion and worse in a small sealed box, at high frequencies, or with a blocked vent. The air in the box also gets warmer than the garage: state the higher temperature if you
know it.

**The driver is linear.** Bl(x), the inductance Le(x) and the stiffness of the suspension change with excursion, and none of that is modeled. At high level they add
distortion and compression that has nothing to do with heat. The mechanical limit is not checked either: use the [driver excursion advisor](driver-excursion-advisor.md).

**The load is the DC resistance.** The impedance is higher around the resonance and at high frequencies, so the coil takes less power there than calculated. That is the safe side.
A passive crossover, long cables and an amplifier that sags or clips are not included.

**The SPL is that of a single driver at 1 m, without a room.** Room gain, walls, distance, box and crossover are not modeled. `worst_case_spl_loss_db` applies above the resonance; at
the resonance the loss is smaller. Look at the differences and not at the absolute level.

**Music is an average.** One crest factor stands for the whole session. Breaks cool the coil, and a dense track heats it more than the average says.

**The former classes are typical values.** Adhesive, enamel, age and earlier overheating decide in the single case. Read 1 °C below and 1 °C above a limit as the same result.

**Read-only, always.** The advisor has no option to apply, load or play anything. All it does is print.
