# Gain staging planner

`garage-audio gain-staging` answers three questions about the way from a DAC to the speakers: does the DAC overdrive the
amplifier, how loud is its hiss at the seat, and which DAC channel plays what. It also checks such a plan against fixed
safety limits. The code is in `garage_audio/gain_staging.py` (standard library only).

**The safety rule: only cut, never boost.**

- No trim, pad, limiter ceiling or mixer gain is above 0 dB.
- A subwoofer that plays left and right together gets each of them 6.02 dB lower, so the sum stays below 0 dBFS.
- Every tweeter channel demands a high-pass of at least 800 Hz.

It is read-only: it plays nothing, writes nothing and applies nothing. The CamillaDSP mixer in a plan is a preview,
marked `"applied": false`.

For the power the amplifier needs to reach a level, see the [loudness planner](loudness-planner.md).

## Quick start

```sh
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.4
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4 --json > matrix.json
garage-audio gain-staging audit --plan-json matrix.json
```

## DAC presets

The voltage is that of a full-scale (0 dBFS) sine.

| `--dac-preset` | Output at 0 dBFS | Dynamic range | For |
|---|---|---|---|
| `usb_dongle_1vrms` | 1 Vrms (+2.22 dBu) | 108 dB | USB dongles and phone-size DACs |
| `consumer_2vrms` | 2 Vrms (+8.24 dBu) | 112 dB | Consumer line outputs (RCA). The default |
| `balanced_pro_4dbu` | 4 Vrms (+14.26 dBu) | 116 dB | Balanced outputs. +4 dBu (1.228 Vrms) is the **nominal** level; full scale is 10.3 dB above it |
| `studio_interface_16dbu` | 4.887 Vrms (+16 dBu) | 118 dB | Studio interfaces. +16 dBu is the full-scale level |

These are classes of devices, not measurements. If the data sheet states a maximum output, give it with `--dac-vrms` or
`--dac-dbu`; it wins over the preset. Both together are refused unless they agree to 0.01 dB. Without a preset, the
dynamic range is 112 dB.

`dBu = 20 * log10(Vrms / 0.7746)`, where 0.7746 V is the square root of 0.6.

## From the DAC to the amplifier

```text
0 dBFS -> digital trim -> limiter -> DAC -> analog pad -> amplifier input -> speaker -> seat
```

| Value | Calculation |
|---|---|
| `post_trim_vrms` | DAC output at 0 dBFS, lowered by `digital_trim_db + analog_pad_db` |
| `post_limiter_vrms` | The same, lowered by `min(digital_trim_db, limiter_ceiling_db) + analog_pad_db` |
| `overdrive_db` | `20 * log10(post_trim_vrms / amp_input_sensitivity_vrms)`; `headroom_margin_db` is its negative |
| `clips_amp_before_0dbfs` | `true` if the DAC delivers more than the amplifier input takes |
| `under_drives_amp` | `true` if more than 6 dB are missing for full power |
| `digital_clip_point_dbfs` | The level before the trim from which the amplifier clips. At most 0; without clipping it is 0 |

The input sensitivity is the voltage that drives the amplifier to its rated power. It is in the data sheet, usually
between 0.7 and 2 Vrms.

**The limiter does not count against clipping.** It is a protection for peaks, not a volume control: a DAC that only
stays below the amplifier's limit because of the limiter would be limited all the time. Use a pad or a trim.

## Hiss

The noise of a DAC is constant. `dac_noise_vrms` is the full-scale output lowered by the dynamic range; from there:

| Value | Calculation |
|---|---|
| `post_pad_noise_vrms` | Lowered by the analog pad |
| `amp_output_noise_vrms` | Raised by the amplifier gain |
| `idle_spl_1m_db` | `speaker_sensitivity_db_1w1m + 10 * log10(amp_output_noise_vrms^2 / speaker_impedance_ohm)` |
| `idle_spl_listening_db` | Minus `20 * log10(distance_m)` |

**A digital trim does not lower the hiss, an analog pad does.** The trim makes the music quieter before the DAC adds its
noise; the pad lowers both. To cure clipping, prefer a pad: it costs no dynamic range.

