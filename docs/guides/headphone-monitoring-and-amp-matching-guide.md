# Headphone monitoring and amplifier matching

It is eleven at night, the garage speakers have to be quiet, and you still want to hear if the build on the bench sounds right. So you plug
headphones into whatever has a socket. This guide shows how to tell beforehand if that socket suits those headphones: whether it changes
their sound, whether it is loud enough, and whether it hisses. A small script does the sums.

> **The one rule: turn the volume all the way down before you plug headphones in.** Put them on, then raise it slowly. A setting that was
> right for speakers, or for other headphones, can be painfully loud in the first second.

> **Status:** the presets of the script are **illustrative values**, neither measurements nor data sheet values of a product. All results are
> **calculated** from them. Nothing on this page was measured, and none of it is medical advice.

| You want to | Go to |
|---|---|
| Move from the speakers to headphones at night | [Three evenings in the garage](#three-evenings-in-the-garage) |
| Get a first answer | [Quick start](#quick-start) |
| Know why the bass is fat on the AV receiver | [Output impedance and the 1/8 rule](#output-impedance-and-the-18-rule) |
| Read the sensitivity on a data sheet | [Sensitivity: dB/mW and dB/V](#sensitivity-dbmw-and-dbv) |
| Choose between a USB interface and a headphone amplifier | [Voltage, current and power](#voltage-current-and-power) |
| Know what the target peak means | [Target peak and listening level](#target-peak-and-listening-level) |
| Use headphones on the Garage Audio DAC | [Headphones and the Garage Audio DSP](#headphones-and-the-garage-audio-dsp) |
| See all presets and enter your own values | [The ten presets](#the-ten-presets), [Your own headphones](#your-own-headphones) |
| Know what a `PASS` does not tell you | [What this does not check](#what-this-does-not-check) |

| File | What it is |
|---|---|
| [`verify_headphone_amp.py`](../../examples/headphone-monitoring/verify_headphone_amp.py) | The script. Standard library only, uses no network, plays nothing, writes no file |
| [`test_headphone_amp.py`](../../examples/headphone-monitoring/test_headphone_amp.py) | Its tests |
| [Headphone and monitor advisor](../headphone-monitor-advisor.md) | `garage_audio.headphone_monitor_advisor`: every formula, threshold and limitation |

This page is the companion of [Headphone monitoring, hearing dose and nearfield workbench](headphone-and-workbench-monitoring.md). That one
covers how long you may listen, shop noise, and small monitors on a desk. This one covers the match of headphones and amplifier.

## The short version

1. **Output impedance: at most one eighth of the headphone impedance.** Above that, the sound of dynamic headphones and balanced-armature
   in-ear monitors (IEMs) can change.
2. **Look at the unit of the sensitivity.** dB/mW and dB/V are about 15 dB apart at 32 ohm.
3. **300 ohm headphones want volts. Insensitive planar headphones want power.** "High power" on the box does not say which of the two you get.
4. **Very sensitive IEMs want a quiet amplifier**, not a strong one.
5. **The target peak is what the amplifier must be able to do.** It is not a level to listen at.
6. **A speaker limiter does not protect ears.** Your hand on the volume does.

## Three evenings in the garage

### Quiet hours: from the speakers to headphones

The neighbours sleep, and bass is [what gets through the walls first](neighbor-noise-and-open-door.md#why-bass-gets-out). Headphones solve that,
if you change over in the right order:

1. Pause the music and turn the volume all the way down.
2. **Turn the speaker amplifiers down and switch them off.** On many USB interfaces, plugging in headphones does not mute the line outputs.
   Otherwise you turn up the headphones and wake the street.
3. Plug in, put the headphones on, start the music, and raise the volume slowly.
4. On the way back: volume down **first**, then headphones off, and the amplifiers on last, at minimum. A digital volume that was raised for
   insensitive headphones is a nasty surprise on the speakers.

Open-back headphones leak. That does not bother a neighbour, but it can bother somebody asleep in the next room.

A [quiet-hours rule](../playback-schedules.md) of Garage Audio does not know that you wear headphones. Its volume ceiling applies to the player,
and a rule with `stop_playback` stops the music for headphones too. Such a rule only acts when something calls `schedule_evaluate` with
`apply: true`.

### Checking a build at the workbench

You have a DAC, a new cable run, a DSP setting or a mix on the bench and want a reference that does not change with the room. Headphones are good at that:
no desk reflection, no garage door, the same sound every evening. They are good for noise, hum, clicks, a swapped or missing channel, and edits in a
mix.

They are a poor judge of bass level, stereo width and anything the room does. For those, use speakers in the
[near field](headphone-and-workbench-monitoring.md#nearfield-workbench), or wait until the big ones may play again.

Two habits for the bench:

- **Use the same amplifier for every comparison.** With a high output impedance, the socket is part of the sound. Move the same IEMs from
  the laptop to the receiver and you compare sockets, not builds.
- **Never connect headphones to the speaker terminals of an amplifier**, or to a circuit that you have not measured. A few milliwatts are
  loud, and a fault puts DC on the drivers next to your ears.

### Late mixing, with one more hour, and another

The amplifier fits, the level is moderate, and suddenly it is three o'clock. The preset
[`all-night-mixing-session`](#the-ten-presets) is this evening: the amplifier match passes, and the session still warns, because four and a half
hours at 85 dBA use more than half of the daily dose.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. `[...]` marks lines left out; all other lines are as printed.

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py; echo "exit status: $?"
```

```text
Headphone and amplifier match

Preset: studio-80-ohm-dedicated-amp
  Closed-back 80 ohm studio headphones on a dedicated amplifier with a low output impedance, for a
  quiet evening at the workbench.
  The preset values are ILLUSTRATIVE: neither measurements nor data sheet values of a product.
  Replace them with your own.

OVERALL STATUS: PASS

Amplifier match: PASS
  Headphones           80 ohm, dynamic
  Stated sensitivity   96 db_per_mw
  Sensitivity          96.00 dB/mW = 106.97 dB/Vrms
  Amplifier            4 Vrms without a load, 0.5 ohm output impedance, 200 mW
  Damping factor       160.00 (1/8 rule: at least 8)
  Voltage at the load  3.975 Vrms, 0.05 dB lost in the output impedance
  Limit by voltage     118.96 dB SPL
  Limit by power       119.01 dB SPL
  Maximum SPL          118.96 dB SPL, limited by voltage
  Target peak          110 dB SPL; needs 1.43 Vrms from the amplifier and 25.12 mW
  Headroom             8.95 dB (fails below 0, warns below 3)
  Checks:
  - PASS  damping_factor: The damping factor is 160.00.
  - PASS  headroom: The voltage limit of the amplifier leaves 8.95 dB of headroom above the target
    peak.
  - PASS  noise_floor: The sensitivity is 96.00 dB/mW.

Hearing dose: PASS
  Session              120 min at 78 dBA
  NIOSH dose           4.97 % (fails above 100, warns above 50)
  Time at this level   1209.52 min to half the dose, more than a day to the full dose
  OSHA dose            4.74 % (only reported)
  Shop noise           50 dBA, less 14 dB of isolation (closed_back): 36.00 dBA at the ear
  Music above noise    42.00 dB (warns below 10)
  Checks:
  - PASS  niosh_dose: The session takes 4.97 % of the daily NIOSH dose.
  - PASS  listening_level: The listening level is 78 dBA.
  - PASS  session_length: The session lasts 120 min.
  - PASS  shop_noise: The music is 42.00 dB above the shop noise that reaches the ear.

Issues:
  - none

Recommendations:
  - none

NOT CHECKED by the advisor (only stated by the preset, no effect on the status):
  - Impedance peak at the bass resonance: not known, and harmless with this output impedance

Limits of the advisor:
  - The advisor takes one impedance for the headphones. It does not know the impedance curve, so it
    can warn of a changed frequency response but not say by how many dB or at which frequency.
  - It has no current limit. A limited current counts only through the power into this load that you
    state; without that power, only the voltage is judged.
  - It does not know the noise floor of the amplifier. Hiss is judged by the sensitivity of the
    headphones alone.
  - It does not judge distortion, balanced outputs, gain settings, or the seal of pads and tips.
  - It does not compare the target peak with the listening level. The target peak is what the
    amplifier has to reach for short peaks and not a level to listen at.
  - The dose is that of the music alone. Shop noise and the rest of the day come on top.

Safety:
  - Read-only: nothing was changed. This judges stated values, is no measurement and is no medical
    advice. Turn the volume all the way down before you put headphones on or plug them in, and raise
    it slowly. If your ears ring or sound feels dull, stop and rest them.
exit status: 0
```

Without options you get `studio-80-ohm-dedicated-amp`: 80 ohm studio headphones on a good headphone amplifier. The lines that matter:

- **`Damping factor`** says whether the output impedance is low enough: 160 where 8 would do.
- **`Limit by voltage`** and **`Limit by power`** are the levels at which the amplifier runs out of each. The lower one is the
  **`Maximum SPL`**.
- **`Target peak`** names the volts and milliwatts that these headphones need for the target.
- **`Headroom`** is maximum minus target.
- **`Hearing dose`** is a separate question, about your ears and not about the amplifier.
- **`NOT CHECKED`** lists what the preset states but the advisor cannot judge.

### Status and exit status

The overall status is the worst one of the two sections:

| Check | `WARN` | `FAIL` |
|---|---|---|
| Damping factor | Below 8, but not for `planar` | Never |
| Headroom above the target peak | From 0 to below 3 dB | Below 0 dB |
| Sensitivity, as a hint of hiss | 110 dB/mW or more | Never |
| NIOSH dose of the session | Above 50 % | Above 100 % |
| Listening level | | 100 dBA or more |
| Session | More than 240 min | |
| Music above the shop noise at the ear | Less than 10 dB | |

| Exit status | Meaning |
|---|---|
| 0 | `PASS` **or `WARN`**. Read every warning |
| 1 | `FAIL`. This is a result, not a crash |
| 2 | Invalid input, with one line `error: ...` on standard error. Nothing was judged |

A script that has to stop on warnings must read `status` from the [JSON output](#json-for-scripts).

## Output impedance and the 1/8 rule

Every headphone output has some resistance of its own, the **output impedance**. It is in series with the headphones, so the two share the voltage:

```text
                 output impedance
 amplifier o----------[====]----------+
                                      |
                                 headphones, Z
                                      |
           o--------------------------+

voltage at the headphones = amplifier voltage * Z / (Z + output impedance)
damping factor            = Z / output impedance          at least 8
```

If Z were the same at every frequency, this would only make the music a bit quieter. **It is not the same.** The "32 ohm" on the box is a
nominal value:

- **Dynamic headphones** often have an impedance peak in the bass, where the diaphragm resonates. At that peak the headphones get a larger
  share of the voltage. The bass there gets louder, and the resonance is braked less. You hear it as bloated, slow bass.
- **IEMs with several balanced armatures** have a crossover inside, and their impedance goes up and down with the frequency, often strongly.
  Every dip gets quieter and every peak louder. Depending on the model the treble gets dull or sharp, or the voices step back.
- **Planar magnetic headphones** have a nearly flat impedance. They get quieter and keep their sound.

### How much can it be?

It depends on the impedance curve, which **the script does not know**. So here is a calculation by hand, with two assumed curves. It is no output of the
verifier and no measurement:

```sh
python3 - <<'PY'
from math import log10

def change(nominal, elsewhere, source):
    """Level where the impedance is `elsewhere`, compared with where it is `nominal`, in dB."""
    return 20 * log10((elsewhere / (elsewhere + source)) / (nominal / (nominal + source)))

for name, nominal, elsewhere, sources in (
        ('Dynamic, 32 ohm, with a bass peak of 60 ohm', 32, 60, (1, 4, 10, 120)),
        ('Balanced armatures, 22 ohm, with a dip to 8 ohm', 22, 8, (1, 2.75, 4.7, 120))):
    print(name)
    for source in sources:
        print(f'  output impedance {source:6g} ohm: {change(nominal, elsewhere, source):+.2f} dB')
PY
```

```text
Dynamic, 32 ohm, with a bass peak of 60 ohm
  output impedance      1 ohm: +0.12 dB
  output impedance      4 ohm: +0.46 dB
  output impedance     10 ohm: +1.02 dB
  output impedance    120 ohm: +3.99 dB
Balanced armatures, 22 ohm, with a dip to 8 ohm
  output impedance      1 ohm: -0.64 dB
  output impedance   2.75 ohm: -1.54 dB
  output impedance    4.7 ohm: -2.33 dB
  output impedance    120 ohm: -7.89 dB
```

4 ohm and 2.75 ohm are exactly one eighth of the two nominal values. This shows what the rule can do and what it cannot:

- **For a peak it is a good limit.** At a damping factor of 8, no peak, however high, can stand out by more than
  `20 * log10(9 / 8)` = 1.02 dB.
- **For a dip it is only a rule of thumb.** Where the armatures dip to 8 ohm, the 2.75 ohm source still costs 1.54 dB. For multi-driver
  IEMs, lower is better: 1 ohm or less.

### Where high output impedances hide

| Output | What to expect |
|---|---|
| Headphone jack of an AV receiver or older stereo amplifier | Often fed from the speaker amplifier through large series resistors, from tens to hundreds of ohms. Cheap and sturdy, and fine for 300 ohm headphones |
| USB interface or mixer | Anything from about 1 ohm to several tens of ohms. Look for "headphone output impedance", not for the line outputs |
| USB dongle, laptop, phone | Often low, but not always. The data sheet rarely says it |
| Dedicated headphone amplifier | Usually around 1 ohm or below, and it is stated |

**A "recommended headphone impedance" of 16 to 600 ohm is not the output impedance.** It says what you may connect. If the output impedance is
not stated, ask the maker or look for a measurement.

### The AV receiver: WARN

16 ohm IEMs on a receiver with 120 ohm in series:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --preset iem-16-ohm-av-receiver; echo "exit status: $?"
```

```text
Headphone and amplifier match

Preset: iem-16-ohm-av-receiver
  Dynamic 16 ohm in-ear monitors on the headphone jack of an AV receiver, which feeds it from the
  speaker amplifier through large resistors.
  The preset values are ILLUSTRATIVE: neither measurements nor data sheet values of a product.
  Replace them with your own.

OVERALL STATUS: WARN

Amplifier match: WARN
  Headphones           16 ohm, dynamic
  Stated sensitivity   105 db_per_mw
  Sensitivity          105.00 dB/mW = 122.96 dB/Vrms
  Amplifier            5 Vrms without a load, 120 ohm output impedance, no stated power limit
  Damping factor       0.13 (1/8 rule: at least 8)
  Voltage at the load  0.588 Vrms, 18.59 dB lost in the output impedance
  Limit by voltage     118.35 dB SPL
  Limit by power       not stated
  Maximum SPL          118.35 dB SPL, limited by voltage
  Target peak          105 dB SPL; needs 1.08 Vrms from the amplifier and 1.00 mW
  Headroom             13.34 dB (fails below 0, warns below 3)
  Checks:
  - WARN  damping_factor: The damping factor is 0.13; at least 8 is recommended. The frequency
    response can tilt where the impedance of the driver has peaks or dips.
  - PASS  headroom: The voltage limit of the amplifier leaves 13.34 dB of headroom above the target
    peak.
  - PASS  noise_floor: The sensitivity is 105.00 dB/mW.

Hearing dose: not evaluated, because no session is stated. The status says nothing about the ears.

Issues:
  - WARN  headphone_drive.damping_factor

Recommendations:
  - Use an amplifier with an output impedance of at most 2.00 ohm.

[...]
exit status: 0
```

The damping factor is 0.13. Most of the voltage, 18.59 dB, is lost in the resistors, and **there is still plenty of level**. That is the trap: it
plays loudly, so nothing seems to be wrong, but the tonal balance is no longer that of the IEMs. It is only a `WARN`, because it changes the sound
and harms nothing.

### The same IEMs on 1 ohm: PASS

An option replaces one value of the preset. Here is the same case with an output impedance of 1 ohm:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --preset iem-16-ohm-av-receiver --amp-output-impedance-ohm 1; echo "exit status: $?"
```

```text
Headphone and amplifier match

Preset: iem-16-ohm-av-receiver
  Dynamic 16 ohm in-ear monitors on the headphone jack of an AV receiver, which feeds it from the
  speaker amplifier through large resistors.
  The preset values are ILLUSTRATIVE: neither measurements nor data sheet values of a product.
  Replace them with your own.
Overrides:
  --amp-output-impedance-ohm = 1

OVERALL STATUS: PASS

Amplifier match: PASS
  Headphones           16 ohm, dynamic
  Stated sensitivity   105 db_per_mw
  Sensitivity          105.00 dB/mW = 122.96 dB/Vrms
  Amplifier            5 Vrms without a load, 1 ohm output impedance, no stated power limit
  Damping factor       16.00 (1/8 rule: at least 8)
  Voltage at the load  4.706 Vrms, 0.53 dB lost in the output impedance
  Limit by voltage     136.41 dB SPL
  Limit by power       not stated
  Maximum SPL          136.41 dB SPL, limited by voltage
  Target peak          105 dB SPL; needs 0.14 Vrms from the amplifier and 1.00 mW
  Headroom             31.41 dB (fails below 0, warns below 3)
  Checks:
  - PASS  damping_factor: The damping factor is 16.00.
  - PASS  headroom: The voltage limit of the amplifier leaves 31.41 dB of headroom above the target
    peak.
  - PASS  noise_floor: The sensitivity is 105.00 dB/mW.

Hearing dose: not evaluated, because no session is stated. The status says nothing about the ears.

Issues:
  - none

Recommendations:
  - none

[...]
exit status: 0
```

The damping factor is now 16, and the warning is gone. **But look at the maximum: 136.41 dB SPL.** The resistors no longer hold anything
back, and the volume knob now reaches a level that harms ears almost at once. The advisor passes this, because it only asks if the amplifier is strong
**enough**. An amplifier that is far too strong for IEMs gets no warning.

### What helps

1. **Another output**, best a headphone amplifier with 1 ohm or less.
2. **An attenuator made for IEMs.** Its divider puts a low resistance next to the IEMs, and it lowers hiss as well.
3. **Headphones with a higher impedance.** On 120 ohm, that would be 960 ohm for the 1/8 rule, so do not expect this to pass. With 300 ohm
   headphones the effect is usually much smaller.
4. **Not a plain series resistor.** It adds to the output impedance and makes things worse.
5. **Not an EQ by guesswork.** Without the impedance curve you do not know what to correct.

## Sensitivity: dB/mW and dB/V

The sensitivity says how loud the headphones get, and there are two ways to state it:

| On the data sheet | Meaning | `--sensitivity-unit` |
|---|---|---|
| dB/mW, dB SPL at 1 mW | The level at a **power** of 1 mW | `db_per_mw` |
| dB/V, dB/Vrms, dB SPL at 1 V | The level at a **voltage** of 1 Vrms | `db_per_vrms` |

1 Vrms gives `1000 / Z` milliwatts, so the impedance is all you need to convert:

```text
dB/Vrms = dB/mW   + 10 * log10(1000 / Z)
dB/mW   = dB/Vrms - 10 * log10(1000 / Z)
```

| Z | 16 ohm | 32 ohm | 37 ohm | 80 ohm | 250 ohm | 300 ohm |
|---|---|---|---|---|---|---|
| Offset | 17.96 dB | 14.95 dB | 14.32 dB | 10.97 dB | 6.02 dB | 5.23 dB |

### A worked example

The preset `sensitive-iem-hiss` states 128 dB/Vrms at 32 ohm:

```text
10 * log10(1000 / 32) = 14.95 dB
128 dB/Vrms - 14.95 dB = 113.05 dB/mW
```

The report has the same numbers:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --preset sensitive-iem-hiss; echo "exit status: $?"
```

```text
Headphone and amplifier match

Preset: sensitive-iem-hiss
  Very sensitive in-ear monitors, with the sensitivity stated per volt, on a desktop amplifier. The
  match is good, but the noise floor can be heard as hiss.
  The preset values are ILLUSTRATIVE: neither measurements nor data sheet values of a product.
  Replace them with your own.

OVERALL STATUS: WARN

Amplifier match: WARN
  Headphones           32 ohm, dynamic
  Stated sensitivity   128 db_per_vrms
  Sensitivity          113.05 dB/mW = 128.00 dB/Vrms
  Amplifier            2 Vrms without a load, 1 ohm output impedance, no stated power limit
  Damping factor       32.00 (1/8 rule: at least 8)
  Voltage at the load  1.939 Vrms, 0.27 dB lost in the output impedance
  Limit by voltage     133.75 dB SPL
  Limit by power       not stated
  Maximum SPL          133.75 dB SPL, limited by voltage
  Target peak          105 dB SPL; needs 0.08 Vrms from the amplifier and 0.16 mW
  Headroom             28.75 dB (fails below 0, warns below 3)
  Checks:
  - PASS  damping_factor: The damping factor is 32.00.
  - PASS  headroom: The voltage limit of the amplifier leaves 28.75 dB of headroom above the target
    peak.
  - WARN  noise_floor: The sensitivity is 113.05 dB/mW. From 110 dB/mW the noise floor of an
    amplifier can be heard as hiss, and a small turn of the volume is a large step.

Hearing dose: PASS
  Session              120 min at 72 dBA
  NIOSH dose           1.25 % (fails above 100, warns above 50)
  Time at this level   more than a day to half the dose, more than a day to the full dose
  OSHA dose            2.07 % (only reported)
  Shop noise           50 dBA, less 20 dB of isolation (iem_silicone): 30.00 dBA at the ear
  Music above noise    42.00 dB (warns below 10)
  Checks:
  - PASS  niosh_dose: The session takes 1.25 % of the daily NIOSH dose.
  - PASS  listening_level: The listening level is 72 dBA.
  - PASS  session_length: The session lasts 120 min.
  - PASS  shop_noise: The music is 42.00 dB above the shop noise that reaches the ear.

Issues:
  - WARN  headphone_drive.noise_floor

Recommendations:
  - Use the low gain setting and an amplifier with a low noise floor, or an attenuator made for
    in-ear monitors.

[...]
exit status: 0
```

- **The hiss check uses dB/mW.** 113.05 is above 110, so it warns. Compare it with the 128 of the data sheet and you would be looking at the wrong
  number.
- **Read the 128 as dB/mW by mistake**, and the calculated maximum rises from 133.75 to 148.70 dB SPL, 14.95 dB too much. The other way round, you
  would buy an amplifier that you do not need.
- **Compare headphones in the unit that suits the question.** The 80 ohm and the 250 ohm preset both have 96 dB/mW. Per volt they have
  106.97 and 102.02 dB. At the same volume setting, on an amplifier with a low output impedance, the 250 ohm pair is about 5 dB quieter.

`--sensitivity-db` alone is read in the unit of the preset, and the report says which one that is. `--sensitivity-unit` alone is refused: the same
number in the other unit is another pair of headphones.

If a data sheet only says "dB", look for the unit before you trust any result.

## Voltage, current and power

An amplifier can run out of two things. The script calculates both limits and takes the lower one:

```text
level by voltage = dB/Vrms + 20 * log10(voltage at the headphones)
level by power   = dB/mW   + 10 * log10(largest power into these headphones, in mW)
```

What the two failing presets need **at the headphones** to reach 105 dB SPL shows the difference. The volts and milliwatts come from the reports,
and the current is `sqrt(power / Z)`:

| | 300 ohm dynamic, 97 dB/mW | 37 ohm planar, 83 dB/mW |
|---|---|---|
| Voltage | 1.38 Vrms | 2.42 Vrms |
| Power | 6.31 mW | 158.49 mW |
| Current | 4.6 mA | 65 mA |
| In short | Many volts, hardly any current | Volts **and** a lot of current |

### 300 ohm on a bus-powered interface: FAIL

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --preset high-z-300-ohm-bus-powered; echo "exit status: $?"
```

```text
Headphone and amplifier match

Preset: high-z-300-ohm-bus-powered
  Open-back 300 ohm headphones on a bus-powered USB interface with a small voltage swing.
  The preset values are ILLUSTRATIVE: neither measurements nor data sheet values of a product.
  Replace them with your own.

OVERALL STATUS: FAIL

Amplifier match: FAIL
  Headphones           300 ohm, dynamic
  Stated sensitivity   97 db_per_mw
  Sensitivity          97.00 dB/mW = 102.23 dB/Vrms
  Amplifier            1 Vrms without a load, 10 ohm output impedance, no stated power limit
  Damping factor       30.00 (1/8 rule: at least 8)
  Voltage at the load  0.968 Vrms, 0.28 dB lost in the output impedance
  Limit by voltage     101.94 dB SPL
  Limit by power       not stated
  Maximum SPL          101.94 dB SPL, limited by voltage
  Target peak          105 dB SPL; needs 1.43 Vrms from the amplifier and 6.31 mW
  Headroom             -3.06 dB (fails below 0, warns below 3)
  Checks:
  - PASS  damping_factor: The damping factor is 30.00.
  - FAIL  headroom: The voltage limit of the amplifier leaves -3.06 dB of headroom above the target
    peak: the target is not reached and the amplifier clips.
  - PASS  noise_floor: The sensitivity is 97.00 dB/mW.

Hearing dose: PASS
  Session              90 min at 74 dBA
  NIOSH dose           1.48 % (fails above 100, warns above 50)
  Time at this level   more than a day to half the dose, more than a day to the full dose
  OSHA dose            2.05 % (only reported)
  Shop noise           48 dBA, less 2 dB of isolation (open_back): 46.00 dBA at the ear
  Music above noise    28.00 dB (warns below 10)
  Checks:
  - PASS  niosh_dose: The session takes 1.48 % of the daily NIOSH dose.
  - PASS  listening_level: The listening level is 74 dBA.
  - PASS  session_length: The session lasts 90 min.
  - PASS  shop_noise: The music is 28.00 dB above the shop noise that reaches the ear.

Issues:
  - FAIL  headphone_drive.headroom

Recommendations:
  - To reach the target with 3 dB to spare, the amplifier needs 2.01 Vrms before its output
    impedance and 12.59 mW into 300 ohm. More sensitive headphones or a lower target help as well.

[...]
exit status: 1
```

The damping factor of 30 is excellent, and 6.31 mW is next to nothing. But the interface has only 1 Vrms, and 1.43 Vrms would be needed. Turning up
does not help: the peaks clip. **A `FAIL` of the headroom means "too weak for this target".** Only a `FAIL` of the dose is about your ears.

The same headphones on an amplifier with 4 Vrms and 1 ohm:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --preset high-z-300-ohm-bus-powered \
  --amp-max-vrms 4 --amp-output-impedance-ohm 1 | grep -E 'STATUS|Maximum SPL|Headroom'
```

```text
OVERALL STATUS: PASS
  Maximum SPL          114.24 dB SPL, limited by voltage
  Headroom             9.24 dB (fails below 0, warns below 3)
```

A lower target is the other honest way out. If you listen quietly to music without large peaks, 1 Vrms can be all you need.

### Planar on a dongle: FAIL, and more volts do not help

`insensitive-planar-dongle` runs out of power first: 30 mW, where 158.49 mW are needed. Now give it 5 Vrms instead of 2:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --preset insensitive-planar-dongle --amp-max-vrms 5; echo "exit status: $?"
```

```text
Headphone and amplifier match

Preset: insensitive-planar-dongle
  Planar magnetic headphones of very low sensitivity on a small USB dongle. The voltage and the
  power are both too low, and the power runs out first.
  The preset values are ILLUSTRATIVE: neither measurements nor data sheet values of a product.
  Replace them with your own.
Overrides:
  --amp-max-vrms = 5
  Note: The power limit of 30 mW is still that of the preset, for its amplifier into 37 ohm. Give
    --amp-max-power-mw as well.

OVERALL STATUS: FAIL

Amplifier match: FAIL
  Headphones           37 ohm, planar
  Stated sensitivity   83 db_per_mw
  Sensitivity          83.00 dB/mW = 97.32 dB/Vrms
  Amplifier            5 Vrms without a load, 10 ohm output impedance, 30 mW
  Damping factor       3.70 (1/8 rule: at least 8)
  Voltage at the load  3.936 Vrms, 2.08 dB lost in the output impedance
  Limit by voltage     109.22 dB SPL
  Limit by power       97.77 dB SPL
  Maximum SPL          97.77 dB SPL, limited by power
  Target peak          105 dB SPL; needs 3.08 Vrms from the amplifier and 158.49 mW
  Headroom             -7.23 dB (fails below 0, warns below 3)
  Checks:
  - PASS  damping_factor: The damping factor is 3.70, below 8. The impedance of a planar driver is
    nearly flat, so its frequency response hardly changes.
  - FAIL  headroom: The power limit of the amplifier leaves -7.23 dB of headroom above the target
    peak: the target is not reached and the amplifier clips.
  - PASS  noise_floor: The sensitivity is 83.00 dB/mW.

Hearing dose: not evaluated, because no session is stated. The status says nothing about the ears.

Issues:
  - FAIL  headphone_drive.headroom

Recommendations:
  - To reach the target with 3 dB to spare, the amplifier needs 4.35 Vrms before its output
    impedance and 316.23 mW into 37 ohm. More sensitive headphones or a lower target help as well.

[...]
exit status: 1
```

The limit by voltage has risen to 109.22 dB SPL. The maximum has not moved, because the power decides. Two more things to see here:

- **The `Note`** says that the 30 mW still belong to the amplifier of the preset. When you enter another amplifier, enter its power too.
- **The damping factor of 3.70 passes**, because the driver is planar.

### USB interface or headphone amplifier?

| | Bus-powered USB interface or dongle | Dedicated headphone amplifier |
|---|---|---|
| Supply | A few watts from the USB port, shared with everything else in the box | Its own supply, or a larger share of one |
| Voltage | Often 1 to 2 Vrms | Often 4 Vrms and more |
| Output impedance | From about 1 ohm to tens of ohms | Usually around 1 ohm or below |
| Good for | Closed 32 to 80 ohm headphones of normal sensitivity | 250 to 600 ohm, insensitive planars, IEMs that need a low output impedance |
| Look out for | Too little level for 300 ohm, power into a low impedance | **Far too much level for IEMs.** Use the low gain setting |

These are typical ranges, not values of a product. An interface with its own power supply is often somewhere in between. Buy an amplifier only if the
numbers call for it: with 32 ohm headphones of 100 dB/mW, 0.58 Vrms already reach 110 dB SPL (`all-night-mixing-session`).

**Read the power rating with its load.** "200 mW into 32 ohm" says nothing about 300 ohm. `--amp-max-power-mw` is the power into **your**
headphones. If you do not know it, use `none`, and remember that only the voltage was judged.

**Balanced headphone outputs** often have more voltage. The advisor takes the values you enter and does not know the difference. Never use an adapter from
a balanced headphone output to a normal 3-pole plug: it connects the two negative sides, which can damage the amplifier.

## Target peak and listening level

These are two different numbers, and mixing them up is dangerous:

| | Target peak SPL | Listening level |
|---|---|---|
| Option | `--target-peak-spl-db` | `--listening-level-dba` |
| Question | Can the amplifier follow a short peak without clipping? | How loud is it for your ears, on average? |
| Typical | 105 dB SPL by default, 110 or 115 in some presets | 72 to 78 dBA in the quiet presets |
| Judged by | Headroom | NIOSH dose, and 100 dBA as a hard limit |

Music has peaks far above its average. If you listen at 75 dBA, a drum hit can be 20 dB above that or more. That is what the target is for. **105 dB SPL
as a listening level is a `FAIL`** for any length of time.

- **Start with 105.** 110 gives more room for music with a wide dynamic range. 10 dB more needs 3.2 times the voltage and 10 times the power.
- **Do not raise the target to justify an amplifier.** Each step also moves the knob closer to levels that harm.
- **The advisor does not compare the two numbers.** You can enter a target of 80 and a listening level of 90, and it will not object.

### The dose, in one example

`loud-drum-practice` has a perfect amplifier and fails all the same. The output is shortened by `sed`:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --preset loud-drum-practice | sed -n '/^OVERALL/p; /^Amplifier match/p; /^Hearing dose/,/^$/p; /^Recommendations/,/^$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: FAIL
Amplifier match: PASS
Hearing dose: FAIL
  Session              120 min at 94 dBA
  NIOSH dose           200.00 % (fails above 100, warns above 50)
  Time at this level   30.00 min to half the dose, 60.00 min to the full dose
  OSHA dose            43.53 % (only reported)
  Shop noise           85 dBA, less 14 dB of isolation (closed_back): 71.00 dBA at the ear
  Music above noise    23.00 dB (warns below 10)
  Checks:
  - FAIL  niosh_dose: The session takes 200.00 % of the daily NIOSH dose, more than the maximum of
    100 %.
  - PASS  listening_level: The listening level is 94 dBA.
  - PASS  session_length: The session lasts 120 min.
  - PASS  shop_noise: The music is 23.00 dB above the shop noise that reaches the ear.

Recommendations:
  - For 120 min, listen at no more than 88.00 dBA, or at this level for no more than 30.00 min a
    day.

exit status: 1
```

Two hours at 94 dBA are twice the daily limit. And the drums themselves are not even in it: the dose counts the music alone.

A preset without a session, such as the AV receiver, says `not evaluated`. Then **the status says nothing about your ears**. How the dose works, how
long is too long, and what shop noise does to it is in the [earlier guide](headphone-and-workbench-monitoring.md#hearing-dose). For a day with tools
and hearing protection, use the [hearing safety guide](hearing-safety-and-noise-dose-guide.md).

### Safety notes

- **Volume down before you plug in, before you change headphones, and before you change the gain setting.** From 300 ohm headphones to sensitive IEMs can be
  a step of 25 dB at the same knob position.
- **Plug in first, then put them on.** Switching an amplifier on or off can thump.
- **You cannot judge the level by ear.** Ears get used to it within minutes, and headphones hide it from everybody who could warn you. If somebody has to
  shout at an arm's length to reach you, it is too loud.
- **No music headphones while machines run.** They are not rated hearing protection, and you have to hear the machine.
- **If your ears ring or sound feels dull, stop and rest them.** If it does not go away, see a doctor.

## Headphones and the Garage Audio DSP

**Garage Audio has no headphone mode.** There is no headphone profile, no crossfeed, no headphone EQ preset and no level limit for ears. Its DSP is made
for speakers. It reaches your headphones only if you use the headphone socket of the DAC that Garage Audio plays through, or a headphone amplifier on
its outputs. Headphones on your phone or laptop never see it.

### What the socket plays

That depends on the interface. Some [repeat outputs 1 and 2](hardware-wiring-and-safety.md) on the headphones, and some have a mixer of their own. So look
at which speakers use those outputs in your [layout](../audio-configuration.md#role-based-topologies):

| Outputs 1 and 2 carry | You hear on the headphones |
|---|---|
| Full-range speakers (`2.0`) | The whole music, with the EQ cuts for your speakers and room, and a protective high-pass if your policy sets one |
| The main speakers of a system with a sub (`2.1`, `2.2`) | Music **without deep bass**: the crossover sends that to the sub, from 80 Hz down by default |
| Subs, or tweeters and woofers (`bi-amp`) | Only a part of the music. Not usable for monitoring |
| Nothing | Silence. Do not turn up to look for the sound |

Do not rewire or re-route a bi-amp system for one evening with headphones. A wrong channel order can destroy a tweeter. Use another device for the
headphones.

### Cuts only

- **The room EQ is wrong for headphones.** It cuts what your garage makes too loud. Headphones do not have that garage, so a cut at a room mode is now
  simply a hole. For checking a mix, use a source without these cuts.
- **The live EQ can only cut**, from -12 to 0 dB, with at most 6 filters per speaker
  ([safety invariants](safety-invariants.md#the-table)). Peaking filters go up to 1000 Hz and high shelves up to 16000 Hz
  ([ranges](../audio-configuration.md#runtime-correction-contract)). Many headphone corrections need narrow filters above 1000 Hz, and those are refused.
- **It would also change your speakers.** The filters belong to the outputs, not to the headphones. An EQ for headphones, such as those of AutoEQ, must
  [never stay on speakers](rew-and-autoeq-interop.md#from-autoeq-and-spinorama).
- **With a CamillaDSP of your own**, separate from the Garage Audio stack, you can build a cut-only headphone configuration. The
  [starter profiles](starter-dsp-profiles.md) show the form: cuts, no boost, limiter last. They are made for speakers, and
  `20-nearfield-workbench` means monitors on a bench, not headphones. Its EQ bands are placeholders.

### The limiter does not protect ears

The stack always has a limiter as the last step, [from -12 to -0.1 dBFS, by default -1](gain-staging-and-limiter-guide.md#the-hard-limits-of-garage-audio).
It works on the digital signal. It does not know your headphones, the knob of the headphone amplifier, or the level at your ear.

Take the IEMs from above, which reach 133.75 dB SPL at the full output of their amplifier, and assume that 0 dBFS gives this full output. A limiter at
-1 dBFS leaves 132.75 dB SPL. The lowest setting of -12 dBFS leaves 121.75 dB SPL. **Both are far too loud.** The limiter catches digital peaks, and it
[distorts when it works](safety-invariants.md#limiter-headroom-and-cuts). Your protection is the knob, the low gain setting and time.

### The 6 dB of headroom cost level

The stack takes [at least 6 dB off](safety-invariants.md#the-table) before the limiter. For speakers this hardly matters. On a weak headphone output it
can: if the interface gives its largest voltage only at 0 dBFS with the knob fully open, about half of that voltage is left. For `studio-250-ohm-usb-interface`
that is 0.85 instead of 1.7 Vrms:

```sh
for volts in 1.7 0.85; do
  python3 examples/headphone-monitoring/verify_headphone_amp.py --preset studio-250-ohm-usb-interface --amp-max-vrms $volts \
    | grep -E 'STATUS|Amplifier  |Maximum SPL|Headroom'
done
```

```text
OVERALL STATUS: WARN
  Amplifier            1.7 Vrms without a load, 10 ohm output impedance, no stated power limit
  Maximum SPL          106.29 dB SPL, limited by voltage
  Headroom             1.28 dB (fails below 0, warns below 3)
OVERALL STATUS: FAIL
  Amplifier            0.85 Vrms without a load, 10 ohm output impedance, no stated power limit
  Maximum SPL          100.27 dB SPL, limited by voltage
  Headroom             -4.74 dB (fails below 0, warns below 3)
```

The `WARN` becomes a `FAIL`. If your interface has enough analog gain to clip before 0 dBFS, you lose less. Do not try to win the 6 dB back in the DSP: it
refuses gain. Use a stronger headphone amplifier.

### What still applies

- **The 4-hour play cap** stops the music [after 240 minutes](safety-invariants.md#playback-cap), also on headphones. It counts from Play, not from when you put
  them on, and a new Play starts a new 4 hours. It does not know your dose.
- **Hearing yourself play** through the computer is usually too late. Use the direct monitoring of the interface:
  [live monitoring](av-lipsync-and-codec-latency.md#live-monitoring-instruments-and-dj-practice).

## The ten presets

`--list-presets` prints all of them with their status:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --list-presets; echo "exit status: $?"
```

```text
The preset values are ILLUSTRATIVE: neither measurements nor data sheet values of a product. Replace
them with your own.
  studio-80-ohm-dedicated-amp [PASS] (default): Closed-back 80 ohm studio headphones on a dedicated
      amplifier with a low output impedance, for a quiet evening at the workbench.
  planar-37-ohm-desktop-amp [PASS]: Open-back planar magnetic headphones of low sensitivity on a
      strong desktop amplifier.
  studio-250-ohm-usb-interface [WARN]: Open-back 250 ohm studio headphones on the headphone output
      of a USB interface. The voltage just reaches the target, with little to spare.
  iem-16-ohm-av-receiver [WARN]: Dynamic 16 ohm in-ear monitors on the headphone jack of an AV
      receiver, which feeds it from the speaker amplifier through large resistors.
  multi-ba-iem-moderate-output [WARN]: In-ear monitors with several balanced armatures and a
      crossover on a mixer output of moderate output impedance.
  sensitive-iem-hiss [WARN]: Very sensitive in-ear monitors, with the sensitivity stated per volt,
      on a desktop amplifier. The match is good, but the noise floor can be heard as hiss.
  all-night-mixing-session [WARN]: A good match of 32 ohm headphones and amplifier, but a mixing
      session of four and a half hours at a moderate level.
  high-z-300-ohm-bus-powered [FAIL]: Open-back 300 ohm headphones on a bus-powered USB interface
      with a small voltage swing.
  insensitive-planar-dongle [FAIL]: Planar magnetic headphones of very low sensitivity on a small
      USB dongle. The voltage and the power are both too low, and the power runs out first.
  loud-drum-practice [FAIL]: Drum practice with closed-back headphones. The amplifier has plenty of
      level, and the player uses it for too long.
exit status: 0
```

In figures, with the reason for the status:

| Preset | Overall | Amplifier | Dose | Damping factor | Maximum SPL, limited by | Headroom | Why |
|---|---|---|---|---|---|---|---|
| `studio-80-ohm-dedicated-amp` | `PASS` | PASS | PASS | 160.00 | 118.96 dB, voltage | 8.95 dB | Everything fits |
| `planar-37-ohm-desktop-amp` | `PASS` | PASS | PASS | 37.00 | 118.78 dB, power | 8.78 dB | Strong amplifier for insensitive headphones |
| `studio-250-ohm-usb-interface` | `WARN` | WARN | PASS | 25.00 | 106.29 dB, voltage | 1.28 dB | Headroom below 3 dB |
| `iem-16-ohm-av-receiver` | `WARN` | WARN | - | 0.13 | 118.35 dB, voltage | 13.34 dB | Damping factor |
| `multi-ba-iem-moderate-output` | `WARN` | WARN | PASS | 4.68 | 126.42 dB, voltage | 21.41 dB | Damping factor |
| `sensitive-iem-hiss` | `WARN` | WARN | PASS | 32.00 | 133.75 dB, voltage | 28.75 dB | Sensitivity above 110 dB/mW: hiss |
| `all-night-mixing-session` | `WARN` | PASS | WARN | 64.00 | 120.00 dB, power | 10.00 dB | Dose above 50 %, and more than 240 min |
| `high-z-300-ohm-bus-powered` | `FAIL` | FAIL | PASS | 30.00 | 101.94 dB, voltage | -3.06 dB | Too few volts |
| `insensitive-planar-dongle` | `FAIL` | FAIL | - | 3.70 | 97.77 dB, power | -7.23 dB | Too little power |
| `loud-drum-practice` | `FAIL` | PASS | FAIL | 32.00 | 122.79 dB, power | 7.79 dB | Dose of 200 % |

"-" means that no session is stated, so the dose is not evaluated. These are results for made-up values. Enter your own.

## Your own headphones

You need five values, all from data sheets:

| Value | Option | Where to find it |
|---|---|---|
| Impedance | `--headphone-impedance-ohm` | Data sheet of the headphones |
| Sensitivity **and its unit** | `--sensitivity-db`, `--sensitivity-unit` | The same |
| Output impedance | `--amp-output-impedance-ohm` | Amplifier or interface, in the section of the headphone output |
| Largest voltage **without a load** | `--amp-max-vrms` | The same. Peak-to-peak volts divided by 2.83 are Vrms for a sine |
| Largest power into **your** impedance | `--amp-max-power-mw`, or `none` | The same |

Then add what kind of driver it is and what you plan. **Every value that you leave out comes from the preset**, so give all of them:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py \
  --headphone-impedance-ohm 32 --sensitivity-db 100 --sensitivity-unit db_per_mw --driver-type dynamic \
  --amp-output-impedance-ohm 2 --amp-max-vrms 1 --amp-max-power-mw none --target-peak-spl-db 105 \
  --listening-level-dba 72 --session-minutes 90 --headphone-style closed_back --ambient-shop-dba 45 \
  | sed -n '/^Overrides/,/^Hearing dose/p'
```

```text
Overrides:
  --headphone-impedance-ohm = 32
  --sensitivity-db = 100
  --sensitivity-unit = db_per_mw
  --amp-output-impedance-ohm = 2
  --amp-max-vrms = 1
  --amp-max-power-mw = none
  --target-peak-spl-db = 105
  --driver-type = dynamic
  --listening-level-dba = 72
  --session-minutes = 90
  --headphone-style = closed_back
  --ambient-shop-dba = 45

OVERALL STATUS: PASS

Amplifier match: PASS
  Headphones           32 ohm, dynamic
  Stated sensitivity   100 db_per_mw
  Sensitivity          100.00 dB/mW = 114.95 dB/Vrms
  Amplifier            1 Vrms without a load, 2 ohm output impedance, no stated power limit
  Damping factor       16.00 (1/8 rule: at least 8)
  Voltage at the load  0.941 Vrms, 0.53 dB lost in the output impedance
  Limit by voltage     114.42 dB SPL
  Limit by power       not stated
  Maximum SPL          114.42 dB SPL, limited by voltage
  Target peak          105 dB SPL; needs 0.34 Vrms from the amplifier and 3.17 mW
  Headroom             9.42 dB (fails below 0, warns below 3)
  Checks:
  - PASS  damping_factor: The damping factor is 16.00.
  - PASS  headroom: The voltage limit of the amplifier leaves 9.42 dB of headroom above the target
    peak.
  - PASS  noise_floor: The sensitivity is 100.00 dB/mW.

Hearing dose: PASS
```

The remaining options:

| Option | What it does |
|---|---|
| `--preset NAME` | The starting values |
| `--list-presets` | Lists the presets. Only `--json` goes with it |
| `--driver-type` | `dynamic`, `planar` or `balanced_armature` |
| `--headphone-style` | `open_back`, `closed_back`, `iem_silicone` or `iem_foam`. Sets the usual isolation |
| `--passive-isolation-db` | Your own value for the isolation |
| `--json` | Everything as JSON |
| `--help` | All options with their limits |

### Invalid input: exit status 2

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --amp-output-impedance-ohm -5; echo $?
```

```text
error: argument --amp-output-impedance-ohm: '-5' is not from 0 to 1000 ohm
2
```

Options that do not go together are refused as well, instead of being filled with a guess:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --preset iem-16-ohm-av-receiver --listening-level-dba 75; echo $?
```

```text
error: --listening-level-dba: preset iem-16-ohm-av-receiver has no session; add --session-minutes and --headphone-style
2
```

### JSON for scripts

`--json` prints the inputs, both reports of the advisor, the issues and the notes. This picks a few fields:

```sh
python3 examples/headphone-monitoring/verify_headphone_amp.py --preset multi-ba-iem-moderate-output --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
drive = result["reports"]["headphone_drive"]
picked = {name: result[name] for name in ("preset", "status", "exit_code", "section_status")}
picked["drive"] = {name: drive[name] for name in ("damping_factor", "max_spl_db", "limited_by", "headroom_db")}
print(json.dumps(picked, indent=2))'
```

```text
{
  "preset": "multi-ba-iem-moderate-output",
  "status": "WARN",
  "exit_code": 0,
  "section_status": {
    "headphone_drive": "WARN",
    "hearing_dose": "PASS"
  },
  "drive": {
    "damping_factor": 4.680851,
    "max_spl_db": 126.415827,
    "limited_by": "voltage",
    "headroom_db": 21.415827
  }
}
```

`status` and `section_status` are in capitals; inside `reports` the advisor writes them in lower case. In a pipe, `$?` is the exit status of the last
command and not that of the script, so read `exit_code` instead.

## What this does not check

A `PASS` means that the numbers you typed fit together. It does not mean that it sounds good or that it is safe. The advisor:

- **never fails a low damping factor.** Even 0.13 is only a `WARN`, and for `planar` it passes with a note.
- **knows one impedance value, not the curve.** It cannot say by how many dB the response changes, or at which frequency. Where the impedance dips below
  the nominal value, the real damping factor is lower than the one reported.
- **has no current limit.** Current counts only through the power into this load that you state. With `none`, a weak dongle can pass on paper and
  clip in practice.
- **judges hiss by the sensitivity of the headphones alone.** It does not know the noise floor of the amplifier. A very quiet amplifier still
  gets the warning, and a noisy one with 105 dB/mW headphones gets none.
- **does not warn of too much level.** 136 dB SPL at full volume is a `PASS`.
- **does not compare the target peak with the listening level**, and does not work out the listening level from the volume setting.
- **does not judge distortion, balanced outputs, gain settings, or the seal of pads and tips.** A leaking tip loses bass, and it is no fault of the
  amplifier.
- **counts the dose of the music alone.** Shop noise and the rest of the day come on top.
- **takes the maximum as that of a steady tone** at the stated voltage or power.
- **believes you.** It does not notice a wrong unit, or a voltage that was stated with a load.

Bluetooth headphones are outside of all this: their amplifier is built in, and only the level and the time are left to watch.

The complete list is under [limitations of the advisor](../headphone-monitor-advisor.md#limitations).

## A checklist for tonight

1. Look up the five values. Mind the unit of the sensitivity.
2. Run the script with **your** values and read every warning.
3. Damping factor below 8, and not planar? Try another output first.
4. Not enough headroom? See whether volts or power are missing before you buy anything.
5. Hiss? Low gain setting, then an attenuator for IEMs.
6. Speaker amplifiers off, volume all the way down, plug in, raise it slowly.
7. Set a time to stop.

## Run the tests

```sh
python3 -m unittest examples/headphone-monitoring/test_headphone_amp.py
```

They test the script: the presets, the options, the refusals, and that its figures are those of the advisor. They prove nothing about your headphones. The
links and anchors of this page are checked with all others:

```sh
python3 -m unittest tests/docs_links.py
```

## Where next

- [Headphone monitoring, hearing dose and nearfield workbench](headphone-and-workbench-monitoring.md): how long, how loud, and two monitors on a desk
- [Headphone and monitor advisor](../headphone-monitor-advisor.md): the same checks from Python, with every formula
- [Hearing safety and noise dose guide](hearing-safety-and-noise-dose-guide.md): a whole day with tools, music and hearing protection
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): the same thinking for DAC, amplifier and speakers
- [Amplifier matching and speaker load](amp-matching-and-speaker-load.md): impedance and power for speakers
- [Neighbor noise and the open garage door](neighbor-noise-and-open-door.md): how loud the speakers may be before you need headphones
- [Safety invariants](safety-invariants.md): what the stack enforces, and what is only advice
