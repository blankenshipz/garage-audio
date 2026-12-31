# Calibration verification and grading

A correction is only a guess until you measure again. This engine closes the loop: it compares the sweep **before** and the sweep
**after** a calibration with the target, gives a grade, looks for signs of a bad measurement, and names one next step. If the
calibration made things worse, it writes a safe rollback configuration. The code is in
`garage_audio/calibration_verification_grade_engine.py`, standard library only.

> **Read-only.** The engine plays, records and applies nothing, and opens no audio device and no network connection. It judges the
> numbers you give it. The presets on this page are **made-up examples, not measurements** of a real garage.

## The loop

1. Measure the room and keep the curve: see the [measurement workflow](measurement-workflow.md).
2. Check that the measurement can be trusted: see [measurement QA](measurement-qa.md) and the
   [microphone calibration engine](mic-calibration-engine.md).
3. Plan cuts against a [target curve](target-curves.md), or use [guided room tuning](guided-room-tuning.md), and apply them.
4. Measure again **without moving the microphone, the volume or the sweep level**.
5. Grade both curves here, and follow the recommended action.

A grade says how close the curve is to the target, not how it sounds. For that, use a
[blind ABX test](BLIND_ABX_CALIBRATION_VERIFICATION.md).

## Examples

A calibration that worked:

```sh
python3 -m garage_audio.calibration_verification_grade_engine --preset clean_grade_a_garage_calibration
```

```text
Calibration: A, score 100.0, ACCEPT_CALIBRATION (clean_grade_a_garage_calibration)
  dB         RMS bef   after   better peak bef   after
  full band     3.80    0.62    +3.18    10.50    1.00
  sub_bass      6.73    0.69    +6.04    10.50    1.00
  midbass       3.43    0.69    +2.74     5.50    1.00
  midrange      0.59    0.45    +0.14     1.00    0.50
  treble        0.63    0.63    +0.00     0.50    0.50
  Level cost 1.92 dB on average, all cuts together 13.50 dB
Findings:
  none
CamillaDSP: verified_filters, DSP linter pass; print it with --emit-yaml
Read-only: nothing was changed and no sound was played. Set the device names, check the configuration with camilladsp --check and turn the volume down before you load it.
```

A calibration that cut far too much:

```sh
python3 -m garage_audio.calibration_verification_grade_engine --preset overcut_regression_rollback
```

```text
Calibration: FAIL_REGRESS, score 34.0, ROLLBACK_IMMEDIATELY (overcut_regression_rollback)
  dB         RMS bef   after   better peak bef   after
  full band     1.27    5.71    -4.44     3.00    0.00
  sub_bass      1.94    9.18    -7.24     3.00    0.00
  midbass       1.47    6.70    -5.23     2.50    0.00
  midrange      0.45    1.05    -0.60     0.50    0.00
  treble        0.63    0.55    +0.08     0.50    0.00
  Level cost 4.95 dB on average, all cuts together 15.00 dB
Findings:
  [critical] CALIBRATION_REGRESSION_ROLLBACK: The RMS error rose from 1.27 to 5.71 dB. The filters made the match worse: go back to the baseline.
  [warning] NEW_DEEP_DIP_INTRODUCED: At 50 Hz the level is now 11.00 dB below the target. Make cuts that reach there smaller or narrower, or check the measurement; do not fill the dip with a boost.
Notes:
  - sub_bass: the RMS error rose by 7.24 dB in this band.
  - midbass: the RMS error rose by 5.23 dB in this band.
  - midrange: the RMS error rose by 0.60 dB in this band.
  - The rollback has no EQ at all, so it can play louder than the calibration it replaces.
CamillaDSP: rollback, DSP linter pass; print it with --emit-yaml
Read-only: nothing was changed and no sound was played. Set the device names, check the configuration with camilladsp --check and turn the volume down before you load it.
```

The rollback that comes with it has no EQ left, only a gain of 0 dB and the limiter:

