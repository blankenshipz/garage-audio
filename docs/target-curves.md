# Target curves and cut-only EQ plans

A target curve says how loud each frequency should be, relative to the midrange. `garage-audio target` keeps such
curves and works out an EQ plan: given a measurement and a curve, which peaking filters bring the peaks down to it.
The code is in `garage_audio/target_curves.py` (standard library only).

What it does not do:

- **It never boosts.** Every filter has a gain of 0 dB or less. A dip stays a dip.
- **It applies nothing.** The result is a plan with a predicted response. No command plays sound, sets a volume or
  changes the sound configuration in use.
- **It does not measure.** You supply the measurement as a file.

## Quick start

```sh
garage-audio target list --state-dir ./state
garage-audio target show harman-garage
garage-audio target synthesize --measurement ./measurement.json --target harman-garage
garage-audio target synthesize --measurement ./measurement.json --target harman-garage --json
```

## Built-in curves

| Curve | Shape |
|---|---|
| `flat-reference` | 0 dB from 20 Hz to 20 kHz |
| `harman-garage` | A gentle +4 dB bass shelf below about 120 Hz, sloping smoothly to -2 dB at 20 kHz |
| `warm-low-volume` | More bass (up to +5 dB) and a little presence (up to +1.5 dB) for quiet listening, inspired by the equal-loudness contours |
| `voice-clarity` | A roll-off below 80 Hz (-12 dB at 20 Hz) and a level midrange |
| `late-night-tamed` | A smooth roll-off below 100 Hz (-10 dB at 20 Hz) |

They are starting points, not standards. Built-in curves cannot be replaced or deleted.

A positive value in a curve is **not a boost**. It says that this much extra level is wanted there, so less is cut. A
speaker with less bass than the curve asks for does not get more.

## A custom curve

```json
{
  "id": "my-garage",
  "name": "My garage",
  "description": "A little less treble",
  "points": [
    {"freq_hz": 20, "db": 3},
    {"freq_hz": 200, "db": 0},
    {"freq_hz": 20000, "db": -3}
  ]
}
```

| Field | Value |
|---|---|
| `id` | 1 to 64 lower-case letters, digits, `_` or `-`, starting with a letter or digit; not the id of a built-in curve |
| `name` | 1 to 120 characters, not blank |
| `description` | At most 500 characters; may be left out |
| `points` | 2 to 256 points with strictly increasing `freq_hz` from 20 to 20000 and `db` from -18 to +12 |

A curve that breaks a rule is refused as a whole; nothing is corrected. Other fields are refused too.

Curves should be safe to share, so text that looks host-specific or secret is refused: IP and MAC addresses, file and
`/dev` paths, tailnet and local host names, e-mail addresses, URLs with credentials, tokens, keys and long random
text. The message names the kind, never the value. A plain word is not recognised as a host name.

Between two points the level is linear in log10 of the frequency: halfway between 100 Hz and 10 kHz is 1 kHz. Below
the first point and above the last, the level of that point holds.

### Storage

- Custom curves are in `target-curves.json` in the state directory: a private file (mode 600) with `schema_version` (1)
  and `curves`, at most 32.
- **Changes are atomic.** The new file is written and synced under a temporary name, renamed, and the directory is
  synced. A lock keeps other writers out.
- **A file that is not valid is never overwritten.** Every action that needs it answers `store_unreadable` until you
  repair it or move it away. Built-in curves still work with `show` and `synthesize`.
- There is no undo. `delete --json` prints the deleted curve in `deleted`; that object can be saved again. Curves are
  not in [profile bundles](profile-bundles.md).

## Measurement files

A JSON file of at most 4 MiB, with 3 to 20000 points in strictly increasing frequency, in one of two forms:

```json
{"freqs_hz": [20, 25, 31.5], "db": [71.2, 74.0, 78.9]}
```

```json
{"bands": [{"freq_hz": 20, "db": 71.2}, {"freq_hz": 25, "db": 74.0}, {"freq_hz": 31.5, "db": 78.9}]}
```

