# Garage climate acoustics guide

You tuned the PEQ in January, and in July the bass booms again. The walls did not move, the air changed: sound is faster in
warm air, so every room mode sits at a higher frequency than the notch that was cut for it. This engine calculates how far the
modes and delays have moved, adjusts narrow cuts, and checks whether the garage is too damp, too cold or too hot for the gear.

The code is `garage_audio/garage_climate_acoustics_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens no
audio device and no network connection, plays nothing and applies nothing. It calculates from the values you type in.

## Quick start

Run these from the top folder of the repository:

```console
$ python3 -m garage_audio.garage_climate_acoustics_engine --list-presets
winter_to_summer_35c_peq_detuned          Narrow notches from a freezing day, used on a 35 C summer day.
freezing_garage_cold_surround_warmup      Unheated garage at -8 C; the cones and surrounds are stiff.
humid_summer_cold_slab_condensation_risk  Humid 29 C air over a slab and gear at 19 C.
mild_spring_nominal_baseline              Spring day close to the climate of the calibration.
hot_42c_garage_amp_derating               Closed garage at 42 C; the amplifier has little cooling left.
long_patio_throw_delay_drift              Patio fill 14 m away, aligned on a cool day and used on a warm evening.
unsafe_rh_120pct                          Humidity of 120 %, which does not exist. It is refused.
unsafe_positive_peq_filter                PEQ that boosts a null by 4 dB. It is refused.
```

| Option | What it does |
|---|---|
| `--preset NAME` | Analyzes a preset; without it, `mild_spring_nominal_baseline` |
| `--input PATH` | Analyzes your own values from a JSON file |
| `--json` | Prints the whole report as JSON, with the YAML and the result of the DSP linter |
| `--emit-yaml` | Prints only the CamillaDSP YAML |
| `--list-presets` | Lists the presets |

The exit status is 0 for every safe analysis, **also if it raises flags**, and 2 for input that is invalid or refused. A script
has to read `flags`, not only the exit status.

## Safety rules

- **Never switch on wet gear.** With `CONDENSATION_DEW_POINT_RISK`, leave the amplifier unplugged until it is dry and has the
  temperature of the room. The YAML protects nothing here: water on a high-voltage board is not a matter of level.
- **Warm up cold speakers slowly.** Rubber and foam are stiff in the cold, and a stiff surround can tear or lose its glue.
- **Give a hot amplifier air.** A trim lowers the heat it makes, but not the temperature of the garage.
- **Check the YAML before you load it.** Set the device names, start at a low volume and measure.

## Your own values

```json
{
  "cal_temp_c": 5, "cal_rh_pct": 60,
  "cur_temp_c": 31, "cur_rh_pct": 55,
  "surface_temp_c": 24,
  "throw_distance_m": 9,
  "peq_filters": [{"name": "length mode", "freq_hz": 28.5, "gain_db": -6, "q": 12}],
  "limiter_dbfs": -1.0
}
```

| Field | Range | Meaning |
|---|---|---|
| `cal_temp_c`, `cal_rh_pct` | -40 to 70 °C, 0 to 100 % | The climate when the PEQ was measured. Required |
| `cur_temp_c`, `cur_rh_pct` | the same | The climate now. Required |
| `peq_filters` | up to 32 | `name`, `freq_hz` (10 to 19000), `gain_db` (-40 to 0) and `q` (0.1 to 50). Required, may be empty |
| `surface_temp_c` | -40 to 70 °C | The coldest slab or gear; without it, the temperature of the air |
| `throw_distance_m` | 0 to 1000 m | The distance to a subwoofer or a patio fill |
| `shelf_filters` | up to 32 | As above, with `type` `lowshelf` or `highshelf` and a `q` of at most 0.7071 |
| `limiter_dbfs` | -12.0 to -0.1 | Default -1.0 |
| `allow_condensation_operation` | only `false` | `true` is refused |

## Why modes move with the seasons

A mode is a wave that fits between two walls. The distance stays, so its frequency follows the speed of sound `c`:

```text
p_sat = 6.112 * exp(17.62 * T / (243.12 + T))            hPa, T in C
h     = RH / 100 * p_sat / 1013.25                       share of water vapour
c     = 331.3 * sqrt(1 + T / 273.15) * (1 + 0.16 * h)    m/s
ratio = c_now / c_calibration
```

Between 0 and 35 °C the temperature alone gives a ratio of `sqrt(308.15 / 273.15)` = 1.062. Humid summer air adds a little: with
70 % humidity in winter and 50 % in summer the ratio is 1.066, so **about 7 %**. A mode at 47 Hz moves to 50 Hz. A broad cut does
not notice that, but a narrow notch now sits beside the mode: the boom is back, and the notch cuts a note that was fine.

```console
$ python3 -m garage_audio.garage_climate_acoustics_engine --preset winter_to_summer_35c_peq_detuned
Garage climate acoustics: WARN (winter_to_summer_35c_peq_detuned)
Speed of sound: 331.52 m/s at calibration, 353.45 m/s now
Mode shift: ratio 1.0661 (+6.61 %)
PEQ:
  length mode: 28.00 Hz Q 10.00 -> 29.85 Hz Q 7.02, -6.0 dB, DETUNED, adjusted (mode now at 29.85 Hz)
  width mode: 47.00 Hz Q 12.00 -> 50.11 Hz Q 7.02, -5.0 dB, DETUNED, adjusted (mode now at 50.11 Hz)
  broad boom: 80.00 Hz Q 2.00 -> 80.00 Hz Q 2.00, -3.0 dB, kept (mode now at 85.29 Hz)