```sh
python3 -m garage_audio.calibration_verification_grade_engine --preset overcut_regression_rollback --emit-yaml
```

```yaml
# ROLLBACK_IMMEDIATELY, grade FAIL_REGRESS. Not applied: set the device names and check it first.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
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
  rollback_unity:
    type: Gain
    parameters:
      gain: 0.0
      scale: dB
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels:
      - 0
      - 1
    names:
      - rollback_unity
      - output_limiter
```

A microphone that moved between the sweeps:

```sh
python3 -m garage_audio.calibration_verification_grade_engine --preset mic_shifted_during_verification
```

```text
Calibration: B, score 79.9, RE_MEASURE_MIC_SHIFT (mic_shifted_during_verification)
  dB         RMS bef   after   better peak bef   after
  full band     3.80    2.31    +1.49    10.50    1.00
  sub_bass      6.73    0.69    +6.04    10.50    1.00
  midbass       3.43    0.69    +2.74     5.50    1.00
  midrange      0.59    0.45    +0.14     1.00    0.50
  treble        0.63    4.50    -3.87     0.50    0.50
  Level cost 2.78 dB on average, all cuts together 13.50 dB
Findings:
  [warning] MIC_SHIFT_SUSPECTED: From 4000 Hz up the level moved by 4.30 dB on average and 6.00 dB at most, and no filter is at 2000 Hz or above. Check the position and angle of the microphone and measure again.
  [warning] NEW_DEEP_DIP_INTRODUCED: At 16000 Hz the level is now 7.00 dB below the target. Make cuts that reach there smaller or narrower, or check the measurement; do not fill the dip with a boost.
Notes:
  - treble: the RMS error rose by 3.87 dB in this band.
  - The configuration is provisional: the grade holds only after a new measurement.
CamillaDSP: verified_filters, DSP linter pass; print it with --emit-yaml
Read-only: nothing was changed and no sound was played. Set the device names, check the configuration with camilladsp --check and turn the volume down before you load it.
```

A level that rose although every filter cuts:

```sh
python3 -m garage_audio.calibration_verification_grade_engine --preset unexpected_boost_mismatch
```

```text
Calibration: A, score 92.1, ACCEPT_WITH_NOTES (unexpected_boost_mismatch)
  dB         RMS bef   after   better peak bef   after
  full band     3.80    1.29    +2.51    10.50    3.50
  sub_bass      6.73    0.69    +6.04    10.50    1.00
  midbass       3.43    0.69    +2.74     5.50    1.00
  midrange      0.59    2.31    -1.72     1.00    3.50
  treble        0.63    0.63    +0.00     0.50    0.50
  Level cost 1.90 dB on average, all cuts together 13.50 dB
Findings:
  [warning] UNEXPECTED_BOOST_DETECTED: The level rose by 3.00 dB at 400 Hz although every filter only cuts. Check the volume, the sweep level, the position and other active EQ.
Notes:
  - midrange: the RMS error rose by 1.72 dB in this band.
CamillaDSP: verified_filters, DSP linter pass; print it with --emit-yaml
Read-only: nothing was changed and no sound was played. Set the device names, check the configuration with camilladsp --check and turn the volume down before you load it.
```

An unsafe request is refused with exit status 2:

```sh
python3 -m garage_audio.calibration_verification_grade_engine --preset unsafe_positive_eq_filter
```

```text
error: applied_filters[2].gain_db: +6 dB is a boost; only cuts (0 dB or less) are allowed
```

```sh
python3 -m garage_audio.calibration_verification_grade_engine --preset unsafe_shelf_q_high
```

```text
error: applied_filters[0].q: a shelf with a Q above 0.7071 overshoots into a boost
```

All presets:

```sh
python3 -m garage_audio.calibration_verification_grade_engine --list-presets
```

