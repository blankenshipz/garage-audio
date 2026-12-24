# Listening scenes

A listening scene is a named sound setting for an occasion: correction EQ, a subwoofer trim and a volume
ceiling. An agent or a user applies one with a single call and goes back with another. The rules
are in `garage_audio/listening_scenes.py`; `garage_audio/control_schema.py` declares the tools and
their results (`SCENE_OUTPUTS`).

```python
from garage_audio.control_bridge import ControlBridge
bridge = ControlBridge(execute, audit_path=state_directory / 'control-audit.jsonl')
bridge.call('scene_preview', {'id': 'late_night'})   # exactly what would change; changes nothing
bridge.call('scene_apply', {'id': 'late_night'})
bridge.call('scene_revert')                          # back to the state before it
```

The tools are in `capability_registry.REGISTRY` too, so whatever is generated from it (the dashboard
operations, the on-platform agent's tool list and the [MCP tool list](guides/mcp.md#tools)) offers them. The
ops MCP server has the same six; without `worker.url` it can only list, save and delete scenes
([details](guides/mcp.md#listening-scenes)). In the dashboard, scenes are on the
[Listen page](dashboard.md#listening-scenes-and-source-routing).

## The scene model

| Field | Meaning | Limits |
| --- | --- | --- |
| `id` | Fixed key of the scene | 1 to 40 lower-case letters, digits, `_` or `-` |
| `name`, `description` | Text for people | 60 and 300 characters |
| `filters` | `{"mains": [...], "sub": [...]}`, filters with `freq`, `q`, `gain` and an optional `type` | The EQ limits of `dsp_eq_set`: gain -12 to 0 dB, at most 6 filters per speaker |
| `sub_trim_db` | Highest subwoofer trim | -12 to 0 dB, or null |
| `max_volume_pct` | Volume ceiling | 1 to 100, or null |
| `duration_minutes` | When the scene counts as expired | 1 to 240, or null |

- **EQ is replaced, not added.** This includes a measured room correction. `notes` says so, and
  `scene_revert` brings it back.
- **The sub trim never goes above your own.** Your trim is the one in place before any scene. With a trim of
  -8 dB, a scene that allows -4 dB leaves it at -8 dB. After several scenes in a row, a scene
  without its own trim returns to yours. Two subs keep the difference between them.
- **The volume ceiling works once, when the scene is applied.** A higher player volume is lowered to it; a
  lower one is not raised. It does not block a later volume change. It needs Music Assistant;
  if the volume cannot be read or set, the scene still applies, and `volume.error` and `notes`
  say that the ceiling did not.
- **The duration is information.** `scene_list` reports `expired`. Nothing is reverted or stopped at that
  moment. Use `playback_sleep_timer_set` to stop playback.
- **There is no dynamics setting.** The audio worker has no compressor, so `late_night` works with less bass and a
  volume ceiling only.

## Built-in scenes

| Id | EQ | Sub trim | Volume ceiling | Duration |
| --- | --- | --- | --- | --- |
| `reference` | None | Your own | None | None |
| `late_night` | Low shelf -4 dB on mains (120 Hz) and sub (60 Hz) | -4 dB | 40 | None |
| `speech_podcast` | The filters of the `builtin:vocal-clarity` preset | -6 dB | None | None |
| `garage_party` | -2.5 dB around 500 Hz | Your own | 85 | 240 min |
| `background_ambient` | -2 dB around 1 kHz, high shelf -3 dB at 5 kHz | -2 dB | 30 | None |

They are matters of taste, not measured corrections, and fit every speaker layout. What a layout
does not have, such as a sub, is skipped with a note. Built-in ids cannot be saved over or deleted
(`scene_builtin`). Save your version under another id.

## Tools

| Tool | Access | Arguments | Result |
| --- | --- | --- | --- |
| `scene_list` | read | None | `scenes`, `active` or null, `revert_available`, `revert`, `custom_scenes_error` |
| `scene_preview` | read | `id` | `can_apply`, `blocked_by`, `would_change`, `diff`, `before`, `after`, `volume`, `safety`, `notes` |
| `scene_save` | control | `id`, `name`; optional: the other fields of the model | `created`, `scene` |
| `scene_delete` | control | `id` | `deleted`, `scene` |
| `scene_apply` | tune | `id` | `changed`, `diff`, `before`, `after`, `snapshot_id`, `volume`, `notes` |
| `scene_revert` | tune | None | `reverted`, `changed`, `diff`, `before`, `after`, `snapshot_id`, `active` |

`scene_save` replaces an existing custom scene as a whole: a field that is not given is empty
afterwards.

```json
{"id": "movie", "name": "Movie", "sub_trim_db": -2, "max_volume_pct": 60, "duration_minutes": 180,
 "filters": {"mains": [{"freq": 250, "q": 1, "gain": -2}],
             "sub": [{"type": "Lowshelf", "freq": 40, "q": 0.7, "gain": -3}]}}
```

`active.matches_configuration` is false when the DSP configuration was changed after the scene,
and null when the audio worker does not answer. Deleting or editing the active scene does not
change the sound.

Refusals have a `code`, a `message` and `requirements`:

| Code | Meaning |
| --- | --- |
| `out_of_range`, `invalid_arguments` | An argument is outside the schema, for example a boost or 241 minutes |
| `outside_safe_limits` | A filter is outside the limits of its type or speaker |
| `scene_builtin`, `scene_not_found`, `scene_limit` | The id is built in, unknown, or the store is full (32) |
| `scene_not_supported` | The active speaker layout cannot reproduce the scene |
| `no_scene_snapshot` | `scene_revert` has nothing to go back to |
| `snapshot_not_compatible` | The speaker setup changed since the snapshot |
| `scenes_unavailable`, `scenes_unreadable`, `scenes_not_saved` | See [storage](#storage) |

Refusals of the audio worker, such as `trial_pending`, are passed on unchanged.

## Safety

- EQ and sub trim only cut. A positive gain is refused, never clamped.
- A scene has no field for the limiter, the protection settings, headroom, crossover, tweeter high-pass,
  outputs, polarity, the measurement ceiling (-12 dBFS) or the identify ceiling (-20 dBFS). Before
  a scene is applied, the bridge checks that only EQ and sub trim differ.
- A scene is applied through the same path as every DSP change: propose, validate, direct apply.
  All checks of the audio worker run again.
- No scene tool starts playback or raises the volume. A change of the configuration stops current playback and
  takes effect at the next Play.
- A duration cannot exceed 240 minutes. It does not extend the 4-hour play cap.

## Revert

`scene_apply` first saves the DSP configuration and the active scene. If that fails, nothing is
applied. There is one snapshot:

- A second scene replaces it, so `scene_revert` goes back one scene and makes that scene the active
  one again. After the first scene, no scene is active.
- Applying the active scene again without a change keeps it.
- `scene_revert` uses it up. A failed revert keeps it.

A revert restores the whole DSP configuration, so later DSP changes are undone too. It never changes layout,
outputs, polarity or a tweeter high-pass, and does not raise the volume again. To keep a
configuration for longer, use `dsp_snapshot_save`.

## Storage

Custom scenes, the active scene and the revert snapshot are in `listening-scenes.json` in the
dashboard state directory, next to `dsp-snapshots.json`. The file is private (mode 600) and is
replaced in one step.

- **No state directory:** built-in scenes can be listed and previewed; the other tools answer
  `scenes_unavailable`.
- **A damaged file:** it is reported as `scenes_unreadable` and left alone. Built-in scenes can be
  listed and previewed, but not applied, because the way back could not be saved. Move the file away
  to start again. A hand-edited scene outside the limits counts as damage.
