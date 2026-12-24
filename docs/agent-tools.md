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
| Bi-amp crossover | Tweeter high-pass 800 to 8000 Hz, never below the owner's protection floor; woofer low-pass 400 to 8000 Hz |
| EQ, peaking filters | Gain -12 to 0 dB, Q 0.5 to 10, 20 to 1000 Hz (sub to 300 Hz), 6 filters per channel, shelves included |
| EQ, shelves | Gain -12 to 0 dB, Q 0.4 to 0.7071; low shelf 20 to 500 Hz (sub to 300 Hz), high shelf 1000 to 16000 Hz |
| Measurement level | -60 to -12 dBFS; an owner policy can lower it |
| Speaker identification | -60 to -20 dBFS, at a frequency that the device worker picks |
| Playback | Stops after 4 hours; no tool can extend it |
| Sleep timer | 0 to 240 whole minutes; it can only stop playback sooner |

The device worker enforces the EQ, measurement and playback limits itself and keeps the
protection limiter on. The owner can switch direct changes off with `hardware_apply: false` or
`measurement: false` in the tuning policy file. With no policy file they are allowed. The shipped
`config/audio-tuning.example.json` has both set to false.

A DSP change stops playback and takes effect at the next Play. `dsp_revert` undoes the last
one. Actions are logged to `control-audit.jsonl` in the dashboard state directory, without
any text arguments.

## Shelves

A filter of `dsp_eq_set` or `dsp_filters_apply` has `freq`, `q`, `gain` and an optional `type`: `Peaking`
(when left out), `Lowshelf` or `Highshelf`. For example, less treble on both mains:
`{"channel": "mains", "filters": [{"type": "Highshelf", "freq": 8000, "q": 0.7, "gain": -3}]}`.
Each speaker takes at most one of each shelf, and a sub takes only a low shelf. Shelves are cut-only too.
The schema has one range for all types, so a value that is wrong only for its type, such as a peaking
filter at 8000 Hz, passes the schema and is then refused with `outside_safe_limits`. Nothing changes.

## First-time layout setup

| Tool | What it does |
| --- | --- |
| `audio_layout_apply` | Makes the speaker layout of the owner's [device policy](hardware-profiles.md) the active configuration. Layout and outputs come from that policy; they are not arguments. |
| `audio_biamp_crossover_set` | Changes the crossover of an active bi-amp layout. What is not given stays. The result has `floor_hz` and `lowered`. |
| `speaker_identify` | **Audible.** Plays three short tones on one driver, so that you can check the wiring. Changes no configuration. |

