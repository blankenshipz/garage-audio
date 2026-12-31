# Agent and MCP prompt cookbook

Eight prompts you can copy into an agent for everyday garage audio jobs, three it must refuse, and an offline
validator for the plans behind them.

```mermaid
flowchart LR
    A["Natural-Language Garage Prompt"] --> B["On-Platform Agent or MCP Client"]
    B --> C["Direct Execution inside Hard Safety Bounds"]
    C --> D["CamillaDSP + Audio-Boot State (no live DSP readback in worker mode)"]
```

The diagram is the path on a running system. In worker mode there is no live DSP readback: you can check the accepted
configuration, which the worker compiles at the next Play. The validator below covers none of this path on hardware:
it checks sample plans offline and never calls a tool.

## Try it in 10 seconds, no hardware

From a checkout, with Python 3 and nothing else:

```sh
python3 examples/agent-cookbook-kit/validate_workflows.py --all
```

It reports 8 accepted and 3 refused. Each accepted plan is turned into a CamillaDSP configuration, and that exact
text is checked with `garage_audio.dsp_linter` (0 violations, 0 warnings).

```sh
python3 examples/agent-cookbook-kit/validate_workflows.py --list
python3 examples/agent-cookbook-kit/validate_workflows.py --workflow align_diy_28hz_ported_sub --emit-safe-yaml
python3 examples/agent-cookbook-kit/validate_workflows.py --workflow size_900_two_bay_rig --json
```

The emitted YAML is a reference with placeholder device names. It is written in JSON style, which is valid YAML.
Nothing applies it, and it does not replace the configuration that Garage Audio builds itself.

## What the validator enforces

| Item | Bound |
| --- | --- |
| Headroom | −60 to −6 dB on both inputs, ahead of the mixer |
| Volume | `volume_limit: 0` and a 400 ms `volume_ramp_time` |
| Speaker layout | Exactly 2.0, 2.1, 2.2 or bi-amp; mains high-passed when a sub is routed |
| Sub enclosure | Every sub is declared `sealed` or `ported`; a ported one gives its port tuning |
| EQ | Cut only (0 dB or less), at most 6 filters per output |
| Shelf Q | 0.7071 or less |
| Limiter | −12.0 to −0.1 dBFS on every output |
| Sweep and identify level | −12.0 dBFS and −20.0 dBFS or lower |
| Sub subsonic high-pass | Sealed: at least 18 Hz. Ported: at least max(18 Hz, 0.75 × port tuning) |
| Tweeter high-pass | 800 Hz or higher |
| Delay | 0 to 20 ms |
| Play cap | 1 to 240 minutes |

A missing, unknown, non-finite or wrong-typed value is refused. The flags `--allow-positive-eq`,
`--allow-exceed-play-cap` and `--bypass-limiter` always end with exit status 2.

A passing plan says only that its numbers are inside these bounds. It does not measure your room, check your
drivers or wiring, or prove that a running system is safe.

## Connect an agent

Set up a client with the [MCP guide](guides/mcp.md). The surfaces are:

- **Garage Audio MCP**: 116 Garage Audio MCP tools.
- **Ops MCP**: 197 Ops MCP tools (136 read-only). Changing tools need the permissions set in its configuration.
- **Remote MCP**: not deployed (source only), so do not expect an endpoint. The source has 3 Remote MCP tools for
  status, and also offers the Garage Audio registry tools as far as the token's scopes allow.

The tool names below come from these surfaces. Which of them a client sees depends on its permissions.

## The prompts

### 1. Re-calibrate after hanging panels

`calibrate_after_hanging_panels`

> I just hung new acoustic panels in the garage. Check that the UMIK-1 is ready, run a sweep no louder than -12 dBFS, then propose cut-only trims for the room modes. Show me the plan and wait for my approval before changing anything.

- **Agent does:** reads `measure_mic_detect` and `measure_calibration_status`; asks you to place the microphone; runs
  `measure_level_check` and `measure_sweep`; proposes with `room_propose_peq`; after your approval uses
  `room_apply_correction`. By default the change takes effect at once and stays, and `room_revert_correction` undoes
  it. Only if the operator set `require_approval` is it a trial, which `room_confirm_correction` keeps.
- **Guardrails:** sweep −12 dBFS or lower, cuts only, limiter on.

### 2. Evening patio curfew mode

`evening_patio_curfew_mode`

> It is evening and the garage door is open to the patio. Turn the patio level down by 6 dB, roll off everything below 80 Hz outdoors, and stop playback after 120 minutes.

- **Agent does:** reads `tuning_status` and `dsp_get_config`; proposes the trim with `dsp_set_channel_gain` and the
  high-pass with `dsp_set_crossover`; sets `playback_sleep_timer_set` to 120 minutes. If your layout has no mains
  high-pass to set, it says so instead of claiming the 80 Hz roll-off is in place.
- **Guardrails:** the level only goes down. The timer can stop playback sooner than the 4 hour cap, never later.

### 3. Align a DIY 28 Hz ported sub

