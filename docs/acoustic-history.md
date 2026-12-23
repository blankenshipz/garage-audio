# Acoustic history, comparison and drift

Garage Audio can keep the results of room measurements, show what changed between two of them, and
report when the room or the system has moved away from a known good state. Operators and agents use
the same five `acoustic.*` operations. The code is in `garage_audio/acoustic_history.py`; the
[API contract](../API_CONTRACT.md#acoustic-history-operations) has the short reference.

A typical cycle:

1. Record a measurement after an accepted tuning and pin it as the reference.
2. Record another one after a change, or once in a while.
3. Compare the two, or ask for drift.

The history stores the numbers it is given. It does not measure, and it cannot tell whether a
measurement was made well. Compare only measurements made with the same microphone, position and level.

## Storage

- One JSON file, `acoustic-history.json`, in the application's private state directory.
- **Bounded.** The history holds 64 snapshots by default. When it is full, the snapshot recorded first
  is dropped. This goes by the order of recording, not by `recorded_at`, so an imported old measurement
  is not lost at once.
- **The pinned reference stays.** Rotation never drops it. There is at most one; pinning another
  snapshot replaces it. If the limit is one snapshot and that one is pinned, a new snapshot is refused
  unless it is recorded with `pin_as_reference`.
- **Atomic and private.** Each change writes a temporary file, syncs it and renames it over the old one.
  The file mode is `0600`. A failed write leaves the old file as it was.
- **Empty is fine, damaged is not.** A missing or empty file is an empty history. A file that is not
  valid JSON or has an invalid structure is refused by every operation and never overwritten. Move it
  away or restore a backup to continue.
- **Redacted.** Recognized credentials in text fields and in `dsp_summary` are replaced by `[redacted]`
  before anything is written: bearer tokens, `sk-` keys, pairs such as `api_key=`, `token=` and
  `password=`, and passwords in URLs. This is a safety net that works on patterns. Do not put secrets
  into notes.

The lock in `AcousticHistoryStore` covers the threads of one store. The application adds its own lock
between processes; other code that shares the file between processes needs one too.

## Snapshots

| Field | Content |
| --- | --- |
| `id` | Generated, 32 hexadecimal characters |
| `recorded_at` | UTC with whole seconds, such as `2026-01-05T18:00:00Z`. Default: now. An ISO-8601 time without an offset is read as UTC |
| `label` | 1 to 120 characters |
| `tags` | Up to 16, each 1 to 40 characters; stored in lower case, each one once |
| `notes` | Up to 2000 characters; may have several lines |
| `source`, `topology` | Up to 40 characters each; default `manual` and `2.0` |
| `active_scene` | Up to 120 characters, or null |
| `dsp_summary` | Any JSON object up to 8192 bytes, or null |
| `bands` | 1 to 1024 bands, each with exactly `freq_hz` (above 0, up to 1000000) and `db` (-1000 to 1000) |
| `metrics` | See below |
| `pinned_reference` | Whether this snapshot is the reference |

Bands are sorted by frequency. If a frequency occurs more than once, its levels are averaged in dB.
NaN and infinite numbers are refused.

These metrics are calculated from the bands unless the caller gives a number:

| Metric | Meaning |
| --- | --- |
| `avg_spl_db` | Mean of the band levels in dB |
| `peak_db`, `worst_peak_hz` | Highest level and its frequency |
| `dip_db`, `worst_dip_hz` | Lowest level and its frequency |
| `spread_db` | `peak_db` minus `dip_db` |
| `variance_db2` | Population variance of the band levels; lower is smoother |

`channel_imbalance_db`, `sub_level_db` and `headroom_db` cannot be calculated from the bands. They are
null unless given, and a check that needs a missing value is skipped.

## Comparison

`acoustic.compare` reports every change as after minus before.

- **Frequencies.** The comparison uses every measured frequency inside the range that both snapshots
  cover. Missing levels are interpolated linearly in dB over the logarithm of the frequency. Snapshots
  without a common range are refused.
- **Smoothness.** `smoothness_improvement_pct` is the percentage by which the variance fell, and is
  negative when it rose. Both variances are calculated on the common frequencies, so they can differ from
  `metrics.variance_db2`. If the earlier response was perfectly flat, a rise counts as 100% per dB² and
  stops at -100.
- **Verdict.** The points below are added. A sum above 0 is `improved`, below 0 is `regressed`, and 0 is
  `neutral`.

| Change | Points |
| --- | --- |
| Smoothness better or worse by at least 10% | +2 or -2 |
| Size of the channel imbalance smaller or larger by at least 0.5 dB | +1 or -1 |
| Headroom higher or lower by at least 1 dB | +1 or -1 |

The verdict does not judge level. A response can be `improved` and still have drifted, for example
when a bass peak is gone because the subwoofer is off.

## Drift

`acoustic.drift` compares the newest snapshot, by `recorded_at`, with the pinned reference. Without a pin
it uses the earliest snapshot, and `reference_is_pinned` is `false`. Both can be chosen by id.

| Status | Meaning |
| --- | --- |
| `insufficient_data` | There are not two different snapshots to compare |
| `nominal` | Every check is within its threshold |
| `drift_detected` | At least one check reached its threshold; see `findings` |

| Threshold | Default | Found when | Recommended |
| --- | --- | --- | --- |
| `max_band_shift_db` | 3.0 dB | The largest shift of one band, up or down, reaches it | Run `diagnostics_analyze`; check speaker, furniture and microphone positions |
| `channel_imbalance_db` | 2.0 dB | The imbalance now, or its change, reaches it | Check wiring, channel gains and placement symmetry |
| `sub_level_drop_db` | 3.5 dB | The subwoofer level dropped by this much | Check speaker and subwoofer wiring and the subwoofer level |
| `headroom_drop_db` | 3.0 dB | Headroom dropped by this much | Review the gain structure; keep the limiter on |
| `smoothness_regression_pct` | 25% | Smoothness got worse by this much | Run `diagnostics_analyze`; re-fit the cut-only EQ with `guided_tuning` |

A finding is a `warning`. At twice its threshold it is `critical`. Thresholds given in a request replace
the defaults for that request only. The recommended actions are text; nothing runs them.

## Agent harness operations

The operations go through `POST /api/operations` with an operator session, or through the MCP tool
`garage_operation`. The answer is the usual envelope `{ok,result,error}`; the responses below show
`result`. Some fields are left out where the text says so.

### acoustic.record

`label` and `bands` are required.

```json
{
  "operation": "acoustic.record",
  "args": {
    "label": "Accepted tuning",
    "bands": [
      {"freq_hz": 50, "db": 78}, {"freq_hz": 100, "db": 76},
      {"freq_hz": 1000, "db": 75}, {"freq_hz": 10000, "db": 74}
    ],
    "tags": ["main"],
    "metrics": {"channel_imbalance_db": 0.3, "sub_level_db": 80, "headroom_db": 12},
    "recorded_at": "2026-01-05T18:00:00Z",
    "pin_as_reference": true
  }
}
```

The result is the stored snapshot:

```json
{
  "id": "9a1a467d520c4b158acc62c6f4e7e8cb",
  "recorded_at": "2026-01-05T18:00:00Z",
  "label": "Accepted tuning",
  "tags": ["main"],
  "notes": "",
  "source": "manual",
  "topology": "2.0",
  "active_scene": null,
  "dsp_summary": null,
  "bands": [
    {"freq_hz": 50.0, "db": 78.0}, {"freq_hz": 100.0, "db": 76.0},
    {"freq_hz": 1000.0, "db": 75.0}, {"freq_hz": 10000.0, "db": 74.0}
  ],
  "metrics": {
    "avg_spl_db": 75.75, "peak_db": 78.0, "dip_db": 74.0, "spread_db": 4.0, "variance_db2": 2.1875,
    "worst_peak_hz": 50.0, "worst_dip_hz": 10000.0,
    "channel_imbalance_db": 0.3, "sub_level_db": 80.0, "headroom_db": 12.0
  },
  "pinned_reference": true
}
```

### acoustic.history

```json
{"operation": "acoustic.history", "args": {"limit": 10, "tag": "main", "include_bands": false}}
```

Newest first. `total` counts the whole history, whatever the filter. Each snapshot has a `band_count`, and
has `bands` only with `include_bands`. Shortened here:

```json
{
  "reference_id": "9a1a467d520c4b158acc62c6f4e7e8cb",
  "total": 2,
  "max_snapshots": 64,
  "snapshots": [
    {"id": "9a1a467d520c4b158acc62c6f4e7e8cb", "label": "Accepted tuning", "band_count": 4, "pinned_reference": true}
  ]
}
```

### acoustic.compare

```json
{
  "operation": "acoustic.compare",
  "args": {
    "before_id": "9a1a467d520c4b158acc62c6f4e7e8cb",
    "after_id": "39cae3383e2b45acbf20ccd5703d7451"
  }
}
```

The later snapshot has 74 dB at 50 Hz and a subwoofer level of 76 dB. `bands` is shortened to one entry:

```json
{
  "before_id": "9a1a467d520c4b158acc62c6f4e7e8cb",
  "after_id": "39cae3383e2b45acbf20ccd5703d7451",
  "bands": [{"freq_hz": 50.0, "before_db": 78.0, "after_db": 74.0, "delta_db": -4.0}],
  "rms_delta_db": 2.0,
  "mean_delta_db": -1.0,
  "max_shift_hz": 50.0,
  "max_shift_db": -4.0,
  "max_abs_shift_db": 4.0,
  "variance_before": 2.1875,
  "variance_after": 0.6875,
  "smoothness_improvement_pct": 68.571428571,
  "channel_imbalance_delta_db": 0.2,
  "sub_level_delta_db": -4.0,
  "headroom_delta_db": -0.5,
  "verdict": "improved",
  "summary": "Overall improved. The largest shift is -4.0 dB at 50 Hz (2.0 dB RMS over 4 bands). ..."
}
```

### acoustic.pin_reference

```json
{"operation": "acoustic.pin_reference", "args": {"snapshot_id": "9a1a467d520c4b158acc62c6f4e7e8cb"}}
```

The result is `{reference_id,snapshot}` with the whole snapshot, including its bands.

### acoustic.drift

Every argument is optional: `snapshot_id`, `reference_id` and `thresholds`.

```json
{"operation": "acoustic.drift", "args": {"thresholds": {"max_band_shift_db": 5}}}
```

For the same two snapshots only the subwoofer level is found. `comparison` is the result of
`acoustic.compare`, left out here; it is null for `insufficient_data`.

```json
{
  "status": "drift_detected",
  "snapshot_id": "39cae3383e2b45acbf20ccd5703d7451",
  "reference_id": "9a1a467d520c4b158acc62c6f4e7e8cb",
  "reference_is_pinned": true,
  "thresholds": {
    "max_band_shift_db": 5.0, "channel_imbalance_db": 2.0, "sub_level_drop_db": 3.5,
    "headroom_drop_db": 3.0, "smoothness_regression_pct": 25.0
  },
  "findings": [
    {
      "severity": "warning", "metric": "sub_level_drop_db", "delta": -4.0, "threshold": 3.5,
      "explanation": "The subwoofer level dropped 4.0 dB from the reference"
    }
  ],
  "recommended_actions": ["Check speaker/subwoofer wiring and subwoofer level"],
  "summary": "Drift from the pinned reference: 1 finding(s), 0 critical. The subwoofer level dropped 4.0 dB from the reference."
}
```

### Errors

| Code | Meaning |
| --- | --- |
| `invalid_arguments` | A missing, unknown or out-of-range argument |
| `invalid_request` | The arguments fit the schema but cannot be used, such as a bad time or two snapshots without a common range. Also a damaged history file |
| `not_found` | No snapshot has this id |
| `storage_invalid` | The history file cannot be read or written |

There is no operation to delete a snapshot. Python code can call `AcousticHistoryStore.delete_snapshot`;
deleting the reference leaves the history without one.

## Safety

These operations read, record and compare numbers. They never play sound, read hardware or change the DSP,
and no result or recommendation can relax a speaker-safety limit:

- EQ is cut-only.
- The protection limiter is always on.
- Measurement signals are at most -12 dBFS, and speaker identification tones at most -20 dBFS.
- The tweeter high-pass cannot go below its protection floor.
- Playback stops after 4 hours.

A new measurement or correction goes through its own tools with their own checks. See
[guided room tuning](guided-room-tuning.md) and [smart diagnostics](smart-diagnostics.md).
