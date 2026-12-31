# LUFS normalizer

Spotify Connect plays at -8.5 LUFS, the next podcast at -16 LUFS and the record player at -20 LUFS. You set the amplifier for the record, somebody
connects a phone, and the garage is suddenly 11.5 dB louder: 14 times the amplifier power. This tool works out one fixed trim for each source, so that they all
play about equally loud, **only by cutting the loud ones** and never by boosting the quiet ones. The code is in `garage_audio/lufs_normalizer.py` (standard library
only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it opens no audio device, does not use the network, plays nothing, writes nothing and applies nothing. Every JSON report is marked
`"applied": false` and `"live_sound_changed": false`.

**It calculates with the numbers you supply and measures nothing.** Read the [engine limits](#engine-limits) too.

## Why only cuts

There are two ways to make a record at -20 LUFS as loud as a stream at -8.5 LUFS:

| | Boost the record by 11.5 dB | Cut the stream by 11.5 dB |
|---|---|---|
| True peaks | From -3.5 dBTP to +8 dBTP: they clip or are slammed into the limiter | From -0.3 dBTP to -11.8 dBTP |
| Noise and rumble | Come up by 11.5 dB too | Stay where they are |
| Wrong trim in use | The boost lands on the stream, at full level | The record is too quiet |
| Cost | Headroom, which is not there | Volume range: the amplifier knob goes up |

So the quietest source sets the level, or a target that you choose, and everything louder comes down to it. A trim is never above 0 dB. It cannot push a source
into clipping, and switching no longer brings the jump that catches the speakers and your ears by surprise.

**That removes the jump, not every risk.** A recording that is already clipped stays clipped, and an amplifier that is turned up too far still destroys a
speaker. With the trims in place the knob is higher than before, so a source **without** a trim is now the loud one. Set its trim before you connect it.

## Quickstart

Run every command from the root of the checkout.

```sh
python3 -m garage_audio.lufs_normalizer --preset mixed-garage-sources; echo "exit $?"
```

```text
LUFS normalizer: PASS
  Target             -16 LUFS, anchor target, quiet offset 0 dB
  True-peak ceiling  -1 dBTP
  Limiter            -1 dBFS
  Spread             7.5 dB, 0 dB with the trims
  Play cap           120 min, cap 240 min
  Source                  LUFS   dBTP    PLR  loudness   guard  manual  trim dB  after LUFS
  Spotify Connect        -8.50  -0.30   8.20     -7.50    0.00    0.00    -7.50      -16.00
  AirPlay Classic Rock  -13.50  -0.80  12.70     -2.50    0.00    0.00    -2.50      -16.00
  Podcast               -16.00  -1.50  14.50      0.00    0.00    0.00     0.00      -16.00
Checks:
  [PASS] CUT_ONLY_OK: Every trim is at most 0 dB.
  [PASS] LIMITER_OK: The limiter ceiling of -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: The session lasts 120 min, within the 4-hour play cap of 240 min.
  [PASS] RAW_SPREAD_NOTE: The sources are 7.5 dB apart, a jump of more than 6 dB when you switch. With the trims it is 0 dB, 7.5 dB less of a volume shock.
Assumptions:
  - The loudness is the integrated one of ITU-R BS.1770, and each value stands for all that the source plays. A single track can be louder or quieter.
  - True peaks are measured with oversampling. Plain sample peaks are lower and hide inter-sample overs.
  - The loudness range is reported but not judged.
  - One source plays at a time. Several at once add up, and only the limiter holds them then.
CamillaDSP:
  # Cut-only loudness trims. Merge them into your configuration, before any crossover.
  # Keep the limiter last.
  # One source plays at a time: put only its trim into the pipeline. The deepest cut is in there now.
  #   trim_spotify_connect: Spotify Connect
  #   trim_airplay_classic_rock: AirPlay Classic Rock
  #   trim_podcast: Podcast
  filters:
    trim_spotify_connect:
      type: Gain
      parameters:
        gain: -7.5
        inverted: false
        mute: false
    trim_airplay_classic_rock:
      type: Gain
      parameters:
        gain: -2.5
        inverted: false
        mute: false
    trim_podcast:
      type: Gain
      parameters:
        gain: 0.0
        inverted: false
        mute: false
    lufs_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]
      names:
        - trim_spotify_connect
        - lufs_limiter
Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the volume down before you load or remove the filters, and raise it slowly.
exit 0
```

- **PLR** is the peak-to-loudness ratio, so true peak minus loudness. The lower it is, the more compressed the source.
- **loudness** is the cut down to the target, **guard** a further cut if the true peaks would still be above the ceiling, and **manual** your own cut on top.
- **trim dB** is the sum of the three and goes into the filter. **after LUFS** is what is left.

### Your own sources

Find the numbers first. `ffmpeg` measures all three on a recording of a few minutes, made at the usual volume setting of the app:

```sh
ffmpeg -hide_banner -nostats -i recording.wav -af ebur128=peak=true -f null -
```

In the summary, `I` is `integrated_lufs`, `LRA` is `lra_lu`, and `Peak` under `True peak` is `true_peak_dbtp`. Then put them into a file, here `sources.json`:

```json
{
  "anchor_mode": "quietest",
  "session_minutes": 180,
  "sources": [
    {"name": "Spotify Connect", "integrated_lufs": -8.5, "true_peak_dbtp": -0.3, "lra_lu": 5},
    {"name": "Podcast", "integrated_lufs": -16, "true_peak_dbtp": -1.5, "lra_lu": 6},
    {"name": "Vinyl", "integrated_lufs": -20, "true_peak_dbtp": -3.5, "lra_lu": 11}
  ]
}
```

```sh
python3 -m garage_audio.lufs_normalizer --input sources.json | sed '/^Assumptions/,$d'
```

```text
LUFS normalizer: PASS
  Target             -20 LUFS, anchor quietest, quiet offset 0 dB
  True-peak ceiling  -1 dBTP
  Limiter            -1 dBFS
  Spread             11.5 dB, 0 dB with the trims
  Play cap           180 min, cap 240 min
  Source             LUFS   dBTP    PLR  loudness   guard  manual  trim dB  after LUFS
  Spotify Connect   -8.50  -0.30   8.20    -11.50    0.00    0.00   -11.50      -20.00
  Podcast          -16.00  -1.50  14.50     -4.00    0.00    0.00    -4.00      -20.00
  Vinyl            -20.00  -3.50  16.50      0.00    0.00    0.00     0.00      -20.00
Checks:
  [PASS] CUT_ONLY_OK: Every trim is at most 0 dB.
  [PASS] LIMITER_OK: The limiter ceiling of -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: The session lasts 180 min, within the 4-hour play cap of 240 min.
  [PASS] RAW_SPREAD_NOTE: The sources are 11.5 dB apart, a jump of more than 6 dB when you switch. With the trims it is 0 dB, 11.5 dB less of a volume shock.
```

These are the three sources from the top of this page. The 11.5 dB between them are gone, and the record player is untouched.

## Presets

| Preset | Verdict | Exit code | What it demonstrates |
|---|---|---|---|
| `mixed-garage-sources` | `PASS` | 0 | Pop, classic rock and a podcast, 7.5 dB apart, all meet at -16 LUFS |
| `vinyl-anchored-20lufs` | `PASS` | 0 | Digital sources are cut by up to 11 dB down to a record player at -20 LUFS |
| `quiet-hours-night-6db` | `PASS` | 0 | A quiet offset of -6 dB brings everything down to -22 LUFS |
| `brickwalled-edm-stream` | `WARN` | 0 | A peak-to-loudness ratio of 5.4 dB heats voice coils nearly without a pause |
| `quiet-phono-under-target` | `WARN` | 0 | A record player 4 dB below the target gets no digital boost |
| `positive-boost-requested` | `FAIL` | 1 | A manual trim of +3 dB is refused and counts as 0 dB |
| `unsafe-limiter-0dbfs` | `FAIL` | 1 | A limiter at 0 dBFS protects nothing; the filters get -1 dBFS instead |
| `play-cap-over-240m` | `FAIL` | 1 | A session of 300 min is longer than the 4-hour play cap |

Options replace the values of a preset. `--all` judges all eight at once and exits with 1, because three of them fail on purpose. `--list-presets` prints
their names.

### A record player below the target

```sh
python3 -m garage_audio.lufs_normalizer --preset quiet-phono-under-target; echo "exit $?"
```

```text
LUFS normalizer: WARN
  Target             -16 LUFS, anchor target, quiet offset 0 dB
  True-peak ceiling  -1 dBTP
  Limiter            -1 dBFS
  Spread             11 dB, 4 dB with the trims
  Play cap           120 min, cap 240 min
  Source             LUFS   dBTP    PLR  loudness   guard  manual  trim dB  after LUFS
  Quiet Phono Aux  -20.00  -4.00  16.00      0.00    0.00    0.00     0.00      -20.00
  Spotify           -9.00  -0.50   8.50     -7.00    0.00    0.00    -7.00      -16.00
Checks:
  [PASS] CUT_ONLY_OK: Every trim is at most 0 dB.
  [PASS] LIMITER_OK: The limiter ceiling of -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: The session lasts 120 min, within the 4-hour play cap of 240 min.
  [WARN] UNDER_TARGET_ANALOG_TRIM_NOTE: Quiet Phono Aux: at -20 LUFS it is 4 dB below the target of -16 LUFS. It gets no digital boost, so it does not reach the target.
  [PASS] RAW_SPREAD_NOTE: The sources are 11 dB apart, a jump of more than 6 dB when you switch. With the trims it is 4 dB, 7 dB less of a volume shock.
Recommendations:
  - Raise the gain of the analog preamplifier by 4 dB if its peaks allow it, or cut the other sources: use the anchor mode quietest or lower the target to -20 LUFS.
Assumptions:
  - The loudness is the integrated one of ITU-R BS.1770, and each value stands for all that the source plays. A single track can be louder or quieter.
  - True peaks are measured with oversampling. Plain sample peaks are lower and hide inter-sample overs.
  - The loudness range is reported but not judged.
  - One source plays at a time. Several at once add up, and only the limiter holds them then.
CamillaDSP:
  # Cut-only loudness trims. Merge them into your configuration, before any crossover.
  # Keep the limiter last.
  # One source plays at a time: put only its trim into the pipeline. The deepest cut is in there now.
  #   trim_quiet_phono_aux: Quiet Phono Aux
  #   trim_spotify: Spotify
  filters:
    trim_quiet_phono_aux:
      type: Gain
      parameters:
        gain: 0.0
        inverted: false
        mute: false
    trim_spotify:
      type: Gain
      parameters:
        gain: -7.0
        inverted: false
        mute: false
    lufs_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]
      names:
        - trim_spotify
        - lufs_limiter
Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the volume down before you load or remove the filters, and raise it slowly.
exit 0
```

The record stays 4 dB quieter than Spotify, and the tool says so instead of boosting it. You have two ways out:

- **Raise the gain of the phono preamplifier by 4 dB**, if its peaks allow it, and measure again. In this preset they would go from -4 to 0 dBTP, which is too much.
  See [set the input level](guides/analog-and-vinyl-setup.md#4-set-the-input-level) and the [phono cartridge advisor](phono-cartridge-advisor.md).
- **Bring the other sources down to the record** with `--anchor-mode quietest`. That turns this preset into a `PASS`.

### A boost is refused

```sh
python3 -m garage_audio.lufs_normalizer --preset positive-boost-requested; echo "exit $?"
```

```text
LUFS normalizer: FAIL
  Target             -16 LUFS, anchor target, quiet offset 0 dB
  True-peak ceiling  -1 dBTP
  Limiter            -1 dBFS
  Spread             7 dB, 0 dB with the trims
  Play cap           120 min, cap 240 min
  Source           LUFS   dBTP    PLR  loudness   guard  manual  trim dB  after LUFS
  Quiet Podcast  -16.00  -3.00  13.00      0.00    0.00    0.00     0.00      -16.00
  Spotify         -9.00  -0.50   8.50     -7.00    0.00    0.00    -7.00      -16.00
Checks:
  [FAIL] POSITIVE_GAIN_FORBIDDEN: Quiet Podcast: the manual trim of +3 dB is a digital boost. It was refused and counts as 0 dB.
  [PASS] LIMITER_OK: The limiter ceiling of -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: The session lasts 120 min, within the 4-hour play cap of 240 min.
  [PASS] RAW_SPREAD_NOTE: The sources are 7 dB apart, a jump of more than 6 dB when you switch. With the trims it is 0 dB, 7 dB less of a volume shock.
Recommendations:
  - Set manual_trim_db to 0 or below, and raise the gain of the analog preamplifier if the source is too quiet.
Assumptions:
  - The loudness is the integrated one of ITU-R BS.1770, and each value stands for all that the source plays. A single track can be louder or quieter.
  - True peaks are measured with oversampling. Plain sample peaks are lower and hide inter-sample overs.
  - The loudness range is reported but not judged.
  - One source plays at a time. Several at once add up, and only the limiter holds them then.
CamillaDSP:
  # Cut-only loudness trims. Merge them into your configuration, before any crossover.
  # Keep the limiter last.
  # Verdict FAIL: what was refused is not in here. Correct the inputs before you use it.
  # One source plays at a time: put only its trim into the pipeline. The deepest cut is in there now.
  #   trim_quiet_podcast: Quiet Podcast
  #   trim_spotify: Spotify
  filters:
    trim_quiet_podcast:
      type: Gain
      parameters:
        gain: 0.0
        inverted: false
        mute: false
    trim_spotify:
      type: Gain
      parameters:
        gain: -7.0
        inverted: false
        mute: false
    lufs_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]
      names:
        - trim_spotify
        - lufs_limiter
Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the volume down before you load or remove the filters, and raise it slowly.
exit 1
```

The filters are still cut-only: what was refused is never in them. Do not use them before the inputs are corrected.

## Anchor and quiet offset

| Anchor mode | All sources are cut down to | Use it if |
|---|---|---|
| `target` (default) | `target_lufs + quiet_offset_db` | You want a fixed level. A source below it warns |
| `quietest` | The same, or the quietest source if that is lower | Every source should end up equally loud |

**With `quietest`, the offset does not count from the quietest source.** It lowers the target, and then the lower of the two wins. With a record at -20 LUFS and a
target of -16 LUFS:

| `quiet_offset_db` | Down to, with `target` | Down to, with `quietest` |
|---|---|---|
| 0 dB | -16 LUFS | -20 LUFS |
| -2 dB | -18 LUFS | -20 LUFS |
| -4 dB | -20 LUFS | -20 LUFS |
| -6 dB | -22 LUFS | -22 LUFS |

So a small offset can change nothing. To be 6 dB below the record, set the target to -20 LUFS and the offset to -6 dB.

## Use it in CamillaDSP

`--emit-yaml` prints only the filters and the pipeline:

```sh
python3 -m garage_audio.lufs_normalizer --preset mixed-garage-sources --emit-yaml
```

```yaml
# Cut-only loudness trims. Merge them into your configuration, before any crossover.
# Keep the limiter last.
# One source plays at a time: put only its trim into the pipeline. The deepest cut is in there now.
#   trim_spotify_connect: Spotify Connect
#   trim_airplay_classic_rock: AirPlay Classic Rock
#   trim_podcast: Podcast
filters:
  trim_spotify_connect:
    type: Gain
    parameters:
      gain: -7.5
      inverted: false
      mute: false
  trim_airplay_classic_rock:
    type: Gain
    parameters:
      gain: -2.5
      inverted: false
      mute: false
  trim_podcast:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
      mute: false
  lufs_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names:
      - trim_spotify_connect
      - lufs_limiter
```

**Nothing here loads it, and nothing switches the trim when the source changes.** The snippet is meant for a CamillaDSP configuration of your own.

1. **Turn the volume down** and keep a copy of the present configuration.
2. **Use one trim at a time.** They are alternatives: in series they would add up. Without a choice, the deepest cut is in the pipeline, which is
   safe for every source. `--emit-yaml --source "Podcast"` prints the snippet for that source alone.
3. **Merge the filters** into the `filters:` that you have, and put the trim before any crossover. A second `filters:` or `pipeline:` key makes the file invalid.
4. **Keep the limiter last**, on every output that has a loudspeaker. With a crossover, it moves behind the crossover.
5. **Check the file** with `camilladsp --check config.yml`, and a JSON copy with the [DSP linter](dsp-linter.md).
6. **Load it and raise the volume slowly.** Turn it down again before you take the trims out, or the old level is back at once.

If your player has an input volume for each source, the same trim can go there instead. See
[where the trim goes](guides/source-switching-and-sample-rate-guide.md#where-the-trim-goes).

## From Python

```python
from garage_audio.lufs_normalizer import (assert_cut_only, audit_lufs_normalizer, camilladsp_yaml,
                                          compute_source_trims)

sources = [
    {'name': 'Spotify Connect', 'integrated_lufs': -8.5, 'true_peak_dbtp': -0.3, 'lra_lu': 5},
    {'name': 'Podcast', 'integrated_lufs': -16, 'true_peak_dbtp': -1.5, 'lra_lu': 6},
    {'name': 'Vinyl', 'integrated_lufs': -20, 'true_peak_dbtp': -3.5, 'lra_lu': 11},
]
trims = compute_source_trims(sources, anchor_mode='quietest')
assert_cut_only(trims)                      # raises if anything boosts
for trim in trims:
    print(trim.name, trim.final_trim_db, trim.post_trim_lufs)

report = audit_lufs_normalizer(sources, anchor_mode='quietest', session_minutes=180)
print(report.status, report.raw_spread_db, report.normalized_spread_db)
print(camilladsp_yaml(report, 'Podcast').splitlines()[2])
```

```text
Spotify Connect -11.5 -20.0
Podcast -4.0 -20.0
Vinyl 0.0 -20.0
PASS 11.5 0.0
#   trim_podcast: Podcast
```

An invalid value raises `LufsNormalizerError`, a `ValueError` with `code` and `message`. The functions differ in how they treat a boost:

| Function | Result | A value above 0 dB |
|---|---|---|
| `compute_source_trims(sources, ...)` | One `SourceTrim` for each source | A quiet offset raises. A manual trim counts as 0 dB and sets `manual_trim_refused` |
| `audit_lufs_normalizer(sources, ...)` | The `LufsNormalizerReport`; `to_dict()` is the JSON report | `FAIL`, and it counts as 0 dB |
| `assert_cut_only(trims, quiet_offset_db, config)` | Nothing | Raises. An unsafe limiter in `config` raises too |
| `camilladsp_yaml(report, source_name=None)` | The YAML snippet | Cannot occur; it is checked again |

`camilladsp_config(report, source_name=None)` returns the same as a dict, and `list_presets()` the values of all presets.

## Options

In a JSON file, the names have underscores, for example `target_lufs`. The file has these fields and `sources`, or is just the list of sources.

| Option | Range | Meaning |
|---|---|---|
| `--preset`, `--input` | | Start from a [preset](#presets) or a JSON file; `-` reads stdin |
| `--target-lufs` | -40 to -5 LUFS, default -16 | Loudness to cut down to |
| `--anchor-mode` | `target`, `quietest` | [See above](#anchor-and-quiet-offset) |
| `--quiet-offset-db` | -40 to 0 dB, default 0 | Lowers the target for quiet hours |
| `--max-true-peak-dbtp` | -6 to -0.3 dBTP, default -1 | Ceiling for the true peaks after the trim |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS, default -1 | Limiter ceiling |
| `--session-minutes` | Above 0, at most 240 min | Length of the session. Without it, the play cap is not judged |
| `--json`, `--emit-yaml` | | Print the whole report as JSON, or only the YAML |
| `--source` | | With `--emit-yaml`: only this source |
| `--all`, `--list-presets` | | Judge or list all presets |

A source has a `name`, `integrated_lufs` (-70 to 3), `true_peak_dbtp` (-70 to 12), `lra_lu` (0 to 60) and, if wanted, `manual_trim_db` (-60 to 0). There can be up to 32.

### Judgements

| Check | `WARN` | `FAIL` |
|---|---|---|
| Manual trim, quiet offset | | Above 0 dB |
| Limiter ceiling | | Outside -12.0 to -0.1 dBFS |
| Session | | Above 240 min, the 4-hour play cap |
| Loudness of a source | Below the target | |
| Peak-to-loudness ratio | Below 6 dB | |

Sources more than 6 dB apart, a true-peak guard at work and a limiter below the peaks are only noted. The limits are those of the
[safety invariants](guides/safety-invariants.md).

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL` |
| 2 | Invalid value or wrong option, with one `error:` line on stderr |

## Engine Limits

**It is no loudness meter.** You supply static integrated LUFS and true-peak numbers, for example from an EBU R128 meter. The tool does not listen to the
source, and wrong numbers give wrong trims with a `PASS`.

**One trim stands for everything a source plays.** A streaming service has quiet and loud albums, and a single track can be far from the average. The trim does not
follow it. If the app normalizes loudness itself, leave that setting alone after you have measured, because it changes the numbers.

**Dynamics stay as they are.** The loudness range (LRA) is reported but not judged, and nothing is compressed. Quiet passages of a record can still disappear next to
a podcast of the same integrated loudness.

**It cannot replace analog gain.** A quiet phono source needs its gain at the preamplifier, before the converter. A digital boost would take the headroom that
the cuts protect, and bring up noise with the music. The tool only tells you how much is missing.

**The true-peak guard comes first.** A source with peaks above the ceiling is cut further and ends up quieter than the target, also with `quietest`. The
report notes the guard, and `normalized_spread_db` shows what is left between the sources.

**Later filters are not counted.** The true peaks are those after the trim. A crossover or an equalizer can raise them again, even with cuts alone, and only the limiter
is behind them.

**The limiter is a clamp, not a protection against heat.** It cuts peaks and does not know your driver. A `PASS` says nothing about the power that your
speakers can take: see the [limiter advisor](limiter-advisor.md) and the [thermal compression advisor](thermal-compression-advisor.md).

**One source at a time.** Two sources that play together add up.

**It does not protect hearing.** LUFS is a level in the file and not at your ears. The knob of the amplifier decides, and the
[hearing safety advisor](hearing-safety-advisor.md) covers how loud and how long. The play cap is only compared with the number you type in; nothing is stopped.

**Read-only, always.** There is no option to apply, load or play anything. The tool never touches live audio.

## Tests

```sh
PYTHONPATH=. python3 -B tests/lufs_normalizer.py
```

They are synthetic and need no hardware.

## Related pages

- [Cut-only trims](guides/source-switching-and-sample-rate-guide.md#cut-only-trims) in the source switching guide, with sample rates and clocks of each source.
- [Match the loudness](guides/abx-listening-tests-and-loudness-matching.md#match-the-loudness) for a fair listening test.
- [Loudness contour advisor](loudness-contour-advisor.md): the bass that gets lost when you listen quietly.
- [Gain staging](gain-staging.md): from the converter to the amplifier.
