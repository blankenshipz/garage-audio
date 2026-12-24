# Turntable, phono preamp and analog input guide

There is an old turntable on the shelf above the paint cans and a cassette deck in a box that says "keep". Both can play through CamillaDSP.
In between sit a few millivolts, a cable that changes the treble, an arm that bounces at 10 Hz and a compressor on the same circuit. This
guide shows what each of them does, and how to work it out **before** you plug anything in.

> **Status:** every preset holds **illustrative example values**, not measurements and not data sheets. All results are **calculated** from
> them.
> No turntable, tape deck or interface was used to write this page. The script records nothing, plays nothing and changes no setting.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Connect a vintage turntable or tape deck | [What plugs in where](#what-plugs-in-where) |
| Know why a long cable ruins the treble | [Cable capacitance and MM treble](#cable-capacitance-and-mm-treble) |
| Find out why an MC sounds thin and noisy | [A low-output MC in an MM input](#a-low-output-mc-in-an-mm-input) |
| Match arm and cartridge | [Tonearm and cartridge resonance](#tonearm-and-cartridge-resonance) |
| Keep warps out of a ported subwoofer | [Rumble and the ported subwoofer](#rumble-and-the-ported-subwoofer) |
| Stop clipping | [Groove peaks, RIAA and headroom](#groove-peaks-riaa-and-headroom) |
| Connect a deck or a mixer | [Line sources: -10 dBV and +4 dBu](#line-sources--10-dbv-and-4-dbu) |
| Get rid of a 60 Hz hum | [Hunting 60 Hz hum in a garage](#hunting-60-hz-hum-in-a-garage) |
| Enter your own gear | [Plan your own chain](#plan-your-own-chain) |
| Know what the script does not see | [Limits](#limits) |

Files: [`plan_turntable_chain.py`](../../examples/phono-analog/plan_turntable_chain.py), standard library only, and
[its tests](../../examples/phono-analog/test_turntable_chain.py). Every number and verdict comes from two advisors:
[`phono_cartridge_advisor.py`](../../garage_audio/phono_cartridge_advisor.py) ([reference](../phono-cartridge-advisor.md)) and
[`analog_input_advisor.py`](../../garage_audio/analog_input_advisor.py) ([reference](../analog-input-advisor.md)).

**Which guide do you need?** [Turntable, tape deck or mixer into CamillaDSP](analog-and-vinyl-setup.md) is the step-by-step setup, with its
own check, [`verify_analog_chain.py`](../../examples/analog-input/verify_analog_chain.py). This page is about the **why**, and its planner
looks further: at the coil, the cable, the arm and the groove peaks. [They differ in a few rules](#two-scripts-a-few-different-rules).

## The short version

1. **Preamp next to the turntable, short phono cable.** Its capacitance is part of the treble response of an MM cartridge.
2. **MM into an MM input, low-output MC into an MC input.** The interface cannot make up for missing phono gain.
3. **Aim for an arm resonance of 8 to 12 Hz.** Lower meets the warps, higher meets the music.
4. **No turntable on a ported subwoofer without a rumble high-pass.** Use 20 Hz, 4th order.
5. **Judge the level by the loudest groove**, about 16 dB above the rated output, and not by the average.
6. **Make the long cable a line-level one, and balanced if both ends are.** Feed all audio gear from one outlet strip.
7. **Never lift the safety ground of a power cord to cure hum.** Not even for a test.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root.

```sh
python3 examples/phono-analog/plan_turntable_chain.py --list-presets; echo "exit status: $?"
```

```text
Presets (illustrative example values):
  mm-scarlett-2i2 [PASS]: MM cartridge, phono preamp with 44 dB, line input of a Scarlett 2i2, short
      grounded cable.
  mm-umc1820 [PASS]: The same MM cartridge into a UMC1820. Its line input clips 11 dB earlier, so
      the preamp is set to 36 dB.
  mm-long-cable-treble [WARN]: MM cartridge with a long, high-capacitance RCA cable to the preamp.
      It makes the treble harsh around 10 kHz and dulls what is above.
  mc-low-mc-preamp [PASS]: Low-output MC into a real MC input: 66 dB and a load of 100 ohm.
  mc-low-into-mm-input [FAIL]: The same low-output MC plugged into an MM input by mistake: 40 dB and
      47000 ohm.
  ported-sub-with-filter [PASS]: MM turntable on a ported garage subwoofer, with a rumble high-pass
      in place.
  ported-sub-no-filter [FAIL]: The same turntable and ported subwoofer without a rumble high-pass.
  heavy-arm-soft-cartridge [WARN]: Soft, high-compliance cartridge in a heavy arm on a sealed
      subwoofer, without a rumble filter.
  long-rca-hum-and-clip [FAIL]: Preamp turned up to 46 dB, then 9 m of poorly shielded, unbalanced
      RCA to a UMC1820 on another outlet, past a compressor and dimmers.
  cassette-deck-line [PASS]: Cassette deck at -10 dBV into the line input of a UMC1820.
  balanced-plus4-mixer [PASS]: Mixer with a balanced +4 dBu output, 6 m of TRS cable to a Scarlett
      2i2.
exit status: 0
```

The word in brackets is the overall status. Without options the script plans `mm-scarlett-2i2`. This is the whole output:

```sh
python3 examples/phono-analog/plan_turntable_chain.py; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: mm-scarlett-2i2 (turntable source)
  MM cartridge, phono preamp with 44 dB, line input of a Scarlett 2i2, short grounded cable.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: PASS
  phono_chain PASS, phono_stage PASS, adc_headroom PASS, hum PASS, rumble_filter PASS (the worst one
  counts)

Phono chain: PASS (phono stage: PASS)
  Cartridge           mm, 5 mV at 5 cm/s, 4.916 mV with the load
  Gain                44.0 dB; ideal for the ADC 47.9 dB (error -3.9 dB), recommended 47.9 dB
                      ideal for pro_plus4dbu 47.8 dB (deviation -3.8 dB)
  Output              nominal 0.7792 Vrms, 0.1 dBu; peak 4.675 Vrms, 15.6 dBu
  Resistive load      47000 ohm, 58.75 times the coil of 800 ohm, loss 0.15 dB
  Capacitive load     220 pF
  Treble              resonance 16 kHz, Q 1.03, audible peak 1.4 dB; +1.3 dB at 10 kHz, +0.8 dB at
                      15 kHz, -2.4 dB at 20 kHz
  Preamp headroom     26.2 dB nominal, 10.6 dB at a peak of 30 cm/s
  Tonearm             9.80 Hz with 16.5 g and 16 cu
  Rumble              analog audit PASS, phono chain PASS; subwoofer sealed, filter no

ADC headroom: PASS
  Source              0.7792 Vrms, 0.1 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 22 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -21.9 dBFS, peak -6.4 dBFS, headroom 6.4 dB
  SNR of the ADC      88.1 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 1.2 m, phono level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        PASS (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [PASS] phono_chain GAIN_OK: The nominal level is 0.1 dBu, 3.9 dB below the target.
  - [PASS] phono_chain LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs
    0.15 dB.
  - [PASS] phono_chain TREBLE_OK: Coil and 220 pF resonate at 16.0 kHz; the peak in the audible band
    is 1.4 dB and 15 kHz is at +0.8 dB.
  - [PASS] phono_chain CAPACITANCE_OK: The load capacitance is 220 pF, which suits this cartridge.
  - [PASS] phono_chain PREAMP_MARGIN_OK: A peak of 30 cm/s gives 29.5 mV, 10.6 dB below the
    overload.
  - [PASS] phono_chain ADC_MARGIN_OK: A peak of 30 cm/s reaches -6.4 dBFS.
  - [PASS] phono_chain ARM_RESONANCE_OK: Arm and cartridge resonate at 9.8 Hz, within 8 to 12 Hz.
  - [PASS] phono_chain RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
  - [PASS] phono_stage gain: The nominal output is 3.81 dB below pro_plus4dbu.
  - [PASS] phono_stage overload_margin: The phono input overloads 26.02 dB above the nominal output
    of the cartridge.
  - [PASS] phono_stage capacitive_load: The load of 220 pF is within the recommended 150 to 300 pF.
  - [PASS] phono_stage resistive_load: The standard load of 47000 ohm is right.
  - [PASS] adc_headroom clip_risk: The peaks reach -6.38 dBFS.
  - [PASS] adc_headroom nominal_level: The nominal level is -21.95 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.
  - [PASS] rumble_filter subsonic_filter: No subsonic filter is stated and the subwoofer is not
    ported; a filter is still recommended.

Recommendations:
  - [general] phono_stage: Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or
    in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
  - [general] adc_headroom: Raise the preamp gain by 3.3 dB, to 3.3 dB of gain and 0.0 dB of pad.
    That gives a nominal level of about -18.6 dBFS and peaks of about -3.1 dBFS.
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  - Presets are illustrative example values, no measurements and no data sheets. Replace them with
    your own.
  - In the advice of adc_headroom "preamp gain" is the input gain of the audio interface, not the
    phono preamp. If several sections advise on the level, change one thing and run the plan again.
  - Read-only: nothing was changed. This is an estimate from stated values and replaces neither the
    data sheet nor a measurement. Turn the amplifiers off before you plug a phono cable or change a
    load, and start again at a low volume.
  - Read-only: nothing was changed. This judges stated values and is no measurement. Turn the
    amplifiers off before you plug or unplug a cable or a phono ground wire, start again at a low
    volume, and never disconnect the safety ground of a power cord to cure hum.
exit status: 0
```

Read it from the top: first the overall status, then the numbers, then one line for each check. `Recommendations` starts with what failed. A
`[general]` line is good practice and no fault: here the interface *could* take 3.3 dB more, but peaks of -6.4 dBFS are a good place to
stay.

**In the examples below, `(...)` stands for the `Notes` at the end.** They are the same for every turntable preset, so they are only printed
here. Nothing else is left out, unless the command itself cuts the output with `sed`.

### How the status is made

| Section | Judged by | Looks at |
|---|---|---|
| `phono_chain` | `audit_phono_chain` | Gain for your ADC, load, treble, groove peaks, arm resonance, rumble |
| `phono_stage` | `plan_phono_stage` | Gain for the line standard, overload above the rated output, load capacitance |
| `adc_headroom` | `evaluate_adc_headroom` | Clipping and level at the converter |
| `hum` | `evaluate_ground_loop_and_hum` | Hum risk of **one** cable |
| `rumble_filter` | `audit_analog_input_plan` | Whether a ported subwoofer has a filter |

**The worst section is the overall status.** A line source only has `adc_headroom` and `hum`.

## What plugs in where

```text
MM turntable        -> MM phono preamp (about 35 to 45 dB, RIAA) -> line input -> USB ADC -> CamillaDSP
low-output MC       -> MC phono preamp (about 55 to 70 dB, RIAA) -> line input -> USB ADC -> CamillaDSP
cassette, tape deck ----------------------------------------------> line input -> USB ADC -> CamillaDSP
mixer               ----------------------------------------------> line input -> USB ADC -> CamillaDSP
```

> **The Docker stack of this project has no analog input.** For these sources you run a CamillaDSP of your own, and nothing here enforces a
> high-pass or a limiter in it. [What that means](analog-and-vinyl-setup.md#camilladsp).

**Turn the amplifiers off before you plug or unplug a cable or a ground wire**, and start again at a low volume.

### A turntable from the attic

- **Find out what cartridge is in it.** MM and MC are what this page is about. Some old record players have a **ceramic or crystal**
  cartridge. It gives far more voltage and wants another load, so a normal phono input does not suit it, and the planner has no type for it.
- **Look for the ground wire.** It may be cut off, or tucked inside the base. Without it, the hum score goes up by 2.
- **Look for a `PHONO`/`LINE` switch.** `LINE` means that a preamp is built in and on. Use exactly **one** phono preamp.
- **Do not trust the old stylus or its rubber.** A suspension that has hardened has less compliance than the data sheet says.
- **Read the data sheet for "100 Hz".** Some makers state the compliance there, often Japanese ones. Give it with `--compliance-100hz-cu`.

### A cassette or tape deck

It gives line level, so it needs **no phono preamp and no rumble filter**. Use the line input of the interface, and not the microphone or
instrument input. If the deck has an output level knob, a setting that you can find again is worth more than the last decibel. Some old
decks have a DIN socket: get the right adapter and look up the level in the manual.

## Cable capacitance and MM treble

The coil of an MM cartridge is large: hundreds of millihenry. The cable is a small capacitor across it. Together they form a resonant
circuit:

```text
C     = tonearm wire + cable + preamp input
f_res = 1 / (2 * pi * sqrt(L * C))
```

Below the resonance the treble is lifted, and above it falls off steeply. **More capacitance moves the resonance down**, from the edge of
hearing into the cymbals. This uses the advisor to show it, for a coil of 450 mH and 800 ohm into 47000 ohm:

```sh
python3 - <<'PY'
from garage_audio.phono_cartridge_advisor import lc_resonance_hz, rlc_response_db
print('   C pF   f_res kHz   10 kHz   15 kHz   20 kHz')
for pf in (120, 220, 300, 460, 600):
    levels = [rlc_response_db(hz, 450, 800, 47000, pf) for hz in (10000, 15000, 20000)]
    print(f'{pf:7} {lc_resonance_hz(450, pf) / 1000:11.1f}', *(f'{level:+8.1f}' for level in levels))
PY
```

```text
   C pF   f_res kHz   10 kHz   15 kHz   20 kHz
    120        21.7     +0.1     -0.3     -1.6
    220        16.0     +1.3     +0.8     -2.4
    300        13.7     +2.2     +0.6     -4.3
    460        11.1     +3.8     -1.8     -8.1
    600         9.7     +4.0     -4.4    -10.8
```

The last three columns are in dB relative to 1 kHz. At 460 pF, 10 kHz is almost 4 dB up and 20 kHz is 8 dB down: **harsh and dull at the
same time**. A tone control does not cure that. This is the preset for it, with 330 pF in a cable of 2.8 m:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset mm-long-cable-treble; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: mm-long-cable-treble (turntable source)
  MM cartridge with a long, high-capacitance RCA cable to the preamp. It makes the treble harsh
  around 10 kHz and dulls what is above.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: WARN
  phono_chain WARN, phono_stage WARN, adc_headroom PASS, hum PASS, rumble_filter PASS (the worst one
  counts)

Phono chain: WARN (phono stage: WARN)
  Cartridge           mm, 5 mV at 5 cm/s, 4.916 mV with the load
  Gain                44.0 dB; ideal for the ADC 47.9 dB (error -3.9 dB), recommended 47.9 dB
                      ideal for pro_plus4dbu 47.8 dB (deviation -3.8 dB)
  Output              nominal 0.7792 Vrms, 0.1 dBu; peak 4.675 Vrms, 15.6 dBu
  Resistive load      47000 ohm, 58.75 times the coil of 800 ohm, loss 0.15 dB
  Capacitive load     460 pF
  Treble              resonance 11.06 kHz, Q 1.46, audible peak 3.8 dB; +3.8 dB at 10 kHz, -1.8 dB
                      at 15 kHz, -8.1 dB at 20 kHz
  Preamp headroom     26.2 dB nominal, 10.6 dB at a peak of 30 cm/s
  Tonearm             9.80 Hz with 16.5 g and 16 cu
  Rumble              analog audit PASS, phono chain PASS; subwoofer sealed, filter no

ADC headroom: PASS
  Source              0.7792 Vrms, 0.1 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 22 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -21.9 dBFS, peak -6.4 dBFS, headroom 6.4 dB
  SNR of the ADC      88.1 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 2.8 m, phono level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        WARN (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [PASS] phono_chain GAIN_OK: The nominal level is 0.1 dBu, 3.9 dB below the target.
  - [PASS] phono_chain LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs
    0.15 dB.
  - [WARN] phono_chain TREBLE_PEAK: Coil and 460 pF resonate at 11.1 kHz and lift the treble by up
    to 3.8 dB, which sounds harsh.
  - [WARN] phono_chain CAPACITANCE_TOO_HIGH: The load capacitance is 460 pF, above the 300 pF of the
    maker.
  - [PASS] phono_chain PREAMP_MARGIN_OK: A peak of 30 cm/s gives 29.5 mV, 10.6 dB below the
    overload.
  - [PASS] phono_chain ADC_MARGIN_OK: A peak of 30 cm/s reaches -6.4 dBFS.
  - [PASS] phono_chain ARM_RESONANCE_OK: Arm and cartridge resonate at 9.8 Hz, within 8 to 12 Hz.
  - [PASS] phono_chain RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
  - [PASS] phono_stage gain: The nominal output is 3.81 dB below pro_plus4dbu.
  - [PASS] phono_stage overload_margin: The phono input overloads 26.02 dB above the nominal output
    of the cartridge.
  - [WARN] phono_stage capacitive_load: The load of 460 pF is above the recommended 150 to 300 pF,
    which moves the treble resonance down and makes the upper treble uneven.
  - [PASS] phono_stage resistive_load: The standard load of 47000 ohm is right.
  - [PASS] adc_headroom clip_risk: The peaks reach -6.38 dBFS.
  - [PASS] adc_headroom nominal_level: The nominal level is -21.95 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.
  - [PASS] rumble_filter subsonic_filter: No subsonic filter is stated and the subwoofer is not
    ported; a filter is still recommended.

Recommendations:
  - [WARN] phono_chain: Reduce the capacitance: a shorter or low-capacitance cable, or a lower
    setting of the preamp.
  - [WARN] phono_chain: Take away at least 160 pF: a shorter or low-capacitance cable, or a lower
    setting of the preamp.
  - [WARN] phono_stage: Use a shorter or low-capacitance tonearm cable, or a lower capacitance
    setting of the preamp.
  - [general] phono_stage: Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or
    in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
  - [general] adc_headroom: Raise the preamp gain by 3.3 dB, to 3.3 dB of gain and 0.0 dB of pad.
    That gives a nominal level of about -18.6 dBFS and peaks of about -3.1 dBFS.
  - [general] hum: Keep the phono cable shorter than 1.5 m: put the phono preamp next to the
    turntable and run line level from there.
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  (...)
exit status: 0
```

What to do, best first:

1. **Move the preamp to the turntable** and make the line cable the long one.
2. **Use a low-capacitance cable.** Look for pF per metre in the data sheet, not for gold on the plugs. Cheap RCA cable often states no
   figure at all, and the length multiplies whatever it is.
3. **Turn down the input capacitance** of the preamp, if it has a switch.

**Shorter is not always better.** The maker of the cartridge gives a range, and the total should be *inside* it. Below the range, the
advisor warns too. And **`--cable-length-m` does not change the capacitance**: the planner cannot know the pF per metre. Change both:

```text
--preset mm-long-cable-treble --cable-pf 90 --cable-length-m 1.2      -> PASS
```

This is about MM. The coil of a low-output MC is thousands of times smaller, and its resonance is far above hearing. The real treble also
has the [mechanical resonance of the stylus](#limits) in it, which this sum leaves out.

## A low-output MC in an MM input

A low-output MC gives about a tenth of the voltage of an MM. Its own input has 20 to 30 dB more gain and a load of about 100 ohm. This is
the right way:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset mc-low-mc-preamp; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: mc-low-mc-preamp (turntable source)
  Low-output MC into a real MC input: 66 dB and a load of 100 ohm.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: PASS
  phono_chain PASS, phono_stage PASS, adc_headroom PASS, hum PASS, rumble_filter PASS (the worst one
  counts)

Phono chain: PASS (phono stage: PASS)
  Cartridge           mc_low, 0.4 mV at 5 cm/s, 0.3636 mV with the load
  Gain                66.0 dB; ideal for the ADC 70.6 dB (error -4.6 dB), recommended 70.6 dB
                      ideal for pro_plus4dbu 69.7 dB (deviation -3.7 dB)
  Output              nominal 0.7256 Vrms, -0.6 dBu; peak 4.353 Vrms, 15.0 dBu
  Resistive load      100 ohm, 10 times the coil of 10 ohm, loss 0.83 dB
  Capacitive load     220 pF
  Treble              resonance 1959 kHz, Q 0.28, audible peak 0.0 dB; -0.0 dB at 10 kHz, -0.0 dB at
                      15 kHz, -0.0 dB at 20 kHz
  Preamp headroom     28.8 dB nominal, 13.2 dB at a peak of 30 cm/s
  Tonearm             10.26 Hz with 18.5 g and 13 cu
  Rumble              analog audit PASS, phono chain PASS; subwoofer sealed, filter no

ADC headroom: PASS
  Source              0.7255 Vrms, -0.6 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 22 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -22.6 dBFS, peak -7.0 dBFS, headroom 7.0 dB
  SNR of the ADC      87.4 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 1.2 m, phono level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        PASS (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [PASS] phono_chain GAIN_OK: The nominal level is -0.6 dBu, 4.6 dB below the target.
  - [PASS] phono_chain LOAD_OK: The load of 100 ohm is 10 times the coil resistance and costs 0.83
    dB.
  - [PASS] phono_chain TREBLE_OK: Coil and 220 pF resonate at 1959.1 kHz; the peak in the audible
    band is 0.0 dB and 15 kHz is at -0.0 dB.
  - [PASS] phono_chain CAPACITANCE_OK: The load capacitance is 220 pF, which suits this cartridge.
  - [PASS] phono_chain PREAMP_MARGIN_OK: A peak of 30 cm/s gives 2.18 mV, 13.2 dB below the
    overload.
  - [PASS] phono_chain ADC_MARGIN_OK: A peak of 30 cm/s reaches -7.0 dBFS.
  - [PASS] phono_chain ARM_RESONANCE_OK: Arm and cartridge resonate at 10.3 Hz, within 8 to 12 Hz.
  - [PASS] phono_chain RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
  - [PASS] phono_stage gain: The nominal output is 3.75 dB below pro_plus4dbu.
  - [PASS] phono_stage overload_margin: The phono input overloads 27.95 dB above the nominal output
    of the cartridge.
  - [PASS] phono_stage resistive_load: A load of 100 ohm is at least 10 times the coil impedance of
    10 ohm.
  - [PASS] adc_headroom clip_risk: The peaks reach -7.00 dBFS.
  - [PASS] adc_headroom nominal_level: The nominal level is -22.57 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.
  - [PASS] rumble_filter subsonic_filter: No subsonic filter is stated and the subwoofer is not
    ported; a filter is still recommended.

Recommendations:
  - [general] phono_stage: Set the load of the MC input to about 100 ohm.
  - [general] phono_stage: Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or
    in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
  - [general] adc_headroom: Raise the preamp gain by 4.0 dB, to 4.0 dB of gain and 0.0 dB of pad.
    That gives a nominal level of about -18.6 dBFS and peaks of about -3.0 dBFS.
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - phono_stage: The capacitance matters for MM cartridges; it is not judged for MC.
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  (...)
exit status: 0
```

And this is the same cartridge in the socket next to it:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset mc-low-into-mm-input; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: mc-low-into-mm-input (turntable source)
  The same low-output MC plugged into an MM input by mistake: 40 dB and 47000 ohm.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: FAIL
  phono_chain FAIL, phono_stage WARN, adc_headroom WARN, hum PASS, rumble_filter PASS (the worst one
  counts)

Phono chain: FAIL (phono stage: WARN)
  Cartridge           mc_low, 0.4 mV at 5 cm/s, 0.3999 mV with the load
  Gain                40.0 dB; ideal for the ADC 69.7 dB (error -29.7 dB), recommended 69.7 dB
                      ideal for pro_plus4dbu 69.7 dB (deviation -29.7 dB)
  Output              nominal 0.03999 Vrms, -25.7 dBu; peak 0.2399 Vrms, -10.2 dBu
  Resistive load      47000 ohm, 4700 times the coil of 10 ohm, loss 0.00 dB
  Capacitive load     220 pF
  Treble              resonance 1959 kHz, Q 28.63, audible peak 0.0 dB; +0.0 dB at 10 kHz, +0.0 dB
                      at 15 kHz, +0.0 dB at 20 kHz
  Preamp headroom     48.0 dB nominal, 32.4 dB at a peak of 30 cm/s
  Tonearm             10.26 Hz with 18.5 g and 13 cu
  Rumble              analog audit PASS, phono chain PASS; subwoofer sealed, filter no

ADC headroom: WARN
  Source              0.03999 Vrms, -25.7 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 22 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -47.7 dBFS, peak -32.2 dBFS, headroom 32.2 dB
  SNR of the ADC      62.3 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 1.2 m, phono level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        WARN (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [FAIL] phono_chain UNDER_GAIN: The nominal level is -25.7 dBu, 29.7 dB below the target: too
    little gain brings up the noise of everything after the preamp.
  - [FAIL] phono_chain MC_INTO_MM_INPUT: A low-output MC runs into a gain of 40 dB, which is made
    for MM.
  - [WARN] phono_chain MC_LOAD_TOO_HIGH: A load of 47000 ohm hardly damps a low-output MC: its
    ultrasonic resonance can ring and pick up radio.
  - [PASS] phono_chain TREBLE_OK: Coil and 220 pF resonate at 1959.1 kHz; the peak in the audible
    band is 0.0 dB and 15 kHz is at +0.0 dB.
  - [PASS] phono_chain CAPACITANCE_OK: The load capacitance is 220 pF, which suits this cartridge.
  - [PASS] phono_chain PREAMP_MARGIN_OK: A peak of 30 cm/s gives 2.4 mV, 32.4 dB below the overload.
  - [PASS] phono_chain ADC_MARGIN_OK: A peak of 30 cm/s reaches -32.2 dBFS.
  - [PASS] phono_chain ARM_RESONANCE_OK: Arm and cartridge resonate at 10.3 Hz, within 8 to 12 Hz.
  - [PASS] phono_chain RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
  - [WARN] phono_stage gain: The nominal output is 29.75 dB below pro_plus4dbu; at most 6 dB is
    recommended.
  - [PASS] phono_stage overload_margin: The phono input overloads 47.95 dB above the nominal output
    of the cartridge.
  - [PASS] phono_stage resistive_load: A load of 100 ohm is at least 10 times the coil impedance of
    10 ohm.
  - [PASS] adc_headroom clip_risk: The peaks reach -32.17 dBFS.
  - [WARN] adc_headroom nominal_level: The nominal level is -47.75 dBFS, below -30 dBFS: noise gets
    louder with the music.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.
  - [PASS] rumble_filter subsonic_filter: No subsonic filter is stated and the subwoofer is not
    ported; a filter is still recommended.

Recommendations:
  - [FAIL] phono_chain: Raise the gain of the phono preamp to about 69.7 dB.
  - [FAIL] phono_chain: Use an MC input or a step-up transformer for a whole gain of about 69.7 dB.
  - [WARN] phono_chain: Load the MC with 10 to 25 times its coil resistance, 100 to 250 ohm.
  - [WARN] phono_stage: Set the phono preamp to a gain of about 69.7 dB, or as close as its switches
    allow.
  - [WARN] adc_headroom: Raise the preamp gain by 29.1 dB, to 29.1 dB of gain and 0.0 dB of pad.
    That gives a nominal level of about -18.6 dBFS and peaks of about -3.1 dBFS.
  - [general] phono_stage: Set the load of the MC input to about 100 ohm.
  - [general] phono_stage: Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or
    in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - phono_stage: The capacitance matters for MM cartridges; it is not judged for MC.
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  (...)
exit status: 1
```

**Why noisy?** The music arrives almost 30 dB too low. When you turn it up later, you turn up the hiss of everything after the phono preamp
with it. The distance to the noise of the ADC shrinks from 87.4 to 62.3 dB, and the noise of the phono stage, which is not in that number,
comes on top.

**Why thin?** Look at `Treble`: up to 20 kHz the calculated response is **flat**, so no bass is lost in the cartridge circuit. It sounds
thin mostly because it is quiet, and ears lose bass first at low levels. The load of 47000 ohm adds a fault of its own: it leaves the
ultrasonic resonance at about 2 MHz undamped (Q 28.6), which can ring and pick up radio.

**Do not fix it at the interface.** The report offers 29.1 dB of input gain, because the ADC section only sees a quiet source. That lifts
the noise as well. Use an MC input or a step-up transformer.

The other way round is just as wrong: an MM into an MC input is far too loud, and the MC input overloads much earlier.

## Tonearm and cartridge resonance

The stylus sits on a tiny spring, and the arm is the mass on it. Together they bounce at one frequency:

```text
f = 1 / (2 * pi * sqrt(M * C))        M = arm + cartridge + screws, C = compliance at 10 Hz
```

| Resonance | Status | What happens |
|---|---|---|
| Below 7 Hz | FAIL | Warps and footsteps shake the arm |
| 7 to below 8 Hz | WARN | Close to the warps |
| 8 to 12 Hz | PASS | Between the warps and the music |
| Above 12 to 14 Hz | WARN | Close to the lowest bass |
| Above 14 Hz | FAIL | Colors the bass |

**Heavy arm, stiff cartridge. Light arm, soft cartridge.** Vintage gear is often mixed the wrong way round:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset heavy-arm-soft-cartridge; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: heavy-arm-soft-cartridge (turntable source)
  Soft, high-compliance cartridge in a heavy arm on a sealed subwoofer, without a rumble filter.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: WARN
  phono_chain WARN, phono_stage PASS, adc_headroom PASS, hum PASS, rumble_filter PASS (the worst one
  counts)

Phono chain: WARN (phono stage: PASS)
  Cartridge           mm, 5 mV at 5 cm/s, 4.916 mV with the load
  Gain                36.0 dB; ideal for the ADC 36.9 dB (error -0.9 dB), recommended 36.9 dB
                      ideal for consumer_minus10dbv 36.0 dB (deviation -0.0 dB)
  Output              nominal 0.3102 Vrms, -7.9 dBu; peak 1.861 Vrms, 7.6 dBu
  Resistive load      47000 ohm, 58.75 times the coil of 800 ohm, loss 0.15 dB
  Capacitive load     220 pF
  Treble              resonance 16 kHz, Q 1.03, audible peak 1.4 dB; +1.3 dB at 10 kHz, +0.8 dB at
                      15 kHz, -2.4 dB at 20 kHz
  Preamp headroom     26.2 dB nominal, 10.6 dB at a peak of 30 cm/s
  Tonearm             7.49 Hz with 20.5 g and 22 cu
  Rumble              analog audit PASS, phono chain WARN; subwoofer sealed, filter no; proposal:
                      high-pass 18 Hz, order 4, limiter -1 dBFS (never applied)

ADC headroom: PASS
  Source              0.3102 Vrms, -7.9 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 11 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -18.9 dBFS, peak -3.4 dBFS, headroom 3.4 dB
  SNR of the ADC      91.1 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 1.2 m, phono level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        PASS (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [PASS] phono_chain GAIN_OK: The nominal level is -7.9 dBu, 0.9 dB below the target.
  - [PASS] phono_chain LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs
    0.15 dB.
  - [PASS] phono_chain TREBLE_OK: Coil and 220 pF resonate at 16.0 kHz; the peak in the audible band
    is 1.4 dB and 15 kHz is at +0.8 dB.
  - [PASS] phono_chain CAPACITANCE_OK: The load capacitance is 220 pF, which suits this cartridge.
  - [PASS] phono_chain PREAMP_MARGIN_OK: A peak of 30 cm/s gives 29.5 mV, 10.6 dB below the
    overload.
  - [PASS] phono_chain ADC_MARGIN_OK: A peak of 30 cm/s reaches -3.4 dBFS.
  - [WARN] phono_chain ARM_RESONANCE_LOW: Arm and cartridge resonate at 7.5 Hz, where warped records
    excite it.
  - [WARN] phono_chain RUMBLE_FILTER_MISSING: The low arm resonance sends large warp signals to the
    woofers. No rumble filter is stated.
  - [PASS] phono_stage gain: The nominal output is 0.02 dB below consumer_minus10dbv.
  - [PASS] phono_stage overload_margin: The phono input overloads 26.02 dB above the nominal output
    of the cartridge.
  - [PASS] phono_stage capacitive_load: The load of 220 pF is within the recommended 150 to 300 pF.
  - [PASS] phono_stage resistive_load: The standard load of 47000 ohm is right.
  - [PASS] adc_headroom clip_risk: The peaks reach -3.38 dBFS.
  - [PASS] adc_headroom nominal_level: The nominal level is -18.95 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.
  - [PASS] rumble_filter subsonic_filter: No subsonic filter is stated and the subwoofer is not
    ported; a filter is still recommended.

Recommendations:
  - [WARN] phono_chain: Bring the whole mass down to at most 17.9 g with a lighter arm or headshell,
    or use a cartridge of at most 19.3 cu.
  - [WARN] phono_chain: Add a cut-only high-pass at 18 Hz (Butterworth, 4th order) in CamillaDSP
    before the woofers, with a limiter at -1 dBFS. Do not make up for it with a bass boost.
  - [general] phono_stage: Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or
    in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  (...)
exit status: 0
```

The advice has the two ways out: at most 17.9 g in total, or a cartridge of at most 19.3 cu. With a lighter arm it fits:

```text
--preset heavy-arm-soft-cartridge --tonearm-effective-mass-g 8        -> PASS
```

- **Effective mass is not the weight of the arm.** It is in the data sheet, often with the original headshell. Another headshell changes it.
- **Use the dynamic compliance.** Static compliance is a much higher number and gives a resonance that is too low.
- **A filter does not cure a bad match.** It protects the woofers, but the stylus still wobbles in the groove.

## Rumble and the ported subwoofer

A record turns 33 times a minute, and a warp lifts the stylus with every turn. The warp itself is slow, but its shape has faster parts, and
the arm resonance magnifies those near **10 Hz**. Then the phono preamp helps: RIAA playback lifts the lowest bass by almost 20 dB against 1
kHz. You hear nothing of it. The woofer sees it all.

A **sealed** box has an air spring that holds the cone. A **ported** box lets go of it below its tuning, and the cone flaps freely. See
[below the tuning](driver-excursion-and-port-chuffing-guide.md#below-the-tuning) for how fast that adds up. So this fails on purpose:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset ported-sub-no-filter; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: ported-sub-no-filter (turntable source)
  The same turntable and ported subwoofer without a rumble high-pass.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: FAIL
  phono_chain WARN, phono_stage WARN, adc_headroom PASS, hum PASS, rumble_filter FAIL (the worst one
  counts)

Phono chain: WARN (phono stage: WARN)
  Cartridge           mm, 5 mV at 5 cm/s, 4.916 mV with the load
  Gain                36.0 dB; ideal for the ADC 36.9 dB (error -0.9 dB), recommended 36.9 dB
                      ideal for consumer_minus10dbv 36.0 dB (deviation -0.0 dB)
  Output              nominal 0.3102 Vrms, -7.9 dBu; peak 1.861 Vrms, 7.6 dBu
  Resistive load      47000 ohm, 58.75 times the coil of 800 ohm, loss 0.15 dB
  Capacitive load     220 pF
  Treble              resonance 16 kHz, Q 1.03, audible peak 1.4 dB; +1.3 dB at 10 kHz, +0.8 dB at
                      15 kHz, -2.4 dB at 20 kHz
  Preamp headroom     26.2 dB nominal, 10.6 dB at a peak of 30 cm/s
  Tonearm             9.80 Hz with 16.5 g and 16 cu
  Rumble              analog audit FAIL, phono chain WARN; subwoofer ported, filter no; proposal:
                      high-pass 20 Hz, order 4, limiter -1 dBFS (never applied)

ADC headroom: PASS
  Source              0.3102 Vrms, -7.9 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 11 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -18.9 dBFS, peak -3.4 dBFS, headroom 3.4 dB
  SNR of the ADC      91.1 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 1.2 m, phono level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        FAIL (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [PASS] phono_chain GAIN_OK: The nominal level is -7.9 dBu, 0.9 dB below the target.
  - [PASS] phono_chain LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs
    0.15 dB.
  - [PASS] phono_chain TREBLE_OK: Coil and 220 pF resonate at 16.0 kHz; the peak in the audible band
    is 1.4 dB and 15 kHz is at +0.8 dB.
  - [PASS] phono_chain CAPACITANCE_OK: The load capacitance is 220 pF, which suits this cartridge.
  - [PASS] phono_chain PREAMP_MARGIN_OK: A peak of 30 cm/s gives 29.5 mV, 10.6 dB below the
    overload.
  - [PASS] phono_chain ADC_MARGIN_OK: A peak of 30 cm/s reaches -3.4 dBFS.
  - [PASS] phono_chain ARM_RESONANCE_OK: Arm and cartridge resonate at 9.8 Hz, within 8 to 12 Hz.
  - [WARN] phono_chain RUMBLE_FILTER_MISSING: A ported subwoofer does not control its cone below the
    tuning, and warps can drive it past its excursion limit. No rumble filter is stated.
  - [PASS] phono_stage gain: The nominal output is 0.02 dB below consumer_minus10dbv.
  - [PASS] phono_stage overload_margin: The phono input overloads 26.02 dB above the nominal output
    of the cartridge.
  - [PASS] phono_stage capacitive_load: The load of 220 pF is within the recommended 150 to 300 pF.
  - [PASS] phono_stage resistive_load: The standard load of 47000 ohm is right.
  - [PASS] adc_headroom clip_risk: The peaks reach -3.38 dBFS.
  - [PASS] adc_headroom nominal_level: The nominal level is -18.95 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.
  - [FAIL] rumble_filter subsonic_filter: A turntable feeds a ported subwoofer without a stated
    subsonic filter: a warped record can drive the woofer past its excursion limit.

Recommendations:
  - [FAIL] rumble_filter: Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or
    in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
  - [WARN] phono_chain: Add a cut-only high-pass at 20 Hz (Butterworth, 4th order) in CamillaDSP
    before the woofers, with a limiter at -1 dBFS. Do not make up for it with a bass boost.
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  (...)
exit status: 1
```

The turntable, the preamp and the level are all fine. One missing filter makes the difference. With it:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset ported-sub-with-filter; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: ported-sub-with-filter (turntable source)
  MM turntable on a ported garage subwoofer, with a rumble high-pass in place.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: PASS
  phono_chain PASS, phono_stage PASS, adc_headroom PASS, hum PASS, rumble_filter PASS (the worst one
  counts)

Phono chain: PASS (phono stage: PASS)
  Cartridge           mm, 5 mV at 5 cm/s, 4.916 mV with the load
  Gain                36.0 dB; ideal for the ADC 36.9 dB (error -0.9 dB), recommended 36.9 dB
                      ideal for consumer_minus10dbv 36.0 dB (deviation -0.0 dB)
  Output              nominal 0.3102 Vrms, -7.9 dBu; peak 1.861 Vrms, 7.6 dBu
  Resistive load      47000 ohm, 58.75 times the coil of 800 ohm, loss 0.15 dB
  Capacitive load     220 pF
  Treble              resonance 16 kHz, Q 1.03, audible peak 1.4 dB; +1.3 dB at 10 kHz, +0.8 dB at
                      15 kHz, -2.4 dB at 20 kHz
  Preamp headroom     26.2 dB nominal, 10.6 dB at a peak of 30 cm/s
  Tonearm             9.80 Hz with 16.5 g and 16 cu
  Rumble              analog audit PASS, phono chain PASS; subwoofer ported, filter yes

ADC headroom: PASS
  Source              0.3102 Vrms, -7.9 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 11 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -18.9 dBFS, peak -3.4 dBFS, headroom 3.4 dB
  SNR of the ADC      91.1 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 1.2 m, phono level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        PASS (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [PASS] phono_chain GAIN_OK: The nominal level is -7.9 dBu, 0.9 dB below the target.
  - [PASS] phono_chain LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs
    0.15 dB.
  - [PASS] phono_chain TREBLE_OK: Coil and 220 pF resonate at 16.0 kHz; the peak in the audible band
    is 1.4 dB and 15 kHz is at +0.8 dB.
  - [PASS] phono_chain CAPACITANCE_OK: The load capacitance is 220 pF, which suits this cartridge.
  - [PASS] phono_chain PREAMP_MARGIN_OK: A peak of 30 cm/s gives 29.5 mV, 10.6 dB below the
    overload.
  - [PASS] phono_chain ADC_MARGIN_OK: A peak of 30 cm/s reaches -3.4 dBFS.
  - [PASS] phono_chain ARM_RESONANCE_OK: Arm and cartridge resonate at 9.8 Hz, within 8 to 12 Hz.
  - [PASS] phono_chain RUMBLE_FILTER_PRESENT: A rumble filter is stated to be in place.
  - [PASS] phono_stage gain: The nominal output is 0.02 dB below consumer_minus10dbv.
  - [PASS] phono_stage overload_margin: The phono input overloads 26.02 dB above the nominal output
    of the cartridge.
  - [PASS] phono_stage capacitive_load: The load of 220 pF is within the recommended 150 to 300 pF.
  - [PASS] phono_stage resistive_load: The standard load of 47000 ohm is right.
  - [PASS] adc_headroom clip_risk: The peaks reach -3.38 dBFS.
  - [PASS] adc_headroom nominal_level: The nominal level is -18.95 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.
  - [PASS] rumble_filter subsonic_filter: A subsonic filter is in place.

Recommendations:
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  (...)
exit status: 0
```

### The filter

The advisor proposes a **Butterworth high-pass of 4th order**, at **20 Hz** for a ported subwoofer and at 18 Hz if only the arm resonance is
too low, plus a limiter. It only cuts:

| Frequency | 5 Hz | 8 Hz | 10 Hz | 20 Hz | 30 Hz | 40 Hz |
|---|---|---|---|---|---|---|
| High-pass at 18 Hz | -44.5 dB | -28.2 dB | -20.5 dB | -1.6 dB | -0.1 dB | 0.0 dB |
| High-pass at 20 Hz | -48.2 dB | -31.8 dB | -24.1 dB | -3.0 dB | -0.2 dB | 0.0 dB |

So the 20 Hz filter takes away more at 10 Hz than RIAA has added, and leaves the music alone. As CamillaDSP filters, the proposal is:

```yaml
filters:
  phono_rumble_highpass:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 20.0
      order: 4
  phono_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
```

- **The planner never applies it.** Put both names into the `pipeline` step of every woofer output, the limiter last, and
  [lint your copy](../dsp-linter.md#check-a-configuration).
- **-1 dBFS is a ceiling for the signal, and no protection for a certain driver.** For that, see
  [a safe limiter ceiling](driver-excursion-and-port-chuffing-guide.md#a-safe-limiter-ceiling).
- **Do not make up for the lost 20 Hz with a bass boost.** That puts the excursion right back.
- **Your box may need a higher corner.** This filter is about the record, and the high-pass of the box is about its tuning. If they differ,
  the higher one counts: see [which corner](analog-and-vinyl-setup.md#which-corner).
- **Ported main speakers need it too.**
- **A filter in the phono preamp is even better placed.** It keeps the rumble out of the ADC as well. Look up its corner.

**Say `--has-rumble-filter` only if a filter is really there.** The planner believes you.

## Groove peaks, RIAA and headroom

A record is cut with little bass and much treble, and the phono preamp turns that around. All gains and levels on this page are those at **1
kHz**, where the curve is at 0 dB.

A cartridge "of 5 mV" gives that at 5 cm/s. Loud records go much further:

| Loudest groove | Above 5 cm/s | From a 5 mV cartridge, without a load |
|---|---|---|
| 30 cm/s (the default) | +15.6 dB | 30 mV |
| 50 cm/s (a very hot cut) | +20.0 dB | 50 mV |

These peaks have to pass **two gates**:

1. **The input of the preamp.** Its limit is in the data sheet in mV at 1 kHz. If it is overloaded, **turning down afterwards does not
   help**.
2. **The ADC.** What clips there is gone too. A limiter in CamillaDSP comes later and cannot undo it.

| Gate | Section | WARN | FAIL |
|---|---|---|---|
| Preamp, loudest groove | `phono_chain` | Less than 3 dB below the overload | Overloaded |
| Preamp, rated output | `phono_stage` | Less than 18 dB below the overload | Less than 12 dB |
| ADC, loudest groove | `phono_chain` | Above -1 dBFS | From 0 dBFS |
| ADC, loudest groove | `adc_headroom` | Above -3 dBFS | Above -1 dBFS |

This is a weak preamp input, with an overload limit of 30 mV, and a hot record:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preamp-input-overload-mv 30 --peak-groove-velocity-cm-s 50 | sed '1,/^Findings:/d; /^Not judged:/,$d'
```

```text
  - [PASS] phono_chain GAIN_OK: The nominal level is 0.1 dBu, 3.9 dB below the target.
  - [PASS] phono_chain LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs
    0.15 dB.
  - [PASS] phono_chain TREBLE_OK: Coil and 220 pF resonate at 16.0 kHz; the peak in the audible band
    is 1.4 dB and 15 kHz is at +0.8 dB.
  - [PASS] phono_chain CAPACITANCE_OK: The load capacitance is 220 pF, which suits this cartridge.
  - [FAIL] phono_chain PREAMP_OVERLOAD: A peak of 50 cm/s gives 49.2 mV and overloads the preamp by
    4.3 dB.
  - [PASS] phono_chain ADC_MARGIN_OK: A peak of 50 cm/s reaches -1.9 dBFS.
  - [PASS] phono_chain ARM_RESONANCE_OK: Arm and cartridge resonate at 9.8 Hz, within 8 to 12 Hz.
  - [PASS] phono_chain RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
  - [PASS] phono_stage gain: The nominal output is 3.81 dB below pro_plus4dbu.
  - [WARN] phono_stage overload_margin: The phono input overloads 15.56 dB above the nominal output
    of the cartridge; at least 18 dB is recommended.
  - [PASS] phono_stage capacitive_load: The load of 220 pF is within the recommended 150 to 300 pF.
  - [PASS] phono_stage resistive_load: The standard load of 47000 ohm is right.
  - [WARN] adc_headroom clip_risk: The peaks reach -1.94 dBFS; at most -3 dBFS is recommended.
  - [PASS] adc_headroom nominal_level: The nominal level is -21.95 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.
  - [PASS] rumble_filter subsonic_filter: No subsonic filter is stated and the subwoofer is not
    ported; a filter is still recommended.

Recommendations:
  - [FAIL] phono_chain: Use a phono input with a higher overload level. Turning down after the
    preamp does not help.
  - [WARN] phono_stage: Use a phono input with a higher overload limit, a lower gain setting of the
    preamp if that raises its limit, or a cartridge with a lower output. Turning down the level
    after the preamp does not help.
  - [WARN] adc_headroom: Raise the pad by 1.1 dB, to 0.0 dB of gain and 1.1 dB of pad. That gives a
    nominal level of about -23.0 dBFS and peaks of about -3.0 dBFS.
  - [general] phono_stage: Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or
    in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.
```

### The same turntable, another interface

Interfaces do not clip at the same level. The advisor has **+22 dBu for the Scarlett 2i2 and +11 dBu for the UMC1820**, for the line input
at minimum gain, as stated by the makers. They were not measured here. **Check the manual of your model and its revision**, and use
`--adc-max-input-dbu` if it says something else. This chain has the gain that suits the UMC1820:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset mm-umc1820; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: mm-umc1820 (turntable source)
  The same MM cartridge into a UMC1820. Its line input clips 11 dB earlier, so the preamp is set to
  36 dB.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: PASS
  phono_chain PASS, phono_stage PASS, adc_headroom PASS, hum PASS, rumble_filter PASS (the worst one
  counts)

Phono chain: PASS (phono stage: PASS)
  Cartridge           mm, 5 mV at 5 cm/s, 4.916 mV with the load
  Gain                36.0 dB; ideal for the ADC 36.9 dB (error -0.9 dB), recommended 36.9 dB
                      ideal for consumer_minus10dbv 36.0 dB (deviation -0.0 dB)
  Output              nominal 0.3102 Vrms, -7.9 dBu; peak 1.861 Vrms, 7.6 dBu
  Resistive load      47000 ohm, 58.75 times the coil of 800 ohm, loss 0.15 dB
  Capacitive load     220 pF
  Treble              resonance 16 kHz, Q 1.03, audible peak 1.4 dB; +1.3 dB at 10 kHz, +0.8 dB at
                      15 kHz, -2.4 dB at 20 kHz
  Preamp headroom     26.2 dB nominal, 10.6 dB at a peak of 30 cm/s
  Tonearm             9.80 Hz with 16.5 g and 16 cu
  Rumble              analog audit PASS, phono chain PASS; subwoofer sealed, filter no

ADC headroom: PASS
  Source              0.3102 Vrms, -7.9 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 11 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -18.9 dBFS, peak -3.4 dBFS, headroom 3.4 dB
  SNR of the ADC      91.1 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 1.2 m, phono level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        PASS (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [PASS] phono_chain GAIN_OK: The nominal level is -7.9 dBu, 0.9 dB below the target.
  - [PASS] phono_chain LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs
    0.15 dB.
  - [PASS] phono_chain TREBLE_OK: Coil and 220 pF resonate at 16.0 kHz; the peak in the audible band
    is 1.4 dB and 15 kHz is at +0.8 dB.
  - [PASS] phono_chain CAPACITANCE_OK: The load capacitance is 220 pF, which suits this cartridge.
  - [PASS] phono_chain PREAMP_MARGIN_OK: A peak of 30 cm/s gives 29.5 mV, 10.6 dB below the
    overload.
  - [PASS] phono_chain ADC_MARGIN_OK: A peak of 30 cm/s reaches -3.4 dBFS.
  - [PASS] phono_chain ARM_RESONANCE_OK: Arm and cartridge resonate at 9.8 Hz, within 8 to 12 Hz.
  - [PASS] phono_chain RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
  - [PASS] phono_stage gain: The nominal output is 0.02 dB below consumer_minus10dbv.
  - [PASS] phono_stage overload_margin: The phono input overloads 26.02 dB above the nominal output
    of the cartridge.
  - [PASS] phono_stage capacitive_load: The load of 220 pF is within the recommended 150 to 300 pF.
  - [PASS] phono_stage resistive_load: The standard load of 47000 ohm is right.
  - [PASS] adc_headroom clip_risk: The peaks reach -3.38 dBFS.
  - [PASS] adc_headroom nominal_level: The nominal level is -18.95 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.
  - [PASS] rumble_filter subsonic_filter: No subsonic filter is stated and the subwoofer is not
    ported; a filter is still recommended.

Recommendations:
  - [general] phono_stage: Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or
    in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  (...)
exit status: 0
```

Four more decibels, a normal setting for an MM preamp, and it clips. This **override** shows the output up to the findings:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset mm-umc1820 --preamp-gain-db 40 | sed '/^Findings:/,$d'
```

```text
Turntable and analog input chain plan

Preset: mm-umc1820 (turntable source)
  The same MM cartridge into a UMC1820. Its line input clips 11 dB earlier, so the preamp is set to
  36 dB.
  Illustrative example values. Replace them with your own.
Overrides:
  --preamp-gain-db: 40 (preset: 36)

OVERALL STATUS: FAIL
  phono_chain FAIL, phono_stage PASS, adc_headroom FAIL, hum PASS, rumble_filter PASS (the worst one
  counts)

Phono chain: FAIL (phono stage: PASS)
  Cartridge           mm, 5 mV at 5 cm/s, 4.916 mV with the load
  Gain                40.0 dB; ideal for the ADC 36.9 dB (error +3.1 dB), recommended 36.9 dB
                      ideal for consumer_minus10dbv 36.0 dB (deviation +4.0 dB)
  Output              nominal 0.4916 Vrms, -3.9 dBu; peak 2.95 Vrms, 11.6 dBu
  Resistive load      47000 ohm, 58.75 times the coil of 800 ohm, loss 0.15 dB
  Capacitive load     220 pF
  Treble              resonance 16 kHz, Q 1.03, audible peak 1.4 dB; +1.3 dB at 10 kHz, +0.8 dB at
                      15 kHz, -2.4 dB at 20 kHz
  Preamp headroom     26.2 dB nominal, 10.6 dB at a peak of 30 cm/s
  Tonearm             9.80 Hz with 16.5 g and 16 cu
  Rumble              analog audit PASS, phono chain PASS; subwoofer sealed, filter no

ADC headroom: FAIL
  Source              0.4916 Vrms, -3.9 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 11 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -14.9 dBFS, peak 0.6 dBFS, headroom -0.6 dB
  SNR of the ADC      95.1 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 1.2 m, phono level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        FAIL (it only warns for hum; this plan counts the hum section itself)
```

Note `phono_stage PASS`: 40 dB is fine for a -10 dBV line input. It is the peaks at *this* ADC that do not fit. Go back to about 36 dB, or
put a pad before the interface. **Do one of them, not both**, and run the plan again.

At the interface, start with the input gain at minimum, play the loudest passage and watch the meter. **The meter is right if it disagrees
with the planner.** The setup guide has the [steps](analog-and-vinyl-setup.md#set-it-at-the-interface).

## Line sources: -10 dBV and +4 dBu

| Name | Vrms | dBu | Found on |
|---|---|---|---|
| Consumer, -10 dBV | 0.316 | -7.8 | Cassette decks, many preamps, RCA |
| 1 Vrms | 1.0 | +2.2 | Headphone and aux outputs |
| Pro, +4 dBu | 1.228 | +4.0 | Mixers, studio gear, XLR and TRS |
| 2 Vrms | 2.0 | +8.2 | Many CD players and DACs, at full scale |

**-10 dBV and +4 dBu are 11.8 dB apart**, and not 14: they count from different references. A cassette deck is the easy case:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset cassette-deck-line; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: cassette-deck-line (line source)
  Cassette deck at -10 dBV into the line input of a UMC1820.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: PASS
  adc_headroom PASS, hum PASS (the worst one counts)

ADC headroom: PASS
  Source              0.3162 Vrms, -7.8 dBu, peaks 12.0 dB above
  ADC                 0 dBFS at 11 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -18.8 dBFS, peak -6.8 dBFS, headroom 6.8 dB
  SNR of the ADC      91.2 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 2 m, line level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        PASS (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [PASS] adc_headroom clip_risk: The peaks reach -6.78 dBFS.
  - [PASS] adc_headroom nominal_level: The nominal level is -18.79 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 2 from unbalanced.

Recommendations:
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - phono_chain, phono_stage and rumble_filter: the source is not a turntable.
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  - Presets are illustrative example values, no measurements and no data sheets. Replace them with
    your own.
  - In the advice of adc_headroom "preamp gain" is the input gain of the audio interface, not the
    phono preamp. If several sections advise on the level, change one thing and run the plan again.
  - Read-only: nothing was changed. This judges stated values and is no measurement. Turn the
    amplifiers off before you plug or unplug a cable or a phono ground wire, start again at a low
    volume, and never disconnect the safety ground of a power cord to cure hum.
exit status: 0
```

That is the whole output again. Its notes are shorter than those of a turntable.

If you swap the deck for something with a nominal level of 2 Vrms, the same socket is far too sensitive:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset cassette-deck-line --source-standard aux_2vrms | sed '/^Findings:/,$d'
```

```text
Turntable and analog input chain plan

Preset: cassette-deck-line (line source)
  Cassette deck at -10 dBV into the line input of a UMC1820.
  Illustrative example values. Replace them with your own.
Overrides:
  --source-standard: aux_2vrms (preset: consumer_minus10dbv)

OVERALL STATUS: FAIL
  adc_headroom FAIL, hum PASS (the worst one counts)

ADC headroom: FAIL
  Source              2 Vrms, 8.2 dBu, peaks 12.0 dB above
  ADC                 0 dBFS at 11 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -2.8 dBFS, peak 9.2 dBFS, headroom -9.2 dB
  SNR of the ADC      107.2 dB, without the noise of the source

Hum: PASS
  Cable               unbalanced_rca, 2 m, line level
  Risk                low, score 2 (unbalanced 2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        FAIL (it only warns for hum; this plan counts the hum section itself)
```

`aux_2vrms` counts 2 Vrms as the **nominal** level and adds the peaks on top. For a CD player, 2 Vrms is usually the level at **full
scale**, so nothing comes on top. Add `--crest-db 0` for such a source. The last line then only warns, because the peaks are at -2.8 dBFS
and the advisor wants -3 dBFS:

```text
--preset cassette-deck-line --source-standard aux_2vrms                       -> FAIL
--preset cassette-deck-line --source-standard aux_2vrms --input-pad-db 15.3   -> PASS
--preset cassette-deck-line --source-standard aux_2vrms --crest-db 0          -> WARN
```

### Balanced or unbalanced

An **unbalanced** cable (RCA) has one signal wire, and its shield is also the return. Hum current in the shield adds to the music. A
**balanced** cable (XLR or TRS) carries the signal twice, and the input takes the difference. What was picked up on the way is on both wires
and drops out.

- **Both ends have to be balanced.** An adapter from RCA to TRS or XLR does not make the line balanced.
- **Balanced does not mean +4 dBu.** The plug tells you about hum, not about the level. Look up both.
- **In a garage, use balanced for everything beyond a few metres**, if your gear has it.

A mixer across the room, 6 m away:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset balanced-plus4-mixer; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: balanced-plus4-mixer (line source)
  Mixer with a balanced +4 dBu output, 6 m of TRS cable to a Scarlett 2i2.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: PASS
  adc_headroom PASS, hum PASS (the worst one counts)

ADC headroom: PASS
  Source              1.228 Vrms, 4.0 dBu, peaks 14.0 dB above
  ADC                 0 dBFS at 22 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -18.0 dBFS, peak -4.0 dBFS, headroom 4.0 dB
  SNR of the ADC      92.0 dB, without the noise of the source

Hum: PASS
  Cable               balanced_trs, 6 m, line level
  Risk                low, score 1 (long_cable 1)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        PASS (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [PASS] adc_headroom clip_risk: The peaks reach -3.99 dBFS.
  - [PASS] adc_headroom nominal_level: The nominal level is -18.00 dBFS.
  - [PASS] hum hum_risk: The hum risk is low, with a score of 1 from long_cable.

Recommendations:
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - phono_chain, phono_stage and rumble_filter: the source is not a turntable.
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  - Presets are illustrative example values, no measurements and no data sheets. Replace them with
    your own.
  - In the advice of adc_headroom "preamp gain" is the input gain of the audio interface, not the
    phono preamp. If several sections advise on the level, change one thing and run the plan again.
  - Read-only: nothing was changed. This judges stated values and is no measurement. Turn the
    amplifiers off before you plug or unplug a cable or a phono ground wire, start again at a low
    volume, and never disconnect the safety ground of a power cord to cure hum.
exit status: 0
```

6 m of balanced cable cost only 1 point. But the level only fits because the Scarlett takes +22 dBu. With `--interface umc1820`, the same
mixer gets **FAIL**, with peaks at +7.0 dBFS: turn down its output or use a pad.

## Hunting 60 Hz hum in a garage

Here is a garage classic. The hum is bad, so somebody has turned up the preamp to drown it:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset long-rca-hum-and-clip; echo "exit status: $?"
```

```text
Turntable and analog input chain plan

Preset: long-rca-hum-and-clip (turntable source)
  Preamp turned up to 46 dB, then 9 m of poorly shielded, unbalanced RCA to a UMC1820 on another
  outlet, past a compressor and dimmers.
  Illustrative example values. Replace them with your own.

OVERALL STATUS: FAIL
  phono_chain FAIL, phono_stage WARN, adc_headroom FAIL, hum FAIL, rumble_filter PASS (the worst one
  counts)

Phono chain: FAIL (phono stage: WARN)
  Cartridge           mm, 5 mV at 5 cm/s, 4.916 mV with the load
  Gain                46.0 dB; ideal for the ADC 36.9 dB (error +9.1 dB), recommended 36.9 dB
                      ideal for consumer_minus10dbv 36.0 dB (deviation +10.0 dB)
  Output              nominal 0.9809 Vrms, 2.1 dBu; peak 5.886 Vrms, 17.6 dBu
  Resistive load      47000 ohm, 58.75 times the coil of 800 ohm, loss 0.15 dB
  Capacitive load     220 pF
  Treble              resonance 16 kHz, Q 1.03, audible peak 1.4 dB; +1.3 dB at 10 kHz, +0.8 dB at
                      15 kHz, -2.4 dB at 20 kHz
  Preamp headroom     26.2 dB nominal, 10.6 dB at a peak of 30 cm/s
  Tonearm             9.80 Hz with 16.5 g and 16 cu
  Rumble              analog audit PASS, phono chain PASS; subwoofer sealed, filter no

ADC headroom: FAIL
  Source              0.9809 Vrms, 2.1 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 11 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -8.9 dBFS, peak 6.6 dBFS, headroom -6.6 dB
  SNR of the ADC      101.1 dB, without the noise of the source

Hum: FAIL
  Cable               unbalanced_rca, 9 m, line level
  Risk                high, score 8 (unbalanced 2, very_long_cable 2, separate_outlets 2, shop_emi
                      2)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        FAIL (it only warns for hum; this plan counts the hum section itself)

Findings:
  - [WARN] phono_chain OVER_GAIN: The nominal level is 2.1 dBu, 9.1 dB above the target: too much
    gain leaves too little headroom.
  - [PASS] phono_chain LOAD_OK: The load of 47000 ohm is 58.75 times the coil resistance and costs
    0.15 dB.
  - [PASS] phono_chain TREBLE_OK: Coil and 220 pF resonate at 16.0 kHz; the peak in the audible band
    is 1.4 dB and 15 kHz is at +0.8 dB.
  - [PASS] phono_chain CAPACITANCE_OK: The load capacitance is 220 pF, which suits this cartridge.
  - [PASS] phono_chain PREAMP_MARGIN_OK: A peak of 30 cm/s gives 29.5 mV, 10.6 dB below the
    overload.
  - [FAIL] phono_chain ADC_CLIPPING: A peak of 30 cm/s reaches 6.6 dBFS: the ADC clips.
  - [PASS] phono_chain ARM_RESONANCE_OK: Arm and cartridge resonate at 9.8 Hz, within 8 to 12 Hz.
  - [PASS] phono_chain RUMBLE_OK: Nothing here calls for a rumble filter; one at 18 Hz does no harm.
  - [WARN] phono_stage gain: The nominal output is 9.99 dB above consumer_minus10dbv; at most 6 dB
    is recommended.
  - [PASS] phono_stage overload_margin: The phono input overloads 26.02 dB above the nominal output
    of the cartridge.
  - [PASS] phono_stage capacitive_load: The load of 220 pF is within the recommended 150 to 300 pF.
  - [PASS] phono_stage resistive_load: The standard load of 47000 ohm is right.
  - [FAIL] adc_headroom clip_risk: The peaks reach 6.62 dBFS, above the maximum of -1 dBFS: the ADC
    can clip.
  - [PASS] adc_headroom nominal_level: The nominal level is -8.95 dBFS.
  - [FAIL] hum hum_risk: The hum risk is high, with a score of 8 from unbalanced, very_long_cable,
    separate_outlets, shop_emi.
  - [PASS] rumble_filter subsonic_filter: No subsonic filter is stated and the subwoofer is not
    ported; a filter is still recommended.

Recommendations:
  - [FAIL] phono_chain: Lower the gain of the phono preamp to about 36.9 dB. A limiter in the DSP
    comes after the ADC and cannot undo this.
  - [FAIL] adc_headroom: Raise the pad by 9.7 dB, to 0.0 dB of gain and 9.7 dB of pad. That gives a
    nominal level of about -18.6 dBFS and peaks of about -3.1 dBFS.
  - [FAIL] hum: Feed the source, the preamp and the audio interface from one circuit and one outlet
    strip, so that all grounds meet at one point (star grounding). Check that the strip can carry
    the load.
  - [WARN] phono_chain: Lower the gain of the phono preamp to about 36.9 dB.
  - [WARN] phono_stage: Set the phono preamp to a gain of about 36.0 dB, or as close as its switches
    allow.
  - [general] phono_stage: Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or
    in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
  - [general] hum: Use an isolation transformer with a ground lift or a balanced DI box for the long
    unbalanced run, at line level and not between the cartridge and the preamp.
  - [general] hum: Keep the cable and the preamp away from dimmers, fluorescent ballasts,
    compressors and motors, and feed those from another circuit.
  - [general] hum: Keep signal cables away from power cords, and cross them at 90 degrees where they
    have to meet.

Not judged:
  - hum: only the one stated cable run is judged; run the plan again for every other cable.

Notes:
  (...)
exit status: 1
```

Two faults, two repairs. Take the gain back first, then work on the cable:

| Change, each on top of the one before | Hum score | Overall |
|---|---|---|
| None | 8, high | FAIL |
| `--preamp-gain-db 36` | 8, high | FAIL |
| `--connection-type balanced_trs --no-separate-ac-outlets` | 4, moderate | WARN |
| `--no-near-shop-emi` | 2, low | PASS |

If your preamp only has RCA outputs, choosing `balanced_trs` is not enough. You need an audio isolation transformer or a DI box **at line
level**, never between the cartridge and the preamp.

### How the score works

| Factor | Points |
|---|---|
| RCA cable | 2 |
| Longer than 3 m / longer than 7 m | 1 / 2 |
| Devices on separate outlets | 2 |
| Phono run without a ground wire | 2 |
| Dimmers, ballasts, compressors or motors near | 2 |

0 to 2 points pass, 3 to 5 warn, and 6 or more fail. **It is a score for planning. It does not listen, and it finds no ground loop.**

### If it hums already

> **Never lift the safety ground of a power cord**: no cheater plug, no cut pin. The [safety
> rules](../power-grounding-advisor.md#safety-rules) have
> no exception. The thin ground wire of the turntable is something else, and that one you *do* connect.

Low volume, and amplifiers off whenever you touch a plug. Change one thing at a time:

1. **Check the ground wire of the turntable.** Connected to the ground post of the preamp, and tight?
2. **Unplug the line cable at the interface.** Does it still hum? Then the trouble is after the preamp: interface, computer or amplifier. If
   it is quiet, look upstream.
3. **Unplug the turntable from the preamp**, and the ground wire too. If the hum goes away, it comes from the turntable or its cable. An
   open phono input can hum on its own, so do not judge by a small change.
4. **Move things.** If it changes when you turn the preamp or move the cable, it is picked up from a field: a power supply, a transformer, a
   motor. Get away from it.
5. **Switch off the garage, one device at a time**: compressor, dimmer, fluorescent light, charger. A buzz that follows the light is a
   dimmer or a ballast.
6. **Plug all audio gear into one outlet strip** that can carry it. If that cures it, it was a loop between two outlets.
7. **Then get a balanced line or an audio transformer** for the long run.

| You hear | First suspects |
|---|---|
| Deep 60 Hz hum | Missing phono ground, ground loop, power cord beside the cable |
| 120 Hz hum | Ground loop, or a worn power supply in an old deck |
| Harsh buzz | Dimmer, LED driver, ballast |
| Whine that follows the computer | USB ground noise |

The planner names 60, 120 and 180 Hz, so that you know where to look on a spectrum; with `--mains-hz 50` it names 50, 100 and 150 Hz. For a
ranked list of causes, use [diagnosing hum](../power-grounding-advisor.md#diagnosing-hum).

**Do not notch out 60 Hz in CamillaDSP.** It takes bass out of the music and leaves the harmonics. Fix the cable.

## Plan your own chain

1. **Take the nearest preset** and replace **every** value that you know. Whatever you leave out stays an example.
2. **Collect the data sheets**: rated output *and its velocity*, inductance, resistance, load range, mass and compliance of the cartridge;
   gain, load, input capacitance and overload of the preamp; maximum input of the interface.
3. **Run it once per cable.** `--is-phono-run` is the cable before the preamp. `--no-is-phono-run` is the line cable after it.

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset mm-umc1820 --rated-output-mv 3.5 --preamp-gain-db 40 \
  --cable-pf 120 --compliance-100hz-cu 10 --no-is-phono-run --cable-length-m 5 | sed '/^Findings:/,$d'
```

```text
Turntable and analog input chain plan

Preset: mm-umc1820 (turntable source)
  The same MM cartridge into a UMC1820. Its line input clips 11 dB earlier, so the preamp is set to
  36 dB.
  Illustrative example values. Replace them with your own.
Overrides:
  --rated-output-mv: 3.5 (preset: 5)
  --preamp-gain-db: 40 (preset: 36)
  --cable-pf: 120 (preset: 90)
  --compliance-100hz-cu: 10 (preset: not given)
  --is-phono-run: no (preset: yes)
  --cable-length-m: 5 (preset: 1.2)
Dropped from the preset: compliance_cu

OVERALL STATUS: WARN
  phono_chain PASS, phono_stage PASS, adc_headroom WARN, hum WARN, rumble_filter PASS (the worst one
  counts)

Phono chain: PASS (phono stage: PASS)
  Cartridge           mm, 3.5 mV at 5 cm/s, 3.441 mV with the load
  Gain                40.0 dB; ideal for the ADC 40.0 dB (error -0.0 dB), recommended 40.0 dB
                      ideal for consumer_minus10dbv 39.1 dB (deviation +0.9 dB)
  Output              nominal 0.3441 Vrms, -7.0 dBu; peak 2.065 Vrms, 8.5 dBu
  Resistive load      47000 ohm, 58.75 times the coil of 800 ohm, loss 0.15 dB
  Capacitive load     250 pF
  Treble              resonance 15.01 kHz, Q 1.09, audible peak 1.8 dB; +1.6 dB at 10 kHz, +0.8 dB
                      at 15 kHz, -3.1 dB at 20 kHz
  Preamp headroom     29.3 dB nominal, 13.7 dB at a peak of 30 cm/s
  Tonearm             9.50 Hz with 16.5 g and 17 cu (estimated from 100 Hz)
  Rumble              analog audit PASS, phono chain PASS; subwoofer sealed, filter no

ADC headroom: WARN
  Source              0.3441 Vrms, -7.0 dBu, peaks 15.6 dB above
  ADC                 0 dBFS at 11 dBu, pad 0 dB, input gain 0 dB
  Level               nominal -18.0 dBFS, peak -2.5 dBFS, headroom 2.5 dB
  SNR of the ADC      92.0 dB, without the noise of the source

Hum: WARN
  Cable               unbalanced_rca, 5 m, line level
  Risk                moderate, score 3 (unbalanced 2, long_cable 1)
  Hum would be at     60 Hz, 120 Hz, 180 Hz
  Analog audit        WARN (it only warns for hum; this plan counts the hum section itself)
```

`Dropped from the preset` names what your option has replaced. The compliance at 100 Hz takes the place of the one at 10 Hz and is
multiplied by 1.7, which is an estimate. `--source-vrms` drops the source standard, and **another `--cartridge-type` drops the coil and the
capacitance range**, because they belonged to the old cartridge. The output and the mass stay, so check them.

### All presets

| Preset | Source | Status | Not passed | Exit status |
|---|---|---|---|---|
| `mm-scarlett-2i2` | turntable | **PASS** | none | 0 |
| `mm-umc1820` | turntable | **PASS** | none | 0 |
| `mm-long-cable-treble` | turntable | **WARN** | `phono_chain` WARN, `phono_stage` WARN | 0 |
| `mc-low-mc-preamp` | turntable | **PASS** | none | 0 |
| `mc-low-into-mm-input` | turntable | **FAIL** | `phono_chain` FAIL, `phono_stage` WARN, `adc_headroom` WARN | 1 |
| `ported-sub-with-filter` | turntable | **PASS** | none | 0 |
| `ported-sub-no-filter` | turntable | **FAIL** | `phono_chain` WARN, `phono_stage` WARN, `rumble_filter` FAIL | 1 |
| `heavy-arm-soft-cartridge` | turntable | **WARN** | `phono_chain` WARN | 0 |
| `long-rca-hum-and-clip` | turntable | **FAIL** | `phono_chain` FAIL, `phono_stage` WARN, `adc_headroom` FAIL, `hum` FAIL | 1 |
| `cassette-deck-line` | line | **PASS** | none | 0 |
| `balanced-plus4-mixer` | line | **PASS** | none | 0 |

### Options

| Option | Meaning |
|---|---|
| `--preset NAME` | The starting values. The default is `mm-scarlett-2i2` |
| `--list-presets` | Lists the presets with their status. Only goes together with `--json` |
| `--json` | Prints JSON, with the whole reports of the advisors |
| `-h`, `--help` | Shows the help |

An option marked "on or off" has a counterpart that starts with `--no-`, such as `--no-has-rumble-filter`.

**Turntables only**

| Option | Value | Meaning |
|---|---|---|
| `--cartridge-type` | `mm`, `mc_low`, `mc_high`, `mi` | Kind of cartridge |
| `--rated-output-mv` | 0.01 to 50 mV | Rated output at 1 kHz |
| `--reference-velocity-cm-s` | 0.5 to 20 cm/s | Velocity of the rated output |
| `--preamp-gain-db` | 0 to 100 dB | Gain of the phono preamp at 1 kHz |
| `--target-line-standard` | `consumer_minus10dbv`, `pro_plus4dbu` | Line level the preamp is meant to reach |
| `--preamp-input-overload-mv` | 0.1 to 5000 mV | Input overload of the preamp at 1 kHz |
| `--peak-groove-velocity-cm-s` | 5 to 100 cm/s | Loudest groove, 25 to 50 is realistic |
| `--click-above-peak-db` | 0 to 40 dB | Clicks above the loudest groove |
| `--coil-inductance-mh` | 0.0001 to 5000 mH | Inductance of the coil |
| `--coil-resistance-ohm` | 0.1 to 20000 ohm | Resistance of the coil |
| `--load-resistance-ohm` | 1 to 1000000 ohm | Load of the preamp input |
| `--tonearm-wire-pf` | 0 to 10000 pF | Capacitance of the tonearm wire |
| `--cable-pf` | 0 to 10000 pF | Capacitance of the cable to the preamp |
| `--preamp-input-pf` | 0 to 10000 pF | Capacitance of the preamp input |
| `--recommended-min-pf` | 0 to 10000 pF | Least load capacitance of the cartridge maker |
| `--recommended-max-pf` | 1 to 10000 pF | Most load capacitance of the cartridge maker |
| `--tonearm-effective-mass-g` | 1 to 100 g | Effective mass of the arm |
| `--cartridge-mass-g` | 0.5 to 50 g | Mass of the cartridge |
| `--mounting-hardware-g` | 0 to 30 g | Mass of screws and nuts |
| `--compliance-cu` | 1 to 100 cu | Compliance at 10 Hz |
| `--compliance-100hz-cu` | 1 to 100 cu | Compliance at 100 Hz instead |
| `--subwoofer-type` | `ported`, `sealed`, `none` | Kind of subwoofer |
| `--has-rumble-filter` | on or off | A rumble high-pass is in place |
| `--limiter-dbfs` | -12 to -0.1 dBFS | Limiter ceiling of the proposed rumble filter |
| `--is-phono-run` | on or off | The judged cable is the one before the preamp, and not the line run after it |
| `--has-phono-ground-wire` | on or off | The ground wire of the turntable is connected |

**Line sources only**

| Option | Value | Meaning |
|---|---|---|
| `--source-standard` | `consumer_minus10dbv`, `pro_plus4dbu`, `aux_1vrms`, `aux_2vrms` | Nominal level of the source |
| `--source-vrms` | 0.0001 to 100 Vrms | Nominal level of the source instead |
| `--crest-db` | 0 to 40 dB | Peaks above the nominal level |

**Every source**

| Option | Value | Meaning |
|---|---|---|
| `--interface` | `scarlett_2i2`, `umc1820` | Audio interface, line input at minimum gain |
| `--adc-max-input-dbu` | -20 to 40 dBu | Level of a sine at 0 dBFS; goes before the one of the interface |
| `--adc-dynamic-range-db` | 40 to 150 dB | Dynamic range of the ADC |
| `--input-pad-db` | 0 to 120 dB | Attenuation before the ADC, as a positive number |
| `--interface-gain-db` | -60 to 120 dB | Input gain of the interface above its minimum |
| `--target-nominal-dbfs` | -40 to -6 dBFS | Wanted nominal level in the ADC |
| `--connection-type` | `unbalanced_rca`, `balanced_trs`, `balanced_xlr` | Kind of cable |
| `--cable-length-m` | 0.01 to 200 m | Length of the cable, for hum only |
| `--separate-ac-outlets` | on or off | The devices are on separate outlets |
| `--near-shop-emi` | on or off | Dimmers, ballasts, compressors or motors are near |
| `--mains-hz` | `50`, `60` | Mains frequency |

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | PASS **or WARN**. Read the warnings anyway |
| 1 | FAIL: at least one section failed |
| 2 | Invalid input. One line `error: ...` on standard error, and nothing on standard output |

In a pipe, such as those with `sed` above, the shell reports the status of the last command, and not that of the planner.

### Invalid input

A cassette deck has no phono cable, so this is refused, and not ignored:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset cassette-deck-line --cable-pf 330; echo "exit status: $?"
```

```text
error: --cable-pf: only applies to a turntable source, and preset cassette-deck-line is a line source
exit status: 2
```

Numbers out of range and `nan` are refused too:

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preamp-gain-db nan; echo "exit status: $?"
```

```text
error: argument --preamp-gain-db: 'nan' is not a finite number
exit status: 2
```

### JSON

```sh
python3 examples/phono-analog/plan_turntable_chain.py --preset ported-sub-no-filter --json | python3 -c '
import json, sys
plan = json.load(sys.stdin)
print(plan["status"], plan["exit_code"], plan["sections"])
print(json.dumps(plan["reports"]["phono_chain"]["rumble"], indent=2))'
```

```text
FAIL 1 {'phono_chain': 'WARN', 'phono_stage': 'WARN', 'adc_headroom': 'PASS', 'hum': 'PASS', 'rumble_filter': 'FAIL'}
{
  "subwoofer_type": "ported",
  "recommended": true,
  "highpass_hz": 20.0,
  "highpass_order": 4,
  "attenuation_at_arm_resonance_db": -24.8153,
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
```

`reports` holds everything the advisors have said, here with the proposed filters. `findings`, `recommendations`, `not_judged` and
`overrides` are lists and objects of their own.

## Two scripts, a few different rules

| | This planner | [`verify_analog_chain.py`](analog-and-vinyl-setup.md#5-run-the-check) |
|---|---|---|
| High hum risk | **Fails** | Only warns, as `audit_analog_input_plan` does: hum does not damage a speaker |
| Rumble filter | Yes or no. The corner is not asked | Asks for the corner, and accepts 18 to 30 Hz |
| Groove peaks | From the groove velocity, 15.6 dB with the defaults | A stated crest |
| Coil, treble, arm resonance | Judged | Not judged |
| Interface | Two presets, or your number | Your number |

They do not contradict each other about the filter: **20 Hz suits both.** Within this planner, two rules can look odd at first:

- **A ported subwoofer without a filter** only warns in `phono_chain` and `phono_stage`, but fails in `rumble_filter`. The worst one counts.
- **`Analog audit`** in the hum section is the status of the *whole* analog audit, and not only of the hum. It can differ from the overall
  status in both directions.

## Limits

The advisors are calculators. They know what you type in and nothing else.

**Both**

- **Nothing is measured.** Data sheets have tolerances, and old gear drifts.
- **Presets are illustrative.** `PASS` for a preset says nothing about a product, and nothing about your chain.
- **`PASS` only covers what was judged.** What is missing is listed under `Not judged` and does not lower the status. With `--cartridge-type
  mi` and nothing else, the plan passes *without* a look at the load, the treble or the capacitance range.
- **Not in it at all:** tracking force, alignment, wear, wow and flutter, the accuracy of the RIAA curve, tape azimuth and noise reduction,
  and ceramic cartridges.

**`phono_cartridge_advisor.py`**

- **Treble is the electrical part alone.** The mechanical resonance of stylus and cantilever is left out. It lifts the treble of many MM
  cartridges again, which is why a moderate loss passes.
- **Treble trouble of a moving coil only ever warns.**
- **Overload is judged at 1 kHz.** Trouble at 20 Hz or 20 kHz, and ultrasonic clicks, are not seen.
- **Warp signals are not part of the peak level.** They can use up headroom in the preamp and in the ADC that the plan shows as free.
- **The output swing of the preamp is not judged.** Compare the peak in `Output`, 4.675 Vrms in the first example, with its data sheet.
- **Clicks** are only judged if you give `--click-above-peak-db`, and they never fail.
- **The arm is a rigid mass on a spring without damping**, with one resonance. The factor of 1.7 for a compliance at 100 Hz is an estimate;
  real cartridges are at about 1.5 to 2.
- **A step-up transformer is not modeled.** Give the whole gain, and the load that the cartridge sees.
- **It knows a ported *subwoofer* only**, and neither its tuning nor its excursion. Ported main speakers do not count.

**`analog_input_advisor.py`**

- **`plan_phono_stage` has no moving iron.** The planner passes `mi` on as `mm`, and says so in the notes.
- **`plan_phono_stage` does not see your load resistor.** It names the load that would be right, and so `phono_stage resistive_load` passes
  even in the example with the MC in the MM input. `phono_chain` is the one that judges your real load.
- **One cable at a time.** The turntable presets judge the phono cable, except for `long-rca-hum-and-clip`, which judges the line cable.
- **Cable shielding is not an input.** The "poorly shielded" cable in that preset gets no point for it. The quality of plugs and solder is
  not in it either.
- **A balanced cable gets the same points as RCA for outlets and motors nearby**, although it copes much better with both. 9 m of balanced
  cable with separate outlets and a compressor nearby reaches 6 points, and so fails here.
- **A phono cable that is a little too long gets advice, but no point.** From 1.5 m on it says so; points start above 3 m.
- **High hum only warns in `audit_analog_input_plan`.** The failure in this planner comes from the hum section.
- **`SNR of the ADC` is the converter alone.** The noise of the record, the tape and the preamp is not in it, so the real one is lower.
- **The filter is taken on trust**, with no question about corner, slope or place.

**The planner itself**

- **`--cable-length-m` only counts for hum, and `--cable-pf` only for the treble.** Neither changes the other.
- **The line cable has no treble check.** A long one on a preamp with a high output impedance can lose treble: the
  [cabling advisor](../cabling-advisor.md#interconnect-run) works that out.
- **The interface presets are a full scale and nothing more.** Noise and input impedance are not included.

## Run the tests

```sh
python3 -m unittest examples/phono-analog/test_turntable_chain.py
```

They need no audio device and no network.

## Where next

- [Turntable, tape deck or mixer into CamillaDSP](analog-and-vinyl-setup.md): the setup, step by step
- [Phono cartridge advisor](../phono-cartridge-advisor.md) and [analog input advisor](../analog-input-advisor.md): every formula, field and
  limit
- [Driver excursion, port chuffing and voice-coil heat](driver-excursion-and-port-chuffing-guide.md): what the woofer can take
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): the other end, from the DAC to the amplifier
- [Line cables in a noisy workshop](hardware-wiring-and-safety.md#line-cables-in-a-noisy-workshop): how to route them
- [Sound troubleshooting](sound-troubleshooting.md): start from what you hear
