# Zone sync planner

`garage-audio sync` works out how long to delay each of 2 to 16 zones, so that all of them play at the same time. It
adds up the latency of every zone from its settings, or uses arrival times that you measured, and checks the result
against fixed safety limits. The code is in `garage_audio/zone_sync.py` (standard library only).

**The safety rule: only delay, never boost.**

- Every delay is between 0 and 1000 ms, never negative. A plan that needs more is refused.
- The slowest zone is the anchor: it gets exactly 0 ms, and the others wait for it. No zone waits longer than needed.
- No gain is above 0 dB. The planner sets no gain at all.

It is read-only: it plays nothing, writes nothing and applies nothing. It does not measure either. The CamillaDSP and
Snapcast settings in a plan are a preview, marked `"applied": false`.

For the delay between subwoofers in one room, see the [multi-subwoofer optimizer](multisub-optimizer.md).

## Quick start

```sh
garage-audio sync plan --preset-demo
garage-audio sync plan --zones-json zones.json --mode open_doorway
garage-audio sync calibrate --measurements-json offsets.json
garage-audio sync plan --zones-json zones.json --json > plan.json
garage-audio sync audit --plan-json plan.json
```

## How the latency is added up

| Part | Zone field | Calculation |
|---|---|---|
| Network | `network_jitter_ms` | As given, counted in full |
| Playout buffer | `snapcast_buffer_ms` | As given; the buffer of the transport, whatever it is called there |
| CamillaDSP chunk | `chunksize` | `chunksize / sample_rate_hz * 1000`. `camilladsp_chunk_ms` can be given instead, and wins |
| Linear-phase FIR filter | `fir_taps` | `(fir_taps - 1) / (2 * sample_rate_hz) * 1000`; 0 for 0 or 1 taps |
| DAC | `dac_latency_ms` | As given |
| Way to the listener | `acoustic_distance_m` | `acoustic_distance_m / 0.343` |

For example, 4097 taps at 48 kHz delay by 42.67 ms, and 3 m of air by 8.75 ms. For a minimum-phase filter, leave
`fir_taps` out: it does not delay by half its length.

The delay of a zone is the latency of the slowest zone minus its own. If several zones are equally slow, the anchor is
the first of them by name, so the order of the zones does not matter.

CamillaDSP gets the delay in whole samples. `residual_error_ms` is what is left over by that: at most half a sample,
which is about 0.01 ms at 48 kHz.

### Transport presets

| `preset` | Network | Buffer | Chunk | DAC | Total at 48 kHz |
|---|---|---|---|---|---|
| `snapcast_local` | 5 ms | 400 ms | 1024 samples | 5 ms | 431.3 ms |
| `airplay2` | 10 ms | 500 ms | 1024 samples | 5 ms | 536.3 ms |
| `spotify_connect` | 15 ms | 300 ms | 1024 samples | 5 ms | 341.3 ms |
| `usb_dac_direct` | 0 ms | 0 ms | 1024 samples | 3 ms | 24.3 ms |
| `bluetooth_sbc` | 30 ms | 150 ms | 1024 samples | 10 ms | 211.3 ms |

These are starting points, not measurements. Buffers differ between devices and versions; some AirPlay 2 streams use
about 2000 ms. Every field you give wins over the preset, and changes only that one value. Without a preset, a missing
latency counts as 0.

### Zones file

A list of zones, or an object that also holds `mode`, `sample_rate_hz` and `adjacent_pairs`:

```json
{
  "mode": "open_doorway",
  "zones": [
    {"zone_id": "garage", "preset": "snapcast_local", "fir_taps": 4097, "acoustic_distance_m": 3},
    {"zone_id": "kitchen", "preset": "snapcast_local", "snapcast_buffer_ms": 380, "acoustic_distance_m": 2}
  ],
  "adjacent_pairs": [
    {"zone_a": "garage", "zone_b": "kitchen", "doorway_distance_m": 2.5}
  ]
}
```