Use them in this order: apply the layout, identify each driver, then Play. The
[walkthrough](guides/agent-workflows.md#set-up-bi-amped-speakers) has every step.

**Tweeter protection.** On `bi-amp`, `audio_layout_apply` needs `tweeter_highpass_hz`. It has no default:
without it the call is refused with `tweeter_highpass_required`. A value below the protection floor is refused
with `tweeter_below_protection_floor`. The floor is 800 Hz, or `protection.tweeter_highpass_hz` in the owner's
tuning policy if that is set. 800 Hz is low for many tweeters, so the owner should
[set it to the rated minimum](hardware-profiles.md#set-the-tweeter-floor). No tool can change the floor or remove
the high-pass. The device worker does not know your tweeter: the [crossover advisor](crossover-advisor.md#tweeter-protection)
also checks a corner against twice its resonance.

**Identification.** `speaker_identify` takes one role as `speaker` (`main_left`, `sub_1`, `high_right`, `low_left`
and so on) and an optional `level_dbfs` from -60 to -20 (default -30). The device worker picks the frequency; it is
not an argument:

| Speaker | Tone |
| --- | --- |
| `sub_1`, `sub_2` | 60 Hz |
| Every bi-amp driver, woofers too | At least 800 Hz, and never below the protection floor |
| Other mains | 440 Hz |

So a tweeter that is wired to a woofer output by mistake gets no bass from this test. The tones pass
through the same crossover, protection and limiter as music. The tool cannot hear which speaker played: it
returns `asked`, the question for the user. It is refused while music plays, and with the reason
`role_not_routed` for a speaker that the active layout does not have.

## Listening presets and A/B compare

| Tool | What it does |
| --- | --- |
| `audio_preset_list` | Lists the built-in presets (`kind: builtin`, with their filters) and the saved profiles (`kind: saved`). |
| `audio_preset_apply` | Applies one `preset` id from that list. |
| `audio_ab_compare` | `action: status` shows the active and the previous configuration and their differences. `action: swap` makes the previous one active; swap again to go back. |

| Built-in preset | Id | What it does |
| --- | --- | --- |
| Reference / Flat | `flat` | Removes all correction EQ |
| Warm Garage | `builtin:warm-garage` | A gentle, wide cut around 1 kHz |
| Late Night (Reduced Bass) | `builtin:late-night` | Cuts bass on the mains and the sub |
| Vocal Clarity | `builtin:vocal-clarity` | Cuts some low mids and bass, so voices stand out |
| Soft Treble | `builtin:soft-treble` | Gently lowers the treble on the mains: a high shelf at 4 kHz, -3 dB |

A built-in preset is cut-only and replaces the correction EQ, **also a measured one**. Layout, levels,
delays, crossover and headroom stay. It is a matter of taste, not a measured correction. Without a
sub, its sub filters are not used and `notes` says so. A saved profile (a 32-character id) also sets
levels, delays and crossover. A preset that the device cannot reproduce is refused with
`preset_not_supported` and the reasons.

Tools do not ask before they replace a measured correction; the dashboard does. The previous
configuration is kept one step back only, so save a snapshot first if you want to keep it.
`dsp_status` names both sounds in `tone`; `tone_only` says whether only the EQ differs between them.
A swap also works when more differs. Levels are not loudness-matched, so the louder of two sounds can
seem better. In the dashboard this is the
[Sound card](dashboard.md#sound-listening-presets-and-ab-compare).

## Scenes, diagnostics and quiet hours

| Tools | What they do | Reference |
| --- | --- | --- |
| `scene_list`, `scene_preview`, `scene_save`, `scene_delete`, `scene_apply`, `scene_revert` | Named sound settings with EQ, sub trim and a volume ceiling | [Listening scenes](listening-scenes.md) |
| `diagnostics_analyze`, `diagnostics_remediate` | Find why there is no sound, and apply only known-safe fixes | [Smart diagnostics](smart-diagnostics.md) |
| `schedule_list`, `schedule_save`, `schedule_delete`, `schedule_evaluate`, `sleep_timer_set`, `sleep_timer_cancel` | Quiet-hours rules and a stored sleep timer. They act only when `schedule_evaluate` is called with `apply: true` | [Playback schedules](playback-schedules.md) |

Routing rules, target curves, acoustic history, audit reports and the fleet planner are not in this registry. See
[where agents reach them](agents.md#more-than-playback-and-eq). Neither are the planners for crossovers, room modes, room
decay, several subs, loudness, zone sync and gain staging: see [planners](agents.md#planners).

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
tools do not change. They do not line up the timing of the rooms either; [`garage-audio sync`](zone-sync.md) plans those delays.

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

`dsp_status` gives a `reset_reason` when the worker had to set a saved configuration aside.

`2.0`, `2.1`, `2.2` and `bi-amp` all run on hardware when the root-owned
[device policy](hardware-profiles.md) describes them; `2.2` and `bi-amp` need four outputs and a
matching `layout` in it. **A bi-amp system stays silent at first:** Play is refused with
`speaker_layout_unconfigured` until a configuration with an explicit tweeter high-pass is applied.
`dsp_status` then shows `configuration_required`. `audio_layout_apply` applies one; see
[first-time layout setup](#first-time-layout-setup) and
[audio configuration](audio-configuration.md#role-based-topologies).

Measured corrections (`room_correction_apply`, `calibration_apply`, `listening_profile_activate`) work
on every layout, and `dsp_revert` undoes them. The cuts of `left`, `right` or `sub` go to every speaker
that channel drives: both subs on `2.2`, tweeter and woofer of a side on `bi-amp`. Only the
correction changes. Cuts for a channel without a speaker are refused with `channel_not_routed`, for
example `sub` on `2.0`.

All of this has been tested with fakes only, except stereo playback on the reference host.
