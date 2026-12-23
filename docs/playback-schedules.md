# Quiet hours and the stored sleep timer

A quiet-hours rule says what should hold during a daily time window: a volume ceiling, a
[listening scene](listening-scenes.md), or no playback at all. The stored sleep timer pauses or stops
playback once. The rules are in `garage_audio/playback_schedules.py`; `garage_audio/control_schema.py`
declares the tools and their results (`SCHEDULE_OUTPUTS`).

**Nothing runs by itself.** Rules and the timer act only when something calls `schedule_evaluate` with
`apply: true`. For quiet hours that hold without anyone asking, let an agent or a job scheduler make that
call regularly, for example every minute. For a timer that stops playback on its own, use
`playback_sleep_timer_set`; it is a separate timer, kept in memory.

```python
from garage_audio.control_bridge import ControlBridge
bridge = ControlBridge(execute, audit_path=state_directory / 'control-audit.jsonl', timezone='Europe/Berlin')
bridge.call('schedule_save', {'id': 'night', 'name': 'Night', 'days': 'all',
                              'start_hhmm': '22:00', 'end_hhmm': '07:00', 'max_volume_pct': 30})
bridge.call('schedule_evaluate')                    # what applies now; changes nothing
bridge.call('schedule_evaluate', {'apply': True})   # carry it out
```

