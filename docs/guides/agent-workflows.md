# What an agent can help you do

This page was moved out of the top-level README. It describes how an MCP-capable assistant
is meant to be used with the **Garage Audio MCP server** (`garage_audio/mcp_server.py`). It can
control everything and applies changes directly, inside fixed speaker-safety limits. The
**ops MCP server** adds guided measurement on the audio host (see
[Tuning with an agent](#tuning-with-an-agent-ops-mcp)). For how to connect a client, see the
[MCP servers section of the README](../../README.md#mcp-servers) and the
[agent guide](../agents.md).

Connect your preferred MCP-capable assistant to Garage Audio's server. Instead of
asking it to guess a CamillaDSP file, let it discover the deployed capabilities,
read current state and use typed operations. You can inspect its rooms, plans and
proposals in the same web workspace and return to them after reconnecting.

## Example prompts

These are illustrative prompts for an **external MCP-connected agent**, not canned
features of the dashboard's chat tab:

| Ask your agent | Useful work through Garage Audio |
|---|---|
| "Inspect this installation. What is ready, and what is missing before I can listen? Don't start sound." | Read status/capabilities and report the server's device, backend and credential prerequisites, not guess what is physically plugged in. |
| "Explain my left/right routing and headroom. Prepare a 2.1 proposal for review, but don't apply it." | Inspect configuration, propose supported routing/crossover changes and show validation/diffs. A proposal cannot commission an output. |
| "There is no sound. Check the player and audio readiness before suggesting a restart." | Read available MA/player and audio status, distinguish missing prerequisites from playback state, and recommend the next targeted check without unmuting or bypassing DSP. |
| "Create a room plan for my workbench and listening chair. Tell me what to measure at each position." | Create room/listening-profile records and a placement/channel guide; keep fit and held-out verification positions distinct. |
| "Analyze these REW exports. Which peaks are candidates for conservative cuts? Keep the originals." | Import labeled responses, analyze them, prepare cut-only proposals and explain predictions and data-quality warnings. |
| "Apply the correction, and tell me how to undo it." | `room_correction_apply`, then the readback and `dsp_revert`. Guide remeasurement, verification and rollback rather than claiming success from a saved setting. |
| "Turn it down to 20 and cut 60 Hz a little on both mains." | `audio_volume_set` and `dsp_eq_set`, applied at once, with the readback. |
| "Set up my bi-amped speakers, then play a tone on the left tweeter." | `audio_layout_apply` with the tweeter high-pass you give, then `speaker_identify`. See [below](#set-up-bi-amped-speakers). |
| "Switch to the late-night scene, and go back tomorrow." | `scene_apply`, and `scene_revert` when you ask for it; nothing reverts by itself. [Scenes](../listening-scenes.md) |
| "Spotify shows playing but I hear nothing. Find out why." | `diagnostics_analyze` names the failing layer; `diagnostics_remediate` applies only known-safe fixes. [Diagnostics](../smart-diagnostics.md) |
| "Has the room changed since we tuned it?" | `acoustic.record` for a new measurement, then `acoustic.drift` against the pinned one, both through `garage_operation`; or `acoustic_history_record` and `acoustic_history_drift` on the ops server, which has its own history. [Acoustic history](../acoustic-history.md) |
| "Make a report of my settings that I can post in an issue." | `audit.generate` through `garage_operation`, or `audit_report_generate` on the ops server. Read it before you post it. [Audit report](../audit-report.md) |
| "Plan cuts that bring this measurement to the harman-garage curve." | `target.synthesize` through `garage_operation`, or `target_peq_synthesize` on the ops server. A plan only; nothing is applied. [Target curves](../target-curves.md) |
| "Design a crossover for these drivers, and check it." | `crossover.design`, then `crossover.audit`, both through `garage_operation`; or `crossover_plan_generate` and `crossover_plan_audit` on the ops server. The agent should ask for the tweeter resonance and the port tuning of a ported sub, because the protection depends on them. A plan only. [Crossover advisor](../crossover-advisor.md) |
| "The room sounds boomy. What should I change in it?" (ops MCP) | `room_decay_analyze` and `room_decay_treatment`. Decay is treated in the room, never with a boost. [Room decay](../room-decay.md) |
| "Make the bass of my two subs alike at all four seats." (ops MCP) | `multisub_optimize` on a measurement of each sub at each seat, then `multisub_audit`. [Below](#align-two-or-more-subs) |
| "Line up the garage and the kitchen." | `sync.plan` from the zone settings, or `sync.calibrate` from arrival times you measured, then `sync.audit`, all through `garage_operation`; or `zone_sync_plan`, `zone_sync_calibrate` and `zone_sync_audit` on the ops server. You set the delays. [Zone sync](../zone-sync.md) |
| "Is my DAC overdriving the amplifier?" | `gain_staging.analyze` through `garage_operation`, or `gain_staging_analyze` with values from the data sheets, then `gain_staging_audit`. Any trim or pad it recommends only cuts. [Gain staging](../gain-staging.md) |
| "Make quiet listening sound fuller without boosting." | `loudness.contour` or `loudness.plan` through `garage_operation`, or `loudness_contour_plan` and `safe_listening_plan` on the ops server. The bass stays and the rest comes down. A plan only. [Loudness](../loudness-planner.md) |
| "Are my sweeps good enough to tune from?" | `mic_calibration_audit`, `sweep_quality_audit` and `measurement_session_audit` on the ops server, or `mic_check.calibration`, `mic_check.sweep` and `mic_check.session` through `garage_operation`, or `garage-audio mic-check` from a shell, on the calibration file and on 2 to 16 repeated sweeps. A sweep played above -12 dBFS always fails. [Measurement QA](../measurement-qa.md) |
| "Check what tuning is allowed right now." (ops MCP) | `tuning_status`: mode, owner switches, protection and any pending trial. |
| "Measure left, right and sub at my seat and fix the worst peaks." (ops MCP) | Guided session, sweeps with the correction bypassed, a cut-only proposal, the apply, and a verification sweep. |

## Tuning with an agent (ops MCP)

On the Docker stack the ops MCP server runs in worker mode: the device worker plays the
signals and changes the DSP. In order:

1. **Agent:** `tuning_status`. If the owner's tuning policy switches changes or measurements
   off, the agent says so and stops. Only you can change that file.
2. **You:** place the microphone where the agent describes. Install both calibration
   files of a USB measurement mic (0° and 90°). Stop music first; pressing Play ends a
   measurement.
3. **Agent:** says what you will hear, then runs the level check and the sweeps.
4. **Agent:** makes a cut-only proposal (at most 6 filters per channel, −12 to 0 dB, never a
   boost) and applies it with `room_apply_correction`. Playback stops; **press Play again**.
5. **Agent and you:** verify with a sweep and by listening. If it is worse, the agent calls
   `room_revert_correction`.

To have a human approve each step, set `require_approval: true` in the ops configuration:
[optional human approval](../ops-mcp.md#human-approval).

The protection limiter at the end of every output is a clipper: it bounds the digital
peak and nothing else. The 4-hour play cap is unchanged by tuning. Reference:
[ops MCP](../ops-mcp.md#human-approval),
[room correction](../ops-mcp-room-correction.md).

## Set up bi-amped speakers

Example: "Set up my bi-amped speakers with a 2.5 kHz crossover." This needs a device policy with the
`bi-amp` layout ([hardware profiles](../hardware-profiles.md#changing-the-speaker-layout)); without one the
tools answer `no_device_policy`. Play is refused until step 2 is done.

1. **You:** look up the lowest crossover frequency that the maker allows for your tweeters, and
   [set it as the floor](../hardware-profiles.md#set-the-tweeter-floor) in the tuning policy. Turn the
   amplifier down.
2. **Agent:** `audio_layout_apply` with `tweeter_highpass_hz` 2500. The agent must ask you for this number if you
   did not give it. A value below the floor is refused.
3. **Agent:** says what you will hear, then calls `speaker_identify` for `high_left`, `high_right`, `low_left`
   and `low_right`, one at a time. After each one it asks which speaker you heard.
4. **You:** name the driver. If it is not the right one, do **not** press Play: switch the amplifier off,
   correct the cables and start again with step 3. Bass on a wrongly wired tweeter can destroy it.
5. **You:** press **Play** at a low volume when all four are right.
6. **Agent and you:** measure and tune as in [Tuning with an agent](#tuning-with-an-agent-ops-mcp).
   `audio_biamp_crossover_set` changes the crossover later; press Play again after it.

**If a woofer is hard to hear in step 3:** its test tone is never below 800 Hz or the tweeter floor, also when the
woofer low-pass is far lower. With a low-pass of 400 Hz, for example, an 800 Hz tone is about 24 dB quieter.
Raise the amplifier slightly, not the tone, and turn it down again before the next driver and before
Play. Do not look for a way around the 800 Hz rule: it protects a tweeter that is connected to the
wrong output.

A 2.2 system goes the same way with `main_left`, `main_right`, `sub_1` and `sub_2`. It needs no tweeter
high-pass; the agent can set `crossover_hz` and `sub_feed` in step 2. Tested with fakes only, not on real hardware.

## Align two or more subs

Example: "Make the bass of my two subs alike at all four seats."

1. **You:** measure every sub alone at every seat, with one timing reference and at a moderate level. Say for each sub
   whether it is ported, and the port tuning. The tool cannot find this out.
2. **Agent:** `multisub_optimize` with the responses and `ported_tuning_hz`, then `multisub_audit` with the same tuning.
   Without the tuning the plan has no subsonic high-pass, only a warning.
3. **Agent:** compares before and after, and says so if the gain is small. Moving a sub can then help more.
4. **You:** decide. The plan is not applied, and parts of it may not fit the active layout: `audio_speaker_align_set` sets
   trims, and delays up to 20 ms, but not polarity. The subsonic high-pass is the owner's setting,
   `protection.sub_highpass_hz` in the tuning policy.
5. **Agent and you:** measure again at all seats, at a low volume first.

A plan for a calculated room is a dry run; do not copy its values. All steps:
[from a plan to your system](../multisub-optimizer.md#from-a-plan-to-your-system).

## Save and restore a tuning

Example: "Save this as Movie night", and days later "go back to Movie night".

1. **Agent:** `dsp_snapshot_save` with the name. The sound does not change.
2. **You:** ask for changes as usual, for example "delay the left speaker 0.4 ms"
   (`audio_speaker_align_set`) or another EQ. Each one applies directly.
3. **Agent:** `dsp_snapshot_list` to find the snapshot, then `dsp_snapshot_restore` with its id.
   Playback stops; **press Play again**.
4. If you preferred the sound before the restore, `dsp_revert` undoes it.

A snapshot holds the whole DSP configuration: EQ, trims, delays, crossover and headroom. It is not
restored onto another speaker layout, other outputs, another polarity or another tweeter
high-pass. It says nothing about how the room sounds now: measure again if speakers or
furniture moved.

To see what was changed, ask "what did the agent change today?" (`activity_list`). The log has
tools, numbers and flags, such as the new delay of a speaker, but no names, media or EQ filter values.

## Play in two rooms

Example: "Play in the kitchen too, and stop in 30 minutes."

1. **Agent:** `playback_players_list` to find the kitchen player and check that it is available.
2. **Agent:** `playback_group_set` with that id. The kitchen joins the garage player and follows
   what it plays. This does not start playback.
3. **Agent:** `playback_players_list` again, to confirm that the kitchen joined.
4. **You:** set the kitchen volume in Music Assistant; `audio_volume_set` is for the garage only.
5. **Agent:** `playback_sleep_timer_set` with 30. A restart of the dashboard drops the timer.
6. To play in the garage only, the agent calls `playback_group_set` with an empty list.

The 4-hour play cap of the garage speakers stays as it is.

**If the rooms are not in step:** the zone sync planner calculates how long each zone should wait for the slowest one,
from the settings of the zones or from arrival times that you measured. An MCP client can use `sync.plan`,
`sync.calibrate` and `sync.audit` through `garage_operation`. The ops MCP server has `zone_sync_plan`,
`zone_sync_calibrate` and `zone_sync_audit`, and an agent with a shell can run `garage-audio sync`. All of them are
read-only: they set no delay. You set the delays yourself. `audio_speaker_align_set` stops at 20 ms, and the difference
between two zones is often larger. See [zone sync](../zone-sync.md).

## Plan without a running system

The planner commands need only Python and your numbers, such as a measurement file or the room dimensions. They play and
apply nothing: [`tune`, `bundle`, `routing`, `target`, `room-modes`, `decay`](cli.md#offline-planners-and-records),
[`multisub`](../multisub-optimizer.md), [`loudness`](../loudness-planner.md), [`sync`](../zone-sync.md),
[`gain-staging`](../gain-staging.md) and [`mic-check`](../measurement-qa.md).
An agent with a shell can run them with `--json`; the ops MCP server has tools for all of them.

## What stays with you

The agent coordinates the workflow; **you wire the system, place and calibrate the
microphone, authorize accounts and listen to the result**. Stay in the room for audible
measurements. The agent cannot
infer physical distances from a room photo or turn a synthetic
render into a room measurement. The hardware apply path is implemented and tested against
fakes and file renders only; end-to-end acoustic correction on real speakers remains
unproven. The useful planning, import and analysis work does not depend on it.

## The built-in agent

The Chat page has its own agent. It needs an AI provider key or a local OpenAI-compatible
server; see [the on-platform agent](../agent-sdk.md). An external MCP client works without it. It applies
changes directly, lists them under each reply and offers an undo for the last DSP change. It has the shared
[agent tools](../agent-tools.md), but not `garage_operation` or the ops server's tools.

## Agent instructions shipped with the repository

Agent instructions for the MCP server live in
[`skills/garage-audio/SKILL.md`](../../skills/garage-audio/SKILL.md). Running
`sh scripts/install-agent-skill` symlinks every directory under `skills/` that has a `SKILL.md` into
`~/.claude/skills` and `~/.config/opencode/skills` on the machine you run it on. It does
not touch the audio host.

## Related

* [Real-world use-case cookbook](use-cases.md)
* [Measure, improve, verify, roll back](measure-improve-verify.md)
* [Agent guide](../agents.md)
* [Ops MCP server](../ops-mcp.md)
