# Loudness planner

`garage-audio loudness` works out loudness compensation for quiet listening, and whether your amplifier and speakers
reach a level with headroom to spare. It puts both into one plan and checks that plan against fixed safety limits. The
code is in `garage_audio/loudness_planner.py` (standard library only).

**The safety rule: only cut, never boost.** No filter, limiter threshold or volume is ever above 0 dB. If a level is
not reached, listen at a lower one; do not add gain.

It is read-only: it plays nothing, writes nothing and applies nothing. It does not measure either: all levels are
calculated from the values you give. The CamillaDSP filters in a plan are a preview, marked `"applied": false`.

For the tonal balance you prefer at a normal level, see [target curves](target-curves.md). For peaks and dips caused by
the room, see [room modes, boundary nulls and placement](room-acoustics.md).

## Quick start

```sh
garage-audio loudness contour --listening-spl 60
garage-audio loudness budget --sensitivity 88 --amp-watts 100 --distance-m 3
garage-audio loudness plan --preset late_night
garage-audio loudness plan --preset late_night --amp-watts 50 --thermal-watts 40 --json > plan.json
```

## Why cut instead of boost

At a low level the ear loses bass first, and a little treble. Music mixed at 80 dB therefore sounds thin at 55 dB. ISO
226:2003 describes how much, as contours of equal loudness.

A classic loudness button boosts the bass. That has a price:

| With a bass boost | With cuts |
|---|---|
| Bass that is already near full scale clips digitally | The highest gain is 0 dB, so the filters cannot clip |
| 10 dB more bass needs 10 times the amplifier power there | The bass stays as it was; everything else needs less |
| Every 6 dB doubles the cone excursion, below the port tuning with little to hold it | No extra excursion at the same volume setting |

So the planner leaves the lowest bass alone and lowers the rest. The balance is the same, only quieter.

> **Turning the volume up again undoes the protection.** If the cuts take 10 dB at 1 kHz and you turn the volume up by
> 10 dB, the bass gets those 10 dB as well. A note in the result says how much it is. In a plan,
> `headroom_with_loudness_db` is the margin that is left if you do.

## How the compensation works

1. **Contours.** The level of each contour is calculated at the 29 frequencies of the standard, from 20 Hz to 12.5 kHz.
   At 1 kHz, the level in dB is the loudness in phon by definition.
2. **Difference.** The contour of the listening level is compared with that of the reference level, both relative to
   1 kHz. This difference is multiplied by `strength`.
3. **Down to 0 dB.** The curve is moved down until its highest point is exactly 0 dB, then limited at `max_cut_db`.
4. **Filters.** Two high shelves and two wide peaking cuts are fitted to the curve. `fit_rms_db` is the remaining error.
   With the presets it is below 0.25 dB RMS; single points at 20 Hz and 12.5 kHz can be off by up to about 1 dB.

At or above the reference level, or with a strength of 0, the curve is flat and there are no filters. The same input
always gives the same result.

If the compensation is deeper than `max_cut_db`, it is cut off there: the lowest bass keeps its full advantage and the
upper bass gets less. A note says so. Lower the strength for a more even result.

## How the headroom budget works

| Step | Calculation |
|---|---|
| Distance | `-20 * log10(distance_m)`: -6 dB per doubling |
| Two speakers | `10 * log10(2)`: +3 dB, for signals that differ between left and right |
| Level of 1 W at the seat | Sensitivity + distance + speakers + boundary gain |
| Highest peak | Level of 1 W + `10 * log10(amplifier watts)` |
| Highest continuous level | The same with the smaller of amplifier power and thermal limit |
| Peak of the target | Average target + crest factor |
| Headroom margin | Highest peak + digital attenuation - peak of the target |

- **Powers are per speaker**, and all speakers play.
- **The rated power is the limit for peaks.** Short-term reserves of the amplifier are not counted on.
- **`--pre-attenuation-db` costs margin.** With 6 dB of digital attenuation before the amplifier, full scale reaches
  only a quarter of its power. The target stays the same, so there is 6 dB less to spare.
- **Crest factor** is the distance from the average to the peaks: about 8 to 10 dB for loud modern masters, 12 to 14 dB
  for most music, and up to 20 dB for dynamic recordings.
