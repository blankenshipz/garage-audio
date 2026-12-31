# Microphone calibration file engine

A measurement microphone comes with a small text file that says how it deviates. This engine reads the file of a UMIK-1, UMIK-2,
Dayton EMM-6 or similar microphone, checks that it is complete and fits the way the microphone points, takes the microphone out of
a raw sweep, and writes a quiet CamillaDSP configuration for the measurement pass. The code is in
`garage_audio/mic_calibration_file_engine.py`, standard library only.

> **Read-only.** It plays, records and applies nothing, opens no audio device and writes no file. The presets and all numbers on
> this page are **made-up examples, not measurements**.

To check the whole measurement chain, with levels, noise, clipping and loopback timing, use the
[microphone calibration, SPL and loopback engine](mic-calibration-engine.md) as well.

## Check your own file

Download the file for **your serial number** from the maker, and pick the one for the direction in which the microphone points. A file
looks like this, here `my-mic-90deg.txt`:

```text
"Sens Factor =-0.985dB, SERNO: 700-0000"
20	-1.2
100	0.0
1000	0.0
8000	-1.7
16000	-4.6
20000	-6.9
```

A raw sweep has the frequency and the level that was read, here `raw-sweep.txt`:

```text
100 81.0
1000 75.0
10000 70.4
```

Run this from the root of the checkout:

```sh
python3 -m garage_audio.mic_calibration_file_engine --input my-mic-90deg.txt --orientation-mode 90deg_ceiling_diffuse --sweep raw-sweep.txt
```

```text
PASS  calibration file
  Coverage     20 to 20000 Hz, 6 rows
  Sens Factor  -0.985 dB
  Orientation  declared 90deg_ceiling_diffuse; 8-16 kHz lies -3.15 dB from 1 kHz, looks like 90deg_ceiling_diffuse
  Session      ceiling -12 dBFS (gain -12 dB, limiter -12 dBFS), DSP linter pass
  compensated_db = raw_db - corr_db + sens_factor_db
     freq_hz    raw_db   corr_db  compensated_db
         100     81.00      0.00           80.02
        1000     75.00      0.00           74.02
       10000     70.40     -2.63           72.05
  Read-only: nothing was played, recorded or applied. Keep every measurement signal at or below -12 dBFS, and start with the amplifiers turned down.
```

Without `--sweep` only the file is checked. Without `--orientation-mode` the one of the preset counts, which is
`90deg_ceiling_diffuse` by default, so always state it for your own file.

## What is in the file

| Part | Accepted |
|---|---|
| Rows | `freq_hz  corr_db  [phase_deg]`, separated by spaces, tabs or commas; at least 3, with rising frequencies |
| Comments | Lines that start with `#`, `*`, `"` or `;`, blank lines, and one heading without numbers before the first row |
| Sens Factor | `Sens Factor = -0.985 dB` in any line, commented or not, in upper or lower case |
| Line ends | LF and CRLF |

Write decimal points. A row with decimal commas is refused, because `20,0,5` could mean two different things. The phase is read and
checked, but not used for the compensation.

## How the sweep is compensated

```text
compensated_db = raw_db - corr_db + sens_factor_db
```

- **`corr_db` is the response of the microphone and is subtracted.** At +2 dB the microphone reads 2 dB too high.
- **Between two rows** the value lies on a straight line over `log10(freq_hz)`. From 0 dB at 100 Hz to 2 dB at 1000 Hz, 200 Hz gets
  0.30103 * 2 = 0.60 dB.
- **Outside the file** the first or last value is held and marked `held`. Nothing is extrapolated.

### Sens Factor and SPL accuracy

The Sens Factor is one number for the whole curve. It moves the curve up or down and never changes its shape, so it does not matter
for EQ. If it is missing, 0.0 dB is used with a warning.

