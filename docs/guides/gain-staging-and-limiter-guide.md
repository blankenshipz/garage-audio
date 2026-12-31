# Gain staging, headroom and the safety limiter

How to set the DAC level, the amplifier knob and the CamillaDSP limiter so that nothing clips, nothing hisses and no driver burns. A small
script checks your numbers first.

> **Planning only.** The script calculates from what you type in. It plays, writes and applies nothing, and cannot see your knobs or
> cables. Check every value against the data sheets. If those disagree with this page, the maker is right.

| File | What it is |
|---|---|
| [`audit_gain_chain.py`](../../examples/gain-staging/audit_gain_chain.py) | The script. Standard library only, no network |
| [`test_gain_chain.py`](../../examples/gain-staging/test_gain_chain.py) | Its tests |

The formulas are those of the [gain staging planner](../gain-staging.md) and the [limiter advisor](../limiter-advisor.md).

## The short version

- **Match the voltages first.** A DAC at full scale should just reach what the amplifier input needs for full power, or stay slightly below.
- **Too much level? Use an analog pad**, not a digital trim. Only the pad also lowers the hiss of the DAC.
- **The limiter is for accidents, not a volume control.** If it works during normal listening, turn down.
- **The default limiter of -1 dBFS protects no particular driver.** Work out the ceiling for yours.
- **Every step starts with the amplifier at minimum.**

## The chain

```text
music -> headroom, EQ, trims -> limiter -> DAC -> analog pad -> amplifier input -> speaker
         digital, only cuts     last step          passive       knob, gain
```

Each stage has a loudest level, where it clips, and a noise floor. Gain staging means that all stages reach their loudest level at about the
same point. If one is far too hot, the next one clips. If it is far too quiet, you turn up a later stage, and its hiss with it.

## Volts, dBV and dBu

dBFS is a level inside the computer. The amplifier sees volts, so you need the voltage of the DAC at 0 dBFS.

| Unit | 0 dB is | Formula |
|---|---|---|
| dBV | 1 Vrms | `20 * log10(Vrms)` |
| dBu | 0.7746 Vrms | `20 * log10(Vrms / 0.7746)` |

The same voltage is **2.2 dB higher in dBu than in dBV**. Do not compare the two numbers directly.

**Nominal is not full scale.** "-10 dBV" and "+4 dBu" name the average operating level of a class of equipment. The peak level of a DAC is
much higher, and that is the one that overdrives an amplifier:

| Level | Vrms | dBu | dBV | What it is |
|---|---|---|---|---|
| -10 dBV | 0.316 | -7.78 | -10.00 | Consumer, **nominal** |
| +4 dBu | 1.228 | +4.00 | +1.78 | Professional, **nominal** |
| 2 Vrms | 2.000 | +8.24 | +6.02 | Typical RCA output (unbalanced) at **full scale** |
| 4 Vrms | 4.000 | +14.26 | +12.04 | Typical balanced output at full scale |
| +16 dBu | 4.887 | +16.00 | +13.78 | Many studio interfaces at full scale |
| +22 dBu | 9.752 | +22.00 | +19.78 | Hot professional output at full scale |
| +24 dBu | 12.277 | +24.00 | +21.78 | The hottest ones |

Look for "maximum output level" in the data sheet of the DAC, not for "+4 dBu".

## Match the DAC to the amplifier

The **input sensitivity** of an amplifier is the input voltage for its rated power, usually 0.7 to 2 Vrms. Anything above it clips:

```text
overdrive in dB     = 20 * log10(DAC volts at the amplifier / input sensitivity)
rated output, Vrms  = input sensitivity * 10^(gain in dB / 20)
```

Into an input of 1.4 Vrms, without a pad:

| DAC at full scale | Overdrive |
|---|---|
| 2 Vrms | 3.10 dB |
| 4 Vrms | 9.12 dB |
| +16 dBu | 10.86 dB |
| +22 dBu | 16.86 dB |
| +24 dBu | 18.86 dB |

This is why a professional output is too hot for a sensitive consumer input. Most of the knob does nothing but clip, and the hiss is louder
than it has to be.

### Analog pad or digital trim?

| | Analog pad | Digital trim |
|---|---|---|
| Where | Between the DAC and the amplifier | In the DSP, before the limiter |
| Stops the music from clipping the amplifier | Yes | Yes |
| Lowers the hiss of the DAC | **Yes** | **No.** The DAC adds its noise after the trim |
| Costs dynamic range | No | Yes |
| Makes a given limiter setting safer for the driver | **Yes** | **No.** The same ceiling still gives the same voltage |

A trim is fine for a few dB. For more, use a pad that suits the connection: a balanced one for a balanced line. An input trim or level knob of
the amplifier works like a pad, with one catch: **some amplifiers have an input stage before the knob, and that can clip at any knob
position.** Look for "maximum input level" in the data sheet.