- **Boundary gain** is 0, 3 or 6 dB: free-standing, close to one wall, or in a corner. It applies to the bass more than
  to the rest, so use 0 if in doubt.

### Risks and advice

| Result | When |
|---|---|
| `clipping_risk` | The peaks need more than the amplifier power, or the margin is below 0 |
| `thermal_overload_risk` | The average needs more than the thermal limit. Only checked with `--thermal-watts` |
| `required_attenuation_db` | How far the target must come down to end both; 0 without a risk |
| `limiter_threshold_dbfs` | Depends on the margin, see below |
| `safe_volume_trim_dbfs` | Highest digital volume at which peaks stay at the limiter threshold and a full-scale programme with the given crest factor stays within the thermal limit |

| Margin | Limiter threshold |
|---|---|
| 6 dB or more | -1 dBFS |
| 3 to 6 dB | -2 dBFS |
| 0 to 3 dB | -3 dBFS |
| Below 0 dB | -3 dBFS minus the deficit, at the lowest -12 dBFS |

## Presets

| `--preset` | Listening and target level | Reference | Strength | Crest factor | For |
|---|---|---|---|---|---|
| `late_night` | 55 dB | 80 dB | 0.75 | 14 dB | Quiet listening while others sleep |
| `garage_background` | 65 dB | 80 dB | 0.6 | 12 dB | Background music, conversation possible |
| `focused_listening` | 75 dB | 83 dB | 0.75 | 15 dB | Dynamic recordings, sitting down |
| `workshop_moderate` | 78 dB | 83 dB | 0.5 | 10 dB | Music over light work, without power tools |

A preset knows nothing about your equipment. Amplifier, speakers and distance have the defaults below until you give
them. Every option wins over the preset, and changes only that one value: with another `--listening-spl`, also give
`--target-spl`.

## Commands

| Action | What it does |
|---|---|
| `contour` | The loudness cuts for a listening level, as a curve and as filters |
| `budget` | How loud the system gets at the seat, and with how much headroom |
| `plan` | Both, with a safety audit |