**`compensated_db` is not an absolute SPL.** This engine adds the Sens Factor. The
[SPL convention of the calibration engine](mic-calibration-engine.md#spl-convention) takes it as extra sensitivity of the microphone and
subtracts it. The two therefore differ by twice the Sens Factor: 1.97 dB at -0.985 dB. For SPL, use that engine or, better, an acoustic
calibrator, and never apply the Sens Factor twice.

## 0 degrees or 90 degrees

| Microphone | File | `--orientation-mode` |
|---|---|---|
| Points at the speaker, for one speaker | 0deg | `0deg_on_axis` |
| Points at the ceiling, for a room or several speakers | 90deg | `90deg_ceiling_diffuse` |

From the side, a capsule hears less treble, so a 90deg file falls towards 16 kHz. The engine takes the mean correction from 8 to 16 kHz
and subtracts the one at 1 kHz. **Below -2.0 dB the file looks like 90deg, otherwise like 0deg.** If that contradicts the declared mode,
it warns. The wrong file tilts the treble by several dB, and you would equalize the mistake into the system.

This is a heuristic. Microphones differ, so check the name and origin of the file if it warns. A file that does not reach from 1 to
16 kHz is not judged.

```sh
python3 -m garage_audio.mic_calibration_file_engine --preset orientation_mismatch_0deg_file_at_90deg
```

```text
WARN  preset orientation_mismatch_0deg_file_at_90deg
  Coverage     20 to 20000 Hz, 17 rows
  Sens Factor  -0.985 dB
  Orientation  declared 90deg_ceiling_diffuse; 8-16 kHz lies +0.96 dB from 1 kHz, looks like 0deg_on_axis
  Session      ceiling -12 dBFS (gain -12 dB, limiter -12 dBFS), DSP linter pass
  [WARN] ORIENTATION_FILE_MISMATCH_SUSPECTED: From 8 to 16 kHz the file lies +0.96 dB from 1 kHz, which looks like 0deg_on_axis and not like the declared 90deg_ceiling_diffuse.
         Use the 0deg file with the microphone pointing at the speaker, and the 90deg file with it pointing at the ceiling.
  compensated_db = raw_db - corr_db + sens_factor_db
     freq_hz    raw_db   corr_db  compensated_db
          20     68.00     -1.20           68.22
          50     78.50     -0.20           77.72
         100     81.00      0.00           80.02
        1000     75.00      0.00           74.02
        3000     74.20      0.16           73.06
       10000     70.40      0.80           68.61
       16000     66.10      1.40           63.72
       20000     61.30      0.90           59.41
  Read-only: nothing was played, recorded or applied. Keep every measurement signal at or below -12 dBFS, and start with the amplifiers turned down.
```

## A damaged file

```sh
python3 -m garage_audio.mic_calibration_file_engine --preset corrupted_spike_and_narrow_band
```

```text
WARN  preset corrupted_spike_and_narrow_band
  Coverage     40 to 16000 Hz, 12 rows
  Sens Factor  -0.985 dB
  Orientation  declared 90deg_ceiling_diffuse; 8-16 kHz lies -3.44 dB from 1 kHz, looks like 90deg_ceiling_diffuse
  Session      ceiling -12 dBFS (gain -12 dB, limiter -12 dBFS), DSP linter pass
  [WARN] NARROW_BAND_COVERAGE_WARN: The file covers 40 to 16000 Hz, not 25 to 18000 Hz.
         Do not equalize outside the coverage: the last known correction is only held there.
  [WARN] CALIBRATION_FILE_SPIKE_WARNING: 2 step(s) above 3 dB between neighbouring rows; the largest is -5.60 dB from 500 to 1000 Hz.
         Download the file for your serial number again; do not repair it by hand.
  [WARN] SWEEP_OUTSIDE_COVERAGE_WARN: 2 sweep point(s) lie outside the file; its first or last correction was held there.
         Do not draw conclusions from the sweep at those points.
  compensated_db = raw_db - corr_db + sens_factor_db
     freq_hz    raw_db   corr_db  compensated_db
          20     68.00     -0.40           67.42  held
          50     78.50     -0.25           77.77
         100     81.00      0.00           80.02
        1000     75.00      0.00           74.02
        3000     74.20     -0.13           73.35
       10000     70.40     -2.70           72.11
       16000     66.10     -5.30           70.42
       20000     61.30     -5.30           65.61  held
  Read-only: nothing was played, recorded or applied. Keep every measurement signal at or below -12 dBFS, and start with the amplifiers turned down.
```

## Warnings

A warning keeps exit status 0. A value exactly on a limit is accepted.

| Code | When | What to do |
|---|---|---|
| `NARROW_BAND_COVERAGE_WARN` | The file starts above 25 Hz or ends below 18000 Hz | Do not equalize outside it |
| `CALIBRATION_FILE_SPIKE_WARNING` | More than 3 dB between neighbouring rows | Download the file again |
| `EXTREME_MIC_CORRECTION_WARN` | A correction beyond +-12 dB | Check that it is a calibration file |
| `SENS_FACTOR_MISSING_WARN` | No Sens Factor | Take levels as relative |
| `ORIENTATION_FILE_MISMATCH_SUSPECTED` | The treble does not fit the declared mode | Use the other file, or turn the microphone |
| `SWEEP_OUTSIDE_COVERAGE_WARN` | Sweep points lie outside the file | Ignore the sweep there |

## Measurement pass at -12 dBFS or below

A sweep is a steady tone at full level, which heats a tweeter far more than music does. Garage Audio therefore has a hard ceiling of
**-12 dBFS** for measurements, and no option can raise it. The emitted configuration has a gain that only cuts and then a limiter. A
full-scale signal leaves it at the lower of the two:

```text
effective_ceiling_dbfs = min(gain_db, limiter_dbfs)
```

By default both are -12, so a full-scale sweep comes out at -12 dBFS, and one that is already at -12 dBFS at -24 dBFS. Let the gain do
the work: a limiter that clips distorts the sweep.

```sh
python3 -m garage_audio.mic_calibration_file_engine --emit-yaml
```

```text
# Measurement pass, not applied. Replace both device placeholders and run camilladsp --check first.
# A full-scale signal leaves at -12 dBFS or below. The microphone calibration is not in here.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  measurement_trim:
    type: Gain
    parameters:
      gain: -12.0
      scale: dB
      inverted: false
      mute: false
  measurement_limiter:
    type: Limiter
    parameters:
      clip_limit: -12.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [measurement_trim, measurement_limiter]
```

The [DSP linter](dsp-linter.md) has to pass this configuration with no violations and no warnings, or nothing is emitted. Its result is
in the JSON report. The configuration has no crossover and no high-pass: **do not use it for an active speaker**, where a tweeter
needs its own. Replace both device placeholders, run `camilladsp --check`, and start with the amplifiers turned down. The microphone
calibration is not in this configuration; it belongs to the analysis.

## Safety bounds

These are refused with exit status 2 and one line on stderr:

| Value | Accepted |
|---|---|
| Measurement ceiling | -60 to -12.0 dBFS |
| Gain | -60 to 0 dB, with the effective ceiling at or below the measurement ceiling |
| Limiter | -12.0 to -0.1 dBFS |
| Rows | 3 to 20000, none malformed, no NaN or infinity |
| Frequencies | Above 0 Hz and strictly increasing, without duplicates |
| Correction and Sens Factor | -30 to 30 dB each |
| Orientation and preset | Only the names on this page |

```sh
python3 -m garage_audio.mic_calibration_file_engine --preset unsafe_measurement_ceiling_0dbfs
```

```text
error: measurement_ceiling_dbfs must be from -60 to -12 dBFS, not 0.0
```

```sh
python3 -m garage_audio.mic_calibration_file_engine --preset unsafe_extreme_45db_corrupted_file
```

```text
error: calibration row 9: corr_db must be from -30 to 30 dB, not 45.0
```

## Command reference

| Option | Meaning |
|---|---|
| `--preset NAME` | A made-up example; `umik1_90deg_ceiling_clean` by default |
| `--input PATH` | Your calibration file, instead of the one in the preset |
| `--orientation-mode MODE` | `0deg_on_axis` or `90deg_ceiling_diffuse` |
| `--sweep PATH` | A raw sweep to compensate |
| `--measurement-ceiling-dbfs DBFS` | -12 by default |
| `--gain-db DB` | The measurement ceiling by default |
| `--limiter-dbfs DBFS` | -12 by default |
| `--json` | The report as JSON |
| `--emit-yaml` | Only the CamillaDSP YAML |
| `--list-presets` | The presets |

The last three exclude each other. Exit status 0 means that the analysis ran, also with warnings; 2 means unsafe or invalid input.

```sh
python3 -m garage_audio.mic_calibration_file_engine --list-presets
```

```text
umik1_90deg_ceiling_clean                UMIK-1 style 90deg file, microphone pointing at the ceiling
umik1_0deg_on_axis_clean                 UMIK-1 style 0deg file, microphone pointing at the speaker
orientation_mismatch_0deg_file_at_90deg  0deg file, but the microphone points at the ceiling
corrupted_spike_and_narrow_band          Damaged file: a spike at 500 Hz, and only 40 Hz to 16 kHz
unsafe_measurement_ceiling_0dbfs         Refused: a measurement at 0 dBFS
unsafe_extreme_45db_corrupted_file       Refused: a correction of 45 dB
```

In the JSON report, `flags` lists the warning codes and `findings` explains them. `coverage`, `sens_factor`, `orientation`,
`compensation` and `measurement_session` hold the values, and `measurement_session.lint` the result of the linter.

### From Python

```python
from garage_audio.mic_calibration_file_engine import analyze, parse_calibration_file

calibration = parse_calibration_file('my-mic-90deg.txt')
report = analyze(calibration, '90deg_ceiling_diffuse', sweep_rows=[(100, 81.0), (1000, 75.0)])
print(report['flags'])
```

Unsafe or invalid input raises `MicCalibrationFileError`.

## See also

- [Microphone calibration, SPL reference and loopback engine](mic-calibration-engine.md)
- [Measurement microphone calibration and sweep guide](guides/measurement-mic-calibration-and-sweep-guide.md)
- [Measurement microphone and sweep QA](guides/measurement-mic-and-sweep-qa.md)
- [DSP linter](dsp-linter.md)
- [Bass trap advisor](bass-trap-advisor.md)