Delay drift: not calculated, no throw distance
Dew point: 23.0 C, surface 35.0 C, margin 12.0 C
Protection: trim 0.0 dB, limiter -1.0 dBFS
Flags: NARROW_PEQ_DETUNED_BY_TEMP
  - Use the adjusted PEQ bank, or measure again in the present climate; that is better than any calculation.
DSP linter: pass, 0 violations, 0 warnings
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Set the device names and check the configuration before you load it.
```

## How the notches are adjusted

A filter with a `q` of 5 or more counts as narrow. It is flagged if its mode moves by more than half its bandwidth, so by more
than `0.5 * freq_hz / q`. Such a filter is changed in two ways:

1. **Shift:** the centre moves to `freq_hz * ratio`.
2. **Broaden:** the Q falls so far that the original frequency stays inside the band as well, with a margin of 10 %:

```text
new_q = 0.9 * min(q, shifted / (2 * |shift|), 1 / |ratio - 1 / ratio|)
```

The cut then works on both days and on those in between. The gain stays the same and the Q never rises. All other filters keep
their values. The bandwidth `freq_hz / q` of a peaking filter is where at least half of the cut in dB is left, so the -3 dB points
of a 6 dB cut.

How narrow is too narrow depends on the climate. The 6.6 % above detune every filter with a Q above 7.6, while a change of 10 °C
moves modes by about 2 % and only affects a Q above about 27. A filter with a Q just over 5 needs a shift of nearly 10 %.

A broad cut takes away more music. If you use the garage all year, two measured sets of filters, for winter and summer, are better
than one wide one. See [guided room tuning](guided-room-tuning.md) and [room acoustics](room-acoustics.md).

## Delay of a subwoofer or patio fill

```text
delta_delay_ms = (throw / c_now - throw / c_calibration) * 1000
```

A negative value means that the sound now arrives earlier. Add it to the delay of the fill. From 0.5 ms on it is flagged:

```console
$ python3 -m garage_audio.garage_climate_acoustics_engine --preset long_patio_throw_delay_drift
Garage climate acoustics: WARN (long_patio_throw_delay_drift)
Speed of sound: 337.70 m/s at calibration, 351.48 m/s now
Mode shift: ratio 1.0408 (+4.08 %)
PEQ:
  patio boom: 95.00 Hz Q 3.00 -> 95.00 Hz Q 3.00, -4.0 dB, kept (mode now at 98.88 Hz)
