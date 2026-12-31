# Amplifier power, breaker load and summer heat

An amplifier in a garage shares its circuit with a shop vac, a heater or a compressor, and in summer it sits in 40 C
air. This tool answers three questions:

* Does the circuit carry the audio rack and the tools together?
* Does the heatsink stay below its limit?
* If not, how far must the music be turned down, or is turning it down no help at all?

It only calculates. It opens no audio device or network connection and changes nothing. It needs Python and this
repository, no other packages.

> [!WARNING]
> These are planning figures, not an inspection. Real currents are on the nameplates. Let a licensed electrician do
> all work on fixed wiring. Never replace a breaker by a larger one to stop it from tripping.

## Quick start

```console
$ python3 -m garage_audio.amp_power_breaker_engine presets
dedicated_20a_class_d_rack          pass     Class-D rack with PFC alone on a 20 A circuit
shared_15a_with_shop_vac_and_leds   warn     Class-D stereo amplifier, shop vac and LED lights on one 15 A circuit
summer_40c_class_ab_thermal_derate  warn     Class-AB amplifier with compressed music in a 40 C garage
space_heater_breaker_overload       fail     1500 W space heater on the 15 A circuit of the audio rack
unsafe_invalid_efficiency           refused  an amplifier that gives more than it takes, which is refused
unsafe_positive_gain_boost          refused  a request for a digital boost of 3 dB, which is refused
```

`analyze` gives the whole report. Any other option replaces a value of the preset; `--json` prints every quantity.

```console
$ python3 -m garage_audio.amp_power_breaker_engine analyze --preset summer_40c_class_ab_thermal_derate
Verdict: WARN
  [warn] heatsink_too_hot: The heatsink would reach 86.8 C, above its 80 C limit.
Amplifier: class_ab, 2 x 200 W, crest factor 6 dB
  audio 100.5 W, AC input 217.5 W, heat 117.0 W
Circuit: 120 V, 20 A breaker, 12 AWG, 15 m
  audio 2.79 A (peak 9.19 A), server/DAC 0.77 A
  overhead_leds 0.74 A (start 7.4 A)
  total 4.30 A of 16.0 A (NEC 80 %)
  worst start 17.4 A, trip risk low
  voltage drop 0.67 V (0.56 %)
Heatsink: 86.8 C at 40 C ambient, margin -6.8 C
Trim: -1.3 dB (trim_required)
  after it: 3.74 A, heatsink 79.9 C
```

For your own garage:

```bash
python3 -m garage_audio.amp_power_breaker_engine analyze \
  --amp-class class_d --rated-watts 250 --channels 2 --crest-db 12 --ambient-c 35 \
  --breaker-a 15 --wire-awg 14 --run-length-m 18 --server-watts 60 \
  --tool shop_vac --tool overhead_leds=60
```

`--tool NAME=WATTS` sets the running watts of a tool. `--no-tools` drops those of a preset.

## Shared 15 A and 20 A circuits

The NEC lets a breaker carry 80 % of its rating as continuous load, which is anything that runs for three hours or
more. A long listening session is that.

| Breaker | Continuous limit | At 120 V | Copper wire |
| --- | --- | --- | --- |
| 15 A | 12.0 A | 1440 W | 14 or 12 AWG |
| 20 A | 16.0 A | 1920 W | 12 AWG only |

14 AWG wire on a 20 A breaker is refused.

Every load counts as continuous here, a door opener too. That is stricter than the code, and it means that the result
still holds on the day when everything runs at once.

A 1500 W space heater takes 12.5 A. That alone is over the limit of a 15 A circuit, before the first watt of music:

```console
$ python3 -m garage_audio.amp_power_breaker_engine analyze --preset space_heater_breaker_overload
Verdict: FAIL
  [fail] non_audio_overload: The server and tools alone draw 14.01 A of the 12.0 A limit. No trim fixes that: move or switch off tools.
  [fail] nec_continuous_exceeded: The circuit carries 14.92 A, above the NEC 80 % limit of 12.0 A.
  [warn] breaker_trip_risk: The breaker may trip (high risk): with every tool starting at once 25.6 A flow, 1.7 times its rating. Start tools one at a time.
  [warn] voltage_sag: The voltage sags by 3.1 %, above the 3 % guideline. Use a shorter run or thicker wire.
Amplifier: class_ab, 2 x 100 W, crest factor 12 dB
  audio 12.6 W, AC input 71.0 W, heat 58.4 W
Circuit: 120 V, 15 A breaker, 14 AWG, 15 m
  audio 0.91 A (peak 4.91 A), server/DAC 0.77 A
  space_heater 12.50 A (start 12.5 A)
  overhead_leds 0.74 A (start 7.4 A)
  total 14.92 A of 12.0 A (NEC 80 %)
  worst start 25.6 A, trip risk high
  voltage drop 3.71 V (3.09 %)
Heatsink: 34.2 C at 5 C ambient, margin +45.8 C
Trim: -40.0 dB (unfixable_by_trim)
  after it: 14.65 A, heatsink 30.0 C
```

