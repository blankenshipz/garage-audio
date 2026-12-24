# Noise floor advisor

A garage is rarely quiet: a fan runs, the bay door is open, or someone starts a saw. The noise floor advisor answers three
questions about that: how loud is the background, what of the music does it mask, and is it safe to keep listening. The code
is in `garage_audio/noise_floor_advisor.py` (standard library only). There are four ways to use it:

- **Command:** `garage-audio noise-floor floor`, `garage-audio noise-floor exposure` and `garage-audio noise-floor audit`. Each
  reads one JSON object from a file, or from standard input with `-`, and prints a summary, or with `--json` the whole
  result. The exit status is 0 for the status `pass` or `warn`; 1 for the status `fail`, or if a file cannot be read or is
  not JSON; and 2 for a usage error or a refused value. `audit` takes the whole JSON result of one of the other two. It
  passes a genuine result with a warning, and so with 0, even if that has the status `fail` ([audit](#audit)).
- **Agent harness operations:** `noise_floor.evaluate`, `noise_floor.session_exposure` and `noise_floor.audit_plan`. MCP
  clients call them through `garage_operation`, with the name as `operation` and the arguments as `args`. They need an
  operator session. The [API contract](../API_CONTRACT.md#noise-floor-operations) lists the arguments and results.
- **Ops MCP tools:** `noise_floor_assess`, `noise_exposure_plan` and `noise_plan_audit`
  ([MCP guide](guides/mcp.md#blind-listening-tests-garage-climate-and-shop-noise)).
- **Python:** see [below](#functions).

It is read-only: it plays nothing, records nothing, opens no file or device and applies nothing. Every result is marked
`"applied": false` and `"live_sound_changed": false`. It calculates from the values you give it and measures nothing.

## Safety rules

- **Never turn the speakers up against tool noise.** More level does not remove the noise; it only adds to the dose. From
  80 dBA of noise the advisor counts loud tools as running: pause the music and wear hearing protection.
- **Trims are cuts only.** Every trim is 0 dB or below.
- **85 dBA is the ceiling.** That is the recommended exposure limit (REL) of NIOSH for 8 hours. `safe_ceiling_dba` can be
  lowered but never raised.
- **Music plays for at most 4 hours.** A longer session is refused, and so is a day with more than 240 minutes of music.
- **Hearing protection comes before music.** If you have to raise your voice to talk at arm's length, assume that you need it.

This is no medical advice and no workplace noise assessment.

## Functions

| Function | Answers |
|---|---|
| `evaluate_noise_floor` | How loud the noise is, what it masks, and the noise dose of one session over it |
| `compute_session_exposure` | The dose of a day of several segments, and how long music may still play |
| `noise_presets` | The [presets](#presets) with their levels |
| `audit_noise_plan` | Whether a result of the first two is genuine and unchanged |

`noise_presets` takes nothing, the others take one dict. The first two refuse bad input with a `NoiseFloorAdvisorError`; the
[audit](#audit) never raises.

## Input

`None` (`null`) stands for a value that is not given. A text, `true`, NaN, an infinity or a number outside the limits is
refused, and so is an unknown field. All levels are those at the ear of the listener.

### Noise floor

For `evaluate_noise_floor`. Give exactly one of the first three:

| Field | Limits | Default |
|---|---|---|
| `preset` | One of the [presets](#presets) | |
| `octave_bands_db`, unweighted | 8 levels of 0 to 140 dB | |
| `ambient_dba` | 0 to 140 dBA | |
| `ambient_dbc`, from a meter; not with a preset | 0 to 140 dBC | From the octave bands |
| `target_listening_dba`, the level of the music | 30 to 110 dBA | 75 |
| `session_minutes` | Above 0, to 240 | 60 |
| `safe_ceiling_dba` | 30 to 85 dBA | 85 |

`octave_bands_db` is a list from 63 Hz to 8 kHz, or an object with the names `"63"`, `"125"`, `"250"`, `"500"`, `"1000"`,
`"2000"`, `"4000"` and `"8000"`. All eight are required.

An `ambient_dbc` more than 3 dB below `ambient_dba`, or below the C-weighted level of the octave bands, is impossible and is
refused.

### Session

For `compute_session_exposure`:

| Field | Limits | Default |
|---|---|---|
| `segments` | A list of 1 to 32 segments, 960 minutes in all | Required |
| `target_spl_dba`, the level at the ear for the time that remains | 30 to 110 dBA | 75 |
| `hearing_protection_nrr`, for segments without their own | 0 to 40 dB | No protection |

Each segment has `minutes` and exactly one of `level_dba`, `preset` and `octave_bands_db`:

| Field | Limits |
|---|---|
| `label` | A text of 1 to 64 characters |
| `minutes` | Above 0, to 960 |
| `level_dba`, the noise | 0 to 140 dBA |
| `preset` | One of the [presets](#presets) |
| `octave_bands_db` | As above |
| `music_dba`, added to the noise | 0 to 140 dBA |
| `hearing_protection_nrr` | 0 to 40 dB |

Only segments with `music_dba` count towards the 4 hours of music.

## Presets

Levels per octave band in dB, unweighted:

| Preset | 63 | 125 | 250 | 500 | 1k | 2k | 4k | 8k | dBA | dBC |
|---|---|---|---|---|---|---|---|---|---|---|
| `idle_garage` | 52 | 45 | 40 | 37 | 35 | 32 | 28 | 24 | 40.5 | 52.6 |
| `mini_split_hvac` | 62 | 56 | 50 | 45 | 41 | 37 | 32 | 27 | 48.1 | 62.7 |
| `box_fan` | 58 | 60 | 59 | 57 | 54 | 50 | 45 | 38 | 59.0 | 65.0 |
| `open_bay_street` | 72 | 68 | 62 | 58 | 57 | 53 | 47 | 40 | 61.9 | 73.5 |
| `dust_collector` | 80 | 82 | 84 | 84 | 82 | 79 | 75 | 70 | 86.7 | 90.0 |
| `air_compressor` | 84 | 86 | 85 | 82 | 79 | 76 | 72 | 67 | 84.6 | 90.8 |
| `table_saw` | 76 | 78 | 82 | 86 | 90 | 93 | 93 | 89 | 98.4 | 97.5 |

These are typical estimates, not measurements. A real tool can easily be 10 dB louder. Measure yours with a sound level
meter at the place where you stand.

## Formulas

**Sum of levels.** Levels add as energy, so two equal sources give 3 dB more, not twice the number:

```text
L = 10 * log10(sum(10^(L_i / 10)))
```

**A and C weighting**, added to each octave band before the sum:

| | 63 | 125 | 250 | 500 | 1k | 2k | 4k | 8k |
|---|---|---|---|---|---|---|---|---|
| A | -26.2 | -16.1 | -8.6 | -3.2 | 0 | 1.2 | 1.0 | -1.1 |
| C | -0.8 | -0.2 | 0 | 0 | 0 | -0.2 | -0.8 | -3.0 |

**Rumble** is dBC minus dBA. A high value means that most of the energy is in the bass.

**Combined level** is the sum of the noise and the music, both in dBA.

**Allowed time and dose**, from the REL of NIOSH with its 3 dB exchange rate:

```text
allowed minutes = 480 / 2^((L - 85) / 3)
dose % = 100 * minutes / allowed minutes
```

| Level | Allowed time |
|---|---|
| 82 dBA | 16 hours |
| 85 dBA | 8 hours |
| 88 dBA | 4 hours |
| 91 dBA | 2 hours |
| 94 dBA | 1 hour |
| 97 dBA | 30 minutes |
| 100 dBA | 15 minutes |

The doses of a day add up. Levels below 80 dBA are counted too, which is on the safe side.

**Time-weighted average**, the steady level that gives the same dose in 8 hours:

```text
TWA = 85 + 3 * log2(dose / 100), never below 0
```

**Hearing protection.** The noise reduction rating (NRR) on the package comes from a laboratory. For an A-weighted level it is
derated:

```text
reduction = (NRR - 7) / 2, never below 0
```

An NRR of 33 counts as 13 dB, and one of 7 or less as nothing.

### NC rating

The noise criterion (NC) is one number for the background, found with the tangent method: the lowest curve that no octave
band exceeds. The band that touches the curve is the `governing_band_hz`. Between the curves, whole numbers are interpolated
per band and rounded up. The result is `below NC-15` or `above NC-70` outside of the table.

| Curve | 63 | 125 | 250 | 500 | 1k | 2k | 4k | 8k |
|---|---|---|---|---|---|---|---|---|
| NC-15 | 47 | 36 | 29 | 22 | 17 | 14 | 12 | 11 |
| NC-20 | 51 | 40 | 33 | 26 | 22 | 19 | 17 | 16 |
| NC-25 | 54 | 44 | 37 | 31 | 27 | 24 | 22 | 21 |
| NC-30 | 57 | 48 | 41 | 35 | 31 | 29 | 28 | 27 |
| NC-35 | 60 | 52 | 45 | 40 | 36 | 34 | 33 | 32 |
| NC-40 | 64 | 56 | 50 | 45 | 41 | 39 | 38 | 37 |
| NC-45 | 67 | 60 | 54 | 49 | 46 | 44 | 43 | 42 |
| NC-50 | 71 | 64 | 58 | 54 | 51 | 49 | 48 | 47 |
| NC-55 | 74 | 67 | 62 | 58 | 56 | 54 | 53 | 52 |
| NC-60 | 77 | 71 | 67 | 63 | 61 | 59 | 58 | 57 |
| NC-65 | 80 | 75 | 71 | 68 | 66 | 64 | 63 | 62 |
| NC-70 | 83 | 79 | 75 | 72 | 71 | 70 | 69 | 68 |

With only `ambient_dba` there is no NC rating and no margin per band.

## Thresholds

For `evaluate_noise_floor`:

| Check | Warning | Fail |
|---|---|---|
| `tool_noise` | None | Noise of 80 dBA or more |
| `niosh_dose` | None | Dose above 100 % |
| `combined_level` | Noise and music at 85 dBA or more, or above `safe_ceiling_dba` | None |
| `noise_criterion` | None; for information | None |
| `rumble` | dBC minus dBA above 20 dB | None |
| `dynamic_range` | Less than 20 dB between the noise and the ceiling | None |
| `masking` | The music is less than 10 dB above the noise, in a band or as a whole | None |

For `compute_session_exposure`:

| Check | Warning | Fail |
|---|---|---|
| `niosh_dose` | None | Dose above 100 %, behind the stated protection |
| `tool_noise` | None | Noise that is still 80 dBA or more at the ear |
| `segment_levels` | 85 dBA or more at the ear | None |
| `hearing_protection` | An NRR of 7 or less, or a day that is only within the dose because of the protection | None |
| `remaining_time` | None; for information | None |

The `status` is that of the worst check, and `ok` is `false` if any check fails. A check without its input is `skipped`.

`recommended_trim_db` is the cut of the music that brings noise and music together below the ceiling, and in
`evaluate_noise_floor` also within the dose. It is -60 if the music should be paused; `pause_music_recommended` is then
`true`. In a session each segment has its own trim, and the deepest one stands beside the total.

`remaining_safe_minutes` of a session is the shortest of three: what is left of the dose at `target_spl_dba`, of the 4 hours of
music, and of the 8-hour day. In `evaluate_noise_floor` the one for music is `remaining_playback_minutes`. It is 0 whenever
`pause_music_recommended` is `true`; `remaining_safe_minutes` then only says how long the noise dose lasts. The advice to use
a limiter is given only if the music may go on.

## Examples

Each example has the input and the parts of the result that matter. Decimals are rounded.

### Quiet garage with music

`evaluate_noise_floor`:

<!-- example: evaluate_noise_floor -->
```json
{"preset": "idle_garage", "target_listening_dba": 75, "session_minutes": 120}
```

```json
{
  "applied": false,
  "live_sound_changed": false,
  "status": "pass",
  "ambient_is_estimate": true,
  "ambient_dba": 40.48,
  "nc": {"rating": 34, "label": "NC-34", "governing_band_hz": 1000},
  "dynamic_range_window_db": 44.5,
  "combined_leq_dba": 75.0,
  "dose_pct": 2.48,
  "remaining_playback_minutes": 120,
  "recommended_trim_db": 0
}
```

The noise adds nothing to the level of the music. After two hours, two more are left of the 4-hour cap.

### Mini-split and quiet music

<!-- example: evaluate_noise_floor -->
```json
{"preset": "mini_split_hvac", "target_listening_dba": 65}
```

```json
{
  "status": "warn",
  "ambient_dba": 48.07,
  "nc": {"label": "NC-40", "governing_band_hz": 125},
  "c_minus_a_db": 14.6,
  "broadband_margin_db": 16.9,
  "recommended_trim_db": 0,
  "warnings": [
    "The noise is less than 10 dB below the listening level or above it at 63, 125 Hz and masks the music there."
  ]
}
```

The hum hides some of the bass. Accept that, or set the unit to a lower fan speed. A bass boost would be the wrong answer.

### Box fan

<!-- example: evaluate_noise_floor -->
```json
{"preset": "box_fan", "target_listening_dba": 68}
```

```json
{
  "status": "warn",
  "ambient_dba": 59.05,
  "nc": {"label": "NC-54", "governing_band_hz": 500},
  "broadband_margin_db": 8.95,
  "recommended_trim_db": 0,
  "warnings": [
    "The noise is less than 10 dB below the listening level or above it at 125, 250 Hz and masks the music there.",
    "The listening level is only 9.0 dB above the noise as a whole."
  ]
}
```

Move the fan away from the listener, or run it slower.

### Street rumble through the open bay

Measured with a meter that shows both weightings:

<!-- example: evaluate_noise_floor -->
```json
{"ambient_dba": 54, "ambient_dbc": 76, "target_listening_dba": 75}
```

```json
{
  "status": "warn",
  "nc": {"rating": null, "label": null},
  "c_minus_a_db": 22,
  "masking_margins": null,
  "warnings": ["The C-weighted level is 22.0 dB above the A-weighted one: strong low-frequency rumble."]
}
```

Close the door if you can. Thin absorbers do nothing against rumble; see the [treatment planner](treatment-planner.md).

### Too loud for too long

<!-- example: evaluate_noise_floor -->
```json
{"ambient_dba": 55, "target_listening_dba": 88, "session_minutes": 120}
```

```json
{
  "status": "warn",
  "combined_leq_dba": 88.0,
  "niosh_allowed_minutes": 239.9,
  "dose_pct": 50.0,
  "recommended_trim_db": -3.1,
  "pause_music_recommended": false,
  "hearing_protection_recommended": true
}
```

Two hours use half of the dose of the day. Turn the music down by at least 3.1 dB.

### Dust collector running

<!-- example: evaluate_noise_floor -->
```json
{"preset": "dust_collector"}
```

```json
{
  "ok": false,
  "status": "fail",
  "ambient_dba": 86.72,
  "nc": {"rating": null, "label": "above NC-70"},
  "dose_pct": 19.9,
  "remaining_playback_minutes": 0,
  "recommended_trim_db": -60,
  "pause_music_recommended": true,
  "hearing_protection_recommended": true,
  "violations": ["The noise alone is 86.7 dBA: loud tools are running."]
}
```

It fails although an hour is within the dose. Pause the music and wear protection until the collector is off.

### Table saw

<!-- example: evaluate_noise_floor -->
```json
{"preset": "table_saw", "session_minutes": 30}
```

```json
{
  "ok": false,
  "status": "fail",
  "ambient_dba": 98.43,
  "niosh_allowed_minutes": 21.4,
  "dose_pct": 139.9,
  "remaining_playback_minutes": 0,
  "recommended_trim_db": -60,
  "pause_music_recommended": true,
  "hearing_protection_recommended": true
}
```

Without protection, half an hour of cutting is more than a whole day allows. You also have to hear the saw and other people.

### A day in the shop

`compute_session_exposure`:

<!-- example: compute_session_exposure -->
```json
{
  "segments": [
    {"label": "dust collector", "minutes": 30, "preset": "dust_collector"},
    {"label": "quiet work with music", "minutes": 90, "preset": "idle_garage", "music_dba": 75},
    {"label": "compressor", "minutes": 15, "preset": "air_compressor"}
  ]
}
```

```json
{
  "ok": false,
  "status": "fail",
  "segments": [
    {"level_dba": 86.72, "dose_pct": 9.30, "unprotected_tool_noise": true},
    {"level_dba": 75.00, "dose_pct": 1.86, "unprotected_tool_noise": false},
    {"level_dba": 84.56, "dose_pct": 2.82, "unprotected_tool_noise": true}
  ],
  "total_minutes": 135,
  "music_minutes": 90,
  "dose_pct": 13.98,
  "twa_dba": 76.5,
  "remaining_safe_minutes": 150,
  "remaining_limited_by": "playback_cap",
  "pause_music_recommended": true,
  "violations": ["Noise of 80 dBA or more reaches the ear in: dust collector, compressor."]
}
```

The dose of the day is small. It fails because the tools ran without stated hearing protection.

### With hearing protection

<!-- example: compute_session_exposure -->
```json
{
  "segments": [
    {"label": "sanding", "minutes": 120, "level_dba": 92, "hearing_protection_nrr": 33},
    {"label": "music", "minutes": 60, "level_dba": 45, "music_dba": 75}
  ]
}
```

```json
{
  "ok": true,
  "status": "warn",
  "segments": [
    {"protection_derated_db": 13, "protected_level_dba": 79, "dose_pct": 126.0, "protected_dose_pct": 6.25},
    {"protection_derated_db": 0, "protected_level_dba": 75.0}
  ],
  "dose_pct": 127.2,
  "protected_dose_pct": 7.49,
  "remaining_safe_minutes": 180,
  "remaining_limited_by": "playback_cap",
  "warnings": ["Without the hearing protection the dose would be 127 %."]
}
```

The day is only safe with the protection on, and well fitted, for the whole two hours.

## Audit

`audit_noise_plan` works everything out again from the `inputs` in a result, also after the result went through JSON:

```python
from garage_audio import noise_floor_advisor

report = noise_floor_advisor.evaluate_noise_floor({'preset': 'box_fan', 'target_listening_dba': 68})
audit = noise_floor_advisor.audit_noise_plan(report)
```

| Check | Fails if |
|---|---|
| `structure` | The result is unreadable, too large, nested too deeply, has NaN or an infinity, or a field is missing or unknown |
| `read_only` | `applied` or `live_sound_changed` is missing, or is anything but `false` at any depth |
| `cut_only` | A trim, gain, boost, volume or the like is above 0 at any depth |
| `physics` | A figure is not what the inputs give |
| `safety_verdict` | The status or the advice differs, or a risk is hidden |

A failed check makes `ok` `false`. What could not be checked is `skipped`. The audit never raises.

**`ok` means that the result is genuine, not that the garage is safe.** An honest result with the status `fail` passes the
audit with warnings. Look at `recomputed_status` for the plan itself.

## Errors

`NoiseFloorAdvisorError` is a `ValueError` with a `code`: `missing_field`, `unknown_field`, `conflicting_fields`, `too_long` or
`invalid_argument`. `error_payload` turns it into a dict with `code` and `message`.

## Limitations

- **Garbage in, garbage out.** Nothing is measured, and the audit cannot tell whether the inputs are what was really there.
- **Only what you state is in the dose.** The drive, the lawn mower and the job count for your ears as well.
- **An average hides impulses.** Hammering, a nail gun or a dropped sheet of steel can do harm at a small dose. Peak levels
  are not in the model.
- **The dose limits a risk, it does not remove it.** 85 dBA was chosen for work, not for leisure, and some ears are more
  sensitive. Ringing or dull hearing afterwards means it was too loud.
- **Protection varies a lot.** The derating is a rule of thumb. A bad fit, safety glasses under the cushions or a short break
  can cost most of the effect.
- **Masking is a rough indication.** A broadband listening level is compared with the noise in each band; the spectrum of the
  music is not known.
- **Sound below the 63 Hz band is not in the octave bands.** A measured `ambient_dbc` contains it.
- **How loud the system can play is another question.** See the [loudness planner](loudness-planner.md) for that, and the
  [limiter advisor](limiter-advisor.md) for peaks.