`ControlBridge` adds the tools to its own copy of the registry, as it does for the scene tools. They are not
in `capability_registry.REGISTRY`, so whatever is generated from it (the dashboard operations, the
on-platform agent's tool list and the MCP tool list) does not offer them yet.

## Tools

| Tool | Access | Arguments | Result |
| --- | --- | --- | --- |
| `schedule_list` | read | None | `rules`, `sleep_timer` or null, `timezone`, `schedules_error` |
| `schedule_save` | control | The fields of a rule | `created`, `rule`, `notes` |
| `schedule_delete` | control | `id` | `deleted`, `rule` |
| `schedule_evaluate` | tune | Optional: `now`, `apply`, `timezone` | See [evaluation](#evaluation) |
| `sleep_timer_set` | control | `duration_minutes`; optional: `action`, `reason` | `replaced`, `sleep_timer` |
| `sleep_timer_cancel` | control | None | `was_active`, `removed` |

A tool has one access level. `schedule_evaluate` has that of its strongest effect, applying a scene,
although it is a dry run by default.

## Rules

| Field | Meaning | Limits |
| --- | --- | --- |
| `id` | Fixed key of the rule | 1 to 40 lower-case letters, digits, `_` or `-` |
| `name` | Text for people | 60 characters |
| `enabled` | Whether the rule counts | Default true |
| `days` | Days on which the window starts | `"all"`, or a list of `mon` to `sun` without duplicates |
| `start_hhmm`, `end_hhmm` | Local time; the start is included, the end is not | `00:00` to `23:59`, not equal |
| `max_volume_pct` | Volume ceiling | 1 to 100, optional |
| `scene_id` | Listening scene, built-in or custom | Must exist when the rule is saved, optional |
| `action` | `cap_and_scene` or `stop_playback` | Default `cap_and_scene` |

- `schedule_save` replaces an existing rule as a whole: a field that is not given returns to its default.
- There can be 32 rules. They keep the order in which they were created.
- When the end is before the start, the window goes on into the next morning. That morning belongs to
  the day before: a `fri` rule from 22:00 to 07:00 applies until Saturday 07:00, not on Friday morning.
- A window follows the wall clock, so it is an hour shorter or longer when daylight saving time changes.
- A `stop_playback` rule may have a volume ceiling, which is applied too. Its scene is not used.

```json
{"id": "weeknight", "name": "Weeknights", "days": ["sun", "mon", "tue", "wed", "thu"],
 "start_hhmm": "22:00", "end_hhmm": "07:00", "max_volume_pct": 30, "scene_id": "late_night"}
```

## Sleep timer

There is one stored timer; a new one replaces it. `duration_minutes` is a whole number from 1 to 240, the
4-hour play cap. `action` is `pause` (default) or `stop`, and `reason` is an optional text of up to 200
characters. `started_at` and `expires_at` are seconds since the epoch. It survives a restart.

An expired timer stays, with `expired: true`, until `schedule_evaluate` with `apply: true` has
acted on it, however long that takes. It is then removed. If the pause or stop fails, it stays for the next call.
`sleep_timer_cancel` removes it at any time; `was_active` is false when there was none or it had expired.

## Evaluation

| Argument | Meaning |
| --- | --- |
| `now` | Evaluate at this time, ISO 8601 with a UTC offset, such as `2026-01-05T22:30:00+01:00`. Default: the clock |
| `apply` | Carry it out. Default false |
| `timezone` | IANA name of the zone in which the rules are read. Default: the `timezone` of the bridge, else the zone of the host |

The offset in `now` only fixes the moment; the rules are read in `timezone`. A container often
runs in UTC, so compare `evaluated_at` with a local clock. `timezone` in the result is `host_local` when
no zone was named. `apply` with another `now` acts on the real player as if it were that time.

When several rules are active, the lowest `max_volume_pct` counts, the scene of the first rule in
the list counts, and a stop wins over a pause and over a scene.

The result has `active_rules`, `sleep_timer`, `playback_action` (`stop`, `pause` or null),
`volume_ceiling_pct`, `scene_id`, `sleep_timer_cleared`, `notes`, and `actions` in the order in which
they are carried out: stop or pause, volume, scene. Each action names the rules it comes from in
`sources` (`sleep_timer` for the timer) and has a `status`:

| Status | Meaning |
| --- | --- |
| `planned` | Dry run: it would be carried out |
| `done` | The command was accepted. This is not proof of what is audible |
| `unchanged` | Nothing to do; `reason` says why, for example that the volume is already low enough |
| `skipped` | It could not or may not be done; `reason` and `error` say why. The other actions still run |

```json
{"action": "volume_cap", "status": "skipped", "sources": ["weeknight"],
 "reason": "Music Assistant is not configured for playback control",
 "error": {"code": "ma_not_configured", "message": "...", "requirements": ["..."]}}
```

- Repeating the call is safe. What already holds is `unchanged`. A volume that was raised in the meantime
  is lowered again, and a scene that was reverted or edited is applied again.
- **A scene can stop the music.** When it changes the sound configuration, current playback stops, as with
  `scene_apply`, and the scene is heard at the next Play. `notes` says so in the dry run too.
- **Nothing is restored when a window ends.** The volume stays where it is; call `scene_revert` to undo the scene.
- A scene has a volume ceiling of its own. It is applied together with the scene and is not part of
  `volume_ceiling_pct`.

## Safety

- No rule, timer or evaluation starts playback. `playback_started` is always false.
- A volume ceiling only lowers a higher volume.
- A rule has no field for the limiter, the tweeter high-pass and its floor, EQ, or the measurement levels.
  Scenes are applied by `scene_apply`, with all its [limits](listening-scenes.md#safety).
- Every action goes through the tool that already does it (`playback_stop`, `playback_pause`,
  `audio_volume_set`, `scene_apply`), with its checks and its line in the audit log.
- When it is not certain that playback is silent, a stop or pause is sent.
- The timer cannot exceed or extend the 4-hour play cap, which the audio worker enforces by itself.

## Storage

Rules and timer are in `playback-schedules.json` in the dashboard state directory, next to
`listening-scenes.json`. The file is private (mode 600) and is written to a temporary file first, then
replaced in one step.

A damaged file, or one with a rule outside the limits, is never overwritten. `schedule_list` then has
no rules and says why in `schedules_error`; the other tools refuse. Move the file away to start again.

| Code | Meaning |
| --- | --- |
| `out_of_range`, `invalid_arguments` | An argument is outside the schema, for example 241 minutes |
| `invalid_schedule` | The rule or timer is not allowed, for example with equal start and end |
| `scene_not_found` | The scene does not exist |
| `schedule_not_found`, `schedule_limit` | The rule is unknown, or there are 32 already |
| `invalid_time`, `timezone_unknown` | `now` has no usable time with an offset, or the zone is unknown |
| `schedules_unavailable` | There is no state directory |
| `schedules_unreadable`, `schedules_not_saved` | The file cannot be used or written; it was left as it is |