Going from a balanced output to an RCA input, follow the instructions of the DAC maker. Depending on the output stage, the wrong adapter
loses 6 dB or shorts one leg of the output.

## What kills a driver

| Cause | What happens | What helps |
|---|---|---|
| **Heat** | The voice coil burns. The RMS rating is the limit | A limiter ceiling worked out from the RMS rating |
| **Excursion** | The cone moves too far, mostly below the port tuning | A subsonic high-pass. The limiter hardly helps |
| **Clipping** | Harmonics that the music does not have go to the tweeter, and the average power rises | Matched voltages |
| **Bass in a tweeter** | It breaks even at little power | A high-pass of at least 800 Hz; most tweeters need more |

### RMS, peaks and crest factor

The **RMS rating is thermal**: the power that the coil can get rid of for hours. Music has short peaks far above its average. The difference is
the **crest factor**, and the advisor assumes that a driver takes peaks this far above its RMS limit
(`limiter_advisor.DEFAULT_CREST_FACTOR_DB`):

| Driver type | Peaks above RMS |
|---|---|
| `subwoofer` | 6 dB |
| `woofer` | 9 dB |
| `midrange`, `fullrange` | 10 dB |
| `tweeter` | 12 dB |

For example, 60 W into 8 ohm are 21.91 Vrms, and 10 dB above that are peaks of 69.28 V. Never enter the "peak", "music" or "PMPO" power
of an advertisement as the RMS rating.

### Why the ceiling is 3 dB lower than you expect

The CamillaDSP limiter is a clamp. It has no attack, release or look-ahead: it cuts every peak off. A sine that is driven far above the
ceiling becomes a square wave, and that heats **about 3.01 dB more, or twice the power** (`limiter_advisor.SQUARE_WAVE_DB`). So
the advisor always keeps the ceiling at least 3.01 dB below the thermal limit, also if you ask for a smaller margin.

The designed ceiling is the lowest of three:

```text
thermal   = RMS limit of the driver       - max(safety margin, 3.01 dB)
peak      = RMS limit + crest factor      - safety margin
amplifier = where the amplifier clips     - safety margin                  (margin: 2 dB by default)
```

**A clipping amplifier can kill a tweeter even if it is "too small" for the speaker.** The clipping makes strong harmonics, and the passive
crossover sends them to the tweeter, which takes far less power than the woofer. The advisor plans a passive speaker as a whole and does
not know its tweeter.

## The hard limits of Garage Audio

| Limit | Value | Where |
|---|---|---|
| EQ, trims, pads, mixer gains, limiter ceilings | At most 0 dB: only cuts | Worker for EQ, trims and limiter; `gain_staging.SAFETY_RULE` for plans |
| CamillaDSP limiter | Always the last step on every output, **-12 to -0.1 dBFS, default -1. It cannot be disabled** | `audio_device.py`: `with_limiter` |
| Headroom | At least 6 dB are taken off before the limiter | `audio_config.py`, `audio_device.py` |
| Measurement signals | At most -12 dBFS. Without a policy file, at most -18 | `audio_measure.py`: `HARD_CAP_DBFS` |
| Tones that identify a speaker | At most -20 dBFS | `audio_measure.py`: `IDENTIFY_MAX_DBFS` |

`gain_staging.SAFETY_RULE` says:

> Cuts only: no trim, pad, limiter ceiling or mixer gain above 0 dB, and no tweeter without a high-pass of at least 800 Hz.

The full list, with what is enforced live and what is only advice: [safety invariants](safety-invariants.md).

**None of these limits knows your amplifier.** -12 dBFS can be a whisper or far too loud. The knob decides, so it is part of the safety chain.

## Step by step

You need the data sheets of the DAC, the amplifier and the speaker, and later quiet in the garage. Keep a hand near the power switch of the
amplifier.

### 1. Calculate, with everything off