Only `zone_id` is required. A zone can also have its own `sample_rate_hz`, a `name` and a `description`. An unknown key
is refused, because a misspelled latency would otherwise count as 0.

## Sync modes

| `--mode` | Warns above a group latency of | For |
|---|---|---|
| `music` | 500 ms | Music in several rooms. Above the limit, play, pause and volume feel slow |
| `video_lipsync` | 150 ms | Sound for a picture. A note says by how much to delay the picture |
| `open_doorway` | 500 ms | Rooms with open doors between them. Warnings about sound from next door say more, and one appears if no adjacent zones are given |

The group latency is that of the slowest zone. The mode only changes warnings and notes, never the delays.

## Sound through a doorway

Two zones in perfect sync are still heard apart at a doorway, because the sound from the next room travels further. Give
the distance with `adjacent_pairs`, or in a zone with
`"adjacent_to": [{"zone_id": "kitchen", "doorway_distance_m": 2.5}]`. A pair that is given twice counts once; if the
distances differ, the shortest counts.

| Arrival apart | `issue` | What you hear |
|---|---|---|
| Below 1 ms (0.34 m) | `none` | One sound |
| 1 to 30 ms (0.34 to 10.3 m) | `comb_filtering` | Coloured sound: some frequencies cancel, others add up |
| Above 30 ms (10.3 m) | `haas_echo` | A separate echo, beyond the range in which the ear fuses both (Haas effect) |

**No delay removes this for both rooms:** what helps one makes the other worse. Lower one of the zones, turn its speakers
away from the door, or close it.

## Calibration from measurements

Settings only give an estimate. For a real alignment, measure how much later than a reference zone each zone is heard:
play a click in both, and record it with one microphone at the same distance from both. Measure at least 3 times, better 5
to 10. This tool does not do the recording.

```json
{
  "reference_zone": "garage",
  "unit": "ms",
  "measurements": {
    "kitchen": [12.1, 11.9, 12.0, 85.0, 12.2],
    "patio": [-30.2, -29.8, -30.0]
  }
}
```

Positive is later than the reference, negative is earlier. With `"unit": "samples"`, `sample_rate_hz` is used to convert.
The measurements can also be a list with `zone_id` and one of `offsets_ms`, `offsets_samples` or `offsets`. There can be 1
to 15 zones besides the reference.

1. **Median.** The median of the trials is hardly moved by a single wrong one.
2. **Outliers.** Trials further from the median than 3.5 times the scaled MAD (the median distance from the median, times
   1.4826) are left out, and the median is taken again. If more than half of the trials are equal, the MAD is 0 and
   nothing is left out; the median still holds.
3. **Shift.** The zone that is heard last gets 0 ms and all others a delay, also the reference zone if it is not the last.

| `confidence` | When |
|---|---|
| `high` | At least 3 trials left, a MAD of at most 1 ms, none further than 3 ms from the median, and at most a quarter outliers |
| `medium` | Everything in between |
| `low` | Fewer than 3 trials, or a MAD above 3 ms |

`mad_ms` and `iqr_ms` (the range of the middle half) show how repeatable the remaining trials are. **A MAD above 3 ms sets
`excessive_drift` and gives a warning:** the clocks drift or the network jitters, and a fixed delay will not hold. Fix
that first, then measure again.

The calculated delays come on top of those that were active during the measurement.

## Commands

| Action | What it does |
|---|---|
| `plan` | The delays from the latency of every zone |
| `calibrate` | The delays from measured arrival times |
| `audit` | Checks a plan or a calibration against the safety limits |

