# Phono cartridge advisor

A turntable cartridge delivers a few millivolts, and what it is plugged into decides how it sounds. Too much cable capacitance bends the
treble, the wrong load or gain wastes the signal or clips the converter, and an arm that does not suit the cartridge sends the warps of a
record to the woofers. The phono cartridge advisor calculates all of this for one chain and says what to change. The code is in
`garage_audio/phono_cartridge_advisor.py` (standard library only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it opens no file or device, does not use the network, plays nothing, writes nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**It is an estimate from the values you type in, not a measurement.** Read the [limits](#limits-and-assumptions) too.

## Where it fits

```text
cartridge -> tonearm wire + cable -> phono preamp (gain + RIAA) -> line input, ADC -> CamillaDSP -> amplifiers
   |              |                        |                            |                |
 output, coil   capacitance            load, gain, overload          full scale     rumble high-pass, limiter
```

- **What goes wrong before the ADC cannot be repaired in CamillaDSP.** A limiter there protects the speakers, but does not undo clipping.
- **The Docker stack of this project has no analog input.** For a turntable you run a CamillaDSP of your own, and nothing in this project
  enforces a high-pass or a limiter there. See [turntable, tape deck or mixer](guides/analog-and-vinyl-setup.md).
- **The [analog input advisor](analog-input-advisor.md) is the quick check**, with hum, tape decks and mixers too. This one goes deeper into
  the cartridge: treble response, groove peaks and the arm. Their limits differ. That one compares the overload with the *nominal* output
  and wants 18 dB, this one compares it with the *peaks* of the groove and wants 3 dB.

**Turn the amplifiers off before you plug a phono cable or change a load**, and start again at a low volume.

## Quickstart

Run the commands from the root of the checkout. The block after each one is its real output. All chains are made up.

Only the type, the rated output and the gain are required. **Whatever you leave out is listed under `Not judged` and never counts as
passed.**

### A well-matched MM

```sh
python3 -m garage_audio.phono_cartridge_advisor --cartridge-type mm --rated-output-mv 5 --preamp-gain-db 48 --interface scarlett_2i2 --coil-inductance-mh 500 --coil-resistance-ohm 800 --tonearm-wire-pf 30 --cable-pf 100 --preamp-input-pf 100 --recommended-min-pf 100 --recommended-max-pf 300 --preamp-input-overload-mv 100 --tonearm-effective-mass-g 10 --cartridge-mass-g 6 --compliance-cu 15; echo "exit $?"
```

```text
Phono chain: PASS
  Gain               48.0 dB, ideal 47.9 dB, error +0.1 dB, recommended 47.9 dB
  Nominal output     1.235 Vrms, 4.1 dBu, 1.8 dBV, -17.9 dBFS
  Peak output        7.41 Vrms, 19.6 dBu, -2.4 dBFS
  Preamp margin      26.2 dB nominal, 10.6 dB at the peaks
  Resistive load     58.75 times the coil, loss 0.15 dB
  Capacitance        230 pF
  LC resonance       14841 Hz, Q 1.00, audible peak 1.2 dB
  Treble             +1.2 dB at 10 kHz, -0.0 dB at 15 kHz, -3.8 dB at 20 kHz
  Arm resonance      10.12 Hz with 16.5 g and 15 cu
Checks:
  [PASS] GAIN_OK: The nominal level is 4.1 dBu, 0.1 dB above the target.
  [PASS] LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs 0.15 dB.
  [PASS] TREBLE_OK: Coil and 230 pF resonate at 14.8 kHz; the peak in the audible band is 1.2 dB and 15 kHz is at -0.0 dB.
  [PASS] CAPACITANCE_OK: The load capacitance is 230 pF, which suits this cartridge.
  [PASS] PREAMP_MARGIN_OK: A peak of 30 cm/s gives 29.5 mV, 10.6 dB below the overload.
  [PASS] ADC_MARGIN_OK: A peak of 30 cm/s reaches -2.4 dBFS.
  [PASS] ARM_RESONANCE_OK: Arm and cartridge resonate at 10.1 Hz, within 8 to 12 Hz.
  [PASS] RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
Assumptions:
  - The rated output is the one without a load, at 1 kHz and at the reference velocity.
  - Peak and reference groove velocity are of the same kind, both peak or both rms.
  - Levels and overload are those at 1 kHz, and 0 dBFS is the level of a sine at full scale.
  - The treble response is the electrical part alone, without the mechanical resonance of the stylus.
  - The arm resonance is the one of a rigid arm on an undamped cantilever.
Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data sheet nor a measurement. Turn the amplifiers off before you plug a phono cable or change a load, and start again at a low volume.
exit 0
```

From here on, the assumptions and the safety note at the end of the output are left out. They are the same each time.

### A long cable and a ported subwoofer

The same turntable with 150 pF more capacitance, playing into a ported subwoofer without a rumble filter:

```sh
python3 -m garage_audio.phono_cartridge_advisor --cartridge-type mm --rated-output-mv 5 --preamp-gain-db 48 --interface scarlett_2i2 --coil-inductance-mh 500 --coil-resistance-ohm 800 --tonearm-wire-pf 30 --cable-pf 200 --preamp-input-pf 150 --recommended-min-pf 100 --recommended-max-pf 300 --preamp-input-overload-mv 100 --tonearm-effective-mass-g 10 --cartridge-mass-g 6 --compliance-cu 15 --subwoofer-type ported; echo "exit $?"
```

```text
Phono chain: WARN
  Gain               48.0 dB, ideal 47.9 dB, error +0.1 dB, recommended 47.9 dB
  Nominal output     1.235 Vrms, 4.1 dBu, 1.8 dBV, -17.9 dBFS
  Peak output        7.41 Vrms, 19.6 dBu, -2.4 dBFS
  Preamp margin      26.2 dB nominal, 10.6 dB at the peaks
  Resistive load     58.75 times the coil, loss 0.15 dB
  Capacitance        380 pF
  LC resonance       11546 Hz, Q 1.27, audible peak 2.8 dB
  Treble             +2.7 dB at 10 kHz, -1.7 dB at 15 kHz, -7.6 dB at 20 kHz
  Arm resonance      10.12 Hz with 16.5 g and 15 cu
  Rumble filter      high-pass 20 Hz, order 4, limiter -1 dBFS
Checks:
  [PASS] GAIN_OK: The nominal level is 4.1 dBu, 0.1 dB above the target.
  [PASS] LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs 0.15 dB.
  [PASS] TREBLE_OK: Coil and 380 pF resonate at 11.5 kHz; the peak in the audible band is 2.8 dB and 15 kHz is at -1.7 dB.
  [WARN] CAPACITANCE_TOO_HIGH: The load capacitance is 380 pF, above the 300 pF of the maker.
  [PASS] PREAMP_MARGIN_OK: A peak of 30 cm/s gives 29.5 mV, 10.6 dB below the overload.
  [PASS] ADC_MARGIN_OK: A peak of 30 cm/s reaches -2.4 dBFS.
  [PASS] ARM_RESONANCE_OK: Arm and cartridge resonate at 10.1 Hz, within 8 to 12 Hz.
  [WARN] RUMBLE_FILTER_MISSING: A ported subwoofer does not control its cone below the tuning, and warps can drive it past its excursion limit. No rumble filter is stated.
Recommendations:
  - Take away at least 80 pF: a shorter or low-capacitance cable, or a lower setting of the preamp.
  - Add a cut-only high-pass at 20 Hz (Butterworth, 4th order) in CamillaDSP before the woofers, with a limiter at -1 dBFS. Do not make up for it with a bass boost.
exit 0
```

The exit status is 0, because these are only warnings. The treble itself still passes, but the capacitance is outside the range of the
maker.

### A low-output MC that clips the ADC

A gain that suits the Scarlett 2i2 is too much for the UMC1820, whose line input takes 11 dB less. The load is too low as well:

```sh
python3 -m garage_audio.phono_cartridge_advisor --cartridge-type mc_low --rated-output-mv 0.5 --preamp-gain-db 68 --interface umc1820 --coil-resistance-ohm 40 --load-resistance-ohm 100; echo "exit $?"
```

```text
Phono chain: FAIL
  Gain               68.0 dB, ideal 59.7 dB, error +8.3 dB, recommended 59.7 dB
  Nominal output     0.8971 Vrms, 1.3 dBu, -0.9 dBV, -9.7 dBFS
  Peak output        5.383 Vrms, 16.8 dBu, 5.8 dBFS
  Resistive load     2.5 times the coil, loss 2.92 dB
Checks:
  [WARN] OVER_GAIN: The nominal level is 1.3 dBu, 8.3 dB above the target: too much gain leaves too little headroom.
  [WARN] LOAD_TOO_LOW: The load of 100 ohm is 2.5 times the coil resistance and costs 2.92 dB: too low, it overdamps the cartridge.
  [FAIL] ADC_CLIPPING: A peak of 30 cm/s reaches 5.8 dBFS: the ADC clips.
  [PASS] RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
Not judged:
  - treble_response: the coil inductance and the load capacitance are not all given.
  - capacitance: the capacitances of tonearm wire, cable and preamp input are not given.
  - preamp_overload: the input overload of the preamp is not given.
  - tonearm_resonance: masses and compliance are not given.
Recommendations:
  - Lower the gain of the phono preamp to about 59.7 dB at the present load, and correct the load first: less loss there needs less gain. A limiter in the DSP comes after the ADC and cannot undo this.
  - Lower the gain of the phono preamp to about 59.7 dB at the present load, and correct the load first: less loss there needs less gain.
  - Load the MC with 10 to 25 times its coil resistance, 400 to 1000 ohm.
exit 1
```

Correct the load first: at 400 ohm the cartridge delivers 2.1 dB more, so the right gain is then lower still.

### A low-output MC in an MM input

```sh
python3 -m garage_audio.phono_cartridge_advisor --cartridge-type mc_low --rated-output-mv 0.5 --preamp-gain-db 40 --interface scarlett_2i2 --coil-resistance-ohm 10 --load-resistance-ohm 47000; echo "exit $?"
```

```text
Phono chain: FAIL
  Gain               40.0 dB, ideal 67.8 dB, error -27.8 dB, recommended 67.8 dB
  Nominal output     0.04999 Vrms, -23.8 dBu, -26.0 dBV, -45.8 dBFS
  Peak output        0.2999 Vrms, -8.2 dBu, -30.2 dBFS
  Resistive load     4700 times the coil, loss 0.00 dB
Checks:
  [FAIL] UNDER_GAIN: The nominal level is -23.8 dBu, 27.8 dB below the target: too little gain brings up the noise of everything after the preamp.
  [FAIL] MC_INTO_MM_INPUT: A low-output MC runs into a gain of 40 dB, which is made for MM.
  [WARN] MC_LOAD_TOO_HIGH: A load of 47000 ohm hardly damps a low-output MC: its ultrasonic resonance can ring and pick up radio.
  [PASS] ADC_MARGIN_OK: A peak of 30 cm/s reaches -30.2 dBFS.
  [PASS] RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
Not judged:
  - treble_response: the coil inductance and the load capacitance are not all given.
  - capacitance: the capacitances of tonearm wire, cable and preamp input are not given.
  - preamp_overload: the input overload of the preamp is not given.
  - tonearm_resonance: masses and compliance are not given.
Recommendations:
  - Raise the gain of the phono preamp to about 67.8 dB.
  - Use an MC input or a step-up transformer for a whole gain of about 67.8 dB.
  - Load the MC with 10 to 25 times its coil resistance, 100 to 250 ohm.
exit 1
```

### JSON

`--json` prints the whole [report](#report). This shows a part of it:

```sh
python3 -m garage_audio.phono_cartridge_advisor --cartridge-type mm --rated-output-mv 5 --preamp-gain-db 40 --subwoofer-type ported --json | python3 -c 'import json, sys; report = json.load(sys.stdin); print(json.dumps({"status": report["status"], "gain": report["gain"], "rumble": report["rumble"]}, indent=2))'
```

```json
{
  "status": "WARN",
  "gain": {
    "target": "consumer_minus10dbv",
    "target_vrms": 0.316228,
    "target_dbu": -7.781513,
    "target_dbv": -10.0,
    "delivered_mv": 5.0,
    "ideal_gain_db": 36.0206,
    "actual_gain_db": 40.0,
    "gain_error_db": 3.9794,
    "recommended_gain_db": 36.0206,
    "limited_by_peaks": false,
    "nominal_vrms": 0.5,
    "nominal_dbu": -3.802112,
    "nominal_dbv": -6.0206,
    "nominal_dbfs": null
  },
  "rumble": {
    "subwoofer_type": "ported",
    "recommended": true,
    "highpass_hz": 20.0,
    "highpass_order": 4,
    "attenuation_at_arm_resonance_db": null,
    "limiter_dbfs": -1.0,
    "camilladsp_filters": {
      "phono_rumble_highpass": {
        "type": "BiquadCombo",
        "parameters": {
          "type": "ButterworthHighpass",
          "freq": 20.0,
          "order": 4
        }
      },
      "phono_limiter": {
        "type": "Limiter",
        "parameters": {
          "clip_limit": -1.0,
          "soft_clip": false
        }
      }
    }
  }
}
```

Without an ADC there is no level in dBFS, so `nominal_dbfs` is `null`. `camilladsp_filters` is a proposal and is never applied.

### A refused value

```sh
python3 -m garage_audio.phono_cartridge_advisor --cartridge-type mm --rated-output-mv 5 --preamp-gain-db 40 --limiter-dbfs 0; echo "exit $?"
```

```text
error: limiter_dbfs: must be a finite number from -12 to -0.1 dBFS
exit 2
```

### From Python

```python
from garage_audio.phono_cartridge_advisor import audit_phono_chain

report = audit_phono_chain(cartridge_type='mm', rated_output_mv=5, preamp_gain_db=48, interface='scarlett_2i2')
print(report.status, round(report.gain.ideal_gain_db, 1), round(report.headroom.adc_peak_dbfs, 1))
```

```text
PASS 47.8 -2.2
```

An invalid value raises `PhonoCartridgeAdvisorError`, a `ValueError` with `code` and `message`. `report.to_dict()` is the JSON report.

## Options

The Python names are the same with underscores, for example `rated_output_mv`.

| Option | Range | Meaning |
|---|---|---|
| `--cartridge-type` | `mm`, `mi`, `mc_high`, `mc_low` | Required. See [typical cartridges](#typical-cartridges) |
| `--rated-output-mv` | 0.01 to 50 mV | Required. Output at 1 kHz and the reference velocity |
| `--preamp-gain-db` | 0 to 100 dB | Required. The whole gain at 1 kHz, with a step-up transformer if there is one |
| `--reference-velocity-cm-s` | 0.5 to 20 cm/s, default 5 | Velocity at which the output is rated. Some makers use 3.54 |
| `--target` | `consumer_minus10dbv`, `pro_plus4dbu`, `adc` | Wanted nominal level. Default: `adc` with an ADC, otherwise `consumer_minus10dbv` |
| `--interface` | `scarlett_2i2`, `umc1820` | [Preset](#line-levels-and-interfaces) of the ADC |
| `--adc-full-scale-dbu` | -20 to 40 dBu | Level of a sine at 0 dBFS. **It replaces the value of `--interface`** if both are given |
| `--nominal-headroom-dbfs` | -40 to -6 dBFS, default -18 | Nominal level in the ADC. Refused with another target than `adc` |
| `--coil-inductance-mh` | 0.0001 to 5000 mH | Needs the coil resistance and the three capacitances |
| `--coil-resistance-ohm` | 0.1 to 20000 ohm | DC resistance of the coil. An `mc_low` needs the load with it |
| `--load-resistance-ohm` | 1 to 1000000 ohm | Load of the preamp. Default 47000, but none for `mc_low` |
| `--tonearm-wire-pf`, `--cable-pf`, `--preamp-input-pf` | 0 to 10000 pF each | Only all three together |
| `--recommended-min-pf`, `--recommended-max-pf` | 0 or 1 to 10000 pF | Total load capacitance that the maker recommends |
| `--preamp-input-overload-mv` | 0.1 to 5000 mV | Input overload at 1 kHz in mV rms, **at the gain setting in use** |
| `--peak-groove-velocity-cm-s` | 5 to 100 cm/s, default 30 | Loudest groove |
| `--click-above-peak-db` | 0 to 40 dB | How much louder than the loudest groove a click is |
| `--tonearm-effective-mass-g`, `--cartridge-mass-g` | 1 to 100 g, 0.5 to 50 g | Only together with a compliance |
| `--mounting-hardware-g` | 0 to 30 g, default 0.5 | Screws and nuts |
| `--compliance-cu` | 1 to 100 cu | Dynamic compliance at 10 Hz |
| `--compliance-100hz-cu` | 1 to 100 cu | Compliance at 100 Hz, **instead of** the one above; both together are refused |
| `--subwoofer-type` | `ported`, `sealed`, `none` (default) | |
| `--has-rumble-filter` | | A rumble filter is already in place |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS, default -1 | Limiter ceiling of the proposal |
| `--json` | | Print JSON |
| `--list-interfaces` | | Print the presets and exit |

## Formulas

### Levels and gain

```text
dBV  = 20 log10(Vrms)
dBu  = 20 log10(Vrms / 0.774597)                 0.774597 V = sqrt(0.6) V, 1 mW in 600 ohm
dBFS = dBu - full scale of the ADC in dBu

ideal gain    = 20 log10(target in Vrms / delivered output in Vrms)
gain error    = gain - ideal gain
nominal dBu   = delivered output in dBu + gain
ADC target    = full scale in dBu + nominal level in dBFS
```

With 5 mV and a Scarlett 2i2 the target is 22 - 18 = +4 dBu, or 1.228 Vrms, and the ideal gain is 47.8 dB before the loss in the load.

**The recommended gain can be lower than the ideal one.** It keeps the groove peaks at or below -1 dBFS, and clicks too if that costs no
more than 6 dB.

### Capacitive load of MM and MI

The coil and the capacitance of the cable form a low-pass with a resonance:

```text
C     = tonearm wire + cable + preamp input      in farad: pF * 1e-12
f_res = 1 / (2 pi sqrt(L C))                     L in henry: mH * 1e-3

Zp    = 1 / (1 / R_load + j w C)                 w = 2 pi f
H(f)  = Zp / (R_coil + j w L + Zp)               reported in dB relative to 1 kHz

a = 1 + R_coil / R_load,  b = L / R_load + R_coil C,  g = L C
Q = sqrt(a g) / b
peak at w^2 = a / g - b^2 / (2 g^2), if that is above 0
```

More capacitance moves the resonance down into the audible band and raises the peak below it. A higher load resistance damps less and raises
the peak too. For 500 mH and 800 ohm into 47000 ohm:

| Capacitance | `f_res` | Q | Peak | At 15 kHz |
|---|---|---|---|---|
| 100 pF | 22.5 kHz | 0.67 | none | -1.2 dB |
| 200 pF | 15.9 kHz | 0.93 | +0.9 dB at 10.5 kHz | -0.1 dB |
| 300 pF | 13.0 kHz | 1.14 | +2.0 dB at 10.3 kHz | -0.5 dB |
| 400 pF | 11.3 kHz | 1.30 | +2.9 dB at 9.5 kHz | -2.1 dB |
| 500 pF | 10.1 kHz | 1.44 | +3.7 dB at 8.9 kHz | -4.0 dB |

**A flat electrical response is not the goal.** The stylus has a mechanical resonance of its own that lifts the treble again, and makers
choose the recommended capacitance for the sum of both. Stay in their range.

Only the band up to 20 kHz is judged. Moving coils have so little inductance that they resonate far above it, so their treble only ever
warns.

### Resistive load of MC

Coil and load are a voltage divider:

```text
delivered output = rated output * R_load / (R_load + R_coil)
attenuation      = 20 log10(R_load / (R_load + R_coil))
```

| Load | Loss | Status |
|---|---|---|
| 1 times the coil | 6.02 dB | `FAIL` |
| 2 times the coil | 3.52 dB | `WARN` |
| 5 times the coil | 1.58 dB | `PASS` |
| 10 times the coil | 0.83 dB | `PASS`, best range starts |
| 25 times the coil | 0.34 dB | `PASS`, best range ends |

**The loss counts everywhere in the same way:** for the nominal level, the peaks, the preamp overload and the ADC. For a low-output MC, 10
to 25 times the coil resistance is best. From 10000 ohm on it warns, unless that is within these 10 to 25 times.

### Groove peaks and overload

```text
boost           = 20 log10(v_peak / v_ref)
peak input      = delivered output * v_peak / v_ref
overload margin = 20 log10(preamp overload / peak input)
ADC peak        = nominal dBFS + boost
```

Loud records reach 25 to 50 cm/s. With the output rated at 5 cm/s and a nominal level of -18 dBFS:

| Peak velocity | Boost | ADC peak | Status |
|---|---|---|---|
| 25 cm/s | 14.0 dB | -4.0 dBFS | `PASS` |
| 30 cm/s | 15.6 dB | -2.4 dBFS | `PASS` |
| 40 cm/s | 18.1 dB | +0.1 dBFS | `FAIL` |
| 50 cm/s | 20.0 dB | +2.0 dBFS | `FAIL` |

**So the default of -18 dBFS is not low enough for very loud records.** The default judges 30 cm/s. For 50 cm/s, use
`--nominal-headroom-dbfs -21` or lower.

All of this is at 1 kHz. What happens [at other frequencies](#limits-and-assumptions) is not calculated.

### Tonearm resonance

The mass of the arm rests on the spring of the cantilever:

```text
f_arm = 1 / (2 pi sqrt(M C))
M     = arm + cartridge + mounting hardware      in kg: g * 1e-3
C     = compliance at 10 Hz                      in m/N: cu * 1e-3, as 1 cu = 1e-6 cm/dyne = 1e-3 m/N
```

In grams and cu this is `f_arm = 159.15 / sqrt(M C)`. **For a compliance at 100 Hz, the advisor multiplies by 1.7** to estimate the one at
10 Hz and marks the result as estimated.

### Rumble filter

```text
|H(f)| = -10 log10(1 + (f_c / f)^8) dB           Butterworth high-pass of 4th order, never above 0 dB
```

| Frequency | High-pass at 18 Hz | High-pass at 20 Hz |
|---|---|---|
| 5 Hz | -44.5 dB | -48.2 dB |
| 8 Hz | -28.2 dB | -31.8 dB |
| 10 Hz | -20.5 dB | -24.1 dB |
| 15 Hz | -7.2 dB | -10.4 dB |
| 20 Hz | -1.6 dB | -3.0 dB |
| 30 Hz | -0.1 dB | -0.2 dB |
| 40 Hz | 0.0 dB | 0.0 dB |

**The proposal only cuts.** It is a high-pass at 18 or 20 Hz and a limiter from -12.0 to -0.1 dBFS, and no option changes that.
`assert_cut_only` refuses every other filter, so also any EQ boost. Do not make up for the missing bass with one. See the [safety
invariants](guides/safety-invariants.md).

The filter protects the woofers. It does not cure a badly matched arm, and it does not take the warp signal out of the preamp and the ADC.
For the high-pass that your cabinet needs, see the [enclosure advisor](enclosure-advisor.md#subsonic-filter): a box tuned high can need a
higher corner.

## Reference tables

### Typical cartridges

**These are rough ranges for orientation, not limits of the advisor.** The data sheet of your cartridge counts.

| | MM `mm` | MI `mi` | High-output MC `mc_high` | Low-output MC `mc_low` |
|---|---|---|---|---|
| Output at 5 cm/s | 2.5 to 6 mV | 0.4 to 5 mV | 1.5 to 2.5 mV | 0.2 to 0.6 mV |
| Coil inductance | 300 to 700 mH | 2 to 600 mH | 0.1 to 1 mH | 0.005 to 0.1 mH |
| Coil resistance | 400 to 1500 ohm | 50 to 1500 ohm | 80 to 200 ohm | 2 to 40 ohm |
| Usual load | 47000 ohm | 47000 ohm | 47000 ohm | 10 to 25 times the coil |
| Load capacitance | Critical, often 100 to 300 pF | Depends on the inductance | Hardly matters | Hardly matters |
| Usual preamp gain | 35 to 45 dB | 35 to 60 dB | 40 to 50 dB | 55 to 70 dB |

The ideal gain also depends on the target. A hot ADC input such as the +22 dBu of the Scarlett needs more than a line input at -10 dBV.

### Line levels and interfaces

| Reference | dBu | dBV | Vrms |
|---|---|---|---|
| 0 dBu | 0.00 | -2.22 | 0.775 |
| 0 dBV | +2.22 | 0.00 | 1.000 |
| Consumer, `consumer_minus10dbv` | -7.78 | -10.00 | 0.316 |
| Professional, `pro_plus4dbu` | +4.00 | +1.78 | 1.228 |

| Preset | Full scale | Vrms at 0 dBFS | Nominal level at -18 dBFS | Valid for |
|---|---|---|---|---|
| `scarlett_2i2` | +22 dBu | 9.75 | +4 dBu | Focusrite Scarlett 2i2, 2nd to 4th generation |
| `umc1820` | +11 dBu | 2.75 | -7 dBu | Behringer U-PHORIA UMC1820 |

**The presets are the maximum input levels that the makers state for the line input at minimum gain**, taken as the level of 0 dBFS. They do
not hold for the microphone and instrument inputs. If the gain knob is up by 10 dB, full scale is 10 dB lower: give the result with
`--adc-full-scale-dbu`, here 12 instead of 22. **Check the manual of your interface and its revision.**

### Tonearm resonance zones

| Resonance | Status | Meaning |
|---|---|---|
| Below 7 Hz | `FAIL` | Warps excite it: large cone movement, unsteady tracking |
| 7 to below 8 Hz | `WARN` | Close to the warps. A rumble filter is recommended |
| 8 to 12 Hz | `PASS` | Between warps and music |
| Above 12 to 14 Hz | `WARN` | Close to the lowest bass |
| Above 14 Hz | `FAIL` | The resonance colors the bass |

`f_arm` in Hz by whole mass and compliance at 10 Hz:

| Whole mass | 8 cu | 12 cu | 16 cu | 20 cu | 30 cu |
|---|---|---|---|---|---|
| 10 g | 17.8 | 14.5 | 12.6 | 11.3 | 9.2 |
| 14 g | 15.0 | 12.3 | 10.6 | 9.5 | 7.8 |
| 18 g | 13.3 | 10.8 | 9.4 | 8.4 | 6.8 |
| 22 g | 12.0 | 9.8 | 8.5 | 7.6 | 6.2 |
| 28 g | 10.6 | 8.7 | 7.5 | 6.7 | 5.5 |

| Situation | High-pass |
|---|---|
| Ported subwoofer, any arm resonance | 20 Hz, 4th order |
| Arm resonance below 8 Hz, sealed or no subwoofer | 18 Hz, 4th order |
| Otherwise | None needed; one at 18 Hz does no harm |

## Status and exit codes

| Check | `WARN` | `FAIL` |
|---|---|---|
| Gain too high | More than 6 dB above the ideal gain | More than 12 dB above |
| Gain too low | More than 6 dB below the recommended gain | More than 15 dB below |
| Wrong preamp input | | `mc_low` at 48 dB or less, or another type at 55 dB or more, if the level is off by more than 6 dB in the same direction |
| Resistive load | Below 5 times the coil; `mc_low` from 10000 ohm; `mm` outside 22000 to 100000 ohm | Below 2 times the coil |
| Treble peak up to 20 kHz | More than 3 dB | More than 6 dB, only `mm` and `mi` |
| Treble at 15 kHz | More than 4 dB down | More than 9 dB down, only `mm` and `mi` |
| Capacitance | Outside the range of the maker, or above 1000 pF without a maximum. Too little is not judged for moving coils | |
| Preamp margin at the peaks | Below 3 dB | Below 0 dB |
| ADC peak | Above -1 dBFS | From 0 dBFS |
| Peak velocity | Stated below 25 cm/s | |
| Clicks | They overload the preamp or clip the ADC | |
| Arm resonance | 7 to 8 Hz and 12 to 14 Hz | Below 7 Hz or above 14 Hz |
| Rumble | A ported subwoofer or an arm resonance below 8 Hz, and no filter stated | |

A value exactly on a limit gets the better status, except at 0 dBFS, which clips. The status of the report is the worst of all findings.

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`, and for `--list-interfaces` and `--help` |
| 1 | `FAIL` |
| 2 | A refused value or wrong arguments: one line `error: ...` on stderr |

**A `WARN` also exits with 0.** To stop on warnings too, look at `status` in the JSON report. With `--json`, a refused value also prints
`code` and `message` as JSON on stdout. A wrong option, or text where a number belongs, only gives the line on stderr.

## Report

| Field | Meaning |
|---|---|
| `schema_version`, `kind` | 1 and `phono_cartridge` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | `ok` is `false` only for `FAIL` |
| `inputs` | All values with the defaults. They give the same report again |
| `gain`, `headroom`, `rumble` | The calculated values, always there |
| `resistive_load`, `capacitive_load`, `tonearm` | The calculated values, or `null` if the inputs are missing |
| `findings` | Each with `code`, `category`, `severity`, `message` and `recommendation` |
| `recommendations` | What to do, the failures first |
| `warnings`, `violations` | The messages that warn or fail |
| `not_judged` | What was not checked, and which values are missing |
| `assumptions`, `safety_note` | What the result rests on |

## Limits and assumptions

- **Nothing is measured.** The result is as good as the data sheets, and cartridges of one type differ from each other.
- **The compliance factor of 1.7 is an approximation.** Real cartridges are at about 1.5 to 2, which moves the resonance by up to about 8 %.
  Static compliance is another value and much higher; do not enter it.
- **The arm is a rigid mass on a spring without damping.** Damped arms and soft suspensions have a lower and wider peak. Only a test record
  shows the real one.
- **The preamp overload is only judged at 1 kHz.** RIAA playback gain is about 19 dB higher at 20 Hz and about 20 dB lower at 20 kHz. A
  preamp whose *output* clips therefore takes less input in the bass and more in the treble, but one whose *first stage* clips before the
  equalization takes no more in the treble. Clicks and mistracking reach far into the ultrasonic range, where a stage can overload although
  the margin here looks fine. Warps get almost the full bass gain. Look for overload figures at 20 Hz and 20 kHz in the data sheet.
- **The output swing of the preamp is not judged.** The peaks in the first example need 7.4 Vrms, more than many phono preamps deliver.
  Compare `Peak output` with the maximum output in the data sheet. If it is too high, use less gain and a lower `--nominal-headroom-dbfs`,
  or more gain at the interface.
- **The treble response is the electrical part alone**, with an ideal coil. Losses in the core and the mechanical resonance of the stylus
  are left out.
- **The loss in the load only counts the resistances.** At 1 kHz the inductance adds less than 0.1 dB for a normal MM at 47000 ohm, but
  about 0.35 dB for 500 mH into 10000 ohm.
- **The rated output is taken as the one without a load.** Many makers rate it into 47000 ohm; for an MM that is a difference of 0.1 to 0.3
  dB.
- **Both velocities have to be of the same kind**, both peak or both rms. Mixing them is an error of 3 dB.
- **A step-up transformer is not modeled.** Enter the whole gain, and as the load what the cartridge sees: the load of the preamp divided by
  the square of the turns ratio.
- **The preset is only the full scale.** Noise, distortion and the input impedance of the interface are not judged, nor are hum, tracking
  force and alignment.
- **0 dBFS is the level of a sine at full scale.** Check in the manual how your interface is rated.

## Tests

```sh
PYTHONPATH=. python3 -B tests/phono_cartridge_advisor.py
```

The tests are synthetic: they open no device and no network connection.

## Related pages

- [Analog input advisor](analog-input-advisor.md) and [turntable, tape deck or mixer](guides/analog-and-vinyl-setup.md): the whole way into
  CamillaDSP, and hum
- [Gain staging](gain-staging.md): from the DAC to the amplifier
- [Enclosure advisor](enclosure-advisor.md) and [driver excursion advisor](driver-excursion-advisor.md): what a ported woofer can take
- [Limiter advisor](limiter-advisor.md): the ceiling of the limiter
- [Safety invariants](guides/safety-invariants.md): the rules that every part of this project keeps
