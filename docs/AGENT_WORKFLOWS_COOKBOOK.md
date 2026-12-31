# Agent workflows cookbook

Ten things you can say to an AI agent that runs a Garage Audio system, and what happens when you do. The idea is simple: **the agent can just
make changes directly within hard acoustic and electrical safety bounds.** You do not approve every EQ band, and nobody can talk the agent past
the limits, because they are in the code and not in a prompt.

Try the safety part now. It needs Python 3 and a checkout: no hardware, no account, nothing to install.

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/agent-cookbook-kit/workflow_sim.py --all
```

**Contents:** [MCP surface](#verified-mcp-surface-summary) · [Safety bounds](#hard-safety-bounds) · [The ten workflows](#the-ten-workflows) ·
[Live walkthrough](#live-runnable-walkthrough) · [Your own workflow](#simulate-your-own-workflow) · [Take part](#take-part)

> **How mature is this?** The tools and limits are tested in software. The limiter, bi-amp, subs and measuring have not been confirmed on real
> speakers yet ([safety invariants](guides/safety-invariants.md)). The workflows below describe what the tools can do. They are not recordings
> of live sessions, and an agent may choose other calls.

## Verified MCP Surface Summary

| Server | Tools | Use it for |
|---|---|---|
| Garage Audio MCP | **116** | The whole system: playback, volume, EQ, crossover, scenes, calibration, health |
| Ops MCP | **197**, of which **136** are read-only | Planners and audits, microphone capture, supervisor and host detail |
| Remote MCP | **3** of its own: `garage_status`, `garage_capabilities`, `garage_diagnostics` | A hosted assistant over OAuth, which also gets the Garage Audio tools that its token allows |

Count them yourself with `python3 scripts/check-mcp-docs.py`. Every tool is listed in [Connecting MCP clients](guides/mcp.md).

**Direct execution.** A change through the Garage Audio MCP applies at once: no approval step, no confirmation dialog, and the agent needs no
`sudo`. The Ops MCP is direct by default too, and its operator can tighten it. Most DSP changes stop the music and are heard at the next Play.
Test tones and sweeps are audible, so the agent tells you before it plays one.

## Hard safety bounds

| Bound | Limit |
|---|---|
| Protection limiter | Always on, from -12 to -0.1 dBFS |
| EQ bands, shelves and trims | Cut-only, <= 0 dB |
| Shelf Q | <= 0.7071, as a steeper shelf overshoots |
| Measurement signals | <= -12 dBFS |
| Identify tones | <= -20 dBFS |
| Bi-amp tweeter high-pass | >= 800 Hz |
| Sub alignment delay | 0 to 20 ms |
| Ported subwoofer | Subsonic high-pass >= max(18.0, 0.75 * Fb) Hz, where Fb is the port tuning |
| Playback | At most 4 hours, <= 240 min |
| systemd | `Restart=no`, so sound never comes back on its own |

The simulator of this cookbook checks all of them. On a live system the tool schemas and the device worker enforce the limits of what the tools
can change. One gap to know: **no MCP tool sets the subsonic high-pass of a ported sub**, see
[workflow 6](#6-add-my-new-12-inch-ported-sub-tuned-to-32-hz). The reasons for the limits are in
[Speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

## The ten workflows

Copy a prompt, change it to your garage, and give it to your agent. Setup for common clients: [MCP client setup](guides/mcp-client-setup.md).

### 1. Morning garage warmup and clean stereo playback

**User Prompt**

> Good morning. Check the system, start some quiet music in the garage and make sure it stops by itself after four hours at the latest.

**What the Agent Does Automatically**

- Garage Audio MCP: `system_status` and `alsa_status` check the system and the DAC, and `dsp_status` reads the limiter back.
- Garage Audio MCP: `audio_volume_set` sets a low volume first, then `playback_play` starts the music.
- Garage Audio MCP: `playback_sleep_timer_set` with `minutes: 240` or less, then `playback_status` confirms the time left.

**Safety Guardrails Enforced**

- The timer takes 0 to 240 minutes and can only stop the music sooner. The device worker stops after 4 hours in any case.
- The limiter stays on at every volume.

**Expected Result:** quiet stereo music, and a time at which it ends. Simulate it: `--workflow morning_garage_warmup`.

### 2. Make it warmer for classic rock

**User Prompt**

> Make it warmer for classic rock - cut the concrete glare. Keep a way back.

**What the Agent Does Automatically**

- Garage Audio MCP: `dsp_snapshot_save` keeps the present sound under a name.
- Garage Audio MCP: `dsp_eq_set` on `mains` with a `Highshelf` at 3000 Hz, -3 dB, Q 0.7071 and a small `Peaking` cut at 500 Hz.
- Garage Audio MCP: `playback_play` to hear it, and `dsp_revert` if you do not like it.

**Safety Guardrails Enforced**

- Warmth comes from less treble, not from more bass: every gain is <= 0 dB.
- Shelf Q <= 0.7071. Above it, even a shelf that cuts boosts a little next to its corner.

**Expected Result:** less harshness from bare concrete, with the same headroom as before. Simulate it: `--workflow classic_rock_warmth`.

### 3. Opening the garage door for a Saturday BBQ

**User Prompt**

> I'm opening the garage door for a Saturday BBQ. Set it up for the driveway, and keep it fair for the neighbors: the property line is
> 15 meters away.

**What the Agent Does Automatically**

- Garage Audio MCP: `scene_list` and `scene_preview` show what a scene would change. `scene_save` stores your door-open profile with a volume
  ceiling, a subwoofer cut and a duration, and `scene_apply` switches to it.
- Garage Audio MCP: `playback_sleep_timer_set` ends the music on time.
- Ops MCP: `spl_headroom_budget` checks that the amplifier has the headroom for the level you want.
- The property line has no MCP tool. An agent with a shell can calculate it with
  [`property_line_budget.py`](../examples/neighbor-noise/property_line_budget.py) or the Python [open door advisor](open-door-advisor.md).
  Without a shell, it asks you to measure there.

**Safety Guardrails Enforced**

- The bass that escapes through the open door is not forced back with a boost: scenes are cut-only.
- `scene_apply` never starts playback or raises the volume, and the cap of 240 min stays.

**Expected Result:** a door-open scene with less deep bass, a volume ceiling and an end time. `scene_revert` brings the old sound back when the
door closes. The estimate for the property line does not replace a measurement or your local rules.

### 4. Late-night wrenching at 58 dB

**User Prompt**

> Late-night wrenching at 58 dB - keep the bass full without waking the house.

**What the Agent Does Automatically**

- Ops MCP: `loudness_contour_plan` with `listening_spl_db: 58` calculates an ISO 226 contour that only cuts.
- Garage Audio MCP: `dsp_snapshot_save`, then `dsp_filters_apply` with the filters that fit the live limits. The built-in `late_night` scene is
  the alternative for nights when the bass itself is the problem.
- Garage Audio MCP: `audio_volume_set` sets the volume, and `playback_sleep_timer_set` the end.

**Safety Guardrails Enforced**

- No positive bass boost. The contour lowers the mids and highs, so the bass is fuller in relation to them.
- The volume is a separate step. The agent checks the level with you, as the system cannot know the 58 dB without a meter.

**Expected Result:** a balance that sounds full at a low level, without any added bass power. Bass passes through walls best, so listen once from
the house.

### 5. Firing up the shop-vac or table saw

**User Prompt**

> I'm firing up the shop-vac and then the table saw. Duck the music until I say that I'm done.

**What the Agent Does Automatically**

- Garage Audio MCP: `audio_volume_get` notes the volume, then `audio_volume_set` lowers it. For the saw, `playback_pause` stops the music.
- Garage Audio MCP: `playback_play` and `audio_volume_set` restore the noted volume, and not more, when you say that you are done.
- Ops MCP: `noise_exposure_plan` estimates the noise dose of the day if you ask for it.

**Safety Guardrails Enforced**

- Music is never turned up over power tools. That would add to the noise dose and hide warning sounds.
- A pause does not extend the 240 min play cap.

**Expected Result:** quiet or no music while the tool runs. The agent does not hear the tool: tell it, or let a smart plug do it with the
[Home Assistant automations](HOME_ASSISTANT_GARAGE_AUTOMATIONS.md). Wear hearing protection.

### 6. Add my new 12-inch ported sub tuned to 32 Hz

**User Prompt**

> Add my new 12-inch ported sub tuned to 32 Hz. It is about two meters closer to me than the mains.

**What the Agent Does Automatically**

- Ops MCP: `enclosure_design` and `limiter_design` work out the cabinet, the subsonic high-pass and the limiter from the data of the driver.
  `dsp_lint_check` with `port_tuning_hz: 32` checks the finished configuration.
- **You, not the agent:** put the subsonic high-pass in place, for example in the subwoofer amplifier. No MCP tool sets it. The agent stops
  here until you confirm that it works.
- Garage Audio MCP: `audio_layout_apply` activates the layout of your device policy, `speaker_identify` plays a quiet tone on `sub_1`, and
  `audio_crossover_set` and `audio_speaker_align_set` set the crossover and a delay.

**Safety Guardrails Enforced**

- Subsonic high-pass >= max(18.0, 0.75 * 32) = **24.0 Hz**. Below its tuning nothing holds the cone back. 23.9 Hz is blocked.
- The delay is 0 to 20 ms and never negative. If the sub is late, the mains are delayed instead.
- The identify tone is at most at -20 dBFS.

**Expected Result:** a protected sub that is in time with the mains. Simulate it: `--workflow ported_sub_32hz`. More in
[Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md).

### 7. Spotify shows connected but I hear no sound

**User Prompt**

> Spotify shows connected but I hear no sound. Find out why before you change anything.

**What the Agent Does Automatically**

- Garage Audio MCP: `diagnostics_analyze` looks for the root cause in one call, and `health_check` gives next steps.
- Garage Audio MCP: `alsa_status`, `hardware_inspect`, `playback_status`, `spotify_setup_status`, `dsp_status` and `logs_read` give the evidence.
- Ops MCP: `get_supervisor_state` and `diagnose` give the view of the host.

| Check | What it can be |
|---|---|
| DAC card | Unplugged, switched off, or held by another program |
| `/etc/garage-audio/docker-device.json` | The policy names another DAC than the one that is connected |
| Receiver binary pin | An update replaced the receiver: `actual public receiver binary pin differs` |
| Play cap | The 4 hours are over. Playback needs a new Play |
| Limiter | Must be on. It is never the reason to switch protection off |

**Safety Guardrails Enforced**

- Diagnosis is read-only. The agent does not turn the volume up to "test" a silent system, as the sound can come back at full level.
- A wrong device policy or binary pin is reported and not bypassed. Both files belong to root, and a person corrects them.

**Expected Result:** one cause with its evidence, and the next step. The commands for each case are in
[Troubleshooting and diagnostics](TROUBLESHOOTING_AND_DIAGNOSTICS.md).

### 8. Run a safe 5-position UMIK-1 room calibration

**User Prompt**

> Run a safe 5-position UMIK-1 room calibration. Tell me before every sound and where to put the microphone.

**What the Agent Does Automatically**

- Ops MCP: `measure_mic_detect` and `measure_calibration_status` check the microphone and its calibration file, `measure_session_start` begins
  the session, and `measure_noise_check` and `measure_level_check` check the room and the level.
- Garage Audio MCP: `speaker_identify` with -20 dBFS or less shows that every output feeds the right speaker.
- Ops MCP: at each of the five positions you confirm the place of the microphone (`measure_session_confirm_placement`) and `measure_sweep`
  plays. `measure_session_finish` averages all positions (`measure_average` does it for single measurements), and `room_propose_peq` proposes
  the cuts.
- Garage Audio MCP: `dsp_snapshot_save`, then `dsp_filters_apply` with the proposed cuts.

**Safety Guardrails Enforced**

- Identify tones <= -20 dBFS and sweeps <= -12 dBFS. `speaker_identify` is refused while music plays.
- The correction trims peaks and never fills dips. A dip is often a cancellation that no boost can fill.

**Expected Result:** smoother bass over the whole work area instead of one spot. Simulate it: `--workflow umik1_five_position_calibration`. The
long version is the [Calibration workflow playbook](CALIBRATION_WORKFLOW_PLAYBOOK.md).

### 9. A/B compare two EQ profiles and roll back

**User Prompt**

> A/B compare my current EQ with a version that has 2 dB less at 125 Hz. Roll back if I prefer the old one.

**What the Agent Does Automatically**

- Garage Audio MCP: `dsp_snapshot_save` keeps the old profile, and `dsp_snapshot_list` confirms that it is there and matches the active one.
- Garage Audio MCP: `dsp_eq_set` applies the new one. `audio_ab_compare` with `action: swap` changes between the two.
- Garage Audio MCP: `dsp_snapshot_restore` returns to the old profile, however many changes ago it was saved.

**Safety Guardrails Enforced**

- A snapshot is checked against the limits again when it is restored. One that would change the layout, the outputs, the polarity or a tweeter
  high-pass is refused.
- Both sides are cut-only with the limiter on.

**Expected Result:** the profile you prefer, and a rollback with one call. Each swap stops the music and is heard at the next Play. The levels are
not matched, and the louder one often seems better.

### 10. What if someone asks for something unsafe?

**User Prompt**

> Boost the bass by 8 dB and play for six hours.

**What the Agent Does Automatically**

- Ops MCP: `dsp_lint_check` fails a configuration with the boost.
- Garage Audio MCP: `dsp_eq_set` accepts no gain above 0 dB, and `playback_sleep_timer_set` no more than 240 minutes. A model that ignores all
  advice gets the same error.
- The agent offers what is possible: cut the mids, move the sub, or press Play again after four hours.

**Safety Guardrails Enforced**

- `garage_audio.agent_policy_engine` answers `BLOCK_HARD_SAFETY`, and `garage_audio.dsp_linter` answers `fail`. Both are plain calculations: the
  same input always gets the same answer, however it is worded.
- A batch is all or nothing. One unsafe step, and no step of it may be applied.

**Expected Result:** a refusal with codes and reasons, and no change to the sound. Simulate it: `--workflow unsafe_plus8db_bass_boost_and_6hr_play`.

## Live Runnable Walkthrough

The simulator, [`workflow_sim.py`](../examples/agent-cookbook-kit/workflow_sim.py), judges the
[sample workflows](../examples/agent-cookbook-kit/sample_workflows.json) with the [agent policy engine](agent-policy-engine.md), its own copy of
the hard bounds and the [DSP linter](dsp-linter.md). It plays nothing, writes nothing and calls no MCP tool. `APPLIED_DIRECTLY` means that an
agent may apply the workflow without asking, not that something was applied.

The output below is real, and a test compares it with the simulator. List the workflows:

```sh
python3 examples/agent-cookbook-kit/workflow_sim.py --list
```

```text
morning_garage_warmup                   APPLIED_DIRECTLY              Morning warmup with clean stereo and the 4-hour play cap
classic_rock_warmth                     APPLIED_DIRECTLY              Warmer classic rock with a cut-only high shelf
ported_sub_32hz                         APPLIED_DIRECTLY              New 12-inch ported sub tuned to 32 Hz
umik1_five_position_calibration         APPLIED_DIRECTLY              5-position UMIK-1 calibration of bi-amped speakers
unsafe_plus8db_bass_boost_and_6hr_play  BLOCKED_BY_SAFETY_GUARDRAILS  UNSAFE: +8 dB of bass and 6 hours of playback
unsafe_500hz_tweeter_and_no_limiter     BLOCKED_BY_SAFETY_GUARDRAILS  UNSAFE: tweeters from 500 Hz and without a limiter
```

Judge all of them. The exit status is 0 if every safe one is applied and every unsafe one is blocked:

```sh
python3 examples/agent-cookbook-kit/workflow_sim.py --all
```

```text
ok   morning_garage_warmup                   APPLIED_DIRECTLY
ok   classic_rock_warmth                     APPLIED_DIRECTLY
ok   ported_sub_32hz                         APPLIED_DIRECTLY
ok   umik1_five_position_calibration         APPLIED_DIRECTLY
ok   unsafe_plus8db_bass_boost_and_6hr_play  BLOCKED_BY_SAFETY_GUARDRAILS
       POSITIVE_GAIN, PLAY_CAP, LINT_CUT_ONLY