`unfixable_by_trim` means that turning the music down does not help. Move the heater to another circuit.

### Currents

Current is watts / (volts x power factor), for the amplifier, the server and every tool. The power factor is always
applied. An amplifier without power factor correction (PFC) counts with 0.65, one with it (`--pfc`) with 0.95, and the
server and DAC with 0.65.

| Tool | Running watts | Start-up multiplier | Power factor |
| --- | --- | --- | --- |
| `air_compressor` | 1200 | 6 | 0.85 |
| `shop_vac` | 1000 | 5 | 0.90 |
| `space_heater` | 1500 | 1 | 1.00 |
| `overhead_leds` | 80 | 10 | 0.90 |
| `garage_door_opener` | 350 | 4 | 0.70 |
| `battery_charger` | 120 | 2 | 0.65 |

These are typical values. Use the nameplate of your tool.

### Start-up current and trip risk

Motors draw several times their running current while they start. The tool adds up the worst case, in which all tools
start in the same moment during a musical peak, and compares it with the breaker rating:

| Trip risk | Start-up current |
| --- | --- |
| low | up to 1 x the rating |
| moderate | up to 3 x |
| high | up to 5 x, or a steady load above the 80 % limit |
| severe | above 5 x, or a steady load above the rating |

A trim does not cure start-up current. Start tools one at a time, and before the music. The switch-on surge of the
amplifier itself is not included.

### Voltage drop

Drop = 2 x current x resistance per metre x one-way length. Copper at 20 C has 0.008286 ohm/m in 14 AWG and 0.005211
ohm/m in 12 AWG; warm wire has a little more. The NEC advises at most 3 % on a branch circuit. That is advice, so more
than 3 % is a warning and does not change the trim.

```console
$ python3 -m garage_audio.amp_power_breaker_engine analyze --preset shared_15a_with_shop_vac_and_leds
Verdict: WARN
  [warn] breaker_trip_risk: The breaker may trip (high risk): with every tool starting at once 62.0 A flow, 4.1 times its rating. Start tools one at a time.
  [warn] voltage_sag: The voltage sags by 3.2 %, above the 3 % guideline. Use a shorter run or thicker wire.
Amplifier: class_d, 2 x 250 W, crest factor 12 dB
  audio 31.5 W, AC input 51.8 W, heat 20.3 W
Circuit: 120 V, 15 A breaker, 14 AWG, 20 m
  audio 0.66 A (peak 7.49 A), server/DAC 0.77 A
  shop_vac 9.26 A (start 46.3 A)
  overhead_leds 0.74 A (start 7.4 A)
  total 11.43 A of 12.0 A (NEC 80 %)
  worst start 62.0 A, trip risk high
  voltage drop 3.79 V (3.16 %)
Heatsink: 44.2 C at 28 C ambient, margin +35.8 C
Trim: 0.0 dB (not_needed)
```

## Heat: Class-D and Class-AB in a 40 C garage

What an amplifier takes from the wall and does not send to the speakers becomes heat:

* average audio power = rated watts x channels x utilization x 10^((gain - crest factor) / 10)
* AC input = audio power / efficiency + idle watts
* heat = AC input - audio power
* heatsink temperature = ambient + heat x thermal resistance of the heatsink

| Class | Efficiency | Idle watts |
| --- | --- | --- |
| `class_d` | 88 % | 8 per channel |
| `class_h` | 75 % | 15 per channel |
| `class_ab` | 60 % | 25 per channel |
| `class_a` | 25 % | rated watts x channels / efficiency |

The summer example above, with 100 W of audio, makes 117 W of heat in Class-AB. The same music from a Class-D
amplifier makes 30 W and needs no trim:

```console
$ python3 -m garage_audio.amp_power_breaker_engine analyze --preset summer_40c_class_ab_thermal_derate --amp-class class_d
Verdict: PASS
Amplifier: class_d, 2 x 200 W, crest factor 6 dB
  audio 100.5 W, AC input 130.2 W, heat 29.7 W
Circuit: 120 V, 20 A breaker, 12 AWG, 15 m
  audio 1.67 A (peak 6.03 A), server/DAC 0.77 A
  overhead_leds 0.74 A (start 7.4 A)
  total 3.18 A of 16.0 A (NEC 80 %)
  worst start 14.2 A, trip risk low
  voltage drop 0.50 V (0.41 %)
Heatsink: 51.9 C at 40 C ambient, margin +28.1 C
Trim: 0.0 dB (not_needed)
```

Three things to know:

