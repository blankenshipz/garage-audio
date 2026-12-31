# Microphone calibration, SPL reference and loopback engine

Every EQ decision in your garage rests on one small text file and a handful of levels. If the calibration file is cut off, belongs to the other
orientation, or the preamp clipped, the sweep still draws a convincing curve, and you tune the system to a mistake. This engine reads the file and
the levels **before you trust the curve**, and says `PASS`, `WARN` or `FAIL` with the reason and the next step. The code is in
`garage_audio/mic_calibration_engine.py`, standard library only.

**Before your next garage measurement, run this from the root of the checkout:**

```sh
python3 -m garage_audio.mic_calibration_engine check-chain --preset ecm8000_umc1820_48v_loopback
```

**Then download the calibration file for your own microphone and check it now:**

```sh
python3 -m garage_audio.mic_calibration_engine validate-cal --input my-mic-90deg.txt --expected-orientation 90deg
```

> **Read-only.** The engine plays, records, writes and applies nothing, and opens no audio device and no network connection. It judges the numbers
> you give it. The presets and all outputs on this page are **made-up examples, not measurements** of a real microphone or garage.

| You want to | Go to |
|---|---|
| Check the file you just downloaded | [Check your own file](#check-your-own-file) |
| Check levels, noise and timing of your setup | [Check your own chain](#check-your-own-chain) |
| Find your problem | [Use cases](#use-cases) |
| Know how SPL is calculated | [SPL convention](#spl-convention) |
| Take the microphone out of a sweep | [Compensate a sweep](#compensate-a-sweep) |
| Look up a finding | [Finding codes](#finding-codes) |
| Look up an option or an exit code | [Command reference](#command-reference) |
| Know what a `PASS` leaves out | [Limitations](#limitations) |

## Check your own file

1. Download the file for **your serial number** from the maker of the microphone. A file from another microphone of the same model is not yours.
2. Decide how the microphone will point: at the speaker is `0deg`, at the ceiling is `90deg`. Take the file for that direction.
3. Run `validate-cal` with `--expected-orientation`. If the file does not name its orientation, add `--orientation` with what you downloaded.
4. `FAIL`? Download it again. Do not repair it by hand.

## Check your own chain

Start from a preset, replace its values with yours, and check the result:

```sh
python3 -m garage_audio.mic_calibration_engine presets --preset umik1_90deg_room_sweep > my-chain.json
python3 -m garage_audio.mic_calibration_engine check-chain --input my-chain.json
```

`calibration_text` holds the **text** of the calibration file, not its name. This puts your file into `my-chain.json`:

```sh
python3 - my-mic-90deg.txt my-chain.json <<'EOF'
import json, pathlib, sys
chain = pathlib.Path(sys.argv[2])
spec = json.loads(chain.read_text())
spec['calibration_text'] = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8-sig')
chain.write_text(json.dumps(spec, indent=2))
EOF
```

Delete the fields you did not measure. Only `sweep_level_dbfs` is required, and the report lists under `Not judged` what is missing. Do not leave
values of the preset in place: they would be judged as if they were yours. All fields are in the [input reference](#input-of-check-chain).

**Make it a habit:** run `check-chain` after the first sweep of a session, before anybody touches an EQ.

## Use cases

### USB microphone at the speaker: 0deg

A UMIK-1 kind of microphone points at one speaker, to look at its direct sound or at a crossover. It needs the 0deg file.

```sh
python3 -m garage_audio.mic_calibration_engine check-chain --preset umik1_0deg_garage_clean; echo "exit $?"
```

```text
check-chain umik1_0deg_garage_clean: PASS
  Calibration  UMIK-1, serial 7001234, 31 rows, 20 to 20000 Hz
  Orientation  file 0deg, used at 0deg; Sens Factor -1.23 dB
  Levels       sweep -18 dBFS, captured peak -14.00 dBFS
  SPL          83.23 dB SPL (offset 113.23 dB, sens_factor_nominal_unverified)
  SNR          overall 45.80 dB
               63 Hz 36.0, 125 Hz 44.0, 250 Hz 51.0, 500 Hz 55.0, 1000 Hz 57.0, 2000 Hz 57.0, 4000 Hz 55.0, 8000 Hz 52.0
  Not judged   loopback timing
  [INFO] SPL_ESTIMATE_ONLY: SPL is an estimate from the Sens Factor and a nominal sensitivity
         Use a 94 or 114 dB calibrator for a verified level.
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 0
```

The SPL is only an estimate here, see the [SPL convention](#spl-convention).

### USB microphone at the ceiling: 90deg

For the response of the whole garage, with sound from all sides, the microphone points at the ceiling and needs the 90deg file. A quick look at that
file alone:

```sh
python3 -m garage_audio.mic_calibration_engine validate-cal --preset umik1_90deg_room_sweep; echo "exit $?"
```

```text
validate-cal umik1_90deg_room_sweep: PASS
  Calibration  UMIK-1, serial 7001234, 31 rows, 20 to 20000 Hz
  Orientation  file 90deg, used at 90deg; Sens Factor -1.23 dB
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 0
```

### XLR microphone, +48 V and a loopback cable

An ECM8000 on a Behringer UMC1820: +48 V on, a 94 dB calibrator for a real SPL reference, and a cable from a spare output to a spare input. The
loopback shows whether each sweep starts at the same sample. **Connect the loopback at line level, never from an amplifier output**, and turn gain
and amplifiers down before you switch +48 V.

```sh
python3 -m garage_audio.mic_calibration_engine check-chain --preset ecm8000_umc1820_48v_loopback; echo "exit $?"
```

```text
check-chain ecm8000_umc1820_48v_loopback: PASS
  Calibration  ECM8000, serial not stated, 31 rows, 20 to 20000 Hz
  Orientation  file 0deg, used at 0deg; Sens Factor not known
  Levels       sweep -18 dBFS, captured peak -14.00 dBFS
  SPL          86.40 dB SPL (offset 116.40 dB, calibrator)
  SNR          overall 45.80 dB
               63 Hz 36.0, 125 Hz 44.0, 250 Hz 51.0, 500 Hz 55.0, 1000 Hz 57.0, 2000 Hz 57.0, 4000 Hz 55.0, 8000 Hz 52.0
  Loopback     6 sweeps, spread 0.20 samples, drift 0.01 ppm
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 0
```

No finding at all: this is the setup to aim for when you want to align speakers in time.

### HVAC and fridge rumble

The curve shows a strong, uneven bass, but part of it is the fridge. The low bands have much less SNR than the mid bands:

```sh
python3 -m garage_audio.mic_calibration_engine check-chain --preset high_hvac_noise_floor_warn; echo "exit $?"
```

```text
check-chain high_hvac_noise_floor_warn: WARN
  Calibration  UMIK-1, serial 7001234, 31 rows, 20 to 20000 Hz
  Orientation  file 0deg, used at 0deg; Sens Factor -1.23 dB
  Levels       sweep -18 dBFS, captured peak -14.00 dBFS
  SPL          83.23 dB SPL (offset 113.23 dB, sens_factor_nominal_unverified)
  SNR          overall 26.75 dB
               63 Hz 18.0, 125 Hz 21.0, 250 Hz 45.0, 500 Hz 53.0, 1000 Hz 56.0, 2000 Hz 56.0, 4000 Hz 55.0, 8000 Hz 52.0
  Not judged   loopback timing
  [INFO] SPL_ESTIMATE_ONLY: SPL is an estimate from the Sens Factor and a nominal sensitivity
         Use a 94 or 114 dB calibrator for a verified level.
  [WARN] NOISE_FLOOR_LOW_BAND_WARN: Low-frequency rumble: 63 Hz has 18.0 dB SNR, 125 Hz has 21.0 dB SNR, the mid bands have 55.0 dB
         Switch off HVAC, air compressor and fridge during the sweep, and do not equalize bass from this data.
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 0
```

**Switch off the HVAC, the compressor and the fridge, sweep again, and compare.** Switch the fridge back on afterwards. The
[noise floor advisor](noise-floor-advisor.md) helps to find the source.

### Clipped preamp

A clipped sweep creates harmonics that look like a response. No calibration file repairs that:

```sh
python3 -m garage_audio.mic_calibration_engine check-chain --preset clipped_preamp_fail; echo "exit $?"
```

```text
check-chain clipped_preamp_fail: FAIL
  Calibration  UMIK-1, serial 7001234, 31 rows, 20 to 20000 Hz
  Orientation  file 0deg, used at 0deg; Sens Factor -1.23 dB
  Levels       sweep -18 dBFS, captured peak -0.10 dBFS
  SPL          104.23 dB SPL (offset 113.23 dB, sens_factor_nominal_unverified)
  SNR          overall 45.80 dB
               63 Hz 36.0, 125 Hz 44.0, 250 Hz 51.0, 500 Hz 55.0, 1000 Hz 57.0, 2000 Hz 57.0, 4000 Hz 55.0, 8000 Hz 52.0
  Not judged   loopback timing
  [FAIL] MIC_PREAMP_CLIPPED_FAIL: The captured peak is -0.1 dBFS: the preamp or the converter clips
         Lower the microphone gain, not only the digital level, and measure again.
  [INFO] SPL_ESTIMATE_ONLY: SPL is an estimate from the Sens Factor and a nominal sensitivity
         Use a 94 or 114 dB calibrator for a verified level.
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 1
```

### Unsafe sweep level

The garage is noisy, so somebody turns the sweep up to -6 dBFS. That is how tweeters die. No option raises the ceiling:

```sh
python3 -m garage_audio.mic_calibration_engine check-chain --preset unsafe_sweep_level_fail; echo "exit $?"
```

```text
check-chain unsafe_sweep_level_fail: FAIL
  Calibration  UMIK-1, serial 7001234, 31 rows, 20 to 20000 Hz
  Orientation  file 0deg, used at 0deg; Sens Factor -1.23 dB
  Levels       sweep -6 dBFS, captured peak -14.00 dBFS
  SPL          83.23 dB SPL (offset 113.23 dB, sens_factor_nominal_unverified)
  SNR          overall 45.80 dB
               63 Hz 36.0, 125 Hz 44.0, 250 Hz 51.0, 500 Hz 55.0, 1000 Hz 57.0, 2000 Hz 57.0, 4000 Hz 55.0, 8000 Hz 52.0
  Not judged   loopback timing
  [FAIL] UNSAFE_SWEEP_LEVEL: The sweep is at -6 dBFS, above the hard ceiling of -12 dBFS
         Lower the sweep to -12 dBFS or less.
  [INFO] SPL_ESTIMATE_ONLY: SPL is an estimate from the Sens Factor and a nominal sensitivity
         Use a 94 or 114 dB calibrator for a verified level.
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 1
```

### Broken download

The connection dropped after ten rows, and one row is damaged. A tool that holds the last value would still "correct" the treble with it:

```sh
python3 -m garage_audio.mic_calibration_engine validate-cal --preset corrupt_cal_file_fail; echo "exit $?"
```

```text
validate-cal corrupt_cal_file_fail: FAIL
  Calibration  UMIK-1, serial 7001234, 10 rows, 20 to 200 Hz
  Orientation  file 0deg, used at 0deg; Sens Factor -1.23 dB
  [FAIL] CAL_ROW_MALFORMED_FAIL: Not frequency, dB and optional phase in line 9
         Download the calibration file for the serial number of this microphone again; do not repair it by hand.
  [FAIL] CAL_TOO_FEW_ROWS_FAIL: The file has 10 usable rows
         Download the calibration file for the serial number of this microphone again; do not repair it by hand.
  [FAIL] CAL_COVERAGE_HIGH_FAIL: The file ends at 200 Hz
         Use a file that covers 20 Hz to 20 kHz; do not trust the response outside the file.
  [INFO] CAL_EXTRAPOLATED: Between the end of the file and 20 Hz or 20 kHz its last value is held
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 1
```

The same happens with a saved login page instead of a file: it has no usable rows and is a `FAIL`.

### Swapped 0deg and 90deg file

The microphone points at the speaker, but the 90deg file is loaded. The curve then has several dB of treble that does not exist, and you would cut
real treble to "fix" it:

```sh
python3 -m garage_audio.mic_calibration_engine validate-cal --preset swapped_orientation_warn; echo "exit $?"
```

```text
validate-cal swapped_orientation_warn: WARN
  Calibration  UMIK-1, serial 7001234, 31 rows, 20 to 20000 Hz
  Orientation  file 90deg, used at 0deg; Sens Factor -1.23 dB
  [WARN] ORIENTATION_MISMATCH_WARN: Orientation: the file is for 90deg, but the microphone is used at 0deg
         Use the calibration file for the direction in which the microphone points: 0deg at the speaker, 90deg at the ceiling.
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 0
```

### Two clocks

Playing through one device and recording with another, such as a USB microphone next to a DAC, lets the arrival wander from sweep to sweep:

```sh
python3 -m garage_audio.mic_calibration_engine check-chain --preset usb_clock_drift_warn; echo "exit $?"
```

```text
check-chain usb_clock_drift_warn: WARN
  Calibration  UMIK-1, serial 7001234, 31 rows, 20 to 20000 Hz
  Orientation  file 0deg, used at 0deg; Sens Factor -1.23 dB
  Levels       sweep -18 dBFS, captured peak -14.00 dBFS
  SPL          83.23 dB SPL (offset 113.23 dB, sens_factor_nominal_unverified)
  SNR          overall 45.80 dB
               63 Hz 36.0, 125 Hz 44.0, 250 Hz 51.0, 500 Hz 55.0, 1000 Hz 57.0, 2000 Hz 57.0, 4000 Hz 55.0, 8000 Hz 52.0
  Loopback     6 sweeps, spread 5.10 samples, drift 2.11 ppm
  [INFO] SPL_ESTIMATE_ONLY: SPL is an estimate from the Sens Factor and a nominal sensitivity
         Use a 94 or 114 dB calibrator for a verified level.
  [WARN] CLOCK_DRIFT_WARN: The loopback arrival moves by +1.011 samples per sweep, 5.06 in total, about +2.11 ppm
         Play and record with the same clock: one interface, or word clock between the devices.
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 0
```

The frequency response is still usable. Do not set delays from this recording.

## The calibration file

A calibration file is plain text with one row per frequency. This is the shape of a UMIK-1 file, with made-up values:

```text
"Sens Factor =-1.2345dB, SERNO: 7001234, 90deg"
20.000	-0.80
25.179	-0.64
31.698	-0.51
```

| Part | What is accepted |
|---|---|
| Header | `Sens Factor = -1.2345dB`, `SERNO: 7001234`, `AGain =18dB`, and `0deg` or `90deg`, in any comment line |
| Comments | Lines that start with `*`, `#`, `;`, `//`, `!` or `"`, and a plain heading such as `Freq dB` before the first row |
| Rows | Frequency in Hz, dB, and an optional phase in degrees, which is read but not used |
| Separators | Tab, spaces or comma. The decimal sign is a point |
| Encoding | UTF-8 with or without BOM, or Latin-1; any line ends |
| Recognized | miniDSP UMIK-1 and UMIK-2, Dayton EMM-6 and iMM-6, Behringer ECM8000 and REW, by their names in the header or file name. Other files are read as `generic` |
| Limits | 1 MiB and 20000 rows. A binary or UTF-16 file is refused with exit status 2 |

**The dB column is the response of the microphone, so it is subtracted:**

```text
corrected_db = raw_db - file_db
```

If the header does not name the orientation, the file name can, such as `7001234_90deg.txt`. After that `--orientation` counts.

### Interpolation

Between two rows the value lies on a straight line over **log10(frequency)**, not over Hz:

```text
share = log10(f / f_low) / log10(f_high / f_low)
value = db_low + share * (db_high - db_low)
```

On a row, the value is that of the row. Outside the file the first or last value is held and the point is marked `extrapolated`.

### 0deg or 90deg

A measurement capsule seen from the front picks up more treble than from the side, so a 0deg file usually rises and a 90deg file usually falls towards
20 kHz. The engine fits a straight line over octaves from 8 to 20 kHz:

- It rises by 1.5 dB or more: looks like 0deg. It falls by 1.5 dB or more: looks like 90deg. In between: no statement.
- To contradict an orientation that the file itself states, 2.5 dB are needed.

This is a **heuristic**. A microphone can be an exception, so the result is a `WARN` and never a `FAIL`. The file needs rows from 8 to at least
16 kHz for it.

## SPL convention

With a **calibrator** (94 or 114 dB SPL), which always wins:

```text
offset = calibrator_level_db_spl - calibrator_measured_dbfs
SPL    = rms_dbfs + offset
```

With the **Sens Factor** only:

```text
offset = 94 - (dbfs_at_94db_spl + sens_factor_db)
SPL    = rms_dbfs + offset
```

`dbfs_at_94db_spl` is what a microphone of this model with a Sens Factor of 0 dB reads at 94 dB SPL. Its default is **-18 dBFS**, meant for a UMIK-1 at its
default gain. The Sens Factor is taken as the deviation from that, and a positive one as a more sensitive microphone. The first example: -30 dBFS with
-1.2345 dB gives -30 + 94 - (-18 - 1.2345) = 83.23 dB SPL.

**Neither the sign nor the -18 dBFS was verified with a real calibrator.** The report therefore says `sens_factor_nominal_unverified`. Any other
input gain also changes the offset. For a UMIK-2, another recognized model or an XLR microphone the default is not used: give `dbfs_at_94db_spl` or a
calibrator, or levels stay in dBFS. If both references are given and differ by more than 3 dB, there is a `WARN`.

**Do not use an estimate to decide whether a level is safe for your ears.** See the [hearing safety advisor](hearing-safety-advisor.md).

## Compensate a sweep

`compensate` takes the microphone out of a raw sweep: rows of frequency and dB, in the same text format. Without `--sweep` it uses a flat line at 0 dB,
which shows what the file does:

```sh
python3 -m garage_audio.mic_calibration_engine compensate --preset umik1_90deg_room_sweep --points 6; echo "exit $?"
```

```text
compensate umik1_90deg_room_sweep: PASS
  Calibration  UMIK-1, serial 7001234, 31 rows, 20 to 20000 Hz
  Orientation  file 90deg, used at 90deg; Sens Factor -1.23 dB
          Hz    raw dB corrected    cut EQ
        20.0      0.00      0.80     -3.20
        79.6      0.00      0.20     -3.80
       317.0      0.00      0.05     -3.95
      1261.9      0.00      0.03     -3.97
      5023.8      0.00      0.26     -3.75
     20000.0      0.00      4.00      0.00
  cut_eq_db undoes the microphone in the capture path; it is no equalizer for a loudspeaker.
Read-only: nothing was played, recorded or applied. Keep sweeps at or below -12 dBFS and channel identify at or below -20 dBFS.
exit 0
```

With your own files:

```sh
python3 -m garage_audio.mic_calibration_engine compensate --input my-mic-90deg.txt --sweep raw-sweep.txt --expected-orientation 90deg
```

`corrected` is the true response and can be above the raw value; it is a number in a report, not a gain. `cut EQ` is the same correction as a filter
curve, moved down until its highest value is 0 dB:

```text
correction_db = 0 - file_db
makeup_db     = highest correction_db of all points
cut_eq_db     = correction_db - makeup_db        (never above 0)
```

So **no value that could reach a DSP is ever a boost**. The curve belongs in the capture path. It is no equalizer for a loudspeaker. A calibration that is a
`FAIL` gives no points at all.

## Finding codes

`FAIL` gives exit status 1. `WARN` and `INFO` give 0. A value exactly on a limit is on the better side, except for clipping.

### Calibration findings

| Code | When |
|---|---|
| `CAL_NON_FINITE_FAIL` | A row has NaN, infinity or a number too large for a float, such as `1e400` |
| `CAL_ROW_MALFORMED_FAIL` | A row is not frequency, dB and optional phase, or a value is beyond 1000000 |
| `CAL_NOT_MONOTONIC_FAIL` | A frequency repeats, falls, or is not above 0 |
| `CAL_TOO_FEW_ROWS_WARN`, `CAL_TOO_FEW_ROWS_FAIL` | Fewer than 20 rows, fewer than 10. In a damaged file, or one with a coverage `FAIL` at either end, fewer than 20 is a `FAIL` |
| `CAL_COVERAGE_LOW_WARN`, `CAL_COVERAGE_LOW_FAIL` | Starts above 20 Hz, above 25 Hz |
| `CAL_COVERAGE_HIGH_WARN`, `CAL_COVERAGE_HIGH_FAIL` | Ends below 20 kHz, below 18 kHz |
| `CAL_COVERAGE_GAP_WARN`, `CAL_COVERAGE_GAP_FAIL` | More than 1 octave without a row, more than 3 octaves |
| `CAL_EXTRAPOLATED` | `INFO`: the file does not cover 20 Hz to 20 kHz, so an end value is held |
| `CAL_PHASE_INCOMPLETE_WARN` | Some rows have a phase and others do not |
| `CAL_CORRECTION_SIZE_WARN`, `CAL_CORRECTION_SIZE_FAIL` | A correction beyond ±15 dB, beyond ±25 dB |
| `CAL_CORRECTION_STEP_WARN`, `CAL_CORRECTION_STEP_FAIL` | More than 3 dB between neighbouring rows, more than 6 dB |
| `CAL_SENS_FACTOR_WARN`, `CAL_SENS_FACTOR_FAIL` | A Sens Factor beyond ±15 dB, beyond ±30 dB |
| `CAL_SENS_FACTOR_INVALID_FAIL` | A Sens Factor header without a usable number |
| `ORIENTATION_MISMATCH_WARN` | File, use and treble do not agree, see [0deg or 90deg](#0deg-or-90deg) |
| `ORIENTATION_NOT_STATED`, `ORIENTATION_AMBIGUOUS` | `INFO`: the file names no orientation, or both |
| `COMPENSATION_EXTRAPOLATED_WARN` | Points of the sweep are outside the file |
| `NOT_COMPENSATED` | `INFO`: the calibration is a `FAIL`, so there are no points |

### Level and noise findings

| Code | When |
|---|---|
| `UNSAFE_SWEEP_LEVEL` | `FAIL`: the sweep is above -12.0 dBFS |
| `UNSAFE_IDENTIFY_LEVEL` | `FAIL`: channel identify is above -20.0 dBFS |
| `MIC_PREAMP_CLIPPED_FAIL` | The captured peak is at or above -0.5 dBFS |
| `LEVELS_INCONSISTENT_WARN` | The RMS level is above the peak |
| `SNR_INSUFFICIENT_FAIL` | Overall or in one octave band below 15 dB |
| `SNR_LOW_WARN` | Overall or in one octave band below 25 dB |
| `NOISE_FLOOR_LOW_BAND_WARN` | 63 or 125 Hz has less than 30 dB SNR **and** is at least 10 dB worse than the mean of 500, 1000 and 2000 Hz |
| `SNR_BANDS_MISSING_WARN` | Not all of 63, 125, 250, 500, 1000, 2000, 4000 and 8000 Hz are given |
| `SPL_NOT_CALIBRATED` | `INFO`: there is no SPL reference |
| `SPL_ESTIMATE_ONLY` | `INFO`: SPL comes from the Sens Factor |
| `SPL_REFERENCE_DISAGREE_WARN` | Calibrator and Sens Factor differ by more than 3 dB |
| `CALIBRATOR_LEVEL_IMPLAUSIBLE_WARN` | The calibrator tone is below -70 dBFS, or at or above -0.5 dBFS |

The overall SNR is `rms_dbfs - noise_rms_dbfs`. Without `noise_rms_dbfs` it is the power sum of the signal bands minus that of the noise bands.

### Timing, power and DSP findings

| Code | When |
|---|---|
| `LOOPBACK_JITTER_WARN`, `LOOPBACK_JITTER_FAIL` | The arrival varies by more than 1 sample, more than 10 samples |
| `CLOCK_DRIFT_WARN`, `CLOCK_DRIFT_FAIL` | A steady trend moves the arrival by more than 1 sample in total, more than 10 samples |
| `PHANTOM_POWER_MISSING_WARN`, `PHANTOM_POWER_MISSING_FAIL` | An XLR microphone, and +48 V is not stated, or is off |
| `PHANTOM_POWER_UNNEEDED_WARN` | +48 V is on for a USB microphone |
| `EQ_BOOST_FORBIDDEN` | `FAIL`: an EQ gain above 0.0 dB |
| `LIMITER_OUT_OF_RANGE` | `FAIL`: a limiter outside -12.0 to -0.1 dBFS |
| `DELAY_OUT_OF_RANGE` | `FAIL`: a delay outside 0.0 to 20.0 ms |
| `PLAY_CAP_EXCEEDED` | `FAIL`: a play time that is not above 0 and at most 240 minutes |

A trend needs at least 4 sweeps and an R² of 0.95. It is judged as drift, and what is left of the variation as jitter. With `sweep_interval_s`, the time
from the start of one sweep to the next, the drift is also given in ppm.

## Safety bounds

These are hard. No option, preset or input raises them:

| What | Bound |
|---|---|
| Sweep | at most -12.0 dBFS |
| Channel identify | at most -20.0 dBFS |
| EQ gains | at most 0.0 dB, cuts only |
| Limiter | -12.0 to -0.1 dBFS |
| Delays | 0.0 to 20.0 ms |
| Playing | at most 240 minutes |

Too much noise? Make the garage quieter, move the microphone closer, sweep for longer or average more sweeps. **Never turn the sweep up past the ceiling.**

## Command reference

```text
python3 -m garage_audio.mic_calibration_engine validate-cal (--input FILE | --preset NAME | --all) [options]
python3 -m garage_audio.mic_calibration_engine check-chain  (--input FILE | --preset NAME | --all) [options]
python3 -m garage_audio.mic_calibration_engine compensate   (--input FILE | --preset NAME | --all) [options]
python3 -m garage_audio.mic_calibration_engine presets      [--preset NAME] [--json]
```

| Option | Commands | What it does |
|---|---|---|
| `--input FILE` | all but `presets` | A calibration file, or for `check-chain` a JSON file |
| `--preset NAME` | all | One preset. `presets --preset NAME` prints it as JSON, ready for `check-chain --input` |
| `--all` | all but `presets` | All presets. The exit status is 1, because some of them fail on purpose |
| `--json` | all | JSON instead of text |
| `--expected-orientation DEG` | all but `presets` | How the microphone is used: `0deg` or `90deg` |
| `--orientation DEG` | `validate-cal`, `compensate` | The orientation of the file, if it does not name one |
| `--sweep FILE` | `compensate` | The raw sweep |
| `--points N` | `compensate` | Without a sweep: 2 to 2000 points from 20 Hz to 20 kHz, 31 by default |
| `-h`, `--help` | all | Help |

Exactly one of `--input`, `--preset` and `--all` is needed, and `--sweep` and `--points` exclude each other.

### Input of check-chain

| Field | Meaning |
|---|---|
| `sweep_level_dbfs` | Level of the sweep. **Required** |
| `identify_level_dbfs` | Level of the channel identify signal |
| `rms_dbfs`, `peak_dbfs` | Levels of the captured sweep |
| `noise_rms_dbfs` | The captured level while nothing plays. Needs `rms_dbfs` |
| `bands` | `{"63": {"signal_dbfs": -42, "noise_dbfs": -78}, ...}` for the octave bands |
| `calibration_text`, `expected_orientation` | Text of the calibration file, and `0deg` or `90deg` |
| `calibrator` | `{"level_db_spl": 94, "measured_dbfs": -22.4}`, with 94 or 114 |
| `sens_factor_db`, `dbfs_at_94db_spl` | Replace the Sens Factor of the file and the nominal -18 dBFS |
| `loopback` | `sample_rate_hz`, either `arrivals_samples` or `arrivals_ms` with 2 to 1000 values, and optionally `sweep_interval_s` |
| `microphone` | `{"type": "xlr", "phantom_48v": true}`, with `usb` or `xlr` |
| `dsp` | `eq_gains_db`, `limiter_dbfs`, `delays_ms` and `play_minutes`, all optional |
| `name`, `description` | Text of at most 200 characters |

Unknown fields, duplicate keys, NaN, infinity, and `true` or `false` in place of a number are refused. The file may have 4 MiB and 16 levels of nesting.

### Exit status

| Status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. **Read the findings: a `WARN` is also 0** |
| 1 | `FAIL` |
| 2 | Invalid input or usage, with one line `error: ...` on stderr |

A closed pipe, such as `| head`, does not change the status. In a shell script use `set -o pipefail` to see it.

### JSON output

Every report has `schema_version`, `kind`, `check`, `status`, `exit_code`, `ok`, `findings` and `calibration`, and always `"applied": false` and
`"live_sound_changed": false`. A finding has `code`, `severity`, `message` and `recommendation`. This picks out the codes:

```sh
python3 -m garage_audio.mic_calibration_engine check-chain --preset clipped_preamp_fail --json |
  python3 -c 'import json, sys; r = json.load(sys.stdin); print(r["status"], [f["code"] for f in r["findings"]])'
```

```text
FAIL ['MIC_PREAMP_CLIPPED_FAIL', 'SPL_ESTIMATE_ONLY']
```

With `--json`, invalid input gives a JSON object on stdout too, next to the `error:` line on stderr. Wrong usage of the options gives only the line.
This is the stdout for a file that does not exist:

```sh
python3 -m garage_audio.mic_calibration_engine validate-cal --input no-such-file.txt --json; echo "exit $?"
```

```text
{
  "schema_version": 1,
  "kind": "mic_calibration_engine",
  "check": "validate-cal",
  "status": "ERROR",
  "exit_code": 2,
  "ok": false,
  "applied": false,
  "live_sound_changed": false,
  "findings": [],
  "error": {
    "code": "io_error",
    "message": "input file: cannot be read: no such file or directory"
  }
}
exit 2
```

### Presets

```sh
python3 -m garage_audio.mic_calibration_engine presets; echo "exit $?"
```

```text
Presets (made-up examples) and their check-chain result:
  umik1_0deg_garage_clean        PASS  UMIK-1 kind on axis with its 0deg file in a quiet garage
  umik1_90deg_room_sweep         PASS  UMIK-1 kind points at the ceiling with its 90deg file for a room sweep
  ecm8000_umc1820_48v_loopback   PASS  ECM8000 kind on a UMC1820 kind of interface with +48 V, 94 dB calibrator and a loopback cable
  high_hvac_noise_floor_warn     WARN  HVAC and a fridge run during the sweep: rumble at 63 and 125 Hz
  clipped_preamp_fail            FAIL  the microphone gain is too high: a deliberate FAIL
  unsafe_sweep_level_fail        FAIL  a sweep above the hard ceiling: a deliberate FAIL
  corrupt_cal_file_fail          FAIL  an interrupted download with a damaged row: a deliberate FAIL
  swapped_orientation_warn       WARN  the microphone points at the speaker, but the 90deg file is loaded
  usb_clock_drift_warn           WARN  playing and recording run on two clocks: the loopback moves from sweep to sweep
exit 0
```

The results are those of `check-chain`. `validate-cal` and `compensate` look only at the calibration file of a preset, so `clipped_preamp_fail` passes there.

### From Python

```python
from garage_audio import mic_calibration_engine as mic

cal = mic.parse_calibration('my-mic-90deg.txt')
report = mic.validate_calibration(cal, expected_orientation='90deg')
if report['ok']:
    print(mic.interpolate_correction(cal, [100.0, 1000.0, 10000.0]))
```

Invalid input raises `MicCalibrationError`. `verify_measurement_chain` takes the fields of [check-chain](#input-of-check-chain) as a dict, and
`compensate_sweep` takes a calibration, frequencies and levels.

## Limitations

- It checks numbers you give it. It cannot see whether you measured them correctly, or whether the file belongs to your microphone: compare the serial
  number yourself.
- It was tested with synthetic files in the formats above, not with real microphones or files of the makers.
- SPL from a Sens Factor is an estimate with an unverified sign and nominal value. Only a calibrator gives a reference.
- The orientation check is a heuristic, and most microphones differ in the treble.
- A file cut off within its last digits can still look complete. Download it twice and compare if in doubt.
- Phase is read but not used. The compensation covers the level only.
- Loopback values show the interface and the computer, not the acoustic path. With 2 or 3 sweeps, drift is reported as jitter.
- The presets stand for kinds of hardware. They are not data of a miniDSP, Behringer or Dayton product.

## See also

- [Measurement microphone calibration and sweep commissioning guide](guides/measurement-mic-calibration-and-sweep-guide.md): the step-by-step setup
- [Measurement microphone and sweep QA](guides/measurement-mic-and-sweep-qa.md): placement, plan and recording
- [Measurement QA](measurement-qa.md), [sweep advisor](sweep-advisor.md) and [noise floor advisor](noise-floor-advisor.md): the tools around it

**Next step:** plug in the microphone, download its file, and run `validate-cal` before the first sweep. It takes less time than setting up the stand.