The second is also the form of a snapshot of the [acoustic history](acoustic-history.md); its other fields are ignored.

Use a smoothed response with even spacing in log frequency, such as 1/12 or 1/24 octave. Every point counts the same,
so a linear FFT grid gives most of the weight to the treble. On a rough, unsmoothed response the bands are
spent on single spikes that no filter should follow.

## How a plan is made

1. **Align.** The curve is subtracted from the measurement. The median of the difference from 200 Hz to 2 kHz becomes
   the 0 dB line, so that a bass peak does not shift it. With fewer than 3 points there, all points in the analysed
   range are used. `--reference-level` sets the line by hand. What remains is the residual.
2. **Find the highest peak** of the residual between the lowest and highest frequency to correct. Stop if it is
   lower than the smallest peak worth cutting (1.5 dB).
3. **Fit a cut** at that frequency. Its gain is minus the height of the peak, at most the deepest cut allowed.
   Its Q comes from the width `BW` in octaves at half the height in dB: `Q = sqrt(2^BW) / (2^BW - 1)`. If one side of
   the peak leaves the range, the other side counts twice.
4. **Add the response** of that filter to the residual: the exact magnitude of the RBJ peaking biquad at the sample
   rate, with the rounded values of the plan. Then go back to step 2, until the number of bands is reached.

A peak where the cuts so far already reach the deepest cut allowed is skipped, so cuts are not stacked on one
frequency. The search always ends, and the same input always gives the same plan.

## Safety limits

| Limit | Value |
|---|---|
| Gain of a band | -12 to 0 dB; `--max-cut-db` can only make it stricter |
| Q of a band | 0.7 to 8. From Python, `q_range` can be anything within 0.5 to 10 |
| Frequency of a band | Within `--min-freq` and `--max-freq`, which must be within 20 Hz to 20 kHz |
| Number of bands | 0 to 16 |
| Tweeter floor | At least 800 Hz. No band is centred below it |

All bands are checked once more before a plan is returned. If one broke a limit, there would be an error and no plan.

- The gain limit is for each band. The skirts of neighbouring bands can add up to a little more;
  `max_combined_cut_db` shows how much.
- The tweeter floor limits where the EQ works. **It does not protect a tweeter.** That takes the high-pass filter of
  the [sound configuration](audio-configuration.md), which a plan does not contain or change.
- **A plan may hold more than the DSP worker accepts.** The worker takes at most 6 correction filters per channel, from
  20 Hz to 1 kHz (300 Hz for a sub). Use `--max-bands 6 --max-freq 1000` for a plan within those limits.

## Commands

`garage-audio target ACTION`:

| Action | What it does | Writes |
|---|---|---|
| `list` | Shows the built-in and custom curves | Nothing |
| `show ID` | Shows one curve with its points | Nothing |
| `save --file PATH` | Saves a custom curve from a JSON file of at most 256 KiB. One with the same id is **replaced as a whole** | The curve file |
| `delete ID` | Deletes a custom curve | The curve file |
| `synthesize --measurement PATH --target ID` | Works out a plan | Nothing |

Options go after the action. Every action accepts `--json`, which prints the result as JSON, also for a refusal (but
not for a usage error), and `--state-dir DIR`, the directory with the custom curves. The default is
`GARAGE_DASHBOARD_DATA_DIR`, otherwise `./state`.

| Option of `synthesize` | Meaning | Default |
|---|---|---|
| `--max-bands N` | Most bands in the plan, 0 to 16 | 8 |
| `--max-cut-db DB` | Deepest cut of a band, from -12 to below 0 | -12 |
| `--min-freq HZ`, `--max-freq HZ` | Range to correct | 30 and 16000 |
| `--min-peak DB` | Leave peaks below this height alone, 0.1 to 24 | 1.5 |
| `--tweeter-floor HZ` | Raises `--min-freq` to at least this, 800 or more | Not set |
| `--reference-level DB` | Measured level that counts as 0 dB of the curve | Found by itself |
| `--sample-rate HZ` | Rate at which the filters will run, 44100 to 192000 | 48000 |