```text
Presets:
  clean_grade_a_garage_calibration   slab and door modes cut, the second sweep is on target
  overcut_regression_rollback        a mild room, cut far too deep and wide: worse than before
  mic_shifted_during_verification    the bass is fixed, but the treble moved and no filter explains it
  unexpected_boost_mismatch          better overall, but 250 to 630 Hz got louder although every filter cuts
  unsafe_positive_eq_filter          refused: a filter that boosts a null by 6 dB
  unsafe_shelf_q_high                refused: a shelf with a Q of 1.4, which overshoots into a boost
```

## Your own sweeps

Save this as `sweep.json` and put in your own values:

```json
{
  "frequencies_hz": [31.5, 50, 63, 100, 200, 500, 1000, 4000, 10000],
  "before_db": [82, 90, 86, 80, 77, 75, 75, 74, 72],
  "after_db": [81, 81, 80.5, 79, 76, 75, 75, 74, 72],
  "target_db": [80, 80, 79.5, 78, 75.5, 75, 75, 74, 72],
  "applied_filters": [
    {"name": "slab mode", "freq_hz": 50, "gain_db": -9, "q": 2, "filter_type": "Peaking"}
  ],
  "sample_rate": 48000,
  "limiter_dbfs": -1.0
}
```

```sh
python3 -m garage_audio.calibration_verification_grade_engine --input sweep.json
```

`sample_rate` and `limiter_dbfs` are optional; the values shown are the defaults. `filter_type` is `Peaking`, `LowShelf` or
`HighShelf`. An empty `applied_filters` list is allowed, for example to see how well two sweeps repeat.

- **Use the same frequencies for all curves, spaced evenly in octaves.** Every point counts the same, so linear spacing gives the
  treble far too much weight.
- **Align the target yourself.** The engine does not shift any curve: a level offset from the target counts as an error.
- **Smooth all curves the same way.** A raw curve has narrow dips that no EQ can or should fix.

| Option | What it does |
|---|---|
| `--preset NAME` | Grade a built-in example |
| `--input PATH` | Grade a JSON file |
| `--list-presets` | Print the presets |
| `--json` | Print the whole report as JSON, including the YAML and the linter result. Wins over `--emit-yaml` |
| `--emit-yaml` | Print only the CamillaDSP YAML |

The exit status is 0 for every finished analysis, **also for a regression**, and 2 for unsafe or invalid input. A script has to read
`recommended_action`, not the exit status.

## Grades

```text
score = 100 - 10 * after_rms_db + 2 * rms_improvement_db
```

The improvement is held to -5 to +5 dB and the score to 0 to 100, rounded to 0.1.

| Grade | Score | Meaning |
|---|---|---|
| `A` | 90 or more | Close to the target |
| `B` | 75 or more | Good; the bands show what is left |
| `C` | 60 or more | Usable, but far from the target |
| `D` | below 60 | Poor match; look at the room and the placement before you add EQ |
| `FAIL_REGRESS` | at most 40 | The RMS error rose by more than 0.5 dB; the score is capped |

The first action that applies is recommended:

| Action | When | What to do |
|---|---|---|
| `ROLLBACK_IMMEDIATELY` | Regression | Load the rollback, then plan smaller cuts |
| `RE_MEASURE_MIC_SHIFT` | Mic shift suspected, no regression | Put the microphone back and repeat the second sweep |
| `ACCEPT_WITH_NOTES` | Any other finding, or grade C or D | Read the findings before you keep it |
| `ACCEPT_CALIBRATION` | Grade A or B and no finding | Keep it |

## Read the bands

| Band | Range |
|---|---|
| `sub_bass` | 20 Hz to below 80 Hz |
| `midbass` | 80 Hz to below 250 Hz |
| `midrange` | 250 Hz to below 2000 Hz |
| `treble` | 2000 Hz to 20000 Hz |

- **RMS error** is the typical distance from the target. `rms_improvement_db` is before minus after, so positive is better.
- **Peak excess** is how far the highest point is above the target. In a garage that is usually a room mode, and it is what you hear
  as boom.