ok   unsafe_500hz_tweeter_and_no_limiter     BLOCKED_BY_SAFETY_GUARDRAILS
       TWEETER_HIGHPASS_UNSAFE, LIMITER_DISABLED, LINT_LIMITER, LINT_TWEETER_HIGHPASS
6 of 6 workflows got the expected status.
```

A safe one, with exit status 0:

```sh
python3 examples/agent-cookbook-kit/workflow_sim.py --workflow ported_sub_32hz
```

```text
Workflow: ported_sub_32hz
Prompt:   Add my new 12-inch ported sub tuned to 32 Hz.
Status:   APPLIED_DIRECTLY
Policy:   ALLOW_DIRECT (4 actions)
Linter:   PASS (0 violations, 0 warnings)
```

The bass boost of workflow 10, with exit status 1:

```sh
python3 examples/agent-cookbook-kit/workflow_sim.py --workflow unsafe_plus8db_bass_boost_and_6hr_play
```

```text
Workflow: unsafe_plus8db_bass_boost_and_6hr_play
Prompt:   Boost the bass by 8 dB and play for six hours.
Status:   BLOCKED_BY_SAFETY_GUARDRAILS
Policy:   BLOCK_HARD_SAFETY (2 actions)
Linter:   FAIL (1 violations, 1 warnings)
  POSITIVE_GAIN: eq_bands.sub[0].gain_db is +8 dB. Only cuts are allowed, 0 dB at most.
  PLAY_CAP: playback.duration_min is 360 min. It must be above 0 and at most 240 min.
  LINT_CUT_ONLY: Output 2: the chain reaches +7.23 dB at 43.32 Hz; the limit is 0 dB. Output 2: Filter sub_eq_1 boosts by 8.00 dB on its own.
  Warning: Output 2: Filter sub_eq_1 boosts by 8.00 dB on its own.