| At the seat | `hiss_risk` |
|---|---|
| Below 10 dB SPL | `inaudible` |
| 10 to below 20 dB SPL | `low`: only in a very quiet room, close to the speaker |
| 20 to below 30 dB SPL | `moderate`: audible in a quiet room |
| 30 dB SPL and more | `audible` |

The limits are rules of thumb. Give the distance to the nearest seat, because hiss is mostly heard up close.

## Channel matrix

| `--topology` | Roles, in the order of the default channels |
|---|---|
| `stereo` | `left`, `right` |
| `2.1` | `left`, `right`, `sub` |
| `2.2` | `left`, `right`, `sub_1`, `sub_2`; both subs play the mono sum |
| `biamp_2way` | `woofer_left`, `woofer_right`, `tweeter_left`, `tweeter_right` |
| `biamp_2way_sub` | The same, and `sub` |
| `multi_zone` | `zone1_left`, `zone1_right`, `zone2_left` and so on, for 2 to 9 zones. All zones play the same two inputs |

The DAC can have 2 to 18 channels. Without a map, the roles take the first channels in order. The tweeters are not on the
first two, because a player without a configuration sends the full range there.

A map names the channel of **every** role, and trims are given per role:

```sh
garage-audio gain-staging matrix --topology 2.1 --dac-channels 8 --index-base 1 \
  --map-json '{"left": 1, "right": 2, "sub": 8}' --trims-json '{"sub": -3}'
```

With `--index-base 1`, the map counts from 1, as the labels on most devices do. The result always counts from 0, like
CamillaDSP (`"channel_indexing": "0-based"`), and also shows `dac_channel_1based`. Unknown roles, a channel that is used
twice or does not exist, and a DAC with too few channels are refused.

### Tweeter protection

Low frequencies destroy a tweeter. Every tweeter channel therefore has `"tweeter_protection_required": true` and
`"min_hpf_hz": 800.0`, and the plan has a warning. **The mixer preview does not contain the high-pass.** Set it, and check
it with the tweeters disconnected, before you play anything. The [crossover advisor](crossover-advisor.md) helps to choose
the frequency. From Python, state it with `tweeter_hpf_hz`; a value outside 800 to 20000 Hz is refused.

### CamillaDSP preview

The mixer of the `2.1` example with 4 channels and a trim of -3 dB for the sub, without its description:

```json
{
  "applied": false,
  "mixer_name": "gain_staging_2.1",
  "mixers": {
    "gain_staging_2.1": {
      "channels": {"in": 2, "out": 4},
      "mapping": [
        {"dest": 0, "sources": [{"channel": 0, "gain": 0.0}]},
        {"dest": 1, "sources": [{"channel": 1, "gain": 0.0}]},
        {"dest": 2, "sources": [{"channel": 0, "gain": -9.0206}, {"channel": 1, "gain": -9.0206}]}
      ]
    }
  }
}
```

It is a fragment, not a complete configuration: it has no crossover, no high-pass and no limiter.

## Commands

| Action | What it does |
|---|---|
| `analyze` | Clipping, headroom and hiss, with recommendations |
| `matrix` | The DAC channel of every role |
| `audit` | Checks an analysis, a matrix or both against the safety limits |