Delay drift: -1.625 ms
Dew point: 20.3 C, surface 32.0 C, margin 11.7 C
Protection: trim 0.0 dB, limiter -1.0 dBFS
Flags: TOF_DELAY_DRIFT_SIGNIFICANT
  - Add delta_delay_ms to the delay of the fill, then check the alignment with a measurement.
DSP linter: pass, 0 violations, 0 warnings
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Set the device names and check the configuration before you load it.
```

The current climate has to be the one along the way of the sound. For a patio that is the air outside, not in the garage. Wind and
layers of warm and cold air are not calculated. More on this is in the [outdoor zone advisor](outdoor-zone-advisor.md) and the
[multi-zone guide](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md).

## Condensation

If a surface is colder than the dew point, water settles on it. That is typical for a warm, humid day after a cold week: the
slab, and the gear on it, is still cold when you open the door.

```text
gamma     = ln(RH / 100) + 17.62 * T / (243.12 + T)      RH at least 0.01 %
dew point = 243.12 * gamma / (17.62 - gamma)
margin    = surface temperature - dew point
```

At a margin of 2 °C or less the risk is flagged, and `safe_to_power_on` in the JSON is `false`:

```console
$ python3 -m garage_audio.garage_climate_acoustics_engine --preset humid_summer_cold_slab_condensation_risk
Garage climate acoustics: WARN (humid_summer_cold_slab_condensation_risk)
Speed of sound: 345.10 m/s at calibration, 350.20 m/s now
Mode shift: ratio 1.0148 (+1.48 %)
PEQ:
  length mode: 29.50 Hz Q 8.00 -> 29.50 Hz Q 8.00, -5.0 dB, kept (mode now at 29.94 Hz)
  height mode: 71.00 Hz Q 5.00 -> 71.00 Hz Q 5.00, -4.0 dB, kept (mode now at 72.05 Hz)
Delay drift: not calculated, no throw distance
Dew point: 25.2 C, surface 19.0 C, margin -6.2 C
Protection: trim 0.0 dB, limiter -1.0 dBFS
Flags: CONDENSATION_DEW_POINT_RISK
  - Do not power on amplifiers or drive damp cones. Let the gear warm up and dry until the margin is above 2 C; a dehumidifier helps, and moving humid outdoor air over cold gear makes it worse.
DSP linter: pass, 0 violations, 0 warnings
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Set the device names and check the configuration before you load it.
```

Keep the door closed, run a dehumidifier, put the gear on a shelf instead of the slab, and wait. Measure the surface with an
infrared or contact thermometer; without `surface_temp_c` the engine assumes that it is as warm as the air, which is optimistic.

## Cold surrounds and hot amplifiers

| Air now | Trim | Limiter |
|---|---|---|
| below 5 °C | -6.0 dB until the speakers are warm | unchanged |
| 5 °C to below 38 °C | none | unchanged |
| 38 °C and above | -3.0 dB, half the power | 3 dB lower, but not below -12.0 dBFS |

Speakers warm up much slower than the air. After you switch on a heater, keep the trim until the cone itself is above 5 °C.
For the heat, see the [thermal compression advisor](thermal-compression-advisor.md) for the voice coil and the
[rack thermal advisor](rack-thermal-advisor.md) for the cabinet of the amplifier.

## The CamillaDSP configuration

```console
$ python3 -m garage_audio.garage_climate_acoustics_engine --preset hot_42c_garage_amp_derating --emit-yaml
# Generated by garage_climate_acoustics_engine. Nothing was applied.
# Replace the placeholder device names before use.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  peq_01_length_mode:
    type: Biquad
    parameters:
      type: Peaking
      freq: 29.5
      gain: -5.0
      q: 8.0
  peq_02_height_mode:
    type: Biquad
    parameters:
      type: Peaking
      freq: 71.0
      gain: -4.0
      q: 5.0
  climate_protection_trim:
    type: Gain
    parameters:
      gain: -3.0
      scale: dB
  climate_limiter:
    type: Limiter
    parameters:
      clip_limit: -4.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [peq_01_length_mode, peq_02_height_mode, climate_protection_trim, climate_limiter]
