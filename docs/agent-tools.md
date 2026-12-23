# Agent tools

`garage_audio/capability_registry.py` declares every tool an agent can use. The MCP
descriptors, the OpenAI and Anthropic function schemas, the system prompt summary and the
dashboard operations are generated from it. `garage_audio/control_bridge.py` runs them.

```python
from garage_audio.capability_registry import REGISTRY
REGISTRY.mcp_tools()          # external MCP clients: every tool
REGISTRY.openai_tools()       # on-platform agent: every tool except agent_ask
REGISTRY.anthropic_tools()
REGISTRY.prompt_summary()
application.control.call('audio_volume_set', {'level': 30})   # {ok, result, error}
```

## Setup

| Setting | Meaning |
| --- | --- |
| `GARAGE_MA_URL` | Music Assistant URL. Falls back to `MA_URL`, then `http://music-assistant:8095`. |
| `GARAGE_MA_TOKEN_FILE` | Private token file (mode 600). Compose uses `/auth/ma-token`. Falls back to `MA_TOKEN_FILE`. |
| `GARAGE_MA_TOKEN` | The token itself. Prefer the file. |
| `GARAGE_MA_PLAYER_ID` | The player that feeds the speakers. Tools cannot choose another one; `playback_group_set` only joins other rooms to it. |
| `GARAGE_RECOVERY_STATUS_ROOT` | Optional read-only mount of the recovery status directory. |

Until the token and player are set, playback tools answer `ma_not_configured` and say what to
do. `playback_stop` works without Music Assistant. `ma_enrollment_status` lists the players.

## What needs approval

Nothing: no root record and no confirmation step. These limits stay, and a value outside them
is refused, not clamped:

| Limit | Value |
| --- | --- |
| Volume | 0 to 100 |
| Sub trim | -12 to 0 dB (the device graph is cut-only) |
| Speaker trim and delay | -24 to 0 dB (cut-only) and 0 to 20 ms, per speaker |
| Crossover | 40 to 160 Hz; split sub low-pass up to 200 Hz |
| EQ | Gain -12 to 0 dB, Q 0.5 to 10, 20 to 1000 Hz (sub to 300 Hz), 6 filters per channel |
| Measurement level | -60 to -12 dBFS; an owner policy can lower it |
| Playback | Stops after 4 hours; no tool can extend it |
| Sleep timer | 0 to 240 whole minutes; it can only stop playback sooner |

The device worker enforces the EQ, measurement and playback limits itself and keeps the
protection limiter on. The owner can switch direct changes off with `hardware_apply: false` or
`measurement: false` in the tuning policy file. With no policy file they are allowed. The shipped
`config/audio-tuning.example.json` has both set to false.

A DSP change stops playback and takes effect at the next Play. `dsp_revert` undoes the last
one. Actions are logged to `control-audit.jsonl` in the dashboard state directory, without
any text arguments.

## Speaker alignment and snapshots

| Tool | What it does |
| --- | --- |
| `audio_speaker_align_set` | Sets `delay_ms` and/or `trim_db` of single speakers: `{"speakers": {"left": {"delay_ms": 0.4}}}`. Everything not given stays as it is. |
| `dsp_snapshot_save` | Saves the active DSP configuration under a name (and an optional note). Changes no sound. |
| `dsp_snapshot_list` | Lists the snapshots and says which one matches the active configuration (`matches_active`) and which ones fit the present speaker setup (`compatible`). |
| `dsp_snapshot_restore` | Makes a snapshot active again, however many changes ago it was saved. `dsp_revert` goes back one change only. |
| `dsp_snapshot_delete` | Deletes one snapshot for good. |

`audio_speaker_align_set` takes `left`, `right`, `sub` or one speaker role of the active layout, such
as `sub_2` or `high_left`. A name that covers several speakers moves them together and keeps the
differences between them: the least delayed or the loudest one gets the value. A speaker that the
layout does not have is refused with `channel_not_routed`.

A restore passes the same checks as any other change. It is refused with `snapshot_not_compatible`
if it would change the layout, outputs, polarity or a bi-amp tweeter high-pass. Snapshots are in
`dsp-snapshots.json` in the dashboard state directory (mode 600, at most 32). Nothing is deleted
automatically: a full store refuses with `snapshot_limit` and names the oldest one. A damaged file is
reported as `snapshots_unreadable` and left as it is; so is a state directory that other users can open.

## Other rooms and the sleep timer

| Tool | What it does |
| --- | --- |
| `playback_players_list` | Lists every Music Assistant player with its state, volume and group. `is_garage_player` marks the garage, which comes first. At most 50; `truncated` says that there are more. |
| `playback_group_set` | Joins up to 8 other players to the garage player. An empty list takes all of them out. |
| `playback_sleep_timer_set` | Stops playback after the given minutes, as `playback_stop` does. 0 cancels. |
| `playback_sleep_timer_get` | Reports the time left, how the last timer ended, and the time left of the 4-hour cap. |

The garage player always leads the group; no tool joins it to another player. If it was joined to
another one in Music Assistant, `playback_group_set` refuses with `garage_player_grouped`, also for
an empty list: take it out of that group there first. `playback_group_set`
adds rooms and keeps those already in the group. To change to other rooms, send an empty list
first. It does not start playback, and Music Assistant can leave out a player that it cannot
group, so read `playback_players_list` afterwards. Other rooms play at their own volume, which these
tools do not change.

The sleep timer is kept in the memory of the dashboard: a restart drops it. It stops whatever is
playing when it runs out. If the device worker did not confirm the stop, `last_ended` has
`stopped: false` and the timer tries again after 5, 15 and 30 seconds. Meanwhile it shows as active,
and 0 cancels it. After that only the 4-hour play cap is left.

## Activity log

`activity_list` reads `control-audit.jsonl` and its older file, newest first: time, tool, access
level, result code, and the numbers and flags of the call. Values inside an object have a dotted name,
such as `speakers.left.delay_ms`. Text and lists are never logged: no names, notes, media or player
ids, and no EQ filter values. `limit` is 1 to 200 (default 50) and `since_seconds` 60 to 604800. One call reads at
most 256 KiB; `truncated` says that there is more. Reads, and calls refused for their arguments, are
not logged.

## Limits of the dashboard container

It has no access to the service manager, so `recovery_run` and `logs_read` answer
`host_service_required`. PipeWire is private to the audio container; `pipewire_status` reports
what the device worker sees. In `waiting_for_dhcp` the stack retries by itself, and
`recovery_run` refuses to restart it. In `waiting_for_device` the audio interface is unplugged
or off; switch it on and the stack resumes by itself.

## Speaker layouts

The DSP tools edit whatever layout is active, in both forms of
[audio configuration](audio-configuration.md). `left` and `right` address every speaker on that
side, and two subs move together. A preset goes through `garage_audio/dsp_model.py`: what the
device cannot reproduce is refused by field, and headroom, outputs and layout stay as they are.

No tool changes the layout, the outputs or a bi-amp tweeter high-pass. `2.2` and `bi-amp` run in
FILE mode only. `dsp_status` gives a `reset_reason` when the worker had to set a saved
configuration aside.
Measured corrections (`room_correction_apply`, `calibration_apply`) are written for
`left`/`right`/`sub`. On a role-based `2.0`, `2.2` or `bi-amp` configuration the worker refuses
them; on `2.1` they apply, and `dsp_revert` undoes them.
