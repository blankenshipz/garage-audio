# Measurement QA

`garage-audio mic-check` answers three questions before a correction is built on a measurement: is the microphone's
calibration file usable, is a sweep clean enough, and do repeated sweeps agree. The code is in
`garage_audio/measurement_qa.py` (standard library only).

**The safety rule: a sweep played above -12 dBFS always fails.** The ceiling is fixed; no option raises it.

It is read-only: it never opens an audio device, plays nothing, records nothing, writes nothing and applies nothing.
Every report is marked `"applied": false`. It judges the numbers and files you give it. It does not measure, and it
cannot stop a sweep that another program plays.

What was not given is reported as `skipped`, never as passed.

For the measurement itself, see the [measurement workflow](measurement-workflow.md).

## Quick start

```sh
garage-audio mic-check calibration --file umik-90deg.txt --expected-orientation 90deg
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
garage-audio mic-check session --session-json session.json --calibration-file umik-90deg.txt
```

## Verdicts

Every check is `pass`, `warn`, `fail` or `skipped`. The verdict of a report is its worst check; `skipped` does not
count. `ok` is `false` only for `fail`.

In the tables below, a value exactly on a limit is still on the better side. The only exception is the input peak that is
too high, where the limit itself already counts.

## Calibration file

`mic-check calibration` reads the text files of REW, the UMIK-1 and similar microphones, usually `.txt` or `.cal`. The
contents count, not the file extension.

```text
"Sens Factor =-1.378dB, 90deg"
20.000	-0.42
21.250	-0.35
```

- A row is a frequency in Hz and an offset in dB, separated by spaces, tabs or a comma. A third column (phase) must be a
  number and is otherwise ignored.
- Lines that start with `*`, `#`, `//` or `;` are comments, and headings before the first row are allowed. Both are
  searched for the Sens Factor and the orientation.
- A line that starts with a number is a row, not a heading, also before the first valid row. If it is not a valid row, it
  is malformed. Only a line with the Sens Factor or an orientation, such as `90 deg`, may start with a number.
- A line with `nan` or `inf` as a column is never a heading, unless it has the Sens Factor. It is a non-finite row and
  fails `row_format`.
- Numbers need a decimal point. Rows with decimal commas are malformed or misread.
- The file must be plain text of at most 4 MiB, in UTF-8 or Latin-1.

### Orientation

A microphone has one calibration for pointing at the speaker (0°) and another for pointing at the ceiling (90°). They
differ in the treble.

| Detected | From a heading or comment with |
|---|---|
| `0deg` | `0deg`, `0 degrees`, `0°`, `on-axis` |
| `90deg` | `90deg`, `90 degrees`, `90°`, `vertical` |

Only the contents are searched, not the file name. With `--expected-orientation`, the other orientation fails; a file that
states none, or both, gives a warning. Without the option, the check is skipped.

### Checks

| Check | Warning | Failure |
|---|---|---|
| `sens_factor` | More than 15 dB from 0 | More than 30 dB from 0, or a header without a usable value. Skipped without a header |
| `orientation` | Expected, but not stated or ambiguous | Not the expected one |
| `row_format` | | A malformed or non-finite row |
| `row_count` | Fewer than 20 points | Fewer than 10 points |
| `coverage_low` | Starts above 20 Hz | Starts above 25 Hz |
| `coverage_high` | Ends below 20 kHz | Ends below 18 kHz |
| `monotonic` | | A frequency is not above 0, or not above the one before it |
| `offset_bounds` | An offset more than 15 dB from 0 | More than 25 dB from 0 |
| `offset_steps` | More than 3 dB between neighbouring points | More than 6 dB |

Without a single usable row, the checks from `coverage_low` on are missing from the report, and `row_count` fails.

## Sweep quality

`mic-check sweep` needs the playback level and the highest level at the microphone input. Everything else is optional, but
without a noise floor or bands the signal-to-noise ratio is unknown.

