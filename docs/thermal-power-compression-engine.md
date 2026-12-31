# Thermal power compression engine

The first song hits hard. An hour later the same volume setting sounds tired, so somebody turns it up, and the voice coil gets hotter still.
That is **thermal power compression**: a loudspeaker turns most of its power into heat, hot wire has a higher resistance, and at the same
amplifier voltage a higher resistance takes less power. The engine calculates how hot the coil and the magnet get over a session, how many dB
that costs, and which trim and limiter keep the coil below the limit of its former. It then prints a checked CamillaDSP configuration with them.

The code is in `garage_audio/thermal_power_compression_engine.py` and needs only the Python standard library and this checkout. It is
**read-only**: it plays nothing, opens no audio device, uses no network and applies nothing.

**It is a calculation from the numbers you give it, not a measurement.** The data sheet of your driver comes first. See the [limits](#limits-of-the-model).

## Why it matters in a garage

- **The air is the last heat sink.** At 42 °C the coil starts 47 °C hotter than at -5 °C, and all of that is missing from its margin.
- **Sessions are long.** A coil heats up in seconds, but a magnet soaks up heat for an hour or more. A five minute test does not show it.
- **Party music is dense.** Compressed music carries 2.5 times the average power of dynamic rock at the same peaks.
- **A hot coil changes the sound.** Beside the lost level, Qts rises and the corners of a passive crossover move.

## Quick start

Run everything from the root of the checkout. Nothing has to be installed.

```sh
python3 -m garage_audio.thermal_power_compression_engine presets
```

```text
Presets:
  cool-garage-dynamic-rock         10 inch woofer with dynamic rock in a garage at 12 C
  summer-42c-garage-subwoofer      12 inch subwoofer with compressed bass music in a closed garage at 42 C
  compressed-edm-thermal-warn      12 inch PA woofer with compressed EDM close to its rated power at 30 C
  dome-tweeter-high-power-fail     1 inch dome tweeter with far too much compressed power
  pa-woofer-4hr-party-cap          15 inch PA woofer with rock for the whole play cap of 4 hours at 28 C
  winter-cold-garage-headroom      bookshelf woofer with acoustic music in a garage at -5 C
  aluminum-coil-midwoofer          6.5 inch midwoofer with an aluminum coil and rock at 22 C
  unsafe-overdrive-burnout-fail    subwoofer driven with a test tone far above its rated power at 35 C
```

Pick the one closest to your speaker and replace what you know. The exit status is 0 for PASS and WARN, 1 for FAIL and 2 for invalid input or an
output that cannot be written, so it works in scripts too.

| Command | What it does |
|---|---|
| `analyze` | Judges a driver over a session |
| `trajectory` | Shows temperature and loss over time; `--step-minutes` sets the interval |
| `compare` | Ranks two or more setups, the best first |
| `dsp-config` | Prints a linted CamillaDSP configuration with the safe trim and limiter |
| `presets` | Lists the presets |
| `thresholds` | Prints every limit and rule |

Every command takes `--json`. The first four also take `--preset NAME`, which may be repeated, `--all` or `--input FILE`.

All outputs on this page are complete, and `tests/thermal_power_compression_engine.py` compares each one with the real command.

## Presets

| Preset | Situation | Verdict |
|---|---|---|
| `cool-garage-dynamic-rock` | 10 inch woofer, rock, 12 °C, 2 hours | PASS |
| `summer-42c-garage-subwoofer` | 12 inch subwoofer, compressed bass music, 42 °C, 3 hours | WARN |
| `compressed-edm-thermal-warn` | 12 inch PA woofer, compressed EDM near its rating, 30 °C, 2 hours | WARN |
| `dome-tweeter-high-power-fail` | 1 inch dome tweeter with far too much power, 25 °C, 1 hour | FAIL |
| `pa-woofer-4hr-party-cap` | 15 inch PA woofer, rock, 28 °C, 4 hours | PASS |
| `winter-cold-garage-headroom` | Bookshelf woofer, acoustic music, -5 °C, 90 minutes | PASS |
| `aluminum-coil-midwoofer` | 6.5 inch midwoofer with an aluminum coil, rock, 22 °C, 2 hours | PASS |
| `unsafe-overdrive-burnout-fail` | Subwoofer with a test tone far above its rating, 35 °C, 1 hour | FAIL |

The presets are made-up examples of typical drivers, not products. See all of them side by side:

```sh
python3 -m garage_audio.thermal_power_compression_engine compare --all; echo "exit $?"
```

```text
Comparison: FAIL
  verdict  setup                              coil C  margin C  loss dB  safe W
  PASS     pa-woofer-4hr-party-cap              81.7     148.3     0.94   600.0
  PASS     cool-garage-dynamic-rock             57.1     142.9     0.59   150.0
  PASS     aluminum-coil-midwoofer              55.2     129.8     0.58    80.0
  PASS     winter-cold-garage-headroom           7.0     123.0    -0.23    60.0
  WARN     summer-42c-garage-subwoofer         155.1      44.9     1.85   469.1
  WARN     compressed-edm-thermal-warn         161.0      24.0     1.92   300.0
  FAIL     dome-tweeter-high-power-fail        219.8     -34.8     2.56    15.0
  FAIL     unsafe-overdrive-burnout-fail       411.6    -211.6     4.05   400.0
exit 1
```

The status is 1 because the worst verdict is a FAIL, which two of the presets are meant to be.

## Summer party: a closed garage at 42 °C

A 12 inch subwoofer plays compressed bass music for three hours behind a closed door:

```sh
python3 -m garage_audio.thermal_power_compression_engine analyze --preset summer-42c-garage-subwoofer; echo "exit $?"
```

```text
Thermal power compression: WARN (summer-42c-garage-subwoofer)
  Drive        1200 W peak, 6 dB crest, trim 0 dB: 301.4 W continuous of 500 W
  Session      180 min at 42 C
  Coil         155.1 C peak, 155.9 C steady, warn 160 C, max 200 C
  Magnet       100.0 C peak, 100.9 C steady
  Resistance   3.60 -> 5.51 ohm (+53.1 %)
  Compression  1.85 dB of power, up to 3.70 dB of SPL
  Max clean    118.7 -> 115.0 dB SPL peak at 1 m
  Qts          0.462 -> 0.679
  Safe drive   469.1 W continuous, limited by coil_temperature; trim 0.0 dB, limiter -0.1 dBFS
Checks:
  [PASS] coil: The coil reaches 155.1 C in 180 min and 155.9 C in the steady state; the kapton former warns at 160 C and ends at 200 C.
  [PASS] compression: The hot coil costs 1.85 dB of power and up to 3.70 dB of SPL.
  [PASS] power: The drive is 301.4 W continuous of 500 W rated.
  [WARN] magnet: The magnet structure reaches 100.0 C.
         Take breaks or move more air past the driver.
  [PASS] crossover: Re rises by 53.1 %. A passive first-order high-pass moves to 0.65 and a low-pass to 1.53 of its frequency.
Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. If a speaker smells hot or fades, turn it down and let it cool.
exit 0
```

How to read it:

1. **The power looks harmless.** 301 W of 500 W is well within the rating, and the coil still ends only 5 °C below its warning.
2. **The magnet is the reason for the WARN.** At 100 °C an ordinary neodymium magnet can lose strength for good. Breaks and moving air help.
3. **Up to 3.7 dB of SPL are gone.** Turning up to get them back makes the coil hotter.
4. **The rated power is not safe here.** In this heat the coil allows less than the 500 W on the label.

The curve shows the two speeds. Most of the heat comes in the first hour, and the magnet keeps climbing:

```sh
python3 -m garage_audio.thermal_power_compression_engine trajectory --preset summer-42c-garage-subwoofer --step-minutes 30
```

```text
Trajectory: WARN (summer-42c-garage-subwoofer)
  minutes   coil C  magnet C  Re ohm  power W  loss dB  SPL loss dB
        0     42.0      42.0    3.91    277.4     0.36         0.72
       30    130.0      71.3    5.16    210.4     1.56         3.12
       60    142.8      86.0    5.34    203.3     1.71         3.42
       90    149.3      93.4    5.43    199.9     1.78         3.57
      120    152.6      97.1    5.48    198.2     1.82         3.64
      150    154.2      99.0    5.50    197.3     1.84         3.68
      180    155.1     100.0    5.51    196.9     1.85         3.70
```

Would opening the door help? Try it with `--ambient-c 30`, or with music that breathes: `--program rock`.

## Winter session: a garage at -5 °C

A bookshelf woofer plays acoustic music for an hour and a half:

```sh
python3 -m garage_audio.thermal_power_compression_engine analyze --preset winter-cold-garage-headroom; echo "exit $?"
```

```text
Thermal power compression: PASS (winter-cold-garage-headroom)
  Drive        120 W peak, 14 dB crest, trim 0 dB: 4.8 W continuous of 60 W
  Session      90 min at -5 C
  Coil         7.0 C peak, 7.1 C steady, warn 100 C, max 130 C
  Magnet       0.5 C peak, 0.5 C steady
  Resistance   5.60 -> 5.31 ohm (-5.1 %)
  Compression  -0.23 dB of power, up to -0.45 dB of SPL
  Max clean    106.7 -> 107.1 dB SPL peak at 1 m
  Qts          0.404 -> 0.386
  Safe drive   60.0 W continuous, limited by rated_power; trim 0.0 dB, limiter -0.1 dBFS
Checks:
  [PASS] coil: The coil reaches 7.0 C in 90 min and 7.1 C in the steady state; the paper former warns at 100 C and ends at 130 C.
  [PASS] compression: The coil stays below 20 C: it takes 0.23 dB more power and gives up to 0.45 dB more SPL than at 20 C.
  [PASS] power: The drive is 4.8 W continuous of 60 W rated.
  [PASS] magnet: The magnet structure reaches 0.5 C.
  [PASS] crossover: Re falls by 5.1 %. A passive first-order high-pass moves to 1.05 and a low-pass to 0.95 of its frequency.
Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. If a speaker smells hot or fades, turn it down and let it cool.
exit 0
```

The coil never gets to 20 °C, the temperature for which resistance is specified. Its resistance is lower than on the data sheet, so it takes a
little *more* power, and the loss is negative. Two cautions remain: the amplifier sees that lower resistance, and the rated power does not grow
with the cold. The engine never recommends more than the rating. Thermal headroom also says nothing about cone excursion.

## PA event: four hours

Four hours, 240 minutes, is the longest session the engine accepts. This 15 inch woofer with rock has plenty of margin for all of it:

```sh
python3 -m garage_audio.thermal_power_compression_engine trajectory --preset pa-woofer-4hr-party-cap --step-minutes 60
```

```text
Trajectory: PASS (pa-woofer-4hr-party-cap)
  minutes   coil C  magnet C  Re ohm  power W  loss dB  SPL loss dB
        0     28.0      28.0    5.67    155.1     0.13         0.27
       60     74.0      45.0    6.67    132.0     0.84         1.67
      120     79.3      50.7    6.78    129.8     0.91         1.82
      180     81.1      52.7    6.82    129.0     0.93         1.87
      240     81.7      53.4    6.83    128.8     0.94         1.89
```

A longer session is refused instead of guessed:

```sh
python3 -m garage_audio.thermal_power_compression_engine analyze --preset pa-woofer-4hr-party-cap --session-minutes 241; echo "exit $?"
```

```text
error: session_minutes: must be a finite number from 1 to 240 min
exit 2
```

## Bi-amp: protecting a tweeter

A dome tweeter has a tiny coil. With 200 W peaks of compressed music it fails within the hour:

```sh
python3 -m garage_audio.thermal_power_compression_engine analyze --preset dome-tweeter-high-power-fail; echo "exit $?"
```

```text
Thermal power compression: FAIL (dome-tweeter-high-power-fail)
  Drive        200 W peak, 6 dB crest, trim 0 dB: 50.2 W continuous of 15 W
  Session      60 min at 25 C
  Coil         219.8 C peak, 219.8 C steady, warn 150 C, max 185 C
  Magnet       66.7 C peak, 66.7 C steady
  Resistance   5.20 -> 9.39 ohm (+80.5 %)
  Compression  2.56 dB of power, up to 5.13 dB of SPL
  Max clean    113.9 -> 108.8 dB SPL peak at 1 m
  Qts          0.692 -> 1.054
  Safe drive   15.0 W continuous, limited by rated_power; trim -5.3 dB, limiter -5.3 dBFS
Checks:
  [FAIL] coil: The coil reaches 219.8 C in 60 min and 219.8 C in the steady state; the aluminum former warns at 150 C and ends at 185 C.
         Set the trim to -5.3 dB and the limiter to -5.3 dBFS: at most 15.0 W continuous.
  [WARN] compression: The hot coil costs 2.56 dB of power and up to 5.13 dB of SPL.
         Do not turn up against the loss: that only heats the coil further.
  [FAIL] power: The drive is 50.2 W continuous of 15 W rated.
         Set the trim to -5.3 dB and the limiter to -5.3 dBFS: at most 15.0 W continuous.
  [PASS] magnet: The magnet structure reaches 66.7 C.
  [PASS] crossover: Re rises by 80.5 %. A passive first-order high-pass moves to 0.55 and a low-pass to 1.81 of its frequency.
Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. If a speaker smells hot or fades, turn it down and let it cool.
exit 1
```

The report names the correction. Apply the trim in the calculation first and look at the verdict again:

```sh
python3 -m garage_audio.thermal_power_compression_engine analyze --preset dome-tweeter-high-power-fail --trim-db -5.3 --limiter-dbfs -5.3; echo "exit $?"
```

```text
Thermal power compression: PASS (dome-tweeter-high-power-fail)
  Drive        200 W peak, 6 dB crest, trim -5.3 dB: 14.8 W continuous of 15 W
  Session      60 min at 25 C
  Coil         102.8 C peak, 102.8 C steady, warn 150 C, max 185 C
  Magnet       41.6 C peak, 41.7 C steady
  Resistance   5.20 -> 6.93 ohm (+33.4 %)
  Compression  1.25 dB of power, up to 2.50 dB of SPL
  Max clean    108.7 -> 106.2 dB SPL peak at 1 m
  Qts          0.692 -> 0.857
  Safe drive   15.0 W continuous, limited by rated_power; trim -5.3 dB, limiter -5.3 dBFS
Checks:
  [PASS] coil: The coil reaches 102.8 C in 60 min and 102.8 C in the steady state; the aluminum former warns at 150 C and ends at 185 C.
  [PASS] compression: The hot coil costs 1.25 dB of power and up to 2.50 dB of SPL.
  [PASS] power: The drive is 14.8 W continuous of 15 W rated.
  [PASS] magnet: The magnet structure reaches 41.6 C.
  [PASS] crossover: Re rises by 33.4 %. A passive first-order high-pass moves to 0.75 and a low-pass to 1.33 of its frequency.
Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. If a speaker smells hot or fades, turn it down and let it cool.
exit 0
```

Then let the engine write the configuration. A tweeter always gets the bi-amp layout with a high-pass:

```sh
python3 -m garage_audio.thermal_power_compression_engine dsp-config --preset dome-tweeter-high-power-fail --tweeter-hpf-hz 3000
```

```yaml
# Thermal protection for CamillaDSP 4: cut-only, and a limiter as the last step. Not applied.
# Replace the Stdin and Stdout devices by your own and check the outputs at a low level.
# Outputs from 0: woofer_left, woofer_right, tweeter_left, tweeter_right
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Stdin
    channels: 2
    format: S32_LE
  playback:
    type: Stdout
    channels: 4
    format: S32_LE
filters:
  thermal_trim:
    type: Gain
    parameters:
      gain: -5.3
      scale: dB
  woofer_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 3000.0
      order: 4
  tweeter_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 3000.0
      order: 4
  thermal_limiter:
    type: Limiter
    parameters:
      clip_limit: -5.3
      soft_clip: false
mixers:
  routing:
    channels:
      in: 2
      out: 4
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: 0.0
      - dest: 3
        sources:
          - channel: 1
            gain: 0.0
pipeline:
  - type: Mixer
    name: routing
  - type: Filter
    channels: [0, 1]
    names: [thermal_trim, woofer_lowpass]
  - type: Filter
    channels: [2, 3]
    names: [thermal_trim, tweeter_highpass]
  - type: Filter
    channels: [0, 1, 2, 3]
    names: [thermal_limiter]
```

The configuration has passed the [DSP linter](dsp-linter.md) with no warning, or it would not have been printed; `--json` also shows the `lint`
result. The devices are placeholders, so replace them by yours. The trim is on every output to keep the balance, and the limiter comes last.
**Nothing is applied.** Verify the outputs at a low level before you connect a tweeter.

You can lint it again yourself, and should after every change by hand. The linter command reads JSON:

```sh
python3 -m garage_audio.thermal_power_compression_engine dsp-config --preset dome-tweeter-high-power-fail --json > report.json
python3 -c "import json; json.dump(json.load(open('report.json'))['config'], open('tweeter.json', 'w'))"
python3 -m garage_audio.cli lint-dsp check tweeter.json --speaker-mode biamp --tweeter-channel 2 --tweeter-channel 3
```

For a system with a subwoofer add `--sub-delay-ms`, for example `--sub-delay-ms 4`. This adds a subwoofer output, its low-pass and a matching
high-pass for the mains.

## Crest factor

The crest factor is the distance between the peaks and the average. The average heats the coil: `P_rms = P_peak * 10^(-crest / 10)`.

| Material | `--program` | Crest factor | Average with 1000 W peaks |
|---|---|---|---|
| Sine or test tone | `test_tone` | 3 dB | 501 W |
| Compressed EDM or hip-hop | `compressed` | 6 dB | 251 W |
| Rock | `rock` | 10 dB | 100 W |
| Jazz or acoustic | `acoustic` | 14 dB | 40 W |

`--crest-factor-db` takes any value from 0 to 24 dB instead. If you are not sure, take the lower one.

## Thermal compression

For a copper coil, relative to 20 °C and at a constant amplifier voltage:

| Coil | Resistance, times Re at 20 °C | Loss of power | Loss of SPL, worst case |
|---|---|---|---|
| -5 °C | 0.90 | -0.45 dB | -0.90 dB |
| 20 °C | 1.00 | 0.00 dB | 0.00 dB |
| 60 °C | 1.16 | 0.63 dB | 1.27 dB |
| 100 °C | 1.31 | 1.19 dB | 2.37 dB |
| 130 °C | 1.43 | 1.56 dB | 3.12 dB |
| 160 °C | 1.55 | 1.90 dB | 3.81 dB |
| 200 °C | 1.71 | 2.32 dB | 4.65 dB |
| 230 °C | 1.83 | 2.61 dB | 5.23 dB |

The loss of SPL is twice the loss of power, because the efficiency above the resonance falls with the resistance as well. The engine warns from
2.5 dB of lost power and fails from 4 dB.

## Former limits

The former is the tube that carries the wire. With its glue it usually sets the limit. These are typical values:

| Former | Warn from | Fail from |
|---|---|---|
| `paper` | 100 °C | 130 °C |
| `aluminum` | 150 °C | 185 °C |
| `kapton` | 160 °C | 200 °C |
| `polyimide` | 160 °C | 200 °C |
| `fiberglass` | 180 °C | 230 °C |

Other rules: more than the rated power warns and more than 1.5 times fails, a magnet warns from 80 °C, and a passive crossover given with
`--passive-crossover-hz` warns if the resistance rises by more than 25 %.

## Safety bounds

A value outside is refused with exit status 2. It is never silently corrected. Both ends of a range are allowed.

| What | Field | Range |
|---|---|---|
| Trim, cut-only | `trim_db` | -60 to 0 dB |
| Shelf gain, cut-only | `shelf_gain_db` | -12 to 0 dB |
| Parametric EQ gain, cut-only | `gain_db` in `peq` | -24 to 0 dB |
| Shelf Q, so that it does not overshoot | `shelf_q` | 0.1 to 0.7071 |
| Limiter, always the last step | `limiter_dbfs` | -12 to -0.1 dBFS |
| Sweep level | `sweep_dbfs` | -60 to -12 dBFS |
| Level of a direct identify tone | `identify_dbfs` | -60 to -20 dBFS |
| High-pass of a bi-amped tweeter | `tweeter_hpf_hz` | 800 to 8000 Hz |
| Subwoofer delay | `sub_delay_ms` | 0 to 20 ms |
| Session | `session_minutes` | 1 to 240 min |

The remaining ranges and all rules:

```sh
python3 -m garage_audio.thermal_power_compression_engine thresholds
```

```text
Former limits:
  paper       warn 100 C, max 130 C
  aluminum    warn 150 C, max 185 C
  kapton      warn 160 C, max 200 C
  polyimide   warn 160 C, max 200 C
  fiberglass  warn 180 C, max 230 C
Crest factors:
  test_tone   3 dB
  compressed  6 dB
  rock        10 dB
  acoustic    14 dB
Verdict:
  compression: warn from 2.5 dB, fail from 4 dB
  power: warn above the rating, fail above 1.5 times the rating
  magnet: warn from 80 C
  passive crossover: warn above 25 % of Re
Ranges:
  peak_power_w          0.01 to 20000 W
  rated_power_w         0.5 to 20000 W
  re_20_ohm             0.1 to 100 ohm
  r_th_vc_c_per_w       0.01 to 20 C/W
  r_th_mag_c_per_w      0.01 to 20 C/W
  tau_vc_s              0.5 to 600 s
  tau_mag_s             30 to 36000 s
  sensitivity_db        70 to 115 dB
  crest_factor_db       0 to 24 dB
  ambient_c             -20 to 55 C
  session_minutes       1 to 240 min
  trim_db               -60 to 0 dB
  limiter_dbfs          -12 to -0.1 dBFS
  sweep_dbfs            -60 to -12 dBFS
  identify_dbfs         -60 to -20 dBFS
  qes                   0.05 to 10
  qms                   0.1 to 100
  passive_crossover_hz  20 to 20000 Hz
  tweeter_hpf_hz        800 to 8000 Hz
  sub_delay_ms          0 to 20 ms
  sub_lowpass_hz        40 to 200 Hz
  shelf_gain_db         -12 to 0 dB
  shelf_hz              20 to 500 Hz
  shelf_q               0.1 to 0.7071
  peq freq_hz           20 to 20000 Hz
  peq gain_db           -24 to 0 dB
  peq q                 0.1 to 10
```

## Your own speaker

Write what you know into a file, for example `my-woofer.json`:

```json
{
  "preset": "cool-garage-dynamic-rock",
  "peak_power_w": 300,
  "rated_power_w": 120,
  "re_20_ohm": 5.6,
  "former": "aluminum",
  "ambient_c": 38,
  "program": "compressed",
  "dsp": {"peq": [{"freq_hz": 63, "gain_db": -4, "q": 2}]}
}
```

```sh
python3 -m garage_audio.thermal_power_compression_engine analyze --input my-woofer.json
python3 -m garage_audio.thermal_power_compression_engine dsp-config --input my-woofer.json
```

Fields come from the file first and from its preset otherwise, and options on the command line replace both. Unknown fields, keys that are there
twice and numbers written as text are refused. `compare` takes a list of such objects.

`peak_power_w` is the peak power of the amplifier at 0 dBFS into `re_20_ohm`, the DC resistance of the coil. The thermal resistances and time
constants are rarely on a data sheet; start with those of the preset closest in size and treat the result as an estimate.

From Python:

```python
from garage_audio.thermal_power_compression_engine import analyze_thermal, build_dsp_config, render_yaml

report = analyze_thermal('summer-42c-garage-subwoofer', ambient_c=30)
print(report['verdict'], report['safe_drive']['recommended_trim_db'])
print(render_yaml(build_dsp_config('summer-42c-garage-subwoofer')))
```

## Limits of the model

- It has two parts, the coil and the magnet structure, each with one thermal resistance and one time constant. Both start at ambient temperature.
- The impedance is taken as the DC resistance. Near the resonance it is higher, and the coil takes less power.
- Cooling by the moving cone and a garage that warms up during the party are not calculated. Enter the temperature you expect at the end.
- The trim holds the average power only for the crest factor you gave. A limiter caps peaks, so denser music under the same limiter is hotter.
- The safe drive covers heat alone. Excursion, clipping and your ears have their own limits.

The [thermal compression advisor](thermal-compression-advisor.md) answers similar questions with a different model and different presets. This engine
adds the separate magnet, the verdict on it, and the CamillaDSP output. Results can differ.

If a speaker smells hot or fades, turn it down and let it cool, whatever a calculation says.

## Try it today

1. **Run the preset closest to your garage**, then change `--ambient-c` and `--program` to your next party.
2. **Generate a configuration** with `dsp-config` and [lint it](#bi-amp-protecting-a-tweeter) again after your own changes.
3. **Run the tests** and see for yourself that this page matches the code:

   ```sh
   python3 scripts/run-synthetic-tests thermal_power_compression_engine.py
   ```

4. **Tell us how it went.** Did the calculation match what you heard or measured? Open an [issue](https://github.com/blankenshipz/garage-audio/issues)
   with your setup and the output of `--json`.
5. **Add your driver.** Presets with measured thermal values are welcome as a [pull request](https://github.com/blankenshipz/garage-audio/pulls).