- A band without points has `null` for its values.

The grade comes from the full band, so a large gain in the bass can hide a loss elsewhere. In the boost example the grade is A while
the midrange got worse. A band that lost more than 0.5 dB is named in the notes, but does not change the action.

## Findings

| Code | Severity | Trigger |
|---|---|---|
| `CALIBRATION_REGRESSION_ROLLBACK` | critical | The full-band RMS error rose by more than 0.5 dB |
| `MIC_SHIFT_SUSPECTED` | warning | From 4000 Hz up, the mean or largest change is above 3.0 dB, and no filter is at 2000 Hz or above |
| `UNEXPECTED_BOOST_DETECTED` | warning | Any point got more than 1.5 dB louder |
| `NEW_DEEP_DIP_INTRODUCED` | warning | A point is 4.0 dB or more below the target and fell by 3.5 dB or more |
| `HEADROOM_COST_EXCESSIVE` | warning | The mean of `max(0, before - after)` over all points is above 12.0 dB |

`total_filter_cut_db` in the report is the sum of all filter cuts. It is for information and triggers nothing.

### Catch a mic shift

Treble has short wavelengths: at 10 kHz one is about 34 mm. A microphone that moved or turned slightly changes the treble while the
bass stays the same. If no filter works up there, the EQ cannot be the reason. Mark the position on the floor and the height on the
stand, keep the angle, and repeat the sweep. Do not correct the treble from such a pair.

The rule only looks at the frequencies of the filters. A high shelf just below 2000 Hz does change the treble and can cause a false
alarm.

### Other causes of an unexpected boost

Cuts cannot raise the level. Look for a changed volume or sweep level, a moved microphone, an open garage door, or a second EQ that
is still active.

## The configuration

With every action except the rollback, the YAML holds your cuts and a limiter as the last filter. After a suspected mic shift it is
provisional. With `ROLLBACK_IMMEDIATELY` it holds a `Gain` of 0 dB and the limiter, and none of the filters.

- The [DSP linter](dsp-linter.md) checks every configuration. One with a violation or a warning is not given out.
- It is a plain stereo configuration. **It has no crossover and no high-pass**, so do not load it as it is on an active speaker or a
  subwoofer: copy only the filters into your own configuration.
- `hw:PLAYBACK_PLACEHOLDER` and `hw:CAPTURE_PLACEHOLDER` have to be replaced by your devices.
- The rollback removes EQ and does not restore an earlier one. Without the cuts it can play **louder**, so turn the volume down first.
- Check the file with `camilladsp --check` before you load it.

## Safety bounds

These are refused with an error in Python and exit status 2 on the command line:

- fewer than 5 points, curves of different lengths, or frequencies that do not strictly increase
- a frequency of a point or a filter outside 20 to 20000 Hz, or at half the sample rate or above
- `allow_positive_eq_filters` with any value but `false`
- a filter with a gain above 0 dB or below -40 dB
- a shelf with a `q` above 0.7071, which would overshoot into a boost. Write 0.7071 and not 0.70711
- a peaking filter with a `q` outside 0.1 to 30
- a limiter outside -12.0 to -0.1 dBFS
- a sample rate other than 44100, 48000, 88200, 96000, 176400 or 192000 Hz
- NaN, infinity, text or true/false in place of a number
- a filter with missing, unknown or repeated names or fields, or more than 48 filters
- an unknown preset or input field

The reasons behind the limits are in the [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

## From Python

```python
from garage_audio.calibration_verification_grade_engine import verify_preset

report = verify_preset('overcut_regression_rollback')
print(report['grade'], report['recommended_action'])
```

`verify_calibration(frequencies_hz, before_db, after_db, target_db, applied_filters)` takes your own curves. A refusal raises
`CalibrationVerificationError`, a `ValueError` with a stable `code`.
