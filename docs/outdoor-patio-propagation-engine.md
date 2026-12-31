# Outdoor patio propagation engine

How loud is the patio speaker at the seats and at the property line, how far must the zone be turned down for the neighbor, and how much
delay does a patio fill need? This engine works that out from the ground, the weather, a fence and the distances, and can write a cut-only
CamillaDSP configuration for the patio zone. The code is in `garage_audio/outdoor_patio_propagation_engine.py` (standard library only).

It is read-only: it plays nothing, opens no audio device, uses no network and applies nothing. **It is a prediction, not a measurement.**
Read [what is not modeled](#what-is-not-modeled) before you rely on a number.

Related pages: the [neighbor engine](acoustic-leakage-neighbor-engine.md) for sound that leaks out of the garage itself, the
[outdoor zone advisor](outdoor-zone-advisor.md) for coverage, 70 V lines and weatherproofing, the
[open door advisor](open-door-advisor.md), and the [multi-zone guide](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md) for the routing.

## Quick start

Run every command from the root of the checkout. All outputs on this page are complete, and
`tests/outdoor_patio_propagation_engine.py` compares them with what the engine prints.

```sh
python3 -m garage_audio.outdoor_patio_propagation_engine presets
```

```text
driveway_car_wash_asphalt       safe     Car wash on an asphalt driveway, hot and dry
backyard_patio_with_6ft_fence   safe     Backyard patio on grass behind a 6 ft fence
evening_cookout_delay_fill_4m   safe     Evening cookout, patio fill 4 m from the garage speakers
late_night_quiet_patio_limit    safe     Late night, quiet patio with a bass cut
unsafe_delay_above_20ms         refused  Refused: 25 ms of delay
unsafe_positive_patio_boost     refused  Refused: 3 dB of boost
unsafe_shelf_q                  refused  Refused: shelf with a Q of 1.2
unsafe_limiter_off              refused  Refused: limiter at 0 dBFS
unsafe_all_day_playback         refused  Refused: 10 hours of playback
```

```sh
python3 -m garage_audio.outdoor_patio_propagation_engine analyze --preset driveway_car_wash_asphalt
```

```text
WARN: Car wash on an asphalt driveway, hot and dry
Source at 1 m:   78.0 dBA  82.6 dBC
Patio:           68.9 dBA  73.6 dBC at 4 m
Property line:   57.3 dBA  62.1 dBC at 15 m, limit 55 dBA (daytime)
Losses to the property line in dB (negative is louder):
      Hz  spread    air  ground  barrier   level
     125    23.5   0.01    -3.0      0.0    58.7
     250    23.5   0.03    -3.0      0.0    55.7
     500    23.5   0.06    -3.0      0.0    53.6
    1000    23.5   0.10    -3.0      0.0    52.6
    2000    23.5   0.19    -3.0      0.0    49.5
    4000    23.5   0.54    -3.0      0.0    46.1
    8000    23.5   1.88    -3.0      0.0    39.8
Neighbor trim: -2.31 dB -> patio 66.6 dBA, property line 55.0 dBA
Patio delay: 0.00 ms (none), c = 350.69 m/s
Advice: Turn the patio zone down by 2.4 dB; dsp-config writes the exact trim.
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
```

The **exit code** is 0 for PASS and WARN, 1 for FAIL and 2 for invalid or unsafe input:

- **PASS**: the zone meets the limit as configured.
- **WARN**: something needs your attention, for example the zone is over the limit **until you apply the trim**. A script that must know
  if the zone is compliant without it reads `compliance.compliant` from `--json`, not the exit code.
- **FAIL**: no permitted trim is enough.

Every value of a preset can be replaced by an option, such as `--ground-factor 0.5`. Without a preset, give at least `--source-dba`,
`--patio-m` and `--property-line-m`. `--input FILE` reads a JSON object with the same names, with `_` instead of `-`.

## The model

For each octave band from 125 Hz to 8 kHz:

```text
level = level at 1 m + zone gain + shelf - A_div - A_atm - A_gr - A_bar
```

A positive attenuation makes the sound quieter. **A negative one makes it louder.**

| Term | Formula | In a yard |
|---|---|---|
| `A_div`, spreading | 20 log10(d / 1 m) | 6.02 dB for every doubling of the distance |
| `A_atm`, air | ISO 9613-1, from temperature and humidity | below 1 dB up to 2 kHz, a little more in hot, dry air at 8 kHz |
| `A_gr`, ground | ISO 9613-2, table 3 | -3 dB on asphalt, up to about +3 dB on grass |
| `A_bar`, barrier | 10 log10(3 + 20 N), 0 to 20 dB | about 5 dB in the bass, 10 to 16 dB in the treble |

`d` is the straight line from the speaker to the ear, with the heights. The overall dBA and dBC are energy sums of the bands with the
weightings of IEC 61672-1. The source is a level in dBA with a `--shape`, or a `spectrum` in the JSON input.

## Driveway or lawn

Ground has a factor G: 0 for asphalt and concrete, 0.5 for packed gravel, 1 for grass. A hard driveway reflects the sound, and the
reflection arrives together with the direct sound: the engine adds 3 dB at every frequency. Grass absorbs part of it, most of all from 250
to 500 Hz, and does nothing above 2 kHz. So the same speaker is a few dB louder at the neighbor across a driveway than across a lawn.

The air hardly matters across a yard. Dry, hot air takes more treble than a humid evening, so the music can sound brighter at the property
line after sunset, but over 15 m that is a dB or two at 8 kHz.

## Why a fence stops treble but not bass

Sound bends over the top of a fence. What counts is the detour over the top, compared with the wavelength: `N = 2 (a + b - d) / wavelength`.
At 4 kHz the wavelength is 9 cm, and a detour of a few centimeters is a lot. At 125 Hz it is 2.7 m, and the same detour is almost nothing.

```sh
python3 -m garage_audio.outdoor_patio_propagation_engine analyze --preset backyard_patio_with_6ft_fence
```

```text
WARN: Backyard patio on grass behind a 6 ft fence
Source at 1 m:   80.0 dBA  84.6 dBC
Patio:           70.1 dBA  74.7 dBC at 3 m
Property line:   48.7 dBA  55.6 dBC at 12 m, limit 55 dBA (daytime)
Losses to the property line in dB (negative is louder):
      Hz  spread    air  ground  barrier   level
     125    21.6   0.00     0.3      5.5    53.9
     250    21.6   0.02     3.1      6.1    47.4
     500    21.6   0.04     2.6      7.1    44.9
    1000    21.6   0.07     0.4      8.6    44.5
    2000    21.6   0.12     0.0     10.6    39.9
    4000    21.6   0.30     0.0     13.0    34.4
    8000    21.6   0.99     0.0     15.6    26.0
Neighbor trim: 0.00 dB -> patio 70.1 dBA, property line 48.7 dBA
Patio delay: 0.00 ms (none), c = 345.84 m/s
Advice: The barrier and the soft ground are both counted, which can promise too much: measure behind the fence.
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
```

The 6 ft (1.83 m) fence takes 13 dB at 4 kHz, but only 5.5 dB at 125 Hz. What is left at the neighbor is mostly bass, which is
what people complain about. A bass shelf helps there more than a higher fence.

- The fence must be **higher than the line of sight** from the speaker to the ear. A speaker under the eaves looks over it, and the fence
  then does little or nothing (0 dB for N of -0.1 or less).
- It must be tight and long. Gaps between the boards, and sound around the ends, are not in the model.
- A fence only helps those behind it. If it stands beyond the seats, the patio keeps its level.

## Patio delay fill

A patio speaker close to the seats plays before the sound of the garage speakers arrives, and you hear an echo. Delay the patio by the time
the sound takes: `delay = 1000 * distance / c + offset` in ms, with `c = 331.3 + 0.606 * T`. The distance is from the main speakers to the
patio speaker.

```sh
python3 -m garage_audio.outdoor_patio_propagation_engine analyze --preset evening_cookout_delay_fill_4m
```

```text
PASS: Evening cookout, patio fill 4 m from the garage speakers
Source at 1 m:   74.0 dBA  78.6 dBC
Patio:           67.4 dBA  72.0 dBC at 2.5 m
Property line:   49.6 dBA  54.2 dBC at 18 m, limit 55 dBA (daytime)
Losses to the property line in dB (negative is louder):
      Hz  spread    air  ground  barrier   level
     125    25.1   0.01    -1.3      0.0    51.4
     250    25.1   0.02     0.7      0.0    46.4
     500    25.1   0.05     0.3      0.0    44.7
    1000    25.1   0.09    -1.2      0.0    45.2
    2000    25.1   0.16    -1.5      0.0    42.4
    4000    25.1   0.40    -1.5      0.0    39.2
    8000    25.1   1.32    -1.5      0.0    33.3
Neighbor trim: 0.00 dB -> patio 67.4 dBA, property line 49.6 dBA
Patio delay: 11.65 ms (delay_fill), c = 343.42 m/s
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
```

An offset of a few ms (`--haas-offset-ms`) lets the garage speakers arrive first, so the ear places the music there: the Haas or precedence
effect. The whole delay is limited to **20 ms**, about 6.9 m at 20 degrees C. Beyond that the two are heard more and more as separate sounds.
If the distance alone needs more, the engine gives no delay and recommends an independent zone:

```sh
python3 -m garage_audio.outdoor_patio_propagation_engine analyze --preset evening_cookout_delay_fill_4m --d-main-to-patio-m 12
```

```text
WARN: Evening cookout, patio fill 4 m from the garage speakers
Source at 1 m:   74.0 dBA  78.6 dBC
Patio:           67.4 dBA  72.0 dBC at 2.5 m
Property line:   49.6 dBA  54.2 dBC at 18 m, limit 55 dBA (daytime)
Losses to the property line in dB (negative is louder):
      Hz  spread    air  ground  barrier   level
     125    25.1   0.01    -1.3      0.0    51.4
     250    25.1   0.02     0.7      0.0    46.4
     500    25.1   0.05     0.3      0.0    44.7
    1000    25.1   0.09    -1.2      0.0    45.2
    2000    25.1   0.16    -1.5      0.0    42.4
    4000    25.1   0.40    -1.5      0.0    39.2
    8000    25.1   1.32    -1.5      0.0    33.3
Neighbor trim: 0.00 dB -> patio 67.4 dBA, property line 49.6 dBA
Patio delay: 0.00 ms (independent_zone), c = 343.42 m/s
Advice: The patio is too far for a delay fill: the sound takes 34.9 ms, above 20 ms (6.87 m). Run it as an independent zone with its own volume and no delay.
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
```

A delay that you ask for yourself is refused above 20 ms, and so is an offset that does not fit:

```sh
python3 -m garage_audio.outdoor_patio_propagation_engine analyze --preset unsafe_delay_above_20ms
```

```text
error: delay_ms: must be a number from 0 to 20 ms
```

## Neighbor compliance

The limit is 55 dBA in the daytime and 45 dBA at night (`--period nighttime`), or your own with `--neighbor-limit-dba`. These are common
values, not your ordinance, so look yours up. The trim is what the zone must be turned down to meet the limit exactly. It is never positive:
a compliant zone gets 0 dB and is not turned up.

```sh
python3 -m garage_audio.outdoor_patio_propagation_engine dsp-config --preset late_night_quiet_patio_limit
```

```yaml
# Patio zone, cut-only, by garage_audio.outdoor_patio_propagation_engine.
# Replace the device placeholders. Start with the volume down.
# Neighbor limit 45 dBA; playback at most 120 min.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  patio_trim:
    type: "Gain"
    parameters:
      gain: -4.394518
      scale: "dB"
  patio_bass_shelf:
    type: "Biquad"
    parameters:
      type: "Lowshelf"
      freq: 120.0
      q: 0.7
      gain: -6.0
  patio_delay:
    type: "Delay"
    parameters:
      delay: 0.0
      unit: "ms"
  patio_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -6.0
      soft_clip: true
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["patio_trim", "patio_bass_shelf", "patio_delay", "patio_limiter"]
# Lint: pass, 0 violations, 0 warnings.
```

The trim meets the limit **exactly**, with no margin. For one, set the limit 3 dB lower than the ordinance. dBC is reported but not
judged.

## Safety bounds

Everything outside these bounds is refused with exit code 2 and one line on stderr. Nothing is clamped silently.

| Value | Permitted |
|---|---|
| Distances | 0.1 to 1000 m |
| Temperature | -40 to 60 degrees C |
| Relative humidity | 1 to 100 % |
| Ground factor | 0 to 1 |
| Delay | 0 to 20 ms |
| Zone gain and shelf gain | 0 dB or less |
| Shelf Q | 0.1 to 0.7071 |
| Limiter | -12.0 to -0.1 dBFS |
| Playback | at most 240 min |

NaN, infinities and texts are refused too. `thresholds` lists every limit and default. The playback time is a comment in the YAML;
CamillaDSP does not enforce it. Each configuration goes through the [DSP linter](dsp-linter.md), and one with any violation or warning
is not printed. Replace the `hw:` placeholders before use.

## From Python

```python
from garage_audio.outdoor_patio_propagation_engine import analyze, dsp_config

profile = {'source_dba': 75.0, 'patio_m': 3.0, 'property_line_m': 15.0, 'ground_factor': 1.0}
print(analyze(profile)['compliance']['trim_db'])
print(dsp_config(profile)['yaml'])
```

An invalid value raises `PatioEngineError`, whose message starts with the name of the parameter.

## What is not modeled

- **Bass below 125 Hz.** A subwoofer is louder at the neighbor than this says, above all in dBC.
- **Fence and soft ground together.** Both are subtracted here, but ISO 9613-2 lets a barrier replace the ground effect. The result can be a
  few dB too quiet, and the report says so where it happens.
- **Wind and temperature layers.** Downwind or on a clear, still evening, sound carries further.
- **House walls** behind or beside the speaker, which can add about 3 dB each, and the directivity of the speaker.
- **ISO 9613-2 is made for longer distances.** In a small yard its ground term is a rough estimate.
- **Several zones at once.** Only the patio zone is predicted; the garage speakers add to it at the property line.

Measure at the property line with the music you play, and trust the meter over this page.