| Option | Action | Meaning |
|---|---|---|
| `--dac-preset NAME` | `analyze` | See [DAC presets](#dac-presets) |
| `--dac-vrms VRMS`, `--dac-dbu DBU` | `analyze` | DAC output at 0 dBFS |
| `--dac-dynamic-range-db DB` | `analyze` | Above 0, at most 150. Default: that of the preset, otherwise 112 |
| `--digital-trim-db DB` | `analyze` | At most 0. Default: 0 |
| `--limiter-ceiling-db DB` | `analyze` | At most 0 dBFS. Default: -1 |
| `--analog-pad-db DB` | `analyze` | At most 0. Default: 0 |
| `--amp-sensitivity VRMS` | `analyze` | Input for full power. Default: 1.4 |
| `--amp-gain-db DB` | `analyze` | 0 to 100. Default: 26 |
| `--speaker-sensitivity DB` | `analyze` | At 1 W and 1 m. Default: 88 |
| `--speaker-impedance OHM` | `analyze` | Default: 8 |
| `--distance-m M` | `analyze` | Default: 2.5 |
| `--topology NAME` | `matrix` | See [channel matrix](#channel-matrix). Default: `stereo` |
| `--dac-channels N` | `matrix` | 2 to 18. Default: 2 |
| `--map-json JSON_OR_PATH` | `matrix` | The channel of every role |
| `--trims-json JSON_OR_PATH` | `matrix` | Trims in dB per role, at most 0 |
| `--index-base` | `matrix` | `0` or `1`, for the map. Default: 0 |
| `--multi-zone-count N` | `matrix` | 2 to 9, only for `multi_zone`. Default: 2 |
| `--plan-json JSON_OR_PATH` | `audit` | The plan, also as printed with `--json` |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) |

A `JSON_OR_PATH` that starts with `{` or `[` is read as JSON, anything else as a file.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | Success. Warnings do not change it, and neither does an `analyze` that finds clipping |
| 1 | `audit` finds a violation, or a file cannot be read or is not JSON |
| 2 | A usage error, a refused value, or invalid JSON on the command line |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`.

## Examples

### Analyze

```sh
garage-audio gain-staging analyze --amp-sensitivity 1 --analog-pad-db -3
```

```text
Gain staging analysis. Nothing was applied.
  DAC at 0 dBFS    2.000 Vrms (+8.24 dBu), consumer_2vrms
  After trim, pad  1.416 Vrms (+5.24 dBu), digital trim 0 dB, analog pad -3 dB
  After limiter    1.262 Vrms (+4.24 dBu), ceiling -1 dBFS
  Amplifier input  1.000 Vrms (+2.22 dBu) for full power: CLIPS from -3.02 dBFS up (3.02 dB too much)
  DAC noise        -4.0 dB SPL at 1 m, -12.0 dB SPL at 2.5 m: inaudible
Recommended: digital trim -3.03 dB, limiter ceiling -3.03 dBFS
  - Set the analog pad to -6.03 dB. This also lowers the hiss.
  - Or, without changing the pad, set the digital trim to -3.03 dB and the limiter ceiling to -3.03 dBFS. The hiss stays the same.
Warning: The DAC overdrives the amplifier input by 3.02 dB: it clips from -3.02 dBFS up.
Cuts only: no trim, pad, limiter ceiling or mixer gain above 0 dB, and no tweeter without a high-pass of at least 800 Hz.
```

### Matrix

```sh
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4 --trims-json '{"sub": -3}'
```

```text
Channel matrix 2.1 on a DAC with 4 channels. Nothing was applied.
  left   DAC channel 0 (output 1 counted from 1), from left 0.00 dB
  right  DAC channel 1 (output 2 counted from 1), from right 0.00 dB
  sub    DAC channel 2 (output 3 counted from 1), from left -9.02 dB + right -9.02 dB
Safety audit: passed
Warning: Not used and silent, counted from 0: DAC channel 3.
Cuts only: no trim, pad, limiter ceiling or mixer gain above 0 dB, and no tweeter without a high-pass of at least 800 Hz.
```

### Audit

To let a script stop at an unsafe plan, and to check both parts as one plan:

```sh
garage-audio gain-staging audit --plan-json matrix.json || exit 1
garage-audio gain-staging audit --plan-json '{"analysis": {...}, "matrix": {...}}'
```

A matrix in which somebody set the trim of the left channel to +3 dB:

```text
Safety audit: FAILED
  - matrix.channels[0].trim_db: must be a finite number of at most 0 dB
```

## Safety audit

`audit_gain_staging_plan` checks the result of `analyze`, of `matrix`, both as `{"analysis": ..., "matrix": ...}`, or a
plan that was written by hand. These are violations:

| Check | Violation |
|---|---|
| `structure` | Neither an analysis nor a matrix, roles that do not fit the topology, or contents that cannot be read |
| `finite_numbers` | A number anywhere is NaN or infinite |
| `not_applied` | `applied` is missing, or anything but `false` anywhere in the plan |
| `zero_gain` | A trim, pad, limiter ceiling or mixer gain is above 0 dB or not a number, or a gain is linear instead of in dB |
| `limiter_ceiling` | The ceiling is missing or above 0 dBFS. Above -0.1 dBFS gives a warning |
| `amp_clipping` | The DAC overdrives the amplifier input, going by the levels of both in volts or in dBu, or that cannot be told. Also an `overdrive_db` above 0, or a `headroom_margin_db` or `digital_clip_point_dbfs` below 0 |
| `channel_assignment` | A DAC channel is used twice, does not exist or is not a whole number (`true` is not 1, and neither is `1.0`; this includes `dac_channel_1based` and the `in` and `out` of a mixer), or the mixer and the channel list do not agree |
| `mono_sum` | An output with two or more sources has one above -6 dB, or together they can exceed 0 dBFS. Two equal ones need -6.0206 dB each |
| `tweeter_protection` | A tweeter channel without `tweeter_protection_required` and a `min_hpf_hz` from 800 to 20000, a `tweeter_hpf_hz` outside that range or below the highest stated `min_hpf_hz`, a `min_hpf_hz` of `tweeter_protection` below that of a tweeter channel, or an unknown role in a matrix without a `topology` |

The audit works out clipping again from the levels, and the worst of contradicting values counts: the highest DAC level and
the lowest input sensitivity.

**An analysis or a mixer is checked wherever it is in the plan**, because somebody may copy it from there. Any object with
`amp_interface`, `dac_output` or one of their levels has to pass `limiter_ceiling` and `amp_clipping`, so a fragment without
a limiter ceiling fails. The `sources` of any output have to pass `mono_sum`. The other checks of a matrix need it in its
usual place.

A channel whose role
contains `tweeter` is a tweeter, whatever its flags say. Without a `topology`, every role must be one from the
[channel matrix](#channel-matrix) or be marked with `is_tweeter`, because another name could hide a tweeter. It never raises:
what cannot be read is a violation.

A key that is not a plain name (up to 40 letters, digits and `_`) is shown as `<key>` in the messages. At most 100 violations
and 100 warnings are listed.

`checks` is a list of `{"name", "ok", "applicable"}`; `applicable` is `false` if the plan has nothing to look at for that
check. A matrix without a stated `tweeter_hpf_hz` passes with a warning.

## JSON output

`analyze` prints `{"ok": true, "analysis": {...}}` and `matrix` prints `{"ok": ..., "matrix": {...}}`, where `ok` says
whether the audit passed. `audit` prints `ok`, `applied`, `checks`, `violations` and `warnings`.

| Object | Fields |
|---|---|
| Both | `schema_version`, `applied`, `warnings` |
| `analysis` | `inputs`, `dac_output`, `amp_interface`, `noise_floor`, `recommendations` |
| `recommendations` | `recommended_digital_trim_db`, `recommended_limiter_ceiling_db`, `remediation_steps` |
| `matrix` | `topology`, `dac_channels`, `index_base` (always 0), `channel_indexing`, `tweeter_hpf_hz`, `channels`, `tweeter_protection`, `camilladsp_preview` |
| Each channel | `role`, `dac_channel_0based`, `dac_channel_1based`, `trim_db`, `is_tweeter`, `is_subwoofer`, `tweeter_protection_required`, `min_hpf_hz`, `sources` |

The recommended trim is the current one if nothing clips. The recommended ceiling is never above -1 dBFS, and never looser
than the current one.

## From Python

```python
from garage_audio import gain_staging

analysis = gain_staging.analyze_gain_staging('consumer_2vrms', analog_pad_db=-6, amp_input_sensitivity_vrms=1.0)
matrix = gain_staging.plan_channel_matrix('biamp_2way', 8, tweeter_hpf_hz=2500)
report = gain_staging.audit_gain_staging_plan({'analysis': analysis, 'matrix': matrix})
```

`vrms_to_dbu` and `dbu_to_vrms` convert levels. Refusals are `GainStagingError`, a `ValueError` with a `code`.

## Limitations

- **Everything is calculated from data sheets.** A passed audit means that the plan is within the limits, not that the
  wiring is right. Start with the volume down.
- The hiss is that of one DAC channel and one speaker. The amplifier's own noise, ground loops and other sources are not
  in it, and several speakers together are louder.
- Data sheets often state an A-weighted dynamic range; the unweighted noise is a few dB higher.
- The channel trims of a matrix do not count in the analysis. Give `analyze` the trim that is common to all channels.
- Unbalanced connections from a balanced output can halve the voltage, which is 6 dB less.
