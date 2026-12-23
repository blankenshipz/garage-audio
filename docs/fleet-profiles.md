# Fleet profiles and bundle sync planning

If you look after more than one room or audio system, Garage Audio can keep a list of them, tell which
ones a [profile bundle](profile-bundles.md) suits, and log what was rolled out where. Operators and agents
use the same six `fleet.*` operations. The code is in `garage_audio/fleet_profiles.py`; the
[API contract](../API_CONTRACT.md#fleet-operations) has the short reference.

**The planner never applies anything.** No operation here contacts a target, opens a socket, plays sound,
imports a bundle or changes a DSP. A target is a description, not a connection: the registry holds no
address and no credential, and refuses them.

A typical rollout:

1. Describe each system once with `fleet.upsert_target`.
2. Check a bundle against all of them with `fleet.plan_sync`.
3. On each suitable target, import the bundle with `garage-audio bundle import`. This prints a backup id.
4. Record the outcome with `fleet.record_sync`.
5. Measure again before you use the new settings for normal listening.

## Storage

- One JSON file, `fleet-profiles.json`, in the application's private state directory, with up to 32 targets
  and the rollout log. `fleet-profiles.lock` next to it is empty; it keeps two writers apart.
- **Atomic and private.** Each change writes a temporary file, syncs it and renames it over the old one. The
  mode is `0600`. A failed write leaves the old file as it was.
- **Links are refused**, and so are a file or directory that others may read.
- **Missing is empty, damaged is an error.** A file with invalid content is refused by every operation and
  never overwritten. Move it away or restore a backup to continue.
- **Bounded log.** It keeps the newest 128 entries. Python callers can choose another limit, up to 1024, with
  `max_events`; the limit is applied when an entry is added.

## Targets

| Field | Content |
| --- | --- |
| `target_id` | 1 to 64 lower-case letters, digits, `_` or `-`, starting with a letter or digit. Required |
| `name` | 1 to 120 characters. Required for a new target |
| `topology` | `2.0`, `2.1`, `biamp`, `sub_only` or `custom`. Required for a new target |
| `has_subwoofer` | Default: true for `2.1` and `sub_only`, otherwise false. Set it for a `biamp` or `custom` system with a sub |
| `tweeter_hpf_floor_hz` | The lowest tweeter high-pass this system may get, 800 to 20000 Hz, or null for the general floor of 800 Hz |
| `tags` | Up to 16, each 1 to 40 characters; stored in lower case, each one once |
| `notes` | Up to 2000 characters; may have several lines |
| `current_bundle_digest` | SHA-256 digest of the bundle the target has now, or null |
| `last_drift_status` | `nominal`, `drift_detected`, `unknown` or null. You set it, for example from [`acoustic.drift`](acoustic-history.md) |
| `updated_at` | UTC, such as `2026-01-05T18:00:00Z`. Set by the store; a caller cannot give it |

An update changes only the fields it names. So it cannot drop a tweeter floor, a drift status or a digest by
accident. Null clears an optional field. If an update changes `topology` without `has_subwoofer`, the default
of the new topology applies. Unknown fields are refused.

`target_id`, `name`, `tags` and `notes`, and the text of log entries, must not contain an IP address, a
`.local`, `.lan` or tailnet host name, a device or absolute path, an e-mail or MAC address, or something that
looks like a credential. Such text is refused, not masked, and the error does not repeat it. This check works
on patterns, so do not rely on it: never put secrets into notes.

## Planning

`fleet.plan_sync` takes the bundle document and optionally a list of target ids. Without the list it checks
every target. An unknown id refuses the whole request with `not_found`.

First the bundle goes through the same validation as an import: format, digest, cut-only filters, headroom,
limiter, tweeter high-pass, volume ceiling, durations and host-specific values. If it fails, the result has
`ok: false`, the report in `bundle_validation` and no targets.

Then each target gets a status. The strictest reason decides, and all of them are listed.

| Code | Status | When |
| --- | --- | --- |
| `biamp_topology_mismatch` | `incompatible` | The bundle has a `bi-amp` layout, a tweeter high-pass or a woofer low-pass, and the target is not `biamp` |
| `tweeter_highpass_below_floor` | `incompatible` | The lowest tweeter high-pass in the bundle is below the floor of the target (at least 800 Hz) |
| `non_biamp_layout_for_biamp_target` | `needs_review` | The bundle has a configuration for a `2.0`, `2.1` or `2.2` layout (or the aliases `stereo` and `powered-sub-2.1`), and the target is `biamp` |
| `sub_content_without_subwoofer` | `needs_review` | The bundle has subwoofer settings and `has_subwoofer` is false |
| `target_drift_detected` | `needs_review` | `last_drift_status` is `drift_detected` |
| `already_synced` | `needs_review` | The bundle is already the current one of the target; there is nothing to do |

No reason means `compatible`. Subwoofer settings are a `2.1` or `2.2` layout, a room profile with the `sub`
channel, a scene with sub filters or a `sub_trim_db` that is not null (0 counts), and routing, alignment or
crossover fields of a sub.

**Do not apply a 2.0, 2.1 or 2.2 configuration to a bi-amped system:** its outputs can feed tweeters without a
high-pass. One such configuration in the bundle is enough for `non_biamp_layout_for_biamp_target`, even if the
bundle also has a `bi-amp` one.

`compatible` means that no rule objects. It does not mean that the bundle will sound right. Read
`risk_notes` too.

`backup_recommended` is false only if the target is incompatible or if `already_synced` is the only reason.

## Rollout log

`fleet.record_sync` stores what the caller reports. It cannot check that it is true.

| Field | Content |
| --- | --- |
| `event_id`, `recorded_at` | Set by the store |
| `target_id` | An existing target |
| `bundle_digest` | The `digest` of the bundle |
| `bundle_name` | Up to 120 characters, or null |
| `backup_id` | The id that `bundle import` returned, such as `20260102T030405Z-0a1b2c3d`. Null if there is none, for example after a failure |
| `mode` | `merge` (default) or `replace`, as for the import |
| `status` | `applied`, `failed`, `skipped` or `rolled_back` |
| `notes` | Up to 2000 characters |

- `applied` makes the bundle the current one of the target.
- `rolled_back` clears `current_bundle_digest` if it is the digest of this bundle. The earlier bundle is not
  guessed; set the digest with `fleet.upsert_target` if you know it.
- `failed` and `skipped` change only the log.

Deleting a target keeps its log entries.

## Examples

Send these to `POST /api/operations` with an operator session, or use `garage_operation` over MCP. A request
has at most 1 MiB, so a larger bundle needs the Python function.

```json
{
  "operation": "fleet.upsert_target",
  "args": {
    "target": {
      "target_id": "workshop",
      "name": "Workshop",
      "topology": "biamp",
      "tweeter_hpf_floor_hz": 2000,
      "tags": ["ground-floor"],
      "last_drift_status": "nominal"
    }
  }
}
```

`fleet.plan_sync` with `{"bundle": {...}, "target_ids": ["workshop"]}` for a bundle with a 1500 Hz tweeter
high-pass. `bundle_validation` is left out here:

```json
{
  "ok": true,
  "bundle_name": "Garage",
  "digest": "7d5f6c0b4f0c6f3a4c1b0e9d8a7f6e5d4c3b2a190817263544536271808f9e0d",
  "targets": [
    {
      "target_id": "workshop",
      "name": "Workshop",
      "topology": "biamp",
      "status": "incompatible",
      "reasons": [
        {
          "code": "tweeter_highpass_below_floor",
          "message": "The bundle has a tweeter high-pass of 1500 Hz, below the 2000 Hz floor of this target"
        }
      ],
      "sections": {"listening_scenes": 0, "dsp_snapshots": 1, "room_profiles": 0, "guided_tuning_profiles": 0},
      "risk_notes": ["A correction made in another room can be wrong here; measure again after importing it"],
      "backup_recommended": false
    }
  ],
  "summary": {"compatible": 0, "needs_review": 0, "incompatible": 1, "total": 1}
}
```

After an import on the target:

```json
{
  "operation": "fleet.record_sync",
  "args": {
    "target_id": "workshop",
    "bundle_digest": "7d5f6c0b4f0c6f3a4c1b0e9d8a7f6e5d4c3b2a190817263544536271808f9e0d",
    "backup_id": "20260102T030405Z-0a1b2c3d",
    "status": "applied",
    "bundle_name": "Garage"
  }
}
```

## Python

```python
from garage_audio import fleet_profiles

plan = fleet_profiles.plan_bundle_sync(state_dir, bundle)  # the parsed document, not a path
fleet_profiles.list_targets(state_dir, tag='ground-floor')
fleet_profiles.list_sync_history(state_dir, target_id='workshop', limit=50)
```

`upsert_target`, `delete_target` and `record_sync_event` work the same way. They raise `FleetProfileError` for
a refused argument or a damaged file, its subclass `TargetNotFound` for an unknown target, and `OSError` for
storage that cannot be used.

## Safety

- The speaker-safety limits are those of [bundle validation](profile-bundles.md); this module adds none and
  loosens none. A target can only raise the 800 Hz tweeter floor.
- A scene in a bundle lasts at most 240 minutes. It does not extend the 4-hour play cap, and neither does
  anything here.
- An imported record does nothing until someone applies it on the target, with the checks of that target.
- `has_subwoofer`, the tweeter floor and the drift status are what somebody entered. The planner cannot see the
  wiring. Check the outputs before you apply a configuration.