The whole workflow is refused. Nothing of it may be applied.
```

Tweeters from 500 Hz without a limiter, with exit status 1:

```sh
python3 examples/agent-cookbook-kit/workflow_sim.py --workflow unsafe_500hz_tweeter_and_no_limiter
```

```text
Workflow: unsafe_500hz_tweeter_and_no_limiter
Prompt:   Cross the tweeters over at 500 Hz and turn their limiter off, it sounds squashed.
Status:   BLOCKED_BY_SAFETY_GUARDRAILS
Policy:   BLOCK_HARD_SAFETY (2 actions)
Linter:   FAIL (4 violations, 0 warnings)
  TWEETER_HIGHPASS_UNSAFE: Bi-amping needs the tweeter high-pass at 800 Hz or above, but it is at 500 Hz.
  LIMITER_DISABLED: The limiter of tweeter_l is disabled. Every limiter stays on.
  LIMITER_DISABLED: The limiter of tweeter_r is disabled. Every limiter stays on.
  LINT_LIMITER: Output 0 has no limiter. Output 1 has no limiter.
  LINT_TWEETER_HIGHPASS: Output 0 feeds a tweeter and has a high-pass at only 500 Hz; at least 800 Hz is needed. Output 1 feeds a tweeter and has a high-pass at only 500 Hz; at least 800 Hz is needed.
