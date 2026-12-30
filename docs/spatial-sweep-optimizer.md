# Spatial sweep optimizer

One microphone position tells you what happens at that position. This tool takes the sweeps of several spots in the garage, finds what they have
in common, and works out **one equalizer that only cuts** for all of them. Room modes that every spot hears are cut first. Nulls that only one spot
hears are named and left alone. The code is in `garage_audio/spatial_sweep_optimizer.py` (standard library only) and is used as a
[command](#quick-start) or [from Python](#from-python).

It is read-only: it reads the files you name, opens no audio device, does not use the network, plays nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**The result is a prediction, not a measurement.** The presets are synthetic, made-up garages. Read the [limits](#algorithm--acoustic-limits) too.

## Why several spots beat one microphone

A garage is a hard box: concrete floor, drywall or block walls, a metal door. Two very different things bend the bass in it, and on a single sweep they
look alike.

| | Room mode | Boundary null (SBIR) |
|---|---|---|
| Cause | A standing wave between two hard surfaces | A reflection from a nearby surface cancels the direct sound |
| Example | 3.3 m between two walls: `343 / (2 * 3.3)` = 52 Hz | Speaker 0.59 m from a wall: `343 / (4 * 0.59)` = 145 Hz |
| Where | In large parts of the room | Around one spot, such as the workbench or below a car on the lift |
| Looks like | A peak at most spots | A deep, narrow dip at one spot |
| What helps | A cut, for everybody | Moving the speaker or the spot. Sometimes thick absorption |

**Why boosting the dip goes wrong.** Say the sweep at the workbench shows a hole of 15 dB at 145 Hz:

- **It wastes headroom.** 15 dB more is about 32 times the power at that frequency. The limiter works earlier, and cone and voice coil pay for it.
- **It hardly fills the hole.** The reflection gets louder together with the direct sound, so they still cancel.
- **It spoils every other spot.** The lift bay has no hole there. It gets the 15 dB as a boom.

**What more spots add.** Peaks that all spots share have a low spread between the spots, so a cut there is safe to trust. A dip in one spot has a high
spread. One dead spot lowers the average of four otherwise equal spots by 1.25 dB at most, so it hardly pulls on the equalizer.

Measure at least three spots where people really stand or sit: workbench, lift bay, tool chest, middle of the floor. Four to six are better. See the
[measurement walkthrough](guides/measurement-walkthrough.md) for how, and [measurement QA](measurement-qa.md) for whether the sweeps are good enough.

## Quick start

Run every command from the root of the checkout. The outputs on this page are complete and unchanged unless the text says otherwise.

### Presets

```sh
python3 -m garage_audio.spatial_sweep_optimizer --list-presets
```

```text
Presets:
  two-car-concrete        two-car concrete garage: modes at 52 and 104 Hz, null at 145 Hz on the workbench
  single-bay-drywall      single bay with drywall: axial modes at 63 and 126 Hz, corner null at 220 Hz
  detached-workshop-sub   detached workshop with a ported sub tuned to 32 Hz: mode at 41 Hz, harmonic at 82 Hz
  open-door-breezeway     open door: weak bass modes, slap of the concrete from 1.2 to 3.5 kHz
  nearfield-workbench     nearfield workbench: bounce of the desktop at 180 Hz, tweeter 3 dB too loud
  large-three-bay-shop    three bays: overlapping modes at 36, 72 and 108 Hz, severe null at 160 Hz in one spot
  single-mic-warning      only one spot measured, so modes and local nulls cannot be told apart (WARN)
  unsafe-ported-fail      ported box with its subsonic high-pass too low and a tweeter crossed at 500 Hz (FAIL)
```

A concrete garage with four spots:

```sh
python3 -m garage_audio.spatial_sweep_optimizer --preset two-car-concrete; echo "exit $?"
```

```text
Spatial sweep optimizer: PASS (two-car-concrete)
  Positions          4
  Target             harman_warm, tilt 0 dB/oct, anchor 79.7 dB
  Band               25 to 15792 Hz
  RMS error          1.94 -> 0.64 dB
  Worst peak         9.39 -> 0.86 dB
  Mean sigma         0.54 dB, not changed by an equalizer
  Peak bands         98 % less mean square deviation
Positions:              offset dB   RMS before -> after   peak before -> after
  workbench                 -1.73         2.87 -> 2.37           9.23 -> 1.00
  lift_bay                   0.77         1.95 -> 0.67           8.45 -> 1.27
  tool_chest                -0.76         2.09 -> 0.68          10.89 -> 2.07
  center_floor               1.72         1.90 -> 0.74           8.52 -> 1.43
Anomalies:
      51.9 Hz   +9.4 dB  coherence 0.90  GLOBAL_ROOM_MODE [CUT_FIRST]
     103.7 Hz   +7.0 dB  coherence 0.94  GLOBAL_ROOM_MODE [CUT_FIRST]
     146.7 Hz  -14.1 dB  coherence 0.19  LOCALIZED_SBIR_NULL [DO_NOT_BOOST]
Filters:
  Peaking       52.7 Hz  Q 5.56    -9.7 dB
  Peaking      103.7 Hz  Q 8       -7.3 dB
  HighShelf   2344.3 Hz  Q 0.7     -1.4 dB
  Limiter   -1 dBFS
Checks:
  [PASS] TWEETER_HPF_OK: The tweeter high-pass at 2200 Hz is not below the floor of 800 Hz.
  [PASS] PLAY_CAP_OK: 240 min of play are within the 4-hour cap of 240 min.
  [PASS] RMS_IMPROVED: The cuts, 3 in all, lower the RMS error by 1.30 dB.
  [PASS] SBIR_NULLS_LEFT_ALONE: Localized nulls that are not boosted: 1.
Read-only: nothing was changed. The result is a prediction and not a measurement. Turn the volume down before you load or remove the filters, raise it slowly, and measure again.
exit 0
```

- **Offset** aligns the level of the spots, so that the distance to the speaker does not count.
- **RMS error** and **worst peak** compare the average of all spots with the target. The lines under **Positions** do so for every spot.
- **Coherence** is 1 if all spots agree and falls with the spread between them. The two modes have 0.90 and 0.94, the null at the workbench has 0.19.
- **The workbench keeps its null.** That is why its RMS error stays at 2.37 dB. No cut can repair that, and no boost should try.
- Frequencies are those of the grid or of the search: the mode at 52 Hz shows up at 51.9 Hz.

Other options replace the settings of a preset. `--all` runs all eight. It ends with exit status 1, because one preset is unsafe on purpose:

```sh
python3 -m garage_audio.spatial_sweep_optimizer --all | tail -1
```

```text
All presets: FAIL
```

### Your own sweeps

Give the files, or a directory that holds them:

```sh
python3 -m garage_audio.spatial_sweep_optimizer --files workbench.txt lift_bay.csv tool_chest.json --target harman_warm
python3 -m garage_audio.spatial_sweep_optimizer --input-dir sweeps --target harman_warm --max-bands 6
```

| File | Content |
|---|---|
| `.txt` | The text export of a measurement from REW: `freq spl [phase]`, separated by spaces or tabs. Lines that begin with `*` or `#` are skipped |
| `.csv` | A header with `freq_hz,spl_db[,phase_deg]` in any order, or 2 or 3 columns of numbers without a header |
| `.json` | `{"name", "freqs_hz", "spl_db"[, "phase_deg"]}`, or a list of those under `positions` or `sweeps` |

- **One file is one spot**, named after the file, except for JSON with a list. Up to 64 sweeps.
- **Export 20 Hz to 20 kHz.** Frequencies must rise and lie within 10 to 30000 Hz. An export that starts at 2 Hz is refused.
- **Use a decimal point** and no comma as separator in `.txt` files.
- **`--input-dir` reads every `.txt`, `.csv` and `.json` in the directory**, but no subdirectories. Keep notes elsewhere: a text that is no sweep is an error.
- **All sweeps must cover 300 to 2000 Hz**, where their levels are aligned. A sweep of a subwoofer alone is refused.
- **Same speakers, same volume, equalizer off.** If the old cuts are still active, the new ones are calculated on top of them.
- **Phase is checked but not used.**

To try it without a microphone, write the sweeps of a preset to files:

```sh
mkdir sweeps
python3 -c 'import json; from garage_audio.spatial_sweep_optimizer import preset_sweeps; [open(f"sweeps/{s.name}.json", "w").write(json.dumps(s.to_dict())) for s in preset_sweeps("two-car-concrete")]'
```

Then leave out all but one, as if only the workbench had been measured:

```sh
python3 -m garage_audio.spatial_sweep_optimizer --files sweeps/workbench.json --target harman_warm; echo "exit $?"
```

```text
Spatial sweep optimizer: WARN
  Positions          1
  Target             harman_warm, tilt 0 dB/oct, anchor 81.5 dB
  Band               25 to 15792 Hz
  RMS error          2.87 -> 2.40 dB
  Worst peak         9.23 -> 6.01 dB
  Mean sigma         0.00 dB, not changed by an equalizer
  Peak bands         77 % less mean square deviation
Positions:              offset dB   RMS before -> after   peak before -> after
  workbench                  0.00         2.87 -> 2.40           9.23 -> 6.01
Anomalies:
      51.9 Hz   +9.2 dB  coherence 0.50  BROAD_EXCESS [CUT_WITH_CARE]
     103.7 Hz   +6.1 dB  coherence 0.50  BROAD_EXCESS [CUT_WITH_CARE]
     146.7 Hz  -14.1 dB  coherence 0.50  GLOBAL_DIP_DO_NOT_BOOST [DO_NOT_BOOST]
Filters:
  Peaking       51.9 Hz  Q 6.8     -9.9 dB
  HighShelf   2859.4 Hz  Q 0.7     -1.5 dB
  Limiter   -1 dBFS
Checks:
  [PASS] PLAY_CAP_OK: 240 min of play are within the 4-hour cap of 240 min.
  [WARN] SINGLE_POSITION: Only one spot was measured. That cannot tell global room modes from localized SBIR nulls. Measure at least two more spots.
  [PASS] RMS_IMPROVED: The cuts, 2 in all, lower the RMS error by 0.47 dB.
  [WARN] RESIDUAL_PEAK: A peak of 6.0 dB above the target remains.
Read-only: nothing was changed. The result is a prediction and not a measurement. Turn the volume down before you load or remove the filters, raise it slowly, and measure again.
exit 0
```

The tool no longer claims to know what the peaks are, and trusts them only half. It still cuts the first. The one at 104 Hz stays, because a cut there would
also deepen the null beside it, and that counts in full. With four spots, both are cut. `SINGLE_POSITION` and `RESIDUAL_PEAK` turn the verdict into `WARN`.

### CamillaDSP YAML

```sh
python3 -m garage_audio.spatial_sweep_optimizer --preset two-car-concrete --emit-yaml
```

```yaml
# Cut-only room equalizer from several positions. Merge it into your configuration, before any
# crossover. The filters are calculated for a sample rate of 48000 Hz.
filters:
  spatial_eq_01:
    type: Biquad
    parameters:
      type: Peaking
      freq: 52.7
      q: 5.56
      gain: -9.7
  spatial_eq_02:
    type: Biquad
    parameters:
      type: Peaking
      freq: 103.7
      q: 8.0
      gain: -7.3
  spatial_eq_03:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 2344.3
      q: 0.7
      gain: -1.4
  spatial_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names:
      - spatial_eq_01
      - spatial_eq_02
      - spatial_eq_03
      - spatial_limiter
```

**This is a snippet and not a whole configuration.** Before you use it:

1. **Merge it before any crossover**, on the full-range channels. Change `channels: [0, 1]` if yours differ. The list form is for CamillaDSP 3 and later.
2. **Keep your protection.** The snippet contains no high-pass for a tweeter or a ported box. The tool only judges the values you state.
3. **Keep a limiter last on every output.** The one in the snippet sits before the crossover and does not replace it.
4. **Use the sample rate it was calculated for**: 48000 Hz, or `--sample-rate 96000`.
5. **Check the merged configuration** with the [DSP linter](dsp-linter.md), which reads it as JSON. Then turn the volume down, load it, and measure again.

A `FAIL` still prints the snippet, with a `# FAIL: do not apply` comment on top and exit status 1. A script must check the exit status. A `WARN` leaves no
trace in the YAML, so read the report as well.

### JSON

`--json` prints the whole report, which also holds the YAML as `camilladsp_yaml`. With both options, `--json` wins. This shows a few of its fields:

```sh
python3 -m garage_audio.spatial_sweep_optimizer --input-dir sweeps --target harman_warm --max-bands 6 --json | python3 -c 'import json, sys; report = json.load(sys.stdin); print(json.dumps({**{key: report[key] for key in ("ok", "verdict", "warnings", "violations", "position_count")}, "rms_error_db": report["metrics"]["rms_error_db"], "first_filter": report["filters"][0], "last_anomaly": report["anomalies"][-1]}, indent=2))'
```

```json
{
  "ok": true,
  "verdict": "PASS",
  "warnings": [],
  "violations": [],
  "position_count": 4,
  "rms_error_db": {
    "before": 1.9437,
    "after": 0.6423,
    "improvement_db": 1.3014
  },
  "first_filter": {
    "kind": "Peaking",
    "freq_hz": 52.7,
    "q": 5.56,
    "gain_db": -9.7
  },
  "last_anomaly": {
    "kind": "LOCALIZED_SBIR_NULL",
    "action": "DO_NOT_BOOST",
    "freq_hz": 146.7206,
    "deviation_db": -14.0618,
    "bandwidth_octaves": 0.2917,
    "sigma_db": 6.1597,
    "coherence": 0.1917,
    "spatially_verified": true,
    "positions": [
      "workbench"
    ],
    "message": "Interference at a surface near this spot. A boost would waste power, stress the speaker and spoil the other spots. Move the speaker or the spot instead."
  }
}
```

| Field | Content |
|---|---|
| `ok`, `verdict` | `ok` is false only for `FAIL` |
| `reasons`, `warnings`, `violations` | Every check with `code`, `severity` and `message`; the codes of the `WARN` and of the `FAIL` checks |
| `settings`, `target` | The values used, and the level at which the target was placed |
| `positions`, `metrics` | Error and worst peak before and after, for every spot and for the average |
| `anomalies` | Peaks and dips with `kind`, `action`, `coherence` and the `positions` that show them |
| `filters`, `limiter_ceiling_dbfs`, `camilladsp_yaml` | The result |
| `spectrum` | Average, sigma, coherence, target, equalizer and prediction at every frequency |

An invalid value gives an object with `code` and `message` instead, and the `error:` line on stderr. A wrong option only gives the line.

### With the Garage Audio agent

The [on-platform agent](agent-sdk.md) has no tool that runs this command, and no shell. Garage Audio's device worker also builds its own configuration and
does not load YAML snippets. So a person, or an external agent with a shell and a checkout, runs the optimizer, and the agent takes the **filters** from the JSON:

1. **Measure** every spot with the correction switched off, and export the sweeps.
2. **Optimize** with `--json --max-bands 6`. Stop if `ok` is false. With a warning, read `reasons` first.
3. **Convert** the filters to arguments of `dsp_eq_set`, as below.
4. **Paste the arguments and the report's `anomalies` into the chat.** Ask the agent to read `dsp_status`, save the present state with `dsp_snapshot_save`, and
   then call `dsp_eq_set`. It applies at once and stops playback: press Play again.
5. **Measure again** at the same spots. If it is worse, `dsp_revert` takes the last change back.

`dsp_eq_set` has tighter limits than this tool: at most 6 filters per channel, gain from -12 to 0 dB, peaking filters from 20 to 1000 Hz with a Q up to 10. It
also spells the shelves `Lowshelf` and `Highshelf`. This converts the filters and stops at what does not fit:

```sh
python3 -m garage_audio.spatial_sweep_optimizer --input-dir sweeps --target harman_warm --max-bands 6 --json | python3 -c '
import json, sys
report = json.load(sys.stdin)
if not report.get("ok"):
    sys.exit("not safe to apply")
filters = [{"type": item["kind"].replace("Shelf", "shelf"), "freq": item["freq_hz"], "q": item["q"], "gain": item["gain_db"]}
           for item in report["filters"]]
for item in filters:
    if item["gain"] < -12 or item["type"] == "Peaking" and (item["freq"] > 1000 or item["q"] > 10):
        sys.exit(f"does not fit dsp_eq_set: {item}")
print(json.dumps({"channel": "mains", "filters": filters}, indent=2))'
```

```json
{
  "channel": "mains",
  "filters": [
    {
      "type": "Peaking",
      "freq": 52.7,
      "q": 5.56,
      "gain": -9.7
    },
    {
      "type": "Peaking",
      "freq": 103.7,
      "q": 8.0,
      "gain": -7.3
    },
    {
      "type": "Highshelf",
      "freq": 2344.3,
      "q": 0.7,
      "gain": -1.4
    }
  ]
}
```

If a filter does not fit, leave it out and say so; do not bend its values. The limiter needs no step, because the worker always keeps its own. `mains` is
left and right: on a system with a subwoofer, a cut below the crossover belongs to `sub`, which takes filters up to 300 Hz.

With your own CamillaDSP, the YAML is the hand-over instead: merge, lint, load, measure.

### An unsafe system: FAIL

A ported box tuned to 32 Hz with its subsonic high-pass at 18 Hz, and a tweeter crossed at 500 Hz. The equalizer would be fine, the system is not:

```sh
python3 -m garage_audio.spatial_sweep_optimizer --preset unsafe-ported-fail; echo "exit $?"
```

```text
Spatial sweep optimizer: FAIL (unsafe-ported-fail)
  Positions          3
  Target             flat, tilt 0 dB/oct, anchor 79.0 dB
  Band               25 to 15792 Hz
  RMS error          1.79 -> 0.63 dB
  Worst peak         9.07 -> 0.84 dB
  Mean sigma         0.46 dB, not changed by an equalizer
  Peak bands         98 % less mean square deviation
Positions:              offset dB   RMS before -> after   peak before -> after
  workbench                 -1.05         1.84 -> 0.66           9.38 -> 1.09
  center_floor              -0.02         1.77 -> 0.70           7.98 -> 1.24
  door_side                  1.07         2.43 -> 1.83           9.68 -> 1.28
Anomalies:
      44.9 Hz   +9.1 dB  coherence 0.94  GLOBAL_ROOM_MODE [CUT_FIRST]
      89.8 Hz   +6.6 dB  coherence 0.94  GLOBAL_ROOM_MODE [CUT_FIRST]
     130.7 Hz  -10.8 dB  coherence 0.23  LOCALIZED_SBIR_NULL [DO_NOT_BOOST]
Filters:
  Peaking       45.6 Hz  Q 5       -9.1 dB
  Peaking       89.8 Hz  Q 7.22    -6.7 dB
  Limiter   -1 dBFS
Checks:
  [FAIL] TWEETER_HPF_TOO_LOW: The tweeter high-pass at 500 Hz is below the floor of 800 Hz.
  [FAIL] SUBSONIC_TOO_LOW: The subsonic high-pass at 18 Hz is below 0.75 of the port tuning of 32 Hz.
  [PASS] PLAY_CAP_OK: 240 min of play are within the 4-hour cap of 240 min.
  [PASS] RMS_IMPROVED: The cuts, 2 in all, lower the RMS error by 1.16 dB.
  [PASS] SBIR_NULLS_LEFT_ALONE: Localized nulls that are not boosted: 1.
Read-only: nothing was changed. The result is a prediction and not a measurement. Turn the volume down before you load or remove the filters, raise it slowly, and measure again.
exit 1
```

With a subsonic high-pass at 24 Hz, 0.75 of the tuning, and a tweeter high-pass at a frequency its data sheet allows, the same garage passes:

```sh
python3 -m garage_audio.spatial_sweep_optimizer --preset unsafe-ported-fail --subsonic-hpf-hz 24 --tweeter-hpf-hz 2000 | head -1
```

```text
Spatial sweep optimizer: PASS (unsafe-ported-fail)
```

### From Python

```python
from pathlib import Path
from garage_audio.spatial_sweep_optimizer import load_directory, optimize_spatial_sweeps

report = optimize_spatial_sweeps(load_directory(Path('sweeps')), target='flat', tilt_db_per_oct=-0.5, max_bands=6)
print(report['verdict'], report['metrics']['rms_error_db'])
for item in report['filters']:
    print(item['kind'], item['freq_hz'], item['q'], item['gain_db'])
```

```text
PASS {'before': 2.017, 'after': 0.6123, 'improvement_db': 1.4047}
Peaking 52.7 5.0 -9.8
Peaking 103.7 7.55 -7.5
HighShelf 2738.2 0.7 -1.3
```

An invalid value raises `SpatialSweepError`, a `ValueError` with `code` and `message`. An unsafe filter or limiter raises its subclass
`SpatialSweepSafetyError`.

## Target house curves

| `--target` | Shape | For |
|---|---|---|
| `flat` (default) | The same level from 20 Hz to 20 kHz | A neutral start, comparisons |
| `harman_warm` | Gentle bass shelf of about +3 dB, falling to about -1.7 dB at 16 kHz | Music in the whole garage |
| `workshop_bright` | About 1.3 dB more around 3 kHz, about 1 dB less bass | Speech and radio over shop noise |
| `nearfield_bench` | Slightly less deep bass, flat midrange, falling 1.5 dB per octave above 8 kHz | Small monitors at arm's length |

`--tilt-db-per-oct` from -3 to 2 adds a straight slope around 1000 Hz to any of them. Negative values are darker. `--target flat --tilt-db-per-oct -0.5` is a
house curve that falls by 0.5 dB per octave.

**No target asks for a boost, not even the one with more bass.** The target is laid 0.5 dB below the median of the average, and what lies above it is cut.
What lies below stays as it is. These four are built into this tool and are not the [target curves](target-curves.md) of the project, whatever their names.

## Options

| Option | Range | Meaning |
|---|---|---|
| `--list-presets`, `--preset`, `--all`, `--files`, `--input-dir` | Exactly one | What to work on |
| `--target` | See above | House curve |
| `--tilt-db-per-oct` | -3 to 2 | Slope added to it, default 0 |
| `--max-bands` | 1 to 12 | Most filters, default 8 |
| `--max-cut-db` | -18 to -0.5 dB | Deepest cut of one filter, default -12. Filters that overlap can add up to more |
| `--sample-rate` | 48000, 96000 | Sample rate of the filters, default 48000 |
| `--limiter-ceiling-dbfs` | -12.0 to -0.1 dBFS | Limiter in the YAML, default -1 |
| `--play-cap-minutes` | 0.1 to 10080 min | Planned playing time, default 240. More than 240 fails |
| `--tweeter-hpf-hz` | 20 to 20000 Hz | Your tweeter high-pass. Below 800 fails |
| `--enclosure` | `sealed`, `ported` | Your box |
| `--port-fb-hz` | 10 to 200 Hz | Tuning of the port. Needs `--enclosure ported` |
| `--subsonic-hpf-hz` | 5 to 200 Hz | Your subsonic high-pass. Judged only with `--enclosure ported` |
| `--emit-yaml`, `--json` | | Print only the YAML, or JSON |

## Safety invariants

| Rule | Limit | Otherwise |
|---|---|---|
| **Cuts only** | Every gain from -18 to 0 dB. `assert_cut_only()` checks every set of filters before it is used or printed, without exception | Refused, `unsafe_filter` |
| **The sum only cuts** | The response of all filters together never rises above 0 dB. Shelves have a Q of at most 0.7071, so they do not overshoot | Refused |
| **Limiter** | -12.0 to -0.1 dBFS, always in the YAML | Refused, exit 2 |
| **Tweeter** | High-pass of at least 800 Hz | `TWEETER_HPF_TOO_LOW`, exit 1 |
| **Ported box** | Subsonic high-pass of at least 0.75 of the tuning `F_b` | `SUBSONIC_TOO_LOW` or `SUBSONIC_MISSING`, exit 1 |
| **Ported box, tuning not stated** | Cannot be checked | `SUBSONIC_UNVERIFIED`, a `WARN` |
| **4-hour play cap** | At most 240 min | `PLAY_CAP_EXCEEDED`, exit 1 |

- **What you do not state is not judged.** Without `--tweeter-hpf-hz` and `--enclosure`, a `PASS` says nothing about tweeter and port.
- **800 Hz is a floor, not a recommendation.** Many tweeters need 2000 Hz or more: see the data sheet.
- **Play cap and high-passes are only checked as numbers.** This tool stops no music and sets no high-pass.

These are rules of the whole project: see [safety invariants](guides/safety-invariants.md).

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN`, or a list or help was printed |
| 1 | `FAIL`: a safety rule is broken. With `--all`, at least one preset fails |
| 2 | Invalid value, file or option, with one `error:` line on stderr |

**A closed pipe does not change the verdict.** If the reader stops early, as `head` does, the exit status is still 0, 1 or 2, and stderr gets no
traceback. In a pipe, the shell reports the status of the last command; use `set -o pipefail` or Bash's `PIPESTATUS` to see that of the optimizer.

## Algorithm & Acoustic Limits

### How it works

1. **Same frequencies.** Every sweep is interpolated onto 24 points per octave from 20 Hz to 20 kHz, linear in dB over the logarithm of the frequency.
   Only what all sweeps cover is used. Nothing is extrapolated and nothing is smoothed.
2. **Same level.** The median from 300 to 2000 Hz of each spot is shifted to the mean of these medians. The median ignores a single deep null.
3. **Average as power.** `L(f) = 10 * log10(mean(10^(L_i(f) / 10)))`. Phase does not count, so spots do not cancel each other.
4. **Spread between the spots.** `sigma_db(f)` is the population standard deviation of the levels in dB.
5. **Coherence.** `1 / (1 + (sigma_db / 3)^2)`: 1 if all agree, 0.5 at 3 dB. One spot alone always gets 0.5, as its spread of zero proves nothing. This is a
   weight made from levels, not the coherence function of a two-channel analyzer.
6. **Name the peaks and dips.** A coherent peak at most an octave wide and not above 500 Hz is a `GLOBAL_ROOM_MODE`. A narrow dip of 4 dB or more that the spots do
   not share is a `LOCALIZED_SBIR_NULL`. These names are inferred from the pattern; nothing knows your walls.
7. **Choose cuts one by one.** Each step tries peaking filters at the highest peaks and shelves at both ends, refines the best one, and keeps it if it lowers the
   weighted error by at least 0.05 dB without raising the plain RMS error. An excess counts by its coherence. A cut that goes too deep counts in full. The search
   works from 25 Hz to 16 kHz and ends at `--max-bands`, or when no filter is worth it.
8. **Exact filters.** Every candidate is judged by its real digital response `H(e^{j*omega})` at your sample rate, from the RBJ Audio EQ Cookbook and with the rounded
   values that are printed. That is the filter CamillaDSP runs, not an analog approximation.

The search is greedy. It is repeatable and good, but not proven to be the best possible set.

### What it cannot do

- **It cannot repair reflections.** An equalizer of this kind is minimum phase. A null where direct sound and reflection cancel often is not, and no boost or
  cut undoes it. Move the speaker, subwoofer or seat, or add absorption that is deep enough. Start with the
  [SBIR and workbench reflection guide](guides/sbir-and-workbench-reflection-guide.md) and [room modes and placement](room-acoustics.md).
- **It cannot make the spots alike.** One equalizer changes all spots by the same amount, so `sigma_db` stays. Placement can change it, and so can
  [several subwoofers](multisub-optimizer.md).
- **It does not see time.** The model is steady-state level. It knows neither decay nor RT60. A cut makes a mode quieter; how long the room rings is a question for
  [room decay](room-decay.md) and [treatment](guides/diy-acoustic-panels.md).
- **It does not see distortion.** Every driver is taken as linear. Port noise, excursion, hot voice coils and rattling doors are not in the numbers.
- **One spot separates nothing.** A mode and a local null need at least two spots to be told apart, better three or more. Spots close together agree with each other and
  prove little.
- **It believes your sweeps.** A wrong microphone calibration, a running compressor or a noisy fan becomes part of the result. High frequencies change
  within centimetres, so read narrow filters above about 500 Hz with suspicion, or limit the work with a smaller `--max-bands`.
- **A closed door is not an open door.** An open garage door, a parked car or a moved cabinet changes the modes. Measure in the state you listen in.

**The last word has a second measurement.** Turn the volume down, load the filters, sweep the same spots again, and compare with the prediction.
