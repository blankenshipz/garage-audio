# Crossover designer engine

**From speaker data to a checked CamillaDSP 4.1 configuration with one command.** Give the crossover engine the
sensitivities, the depths of the drivers and the port tuning. It works out filters, pads, delays and polarity, adds the
bands up, checks fixed safety limits, has the [DSP linter](dsp-linter.md) read the result, and only then prints YAML.

```sh
python3 -m garage_audio.crossover_designer_engine emit-yaml --preset 2-way-active-monitor > crossover.yml
```

- **Nothing to install.** It is Python 3.13 with the standard library only. Run it from the root of the repository.
- **No unsafe YAML.** A design with a violation gives exit status 1 and no configuration at all.
- **Read-only.** It plays nothing, opens no device and applies nothing. It writes a file only with `--out`.

**It is a starting point for a measurement, not a replacement for one.** The calculation assumes drivers that are flat and
on axis. It does not know the amplifier, the room or how loud you play. See [the limits](#what-it-does-not-know).

| You want to | Go to |
|---|---|
| Get a first design | [Quick start](#quick-start) |
| Know which output feeds which driver | [Topologies](#topologies) |
| Choose LR4, BW4 or another slope | [Alignments](#alignments) |
| Know what is refused, and why | [Safety limits](#safety-limits) |
| Copy a design close to yours | [Worked examples](#worked-examples) |
| Get it into CamillaDSP | [From design to CamillaDSP](#from-design-to-camilladsp) |
| Look up an option, a key or an exit status | [Command reference](#command-reference) |

The [crossover advisor](crossover-advisor.md) is the smaller tool: it suggests a corner frequency and checks a plan, but
writes no configuration.

## Quick start

1. Pick the preset that is closest to your system:

```console
$ python3 -m garage_audio.crossover_designer_engine presets
2.1-bookshelf-ported-sub     2.1           Bookshelf speakers on a bench and one ported 12-inch subwoofer
2.2-studio-dual-sealed-subs  2.2           Studio mains and a sealed subwoofer on each side
2-way-active-monitor         2-way-active  Bi-amplified monitor: ported 6.5-inch woofer and 1-inch dome
3-way-active-tower           3-way-active  Tri-amplified sealed tower: 10-inch woofer, 5-inch midrange, 1-inch dome
3-way-active-pa              3-way-active  Workshop PA: ported 15-inch woofer, 8-inch midrange, compression driver on a horn
```

2. Replace its values with those of your data sheets. Every option wins over the preset:

   ```sh
   python3 -m garage_audio.crossover_designer_engine design --preset 2-way-active-monitor \
     --sensitivity woofer=88 --sensitivity tweeter=93 --crossover 2400
   ```

3. If the verdict is `PASS`, or `WARN` with a warning you understand, run the same line with `emit-yaml` instead of
   `design`. Then follow [From design to CamillaDSP](#from-design-to-camilladsp).

The presets are generic archetypes, not products. The data sheet of your driver always wins.

## Topologies

Every topology takes stereo in: channel 0 is left and 1 is right. Outputs count from 0, so output 0 is usually the socket
marked 1. The mixer of the configuration carries the labels.

| Topology | Bands | Crossovers | Outputs |
|---|---|---|---|
| `2.1` | `sub`, `mains` | 1 | 0 `L`, 1 `R`, 2 `Sub` (left and right, each halved) |
| `2.2` | `sub`, `mains` | 1 | 0 `L`, 1 `R`, 2 `Sub_L`, 3 `Sub_R` |
| `2-way-active` | `woofer`, `tweeter` | 1 | 0 `Woofer_L`, 1 `Woofer_R`, 2 `Tweeter_L`, 3 `Tweeter_R` |
| `3-way-active` | `woofer`, `mid`, `tweeter` | 2 | 0 `Woofer_L`, 1 `Woofer_R`, 2 `Mid_L`, 3 `Mid_R`, 4 `Tweeter_L`, 5 `Tweeter_R` |

**Check this table against your wiring.** A tweeter on the output of a woofer gets the bass, and no software can see that.
See the [routing guide](guides/dac-channel-mapping-and-routing-guide.md).

Every output runs through the same chain:

```text
mixer (routing, polarity) -> pad and equalizer cuts -> subsonic, high-pass, low-pass -> delay -> limiter
```

## Alignments

| Alignment | Slope | One octave past the corner | At the crossover: each band, sum | Polarity | Choose it when |
|---|---|---|---|---|---|
| `LR2` | 12 dB/octave | 14.0 dB | -6 dB, 0 dB | **Inverted** | The drivers overlap widely and you want little phase shift |
| `LR4` | 24 dB/octave | 24.6 dB | -6 dB, 0 dB | Normal | **Always, unless you have a reason.** It is the default |
| `LR8` | 48 dB/octave | 48.2 dB | -6 dB, 0 dB | Normal | A driver misbehaves just past the crossover |
| `BW2` | 12 dB/octave | 12.3 dB | -3 dB, +3 dB | **Inverted** | You copy an existing design |
| `BW4` | 24 dB/octave | 24.1 dB | -3 dB, +3 dB | Normal | As a **subsonic** filter: it stays flat closest to its corner |
| `BS2` | 12 dB/octave | 9.8 dB | -3 dB, +2.7 dB | **Inverted** | The delay should be the same for all frequencies |
| `BS4` | 24 dB/octave | 13.4 dB | -3 dB, +1.7 dB | **Inverted** | The same, with a steeper slope in the end |

- **The corner** is the frequency you give: -6 dB for Linkwitz-Riley (LR), -3 dB for Butterworth (BW) and Bessel (BS).
- **The slope** is reached only far from the corner. Near half the sample rate, filters are steeper than in the table.
- **Polarity** is that of the upper band next to the lower one, for aligned drivers. In a 2.1 or 2.2 system the sub is
  inverted instead of the mains. In a 3-way system the midrange is inverted, and the tweeter is then right again.
- **`auto` is the default.** It tries every combination and takes the flattest sum, with as few inverted bands as
  possible. If you state the polarity of one band, the others are chosen to go with it.
- **Butterworth and Bessel crossovers give a warning**, because their bands add up to more than 0 dB.
- **Bessel sections lie below the corner**, and the linter counts those. A tweeter needs at least about 1020 Hz with `BS2`
  and 1290 Hz with `BS4`; a subsonic Bessel filter also needs a higher corner. LR4 has no such catch.

## Safety limits

No option changes these. Each is checked by the engine, and most are checked again by the linter.

| What | Limit | Why |
|---|---|---|
| Tweeter high-pass | 800 Hz or higher, 12 dB/octave or steeper | Bass destroys a tweeter in seconds |
| Tweeter below 2000 Hz | 24 dB/octave recommended, best LR4. Less is a warning, and a failure with `--strict` | A shallow slope lets too much through |
| Subsonic high-pass of a ported box | At least 18 Hz and 0.7 times the port tuning, whichever is higher | Below its tuning the port no longer holds the cone |
| Pads and equalizer | 0 dB or less | A boost uses up headroom and amplifier power |
| Limiter on every output | -12.0 to -0.1 dBFS, always the last step | The last protection before the DAC |
| Delays | 0.0 to 20.0 ms | A longer one is a typing error or a wrong unit |
| Play cap | More than 0, up to 240 minutes | The limit of this project for one play session |

**The floor of 800 Hz is not a recommendation.** Many domes need 2000 Hz or more. Use twice the resonance of the tweeter or
the lowest corner its maker allows, whichever is higher.

**CamillaDSP does not enforce the play cap.** It is a comment in the YAML; whatever plays the music must keep to it.

A design also fails if a filter is unstable, if two bands cancel at a crossover, if a filter does not fall as its order
says, if the sum is more than 3.5 dB from flat (`--flatness-tolerance` changes this one), or if the linter fails it.

## Worked examples

The output shown is what the command prints; `...` stands for lines that are left out.

### Garage 2.1 with a ported subwoofer

Bookshelf speakers of 87 dB, and a subwoofer of 90 dB tuned to 32 Hz that stands 35 cm further away than they do.

```console
$ python3 -m garage_audio.crossover_designer_engine design \
    --name "Garage 2.1" --topology 2.1 --crossover 80 --alignment LR4 \
    --sensitivity mains=87 --sensitivity sub=90 --offset-mm mains=0 --offset-mm sub=350 \
    --enclosure ported --port-tuning 32 --subsonic-hpf auto --subsonic-alignment BW4
Garage 2.1: 2.1 at 48000 Hz
Band     Outputs  Subsonic       High-pass      Low-pass        Pad dB  Delay ms  Polarity
sub      2        BW4 22.4 Hz    -              LR4 80 Hz        -3.00    0.0000  normal
mains    0,1      -              LR4 80 Hz      -                 0.00    1.0204  normal
Limiter -1 dBFS, play cap 240 minutes
Crossover 80 Hz, sub and mains: -0.61 dB normal, -8.84 dB inverted, -0.61 dB as designed; group delay 8.944 ms
Sum from 44.8 Hz to 20000 Hz: -0.79 dB to +0.00 dB, ripple 0.79 dB
Stopband sub highpass: 24.1 dB at 11.2 Hz, 24 dB/octave
Stopband sub lowpass: 24.6 dB at 160 Hz, 24 dB/octave
Stopband mains highpass: 24.6 dB at 40 Hz, 24 dB/octave
Verdict: PASS
  pass  tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
  pass  subsonic_highpass: The lowest band needs no more subsonic protection than it has.
  pass  cut_only: No pad or equalizer filter boosts.
  pass  delays: Every delay is from 0 to 20 ms.
  pass  limiter: The limiter ceiling is from -12 to -0.1 dBFS.
  pass  play_cap: The play cap is at most 240 minutes.
  pass  stability: Every pole is inside the unit circle.
  pass  polarity: No crossover cancels.
  pass  flatness: The bands add up to a flat sum.
  pass  stopband: Every filter falls as steeply as its order says.
  pass  dsp_linter: dsp_linter passes the CamillaDSP configuration.
dsp_linter: PASS
Read-only: nothing was applied and no sound was played.
```

- **Subsonic:** `auto` gives 0.7 x 32 = 22.4 Hz. Take the tuning from the data sheet, or measure it.
- **Pad:** the sub is 3 dB more sensitive, so it is cut by 3 dB. The least sensitive band stays at 0 dB.
- **Delay:** sound needs 1.02 ms for 35 cm, so the mains wait for the sub.
- **The dip of 0.79 dB** comes from the subsonic filter, which also turns the phase at 80 Hz a little.

### 2-way workshop monitor, bi-amplified

A woofer of 87 dB and a dome of 91 dB on one baffle. The acoustic centre of the woofer lies 28 mm behind that of the dome.

```console
$ python3 -m garage_audio.crossover_designer_engine design \
    --name "Workshop monitor" --topology 2-way-active --crossover 2200 --alignment LR4 \
    --sensitivity woofer=87 --sensitivity tweeter=91 --offset-mm woofer=28 --offset-mm tweeter=0 \
    --enclosure sealed
Workshop monitor: 2-way-active at 48000 Hz
Band     Outputs  Subsonic       High-pass      Low-pass        Pad dB  Delay ms  Polarity
woofer   0,1      -              -              LR4 2200 Hz       0.00    0.0000  normal
tweeter  2,3      -              LR4 2200 Hz    -                -4.00    0.0816  normal
Limiter -1 dBFS, play cap 240 minutes
Crossover 2200 Hz, woofer and tweeter: 0.00 dB normal, below -100 dB inverted, 0.00 dB as designed; group delay 0.289 ms
Sum from 20 Hz to 20000 Hz: +0.00 dB to +0.00 dB, ripple 0.00 dB
...
Verdict: PASS
...
dsp_linter: PASS
Read-only: nothing was applied and no sound was played.
```

The tweeter is cut by 4 dB and waits 0.08 ms. **With the wrong polarity, 2200 Hz would disappear**: a deep null instead of
0 dB. If your woofer is in a ported box, also give `--enclosure ported`, `--port-tuning` and `--subsonic-hpf`.

Before you connect a tweeter directly to an amplifier, read [Fit the
capacitor](guides/active-biamp-guide.md#2-fit-the-capacitor).

### 3-way PA or tower, tri-amplified

A ported 15-inch woofer, an 8-inch midrange, and a compression driver whose horn puts it 18 cm behind the front.

```console
$ python3 -m garage_audio.crossover_designer_engine design \
    --name "Garage PA" --topology 3-way-active --crossover 300 2000 --alignment LR4 \
    --sensitivity woofer=97 --sensitivity mid=99 --sensitivity tweeter=108 \
    --offset-mm woofer=60 --offset-mm mid=40 --offset-mm tweeter=180 \
    --enclosure ported --port-tuning 42 --subsonic-hpf 32 --subsonic-alignment BW4 --limiter -3
Garage PA: 3-way-active at 48000 Hz
Band     Outputs  Subsonic       High-pass      Low-pass        Pad dB  Delay ms  Polarity
woofer   0,1      BW4 32 Hz      -              LR4 300 Hz        0.00    0.3499  normal
mid      2,3      -              LR4 300 Hz     LR4 2000 Hz      -2.00    0.4082  normal
tweeter  4,5      -              LR4 2000 Hz    -               -11.00    0.0000  normal
Limiter -3 dBFS, play cap 240 minutes
Crossover 300 Hz, woofer and mid: -0.55 dB normal, -9.25 dB inverted, -0.55 dB as designed; group delay 2.488 ms
Crossover 2000 Hz, mid and tweeter: -0.20 dB normal, -13.52 dB inverted, -0.20 dB as designed; group delay 0.688 ms
Sum from 64 Hz to 20000 Hz: -0.57 dB to +0.00 dB, ripple 0.57 dB
...
Verdict: PASS
...
dsp_linter: PASS
Read-only: nothing was applied and no sound was played.
```

This is the preset `3-way-active-pa`. Now check what a midrange with swapped wires would do:

```console
$ python3 -m garage_audio.crossover_designer_engine verify --preset 3-way-active-pa --polarity mid=inverted
3-way-active-pa: 3-way-active at 48000 Hz
Crossover 300 Hz, woofer and mid: -0.55 dB normal, -9.25 dB inverted, -9.25 dB as designed; group delay -0.788 ms
Crossover 2000 Hz, mid and tweeter: -0.20 dB normal, -13.52 dB inverted, -0.20 dB as designed; group delay 0.688 ms
Sum from 64 Hz to 20000 Hz: -9.26 dB to +0.00 dB, ripple 9.26 dB
...
Verdict: FAIL
...
  fail  polarity: woofer and mid at 300 Hz cancel each other: their sum is -9.2 dB.
  fail  flatness: The sum is 9.26 dB from flat at 296.6 Hz; 3.5 dB is allowed.
...
dsp_linter: PASS
Recommended:
  - Change the polarity of the mid.
  - Check the polarity, sensitivities and offsets, use LR4, or move the crossovers apart.
Read-only: nothing was applied and no sound was played.
```

The exit status is 1. The polarity of the design assumes drivers whose plus is plus; compression drivers are not always
wired that way. If your measurement shows a hole at a crossover, look here first.

**Why LR4 at 2000 Hz, and not LR8?** The low-pass at 2000 Hz also turns the phase of the midrange at 300 Hz, where the
woofer has nothing like it. With LR8 the sum dips by 1.37 dB near 343 Hz, with LR4 by 0.57 dB. No polarity repairs that:
every other combination is off by more than 5 dB. Steep upper crossovers need corners that are far apart. The rest of the
dip comes from the subsonic filter.

A sealed tower is the preset `3-way-active-tower`.

### Two subwoofers, 2.2

Studio mains of 89 dB and a sealed sub of 86 dB on each side, 12 cm further away.

```console
$ python3 -m garage_audio.crossover_designer_engine design \
    --name "Dual subs" --topology 2.2 --crossover 90 --alignment LR4 \
    --sensitivity mains=89 --sensitivity sub=86 --offset-mm mains=0 --offset-mm sub=120 \
    --enclosure sealed
Dual subs: 2.2 at 48000 Hz
Band     Outputs  Subsonic       High-pass      Low-pass        Pad dB  Delay ms  Polarity
sub      2,3      -              -              LR4 90 Hz         0.00    0.0000  normal
mains    0,1      -              LR4 90 Hz      -                -3.00    0.3499  normal
Limiter -1 dBFS, play cap 240 minutes
Crossover 90 Hz, sub and mains: 0.00 dB normal, below -100 dB inverted, 0.00 dB as designed; group delay 5.352 ms
Sum from 20 Hz to 20000 Hz: +0.00 dB to +0.00 dB, ripple 0.00 dB
...
Verdict: PASS
...
dsp_linter: PASS
Read-only: nothing was applied and no sound was played.
```

Here the subs are the least sensitive band, so the mains are cut. Each sub plays its own side. For two subs that play the
same signal from different places in the room, see the [multi-sub optimizer](multisub-optimizer.md).

### A design that is refused

```console
$ python3 -m garage_audio.crossover_designer_engine emit-yaml --topology 2-way-active --crossover 600 --enclosure sealed
refused: the design has violations, so no YAML was written
  TWEETER_HPF_BELOW_FLOOR: The tweeter high-pass at 600 Hz is below the floor of 800 Hz.
  DSP_LINTER: Output 2 feeds a tweeter and has a high-pass at only 600 Hz; at least 800 Hz is needed.
  DSP_LINTER: Output 3 feeds a tweeter and has a high-pass at only 600 Hz; at least 800 Hz is needed.
```

The exit status is 1, and nothing is written.

## From design to CamillaDSP

1. **Design** until you agree with every value. Keep your values in a [spec file](#spec-file):

   ```sh
   python3 -m garage_audio.crossover_designer_engine design --spec my-speakers.json
   ```

2. **Verify** in a script. It has the same checks and the same exit status as `design`, without the table:

   ```sh
   python3 -m garage_audio.crossover_designer_engine verify --spec my-speakers.json --strict
   ```

3. **Write the YAML.** `--out` replaces the file as a whole or not at all, so a full disk cannot leave half a
   configuration. If a design is refused, an older file stays as it is:

   ```sh
   python3 -m garage_audio.crossover_designer_engine emit-yaml --spec my-speakers.json --out crossover.yml
   ```

4. **Fill in the devices.** Replace `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER`, and set `format` to one that
   your DAC takes.
5. **Let CamillaDSP check it.** This opens no device and plays nothing:

   ```sh
   camilladsp --check crossover.yml
   ```

6. **Lint it again after every change by hand.** The linter reads JSON:

   ```sh
   python3 -m garage_audio.crossover_designer_engine emit-yaml --spec my-speakers.json --json > design.json
   python3 -c "import json; print(json.dumps(json.load(open('design.json'))['config']))" > crossover.json
   garage-audio lint-dsp check crossover.json --speaker-mode biamp \
     --tweeter-channel Tweeter_L --tweeter-channel Tweeter_R
   ```

   For a ported box, add `--ported-sub-channel` for each of its outputs and `--port-tuning-hz`.
7. **Commission it with the tweeters disconnected.** Turn the amplifiers down, play one band at a time and check that each
   output feeds the right driver. The [commissioning runbook](guides/commissioning-runbook.md) has the whole order.
8. **Measure**, and correct the offsets, pads and polarity in the spec.

This is for a CamillaDSP that you run yourself. The audio worker of this project builds its own configuration and does not
load this file.

## Command reference

```text
python3 -m garage_audio.crossover_designer_engine COMMAND [options]
```

| Command | What it does |
|---|---|
| `design` | Shows every value of a design and the verdict |
| `verify` | Shows the crossovers, the sum and the verdict |
| `emit-yaml` | Prints the configuration, or writes it to `--out FILE`. A refusal goes to the standard error |
| `presets` | Lists the built-in specs |

`--json` works with all of them. With `emit-yaml` it gives `yaml`, `config`, `linter_report` and `design_summary`.

| Option | Meaning |
|---|---|
| `--spec FILE` or `--preset NAME` | Where to start; the other options replace its values |
| `--name TEXT` | Title of the design |
| `--topology NAME` | See [Topologies](#topologies) |
| `--sample-rate HZ` | 44100, 48000 (default) or 96000 |
| `--crossover HZ [HZ]` | One corner, or two for `3-way-active` |
| `--alignment NAME [NAME]` | One for all crossovers, or one for each. Default: LR4 |
| `--sensitivity BAND=DB` | Sensitivity of a driver, for all bands or none. It gives the pads |
| `--offset-mm BAND=MM`, `--offset-ms BAND=MS` | How far a driver lies behind the others. It gives the delays |
| `--pad BAND=DB`, `--delay BAND=MS`, `--polarity BAND=NAME` | Your own value instead of the calculated one. Polarity: `auto`, `normal`, `inverted` |
| `--enclosure NAME` | Box of the lowest band: `sealed` or `ported`. Without it, a warning |
| `--port-tuning HZ` | Tuning of its port |
| `--subsonic-hpf HZ` | Its subsonic high-pass, or `auto` for the lowest that is accepted |
| `--subsonic-alignment NAME` | Default: LR4 |
| `--limiter DBFS` | Ceiling. Default: -1 |
| `--play-minutes N` | Play cap. Default: 240 |
| `--flatness-tolerance DB` | Largest deviation of the sum, 0.1 to 12. Default: 3.5 |
| `--strict` | A tweeter below 2000 Hz with less than 24 dB/octave fails |

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | The verdict is `pass` or `warn` |
| 1 | A safety limit or another check failed. There is no configuration |
| 2 | The input cannot be used, such as an unknown option, `nan` or a missing file; or the output cannot be written |

The status stays the same if the reader of a pipe stops early, as in `design ... | head -3`. In a pipe the shell reports
the status of the last command, so use `set -o pipefail` in Bash.

### Spec file

A spec is a JSON object of up to 256 KiB. An unknown key is an error, so that a misspelled limit cannot be missed.

```json
{
  "name": "Workshop monitor",
  "topology": "2-way-active",
  "crossovers_hz": [2200],
  "alignment": "LR4",
  "enclosure": "ported",
  "port_tuning_hz": 45,
  "subsonic_hpf_hz": "auto",
  "subsonic_alignment": "BW4",
  "limiter_dbfs": -1.0,
  "bands": {
    "woofer": {"sensitivity_db": 87, "offset_mm": 28,
               "eq": [{"type": "Peaking", "freq_hz": 900, "q": 1.4, "gain_db": -2.5}]},
    "tweeter": {"sensitivity_db": 91}
  }
}
```

| Key | Option |
|---|---|
| `name`, `topology`, `sample_rate_hz`, `crossovers_hz`, `alignment`, `enclosure` | `--name`, `--topology`, `--sample-rate`, `--crossover`, `--alignment`, `--enclosure` |
| `port_tuning_hz`, `subsonic_hpf_hz`, `subsonic_alignment` | `--port-tuning`, `--subsonic-hpf`, `--subsonic-alignment` |
| `limiter_dbfs`, `play_minutes`, `flatness_tolerance_db`, `strict` | `--limiter`, `--play-minutes`, `--flatness-tolerance`, `--strict` |
| `bands` | An object for each band, with the keys below |
| `sensitivity_db`, `offset_mm`, `offset_ms`, `pad_db`, `delay_ms`, `polarity` | `--sensitivity`, `--offset-mm`, `--offset-ms`, `--pad`, `--delay`, `--polarity` |
| `eq` | Only here: up to 16 cuts of type `Peaking`, `Lowshelf` or `Highshelf` with `freq_hz`, `q` and `gain_db` |
| `highpass`, `lowpass` | Only here: another filter for one band, `{"freq_hz": 2500, "alignment": "LR4"}`, or `null` for none |

The sum does not include `eq`, because it corrects a driver that the calculation does not know.

### From Python

```python
from garage_audio.crossover_designer_engine import CrossoverSafetyError, design_crossover, preset_spec, to_yaml

spec = preset_spec('2-way-active-monitor')
spec['crossovers_hz'] = [2400]
design = design_crossover(spec)
print(design.report['verdict'], design.report['flatness']['max_deviation_db'])
yaml_text = to_yaml(design)

spec['crossovers_hz'] = [600]
try:
    to_yaml(design_crossover(spec))
except CrossoverSafetyError as error:
    print(error.violations)
```

A spec that cannot be used raises `CrossoverDesignError`. `to_camilladsp_config` gives the configuration as a dict.

## What it does not know

- **Your drivers.** Real ones have a response, a phase and a directivity of their own. The sum is that of ideal drivers.
- **The room**, which matters most in the bass.
- **Power and excursion.** The limiter ceiling protects the DAC from full scale, not a driver from a strong amplifier. Work
  out a ceiling with the [limiter advisor](limiter-advisor.md), and the travel of the cone with the
  [excursion advisor](driver-excursion-advisor.md).
- **Left and right are assumed equal** where one mono subwoofer plays both.
- **Whether the wiring is right.** Only a test at low level shows that.