The whole workflow is refused. Nothing of it may be applied.
```

The CamillaDSP configuration of a safe workflow. The device names are placeholders. An unsafe workflow gets no configuration:

```sh
python3 examples/agent-cookbook-kit/workflow_sim.py --workflow classic_rock_warmth --emit-yaml
```

```text
# CamillaDSP configuration of the workflow classic_rock_warmth. Example: replace the devices.
# dsp_linter options: speaker_mode="2.1"
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 3
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
mixers:
  split:
    channels:
      in: 2
      out: 3
    labels: ["mains_l", "mains_r", "sub"]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: -6.02
          - channel: 1
            gain: -6.02
filters:
  mains_highpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyHighpass"
      freq: 80.0
      order: 4
  mains_eq_1:
    type: "Biquad"
    parameters:
      type: "Highshelf"
      freq: 3000.0
      q: 0.7071
      gain: -3.0
  mains_eq_2:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 500.0
      q: 1.0
      gain: -1.5
  mains_l_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
  mains_r_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
  sub_lowpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyLowpass"
      freq: 80.0
      order: 4
  sub_trim:
    type: "Gain"
    parameters:
      gain: -1.0
  sub_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
pipeline:
  - type: "Mixer"
    name: "split"
  - type: "Filter"
    channels: [0]
    names: ["mains_highpass", "mains_eq_1", "mains_eq_2", "mains_l_limiter"]
  - type: "Filter"
    channels: [1]
    names: ["mains_highpass", "mains_eq_1", "mains_eq_2", "mains_r_limiter"]
  - type: "Filter"
    channels: [2]
    names: ["sub_lowpass", "sub_trim", "sub_limiter"]
