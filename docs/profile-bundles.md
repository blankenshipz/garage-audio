# Profile bundles

A profile bundle is one JSON file with the sound settings of an installation: listening scenes, DSP
snapshots, room profiles and guided-tuning profiles. Use it to move them to another system, to keep a
copy or to share them. It holds no values of the host it came from. The rules are in
`garage_audio/profile_bundles.py` (standard library only).

What it does not do:

- **It changes stored records only.** No command plays sound, sets a volume or changes the sound
  configuration in use. An imported scene or snapshot does nothing until you apply it.
- **It is not a backup of the system.** Measurements, room photos, the active configuration, credentials and
  host settings are not in it. See [backup and restore](operations/backup-restore.md).
- **It proves nothing about the sound.** A correction made for one room and one set of speakers can be wrong for
  another. Measure again after moving it.

## Quick start

On the system that has the settings:

```sh
garage-audio bundle export --state-dir ./state --name workshop --output ./workshop.json
```

Read the file before you share it: names and notes are included. On the other system:

```sh
garage-audio bundle validate ./workshop.json
garage-audio bundle diff ./workshop.json --state-dir ./state     # writes nothing
garage-audio bundle import ./workshop.json --state-dir ./state   # prints a backup id
garage-audio bundle rollback BACKUP_ID --state-dir ./state       # only to undo it
```

## Commands and functions

| Command | Function | Writes |
|---|---|---|
| `bundle export --output PATH [--name NAME]` | `export_bundle(state_dir, name=None)`, then `write_bundle(bundle, path)` | One new file (mode 600); an existing file is refused |
| `bundle validate PATH` | `validate_bundle(bundle_or_path)` | Nothing |
| `bundle diff PATH` | `diff_bundle(state_dir, bundle_or_path)` | Nothing |
| `bundle import PATH [--mode merge\|replace]` | `import_bundle(state_dir, bundle_or_path, mode='merge')` | A backup, then the records |
| `bundle rollback BACKUP_ID` | `rollback_import(state_dir, backup_id)` | A backup, then the previous files |

Every command accepts:

- `--state-dir DIR`: the private directory (mode 700) with the records. The default is
  `GARAGE_DASHBOARD_DATA_DIR`, otherwise `./state`. `validate` does not use it.
- `--json`: print the result as JSON, also for a refusal.

| Exit status | Meaning |
|---|---|
| 0 | Success. An import with nothing to change is a success too |
| 1 | The bundle, the state directory or the change is refused |
| 2 | Usage error, or a file that cannot be opened or created |

The functions return a dict with `ok` and do not raise for a bad bundle.

## Format

```json
{
  "format": "garage-audio-profile-bundle",
  "schema_version": 1,
  "created_at": "2026-01-31T12:00:00Z",
  "bundle_name": "workshop",
  "sections": {
    "listening_scenes": [],
    "dsp_snapshots": [],
    "room_profiles": [],
    "guided_tuning_profiles": []
  },
  "digest": "SHA-256 of sections, 64 hexadecimal digits"
}
```

All these fields and all four sections are required, and no others are allowed. A section without records is an
empty list. A file has at most 16 MiB.

| Section | A record | At most |
|---|---|---|
| `listening_scenes` | A custom [listening scene](listening-scenes.md). Built-in scenes are not exported | 32 |
| `dsp_snapshots` | A named DSP configuration. `revision` is a whole number from 0 to 2^53 - 1 | 32 |
| `room_profiles` | A plan: positions, channels and target curve, with its `room` (name, notes and map) | 128 |
| `guided_tuning_profiles` | `name`, `profile` and `snapshot` of a [guided tuning](guided-room-tuning.md) | 128 |

`digest` is the SHA-256 of `sections` as canonical JSON, computed by `audio_config.digest`. It finds damage
and accidental edits. It is not a signature: it does not show who made the file.

## What export leaves out

- **Fields** with a host-specific name, such as host names, addresses, devices, tokens, passwords and
  authentication or SSH keys, are removed.
- **Text** that looks host-specific is replaced with `***`: IP and MAC addresses, `/dev` paths, ALSA devices, home
  and other absolute paths, e-mail addresses, tailnet names, names such as those ending in `.local`,
  tokens and keys.
- **Records** that are not valid or break a safety rule are left out.
- **Missing files** are skipped. An empty state directory gives an empty bundle.

The result lists the paths in `removed` and `omitted`, never the values. A plain word is not recognised as
a host name: if you named a scene after a machine, rename it first.

## Safety rules

`validate`, `diff` and `import` apply the same checks. A bundle that breaks one rule is refused as a whole;
nothing is corrected.