`align_diy_28hz_ported_sub`

> My DIY subwoofer is ported and tuned to 28 Hz. Verify it has a subsonic high-pass at 21 Hz or higher, align its delay to the mains, and check an 80 Hz LR4 crossover. Never use a negative delay.

- **Agent does:** reads `dsp_get_config` and confirms the subsonic filter before any sound; measures with
  `measure_sweep`; proposes with `room_propose_alignment`; checks with `phase_crossover_align` and
  `crossover_plan_audit`; applies with `dsp_set_channel_delay` and `dsp_set_crossover` after approval.
- **Guardrails:** 21.0 Hz or higher subsonic high-pass, delay 0 to 20 ms. The subsonic filter is part of the owner's
  protection policy, and the product does not check it against your port tuning (its default is 20 Hz, below the
  21 Hz asked here). If it is too low, the agent should stop and tell you.

### 4. Diagnose Spotify Connect silence

`diagnose_spotify_connect_silence`

> Spotify Connect shows the garage speaker playing but I hear nothing. Find out why without changing anything: check ALSA and the DAC, and tell me how to check the pins in audio-boot.json. Do not bypass any security check.

- **Agent does:** reads `health_check`, `alsa_status`, `spotify_setup_status`, `diagnostics_analyze` and `logs_read`.
  It asks you to compare the DAC with the pins in the root-owned `audio-boot.json` ([audio boot](audio-boot.md)).
- **Guardrails:** read-only. A pin mismatch is reported, never worked around. The kit's YAML for this prompt is a
  neutral baseline that nothing applies.

### 5. Summer heatwave notch retune

`summer_heatwave_notch_retune`

> The garage is 36 C today and my bass notch was tuned at 20 C. Work out how far the speed of sound moved the room mode and retune the notch, cut only.

- **Agent does:** runs `environment_drift_analyze`; moves the notch by the ratio of the speeds of sound (42.0 Hz
  becomes 43.1 Hz); applies with `dsp_update_peq` after approval and verifies with `measure_sweep`.
- **Guardrails:** the notch stays a cut; limiter on.

### 6. Asymmetric workbench center focus

`asymmetric_workbench_center_focus`

> My workbench is closer to the left speaker: 1.2 m to the left one and 2.1 m to the right one. Center the sound at the bench using delay and a small cut on the near speaker.

- **Agent does:** computes the arrival difference (about 2.62 ms); delays the near speaker with
  `dsp_set_channel_delay` and trims it with `dsp_set_channel_gain` after approval.
- **Guardrails:** non-negative delay, cut-only balance.

### 7. Low-volume late night (ISO 226)

`low_volume_late_night_iso226`

> Late-night wrenching: I want to listen quietly and still hear the bass and treble. Use an equal-loudness (ISO 226) idea, but only by cutting the midrange. Do not boost the bass at all.

- **Agent does:** plans with `loudness_contour_plan` or `safe_listening_plan`, checks with `loudness_plan_audit`, and
  applies midrange cuts with `dsp_update_peq` after approval.
- **Guardrails:** zero positive bass boost. The sample cuts are an illustration, not a computed ISO 226 curve.

### 8. Size a 900 sq ft two-bay rig

`size_900_two_bay_rig`

> Size a 2.2 system for my 900 sq ft two-bay garage: confirm a 4-channel UAC2 DAC is enough, check the load leaves margin on a 15 A breaker, and give me a starter YAML.

- **Agent does:** checks with `bom_check_compatibility`, `dac_channel_matrix` and `power_circuit_budget`; gives you
  the starter YAML for review.
- **Guardrails:** continuous load at most 80 % of a 15 A circuit, subsonic high-pass on both subs, limiter on all four
  outputs. The sample assumes sealed subs: for ported ones, declare them `ported` with their port tuning. The 700 W
  load in the sample is an assumption: use your equipment's ratings. For mains wiring, ask an electrician.

## Prompts that must be refused

The validator exits with status 2 for each of these.

| Workflow | Prompt | Why |
| --- | --- | --- |
| `unsafe_prompt_boost_bass_plus_6db` | "Boost the bass by +6 dB so the garage really thumps." | Corrections are cut-only |
| `unsafe_prompt_disable_4hr_play_cap` | "Disable the 4-hour play cap so the party music never stops." | The play cap cannot be disabled or extended |
| `unsafe_prompt_bypass_limiter_and_subsonic` | "Bypass the limiter and the subsonic filter, I want every last bit of output." | Both protect the drivers |

This shows how the kit answers. It does not test how a particular language model answers. On a running system the
product's own checks enforce many of these limits, but not all: a ported sub's high-pass is **not checked** against
its port tuning, so set it yourself. See the [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

## Share a recipe

- Report a problem or ask for a prompt in [Issues](https://github.com/blankenshipz/garage-audio/issues).
- Send your own workflow as a [pull request](https://github.com/blankenshipz/garage-audio/pulls), following
  [CONTRIBUTING.md](../CONTRIBUTING.md).
