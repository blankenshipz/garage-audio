# Air-absorption climate engine

A garage or driveway system is calibrated on one day and played on all the others. In between, the air changes: it takes a different share of
the treble, sound travels at a different speed, and a cold amplifier can get wet when warm air comes in. This engine compares the climate of
today with that of the calibration and says what moved, what may be trimmed and when the equipment has to stay off. The code is in
`garage_audio/air_absorption_climate_engine.py` (standard library only).

It is read-only: it opens no device, uses no network, plays nothing, writes no file and applies nothing. It calculates from the values you type
in and measures nothing.

- [Quickstart](#quickstart)
- [What changes with the season](#what-changes-with-the-season)
- [Why only cuts](#why-only-cuts)
- [Condensation](#condensation)
- [Inputs and safety bounds](#inputs-and-safety-bounds)
- [Flags](#flags)
- [CamillaDSP configuration](#camilladsp-configuration)
- [Limits of the model](#limits-of-the-model)

## Quickstart

Run the commands from the root of the checkout. The outputs are complete and unchanged.

A driveway system was calibrated on a cold and dry day, 5 °C and 20 % RH, and plays 15 m far on a humid summer day:

```sh
python3 -m garage_audio.air_absorption_climate_engine --preset summer_driveway_cal_in_dry_winter_trimmed
```

```text
Air absorption and climate: summer_driveway_cal_in_dry_winter_trimmed
  Calibration  5 C, 20 % RH, 334.4 m/s
  Current      30 C, 75 % RH, 350.8 m/s
  Throw        15 m

      Hz  cal dB/m  now dB/m  cal path  now path  delta dB
    1000    0.0148    0.0074      0.22      0.11     +0.11
    2000    0.0406    0.0130      0.61      0.20     +0.41
    4000    0.0739    0.0232      1.11      0.35     +0.76
    8000    0.0989    0.0580      1.48      0.87     +0.61
   12000    0.1156    0.1148      1.73      1.72     +0.01
   16000    0.1346    0.1934      2.02      2.90     -0.88

  Treble trim  Highshelf 6000 Hz, Q 0.7071, -0.61 dB
  Sub delay    -0.279 ms over 2 m
  Room modes   +4.89 %
  Dew point    25.1 C, surface 30 C, margin 4.9 C
  High-pass    18 Hz, sealed
  Flags        HUMID_AIR_BRIGHTNESS_TRIMMED
               SEASONAL_SPEED_OF_SOUND_DRIFT_WARN
               NO_POSITIVE_HF_BOOST_VERIFIED
Note: The air takes 0.61 dB less at 8 kHz than at the calibration, so the treble is cut.
Note: Above 8 kHz the air takes more than at the calibration at some frequencies, and the shelf cuts there too. Leave the trim out if the top octave sounds dull.
Note: Room modes moved by +4.9 %. Measure again before you rely on narrow bass filters.
Read-only: nothing was changed and no sound was played. Trims are cuts only. Keep every limiter and thermal protection active.
```

The same driveway the other way round, calibrated in summer and used in winter. The treble is duller, and it stays that way:

```sh
python3 -m garage_audio.air_absorption_climate_engine --preset dry_winter_driveway_cal_in_summer_unboosted
```

```text
Air absorption and climate: dry_winter_driveway_cal_in_summer_unboosted
  Calibration  30 C, 75 % RH, 350.8 m/s
  Current      5 C, 20 % RH, 334.4 m/s
  Throw        15 m

      Hz  cal dB/m  now dB/m  cal path  now path  delta dB
    1000    0.0074    0.0148      0.11      0.22     -0.11
    2000    0.0130    0.0406      0.20      0.61     -0.41
    4000    0.0232    0.0739      0.35      1.11     -0.76
    8000    0.0580    0.0989      0.87      1.48     -0.61
   12000    0.1148    0.1156      1.72      1.73     -0.01
   16000    0.1934    0.1346      2.90      2.02     +0.88

  Treble trim  none, 0.00 dB
  Sub delay    +0.279 ms over 2 m
  Room modes   -4.66 %
  Dew point    -16.1 C, surface 5 C, margin 21.1 C
  High-pass    18 Hz, sealed
  Flags        DRY_AIR_HF_LOSS_UNBOOSTED_INFO
               SEASONAL_SPEED_OF_SOUND_DRIFT_WARN
               NO_POSITIVE_HF_BOOST_VERIFIED
Note: The air takes 0.61 dB more at 8 kHz than at the calibration. This is not boosted: move closer or aim the speakers instead.
Note: Room modes moved by -4.7 %. Measure again before you rely on narrow bass filters.
Read-only: nothing was changed and no sound was played. Trims are cuts only. Keep every limiter and thermal protection active.
```

Your own values work without a preset. With a preset, they replace its values:

```sh
python3 -m garage_audio.air_absorption_climate_engine --current-temp-c 12 --current-rh-pct 60 --surface-temp-c 6 --throw-distance-m 8 --sub-distance-delta-m 1.5
```

```text
Air absorption and climate: own values
  Calibration  20 C, 50 % RH, 343.8 m/s
  Current      12 C, 60 % RH, 338.9 m/s
  Throw        8 m

      Hz  cal dB/m  now dB/m  cal path  now path  delta dB
    1000    0.0047    0.0039      0.04      0.03     +0.01
    2000    0.0099    0.0103      0.08      0.08     +0.00
    4000    0.0297    0.0351      0.24      0.28     -0.04
    8000    0.1053    0.1251      0.84      1.00     -0.16
   12000    0.2209    0.2496      1.77      2.00     -0.23
   16000    0.3645    0.3864      2.92      3.09     -0.17

  Treble trim  none, 0.00 dB
  Sub delay    +0.063 ms over 1.5 m
  Room modes   -1.42 %
  Dew point    4.5 C, surface 6 C, margin 1.5 C
  High-pass    18 Hz, sealed
  Flags        DEW_POINT_CONDENSATION_RISK
               NO_POSITIVE_HF_BOOST_VERIFIED
Note: The surface is less than 3 C above the dew point (margin 1.5 C). Keep the equipment off and unplugged until it is warm and dry.
Read-only: nothing was changed and no sound was played. Trims are cuts only. Keep every limiter and thermal protection active.
```

| Preset | Result |
|---|---|
| `temperate_workshop_20c_50rh_baseline` | The climate of the calibration, nothing to do |
| `summer_driveway_cal_in_dry_winter_trimmed` | Brighter air, trimmed with a cut |
| `dry_winter_driveway_cal_in_summer_unboosted` | Duller air, reported and not boosted |
| `cold_chassis_warm_humid_front_condensation_risk` | An amplifier at 8 °C in air with a dew point of 18.4 °C |
| `unsafe_boost_dry_air_treble`, `unsafe_shelf_q_1_0` | Refused with exit status 2 |

`--list-presets` lists them, `--json` prints everything as JSON and `--emit-yaml` only the CamillaDSP configuration. The exit status is 0 for a
safe result, also with a warning flag, and 2 if something is refused. So a script has to read the flags to notice a condensation risk.

## What changes with the season

**Treble.** Air absorbs sound, and more of it at high frequencies. ISO 9613-1 gives the loss in dB per metre from temperature, humidity and
pressure. The engine calculates it from 1 to 16 kHz for both climates, multiplies by the throw distance and compares the two at 8 kHz. At 3 m in a
garage the difference is rarely audible. At 15 m on a driveway it can pass 0.5 dB, and at 50 m it can be several dB.

"Dry" and "humid" are only shorthand. The loss peaks at a certain humidity, which depends on temperature and frequency: air of 5 °C and 20 % RH takes
more than air of 30 °C and 75 % RH at 8 kHz, but less at 16 kHz. Trust the table, not the rule of thumb.

**Speed of sound.** It rises by about 0.6 m/s per °C, plus a small share for the water vapour:

- **Subwoofer delay.** `delay_shift_ms` is how much the arrival over the extra path to the subwoofer moves. Negative means that the extra path takes
  less time than at the calibration. Over 2 m, 25 °C make 0.28 ms, which is about 8° of phase at 80 Hz.
- **Room modes.** They move by the same percentage as the speed of sound. From 3 % on, narrow bass filters can miss their mode, so measure again.

## Why only cuts

If the air takes more than 0.5 dB less at 8 kHz than at the calibration, a Highshelf at 6 kHz cuts by the difference, by 6 dB at most. The shelf reaches
its full depth only above 8 kHz, so the cut there is smaller than the difference; `shelf.realized_at_8k_db` in the JSON has the real value.

If the air takes more treble, nothing is boosted. Tweeters have little thermal reserve, and a boost for the back of the driveway heats them and
is too bright for everybody in front. Move the speakers closer or aim them better instead.

The trim is optimised for 8 kHz only. In the first example the air takes *more* at 16 kHz than at the calibration, and the shelf cuts there too. The
report then has a note. A trim below 1 dB is subtle, so leave it out if the top octave sounds dull.

## Condensation

When a warm and humid front meets a garage that is still cold, water settles on every surface below the dew point: on the chassis, and on the
circuit boards inside. Give the temperature of the coldest part, for example of the chassis or the concrete floor, as `--surface-temp-c`. Without it the
surface counts as being as warm as the air, which hides exactly this risk.

```sh
python3 -m garage_audio.air_absorption_climate_engine --preset cold_chassis_warm_humid_front_condensation_risk
```

```text
Air absorption and climate: cold_chassis_warm_humid_front_condensation_risk
  Calibration  20 C, 50 % RH, 343.8 m/s
  Current      22 C, 80 % RH, 345.5 m/s
  Throw        5 m

      Hz  cal dB/m  now dB/m  cal path  now path  delta dB
    1000    0.0047    0.0056      0.02      0.03     +0.00
    2000    0.0099    0.0096      0.05      0.05     +0.00
    4000    0.0297    0.0211      0.15      0.11     +0.04
    8000    0.1053    0.0653      0.53      0.33     +0.20
   12000    0.2209    0.1374      1.10      0.69     +0.42
   16000    0.3645    0.2353      1.82      1.18     +0.65

  Treble trim  none, 0.00 dB
  Sub delay    -0.021 ms over 1.5 m
  Room modes   +0.49 %
  Dew point    18.4 C, surface 8 C, margin -10.4 C
  High-pass    18 Hz, sealed
  Flags        DEW_POINT_CONDENSATION_RISK
               NO_POSITIVE_HF_BOOST_VERIFIED
Note: The surface is less than 3 C above the dew point (margin -10.4 C). Keep the equipment off and unplugged until it is warm and dry.
Read-only: nothing was changed and no sound was played. Trims are cuts only. Keep every limiter and thermal protection active.
```

Below a margin of 3 °C, keep the equipment off and unplugged, let it warm up with the door closed and wait until it is dry inside as well. Below
0 °C frost forms on a surface slightly above the dew point. The engine does not calculate the frost point; the
[environment advisor](environment-advisor.md) does, and it also judges whether the equipment may be switched on.

## Inputs and safety bounds

| Option | Accepted | Default |
|---|---|---|
| `--current-temp-c`, `--current-rh-pct` | -20 to 50 °C, 5 to 100 % | required without a preset |
| `--calibration-temp-c`, `--calibration-rh-pct` | -20 to 50 °C, 5 to 100 % | 20 °C, 50 % |
| `--surface-temp-c` | -20 to 50 °C | the current temperature |
| `--pressure-kpa` | 70 to 110 kPa, at the site and not reduced to sea level | 101.325 kPa |
| `--throw-distance-m` | above 0 to 50 m, meant for 1 m and more | 5 m |
| `--sub-distance-delta-m` | 0 to 6 m | 0 m |
| `--shelf-q` | above 0.1 to 0.7071 | 0.7071 |
| `--limiter-db` | -12 to -0.1 dBFS | -1 dBFS |
| `--enclosure-type` | `sealed` or `ported` | `sealed` |
| `--fb-hz` | 5 to 200 Hz, required for `ported` and refused for `sealed` | none |
| `--sub-hpf-hz` | 18 to 200 Hz, for `ported` at least 0.75 × `--fb-hz` | the lowest accepted value |

Everything else is refused with exit status 2 and one line on stderr, and so are NaN, infinities, texts and unknown presets.
`--boost-dry-air-treble` is always refused:

```sh
python3 -m garage_audio.air_absorption_climate_engine --preset unsafe_boost_dry_air_treble
```

```text
error: boost_dry_air_treble: must be false. Treble that dry air takes is never boosted, as that overloads tweeters
```

```sh
python3 -m garage_audio.air_absorption_climate_engine --preset unsafe_shelf_q_1_0
```

```text
error: shelf_q: must be a finite number above 0.1 and up to 0.7071
```

## Flags

| Flag | Meaning |
|---|---|
| `CLIMATE_MATCHES_CALIBRATION` | At most 0.5 dB of difference at 8 kHz, and a condensation margin of 3 °C or more. Room modes can still have moved |
| `HUMID_AIR_BRIGHTNESS_TRIMMED` | More than 0.5 dB brighter, cut with a Highshelf |
| `DRY_AIR_HF_LOSS_UNBOOSTED_INFO` | More than 0.5 dB duller, not boosted |
| `DEW_POINT_CONDENSATION_RISK` | The surface is less than 3 °C above the dew point |
| `SEASONAL_SPEED_OF_SOUND_DRIFT_WARN` | The speed of sound and the room modes moved by 3 % or more |
| `NO_POSITIVE_HF_BOOST_VERIFIED` | On every result: no gain is above 0 dB, and the linter accepts the configuration |
| `PORTED_SUBSONIC_GUARD_ACTIVE` | The high-pass was checked against the port tuning |

## CamillaDSP configuration

The configuration has a subsonic high-pass, the trim if there is one, and a limiter as the last filter on both outputs. It is only printed if the
[DSP linter](dsp-linter.md) finds no violation and no warning.

```sh
python3 -m garage_audio.air_absorption_climate_engine --preset summer_driveway_cal_in_dry_winter_trimmed --enclosure-type ported --fb-hz 32 --emit-yaml
```

```yaml
# Air-absorption climate trim, cut-only. Set your device names and run camilladsp --check before use.
# Flags: HUMID_AIR_BRIGHTNESS_TRIMMED, SEASONAL_SPEED_OF_SOUND_DRIFT_WARN, NO_POSITIVE_HF_BOOST_VERIFIED, PORTED_SUBSONIC_GUARD_ACTIVE
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:0"
    format: S32LE
filters:
  subsonic_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 24.0
      q: 0.7071
  climate_hf_trim:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 6000.0
      q: 0.7071
      gain: -0.6144
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, climate_hf_trim, output_limiter]
```

It is a complete stereo example, not a patch for a running system: it does not contain your crossover or your room correction. Set the device
names, check it with `camilladsp --check`, and start at a low volume.

## Limits of the model

- ISO 9613-1 is about pure tones in still and uniform air. Wind, sun on the asphalt and the coverage of the speakers often matter more outdoors; see the
  [outdoor zone advisor](outdoor-zone-advisor.md).
- Indoors only the direct sound is covered. Reflected sound travels further and loses more treble.
- The climate changes the speakers too: cold surrounds are stiffer, and hot voice coils lose level. See the
  [environment advisor](environment-advisor.md) and the [thermal compression advisor](thermal-compression-advisor.md).
- The exact formulas are in the docstring of the module.