| Check | Warning | Failure | Recommendation |
|---|---|---|---|
| `playback_level` | | Above -12 dBFS. Also sets `safety_violation` | Keep the sweep at or below -12 dBFS |
| `input_overload` | Peak at -3 dBFS or above | Peak at -0.5 dBFS or above: clipped or about to clip | Lower the microphone preamp gain |
| `input_level` | Peak below -35 dBFS | Peak below -45 dBFS | Raise the preamp gain, or move the microphone closer |
| `snr_broadband` | Below 25 dB | Below 15 dB | Reduce the ambient noise, close the garage door |
| `snr_` and the band | Below 25 dB | Below 15 dB | The same |
| `loopback_drift` | More than 0.5 ms either way | More than 2 ms | Use a loopback reference, and one clock for playback and capture |
| `timing_jitter` | More than 0.5 ms either way | More than 2 ms | The same |
| `thd` | More than 2 % | More than 5 % | Lower the playback level, look for rattles or an overdriven stage |
| `unknown_fields` | The sweep or a band has a field that nothing reads. Missing from the report if there is none | | Correct or remove the unknown fields |

If the input is too quiet, raise the preamp gain or move the microphone. **Never raise the sweep above -12 dBFS.**

The broadband ratio is `peak_input_dbfs - noise_floor_dbfs`. It compares a peak with a noise level, so it is only a rough
value.

### Bands

| Band | Range |
|---|---|
| `sub_bass` | 20 to 80 Hz |
| `bass` | 80 to 250 Hz |
| `mid` | 250 Hz to 4 kHz |
| `treble` | 4 to 20 kHz |

The ranges say what the levels should cover; the audit does not calculate them from a recording. Each band is optional
and has at least one of these:

| Fields | Used for |
|---|---|
| `signal_db` and `noise_db`, always together | The ratio, and the level for the session |
| `snr_db` | The ratio. If both are given, the lower one counts |
| `level_db` | The level for the session, before `signal_db`. It gives no ratio |

### Sweep object

`--sweep-json` takes all values as one object. Only the first two are required:

```json
{
  "label": "take-1",
  "playback_level_dbfs": -18,
  "peak_input_dbfs": -14,
  "noise_floor_dbfs": -58,
  "loopback_drift_ms": 0.1,
  "timing_jitter_ms": 0.05,
  "thd_pct": 0.8,
  "bands": {
    "bass": {"signal_db": 74, "noise_db": 38},
    "mid": {"signal_db": 72, "noise_db": 30}
  }
}
```

A label is printable text of at most 64 characters; `sweep_id` is used if there is none.

Unknown fields of the sweep or of a band are not used, but they give a warning, because they are often misspelled
measurements. With `noise_floor_db` instead of `noise_floor_dbfs`, and `snr` in the band `mid`:

```text
  [warn] 2 unknown fields were not used: 'bands.mid.snr', 'noise_floor_db'
```

The warning names at most 8 of them. An unknown band is refused.

## Session repeatability

