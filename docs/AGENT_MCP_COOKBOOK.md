# Real-World AI Agent & MCP Prompt Cookbook

Twelve things people say in a garage or workshop, and what an AI agent does with them: the prompt, the exact tools in order, the limits
that hold whatever the agent says, and the outcome to expect.

> **Status: these are intended workflows, not reports of results.** The tools are tested with fakes and synthetic services. On real
> hardware, only stereo playback on one reference system with a Behringer UMC1820 has been used ([status](../README.md#status)).
> Subwoofers, bi-amp, microphone capture and applied room correction still wait for their first confirmed garage. It could be yours.

## Connect your agent today

**Your garage can have a sound engineer that answers in plain words.** Garage Audio is open source and speaks MCP, so you can bring the
agent you already use:

| You use | Do this |
|---|---|
| **Claude Code** | `garage-audio mcp-config --client claude-code`, then merge the JSON into `.mcp.json` |
| **Claude Desktop** | `garage-audio mcp-config --client claude-desktop`, then merge it into `claude_desktop_config.json` |
| **Cursor** | `garage-audio mcp-config --client cursor`, then merge it into `~/.cursor/mcp.json` |
| **OpenCode**, or another MCP client | `mcp-config` has no option for it. Put the same command, arguments and environment, or the HTTP address, into the client's own MCP settings. We have not tested this |
| **The on-platform agent** | Call `agent_ask` with a `message` from any connected client, or use the Chat page. It needs [its own setup](agent-sdk.md) and is source only so far, tested with scripted providers |

1. **Connect.** `mcp-config` prints the entry and changes no file. Details: [client setup](guides/mcp-client-setup.md) and
   [connecting MCP clients](guides/mcp.md#generating-a-client-entry).
2. **Try one recipe.** [Recipe 9](#9-quick-health-check-before-a-weekend-project) only reads, so it is a good first one.
3. **Share your workflow.** Did a prompt work, fail, or need a correction? [Tell us](#share-the-workflow-that-worked-or-failed). One garage
   cannot find out what works in all the others.

**No audio hardware yet?** The planners of the Ops MCP server run on any computer with the project installed. Start with its
[read-only entry](guides/agent-integration.md#ops-server-over-stdio-read-only), and check your parts list against the
[hardware compatibility guide](HARDWARE_COMPATIBILITY.md).

### Which server

| | **Garage Audio MCP** ("Garage" below) | **Ops MCP** ("Ops" below) |
|---|---|---|
| **Use it for** | The whole running system: playback, sound, scenes, schedules, rooms, diagnosis | Planners and audits, microphone capture on the host, host inspection |
| **Start** | `sh scripts/dashboard-mcp` (stdio over SSH), or `python -m garage_audio.mcp_server --transport http` with a token file | `python -m garage_audio.ops_mcp` |
| **HTTP** | `http://127.0.0.1:8770/mcp`, bearer token | `http://127.0.0.1:8766/mcp`, bearer token |
| **Needs** | A running dashboard | Python 3.13 or newer and the pinned dependencies |

Garage is the main server. Connect Ops as well for the recipes that plan something. Some tool names exist on both, such as
`dsp_snapshot_save` and `diagnostics_analyze`. The two servers keep separate records, for example of measurements.

Garage also has five resources to read: `garage://status`, `garage://capabilities`, `garage://measurement-jobs`, `garage://rooms` and
`garage://listening-profiles`.

`garage-audio` in the commands below is the installed command. From a checkout, use `PYTHONPATH=. python3 -B -m garage_audio.cli` instead.

## Contents

| You say | Recipe |
|---|---|
| "I just wired two speakers and a sub" | [1. First-time 2.1 setup](#1-first-time-21-setup-and-safe-commissioning) |
| "It booms at the workbench" | [2. Boomy workbench](#2-fix-a-boomy-workbench-with-cut-only-eq) |
| "Woofers and tweeters have their own amplifier channels" | [3. Bi-amp tweeter protection](#3-set-up-active-bi-amp-tweeter-protection) |
| "It is 38 degrees in here" | [4. Summer heat](#4-derate-for-summer-heat) |
| "The neighbors go to bed at nine" | [5. Quiet hours](#5-neighbor-friendly-quiet-hours-at-9-pm) |
| "It sounds dull since yesterday" | [6. Lost treble](#6-find-a-sudden-drop-in-treble) |
| "The sub is gone" | [7. Lost sub](#7-find-a-sudden-drop-in-sub-output) |
| "Podcasts are quiet and Spotify is loud" | [8. Loudness between sources](#8-even-out-spotify-vinyl-and-podcasts) |
| "Is everything fine for Saturday?" | [9. Health check](#9-quick-health-check-before-a-weekend-project) |
| "Let me try something, then put it back" | [10. Clean undo](#10-undo-an-experiment-cleanly) |
| "Which speaker is on which output?" | [11. Identify outputs](#11-find-out-which-speaker-is-on-which-output) |
| "Stop when the glue-up is done" | [12. Sleep timer](#12-stop-the-music-after-the-glue-up) |

## Guardrails enforced automatically

These limits are in the code, not in the prompt. A value outside them is refused, not rounded:

| Limit | Value | Enforced by |
|---|---|---|
| **Limiter** | Always on, last on every routed output, -12 to -0.1 dBFS (default -1) | Device worker |
| **Correction EQ** | Cut-only: -12 to 0 dB, at most 6 filters per speaker | Device worker |
| **Trims and delays** | -24 to 0 dB, and 0 to 20 ms | Device worker |
| **Bi-amp tweeter high-pass** | Required, 800 Hz or higher. The owner can raise the floor | Device worker |
| **Measurement signals** | Peak at -12 dBFS or lower. The owner can lower the cap | Device worker, and the Ops server for its own |
| **Speaker-identify tones** | -20 dBFS or lower | Device worker |
| **Playback cap** | 240 minutes from Play. No timer, scene or rule extends it | Device worker |
| **Restarts** | `Restart=no`: a stop that needs a person stays stopped. Only a temporary start failure is retried | systemd unit and its recovery drop-in |

The full list, with the file and constant for each, is in [safety invariants](guides/safety-invariants.md#the-table). Four things to know:

- **The device worker is part of the Docker stack.** In [legacy mode](ops-mcp.md#two-modes-worker-docker-stack-and-legacy) there is no
  worker, so **nothing stops the music after 4 hours**. The Ops server has [limits of its own](ops-mcp.md#speaker-protection-limits) there.
  With `require_approval` set by the owner, a human can even approve a small boost.
- **"Ask me first" in a prompt is only a request.** Both servers apply changes directly, and an agent can forget. To enforce it, use the
  Ops switches `allow_write`, `allow_playback` and `allow_measure`, which **all default to `true`**, or the
  [owner's tuning policy](agent-tools.md#what-needs-approval) on the host. Your client may also be able to ask before each tool call.
- **A plan is not a change.** Planners only calculate. Read `safe` in their answer, not only `ok`: an unsafe plan is a normal answer.
- **The limits bound the digital signal, not the loudness in your garage.** They do not know your amplifier gain, your wiring or your ears.

**A sound change stops playback.** Layout, EQ, trims, scenes, snapshots and `dsp_revert` take effect at the next Play.

## Recipes

Every recipe has the same parts. The tool tables are in the order of the calls. **Changes** says what a call does to the running
system: nothing, the DSP, the volume, stored data, or **audible** if it makes a sound.

### 1. First-time 2.1 setup and safe commissioning

**User Prompt**

> I just wired two bookshelf speakers and a powered sub to the DAC, amplifiers still off. Check the plan first, then set up 2.1 with an 80 Hz
> crossover. Before you play anything, tell me, and wait until I say the amps are on and turned down.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `crossover_plan_generate` with `topology: "2.1"`, then `crossover_plan_audit` | Ops | Crossover, trims and polarity on paper | Nothing |
| 2 | `gain_staging_analyze` | Ops | Whether the DAC overdrives the amplifier, from data sheet values | Nothing |
| 3 | `setup_status`, `hardware_inspect`, `dsp_status` | Garage | What is missing, whether the DAC is there, and the layout in the owner's policy | Nothing |
| 4 | `audio_layout_apply` with `crossover_hz: 80` | Garage | Makes the 2.1 layout active | DSP |
| 5 | `speaker_identify` for `main_left`, `main_right`, `sub_1`, one at a time | Garage | Checks the wiring | **Audible** |
| 6 | `audio_volume_set` with a low `level`, then `playback_play` | Garage | First music | Volume, **audible** |
| 7 | `dsp_snapshot_save` with `name: "first 2.1"` | Garage | A state to come back to | Stored data |

On the host, `garage-audio doctor` checks the installation, and the [offline pre-flight](guides/commissioning-runbook.md#1-offline-pre-flight)
checks the configuration files.

**Hard Safety Guardrails Enforced Automatically**

- The layout and the outputs come from the owner's device policy. An agent cannot name other outputs, and without a policy the call is refused.
- The crossover stays within 40 to 160 Hz, at least 6 dB of headroom is taken off, and the limiter is last on every output.
- Identify tones are at -20 dBFS or lower, and are refused while music plays.

**Real-World Outcome:** every output is confirmed by ear before the first song, and a named snapshot is the way back.

**Stays with you:** wiring with the power off, amplifier gain at minimum, and saying which speaker you heard. The software cannot hear it.
Follow the [2.1 recipe](recipes/sub-2.1.md) and the [commissioning runbook](guides/commissioning-runbook.md).

### 2. Fix a boomy workbench with cut-only EQ

**User Prompt**

> One bass note booms at my workbench. The garage is 6 by 5.5 by 2.6 meters. Work out which room modes it could be, then use my REW exports
> from the bench to make a correction. Cuts only. Save the current sound first.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `room_modes_analyze` with `length_m`, `width_m`, `height_m` | Ops | The calculated modes | Nothing |
| 2 | `mic_calibration_audit`, then `measurement_session_audit` | Ops | Whether the calibration file and the repeated sweeps are good enough for EQ | Nothing |
| 3 | `room_response_classify` | Ops | Which peaks fit a mode, and which dips are nulls | Nothing |
| 4 | `calibration_start`, then `measurement_import` for each export | Garage | A session with your responses. Without a sub, give `channels: ["left", "right"]` | Stored data |
| 5 | `room_correction_propose` | Garage | Computes a cut-only correction | Nothing audible |
| 6 | `dsp_snapshot_save` | Garage | The way back | Stored data |
| 7 | `room_correction_apply` | Garage | Applies the proposal | DSP |

Without an agent, `garage-audio room-modes analyze --length 6 --width 5.5 --height 2.6` lists the same modes. This room has length modes at
about 28.6 and 57.2 Hz, and width modes at about 31.2 and 62.4 Hz.

If the microphone is on the audio host, Ops can record the sweeps itself. `room_propose_peq` and `room_apply_correction` then make and apply
the correction on that server: [ops MCP measurement](ops-mcp-measurement.md).

**Hard Safety Guardrails Enforced Automatically**

- Every filter is between -12 and 0 dB. The live EQ has no way to fill a dip with a boost.
- Peaking filters stay within 20 to 1000 Hz, and within 300 Hz on a sub.
- A sweep that the system plays peaks at -12 dBFS or lower.

**Real-World Outcome:** the resonant peak comes down at the measured seat. `dsp_revert` undoes the last change if you do not like it.

**Stays with you:** placing the microphone, and measuring again afterwards. A null needs a moved speaker, sub or seat, not EQ. Also try
[treating the room](room-decay.md): EQ does not shorten the decay the way a bass trap does.

### 3. Set up active bi-amp tweeter protection

**User Prompt**

> My woofers and tweeters each have their own amplifier channel. The tweeter data sheet says 2500 Hz minimum, resonance 900 Hz. Check that
> crossover, set it up, and show me the active high-pass before I switch the tweeter amp on. Then test one driver at a time.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `crossover_plan_generate` with `topology: "biamp-2way"`, `requested_tweeter_hz: 2500` and your `tweeter_driver` | Ops | Checks the corner against 800 Hz and twice the resonance | Nothing |
| 2 | `crossover_plan_audit` | Ops | Checks the finished plan again | Nothing |
| 3 | `limiter_design` with `driver_type: "tweeter"` | Ops | A limiter ceiling from the driver and amplifier ratings | Nothing |
| 4 | `audio_layout_apply` with `tweeter_highpass_hz: 2500` | Garage | Activates the bi-amp layout of the device policy | DSP |
| 5 | `dsp_status` | Garage | Reads the accepted high-pass and protection back | Nothing |
| 6 | `speaker_identify` for `low_left`, `low_right`, `high_left`, `high_right` | Garage | Checks the wiring | **Audible** |

To change the corner later, use `audio_biamp_crossover_set`. It reports `floor_hz` and whether the high-pass was `lowered`.

**Hard Safety Guardrails Enforced Automatically**

- `tweeter_highpass_hz` has no default. Without it, or below 800 Hz or the owner's higher floor, the call is refused.
- The device worker checks the finished graph again. If the high-pass or the limiter is missing, it does not open the DAC.
- On a bi-amp system every identify tone is at 800 Hz or higher, for the woofers too, in case two cables are swapped.

**Real-World Outcome:** a crossover from the data sheet, read back from the accepted configuration, before the tweeters see an amplifier.

**Stays with you:** 800 Hz is the lowest corner the code accepts, not a recommendation. [Raise the floor](hardware-profiles.md#set-the-tweeter-floor)
to what your tweeter needs, and fit a [series capacitor](HARDWARE_COMPATIBILITY.md#bare-tweeters-a-capacitor-and-a-high-pass). The DSP cannot
protect a tweeter that is wired to the wrong output. Read the [crossover commissioning guide](guides/active-biamp-crossover-guide.md) first.

### 4. Derate for summer heat

**User Prompt**

> It is 38 degrees and 45 % humidity in the garage, and we want music for four hours. The amp is rated to 40 degrees and has a fan with 12 cm
> of space. Is it safe to switch on, and how much should I hold back?

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `environment_endurance_assess` with `ambient_temp_c`, `relative_humidity_pct`, `amp_max_ambient_c`, `has_fan_or_filter`, `ventilation_clearance_cm`, `duty_hours` | Ops | `power_on_allowed` and a recommended cut | Nothing |
| 2 | `environment_plan_audit` | Ops | Calculates the result again | Nothing |
| 3 | `spl_headroom_budget` with `thermal_power_limit_watts` and `target_avg_spl_db` | Ops | Whether the target level overloads the speakers | Nothing |
| 4 | `dsp_status`, then `dsp_snapshot_save` | Garage | The present trims, and the way back | Stored data |
| 5 | `audio_speaker_align_set` with a `trim_db` for each speaker | Garage | Applies the cut | DSP |

As commands: `garage-audio environment evaluate --input climate.json` and `garage-audio loudness budget`. For the prompt above, the first
one allows power-on with a warning and recommends a trim of -6.99 dB. To see what heat does to a voice coil, use the
[thermal compression advisor](thermal-compression-advisor.md), a command without an MCP tool.

**Hard Safety Guardrails Enforced Automatically**

- **Live:** trims only cut, from -24 to 0 dB. The limiter stays on and the 240-minute cap applies.
- **Advice only:** the climate check says no above the amplifier's highest ambient temperature. It cannot switch the amplifier off, and
  nothing here reads a thermometer.

**Real-World Outcome:** a cooler amplifier and a clear number for how far to hold back, with the normal setting one restore away.

**Stays with you:** measuring the temperature where the amplifier stands, and not turning the amplifier up to win the cut back. `trim_db` is
absolute, so the agent has to add the cut to the trim that `dsp_status` shows. A limiter does not stop sustained heat.

### 5. Neighbor-friendly quiet hours at 9 PM

**User Prompt**

> From 9 in the evening until 7 in the morning, keep it at 25 percent at most with less bass, every day. Show me what the rule would do before
> you switch it on. My time zone is Europe/Berlin.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `scene_preview` with `id: "late_night"` | Garage | What the scene does: a low shelf of -4 dB, less sub, a ceiling of 40 % | Nothing |
| 2 | `schedule_save` with `days: "all"`, `start_hhmm: "21:00"`, `end_hhmm: "07:00"`, `max_volume_pct: 25`, `scene_id: "late_night"` | Garage | Stores the rule | Stored data |
| 3 | `schedule_evaluate` with `now` set to an evening time, and `timezone` | Garage | Dry run | Nothing |
| 4 | `schedule_evaluate` with `apply: true` and `timezone` | Garage | Carries the rule out, **each time it is called** | DSP, volume |

> **A saved rule does nothing by itself.** It acts only when something calls `schedule_evaluate` with `apply: true`. Let an agent or a job
> scheduler do that regularly, for example every minute. There is no built-in job for it: [quiet hours](playback-schedules.md).

**Hard Safety Guardrails Enforced Automatically**

- A rule never raises the volume and never starts playback. If several rules apply, the lowest ceiling counts and a stop wins.
- A scene only cuts, and never sets the sub trim above your own.

**Real-World Outcome:** after nine the bass and the volume come down at the next evaluation. If the scene changes the sound, the music stops
until somebody presses Play.

**Stays with you:** setting up the regular call. Between two calls anybody can turn the volume up again. In the morning, `scene_revert` brings
the old sound back, but not the volume. A percentage is not a noise limit, so listen at the property line:
[neighbor noise and the open door](guides/neighbor-noise-and-open-door.md).

### 6. Find a sudden drop in treble

**User Prompt**

> Since yesterday everything sounds dull, as if there were a blanket over the speakers. Find out whether a setting changed before you touch
> anything. Don't just turn the treble up.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `activity_list` with `since_seconds: 172800` | Garage | What was changed through these tools in two days | Nothing |
| 2 | `dsp_status` | Garage | Active EQ. Look for a high shelf or a low woofer or tweeter corner | Nothing |
| 3 | `scene_list`, and `audio_ab_compare` with `action: "status"` | Garage | The active scene, and the difference from the previous configuration | Nothing |
| 4 | `scene_revert` or `dsp_revert` | Garage | Only if a setting is the cause | DSP |
| 5 | `speaker_identify` for `high_left` and `high_right` | Garage | On bi-amp only: does each tweeter still play? | **Audible** |
| 6 | `maintenance_drift` with `baseline` and `current` | Ops | If you have checkups from before: likely causes and what to inspect | Nothing |

Typical settings that do this are the `background_ambient` scene, with a high shelf of -3 dB, and the `builtin:soft-treble` preset.

**Hard Safety Guardrails Enforced Automatically**

- An agent cannot "fix" it with a treble boost: shelves are limited to -12 to 0 dB.
- `scene_revert`, `dsp_revert` and `dsp_snapshot_restore` cannot remove the bi-amp tweeter high-pass.

**Real-World Outcome:** either the setting that did it is undone, or settings are ruled out and you know where to look.

**Stays with you:** the inspection. If no setting changed, switch everything off and check the tweeter cables and the amplifier channel.
On speakers with a passive crossover, the identify tone is 440 Hz, so **it does not test the tweeter**. Listen closely to each one with quiet
music instead. A tweeter that died has a cause: find it before you fit a new one.

### 7. Find a sudden drop in sub output

**User Prompt**

> The bass disappeared this afternoon but the main speakers are fine. Check the settings first. If they are fine, play a test tone on the sub, but
> tell me before you do.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `diagnostics_analyze` | Garage | Any fault in the worker, DAC or player | Nothing |
| 2 | `dsp_status` | Garage | Is the layout 2.1 or 2.2? Sub trim, crossover and EQ | Nothing |
| 3 | `activity_list` and `scene_list` | Garage | A recent trim, or a scene with less bass | Nothing |
| 4 | `audio_sub_trim_set` or `scene_revert` | Garage | Only if a setting is the cause | DSP |
| 5 | `playback_stop`, then `speaker_identify` with `speaker: "sub_1"` | Garage | Three short 60 Hz tones | **Audible** |

`speech_podcast` allows the sub at most -6 dB and `late_night` at most -4 dB, so a scene is a common innocent cause.

**Hard Safety Guardrails Enforced Automatically**

- The sub trim of `audio_sub_trim_set` ends at 0 dB: it can give back a cut, never add gain.
- The identify tone is at -20 dBFS or lower, passes through crossover and limiter, and is refused while music plays.

**Real-World Outcome:** you know whether the fault is before or after the DAC output. A setting is corrected in one call; if nobody hears the
tone, the search moves to the cable and the sub.

**Stays with you:** the power light, auto-standby, input and gain of the sub, with the cable checked while everything is off. Do not raise the
tone to find a dead sub. If the bass is weak only at one seat, it is a null: move the sub or the seat. More:
[only the subwoofer silent](guides/sound-troubleshooting.md#only-the-subwoofer-silent).

### 8. Even out Spotify, vinyl and podcasts

**User Prompt**

> Podcasts are too quiet, Spotify is much louder, and records are somewhere in between. I measured each one at the bench with a sound level meter.
> Work out how far to turn the loud ones down. Nothing may get a boost.

> **There is no automatic loudness normalization between sources.** Nothing here detects the source or levels it as you switch. The tools
> calculate the cuts; you or your agent set the volume.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `abx_level_match` with one entry in `configs` per source (`id`, `label`, `measured_spl_db`) | Ops | The cut that makes each source as loud as the quietest | Nothing |
| 2 | `routing_rule_save`, for example with `template: "late-night-spotify"` | Ops | Writes down a volume, a limit and a cut for a source | Stored data |
| 3 | `routing_simulate` | Ops | Shows which rule fits which source and time | Nothing |
| 4 | `audio_volume_set` when you change the source | Garage | The step that changes the level | Volume |
| 5 | `scene_apply` with `id: "speech_podcast"` | Garage | Optional: clearer voices, with less bass and low mids | DSP |

The commands are `garage-audio listening-test level-match` for the cuts, and `garage-audio routing add`, `evaluate` and `simulate` for the rules.
**Nothing applies routing rules yet**: they are a record for you and your agent ([source routing](source-routing.md)).

`garage-audio loudness` sounds like the answer but is not. It is an offline planner that keeps the tonal balance at a low listening level,
and calculates the SPL headroom ([loudness planner](loudness-planner.md)).

**Hard Safety Guardrails Enforced Automatically**

- The level match only suggests cuts, with the quietest source as the target. Trims in routing rules are -24 to 0 dB.
- The limiter bounds the peaks of whatever source is loudest.

**Real-World Outcome:** one known volume setting per source, instead of a surprise when Spotify follows a quiet podcast.

**Stays with you:** measuring every source at the same seat, volume and meter setting. A volume percentage is not a number of decibels, so
check the result with the meter. Before a louder source, turn down first. For a turntable, see the
[analog and vinyl setup](guides/analog-and-vinyl-setup.md).

### 9. Quick health check before a weekend project

**User Prompt**

> I'm building shelves all weekend and want music. Is the system healthy? Only look: no sound, no changes. Give me a short list of what I should
> fix today.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `health_check` | Garage | A diagnosis in plain words, with next steps | Nothing |
| 2 | `hardware_inspect` | Garage | Is the DAC present, and which output feeds which speaker? | Nothing |
| 3 | `dsp_status` | Garage | Layout, protection, and any trial still pending | Nothing |
| 4 | `recovery_status` | Garage | Is the stack ready, or waiting for the router or the DAC? | Nothing |
| 5 | `playback_status` | Garage | Player, volume and mute | Nothing |
| 6 | `maintenance_schedule` with the days since each task | Ops | Dust, terminals, GFCI test, sweep, backup | Nothing |

On the host, `garage-audio doctor --phase running` makes read-only checks and says how to fix what is missing. `garage-audio status` shows
the last recorded state.

**Hard Safety Guardrails Enforced Automatically**

- Every tool in the table is read-only. For the Ops server you can enforce that with `allow_write: false`. The Garage server has no such
  switch, so there "only look" stays a request.
- `Restart=no`: after a safety stop, the service waits for a person.

**Real-World Outcome:** a missing DAC or a forgotten mute turns up on Friday, not in the middle of the job.

**Stays with you:** listening. A healthy report does not prove that sound comes out. If the recovery state is `waiting_for_dhcp`, wait: the
stack retries by itself. The cap stops the music after 240 minutes, so expect to press Play again on a long day.

### 10. Undo an experiment cleanly

**User Prompt**

> Save the sound as it is now and call it "before Saturday". Then take 3 dB off at 200 Hz on both mains so I can listen. If I don't like it, put
> everything back exactly.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `dsp_snapshot_save` with `name: "before Saturday"` | Garage | Saves the whole active DSP configuration | Stored data |
| 2 | `dsp_status` | Garage | The filters that are there now | Nothing |
| 3 | `dsp_eq_set` with `channel: "mains"` and `filters` | Garage | The experiment | DSP |
| 4 | `audio_ab_compare` with `action: "swap"` | Garage | Before and after. Swap again to go back | DSP |
| 5 | `dsp_revert` | Garage | Undo **one** step | DSP |
| 6 | `dsp_snapshot_list`, then `dsp_snapshot_restore` with the `id` | Garage | Undo everything, however many changes ago | DSP |

> **`dsp_eq_set` replaces the whole correction EQ of the channel.** To add a cut to a measured correction, the agent has to send the
> existing filters as well. That is what step 2 is for.

**Hard Safety Guardrails Enforced Automatically**

- A restore passes the same checks as any other change. It is refused if it would change the layout, outputs, polarity or a bi-amp tweeter
  high-pass.
- A snapshot name that exists is refused, so an experiment cannot overwrite your good state. At most 32 are kept.

**Real-World Outcome:** you can try things on Saturday and have Friday's sound back in one sentence.

**Stays with you:** pressing Play after each change. The two sounds are not matched in loudness, and the louder one tends to seem better. A
snapshot does not hold the volume. In legacy mode there are no snapshots; the Ops tool `dsp_restore_backup` restores a backup there.

### 11. Find out which speaker is on which output

**User Prompt**

> I re-plugged everything and lost track. Play a quiet tone on one speaker at a time and ask me which one I heard. Wait for my answer each
> time, then tell me what is swapped.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `dsp_status` and `hardware_inspect` | Garage | The active speaker roles and their outputs | Nothing |
| 2 | `playback_stop` | Garage | The test is refused while music plays | Stops the music |
| 3 | `speaker_identify` with one `speaker`, and `level_dbfs: -30` | Garage | Three short tones on one driver. Repeat for each role | **Audible** |

The Ops server has the same test as `dsp_identify_speaker`, in worker mode only.

| Speaker | Roles | Tone |
|---|---|---|
| Mains | `main_left`, `main_right` | 440 Hz |
| Subs | `sub_1`, `sub_2` | 60 Hz |
| Bi-amp | `low_left`, `low_right`, `high_left`, `high_right` | 800 Hz or the owner's tweeter floor, whichever is higher |

**Hard Safety Guardrails Enforced Automatically**

- The level is limited to -60 to -20 dBFS, with -30 as the default. The device worker picks the frequency; the agent cannot.
- The tone passes through the same crossover, protection and limiter as music. The test changes no configuration.

**Real-World Outcome:** a list of expected and heard speakers, and the cables to swap.

**Stays with you:** your ears and the cables. Turn the amplifiers down before the first tone, and off before you move a plug. The agent cannot
hear the answer, so do not let it guess.

### 12. Stop the music after the glue-up

**User Prompt**

> I'm doing a glue-up and my hands are full of epoxy. Stop the music in 90 minutes, and tell me how much time is left when I ask.

**Exact Verified MCP / CLI Tools Called**

| # | Tool | Server | What for | Changes |
|---|---|---|---|---|
| 1 | `playback_status` | Garage | Is it playing, and how much of the cap is left? | Nothing |
| 2 | `playback_sleep_timer_set` with `minutes: 90` | Garage | Stops playback **by itself** after that time | The timer |
| 3 | `playback_sleep_timer_get` | Garage | Time left, on request | Nothing |

`minutes: 0` cancels it. There are two timers, and the difference matters:

| Timer | Acts by itself | Survives a dashboard restart |
|---|---|---|
| `playback_sleep_timer_set` | **Yes** | No |
| `sleep_timer_set`, removed with `sleep_timer_cancel` | No. It needs `schedule_evaluate` with `apply: true` | Yes |

**Hard Safety Guardrails Enforced Automatically**

- A timer is at most 240 minutes and can only stop the music sooner. It cannot extend the playback cap.
- If a dashboard restart loses the timer, the device worker still stops at the cap.

**Real-World Outcome:** the music ends when the clamps are on, without a glue-covered phone.

**Stays with you:** using a real clock for anything that matters, such as the open time of the glue. A tool that needs your hearing needs the
music off before you switch it on: [hearing safety](guides/hearing-safety-and-noise-dose-guide.md).

## Write your own prompt

What helps in every recipe:

- **Say what you hear and where**, not which filter you want: "one note booms at the bench".
- **Give numbers from the data sheet** and say where they come from. If you do not know one, say so, and ask the agent not to make it up.
- **Ask for a snapshot first**, and for the way back in the answer.
- **Name the limits of the job:** "only look", "no sound", "cuts only". This guides the agent; the [guardrails](#guardrails-enforced-automatically)
  do the protecting.
- **If the agent names a tool that does not exist**, ask it to call `system_capabilities`, which lists what does.

If something sounds wrong, `playback_stop` stops all sound. If no agent answers, or you smell something burning, switch the amplifiers off.

## Share the workflow that worked, or failed

**Your workshop knows something that this page does not.** The recipes above were written for one project with one verified garage. A woodshop, a
band room or a cold barn has other problems, and the prompt you find for them can help the next person.

1. **Connect a client.** `garage-audio mcp-config` prints the entry ([connect your agent](#connect-your-agent-today)).
2. **Try one recipe** this weekend, starting with the [health check](#9-quick-health-check-before-a-weekend-project).
3. **Share it.** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with your prompt, the client and model, the tools it
   called, and what happened. **A prompt that failed is as useful as one that worked.**
4. **Add a recipe.** Send a pull request with a new prompt in the form used here, and check each tool name against the code.
   [CONTRIBUTING.md](../CONTRIBUTING.md) explains how. No audio hardware is needed for that.
5. **[Star the repository](https://github.com/blankenshipz/garage-audio)** if it is useful to you, so that other builders find it.

> **Redact before you post:** tokens, IP and MAC addresses, host and user names, serial numbers, also those of your DAC and microphone. Read
> transcripts and logs line by line. Report a security problem, or a way past a limit, [privately](../SECURITY.md#reporting-a-vulnerability) and
> not in an issue.

## Related pages

| Page | For |
|---|---|
| [Hardware compatibility and buyer's guide](HARDWARE_COMPATIBILITY.md) | What to buy, and what has been verified |
| [Set up your MCP client](guides/mcp-client-setup.md) | The Ops server, step by step for each client |
| [Connecting MCP clients](guides/mcp.md) | Every tool of every server, tokens and transports |
| [Connect an AI agent](guides/agent-integration.md) | How tools and limits fit together, with full walkthroughs |
| [Agent prompt library](guides/agent-prompt-library.md) | Seventeen more prompts, mostly read-only, for the Ops server |
| [What an agent can help you do](guides/agent-workflows.md) | More prompts for the Garage Audio MCP server |
| [Use-case cookbook](guides/use-cases.md) | Longer tasks with commands and example output |
| [Agent tools](agent-tools.md) and [Ops MCP](ops-mcp.md) | Limits, modes and switches in detail |
| [Safety invariants](guides/safety-invariants.md) | Every hard limit, and where the code enforces it |
| [Sound troubleshooting](guides/sound-troubleshooting.md) | Start from what you hear |