| Option | Actions | Range | Default |
|---|---|---|---|
| `--listening-spl DB` | `contour`, `plan` | 45 to 85 dB SPL | 65 |
| `--reference-spl DB` | `contour`, `plan` | 70 to 85 dB SPL | 80 |
| `--strength SHARE` | `contour`, `plan` | 0 to 1 | 0.75 |
| `--max-cut-db DB` | `contour`, `plan` | -24 to 0 dB | -12 |
| `--sensitivity DB` | `budget`, `plan` | 70 to 115 dB at 1 W and 1 m | 88 |
| `--amp-watts WATTS` | `budget`, `plan` | Above 0, at most 100000 W per speaker | 100 |
| `--distance-m METRES` | `budget`, `plan` | Above 0, at most 1000 m | 3 |
| `--speaker-count` | `budget`, `plan` | 1 or 2 | 2 |
| `--boundary-db` | `budget`, `plan` | 0, 3 or 6 | 0 |
| `--crest-db DB` | `budget`, `plan` | 6 to 20 dB | 12 |
| `--target-spl DB` | `budget`, `plan` | 40 to 120 dB SPL, average | 78; in `plan` the preset, otherwise the listening level |
| `--thermal-watts WATTS` | `budget`, `plan` | Above 0, at most 100000 W per speaker | Not checked |
| `--pre-attenuation-db DB` | `budget`, `plan` | -60 to 0 dB | 0 |
| `--preset NAME` | `plan` | See [presets](#presets) | None |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) | |

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | Success. `budget` also ends with 0 if it finds a risk: it is a calculation, not a check |
| 1 | The plan of `plan` fails its safety audit. It is printed anyway, with advice |
| 2 | A usage error or a refused value |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`.

## Examples

### Contour

```sh
garage-audio loudness contour --listening-spl 55
```

The start of the output:

```text
Loudness compensation for 55 dB, balanced as at 80 dB, strength 0.75. Nothing was applied.
       20 Hz     0.0 dB
     31.5 Hz    -1.0 dB
       63 Hz    -2.8 dB
      125 Hz    -4.8 dB
      250 Hz    -6.9 dB
      500 Hz    -8.8 dB
     1000 Hz    -9.8 dB
     2000 Hz   -10.4 dB
     4000 Hz   -10.6 dB
     8000 Hz    -9.6 dB
    12500 Hz    -6.9 dB
  Filter: Highshelf, 57.1 Hz, -4.82 dB, Q 0.56
  Filter: Highshelf, 171.1 Hz, -1.79 dB, Q 0.707
  Filter: Peaking, 1000 Hz, -3.02 dB, Q 0.5
  Filter: Peaking, 4713.2 Hz, -3.62 dB, Q 0.532
The filters follow the curve within 0.22 dB RMS
```

### Budget

A target that is too loud for the system:

```sh
garage-audio loudness budget --target-spl 95 --thermal-watts 40
```

```text
SPL budget for 2 speakers at 3 m: 88 dB (1 W, 1 m), 100 W each
  1 W at the seat: 81.5 dB (distance -9.5, speakers +3.0, boundary +0.0)
  Maximum: 97.5 dB continuous, 101.5 dB peak
  Target: 95 dB average, 107 dB peak
  Power needed per speaker: 22.6 W average, 357 W peak
  Headroom margin: -5.5 dB
  Clipping risk: YES. Thermal overload risk: no
  Limiter threshold: -8.54 dBFS. Highest digital volume: -8.54 dBFS
Advice: Clipping: the peaks are 5.5 dB above what the system reaches. Lower the target by at least 5.5 dB, sit closer, or use more sensitive speakers. Do not add gain.
Advice: Attenuate by 5.5 dB in total: an average of at most 89.4 dB SPL.
Advice: An average of 95 dB SPL can harm hearing within hours. Limit the time or the level.
```

### Plan

So a script can stop at an unsafe plan:

```sh
garage-audio loudness plan --preset focused_listening --amp-watts 60 --distance-m 2.5 --json > plan.json || exit 1
```

## Safety audit

Every plan goes through `audit_loudness_plan`. From Python, it checks any other plan too, for example one that was
edited by hand. These are violations:

| Check | Violation |
|---|---|
| `structure` | `loudness` or `budget` is missing, or their contents cannot be read |
| `finite_numbers` | A number anywhere is NaN or infinite |
| `cut_only` | A filter gain or a curve point above 0 dB, a shelf with a Q above 0.707 anywhere in the plan, filters that boost together, or a `scale` other than `dB` |
| `filter_parameters` | A Q outside 0.5 to 10, a frequency outside 20 Hz to 20 kHz, an unknown type or key, a preview that does not match the filters, or DSP settings in any other place |
| `not_applied` | `applied` is anything but `false` anywhere, or missing: from the preview, or from both the plan and its `loudness` |
| `limiter` | The threshold is missing, above 0 dBFS, or higher than the inputs allow, or the budget has no `inputs` |
| `volume_trim` | The same for the digital volume |
| `headroom`, `clipping`, `thermal` | A negative margin, a clipping risk or a thermal overload risk, or the budget has no `inputs` |

The audit ignores what a plan says about its own safety and calculates the budget again from its `inputs`. It never
raises: what cannot be read is a violation.

- **Boost.** A shelf with a high Q overshoots although its gain is negative. The response of all filters together is
  therefore checked at 401 frequencies from 1 Hz to 0.49 times the sample rate, also outside 20 Hz to 20 kHz.
- **DSP settings.** `camilladsp_preview`, `filters`, `mixers`, `pipeline`, `processors`, `parameters` and `delay` may stand
  only in `loudness.filters` and `loudness.camilladsp_preview`, where they are checked.
- **No preview.** A contour without `camilladsp_preview` is allowed, because those of the dashboard have none.
- **Messages.** A key that is not a plain name (up to 40 letters, digits and `_`) is shown as `<key>`. At most 100
  violations and 100 warnings are listed.

These are warnings: less than 3 dB of headroom, loudness cuts deeper than the headroom, a loudness curve for another
level than the target, and an average of 85 dB or more.

## JSON output

`contour` prints `{"ok": true, "contour": {...}}`, `budget` prints `{"ok": true, "budget": {...}}` and `plan` prints
`{"ok": ..., "plan": {...}}`, where `ok` says whether the plan is safe.

| Object | Fields |
|---|---|
| `contour`, and `loudness` in a plan | `applied`, the settings, `sample_rate_hz`, `frequencies_hz`, `curve_db`, `max_gain_db` (always 0), `min_gain_db`, `level_change_1khz_db`, `filters`, `predicted_db`, `fit_rms_db`, `camilladsp_preview`, `notes` |
| `budget` | `inputs`, `distance_loss_db`, `speaker_summing_db`, `spl_1w_at_seat_db`, `continuous_power_limit_watts`, `max_continuous_spl_db`, `max_peak_spl_db`, `reachable_peak_spl_db`, `target_peak_spl_db`, `required_avg_watts`, `required_peak_watts`, `headroom_margin_db`, `thermal_margin_db`, `guidance` and the [results above](#risks-and-advice) |
| `plan` | `applied`, `preset`, `description`, `loudness`, `budget`, `headroom_with_loudness_db`, `notes`, `safety_rule`, `safety` |
| `safety` | `safe`, `violations`, `warnings`, `checks` (each check with `true` if it passed) |

### CamillaDSP preview

```json
{
  "applied": false,
  "filters": {
    "loudness_1": {"type": "Biquad", "parameters": {"type": "Highshelf", "freq": 57.1, "gain": -4.82, "q": 0.56}},
    "loudness_2": {"type": "Biquad", "parameters": {"type": "Highshelf", "freq": 171.1, "gain": -1.79, "q": 0.707}},
    "loudness_3": {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 1000.0, "gain": -3.02, "q": 0.5}},
    "loudness_4": {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 4713.2, "gain": -3.62, "q": 0.532}}
  },
  "pipeline": [
    {"type": "Filter", "channels": [0, 1], "names": ["loudness_1", "loudness_2", "loudness_3", "loudness_4"]}
  ]
}
```

- Channels 0 and 1 are the left and right input, before any crossover. Subs and main speakers must get the same filters,
  otherwise the balance between them changes.
- It is a fragment, not a complete configuration: no devices, mixer, crossover or limiter. Keep the protection limiter
  as the last filter of every output.
- A [stored configuration](audio-configuration.md) cannot hold these filters: it takes at most one high shelf per
  speaker, from 1 kHz upwards. This tool does not store or apply them.

## From Python

```python
from garage_audio import loudness_planner

