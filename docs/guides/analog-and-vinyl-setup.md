# Turntable, tape deck or mixer into CamillaDSP

How to connect a turntable, a cassette deck or a workshop mixer to a USB audio interface that feeds CamillaDSP: phono preamp, ground wire,
rumble filter and input level. A small script then checks the chain from the values that you give it.

> **Status:** the numbers on this page are calculated from example values. **No turntable, tape deck, mixer or interface was used to write
> it, and nothing was recorded or played.** A `PASS` says that the stated values fit together, not that your input is free of clipping or hum.

| You want to | Go to |
|---|---|
| Plug something in | [Safety first](#safety-first) |
| Know which box goes where | [The signal chain](#the-signal-chain) |
| Connect the turntable without hum | [Connect the ground and the cables](#1-connect-the-ground-and-the-cables) |
| Set gain and load for your cartridge | [Set the phono preamp](#2-set-the-phono-preamp) |
| Protect a ported subwoofer | [Fit a rumble filter](#3-fit-a-rumble-filter) |
| Avoid clipping | [Set the input level](#4-set-the-input-level) |
| Check the whole chain | [Run the check](#5-run-the-check) |
| Use your own cartridge and cables | [Check your own values](#6-check-your-own-values) |

Files: [`verify_analog_chain.py`](../../examples/analog-input/verify_analog_chain.py), Python 3.13 without other packages, and
[its tests](../../examples/analog-input/test_analog_chain.py). The script only prints text: it records, plays, writes and applies nothing.
Every judgement comes from the [analog input advisor](../analog-input-advisor.md), except for one rule about the
[corner of the rumble filter](#which-corner).

## Safety first

- **Turn the amplifiers off before you plug or unplug a cable or the phono ground wire.** An open phono input can hum or thump at full
  level. Start again at a low volume.
- **Never lift the safety ground of a power cord to cure hum.** No adapter, no cut pin, not even for a test. It protects you from a fault in
  the equipment. See the [safety rules](../power-grounding-advisor.md#safety-rules).
- **Clipping in the ADC cannot be undone later.** A limiter in CamillaDSP protects the speakers, but it does not repair the input.
- **Phantom power (48 V) off** on every input that you use here.

The thin ground wire of a turntable is not the safety ground. You connect the first and never touch the second.

## The signal chain

```text
turntable:  cartridge -> phono preamp (gain + RIAA) -> line input -> USB ADC -> CamillaDSP capture
tape deck:  line output ----------------------------> line input -> USB ADC -> CamillaDSP capture
mixer:      aux send or line output ----------------> line input -> USB ADC -> CamillaDSP capture
```

| Source | Level | Needs a phono preamp |
|---|---|---|
| Turntable, moving magnet (MM) | A few millivolts | Yes, an MM input |
| Turntable, low-output moving coil (MC) | Often below 1 millivolt | Yes, an MC input |
| Turntable with a built-in phono preamp, **switched on** | Line level | No |
| Cassette deck | Line level, nominally -10 dBV (0.3162 Vrms) | No |
| Workshop mixer | Line level, often +4 dBu (1.228 Vrms) | No |

- **Never connect a turntable straight to a line input.** It is far too quiet, and the tone is wrong: a record is cut with little bass and
  much treble, and only the RIAA equalization of a phono preamp reverses that. More gain at the interface is no replacement.
- **Use exactly one phono preamp.** If the turntable has one built in, switch it on (`LINE`) and use a line input. If you use an external
  one, switch the built-in one off (`PHONO`). Two in a row overload and apply RIAA twice.
- **Use the line inputs of the interface**, not a microphone or instrument input. On a combined socket, the manual says which plug or switch
  selects line level.

### The interface

This guide is meant for interfaces such as the Behringer UMC1820, the Focusrite Scarlett 4i4 and the MOTU M4. What this repository knows
about them is about their **outputs**, for the device policy:

| Interface | Built-in profile |
|---|---|
| Behringer UMC1820 | `behringer-umc1820`, **verified**. The only one used on real hardware |
| Focusrite Scarlett 4i4 | None. Confirm everything with `--inspect` |
| MOTU M4 | None. Confirm everything with `--inspect` |

See [DAC and microphone compatibility](dac-and-mic-compatibility.md#compatibility-matrix) and
[hardware compatibility](../hardware-compatibility.md#built-in-profiles). **No profile states the maximum level of an input.** Look it up in
the manual: [step 4](#4-set-the-input-level) needs it.

### CamillaDSP

**The Docker stack of this project has no analog input.** Its CamillaDSP gets the music from the player. For an analog source you run a
CamillaDSP of your own, and nothing in this project enforces a high-pass or a limiter there.

Start from a copy of a [starter profile](starter-dsp-profiles.md#adapt-device-names-on-your-host), and replace the name of the capture device:
`arecord -l` lists them. **Use the same interface for capture and playback** if you can. Two devices have two clocks, and these drift apart.

## 1. Connect the ground and the cables

Amplifiers off. Then:

1. Put the phono preamp **next to the turntable**. Connect the two RCA plugs to its MM or MC input.
2. Connect the **ground wire** of the turntable to the **ground post** of the phono preamp, and tighten it. If your turntable has no such
   wire, follow its manual.
3. Run line level from the preamp to the interface. If one leg has to be long, make it this one.
4. Plug the source, the preamp and the interface into **one outlet strip**, so that all grounds meet at one point (star grounding). Check
   that the strip can carry the load.
5. Keep signal cables away from power cords, dimmers, fluorescent ballasts, motors and compressors. Where a signal cable has to meet a power
   cord, cross it at 90 degrees. Feed the motors from another circuit.

**Keep the phono cable shorter than 1.5 m.** From that length on, the advisor tells you to shorten it. The length also adds capacitance, which
matters for an [MM cartridge](#load).

### How the hum risk is scored

| Factor | Points | When |
|---|---|---|
| `unbalanced` | 2 | The cable is RCA |
| `long_cable` | 1 | More than 3 m and up to 7 m |
| `very_long_cable` | 2 | More than 7 m, in place of the point above |
| `separate_outlets` | 2 | The equipment is on separate outlets |
| `missing_phono_ground` | 2 | A phono run without a ground wire, or if that is not stated |
| `shop_emi` | 2 | Dimmers, fluorescent ballasts, compressors or motors nearby |

0 to 2 points are `low` and pass, 3 to 5 are `moderate` and warn, and 6 or more are `high`. **In the whole check, even a high hum risk only
warns:** hum spoils the sound, but does not damage a speaker. The score is for planning and measures nothing. A phono cable of 1.5 to 3 m
gets the advice above, but no point.

If it hums already, use [Diagnosing hum](../power-grounding-advisor.md#diagnosing-hum).

## 2. Set the phono preamp

You need the data sheets of the cartridge and of the preamp.

### Gain

```text
ideal gain = 20 log10(target in Vrms / (cartridge output in mV / 1000))
```

The cartridge output is the one at 1 kHz and 5 cm/s. The target is -10 dBV, which is 0.3162 Vrms. **Within 6 dB of the ideal gain passes**, and
more than that warns. For a cartridge with 5 mV, the ideal gain is 36.0 dB; for one with 0.4 mV, it is 58.0 dB.

### Load

| Cartridge | Resistive load | Capacitive load |
|---|---|---|
| MM | 47000 ohm (47 kohm) | Tonearm cable **plus** preamp input, within the range of the cartridge maker. Outside of it warns |
| MC, high output | 47000 ohm | Not judged |
| MC, low output | 10 times the coil impedance, rounded up to a multiple of 10 ohm, but at least 100 ohm | Not judged |

- **MM:** too much capacitance moves the treble resonance down and makes the upper treble uneven. Too little can dull the upper midrange. If
  the maker gives a single number, the advisor accepts 25 % above and below it. Often the recommendation is 100 to 300 pF.
- **Low-output MC:** a coil of 10 ohm gives 100 ohm, and one of 42 ohm gives 420 ohm. If you do not know the coil impedance, 100 ohm is only a
  usual starting point, and the advisor warns.

### Overload margin

```text
overload margin = 20 log10(overload limit of the input in mV / cartridge output in mV)
```

| Margin | Result |
|---|---|
| Below 12 dB | **Fails** |
| From 12 to below 18 dB | Warns |
| 18 dB or more | Passes |

Loud records and clicks go far above the nominal output, so this margin matters. Use the limit of the input **and the gain setting** in use:
an MC input overloads much earlier than an MM input. **Turning down the level after the preamp does not help**, because the preamp has clipped
already.

## 3. Fit a rumble filter

A warped record and the bearing of the turntable produce large signals below the music, often below 20 Hz. You hardly hear them, but the
woofer follows them.

**A ported subwoofer is at risk.** Below the tuning of its port, the port no longer controls the cone. Rumble then moves it very far, and a
warped record can drive it past its excursion limit. In a sealed box the air behind the cone limits the movement. A filter is still
recommended there: it saves amplifier power.

**The check fails if a turntable feeds a ported subwoofer and no subsonic filter is stated.** With a sealed subwoofer it passes and
recommends one.

### Which corner

**Use a high-pass at 20 to 30 Hz.** The sources differ a little:

| Who | Corner |
|---|---|
| This guide, and many preamps and DSPs | 20 to 30 Hz |
| The [analog input advisor](../analog-input-advisor.md#phono-stage) | 18 to 20 Hz |
| What the script accepts as a rumble filter (`RUMBLE_HPF_HZ`) | 18 to 30 Hz, both ends included |

At 20 Hz, all three agree. A lower corner leaves too much rumble, and a higher one cuts into the bass. **The script warns about any other
corner and does not count it as a filter**, so with a ported subwoofer it fails.

**The rumble filter does not replace the subsonic high-pass of the subwoofer.** That one depends on the port tuning, which the script does not
know: the [crossover advisor](../crossover-advisor.md#tweeter-protection) uses 0.7 times the tuning, which is 24.5 Hz for a port tuned to 35 Hz.
If this is higher than your rumble corner, the subwoofer needs the higher one. Above 30 Hz, which means a port tuned to
about 43 Hz or higher, the script does not count that filter, although it stops rumble too. State the corner of a separate rumble filter then.

### Where to put it

| Place | Advantage | Note |
|---|---|---|
| **In the phono preamp**, often a switch called "subsonic" or "rumble" | The rumble does not reach the ADC, and all speakers are protected | Look up its corner in the manual |
| **In CamillaDSP, before the subwoofer** | Corner and slope are up to you | The rumble still takes headroom in the ADC. If the main speakers are ported, they need a filter too |

For CamillaDSP, this is the filter of the [bookshelf and sealed sub profile](starter-dsp-profiles.md#21-bookshelf-sealed-sub), 24 dB per octave
at 20 Hz:

```yaml
  sub_subsonic:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 20
      order: 4
```

Defining it is not enough: its name also has to be in the `pipeline` step of the subwoofer output, before the limiter. Then
[lint your copy](../dsp-linter.md#check-a-configuration), for a ported subwoofer with `--ported-sub-channel` and `--port-tuning-hz`.

## 4. Set the input level

### What to aim for

**Aim for a nominal level of about -18 dBFS, with peaks around -6 dBFS or lower.** The peaks are what clips, so if the two conflict, obey the
peaks. The limits of the advisor are wider:

| Level | Warns | Fails |
|---|---|---|
| Peak | Above -3 dBFS | Above -1 dBFS |
| Nominal | Below -30 dBFS: noise gets louder with the music | |

The default target of the advisor is a nominal level of -18 dBFS. It assumes that the peaks are 18 dB above that, which would be 0 dBFS. So
**it stops at -21 dBFS**, where such peaks reach -3 dBFS. For peaks of -6 dBFS with the same music, aim for -24 dBFS.

### Find the maximum input level

`adc_max_input_dbu` is the level of a **sine at 0 dBFS**: the largest one that the input takes before it clips. **Look it up in the manual of your
interface**, for the line input that you use and at the gain that you use. It is often called "maximum input level". This page does not state
it for any model, because this repository has no verified value.

| The manual says | Give the script |
|---|---|
| Volts RMS | `--adc-max-vrms` |
| dBu | `--adc-max-dbu` |
| dBV | `--adc-max-dbu`, after adding 2.22 |

`--adc-max-vrms` is converted with `vrms_to_dbu` of `garage_audio.gain_staging`, the module behind [gain staging](../gain-staging.md):

```sh
python3 -c 'from garage_audio.gain_staging import vrms_to_dbu; print(round(vrms_to_dbu(2), 2))'
```

```text
8.24
```

### Set it at the interface

1. Amplifiers off. Turn the input gain to minimum, and **direct monitoring** off, or you hear the source past CamillaDSP too.
2. Play the **loudest** passage that you have, and watch the input meter.
3. Raise the gain slowly until the peaks are at about -6 dBFS.
4. Too loud at minimum gain? Use the pad of the interface or an analog pad before it. For a mixer, lower the aux send. **A cut in CamillaDSP
   does not help:** the ADC has clipped already.

The meter is right and the calculation is not, if they differ.

## 5. Run the check

Run every command from the root of the checkout. With no options, the script uses `mm-turntable-ported-sub`. Every block below is the complete
output, unless it says that it is shortened.

> **The presets hold example values, not data sheets.** They describe no product. Whatever you do not give as an option stays an example.

| Preset | Chain | Result |
|---|---|---|
| `mm-turntable-ported-sub` | MM cartridge, 5 mV, 40 dB of gain, 20 Hz filter, ported subwoofer | PASS |
| `mc-turntable-sealed-sub` | Low-output MC cartridge, 0.4 mV, 60 dB of gain, sealed subwoofer | PASS |
| `tape-deck-line` | Cassette deck at -10 dBV, simple USB ADC | PASS |
| `mixer-aux-send` | Aux send at +4 dBu, 10 m balanced cable, separate outlets | WARN |

| Exit status | Meaning |
|---|---|
| 0 | Pass or warn. **Read the warnings anyway** |
| 1 | At least one check failed |
| 2 | An option cannot be used. The reason is on standard error |

### MM turntable and a ported subwoofer

```sh
python3 examples/analog-input/verify_analog_chain.py --preset mm-turntable-ported-sub; echo "Exit status: $?"
```

```text
Analog capture chain check. Read-only: nothing is recorded, played or applied. This is no measurement.
Preset: mm-turntable-ported-sub (moving-magnet turntable, MM phono preamp, USB interface, ported subwoofer)
EXAMPLE VALUES, not your equipment, are used for everything that you did not give as an option.

== Phono stage ==
Cartridge         mm, 5 mV at 5 cm/s, ported subwoofer
Preamp            40.0 dB of gain (ideal 36.0 dB), 0.5000 Vrms nominal output
Phono gain        PASS     The nominal output is 3.99 dB above consumer_minus10dbv.
Overload margin   PASS     The phono input overloads 26.02 dB above the nominal output of the cartridge.
Capacitive load   PASS     The load of 200 pF is within the recommended 100 to 300 pF.
Resistive load    PASS     The standard load of 47000 ohm is right.

== Subsonic rumble filter ==
High-pass corner  PASS     The high-pass at 20 Hz counts as a rumble filter.
Rumble filter     PASS     A subsonic filter is in place.

== ADC headroom ==
Source            0.5000 Vrms (-3.80 dBu), 0 dB of gain, 0 dB of pad
ADC maximum       18.00 dBu at 0 dBFS
Nominal level     -21.81 dBFS
Peak level        -3.80 dBFS
Headroom          3.80 dB
Clip risk         PASS     The peaks reach -3.80 dBFS.
Noise distance    PASS     The nominal level is -21.81 dBFS.

== Hum ==
Hum risk          PASS     low, score 2: unbalanced

== Issues ==
None

== Recommendations ==
- Keep signal cables away from power cords, and cross them at 90 degrees where they have to meet.

== Safety ==
Read-only: nothing was changed. This judges stated values and is no measurement. Turn the amplifiers off before you plug or unplug a cable or a phono ground wire, start again at a low volume, and never disconnect the safety ground of a power cord to cure hum.
Verdict: PASS
Exit status: 0
```

The gain is 3.99 dB above the ideal one, which is within 6 dB. The peaks pass at -3.80 dBFS, but they are above the -6 dBFS that this guide
[aims for](#what-to-aim-for): with a preamp that has a lower gain setting, use it.

### The same without a rumble filter

```sh
python3 examples/analog-input/verify_analog_chain.py --no-rumble-hpf; echo "Exit status: $?"
```

```text
Analog capture chain check. Read-only: nothing is recorded, played or applied. This is no measurement.
Preset: mm-turntable-ported-sub (moving-magnet turntable, MM phono preamp, USB interface, ported subwoofer)
EXAMPLE VALUES, not your equipment, are used for everything that you did not give as an option.
Your value: --no-rumble-hpf

== Phono stage ==
Cartridge         mm, 5 mV at 5 cm/s, ported subwoofer
Preamp            40.0 dB of gain (ideal 36.0 dB), 0.5000 Vrms nominal output
Phono gain        PASS     The nominal output is 3.99 dB above consumer_minus10dbv.
Overload margin   PASS     The phono input overloads 26.02 dB above the nominal output of the cartridge.
Capacitive load   PASS     The load of 200 pF is within the recommended 100 to 300 pF.
Resistive load    PASS     The standard load of 47000 ohm is right.

== Subsonic rumble filter ==
High-pass corner  SKIPPED  No high-pass is stated.
Rumble filter     FAIL     A turntable feeds a ported subwoofer without a stated subsonic filter: a warped record can drive the woofer past its excursion limit.

== ADC headroom ==
Source            0.5000 Vrms (-3.80 dBu), 0 dB of gain, 0 dB of pad
ADC maximum       18.00 dBu at 0 dBFS
Nominal level     -21.81 dBFS
Peak level        -3.80 dBFS
Headroom          3.80 dB
Clip risk         PASS     The peaks reach -3.80 dBFS.
Noise distance    PASS     The nominal level is -21.81 dBFS.

== Hum ==
Hum risk          PASS     low, score 2: unbalanced

== Issues ==
FAIL: A turntable feeds a ported subwoofer without a stated subsonic filter: a warped record can drive the woofer past its excursion limit.

== Recommendations ==
- Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
- Keep signal cables away from power cords, and cross them at 90 degrees where they have to meet.

== Safety ==
Read-only: nothing was changed. This judges stated values and is no measurement. Turn the amplifiers off before you plug or unplug a cable or a phono ground wire, start again at a low volume, and never disconnect the safety ground of a power cord to cure hum.
Verdict: FAIL
Exit status: 1
```

**This fails on purpose.** Fit a filter, and state its real corner, for example `--rumble-hpf-hz 25`.

### MC turntable and a sealed subwoofer

```sh
python3 examples/analog-input/verify_analog_chain.py --preset mc-turntable-sealed-sub; echo "Exit status: $?"
```

```text
Analog capture chain check. Read-only: nothing is recorded, played or applied. This is no measurement.
Preset: mc-turntable-sealed-sub (low-output moving-coil turntable, MC phono preamp, USB interface, sealed subwoofer)
EXAMPLE VALUES, not your equipment, are used for everything that you did not give as an option.

== Phono stage ==
Cartridge         mc_low, 0.4 mV at 5 cm/s, sealed subwoofer
Preamp            60.0 dB of gain (ideal 58.0 dB), 0.4000 Vrms nominal output
Phono gain        PASS     The nominal output is 2.05 dB above consumer_minus10dbv.
Overload margin   PASS     The phono input overloads 27.95 dB above the nominal output of the cartridge.
Capacitive load   SKIPPED  The capacitance matters for MM cartridges; it is not judged for MC.
Resistive load    PASS     A load of 100 ohm is at least 10 times the coil impedance of 10 ohm.

== Subsonic rumble filter ==
High-pass corner  SKIPPED  No high-pass is stated.
Rumble filter     PASS     No subsonic filter is stated and the subwoofer is not ported; a filter is still recommended.

== ADC headroom ==
Source            0.4000 Vrms (-5.74 dBu), 0 dB of gain, 0 dB of pad
ADC maximum       18.00 dBu at 0 dBFS
Nominal level     -23.75 dBFS
Peak level        -5.74 dBFS
Headroom          5.74 dB
Clip risk         PASS     The peaks reach -5.74 dBFS.
Noise distance    PASS     The nominal level is -23.75 dBFS.

== Hum ==
Hum risk          PASS     low, score 2: unbalanced

== Issues ==
None

== Recommendations ==
- Set the load of the MC input to about 100 ohm.
- Use a subsonic (rumble) high-pass at 18 to 20 Hz, in the phono preamp or in the DSP before the subwoofer, so that warped records and rumble do not move the woofer cones.
- Raise the preamp gain by 2.7 dB, to 2.7 dB of gain and 0.0 dB of pad. That gives a nominal level of about -21.0 dBFS and peaks of about -3.0 dBFS.
- Keep signal cables away from power cords, and cross them at 90 degrees where they have to meet.

== Safety ==
Read-only: nothing was changed. This judges stated values and is no measurement. Turn the amplifiers off before you plug or unplug a cable or a phono ground wire, start again at a low volume, and never disconnect the safety ground of a power cord to cure hum.
Verdict: PASS
Exit status: 0
```

It passes without a filter, because the subwoofer is sealed, and still recommends one. In the part about the ADC, "preamp gain" is the
gain of the **interface**, not of the phono preamp. This advice goes up to peaks of -3 dBFS; you may leave the level as it is.

### Tape deck

```sh
python3 examples/analog-input/verify_analog_chain.py --preset tape-deck-line; echo "Exit status: $?"
```

```text
Analog capture chain check. Read-only: nothing is recorded, played or applied. This is no measurement.
Preset: tape-deck-line (cassette deck, consumer line output at -10 dBV, simple USB ADC)
EXAMPLE VALUES, not your equipment, are used for everything that you did not give as an option.

== Phono stage ==
None: this is a line-level source.

== Subsonic rumble filter ==
High-pass corner  SKIPPED  The source is not a turntable, so no rumble filter is needed.
Rumble filter     SKIPPED  The source is not a turntable.

== ADC headroom ==
Source            0.3162 Vrms (-7.78 dBu), 0 dB of gain, 0 dB of pad
ADC maximum       8.20 dBu at 0 dBFS
Nominal level     -15.99 dBFS
Peak level        -3.98 dBFS
Headroom          3.98 dB
Clip risk         PASS     The peaks reach -3.98 dBFS.
Noise distance    PASS     The nominal level is -15.99 dBFS.

== Hum ==
Hum risk          PASS     low, score 2: unbalanced

== Issues ==
None

== Recommendations ==
- Raise the pad by 2.1 dB, to 0.0 dB of gain and 2.1 dB of pad. That gives a nominal level of about -18.1 dBFS and peaks of about -6.1 dBFS.
- Keep signal cables away from power cords, and cross them at 90 degrees where they have to meet.

== Safety ==
Read-only: nothing was changed. This judges stated values and is no measurement. Turn the amplifiers off before you plug or unplug a cable or a phono ground wire, start again at a low volume, and never disconnect the safety ground of a power cord to cure hum.
Verdict: PASS
Exit status: 0
```

This example assumes an ADC that clips at 8.2 dBu, about 2 Vrms, and peaks of only 12 dB, since tape saturates early. The pad is a refinement,
not a repair: without one, the chain still passes.

### Mixer

```sh
python3 examples/analog-input/verify_analog_chain.py --preset mixer-aux-send; echo "Exit status: $?"
```

```text
Analog capture chain check. Read-only: nothing is recorded, played or applied. This is no measurement.
Preset: mixer-aux-send (workshop mixer, balanced aux send at +4 dBu, long cable from another outlet)
EXAMPLE VALUES, not your equipment, are used for everything that you did not give as an option.

== Phono stage ==
None: this is a line-level source.

== Subsonic rumble filter ==
High-pass corner  SKIPPED  The source is not a turntable, so no rumble filter is needed.
Rumble filter     SKIPPED  The source is not a turntable.

== ADC headroom ==
Source            1.2280 Vrms (4.00 dBu), 0 dB of gain, 6 dB of pad
ADC maximum       20.00 dBu at 0 dBFS
Nominal level     -22.00 dBFS
Peak level        -3.99 dBFS
Headroom          3.99 dB
Clip risk         PASS     The peaks reach -3.99 dBFS.
Noise distance    PASS     The nominal level is -22.00 dBFS.

== Hum ==
Hum risk          WARN     moderate, score 4: very_long_cable, separate_outlets

== Issues ==
WARN: hum.hum_risk: The hum risk is moderate, with a score of 4 from very_long_cable, separate_outlets.

== Recommendations ==
- Feed the source, the preamp and the audio interface from one circuit and one outlet strip, so that all grounds meet at one point (star grounding). Check that the strip can carry the load.
- Keep signal cables away from power cords, and cross them at 90 degrees where they have to meet.

== Safety ==
Read-only: nothing was changed. This judges stated values and is no measurement. Turn the amplifiers off before you plug or unplug a cable or a phono ground wire, start again at a low volume, and never disconnect the safety ground of a power cord to cure hum.
Verdict: WARN
Exit status: 0
```

The balanced cable gets no points, but its length and the separate outlets do. One outlet strip takes away 2 points, and then it passes. Without
the 6 dB of pad, the peaks would be above 0 dBFS.

### With the maximum level of your interface

The number 2 is an example. Use the one from the manual:

```sh
python3 examples/analog-input/verify_analog_chain.py --adc-max-vrms 2; echo "Exit status: $?"
```

```text
Analog capture chain check. Read-only: nothing is recorded, played or applied. This is no measurement.
Preset: mm-turntable-ported-sub (moving-magnet turntable, MM phono preamp, USB interface, ported subwoofer)
EXAMPLE VALUES, not your equipment, are used for everything that you did not give as an option.
Your value: --adc-max-vrms 2

== Phono stage ==
Cartridge         mm, 5 mV at 5 cm/s, ported subwoofer
Preamp            40.0 dB of gain (ideal 36.0 dB), 0.5000 Vrms nominal output
Phono gain        PASS     The nominal output is 3.99 dB above consumer_minus10dbv.
Overload margin   PASS     The phono input overloads 26.02 dB above the nominal output of the cartridge.
Capacitive load   PASS     The load of 200 pF is within the recommended 100 to 300 pF.
Resistive load    PASS     The standard load of 47000 ohm is right.

== Subsonic rumble filter ==
High-pass corner  PASS     The high-pass at 20 Hz counts as a rumble filter.
Rumble filter     PASS     A subsonic filter is in place.

== ADC headroom ==
Source            0.5000 Vrms (-3.80 dBu), 0 dB of gain, 0 dB of pad
ADC maximum       8.24 dBu at 0 dBFS
Nominal level     -12.05 dBFS
Peak level        5.96 dBFS
Headroom          -5.96 dB
Clip risk         FAIL     The peaks reach 5.96 dBFS, above the maximum of -1 dBFS: the ADC can clip.
Noise distance    PASS     The nominal level is -12.05 dBFS.

== Hum ==
Hum risk          PASS     low, score 2: unbalanced

== Issues ==
FAIL: adc.clip_risk: The peaks reach 5.96 dBFS, above the maximum of -1 dBFS: the ADC can clip.

== Recommendations ==
- Raise the pad by 9.0 dB, to 0.0 dB of gain and 9.0 dB of pad. That gives a nominal level of about -21.0 dBFS and peaks of about -3.0 dBFS.
- Keep signal cables away from power cords, and cross them at 90 degrees where they have to meet.

== Safety ==
Read-only: nothing was changed. This judges stated values and is no measurement. Turn the amplifiers off before you plug or unplug a cable or a phono ground wire, start again at a low volume, and never disconnect the safety ground of a power cord to cure hum.
Verdict: FAIL
Exit status: 1
```

A more sensitive input clips with the same preamp. The report asks for 9 dB of pad. If the interface has only a fixed pad, take the next
larger one: with `--adc-input-pad-db 10` added, this ends with `Verdict: PASS` and exit status 0.

### As JSON

```sh
python3 examples/analog-input/verify_analog_chain.py --preset tape-deck-line --format json; echo "Exit status: $?"
```

```text
{
  "preset": "tape-deck-line",
  "description": "cassette deck, consumer line output at -10 dBV, simple USB ADC",
  "status": "pass",
  "ok": true,
  "applied": false,
  "measured": false,
  "note": "Read-only and no measurement. The preset holds example values, not your equipment.",
  "overrides": {},
  "inputs": {
    "source_is_vinyl": false,
    "adc": {
      "source_standard": "consumer_minus10dbv",
      "source_peak_crest_db": 12.0,
      "adc_max_input_dbu": 8.2,
      "adc_dynamic_range_db": 100.0,
      "input_pad_db": 0.0,
      "preamp_gain_db": 0.0
    },
    "hum": {
      "connection_type": "unbalanced_rca",
      "cable_length_m": 2.0,
      "separate_ac_outlets": false
    }
  },
  "rumble_hpf": {
    "corner_hz": null,
    "counts_as_filter": false,
    "accepted_hz": [
      18.0,
      30.0
    ],
    "status": "skipped",
    "message": "The source is not a turntable, so no rumble filter is needed."
  },
  "issues": [],
  "recommendations": [
    "Raise the pad by 2.1 dB, to 0.0 dB of gain and 2.1 dB of pad. That gives a nominal level of about -18.1 dBFS and peaks of about -6.1 dBFS.",
    "Keep signal cables away from power cords, and cross them at 90 degrees where they have to meet."
  ],
  "audit": {
... (shortened)
}
Exit status: 0
```

`audit` holds the complete report of the advisor, with every number in `sections`. `status` is `pass`, `warn` or `fail`, and `ok` is `false` only
for `fail`. With exit status 2, no JSON is printed.

### An option that cannot be used

```sh
python3 examples/analog-input/verify_analog_chain.py --adc-max-vrms 0; echo "Exit status: $?"
```

```text
usage: verify_analog_chain.py [-h]
                              [--preset {mm-turntable-ported-sub,mc-turntable-sealed-sub,tape-deck-line,mixer-aux-send}]
                              [--format {table,json}] [--rumble-hpf-hz HZ |
                              --no-rumble-hpf] [--adc-max-vrms VRMS |
                              --adc-max-dbu DBU] [--preamp-gain-db DB]
                              [--adc-input-pad-db DB]
                              [--interface-preamp-gain-db DB]
                              [--no-ground-wire]
verify_analog_chain.py: error: argument --adc-max-vrms: must be from 0.0774597 to 77.4597 Vrms
Exit status: 2
```

The usage lines wrap to the width of your terminal. The last line is the reason. Options for the phono stage are refused as well if the
preset has none, such as `--no-ground-wire` with `tape-deck-line`.

### All options

| Option | Default | What to enter |
|---|---|---|
| `--preset` | `mm-turntable-ported-sub` | The example chain to start from: one of the four above |
| `--format` | `table` | `table` for plain text, or `json` for one JSON object |
| `--rumble-hpf-hz HZ` | From the preset | Corner of the subsonic high-pass that is **really** in place, above 0 and at most 20000. Only 18 to 30 Hz counts |
| `--no-rumble-hpf` | | There is no subsonic high-pass. Not together with `--rumble-hpf-hz` |
| `--adc-max-vrms VRMS` | From the preset | Sine level at 0 dBFS in volts RMS, about 0.0775 to 77.46 |
| `--adc-max-dbu DBU` | From the preset | The same in dBu, -20 to 40. Not together with `--adc-max-vrms` |
| `--preamp-gain-db DB` | From the preset | Gain of the **phono** preamp at 1 kHz, 0 to 100. Only for a turntable. It also changes the level at the ADC |
| `--adc-input-pad-db DB` | From the preset | Attenuation before the ADC, as a positive number, 0 to 120 |
| `--interface-preamp-gain-db DB` | From the preset | Gain of the **interface** before the ADC, -60 to 120 |
| `--no-ground-wire` | | The ground wire of the turntable is not connected. Only for a turntable |
| `-h`, `--help` | | Shows the help |

## 6. Check your own values

**The script has no options for the cartridge, the overload limit, the load, the type of subwoofer or the cable.** For these, call the advisor
from Python. Replace every number with yours:

```sh
python3 - <<'PY'
from garage_audio.analog_input_advisor import audit_analog_input_plan, plan_phono_stage

phono = {'cartridge_type': 'mm', 'output_mv_at_5cms': 4, 'recommended_load_pf': [100, 200], 'tonearm_cable_pf': 150,
         'preamp_input_pf': 100, 'preamp_gain_db': 38, 'preamp_overload_mv_1khz': 50, 'has_ported_sub': True,
         'has_subsonic_filter': True}
audit = audit_analog_input_plan({
    'phono': phono,
    'adc': {'source_nominal_vrms': plan_phono_stage(phono)['nominal_output_vrms'], 'adc_max_input_dbu': 18},
    'hum': {'connection_type': 'unbalanced_rca', 'cable_length_m': 1.2, 'separate_ac_outlets': False,
            'is_phono_run': True, 'has_phono_ground_wire': True, 'near_shop_emi': True}})
print(audit['status'].upper())
for issue in audit['issues']:
    print(f"{issue['severity'].upper()}: {issue['message']}")
PY
```

```text
WARN
WARN: phono.capacitive_load: The load of 250 pF is above the recommended 100 to 200 pF, which moves the treble resonance down and makes the upper treble uneven.
WARN: hum.hum_risk: The hum risk is moderate, with a score of 4 from unbalanced, shop_emi.
```

This plan warns: 250 pF is more than this cartridge wants, and compressors are nearby. If you have a filter, state it with
`has_subsonic_filter`; if not, enter `False`. **The advisor does not ask for its corner**, so compare that with the [table](#which-corner)
yourself. All fields are in the [reference](../analog-input-advisor.md#phono-input).

## Run the tests

```sh
python3 -m unittest examples/analog-input/test_analog_chain.py -v
```

There are 40 tests. They need no audio device and no network.

## What this does not cover

- **Nothing is measured.** The script believes what you enter. The input meter and your ears decide.
- **How hot your records are cut.** Peaks and clicks can go above the assumed 18 dB.
- **The mechanical side:** alignment, tracking force and the wear of the stylus.
- **The slope of the rumble filter and the tuning of your port.** The script looks at the corner only.
- **Both cables of a turntable at once.** The hum check scores one cable; for the turntable presets it is the one to the phono preamp. Check the
  cable from the preamp to the interface separately, as in [step 6](#6-check-your-own-values), without the phono fields.
- **The delay** of the interface and of CamillaDSP. It matters if you monitor a microphone or an instrument live.
- **Recording and copyright**, noise reduction of tapes, and the restoration of old recordings.

## Where next

- [Analog input advisor](../analog-input-advisor.md): every formula, field and limit
- [Gain staging](../gain-staging.md): the other end, from the DAC to the amplifier
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md#line-cables-in-a-noisy-workshop): line cables in a workshop
- [Cabling advisor](../cabling-advisor.md): long runs
- [Sound troubleshooting](sound-troubleshooting.md#hum): start from what you hear