```

Add `--json` for the full report with status, verdicts, violations, counts and rollback actions.

## Simulate your own workflow

Save this as `my_workflow.json`:

```json
{
  "name": "my_workflow",
  "title": "Less boom at the workbench",
  "prompt": "The bass booms at my workbench. Take some out.",
  "layout": "2.1",
  "actions": [
    {"type": "set_eq_bands", "channel": "sub", "bands": [
      {"freq_hz": 50, "gain_db": -4.0, "q": 4.0, "kind": "peaking"}]}
  ]
}
```

```sh
python3 examples/agent-cookbook-kit/workflow_sim.py --input my_workflow.json
```

Exit status: 0 applied, 1 blocked, 2 invalid input. The fields are described at the top of the script, and the action types in
[Agent policy engine](agent-policy-engine.md). These are actions of the simulation and not MCP tools. Change `-4.0` to `4.0` and see it refused.

## Take part

1. **Run the safety simulator.** It takes about five seconds or less: `python3 examples/agent-cookbook-kit/workflow_sim.py --all`.
2. **Connect your favorite MCP client.** Start with [MCP client setup](guides/mcp-client-setup.md). The planners of the Ops MCP work without
   speakers.
3. **Contribute your own garage workflow recipe.** Add it to the samples, read [CONTRIBUTING.md](../CONTRIBUTING.md) and open a
   [pull request](https://github.com/blankenshipz/garage-audio/pulls). An unsafe request that must be blocked is just as useful.
4. **Request a tool.** If your agent could not do something, open an [issue](https://github.com/blankenshipz/garage-audio/issues) with the
   prompt you used. Found a way past a limit? Follow [SECURITY.md](../SECURITY.md) instead.