```

Everything in it is a cut, and the limiter is the last filter. The engine reads the text back and passes it to the
[DSP linter](dsp-linter.md); it prints nothing unless that finds 0 violations and 0 warnings. There is no crossover, high-pass or
delay in it, so it is a starting point and no replacement for a configuration that has them.

## Flags and presets

| Flag | Raised if |
|---|---|
| `NARROW_PEQ_DETUNED_BY_TEMP` | a filter with a Q of 5 or more moved by more than half its bandwidth |
| `TOF_DELAY_DRIFT_SIGNIFICANT` | the delay changed by 0.5 ms or more |
| `CONDENSATION_DEW_POINT_RISK` | the surface is at most 2 °C above the dew point |
| `COLD_SURROUND_WARMUP_REQUIRED` | the air is below 5 °C |
| `HIGH_TEMP_AMP_DERATING_WARN` | the air is at 38 °C or above |

| Preset | Result |
|---|---|
| `winter_to_summer_35c_peq_detuned` | `NARROW_PEQ_DETUNED_BY_TEMP` |
| `freezing_garage_cold_surround_warmup` | `COLD_SURROUND_WARMUP_REQUIRED` |
| `humid_summer_cold_slab_condensation_risk` | `CONDENSATION_DEW_POINT_RISK` |
| `mild_spring_nominal_baseline` | no flags |
| `hot_42c_garage_amp_derating` | `HIGH_TEMP_AMP_DERATING_WARN` |
| `long_patio_throw_delay_drift` | `TOF_DELAY_DRIFT_SIGNIFICANT` |
| `unsafe_rh_120pct` | refused, exit status 2 |
| `unsafe_positive_peq_filter` | refused, exit status 2 |

## What is refused

A value outside the table of [fields](#your-own-values), any boost, a shelf with a Q above 0.7071, a missing or unknown field,
NaN and infinities, and `allow_condensation_operation: true`. Nothing is corrected silently:

```console
$ python3 -m garage_audio.garage_climate_acoustics_engine --preset unsafe_positive_peq_filter
error: peq_filters[0].gain_db (cut-only): must be a finite number from -40 to 0 dB
```

From Python, the same refusal is a `GarageClimateAcousticsError`:

```python
from garage_audio import garage_climate_acoustics_engine as climate

payload = climate.preset_payload('mild_spring_nominal_baseline')
payload['cur_temp_c'] = 2.0
print(climate.analyze_climate(payload)['flags'])        # ['COLD_SURROUND_WARMUP_REQUIRED']
```

## Limitations

- It is a calculation. A measurement in the present climate is always better than an adjusted filter.
- The air is taken as one temperature everywhere. A garage with a hot roof and a cold slab has layers.
- Only modes of the room move like this. The resonance of a speaker or a port, or a rattling door, follows other rules, so do not
  list filters for those under `peq_filters` if they are narrow.
- The dew point is calculated over water. Below 0 °C frost forms slightly above it; the
  [environment advisor](environment-advisor.md) calculates the frost point, and dust and treble absorption too.
- Air pressure is taken as 1013.25 hPa. Height above sea level hardly changes the speed of sound.
- Whether a surround is damaged by the cold depends on its material. The data sheet of the driver comes first.

To make modes weaker in every season instead of following them, see the [bass trap advisor](bass-trap-advisor.md).