| Rule | Error code |
|---|---|
| Every EQ and shelf gain is at or below 0 dB | `eq_boost` |
| Every trim is at or below 0 dB | `trim_boost` |
| The headroom gain is at or below -6 dB | `headroom_weakened` |
| The limiter and the protection are not off, bypassed or outside their range | `limiter_weakened` |
| A tweeter high-pass is at or above the protection floor of 800 Hz | `tweeter_highpass_low` |
| A duration is 1 to 240 minutes, or not set | `duration_out_of_range` |
| A volume ceiling is 1 to 100, or not set | `volume_ceiling_out_of_range` |
| There are no host-specific fields or values | `host_specific` |
| Every record passes the checks of the module that owns it | `invalid_item` |
| No id or name occurs twice in a section | `duplicate_item` |

The document itself can fail with `unknown_format`, `unsupported_schema_version`, `invalid_structure`,
`digest_mismatch`, `bundle_too_large`, `bundle_unreadable` or, for a file that cannot be opened,
`invalid_arguments`.

`validate_bundle` returns `ok`, `errors` (`code`, `path`, `message`), `warnings`, `counts` and `safety_summary`. The
summary holds the limits, `status` (`passed` or `refused`) and the codes in `violations`. After 50 errors, one
`more_errors` entry ends the list.

## Merge and replace

| | `merge` (default) | `replace` |
|---|---|---|
| Record only in the bundle | Added | Added |
| Record in both, different | Updated from the bundle | Updated from the bundle |
| Record in both, the same | Not touched | Not touched |
| Record only here | Kept | **Deleted** |

Records are matched by id; guided-tuning profiles by name. An empty section with `replace` deletes all
records of that kind. `diff` shows them first, as `removed_if_replace`, next to `added`, `updated` and
`unchanged`.

In both modes:

- **The active scene** and its way back stay as they are, also when that scene is updated or deleted.
- **Rooms** are created if missing, but never changed or deleted. Confirm the map of a new room before you measure.
- **Room profiles** arrive without measurements. An updated one loses its link to them: bind them again.
  A profile whose room is neither here nor in the bundle is listed in `skipped`.
- **Guided-tuning profiles** arrive with `applied_live: false`.

## Backup and rollback

An import runs in this order:

1. Validate the bundle and plan the change. A refusal here writes nothing.
2. Save the exact bytes of every file it will change to `bundle-backups/BACKUP_ID.json` in the state directory.
3. Write and sync all new files under temporary names, then rename them one by one, then delete.
4. If a step fails, put the previous files back and answer `write_failed`.

Each file is replaced in one step, but the set is not. After a power loss during step 3, some files can be
new and others old. The backup is complete by then: take the newest id in `bundle-backups` and roll back.

`rollback` restores the files byte for byte and deletes those the import created. Changes made to these files
after the import are lost, so it saves them first; `undo_backup_id` takes the rollback back. One thing is
kept: if a scene was applied or reverted after the import, that state stays, with a warning.

Backups are private files (mode 600). They are not portable, can hold host-specific values and are never deleted
automatically. Do not share them; delete old ones yourself.

**Do not save scenes or DSP snapshots during an import or a rollback.** Both keep out other dashboard
operations and guided tuning while they write, but the scene and snapshot files have no lock between
processes, so a change made at that moment can be lost.

## Refusals

A refusal is `{"ok": false, "error": {"code", "message", "requirements"}}`. Some have `details`. `validate` reports
its findings in `errors` instead.

| Code | Meaning |
|---|---|
| `invalid_arguments` | Bad name or mode, or a file that cannot be opened or created |
| `bundle_invalid` | The bundle is refused; `details.errors` holds the errors of `validate` |
| `state_dir_missing` | There is nothing to export from. `import` creates the directory |
| `state_unreadable` | A stored file is damaged, not private or reached through a link; it was left as it is |
| `state_busy` | Another program is using the state directory; try again |
| `store_full` | The result would exceed a limit in [Format](#format) or the size of a store |
| `export_failed`, `output_exists`, `output_failed` | The bundle file was not written |
| `backup_failed` | The backup could not be written; nothing was changed |
| `write_failed` | The change failed; the previous files were restored |
| `restore_failed` | The change failed and so did restoring. Fix the cause, then roll back with `details.backup_id` |
| `backup_not_found`, `backup_invalid` | The backup id is unknown, or the backup is damaged; nothing was changed |

## For agents

1. Run `validate --json`, then `diff --json`. Show the user what is added, updated and, for `replace`, deleted.
2. Use `merge` unless the user asked to delete what the bundle does not have.
3. Import once and report `backup_id`, `skipped` and `warnings`.
4. If a bundle is refused, report the errors. Do not edit the file and recompute its digest to get it accepted.
5. Applying an imported scene or snapshot is a separate step with its own permission.

The ops MCP server has the same five actions as [`bundle_*` tools](guides/mcp.md#profile-bundles). They work on the
records in that server's own state directory, not on those of the dashboard. The Garage Audio MCP server and the
on-platform agent have no tool for bundles.
