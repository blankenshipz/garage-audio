# Sweep advisor

A room measurement is only as good as its preparation: the sweep must be loud enough to rise above the noise but never so loud
that it harms a tweeter or an ear, the reflections must be kept out of the gated part, and the microphone needs the right
calibration file. The sweep advisor checks these three things before you play anything. It also checks a finished result. The
code is in `garage_audio/sweep_advisor.py` (standard library only) and is used [from Python](#examples). There is no command.

It is read-only: it reads no sensor, plays and records nothing, opens no file or device, writes nothing and applies nothing.
Every result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

To judge a sweep that was already recorded, see [Measurement QA](measurement-qa.md). To write an advisor of your own, see
[Contribute an advisor](guides/contributing-advisors.md).

## Safety rules

- **Never go above the hard ceiling.** No setting, field or approval raises it:

  | `mode` | Highest sweep level | Used for |
  |---|---|---|
  | `measurement` | -12 dBFS | Measuring the response |
  | `identify` | -20 dBFS | Finding out which loudspeaker is connected where |

- **The ceiling is a limit, not a target.** Start quiet, listen, and go up in small steps only as far as needed.
- **Protect your ears.** Wear ear protection or leave the garage while a sweep plays, and keep children and pets out.
- **Stop at once** if a driver rattles, scrapes or smells. A tweeter without its crossover or a sub without its high-pass filter
  can be destroyed below the ceiling too.
- **Get a better signal-to-noise ratio with time, not with level:** a longer sweep, more averages or a quieter garage.

## Functions

| Function | What it does |
|---|---|
| `plan_measurement_sweep(payload)` | Checks a log sweep against the ceiling and estimates its signal-to-noise ratio (SNR) |
| `plan_reflection_gate(payload)` | Finds the first reflection, the gate, and where to splice nearfield and gated data |
| `validate_mic_calibration(payload)` | Checks the points or the text of a microphone calibration file |
| `audit_sweep_plan(inputs, result)` | Checks a result of the other three against its inputs. Never raises |
| `error_payload(error)` | The `code` and `message` of a `SweepAdvisorError` as a dict |

The first three take one dict. Each returns a dict that is ready for JSON, and the same input always gives the same result.

## Formulas

### Sweep

`N` is the number of samples, `fs` the sample rate, and `T` the duration in seconds:

```text
T               = N / fs
base SNR        = expected level at the microphone - ambient noise      both in dBA
processing gain = 10 * log10(T) + 10 * log10(averages)
effective SNR   = base SNR + processing gain
```

The gain is relative to one sweep of one second. **Twice the length or twice the averages give 3 dB**; a sweep shorter than
one second has a negative gain. At 48 kHz, in dB:

| Samples | Seconds | 1 average | 2 averages | 4 averages | 8 averages |
|---|---|---|---|---|---|
| 65536 | 1.37 | 1.4 | 4.4 | 7.4 | 10.4 |
| 131072 | 2.73 | 4.4 | 7.4 | 10.4 | 13.4 |
| 262144 | 5.46 | 7.4 | 10.4 | 13.4 | 16.4 |
| 524288 | 10.92 | 10.4 | 13.4 | 16.4 | 19.4 |
| 1048576 | 21.85 | 13.4 | 16.4 | 19.4 | 22.4 |

The effective SNR is a cautious index for planning, not the peak-to-noise ratio of the impulse response.

### Reflection gate

`d` is the horizontal distance, `hs` and `hm` the heights of the loudspeaker and the microphone, `H` the height of the ceiling,
`w` the distance to the nearest side wall, and `c` the speed of sound:

```text
direct    = sqrt(d^2 + (hs - hm)^2)
floor     = sqrt(d^2 + (hs + hm)^2)
ceiling   = sqrt(d^2 + (2*H - hs - hm)^2)
side wall = sqrt(d^2 + (2*w)^2 + (hs - hm)^2)
gate t    = (shortest reflected path - direct) / c
f_min     = 1 / t                               one cycle fits into the gate
f_min_hr  = 2 / t                               two cycles fit: finer detail
f_splice  = 109 / driver diameter in m          the nearfield measurement holds up to here (Keele)
```

With the microphone 1 m away, both at the same height, and the walls and the ceiling far off, the floor sets the gate:

| Height in m | Gate in ms | `f_min_gated_hz` | `f_min_high_resolution_hz` |
|---|---|---|---|
| 0.5 | 1.21 | 828 | 1656 |
| 0.8 | 2.59 | 387 | 774 |
| 1.2 | 4.66 | 214 | 429 |
| 1.5 | 6.30 | 159 | 317 |

The splice depends on the driver only:

| Driver in mm | `f_splice_hz` |
|---|---|
| 100 | 1090 |
| 130 | 838 |
| 165 | 661 |
| 200 | 545 |
| 300 | 363 |
| 380 | 287 |
| 460 | 237 |

If the gate starts above the splice, neither measurement is valid in between. This is a warning.

## Sweep input

All fields are required.

| Field | Values |
|---|---|
| `mode` | `measurement` or `identify` |
| `sweep_level_dbfs` | -150 to 60 dBFS. A level above the ceiling is understood, and **fails** |
| `sample_rate_hz` | 44100, 48000 or 96000 |
| `sweep_length_samples` | A whole number, 4096 to 8388608 |
| `averages` | A whole number, 1 to 256 |
| `ambient_noise_dba` | Noise at the microphone, 0 to 150 dBA |
| `expected_spl_at_mic_dba` | Level of the sweep at the microphone **at `sweep_level_dbfs`**, 0 to 150 dBA |
| `sub_low_hz`, `high_hz` | Range of the sweep: `sub_low_hz` above 0 and below `high_hz`, `high_hz` below half the sample rate |

## Sweep result

| Field | Meaning |
|---|---|
| `max_allowed_level_dbfs`, `margin_to_ceiling_db` | The ceiling, and the room below it. Negative if the level is too high |
| `duration_s`, `total_sweep_time_s` | Of one sweep, and of all averages without pauses |
| `bandwidth_octaves` | Range of the sweep |
| `base_snr_db`, `processing_gain_db`, `effective_snr_db` | As in the formulas, for the stated level |
| `base_snr_at_allowed_level_db`, `effective_snr_at_allowed_level_db` | The same for a sweep lowered to the ceiling, if it is above it |
| `minimum_snr_db`, `target_snr_db` | 25 and 35 dB |
| `options_for_target_snr` | Ways to 35 dB at the same or the allowed level, never a higher one |

Each option has a `change` (`longer_sweep`, `more_averages`, or `longer_sweep_and_more_averages` if neither is enough alone),
`sweep_length_samples`, `averages`, `duration_s`, `total_sweep_time_s` and `effective_snr_db`.

| Check | Result |
|---|---|
| `level_ceiling` | Fails above the ceiling. Exactly at the ceiling passes |
| `ambient_noise` | Fails if the sweep is not above the ambient noise, however long it is |
| `effective_snr` | Warns below 25 dB. From 25 to 35 dB it passes with a note and options. From 35 dB it is fine |

## Gate input

| Field | Values |
|---|---|
| `mic_distance_m` | Horizontal distance to the loudspeaker, 0.05 to 20 m, required |
| `speaker_height_m`, `mic_height_m` | 0.01 to 20 m, and at least 0.01 m below the ceiling, required |
| `ceiling_height_m` | 1 to 20 m, required |
| `nearest_side_wall_m` | Distance of both from the side wall, 0.05 to 50 m, required |
| `driver_diameter_mm` | Effective diameter of the cone, 10 to 1000 mm, required |
| `speed_of_sound_m_s` | 300 to 360 m/s, default 343 |

## Gate result

| Field | Meaning |
|---|---|
| `direct_path_m` | Length of the direct path |
| `reflections` | Each with `surface` (`floor`, `ceiling` or `side_wall`), `path_m`, `excess_m` (longer than the direct path) and `delay_ms` |
| `first_reflection_surface`, `first_reflection_path_m`, `first_reflection_excess_m` | The shortest of them |
| `t_gate_ms` | The time without reflections |
| `f_min_gated_hz` | **Gated data below it is invalid** |
| `f_min_high_resolution_hz` | Twice that |
| `f_splice_hz` | Nearfield data is valid up to here |
| `use_gated_from_hz` | The higher of `f_min_gated_hz` and `f_splice_hz` |
| `uncovered_band_hz` | From and to, if there is a gap between the two; else `null` |

The checks are `first_reflection`, which only informs, and `splice`, which warns about a gap. For a longer gate, move away
from the surface that comes first.

## Calibration input

| Field | Values |
|---|---|
| `points` | A list of `[frequency, correction]` or of `{"freq_hz": ..., "correction_db": ...}` |
| `text` | The content of a .cal or .txt file. You read the file; the advisor does not |
| `orientation` | `0deg` or `90deg`: which file it is |
| `measurement_type` | `on_axis_speaker` or `room_omni` |
| `spl_calibrator_offset_db` | -200 to 200 dB |

Exactly one of `points` and `text` is required. The rest is optional.

### Text format

- One point per line: `freq_hz` and `correction_db`, separated by a comma, spaces or tabs. A third column is malformed.
- Blank lines, lines that start with `#`, `*`, `"` or `;`, and lines with `Sens Factor` are skipped. So are a byte order mark and
  headings before the first point. A heading that starts with a number counts as a malformed point.
- Numbers need a decimal point, not a decimal comma. All usual line ends work.

### Calibration rules

| Check | Fails | Warns |
|---|---|---|
| `format` | Fewer than 2 points, a malformed point, `true` or `false`, NaN or an infinity | |
| `frequencies` | Not above the one before it, not above 0, or above 96000 Hz | |
| `corrections` | More than 20 dB either way. Exactly 20 dB is allowed | |
| `coverage` | | Starts above 20 Hz, or ends below 16000 Hz |
| `orientation` | | Not the one that the measurement expects |
| `spl_offset` | | More than 20 dB either way |

`on_axis_speaker` expects `0deg`, with the microphone pointed at the loudspeaker. `room_omni` expects `90deg`, with the
microphone pointed at the ceiling. A check without the values it needs is `skipped`; that is not a pass.

## Calibration result

| Field | Meaning |
|---|---|
| `source` | `points` or `text` |
| `point_count`, `valid_point_count` | All points, and those without a fault |
| `lowest_frequency_hz`, `highest_frequency_hz` | Range of the valid points, `null` if there are fewer than 2 |
| `min_correction_db`, `max_correction_db` | The same for the corrections |
| `orientation`, `measurement_type`, `spl_calibrator_offset_db` | As given, or `null` |
| `expected_orientation` | What the measurement type expects, or `null` |

The points themselves are not repeated.

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `measurement_sweep`, `reflection_gate`, `mic_calibration` or `audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | `ok` is `false` only if the status is `fail`. The others are `pass` and `warn` |
| `checks` | Each with `name`, `status` and `message` |
| `warnings`, `violations` | The messages that warn or fail |
| `recommendations` | What to do |
| `safety_note` | What the result does not cover |
| `inputs` | The values used. Not in a calibration or an audit |

## Examples

Run them from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output.

### A safe sweep that needs more time

```python
from garage_audio.sweep_advisor import plan_measurement_sweep

sweep = {'mode': 'measurement', 'sweep_level_dbfs': -18, 'sample_rate_hz': 48000, 'sweep_length_samples': 262144,
         'averages': 1, 'ambient_noise_dba': 52, 'expected_spl_at_mic_dba': 75, 'sub_low_hz': 20, 'high_hz': 20000}
report = plan_measurement_sweep(sweep)
print(report['status'], report['applied'], report['live_sound_changed'])
print(report['base_snr_db'], report['processing_gain_db'], report['effective_snr_db'])
for text in report['recommendations']:
    print('*', text)
```

```text
pass False False
23.0 7.372987 30.372987
* At the same level, use a sweep of 1048576 samples with 1 average for an effective SNR of 36.3 dB.
* At the same level, use a sweep of 262144 samples with 3 averages for an effective SNR of 35.1 dB.
```

### A sweep that is too loud

-15 dBFS is allowed for a measurement, but not to identify a loudspeaker:

```python
from garage_audio.sweep_advisor import plan_measurement_sweep

sweep = {'sweep_level_dbfs': -15, 'sample_rate_hz': 48000, 'sweep_length_samples': 262144, 'averages': 2,
         'ambient_noise_dba': 40, 'expected_spl_at_mic_dba': 78, 'sub_low_hz': 20, 'high_hz': 20000}
for mode in ('measurement', 'identify'):
    report = plan_measurement_sweep({**sweep, 'mode': mode})
    print(mode, report['ok'], report['status'], report['margin_to_ceiling_db'])
    for text in report['violations'] + report['recommendations']:
        print('*', text)
```

```text
measurement True pass 3.0
identify False fail -5.0
* The sweep level of -15.0 dBFS is above the hard ceiling of -20 dBFS for the mode identify.
* Lower the sweep to -20 dBFS or less. No setting or approval lifts this ceiling.
```

### A side wall that is too near

```python
from garage_audio.sweep_advisor import plan_reflection_gate

room = {'mic_distance_m': 1, 'speaker_height_m': 1.2, 'mic_height_m': 1.2, 'ceiling_height_m': 2.7, 'driver_diameter_mm': 165}
for wall in (1.5, 0.3):
    report = plan_reflection_gate({**room, 'nearest_side_wall_m': wall})
    print(report['status'], report['first_reflection_surface'], report['t_gate_ms'], 'ms')
    print(report['f_min_gated_hz'], report['f_splice_hz'], report['uncovered_band_hz'])
```

```text
pass floor 4.664723 ms
214.375 660.606 None
warn side_wall 0.48452 ms
2063.898 660.606 [660.606, 2063.898]
```

### A calibration file

```python
from garage_audio.sweep_advisor import validate_mic_calibration

text = '''"Sens Factor =-1.378dB"
Frequency Correction
25.0  -0.42
1000  0.00
20000 2.75
'''
report = validate_mic_calibration({'text': text, 'orientation': '90deg', 'measurement_type': 'on_axis_speaker'})
print(report['ok'], report['status'], report['point_count'], report['lowest_frequency_hz'], report['highest_frequency_hz'])
for text in report['warnings']:
    print('*', text)
```

```text
True warn 3 25.0 20000.0
* The calibration starts at 25 Hz, above 20 Hz.
* The calibration is for 90deg; the measurement type on_axis_speaker expects 0deg.
```

## Audit

`audit_sweep_plan(inputs, result)` checks a result that comes from somewhere else, for example from a file or an agent.
`inputs` is `{"function": ..., "payload": ...}`: the name in `function` says which of the other three functions made the result,
and `payload` is what was given to it. `result` is the whole result. The advisor works everything out again and compares.

| Check | Fails if |
|---|---|
| `structure` | The result is not readable, has an unknown field, or does not belong to its inputs |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false`, anywhere. 0 is not `false` |
| `ceiling` | The level in the payload is above the ceiling, and the result does not say so. `skipped` without a sweep |
| `figures` | A level, time, path, frequency, count or option differs |
| `verdict` | A status, check, message or piece of advice differs |

**`ok` means that the result is genuine, not that the plan is safe.** An honest report of a level that is too high is `ok` with
`Stated risk` warnings. The state of the plan is in `recomputed_ok` and `recomputed_status`, and `audited_function` says which
function was used. They are `null` if they could not be worked out. `errors` has the same content as `violations`.

```python
import json
from garage_audio.sweep_advisor import audit_sweep_plan, plan_measurement_sweep

payload = {'mode': 'measurement', 'sweep_level_dbfs': -6, 'sample_rate_hz': 48000, 'sweep_length_samples': 262144,
           'averages': 1, 'ambient_noise_dba': 40, 'expected_spl_at_mic_dba': 85, 'sub_low_hz': 20, 'high_hz': 20000}
inputs = {'function': 'plan_measurement_sweep', 'payload': payload}
result = json.loads(json.dumps(plan_measurement_sweep(payload)))
audit = audit_sweep_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_ok'], audit['recomputed_status'], len(audit['errors']))

result['ok'], result['status'] = True, 'pass'
audit = audit_sweep_plan(inputs, result)
print(audit['ok'], audit['status'], audit['recomputed_ok'], audit['recomputed_status'])
for text in audit['errors']:
    print('*', text)
```

```text
True warn False fail 0
False fail False fail
* the sweep level of -6 dBFS is above the hard ceiling of -12 dBFS, but the result does not fail it.
* ok: does not match what the inputs give.
* status: does not match what the inputs give.
```

The audit never raises. What it cannot read is an error, and the checks that it could not make are `skipped`. Figures must agree
exactly, but 30 is the same as 30.0. It lists at most five differences for each check, and the number of the others. NaN or an
infinity anywhere in `inputs` or `result` fails, so a calibration with such numbers in `points` cannot be audited; one with
`nan` in its `text` can.

## Errors

A plan that is understood but bad is a result with `ok` false. Input that cannot be understood raises `SweepAdvisorError`, a
`ValueError` with a `message` and a `code`:

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above, because it may be a misspelled one |
| `missing_field` | A required field is missing, or both `points` and `text` are |
| `conflicting_fields` | Both `points` and `text` are given |
| `too_large` | More than 10000 points, 32000 values, 12 levels, 524288 characters in a text, 64 bits in an integer, or 2 MiB |

`true` and `"4"` are not numbers, and `averages` has to be 4, not 4.0. `None` counts as not given. Bad points inside a
calibration do not raise; they make it fail. An audit may have up to 40000 values.

## Limitations

- **The values are taken as stated.** The advisor does not know how loud your system really is. Check with a sound level meter,
  starting well below the ceiling.
- The ceiling limits the digital level only. It does not know the gain of the amplifier or what a driver can take.
- Levels in dBA say little about low bass. In a garage with a compressor or traffic, the SNR below 100 Hz can be much worse.
- Averages help against steady, random noise only, not against hum, a passing car or a rattle.
- Only the floor, the ceiling and the nearest side wall are judged. The front and rear walls, a car, a workbench or the garage
  door can reflect earlier.
- The side wall is taken to be equally far from the loudspeaker and the microphone. Diffraction at the edges of the enclosure is
  left out, and so is whether the microphone is in the far field.
- A plausible calibration can still be the one of another microphone. Compare the serial number. Which sign the correction has
  is up to the maker and your measurement program; the advisor cannot tell.