| Option | Actions | Meaning |
|---|---|---|
| `--zones-json PATH_OR_JSON` | `plan` | The [zones](#zones-file) |
| `--preset-demo` | `plan` | Three example zones instead |
| `--mode NAME` | `plan` | See [sync modes](#sync-modes). Default: that of the input, otherwise `music` |
| `--measurements-json PATH_OR_JSON` | `calibrate` | The [measurements](#calibration-from-measurements) |
| `--unit` | `calibrate` | `ms` or `samples`. Default: that of the input, otherwise `ms` |
| `--plan-json PATH_OR_JSON` | `audit` | The plan, also as printed with `--json` |
| `--sample-rate HZ` | `plan`, `calibrate` | 8000 to 384000 Hz. Default: that of the input, otherwise 48000. A zone's own rate wins |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) |

A `PATH_OR_JSON` that starts with `{` or `[` is read as JSON, anything else as a file.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | Success. Warnings do not change it |
| 1 | The plan fails its safety audit, or a file cannot be read or is not JSON |
| 2 | A usage error, a refused value, or invalid JSON on the command line |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`.

## Examples

### Plan

```sh
garage-audio sync plan --preset-demo
```

```text
Zone sync plan for 3 zones, mode music. Nothing was applied.
  garage   latency   482.75 ms, delay 0.00 ms (0 samples at 48000 Hz), slowest
  kitchen  latency   437.16 ms, delay 45.58 ms (2188 samples at 48000 Hz)
  patio    latency   223.00 ms, delay 259.75 ms (12468 samples at 48000 Hz)
Group latency: 482.75 ms, set by garage
Doorway garage - kitchen: 2.5 m, sound arrives 7.29 ms apart
Left over by whole samples: at most 0.0012 ms
Safety audit: passed
Warning: garage and kitchen: sound through the doorway arrives 7.3 ms apart, close enough to colour the sound (comb filtering).
```

Notes and the safety rule follow.

### Calibrate

With the measurements from above in `offsets.json`:

```sh
garage-audio sync calibrate --measurements-json offsets.json
```

```text
Zone calibration against garage. Nothing was applied.
  garage   reference zone, delay 12.05 ms (578 samples at 48000 Hz)
  kitchen  offset +12.05 ms (MAD 0.10 ms, 4 of 5 trials, high confidence), delay 0.00 ms (0 samples at 48000 Hz), slowest
  patio    offset -30.00 ms (MAD 0.20 ms, 3 of 3 trials, high confidence), delay 42.05 ms (2018 samples at 48000 Hz)
Left over by whole samples: at most 0.0083 ms
Safety audit: passed
```

The trial of 85 ms was left out. The kitchen is heard last, so the garage waits for it too.

### Audit

So a script can stop at an unsafe plan:

```sh
garage-audio sync audit --plan-json plan.json || exit 1
```

A plan in which somebody set the delay of a zone to -5 ms:

```text
Safety audit: FAILED
  - zones[1].compensation_delay_ms: must be a finite number from 0 to 1000 ms
  - zones: the alignment could not be checked, because a zone is not valid
```

## Safety audit

Every plan and calibration goes through `audit_zone_sync_plan`. It checks any other plan too, for example one that was
edited by hand. These are errors:

| Check | Error |
|---|---|
| `structure` | Not 2 to 16 zones, an unknown mode, or contents that cannot be read |
| `finite_numbers` | A number anywhere is NaN or infinite |
| `not_applied` | `applied` is missing, or anything but `false` anywhere in the plan |
| `zone_ids` | A `zone_id` is empty, invalid or used twice |
| `sample_rates` | A `sample_rate_hz` outside 8000 to 384000 Hz |
| `delay_bounds` | A delay below 0 or above 1000 ms, or a `compensation_samples` that is not a whole number from 0 to the samples of 1000 ms, or is more than half a sample from the delay |
| `anchoring` | No zone has a delay of 0, `anchor_zone_id` names another one, or the zones are not lined up with these delays |
| `zero_gain` | `max_gain_db` is missing, a gain anywhere is above 0 dB, or a `scale` is anything but `dB` |
| `preview` | A CamillaDSP or Snapcast preview does not match the delay of its zone, or DSP or player settings stand in any other place |

The audit ignores what a plan says about its own safety. It never raises: what cannot be read is an error. A high group
latency and sound through a doorway are worked out again from the zones, and only give warnings.

- **DSP and player settings** are the previews themselves, `filters`, `mixers`, `pipeline`, `processors`, `parameters`,
  `delay`, `added_delay_ms` and `client_latency_change_ms`. They may stand only in the `camilladsp_preview` and
  `snapcast_preview` of a zone, where they are compared with its delay.
- **Messages.** A key that is not a plain name (up to 40 letters, digits and `_`) is shown as `<key>`, and a zone with such an
  id as its place, for example `zones[0]`. At most 100 errors and 100 warnings are listed.

## JSON output

`plan` prints `{"ok": ..., "plan": {...}}` and `calibrate` prints `{"ok": ..., "calibration": {...}}`, where `ok` says
whether the audit passed. `audit` prints `ok`, `passed`, `errors`, `warnings`, `checks` and `applied`.

| Object | Fields |
|---|---|
| Both | `applied`, `sample_rate_hz`, `zone_count`, `anchor_zone_id`, `min_compensation_delay_ms` (always 0), `max_compensation_delay_ms`, `max_residual_error_ms`, `max_gain_db` (always 0), `zones`, `warnings`, `notes`, `safety_rule`, `safety` |
| `plan` | Also `mode`, `anchor_latency_ms`, `group_latency_limit_ms`, `excessive_group_latency`, `bleed_assessments` |
| `calibration` | Also `reference_zone`, `unit` |
| Each zone | `zone_id`, `sample_rate_hz`, `is_anchor`, `compensation_delay_ms`, `compensation_samples`, `effective_delay_ms`, `residual_error_ms`, `abs_residual_error_ms`, `camilladsp_preview`, `snapcast_preview` |
| Each zone of a plan | Also `preset` if given, `breakdown`, `total_latency_ms` |
| Each zone of a calibration | Also `is_reference`, `median_offset_ms`, `mad_ms`, `iqr_ms`, `trial_count`, `inlier_count`, `outlier_count`, `confidence`, `excessive_drift` |

### Previews

The kitchen of the demo:

```json
{
  "camilladsp_preview": {
    "applied": false,
    "max_gain_db": 0.0,
    "filters": {
      "zone_sync_delay": {"type": "Delay", "parameters": {"delay": 2188, "unit": "samples", "subsample": false}}
    },
    "pipeline": [
      {"type": "Filter", "channels": [0, 1], "names": ["zone_sync_delay"]}
    ]
  },
  "snapcast_preview": {
    "applied": false,
    "max_gain_db": 0.0,
    "added_delay_ms": 45.582119,
    "client_latency_change_ms": -46
  }
}
```

- **Use one of them for a zone, never both.** Otherwise it is delayed twice.
- The Snapcast change is negative on purpose. The latency of a Snapcast client says how late its output is, and the
  client plays that much earlier. Add the change to the latency that is set now. It is in whole milliseconds.
- The CamillaDSP part is a fragment, not a complete configuration. Channels 0 and 1 are the left and right channel of the
  zone; map them to your own system.

## From Python

```python
from garage_audio import zone_sync

latency = zone_sync.compute_zone_latency_ms({'preset': 'snapcast_local', 'fir_taps': 4097})
plan = zone_sync.plan_zone_sync([{'zone_id': 'garage', 'preset': 'snapcast_local'},
                                 {'zone_id': 'patio', 'preset': 'bluetooth_sbc'}], mode='music')
calibration = zone_sync.calibrate_zone_offsets('garage', {'patio': [-30.2, -29.8, -30.0]})
report = zone_sync.audit_zone_sync_plan(plan)
```

Refusals are `ZoneSyncError`, a `ValueError` with a `code`.

## Limitations

- **A fixed delay does not correct clock drift.** Zones with separate clocks and no common sync move apart again.
- **Alignment holds for one place per zone.** Every metre closer to or further from the speakers changes it by 2.9 ms.
- The planned latencies are estimates. A passed audit means that the plan is within the limits, not that the zones are in
  sync: listen, or measure again.
- Bluetooth latency changes between devices and often between connections. Calibrate after every change.
- The bleed check only looks at arrival times. It knows nothing about levels, doors or walls.