level = loudness_planner.iso226_spl_at_phon(50, 60)
curve = loudness_planner.compute_cut_only_loudness_curve(60, reference_spl_db=80, strength=0.75)
budget = loudness_planner.compute_spl_budget(sensitivity_db_1w1m=90, amp_power_watts=60, distance_m=2.5)
plan = loudness_planner.plan_safe_listening('late_night', amp_power_watts=60)
report = loudness_planner.audit_loudness_plan(plan)
```

`iso226_spl_at_phon` takes 20 to 12500 Hz and 20 to 90 phon, and interpolates between the frequencies of the standard.
`compute_cut_only_loudness_curve` and `plan_safe_listening` also take a `sample_rate_hz` from 44100 to 192000. Refusals
are `LoudnessError`, a `ValueError` with a `code`.

## Limitations

- **It does not protect hearing.** A plan can be safe for the equipment and still too loud for you. From 85 dB on, limit
  the time.
- **The levels are estimates.** Rooms add level at a distance, and sensitivity ratings are often optimistic. Check with a
  sound level meter, starting at a low volume.
- Sensitivity is per watt. If yours is given for 2.83 V, subtract 3 dB for a 4 ohm speaker.
- The budget is one number for the whole range. It knows nothing about excursion, port tuning or the lower limit of a
  speaker, so a passed audit does not mean that a small speaker can play deep bass at that level.
- The contours are averages of young listeners with normal hearing, for pure tones from the front. Music in a room is
  only similar; use `--strength` to adjust.
- Above 4 kHz the standard covers the contours only up to 80 phon. For a higher reference the treble is extrapolated,
  and a note says so.
- The edition of 2003 is used. ISO 226:2023 differs from it by at most about 0.6 dB.
- The filters fit one listening level. They do not follow the volume control.