```sh
garage-audio target save --file ./my-garage.json --state-dir ./state
garage-audio target synthesize --measurement ./measurement.json --target my-garage \
  --max-bands 6 --max-freq 1000 --max-cut-db -9 --state-dir ./state
garage-audio target delete my-garage --state-dir ./state
```

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | Success. A plan without bands is a success too |
| 1 | A file or the state directory cannot be used |
| 2 | A usage error, or a refused curve, measurement or value, including an unknown curve |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`.

| Code | Exit status | Meaning |
|---|---|---|
| `invalid_curve` | 2 | A field of the curve is not allowed |
| `invalid_measurement` | 2 | The measurement has a wrong form, or fewer than 3 points in the range |
| `invalid_argument` | 2 | An option is out of range |
| `invalid_file` | 2 | The file is too large or not valid JSON |
| `unknown_target` | 2 | There is no curve with this id |
| `builtin_protected` | 2 | A built-in curve cannot be replaced or deleted |
| `curve_limit` | 2 | There are already 32 custom curves. Replacing one is still possible |
| `file_unreadable` | 1 | The file cannot be opened |
| `store_unreadable` | 1 | The curve file is damaged, not valid or not private; it was left as it is |
| `state_busy` | 1 | Another program is using the state directory; nothing was changed. Try again |
| `storage_failed` | 1 | The state directory cannot be used |
| `safety_violation` | 1 | A band broke a limit. This is a bug; please report it |

## The plan

`synthesize --json` prints `{"ok": true, "plan": {...}}`:

| Field | Meaning |
|---|---|
| `target_id` | Id of the curve |
| `alignment_offset_db` | Measured level that counts as 0 dB of the curve |
| `analysed_range_hz`, `sample_rate_hz` | Range that was corrected, after the tweeter floor, and the sample rate |
| `bands` | The filters in the order found: `freq_hz`, `gain_db`, `q`, `filter_type` (`Peaking`) |
| `before_rms_error_db`, `after_rms_error_db` | RMS of the residual over the measured points in the range, **peaks and dips** |
| `improvement_db` | The first minus the second |
| `max_peak_before_db`, `max_peak_after_db` | Highest value of the residual in the range; negative if all of it is below the curve |
| `predicted_curve` | For every measured point `freqs_hz`, `before_db` (the aligned measurement), `after_db` and `target_db` |
| `camilladsp_filters` | The same filters as CamillaDSP `Biquad` definitions |
| `safety_checks` | `cut_only_verified`, `max_cut_db`, `band_count`, `max_combined_cut_db` and `tweeter_floor_preserved` |

The skirts of a cut also lower a dip beside it. With narrow peaks between deep dips, `improvement_db` can therefore be
small or negative although the peaks are gone; look at `max_peak_after_db` too. The "after" values are a prediction
from one measurement. Measure again to see what the room really does.

## From Python

```python
from garage_audio import target_curves

freqs, levels = target_curves.load_measurement(snapshot)
plan = target_curves.synthesize_cut_only_peq(freqs, levels, 'harman-garage', max_bands=6, max_freq_hz=1000)
```

`target_curve` is a curve dict, a built-in id or, with `state_dir`, the id of a custom curve. `evaluate_target_curve`
gives the level of a curve at any frequencies. Refusals are `TargetCurveError`, a `ValueError` with a `code`.

## For agents

Agents reach the curves and the plan through the dashboard operations `target.*`
([contract](../API_CONTRACT.md#target-curve-operations)), also with the MCP tool `garage_operation`, or through four tools
of the ops MCP server ([details](guides/mcp.md#target-curves-crossover-plans-and-room-acoustics)), which keeps its own
custom curves. Both only return a plan; applying filters is a separate step.

## Not the same as the tilt of the offline fit

`garage_audio/target_curve.py` (singular) is a different, older part: one straight tilt over a band, used by the offline
fit and by [guided room tuning](guided-room-tuning.md). It does not read the curves described here, and
`garage-audio tune --target-curve` does not accept their ids.
