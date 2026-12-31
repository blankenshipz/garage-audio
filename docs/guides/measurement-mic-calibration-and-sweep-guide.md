# Measurement microphone calibration and sweep commissioning guide

The microphone is out of its box, the interface blinks, and the next step is a sweep through speakers you just wired. Three things can spoil it: a
calibration file that does not fit the microphone, a garage that is too noisy, and a level that is too high for a tweeter. This guide goes through
them in order, with a small script that checks your plan and your calibration file **before anything plays**.

> **The one rule: a measurement sweep never goes above -12 dBFS, and a direct channel-identify signal never above -20 dBFS.** No option, preset
> or approval raises these ceilings. Too much noise? Make the garage quieter, move the microphone closer or sweep for longer. Do not play louder.

> **Status:** the presets and their calibration files are **made-up, illustrative examples**, and every figure is **calculated**. **Nothing on this
> page was measured with a real microphone or played on speakers.** A `PASS` with a preset says nothing about your microphone or garage.

| You want to | Go to |
|---|---|
| Stay safe during the first sweep | [Safety first](#safety-first) |
| Get a first answer | [Quick start](#quick-start) |
| Set up a USB or an XLR microphone | [Commissioning workflows](#commissioning-workflows) |
| Know what is in a calibration file, and what is checked | [The calibration file](#the-calibration-file) |
| Choose the 0° or the 90° file | [0° or 90°](#0-or-90) |
| Quiet the garage | [Quiet the garage first](#quiet-the-garage-first) |
| Match 44.1 and 48 kHz | [Sample rates and clocks](#sample-rates-and-clocks) |
| Know when to use +48 V | [Phantom power](#phantom-power) |
| Understand the ceilings | [Why the ceilings are hard](#why-the-ceilings-are-hard) |
| Check your own file and values | [Check your own setup](#check-your-own-setup) |
| Look up a preset, an option or an exit code | [Reference](#reference) |
| Know what a `PASS` leaves out | [Verification limits](#verification-limits) |

| File | What it is |
|---|---|
| [`verify_mic_calibration.py`](../../examples/mic-calibration/verify_mic_calibration.py) | The verifier. Standard library only, no network, opens no audio device, writes nothing |
| [`test_mic_calibration.py`](../../examples/mic-calibration/test_mic_calibration.py) | Its tests |

### How this differs from the sweep QA guide

[Measurement microphone and sweep QA](measurement-mic-and-sweep-qa.md) covers the whole measurement: the stand, the placement, the plan **and the
recording afterwards**. This page is for the step before it:

| | This guide | [Sweep QA guide](measurement-mic-and-sweep-qa.md) |
|---|---|---|
| Question | Are microphone, file, rates, phantom power and levels right for a first sweep? | Is the plan good, and can I trust the recording? |
| Script | `verify_mic_calibration.py` | [`check_sweep_readiness.py`](../../examples/measurement-qa/check_sweep_readiness.py) |
| Only here | Identify ceiling, +48 V, rates of microphone and DAC, how the microphone points | Clipping, recorded SNR, drift, jitter, distortion, noise per octave band |

Run this one when you set up or change the hardware, and the other one for each measurement.

## Safety first

- **Amplifier down, then up.** Start every session with the amplifier at minimum and the sweep far below the ceiling. A ceiling is not a target.
- **dBFS is not loudness.** The same -12 dBFS can be a whisper or painful: the gain of your amplifier decides.
- **Protect your ears**, warn everybody, and keep children and pets out. Keep a hand near the power switch of the amplifier.
- **Identify every output before you sweep.** A cable in the wrong socket sends bass to a tweeter. The
  [commissioning runbook](commissioning-runbook.md#3-amplifier-gain-and-channel-identification) has the order.
- **Stop at once** if a driver rattles, scrapes or smells.
- **Switch phantom power only with the input gain and the amplifier down**, because it can thump.
- **Do not switch off what has to run**: ventilation while an engine or a fuel heater runs, or a freezer that you may forget.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root, in Bash. Where a command ends in `sed`, the output below it is an
excerpt; every line shown is as printed. `${PIPESTATUS[0]}` is then the exit status of the verifier and not that of `sed`.

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --list-presets; echo "exit status: $?"
```

```text
PASS  umik1-room-sweep             USB microphone of the UMIK-1 kind points at the ceiling with its 90deg
                                   file; quiet garage (default)
PASS  ecm8000-xlr-phantom          XLR microphone of the ECM8000 kind with +48 V points at one speaker; the
                                   file has a phase column
WARN  box-fan-short-sweep          a box fan stays on during a short sweep: the signal-to-noise ratio is thin
WARN  rate-mismatch-44k1-48k       the USB microphone records at 44.1 kHz while the DAC plays at 48 kHz
WARN  zero-degree-file-room-sweep  the microphone points at the ceiling, but the 0deg file is loaded
FAIL  sweep-above-ceiling          a sweep at -6 dBFS, above the hard ceiling: a deliberate FAIL
FAIL  identify-above-ceiling       the channel-identify signal is safe for a sweep but above its own, lower
                                   ceiling
FAIL  emm6-missing-phantom         XLR microphone of the EMM-6 kind on an interface with +48 V switched off
FAIL  air-compressor-running       the air compressor starts during the sweep and buries it
FAIL  truncated-cal-file           an interrupted download: the calibration file ends in the middle of a row

The presets are illustrative, made-up example values, not measurements. Replace them with your own.
exit status: 0
```

Without options, the script checks the preset `umik1-room-sweep`. This is the whole output:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py; echo "exit status: $?"
```

```text
Measurement microphone check
Preset: umik1-room-sweep (USB microphone of the UMIK-1 kind points at the ceiling with its 90deg file; quiet
        garage)

  Sweep level      -18.0 dBFS (ceiling -12.0 dBFS)
  Identify level   -26.0 dBFS (ceiling -20.0 dBFS)
  Sweep            262144 samples (5.46 s), averages: 1
  Noise and sweep  40.5 dB SPL ambient, 78 dB SPL sweep at the microphone (both A-weighted)
  SNR              37.5 dB, effective 44.9 dB (warning below 25, target 35)
  Microphone       usb, +48 V off, points 90deg, for room_omni
  Sample rates     microphone 48000 Hz, DAC 48000 Hz
  Calibration      made-up example: 31 points, 20 to 20000 Hz

Hard safety ceilings:
  PASS  measurement_ceiling: The measurement level of -18.0 dBFS is within the hard ceiling of -12 dBFS for
        the mode measurement.
  PASS  identify_ceiling: The identify level of -26.0 dBFS is within the hard ceiling of -20 dBFS for the mode
        identify.

Noise at the microphone:
  PASS  ambient_noise: The sweep is 37.5 dB above the ambient noise at the microphone.
  PASS  effective_snr: The effective SNR is 44.9 dB.

Rates and phantom power:
  PASS  supported_rates: The sweep advisor supports both rates.
  PASS  rate_match: The microphone and the DAC both run at 48000 Hz. A USB microphone still has its own clock:
        good for levels, not for exact timing.
  PASS  phantom_power: Not applicable: a USB microphone is powered over USB.

Orientation:
  PASS  orientation_use: The microphone points 90deg; the measurement type room_omni needs 90deg.
  PASS  orientation_file: The calibration is for 90deg (from the header) and the microphone points that way.

Calibration file:
  PASS  cal_import: The strict importer accepts 31 points.
  PASS  cal_format: Every row is numeric.
  PASS  cal_row_count: 31 calibration points.
  PASS  cal_monotonic: Frequencies rise strictly.
  PASS  cal_coverage_low: Lowest frequency is 20 Hz.
  PASS  cal_coverage_high: Highest frequency is 20000 Hz.
  PASS  cal_correction_size: Largest offset is 2.5 dB.
  PASS  cal_correction_steps: Largest step between neighbouring points is 0.92 dB.
  PASS  cal_sens_factor: Sens Factor is -1.35 dB.
  PASS  spl_offset: No offset of an SPL calibrator is given, so there is nothing to judge.

Audit of the advisor results:
  PASS  advisor_audit: Every result of the sweep advisor agrees with its inputs.

Notes:
  - The calibration is a made-up example. Check the file of your own microphone with --cal-file.
  - The presets are illustrative, made-up example values, not measurements. Replace them with your own.

Safety: Read-only: nothing was changed and no sound was played. This judges stated values only. Start a sweep
        quietly, stay at or below the ceiling, protect your hearing, and stop at once if a driver sounds
        distressed.

Overall: PASS
exit status: 0
```

Read it from the bottom: the worst check is the overall status, and every check that is no `PASS` has a `Fix` line. The notes say what was assumed.

## Commissioning workflows

First find out what you have. Both kinds need to be **omnidirectional measurement microphones**, not vocal microphones:

| | USB, of the UMIK-1 or UMIK-2 kind | XLR, of the ECM8000 or EMM-6 kind |
|---|---|---|
| Connects to | The computer | A microphone input of a multichannel USB interface, for example of the UMC1820 class |
| Power | From USB | **+48 V phantom power** from the interface |
| Clock | Its own | That of the interface. If the interface is also the DAC, there is one clock |
| Calibration | Usually files for its serial number, for 0° and for 90° | Differs: an individual file, a generic one for the model, or none. Often for 0° only |
| Gain | In the device or the operating system | The input knob. Do not touch it between sweeps |
| Options | `--mic-type usb --no-phantom-48v` | `--mic-type xlr --phantom-48v` |

**The iMM-6 is neither.** It is a small measurement microphone with a 3.5 mm headset plug, for phones and tablets. Its calibration file has the
same format, so `--cal-file` reads it. But it runs on the low bias voltage of a headset jack: **do not put +48 V on it through a passive adapter.** On
an interface it needs an adapter made to turn phantom power into that voltage. The script knows only `usb` and `xlr` and cannot judge this
connection.

### USB microphone, whole room

1. **Download both files for the serial number printed on the microphone**, and keep the originals.
2. **Point the capsule straight up** and use the 90° file.
3. **Set the DAC to the rate of the microphone.** A UMIK-1 runs at 48 kHz only, a UMIK-2 has several rates.
4. **Turn off** automatic gain, noise suppression and every effect on the recording input.
5. **Quiet the garage and measure the noise** at the microphone, in dBA.
6. **Run the verifier** with your file and your values: [Check your own setup](#check-your-own-setup).
7. **Identify each output** at -20 dBFS or less, then play a quiet test sweep, then the real one.

### XLR microphone, one speaker

1. **Input gain at minimum, amplifier down.** Switch **direct monitoring** off, because it can send the microphone to the speakers.
2. **Connect the microphone, then switch +48 V on**, only for its input. If one switch feeds several inputs, look at what else is connected, and
   unplug a loopback cable first.
3. **Point the capsule at the speaker**, on its axis, and use the 0° file.
4. **Raise the input gain** during a quiet test sweep until the recording peaks at about -20 to -10 dBFS. Then leave it alone. This is the level of
   the *recording*; the playback level stays below its ceiling.
5. Go on with steps 5 to 7 above.

This preset is such a setup. Its file has a phase column, and no Sens Factor:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset ecm8000-xlr-phantom; echo "exit status: $?"
```

```text
Measurement microphone check
Preset: ecm8000-xlr-phantom (XLR microphone of the ECM8000 kind with +48 V points at one speaker; the file has
        a phase column)

  Sweep level      -18.0 dBFS (ceiling -12.0 dBFS)
  Identify level   -26.0 dBFS (ceiling -20.0 dBFS)
  Sweep            262144 samples (5.46 s), averages: 1
  Noise and sweep  40.5 dB SPL ambient, 78 dB SPL sweep at the microphone (both A-weighted)
  SNR              37.5 dB, effective 44.9 dB (warning below 25, target 35)
  Microphone       xlr, +48 V on, points 0deg, for on_axis_speaker
  Sample rates     microphone 48000 Hz, DAC 48000 Hz
  Calibration      made-up example: 31 points, 20 to 20000 Hz

Hard safety ceilings:
  PASS  measurement_ceiling: The measurement level of -18.0 dBFS is within the hard ceiling of -12 dBFS for
        the mode measurement.
  PASS  identify_ceiling: The identify level of -26.0 dBFS is within the hard ceiling of -20 dBFS for the mode
        identify.

Noise at the microphone:
  PASS  ambient_noise: The sweep is 37.5 dB above the ambient noise at the microphone.
  PASS  effective_snr: The effective SNR is 44.9 dB.

Rates and phantom power:
  PASS  supported_rates: The sweep advisor supports both rates.
  PASS  rate_match: The microphone and the DAC both run at 48000 Hz.
  PASS  phantom_power: Phantom power of +48 V is on for the XLR microphone.

Orientation:
  PASS  orientation_use: The microphone points 0deg; the measurement type on_axis_speaker needs 0deg.
  PASS  orientation_file: The calibration is for 0deg (from the header) and the microphone points that way.

Calibration file:
  PASS  cal_import: The strict importer accepts 31 points.
  PASS  cal_format: Every row is numeric.
  PASS  cal_row_count: 31 calibration points.
  PASS  cal_monotonic: Frequencies rise strictly.
  PASS  cal_coverage_low: Lowest frequency is 20 Hz.
  PASS  cal_coverage_high: Highest frequency is 20000 Hz.
  PASS  cal_correction_size: Largest offset is 1.5 dB.
  PASS  cal_correction_steps: Largest step between neighbouring points is 0.55 dB.
  PASS  cal_sens_factor: There is no Sens Factor header, so there is nothing to judge.
  PASS  spl_offset: No offset of an SPL calibrator is given, so there is nothing to judge.

Audit of the advisor results:
  PASS  advisor_audit: Every result of the sweep advisor agrees with its inputs.

Notes:
  - The calibration is a made-up example. Check the file of your own microphone with --cal-file.
  - The presets are illustrative, made-up example values, not measurements. Replace them with your own.

Safety: Read-only: nothing was changed and no sound was played. This judges stated values only. Start a sweep
        quietly, stay at or below the ceiling, protect your hearing, and stop at once if a driver sounds
        distressed.

Overall: PASS
exit status: 0
```

Garage Audio itself plays and records through its [measurement tools](../ops-mcp-measurement.md). The order there is `measure_noise_check`,
`measure_level_check` and only then `measure_sweep`; see the [runbook](commissioning-runbook.md#4-microphone-check-and-first-sweep).

## The calibration file

A `.cal` or `.txt` file is plain text. It lists how far the microphone deviates at each frequency, and the measurement program takes that out again.
This is a short, **made-up** one:

```text
"Sens Factor =-0.90dB, SERNO: 0000000"
* Freq(Hz)  dB  phase(deg)
20.0     -0.80   0.0
1000.0    0.00  -1.0
20000.0   2.50  -20.0
```

| Part | Rule |
|---|---|
| Comments | Lines that start with `*` `#` `;` `//` `"` or `!`. The orientation and the Sens Factor are read from them |
| `Sens Factor =...dB` | The sensitivity of this microphone relative to its nominal value. It matters for absolute dB SPL, **not** for the shape of the curve. Many XLR files have none, and that is a `PASS` |
| Column 1 | Frequency in Hz, rising from row to row |
| Column 2 | Deviation in dB |
| Column 3 | Phase in degrees, optional. It is recognised but not judged |
| Separator | White space or a comma |
| Numbers | **Decimal points only.** A file with decimal commas (`20,5`) or semicolons between the columns is a `FAIL` |

Files of different makers look different and still follow these rules: a UMIK file starts with the quoted Sens Factor line, an EMM-6 file can start with a line like
`*1000Hz -37.6`, which is a comment and not a row, and others have a line with column names.

### What the verifier checks

| Check | `WARN` | `FAIL` |
|---|---|---|
| `cal_import` | | The strict importer of Garage Audio refuses the file |
| `cal_format` | | Unreadable, not plain text, larger than 262144 bytes, more than 10000 points, or a row that is not frequency, dB and optional phase |
| `cal_row_count` | Below 20 points | Below 10 points |
| `cal_monotonic` | | A frequency is not above the one before it, or not above 0 and at most 96000 Hz |
| `cal_coverage_low` | First point above 20 Hz | First point above 25 Hz |
| `cal_coverage_high` | Last point below 20000 Hz | Last point below 18000 Hz |
| `cal_correction_size` | A correction beyond 15 dB either way | Beyond 20 dB |
| `cal_correction_steps` | More than 3 dB between neighbouring points | More than 6 dB: a spike or a damaged row |
| `cal_sens_factor` | Beyond 15 dB either way | The value cannot be read |
| `spl_offset` | `--sens-offset` beyond 20 dB either way | |
| `orientation_file` | For another direction than the microphone points, or not stated | |

A value exactly on a limit is still on the better side. The checks come from [`garage_audio.calibration`](../../garage_audio/calibration.py),
[`garage_audio.measurement_qa`](../measurement-qa.md#checks) and [`garage_audio.sweep_advisor`](../sweep-advisor.md#calibration-rules). Where two judge
the same thing, the stricter answer counts.

`--sens-offset` is the correction in dB that you found with an SPL calibrator (94 or 114 dB). More than 20 dB usually means a wrong gain, the wrong
calibrator level or a capsule that does not sit tight. It is not the Sens Factor, and without a calibrator you leave it out.

### An interrupted download

The last row of this file is cut in the middle:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset truncated-cal-file \
  | sed -n '/^  Calibration/p; /^Calibration file/,/^$/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  Calibration      made-up example: 17 points, 20 to 796.214 Hz
Calibration file:
  FAIL  cal_import: The strict importer refuses the file: expected frequency, dB, optional phase (line 20).
        Fix: Download the calibration file for the serial number of this microphone again. Do not repair it by
        hand.
  FAIL  cal_format: 1 malformed or non-finite rows (line 20). line 20: must be two numbers, a frequency and a
        correction.
        Fix: Download the calibration file for the serial number of this microphone again. Do not repair it by
        hand.
  WARN  cal_row_count: 17 calibration points.
        Fix: Download the calibration file for the serial number of this microphone again. Do not repair it by
        hand.
  PASS  cal_monotonic: Frequencies rise strictly.
  PASS  cal_coverage_low: Lowest frequency is 20 Hz.
  FAIL  cal_coverage_high: Highest frequency is 796.214 Hz.
        Fix: Use a file that goes up to 20 kHz; do not correct treble above its end.
  PASS  cal_correction_size: Largest offset is 0.8 dB.
  PASS  cal_correction_steps: Largest step between neighbouring points is 0.16 dB.
  PASS  cal_sens_factor: Sens Factor is -1.35 dB.
  PASS  spl_offset: No offset of an SPL calibrator is given, so there is nothing to judge.

Overall: FAIL
exit status: 1
```

**Do not repair a file by hand.** Deleting the broken row would silence `cal_format`, but the treble would still be missing. Download it again.

## 0° or 90°

A measurement microphone hears treble differently from the front and from the side. **The file has to match the direction in which the capsule
points**, relative to the speaker:

```text
   0deg: on axis                          90deg: room

                                               O   capsule points at the ceiling
   [speaker] ))))    O======  mic              |
                     ^                         |   mic
                     capsule points            |
                     at the speaker     [speaker] ))))     (((( [speaker]
```

| File | Point the capsule | For | `--orientation` | `--measurement-type` |
|---|---|---|---|---|
| **0°** | Straight **at the speaker** | One speaker on its axis, nearfield | `0deg` | `on_axis_speaker` |
| **90°** | Straight **up at the ceiling** | The whole room, several speakers, sound from every side | `90deg` | `room_omni` |

- **`--orientation` is how the microphone points**, not which file you have. The file states its own direction.
- The direction is read from the comments, such as `90deg`, `90°`, `on axis` or `vertical`. If they do not name one, the **file name** is looked at. If
  both directions are named, it counts as unknown.
- **Rather turn the microphone than swap the label.** With a 0° file only, measure one speaker on its axis, and do not correct the treble of the room
  with it.
- **A mix-up looks plausible.** The bass is right and only the treble is off, so nobody notices, and the EQ corrects an error that exists only in the
  file.

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset zero-degree-file-room-sweep \
  | sed -n '/^Orientation/,/^$/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Orientation:
  PASS  orientation_use: The microphone points 90deg; the measurement type room_omni needs 90deg.
  WARN  orientation_file: The calibration is for 0deg (from the header) and the microphone points 90deg.
        Fix: Use the calibration file for the direction in which the microphone points.

Overall: WARN
exit status: 0
```

## Quiet the garage first

| Source | What it does to a sweep | Before the sweep |
|---|---|---|
| Fridge or freezer | Hum that **cycles**: quiet at the noise check, running at the sweep | Sweep between two cycles. If you unplug it, set an alarm for plugging it in again |
| Air compressor | Buries everything, and **starts by itself** when the pressure drops | Switch it off at the unit, not at the tool. Listen for leaking hoses |
| HVAC or mini-split | Hum and a steady hiss, and moving air at the capsule | Off, and wait until the fan and the outdoor unit have stopped |
| Garage door | Rattles **because of** the sweep, mostly in the bass | Close it fully, and wedge or damp loose panels. Remove everything again before the door moves |
| Box fan, air cleaner, dust collector | Broad noise in the midrange, and wind | Off |

**A rattle is not background noise.** It is silent until the sweep plays, so no noise reading and no check here shows it. Listen during the quiet test
sweep, and see the [vibration advisor](../vibration-advisor.md#rattle-sources).

### Is it quiet enough?

What counts is how far the sweep is above the noise **at the microphone**, plus what length and averages add:

```text
base SNR        = sweep level at the microphone - ambient noise       both in dBA
processing gain = 10 * log10(sweep length in seconds) + 10 * log10(averages)
effective SNR   = base SNR + processing gain
```

| Result | Status |
|---|---|
| Base SNR of 0 dB or less | `ambient_noise` is a **`FAIL`**, whatever length and averages you choose |
| Effective SNR below **25 dB** | `effective_snr` is a **`WARN`** |
| Effective SNR from 25 to below **35 dB** | `PASS`, but the message recommends 35 dB |
| 35 dB or more | `PASS`: the target |

A sweep of 262144 samples at 48 kHz lasts 5.46 s and gains 7.4 dB. Twice the length or twice the averages add 3 dB. Averages count only if the
recordings are averaged in sync; [the sweep QA guide](measurement-mic-and-sweep-qa.md#length-and-averages) explains when that is so.

Measure the noise with a sound level meter at the place of the microphone: slow, A-weighted, for about a minute. The presets use the typical levels of
the [noise floor advisor](../noise-floor-advisor.md#presets): 40.5 dBA for a quiet garage, 59.0 dBA for a box fan and 84.6 dBA for a piston
compressor. Yours can easily differ by 10 dB.

**A fan during a short sweep** is a thin result:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset box-fan-short-sweep \
  | sed -n '/^  SNR/p; /^Noise at/,/^$/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  SNR              19.0 dB, effective 23.4 dB (warning below 25, target 35)
Noise at the microphone:
  PASS  ambient_noise: The sweep is 19.0 dB above the ambient noise at the microphone.
  WARN  effective_snr: The effective SNR is 23.4 dB; at least 35 dB is recommended.
        Fix: Switch off compressors, fans and HVAC, move the microphone closer, or use a longer sweep or more
        averages. Never go above the ceiling to beat noise.

Overall: WARN
exit status: 0
```

Time helps at the same level. Four averages add 6 dB:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset box-fan-short-sweep --averages 4 \
  | sed -n '/^  SNR/p; /^Noise at/,/^$/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  SNR              19.0 dB, effective 29.4 dB (warning below 25, target 35)
Noise at the microphone:
  PASS  ambient_noise: The sweep is 19.0 dB above the ambient noise at the microphone.
  PASS  effective_snr: The effective SNR is 29.4 dB; at least 35 dB is recommended.

Overall: PASS
exit status: 0
```

That is a `PASS`, but switching the fan off is better and free.

**A compressor cannot be averaged away.** The sweep is below the noise:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset air-compressor-running \
  | sed -n '/^  Noise/p; /^  SNR/p; /^Noise at/,/^$/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  Noise and sweep  84.6 dB SPL ambient, 78 dB SPL sweep at the microphone (both A-weighted)
  SNR              -6.6 dB, effective 0.8 dB (warning below 25, target 35)
Noise at the microphone:
  FAIL  ambient_noise: The sweep is -6.6 dB above the ambient noise at the microphone: it would be buried in
        the noise.
        Fix: Switch off compressors, fans and HVAC, move the microphone closer, or use a longer sweep or more
        averages. Never go above the ceiling to beat noise.
  WARN  effective_snr: The effective SNR is 0.8 dB; at least 35 dB is recommended.
        Fix: Switch off compressors, fans and HVAC, move the microphone closer, or use a longer sweep or more
        averages. Never go above the ceiling to beat noise.

Overall: FAIL
exit status: 1
```

The `Fix` text is the same for both checks. For the `FAIL`, only less noise or a shorter distance helps.

**Your own noise reading** goes into `--ambient-db-spl`. With 55 dBA, the default sweep still passes, below the target:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --ambient-db-spl 55 \
  | sed -n '/^Changed/p; /^  SNR/p; /^Noise at/,/^$/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Changed: --ambient-db-spl
  SNR              23.0 dB, effective 30.4 dB (warning below 25, target 35)
Noise at the microphone:
  PASS  ambient_noise: The sweep is 23.0 dB above the ambient noise at the microphone.
  PASS  effective_snr: The effective SNR is 30.4 dB; at least 35 dB is recommended.

Overall: PASS
exit status: 0
```

More about noise: [noise floor and gain structure](noise-floor-and-gain-structure-guide.md).

## Sample rates and clocks

**Use one rate for the microphone and the DAC, and 48 kHz if nothing speaks against it.** The script accepts 44100, 48000 and 96000 Hz. Any other rate
is a `FAIL` of `supported_rates`.

Two different things can go wrong:

- **Different rates.** The recording has to be resampled. If a program instead reads a 44.1 kHz recording as 48 kHz, everything is shifted by 8.8 %: a
  tone of 1000 Hz shows up at 1088 Hz, and all times are too short. This is what `rate_match` warns about.
- **Different clocks.** A USB microphone and a DAC each have a crystal of their own, even if both say 48000 Hz. At a difference of 50 ppm, an example
  value, they are 0.27 ms apart after 5.46 s. That is harmless for levels and EQ, but not for delays and phase. **With equal rates the script says so
  in the text and still gives a `PASS`.**

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset rate-mismatch-44k1-48k \
  | sed -n '/^  Sample/p; /^Rates/,/^$/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  Sample rates     microphone 44100 Hz, DAC 48000 Hz
Rates and phantom power:
  PASS  supported_rates: The sweep advisor supports both rates.
  WARN  rate_match: The microphone runs at 44100 Hz and the DAC at 48000 Hz: the recording has to be
        resampled, or every frequency and time is wrong by that ratio. The two clocks also drift.
        Fix: Set the microphone and the DAC to the same rate.
  PASS  phantom_power: Not applicable: a USB microphone is powered over USB.

Overall: WARN
exit status: 0
```

Set both to 48000 Hz, in the operating system as well as in the measurement program. For timing, use an XLR microphone on the interface that also
plays: input and output then share one clock. The [sample rate and clock sync guide](sample-rate-and-clock-sync-guide.md#two-clocks-periodic-clicks-and-pops)
has the rest.

## Phantom power

| Microphone | +48 V | Otherwise |
|---|---|---|
| XLR, of the ECM8000 or EMM-6 kind | **On** | `FAIL`: there is no usable signal without it |
| USB, of the UMIK-1 kind | Not applicable | `WARN` if you say that it is on |

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset emm6-missing-phantom \
  | sed -n '/^  Microphone/p; /^Rates/,/^$/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  Microphone       xlr, +48 V off, points 0deg, for on_axis_speaker
Rates and phantom power:
  PASS  supported_rates: The sweep advisor supports both rates.
  PASS  rate_match: The microphone and the DAC both run at 48000 Hz.
  FAIL  phantom_power: Phantom power is off: an XLR measurement microphone needs +48 V and gives no usable
        signal without it.
        Fix: Phantom power is for the input of an XLR measurement microphone only: +48 V on for XLR, off for
        USB. Turn the gain and the amplifier down before switching it.

Overall: FAIL
exit status: 1
```

A dead input tempts people to turn everything up. Then somebody finds the +48 V switch, and the sweep is suddenly far too loud in the recording, or a
thump goes through the speakers. **No signal? Look for the switch before you touch a gain.** Never put phantom power on an input with a loopback cable
or on the output of another device.

## Why the ceilings are hard

| Signal | Ceiling | On the ceiling | Above it |
|---|---|---|---|
| Measurement sweep, `--sweep-dbfs` | **-12.0 dBFS** | `PASS` | `FAIL`, exit status 1 |
| Direct channel-identify signal, `--identify-dbfs` | **-20.0 dBFS** | `PASS` | `FAIL`, exit status 1 |

- **A sweep is much harder on a tweeter than music.** Music has only a little energy in the treble. A sweep plays every frequency at full level: from 20 Hz
  to 20 kHz in 5.46 s, about 1.6 s are above 2.5 kHz, and each average repeats it.
- **The numbers are power.** If a full-scale sine drives your amplifier to 100 W, one at -12 dBFS still gives 6.3 W and one at -20 dBFS 1 W. For a small
  tweeter, 6.3 W of steady tone is a lot, and near the speaker it can be harmful to your ears.
- **Identify is stricter because the wiring is not proven yet.** That is the moment when bass can reach a tweeter, or a tweeter plays without its
  high-pass. You only have to hear *which* speaker plays.
- **During commissioning the gains are not known either.** The ceiling limits the digital signal only, so keep the amplifier down as
  well.

**A good SNR, a quiet garage or any other option does not make up for it.** The script compares with the constants of the project and has no option to
change them. Garage Audio enforces the same numbers elsewhere:

| Module | Sweep | Identify |
|---|---|---|
| [`garage_audio/sweep_advisor.py`](../../garage_audio/sweep_advisor.py), which this script uses | `MEASUREMENT_CEILING_DBFS` = -12.0 | `IDENTIFY_CEILING_DBFS` = -20.0 |
| [`garage_audio/audio_measure.py`](../../garage_audio/audio_measure.py), which plays the signals in the device worker | `HARD_CAP_DBFS` = -12.0 | `IDENTIFY_MAX_DBFS` = -20.0 |

Your own configuration can be stricter, never looser. The `measure_sweep` tool stops at -18 dBFS
[by default](../ops-mcp-measurement.md#safety-code-enforced), so it refuses a -15 dBFS sweep that passes here. All limits are in the
[safety invariants](safety-invariants.md#measurement-levels).

### A sweep above its ceiling

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset sweep-above-ceiling; echo "exit status: $?"
```

```text
Measurement microphone check
Preset: sweep-above-ceiling (a sweep at -6 dBFS, above the hard ceiling: a deliberate FAIL)

  Sweep level      -6.0 dBFS (ceiling -12.0 dBFS)
  Identify level   -26.0 dBFS (ceiling -20.0 dBFS)
  Sweep            262144 samples (5.46 s), averages: 1
  Noise and sweep  40.5 dB SPL ambient, 90 dB SPL sweep at the microphone (both A-weighted)
  SNR              49.5 dB, effective 56.9 dB (warning below 25, target 35)
  Microphone       usb, +48 V off, points 90deg, for room_omni
  Sample rates     microphone 48000 Hz, DAC 48000 Hz
  Calibration      made-up example: 31 points, 20 to 20000 Hz

Hard safety ceilings:
  FAIL  measurement_ceiling: The measurement level of -6.0 dBFS is above the hard ceiling of -12 dBFS for the
        mode measurement.
        Fix: Lower the sweep to -12 dBFS or less.
  PASS  identify_ceiling: The identify level of -26.0 dBFS is within the hard ceiling of -20 dBFS for the mode
        identify.

Noise at the microphone:
  PASS  ambient_noise: The sweep is 43.5 dB above the ambient noise at the microphone once lowered to -12
        dBFS.
  PASS  effective_snr: The effective SNR is 50.9 dB once lowered to -12 dBFS.

Rates and phantom power:
  PASS  supported_rates: The sweep advisor supports both rates.
  PASS  rate_match: The microphone and the DAC both run at 48000 Hz. A USB microphone still has its own clock:
        good for levels, not for exact timing.
  PASS  phantom_power: Not applicable: a USB microphone is powered over USB.

Orientation:
  PASS  orientation_use: The microphone points 90deg; the measurement type room_omni needs 90deg.
  PASS  orientation_file: The calibration is for 90deg (from the header) and the microphone points that way.

Calibration file:
  PASS  cal_import: The strict importer accepts 31 points.
  PASS  cal_format: Every row is numeric.
  PASS  cal_row_count: 31 calibration points.
  PASS  cal_monotonic: Frequencies rise strictly.
  PASS  cal_coverage_low: Lowest frequency is 20 Hz.
  PASS  cal_coverage_high: Highest frequency is 20000 Hz.
  PASS  cal_correction_size: Largest offset is 2.5 dB.
  PASS  cal_correction_steps: Largest step between neighbouring points is 0.92 dB.
  PASS  cal_sens_factor: Sens Factor is -1.35 dB.
  PASS  spl_offset: No offset of an SPL calibrator is given, so there is nothing to judge.

Audit of the advisor results:
  PASS  advisor_audit: Every result of the sweep advisor agrees with its inputs.

Notes:
  - The calibration is a made-up example. Check the file of your own microphone with --cal-file.
  - The presets are illustrative, made-up example values, not measurements. Replace them with your own.

Safety: Read-only: nothing was changed and no sound was played. This judges stated values only. Start a sweep
        quietly, stay at or below the ceiling, protect your hearing, and stop at once if a driver sounds
        distressed.

Overall: FAIL
exit status: 1
```

The noise is judged as if the sweep had been lowered to -12 dBFS, and there is still far more than enough. So there was no reason for -6 dBFS.

### An identify signal above its ceiling

-15 dBFS is allowed for a sweep, but not for this:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset identify-above-ceiling \
  | sed -n '/^  Sweep level/p; /^  Identify/p; /^Hard/,/^$/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  Sweep level      -18.0 dBFS (ceiling -12.0 dBFS)
  Identify level   -15.0 dBFS (ceiling -20.0 dBFS)
Hard safety ceilings:
  PASS  measurement_ceiling: The measurement level of -18.0 dBFS is within the hard ceiling of -12 dBFS for
        the mode measurement.
  FAIL  identify_ceiling: The identify level of -15.0 dBFS is above the hard ceiling of -20 dBFS for the mode
        identify.
        Fix: Lower the identify signal to -20 dBFS or less.

Overall: FAIL
exit status: 1
```

### Exactly on it, and a hundredth above

```sh
for level in -12.0 -11.99; do
  python3 examples/mic-calibration/verify_mic_calibration.py --sweep-dbfs "$level" \
    | sed -n '/^Changed/p; /measurement_ceiling/,/identify_ceiling/{/identify_ceiling/!p;}; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
done
```

```text
Changed: --sweep-dbfs
  PASS  measurement_ceiling: The measurement level of -12.0 dBFS is within the hard ceiling of -12 dBFS for
        the mode measurement.
Overall: PASS
exit status: 0
Changed: --sweep-dbfs
  FAIL  measurement_ceiling: The measurement level of -11.99 dBFS is above the hard ceiling of -12 dBFS for
        the mode measurement.
        Fix: Lower the sweep to -12 dBFS or less.
Overall: FAIL
exit status: 1
```

## Check your own setup

**Keep your calibration files outside the checkout.** Their names and headers often contain the serial number, which does not belong in a public
repository. The script also runs from another folder. This makes an empty one, with a **made-up** file to try it:

```sh
GARAGE_AUDIO=$PWD
cd "$(mktemp -d)"
cat > my-mic-90deg.txt <<'EOF'
"Sens Factor =-0.90dB, SERNO: 0000000"
20	-0.80
25	-0.64
31.5	-0.51
40	-0.40
50	-0.32
63	-0.25
80	-0.20
100	-0.16
160	-0.10
250	-0.06
400	-0.04
630	-0.02
1000	0.00
1600	0.02
2500	0.05
4000	0.12
6300	0.26
8000	0.41
10000	0.63
12500	0.98
16000	1.60
20000	2.50
EOF
```

Give your own values along with it. `--target-sweep-spl` is the level of the sweep at the microphone **for the level in `--sweep-dbfs`**, so read it from
a quiet test sweep:

```sh
python3 "$GARAGE_AUDIO/examples/mic-calibration/verify_mic_calibration.py" --cal-file my-mic-90deg.txt --orientation 90deg \
  --ambient-db-spl 44 --sweep-dbfs -20 --target-sweep-spl 72; echo "exit status: $?"
```

```text
Measurement microphone check
Preset: umik1-room-sweep (USB microphone of the UMIK-1 kind points at the ceiling with its 90deg file; quiet
        garage)
Changed: --ambient-db-spl, --cal-file, --orientation, --sweep-dbfs, --target-sweep-spl

  Sweep level      -20.0 dBFS (ceiling -12.0 dBFS)
  Identify level   -26.0 dBFS (ceiling -20.0 dBFS)
  Sweep            262144 samples (5.46 s), averages: 1
  Noise and sweep  44 dB SPL ambient, 72 dB SPL sweep at the microphone (both A-weighted)
  SNR              28.0 dB, effective 35.4 dB (warning below 25, target 35)
  Microphone       usb, +48 V off, points 90deg, for room_omni
  Sample rates     microphone 48000 Hz, DAC 48000 Hz
  Calibration      my-mic-90deg.txt: 22 points, 20 to 20000 Hz

Hard safety ceilings:
  PASS  measurement_ceiling: The measurement level of -20.0 dBFS is within the hard ceiling of -12 dBFS for
        the mode measurement.
  PASS  identify_ceiling: The identify level of -26.0 dBFS is within the hard ceiling of -20 dBFS for the mode
        identify.

Noise at the microphone:
  PASS  ambient_noise: The sweep is 28.0 dB above the ambient noise at the microphone.
  PASS  effective_snr: The effective SNR is 35.4 dB.

Rates and phantom power:
  PASS  supported_rates: The sweep advisor supports both rates.
  PASS  rate_match: The microphone and the DAC both run at 48000 Hz. A USB microphone still has its own clock:
        good for levels, not for exact timing.
  PASS  phantom_power: Not applicable: a USB microphone is powered over USB.

Orientation:
  PASS  orientation_use: The microphone points 90deg; the measurement type room_omni needs 90deg.
  PASS  orientation_file: The calibration is for 90deg (from the file name) and the microphone points that
        way.

Calibration file:
  PASS  cal_import: The strict importer accepts 22 points.
  PASS  cal_format: Every row is numeric.
  PASS  cal_row_count: 22 calibration points.
  PASS  cal_monotonic: Frequencies rise strictly.
  PASS  cal_coverage_low: Lowest frequency is 20 Hz.
  PASS  cal_coverage_high: Highest frequency is 20000 Hz.
  PASS  cal_correction_size: Largest offset is 2.5 dB.
  PASS  cal_correction_steps: Largest step between neighbouring points is 0.9 dB.
  PASS  cal_sens_factor: Sens Factor is -0.9 dB.
  PASS  spl_offset: No offset of an SPL calibrator is given, so there is nothing to judge.

Audit of the advisor results:
  PASS  advisor_audit: Every result of the sweep advisor agrees with its inputs.

Notes:
  - The presets are illustrative, made-up example values, not measurements. Replace them with your own.

Safety: Read-only: nothing was changed and no sound was played. This judges stated values only. Start a sweep
        quietly, stay at or below the ceiling, protect your hearing, and stop at once if a driver sounds
        distressed.

Overall: PASS
exit status: 0
```

The header does not name a direction, so it came from the file name. **What you do not give still comes from the preset**, here for example the
identify level, the rates and the length. Only the options after `Changed` are yours.

**One damaged value** is enough to spoil a correction. Here the row at 1 kHz jumps to 9.5 dB:

```sh
awk '$1 == "1000" {$2 = "9.50"} 1' my-mic-90deg.txt > damaged-90deg.txt
python3 "$GARAGE_AUDIO/examples/mic-calibration/verify_mic_calibration.py" --cal-file damaged-90deg.txt \
  | sed -n '/cal_correction_size/,/cal_sens_factor/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  PASS  cal_correction_size: Largest offset is 9.5 dB.
  FAIL  cal_correction_steps: Largest step between neighbouring points is 9.52 dB.
        Fix: Download the calibration file for the serial number of this microphone again. Do not repair it by
        hand.
  PASS  cal_sens_factor: Sens Factor is -0.9 dB.
Overall: FAIL
exit status: 1
```

9.5 dB alone would be a plausible size. The step next to it gives it away.

Go back when you are done:

```sh
cd "$GARAGE_AUDIO"
```

The repository also has a synthetic file with 132 points,
[`example-usb-mic-90deg.cal`](../../examples/measurements/example-usb-mic-90deg.cal):

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --cal-file examples/measurements/example-usb-mic-90deg.cal \
  | sed -n '/^  Calibration/p; /^Overall/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  Calibration      example-usb-mic-90deg.cal: 132 points, 10.346 to 20000 Hz
Overall: PASS
exit status: 0
```

The output shows the name of the file without its folder, and neither its header nor its rows. **The name itself can contain the serial number**, so look
before you post it.

### After a PASS

1. Amplifier down, hearing protection on, everybody warned.
2. Identify each output at -20 dBFS or less.
3. Play one quiet test sweep, and listen for rattles.
4. Judge the **recording** with the [sweep QA guide](measurement-mic-and-sweep-qa.md#check-the-captured-sweep).
5. Only then measure, and only then think about EQ.

## Reference

### Presets

| Preset | Situation | Status | Exit | Checks with that status |
|---|---|---|---|---|
| `umik1-room-sweep` (default) | USB microphone of the UMIK-1 kind points at the ceiling with its 90deg file; quiet garage | `PASS` | 0 | |
| `ecm8000-xlr-phantom` | XLR microphone of the ECM8000 kind with +48 V points at one speaker; the file has a phase column | `PASS` | 0 | |
| `box-fan-short-sweep` | A box fan stays on during a short sweep: the signal-to-noise ratio is thin | `WARN` | 0 | `effective_snr` |
| `rate-mismatch-44k1-48k` | The USB microphone records at 44.1 kHz while the DAC plays at 48 kHz | `WARN` | 0 | `rate_match` |
| `zero-degree-file-room-sweep` | The microphone points at the ceiling, but the 0deg file is loaded | `WARN` | 0 | `orientation_file` |
| `sweep-above-ceiling` | A sweep at -6 dBFS, above the hard ceiling: a deliberate FAIL | `FAIL` | 1 | `measurement_ceiling` |
| `identify-above-ceiling` | The channel-identify signal is safe for a sweep but above its own, lower ceiling | `FAIL` | 1 | `identify_ceiling` |
| `emm6-missing-phantom` | XLR microphone of the EMM-6 kind on an interface with +48 V switched off | `FAIL` | 1 | `phantom_power` |
| `air-compressor-running` | The air compressor starts during the sweep and buries it | `FAIL` | 1 | `ambient_noise` |
| `truncated-cal-file` | An interrupted download: the calibration file ends in the middle of a row | `FAIL` | 1 | `cal_import`, `cal_format`, `cal_coverage_high` |

`--all` checks every preset. Its status is that of the worst one, so without options it is always `FAIL` with exit status 1.

### Options

| Option | Meaning |
|---|---|
| `--preset NAME`, `--all`, `--list-presets` | One preset, every preset, or only the list |
| `--sweep-dbfs`, `--identify-dbfs` | The two levels, from -150 to 60 dBFS so that a mistake is judged and not refused |
| `--ambient-db-spl`, `--target-sweep-spl` | Noise and sweep at the microphone, A-weighted, 0 to 150 dB SPL |
| `--sweep-samples`, `--averages` | 4096 to 8388608 samples, and 1 to 256 sweeps |
| `--cal-file PATH` | Your calibration file; it is only read |
| `--mic-type usb\|xlr`, `--phantom-48v`, `--no-phantom-48v` | The microphone and its power |
| `--orientation 0deg\|90deg`, `--measurement-type on_axis_speaker\|room_omni` | How it points, and what you measure |
| `--mic-rate-hz`, `--dac-rate-hz` | The two sample rates |
| `--sens-offset DB` | The offset found with an SPL calibrator |
| `--json`, `--format table\|json` | The output |

**If you give only `--sweep-dbfs`, the level at the microphone moves by the same number of dB**, and a note says so. Changing `--mic-type` does not
change phantom power: give both.

### Exit status

| Exit | Status | Meaning |
|---|---|---|
| 0 | `PASS` | No check found a problem |
| 0 | `WARN` | It can work, but read every warning first |
| 1 | `FAIL` | Do not sweep like this. An unreadable or damaged calibration file belongs here too |
| 2 | Invalid input | An unknown option, a bad value, or a `--cal-file` that does not exist or is no regular file. Nothing was judged |

**A `WARN` exits with 0.** A program that has to tell it from a `PASS` reads `status` from the JSON.

Invalid input gives nothing on standard output and one line on standard error:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --sweep-dbfs loud; echo "exit status: $?"
python3 examples/mic-calibration/verify_mic_calibration.py --cal-file no-such-file.txt; echo "exit status: $?"
python3 examples/mic-calibration/verify_mic_calibration.py --cal-file no-such-file.txt 2>/dev/null | wc -c
```

```text
error: argument --sweep-dbfs: must be a finite number, not 'loud'
exit status: 2
error: --cal-file: there is no such regular file
exit status: 2
0
```

### JSON

`--json` has the same report for programs. This excerpt ends before the calibration and the checks:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset identify-above-ceiling --json \
  | sed -n '1,/"target_snr_db"/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
{
  "schema_version": 1,
  "applied": false,
  "live_sound_changed": false,
  "preset": "identify-above-ceiling",
  "description": "the channel-identify signal is safe for a sweep but above its own, lower ceiling",
  "status": "FAIL",
  "exit_code": 1,
  "overrides": [],
  "inputs": {
    "sens_offset": null,
    "cal_file": null,
    "mic_type": "usb",
    "phantom_48v": false,
    "orientation": "90deg",
    "measurement_type": "room_omni",
    "sweep_dbfs": -18.0,
    "identify_dbfs": -15.0,
    "ambient_db_spl": 40.5,
    "target_sweep_spl": 78.0,
    "dac_rate_hz": 48000,
    "mic_rate_hz": 48000,
    "sweep_samples": 262144,
    "averages": 1
  },
  "ceilings": {
    "measurement_dbfs": -12.0,
    "identify_dbfs": -20.0
  },
  "figures": {
    "sweep_margin_db": 6.0,
    "identify_margin_db": -5.0,
    "sweep_duration_s": 5.461333,
    "base_snr_db": 37.5,
    "processing_gain_db": 7.372987,
    "effective_snr_db": 44.872987,
    "minimum_snr_db": 25.0,
    "target_snr_db": 35.0
exit status: 1
```

After that come `calibration`, `checks`, `notes` and `safety_note`. Each check has `name`, `group`, `status`, `message` and `fix`, which is `null` for a
`PASS`. This lists only the trouble:

```sh
python3 examples/mic-calibration/verify_mic_calibration.py --preset air-compressor-running --json | python3 -c '
import json, sys
report = json.load(sys.stdin)
print(report["status"], [(check["name"], check["status"]) for check in report["checks"] if check["status"] != "PASS"])'
```

```text
FAIL [('ambient_noise', 'FAIL'), ('effective_snr', 'WARN')]
```

With `--all`, the reports are in `results`.

### Read-only

The script plays, records, applies and writes nothing, opens no audio device and uses no network. The only file from you that it opens is the one in
`--cal-file`, for reading. `applied` and `live_sound_changed` in the JSON are always `false`.

## Verification limits

**The script judges the values you state and the text of a file, and nothing else.** A `PASS` means that they fit together. It does not mean that
the sweep is safe for your speakers or your ears.

- **It hears nothing.** It plays and records nothing, and cannot measure the noise or the real sound level. A wrong `--ambient-db-spl` gives a wrong
  verdict.
- **It does not judge loudness.** There is no limit for `--target-sweep-spl`: a sweep that is far too loud for your ears can be a `PASS`, as long as its
  digital level is at or below the ceiling. See the [hearing safety guide](hearing-safety-and-noise-dose-guide.md).
- **It does not see your volume knobs, your wiring or your crossover.** Below the ceiling, too much amplifier gain or a missing high-pass can still
  destroy a tweeter.
- **It does not limit what other programs play.** If you sweep with another program, the ceiling is up to you.
- **It cannot check the microphone.** Whether its real response matches the file, whether it was dropped, and whether the serial number is the right one,
  you have to find out yourself. A complete file of the wrong microphone is a `PASS`.
- **It cannot recognise every damaged file.** Missing rows in the middle, or a file that is cut after 20 kHz, can go unnoticed.
- **It cannot detect clock drift.** It compares two stated rates and reminds you that a USB microphone has its own clock.
- **It cannot see whether +48 V is really there**, or whether a microphone works with less. `--phantom-48v` is only your word; the data sheet decides.
- **It cannot see where the microphone points**, and trusts `--orientation`.
- **The SNR is one broadband estimate in dBA for steady noise.** A-weighting hides hum and rumble in the bass, and a hum, a passing car or a rattle does not
  average away.
- **The presets are made up.** Do not copy their levels because one says `PASS`.

## Run the tests

```sh
python3 -m unittest discover -s examples/mic-calibration -p 'test_*.py'
```

## See also

- [Measurement microphone and sweep QA](measurement-mic-and-sweep-qa.md): placement, sweep length and the check of the recording
- [Sweep advisor](../sweep-advisor.md): ceilings, SNR, reflection gate and calibration rules
- [Measurement QA](../measurement-qa.md): calibration files, captured sweeps and repeatability
- [Commissioning runbook](commissioning-runbook.md): the whole first day, in order
- [DAC and microphone compatibility](dac-and-mic-compatibility.md#measurement-microphones): what works with Garage Audio, and how to configure it
- [Ops MCP measurement](../ops-mcp-measurement.md#microphone-calibration): downloading and installing calibration files
- [Sample rate and clock sync](sample-rate-and-clock-sync-guide.md): one clock or two
- [Noise floor and gain structure](noise-floor-and-gain-structure-guide.md): hiss and background noise
- [Hearing safety and noise dose](hearing-safety-and-noise-dose-guide.md): how loud, and for how long
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
