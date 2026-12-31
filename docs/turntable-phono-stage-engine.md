# Turntable phono stage engine

Put a turntable in the garage and three things go wrong that no volume knob fixes: a long cable makes the treble harsh, a record warp
drives a ported subwoofer to its stops, and a pop clips the USB interface. This engine calculates all three from the numbers on your data
sheets, says what to change, and prints a CamillaDSP configuration with a rumble high-pass and a limiter that you can start from.

It needs Python and nothing else: no packages, no audio device, no network. It is **read-only**: it plays, writes and applies nothing.

**These are estimates from stated values, not measurements.** Nothing on this page was measured on a real turntable. See the
[limits](#limits-and-assumptions).

| You want to | Go to |
|---|---|
| Try it now | [Try it in one minute](#try-it-in-one-minute) |
| Tame a harsh MM cartridge | [Walkthrough 1](#walkthrough-1-a-harsh-mm-cartridge-on-a-long-cable) |
| Stop the woofer from pumping | [Walkthrough 2](#walkthrough-2-a-ported-subwoofer-and-warped-records) |
| Set the gain into a USB interface | [Walkthrough 3](#walkthrough-3-clicks-and-pops-into-a-usb-interface) |
| Enter your own turntable | [Your own turntable](#your-own-turntable) |
| Look up a value | [Loading](#loading-reference), [arm](#tonearm-reference), [gain](#gain-reference), [safety bounds](#safety-bounds) |
| Script it | [Command line](#command-line), [Python](#from-python) |

## Try it in one minute

Run the commands from the root of the checkout. The block after a command is its real output, and a test compares every one of them.

```sh
python3 -m garage_audio.turntable_phono_stage_engine presets
```

```text
mm-cartridge-ideal-150pf          PASS  MM cartridge, 150 pF in all, medium arm, 40 dB gain and a sealed subwoofer
mm-long-cable-500pf-bright-warn   WARN  The same MM cartridge on a long cable, 500 pF in all: a treble peak near 9 kHz
mc-low-output-62db-gain           PASS  Low-output MC with 100 ohm load, 62 dB gain and a heavier arm
heavy-tonearm-subsonic-warp-warn  WARN  Soft MM cartridge on a heavy arm: the resonance is at the frequency of record warps
hot-preamp-adc-clipping-fail      FAIL  Loud MM cartridge with 55 dB of gain into a +10 dBu line input
ported-garage-sub-rumble-hpf      PASS  MM chain into a ported garage subwoofer tuned to 32 Hz, with a 25 Hz rumble high-pass
dj-high-output-mm-pro-interface   PASS  High-output DJ cartridge into an interface with a +22 dBu line input
unsafe-missing-rumble-hpf-fail    FAIL  MM chain into a ported subwoofer without any rumble high-pass
```

Each preset is a complete, made-up chain. Pick the one closest to yours and replace single values:

```sh
python3 -m garage_audio.turntable_phono_stage_engine analyze --preset ported-garage-sub-rumble-hpf --c-cable-pf 150
```

```text
ported-garage-sub-rumble-hpf: PASS
Loading: PASS
  230 pF, resonance 14.84 kHz, Q 1.00, peak +1.23 dB at 10.58 kHz
  1k +0.0, 2k +0.1, 5k +0.4, 8k +1.0, 10k +1.2, 12k +1.1, 15k -0.0, 18k -2.2, 20k -3.8 (dB)
  Target capacitance 126 pF (50 to 317 pF)
  [PASS] LOADING_OK: 230 pF and 500 mH resonate at 14.8 kHz with a Q of 1.00; 15 kHz is at -0.0 dB.
Tonearm: PASS
  18 g, resonance 9.69 Hz, ideal
  [PASS] ARM_RESONANCE_OK: 18 g and 15 cu resonate at 9.7 Hz, within 8 to 12 Hz.
Gain: PASS
  Nominal 0.5 Vrms, -3.8 dBu, -6.0 dBV, -21.8 dBFS
  Music peaks -9.8 dBFS, clicks -1.8 dBFS, click headroom 21.8 dB (adc)
  [PASS] HEADROOM_OK: Nominal level -21.8 dBFS; the ADC clips 21.8 dB above it.
Rumble: PASS
  [PASS] RUMBLE_OK: A rumble high-pass at 25 Hz is in place.

Read-only: nothing was changed. These are estimates from stated values and do not replace a measurement. Turn the amplifiers off before you change cables, loads or a DSP configuration, and start again at a low volume.
```

`PASS` means that the stated values fit together. `WARN` works but can be better. `FAIL` is something to correct before you play a record.
Only the parts whose values you give are judged; the others are listed under `Not judged` and **never count as passed**.

## Who this is for

- **You run the turntable across the garage** and wonder whether the cable is the reason for the harsh treble.
- **You own a ported subwoofer** and see its cone move while no bass is playing.
- **You digitize records** and want the level right before the first side, not after the tenth.
- **You DJ with high-output cartridges** into an interface with a line input.
- **You change cartridges** and want to know whether the arm suits the new one before you buy it.

## Walkthrough 1: a harsh MM cartridge on a long cable

An MM cartridge is a coil of about half a henry. With the capacitance of tonearm wire, cable and preamp input it forms a resonant circuit,
and every meter of cable moves the resonance down into the music. Here are 370 pF of cable on a preamp with 100 pF:

```sh
python3 -m garage_audio.turntable_phono_stage_engine loading --preset mm-long-cable-500pf-bright-warn
```

```text
mm-long-cable-500pf-bright-warn: WARN
Loading: WARN
  500 pF, resonance 10.07 kHz, Q 1.44, peak +3.68 dB at 8.85 kHz
  1k +0.0, 2k +0.2, 5k +1.5, 8k +3.5, 10k +3.3, 12k +0.8, 15k -4.0, 18k -7.9, 20k -10.1 (dB)
  Target capacitance 126 pF (50 to 317 pF)
  [WARN] HF_PEAK: 500 pF and 500 mH resonate at 10.1 kHz with a Q of 1.44: the treble peaks by +3.7 dB at 8.9 kHz, which sounds harsh.
         Aim for 126 pF in all (50 to 317 pF); now it is 500 pF. Arm wire and preamp input alone have 130 pF: use the shortest cable, of at most 187 pF, and lower the setting of the preamp if it has one.
  [WARN] HF_ROLLOFF: The treble falls early: -4.0 dB at 15 kHz and -10.1 dB at 20 kHz.
         Aim for 126 pF in all (50 to 317 pF); now it is 500 pF. Arm wire and preamp input alone have 130 pF: use the shortest cable, of at most 187 pF, and lower the setting of the preamp if it has one.
  [WARN] RESONANCE_IN_BAND: 500 pF and 500 mH resonate at 10.1 kHz with a Q of 1.44, below the 12 kHz that keep it out of the music.
         Aim for 126 pF in all (50 to 317 pF); now it is 500 pF. Arm wire and preamp input alone have 130 pF: use the shortest cable, of at most 187 pF, and lower the setting of the preamp if it has one.

Read-only: nothing was changed. These are estimates from stated values and do not replace a measurement. Turn the amplifiers off before you change cables, loads or a DSP configuration, and start again at a low volume.
```

The treble first rises by 3.7 dB and then falls away, which is why this sounds harsh and dull at once. The advice says what the cable may
have. Move the preamp next to the turntable, so that the long run is at line level, and check again:

```sh
python3 -m garage_audio.turntable_phono_stage_engine loading --preset mm-long-cable-500pf-bright-warn --c-cable-pf 60 --c-preamp-pf 50
```

```text
mm-long-cable-500pf-bright-warn: PASS
Loading: PASS
  140 pF, resonance 19.02 kHz, Q 0.78, peak +0.15 dB at 8.33 kHz
  1k +0.0, 2k +0.0, 5k +0.1, 8k +0.2, 10k +0.1, 12k -0.0, 15k -0.6, 18k -1.6, 20k -2.5 (dB)
  Target capacitance 126 pF (50 to 317 pF)
  [PASS] LOADING_OK: 140 pF and 500 mH resonate at 19.0 kHz with a Q of 0.78; 15 kHz is at -0.6 dB.

Read-only: nothing was changed. These are estimates from stated values and do not replace a measurement. Turn the amplifiers off before you change cables, loads or a DSP configuration, and start again at a low volume.
```

What to do in the garage:

1. Look up the inductance and resistance of the coil, and the capacitance per meter of the cable. Common cables have 50 to 150 pF per meter.
2. Turn the amplifiers off before you unplug anything.
3. Shorten the **phono** cable, not the line cable. Then use the capacitance switches of the preamp, if it has any.
4. If you cannot change the cable, `--auto-hf-compensation` of `dsp-config` fits a cut to the peak. It only ever cuts, so the lost top octave
   does not come back. A shorter cable is always better.

## Walkthrough 2: a ported subwoofer and warped records

Below its port tuning, a ported subwoofer has nothing that holds the cone back. Record warps are at a few hertz, exactly there, and a soft
cartridge on a heavy arm even amplifies them:

```sh
python3 -m garage_audio.turntable_phono_stage_engine analyze --m-arm-g 25 --m-cart-g 7 --compliance-cu 25 --enclosure ported --port-tuning-hz 32
```

```text
chain: FAIL
Tonearm: WARN
  32.5 g, resonance 5.58 Hz, low
  [WARN] ARM_RESONANCE_LOW: 32.5 g and 25 cu resonate at 5.6 Hz: warped records excite it, which pumps the woofers and can bottom a ported subwoofer.
         Use a lighter arm or headshell, or a stiffer cartridge: 7.0 to 15.8 g in all suit this one. Keep a rumble high-pass in place.
Rumble: FAIL
  [FAIL] RUMBLE_HPF_MISSING: A ported subwoofer without a rumble high-pass: below the port tuning nothing holds the cone back, and record warps can bottom it.
         Use the configuration of dsp-config, which always has a rumble high-pass at 20 to 30 Hz.
Not judged: loading, gain

Read-only: nothing was changed. These are estimates from stated values and do not replace a measurement. Turn the amplifiers off before you change cables, loads or a DSP configuration, and start again at a low volume.
```

The arm is a compromise that you may live with. The missing high-pass is not. `dsp-config` prints a configuration that has one:

```sh
python3 -m garage_audio.turntable_phono_stage_engine dsp-config --enclosure ported --port-tuning-hz 32
```

```yaml
# Turntable rumble high-pass and limiter for CamillaDSP 4.1, topology 2.1.
# Cut-only. Checked by dsp_linter: 0 warnings.
# Session limits: sweeps at most -12 dBFS, direct identification at most -20 dBFS, 240 minutes.
# The chain FAILS without this high-pass: keep it in place whenever the turntable plays.
# Replace both device placeholders, and keep the volume down for the first start.
title: "Turntable input, 2.1"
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
    channels: 3
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  rumble_highpass:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 25.0
      order: 4
  mains_highpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyHighpass"
      freq: 80.0
      order: 4
  sub_lowpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyLowpass"
      freq: 80.0
      order: 4
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: false
mixers:
  phono_outputs:
    channels:
      in: 2
      out: 3
    labels: ["left", "right", "subwoofer"]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
      - dest: 2
        sources:
          - channel: 0
            gain: -6.03
            inverted: false
          - channel: 1
            gain: -6.03
            inverted: false
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["rumble_highpass"]
  - type: "Mixer"
    name: "phono_outputs"
  - type: "Filter"
    channels: [0, 1]
    names: ["mains_highpass"]
  - type: "Filter"
    channels: [2]
    names: ["sub_lowpass"]
  - type: "Filter"
    channels: [0, 1, 2]
    names: ["output_limiter"]
```

The high-pass comes first and acts on every output. At 25 Hz it lowers 8 Hz by about 40 dB. To use the configuration:

1. Save it, replace both `PLACEHOLDER` devices, and check it with `camilladsp --check phono.yml`.
2. Run the [DSP linter](dsp-linter.md) again if you change anything.
3. Turn the amplifiers off, start CamillaDSP, and turn them on again at a low volume.
4. Play the lead-in groove of a warped record and watch the cone. It should hardly move.

`dsp-config` never emits a high-pass below 20 Hz. The corner is 25 Hz, or 0.65 of the port tuning if that is more. A port tuned above about
46 Hz would need more than 30 Hz, so it is refused instead of being protected badly.

**The Docker stack of this project has no analog input.** This configuration is for a CamillaDSP of your own; see
[turntable, tape deck or mixer](guides/analog-and-vinyl-setup.md).

## Walkthrough 3: clicks and pops into a USB interface

Music on a record peaks about 12 dB above the nominal level, and a pop about 20 dB. An ADC that clips makes a pop much louder and longer than
it was. This is a loud 7 mV cartridge with 55 dB of gain into an input that takes +10 dBu:

```sh
python3 -m garage_audio.turntable_phono_stage_engine analyze --output-mv 7 --gain-db 55 --adc-ceiling-dbu 10
```

```text
chain: FAIL
Gain: FAIL
  Nominal 3.936 Vrms, +14.1 dBu, +11.9 dBV, 4.1 dBFS
  Music peaks +16.1 dBFS, clicks +24.1 dBFS, click headroom -4.1 dB (adc)
  [FAIL] MUSIC_CLIPS: Nominal level 4.1 dBFS; the ADC clips 4.1 dB below it, and music peaks need 12 dB.
         Use at most 32.8 dB of gain, or an input that takes a higher level. A limiter in the DSP comes after the ADC and cannot undo clipping.
Not judged: loading, tonearm, rumble

Read-only: nothing was changed. These are estimates from stated values and do not replace a measurement. Turn the amplifiers off before you change cables, loads or a DSP configuration, and start again at a low volume.
```

The nominal level alone is above full scale. The advice names the highest gain that leaves 18 dB. With 32 dB:

```sh
python3 -m garage_audio.turntable_phono_stage_engine analyze --output-mv 7 --gain-db 32 --adc-ceiling-dbu 10
```

```text
chain: PASS
Gain: PASS
  Nominal 0.2787 Vrms, -8.9 dBu, -11.1 dBV, -18.9 dBFS
  Music peaks -6.9 dBFS, clicks +1.1 dBFS, click headroom 18.9 dB (adc)
  [PASS] HEADROOM_OK: Nominal level -18.9 dBFS; the ADC clips 18.9 dB above it. Clicks of 20 dB still clip for a moment.
Not judged: loading, tonearm, rumble

Read-only: nothing was changed. These are estimates from stated values and do not replace a measurement. Turn the amplifiers off before you change cables, loads or a DSP configuration, and start again at a low volume.
```

If your preamp has a fixed gain of 40 dB, the other way out is an input with a higher maximum level. The value is in the data sheet of the
interface as *maximum input level*, for the **line** input at minimum gain.

- **A limiter does not help here.** It comes after the ADC. It protects the speakers and cannot undo clipping.
- **Record in 24 bit.** A nominal level near -20 dBFS then costs nothing audible: the surface noise of the record is far above that of the ADC.
- **The phono stage can clip too.** Give `--preamp-overload-margin-db`, and the lower one of both headrooms is judged.

## Compare before you buy

```sh
python3 -m garage_audio.turntable_phono_stage_engine compare --preset mm-long-cable-500pf-bright-warn --preset mm-cartridge-ideal-150pf --preset hot-preamp-adc-clipping-fail
```

```text
                                 verdict  f_res Hz         Q   peak dB    15k dB    arm Hz      dBFS  headroom
mm-long-cable-500pf-bright-warn  WARN        10066      1.44      3.68     -3.95      9.69    -21.80     21.80
mm-cartridge-ideal-150pf         PASS        18378      0.81      0.25     -0.47      9.69    -21.80     21.80
hot-preamp-adc-clipping-fail     FAIL        18378      0.81      0.25     -0.47      9.69      4.12     -4.12
```

`compare` takes presets and files. Its exit status is 1 if one of them fails. The presets come first, then the files in the given order.
With `--json` every row also has its difference from the first one.

## Your own turntable

Write down what you know in `my-turntable.json`:

```json
{
  "cartridge_type": "mm",
  "l_cart_mh": 450, "r_cart_ohm": 750, "r_load_ohm": 47000,
  "c_arm_pf": 30, "c_cable_pf": 120, "c_preamp_pf": 100,
  "m_arm_g": 12, "m_cart_g": 6, "compliance_cu": 14,
  "output_mv": 4, "gain_db": 40, "adc_ceiling_dbu": 16,
  "enclosure": "ported", "port_tuning_hz": 30, "rumble_hpf_hz": 25,
  "dsp": {"topology": "2.1", "limiter_dbfs": -3}
}
```

```sh
python3 -m garage_audio.turntable_phono_stage_engine analyze --input my-turntable.json
```

```text
input: PASS
Loading: PASS
  250 pF, resonance 15.01 kHz, Q 1.10, peak +1.78 dB at 11.55 kHz
  1k +0.0, 2k +0.1, 5k +0.5, 8k +1.2, 10k +1.6, 12k +1.8, 15k +0.8, 18k -1.3, 20k -3.1 (dB)
  Target capacitance 140 pF (50 to 365 pF)
  [PASS] LOADING_OK: 250 pF and 450 mH resonate at 15.0 kHz with a Q of 1.10; 15 kHz is at +0.8 dB.
Tonearm: PASS
  18.5 g, resonance 9.89 Hz, ideal
  [PASS] ARM_RESONANCE_OK: 18.5 g and 14 cu resonate at 9.9 Hz, within 8 to 12 Hz.
Gain: PASS
  Nominal 0.4 Vrms, -5.7 dBu, -8.0 dBV, -21.7 dBFS
  Music peaks -9.7 dBFS, clicks -1.7 dBFS, click headroom 21.7 dB (adc)
  [PASS] HEADROOM_OK: Nominal level -21.7 dBFS; the ADC clips 21.7 dB above it.
Rumble: PASS
  [PASS] RUMBLE_OK: A rumble high-pass at 25 Hz is in place.

Read-only: nothing was changed. These are estimates from stated values and do not replace a measurement. Turn the amplifiers off before you change cables, loads or a DSP configuration, and start again at a low volume.
```

The same file works with `dsp-config`, which reads the `dsp` object. Leave a whole group out if you do not know its values. A file has at most
64 KiB and 8 levels, and duplicate keys, `NaN`, unknown fields and numbers in quotes are refused.

**Does it match what you hear?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with your cartridge, the cable and the
output of `--json`. Reports in which the engine is wrong are the most useful ones.

## Loading reference

Recommended total capacitance in pF, for a coil of 800 ohm. Total means tonearm wire + cable + preamp input.

| Inductance | 33 kohm: range | target | 47 kohm: range | target |
|---|---|---|---|---|
| 200 mH | 50 to 334 | 107 | 50 to 176 | 50 |
| 300 mH | 50 to 500 | 210 | 50 to 242 | 81 |
| 400 mH | 50 to 369 | 157 | 50 to 324 | 144 |
| 500 mH | 208 to 216 | 208 | 50 to 317 | 126 |
| 600 mH | - | - | 50 to 234 | 105 |
| 700 mH | - | - | 121 to 159 | 121 |

A dash means that no value from 50 to 500 pF gives an even treble with that load. Every value in a range gives `PASS`. For a low-output MC,
the capacitance hardly matters; its load does.

| Cartridge | Usual load | Default here | Outside of it |
|---|---|---|---|
| MM | 22 to 100 kohm | 47 kohm | `LOAD_UNUSUAL`, WARN |
| MC | 50 to 1000 ohm | 100 ohm | `LOAD_UNUSUAL`, WARN |

| Finding | When | Verdict |
|---|---|---|
| `HF_PEAK` | The treble within 20 kHz peaks by 3 dB or more; above 6 dB | WARN; FAIL |
| `HF_ROLLOFF` | 15 kHz more than 3 dB down, or 20 kHz more than 6 dB down | WARN |
| `RESONANCE_IN_BAND` | The resonance of an MM is below 12 kHz | WARN |

The formulas, with `C` in farad, `L` in henry, `a = 1 + R_cart / R_load`, `b = L / R_load + R_cart * C` and `g = L * C`:

```text
f_res = 1 / (2 * pi * sqrt(L * C))
Q     = sqrt(a * g) / b
H(f)  = Zp / (R_cart + j*2*pi*f*L + Zp),  Zp = R_load || C,  shown relative to 1 kHz
```

## Tonearm reference

`f = 1000 / (2 * pi * sqrt(M * C))`, with `M` = arm + cartridge + screws in g and `C` = compliance in cu (1e-6 cm/dyne, **at 10 Hz**).
Resonance in Hz:

| Moving mass | 8 cu | 12 cu | 15 cu | 20 cu | 30 cu |
|---|---|---|---|---|---|
| 12 g | 16.2 | 13.3 | 11.9 | 10.3 | 8.4 |
| 18 g | 13.3 | 10.8 | 9.7 | 8.4 | 6.8 |
| 25 g | 11.3 | 9.2 | 8.2 | 7.1 | 5.8 |
| 33 g | 9.8 | 8.0 | 7.2 | 6.2 | 5.1 |

| Resonance | Grade | Verdict |
|---|---|---|
| below 7 Hz | `low`: warps pump the woofers | WARN |
| 7 to below 8 Hz | `marginal_low` | WARN |
| 8 to 12 Hz | `ideal` | PASS |
| above 12 to 14 Hz | `marginal_high` | WARN |
| above 14 Hz | `high`: muddy bass | WARN |

Many Japanese data sheets state the compliance at 100 Hz. The value at 10 Hz is higher, often by 1.5 to 2 times.

## Gain reference

Highest gain in dB that leaves 18 dB of headroom, for the output of the cartridge at 5 cm/s and the input level at 0 dBFS:

| Output | +4 dBu | +10 dBu | +16 dBu | +18 dBu | +22 dBu |
|---|---|---|---|---|---|
| 0.3 mV | 54.2 | 60.2 | 66.2 | 68.2 | 72.2 |
| 2.5 mV | 35.8 | 41.8 | 47.8 | 49.8 | 53.8 |
| 4 mV | 31.7 | 37.7 | 43.7 | 45.7 | 49.7 |
| 5 mV | 29.8 | 35.8 | 41.8 | 43.8 | 47.8 |
| 7 mV | 26.8 | 32.8 | 38.8 | 40.8 | 44.8 |
| 9.5 mV | 24.2 | 30.2 | 36.2 | 38.2 | 42.2 |

| Headroom above the nominal level | Finding | Verdict |
|---|---|---|
| 18 dB or more | `HEADROOM_OK` | PASS |
| 12 to below 18 dB | `HEADROOM_LOW` | WARN |
| below 12 dB | `HEADROOM_TOO_LOW` | FAIL |
| less than the music peaks need (`crest_db`, 12 dB unless given) | `MUSIC_CLIPS` | FAIL |

`dBu = 20 * log10(V / 0.7746)`, `dBV = 20 * log10(V)` and `dBFS = dBu - level at 0 dBFS`. From 18 dB on, a pop of 20 dB can still clip for a
moment. The report says so, and the verdict stays `PASS`.

## Rumble reference

| Subwoofer | High-pass in place | Finding | Verdict |
|---|---|---|---|
| ported | none | `RUMBLE_HPF_MISSING` | FAIL |
| ported | below 18 Hz, or below 0.65 of the port tuning | `RUMBLE_HPF_TOO_LOW` | FAIL |
| sealed | none, and the arm resonates below 8 Hz | `RUMBLE_HPF_ADVISED` | WARN |
| any | above 30 Hz; for a port tuned above 46 Hz, above the tuning | `RUMBLE_HPF_HIGH` | WARN |
| any | otherwise | `RUMBLE_OK` | PASS |

## Presets

| Preset | Verdict | What it shows |
|---|---|---|
| `mm-cartridge-ideal-150pf` | PASS | MM cartridge, 150 pF in all, medium arm, 40 dB gain and a sealed subwoofer |
| `mm-long-cable-500pf-bright-warn` | WARN | The same MM cartridge on a long cable, 500 pF in all: a treble peak near 9 kHz |
| `mc-low-output-62db-gain` | PASS | Low-output MC with 100 ohm load, 62 dB gain and a heavier arm |
| `heavy-tonearm-subsonic-warp-warn` | WARN | Soft MM cartridge on a heavy arm: the resonance is at the frequency of record warps |
| `hot-preamp-adc-clipping-fail` | FAIL | Loud MM cartridge with 55 dB of gain into a +10 dBu line input |
| `ported-garage-sub-rumble-hpf` | PASS | MM chain into a ported garage subwoofer tuned to 32 Hz, with a 25 Hz rumble high-pass |
| `dj-high-output-mm-pro-interface` | PASS | High-output DJ cartridge into an interface with a +22 dBu line input |
| `unsafe-missing-rumble-hpf-fail` | FAIL | MM chain into a ported subwoofer without any rumble high-pass |

## Safety bounds

These are fixed. A value outside is refused with exit status 2 and nothing is printed as a configuration. No option relaxes them.

| Setting | Option | Allowed |
|---|---|---|
| Rumble high-pass, always present | `--hpf-hz` | 20 to 30 Hz, and at least 0.65 of the port tuning |
| Treble shelf | `--hf-shelf-db` | -12 to 0 dB: it can only cut |
| Q of the shelf | `--hf-shelf-q` | 0.1 to 0.7071 |
| Limiter on every output | `--limiter-dbfs` | -12 to -0.1 dBFS |
| High-pass of a bi-amp tweeter | `--tweeter-hpf-hz` | 800 to 10000 Hz |
| Delay of the subwoofer | `--sub-delay-ms` | 0 to 20 ms |
| Measurement sweeps | `--sweep-dbfs` | at most -12 dBFS |
| Direct identification | `--identify-dbfs` | at most -20 dBFS |
| Longest session | `--play-cap-minutes` | at most 240 min |

```sh
python3 -m garage_audio.turntable_phono_stage_engine dsp-config --limiter-dbfs 0
```

```text
error: limiter_dbfs: must be a finite number from -12 to -0.1 dBFS
```

The last three are limits for the person or program that plays something. CamillaDSP has no setting for them, so they are written into the
file as a comment and **not enforced by it**.

Every configuration passes the [DSP linter](dsp-linter.md) without a warning, or it is not printed at all.

**`dsp-config` exits with 0 for a failing chain too.** The configuration is safe either way, and for a missing rumble high-pass it is the
remedy. The failure is not hidden: it is a comment in the file, and `chain_verdict` and `chain_failures` in `--json`. Use the exit status of
`analyze` if a script has to stop on a failing chain.

## Command line

`python3 -m garage_audio.turntable_phono_stage_engine COMMAND [options]`

| Command | What it does | Takes |
|---|---|---|
| `analyze` | Judges loading, arm, gain and rumble | `--preset`, `--input`, `--all`, chain options |
| `loading` | Judges the electrical loading only | the same |
| `compare` | Compares two or more chains | `--preset` and `--input`, repeated, or `--all` |
| `dsp-config` | Prints a CamillaDSP configuration | `--preset`, `--input`, `--all`, chain and DSP options |
| `presets` | Lists the presets with their verdicts | `--preset`, repeated |
| `thresholds` | Lists every limit | |

All of them take `--json` and `--help`. `--input -` reads stdin. Single options replace the values of the preset or file.

Chain options:

| Option | Range | Meaning |
|---|---|---|
| `--l-cart-mh` | 0.0001 to 5000 mH | inductance of the coil |
| `--r-cart-ohm` | 0.1 to 20000 ohm | resistance of the coil |
| `--r-load-ohm` | 1 to 1000000 ohm | load of the preamp input (default 47000 for mm, 100 for mc) |
| `--c-arm-pf` | 0 to 10000 pF | capacitance of the tonearm wire |
| `--c-cable-pf` | 0 to 10000 pF | capacitance of the interconnect |
| `--c-preamp-pf` | 0 to 10000 pF | capacitance of the preamp input |
| `--m-arm-g` | 1 to 100 g | effective mass of the tonearm |
| `--m-cart-g` | 0.5 to 50 g | mass of the cartridge |
| `--m-hardware-g` | 0 to 30 g | mass of screws and nuts (default 0.5) |
| `--compliance-cu` | 1 to 100 cu | dynamic compliance at 10 Hz in 1e-6 cm/dyne |
| `--output-mv` | 0.01 to 50 mV | output of the cartridge at 5 cm/s |
| `--gain-db` | 0 to 100 dB | gain of the phono stage at 1 kHz |
| `--preamp-overload-margin-db` | -40 to 80 dB | overload of the phono stage above the nominal level |
| `--adc-ceiling-dbu` | 4 to 24 dBu | line input level at 0 dBFS |
| `--crest-db` | 0 to 30 dB | music peaks above the nominal level (default 12) |
| `--click-allowance-db` | 0 to 40 dB | clicks above the nominal level (default 20) |
| `--rumble-hpf-hz` | 1 to 200 Hz | high-pass that is in place now; leave it out if there is none |
| `--port-tuning-hz` | 10 to 80 Hz | tuning of the port |
| `--cartridge-type` | `mm`, `mc` | type of the cartridge (default `mm`) |
| `--enclosure` | `ported`, `sealed`, `none` | subwoofer enclosure |

DSP options:

| Option | Range | Meaning |
|---|---|---|
| `--hpf-hz` | 20 to 30 Hz | rumble high-pass (default 25, or more if the port tuning needs it) |
| `--crossover-hz` | 40 to 200 Hz | crossover to the subwoofer, for 2.1 (default 80) |
| `--tweeter-hpf-hz` | 800 to 10000 Hz | crossover to the tweeter, for biamp (default 2500) |
| `--hf-shelf-db` | -12 to 0 dB | gain of the treble shelf, which can only cut (default 0) |
| `--hf-shelf-hz` | 2000 to 18000 Hz | corner of the treble shelf (default 10000) |
| `--hf-shelf-q` | 0.1 to 0.7071 | Q of the treble shelf (default 0.7071) |
| `--limiter-dbfs` | -12 to -0.1 dBFS | ceiling of the limiter (default -1) |
| `--sub-delay-ms` | 0 to 20 ms | alignment delay of the subwoofer, for 2.1 (default 0) |
| `--sweep-dbfs` | -90 to -12 dBFS | ceiling of measurement sweeps (default -12) |
| `--identify-dbfs` | -90 to -20 dBFS | ceiling of direct identification (default -20) |
| `--play-cap-minutes` | 1 to 240 min | longest session (default 240) |
| `--topology` | `stereo`, `2.1`, `biamp` | outputs of the configuration (default `2.1`) |
| `--hpf-type` | `lr4`, `butterworth4` | shape of the rumble high-pass (default `butterworth4`) |
| `--sample-rate-hz` | `44100`, `48000`, `88200`, `96000`, `176400`, `192000` | sample rate (default `48000`) |
| `--auto-hf-compensation` | flag | fit a cut to the calculated electrical treble peak |

| Exit status | Meaning |
|---|---|
| 0 | PASS or WARN, or a list or configuration was printed |
| 1 | FAIL |
| 2 | Invalid values, wrong arguments, an unreadable file or an output that cannot be written; one `error:` line on stderr |

With `--json`, invalid values are also printed as `{"ok": false, "error": {"code", "message"}}`. Wrong arguments, such as an unknown option,
only give the line on stderr. The status stays the same if you pipe the output into `head`.

## From Python

```python
from garage_audio import turntable_phono_stage_engine as engine

chain = engine.get_preset('mm-cartridge-ideal-150pf')['chain']
report = engine.analyze_chain({**chain, 'c_cable_pf': 370.0})
print(report['verdict'], [item['code'] for item in report['loading']['findings']])

wanted = engine.recommend_capacitance(500.0, 800.0, 47000.0)
print(wanted['min_pf'], wanted['target_pf'], wanted['max_pf'])

built = engine.build_dsp_config({'enclosure': 'ported', 'port_tuning_hz': 40.0}, {'topology': 'biamp'})
print(built['settings']['hpf_hz'], built['lint']['verdict'], built['chain_verdict'])

try:
    engine.build_dsp_config(dsp={'hf_shelf_db': 3.0})
except engine.PhonoStageError as error:
    print(error.code, '-', error.message)
```

```text
WARN ['HF_PEAK', 'HF_ROLLOFF', 'RESONANCE_IN_BAND']
50.0 126.0 317.0
26.0 pass FAIL
invalid_argument - hf_shelf_db: must be a finite number from -12 to 0 dB
```

`analyze_loading`, `analyze_tonearm`, `analyze_gain` and `analyze_rumble` judge one part, `compare_chains` takes `(name, chain)` pairs, and
`dsp_yaml(built)` is the text of a configuration. Everything returned is plain JSON. A refusal is a `PhonoStageError`, which is a `ValueError`
with a stable `code`. Bools, `NaN`, infinities and strings are never taken as numbers.

## Limits and assumptions

- **Nothing is measured.** The result is as good as the data sheet, and stated inductances and compliances can be off by 20 % or more.
- **Only the electrical part of the treble is calculated.** The mechanical resonance of the stylus comes on top, and some cartridges are
  designed so that both together are flat. If the maker states a capacitance, prefer that.
- **Tonearm and cartridge are an ideal mass on an undamped spring.** Damping lowers the peak and hardly moves it.
- **Music peaks of 12 dB and pops of 20 dB are assumptions.** Hot records and deep scratches exceed them.
- **The gain is the one at 1 kHz.** RIAA errors, noise and hum are not judged. For hum see
  [the ground and the cables](guides/analog-and-vinyl-setup.md#1-connect-the-ground-and-the-cables).
- **A high-pass reduces warps and does not make a cone unbreakable.** It says nothing about too much level at 35 Hz.
- **The crossovers are a starting point.** Drivers, levels and delays need a measurement of your speakers.

## Related guides

- [Turntable, tape deck or mixer into CamillaDSP](guides/analog-and-vinyl-setup.md): the hands-on guide, with ground wire and hum
- [Phono cartridge advisor](phono-cartridge-advisor.md): groove peaks, gain targets and presets of interfaces. Its limits differ from the ones
  here: it judges the margin at the peaks, this engine the headroom above the nominal level
- [Analog input advisor](analog-input-advisor.md): the quick check, for tape decks and mixers too
- [Driver excursion advisor](driver-excursion-advisor.md): what the cone of the subwoofer can take
- [DSP linter](dsp-linter.md): check every configuration before you load it

## Help to make it better

- **Try it on your turntable tonight.** One data sheet and `analyze` are enough to start.
- **Something is wrong or missing?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the command and its output.
- **You have a chain that others will meet too?** Send it as a preset in a [pull request](https://github.com/blankenshipz/garage-audio/pulls),
  with the source of its values. The tests check it, and its configuration is linted, without further work.

Run the tests with `python3 -m unittest tests/turntable_phono_stage_engine.py`. They need no audio device and no network.
