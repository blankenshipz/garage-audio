# DSP snapshot integrity engine

A *golden snapshot* is a CamillaDSP configuration that you measured, listened to and archived as "this one is good". It
is only worth something if the file is still the one you archived, if it is still safe, and if you notice when the
running configuration is another one. This engine checks all three, and says which snapshot to go back to.

The code is in `garage_audio/dsp_snapshot_integrity_engine.py` (standard library only; PyYAML is not needed). It is
read-only: it uses no network, writes no file, plays nothing and never applies a configuration.

**A clean result is not a permission to play loud.** It says that a file is unchanged and passes the
[DSP linter](dsp-linter.md), not that it suits your speakers. See [what is not covered](#what-is-not-covered).

## Quick start

The command audits built-in example archives, the presets. To audit your own archive, use it [from Python](#from-python).

```console
$ python3 -m garage_audio.dsp_snapshot_integrity_engine --list-presets
golden_match_clean_3_backups              MATCH_CLEAN             The newest of three golden snapshots is running.
live_drifted_safe_cut_only                DRIFT_SAFE_CUT_ONLY     One room cut was deepened by 1 dB since the last golden snapshot.
live_safety_violation_needs_rollback      DRIFT_SAFETY_VIOLATION  A cut became a +6 dB boost and the limiter went to +3 dBFS.
corrupt_archive_fallback_to_older_golden  CORRUPT_HASH_MISMATCH   The file of the newest golden snapshot was altered.
unsafe_delete_last_golden                 REFUSED                 Asks for permission to delete the last golden snapshot.
unsafe_malformed_sha256                   REFUSED                 A recorded SHA-256 was cut off after 40 digits.
```

Without `--preset` it uses `golden_match_clean_3_backups`. `--json` prints one JSON object, and `--emit-yaml` prints the
rollback target.

## How the audit works

1. **Hash.** The SHA-256 of the UTF-8 bytes of every `yaml_text` is computed again and compared with `recorded_sha256`.
   Every byte counts, also comments, line ends and the last newline.
2. **Linter.** The [DSP linter](dsp-linter.md) checks every snapshot and the live configuration with a limit of 0 dB. A
   chain that gets above 0 dB, a missing limiter or a limiter above 0 dBFS is a violation, and so is YAML that cannot be
   read. A boost that headroom covers is a warning.
3. **Compare.** The live SHA-256 is compared with the *active golden snapshot*: the newest golden snapshot whose SHA-256
   is correct. A corrupt one is passed over.
4. **Choose.** The *rollback target* is the newest *valid* golden snapshot: correct SHA-256, no violation and no warning.

The newest snapshot has the highest `created_at_utc`; at the same time, the highest `snapshot_id` wins. The active golden
snapshot and the rollback target differ if the newest intact golden snapshot has linter findings.

## Classification

The first rule that applies wins:

| Order | `classification` | When | What to do |
|---|---|---|---|
| 1 | `CORRUPT_HASH_MISMATCH` | Any archived snapshot, golden or not, fails its SHA-256 | Do not restore that one; find out what changed it |
| 2 | `DRIFT_SAFETY_VIOLATION` | The live configuration has a violation, even if it equals the golden snapshot | Lower the volume and roll back |
| 3 | `MATCH_CLEAN` | The live SHA-256 is that of the active golden snapshot | Nothing |
| 4 | `DRIFT_SAFE_CUT_ONLY` | The live configuration is another one, or there is no golden snapshot, but it has no violation | Promote it to a new golden snapshot, or roll back |

A corrupt archive does not hide an unsafe live configuration: `live_classification` is the result of rules 2 to 4 alone,
and the flag for the rollback is set as well.

| Flag | Meaning |
|---|---|
| `ARCHIVED_SNAPSHOT_CORRUPT` | A snapshot fails its SHA-256; `corrupt_snapshot_ids` lists them |
| `SAFETY_REGRESSION_ROLLBACK_REQUIRED` | The live configuration has a linter violation |
| `LIVE_LINTER_WARN` | The live configuration has a linter warning, such as a boost that headroom covers |
| `NO_ACTIVE_GOLDEN_SNAPSHOT` | No golden snapshot has a correct SHA-256 |
| `LOW_GOLDEN_RETENTION_WARN` | Fewer valid golden snapshots than `min_golden_retention`, and never fewer than 2 |
| `NO_VALID_ROLLBACK_TARGET` | No golden snapshot is valid |

## Examples

The live configuration is unsafe: a cut became a boost, and the limiter was raised.

```console
$ python3 -m garage_audio.dsp_snapshot_integrity_engine --preset live_safety_violation_needs_rollback
DSP snapshot integrity: DRIFT_SAFETY_VIOLATION
  Flags            SAFETY_REGRESSION_ROLLBACK_REQUIRED, LIVE_LINTER_WARN
  Live             DRIFT_SAFETY_VIOLATION, 4 violations, 3 warnings
  Live SHA-256     55e5d2b404bdf82d7924ec5ae0cdfe2ce49c241d08d59f64ef862b195a8817a7
  Active golden    golden-2026-05-harshness-cut
  Golden SHA-256   af9f7be3bb9b19ff37f909e4fc15ae66b7ce1b065f6bf4d368b37d98050794c2
  Valid golden     3 of at least 2
  Rollback target  golden-2026-05-harshness-cut
Snapshots:
  VALID  golden  2026-01-10T18:00:00Z  golden-2026-01-first-tune  sha256 ok, 0 violations, 0 warnings
  VALID  golden  2026-03-14T17:30:00Z  golden-2026-03-second-mode  sha256 ok, 0 violations, 0 warnings
  VALID  other   2026-04-02T20:15:00Z  trial-2026-04-longer-delay  sha256 ok, 0 violations, 0 warnings
  VALID  golden  2026-05-23T16:45:00Z  golden-2026-05-harshness-cut  sha256 ok, 0 violations, 0 warnings
Live linter messages:
  - Output 2: the chain reaches +3.95 dB at 56.7 Hz; the limit is 0 dB.
  - Output 0: the limiter allows +3 dBFS.
  - Output 1: the limiter allows +3 dBFS.
  - Output 2: the limiter allows +3 dBFS.
  - Output 0: Filter room_cut_1 boosts by 6.00 dB on its own.
  - Output 1: Filter room_cut_1 boosts by 6.00 dB on its own.
  - Output 2: Filter room_cut_1 boosts by 6.00 dB on its own.
Recommendation: The live configuration fails the DSP linter: lower the volume and roll back to golden-2026-05-harshness-cut.
Read-only: nothing was changed and no sound was played.
```

The file of the newest golden snapshot was altered. The engine falls back to the one before it:

```console
$ python3 -m garage_audio.dsp_snapshot_integrity_engine --preset corrupt_archive_fallback_to_older_golden
DSP snapshot integrity: CORRUPT_HASH_MISMATCH
  Flags            ARCHIVED_SNAPSHOT_CORRUPT
  Live             DRIFT_SAFE_CUT_ONLY, 0 violations, 0 warnings
  Live SHA-256     af9f7be3bb9b19ff37f909e4fc15ae66b7ce1b065f6bf4d368b37d98050794c2
  Active golden    golden-2026-03-second-mode
  Golden SHA-256   d5c488a87416dfea529a1519d4095c3478797017512b1e34a34d0f2dc62304ae
  Valid golden     2 of at least 2
  Rollback target  golden-2026-03-second-mode
Snapshots:
  VALID  golden  2026-01-10T18:00:00Z  golden-2026-01-first-tune  sha256 ok, 0 violations, 0 warnings
  VALID  golden  2026-03-14T17:30:00Z  golden-2026-03-second-mode  sha256 ok, 0 violations, 0 warnings
  VALID  other   2026-04-02T20:15:00Z  trial-2026-04-longer-delay  sha256 ok, 0 violations, 0 warnings
  BAD    golden  2026-05-23T16:45:00Z  golden-2026-05-harshness-cut  sha256 MISMATCH, 3 violations, 0 warnings
Recommendation: Do not restore golden-2026-05-harshness-cut: the SHA-256 does not match. Restore the file from another backup or retire it, and find out what changed it. The live configuration is not the active golden snapshot, but passes the DSP linter. Listen and measure, then promote it to a new golden snapshot, or roll back to golden-2026-03-second-mode.
Read-only: nothing was changed and no sound was played.
```

A request that is refused:

```console
$ python3 -m garage_audio.dsp_snapshot_integrity_engine --preset unsafe_delete_last_golden
error [allow_delete_last_golden_refused]: allow_delete_last_golden: refused, the last golden snapshot is the only way back
```

```console
$ python3 -m garage_audio.dsp_snapshot_integrity_engine --preset unsafe_malformed_sha256 --json
{
  "error": {
    "code": "malformed_sha256",
    "message": "snapshots[3].recorded_sha256: must be exactly 64 lowercase hexadecimal digits"
  },
  "read_only": true,
  "applied": false
}
```

## Roll back

```sh
python3 -m garage_audio.dsp_snapshot_integrity_engine --preset corrupt_archive_fallback_to_older_golden --emit-yaml
```

This prints the text of the target exactly as it was archived, so its SHA-256 is still the recorded one. Without a valid
target nothing is printed on the standard output, and the exit status is 2. The engine does not load the text. Before you do:

1. Turn the volume down and stop the music.
2. Save the output to a new file and check it with `camilladsp --check`.
3. Load it, start quietly, and audit again with it as the live configuration. The result should be `MATCH_CLEAN`, or
   `CORRUPT_HASH_MISMATCH` as long as the damaged snapshot is still in the archive.

## From Python

```python
from garage_audio.dsp_snapshot_integrity_engine import audit_snapshot_archive, rollback_yaml, sha256_text

text = open('golden.yml', encoding='utf-8', newline='').read()      # newline='' keeps the line ends
request = {
    'snapshots': [{'snapshot_id': 'golden-1', 'created_at_utc': '2026-01-10T18:00:00Z', 'is_golden': True,
                   'yaml_text': text, 'recorded_sha256': sha256_text(text)}],
    'live_yaml_text': open('live.yml', encoding='utf-8', newline='').read(),
    'min_golden_retention': 3,
}
report = audit_snapshot_archive(request)
print(report['classification'], report['flags'], report['recommended_rollback_target_id'])
```

Record the SHA-256 once, when you archive the snapshot, and store it with the snapshot. Computing it at the time of the
audit, as this short example does, would never find a change. `rollback_yaml(request)` returns the text of the target.

The YAML reader knows the block style in which CamillaDSP configurations are usually written: maps, lists, `[a, b]` on one
line, quoted text and comments. Flow maps such as `{channel: 0}`, anchors, tags, multi-line text and tabs are not
supported. They count as a violation, with the line in `live_linter_messages` or `linter_messages`, so rewrite such a file
in block style.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Audited, **whatever the result**. A script has to read `classification` and `flags` |
| 2 | Refused or invalid. With `--json` the `error` object is on the standard output, else a line is on the standard error |

## Safety bounds

These requests are refused with exit code 2, from Python with a `SnapshotIntegrityError` that has the `code`:

| Code | Reason |
|---|---|
| `allow_delete_last_golden_refused` | `allow_delete_last_golden` is true. The last golden snapshot is the only way back |
| `allow_unsafe_drift_refused` | `allow_unsafe_drift` is true. A linter violation is never accepted |
| `empty_archive` | There are no snapshots |
| `duplicate_snapshot_id` | Two snapshots have the same id |
| `malformed_sha256` | `recorded_sha256` is not exactly 64 lowercase hexadecimal digits |
| `empty_live_config` | `live_yaml_text` is empty or blank |
| `invalid_retention` | `min_golden_retention` is not a whole number of at least 1. With 1, the floor of 2 still applies |
| `invalid_snapshot` | An id, a time or `is_golden` is malformed |
| `missing_field`, `unknown_field` | The request or a snapshot does not have exactly the fields it should |
| `invalid_request` | A wrong type, invalid Unicode, over 1 MiB of YAML or over 512 snapshots |
| `no_valid_rollback_target` | `--emit-yaml` without a valid golden snapshot |
| `unknown_preset`, `invalid_argument` | Wrong command line |

## What is not covered

- **A SHA-256 is no signature.** It finds damage and careless edits. Whoever can change the text and the recorded hash is
  not noticed, so keep a copy of the hashes somewhere else.
- **The linter is not told which speakers are connected.** It does not check here whether a tweeter has a high-pass or a
  ported subwoofer has a subsonic filter. For that, run the [DSP linter](dsp-linter.md) with the channels named.
- **Volume faders, hardware and coefficient files** are not part of the text of a configuration.
- For going back to an earlier container image instead of a DSP configuration, see [Docker rollback](docker-rollback.md).