`mic-check session` checks 2 to 16 sweeps of the **same** setup: same seat, same microphone position, same levels. It
takes a list of [sweep objects](#sweep-object), or an object with that list as `sweeps`. Sweeps of different seats differ
by nature and do not belong in one session.

Every sweep is checked on its own first, and its findings become those of the session. Then the levels are compared:

| Check | Warning | Failure |
|---|---|---|
| Sample standard deviation of a band | More than 1.5 dB | More than 3 dB |
| Range of a band: from its lowest to its highest sweep | More than 1.5 dB | More than 3 dB |
| Distance of one sweep from the median of a band | More than 1.5 dB | More than 3 dB |

- The range counts for any number of sweeps. It is never smaller than the standard deviation, so it decides the `status`
  of the band. More sweeps do not hide two groups that are far apart.
- A band is compared if at least two sweeps have a level for it, from `level_db` or `signal_db`.
- `broadband` compares the input peaks. It is always checked, but left out of the report if it agrees and the compared
  bands cover every sweep.
- `outlier_sweeps` names each sweep that is too far from the median, once, with its worst band. `index` counts from 0,
  the text output from 1.
- With two sweeps, both are equally far from the median, so the audit cannot tell which one is wrong. Take three or more.

With `--calibration-file`, the findings of the calibration count as well: a failed calibration fails the session.

### Ready for PEQ

`ready_for_peq` is `true` if nothing failed (no sweep, no comparison and no calibration, if one was given) and at least
one sweep has a signal-to-noise ratio, broadband or of a band.

Without any ratio, nobody knows whether the sweeps are above the noise. The session is then not ready, with a warning. It
is not a failure, so `ok` stays `true` and the exit status is 0:

```text
Measurement session: WARN
  Ready for PEQ: NO, 3 sweeps, calibration not given
  broadband: standard deviation 0 dB over 3 sweeps [pass]
Warning: No sweep has a signal-to-noise ratio, so the session is not ready for PEQ
Recommended: Measure the noise floor and give it as noise_floor_dbfs, or a ratio per band
```

**Other warnings do not prevent it**, and neither does a missing calibration file, for which `calibration_verdict` is
`null`. The one exception is a calibration report, given from Python or by an agent, that is incomplete or contradicts
itself: its verdict is `unverified`, and the session is not ready. Read the warnings before you build a correction.

It says that the measurement is good enough, not that a correction is safe. For the way from there to a filter, see
[guided room tuning](guided-room-tuning.md).

## Commands

| Action | What it does |
|---|---|
| `calibration` | Checks a calibration file |
| `sweep` | Checks the levels, noise and timing of one sweep |
| `session` | Checks 2 to 16 sweeps and how well they agree |

| Option | Action | Meaning |
|---|---|---|
| `--file PATH` | `calibration` | The calibration file. Required |
| `--expected-orientation` | `calibration`, `session` | `0deg` or `90deg`. In a session, it needs `--calibration-file` |
| `--sweep-json JSON_OR_PATH` | `sweep` | A [sweep object](#sweep-object), instead of the options for single values |
| `--playback-level-dbfs DBFS` | `sweep` | Playback level. Required without `--sweep-json` |
| `--peak-input-dbfs DBFS` | `sweep` | Highest level at the microphone input. Required without `--sweep-json` |
| `--noise-floor-dbfs DBFS` | `sweep` | Level at the microphone input without the sweep |
| `--loopback-drift-ms MS` | `sweep` | Drift against the loopback reference |
| `--timing-jitter-ms MS` | `sweep` | Timing jitter |
| `--thd-pct PERCENT` | `sweep` | Total harmonic distortion, at least 0 |
| `--bands-json JSON_OR_PATH` | `sweep` | The [bands](#bands) |
| `--session-json JSON_OR_PATH` | `session` | The sweeps. Required |
| `--calibration-file PATH` | `session` | The calibration file used for the sweeps |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) |

A `JSON_OR_PATH` that starts with `{` or `[` is read as JSON, anything else as a file of at most 4 MiB.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | Success, also with warnings |
| 1 | A check fails, a file cannot be read, or the JSON is invalid, also on the command line |
| 2 | A usage error or a refused value |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`.

## Examples

### Calibration

```sh
garage-audio mic-check calibration --file umik-90deg.txt --expected-orientation 90deg
```

```text
Microphone calibration: PASS
  [pass] Sens Factor is -1.378 dB
  [pass] Orientation is 90deg, expected 90deg
  [pass] Every row is numeric
  [pass] 60 calibration points
  [pass] Lowest frequency is 20 Hz
  [pass] Highest frequency is 20000 Hz
  [pass] Frequencies rise strictly
  [pass] Largest offset is 0.5 dB
  [pass] Largest step between neighbouring points is 0.5 dB
Read-only: nothing was played, recorded or applied. Keep sweep playback at or below -12 dBFS.
```

### Sweep

A sweep that was played too loud and clipped the input. The exit status is 1:

```sh
garage-audio mic-check sweep --playback-level-dbfs -6 --peak-input-dbfs -0.2 \
  --bands-json '{"bass": {"signal_db": 74, "noise_db": 38}}'
```

```text
Sweep quality: FAIL
  [fail] Playback level is -6.0 dBFS, the ceiling is -12 dBFS
  [fail] Input peak is -0.2 dBFS: clipped or about to clip
  [pass] Input peak is -0.2 dBFS
  [pass] Signal-to-noise ratio is 36 dB (bass)
  [skipped] Loopback drift was not given
  [skipped] Timing jitter was not given
  [skipped] Distortion was not given
Recommended: Keep sweep playback level at or below -12 dBFS
Recommended: Lower mic preamp gain
Read-only: nothing was played, recorded or applied. Keep sweep playback at or below -12 dBFS.
```

The input peak appears twice because it is checked for being too high and for being too low.

### Session

Three sweeps, of which the last has 3.7 dB more bass than the median. The exit status is 1:

```sh
garage-audio mic-check session --session-json session.json --calibration-file umik-90deg.txt \
  --expected-orientation 90deg
```

```text
Measurement session: FAIL
  Ready for PEQ: NO, 3 sweeps, calibration pass
  bass: standard deviation 2.22785 dB over 3 sweeps [fail]
  mid: standard deviation 0.1 dB over 3 sweeps [pass]
Violation: Sweeps are up to 4 dB apart, with a standard deviation of 2.22785 dB (bass)
Violation: Sweep 3 (take-3): +3.7 dB from the median of the session (bass)
Recommended: Repeat the sweeps without moving the microphone or changing any level
Recommended: Repeat the outlier sweeps
Read-only: nothing was played, recorded or applied. Keep sweep playback at or below -12 dBFS.
```

To let a script stop at a failed session and keep the report (for one that is only not ready, read `ready_for_peq`):

```sh
garage-audio mic-check session --session-json session.json --json > report.json || exit 1
```

## JSON output

`--json` prints the report itself. For the sweep above, shortened:

```json
{
  "schema_version": 1,
  "ok": false,
  "applied": false,
  "verdict": "fail",
  "safety_violation": true,
  "band_snr_db": {"bass": 36.0},
  "checks": [
    {"name": "playback_level", "status": "fail", "message": "Playback level is -6.0 dBFS, the ceiling is -12 dBFS"}
  ]
}
```

| Report | Fields |
|---|---|
| All | `schema_version`, `ok`, `applied`, `verdict`, `violations`, `warnings`, `recommendations` |
| `calibration` | `summary`, `checks` |
| `summary` | `row_count`, `freq_min_hz`, `freq_max_hz`, `max_abs_offset_db`, `max_step_db`, `sens_factor_db`, `detected_orientation`, `expected_orientation` |
| `sweep` | `safety_violation`, `label`, `metrics`, `band_snr_db`, `checks` |
| `session` | `ready_for_peq`, `safety_violation`, `sweep_count`, `repeatability`, `outlier_sweeps`, `sweep_reports`, `calibration_verdict` |
| Each band of `repeatability` | `std_dev_db`, `median_db`, `sweep_count`, `status` |
| Each of `outlier_sweeps` | `index`, `label`, `band`, `deviation_db`, `status` |

The `status` of a band is the worse one of its standard deviation and its range. The range itself has no field; it is in
the text of the violation or warning.

## From Python

```python
from pathlib import Path
from garage_audio import measurement_qa

calibration = measurement_qa.audit_calibration_file(Path('umik-90deg.txt').read_text(), expected_orientation='90deg')
sweep = {'playback_level_dbfs': -18, 'peak_input_dbfs': -14, 'noise_floor_dbfs': -58}
report = measurement_qa.audit_sweep_quality(sweep)
session = measurement_qa.audit_measurement_session([sweep, sweep, sweep], calibration_report=calibration)
```

| Function | Takes |
|---|---|
| `audit_calibration_file(text_or_rows, *, expected_orientation=None)` | The **text** of a file, not its path, or a list of `(freq_hz, offset_db)` rows or objects with these fields |
| `audit_sweep_quality(sweep)` | A sweep object |
| `audit_measurement_session(sweeps, *, calibration_report=None)` | 2 to 16 sweep objects, and a report of `audit_calibration_file` or the text of a file |

A failed check is a report with `"ok": false`, not an exception. Input that cannot be judged, such as a missing required
value, NaN or an unknown band, raises `MeasurementQAError`, a `ValueError` with a `code`.

## Limitations

- **The audit is only as good as the numbers it gets.** It does not look at a recording, and a wrong playback level is not
  noticed.
- It cannot tell whether a calibration file belongs to your microphone. Compare the serial number yourself.
- Good repeatability does not mean a correct measurement: a microphone in the wrong place repeats well.
- The Sens Factor is checked for plausibility only. No level is converted to dB SPL.
- Apart from the playback ceiling, the limits are rules of thumb.
