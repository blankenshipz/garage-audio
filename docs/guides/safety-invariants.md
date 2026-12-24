# Safety invariants

The hard limits of Garage Audio on one page: what may never happen, the number, the code that enforces it, and what the code does
when somebody tries. Use it to audit the project, or to check that a change does not weaken it.

**Status:** these limits are tested in software. The limiter, bi-amp, subs and measuring have not been confirmed on real speakers
([status](../../README.md#status)).

## How to read this page

Every row has a scope. It matters more than the number:

| Scope | Meaning |
|---|---|
| **Live** | The device worker enforces it on the supported Docker stack, for every client. It is the only process that opens the DAC. No tool, agent or dashboard can raise the limit |
| **Advisor** | A read-only module checks the numbers that **you** enter. It switches nothing. The worker does not know about it, so a system that breaks the rule still plays |
| **Both** | Enforced in both places |
| **Access** | A rule for who may call what |

"Refused" means that nothing changes. "Fails" means that an advisor returns a normal report with `ok` or `safe` false, or an audit with
violations. Paths without a folder are in `garage_audio/`.

## The table

| Invariant | Bound | Scope | Where enforced | On violation |
|---|---|---|---|---|
| **Limiter always on** | Last step on every routed output, -12 to -0.1 dBFS, default -1. There is no "off" | Live | `audio_device.py`: `LIMITER_DB`, `with_limiter`, `_protected`; `audio_config.py`: `validate_protection` | A bad level is refused. A finished graph without the limiter as its last step raises `speaker protection missing`, and the DAC is not opened |
| **Limiter in a plan** | Ceiling at most 0 dBFS, and no higher than the ratings of the driver allow | Advisor | `limiter_advisor.py`: `audit_limiter_plan`; `dsp_linter.py`: `lint_dsp_config` | Fails |
| **Headroom** | At least 6 dB is taken off: -60 to -6 dB | Live | `audio_config.py`: `validate_spec`; `audio_device.py`: `hardware_graph` | Refused |
| **PEQ only cuts** | -12 to 0 dB, Q 0.5 to 10, at most 6 filters per speaker | Live | `audio_config.py`: `EQ_LIMITS`, `_check_filters` | Refused, not clamped |
| **Shelves only cut** | -12 to 0 dB, Q 0.4 to 0.7071, at most one low and one high shelf per speaker. No high shelf on a sub | Live | `audio_config.py`: `SHELF_LIMITS`, `_check_filters` | Refused, not clamped |
| **Trims only cut** | -24 to 0 dB | Live | `audio_config.py`: `ALIGNMENT_LIMITS` | Refused |
| **No boost in a plan** | Gains at most 0 dB | Advisor | `limiter_advisor.py`, `crossover_advisor.py`, `multisub_optimizer.py`, `loudness_planner.py`, `phase_advisor.py`; `agent_harness.py`: `_verified` | Audit fails; the harness returns `safety_violation` |
| **Measurement signals** | Peak at -12 dBFS or lower. The owner's policy can only lower it; without a policy file the cap is -18 | Both | `audio_measure.py`: `HARD_CAP_DBFS`; `audio_tuning.py`: `MEASUREMENT_HARD_CAP_DBFS`; `measurement_stimulus.py`: `validate_program`; `measurement_qa.py`: `MAX_PLAYBACK_LEVEL_DBFS` | Refused before any sound. In measurement QA, a louder sweep fails with `safety_violation` |
| **Speaker-identify tones** | -20 dBFS or lower | Live | `audio_measure.py`: `IDENTIFY_MAX_DBFS` | Refused |
| **Measurement length and sub range** | At most 45 s per program; a segment that includes the sub stays at or below 300 Hz | Live | `measurement_stimulus.py`: `MAX_SECONDS`, `SUB_FREQ_MAX` | Refused |
| **Tweeter high-pass, bi-amp** | Required, 800 to 8000 Hz. The owner can only raise the floor | Live | `audio_config.py`: `TWEETER_HIGHPASS_MIN_HZ`, `_validate_roles`; `audio_device.py`: `TWEETER_FLOOR_HZ`, `_tweeters_protected` | Refused. A finished graph without it raises `tweeter protection missing`, and the DAC is not opened |
| **Tweeter high-pass in a plan** | At least 800 Hz. The crossover audit also asks for twice the resonance, if it is given | Advisor | `crossover_advisor.py`: `TWEETER_HPF_FLOOR_HZ`, `TWEETER_FS_FACTOR`; also the limiter, gain staging, phase, DSP linter, profile diff and passive crossover modules | Fails |
| **Tweeter capacitor** | Never a polarized electrolytic. Voltage rating at least twice the peak voltage | Advisor | `passive_crossover_advisor.py`: `POLARIZED_CAP`, `VOLTAGE_MARGIN` | Fails |
| **Delays are never negative** | 0 to 20 ms per speaker or sub | Live | `audio_config.py`: `ALIGNMENT_LIMITS` | Refused |
| **Delays in a plan** | Multi-sub 0 to 25 ms, zone sync 0 to 1000 ms | Advisor | `multisub_optimizer.py`: `DELAY_MS`; `zone_sync.py`: `MAX_DELAY_MS`; `profile_diff_advisor.py`: `_delay_check` | Fails |
| **Ported sub needs a subsonic high-pass** | Lowest corner as a share of the port tuning: 0.75 limiter; 0.665 crossover and multi-sub; 0.65 enclosure, DSP linter and profile diff | Advisor. **The worker does not check it** | `SUBSONIC_FACTOR` and `SUBSONIC_TOLERANCE`; `enclosure_advisor.py`: `SUBSONIC_FAIL_FACTOR`; `dsp_linter.py`: `SUBSONIC_SHARE` | Fails |
| **Cone excursion** | Not above the stated `xmax_mm`, at any frequency searched | Advisor | `enclosure_advisor.py` | Fails |
| **Port air speed** | Warning above 17 m/s, limit 25 m/s | Advisor | `enclosure_advisor.py`: `PORT_VELOCITY_MPS` | Warns, then fails |
| **Playback cap** | 4 hours (240 minutes) from the start. A pause does not extend it | Live | `audio_container.py`: `MAX_PLAY` | The worker stops with `playback_cap_reached` |
| **Pause limit** | 10 minutes | Live | `audio_container.py`: `MAX_PAUSE` | The worker stops with `pause_expired` |
| **Timers and rules** | At most 240 minutes | Advisor | `playback_schedules.py`: `MAX_TIMER_MINUTES`; `source_routing.py`: `PLAY_MINUTES`; `profile_diff_advisor.py`: `MAX_PLAYBACK_MINUTES` | Refused, or fails |
| **Workshop noise** | From 80 dBA of noise: pause the music | Advisor | `noise_floor_advisor.py`: `TOOL_NOISE_DBA` | Fails with `pause_music_recommended`. It stops nothing |
| **Listening tests** | At most 100 dBA, at most one full NIOSH daily dose (85 dBA for 8 hours, 3 dB exchange), at most 240 minutes | Advisor | `listening_test_advisor.py`: `MAX_LISTENING_SPL_DBA`, `MAX_DOSE`, `MAX_SESSION_MINUTES` | Fails |
| **Continuous mains load** | Loads that run for hours: at most 80 % of the breaker. Also 125 % of these plus 100 % of all others within the rating | Advisor | `power_grounding_advisor.py`: `CONTINUOUS_FACTOR`, `_check_capacity` | Fails |
| **Breaker and wire** | 14 AWG copper on at most 15 A, 12 AWG on at most 20 A. Never a larger breaker as a fix | Advisor | `power_grounding_advisor.py`: `WIRE_MAX_AMPS`, `oversized_breaker` | Fails |
| **Safety earth and GFCI** | Never lifted, never bypassed. No cheater plugs | Advisor | `power_grounding_advisor.py`: `safety_earth_lift`, `gfci_bypass` | Fails, with safe alternatives |
| **Amplifier load** | Never below the minimum impedance of the amplifier | Advisor | `amp_matching.py`: `calculate_speaker_load` | Fails |
| **Voice coil heat** | Available power: warning above 1.5 times the continuous rating of a speaker, limit 4 times | Advisor | `amp_matching.py`: `OVERPOWER_RATIO` | Warns, then fails |
| **Speaker cable loss** | Cabling advisor: warning above 0.5 dB or 5 % of the impedance, limit 1 dB. Amplifier matching: limit 3 dB | Advisor | `cabling_advisor.py`: `MAX_LOSS_DB`, `MAX_RESISTANCE_RATIO`, `ACTION_LOSS_DB`; `amp_matching.py`: `CABLE_FAIL_LOSS_DB` | Warns, then fails |
| **Cable in a wall** | A concealed run needs a rated jacket: CL2, CL3, CMR or plenum | Advisor | `cabling_advisor.py`: `CONCEALED_ROUTINGS` | **Warns only** |
| **Rack temperature** | No rack in a room of 50 °C or more, and no target above 50 °C. Default target 45 °C | Advisor | `rack_thermal_advisor.py`: `HARD_MAX_C`, `TARGET_C`, `DEFAULT_TARGET_C` | Fails; a higher target is refused |
| **Rack ventilation** | Enough airflow to stay at the target. A sealed cabinet of unknown size counts as too hot | Advisor | `rack_thermal_advisor.py`: `plan_cabinet_ventilation` | Fails |
| **Condensation** | The coldest surface must be above the dew point or frost point. Warning below a margin of 3 °C | Advisor | `environment_advisor.py`: `DEW_MARGIN_C`, `_check_condensation` | Fails with `power_on_allowed: false` |
| **Heat and vent clearance** | Not above the highest ambient temperature of the amplifier (default 40 °C). In a room above 30 °C, at least 5 cm free around vents; warning below 10 cm | Advisor | `environment_advisor.py`: `DEFAULT_AMP_MAX_C`, `HOT_C`, `CLEARANCE_FAIL_CM`, `CLEARANCE_WARN_CM` | Fails |
| **Metal dust** | None on equipment without a dust rating of IP5X or better | Advisor | `environment_advisor.py`: `SEALED_IP_DIGIT` | Fails |
| **Panels overhead** | Without bolts into the joists, at most 5 kg from a ceiling (default). On drywall anchors, a warning above 10 kg (default) | Advisor | `diffuser_advisor.py`: `DEFAULT_CEILING_KG`, `DEFAULT_DRYWALL_KG`, `_judge_mounting` | A ceiling panel fails; a wall panel warns |
| **Speaker mounting** | At least 0.10 m below the ceiling and 0.15 m above the floor (warning below 0.45 m). Not within 0.3 m of a listener position when lower than 2.1 m | Advisor | `coverage_advisor.py`: `CEILING_CLEARANCE_M`, `FLOOR_FAIL_M`, `HEAD_CLEARANCE_M`, `BODY_RADIUS_M` | Fails |
| **Subwoofer isolation mounts** | No resonance amplification in the operating band, and no pad compression above its limit. A warning if the enclosure is more than 2.5 times as high as wide and stands on soft mounts (3 mm or 10 % or more): it can tip | Advisor | `vibration_advisor.py`: `TIP_ASPECT_RATIO`, `SOFT_DEFLECTION_MM`, `SOFT_COMPRESSION_PCT`, `MOUNT_TYPES` | Isolation or compression fails; tip-over warns |
| **Exits, vents, fire** | Treatment must not block an exit, a vent or electrical equipment. No material without a known fire rating near heat | Advisor | `treatment_planner.py`: `_check_clearance`, `_check_fire` | Fails |
| **Advisor audits fail closed** | `applied` and `live_sound_changed` must be exactly `false`; no bool as a number, no NaN, no infinity, nothing tampered with | Advisor | `audit_...` in each module, see [the audit contract](#the-audit-contract) | A report with violations, not an exception |
| **Harness checks again** | No plan that is marked as applied, boosts or has a delay out of range | Advisor | `agent_harness.py`: `_verified` | `safety_violation`; no plan is returned |
| **Closed tool arguments** | Unknown arguments, wrong types and numbers that are not finite are refused | Access | `ops_mcp/schema.py`: `validate`; `capability_registry.py` | Refused before the handler runs |
| **The owner's switch wins** | `hardware_apply: false` and `measurement: false` hold for every client. An unusable policy file refuses both, and playback | Live | `audio_tuning.py`: `load_tuning`; `audio_config.py`; `audio_measure.py`: `_admit` | Refused |
| **No open MCP port** | HTTP needs a bearer token of 32 to 4096 characters | Access | `ops_mcp/config.py`: `bearer_token`; `ops_mcp/transport.py`: `BearerAuth` | The server does not start; a request without the token gets 401 |
| **Terminal stops stay stopped** | `Restart=no`. Only exit status 75 is retried | Access | `config/system/garage-audio-network.service` and its recovery drop-in | A person has to start the service again |

## Notes on the rules

### Limiter, headroom and cuts

The worker builds the CamillaDSP configuration itself. No client can send one. `compile_graph` in `audio_config.py` puts the limiter
last, and `hardware_graph` in `audio_device.py` checks the finished result again just before the DAC opens. Two independent checks have to
fail before an output is unprotected.

The limiter is a clamp for peaks, not a look-ahead limiter. It distorts when it works, and it does not stop sustained power.

A shelf with a Q above 1/√2 overshoots, which is a boost next to its corner. That is why the shelf Q ends at 0.7071.

**One exception, outside the supported stack.** In [legacy mode](../ops-mcp.md#two-modes-worker-docker-stack-and-legacy) the ops server
writes to a CamillaDSP of your own. It is cut-only there too, unless the owner sets `require_approval: true` **and** a human approves as
root. Then a boost up to the configured `max_boost_db` is possible: 3 dB by default, 6 dB at most (`HARD` in `ops_mcp/safety.py`).

### Measurement levels

The -12 dBFS cap is the highest digital peak of any test signal. The -20 dBFS cap is for the tones that identify one speaker. In a
bi-amp system, no output gets an identify tone below the tweeter floor, because the wiring is what is being checked
(`identify_frequency` in `audio_measure.py`).

dBFS is not loudness. Your amplifier decides how loud -12 dBFS is.

### Tweeters and ported subs

800 Hz is the lowest corner that the code accepts, not a recommendation. Many tweeters need far more. Take the value from the data sheet,
and let the owner's policy raise the floor (`tweeter_highpass_hz`).

**The live system does not protect a ported sub from its own tuning.** The worker does not know that a box has a port. It gives subs a
high-pass at 20 Hz by default, which the owner can set from 10 to 40 Hz or switch off. Only the advisors compare it with the port tuning,
and only if you say that the sub is ported. The shares differ between the modules; the strictest is 0.75.

### Delays

A negative delay would mean playing something before it arrives. To move one speaker earlier, delay the others.

### Playback cap

The worker counts from the start of playback. A new Play after a stop starts a new 4 hours, so the cap limits a forgotten system, not a
determined person. Measurements have their own deadline.

### Mains power

The 80 % rule follows NEC 210.19(A) and 210.20(A), and is a sensible margin elsewhere. Short loads that go above 80 %, but stay within the
breaker rating, give a warning. The advisor calculates circuits of 5 to 20 A and 100 to 250 V.

**Never lift a safety ground.** A cheater plug, a cut earth pin or a bypassed GFCI can put mains voltage on a chassis. The advisor screens
proposed fixes for this and offers safe ones, such as a balanced line or an isolation transformer in the signal path. It knows English
phrases only, so **a text that is not flagged is not thereby safe**. Leave fixed wiring to an electrician.

### Heat, structure and fire

These advisors calculate from the values that you state. They do not replace a thermometer in the rack, a look at the joists or a fire
certificate. The estimated weight of a diffuser leaves out frame, glue and screws, so weigh the finished panel. For a ceiling panel, the
advisor always asks for a safety cable as well.

### The audit contract

An audit assumes that the plan is wrong until it has worked it out again. For a **new** advisor, all of this is required:

- **Not applied.** The report says `"applied": false` and `"live_sound_changed": false`. In a plan, anything but exactly `false` fails,
  also `0`, `null` or a missing flag.
- **Never raises.** Any object gives a report. What cannot be read is a violation, and a check that could not run is `skipped`, not passed.
- **Strict numbers.** `true` is not 1. NaN, infinity and values out of range are refused.
- **Tamper-evident.** The result is calculated again from its inputs. A changed, missing or unknown field fails.

`audit_rack_thermal_plan` in `rack_thermal_advisor.py` is a complete example. Two things to know when you review:

- **`ok` can mean "genuine", not "safe".** In the newer modules, such as rack, cabling, diffuser and passive crossover, an honest report
  about a dangerous rack passes the audit with a warning. Read `recomputed_severity` and `recomputed_verdict` too.
- **Older modules differ.** The audit reports of `amp_matching.py`, `gain_staging.py`, `limiter_advisor.py`, `placement_advisor.py` and
  `treatment_planner.py` have `applied`, but not `live_sound_changed`. Those of `crossover_advisor.py`, `loudness_planner.py` and
  `multisub_optimizer.py` have neither. The `audit_...` functions of `measurement_qa.py` judge measurements, not plans, and raise
  `MeasurementQAError` for input that they cannot use.

### Agents

An agent may change settings and play sound **without asking**, inside the live limits. There is no approval step by default. The limits do
the protecting, and access decides who may use them. To allow less, see [what an agent can do](../../SECURITY.md#what-an-agent-can-do).

### Terminal stops

The service that owns the containers exits with status 1 for every stop that needs a person: security, ownership, device identity, policy.
`Restart=no` keeps it stopped. The recovery drop-in retries only status 75, a temporary failure before anything started: after 60 seconds,
and at most 4 starts in 30 minutes. The audio containers have `restart: "no"` too. Do not "fix" this with `Restart=always`:
[why](../audio-recovery.md#why-systemd-restart-is-not-the-safety-net).

## What this does not promise

- It is not a loudness limit and does not protect your hearing.
- It does not know your amplifier, your wiring or your drivers, only what you state.
- It has had no independent safety or security review.

More: [what the limits do not promise](architecture-and-safety.md#what-this-does-not-promise).

## Check it yourself

These tests need Python 3.13 and nothing else. None of them opens an audio device:

```sh
python3 scripts/run-synthetic-tests audio_config_protection.py audio_measure.py audio_tuning.py tool_surface_contract.py
python3 scripts/run-synthetic-tests agent_safety_scenarios.py ops_mcp_safety.py power_grounding_advisor.py rack_thermal_advisor.py
```

**If you change a limit**, change it in one place, let the tests compare the copies, and update this page in the same pull request.
**If you find a way past one**, stop the sound and [report it privately](../../SECURITY.md#reporting-a-vulnerability).

## Help make it safer

Garage Audio has run in one garage. It gets better when more people look at it, and you do not have to write code to help:

- **Builders:** try an advisor on your own system, and tell us where it was wrong.
- **Acousticians and electricians:** check a formula or a limit against the standard that you work with. A correction with a source is a
  great first contribution.
- **Security reviewers:** pick a row of the table and try to break it, with the synthetic tests and not on real speakers.
- **Developers:** [write an advisor](contributing-advisors.md), or connect one that exists to a command, an agent or the dashboard.

Questions and half-finished ideas are welcome in the [issues](https://github.com/blankenshipz/garage-audio/issues). Start with
[CONTRIBUTING.md](../../CONTRIBUTING.md). Thank you for helping people build systems that sound good and stay safe.

## Related

- [Architecture and speaker safety](architecture-and-safety.md): how a request becomes sound, and more detail on the limits
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md): the checklist before you connect an amplifier
- [Security policy](../../SECURITY.md): threat model, tokens and reporting
- [Evaluating an agent](agent-evaluation.md): how the limits are tested against an agent