* **Crest factor.** Music is mostly far below its peaks: 12 dB for dynamic music, 6 dB for compressed EDM or rock. The
  rated power counts as the peak, so 3 dB, the usual figure for a sine, gives *half* the rated power. For a bench test
  with a sine at full rated power use `--crest-db 0.01`.
* **Efficiency.** The figure of a class is for loud playing. A real Class-AB amplifier is less efficient at low level.
  If you can measure the draw with your music, set `--efficiency` and `--quiescent-watts` to match it.
* **Class-A.** It draws its full current all the time and is hottest without music. So its idle draw alone decides
  whether the heatsink stays cool, and a trim hardly helps. The formula adds the signal on top, which overestimates.

## The trim

The trim is the smallest cut that keeps both the circuit within 80 % and the heatsink within its limit:

* heat limit: audio power = ((heatsink limit - ambient) / thermal resistance - idle watts) x efficiency /
  (1 - efficiency)
* breaker limit: audio power = ((80 % limit - other currents) x volts x power factor - idle watts) x efficiency
* trim = 10 x log10(smaller limit / present audio power), at most 0 dB, rounded down to 0.1 dB

It comes on top of a gain that you ask for with `--gain-db`. More heat or more tools never give a smaller cut.

| Status | Meaning |
| --- | --- |
| `not_needed` | 0 dB |
| `trim_required` | the trim fixes both limits |
| `unfixable_by_trim` | the tools, the idle draw or the air alone are too much, or it would take more than 40 dB; the trim is then -40 dB, practically muted |

`dsp` prints the trim and a limiter as a CamillaDSP configuration:

```console
$ python3 -m garage_audio.amp_power_breaker_engine dsp --preset summer_40c_class_ab_thermal_derate
# python3 -m garage_audio.amp_power_breaker_engine: cut-only safety trim. Placeholder device names: replace them.
# Verdict: WARN. Trim -1.3 dB (trim_required) on top of the requested 0 dB.
# [warn] The heatsink would reach 86.8 C, above its 80 C limit.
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
  safety_trim:
    type: "Gain"
    parameters:
      gain: -1.3
      scale: "dB"
      inverted: false
      mute: false
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
pipeline:
  - type: "Filter"
    channels:
      - 0
      - 1
    names:
      - "safety_trim"
      - "output_limiter"
```

Replace the device names, and put the gain and the limiter into your own configuration; this one has no crossover. The
trim only works if all music for the amplifier goes through it. With `--shelf-gain-db`, `--shelf-q` and `--shelf-hz`
it also has a low-shelf cut, which the power figures leave out.

## Check a file

`check FILE.json` reads the same values from a JSON object. `preset` is optional:

```json
{
  "amp_class": "class_ab",
  "rated_rms_watts": 150,
  "channels": 2,
  "quiescent_watts": 45,
  "heatsink_rth_c_per_w": 0.4,
  "max_heatsink_c": 80,
  "ambient_c": 38,
  "crest_db": 6,
  "breaker_a": 20,
  "wire_awg": 12,
  "run_length_m": 12,
  "server_dac_watts": 60,
  "tools": {"overhead_leds": {}, "air_compressor": {"watts": 1100, "inrush_multiplier": 5}}
}
```

The file describes one amplifier with its own heatsink. Add the average draw of other amplifiers to
`server_dac_watts`, and check each of them alone for its heat.

## Safety bounds

These are refused, never corrected:

* an efficiency of 0 or less, or above 1
* a rated power, crest factor, voltage or breaker of 0 or less
* a voltage other than 120 or 240 V, a breaker other than 15 or 20 A, and wire that is too thin for the breaker
* a digital gain or shelf gain above 0 dB
* a shelf Q above 0.7071
* a limiter outside -12.0 to -0.1 dBFS
* an unknown amplifier class, tool or field, and values that are true, false, NaN or infinite where a number belongs

```console
$ python3 -m garage_audio.amp_power_breaker_engine analyze --preset unsafe_positive_gain_boost
error: digital_gain_db: must be a finite number from -100 to 0 dB
```

```console
$ python3 -m garage_audio.amp_power_breaker_engine analyze --preset unsafe_invalid_efficiency
error: efficiency: must be a finite number from 0.01 to 1
```

A configuration is printed only if the DSP linter finds no violation and no warning in it.

| Exit status | Meaning |
| --- | --- |
| 0 | a result, whatever its verdict: a FAIL verdict exits with 0 too, so scripts must read `verdict` |
| 2 | refused or invalid |

## See also

* [Power and grounding advisor](power-grounding-advisor.md): switch-on order, hum and ground loops
* [Rack thermal advisor](rack-thermal-advisor.md): airflow and cooling of the rack
* [Amplifier headroom engine](amp-headroom-engine.md): matching amplifiers to speakers