- [ ] Write down: DAC output at 0 dBFS, amplifier input sensitivity and gain, RMS rating and impedance of the speaker, and its port tuning.
- [ ] [Run the script](#run-the-script) with these values, and **with the amplifier knob fully open**. Somebody will turn it up one day.
- [ ] `FAIL` for overdrive? Fit a pad, and run it again. The knob or input trim of the amplifier works too, but only while nobody turns it.
- [ ] Note the lowest `designed ceiling`.

If the data sheet does not state the gain: `gain = 20 * log10(sqrt(rated watts * ohms) / input sensitivity)`. For 50 W into 8 ohm at 2 Vrms
that is 20 dB.

### 2. Start low

- [ ] Amplifier and powered speakers at **minimum**, volume of the player low, nothing playing.
- [ ] Switch on the DAC, the host and the service, and the **amplifiers last**. Amplifiers always go off first.
      [Why](hardware-wiring-and-safety.md#3-power-up-amplifiers-last).

### 3. Set the gain structure

- [ ] Fit the pad from step 1. **Amplifier off while you plug.**
- [ ] Leave the digital levels alone. Do not turn the player down to 10 % to tame a hot DAC: the music gets quieter and the hiss does not.
- [ ] Do not add digital gain because it is too quiet. First take out cuts: the pad, then the trim.

### 4. Check the hiss with nothing playing

- [ ] Make sure that nothing can start to play. Raise the knob slowly to where you will use it. Listen at the seat, then close to the tweeter.
- [ ] Hiss only with your ear at the tweeter is normal.
- [ ] Hiss at the seat? Turn the amplifier to minimum, switch it off, unplug its input, and listen again.

| Without the input cable | The noise comes from | Do this |
|---|---|---|
| Hiss is gone | The DAC or what is before it | A pad, or less amplifier gain |
| Hiss stays | The amplifier itself | Less gain, if the noise follows the knob. A pad does not help |
| Hum or buzz, not hiss | The cabling or a ground loop | [Hum](sound-troubleshooting.md#hum). **Never lift a safety ground** |

Some amplifiers hum with an open input. A shorting plug at the input gives a clearer answer.

### 5. Set the limiter

- [ ] Set it to the lowest designed ceiling of all your drivers, or lower. **Do this before any loud music.**
- [ ] On the Docker stack, it is `protection.limiter_db` in the root-owned [tuning policy](../operations/install.md#10b-tuning-policy): one value
      for all outputs. Run the check that is described there after every edit, because an unusable file refuses playback.
- [ ] Below -12 dBFS the worker accepts nothing. Then the pad is too small or the gain too high: go back to step 1. Do not settle for -12.
- [ ] A ported box also needs its subsonic high-pass. The worker does not know that a box has a port.
      [What it takes by default](troubleshooting.md#limiter-trips-excursion-warnings-or-no-headroom).

### 6. Verify at a low level

- [ ] Amplifier back to minimum. [Identify every speaker](commissioning-runbook.md#identify-every-output) with the quiet tones.
- [ ] Play music that you know very quietly, and raise it slowly to your loudest normal level.
- [ ] Listen for harshness, crackling, or a cone that flaps. **At the first sign, turn down.** Do not look for the limit by ear.
- [ ] Mark the knob, with tape or a pen. If you calculated with it fully open, a turned knob is only louder. **If you counted the knob as the
      pad, it has to stay there:** turned up, the limiter no longer protects the driver.

**Distortion is not cured by a higher limiter ceiling.** Turn down, or find out which stage clips.

## Run the script

You need Python 3.13 or newer and a checkout. Run every command from its root. **The presets are examples and not your system:** replace their
values with [the options](#all-options).

| Preset | What it is | Verdict |
|---|---|---|
| `consumer-rca-bookshelf` | The default. 2 Vrms RCA, a 50 W amplifier, passive bookshelf speakers | `PASS` |
| `balanced-pro-2.1` | 4 Vrms balanced with a 10 dB pad, PA amplifier and speakers, sealed subwoofer | `PASS` |
| `active-studio-monitors` | +16 dBu into monitors with their input trim at -10 dB: still 0.86 dB too much | `WARN` |
| `overdriven-clip-risk` | **What not to do:** +16 dBu into a 0.775 Vrms input, limiter at -0.1 dBFS | `FAIL` |

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. Read every warning |
| 1 | `FAIL`. Do not use it like this |
| 2 | An option is invalid or does not fit the preset. One line on standard error that starts with `error:` |

### How it judges

The script calls `analyze_gain_staging` for the voltages and the hiss, and `design_limiter_plan` once per driver, for the level that is left
**after the pad**. The rated output of the amplifier is its input sensitivity times its gain. Then each result goes through the audit of its
own module, `audit_gain_staging_plan` or `audit_limiter_plan`. The worst check decides.

| Check | `WARN` | `FAIL` |
|---|---|---|
| Overdrive of the amplifier input | Up to 6 dB, or more than 6 dB too little for full power | More than 6 dB |
| Hiss at the listener | `moderate` (from 20 dB SPL) or `audible` (from 30 dB SPL) | |
| Configured limiter | | Outside -12 to -0.1 dBFS, or above the designed ceiling of any driver |
| Designed ceiling | | Below -12 dBFS: no setting that the worker accepts protects the driver |
| Audits of the two advisors | Only the overdrive is refused, which is judged by its size above | Anything else |
| Warnings of the advisors | Any | |

All drivers share the DAC, the pad, the amplifier values and the limiter, so **the driver with the lowest ceiling decides**. The hiss is that of the
main speaker, from the DAC alone. The noise of the amplifier is not in it, so a `PASS` here does not replace step 4.

### Consumer DAC and bookshelf speakers

```sh
python3 examples/gain-staging/audit_gain_chain.py; echo "exit status $?"
```

```text
Gain Chain Audit: consumer-rca-bookshelf
Consumer 2 Vrms RCA output, 50 W stereo amplifier, passive bookshelf speakers

  DAC at 0 dBFS       2.000 Vrms (+8.24 dBu)
  At the amplifier    2.000 Vrms (+8.24 dBu), digital trim 0 dB, analog pad 0 dB
  Amplifier input     2.000 Vrms (+8.24 dBu) for full power, gain 20 dB
  Overdrive           +0.00 dB, no clipping
  Hiss                -17.0 dB SPL at 2.5 m, inaudible
  Speaker             fullrange, ported, 60 W RMS into 8 ohm
    designed ceiling  -2.22 dBFS (thermal); thermal -2.22, peak 0.00, amplifier -2.00
    high-pass         subsonic_hpf 40 Hz
  Configured limiter  -3 dBFS

Checks:
  [PASS] overdrive: The DAC stays 0.00 dB below clipping of the amplifier input.
  [PASS] hiss: The DAC noise is -17.0 dB SPL at the listener: inaudible.
  [PASS] gain_staging_audit: The audit passes.
  [PASS] limiter_bounds: The configured limiter of -3 dBFS is within -12 to -0.1 dBFS.
  [PASS] speaker_limiter: The configured limiter of -3 dBFS is not above the designed ceiling of -2.22 dBFS (thermal).
  [PASS] speaker_audit: The audit of the design passes.

Recommendations:
  - The ceiling is 3.01 dB below the thermal limit, more than the safety margin of 2 dB: driven far above it, a clamping limiter makes a square wave, which heats that much more than a sine.
  - Put the limiter last on the channel, after the high-pass filters, and test at a low level first.

Verdict: PASS
Nothing was played, written or applied.
exit status 0
```

The voltages match exactly. The limiter is set to -3 dBFS, below the ceiling of -2.22. With the default of the stack it would not pass.
The output is shortened by `grep`; `${PIPESTATUS[0]}` is the exit status of the script and not of `grep`:

```sh
python3 examples/gain-staging/audit_gain_chain.py --limiter-dbfs -1 | grep -E '\[|Verdict'; echo "exit status ${PIPESTATUS[0]}"
```

```text
  [PASS] overdrive: The DAC stays 0.00 dB below clipping of the amplifier input.
  [PASS] hiss: The DAC noise is -17.0 dB SPL at the listener: inaudible.
  [PASS] gain_staging_audit: The audit passes.
  [PASS] limiter_bounds: The configured limiter of -1 dBFS is within -12 to -0.1 dBFS.
  [FAIL] speaker_limiter: The configured limiter of -1 dBFS is above the designed ceiling of -2.22 dBFS (thermal).
  [PASS] speaker_audit: The audit of the design passes.
Verdict: FAIL
exit status 1
```

### Balanced DAC, PA amplifier and a subwoofer

```sh
python3 examples/gain-staging/audit_gain_chain.py --preset balanced-pro-2.1; echo "exit status $?"
```

```text
Gain Chain Audit: balanced-pro-2.1
Balanced 4 Vrms output, 10 dB pad, PA amplifier, 10 inch PA speakers, sealed subwoofer

  DAC at 0 dBFS       4.000 Vrms (+14.26 dBu)
  At the amplifier    1.265 Vrms (+4.26 dBu), digital trim 0 dB, analog pad -10 dB
  Amplifier input     1.400 Vrms (+5.14 dBu) for full power, gain 29 dB
  Overdrive           -0.88 dB, no clipping
  Hiss                -11.0 dB SPL at 4 m, inaudible
  Speaker             woofer, ported, 200 W RMS into 8 ohm
    designed ceiling  -2.02 dBFS (thermal); thermal -2.02, peak 0.00, amplifier -1.12
    high-pass         subsonic_hpf 45 Hz
  Subwoofer           subwoofer, sealed, 300 W RMS into 4 ohm
    designed ceiling  -3.26 dBFS (thermal); thermal -3.26, peak 0.00, amplifier -1.12
  Configured limiter  -4 dBFS

Checks:
  [PASS] overdrive: The DAC stays 0.88 dB below clipping of the amplifier input.
  [PASS] hiss: The DAC noise is -11.0 dB SPL at the listener: inaudible.
  [PASS] gain_staging_audit: The audit passes.
  [PASS] limiter_bounds: The configured limiter of -4 dBFS is within -12 to -0.1 dBFS.
  [PASS] speaker_limiter: The configured limiter of -4 dBFS is not above the designed ceiling of -2.02 dBFS (thermal).
  [PASS] speaker_audit: The audit of the design passes.
  [PASS] subwoofer_limiter: The configured limiter of -4 dBFS is not above the designed ceiling of -3.26 dBFS (thermal).
  [PASS] subwoofer_audit: The audit of the design passes.

Recommendations:
  - The ceiling is 3.01 dB below the thermal limit, more than the safety margin of 2 dB: driven far above it, a clamping limiter makes a square wave, which heats that much more than a sine.
  - Put the limiter last on the channel, after the high-pass filters, and test at a low level first.

Verdict: PASS
Nothing was played, written or applied.
exit status 0
```

The subwoofer has the lower ceiling, -3.26 dBFS, so it decides for all outputs. Take the pad away with `--analog-pad-db 0`, and the overdrive is
9.12 dB and the ceiling -13.26 dBFS: a `FAIL`, whatever the limiter is.

### Studio interface and active monitors

```sh
python3 examples/gain-staging/audit_gain_chain.py --preset active-studio-monitors; echo "exit status $?"
```

```text
Gain Chain Audit: active-studio-monitors
Studio interface, +16 dBu, into active 8 inch monitors, input trim at -10 dB

  DAC at 0 dBFS       4.887 Vrms (+16.00 dBu)
  At the amplifier    1.546 Vrms (+6.00 dBu), digital trim 0 dB, analog pad -10 dB
  Amplifier input     1.400 Vrms (+5.14 dBu) for full power, gain 26 dB
  Overdrive           +0.86 dB, clips from -0.86 dBFS up
  Hiss                -9.8 dB SPL at 1.2 m, inaudible
  Speaker             woofer, ported, 100 W RMS into 8 ohm
    designed ceiling  -3.77 dBFS (thermal); thermal -3.77, peak 0.00, amplifier -2.86
    high-pass         subsonic_hpf 35 Hz
  Configured limiter  -4 dBFS

Checks:
  [WARN] overdrive: The DAC overdrives the amplifier input by 0.86 dB, within the 6 dB that count as mild.
  [PASS] hiss: The DAC noise is -9.8 dB SPL at the listener: inaudible.
  [WARN] gain_staging_audit: The audit refuses the overdrive of the amplifier input, and nothing else.
  [PASS] limiter_bounds: The configured limiter of -4 dBFS is within -12 to -0.1 dBFS.
  [PASS] speaker_limiter: The configured limiter of -4 dBFS is not above the designed ceiling of -3.77 dBFS (thermal).
  [PASS] speaker_audit: The audit of the design passes.

Warnings:
  - The DAC overdrives the amplifier input by 0.86 dB: it clips from -0.86 dBFS up.

Recommendations:
  - Set the analog pad to -10.86 dB. This also lowers the hiss.
  - Or, without changing the pad, set the digital trim to -0.86 dB and the limiter ceiling to -4.00 dBFS. The hiss stays the same.
  - The ceiling is 3.01 dB below the thermal limit, more than the safety margin of 2 dB: driven far above it, a clamping limiter makes a square wave, which heats that much more than a sine.
  - Put the limiter last on the channel, after the high-pass filters, and test at a low level first.

Verdict: WARN
Nothing was played, written or applied.
exit status 0
```

A small overdrive like this only matters at the very top. With 1 dB more on the input trim, `--analog-pad-db -11`, it is a `PASS`.

### Hot output, sensitive input: do not do this

```sh
python3 examples/gain-staging/audit_gain_chain.py --preset overdriven-clip-risk; echo "exit status $?"
```

```text
Gain Chain Audit: overdriven-clip-risk
UNSAFE example: +16 dBu into a sensitive amplifier input, without a pad

  DAC at 0 dBFS       4.887 Vrms (+16.00 dBu)
  At the amplifier    4.887 Vrms (+16.00 dBu), digital trim 0 dB, analog pad 0 dB
  Amplifier input     0.775 Vrms (+0.00 dBu) for full power, gain 32 dB
  Overdrive           +16.00 dB, clips from -16.00 dBFS up
  Hiss                -3.2 dB SPL at 2.5 m, inaudible
  Speaker             fullrange, ported, 60 W RMS into 8 ohm
    designed ceiling  -21.98 dBFS (thermal); thermal -21.98, peak -13.98, amplifier -18.00
    high-pass         subsonic_hpf 40 Hz
  Configured limiter  -0.1 dBFS

Checks:
  [FAIL] overdrive: The DAC overdrives the amplifier input by 16.00 dB, more than the 6 dB that count as mild.
  [PASS] hiss: The DAC noise is -3.2 dB SPL at the listener: inaudible.
  [WARN] gain_staging_audit: The audit refuses the overdrive of the amplifier input, and nothing else.
  [PASS] limiter_bounds: The configured limiter of -0.1 dBFS is within -12 to -0.1 dBFS.
  [FAIL] speaker_limiter: The configured limiter of -0.1 dBFS is above the designed ceiling of -21.98 dBFS (thermal).
  [FAIL] speaker_design: The designed ceiling of -21.98 dBFS is below the -12 dBFS that the audio worker accepts.
  [PASS] speaker_audit: The audit of the design passes.

Warnings:
  - The DAC overdrives the amplifier input by 16.00 dB: it clips from -16.00 dBFS up.
  - The ceiling of -21.98 dBFS is far down, and below the -12 dBFS that the audio worker accepts: too much gain follows the limiter.

Recommendations:
  - Lower the level after the limiter by at least 9.98 dB, with an analog pad or less amplifier gain, and audit again: no accepted limiter setting is low enough now.
  - Use the analog pad and not the digital trim: the limiter that goes with that trim is below -12 dBFS, which the audio worker does not accept.
  - Set the analog pad to -16.00 dB. This also lowers the hiss.
  - Or, without changing the pad, set the digital trim to -16.00 dB and the limiter ceiling to -16.00 dBFS. The hiss stays the same.
  - Set the limiter ceiling to -1 dBFS or less.
  - Use less amplifier gain or an analog pad, then design again; that also lowers the hiss.
  - The ceiling is 3.01 dB below the thermal limit, more than the safety margin of 2 dB: driven far above it, a clamping limiter makes a square wave, which heats that much more than a sine.
  - Put the limiter last on the channel, after the high-pass filters, and test at a low level first.

Verdict: FAIL
Nothing was played, written or applied.
exit status 1
```

Now the same system with a pad of about 16 dB and a lower limiter:

```sh
python3 examples/gain-staging/audit_gain_chain.py --preset overdriven-clip-risk --analog-pad-db -16.01 --limiter-dbfs -8; echo "exit status $?"
```

```text
Gain Chain Audit: overdriven-clip-risk
UNSAFE example: +16 dBu into a sensitive amplifier input, without a pad

  DAC at 0 dBFS       4.887 Vrms (+16.00 dBu)
  At the amplifier    0.774 Vrms (-0.01 dBu), digital trim 0 dB, analog pad -16.01 dB
  Amplifier input     0.775 Vrms (+0.00 dBu) for full power, gain 32 dB
  Overdrive           -0.01 dB, no clipping
  Hiss                -19.2 dB SPL at 2.5 m, inaudible
  Speaker             fullrange, ported, 60 W RMS into 8 ohm
    designed ceiling  -5.97 dBFS (thermal); thermal -5.97, peak 0.00, amplifier -1.99
    high-pass         subsonic_hpf 40 Hz
  Configured limiter  -8 dBFS

Checks:
  [PASS] overdrive: The DAC stays 0.01 dB below clipping of the amplifier input.
  [PASS] hiss: The DAC noise is -19.2 dB SPL at the listener: inaudible.
  [PASS] gain_staging_audit: The audit passes.
  [PASS] limiter_bounds: The configured limiter of -8 dBFS is within -12 to -0.1 dBFS.
  [PASS] speaker_limiter: The configured limiter of -8 dBFS is not above the designed ceiling of -5.97 dBFS (thermal).
  [PASS] speaker_audit: The audit of the design passes.

Recommendations:
  - The ceiling is 3.01 dB below the thermal limit, more than the safety margin of 2 dB: driven far above it, a clamping limiter makes a square wave, which heats that much more than a sine.
  - Put the limiter last on the channel, after the high-pass filters, and test at a low level first.

Verdict: PASS
Nothing was played, written or applied.
exit status 0
```

A digital trim of the same size does **not** repair it. The clipping is gone, but the hiss is as loud as before, and the driver is still
unprotected:

```sh
python3 examples/gain-staging/audit_gain_chain.py --preset overdriven-clip-risk --digital-trim-db -16.01 --limiter-dbfs -8 | grep -E 'Hiss|\[|Verdict'; echo "exit status ${PIPESTATUS[0]}"
```

```text
  Hiss                -3.2 dB SPL at 2.5 m, inaudible
  [PASS] overdrive: The DAC stays 0.01 dB below clipping of the amplifier input.
  [PASS] hiss: The DAC noise is -3.2 dB SPL at the listener: inaudible.
  [PASS] gain_staging_audit: The audit passes.
  [PASS] limiter_bounds: The configured limiter of -8 dBFS is within -12 to -0.1 dBFS.
  [FAIL] speaker_limiter: The configured limiter of -8 dBFS is above the designed ceiling of -21.98 dBFS (thermal).
  [FAIL] speaker_design: The designed ceiling of -21.98 dBFS is below the -12 dBFS that the audio worker accepts.
  [PASS] speaker_audit: The audit of the design passes.
Verdict: FAIL
exit status 1
```

### JSON for programs

`--json` prints everything. This excerpt is **shortened** to the first 8 lines by `sed`; the whole output is one JSON object:

```sh
python3 examples/gain-staging/audit_gain_chain.py --preset overdriven-clip-risk --json | sed -n '1,8p'
```

```text
{
  "schema_version": 1,
  "preset": "overdriven-clip-risk",
  "description": "UNSAFE example: +16 dBu into a sensitive amplifier input, without a pad",
  "applied": false,
  "verdict": "FAIL",
  "exit_code": 1,
  "overrides": {},
```

`inputs`, `gain_staging`, `limiter`, `audits`, `findings` and `recommendations` follow. `exit_code` is also the exit status of the script,
unless a pipe hides it.

### If an option cannot be used

```sh
python3 examples/gain-staging/audit_gain_chain.py --limiter-dbfs 1; echo "exit status $?"
```

```text
error: --limiter-dbfs: must be a number from -200 to 0 dBFS
exit status 2
```

A limiter above 0 dBFS would be a boost, so it is refused and not judged. Values from -200 to 0 are judged, and only -12 to -0.1 can pass.

## All options

`--help` prints this list too. Start from the nearest preset and give what is different.

| Options | Meaning |
|---|---|
| `--preset`, `--list-presets`, `--json`, `--help` | The system to start from; list the presets; JSON instead of text; the help (also `-h`) |
| **DAC and limiter** | |
| `--dac-preset` | Class of the DAC, from the [DAC presets](../gain-staging.md#dac-presets) |
| `--dac-vrms` | Output at 0 dBFS in Vrms. Wins over the class |
| `--dac-dynamic-range-db` | For the hiss. By default that of the class |
| `--digital-trim-db`, `--analog-pad-db` | Cuts before the limiter and after the DAC, at most 0. An amplifier knob at -6 dB is `--analog-pad-db -6` |
| `--limiter-dbfs` | The ceiling that is configured |
| **Amplifier** | |
| `--amp-sensitivity-vrms`, `--amp-gain-db` | Input for the rated power, and voltage gain, **both with the knob fully open** |
| **Speaker** | |
| `--driver-preset` | Class of the speaker, from the [driver presets](../limiter-advisor.md#driver-presets) |
| `--driver-type`, `--speaker-rms-w`, `--speaker-impedance-ohm`, `--speaker-sensitivity-db` | Type, continuous rating, nominal impedance, and dB SPL at 1 W and 1 m |
| `--enclosure`, `--port-tuning-hz` | The box, and its tuning if it is ported |
| `--subsonic-hpf-hz`, `--tweeter-hpf-hz` | High-pass filters in use. A tweeter needs one of at least 800 Hz |
| `--crest-factor-db`, `--safety-margin-db` | By default typical for the type, and 2 dB |
| `--distance-m` | From the speaker to the nearest listener |
| **Subwoofer**, only for a preset that has one | |
| `--sub-rms-w`, `--sub-impedance-ohm` | Continuous rating and nominal impedance |

- **Do not count the knob twice.** Lower `--analog-pad-db`, or change the sensitivity and gain, but not both.
- **The headroom of the stack is not in the presets.** You can add its 6 dB as `--digital-trim-db -6`. That lowers the overdrive, but
  not the limiter ceiling that you need. Without it, the check is stricter.
- **Another box drops the subsonic high-pass of the preset.** If the new one is ported and you state none, the plan adds one and you get a
  `WARN`: make sure that your system really has it.

## The advisors behind it

The two advisors also have commands of their own, with more options. They are read-only too:

| Command | What it does |
|---|---|
| `garage-audio gain-staging analyze`, `matrix`, `audit` | DAC and amplifier; which channel plays what; check a plan. [Docs](../gain-staging.md) |
| `garage-audio limiter design`, `simulate`, `audit` | Ceiling and high-pass for one driver; what one level does to it; check a plan. [Docs](../limiter-advisor.md) |

```sh
garage-audio limiter design --driver-preset bookshelf_6in --amp-power 50 --amp-gain-db 20 --subsonic-hpf-hz 40
```

```text
Limiter plan for a fullrange, ported (bookshelf_6in). Nothing was applied.
  Driver           60 W into 8 ohm: at most 21.91 Vrms, peaks of 69.28 V
  Amplifier        20.00 Vrms (50 W), gain 20.0 dB
  0 dBFS           2.000 Vrms from the DAC, 20.00 Vrms at the driver before the amplifier clips
  Limiter ceiling  -2.22 dBFS, set by the thermal limit with a margin of 3.01 dB
  RMS, peak        -2.22 dBFS, 0.00 dBFS
  High-pass        40 Hz, 24 dB/octave (subsonic_hpf, required)
  Timing           lookahead 3 ms, attack 5 ms, release 250 ms, if the limiter has such controls
Recommended:
  - The ceiling is 3.01 dB below the thermal limit, more than the safety margin of 2 dB: driven far above it, a clamping limiter makes a square wave, which heats that much more than a sine.
  - Put the limiter last on the channel, after the high-pass filters, and test at a low level first.
Safety audit: passed
Cuts only: the limiter stays on with a ceiling of at most 0 dBFS, a ported box needs a subsonic high-pass and a tweeter one of at least 800 Hz.
```

This is the ceiling of the default preset above, from the data of the amplifier.

### From Python

| Function | What it does |
|---|---|
| `gain_staging.analyze_gain_staging(...)` | Overdrive, clip point, hiss and advice |
| `gain_staging.audit_gain_staging_plan(plan)` | Checks an analysis. Never raises, and refuses **any** overdrive |
| `gain_staging.vrms_to_dbu(vrms)`, `gain_staging.dbu_to_vrms(dbu)` | Convert levels |
| `gain_staging.DAC_PRESETS` | The classes of DACs, with `max_vrms` and `dynamic_range_db` |
| `limiter_advisor.design_limiter_plan(...)` | Limiter ceiling and high-pass filters for one driver |
| `limiter_advisor.simulate_protection_margin(plan, ...)` | Heat and peaks at one level, behind the limiter |
| `limiter_advisor.audit_limiter_plan(plan, digital_drive_dbfs=None)` | Checks a plan. Never raises |

The two long signatures:

```python
analyze_gain_staging(dac_preset=None, dac_max_vrms=None, dac_max_dbu=None, dac_dynamic_range_db=None,
                     digital_trim_db=0.0, limiter_ceiling_db=-1.0, analog_pad_db=0.0,
                     amp_input_sensitivity_vrms=1.4, amp_gain_db=26.0, speaker_sensitivity_db_1w1m=88.0,
                     speaker_impedance_ohm=8.0, distance_m=2.5)

design_limiter_plan(driver_type=None, rms_power_w=None, impedance_ohms=None, *, driver_preset=None,
                    sensitivity_db=None, enclosure=None, ported_tuning_hz=None, amp_power_w=None, amp_gain_db=None,
                    amp_max_vrms=None, dac_preset=None, dac_max_vrms=None, crest_factor_db=None,
                    safety_margin_db=2.0, tweeter_hpf_hz=None, subsonic_hpf_hz=None)
```

`simulate_protection_margin` takes a plan or the arguments of `design_limiter_plan`, and either `digital_drive_dbfs` or `target_spl_db` with
`distance_m`. An example that you can run:

```sh
python3 - <<'PY'
from garage_audio import gain_staging, limiter_advisor

print(f"+16 dBu is {gain_staging.dbu_to_vrms(16):.3f} Vrms, and 2 Vrms are {gain_staging.vrms_to_dbu(2):+.2f} dBu")
analysis = gain_staging.analyze_gain_staging('consumer_2vrms', amp_input_sensitivity_vrms=1.0)
print('Overdrive:', analysis['amp_interface']['overdrive_db'], 'dB')
print('Audit of the analysis:', gain_staging.audit_gain_staging_plan(analysis)['ok'])

plan = limiter_advisor.design_limiter_plan(driver_preset='bookshelf_6in', dac_max_vrms=2, amp_gain_db=20,
                                           amp_max_vrms=20, subsonic_hpf_hz=40)
print('Ceiling:', plan['limiter']['clip_limit'], 'dBFS, set by', plan['limiter']['binding_limit'])
print('Audit of the plan:', limiter_advisor.audit_limiter_plan(plan, digital_drive_dbfs=0)['ok'])
result = limiter_advisor.simulate_protection_margin(plan, digital_drive_dbfs=0)
print(f"At 0 dBFS: {result['thermal']['power_w']:.1f} of {result['thermal']['rated_power_w']:g} W")
PY
```

```text
+16 dBu is 4.887 Vrms, and 2 Vrms are +8.24 dBu
Overdrive: 6.0206 dB
Audit of the analysis: False
Ceiling: -2.22 dBFS, set by thermal
Audit of the plan: True
At 0 dBFS: 38.8 of 60 W
```

## What this does not cover

- **Excursion is not calculated.** A cone can hit its limit well below the thermal rating, most of all in the bass.
- **The numbers are those of the data sheets.** Real impedance varies with frequency, and ratings are measured in different ways.
- **The limiter does not stop everything.** Not a thump of the DAC, not a knob that is turned up after the check, and not another source on the
  same amplifier.
- **Active speakers** often have a limiter and amplifiers of their own, and seldom state their gain. The preset only shows the method: follow
  the manual of the maker.
- **Your ears are not protected.** A chain that passes can still be far too loud.

More: [limitations of the gain staging planner](../gain-staging.md#limitations) and
[of the limiter advisor](../limiter-advisor.md#limitations), [amplifier matching](../amp-matching.md) for power and load, and
[wiring and pre-power-on safety](hardware-wiring-and-safety.md).

## Run the tests

```sh
python3 -m unittest examples/gain-staging/test_gain_chain.py -v
```
